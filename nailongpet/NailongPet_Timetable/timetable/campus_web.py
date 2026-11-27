"""点「同步 i 西湖课程」后弹出来的那个网页。

流程：面板起一个**只绑 127.0.0.1** 的小服务 → 用默认浏览器打开
``http://127.0.0.1:<随机端口>/<一次性 token>/`` → 你在网页上填学号 + 密码 →
网页背后直接调 ``westlake_survival`` 登录并取课表 → 页面告诉你结果，
面板拿到结果后顺手刷新。

为什么用网页而不是 Qt 对话框：

* 密码只经过浏览器 → 本机回环 → ``westlake_survival`` 的内存凭据，
  我们自己的代码不写盘、不记日志；
* 统一身份认证以后要是加了验证码 / 二次验证，网页这条路能跟着变，
  而嵌入式浏览器里做不了这些；
* 顺手能在手机上填（同一台机器的浏览器）。

安全约定：

* 只绑 ``127.0.0.1``，别的机器连不上；
* 每次启动一个随机 token，只有带着 token 的路径才应答，别的一律 404；
* 页面带 ``no-store``，不回显密码，日志里也不打表单内容。
"""
from __future__ import annotations

import html
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import campus

PAGE_STYLE = """
:root { color-scheme: light; }
body {
  margin: 0; padding: 40px 16px; background: #fffdf5; color: #3c321e;
  font-family: "Microsoft YaHei UI", "PingFang SC", system-ui, sans-serif;
}
.card {
  max-width: 460px; margin: 0 auto; background: #fff; border: 1px solid #f0dfa6;
  border-radius: 16px; padding: 26px 28px 22px; box-shadow: 0 10px 30px rgba(180,150,60,.12);
}
h1 { font-size: 20px; margin: 0 0 6px; }
p.hint { margin: 0 0 18px; font-size: 13px; color: #8a7a52; line-height: 1.6; }
label { display: block; font-size: 13px; margin: 14px 0 6px; color: #6b5d3a; }
input[type=text], input[type=password] {
  width: 100%; box-sizing: border-box; padding: 10px 12px; font-size: 15px;
  border: 1px solid #e6d6a4; border-radius: 10px; background: #fffef9;
}
input[type=text]:focus, input[type=password]:focus { outline: 2px solid #ffe9a8; border-color: #e2c46a; }
.row { display: flex; gap: 10px; align-items: center; margin-top: 16px; font-size: 13px; color: #6b5d3a; }
button {
  margin-top: 22px; width: 100%; padding: 11px 14px; font-size: 15px; font-weight: 600;
  color: #4a3a10; background: #ffe08a; border: 1px solid #e9c257; border-radius: 11px; cursor: pointer;
}
button:hover { background: #ffd970; }
button.ghost { background: #fff; font-weight: 500; margin-top: 10px; }
.note { margin-top: 18px; font-size: 12px; color: #a08d5c; line-height: 1.6; }
.ok { color: #2f7d32; }
.bad { color: #b3352c; }
code { background: #fbf4dc; padding: 1px 5px; border-radius: 5px; }
"""


def _page(title: str, body: str) -> bytes:
    head = (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>" + html.escape(title) + "</title><style>" + PAGE_STYLE + "</style>"
        "</head><body>"
    )
    return (head + body + "</body></html>").encode("utf-8")


def render_form(token: str, prefill: str = "", has_saved: bool = False,
                error: str = "") -> bytes:
    """登录页。``prefill`` 只填学号，密码永远留空。"""
    error_html = ("<p class=\"hint bad\">{0}</p>".format(html.escape(error))
                  if error else "")
    saved_html = ""
    if has_saved:
        saved_html = (
            "<form method=\"post\" action=\"/{0}/saved\">"
            "<button type=\"submit\" class=\"ghost\">用本机已保存的账号直接同步</button>"
            "</form>").format(token)
    body = """
<div class="card">
  <h1>同步 i 西湖课程</h1>
  <p class="hint">填一次学号和统一身份认证密码，奶龙就去 SIS 把课表拿回来。
  密码只用于这一次登录：不写日志、不存本项目的文件。</p>
  {error}
  <form method="post" action="/{token}/login" autocomplete="off">
    <label for="sid">学号 / 账号</label>
    <input id="sid" name="sid" type="text" value="{prefill}" autofocus>
    <label for="password">统一身份认证密码</label>
    <input id="password" name="password" type="password">
    <div class="row">
      <input id="remember" name="remember" type="checkbox" value="1">
      <label for="remember" style="margin:0">记住账号（存进 Windows 凭据管理器，下次不用再填）</label>
    </div>
    <button type="submit">登录并同步</button>
  </form>
  {saved}
  <p class="note">SIS / AMS 只在校园网或学校 VPN 内可达；连不上先开 VPN 再试。<br>
  同步会覆盖当前课表，导入前会自动备份一份。</p>
</div>
""".format(error=error_html, token=token, prefill=html.escape(prefill), saved=saved_html)
    return _page("同步 i 西湖课程", body)


def render_result(ok: bool, title: str, message: str, detail: str = "") -> bytes:
    body = """
<div class="card">
  <h1 class="{cls}">{title}</h1>
  <p class="hint">{message}</p>
  {detail}
  <p class="note">这个页面可以直接关掉，回到奶龙课表面板看结果。</p>
</div>
""".format(cls="ok" if ok else "bad", title=html.escape(title),
           message=html.escape(message),
           detail=("<pre style=\"white-space:pre-wrap;font-size:12px;color:#8a7a52\">{0}</pre>"
                   .format(html.escape(detail)) if detail else ""))
    return _page(title, body)


class CampusLoginServer(threading.Thread):
    """一次性的本机登录页。跑完（或取消）就 ``stop()``。

    结果放在 ``self.result``：成功是 :class:`campus.CampusResult`，
    失败是 :class:`Exception`；没填就是 ``None``。
    """

    def __init__(self, prefill: str = "", has_saved: bool = False,
                 worker=None):
        super().__init__(daemon=True)
        self.token = secrets.token_urlsafe(18)
        self.result = None
        self.error = ""
        self.finished = threading.Event()
        self._worker = worker or campus.sync_with_credentials
        self._prefill = prefill or ""
        self._has_saved = bool(has_saved)
        self._lock = threading.Lock()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.port = self.httpd.server_address[1]

    # ------------------------------------------------------------------
    @property
    def url(self) -> str:
        return "http://127.0.0.1:{0}/{1}/".format(self.port, self.token)

    def _path_ok(self, path: str) -> bool:
        return path.startswith("/{0}/".format(self.token))

    def _make_handler(self):
        owner = self
        prefill, has_saved = self._prefill, self._has_saved

        class Handler(BaseHTTPRequestHandler):
            server_version = "NailongTimetable/1.0"

            def _send(self, status: int, blob: bytes, content_type: str = "text/html"):
                self.send_response(status)
                self.send_header("Content-Type", content_type + "; charset=utf-8")
                self.send_header("Content-Length", str(len(blob)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(blob)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):                    # noqa: N802
                if not owner._path_ok(self.path):
                    self._send(404, b"not found", "text/plain")
                    return
                self._send(200, render_form(owner.token, prefill, has_saved))

            def do_POST(self):                   # noqa: N802
                if not owner._path_ok(self.path):
                    self._send(404, b"not found", "text/plain")
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length > 64 * 1024:           # 正常表单就几百字节
                    self._send(413, b"too large", "text/plain")
                    return
                raw = self.rfile.read(length).decode("utf-8", "replace")
                form = urllib.parse.parse_qs(raw, keep_blank_values=True)
                use_saved = self.path.rstrip("/").endswith("/saved")
                sid = (form.get("sid") or [""])[0].strip()
                password = (form.get("password") or [""])[0]
                remember = bool((form.get("remember") or [""])[0])
                ok, title, message, detail = owner._login(sid, password,
                                                          remember and not use_saved,
                                                          use_saved)
                self._send(200 if ok else 400, render_result(ok, title, message, detail))

            def log_message(self, *args):        # 不打日志：别把表单内容泄出去
                pass

        return Handler

    # ------------------------------------------------------------------
    def _login(self, sid: str, password: str, remember: bool,
               use_saved: bool) -> tuple[bool, str, str, str]:
        with self._lock:
            if self.finished.is_set():
                return False, "已经同步过了", "这次登录页只用一次，回面板再点一次按钮。", ""
            self.finished.set()
        try:
            result = self._worker(sid, password, remember=remember, use_saved=use_saved)
        except Exception as exc:                  # noqa: BLE001 - 页面要能显示任何错误
            self.result = exc
            message = str(exc).strip() or type(exc).__name__
            return False, "同步失败", message.splitlines()[0], "\n".join(message.splitlines()[1:])

        self.result = result
        try:
            campus.save_profile(campus.CampusProfile(source="survival", username=sid))
        except OSError:
            pass
        detail = "\n".join(result.notes)
        return True, "同步成功", result.summary(), detail

    # ------------------------------------------------------------------
    def run(self):
        try:
            self.httpd.serve_forever(poll_interval=0.2)
        finally:
            try:
                self.httpd.server_close()
            except OSError:
                pass

    def stop(self) -> None:
        self.finished.set()
        try:
            self.httpd.shutdown()
        except Exception:                         # noqa: BLE001 - 已经停了就算了
            pass
