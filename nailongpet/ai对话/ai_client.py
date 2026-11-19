"""AI 对话客户端：OpenAI 兼容 /chat/completions 接口 + SSE 流式输出。

对外：
    client = ChatClient(cfg, history, user_text)
    client.sig_delta.connect(...)   # 每收到一小段文字
    client.sig_done.connect(...)    # 正常结束（完整文本）
    client.sig_failed.connect(...)  # 出错（人话错误信息）
    client.cancel()                 # 停止本次回复

底层 _stream() 是纯生成器，脱离 Qt 也能单测。
"""
import json
import threading

from PyQt5.QtCore import QThread, pyqtSignal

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


def parse_sse_payload(payload):
    """解析一条 SSE data JSON，返回增量文本；没有增量返回 ''。"""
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
    delta = choice.get("delta") or {}
    text = delta.get("content")
    if not isinstance(text, str):
        text = choice.get("text")       # 兼容老式补全接口
    if not isinstance(text, str):
        text = delta.get("reasoning_content") if isinstance(delta, dict) else None
    return text if isinstance(text, str) else ""


def _stream(payload, stop_event):
    """发起流式请求并逐段产出文本。纯生成器：可独立测试。

    stop_event 被 set 后尽快停止（可能带 requests.exceptions 的
    "chunked encoding" 噪音异常，调用方按中断处理即可）。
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
        "temperature": float(cfg.get("temperature", 0.8)),
        "max_tokens": int(cfg.get("max_tokens", 1024)),
    }
    try:
        resp = requests.post(url, headers=headers, json=body, stream=True,
                             timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    except requests.exceptions.Timeout:
        raise ChatError("连接超时了，检查一下网络或 API 地址")
    except requests.exceptions.ConnectionError as e:
        raise ChatError("连不上服务器：%s" % (e.__str__() or "网络错误"))
    except requests.exceptions.RequestException as e:
        raise ChatError("网络异常：%s" % e)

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
                piece = _handle_line(line_b, stop_event)
                if piece is _STOP:
                    return
                if piece:
                    yield piece
        if buf.strip() and not stop_event.is_set():
            piece = _handle_line(buf, stop_event)
            if piece and piece is not _STOP:
                yield piece


_STOP = object()


def _handle_line(line_b, stop_event):
    line = line_b.decode("utf-8", errors="replace").strip()
    if not line:
        return ""
    if not line.startswith("data:"):
        # 不是 SSE 格式（比如代理返回了 HTML 错误页 / 纯文本）→ 当错误冒出来
        raise ChatError("服务返回的不是流式数据：%s" % line[:120])
    payload = line[5:].strip()
    if payload == "[DONE]":
        return _STOP
    return parse_sse_payload(payload)


class ChatClient(QThread):
    """一次对话请求 = 一个线程。发新的之前先 cancel() 旧的。"""

    sig_delta = pyqtSignal(str)     # 增量文本
    sig_done = pyqtSignal(str)      # 完整回复
    sig_failed = pyqtSignal(str)    # 错误信息（人话）

    def __init__(self, config, history, user_text, context=None, parent=None):
        super().__init__(parent)
        messages = []
        system_prompt = str(config.get("system_prompt") or "").strip()
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if context:
            messages.append({"role": "system", "content": context})
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})
        self._payload = {"config": dict(config), "messages": messages}
        self._stop = threading.Event()

    def run(self):
        chunks = []
        try:
            for piece in _stream(self._payload, self._stop):
                if self._stop.is_set():
                    return
                chunks.append(piece)
                self.sig_delta.emit(piece)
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
