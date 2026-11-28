"""AI 客户端 · 网络底层：HTTP/SSE 流式协议、错误翻译、模型列表、图片 content。

拆分自 ai_client.py（2026-11-28）。本模块不直接 import requests——
一律经 _rq() 运行时回读 facade（ai_client 模块），保持
`mock.patch.object(ai_client, "requests", ...)` 的注入/降级面不变。
"""
import base64
import json
import time
from pathlib import Path


def _rq():
    """requests 统一经 facade 读取（见模块 docstring）。"""
    try:
        from .. import ai_client as facade
    except ImportError:      # 被当成普通脚本运行
        import ai_client as facade
    return facade.requests


MAX_IMAGES_BYTES = 20 * 1048576   # 单次请求图片总大小上限 20MB
CONNECT_TIMEOUT = 15   # 秒
READ_TIMEOUT = 60      # 秒：模型思考/输出间隔上限
RETRY_BACKOFF_SECONDS = 0.8   # 自动重试前的短暂退避

# body 里这些键在服务端报 HTTP 400 且错误文本点名时，逐个剔除重试
# （顺序即剔除顺序；本地/第三方网关常不认识 reasoning_effort/tools）。
_OPTIONAL_BODY_KEYS = ("reasoning_effort", "tools")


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
        raise ChatError("API 地址为空，请在「奶龙的智能大脑」里填写")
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
        head = "API Key 无效或没有权限（%d）" % status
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
    rq = _rq()
    if rq is None:
        raise ChatError("缺少 requests 库，无法获取模型列表")
    base = normalize_base(cfg.get("api_base")).rsplit(
        "/chat/completions", 1)[0]
    url = base + "/models"
    headers = {"Authorization": "Bearer " + (cfg.get("api_key") or "").strip()}
    try:
        resp = rq.get(url, headers=headers, timeout=(8, 15))
    except rq.Timeout:
        raise ChatError("连接超时，请检查 API 地址或网络")
    except rq.ConnectionError:
        raise ChatError("网络连接失败，请检查 API 地址或网络")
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
        return text, reasoning

    def finish_event(self):
        """流结束时产出的事件：完整 tool_calls 列表 + finish_reason + usage。"""
        calls = [self._tool_calls[i] for i in sorted(self._tool_calls)]
        for n, tc in enumerate(calls):     # 个别网关不回 id，补一个
            if not tc.get("id"):
                tc["id"] = "call_%d" % n
        return {"finish_reason": self.finish_reason, "tool_calls": calls,
                "usage": self.usage}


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

    网络容错（学 one-api「失败自动重试」的客户端对应物）：连接失败/
    超时/HTTP 5xx 这类瞬时故障在「还没吐出任何正文」时自动重试一次
    （短暂退避）；4xx（鉴权/额度/参数）与已开始流式后的中断不重试，
    直接抛 ChatError 交给上层。
    """
    rq = _rq()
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
        "max_tokens": int(cfg.get("max_tokens", 1024)),
        # 关闭思考模式：思考内容会先流出来并把 max_tokens 吃光，
        # 导致正文（content）永远为空、奶龙"不吭声"。官方开关 reasoning_effort=none。
        "reasoning_effort": "none",
    }
    if payload.get("tools"):
        body["tools"] = payload["tools"]
    attempt = 0
    while True:
        # 还没重试过（此刻一定尚未吐出正文）；用户是否已按停止
        # 在每个重试决策点现查——停止可能发生在请求挂起期间。
        can_retry = attempt == 0
        try:
            resp = rq.post(url, headers=headers, json=body, stream=True,
                                 timeout=(_int_cfg(cfg, "connect_timeout_s",
                                                   CONNECT_TIMEOUT, 5),
                                          _int_cfg(cfg, "read_timeout_s",
                                                   READ_TIMEOUT, 10)))
        except rq.exceptions.Timeout:
            if can_retry and not stop_event.is_set():
                attempt += 1
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise ChatError("连接超时了，检查一下网络或 API 地址")
        except rq.exceptions.ConnectionError as e:
            if can_retry and not stop_event.is_set():
                attempt += 1
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise ChatError("连不上服务器：%s" % (e.__str__() or "网络错误"))
        except rq.exceptions.RequestException as e:
            raise ChatError("网络异常：%s" % e)

        acc = _RoundState()
        with resp:
            if resp.status_code != 200:
                # 5xx 多为网关瞬时故障，还没开始流式 → 值得再试一次；
                # 4xx 是鉴权/额度/参数问题，重试也不会好——例外：HTTP 400
                # 且错误文本点名了可选参数（本地/第三方网关不认识
                # reasoning_effort/tools 等）→ 剔除该键重发（方案八）。
                if (resp.status_code >= 500 and can_retry
                        and not stop_event.is_set()):
                    attempt += 1
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue
                try:
                    text = resp.text
                except Exception:
                    text = ""
                if resp.status_code == 400 and can_retry:
                    dropped = None
                    for key in _OPTIONAL_BODY_KEYS:
                        if key in body and key in text:
                            dropped = key
                            break
                    if dropped is not None:
                        body = {k: v for k, v in body.items()
                                if k != dropped}
                        attempt += 1
                        continue      # 剔除该键后重发（用掉唯一一次重试）
                raise ChatError(error_message(resp, resp.status_code, text))

            buf = b""
            try:
                for chunk in resp.iter_content(chunk_size=None):
                    if stop_event.is_set():
                        return
                    if not chunk:
                        continue
                    buf += chunk
                    while b"\n" in buf:
                        line_b, buf = buf.split(b"\n", 1)
                        piece, reasoning = _handle_line(line_b, acc)
                        if piece is _STOP:
                            if not stop_event.is_set():
                                yield acc.finish_event()
                            return
                        if reasoning:
                            yield {"reasoning": reasoning}
                        if piece:
                            yield {"text": piece}
            except rq.exceptions.RequestException:
                # 服务端半途断流（未发终止块就断开连接）：拿到多少算
                # 多少，已收到的增量照常结算（下方 buf 尾处理 + 完成
                # 事件），不算失败——断流不挂死。
                if stop_event.is_set():
                    return
            if buf.strip() and not stop_event.is_set():
                piece, reasoning = _handle_line(buf, acc)
                if piece is _STOP:
                    yield acc.finish_event()
                    return
                if reasoning:
                    yield {"reasoning": reasoning}
                if piece:
                    yield {"text": piece}
            if not stop_event.is_set():
                yield acc.finish_event()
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
    """
    parts = []
    if text:
        parts.append({"type": "text", "text": text})
    total = 0
    for p in image_paths:
        try:
            raw = Path(p).read_bytes()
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
