"""AI 对话客户端：OpenAI 兼容 /chat/completions 接口 + SSE 流式输出。

对外：
    client = ChatClient(cfg, history, user_text)
    client.sig_delta.connect(...)   # 每收到一小段文字
    client.sig_done.connect(...)    # 正常结束（完整文本）
    client.sig_failed.connect(...)  # 出错（人话错误信息）
    client.cancel()                 # 停止本次回复

联网搜索走 OpenAI function calling：给模型注册 web_search 工具，
由模型自己决定是否搜索、用什么关键词（可多轮）；本地执行 Bing
搜索后把结果作为 tool 消息回传，模型再据此作答。

底层 _stream() 是纯生成器，脱离 Qt 也能单测。

图片输入：build_image_content(text, paths) 构造 vision 格式 content，
ChatClient 的 user_text 传该数组即可；history 里同样存该结构。
"""
import base64
import json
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


class _RoundState:
    """累积一轮流式响应：正文增量 + 工具调用碎片 + finish_reason。

    OpenAI 流式协议里，一次工具调用会拆成多个 delta 碎片发来：
        delta.tool_calls[0].id / function.name     （首个碎片）
        delta.tool_calls[0].function.arguments     （逐段拼接）
    这里按 index 把它们拼回完整的 tool_calls，供发起工具调用的循环使用。
    """

    def __init__(self):
        self.finish_reason = None
        self._tool_calls = {}   # index → {"id","type","function":{"name","arguments"}}

    def feed_payload(self, payload):
        """喂一条 SSE data JSON，返回其中的正文增量（没有则 ''）。"""
        try:
            obj = json.loads(payload)
        except ValueError:
            raise ChatError("服务返回了无法解析的数据")
        if not isinstance(obj, dict):
            return ""
        err = obj.get("error")
        if err:
            if isinstance(err, dict):
                raise ChatError(str(err.get("message") or "服务返回错误"))
            raise ChatError(str(err))
        choices = obj.get("choices") or []
        if not choices:
            return ""
        choice = choices[0] if isinstance(choices[0], dict) else {}
        if choice.get("finish_reason"):
            self.finish_reason = choice["finish_reason"]
        delta = choice.get("delta") or {}
        # 工具调用碎片：按 index 拼接
        for tc in delta.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            idx = tc.get("index", 0)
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
        # 正文增量
        text = delta.get("content")
        if not isinstance(text, str):
            text = choice.get("text")       # 兼容老式补全接口
        if not isinstance(text, str):
            # 思考模型：正式内容前会先流思考（字段名不统一）。
            # 思考内容不显示给用户，跳过，等 content 段。
            for k in ("reasoning_content", "reasoning"):
                v = delta.get(k)
                if isinstance(v, str) and v:
                    return ""               # 有思考流但还没正文
            return ""
        return text

    def finish_event(self):
        """流结束时产出的事件：完整 tool_calls 列表 + finish_reason。"""
        calls = [self._tool_calls[i] for i in sorted(self._tool_calls)]
        for n, tc in enumerate(calls):     # 个别网关不回 id，补一个
            if not tc.get("id"):
                tc["id"] = "call_%d" % n
        return {"finish_reason": self.finish_reason, "tool_calls": calls}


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
        {"finish_reason": ..., "tool_calls": [...]}   # 流结束时产出一次

    stop_event 被 set 后尽快停止（可能带 requests.exceptions 的
    "chunked encoding" 噪音异常，调用方按中断处理即可）。
    payload 可带 "tools"（OpenAI function calling 工具定义）。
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
    try:
        resp = requests.post(url, headers=headers, json=body, stream=True,
                             timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    except requests.exceptions.Timeout:
        raise ChatError("连接超时了，检查一下网络或 API 地址")
    except requests.exceptions.ConnectionError as e:
        raise ChatError("连不上服务器：%s" % (e.__str__() or "网络错误"))
    except requests.exceptions.RequestException as e:
        raise ChatError("网络异常：%s" % e)

    acc = _RoundState()
    with resp:
        if resp.status_code != 200:
            try:
                text = resp.text
            except Exception:
                text = ""
            raise ChatError(error_message(resp, resp.status_code, text))

        buf = b""
        for chunk in resp.iter_content(chunk_size=None):
            if stop_event.is_set():
                return
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line_b, buf = buf.split(b"\n", 1)
                piece = _handle_line(line_b, acc)
                if piece is _STOP:
                    if not stop_event.is_set():
                        yield acc.finish_event()
                    return
                if piece:
                    yield {"text": piece}
        if buf.strip() and not stop_event.is_set():
            piece = _handle_line(buf, acc)
            if piece is _STOP:
                yield acc.finish_event()
                return
            if piece:
                yield {"text": piece}
        if not stop_event.is_set():
            yield acc.finish_event()


_STOP = object()


def _handle_line(line_b, acc):
    line = line_b.decode("utf-8", errors="replace").strip()
    if not line:
        return ""
    if not line.startswith("data:"):
        # 不是 SSE 格式（比如代理返回了 HTML 错误页 / 纯文本）→ 当错误冒出来
        raise ChatError("服务返回的不是流式数据：%s" % line[:120])
    payload = line[5:].strip()
    if payload == "[DONE]":
        return _STOP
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
    """组装 system prompt：底座身份 + 人设卡 + 扮演规则 + 能力层。

    底座（你是奶龙）与能力边界固定不可改；用户在「奶龙的智能大脑」里
    编辑的 persona_prompt 是完整角色卡（身份/性格/口吻），奶龙会完全
    扮演这个角色，同时保持 AI 助手的回答质量。
    """
    from . import ai_config
    parts = [ai_config.FIXED_IDENTITY]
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
    """免费兜底：抓 cn.bing.com 搜索页，只拿得到标题和链接（无摘要）。"""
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
    items = []
    for m in re.finditer(r'<h2><a[^>]+href="(http[^"]+)"[^>]*>(.*?)</a></h2>',
                         text):
        url = m.group(1)
        title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
        if "bing.com/ck" in url:      # 跳转链接解包
            um = re.search(r"uddg=([^&]+)", url) or re.search(r"[?&]u=([^&]+)", url)
            if um:
                url = unquote(um.group(1))
        if not title:
            continue
        items.append({"title": title, "url": url, "snippet": ""})
        if len(items) >= max_results:
            break
    return _format_results(items)


# 提供给模型的联网搜索工具（OpenAI function calling 格式）。
# 模型自己决定：要不要搜、用什么关键词搜、要不要换关键词再搜一次。
WEB_SEARCH_TOOLS = [{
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
}]

MAX_SEARCH_ROUNDS = 3   # 一次回复里模型最多自主搜索的轮数（防死循环）


class ChatClient(QThread):
    """一次对话请求 = 一个线程。发新的之前先 cancel() 旧的。

    user_text: 纯文本，或带图片时传 OpenAI vision 格式的 content 数组：
        [{"type": "text", "text": "..."},
         {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}]
    （用 build_image_content() 构造，history 里也存同样结构。）
    """

    sig_delta = pyqtSignal(str)     # 增量文本
    sig_done = pyqtSignal(str)      # 完整回复
    sig_failed = pyqtSignal(str)    # 错误信息（人话）

    def __init__(self, config, history, user_text, parent=None):
        super().__init__(parent)
        messages = []
        # system prompt：固定身份（奶龙）+ 用户风格 + 能力层
        messages.append({"role": "system", "content": build_system_prompt(config)})
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})
        self._payload = {"config": dict(config), "messages": messages}
        self._stop = threading.Event()

    def _exec_tool(self, tool_call):
        """执行模型发起的一次工具调用，返回给模型看的文本结果。

        永不抛异常：搜索失败也转成文字反馈，让模型自己降级回答。
        """
        fn = tool_call.get("function") or {}
        name = fn.get("name") or ""
        try:
            args = json.loads(fn.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except ValueError:
            args = {}
        query = str(args.get("query") or "").strip()
        if name != "web_search" or not query:
            return "工具调用参数无效，请直接凭已有知识回答。"
        try:
            result = web_search(query, self._payload["config"])
        except ChatError as e:
            return "搜索失败（%s）。请凭已有知识回答，并注明信息可能过时。" % e
        except Exception as e:
            return "搜索失败（%s）。请凭已有知识回答，并注明信息可能过时。" % e
        if not result:
            return "没有搜到相关结果。可以换个关键词再试一次，或凭已有知识回答。"
        return "【%s 的网络搜索结果】\n%s" % (time.strftime("%Y-%m-%d"), result)

    def run(self):
        cfg = self._payload["config"]
        messages = list(self._payload["messages"])
        use_tools = bool(cfg.get("web_search", True))
        searches = 0
        chunks = []
        try:
            while True:
                payload = {"config": cfg, "messages": messages}
                if use_tools and searches < MAX_SEARCH_ROUNDS:
                    payload["tools"] = WEB_SEARCH_TOOLS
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
                        elif "tool_calls" in ev:
                            tool_calls = ev["tool_calls"]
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
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": self._exec_tool(tc),
                    })
        except ChatError as e:
            if not self._stop.is_set():
                self.sig_failed.emit(str(e))
            return
        except Exception as e:                     # 兜底：任何库层异常
            if not self._stop.is_set():
                self.sig_failed.emit("网络异常：%s" % e)
            return
        if not self._stop.is_set():
            self.sig_done.emit("".join(chunks))

    def cancel(self):
        self._stop.set()
