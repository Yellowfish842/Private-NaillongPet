"""方案七：本地 Mock LLM（OpenAI 兼容流式端点）——AI 对话的测试基建。

用 http.server 在 127.0.0.1 随机端口起一个真 HTTP 服务，按脚本回放
SSE 流。ChatClient 走真实 requests + SSE 解析 + QThread 全链路，
只有"模型"是假的——此前缺这层，任何流式改动都无法回归验证。

用法：
    srv = MockLLM(script=[sse_chunk("你好"), sse_chunk("！"), sse_done()])
    srv.start()
    cfg = srv.config           # api_base 指向 mock，直接喂 ChatClient
    ... assert srv.requests    # 记录每轮收到的请求 payload（可断言）
    srv.stop()

脚本形态（每轮 POST 消费一段"回合脚本"，多回合 = 多轮工具调用）：
    MockLLM(script=[...])            单回合
    MockLLM(rounds=[r1, r2, ...])    多回合；回合按请求顺序依次消费
回合脚本元素：
    "data: {...}" / sse_* 生成的字符串 → 原样发送为一行 SSE（\\n\\n 结尾）
    {"sleep": 0.2}                     → 发送前暂停（测超时/合批）
    {"drop_after": 2}                  → 发完 2 行后直接断开（半途断流）
    {"raw": "<html>..."}               → 200 + 非 SSE 响应体（网关错误页）
    {"status": 401, "body": "..."}     → 该回合直接回 HTTP 错误
    {"comments": True}                 → 在 data 行间夹 SSE 注释/字段行
构造器级参数（作用于所有回合）：
    MockLLM(status=401, body='...')    → 全局错误响应
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


# ---------------- SSE 行构造器 ----------------

def sse_chunk(content=None, reasoning=None, tool_calls=None,
              finish_reason=None, usage=None, include_role=False):
    """一条 chat.completion.chunk 的 SSE data 行。"""
    delta = {}
    if include_role:
        delta["role"] = "assistant"
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    if content is not None:
        delta["content"] = content
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    obj = {"id": "chatcmpl-mock", "object": "chat.completion.chunk",
           "created": 1700000000, "model": "mock-model",
           "choices": [{"index": 0, "delta": delta,
                        "finish_reason": finish_reason}]}
    if usage is not None:
        obj["usage"] = usage
    return "data: %s" % json.dumps(obj, ensure_ascii=False)


def sse_done():
    return "data: [DONE]"


def tool_call_fragment(index=0, tid="call_1", name=None, args=""):
    """工具调用 delta 碎片（首片段带 id/name，后续只带 arguments）。"""
    frag = {"index": index, "type": "function",
            "function": {"arguments": args}}
    if tid is not None:
        frag["id"] = tid
    if name is not None:
        frag["function"]["name"] = name
    return sse_chunk(tool_calls=[frag])


def tool_call_round(index=0, tid="call_1", name="web_search",
                    args='{"query": "今天天气"}'):
    """一段完整的工具调用回合脚本：碎片流 + finish + [DONE]。"""
    return [
        sse_chunk(reasoning="用户问天气，我需要先搜索。"),
        tool_call_fragment(index=index, tid=tid, name=name, args=args),
        sse_chunk(finish_reason="tool_calls"),
        sse_done(),
    ]


def text_round(*pieces, reasoning=None):
    """一段纯文本回答回合脚本（可选前置思考流）。"""
    lines = []
    if reasoning:
        lines.append(sse_chunk(reasoning=reasoning))
    for p in pieces:
        lines.append(sse_chunk(p))
    lines.append(sse_chunk(finish_reason="stop",
                           usage={"prompt_tokens": 10,
                                  "completion_tokens": 5,
                                  "total_tokens": 15}))
    lines.append(sse_done())
    return lines


# ---------------- Mock 服务器 ----------------

class MockLLM:
    """可编程的多回合 SSE mock。start() 后 config 可直接喂 ChatClient。"""

    def __init__(self, script=None, rounds=None, status=200, body=None):
        self.rounds = list(rounds) if rounds is not None else [list(script or [])]
        self.status = int(status)
        self.body = body
        self.requests = []          # 每轮收到的 JSON payload（断言用）
        self.server = None
        self.thread = None
        self.port = 0
        self._lock = threading.Lock()
        self.config = None

    # -- 生命周期 --
    def start(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):      # 静默：测试输出不被刷屏
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    payload = json.loads(raw)
                except ValueError:
                    payload = {"_raw": raw.decode("utf-8", "replace")}
                with outer._lock:
                    outer.requests.append(payload)
                    idx = len(outer.requests) - 1
                    spec = (outer.rounds[idx]
                            if idx < len(outer.rounds) else [])
                # 回合级错误覆盖全局 status
                if isinstance(spec, dict) and spec.get("status"):
                    self._send_error(spec["status"],
                                     spec.get("body") or outer.body)
                    return
                if outer.status != 200:
                    self._send_error(outer.status, outer.body)
                    return
                if isinstance(spec, dict) and spec.get("raw") is not None:
                    self._send_body(200, spec["raw"].encode("utf-8"),
                                    "text/html; charset=utf-8")
                    return
                if isinstance(spec, dict):
                    spec = spec.get("lines") or []
                self._send_sse(spec)

            def _send_error(self, status, body):
                data = (body or '{"error": {"message": "mock error", '
                        '"type": "mock_error"}}').encode("utf-8")
                self.send_response(int(status))
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_body(self, status, data, ctype):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _send_sse(self, spec):
                import time as _t
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                # 真实 LLM 服务都用 chunked 流式：逐块框架让客户端
                # iter_content 即时 yield（无框架时 urllib3 会缓冲到
                # EOF 一次性返回，流中态断言就全失效了）
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()

                def _chunk(data):
                    self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
                    self.wfile.flush()

                # 按 spec 顺序逐项解释：sleep 在「已发的行」与「未发的
                # 行」之间真实生效（可断言流中态），注释行在所处位置
                # 发行，drop_after 记录后对后续行生效
                sent = 0
                drop_after = None
                for item in spec:
                    if isinstance(item, dict):
                        if "sleep" in item:
                            _t.sleep(float(item["sleep"]))
                        elif "drop_after" in item:
                            drop_after = int(item["drop_after"])
                        elif item.get("comments"):
                            for c in (": keep-alive ping", "event: ping",
                                      "id: 1"):
                                _chunk((c + "\n\n").encode("utf-8"))
                        continue
                    if drop_after is not None and sent >= drop_after:
                        # 半途断流：不发 [DONE]、不发终止块，直接断开
                        self.close_connection = True
                        return
                    _chunk((item + "\n\n").encode("utf-8"))
                    sent += 1
                _chunk(b"")     # chunked 终止块
                self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.config = {
            "api_key": "sk-mock",
            "api_base": "http://127.0.0.1:%d" % self.port,
            "model": "mock-model",
            "temperature": 0.7,
            "max_tokens": 1024,
            "web_search": True,
        }
        return self

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # -- 断言辅助 --
    def round_payload(self, n):
        """第 n 轮（0 起）请求的 messages（缺回合时返回 None）。"""
        if n < len(self.requests):
            return self.requests[n].get("messages")
        return None
