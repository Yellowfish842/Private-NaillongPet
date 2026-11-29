"""LaTeX 公式渲染：MathJax 3 (tex-svg) -> 自包含 SVG -> QSvgRenderer 高清位图。

架构（参考 VNote 的隐藏 WebEngine 预渲染模式与《终端大模型 LaTeX 低延迟渲染技术方案》）：
- 隐藏 QWebEngineView 加载本地 MathJax 3（web/mathjax/tex-svg.js，离线无网络依赖）；
- JS 侧 tex2svgPromise 渲染出**自包含 SVG**（fontCache:'none'，字形全部内嵌为
  path，无字体/外部引用），结果经 __texResults 表由 Python 轮询取回
  （Qt 的 runJavaScript 不支持 Promise 返回值）；
- Python 侧 QSvgRenderer 按屏幕 DPI 自适应超采样渲染成透明 PNG
  （Retina 5x，修复高清屏上公式边缘发虚），按显示尺寸插入聊天文档；
- 同一公式的渲染结果做 LRU 缓存（键含公式、颜色、显示模式与版本）；
- MathJax 对非法 TeX 会输出 merror 而非 reject，JS 侧检测后转为失败，
  调用方回退显示原始 LaTeX，绝不丢内容。

覆盖面为完整 LaTeX 数学（矩阵/cases/aligned/中文 \\text 等均支持），
单公式渲染 p50 约 6-30ms，同步调用即可，无需预热队列。

注意：render_png 需在主线程调用（内部 QEventLoop 排除用户输入，
等待期间界面保持响应且不会被点击重入）。
"""
import hashlib
import json
import threading
from collections import OrderedDict
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent / "web" / "mathjax"
SHELL_PATH = WEB_DIR / "shell.html"

# PyQt5 要求 QtWebEngineWidgets 在 QApplication 实例创建之前导入，
# 因此这里必须在模块顶层导入（本模块被 chat_window 顶层 import，
# 早于任何 QApplication 实例化），不能推迟到渲染器构造时。
try:
    from PyQt5.QtWebEngineWidgets import QWebEngineView  # noqa: F401
    _QTWEBENGINE = True
except Exception:
    _QTWEBENGINE = False

RENDER_VERSION = 3
COLOR_ASSISTANT = "#4a3b22"   # 助手气泡文字色（深咖）
COLOR_USER = "#6b4a00"        # 用户气泡文字色（深金褐）

# 显示尺寸：1ex 的像素数。MathJax 公式主字号 ≈ ex_px / 0.5(exFactor)。
# 正文 13px，行内公式主字号约 15px、块级约 17px（修复“公式字太小”）。
EX_PX_INLINE = 7.6
EX_PX_BLOCK = 8.6
# 位图超采样：随屏幕 devicePixelRatio 自适应（见 _png_scale）。
PNG_SCALE_MIN = 4              # 1x 屏也提到 4x，改善抗锯齿
PNG_SCALE_MAX = 6              # 上限防内存失控（LRU 缓存里存的是位图）

RENDER_TIMEOUT_MS = 8000

# 行内公式内容长度上限（防病态输出）
MAX_INLINE_CHARS = 400
MAX_BLOCK_CHARS = 4000

_cache = OrderedDict()        # key -> (png_bytes, w, h) | None
_cache_lock = threading.Lock()
CACHE_MAX = 256               # 条数上限（防键无限增长）
# 字节预算：大公式 5x 超采样位图单张可达数十 MB，只按条数驱逐时
# 256 条可堆到数 GB（真机死机实证）——按实际 PNG 字节数双保险驱逐。
CACHE_MAX_BYTES = 192 * 1048576
_cache_bytes = 0

_webengine_ok = None          # None=未检测
_renderer = None              # 懒初始化单例


# ---------------- 增量安全切分：文本 / 行内公式 / 块级公式 ----------------

def split_math(text):
    """把文本切分为 [(kind, content), ...]。

    kind: "text" 普通文本（原文，由调用方转义）/ "inline" 行内公式 /
    "block" 块级公式（content 为去掉界定符的 LaTeX）。

    规则：
    - 支持 $...$、$$...$$、\\(...\\)、\\[...\\]；
    - 代码围栏 ``` 与行内代码 `...` 内部不做公式识别；
    - \\$ 转义为字面美元符；单个 $ 后接纯数字/标点视为货币而非公式；
    - 未闭合公式整体按普通文本保留（流式期间天然如此）；
    - 行内公式不跨行；块级公式可跨行且受长度上限保护。
    """
    segments = []
    buf = []

    def flush():
        if buf:
            segments.append(("text", "".join(buf)))
            del buf[:]

    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        # 代码围栏：整体按文本保留（含围栏本身）
        if text.startswith("```", i):
            end = text.find("```", i + 3)
            if end == -1:
                buf.append(text[i:])
                i = n
            else:
                buf.append(text[i:end + 3])
                i = end + 3
            continue
        # 行内代码：成对反引号整体保留
        if ch == "`":
            end = text.find("`", i + 1)
            if end == -1:
                buf.append(text[i:])
                i = n
            else:
                buf.append(text[i:end + 1])
                i = end + 1
            continue
        # 反斜杠：转义与 \( \[ 分隔符
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "$":                     # \$ -> 字面 $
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
                buf.append(text[i:i + 2])      # \) \] 等按原文保留
                i += 2
                continue
            buf.append("\\")                   # 普通反斜杠按原文
            i += 1
            continue
        # $$ 块级公式（可跨行）
        if text.startswith("$$", i):
            j = text.find("$$", i + 2)
            if j != -1 and j - i - 2 <= MAX_BLOCK_CHARS:
                flush()
                segments.append(("block", text[i + 2:j]))
                i = j + 2
                continue
            buf.append("$$")                   # 未闭合 -> 原文
            i += 2
            continue
        # $ 行内公式（不跨行）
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
    """单个 $ 的歧义消解：过滤货币等非公式写法。"""
    stripped = content.strip()
    if not stripped:
        return False
    if stripped != content:                    # $ x $ / $x $ 这类带空格的按文本
        return False
    probe = stripped.lstrip("+-").rstrip("%′″°")
    if probe and all(c.isdigit() or c in ",." for c in probe):
        return False
    return True


# ---------------- MathJax 离屏渲染器 ----------------

def available():
    """渲染引擎是否可用（PyQt5 WebEngine + 本地 MathJax 资源）。"""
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
    """隐藏 QWebEngineView 中的 MathJax 渲染服务（主线程专用、串行使用）。"""

    def __init__(self):
        from PyQt5.QtCore import QEventLoop, QTimer, QUrl
        view = QWebEngineView()
        view.hide()                    # VNote 同款：隐藏页仅做离屏渲染
        try:
            view.setEnabled(False)     # 防止抢焦点/接收输入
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
        # 兜底：MathJax 初始化（tex-svg.js 加载 + startup）通常 < 1s
        QTimer.singleShot(5000, loop.quit)
        loop.exec(QEventLoop.ExcludeUserInputEvents)

    def render(self, latex, display, color, timeout_ms=RENDER_TIMEOUT_MS):
        """同步渲染单个公式，返回结果 dict 或 None（超时/页面异常）。

        重入守卫：render 内部跑嵌套事件循环（loop.exec），期间定时器/
        网络信号仍会派发——若再次进入 render，JS 侧固定结果槽 'r0'
        会被覆盖、前一次永不到达，每次等满超时，层层嵌套直至把
        UI 线程压垮（真机内存暴涨死机的根因之一）。busy 时直接返回
        None，调用方回退显示原始 LaTeX，绝不嵌套。
        """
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
    """位图超采样倍率：跟随屏幕 devicePixelRatio。

    Retina（dpr=2）→ 5x 采样，位图在 2x 物理像素下仍有 2.5 倍冗余，
    边缘锐利（旧固定 3x 在 2x 屏只有 1.5 倍，肉眼可见发虚）。
    """
    try:
        from PyQt5.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen is not None else 1.0
    except Exception:
        dpr = 1.0
    scale = int(round(2.5 * max(1.0, float(dpr))))
    return max(PNG_SCALE_MIN, min(PNG_SCALE_MAX, scale))


def _svg_to_png(res, ex_px):
    """SVG 结果 -> (png_bytes, 显示宽, 显示高)。失败返回 None。"""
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
    # QImage.save 只接受 QIODevice（PyQt5 不接受 io.BytesIO），必须用 QBuffer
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
    """渲染公式，返回 (png_bytes, display_w, display_h)；失败返回 None。

    同步、仅限主线程；结果 LRU 缓存。png 为 _png_scale() 倍超采样位图
    （随屏幕 DPI 自适应），调用方按 display_w/h 缩小显示。
    """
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


def prewarm(text, color=COLOR_ASSISTANT, limit=8):
    """批量渲染文本中“已闭合”的未缓存公式（单公式仅数毫秒，通常一次做完）。"""
    if not available():
        return 0
    rendered = 0
    for kind, content in split_math(text or ""):
        if kind == "text":
            continue
        with _cache_lock:
            hit = cache_key(content, kind == "block", color) in _cache
        if hit:
            continue
        render_png(content, color=color, display=(kind == "block"))
        rendered += 1
        if rendered >= limit:
            break
    return rendered
