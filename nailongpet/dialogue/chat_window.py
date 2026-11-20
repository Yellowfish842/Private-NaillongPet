"""奶龙 AI 对话窗口：聊天气泡界面 + 流式回复 + 本地历史记录。

对外：
    win = ChatWindow()
    win.show_chat()          # 打开/激活窗口（必要时自动加载已登录配置）

数据：
    历史存 ~/.config 或 ~/Library/Application Support/NailongPet/chat_history.json
    格式 [{"role": "...", "content": "..."}]；用户选择不记住时退出即清空。
"""
import json
import uuid
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QUrl
from PyQt5.QtGui import (
    QFont, QTextCursor, QImage, QPixmap, QTextDocument,
    QDragEnterEvent, QDropEvent,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QPlainTextEdit,
    QTextBrowser, QFileDialog, QMessageBox,
)

try:
    from .katex_view import KatexChatView
except ImportError:
    from katex_view import KatexChatView

try:
    from . import ai_config
    from .ai_client import ChatClient, build_image_content, ChatError
    from .ui_kit import apply_nailong_style, TitleBar
except ImportError:  # 被当成普通脚本运行
    import ai_config
    from ai_client import ChatClient, build_image_content, ChatError
    from ui_kit import apply_nailong_style, TitleBar

APP_NAME = ai_config.APP_NAME
HISTORY_LIMIT = 200            # 界面最多保留的消息条数
THINKING_TEXT = "奶龙思考中…"
MAX_IMAGES_PER_MSG = 4         # 单条消息最多几张图
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

# 历史文件位置（跟随配置目录）
_HISTORY_PATH = ai_config._config_dir() / "chat_history.json"


def _history_load():
    """读历史。带图消息只保留文字部分（图片不落盘，重启即丢，避免泄露）。"""
    try:
        data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            out = []
            for m in data:
                if not (isinstance(m, dict) and m.get("role")):
                    continue
                c = m.get("content")
                if isinstance(c, str):
                    out.append({"role": m["role"], "content": c})
                elif isinstance(c, list):
                    # vision 数组：抽回纯文本
                    text = "".join(p.get("text", "") for p in c
                                   if isinstance(p, dict) and p.get("type") == "text")
                    out.append({"role": m["role"], "content": text})
            return out[-HISTORY_LIMIT:]
    except Exception:
        pass
    return []


def _history_save(messages):
    """存历史。带图消息只存文字部分（base64 图片体积大且含隐私，不落盘）。"""
    plain = []
    for m in messages[-HISTORY_LIMIT:]:
        c = m.get("content")
        if isinstance(c, list):
            text = "".join(p.get("text", "") for p in c
                           if isinstance(p, dict) and p.get("type") == "text")
            plain.append({"role": m.get("role"), "content": text})
        else:
            plain.append({"role": m.get("role"), "content": c})
    _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _HISTORY_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(plain, ensure_ascii=False, indent=1),
        encoding="utf-8")
    temp_path.replace(_HISTORY_PATH)


def _history_clear():
    try:
        _HISTORY_PATH.unlink()
    except Exception:
        pass


def _flatten_for_model(msg):
    """把消息压成纯文本形式（发给模型的历史用）：vision 数组 -> 只留文字。"""
    c = msg.get("content")
    if isinstance(c, list):
        text = "".join(p.get("text", "") for p in c
                       if isinstance(p, dict) and p.get("type") == "text")
        return {"role": msg.get("role"), "content": text}
    return msg


# ================= 轻量 Markdown → HTML（渲染助手回复用） =================
# Qt 富文本支持的子集即可：表格/代码块/行内代码/标题/列表/引用/粗斜体/链接。
# 识别不了的内容按纯文本转义输出，保证信息不丢。

def _esc_html(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


_MATH_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ϵ", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "omicron": "ο", "pi": "π", "varpi": "ϖ", "rho": "ρ",
    "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
    "upsilon": "υ", "phi": "φ", "varphi": "ϕ", "chi": "χ",
    "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
    "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ",
    "Omega": "Ω", "int": "∫", "iint": "∬", "oint": "∮",
    "sum": "∑", "prod": "∏", "infty": "∞", "partial": "∂",
    "nabla": "∇", "times": "×", "cdot": "·", "pm": "±",
    "mp": "∓", "div": "÷", "le": "≤", "leq": "≤", "ge": "≥",
    "geq": "≥", "ne": "≠", "neq": "≠", "approx": "≈",
    "equiv": "≡", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃",
    "quad": "\u00a0\u00a0", "qquad": "\u00a0\u00a0\u00a0\u00a0",
    "gcd": "gcd", "log": "log", "ln": "ln", "sin": "sin",
    "cos": "cos", "tan": "tan", "lim": "lim", "max": "max",
    "min": "min", "mod": "mod",
}


def _math_html(source):
    """转换支持的 LaTeX 子集；无法完整解析时保留整段源码。"""
    import re

    class InvalidMath(ValueError):
        pass

    pos = 0
    size = len(source)

    def argument(depth):
        nonlocal pos
        while pos < size and source[pos].isspace():
            pos += 1
        if pos >= size:
            raise InvalidMath()
        if source[pos] == "{":
            pos += 1
            return expression(depth + 1, True)
        return atom(depth + 1)

    def atom(depth):
        nonlocal pos
        if depth > 64 or pos >= size:
            raise InvalidMath()
        char = source[pos]
        pos += 1
        if char == "{":
            return expression(depth + 1, True)
        if char in "}_^":
            raise InvalidMath()
        if char != "\\":
            return _esc_html(char)
        match = re.match(r"[A-Za-z]+|.", source[pos:])
        if not match:
            raise InvalidMath()
        command = match.group()
        pos += len(command)
        if command in _MATH_SYMBOLS:
            return _esc_html(_MATH_SYMBOLS[command])
        if command in ("frac", "dfrac", "tfrac"):
            numerator, denominator = argument(depth), argument(depth)
            # QTextDocument 不是浏览器：不要使用 display:block、border-top
            # 或 white-space:nowrap 伪造分式，它们会造成长公式溢出和左侧裁切。
            return ('<span style="font-size:0.82em; vertical-align:middle; '
                    'padding:0 2px;">%s&#8260;%s</span>') % (numerator, denominator)
        if command in ("binom", "dbinom", "tbinom"):
            top, bottom = argument(depth), argument(depth)
            return ('<span style="font-size:0.82em; vertical-align:middle; '
                    'padding:0 1px;">(%s,%s)</span>') % (top, bottom)
        if command == "sqrt":
            if pos < size and source[pos] == "[":
                end = source.find("]", pos + 1)
                if end < 0:
                    raise InvalidMath()
                index = _math_html(source[pos + 1:end])
                if index is None:
                    raise InvalidMath()
                pos = end + 1
                return '<sup>%s</sup>√(%s)' % (index, argument(depth))
            return '√(%s)' % argument(depth)
        if command in ("mathrm", "mathbf", "mathit", "mathsf", "mathtt", "text", "operatorname"):
            content = argument(depth)
            if command == "mathbf":
                return '<b>%s</b>' % content
            if command == "mathit":
                return '<i>%s</i>' % content
            return content
        if command in ("choose",):
            # 传统 n\choose k 需要前后两个操作数；当前 Qt 子集无法构造
            # 真正的二项式布局，至少保留一个明确的组合符号。
            return "C"
        if command in ("cdots", "ldots", "dots"):
            return "…"
        if command in ("left", "right", "big", "Big", "bigg", "Bigg",
                       "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr",
                       "Biggl", "Biggr"):
            # 这些命令只控制 LaTeX 的括号大小，Qt 富文本中保留括号即可。
            return ""
        if command in (",", ";", ":", " ", "!", "quad", "qquad"):
            return " " if command not in ("!",) else ""
        if command in ("{", "}", "$", "_", "%", "#", "&"):
            return _esc_html(command)
        if command in ("langle", "rangle", "lvert", "rvert", "vert"):
            return {"langle": "⟨", "rangle": "⟩", "lvert": "|",
                    "rvert": "|", "vert": "|"}[command]
        # 常见但不需要特殊排版的命令：去掉命令名，保留后续参数。
        # 这样某个新命令不会让整条公式退回成原始源码。
        if command in ("boxed", "color", "textstyle", "displaystyle",
                       "scriptstyle", "scriptscriptstyle"):
            return argument(depth)
        raise InvalidMath()

    def expression(depth, grouped=False):
        nonlocal pos
        if depth > 64:
            raise InvalidMath()
        result = []
        while pos < size:
            if source[pos] == "}":
                if not grouped:
                    raise InvalidMath()
                pos += 1
                return "".join(result)
            if source[pos] in "_^":
                raise InvalidMath()
            result.append(atom(depth))
            scripts = set()
            while pos < size and source[pos] in "_^":
                script = source[pos]
                if script in scripts:
                    raise InvalidMath()
                scripts.add(script)
                pos += 1
                tag = "sub" if script == "_" else "sup"
                result.append('<%s>%s</%s>' % (tag, argument(depth), tag))
        if grouped:
            raise InvalidMath()
        return "".join(result)

    try:
        return expression(0)
    except (InvalidMath, RecursionError):
        return None


def _md_inline(s):
    """处理已转义的行内 Markdown；公式与代码不参与其他替换。"""
    import html
    import re

    # 占位符使强调和链接可以包围公式、代码，同时保护其原始内容。
    reserved = []

    def protect(value):
        token = "\x00M%dM\x00" % len(reserved)
        while token in s:
            token += "\x00"
        reserved.append((token, value))
        return token

    parts = []
    plain = []

    def flush():
        if not plain:
            return
        text = "".join(plain)
        parts.append(text)
        plain.clear()

    def escaped(index):
        count = 0
        index -= 1
        while index >= 0 and s[index] == "\\":
            count += 1
            index -= 1
        return bool(count % 2)

    i = 0
    while i < len(s):
        if s[i] == "`":
            run = len(s[i:]) - len(s[i:].lstrip("`"))
            delimiter = "`" * run
            match = re.search(r"(?<!`)" + re.escape(delimiter) + r"(?!`)",
                              s[i + run:])
            if match:
                end = i + run + match.start()
                flush()
                parts.append(protect('<code style="font-family:Menlo,Consolas,monospace; '
                                     'background:transparent;">%s</code>' % s[i + run:end]))
                i = end + run
                continue
        delimiter = None
        if not escaped(i):
            if s.startswith("$$", i):
                delimiter, closing = "$$", "$$"
            elif s[i] == "$" and not (i and s[i - 1] == "$"):
                delimiter, closing = "$", "$"
            elif s.startswith(r"\(", i):
                delimiter, closing = r"\(", r"\)"
            elif s.startswith(r"\[", i):
                delimiter, closing = r"\[", r"\]"
        if delimiter:
            end = i + len(delimiter)
            while end < len(s):
                if (s.startswith(closing, end) and not escaped(end)
                        and (closing != "$" or
                             (not s.startswith("$$", end) and s[end - 1] != "$"))):
                    break
                end += 1
            if end < len(s) and end > i + len(delimiter):
                original = s[i:end + len(closing)]
                rendered = _math_html(html.unescape(s[i + len(delimiter):end]))
                # 解析失败时保留经过 HTML 转义的原始 LaTeX，不能静默删除
                # 反斜杠或命令名，否则会把公式语义改写成误导性普通文本。
                if rendered is None:
                    raw = html.unescape(s[i + len(delimiter):end])
                    rendered = ('<code style="font-family:Menlo,Consolas,monospace; '
                                'white-space:pre-wrap; overflow-wrap:anywhere;">%s</code>'
                                % _esc_html(raw))
                flush()
                parts.append(protect(rendered))
                i = end + len(closing)
                continue
            plain.append(s[i:])
            break
        plain.append(s[i])
        i += 1
    flush()
    result = "".join(parts)
    result = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", result)
    result = re.sub(r"(?<![\w*])\*([^*\s][^*\n]*)\*(?![\w*])",
                    r"<i>\1</i>", result)
    result = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)",
                    lambda m: '<a href="%s">%s</a>'
                    % (m.group(2).replace('"', '&quot;'), m.group(1)), result)
    for token, value in reserved:
        result = result.replace(token, value)
    return result


def _is_table_sep(line):
    """表格分隔行：只含 | : - 空格，且有连字符（如 | --- | :---: |）。"""
    s = line.strip()
    return bool(s) and "-" in s and not (set(s) - set("|-: \t"))


def _split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _table_html(header, rows):
    import re
    ths = "".join('<th>%s</th>'
                  % _md_inline(_esc_html(c)) for c in header)
    trs = ""
    for r in rows:
        tds = "".join("<td>%s</td>" % _md_inline(_esc_html(c)) for c in r)
        trs += "<tr>%s</tr>" % tds
    return ('<table width="100%%" border="0" cellspacing="0" cellpadding="4" '
            'style="border:0; border-collapse:collapse; '
            'font-size:12px; margin:4px 0;">'
            '<tr>%s</tr>%s</table>' % (ths, trs))


_LIST_RE = None   # 惰性编译（chat_window 不在 import 期做重活）


def _md_html(text):
    """把助手回复的 Markdown 渲染成 Qt 可显示的 HTML 片段。"""
    import re
    global _LIST_RE
    if _LIST_RE is None:
        _LIST_RE = re.compile(r"^\s*([-*+]|\d+[.、)])\s+(.*)$")

    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    # 将独立行的多行展示公式合并，避免 Markdown 按行拆开公式。
    merged = []
    j = 0
    in_code = False
    while j < len(lines):
        stripped = lines[j].strip()
        if stripped.startswith("```"):
            in_code = not in_code
        if not in_code and stripped in ("$$", r"\[", r"\]"):
            # 兼容模型常见的展示公式写法：
            #   \[ ... \]、$$ ... $$，起止符可能各占一行，也可能和公式同行。
            if stripped == r"\]":
                merged.append(lines[j])
                j += 1
                continue
            closing = "$$" if stripped == "$$" else r"\]"
            end = j + 1
            while (end < len(lines) and lines[end].strip() != closing
                   and not lines[end].strip().startswith("```")):
                end += 1
            if end < len(lines) and lines[end].strip() == closing:
                merged.append(stripped + " ".join(lines[j + 1:end]) + closing)
                j = end + 1
                continue
        merged.append(lines[j])
        j += 1
    lines = merged
    # 先识别整行公式，避免普通文本段落提前转义公式分隔符。
    out = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        # 独立行展示公式必须在 HTML 转义前处理。
        # 模型常把公式写成一行完整的 \[...\] 或 $$...$$。
        if ((stripped.startswith(r"\[") and stripped.endswith(r"\]"))
                or (stripped.startswith("$$") and stripped.endswith("$$"))):
            out.append('<div style="margin:6px 0; padding:2px 6px; '
                       'line-height:normal;">%s</div>'
                       % _md_inline(_esc_html(stripped)))
            i += 1
            continue

        # 围栏代码块
        if stripped.startswith("```"):
            code = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1                       # 跳过收尾 ```（流式没收到时也兜住）
            out.append('<pre style="font-family:Menlo,Consolas,monospace; '
                       'font-size:12px; background:transparent; '
                       'border:0; border-radius:6px; '
                       'padding:6px 8px; margin:4px 0;">%s</pre>'
                       % _esc_html("\n".join(code)))
            continue

        # 表格：表头行 + 分隔行
        if "|" in line and i + 1 < n and _is_table_sep(lines[i + 1]):
            header = _split_row(line)
            i += 2
            rows = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(_table_html(header, rows))
            continue

        # 标题 # ## ###
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            size = max(13, 16 - min(len(m.group(1)), 3))
            out.append('<div style="font-weight:600; font-size:%dpx; '
                       'margin:4px 0 2px 0;">%s</div>'
                       % (size, _md_inline(_esc_html(m.group(2)))))
            i += 1
            continue

        # 水平分割线
        if re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", line):
            out.append("<hr>")
            i += 1
            continue

        # 空行 = 段落间距
        if not stripped:
            out.append("<br>")
            i += 1
            continue

        # 引用块 >
        if stripped.startswith(">"):
            qs = []
            while i < n and lines[i].strip().startswith(">"):
                qs.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append('<div style="color:#8a6d1f; border-left:0; '
                       'padding-left:8px; margin:2px 0;">%s</div>'
                       % "<br>".join(_md_inline(_esc_html(q)) for q in qs if q))
            continue

        # 列表（- / * / 1. 等）
        m = _LIST_RE.match(line)
        if m:
            items = []
            while i < n:
                mm = _LIST_RE.match(lines[i])
                if not mm:
                    break
                marker, content = mm.group(1), mm.group(2)
                bullet = marker if marker[0].isdigit() else "•"
                items.append("%s %s" % (bullet, _md_inline(_esc_html(content))))
                i += 1
            out.append('<div style="margin:2px 0 2px 6px;">%s</div>'
                       % "<br>".join(items))
            continue

        # 普通文本行（连续行合成一段，行间 <br>）
        para = []
        while i < n:
            l2 = lines[i].strip()
            if (not l2 or l2.startswith(("```", "#", ">"))
                    or _LIST_RE.match(lines[i])
                    or ("|" in lines[i] and i + 1 < n
                        and _is_table_sep(lines[i + 1]))):
                break
            para.append(_md_inline(_esc_html(lines[i].strip())))
            i += 1
        out.append("<div>%s</div>" % "<br>".join(para))

    return "".join(out) or "<br>"


class ChatWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        apply_nailong_style(self)
        self.setWindowTitle("和奶龙聊天")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setMinimumSize(430, 520)
        self.resize(460, 560)
        self.setAcceptDrops(True)     # 支持拖图片进窗口

        self._client = None          # 当前 ChatClient
        self._full_reply = ""        # 正在流式拼接的回复
        self._history = []           # [{"role","content"}]
        self._reply_history_indices = {}
        self._selected_reply_ids = set()
        self._cfg = {}
        self._pending_images = []    # 待发送的本地图片路径列表
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.timeout.connect(self._flush_streaming_bubble)
        self._stream_pending_text = ""
        self._stream_start = None
        self._stream_end = None
        self._stream_bubble_start = None
        self._stream_placeholder = False
        self._stream_trailing_cr = False
        self._stream_generation = 0
        self._chat_drag_offset = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        # 标题栏
        bar = TitleBar("💬 和奶龙聊天")
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        bar.add_button(btn_close)
        root.addWidget(bar)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 6, 14, 4)
        body_lay.setSpacing(8)
        root.addWidget(body, 1)

        # 消息区
        self._view = KatexChatView()
        self._view.setMinimumHeight(120)
        body_lay.addWidget(self._view, 1)
        self._history_view_messages = []
        self._view.ready.connect(self._sync_katex_messages)
        self._view.selection_changed.connect(self._on_reply_selection_changed)

        # 图片预览条（待发送的缩略图）
        self._preview_row = QHBoxLayout()
        self._preview_row.setSpacing(6)
        self._preview_widget = QWidget()
        self._preview_widget.setLayout(self._preview_row)
        self._preview_widget.setVisible(False)
        body_lay.addWidget(self._preview_widget)

        # 输入区
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self._btn_image = QPushButton("🖼")
        self._btn_image.setFixedSize(44, 64)
        self._btn_image.setToolTip("添加图片（也可直接把图片拖进窗口）")
        self._btn_image.setCursor(Qt.PointingHandCursor)
        self._btn_image.clicked.connect(self._pick_images)
        input_row.addWidget(self._btn_image)
        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "跟奶龙说点什么…（Enter 发送，Shift+Enter 换行，可配图片）")
        self._input.setFixedHeight(64)
        self._input.installEventFilter(self)
        input_row.addWidget(self._input, 1)
        self._btn_send = QPushButton("发送")
        self._btn_send.setFixedSize(76, 64)
        self._btn_send.clicked.connect(self.send)
        input_row.addWidget(self._btn_send)
        body_lay.addLayout(input_row)

        # 工具行
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self._btn_brain = QPushButton("🧠 大脑设置")
        self._btn_brain.setProperty("role", "ghost")
        self._btn_brain.setToolTip("调整奶龙的智能大脑：Key、人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)

        self._btn_delete_selected = QPushButton("删除已选")
        self._btn_delete_selected.setProperty("role", "ghost")
        self._btn_delete_selected.setEnabled(False)
        self._btn_delete_selected.setToolTip("删除所选奶龙回复及对应提问")
        self._btn_delete_selected.clicked.connect(self._delete_selected_replies)
        tools.addWidget(self._btn_delete_selected)
        self._lbl_selected = QLabel("")
        self._lbl_selected.setProperty("role", "hint")
        tools.addWidget(self._lbl_selected)

        btn_clear = QPushButton("🗑 清空")
        btn_clear.setProperty("role", "ghost")
        btn_clear.setToolTip("清空聊天记录")
        btn_clear.clicked.connect(self._clear_history)
        tools.addWidget(btn_clear)
        tools.addStretch(1)
        self._lbl_status = QLabel("")
        self._lbl_status.setProperty("role", "hint")
        tools.addWidget(self._lbl_status)
        body_lay.addLayout(tools)

    # ================= 聊天窗口拖动 =================
    def _drag_chat_window(self, x, y):
        """拖动标题栏；越过边界后立即按阻力返回，不使用慢动画。"""
        bounds = self.screen().availableGeometry() if self.screen() else None
        if bounds is None:
            self.move(x, y)
            return
        max_x = bounds.right() - self.width() + 1
        max_y = bounds.bottom() - self.height() + 1
        clamped_x = max(bounds.left(), min(int(x), max_x))
        clamped_y = max(bounds.top(), min(int(y), max_y))
        # 严格钳制：不会把标题栏拖到屏幕外，也不会产生页面级过冲。
        self.move(clamped_x, clamped_y)


    # ================= 打开 =================
    def show_chat(self):
        """打开窗口。配置刚被改过（比如刚登录）时重新加载。"""
        was_logged = bool(self._cfg.get("api_key"))
        self._cfg = ai_config.load_config()
        if ai_config.is_logged_in(self._cfg):
            if not self._history and self._cfg.get("remember", False):
                self._history = _history_load()
                self._render_history()
            if not was_logged and not self._history:
                self.show_bubble("咔嚓——大脑通电成功！快问我点什么～")
            self._set_status("")
        else:
            self._set_status("未登录：点「🧠 大脑设置」填 API Key 就能聊啦")
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    # ================= 图片输入 =================
    def _pick_images(self):
        if len(self._pending_images) >= MAX_IMAGES_PER_MSG:
            self._set_status("一次最多带 %d 张图哦" % MAX_IMAGES_PER_MSG)
            return
        room = MAX_IMAGES_PER_MSG - len(self._pending_images)
        paths, _f = QFileDialog.getOpenFileNames(
            self, "选择图片（可多选）", "",
            "图片 (*.png *.jpg *.jpeg *.webp *.gif *.bmp)")
        self._add_images(paths[:room])

    def _add_images(self, paths):
        added = 0
        for p in paths:
            if len(self._pending_images) >= MAX_IMAGES_PER_MSG:
                self._set_status("一次最多带 %d 张图哦" % MAX_IMAGES_PER_MSG)
                break
            if not p or Path(p).suffix.lower() not in IMAGE_EXTS:
                continue
            if not Path(p).is_file():
                continue
            if p in self._pending_images:
                continue
            self._pending_images.append(p)
            added += 1
        if added:
            self._refresh_preview()
            self._set_status("")
        elif paths:
            self._set_status("这些文件不是支持的图片格式（png/jpg/webp/gif/bmp）")

    def _refresh_preview(self):
        # 清掉旧缩略图
        while self._preview_row.count():
            item = self._preview_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        for p in self._pending_images:
            thumb = self._make_thumb(p)
            if thumb is None:
                continue
            lbl = QLabel()
            lbl.setPixmap(thumb)
            lbl.setToolTip(Path(p).name + "（点击 ✕ 移除）")
            self._preview_row.addWidget(lbl)
            # 移除小按钮
            btn = QPushButton("✕")
            btn.setFixedSize(18, 18)
            btn.setStyleSheet(
                "QPushButton{background:#ffffffaa;border:1px solid #e0b53f;"
                "border-radius:9px;font-size:10px;color:#8a5a12;padding:0;}")
            btn.clicked.connect(lambda _c=False, pp=p: self._remove_image(pp))
            self._preview_row.addWidget(btn)
        self._preview_widget.setVisible(bool(self._pending_images))

    def _make_thumb(self, path, side=56):
        pm = QPixmap(path)
        if pm.isNull():
            return None
        return pm.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)

    def _remove_image(self, path):
        if path in self._pending_images:
            self._pending_images.remove(path)
            self._refresh_preview()

    def _clear_pending_images(self):
        self._pending_images = []
        self._refresh_preview()

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e: QDropEvent):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        self._add_images(paths)

    # ================= 发送 =================
    def send(self):
        text = self._input.toPlainText().strip()
        images = list(self._pending_images)
        if not text and not images:
            return
        if (self._stream_start is not None or
                (self._client is not None and self._client.isRunning())):
            self._set_status("奶龙还在说话呢，等一下下…")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_brain()
            return
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return

        # 组装消息：有图 -> vision 数组；无图 -> 纯文本
        if images:
            try:
                content = build_image_content(text, images)
            except ChatError as e:
                self._set_status(str(e))
                return
        else:
            content = text

        # 在创建新消息前刷新配置，避免人设变化重绘时抹掉流式气泡。
        self.refresh_config()
        self._input.clear()
        self._clear_pending_images()
        self._append_bubble("user", text, image_paths=images)
        self._history.append({"role": "user", "content": content})
        self._trim_history()
        if self._cfg.get("remember", False):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._sync_reply_history_indices()
        self._full_reply = ""
        self._stream_generation += 1
        generation = self._stream_generation
        self._reset_stream_pending()
        self._append_bubble("assistant", THINKING_TEXT, pending=True)
        self._set_status("")

        # 发给模型的历史把带图消息压成纯文本（省 token，防止旧图反复上传）
        limit = int(self._cfg.get("history_limit", 20))
        history = self._history[-(limit if limit > 0 else 20):]
        history = history[:-1] if history and history[-1] is self._history[-1] else history
        history = [_flatten_for_model(m) for m in history]
        self._client = ChatClient(self._cfg, history, content)
        self._client.sig_delta.connect(
            lambda piece: self._on_delta(piece) if generation == self._stream_generation else None)
        self._client.sig_done.connect(
            lambda full: self._on_done(full) if generation == self._stream_generation else None)
        self._client.sig_failed.connect(
            lambda msg: self._on_failed(msg) if generation == self._stream_generation else None)
        self._btn_send.setText("■ 停止")
        try:
            self._btn_send.clicked.disconnect()
        except TypeError:
            pass
        self._btn_send.clicked.connect(self.stop)
        self._client.start()

    def stop(self):
        if self._client is not None and self._stream_start is not None:
            self._client.cancel()
            self._stream_generation += 1
            if self._full_reply:
                self._finish_reply()
            else:
                self._remove_pending_bubble()
                self._reset_send_button()

    def _on_delta(self, piece):
        if not piece or self._stream_start is None:
            return
        self._full_reply += piece
        if isinstance(self._view, KatexChatView):
            self._history_view_messages[self._stream_start]["text"] = self._full_reply
            self._sync_katex_messages()
            return
        self._stream_pending_text += piece
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _on_done(self, full):
        if self._stream_start is None:
            return
        self._full_reply = full or self._full_reply or "（奶龙没吭声，再问一次试试？）"
        self._finish_reply()

    def _on_failed(self, msg):
        if self._stream_start is None:
            return
        reply_view_index = self._stream_start
        err = "⚠️ " + msg
        self._replace_pending_bubble(err, error=True)
        self._history.append({"role": "assistant", "content": err})
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        self._reset_send_button()

    def _finish_reply(self):
        reply_view_index = self._stream_start
        self._replace_pending_bubble(self._full_reply)
        self._history.append({"role": "assistant",
                              "content": self._full_reply})
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", False):
            _history_save(self._history)
        self._reset_send_button()

    def _reset_send_button(self):
        self._btn_send.setText("发送")
        try:
            self._btn_send.clicked.disconnect()
        except TypeError:
            pass
        self._btn_send.clicked.connect(self.send)
        # QThread 留到退出后再释放，避免运行中的线程被销毁。
        self._input.setFocus()

    def _cleanup_client(self):
        """在主线程安全地收尾旧 client（等线程退出、再丢弃引用）。"""
        c = self._client
        if c is not None:
            c.cancel()
            if not c.wait(2000):
                return False
        self._client = None
        return True

    # ================= 气泡渲染 =================
    def _esc(self, s):
        return _esc_html(s)

    def _bubble_html(self, role, text, pending=False, error=False,
                     image_paths=None):
        who = "🐲 奶龙" if role == "assistant" else "🧑 我"
        if role == "assistant":
            color = "#c0392b" if error else "#6b4a00"
        else:
            color = "#2c4a6b"
        # 流式期间显示纯文本，完成后再一次性渲染 Markdown。
        if role == "assistant" and not error and not pending:
            # 助手回复（已完成）：Markdown 渲染，块级气泡
            shown = _md_html(text or "")
        else:
            # 用户消息 / 错误提示 / 流式中的助手消息：纯文本 + 换行
            shown = _esc_html(text or "").replace("\n", "<br>")
        if pending:
            shown += '<span style="color:#c98f1b;">▍</span>'
        img_html = ""
        for p in (image_paths or []):
            img_html += ('<img src="%s" width="96" style="border-radius:8px;'
                         ' margin:4px 4px 0 0;">' % Path(p).as_posix())
        if role == "assistant" and not error and not pending:
            body = img_html + (
                '<div style="background:transparent; border:0; color:%s;'
                ' border-radius:10px; padding:8px 10px; margin:2px 0;'
                ' line-height:normal;">%s</div>'
            ) % (color, shown)
        else:
            body = img_html
            if shown:
                body += ('<span style="background:transparent; border:0;'
                         ' color:%s; border-radius:10px; padding:6px 10px;'
                         ' display:inline-block;">%s</span>'
                         ) % (color, shown)
            if not body:
                body = ('<span style="background:transparent; border:0;'
                        ' color:%s; border-radius:10px; padding:6px 10px;">🖼 图片</span>'
                        ) % (color)
        return (
            '<div style="margin:6px 0;">'
            '<span style="font-size:11px; color:#b08d4f;">%s</span><br>'
            '%s</div>'
        ) % (who, body)

    def _sync_katex_messages(self):
        self._update_selection_controls()
        self._view.set_chat_html(self._history_view_messages)

    def _append_bubble(self, role, text, pending=False, error=False,
                       image_paths=None):
        if isinstance(self._view, KatexChatView):
            if not pending and self._stream_start is not None:
                self._flush_streaming_bubble()
            message = {"role": role, "text": text or "", "error": bool(error)}
            if role == "assistant" and not pending:
                message["id"] = uuid.uuid4().hex
            self._history_view_messages.append(message)
            self._sync_katex_messages()
            if pending:
                self._stream_start = len(self._history_view_messages) - 1
            self._scroll_bottom()
            return
        if not pending and self._stream_start is not None:
            self._flush_streaming_bubble()
        doc = self._view.document()
        for p in (image_paths or []):
            if doc.resource(QTextDocument.ImageResource, QUrl(Path(p).as_posix())).isNull():
                doc.addResource(QTextDocument.ImageResource,
                                QUrl(Path(p).as_posix()), QImage(p))
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.End)
        previous_end = cursor.position()
        was_empty = doc.isEmpty()
        self._view.append(self._bubble_html(role, text, pending, error,
                                            image_paths))
        if pending:
            cursor.movePosition(QTextCursor.End)
            self._stream_bubble_start = previous_end + (0 if was_empty else 1)
            self._stream_end = cursor.position()
            self._stream_start = self._stream_end - len(
                (text + "▍").encode("utf-16-le")) // 2
            self._stream_placeholder = True
        self._scroll_bottom()

    def _update_streaming_bubble(self):
        """兼容旧调用：把待刷新的增量排入定时器。"""
        if not self._stream_pending_text:
            return
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _flush_streaming_bubble(self):
        """只向流式内容区插入本批增量，位置由 Qt 的 UTF-16 游标维护。"""
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        if self._stream_start is None or not self._stream_pending_text:
            return
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        cursor = QTextCursor(self._view.document())
        if self._stream_placeholder:
            cursor.setPosition(self._stream_start)
            cursor.setPosition(self._stream_end - 1, QTextCursor.KeepAnchor)
            cursor.removeSelectedText()
            self._stream_end = cursor.position() + 1
            self._stream_placeholder = False
        cursor.setPosition(self._stream_end - 1)
        text = self._stream_pending_text
        if self._stream_trailing_cr and text.startswith("\n"):
            text = text[1:]
        self._stream_trailing_cr = self._stream_pending_text.endswith("\r")
        cursor.insertText(text.replace("\r\n", "\n").replace("\r", "\n"))
        self._stream_end = cursor.position() + 1
        self._stream_pending_text = ""
        sb.setValue(sb.maximum() if at_bottom else old_value)

    def _reset_stream_pending(self):
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        self._stream_pending_text = ""
        self._stream_start = None
        self._stream_end = None
        self._stream_bubble_start = None
        self._stream_placeholder = False
        self._stream_trailing_cr = False

    def _replace_pending_bubble(self, text, error=False):
        if self._stream_start is None:
            return
        if isinstance(self._view, KatexChatView):
            message = {"role": "assistant", "text": text or "", "error": bool(error)}
            if not error:
                message["id"] = uuid.uuid4().hex
            self._history_view_messages[self._stream_start] = message
            self._sync_katex_messages()
            self._reset_stream_pending()
            self._scroll_bottom()
            return
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        cursor = QTextCursor(self._view.document())
        cursor.setPosition(self._stream_start)
        cursor.setPosition(self._stream_end, QTextCursor.KeepAnchor)
        if error:
            cursor.insertHtml('<span style="color:#c0392b;">%s</span>' %
                              _esc_html(text).replace("\n", "<br>"))
        else:
            cursor.insertHtml('<div style="color:#6b4a00;">%s</div>' %
                              _md_html(text))
        self._reset_stream_pending()
        sb.setValue(sb.maximum() if at_bottom else old_value)

    def _remove_pending_bubble(self):
        if self._stream_start is None:
            return
        if isinstance(self._view, KatexChatView):
            del self._history_view_messages[self._stream_start]
            self._sync_katex_messages()
            self._reset_stream_pending()
            return
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        cursor = QTextCursor(self._view.document())
        cursor.setPosition(self._stream_bubble_start)
        cursor.setPosition(self._stream_end, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        self._reset_stream_pending()
        sb.setValue(old_value)

    def _render_history(self):
        self._reset_stream_pending()
        self._selected_reply_ids.clear()
        self._reply_history_indices.clear()
        if not self._history:
            self._history_view_messages = [{"role": "assistant", "text": self._greeting_text()}]
        else:
            self._history_view_messages = []
            pending_users = []
            for index, history_message in enumerate(self._history):
                role = history_message.get("role")
                content = history_message.get("content", "")
                if isinstance(content, list):
                    content = _flatten_for_model(history_message).get("content", "")
                message = {"role": role, "text": content}
                if role == "user":
                    pending_users.append(index)
                elif role == "assistant":
                    message_id = uuid.uuid4().hex
                    message["id"] = message_id
                    self._reply_history_indices[message_id] = {
                        "assistant": index,
                        "users": pending_users[:],
                    }
                    pending_users.clear()
                self._history_view_messages.append(message)
        self._update_selection_controls()
        self._view.set_chat_html(self._history_view_messages)

    def _sync_reply_history_indices(self):
        """Rebuild stable reply mappings after history trimming or appending."""
        assistant_views = [m for m in self._history_view_messages
                           if m.get("role") == "assistant" and m.get("id")]
        history_assistants = [i for i, m in enumerate(self._history)
                              if m.get("role") == "assistant"]
        # An initial greeting is displayed but is not part of conversation history.
        offset = max(0, len(assistant_views) - len(history_assistants))
        mapping = {}
        for view, index in zip(assistant_views[offset:], history_assistants):
            users = []
            for prior in range(index - 1, -1, -1):
                if self._history[prior].get("role") == "assistant":
                    break
                if self._history[prior].get("role") == "user":
                    users.insert(0, prior)
            mapping[view["id"]] = {"assistant": index, "users": users}
        self._reply_history_indices = mapping

    def _register_reply_message(self, view_index):
        if view_index is None or not (0 <= view_index < len(self._history_view_messages)):
            return
        message = self._history_view_messages[view_index]
        if message.get("role") != "assistant" or not message.get("id"):
            return
        self._sync_reply_history_indices()

    def _on_reply_selection_changed(self, message_id, selected):
        if message_id not in self._reply_history_indices:
            return
        if selected:
            self._selected_reply_ids.add(message_id)
        else:
            self._selected_reply_ids.discard(message_id)
        self._update_selection_controls()

    def _update_selection_controls(self):
        count = len(self._selected_reply_ids)
        busy = self._stream_start is not None or (
            self._client is not None and self._client.isRunning())
        self._btn_delete_selected.setEnabled(count > 0 and not busy)
        self._btn_delete_selected.setToolTip(
            "正在生成回复时无法删除" if busy else "删除所选奶龙回复及对应提问")
        self._lbl_selected.setText("已选 %d 条" % count if count else "")

    def _delete_selected_replies(self):
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("请等奶龙回复完成后再删除")
            return
        selected = [self._reply_history_indices[mid]
                    for mid in self._selected_reply_ids
                    if mid in self._reply_history_indices]
        if not selected:
            return
        remove_indices = set()
        for item in selected:
            remove_indices.add(item["assistant"])
            remove_indices.update(item["users"])
        updated = [m for i, m in enumerate(self._history) if i not in remove_indices]
        try:
            if self._cfg.get("remember", False):
                _history_save(updated)
            else:
                _history_clear()
        except OSError as exc:
            self._set_status("保存删除结果失败，聊天记录未更改：%s" % exc)
            return
        self._history = updated
        self._render_history()
        self._set_status("已删除 %d 组对话" % len(selected))

    def _greeting_text(self):
        """空历史时的欢迎语：从人设提取名字，提不到就用通用问候。"""
        import re
        prompt = (self._cfg.get("persona_prompt") or "").strip()
        m = re.search(r"你是([\u4e00-\u9fa5A-Za-z0-9]{1,12})", prompt)
        name = m.group(1) if m else ""
        if name and not any(w in name for w in ("一个", "一名", "只")):
            return "嗨，我是%s！有什么想聊的尽管说～" % name
        if name:
            name = name.split("一个")[0].split("一名")[0]
            if name:
                return "嗨，我是%s！有什么想聊的尽管说～" % name
        return "嗨！有什么想聊的尽管说～（也可以发图片给我看）"

    def _scroll_bottom(self):
        if isinstance(self._view, KatexChatView):
            # WebEngine 的消息更新及滚动由页面内的 setChat() 完成；
            # QWebEngineView 并不提供 QTextBrowser 的 verticalScrollBar()。
            return
        sb = self._view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _trim_history(self):
        if len(self._history) > HISTORY_LIMIT:
            self._history = self._history[-HISTORY_LIMIT:]

    # ================= 工具 =================
    def refresh_config(self):
        """重新读取 AI 配置（人设/参数改过后调用），下一条消息即生效。

        人设变了会清空内存里的对话历史：旧对话都是旧人设下的语境，
        不清掉的话模型会跟着历史继续演旧角色，新人设压不住。
        """
        old_prompt = (self._cfg.get("persona_prompt") or "").strip()
        self._cfg = ai_config.load_config()
        new_prompt = (self._cfg.get("persona_prompt") or "").strip()
        if old_prompt != new_prompt and self._history:
            if self._stream_start is not None:
                self.stop()
            self._history = []
            self._history_view_messages = []
            _history_clear()
            self._render_history()
            self._set_status("人设已更新，对话已重新开始～")

    def open_brain(self):
        """打开「奶龙的智能大脑」。放在这里方便测试；PetWindow 也会调。"""
        from .login_dialog import BrainDialog
        dlg = BrainDialog(self)
        dlg.exec_()
        if dlg.config_changed:
            self.refresh_config()
        if not ai_config.is_logged_in(self._cfg):
            self._set_status("未登录：去大脑设置里填 API Key 就能聊啦")

    def _set_status(self, text):
        self._lbl_status.setText(text)

    def _clear_history(self):
        ret = QMessageBox.question(
            self, "清空聊天记录", "确定要忘掉所有聊天内容吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        self._stream_generation += 1
        if self._stream_start is not None and self._client is not None:
            self._client.cancel()
        self._history = []
        self._full_reply = ""
        self._reset_stream_pending()
        self._reset_send_button()
        _history_clear()
        self._render_history()
        self._set_status("")

    def show_bubble(self, text):
        """兼容外部调用（PetWindow.show_bubble 同名不同义，这里就是聊天气泡）。"""
        self._append_bubble("assistant", text)

    # ================= 事件 =================
    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
        if obj is self._input and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and \
                    not event.modifiers() & Qt.ShiftModifier:
                self.send()
                return True
        return super().eventFilter(obj, event)

    def closeEvent(self, e):
        self._stream_generation += 1
        if self._stream_start is not None:
            if self._client is not None:
                self._client.cancel()
            if self._full_reply:
                self._finish_reply()
            else:
                self._remove_pending_bubble()
                self._reset_send_button()
        self._reset_stream_pending()
        if not self._cleanup_client():
            e.ignore()
            self._set_status("上一条请求仍在停止，请稍后关闭")
            return
        super().closeEvent(e)
