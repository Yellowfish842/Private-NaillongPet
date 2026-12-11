"""AI 客户端 · 网络底层：HTTP/SSE 流式协议、错误翻译、模型列表、图片 content。"""
import base64
import json
import time
from pathlib import Path


try:
    import requests
except ImportError:
    requests = None


MAX_IMAGES_BYTES = 20 * 1048576   # 单次请求图片总大小上限 20MB
CONNECT_TIMEOUT = 15   # 秒
READ_TIMEOUT = 60      # 秒：模型思考/输出间隔上限
RETRY_BACKOFF_SECONDS = 0.8   # 自动重试前的短暂退避

# body 里这些键在服务端报 HTTP 400 且错误文本点名时，逐个剔除重试
# （顺序即剔除顺序；本地/第三方网关常不认识 reasoning_effort/tools）。
_OPTIONAL_BODY_KEYS = ("reasoning_effort", "tools")

# 强制绕过代理的 proxies 值：键值为 None 表示该协议不走任何代理
#（requests 语义：显式传入的 proxies 优先于环境变量与 macOS 系统代理）。
NO_PROXY = {"http": None, "https": None}


def request_with_fallback(rq, method, url, *args, **kwargs):
    """发一次 HTTP 请求；连接类失败自动降级「绕过代理直连」再试一次。

    背景（2026-11-29 实修「连不上服务器」）：macOS 上 requests 会自动
    采用系统代理（如 Clash Verge 的 127.0.0.1:7897），而校园网/境内
    API 常被代理节点掐断 TLS 握手（SSL EOF）——表现就是应用报
    「连不上服务器」，浏览器直连却一切正常。对此降级直连即可自救；
    依赖代理访问境外 API 的场景不受影响（首次仍走系统代理，只有
    连接类失败才降级）。

    - 首次尝试不带 proxies 参数：跟随环境/系统代理，同时兼容只接受
      (url, headers, timeout) 形参的测试替身；
    - 仅 ConnectionError 族（含 ConnectTimeout/SSLError/ProxyError）
      触发直连重试；读超时等服务端慢故障不重试（直连也无济于事）；
    - 两次都失败：抛出直连那次的原生异常，由调用方翻译成人话。
    """
    fn = getattr(rq, method)
    try:
        return fn(url, *args, **kwargs)
    except getattr(rq, "exceptions", rq).ConnectionError:
        pass
    kwargs["proxies"] = NO_PROXY
    return fn(url, *args, **kwargs)


def _int_cfg(cfg, key, fallback, minimum):
    """读整型配置项：坏值回退默认，且不低于 minimum（方案八）。"""
    try:
        return max(minimum, int(cfg.get(key, fallback)))
    except (TypeError, ValueError):
        return fallback


class ChatError(Exception):
    """带人话信息的对话错误。"""


def normalize_base(api_base):
    """把用户填的地址整理成 .../v1/chat/completions。容忍各种写法。"""
    base = (api_base or "").strip()
    if not base:
        raise ChatError("接口地址为空，请在「奶龙的智能大脑」里填写")
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    base = base.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if not base.endswith("/v1"):
        base += "/v1"
    return base + "/chat/completions"


def error_message(resp, status, text):
    """从响应里尽量挖出服务端的错误说明；挖不到就给通用提示。"""
    detail = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif isinstance(err, str):
                detail = err
            detail = detail or str(data.get("message") or "")
    except ValueError:
        pass
    detail = (detail or (text or "").strip()[:200]).strip()
    if status in (401, 403):
        head = "接口密钥无效或没有权限（%d）" % status
    elif status == 402:
        head = "账户余额不足（402）"
    elif status == 429:
        head = "请求太频繁或额度用完（429）"
    else:
        head = "服务返回错误（HTTP %d）" % status
    return head + ("：" + detail if detail else "")


def list_models(cfg):
    """拉取服务商可用模型列表（OpenAI 兼容接口 GET /v1/models）。

    返回排序去重后的模型 id 字符串列表；失败抛 ChatError（人话信息）。
    """
    rq = requests
    if rq is None:
        raise ChatError("缺少 requests 库，无法获取模型列表")
    base = normalize_base(cfg.get("api_base")).rsplit(
        "/chat/completions", 1)[0]
    url = base + "/models"
    headers = {"Authorization": "Bearer " + (cfg.get("api_key") or "").strip()}
    try:
        resp = request_with_fallback(rq, "get", url, headers=headers,
                                     timeout=(8, 15))
    except rq.Timeout:
        raise ChatError("连接超时，请检查接口地址或网络")
    except rq.ConnectionError:
        raise ChatError("网络连接失败，请检查接口地址或网络")
    if resp.status_code != 200:
        raise ChatError(error_message(resp, resp.status_code, resp.text))
    try:
        data = resp.json()
    except ValueError:
        raise ChatError("模型列表返回的不是有效数据")
    items = data.get("data") if isinstance(data, dict) else data
    models = []
    if isinstance(items, list):
        for it in items:
            mid = it.get("id") if isinstance(it, dict) else it
            if isinstance(mid, str) and mid.strip():
                models.append(mid.strip())
    models = sorted(set(models))
    if not models:
        raise ChatError("服务商没有返回可用模型")
    return models


# 部分网关不提供独立思考通道，而是把思考以 <think>...</think> 内联在
# 正文里发过来。协议层统一剥掉，避免污染对话气泡、也避免自检解析
# （parse_review_reply）把整段思考误判成修正稿。剥出的思考文本走
# reasoning 通道，仍可在「思考过程」面板看到。
_THINK_OPEN = "\x3cthink\x3e"       # 即 "<"+"think"+">"，8 字符
_THINK_CLOSE = "\x3c/think\x3e"     # 即 "<"+"/think"+">"，8 字符


def _partial_suffix_len(buf, tag):
    """buf 末尾最长的、恰好是 tag 前缀的后缀长度（0 表示没有）。"""
    top = min(len(buf), len(tag) - 1)
    for n in range(top, 0, -1):
        if tag.startswith(buf[-n:]):
            return n
    return 0


def _strip_think(chunk, in_think):
    """状态机剥离内联 <think> 标签。

    返回 (可见正文, 剥出的思考, 是否仍在思考内, 挂起缓存)。
    挂起缓存保存可能是半个标签的尾巴，跨 chunk 也能正确识别。
    关闭标签后吞掉紧随的一个换行，避免气泡顶部空行。
    """
    buf = chunk
    out_text = []
    out_think = []
    just_closed = False
    while buf:
        if in_think:
            end = buf.find(_THINK_CLOSE)
            if end >= 0:
                out_think.append(buf[:end])
                buf = buf[end + len(_THINK_CLOSE):]
                in_think = False
                just_closed = True
                if buf.startswith("\n"):     # 吞掉闭合标签后的一个换行
                    buf = buf[1:]
                    just_closed = False
                continue
            # 尾巴可能是半个 "</think>"，先扣下不发
            hold = _partial_suffix_len(buf, _THINK_CLOSE)
            out_think.append(buf[:len(buf) - hold])
            buf = buf[len(buf) - hold:]
            break
        else:
            start = buf.find(_THINK_OPEN)
            if start >= 0:
                out_text.append(buf[:start])
                buf = buf[start + len(_THINK_OPEN):]
                in_think = True
                continue
            # 尾巴可能是半个 "<think>"，扣下等下一个 chunk
            hold = _partial_suffix_len(buf, _THINK_OPEN)
            out_text.append(buf[:len(buf) - hold])
            buf = buf[len(buf) - hold:]
            break
    return "".join(out_text), "".join(out_think), in_think, buf, just_closed


class _RoundState:
    """累积一轮流式响应：正文/思考增量 + 工具调用碎片 + finish_reason。

    OpenAI 流式协议里，一次工具调用会拆成多个 delta 碎片发来：
        delta.tool_calls[0].id / function.name     （首个碎片）
        delta.tool_calls[0].function.arguments     （逐段拼接）
    这里按 index 把它们拼回完整的 tool_calls，供发起工具调用的循环使用。
    思考模型（DeepSeek R1 等）的 reasoning_content/reasoning 增量
    原样透传给上层，用于「思考过程」展示。
    """

    def __init__(self):
        self.finish_reason = None
        self.usage = None       # 流末尾服务端的 token 统计（部分网关没有）
        self._tool_calls = {}   # index → {"id","type","function":{"name","arguments"}}
        self._think_open = False    # 正文流是否正处在内联 think 段内
        self._think_pending = ""    # 跨 chunk 挂起的半标签尾巴
        self._think_just_closed = False   # 上个 chunk 恰好结束于闭合标签

    def feed_payload(self, payload):
        """喂一条 SSE data JSON，返回 (正文增量, 思考增量)，没有则 ''。"""
        try:
            obj = json.loads(payload)
        except ValueError:
            raise ChatError("服务返回了无法解析的数据")
        if not isinstance(obj, dict):
            return "", ""
        usage = obj.get("usage")          # OpenAI 风格：最后一个 chunk 带统计
        if isinstance(usage, dict):
            self.usage = usage
        err = obj.get("error")
        if err:
            if isinstance(err, dict):
                raise ChatError(str(err.get("message") or "服务返回错误"))
            raise ChatError(str(err))
        choices = obj.get("choices") or []
        if not choices:
            return "", ""
        choice = choices[0] if isinstance(choices[0], dict) else {}
        if choice.get("finish_reason"):
            self.finish_reason = choice["finish_reason"]
        delta = choice.get("delta") or {}
        # 工具调用碎片：按 index 拼接（个别网关不发 index，按 0 处理）
        for tc in delta.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            idx = tc.get("index")
            if not isinstance(idx, int):
                idx = 0
            slot = self._tool_calls.setdefault(
                idx, {"id": "", "type": "function",
                      "function": {"name": "", "arguments": ""}})
            if tc.get("id"):
                slot["id"] = tc["id"]
            fn = tc.get("function") or {}
            if fn.get("name"):
                slot["function"]["name"] += fn["name"]
            if fn.get("arguments"):
                slot["function"]["arguments"] += fn["arguments"]
        # 思考模型：正式内容前会先流思考（字段名不统一：
        # reasoning_content=DeepSeek R1 / reasoning=部分网关）。
        # 思考增量与正文增量分开返回，由上层决定展示方式。
        reasoning = ""
        for k in ("reasoning_content", "reasoning"):
            v = delta.get(k)
            if isinstance(v, str) and v:
                reasoning += v
        text = delta.get("content")
        if not isinstance(text, str):
            text = choice.get("text")       # 兼容老式补全接口
        if not isinstance(text, str):
            text = ""
        if text:
            # 内联 think 标签剥离：正文增量先拼上上轮挂起的半标签尾巴，
            # 再过状态机；剥出的思考并入 reasoning 通道。
            text = self._think_pending + text
            self._think_pending = ""
            if self._think_just_closed and text.startswith("\n"):
                text = text[1:]          # 闭合标签与换行被拆到两个 chunk
            visible, think, self._think_open, self._think_pending, \
                just_closed = _strip_think(text, self._think_open)
            self._think_just_closed = just_closed
            if think:
                reasoning += think
            text = visible
        return text, reasoning

    def finish_event(self):
        """流结束时产出的事件：完整 tool_calls 列表 + finish_reason + usage。"""
        calls = [self._tool_calls[i] for i in sorted(self._tool_calls)]
        for n, tc in enumerate(calls):     # 个别网关不回 id，补一个
            if not tc.get("id"):
                tc["id"] = "call_%d" % n
        return {"finish_reason": self.finish_reason, "tool_calls": calls,
                "usage": self.usage}

    def drain_think_pending(self):
        """流结束时冲掉挂起的半标签缓存，返回 (正文尾巴, 思考尾巴)。

        若流在思考段中途被截断（没有闭合标签），挂起内容按思考算；
        否则它是正文里被扣住的普通字符（如 "a < b" 的尾巴）。
        """
        pending, self._think_pending = self._think_pending, ""
        if self._think_open:
            self._think_open = False
            return "", pending
        return pending, ""


def _finish_events(acc):
    """流收尾事件：先冲掉挂起的 think 缓存，再产出 finish 事件。

    _stream_round 的三个收尾点统一走这里，保证无论哪条路径退出，
    被扣住的半标签字符都不会丢。
    """
    text, reasoning = acc.drain_think_pending()
    if reasoning:
        yield {"reasoning": reasoning}
    if text:
        yield {"text": text}
    yield acc.finish_event()


def _merge_usage(acc, usage):
    """把一轮流式响应的 usage 累加进总计（字段缺省按 0，非数字忽略）。"""
    if not isinstance(usage, dict):
        return acc
    acc = dict(acc or {})
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        v = usage.get(k)
        if isinstance(v, (int, float)):
            acc[k] = int(acc.get(k, 0)) + int(v)
    return acc


def _safe_temperature(raw, model=""):
    """把用户调的随机度夹到不出乱码的安全区间 [0, 1.0]。

    实测（deepseek-flash 网关）：temperature ≥ 1.9 时长回复中段会采样
    漂移，输出日/韩/俄/阿拉伯文混杂的乱码 token；1.0 及以下稳定（实测 1.3 仍会偶发乱码）。
    - 配置损坏（非数字/NaN）时回退默认 0.8；
    - 滑条 UI 上限同步为 1.3。
    """
    try:
        t = float(raw)
    except (TypeError, ValueError):
        return 0.8
    if t != t:          # NaN
        return 0.8
    return max(0.0, min(t, 1.0))


def _stream(payload, stop_event):
    """单轮流式请求的纯文本视图：只产出正文增量。

    供「测试连接」等不需要工具调用的场合使用；完整对话走
    _stream_round（额外产出工具调用事件）。
    """
    for ev in _stream_round(payload, stop_event):
        if ev.get("text"):
            yield ev["text"]


def _stream_round(payload, stop_event):
    """发起一轮流式请求，逐段产出事件 dict：

        {"text": "增量正文"}                          # 随到随出
        {"reasoning": "增量思考"}                     # 思考模型的思考流
        {"finish_reason": ..., "tool_calls": [...]}   # 流结束时产出一次

    stop_event 被 set 后尽快停止（可能带 requests.exceptions 的
    "chunked encoding" 噪音异常，调用方按中断处理即可）。
    payload 可带 "tools"（OpenAI function calling 工具定义）。

    网络容错（学 one-api「失败自动重试」的客户端对应物）：
    连接类故障（连接失败/SSL 中断/代理拒绝）按代理方案序列降级：
    默认(跟随环境/系统代理) → 原样重试 → 强制直连。macOS 上 requests
    会自动采用系统代理（如 Clash 的 7897 端口），校园网/境内 API 常
    被代理节点掐断 TLS 握手——降级直连即可自救；依赖代理访问境外
    API 的场景，前两步原样重试已覆盖瞬时抖动。超时与 HTTP 5xx 同
    方案重试一次；4xx（鉴权/额度/参数）与已开始流式后的中断不重试，
    直接抛 ChatError 交给上层。

    回答完整性信号（2026-12-10 stop_reason 完整分派改造）：
    - payload["stream_abort"] = dict：调用方传入的空字典。流若在
      「已经开始但没走到干净收尾」时夭折——已发过 SSE 数据后连接半途
      断开、或 EOF 时既没收到 [DONE] 也没拿到 finish_reason——本函数
      写入 {"mid_stream_abort": True}。此前这类断流被静默吞掉、半截
      回答当完整交付（表现为"生成到一半突然停止"且无任何提示），主循
      环现据此触发自动续写；干净收尾（[DONE] 或 finish_reason）不标注。
    - payload["drop_reasoning_effort"] = True：body 不带 reasoning_effort
      （思考模型「只思考不出正文」时主循环剔参重试的通道——部分网关
      的 reasoning_effort 参数只调强弱、关不掉思考）。
    """
    rq = requests
    if rq is None:
        raise ChatError("缺少 requests 库，请先安装：pip install requests")
    cfg = payload["config"]
    url = normalize_base(cfg.get("api_base"))
    headers = {
        "Authorization": "Bearer %s" % (cfg.get("api_key") or "").strip(),
        "Content-Type": "application/json",
    }
    body = {
        "model": cfg.get("model") or "deepseek-chat",
        "messages": payload["messages"],
        "stream": True,
        "temperature": _safe_temperature(cfg.get("temperature", 0.8)),
        # 与 connect/read timeout 同一容错口径：配置被手工改坏（字符串/
        # 负数）时回退默认值，而不是 int() 抛 ValueError 让每轮请求都
        # 报「网络异常」永不自愈（KNOWN_ISSUES #28）。
        "max_tokens": _int_cfg(cfg, "max_tokens", 8192, 1),
    }
    # 思考模式开关（方案十质量修复，2026-11-29）：默认 "none" 关闭思考
    # ——思考内容会先流出来并把 max_tokens 吃光，导致正文（content）
    # 永远为空、奶龙"不吭声"。可配置："low"/"medium"/"high" 开启思考
    # （复杂推理更稳，配合主循环的截断续写机制）；空串 = 不下发该
    # 参数，跟随服务商默认（OpenAI o 系列默认 medium）。
    effort = str(cfg.get("reasoning_effort", "none") or "").strip()
    if effort and not payload.get("drop_reasoning_effort"):
        body["reasoning_effort"] = effort
    if payload.get("tools"):
        body["tools"] = payload["tools"]
    # 代理降级序列：None=跟随环境/系统代理；末位强制直连兜底。
    _PLAN = (None, None, NO_PROXY)
    step = 0                # 连接类故障已推进到的方案序号
    retried_same = False    # 超时 / 5xx / 400剔键 的同方案重试（共用一次）
    # 半途断流检测（见 docstring）：调用方传入的空 dict，夭折时打标注。
    abort = payload.get("stream_abort")
    if not isinstance(abort, dict):
        abort = None
    while True:
        proxies = _PLAN[step]
        try:
            resp = rq.post(url, headers=headers, json=body, stream=True,
                           proxies=proxies,
                           timeout=(_int_cfg(cfg, "connect_timeout_s",
                                             CONNECT_TIMEOUT, 5),
                                    _int_cfg(cfg, "read_timeout_s",
                                             READ_TIMEOUT, 10)))
        except rq.exceptions.ConnectionError as e:
            # 注意顺序：ConnectTimeout 同时是 Timeout 与 ConnectionError
            # 的子类，先按连接类处理才能触发直连降级（代理黑洞场景）。
            if step < len(_PLAN) - 1 and not stop_event.is_set():
                step += 1
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            hint = ("（绕过代理直连也失败：检查网络，或代理软件是否"
                    "拦了该站点）" if proxies is not None else "")
            raise ChatError("连不上服务器：%s%s"
                            % (e.__str__() or "网络错误", hint))
        except rq.exceptions.Timeout:
            # 读超时/纯超时：服务端慢故障，换直连帮助不大，同方案重试一次。
            if not retried_same and not stop_event.is_set():
                retried_same = True
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise ChatError("连接超时了，检查一下网络或接口地址")
        except rq.exceptions.RequestException as e:
            raise ChatError("网络异常：%s" % e)

        acc = _RoundState()
        with resp:
            if resp.status_code != 200:
                # 5xx 多为网关瞬时故障，还没开始流式 → 值得再试一次；
                # 4xx 是鉴权/额度/参数问题，重试也不会好——例外：HTTP 400
                # 且错误文本点名了可选参数（本地/第三方网关不认识
                # reasoning_effort/tools 等）→ 剔除该键重发（方案八）。
                if (resp.status_code >= 500 and not retried_same
                        and not stop_event.is_set()):
                    retried_same = True
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue
                try:
                    text = resp.text
                except Exception:
                    text = ""
                if resp.status_code == 400 and not retried_same:
                    dropped = None
                    for key in _OPTIONAL_BODY_KEYS:
                        if key in body and key in text:
                            dropped = key
                            break
                    if dropped is not None:
                        body = {k: v for k, v in body.items()
                                if k != dropped}
                        retried_same = True
                        continue      # 剔除该键后重发（用掉同方案重试）
                raise ChatError(error_message(resp, resp.status_code, text))

            buf = b""
            got_data = False    # 已收到过 SSE 数据（进入过流式状态）
            done = False        # 收到过 [DONE] 终止块
            try:
                for chunk in resp.iter_content(chunk_size=None):
                    if stop_event.is_set():
                        return
                    if not chunk:
                        continue
                    got_data = True
                    buf += chunk
                    while b"\n" in buf:
                        line_b, buf = buf.split(b"\n", 1)
                        piece, reasoning = _handle_line(line_b, acc)
                        if piece is _STOP:
                            done = True
                            if not stop_event.is_set():
                                yield from _finish_events(acc)
                            return
                        if reasoning:
                            yield {"reasoning": reasoning}
                        if piece:
                            yield {"text": piece}
            except rq.exceptions.RequestException:
                # 服务端半途断流（未发终止块就断开连接）：拿到多少算
                # 多少，已收到的增量照常结算（下方 buf 尾处理 + 完成
                # 事件），不算失败——断流不挂死。但「已流出内容后才断」
                # 是残缺回答的明确信号，给调用方标注 mid_stream_abort，
                # 主循环据此续写，不再把半截回答当完整交付。
                if stop_event.is_set():
                    return
                if abort is not None and got_data and not done:
                    abort["mid_stream_abort"] = True
            if buf.strip() and not stop_event.is_set():
                piece, reasoning = _handle_line(buf, acc)
                if piece is _STOP:
                    yield from _finish_events(acc)
                    return
                if reasoning:
                    yield {"reasoning": reasoning}
                if piece:
                    yield {"text": piece}
            # EOF 但没走干净收尾（无 [DONE] 也无 finish_reason）且不是
            # 用户主动停止：同样是半途断流，标注给主循环触发续写。
            if (abort is not None and got_data and not done
                    and acc.finish_reason is None
                    and not stop_event.is_set()):
                abort["mid_stream_abort"] = True
            if not stop_event.is_set():
                yield from _finish_events(acc)
            # 关键：这里必须 return——yield 位于 while True 重试循环内，
            # 若流结束（EOF）但服务端没发 [DONE]，生成器会回到循环开头
            # 无限重新发起请求（表现为回答生成到一半突然卡住不动）。
            return


_STOP = object()


def _handle_line(line_b, acc):
    """解析一行 SSE，返回 (正文增量, 思考增量)；[DONE] 返回 _STOP。

    SSE 注释（": ping" 等保活行）与其它字段行（event:/id:/retry:）
    是协议的一部分（OpenRouter 等网关会发），静默跳过——此前把它们
    当成「非流式数据」报错，多轮工具调用的第二轮会被一个保活注释
    打断（表现为回答生成到一半突然失败/卡住）。
    """
    line = line_b.decode("utf-8", errors="replace").strip()
    if not line:
        return "", ""
    if not line.startswith("data:"):
        if line.startswith((":", "event:", "id:", "retry:")):
            return "", ""          # SSE 注释/元字段：合法，跳过
        # 不是 SSE 格式（比如代理返回了 HTML 错误页 / 纯文本）→ 当错误冒出来
        raise ChatError("服务返回的不是流式数据：%s" % line[:120])
    payload = line[5:].strip()
    if payload == "[DONE]":
        return _STOP, ""
    return acc.feed_payload(payload)


def build_image_content(text, image_paths):
    """构造带图片的 user content（OpenAI vision 格式）。

    image_paths: 本地图片路径列表（png/jpg/webp 等）。
    图片转 base64 data-url 内嵌；总大小超限时报 ChatError。
    heic/heif（iPhone 默认格式）vision 接口不认，先用系统工具转成
    PNG 再编码；转不了（非 macOS/文件损坏）给出人话报错。
    """
    from ..image_convert import convert_image, needs_convert
    parts = []
    if text:
        parts.append({"type": "text", "text": text})
    total = 0
    for p in image_paths:
        read_path = str(p)
        if needs_convert(read_path):
            read_path = convert_image(read_path)
            if not read_path:
                raise ChatError("转不了图片 %s（heic 格式需要 macOS 图片"
                                "转换工具，文件可能损坏）" % Path(p).name)
        try:
            raw = Path(read_path).read_bytes()
        except OSError as e:
            raise ChatError("读不了图片 %s：%s" % (p, e))
        total += len(raw)
        if total > MAX_IMAGES_BYTES:
            raise ChatError("图片太大了（合计超过 %.0fMB），少选几张或截小一点"
                            % (MAX_IMAGES_BYTES / 1048576))
        ext = Path(p).suffix.lower().lstrip(".") or "png"
        if ext == "jpg":
            ext = "jpeg"
        if ext not in ("png", "jpeg", "webp", "gif"):
            ext = "png"
        b64 = base64.b64encode(raw).decode("ascii")
        parts.append({"type": "image_url",
                      "image_url": {"url": "data:image/%s;base64,%s" % (ext, b64)}})
    if not parts:
        parts.append({"type": "text", "text": ""})
    return parts
