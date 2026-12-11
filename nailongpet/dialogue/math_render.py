import hashlib
import json
import threading
from collections import OrderedDict
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent / "web" / "mathjax"
SHELL_PATH = WEB_DIR / "shell.html"

try:
    from PyQt5.QtWebEngineWidgets import QWebEngineView  # noqa: F401
    _QTWEBENGINE = True
except Exception:
    _QTWEBENGINE = False

RENDER_VERSION = 3
from ..colors import PALETTE
COLOR_ASSISTANT = PALETTE["ink"]
COLOR_USER = "#6b4a00"

EX_PX_INLINE = 7.6
EX_PX_BLOCK = 8.6
PNG_SCALE_MIN = 4
PNG_SCALE_MAX = 6

RENDER_TIMEOUT_MS = 8000

MAX_INLINE_CHARS = 400
MAX_BLOCK_CHARS = 4000

_cache = OrderedDict()
# 渲染在 QThread 里跑，主线程同时可能读缓存；锁只保护缓存字典的读写
# （不包住渲染本身，否则并发渲染会串行卡住聊天滚动）。
_cache_lock = threading.Lock()
CACHE_MAX = 256
CACHE_MAX_BYTES = 192 * 1048576
_cache_bytes = 0

_webengine_ok = None
_renderer = None


def split_math(text):
    segments = []
    buf = []

    def flush():
        if buf:
            segments.append(("text", "".join(buf)))
            del buf[:]

    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if text.startswith("```", i):
            end = text.find("```", i + 3)
            if end == -1:
                buf.append(text[i:])
                i = n
            else:
                buf.append(text[i:end + 3])
                i = end + 3
            continue
        if ch == "`":
            end = text.find("`", i + 1)
            if end == -1:
                buf.append(text[i:])
                i = n
            else:
                buf.append(text[i:end + 1])
                i = end + 1
            continue
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "$":
                buf.append("$")
                i += 2
                continue
            if nxt in "([{)]}":
                pair = text[i:i + 2]
                if pair in (r"\(", r"\["):
                    closer = r"\)" if pair == r"\(" else r"\]"
                    kind = "inline" if pair == r"\(" else "block"
                    j = text.find(closer, i + 2)
                    if j != -1 and j - i - 2 <= MAX_BLOCK_CHARS:
                        content = text[i + 2:j]
                        if kind == "inline" and ("\n" in content
                                                 or len(content) > MAX_INLINE_CHARS):
                            kind = None
                        if kind is not None:
                            flush()
                            segments.append((kind, content))
                            i = j + 2
                            continue
                buf.append(text[i:i + 2])
                i += 2
                continue
            buf.append("\\")
            i += 1
            continue
        if text.startswith("$$", i):
            j = text.find("$$", i + 2)
            if j != -1 and j - i - 2 <= MAX_BLOCK_CHARS:
                flush()
                segments.append(("block", text[i + 2:j]))
                i = j + 2
                continue
            buf.append("$$")
            i += 2
            continue
        if ch == "$":
            j = text.find("$", i + 1)
            if j != -1 and "\n" not in text[i + 1:j]:
                content = text[i + 1:j]
                if content and len(content) <= MAX_INLINE_CHARS \
                        and _looks_like_math(content):
                    flush()
                    segments.append(("inline", content))
                    i = j + 1
                    continue
            buf.append("$")
            i += 1
            continue
        buf.append(ch)
        i += 1
    flush()
    return segments


def _looks_like_math(content):
    stripped = content.strip()
    if not stripped:
        return False
    if stripped != content:
        return False
    probe = stripped.lstrip("+-").rstrip("%′″°")
    if probe and all(c.isdigit() or c in ",." for c in probe):
        return False
    return True


def available():
    global _webengine_ok
    if _webengine_ok is None:
        _webengine_ok = bool(
            _QTWEBENGINE
            and SHELL_PATH.is_file()
            and (WEB_DIR / "tex-svg.js").is_file())
    return _webengine_ok


def cache_key(latex, display, color):
    raw = "%s|%s|%s|%s" % (RENDER_VERSION, latex, display, color)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class _MathJaxRenderer:

    def __init__(self):
        from PyQt5.QtCore import QEventLoop, QTimer, QUrl
        view = QWebEngineView()
        view.hide()
        try:
            view.setEnabled(False)
        except Exception:
            pass
        self._QEventLoop = QEventLoop
        self._QTimer = QTimer
        self._view = view
        self._page = view.page()
        shell = SHELL_PATH.read_text(encoding="utf-8")
        loop = QEventLoop()
        view.loadFinished.connect(lambda ok: loop.quit())
        view.setHtml(shell, QUrl.fromLocalFile(str(WEB_DIR) + "/"))
        QTimer.singleShot(5000, loop.quit)
        loop.exec(QEventLoop.ExcludeUserInputEvents)

    def render(self, latex, display, color, timeout_ms=RENDER_TIMEOUT_MS):
        if getattr(self, "_busy", False):
            return None
        self._busy = True
        try:
            return self._render_locked(latex, display, color, timeout_ms)
        finally:
            self._busy = False

    def _render_locked(self, latex, display, color, timeout_ms):
        loop = self._QEventLoop()
        holder = {"res": None}
        state = {"tries": 0}

        def poll():

            def cb(res):
                if res is not None:
                    holder["res"] = res
                    loop.quit()
                else:
                    state["tries"] += 1
                    if state["tries"] * 25 >= timeout_ms:
                        loop.quit()
            self._page.runJavaScript("window.popTex('r0')", cb)

        self._page.runJavaScript(
            "window.startTex('r0', %s, %s, %s)" % (
                json.dumps(latex), "true" if display else "false",
                json.dumps(color)),
            lambda *_: poll())
        watchdog = self._QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(loop.quit)
        watchdog.start(timeout_ms + 1000)
        loop.exec(self._QEventLoop.ExcludeUserInputEvents)
        watchdog.stop()
        return holder["res"]


def _get_renderer():
    global _renderer
    if _renderer is None:
        if not available():
            return None
        try:
            _renderer = _MathJaxRenderer()
        except Exception:
            _renderer = None
    return _renderer


def _png_scale():
    try:
        from PyQt5.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen is not None else 1.0
    except Exception:
        dpr = 1.0
    scale = int(round(2.5 * max(1.0, float(dpr))))
    return max(PNG_SCALE_MIN, min(PNG_SCALE_MAX, scale))


def _svg_to_png(res, ex_px):
    from PyQt5.QtCore import Qt, QRectF, QBuffer
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer
    renderer = QSvgRenderer(res["svg"].encode("utf-8"))
    if not renderer.isValid():
        return None
    disp_w = max(1.0, res["wex"] * ex_px)
    disp_h = max(1.0, res["hex"] * ex_px)
    scale = _png_scale()
    w = max(1, round(disp_w * scale))
    h = max(1, round(disp_h * scale))
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter, QRectF(0, 0, w, h))
    painter.end()
    buf = QBuffer()
    buf.open(QBuffer.WriteOnly)
    try:
        if not img.save(buf, "PNG"):
            return None
        data = bytes(buf.data())
    finally:
        buf.close()
    return data, int(round(disp_w)), int(round(disp_h))


def render_png(latex, color=COLOR_ASSISTANT, display=False):
    global _cache_bytes
    latex = (latex or "").strip()
    if not latex:
        return None
    key = cache_key(latex, display, color)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    result = None
    renderer = _get_renderer()
    if renderer is not None:
        try:
            res = renderer.render(latex, display, color)
            if res and res.get("ok"):
                ex_px = EX_PX_BLOCK if display else EX_PX_INLINE
                result = _svg_to_png(res, ex_px)
        except Exception:
            result = None
    with _cache_lock:
        old = _cache.pop(key, None)
        if old is not None and old[0] is not None:
            _cache_bytes -= len(old[0])
        _cache[key] = result
        if result is not None:
            _cache_bytes += len(result[0])
        while len(_cache) > CACHE_MAX or (_cache_bytes > CACHE_MAX_BYTES
                                          and len(_cache) > 1):
            _, evicted = _cache.popitem(last=False)
            if evicted is not None and evicted[0] is not None:
                _cache_bytes -= len(evicted[0])
    return result
