import base64
import json
import time
from pathlib import Path


try:
    import requests
except ImportError:
    requests = None


MAX_IMAGES_BYTES = 20 * 1048576
CONNECT_TIMEOUT = 15
READ_TIMEOUT = 60
RETRY_BACKOFF_SECONDS = 0.8

_OPTIONAL_BODY_KEYS = ("reasoning_effort", "tools")

NO_PROXY = {"http": None, "https": None}


def request_with_fallback(rq, method, url, *args, **kwargs):
    fn = getattr(rq, method)
    try:
        return fn(url, *args, **kwargs)
    except getattr(rq, "exceptions", rq).ConnectionError:
        pass
    kwargs["proxies"] = NO_PROXY
    return fn(url, *args, **kwargs)


def _int_cfg(cfg, key, fallback, minimum):
    try:
        return max(minimum, int(cfg.get(key, fallback)))
    except (TypeError, ValueError):
        return fallback


class ChatError(Exception):
    pass


def normalize_base(api_base):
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


_THINK_OPEN = "\x3cthink\x3e"
_THINK_CLOSE = "\x3c/think\x3e"


def _partial_suffix_len(buf, tag):
    top = min(len(buf), len(tag) - 1)
    for n in range(top, 0, -1):
        if tag.startswith(buf[-n:]):
            return n
    return 0


def _strip_think(chunk, in_think):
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
                if buf.startswith("\n"):
                    buf = buf[1:]
                    just_closed = False
                continue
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
            hold = _partial_suffix_len(buf, _THINK_OPEN)
            out_text.append(buf[:len(buf) - hold])
            buf = buf[len(buf) - hold:]
            break
    return "".join(out_text), "".join(out_think), in_think, buf, just_closed


class _RoundState:

    def __init__(self):
        self.finish_reason = None
        self.usage = None
        self._tool_calls = {}
        self._think_open = False
        self._think_pending = ""
        self._think_just_closed = False

    def feed_payload(self, payload):
        try:
            obj = json.loads(payload)
        except ValueError:
            raise ChatError("服务返回了无法解析的数据")
        if not isinstance(obj, dict):
            return "", ""
        usage = obj.get("usage")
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
        reasoning = ""
        for k in ("reasoning_content", "reasoning"):
            v = delta.get(k)
            if isinstance(v, str) and v:
                reasoning += v
        text = delta.get("content")
        if not isinstance(text, str):
            text = choice.get("text")
        if not isinstance(text, str):
            text = ""
        if text:
            text = self._think_pending + text
            self._think_pending = ""
            if self._think_just_closed and text.startswith("\n"):
                text = text[1:]
            visible, think, self._think_open, self._think_pending, \
                just_closed = _strip_think(text, self._think_open)
            self._think_just_closed = just_closed
            if think:
                reasoning += think
            text = visible
        return text, reasoning

    def finish_event(self):
        calls = [self._tool_calls[i] for i in sorted(self._tool_calls)]
        for n, tc in enumerate(calls):
            if not tc.get("id"):
                tc["id"] = "call_%d" % n
        return {"finish_reason": self.finish_reason, "tool_calls": calls,
                "usage": self.usage}

    def drain_think_pending(self):
        pending, self._think_pending = self._think_pending, ""
        if self._think_open:
            self._think_open = False
            return "", pending
        return pending, ""


def _finish_events(acc):
    text, reasoning = acc.drain_think_pending()
    if reasoning:
        yield {"reasoning": reasoning}
    if text:
        yield {"text": text}
    yield acc.finish_event()


def _merge_usage(acc, usage):
    if not isinstance(usage, dict):
        return acc
    acc = dict(acc or {})
    for k in ("prompt_tokens", "completion_tokens", "total_tokens"):
        v = usage.get(k)
        if isinstance(v, (int, float)):
            acc[k] = int(acc.get(k, 0)) + int(v)
    return acc


def _safe_temperature(raw, model=""):
    try:
        t = float(raw)
    except (TypeError, ValueError):
        return 0.8
    if t != t:
        return 0.8
    return max(0.0, min(t, 1.0))


def _stream(payload, stop_event):
    for ev in _stream_round(payload, stop_event):
        if ev.get("text"):
            yield ev["text"]


def _stream_round(payload, stop_event):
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
        "max_tokens": _int_cfg(cfg, "max_tokens", 8192, 1),
    }
    effort = str(cfg.get("reasoning_effort", "none") or "").strip()
    if effort and not payload.get("drop_reasoning_effort"):
        body["reasoning_effort"] = effort
    if payload.get("tools"):
        body["tools"] = payload["tools"]
    _PLAN = (None, None, NO_PROXY)
    step = 0
    retried_same = False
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
            if step < len(_PLAN) - 1 and not stop_event.is_set():
                step += 1
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            hint = ("（绕过代理直连也失败：检查网络，或代理软件是否"
                    "拦了该站点）" if proxies is not None else "")
            raise ChatError("连不上服务器：%s%s"
                            % (e.__str__() or "网络错误", hint))
        except rq.exceptions.Timeout:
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
                        continue
                raise ChatError(error_message(resp, resp.status_code, text))

            buf = b""
            got_data = False
            done = False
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
            if (abort is not None and got_data and not done
                    and acc.finish_reason is None
                    and not stop_event.is_set()):
                abort["mid_stream_abort"] = True
            if not stop_event.is_set():
                yield from _finish_events(acc)
            return


_STOP = object()


def _handle_line(line_b, acc):
    line = line_b.decode("utf-8", errors="replace").strip()
    if not line:
        return "", ""
    if not line.startswith("data:"):
        if line.startswith((":", "event:", "id:", "retry:")):
            return "", ""
        raise ChatError("服务返回的不是流式数据：%s" % line[:120])
    payload = line[5:].strip()
    if payload == "[DONE]":
        return _STOP, ""
    return acc.feed_payload(payload)


def build_image_content(text, image_paths):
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
