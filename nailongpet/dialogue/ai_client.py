"""AI 对话客户端：OpenAI 兼容 /chat/completions 接口 + SSE 流式输出。

对外：
    client = ChatClient(cfg, history, user_text)
    client.sig_delta.connect(...)   # 每收到一小段文字
    client.sig_done.connect(...)    # 正常结束（完整文本）
    client.sig_failed.connect(...)  # 出错（人话错误信息）
    client.cancel()                 # 停止本次回复

联网搜索走 OpenAI function calling：给模型注册 web_search（联网搜索）
与 read_webpage（打开结果链接读正文）两个工具，由模型自己决定是否
搜索、用什么关键词（可多轮）；摘要缺具体数据时模型会自己打开网页
读取。本地执行搜索/抓页后把结果作为 tool 消息回传，模型再据此作答。

底层 _stream() 是纯生成器，脱离 Qt 也能单测。

图片输入：build_image_content(text, paths) 构造 vision 格式 content，
ChatClient 的 user_text 传该数组即可；history 里同样存该结构。
"""
import base64
import hashlib
import json
import tempfile
import threading
import time
from pathlib import Path

from PyQt5.QtCore import QThread, pyqtSignal

MAX_IMAGES_BYTES = 20 * 1048576   # 单次请求图片总大小上限 20MB

try:
    import requests
except ImportError:          # 缺库时推迟到调用时报人话错误
    requests = None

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
    if requests is None:
        raise ChatError("缺少 requests 库，无法获取模型列表")
    base = normalize_base(cfg.get("api_base")).rsplit(
        "/chat/completions", 1)[0]
    url = base + "/models"
    headers = {"Authorization": "Bearer " + (cfg.get("api_key") or "").strip()}
    try:
        resp = requests.get(url, headers=headers, timeout=(8, 15))
    except requests.Timeout:
        raise ChatError("连接超时，请检查 API 地址或网络")
    except requests.ConnectionError:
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
    if requests is None:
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
            resp = requests.post(url, headers=headers, json=body, stream=True,
                                 timeout=(_int_cfg(cfg, "connect_timeout_s",
                                                   CONNECT_TIMEOUT, 5),
                                          _int_cfg(cfg, "read_timeout_s",
                                                   READ_TIMEOUT, 10)))
        except requests.exceptions.Timeout:
            if can_retry and not stop_event.is_set():
                attempt += 1
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise ChatError("连接超时了，检查一下网络或 API 地址")
        except requests.exceptions.ConnectionError as e:
            if can_retry and not stop_event.is_set():
                attempt += 1
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise ChatError("连不上服务器：%s" % (e.__str__() or "网络错误"))
        except requests.exceptions.RequestException as e:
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
            except requests.exceptions.RequestException:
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


def build_system_prompt(config):
    """组装 system prompt。

    认真模式（config["serious_mode"]）：底座身份 + 严谨工作守则 +
    能力层——不注入任何性格卡，语气专业；要求先查证再回答并用 [n]
    标注来源（见技术栈方案）。
    闲聊模式：底座身份 + 人设卡（可选）+ 扮演规则 + 能力层。
    """
    from . import ai_config
    if config.get("serious_mode"):
        parts = [ai_config.FIXED_IDENTITY, ai_config.SERIOUS_RULES,
                 ai_config.CAPABILITY_PROMPT]
        return "\n\n".join(parts)
    parts = [ai_config.FIXED_IDENTITY]
    if config.get("persona_enabled", True):
        persona = (config.get("persona_prompt") or "").strip() \
            or ai_config.DEFAULT_PERSONA   # 没写人设 = 默认奶龙本体
        parts.append(ai_config.PERSONA_HEADER + persona)
        parts.append(ai_config.PERSONA_RULES)
    parts.append(ai_config.CAPABILITY_PROMPT)
    return "\n\n".join(parts)


# ---------------- 联网搜索后端 ----------------
# 默认走免费 Bing 抓取（无需 Key，质量一般）；在「奶龙的智能大脑」里选择
# 专业搜索服务并填 Key 后，走对应 API（质量与稳定性远好于抓页面）。
# 何时搜索、搜什么关键词，仍由模型自己通过 function calling 决定。

def web_search(query, config=None, max_results=5):
    """联网搜索统一入口：按配置选后端，返回格式化的结果文本。

    失败时抛 ChatError（人话），由 _exec_tool 转成文本反馈给模型，
    模型会自行降级为不搜索直接回答。
    """
    cfg = config or {}
    provider = (cfg.get("search_provider") or "bing").strip().lower()
    key = (cfg.get("search_api_key") or "").strip()
    if provider == "bocha" and key:
        return _search_bocha(query, key, max_results)
    if provider == "zhipu" and key:
        return _search_zhipu(query, key, max_results)
    if provider == "tavily" and key:
        return _search_tavily(query, key, max_results)
    return _search_bing(query, max_results)   # 兜底：没选/没 Key 都走免费 Bing


def _format_results(items):
    """把 [{title,url,snippet}] 统一格式化成喂给模型的文本。"""
    lines = []
    for i, it in enumerate(items):
        title = (it.get("title") or "").strip()
        url = (it.get("url") or "").strip()
        snippet = (it.get("snippet") or "").strip()
        if not title and not url:
            continue
        line = "%d. %s（%s）" % (i + 1, title or "(无标题)", url)
        if snippet:
            line += "\n   摘要：%s" % snippet
        lines.append(line)
    return "\n".join(lines)


def _err_detail(resp):
    """尽量从错误响应里挖出服务端给的说明文字。"""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error") or data.get("message") or data.get("msg")
            if isinstance(err, dict):
                err = err.get("message")
            if err:
                return str(err)[:120]
    except ValueError:
        pass
    return (resp.text or "").strip()[:120]


def _post_json(url, headers, body, timeout=(8, 15), service="搜索服务"):
    """POST JSON 并解析响应；网络/HTTP 错误统一转成人话 ChatError。"""
    if requests is None:
        raise ChatError("缺少 requests 库，无法联网搜索")
    try:
        resp = requests.post(url, headers=headers, json=body, timeout=timeout)
    except requests.exceptions.RequestException as e:
        raise ChatError("%s请求失败：%s" % (service, e))
    if resp.status_code != 200:
        detail = _err_detail(resp)
        raise ChatError("%s返回错误（HTTP %d）%s"
                        % (service, resp.status_code,
                           "：" + detail if detail else ""))
    try:
        return resp.json()
    except ValueError:
        raise ChatError("%s返回了无法解析的数据" % service)


def _search_bocha(query, key, max_results):
    """博查 Web Search API（国内直连，结果带 AI 摘要）。"""
    data = _post_json(
        "https://api.bochaai.com/v1/web-search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "freshness": "noLimit",
         "summary": True, "count": max_results},
        service="博查搜索")
    pages = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
    items = [{"title": p.get("name"), "url": p.get("url"),
              "snippet": p.get("summary") or p.get("snippet")}
             for p in pages if isinstance(p, dict)]
    return _format_results(items[:max_results])


def _search_zhipu(query, key, max_results):
    """智谱 web-search-pro 工具接口（国内直连，结果带内容总结）。"""
    data = _post_json(
        "https://open.bigmodel.cn/api/paas/v4/tools",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"tool": "web-search-pro",
         "messages": [{"role": "user", "content": query}],
         "stream": False},
        service="智谱搜索")
    items = []
    for choice in data.get("choices") or []:
        msg = (choice.get("message") or {}) if isinstance(choice, dict) else {}
        for tc in msg.get("tool_calls") or []:
            for r in (tc.get("search_result") or []):
                if isinstance(r, dict):
                    items.append({"title": r.get("title"),
                                  "url": r.get("link"),
                                  "snippet": r.get("content")})
    return _format_results(items[:max_results])


def _search_tavily(query, key, max_results):
    """Tavily Search API（海外，专为 LLM 优化的搜索结果）。"""
    data = _post_json(
        "https://api.tavily.com/search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "max_results": max_results},
        service="Tavily搜索")
    items = [{"title": r.get("title"), "url": r.get("url"),
              "snippet": r.get("content")}
             for r in data.get("results") or [] if isinstance(r, dict)]
    return _format_results(items[:max_results])


def _search_bing(query, max_results):
    """免费兜底：抓 cn.bing.com 搜索页，取标题、链接和摘要。

    按 <li class="b_algo"> 结果块解析：块内 h2>a 是标题+链接，
    b_caption/b_lineclamp 的 <p> 是摘要（2026-11 实测存在，10/页）。
    """
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = requests.get(
            "https://cn.bing.com/search",
            params={"q": query, "setlang": "zh-hans"},
            headers=headers,
            timeout=(8, 15),
        )
    except requests.exceptions.RequestException as e:
        raise ChatError("搜索请求失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("搜索服务返回错误（HTTP %d）" % resp.status_code)

    import re
    from urllib.parse import unquote
    text = resp.text

    def _strip_tags(html):
        return _html_to_text(html or "")

    items = []
    for block in re.finditer(r'<li class="b_algo".*?</li>', text, re.S):
        frag = block.group(0)
        # 标题 + 链接（h2 内首个链接）
        m = re.search(r"<h2[^>]*>\s*<a[^>]+href=\"(http[^\"]+)\"[^>]*>"
                      r"(.*?)</a>", frag, re.S)
        if not m:
            continue
        url = m.group(1)
        title = _strip_tags(m.group(2))
        if "bing.com/ck" in url:      # 跳转链接解包
            um = (re.search(r"uddg=([^&]+)", url)
                  or re.search(r"[?&]u=([^&]+)", url))
            if um:
                url = unquote(um.group(1))
        # 摘要：b_caption 内的 <p>（b_lineclamp 行截断样式），取最长段
        snippet = ""
        for pm in re.finditer(
                r'class="[^"]*(?:b_lineclamp|b_caption[^"]*)"[^>]*>(.*?)</p>',
                frag, re.S):
            s = _strip_tags(pm.group(1))
            if len(s) > len(snippet):
                snippet = s
        if not title:
            continue
        items.append({"title": title, "url": url, "snippet": snippet})
        if len(items) >= max_results:
            break
    return _format_results(items)


def _html_to_text(html):
    """HTML → 纯正文文本：去 script/style、去标签、实体解码、空白归一。

    去标签时英文单词边界补空格防粘连；中文边界不留空格
    （搜索摘要的高亮 <b> 标签常把中文词拆散）。纯函数（不联网）。
    """
    import re
    _ascii = re.compile(r"[A-Za-z0-9]")
    html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1\s*>",
                  " ", html, flags=re.S | re.I)
    m = re.search(r"<body[^>]*>(.*)</body\s*>", html, re.S | re.I)
    if m:
        html = m.group(1)

    def _tag_sub(m):
        s, e = m.span()
        prev = html[s - 1] if s > 0 else " "
        nxt = html[e] if e < len(html) else " "
        if _ascii.match(prev) and _ascii.match(nxt):
            return " "
        return ""

    text = re.sub(r"<[^>]+>", _tag_sub, html)
    text = (text.replace("&nbsp;", " ").replace("&ensp;", " ")
                .replace("&emsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&#0183;", "·")
                .replace("&#183;", "·"))
    return re.sub(r"\s+", " ", text).strip()


def _fetch_page_text(url, max_chars=3000):
    """抓取网页正文文字（供模型读具体数据：温度/价格/比分等）。

    失败抛 ChatError（人话）；成功返回截断后的正文纯文本。
    """
    if requests is None:
        raise ChatError("缺少 requests 库，无法读取网页")
    if not url.startswith(("http://", "https://")):
        raise ChatError("不是有效的网页链接")
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=(5, 10))
    except requests.exceptions.RequestException as e:
        raise ChatError("网页打开失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("网页返回错误（HTTP %d）" % resp.status_code)
    if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
        # 中文页 header 常缺 charset：按内容嗅探，避免乱码
        try:
            resp.encoding = resp.apparent_encoding
        except Exception:
            pass
    text = _html_to_text(resp.text)
    if not text:
        raise ChatError("这个页面没有可读的正文文字")
    if max_chars is not None:
        text = text[:max_chars]
    return text


# ---------------------------------------------------------------------------
# 工具注册表（优化方案二）：定义 / 执行 / 超时 / 状态提示 / 来源收集
# 集中在一处。新增工具只需在 TOOLS 里加一项，payload 组装与分发自动跟随。
# ---------------------------------------------------------------------------

# 方案四：长网页全文落盘（spill）。read_webpage 只在回复里带开头几段，
# 全文写进临时目录，模型用 read_spill 工具按区间继续读——
# 避免 8k token 截断让模型只看到前 1/3 内容。
SPILL_DIR = Path(tempfile.gettempdir()) / "nailongpet_spill"
SPILL_MAX_CHARS = 3000      # read_webpage 回复里直接附带的头部字符数
SPILL_PAGE_CHARS = 3000     # read_spill 每次读取的字符数（翻页窗口）
SPILL_TTL_HOURS = 24        # 落盘文件最长保留时间，过期自动清理


def _spill_save(text):
    """把长文本写入临时目录，返回 (绝对路径, 总字数)；太短不落盘 (None, 0)。

    文件名 = sha1 前 12 位（同内容复用同一文件）；写入前顺手清理
    超过 TTL 的旧文件。落盘失败静默降级（返回 None，调用方退回旧行为）。
    """
    try:
        if len(text) <= SPILL_MAX_CHARS:
            return None, 0
        SPILL_DIR.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for old in SPILL_DIR.glob("*.txt"):
            try:
                if now - old.stat().st_mtime > SPILL_TTL_HOURS * 3600:
                    old.unlink()
            except OSError:
                pass
        key = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
        path = SPILL_DIR / (key + ".txt")
        path.write_text(text, encoding="utf-8")
        return str(path), len(text)
    except OSError:
        return None, 0


def _tool_web_search(args, config):
    """web_search 执行体。返回给模型看的文本；None = 参数无效。"""
    query = str(args.get("query") or "").strip()
    if not query:
        return None
    try:
        result = web_search(query, config)
    except (ChatError, Exception) as e:
        return ("搜索失败（%s）。请凭已有知识回答，并注明信息可能过时。" % e)
    if not result:
        return "没有搜到相关结果。可以换个关键词再试一次，或凭已有知识回答。"
    return "【%s 的网络搜索结果】\n%s" % (time.strftime("%Y-%m-%d"), result)


def _tool_read_webpage(args, config):
    """read_webpage 执行体：抓全文 → 落盘 → 回复里带头部 + 续读提示。

    返回给模型看的文本；None = 参数无效。
    """
    url = str(args.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    try:
        text = _fetch_page_text(url, max_chars=None)
    except (ChatError, Exception) as e:
        return ("网页读取失败（%s）。可以依据搜索摘要回答，"
                "或换一个结果链接再试。" % e)
    spill_path, total = _spill_save(text)
    if spill_path is None:          # 全文不长：直接给全文（旧行为）
        return "【网页内容 %s】\n%s" % (url, text)
    head = text[:SPILL_MAX_CHARS]
    hint = ("（本页全文共约 %d 字，上面只是开头部分。要看后续内容，"
            "调用 read_spill 工具读取：path=%s，offset=%d；"
            "每次读完它会给新的 offset。）" % (total, spill_path,
                                             SPILL_MAX_CHARS))
    return "【网页内容 %s】\n%s\n\n%s" % (url, head, hint)


def _tool_read_spill(args, config):
    """read_spill 执行体：按字符区间读取落盘的网页全文（带路径逃逸守卫）。"""
    path = str(args.get("path") or "").strip()
    if not path:
        return None
    try:
        p = Path(path).resolve()
    except OSError:
        return "路径无效。"
    if p.parent != SPILL_DIR.resolve() or not p.is_file():
        return "路径无效或文件不存在（只允许读取本工具自己保存的临时文件）。"
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        return "读取失败（%s）。请基于已读内容回答。" % e
    try:
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    window = text[offset:offset + SPILL_PAGE_CHARS]
    if not window:
        return "已经读到文件末尾，没有更多内容了。请基于已读内容作答。"
    out = "【网页内容（第 %d–%d 字 / 共 %d 字）】\n%s" % (
        offset + 1, offset + len(window), len(text), window)
    if offset + len(window) < len(text):
        out += "\n\n（未完，用 read_spill 继续读：path=%s，offset=%d）" % (
            path, offset + len(window))
    return out


def _tool_webpage_def():
    """web_search / read_webpage / read_spill 的 OpenAI function 定义。"""
    return {
        "web_search": {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": (
                    "联网搜索引擎。当用户的问题涉及新闻、时事、价格、天气、"
                    "最新动态等你不确定或知识可能过时的内容时，先调用它搜索，"
                    "再依据结果回答。闲聊、创作、常识类问题不要调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "搜索关键词（从用户问题里提炼，中英文均可）",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        "read_webpage": {
            "type": "function",
            "function": {
                "name": "read_webpage",
                "description": (
                    "打开一个网页并读取它的正文文字。当搜索结果的摘要里没有"
                    "你需要的具体数据（如温度数值、价格、比分、课程表、详细"
                    "内容）时，用搜索结果里的链接调用它获取页面全文。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "要读取的网页链接（http/https 开头）",
                        },
                    },
                    "required": ["url"],
                },
            },
        },
        "read_spill": {
            "type": "function",
            "function": {
                "name": "read_spill",
                "description": (
                    "继续读取之前 read_webpage 保存的网页全文的后续部分。"
                    "当 read_webpage 的结果提示「未完」时，用它给出的 "
                    "path 和 offset 调用本工具继续读，直到读完或够用为止。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "read_webpage 结果里给出的 path",
                        },
                        "offset": {
                            "type": "integer",
                            "description": "从全文第几个字开始读（上次结果里给出）",
                        },
                    },
                    "required": ["path"],
                },
            },
        },
    }


# 注册表本体：name → {definition, handler, timeout_s, status, invalid_msg,
# collect_sources}
_TOOLS = _tool_webpage_def()
TOOLS = {
    "web_search": {
        "definition": _TOOLS["web_search"],
        "handler": _tool_web_search,
        "timeout_s": 20,
        "status": "🔍 正在搜索: {query}",
        "invalid_msg": "工具调用参数无效，请直接凭已有知识回答。",
        "collect_sources": True,
    },
    "read_webpage": {
        "definition": _TOOLS["read_webpage"],
        "handler": _tool_read_webpage,
        "timeout_s": 15,
        "status": "📖 正在读取网页正文…",
        "invalid_msg": "链接无效。请用搜索结果里 http/https 开头的完整链接。",
        "collect_sources": False,
    },
    "read_spill": {
        "definition": _TOOLS["read_spill"],
        "handler": _tool_read_spill,
        "timeout_s": 5,
        "status": "📖 继续读取网页全文…",
        "invalid_msg": "参数无效：read_spill 需要 read_webpage 结果里给出的 path。",
        "collect_sources": False,
    },
}


def tool_definitions():
    """payload["tools"] 用：全部注册工具的 OpenAI function 定义列表。"""
    return [t["definition"] for t in TOOLS.values()]


# 兼容别名：外部/老测试仍按这两个名字引用（web_search 在前，顺序即旧约定）
WEB_SEARCH_TOOLS = [TOOLS["web_search"]["definition"]]
READ_WEBPAGE_TOOLS = [TOOLS["read_webpage"]["definition"]]

def _canonical_args(raw):
    """工具参数规范化成可比较的键：JSON 解析后 sort_keys 重排再序列化。

    解析失败按原字符串处理（等价参数 {"a":1,"b":2} 与参数顺序无关地
    判等）；供方案三「重复工具调用提醒」使用。
    """
    if raw is None:
        return ""
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return str(raw or "")
    if not isinstance(obj, (dict, list)):
        return str(obj)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


MAX_SEARCH_ROUNDS = 4   # 闲聊模式一次回复里模型最多自主调用工具的轮数


def _extract_sources(result_text, cap=8):
    """从格式化搜索结果文本里提取 [{title, url}]（气泡来源区用）。"""
    import re
    sources = []
    for m in re.finditer(r"^\s*\d+\.\s*(.*?)（(https?://[^）]+)）",
                         result_text, re.M):
        sources.append({"title": m.group(1).strip(),
                        "url": m.group(2).strip()})
        if len(sources) >= cap:
            break
    return sources


class ChatClient(QThread):
    """一次对话请求 = 一个线程。发新的之前先 cancel() 旧的。

    user_text: 纯文本，或带图片时传 OpenAI vision 格式的 content 数组：
        [{"type": "text", "text": "..."},
         {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}]
    （用 build_image_content() 构造，history 里也存同样结构。）
    """

    sig_delta = pyqtSignal(str)     # 增量文本
    sig_reasoning = pyqtSignal(str)  # 增量思考（思考模型的 reasoning 流）
    sig_done = pyqtSignal(str)      # 完整回复
    sig_failed = pyqtSignal(str)    # 错误信息（人话）
    sig_status = pyqtSignal(str)    # 过程状态（🔍 正在搜索: …）

    def __init__(self, config, history, user_text, parent=None):
        super().__init__(parent)
        messages = []
        # system prompt：认真模式=严谨守则；闲聊=人设（可选）+ 能力层
        messages.append({"role": "system", "content": build_system_prompt(config)})
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})
        self._payload = {"config": dict(config), "messages": messages}
        self._stop = threading.Event()
        self.usage = None               # 全部轮次合计的 token 用量（可能为 None）
        self.sources = []               # 认真模式：本次回答引用的来源列表
        self.reasoning_text = ""        # 本次回复累计的思考过程全文

    def _exec_tool(self, tool_call):
        """执行模型发起的一次工具调用，返回给模型看的文本结果。

        查 TOOLS 注册表分发（方案二）。永不抛异常：工具失败也转成
        文字反馈，让模型自己降级回答。
        """
        fn = tool_call.get("function") or {}
        name = fn.get("name") or ""
        try:
            args = json.loads(fn.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except ValueError:
            args = {}
        spec = TOOLS.get(name)
        if spec is None:
            return "工具调用参数无效，请直接凭已有知识回答。"
        # 状态提示只在必填参数齐全时发（与旧行为一致：无效参数不打扰用户）
        required = (spec["definition"].get("function", {})
                    .get("parameters", {}).get("required") or [])
        args_ok = all(str(args.get(k) or "").strip() for k in required)
        if spec.get("status") and args_ok:
            try:
                self.sig_status.emit(spec["status"].format(**args))
            except (KeyError, IndexError):
                self.sig_status.emit(spec["status"].split("{")[0].strip()
                                     or spec["status"])
        try:
            t0 = time.monotonic()
            result = spec["handler"](args, self._payload["config"])
            elapsed = time.monotonic() - t0
            if elapsed > spec.get("timeout_s", 30):
                # 方案二：超时提醒（工具还是完成了，但用户知道它慢）
                self.sig_status.emit("⏱ %s 用了 %.0f 秒" % (name, elapsed))
        except Exception as e:                     # handler 已自我兜底，再兜一层
            result = "工具执行失败（%s）。请凭已有知识回答。" % e
        if result is None:
            return spec.get("invalid_msg",
                            "工具调用参数无效，请直接凭已有知识回答。")
        if spec.get("collect_sources"):
            for s in _extract_sources(result):     # 收集来源（去重）
                if all(s.get("url") != old.get("url")
                       for old in self.sources):
                    self.sources.append(s)
        return result

    def run(self):
        cfg = self._payload["config"]
        serious = bool(cfg.get("serious_mode"))
        if serious:
            # 认真模式预设：低随机度 + 专用回答长度（技术栈方案 4.1）
            cfg = dict(cfg)
            cfg["temperature"] = cfg.get("serious_temperature", 0.3)
            cfg["max_tokens"] = cfg.get("serious_max_tokens", 2048)
            self._payload["config"] = cfg
        max_rounds = (int(cfg.get("max_tool_rounds", 6)) if serious
                      else MAX_SEARCH_ROUNDS)
        messages = list(self._payload["messages"])
        # 认真模式的定义就是「先查证」：即使全局/会话关了闲聊搜索，
        # 也强制启用工具（用户手动开认真模式即表示要联网查证）
        use_tools = bool(cfg.get("web_search", True)) or serious
        # 方案三：本轮回合内的重复工具调用检测（同名同参 → 提醒模型）。
        # 生命周期是「一次回复」，跨消息不提醒——避免误伤合理的再次搜索。
        seen_calls = {}
        searches = 0
        chunks = []
        usage_total = None
        try:
            while True:
                payload = {"config": cfg, "messages": messages}
                if use_tools and searches < max_rounds:
                    payload["tools"] = tool_definitions()
                round_text = []
                tool_calls = []
                try:
                    for ev in _stream_round(payload, self._stop):
                        if self._stop.is_set():
                            return
                        if ev.get("text"):
                            round_text.append(ev["text"])
                            chunks.append(ev["text"])
                            self.sig_delta.emit(ev["text"])
                        elif "reasoning" in ev:
                            # 思考模型的思考流：原样上抛（Pi 式思考展示）
                            self.reasoning_text += ev["reasoning"]
                            self.sig_reasoning.emit(ev["reasoning"])
                        elif "tool_calls" in ev:
                            tool_calls = ev["tool_calls"]
                            usage_total = _merge_usage(
                                usage_total, ev.get("usage"))
                except ChatError:
                    # 个别网关不支持 tools 参数：第一轮就失败时，
                    # 降级为不带工具重试一次（鉴权/网络错误会再次失败并上报）
                    if use_tools and searches == 0 and not chunks:
                        use_tools = False
                        continue
                    raise
                if self._stop.is_set():
                    return
                if not tool_calls:
                    break               # 模型给出最终回答，收工
                # 模型要求联网搜索：执行后把结果作为 tool 消息回传，继续下一轮
                searches += 1
                messages.append({
                    "role": "assistant",
                    "content": "".join(round_text) or None,
                    "tool_calls": tool_calls,
                })
                for tc in tool_calls:
                    content = self._exec_tool(tc)
                    fn = (tc.get("function") or {})
                    key = (fn.get("name") or "",
                           _canonical_args(fn.get("arguments")))
                    seen_calls[key] = seen_calls.get(key, 0) + 1
                    if seen_calls[key] > 1:
                        # 方案三：同名同参重复调用——结果不会变，提醒模型
                        # 换关键词/链接或直接作答，别烧轮数和 token
                        content = (
                            "【提醒】你刚才已经用完全相同的参数调用过 %s"
                            "（第 %d 次）。请更换关键词/链接，或基于已有结果"
                            "直接回答，不要重复调用。\n\n" % (key[0],
                                                        seen_calls[key])
                        ) + content
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": content,
                    })
        except ChatError as e:
            if not self._stop.is_set():
                self.sig_failed.emit(str(e))
            return
        except Exception as e:                     # 兜底：任何库层异常
            if not self._stop.is_set():
                self.sig_failed.emit("网络异常：%s" % e)
            return
        self.usage = usage_total
        if not self._stop.is_set():
            self.sig_done.emit("".join(chunks))

    def cancel(self):
        self._stop.set()
