"""奶龙 AI 对话窗口：聊天气泡界面 + 流式回复 + 本地历史记录。

对外：
    win = ChatWindow()
    win.show_chat()          # 打开/激活窗口（必要时自动加载已登录配置）

数据：
    历史存 ~/.config 或 ~/Library/Application Support/NailongPet/chat_history.json
    格式 [{"role": "...", "content": "..."}]；用户选择不记住时退出即清空。
"""
import base64
import json
import uuid
from pathlib import Path

from PyQt5.QtCore import (
    Qt, QTimer, QUrl, QBuffer, QIODevice, QSize, QRect, QRectF, pyqtSignal,
    QEventLoop,
)
from PyQt5.QtGui import (
    QFont, QFontMetrics, QTextCursor, QImage, QPixmap, QTextDocument,
    QTextImageFormat, QPainter, QPen,
    QDragEnterEvent, QDragMoveEvent, QDropEvent, QDesktopServices, QCursor,
    QTextCharFormat, QColor, QBrush,
)
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QPlainTextEdit,
    QTextEdit, QTextBrowser, QFileDialog, QFrame, QSizePolicy, QApplication,
    QToolTip,
)

try:
    from .file_extract import extract_text, describe_file, SUPPORTED_EXTS
    from . import math_render
    from . import icons
    from .compaction import build_model_history
except ImportError:
    from file_extract import extract_text, describe_file, SUPPORTED_EXTS
    import math_render
    import icons
    from compaction import build_model_history

try:
    from . import ai_config
    from .ai_client import ChatClient, build_image_content, ChatError
    from .ui_kit import apply_chat_style, TitleBar
    from . import avatar as avatar_mod
except ImportError:  # 被当成普通脚本运行
    import ai_config
    from ai_client import ChatClient, build_image_content, ChatError
    from ui_kit import apply_chat_style, TitleBar
    import avatar as avatar_mod

APP_NAME = ai_config.APP_NAME
HISTORY_LIMIT = 200            # 界面最多保留的消息条数
THINKING_TEXT = "生成中…"       # 回答上部显示的进行状态（完成后替换为用时）
MAX_IMAGES_PER_MSG = 9         # 单条消息最多几张图
MAX_ATTACHMENTS = 9            # 单条消息图片+文件合计上限
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_SUPPORTED_EXTS = SUPPORTED_EXTS   # file_extract 支持的文档类型


def _input_capsule_label(path, is_image):
    """输入框内嵌附件胶囊的文字标签：图标 + 截断文件名 + [类型] 后缀。

    与气泡 chip（_attachment_chip_html）同一风格：文件名按显示宽度
    （全角=2 半角=1）截断 16 单位，末尾固定 [KIND]；标签会被 QPainter
    渲染进胶囊位图（_capsule_pixmap）。
    """
    path = str(path or "")
    name = Path(path).name if path else ("图片" if is_image else "文件")
    kind = (Path(path).suffix.lstrip(".")
            or ("图片" if is_image else "文件")).upper()
    if is_image:
        icon = "🖼"
    else:
        try:
            icon = describe_file(path).get("icon") or "📄"
        except Exception:
            icon = "📄"
    return "%s %s[%s]" % (icon, _fit_display_width(name, 16), kind[:6])

# 历史文件位置（跟随配置目录）
_HISTORY_PATH = ai_config._config_dir() / "chat_history.json"
_SESSIONS_DIR = ai_config._config_dir() / "sessions"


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


def _plain_messages(messages):
    """压平成落盘/存档用列表：role/content 必留，assistant 消息保留
    tokens/sources/reasoning（重开会话引用仍可点、思考过程仍可见）。"""
    plain = []
    for m in messages[-HISTORY_LIMIT:]:
        c = m.get("content")
        if isinstance(c, list):
            text = "".join(p.get("text", "") for p in c
                           if isinstance(p, dict) and p.get("type") == "text")
            entry = {"role": m.get("role"), "content": text}
        else:
            entry = {"role": m.get("role"), "content": c}
        if m.get("role") == "assistant":
            if isinstance(m.get("tokens"), dict):
                entry["tokens"] = dict(m["tokens"])
            if isinstance(m.get("sources"), list) and m["sources"]:
                entry["sources"] = list(m["sources"])
            if m.get("reasoning"):
                entry["reasoning"] = str(m["reasoning"])
            if isinstance(m.get("elapsed"), (int, float)):
                entry["elapsed"] = float(m["elapsed"])
        plain.append(entry)
    return plain


def _history_save(messages):
    """存历史。带图/带文件消息只存文字部分（附件体积大且含隐私，不落盘）。"""
    plain = _plain_messages(messages)
    _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _HISTORY_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(plain, ensure_ascii=False, indent=1),
        encoding="utf-8")
    temp_path.replace(_HISTORY_PATH)


def _archive_session(messages):
    """把当前对话存档到 sessions 目录，返回存档文件路径（无内容返回 None）。"""
    plain = _plain_messages(messages)
    if not plain:
        return None
    import time
    _SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = _SESSIONS_DIR / ("chat-%s.json" % stamp)
    n = 1
    while path.exists():
        n += 1
        path = _SESSIONS_DIR / ("chat-%s-%d.json" % (stamp, n))
    path.write_text(json.dumps(plain, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    return path


def _history_clear():
    try:
        _HISTORY_PATH.unlink()
    except Exception:
        pass


# ---------------- 对话历史（多会话）----------------
# chat_sessions.json：{"version", "active_id", "sessions": [
#   {"id", "title", "title_set_by"(user/auto), "persona_prompt"(None=继承全局),
#    "created", "updated", "messages": [...]}]}
# chat_history.json 继续作为"当前会话消息"的实时快照（_history_save 语义不变），
# 会话切换/新建/退出时把消息刷回 sessions 对应项。

_SESSIONS_PATH = ai_config._config_dir() / "chat_sessions.json"


def _new_session_dict(messages=None, title="", brain=None):
    import time
    import uuid
    now = time.time()
    # 新会话默认大脑：无角色扮演的基础奶龙（人设空）；迁移旧档时显式传入
    d = {"id": "s-%s" % uuid.uuid4().hex[:10],
         "title": title or "",
         "title_set_by": "user" if title else "",
         "persona_prompt": "",
         "persona_label": "",          # AI 总结的人设标签，如「傲娇奶龙」
         "brain": dict(brain) if brain else {"persona_prompt": ""},
         "created": now, "updated": now,
         "messages": _plain_messages(messages or []),
         "memo": None}                 # 前情纪要（方案一）：{"text", "covers"}
    d["persona_prompt"] = d["brain"].get("persona_prompt") or ""
    return d


def _sessions_load():
    """读会话表；不存在/损坏时从旧数据迁移（chat_history.json + sessions 目录）。"""
    if _SESSIONS_PATH.exists():
        try:
            data = json.loads(_SESSIONS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sessions"), list):
                data.setdefault("version", 1)
                data.setdefault("active_id", None)
                return data
        except Exception:
            pass
    # 首次运行：迁移旧数据——当前对话 + 历次「新聊天」存档文件。
    # 旧"继承全局"语义 → 人设快照全局现值（迁入会话独立大脑）。
    g = ai_config.load_config()
    legacy_brain = {"persona_prompt": (g.get("persona_prompt") or "")}
    sessions = []
    try:
        legacy = _history_load()
        if legacy:
            sessions.append(_new_session_dict(
                legacy, title="历史对话", brain=dict(legacy_brain)))
    except Exception:
        pass
    try:
        if _SESSIONS_DIR.is_dir():
            for p in sorted(_SESSIONS_DIR.glob("chat-*.json")):
                try:
                    msgs = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(msgs, list) and msgs:
                    sessions.append(_new_session_dict(
                        [m for m in msgs if isinstance(m, dict) and m.get("role")],
                        title="存档对话 " + p.stem.replace("chat-", ""),
                        brain=dict(legacy_brain)))
    except Exception:
        pass
    if not sessions:
        sessions.append(_new_session_dict())
    return {"version": 1, "active_id": sessions[0]["id"], "sessions": sessions}


def _sessions_save(data):
    _SESSIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _SESSIONS_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temp_path.replace(_SESSIONS_PATH)


def _clean_title(text, limit=20):
    """把模型输出清洗成对话标题：去引号/前缀/句号，超长截断。"""
    import re
    t = (text or "").strip()
    t = re.sub(r"^#+\s*", "", t)                     # markdown 标题符
    t = re.sub(r"^标题\s*[：:]\s*", "", t)            # "标题：xxx"
    t = t.strip(" \t\"'“”‘’「」『』《》。．.!?！？")
    if len(t) > limit:
        t = t[:limit]
    return t.strip()


def _clean_label(text, limit=12):
    """清洗模型输出的形象标签：去掉「第一行：」等前缀与引号，
    非「…奶龙」结尾且不长时自动补齐（「傲娇」→「傲娇奶龙」）。"""
    import re
    t = (text or "").strip()
    t = re.sub(r"^(?:第[一二两1-2]行|标签)\s*[:：]\s*", "", t)
    t = _clean_title(t, limit=limit)
    if not t:
        return ""
    if not t.endswith("奶龙") and len(t) <= 6:
        t += "奶龙"
    return t


def _clean_desc(text, limit=12):
    """清洗模型输出的人设简介：去掉「第二行：」等前缀与引号。"""
    import re
    t = (text or "").strip()
    t = re.sub(r"^(?:第[一二两1-2]行|简介)\s*[:：]\s*", "", t)
    return _clean_title(t, limit=limit)


def _estimate_tokens(text):
    """没有服务端 usage 时的粗略估算：中文 ≈0.6 token/字，其余 ≈0.25/字符。"""
    text = text or ""
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - zh
    return max(1, int(zh * 0.6 + other * 0.25))


def _usage_to_tokens(usage, reply_text):
    """服务端 usage 优先；缺失时按回复文本粗估（estimated=True）。"""
    if isinstance(usage, dict) and (usage.get("total_tokens")
                                    or usage.get("completion_tokens")):
        return {"prompt": int(usage.get("prompt_tokens") or 0),
                "completion": int(usage.get("completion_tokens") or 0),
                "total": int(usage.get("total_tokens")
                             or (usage.get("prompt_tokens") or 0)
                             + (usage.get("completion_tokens") or 0)),
                "estimated": False}
    est = _estimate_tokens(reply_text)
    return {"prompt": 0, "completion": est, "total": est, "estimated": True}


def _flatten_for_model(msg):
    """把消息压成纯文本形式（发给模型的历史用）：vision 数组 -> 只留文字。

    必须只返回 {"role","content"}：历史 dict 上可能挂界面专用字段
    （如 images），ChatClient 会把 history 原样放进 API 请求体，
    多余字段会导致部分 OpenAI 兼容后端报 400。
    """
    c = msg.get("content")
    if isinstance(c, list):
        text = "".join(p.get("text", "") for p in c
                       if isinstance(p, dict) and p.get("type") == "text")
        return {"role": msg.get("role"), "content": text}
    return {"role": msg.get("role"), "content": c}


# 轻量 Markdown → HTML 渲染已拆到纯模块（方案九 9.1）：零 Qt 依赖、
# 可独立单测；这里 re-import 保持调用点与测试的 cw._md_html 引用不变。
try:
    from .markdown_render import (
        _md_html, _md_inline, _esc_html, _display_width,
        _fit_display_width, _is_table_sep, _split_row, _table_aligns,
        _table_html, _math_html,
    )
except ImportError:  # 被当成普通脚本运行
    from markdown_render import (
        _md_html, _md_inline, _esc_html, _display_width,
        _fit_display_width, _is_table_sep, _split_row, _table_aligns,
        _table_html, _math_html,
    )

class ChatWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        apply_chat_style(self)
        self.setWindowTitle("和奶龙聊天")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setMinimumSize(470, 520)
        self.resize(460, 560)
        self.setAcceptDrops(True)     # 支持拖图片进窗口

        self._sidebar = None         # 对话历史侧栏（布局阶段创建）
        self._client = None          # 当前 ChatClient
        self._full_reply = ""        # 正在流式拼接的回复
        self._history = []           # [{"role","content","images"?,"files"?}]
        self._session = None         # 当前会话 dict（见 _sessions_load 注释）
        self._sessions_data = None   # 会话表 {"version","active_id","sessions"}
        self._title_client = None    # 自动标题生成线程
        self._memo_client = None     # 前情纪要生成线程（方案一 compaction）
        self._label_client = None    # 人设标签（傲娇奶龙）生成线程
        self._reply_history_indices = {}
        self._code_blocks = {}       # 消息 id -> [代码块文本]（供「复制代码」链接）
        self._thumb_cache = {}       # (path, mtime_ns, size) -> data URL
        self._cfg = ai_config.load_config()
        self._pending_images = []    # 待发送的本地图片路径列表
        self._pending_files = []     # 待发送的文档文件路径列表
        self._file_chips = {}        # 输入框胶囊 id -> 本地路径（与文档对账）
        self._chip_seq = 0           # 胶囊 id 自增序号
        self._attach_hrefs = {}      # "attach:N" -> 本地路径（chip 悬停预览）
        self._attach_hrefs_seq = 0
        self._hover_preview = None   # 悬停附件 chip 时的浮动预览窗（懒创建）
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.timeout.connect(self._flush_streaming_bubble)
        self._stream_pending_text = ""
        self._stream_last_rewrite = 0.0  # 上次整泡重画时刻（渲染式流式节流）
        self._stream_start = None
        self._stream_end = None
        self._stream_bubble_start = None
        self._stream_placeholder = False
        self._stream_trailing_cr = False
        self._stream_generation = 0
        self._stream_view_index = None   # 流式占位在 _history_view_messages 的下标
        self._stream_started_at = None   # 本轮生成开始时刻（算用时）
        # Pi 式 agent 过程透明：步骤块 + 思考流（认真模式/思考模型）
        self._stream_steps = []          # 🔍搜索/📖读网页/💭思考 步骤行
        self._stream_reasoning = ""      # 思考过程累计全文（随完成落历史）
        self._stream_reasoning_shown = False  # 思考区是否已出现在气泡里
        self._stream_mode = "content"    # 当前增量流的段落：reasoning/content
        self._fmt_plain = QTextCharFormat()   # 空格式=文档默认外观（阻断继承）
        self._fmt_muted = QTextCharFormat()   # 思考过程=灰色小字
        self._fmt_muted.setForeground(QBrush(QColor("#8a97b0")))
        self._chat_drag_offset = None

        # 外层：左侧对话历史侧栏（可收起为窄条） + 右侧聊天主体
        from .sessions_panel import SessionsSidebar
        outer = QHBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 10)
        outer.setSpacing(0)
        self._sidebar = SessionsSidebar(None, self)
        self._sidebar.setFixedWidth(SessionsSidebar.WIDTH_COLLAPSED)
        outer.addWidget(self._sidebar)

        right = QWidget()
        root = QVBoxLayout(right)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        outer.addWidget(right, 1)

        # 标题栏（AI Life OS 风：标题右侧一枚橙色小徽标，呼应网页的胶囊 tag）
        bar = TitleBar("和奶龙聊天")
        tag = QLabel("AI 对话")
        tag.setStyleSheet(
            "QLabel{color:#e8862e; background:#fdf1e2;"
            "border:1px solid #f3d9b6; border-radius:8px;"
            "font-size:10px; font-weight:600; padding:1px 8px;}")
        tag.setToolTip("奶龙 AI 对话 · 蓝白新装")
        bar.layout().insertWidget(2, tag)
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setToolTip("关闭聊天窗口")
        btn_close.clicked.connect(self.close)
        bar.add_button(btn_close)
        root.addWidget(bar)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 6, 14, 4)
        body_lay.setSpacing(8)
        root.addWidget(body, 1)

        # 消息区：Qt 原生 QTextBrowser（公式以高清图片内嵌，单一显示模式）
        self._history_view_messages = []
        self._body_lay = body_lay
        self._build_view()

        # 输入区：白色圆角卡片套壳（AI Life OS 卡片风），内含附件按钮 +
        # 输入框 + 发送按钮；附件以胶囊形式直接嵌入输入文本之中
        # （见 _insert_capsules）。卡片样式见 QSS_CHAT 的 #inputCard。
        input_card = QWidget()
        input_card.setObjectName("inputCard")
        input_row = QHBoxLayout(input_card)
        input_row.setContentsMargins(8, 8, 8, 8)
        input_row.setSpacing(8)
        self._btn_image = QPushButton()
        self._btn_image.setProperty("role", "soft")
        self._btn_image.setIcon(icons.icon("plus", "#2b5bd7", 18))
        self._btn_image.setIconSize(QSize(18, 18))
        self._btn_image.setFixedSize(48, 48)
        self._btn_image.setToolTip("添加图片或文件（也可直接拖进窗口，"
                                   "会以胶囊嵌入文本）")
        self._btn_image.setCursor(Qt.PointingHandCursor)
        self._btn_image.clicked.connect(self._pick_files)
        input_row.addWidget(self._btn_image)
        # QTextEdit（而非 QPlainTextEdit）：只有它能内嵌图片字符——
        # 附件胶囊就是文档里的一个图片字符，跟随文本换行/删除。
        self._input = QTextEdit()
        self._input.setAcceptRichText(False)   # 粘贴降级为纯文本
        self._input.setPlaceholderText(
            "跟奶龙说点什么…（Enter 发送，Shift+Enter 换行；"
            "拖入的文件会以胶囊嵌在这里）")
        self._input.setFixedHeight(48)
        # 输入框同样拒收拖放（同 _view）：QTextEdit 也是
        # QAbstractScrollArea，外壳和 viewport 都要关，拖到输入框上的
        # 文件才能上抛到窗口 dropEvent → _add_attachments。
        self._input.setAcceptDrops(False)
        self._input.viewport().setAcceptDrops(False)
        self._input.installEventFilter(self)
        # 胶囊字符被删除（退格/全选清空）→ 待发附件同步移除
        self._input.textChanged.connect(self._sync_chips_with_document)
        input_row.addWidget(self._input, 1)
        self._btn_send = QPushButton("发送")
        self._btn_send.setFixedSize(72, 48)
        self._btn_send.setToolTip("发送消息；生成中点它可停止回复")
        self._btn_send.clicked.connect(self.send)
        input_row.addWidget(self._btn_send)
        body_lay.addWidget(input_card)

        # 工具行（新建对话入口在侧栏；按钮固定高度防垂直挤压。
        # 高度 28：QSS padding 上下各 6px + 13px 字体行高 ≈27px，24 会裁掉文字底部）
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self._btn_brain = QPushButton("大脑设置")
        self._btn_brain.setProperty("role", "ghost")
        self._btn_brain.setIcon(icons.icon("gear", "#2b5bd7", 15))
        self._btn_brain.setIconSize(QSize(15, 15))
        self._btn_brain.setFixedHeight(28)
        self._btn_brain.setToolTip("调整这个奶龙的智能大脑：人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)
        # 认真模式开关：先联网查证再回答，回复带 [n] 编号来源（技术栈方案）
        self._btn_serious = QPushButton("认真模式")
        self._btn_serious.setProperty("role", "ghost")
        self._btn_serious.setIcon(icons.icon("target", "#2b5bd7", 15))
        self._btn_serious.setIconSize(QSize(15, 15))
        self._btn_serious.setFixedHeight(28)
        self._btn_serious.setCursor(Qt.PointingHandCursor)
        # 必须可点选：clicked 信号靠 checked 在开/关间切换；
        # 非 checkable 按钮恒发 checked=False，认真模式将永远开不起来。
        self._btn_serious.setCheckable(True)
        self._btn_serious.setToolTip(
            "认真模式：先联网查证再回答，回答末尾附可点击的来源链接。\n"
            "适合事实/时效性问题；闲聊建议切回普通模式（更活泼也省 token）")
        self._btn_serious.clicked.connect(self._on_serious_clicked)
        tools.addWidget(self._btn_serious)
        self._sync_serious_btn()
        tools.addStretch(1)
        self._lbl_status = QLabel("")
        self._lbl_status.setProperty("role", "hint")
        # 状态长文本不参与宽度分配，避免挤压截断左侧按钮；全文放 tooltip
        self._lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self._lbl_status)
        # 会话累计 token（常驻右侧；学 new-api 仪表盘的客户端微缩版）
        self._lbl_tokens = QLabel("")
        self._lbl_tokens.setProperty("role", "hint")
        self._lbl_tokens.setToolTip("本会话所有回复累计消耗的 tokens")
        tools.addWidget(self._lbl_tokens)
        body_lay.addLayout(tools)

        # 会话初始化：载入上次对话（或迁移旧数据/新建），渲染欢迎语。
        self._session_init()

    # ================= 消息区视图 =================
    def _build_view(self):
        """创建消息区视图（QTextBrowser 原生渲染，单一模式）。"""
        self._view = QTextBrowser()
        self._view.setFrameShape(QFrame.NoFrame)
        self._view.setOpenLinks(False)
        self._view.setOpenExternalLinks(False)
        # 消息区拒收拖放：QTextBrowser 是 QAbstractScrollArea，真正接收
        # 拖放事件的是 viewport（外壳 setAcceptDrops(False) 管不到它，
        # 真机实测仍拖不进文件）——两层都要关，事件才能上抛到窗口。
        self._view.setAcceptDrops(False)
        self._view.viewport().setAcceptDrops(False)
        self._view.setStyleSheet(
            "QTextBrowser{background:transparent; border:none;}")
        self._body_lay.addWidget(self._view, 1)
        self._view.anchorClicked.connect(self._on_anchor_clicked)
        # 悬停在附件 chip 上弹浮动预览（highlighted：进链接发 href、
        # 离开发空串，正好对应「显示/隐藏预览」两个动作）
        self._view.highlighted.connect(self._on_link_hovered)
        self._ensure_avatar_resource()

    def _ensure_avatar_resource(self):
        """注册气泡发送者行头像（奶龙 + 我），56px 原图按 28px 显示（高分屏更清晰）。"""
        try:
            doc = self._view.document()
        except RuntimeError:
            return
        # 奶龙：从待机精灵图切的圆角头像
        url = QUrl("nailong-avatar")
        existing = doc.resource(QTextDocument.ImageResource, url)
        if existing is None or existing.isNull():
            doc.addResource(QTextDocument.ImageResource, url,
                            avatar_mod.load_avatar(56))
        # 「我」：代码绘制的蓝底人形头像（与奶龙同风格对称）
        url_u = QUrl("user-avatar")
        existing_u = doc.resource(QTextDocument.ImageResource, url_u)
        if existing_u is None or existing_u.isNull():
            doc.addResource(QTextDocument.ImageResource, url_u,
                            avatar_mod.load_user_avatar(56))

    def _view_is_built(self):
        return getattr(self, "_view", None) is not None

    def _on_anchor_clicked(self, url):
        """轻量模式链接：copy: 复制代码块 / copymsg: 复制整条回复 /
        delmsg: 删除回复及提问 / retry: 重试失败回复 / file: 打开文件。"""
        if url.scheme() == "attach":
            return          # 附件 chip：悬停即预览，点击不导航
        if url.scheme() == "copy":
            # 复制代码块（copy:<消息id>:<块下标>）
            key, _, idx_s = url.toString()[len("copy:"):].partition(":")
            blocks = self._code_blocks.get(key) or []
            try:
                idx = int(idx_s.split("#")[0])
                code_text = blocks[idx]
            except (ValueError, IndexError):
                return
            QApplication.clipboard().setText(code_text)
            self._flash_feedback("代码已复制")
        elif url.scheme() == "copymsg":
            # 复制整条 AI 回复的原文（Markdown 源文本，非渲染后的 HTML）
            mid = url.toString()[len("copymsg:"):].split("#")[0]
            mapping = self._reply_history_indices.get(mid)
            idx = mapping.get("assistant") if mapping else None
            if not isinstance(idx, int) or not (0 <= idx < len(self._history)):
                return
            content = self._history[idx].get("content")
            if isinstance(content, list):
                content = _flatten_for_model(self._history[idx]).get(
                    "content", "")
            QApplication.clipboard().setText(str(content or ""))
            self._flash_feedback("已复制到剪贴板")
        elif url.scheme() == "delmsg":
            # 删除这条回复 + 它对应的提问（一对）
            self._delete_reply_pair(
                url.toString()[len("delmsg:"):].split("#")[0])
        elif url.scheme() == "retry":
            self._retry_failed(
                url.toString()[len("retry:"):].split("#")[0])
        elif url.scheme() == "file":
            path = Path(url.toLocalFile())
            if path.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif url.scheme() in ("http", "https"):
            # 认真模式来源链接：系统浏览器打开
            QDesktopServices.openUrl(url)

    # ================= 附件 chip 悬停预览 =================
    def _on_link_hovered(self, link):
        """鼠标悬停消息区链接：attach: 开头 = 附件 chip → 弹浮动预览；
        悬停其它链接或移开（发空串）→ 收起预览。"""
        s = str(link or "")
        path = self._attach_hrefs.get(s) if s.startswith("attach:") else None
        if path and Path(path).exists():
            self._show_attach_preview(path)
        else:
            self._hide_attach_preview()

    def _show_attach_preview(self, path):
        """在鼠标附近弹出无边框小窗：图片显示大图，文件显示信息卡。"""
        p = Path(path)
        if self._hover_preview is None:
            lbl = QLabel("", self, Qt.Tool | Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint)
            lbl.setStyleSheet(
                "QLabel{background:#ffffff; border:1px solid #c9d8ee;"
                " border-radius:8px; padding:8px; color:#33415e;}")
            self._hover_preview = lbl
        lbl = self._hover_preview
        if p.suffix.lower() in IMAGE_EXTS:
            pm = QPixmap(str(p))
            if pm.isNull():
                self._hide_attach_preview()
                return
            pm = pm.scaled(280, 280, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
            lbl.setPixmap(pm)
            lbl.resize(pm.size() + QSize(16, 16))   # QSS padding 8px 四周
        else:
            try:
                meta = describe_file(str(p))
            except Exception:
                meta = {"icon": "📄", "name": p.name, "kind": "",
                        "size": ""}
            size = meta.get("size") or ""
            lbl.setText('<div style="font-size:26px;">%s</div>'
                        '<div style="font-size:14px;"><b>%s</b></div>'
                        '<div style="font-size:12px; color:#888888;">%s%s</div>'
                        % (meta.get("icon", "📄"),
                           _esc_html(meta.get("name") or p.name),
                           _esc_html(str(meta.get("kind") or "").upper()),
                           (" · " + size) if size else ""))
            lbl.adjustSize()
        # 显示在鼠标附近并整体收进屏幕内
        g = QCursor.pos()
        screen = QApplication.screenAt(g) or QApplication.primaryScreen()
        if screen is not None:
            av = screen.availableGeometry()
            x = max(min(g.x() + 18, av.right() - lbl.width() - 4),
                    av.left() + 4)
            y = max(min(g.y() + 18, av.bottom() - lbl.height() - 4),
                    av.top() + 4)
            lbl.move(x, y)
        lbl.show()
        lbl.raise_()

    def _hide_attach_preview(self):
        if self._hover_preview is not None and self._hover_preview.isVisible():
            self._hover_preview.hide()

    def _flash_feedback(self, text):
        """操作反馈：状态栏 + 鼠标附近气泡双保险（状态栏可能被忽略）。"""
        self._set_status(text)
        try:
            QToolTip.showText(QCursor.pos(), text, self)
        except RuntimeError:
            pass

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
        self._cfg = self._effective_cfg()
        self._sync_serious_btn()   # 认真模式按钮跟随最新配置
        if ai_config.is_logged_in(self._cfg):
            if not was_logged and not self._history:
                self.show_bubble("咔嚓——大脑通电成功！快问我点什么～")
            self._set_status("")
        else:
            self._set_status("未登录：点「大脑设置」填 API Key 就能聊啦")
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    # ================= 附件输入（图片 + 文件） =================
    def _pick_files(self):
        if self._attachment_count() >= MAX_ATTACHMENTS:
            self._set_status("一次最多带 %d 个附件哦" % MAX_ATTACHMENTS)
            return
        room = MAX_ATTACHMENTS - self._attachment_count()
        paths, _f = QFileDialog.getOpenFileNames(
            self, "选择图片或文件（可多选）", "",
            "常用文件 (*.png *.jpg *.jpeg *.webp *.gif *.bmp "
            "*.md *.markdown *.txt *.log *.csv *.json *.xml *.yml *.yaml "
            "*.py *.js *.ts *.jsx *.tsx *.java *.c *.h *.cpp *.hpp *.cs "
            "*.go *.rs *.rb *.php *.sh *.sql *.html *.css *.ipynb "
            "*.docx *.pptx *.xlsx *.pdf *.rtf *.doc *.odt);;"
            "所有文件 (*)")
        self._add_attachments(paths[:room])

    def _attachment_count(self):
        return len(self._pending_images) + len(self._pending_files)

    def _add_attachments(self, paths):
        """把拖入/选择的文件分流：图片进 _pending_images，文档进
        _pending_files；新增的以胶囊图片字符嵌入输入框光标处。"""
        added_paths = []
        unsupported = []
        for p in paths:
            if not p:
                continue
            if self._attachment_count() >= MAX_ATTACHMENTS:
                self._set_status("一次最多带 %d 个附件哦" % MAX_ATTACHMENTS)
                break
            path = Path(p)
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix in IMAGE_EXTS:
                pending, dup = self._pending_images, (p in self._pending_images)
            elif suffix in _SUPPORTED_EXTS:
                pending, dup = self._pending_files, (p in self._pending_files)
            else:
                unsupported.append(path.name)
                continue
            if dup:
                continue
            pending.append(str(p))
            added_paths.append(str(p))
        if added_paths:
            self._insert_capsules(added_paths)
            if unsupported:
                self._set_status("已添加 %d 个附件；「%s」类型暂不支持"
                                 % (len(added_paths), "、".join(unsupported[:3])))
            else:
                self._set_status("")
        elif unsupported:
            self._set_status("暂不支持「%s」这类文件（图片/md/docx/pptx/xlsx/pdf/代码等可以）"
                             % "、".join(unsupported[:3]))

    def _file_meta(self, path):
        return describe_file(path)

    # ================= 输入框内嵌附件胶囊 =================
    def _capsule_pixmap(self, path, is_image):
        """渲染输入框内嵌的附件胶囊位图（QPainter 画，视觉与气泡 chip
        同风格：浅灰圆角底 + 图标 + 文件名[类型]）。按 2x 渲染保证
        高分屏清晰，QTextImageFormat 里写逻辑尺寸。"""
        label = _input_capsule_label(path, is_image)
        font = QFont(self._input.font())
        font.setPixelSize(10)
        font.setBold(True)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(label)
        icon_w = 12
        # 胶囊高 20px ≈ 输入框 13px 字号的行高（约 17-18px）略高一点，
        # 配合 QTextImageFormat.AlignBottom 底对齐，与文字视觉居中
        h = 20
        w = 8 + icon_w + 4 + text_w + 8
        dpr = 2.0
        pm = QPixmap(int(w * dpr), int(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(0.5, 0.5, w - 1, h - 1)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#eef3fa"))
            p.drawRoundedRect(rect, 8, 8)
            p.setPen(QPen(QColor("#ccd9ec"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect, 8, 8)
            # 图标：图片用真实缩略图，文档用 emoji
            if is_image:
                thumb = QPixmap(str(path))
                if not thumb.isNull():
                    thumb = thumb.scaled(icon_w, icon_w, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation)
                    p.drawPixmap(8, (h - thumb.height()) // 2, thumb)
                else:
                    self._draw_capsule_icon(p, font, 8, icon_w, h, "🖼")
            else:
                self._draw_capsule_icon(
                    p, font, 8, icon_w, h, _input_capsule_label(path, False)[0])
            p.setFont(font)
            p.setPen(QColor("#2b4a7a"))
            p.drawText(QRect(8 + icon_w + 4, 0, text_w + 2, h),
                       Qt.AlignVCenter | Qt.AlignLeft, label)
        finally:
            p.end()
        return pm

    @staticmethod
    def _draw_capsule_icon(p, font, x, icon_w, h, icon):
        icon_font = QFont(font)
        icon_font.setPixelSize(11)
        icon_font.setBold(False)
        p.setFont(icon_font)
        p.setPen(QColor("#3a3a3c"))
        p.drawText(QRect(x, 0, icon_w, h), Qt.AlignCenter, icon)

    def _insert_capsules(self, paths):
        """把新加入的附件以胶囊形式插入输入框光标处（用户要求：胶囊
        直接嵌入对话文本之中，而不是悬浮在输入框上方）。

        每个胶囊是文档里的一个内联图片字符（QTextImageFormat，资源名
        chip:<id>），跟文字一起换行、删除；退格删掉胶囊字符即移除
        附件——_sync_chips_with_document 在 textChanged 里对账。
        """
        cursor = self._input.textCursor()
        for p in paths:
            is_image = Path(p).suffix.lower() in IMAGE_EXTS
            cid = "c%d" % self._chip_seq
            self._chip_seq += 1
            self._file_chips[cid] = str(p)
            pm = self._capsule_pixmap(p, is_image)
            name = "chip:%s" % cid
            self._input.document().addResource(
                QTextDocument.ImageResource, QUrl(name), pm)
            fmt = QTextImageFormat()
            fmt.setName(name)
            dpr = pm.devicePixelRatio() or 1.0
            fmt.setWidth(pm.width() / dpr)
            fmt.setHeight(pm.height() / dpr)
            # 底对齐：胶囊底边贴行底（而非默认的坐在基线上），
            # 与 13px 输入文字视觉居中，不再「浮」在文字上方
            fmt.setVerticalAlignment(QTextCharFormat.AlignBottom)
            fmt.setToolTip(str(p))    # 悬停胶囊可看完整路径
            cursor.insertImage(fmt)
            cursor.insertText(" ")
        self._input.setTextCursor(cursor)
        self._input.setFocus()

    def _doc_chip_ids(self):
        """扫描输入文档，返回仍存在的胶囊 id 集合。"""
        found = set()
        block = self._input.document().firstBlock()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fmt = it.fragment().charFormat()
                if fmt.isImageFormat():
                    name = fmt.toImageFormat().name()
                    if name.startswith("chip:"):
                        found.add(name[len("chip:"):])
                it += 1
            block = block.next()
        return found

    def _sync_chips_with_document(self):
        """输入文档变化后对账：胶囊字符被删掉 = 对应附件被移除。

        用户直接在文本里退格删除胶囊（或全选清空），待发附件列表
        跟着更新——胶囊与附件状态永远一致，无需独立的 ✕ 按钮。
        """
        if not self._file_chips:
            return
        present = self._doc_chip_ids()
        for cid, path in list(self._file_chips.items()):
            if cid in present:
                continue
            del self._file_chips[cid]
            if path in self._pending_images:
                self._pending_images.remove(path)
            if path in self._pending_files:
                self._pending_files.remove(path)

    def _clear_pending_images(self):
        self._pending_images = []

    def _clear_pending_attachments(self):
        self._pending_images = []
        self._pending_files = []
        self._file_chips = {}

    def _thumb_data_url(self, path, side=320):
        """聊天页内嵌预览：缩略图转 base64 data URL（按文件缓存）。"""
        path = str(path)
        try:
            st = Path(path).stat()
            key = (str(path), st.st_mtime_ns, st.st_size)
        except OSError:
            return ""
        cached = self._thumb_cache.get(key)
        if cached is not None:
            return cached
        url = ""
        pm = QPixmap(path)
        if not pm.isNull():
            scaled = pm.scaled(side, side, Qt.KeepAspectRatio,
                               Qt.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            scaled.save(buf, "PNG")
            url = "data:image/png;base64," + base64.b64encode(
                bytes(buf.data())).decode("ascii")
        self._thumb_cache[key] = url
        return url

    # ---- 拖放观测：真机拖不进时靠 [DND] 日志定位事件是否到达 Qt 层 ----
    @staticmethod
    def _dnd_log(msg):
        try:
            import sys as _sys
            print("[DND] %s" % msg, file=_sys.stderr, flush=True)
        except Exception:
            pass

    def dragEnterEvent(self, e: QDragEnterEvent):
        md = e.mimeData()
        self._dnd_log("dragEnter urls=%s formats=%s"
                      % (md.hasUrls(), [f for f in md.formats()][:5]))
        if md.hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e: QDragMoveEvent):
        # 技术栈方案关键坑（macOS/Qt）：dragEnterEvent 与 dragMoveEvent
        # 必须同时放行——拖拽悬停期间 Qt 持续发 QDragMoveEvent，只在
        # enter 里接受的话，macOS 上移动一下鼠标投放就被判定为拒绝，
        # dropEvent 永远不触发（此前拖不进的真因）。
        # 不打日志：悬停期间高频触发，会刷爆日志文件。
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e: QDropEvent):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        self._dnd_log("drop %d 个文件: %s" % (len(paths), paths[:3]))
        if paths:
            self._add_attachments(paths)
        e.acceptProposedAction()

    def showEvent(self, e):
        super().showEvent(e)
        # macOS/Qt5 保险：个别场景下窗口显示前设置的 acceptDrops 对应的
        # NSView 拖放注册会在显示时被重置——显示后再确认一次（幂等）。
        if not self.acceptDrops():
            self._dnd_log("show 后 acceptDrops 被重置，重新开启")
            self.setAcceptDrops(True)
        # macOS 原生拖放桥（幂等）：Qt 的 pasteboard 转换在新系统上对
        # Finder 拖拽读不到内容（详见 dnd_bridge 模块注释）——桥在
        # ObjC 层直接接管 QNSView 拖放回调并回调 _add_attachments。
        try:
            from . import dnd_bridge
            dnd_bridge.set_logger(self._dnd_log)
            dnd_bridge.install_for_window(self, self._add_attachments)
        except Exception as exc:
            self._dnd_log("原生桥安装异常: %s" % exc)

    # ================= 发送 =================
    def send(self):
        # toPlainText() 会把内嵌胶囊图片字符输出为 U+FFFC（对象占位符）；
        # 附件内容走独立的文件块/图片通道，这里只留纯文字
        text = self._input.toPlainText().replace("\ufffc", "").strip()
        images = list(self._pending_images)
        files = list(self._pending_files)
        if not text and not images and not files:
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

        # 提取文件文本，作为附件块拼进消息（模型即可读到文档内容）
        files_meta = []
        file_blocks = []
        failed = []
        for p in files:
            meta = self._file_meta(p)
            body, note = extract_text(p)
            if body is None:
                failed.append("%s（%s）" % (meta["name"], note))
                continue
            header = "[附件文件 %s · %s]%s" % (
                meta["name"], meta["kind"].upper(),
                (" " + note) if note else "")
            file_blocks.append("%s\n%s\n[/附件结束]" % (header, body))
            files_meta.append(meta)
        if failed:
            self._set_status("这些文件无法读取，已跳过：%s" % "；".join(failed[:2]))
        if files_meta and not text and not images and not file_blocks:
            return
        file_text = "\n\n".join(file_blocks)
        full_text = text
        if file_text:
            full_text = (text + "\n\n" + file_text) if text else file_text

        # 组装消息：有图 -> vision 数组；无图 -> 纯文本
        if images:
            try:
                content = build_image_content(full_text, images)
            except ChatError as e:
                self._set_status(str(e))
                return
        else:
            content = full_text

        # 在创建新消息前刷新配置，避免人设变化重绘时抹掉流式气泡。
        self.refresh_config()
        self._input.clear()
        self._clear_pending_attachments()
        # 纯文件消息不再把文件名重复进文字——文件以 chip 胶囊展示
        bubble_text = text or ""
        self._append_bubble("user", bubble_text, image_paths=images,
                            files=files_meta)
        user_entry = {"role": "user", "content": content}
        if images:
            user_entry["images"] = [str(p) for p in images]
        if files_meta:
            user_entry["files"] = files_meta
        self._history.append(user_entry)
        self._trim_history()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._session_sync()
        self._sync_reply_history_indices()
        self._launch_request(content)

    def _launch_request(self, content):
        """对当前 _history（末尾应是一条 user 消息）发起新一轮请求。

        send() 与错误气泡的「↻ 重试」共用：挂 pending 气泡、构建
        模型历史、启动 ChatClient、把发送按钮切为「■ 停止」。
        """
        self._full_reply = ""
        self._stream_generation += 1
        generation = self._stream_generation
        # Pi 式 agent 过程区：本轮的步骤行与思考流从头累计
        self._stream_steps = []
        self._stream_reasoning = ""
        self._stream_reasoning_shown = False
        self._stream_mode = "content"
        import time as _time
        self._stream_started_at = _time.time()   # 完成后展示用时
        self._reset_stream_pending()
        self._append_bubble("assistant", THINKING_TEXT, pending=True)
        self._set_status("")

        # 发给模型的历史：先压成纯文本（vision→text，省 token 防旧图反复
        # 上传），再按 token 预算拼装——超预算部分滚动成「前情纪要」
        # （方案一 compaction），取代旧的固定 20 条硬截断；
        # 末条 user 消息由 content 单独传入，不重复进 history。
        flat = [_flatten_for_model(m) for m in self._history]
        if flat and self._history and self._history[-1].get("role") == "user":
            flat = flat[:-1]
        memo = self._session.get("memo") if self._session else None
        serious = bool(self._cfg.get("serious_mode"))
        if serious:
            # 认真模式隔离：闲聊期滚动生成的前情纪要可能固化人设语气
            # （卖萌、零食梗），不注入；认真期间也不生成/保存新纪要
            # （summarize=None → 超预算退化为纯截断）。关掉认真模式后
            # 闲聊纪要原样保留，两侧互不污染。
            memo = None
            summarize = None
        else:
            summarize = self._make_memo
        history, new_memo = build_model_history(
            flat, self._cfg, memo=memo, summarize=summarize)
        if self._session is not None and new_memo is not None:
            self._session["memo"] = new_memo
            try:
                _sessions_save(self._sessions_data)
            except Exception:
                pass
        self._client = ChatClient(self._cfg, history, content)
        self._client.sig_delta.connect(
            lambda piece: self._on_delta(piece) if generation == self._stream_generation else None)
        self._client.sig_done.connect(
            lambda full: self._on_done(full) if generation == self._stream_generation else None)
        self._client.sig_failed.connect(
            lambda msg: self._on_failed(msg) if generation == self._stream_generation else None)
        # 认真模式过程透明：🔍 正在搜索 / 📖 正在读取网页 → 状态栏 +
        # 待回复气泡顶部的 agent 步骤块（多轮过程可见）
        self._client.sig_status.connect(
            lambda msg: self._on_client_status(msg)
            if generation == self._stream_generation else None)
        # 思考模型（DeepSeek R1 等）的 reasoning 流：灰色小字实时展示。
        # 测试替身可能没有该信号，用 getattr 兜底。
        sig_reasoning = getattr(self._client, "sig_reasoning", None)
        if sig_reasoning is not None:
            sig_reasoning.connect(
                lambda piece: self._on_reasoning(piece)
                if generation == self._stream_generation else None)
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

    def _on_client_status(self, msg):
        """工具轮过程状态：状态栏 + 待回复气泡顶部的 agent 步骤块。"""
        if msg and self._stream_start is not None:
            if not self._stream_steps or self._stream_steps[-1] != msg:
                self._stream_steps.append(msg)
                self._rewrite_pending_bubble()
        self._set_status(msg)

    def _on_reasoning(self, piece):
        """思考模型的 reasoning 流：灰色思考区实时流入待回复气泡。

        首个思考增量到达时立即重画气泡（步骤块 + 思考区标签）；之后
        标记脏区，由 30ms 合批定时器驱动整泡重画（渲染式流式统一走
        _rewrite_pending_bubble，见 _flush_streaming_bubble）。
        """
        if not piece or self._stream_start is None:
            return
        if not self._stream_reasoning_shown:
            self._stream_reasoning_shown = True
            self._stream_mode = "reasoning"
        if not self._stream_steps or self._stream_steps[-1] != "思考中":
            self._stream_steps.append("思考中")
            self._rewrite_pending_bubble()
        self._stream_reasoning += piece
        self._stream_pending_text += piece   # 脏标记：驱动定时器重画
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _on_delta(self, piece):
        if not piece or self._stream_start is None:
            return
        piece = piece.replace("\r\n", "\n").replace("\r", "\n")
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"):
            # 思考流 → 正文：思考文本由气泡前置区块（reasoning）承载，
            # 正文走渲染路径，不再需要往正文流里插分隔线
            self._stream_mode = "content"
            if not self._stream_steps or self._stream_steps[-1] != "组织回答":
                self._stream_steps.append("组织回答")
                self._rewrite_pending_bubble()
        self._full_reply += piece
        self._stream_pending_text += piece   # 脏标记：驱动定时器重画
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
        reply_view_index = self._stream_view_index
        err = "⚠️ " + msg
        self._replace_pending_bubble(err, error=True)
        self._history.append({"role": "assistant", "content": err})
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError:
                pass
        self._session_sync()
        self._reset_send_button()

    def _finish_reply(self):
        reply_view_index = self._stream_view_index
        usage = self._client.usage if self._client is not None else None
        tokens = _usage_to_tokens(usage, self._full_reply)
        # 认真模式：本次回答引用的来源（气泡底部可点击链接）
        sources = list(getattr(self._client, "sources", []) or []) \
            if self._client is not None else []
        # 思考模型的思考过程全文（气泡上方灰色块 + 历史留存）
        reasoning = str(getattr(self._client, "reasoning_text", "") or "") \
            if self._client is not None else ""
        # 生成用时（气泡上方「✓ 已完成 · 用时 X 秒」）
        elapsed = None
        if self._stream_started_at:
            import time as _time
            elapsed = max(0.0, _time.time() - self._stream_started_at)
        self._replace_pending_bubble(self._full_reply, tokens=tokens,
                                     sources=sources, reasoning=reasoning,
                                     elapsed=elapsed)
        entry = {"role": "assistant", "content": self._full_reply,
                 "tokens": tokens}
        if elapsed is not None:
            entry["elapsed"] = round(elapsed, 1)   # 重开会话仍显示用时
        if sources:
            # 历史里保留来源元数据（重开会话引用仍可点）；
            # _flatten_for_model 发给模型时只留 role/content，不膨胀
            entry["sources"] = sources
        if reasoning:
            entry["reasoning"] = reasoning   # 重开会话仍可见思考过程
        self._history.append(entry)
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", True):
            _history_save(self._history)
        self._session_sync()
        self._ensure_title()
        self._ensure_persona_label()
        self._update_token_total()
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

    def _retry_failed(self, mid):
        """错误气泡上的「↻ 重试」：撤掉失败回复，对原提问重新请求。

        学 one-api/gpt-load 的失败容错思想，但重试决定权交给用户：
        失败回复（红色气泡）删除后保留原提问，直接对现有历史再发起
        一轮请求——不重复追加提问气泡。
        """
        busy = self._stream_start is not None or (
            self._client is not None and self._client.isRunning())
        if busy:
            self._set_status("奶龙还在回复中，稍后再试")
            return
        mapping = self._reply_history_indices.get(mid)
        if not mapping:
            return
        a_idx = mapping.get("assistant")
        if not isinstance(a_idx, int) or not (0 <= a_idx < len(self._history)):
            return
        view_idx = next(
            (i for i, m in enumerate(self._history_view_messages)
             if m.get("id") == mid), None)
        if view_idx is None or not self._history_view_messages[view_idx].get("error"):
            return
        last = self._history[a_idx - 1] if a_idx > 0 else None
        if not isinstance(last, dict) or last.get("role") != "user":
            self._set_status("找不到这条回复对应的提问，无法重试")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_brain()
            return
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return
        # 撤掉失败回复（历史 + 视图），原提问保留在历史末尾
        del self._history[a_idx]
        del self._history_view_messages[view_idx]
        self._sync_reply_history_indices()
        self._render_native_history()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._session_sync()
        # 直接重发原提问的 content（纯文本或 vision 数组均可）
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", content)
        self._launch_request(content)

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

    def _attachment_chip_html(self, path, is_image=False, meta=None):
        """附件 chip：浅灰小胶囊（图标 + 文件名 + 类型），内嵌在消息
        文字流里，视觉宽度基本固定（约三分之一对话区）。

        文件名按显示宽度（全角=2 半角=1）截断出固定预算，末尾固定
        带「[类型]」后缀。悬停弹预览：包在 <a href="attach:N"> 里，
        highlighted 信号拿到 href 后查 _attach_hrefs 找到本地路径。
        QTextBrowser 的 HTML 子集不支持圆角/内边距，用 &nbsp; 撑出
        胶囊感。
        """
        path = str(path or "")
        meta = meta or {}
        name = meta.get("name") or (Path(path).name if path else "图片")
        kind = (meta.get("kind") or Path(path).suffix.lstrip(".")
                or ("图片" if is_image else "文件")).upper()
        body_budget = 14                       # 显示宽度预算（半角单位）
        shown = _fit_display_width(name, body_budget)
        shown = "%s[%s]" % (shown, kind[:6])   # 末尾固定显示类型
        if is_image and path:
            icon = ('<img src="%s" width="16" height="16">'
                    % Path(path).as_posix())
        else:
            icon = meta.get("icon") or ("🖼" if is_image else "📄")
        href = "attach:%d" % self._attach_hrefs_seq
        self._attach_hrefs[href] = path
        self._attach_hrefs_seq += 1
        return ('<a href="%s" style="color:#2b4a7a; '
                'background-color:#eef3fa;">&nbsp;%s&nbsp;<b>%s</b>&nbsp;</a>'
                % (href, icon, _esc_html(shown)))

    def _greeting_hero_html(self, text):
        """空会话问候：AI Life OS 式 hero 卡——顶部主蓝细条 + 橙色眉标
        + 藏青大标题 + 蓝灰副行，替代普通欢迎气泡（截图同款观感）。"""
        title = _esc_html(text or "嗨！有什么想聊的尽管说～")
        return (
            '<table width="100%%" cellspacing="0" cellpadding="0" '
            'border="1" bordercolor="#dfe8f4" bgcolor="#ffffff">'
            '<tr><td bgcolor="#2b5bd7">'
            '<div style="font-size:4px;">&nbsp;</div></td></tr>'
            '<tr><td style="padding:16px;">'
            '<div style="color:#e8862e; font-size:10px; font-weight:600;">'
            'WITH NAILONG · EVERY DAY</div>'
            '<div style="font-size:20px; font-weight:700; color:#16294d;'
            ' margin:6px 0 4px 0;">%s</div>'
            '<div style="font-size:12px; color:#8294b4;">'
            '随手聊天 · 发图片 · 丢文档进来问</div>'
            '</td></tr></table>') % title

    def _bubble_html(self, role, text, pending=False, error=False,
                     image_paths=None, files=None, message_id=None,
                     tokens=None, sources=None, steps=None, reasoning=None,
                     elapsed=None, greeting=False):
        # 问候卡（空会话欢迎语）走 hero 渲染，不进普通气泡管线
        if greeting and role == "assistant" and not error and not pending:
            return self._greeting_hero_html(text)
        # 发送者行：奶龙用圆角头像图；「我」右侧显示人形头像
        if role == "assistant":
            who = ('<img src="nailong-avatar" width="28" height="28">'
                   ' <span style="vertical-align:middle;">奶龙</span>')
            color = "#c0392b" if error else "#33415e"
        else:
            who = ('<img src="user-avatar" width="28" height="28">'
                   ' <span style="vertical-align:middle;">我</span>')
            color = "#1f3a66"
        # 流式期间同样走渲染（用户要求「先渲染再流式输出」）：每个
        # 批次到达后整泡重画 Markdown/公式渲染结果，而非先吐纯文本
        # 最后一次性渲染。复制代码登记与「复制代码」链接留到完成后。
        code_sink = [] if (role == "assistant" and not error
                           and not pending) else None
        if role == "assistant" and not error and not pending:
            # 助手回复（已完成）：Markdown 渲染（代码块登记供「复制代码」）
            shown = self._math_markdown_html(
                text or "", code_key=message_id, code_sink=code_sink)
            if message_id:
                self._code_blocks[message_id] = code_sink
        elif role == "assistant" and pending:
            # 流式中的助手回复：增量先经文本级渲染再上屏；公式按原始
            # LaTeX 高亮显示（不做 WebEngine 位图渲染，杜绝重入风暴），
            # 完成后 _replace_pending_bubble 才渲染成图片
            shown = self._math_markdown_html(text or "", math_images=False)
        elif role == "user" and not error:
            # 用户消息：纯文本排版，但同样渲染闭合公式
            shown = self._math_plain_html(text or "")
        else:
            # 错误提示：纯文本 + 换行
            shown = _esc_html(text or "").replace("\n", "<br>")
        if pending:
            shown += '<span style="color:#2b5bd7;">▍</span>'
        # Pi 式 agent 过程区（流式中）：步骤行（🔍搜索/📖读网页/💭思考）
        # + 分隔线，置于正文之前——多轮工具调用过程对用户透明。
        pre = []
        if pending and role == "assistant":
            # 生成状态行：回答生成期间固定显示在回答上部（用户要求）
            pre.append('<div style="color:#e8862e; font-size:11px;'
                       ' font-weight:600;">生成中…</div>')
        elif (role == "assistant" and not error and not pending
                and elapsed):
            # 完成状态行：已完成 + 用时（随历史沉淀，重开仍可见）
            try:
                secs = max(0.0, float(elapsed))
            except (TypeError, ValueError):
                secs = 0.0
            pre.append('<div style="color:#94a3bd; font-size:11px;">'
                       '✓ 已完成 · 用时 %.1f 秒</div>' % secs)
        if pending and steps:
            for s in steps:
                pre.append('<div style="color:#8a99b0; font-size:11px;">%s'
                           '</div>' % _esc_html(s))
            pre.append('<div style="color:#d9e3f2; font-size:10px;">'
                       '────────────</div>')
        # 思考过程：流式中是前置区块（正文随后流式插入）；完成后沉淀
        # 为回答上方的灰色小字块（展示截断 600 字，全文存历史）。
        if reasoning is not None and role == "assistant":
            r = reasoning if len(reasoning) <= 600 else reasoning[:600] + "……"
            block = ('<div style="color:#93a1b8; font-size:11px;">'
                     '思考过程：%s</div>'
                     % _esc_html(r).replace("\n", "<br>"))
            if pending:
                pre.append(block)
            else:
                shown = block + shown
        if pre:
            shown = "".join(pre) + shown
        # 附件 chip：文件/图片以「图标+文件名」小胶囊内嵌文字流，
        # 悬停出预览（attach: 链接 + highlighted 信号）。
        chips = []
        for p in (image_paths or []):
            chips.append(self._attachment_chip_html(p, is_image=True))
        for f in (files or []):
            chips.append(self._attachment_chip_html(
                f.get("path") or "", is_image=False, meta=f))
        chip_html = (" ".join(chips) + "&nbsp;") if chips else ""
        # 气泡：奶龙回复=白色卡片容器靠左；我=浅蓝卡片容器靠右
        # （豆包式；表格 align="right" 实证生效 → QTextTableFormat 对齐）。
        # 流式/错误=色块（流式受 UTF-16 位置追踪限制，不能包表格）。
        if role == "assistant" and not error and not pending:
            body = ('<table width="100%%" cellspacing="0" cellpadding="8" '
                    'border="1" bordercolor="#dfe8f4" bgcolor="#ffffff">'
                    '<tr><td>%s%s</td></tr></table>') % (chip_html, shown)
        elif role == "user" and not error:
            body = ('<table align="right" width="72%%" cellspacing="0" '
                    'cellpadding="8" border="1" bordercolor="#d4e3f8" '
                    'bgcolor="#e9f1fd"><tr><td><span style="color:%s;">'
                    '%s%s</span></td></tr></table>') % (color, chip_html,
                                                        shown)
        else:
            bg = "#fdecec" if error else "#eef4ff"
            body = ('<span style="background-color:%s; color:%s;">%s%s</span>'
                    ) % (bg, color, chip_html, shown)
        if not body.strip():
            body = ('<span style="background-color:#eef4ff; color:%s;">'
                    '（图片）</span>') % (color,)
        # 本次回复的 token 消耗（气泡下方小字）
        if role == "assistant" and not pending and not error and tokens:
            try:
                total = int(tokens.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
            if total > 0:
                if tokens.get("estimated"):
                    tip = "本次回复约消耗 %d tokens" % total
                else:
                    tip = ("本次消耗 %d tokens（提问 %d + 回复 %d）"
                           % (total, int(tokens.get("prompt") or 0),
                              int(tokens.get("completion") or 0)))
                body += ('<div style="font-size:10px; color:#9aa9c2;'
                         ' margin-top:2px;">%s</div>' % tip)
        # 认真模式来源引用区：[n] 编号链接，点击用系统浏览器打开
        if (sources and role == "assistant" and not pending
                and not error):
            cite = []
            for i, s in enumerate(sources[:8]):
                if not isinstance(s, dict) or not (s.get("url") or ""):
                    continue
                title = str(s.get("title") or s.get("url") or "来源")
                t = title if len(title) <= 34 else title[:33] + "…"
                cite.append('<a href="%s" style="color:#2b5bd7;'
                            ' font-size:11px;">[%d] %s</a>'
                            % (_esc_html(str(s.get("url"))), i + 1,
                               _esc_html(t)))
            if cite:
                body += ('<div style="margin-top:4px; color:#9aa9c2;'
                         ' font-size:11px;">来源：%s</div>'
                         % "&nbsp;".join(cite))
        # 动作行：独立小按钮（复制 / 删除 / 失败重试）。
        # 删除=连着上面的提问一起删（一对）；多选模式已按需求移除。
        if message_id:
            links = []
            if role == "assistant" and not error and not pending:
                links.append('<a href="copymsg:%s" style="color:#2b5bd7;'
                             ' background:#eef4fe; border:1px solid #cfdff6;'
                             ' font-size:11px; text-decoration:none;">'
                             '⧉ 复制</a>' % message_id)
            if role == "assistant" and error:
                links.append('<a href="retry:%s" style="color:#c0392b;'
                             ' background:#fdf0ee; border:1px solid #ecc8c2;'
                             ' font-size:11px; text-decoration:none;">'
                             '↻ 重试</a>' % message_id)
            links.append('<a href="delmsg:%s" style="color:#a2402c;'
                         ' background:#faf1ee; border:1px solid #e8cfc6;'
                         ' font-size:11px; text-decoration:none;">'
                         '删除</a>' % message_id)
            body += ('<div style="margin-top:3px;">%s</div>'
                     % '&nbsp;&nbsp;'.join(links))
        # 发送者行：奶龙靠左（名字=点缀橙）；我靠右（名字=蓝灰）。注意
        # append() 会丢弃 div 的 align/text-align（实验实证），所以右
        # 对齐用无边框小表格实现。
        name_color = "#e8862e" if role == "assistant" else "#7d8db1"
        if role == "assistant":
            head = ('<div><span style="font-size:11px; color:%s;">'
                    '%s</span></div>') % (name_color, who)
        else:
            head = ('<table align="right" border="0" cellspacing="0" '
                    'cellpadding="0"><tr><td><span style="font-size:11px; '
                    'color:%s;">%s</span></td></tr></table>') % (name_color,
                                                                 who)
        return '<div style="margin:6px 0;">%s%s</div>' % (head, body)

    def _append_bubble(self, role, text, pending=False, error=False,
                       image_paths=None, files=None, ghost=False):
        """ghost=True 表示不进入 _history 的提示气泡（欢迎语等），
        不参与「回复 <-> 历史」配对，也不会被删除操作命中。"""
        if not pending and self._stream_start is not None:
            self._flush_streaming_bubble()
        # 公共：维护逻辑消息列表
        message = {"role": role, "text": text or "", "error": bool(error)}
        # ghost 气泡（欢迎语等）不分配 id：不显示“选择删除”入口
        if role == "assistant" and not pending and not ghost:
            message["id"] = uuid.uuid4().hex
        if ghost:
            message["ghost"] = True
        paths = [str(p) for p in (image_paths or [])]
        if paths:
            message["images"] = paths
            message["thumbs"] = [self._thumb_data_url(p) for p in paths]
        if files:
            message["files"] = list(files)
        self._history_view_messages.append(message)
        if pending:
            self._stream_view_index = len(self._history_view_messages) - 1

        # 写入 QTextDocument
        self._ensure_image_resources(paths)
        start, end = self._append_html_region(self._bubble_html(
            role, text, pending, error, paths, files,
            message_id=None if pending else message.get("id"),
            greeting=ghost))
        if pending:
            self._stream_bubble_start = start
            self._stream_end = end
            self._stream_start = end - len(
                (text + "▍").encode("utf-16-le")) // 2
            self._stream_placeholder = True
        self._scroll_bottom()

    def _append_html_region(self, html):
        """在文档末尾追加 HTML，返回精确区间 (start, end)。

        不用 QTextBrowser.append() 的两个原因（流式重画逐帧调用，
        缺陷会被放大成可见 bug）：
        1. append 只在「末块非空」时才补段落分隔，而调用方按
           previous_end+1 估算区间起点——用户气泡是表格，表格后必
           有一个隐式空末块，于是每帧重画都残留一个空段落，气泡前
           堆积大量空行；
        2. append 内部 ensureCursorVisible() 会把视口强行拽到底部，
           用户流式期间往上翻会被反复拉回，自家的 at_bottom 跟随
           逻辑形同虚设。
        这里用光标显式插入：末块有文字时先 insertBlock 起新段；
        空末块（表格后的隐式空段）直接并入，起点即插入点，逐帧
        精确、不残留。
        """
        doc = self._view.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.End)
        if not doc.isEmpty() and cursor.block().text():
            cursor.insertBlock()
        start = cursor.position()
        cursor.insertHtml(html)
        cursor.movePosition(QTextCursor.End)
        return start, cursor.position()

    def _ensure_image_resources(self, paths):
        """把本地图片注册进 QTextDocument 供 <img> 显示。"""
        doc = self._view.document()
        for p in (paths or []):
            if doc.resource(QTextDocument.ImageResource,
                            QUrl(Path(p).as_posix())).isNull():
                doc.addResource(QTextDocument.ImageResource,
                                QUrl(Path(p).as_posix()), QImage(p))

    # ---------------- 公式渲染（MathJax SVG -> 高清图片内嵌） ----------------
    def _math_max_width(self):
        """公式图片最大显示宽度（跟随视图宽度，带下限兜底）。"""
        try:
            w = self._view.viewport().width()
        except RuntimeError:
            w = 0
        return max(220, w - 48) if w and w > 300 else 324

    def _math_segment_html(self, kind, content, color):
        """单个公式片段 -> 内嵌高清 <img>；渲染失败回退原始 LaTeX 文本。"""
        display = (kind == "block")
        result = math_render.render_png(content, color=color, display=display)
        if result is None:
            # 回退：保留原始 LaTeX（便于复制，也不丢信息）
            raw = ("$$%s$$" % content.strip()) if kind == "block" \
                else ("$%s$" % content)
            return ('<span style="font-family:Menlo,Consolas,monospace; '
                    'font-size:12px; color:#55708f;">%s</span>'
                    % _esc_html(raw))
        png, w, h = result
        doc = self._view.document()
        img = QImage.fromData(png)
        url = "math:" + math_render.cache_key(content, display, color)
        doc.addResource(QTextDocument.ImageResource, QUrl(url), img)
        max_w = self._math_max_width()
        if w > max_w:
            h = max(1, round(h * max_w / w))
            w = max_w
        if kind == "block":
            # 显式 top/bottom（Qt 对 margin 简写支持不稳），给公式留呼吸感
            return ('<div align="center" '
                    'style="margin-top:6px; margin-bottom:6px;">'
                    '<img src="%s" width="%d" height="%d"></div>'
                    % (url, w, h))
        # vertical-align:middle + 位图内竖向补偿（_inline_pad_ex）共同
        # 实现数学中轴对齐：位图中心被补到公式中轴上，再对正文居中
        return ('<img src="%s" width="%d" height="%d" '
                'style="vertical-align:middle;">' % (url, w, h))

    @staticmethod
    def _has_math(segments):
        return any(kind != "text" for kind, _ in segments)

    def _math_markdown_html(self, text, code_key=None, code_sink=None,
                            math_images=True):
        """已完成助手回复：公式占位 -> Markdown 渲染 -> 占位替换为公式图片。

        占位符方案保证公式内容不会被 Markdown 规则（转义/加粗/表格）
        破坏，也保证代码块内的 $ 不会被误判（split_math 已处理）。

        math_images=False（流式中）：公式不做 WebEngine 位图渲染，显示
        为原始 LaTeX 等宽高亮——流式重画由定时器驱动，render_png 的
        嵌套事件循环期间增量信号可重入渲染（JS 结果槽 'r0' 被覆盖、
        每次等满超时），曾把 UI 线程压垮（内存暴涨死机）；完成后
        _replace_pending_bubble 走完整渲染，公式此时才变成图片。
        """
        segments = math_render.split_math(text)
        if not self._has_math(segments):
            return _md_html(text, code_key=code_key, code_sink=code_sink)
        pieces, table = [], {}
        for idx, (kind, content) in enumerate(segments):
            if kind == "text":
                pieces.append(content)
                continue
            ph = "\x02MATH%d\x03" % idx
            pieces.append(ph)
            if math_images:
                table[ph] = self._math_segment_html(
                    kind, content, math_render.COLOR_ASSISTANT)
            else:
                raw = ("$$%s$$" % content.strip()) if kind == "block" \
                    else ("$%s$" % content)
                table[ph] = ('<code style="font-family:Menlo,Consolas,'
                             'monospace; font-size:12px; color:#55708f;">%s'
                             '</code>' % _esc_html(raw))
        joined = _md_html("".join(pieces), code_key=code_key,
                          code_sink=code_sink)
        for ph, html in table.items():
            joined = joined.replace(ph, html)
        return joined

    def _math_plain_html(self, text):
        """用户消息（纯文本排版）中同样支持公式。"""
        segments = math_render.split_math(text)
        if not self._has_math(segments):
            return _esc_html(text or "").replace("\n", "<br>")
        parts = []
        for kind, content in segments:
            if kind == "text":
                parts.append(_esc_html(content).replace("\n", "<br>"))
            else:
                parts.append(self._math_segment_html(
                    kind, content, math_render.COLOR_USER))
        return "".join(parts)

    def _update_streaming_bubble(self):
        """兼容旧调用：把待刷新的增量排入定时器。"""
        if not self._stream_pending_text:
            return
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _flush_streaming_bubble(self):
        """流式合批刷新（渲染式流式）：把自上次重画以来的增量先经过
        Markdown/公式渲染，再整泡重画上屏。

        旧实现按 UTF-16 游标把纯文本增量插进文档、完成后才整泡渲染；
        改为「先渲染再输出」后统一走 _rewrite_pending_bubble——增量
        不再直接插入，_stream_pending_text 只作脏标记。30ms 合批 +
        120ms 节流由 _rewrite_pending_bubble 内部保证。
        """
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        if self._stream_start is None or not self._stream_pending_text:
            return
        self._rewrite_pending_bubble()

    def _rewrite_pending_bubble(self):
        """整泡重画待回复气泡（渲染式流式的唯一上屏路径）。

        步骤块/思考区/正文增量变化时都走这里：增量先经 Markdown/公式
        渲染再重画。直接调用（步骤切换等低频事件）立即重画；由定时器
        驱动的正文重画带 120ms 节流，避免长回答 O(n²) 重画拖慢 UI。
        重画后重算流式游标标记，待落脏标记一并清空。
        """
        if self._stream_start is None:
            return
        if self._stream_pending_text:
            import time as _time
            now = _time.monotonic()
            if (self._stream_last_rewrite
                    and now - self._stream_last_rewrite < 0.12):
                # 距上次重画太近：排定下一次（合批节流）
                if not self._stream_timer.isActive():
                    self._stream_timer.start(30)
                return
            self._stream_last_rewrite = now
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        cursor = QTextCursor(self._view.document())
        cursor.setPosition(self._stream_bubble_start)
        cursor.setPosition(self._stream_end, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        reasoning = self._stream_reasoning \
            if self._stream_reasoning_shown else None
        text = self._full_reply
        placeholder = not (reasoning or text)
        if placeholder:
            text = THINKING_TEXT
        start, end = self._append_html_region(self._bubble_html(
            "assistant", text, pending=True, steps=self._stream_steps,
            reasoning=reasoning))
        self._stream_bubble_start = start
        self._stream_end = end
        self._stream_start = end - len(
            (text + "▍").encode("utf-16-le")) // 2
        self._stream_placeholder = placeholder
        self._stream_trailing_cr = text.endswith("\r")
        self._stream_pending_text = ""   # 待落脏标记已随重画消费
        if at_bottom:
            sb.setValue(sb.maximum())

    def _reset_stream_pending(self):
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        self._stream_pending_text = ""
        self._stream_last_rewrite = 0.0
        self._stream_start = None
        self._stream_view_index = None
        self._stream_end = None
        self._stream_bubble_start = None
        self._stream_placeholder = False
        self._stream_trailing_cr = False

    def _replace_pending_bubble(self, text, error=False, tokens=None,
                                sources=None, reasoning=None, elapsed=None):
        if self._stream_start is None:
            return
        # 移除流式占位区域，重画完整气泡（带 id/选择链接/附件/公式图片）
        idx = self._stream_view_index
        self._history_view_messages[idx] = {
            "role": "assistant", "text": text or "", "error": bool(error),
            "id": uuid.uuid4().hex}
        if tokens and not error:
            self._history_view_messages[idx]["tokens"] = dict(tokens)
        if sources:
            self._history_view_messages[idx]["sources"] = list(sources)
        if reasoning:
            self._history_view_messages[idx]["reasoning"] = str(reasoning)
        if elapsed is not None and not error:
            self._history_view_messages[idx]["elapsed"] = elapsed
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        cursor = QTextCursor(self._view.document())
        cursor.setPosition(self._stream_bubble_start)
        cursor.setPosition(self._stream_end, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        self._reset_stream_pending()
        m = self._history_view_messages[idx]
        self._append_html_region(self._bubble_html(
            "assistant", m["text"], error=bool(error),
            message_id=m["id"],
            tokens=m.get("tokens"), sources=m.get("sources"),
            reasoning=m.get("reasoning"), elapsed=m.get("elapsed")))
        sb.setValue(sb.maximum() if at_bottom else old_value)

    def _remove_pending_bubble(self):
        if self._stream_start is None:
            return
        del self._history_view_messages[self._stream_view_index]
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
        self._reply_history_indices.clear()
        if not self._history:
            self._history_view_messages = [
                {"role": "assistant", "text": self._greeting_text(),
                 "ghost": True}]
        else:
            self._history_view_messages = []
            pending_users = []
            for index, history_message in enumerate(self._history):
                role = history_message.get("role")
                content = history_message.get("content", "")
                if isinstance(content, list):
                    content = _flatten_for_model(history_message).get("content", "")
                message = {"role": role, "text": content}
                # 错误回复（_on_failed 写入时带 ⚠️ 前缀）：重建视图时
                # 保留错误标记，重开后仍渲染成红色气泡 + 重试链接，
                # 否则会被当成正常回复走白卡 Markdown 渲染。
                if (role == "assistant" and isinstance(content, str)
                        and content.startswith("⚠️")):
                    message["error"] = True
                paths = history_message.get("images") or []
                if paths:
                    message["images"] = [str(p) for p in paths]
                    message["thumbs"] = [self._thumb_data_url(p)
                                         for p in paths]
                file_meta = history_message.get("files") or []
                if file_meta:
                    message["files"] = list(file_meta)
                if role == "user":
                    pending_users.append(index)
                elif role == "assistant":
                    message_id = uuid.uuid4().hex
                    message["id"] = message_id
                    if isinstance(history_message.get("tokens"), dict):
                        message["tokens"] = dict(history_message["tokens"])
                    if history_message.get("reasoning"):
                        message["reasoning"] = str(
                            history_message["reasoning"])
                    if isinstance(history_message.get("elapsed"),
                                  (int, float)):
                        message["elapsed"] = float(
                            history_message["elapsed"])
                    self._reply_history_indices[message_id] = {
                        "assistant": index,
                        "users": pending_users[:],
                    }
                    pending_users.clear()
                self._history_view_messages.append(message)
        self._render_native_history()

    def _render_native_history(self):
        """按逻辑消息列表重画 QTextDocument。"""
        self._view.clear()
        self._ensure_avatar_resource()   # clear() 会顺带清掉文档资源缓存
        self._code_blocks.clear()        # 重画后各消息重新登记自己的代码块
        self._attach_hrefs.clear()       # 重画后各 chip 重新登记悬停预览路径
        for m in self._history_view_messages:
            paths = [str(p) for p in (m.get("images") or [])]
            self._ensure_image_resources(paths)
            mid = m.get("id")
            deletable = (m.get("role") == "assistant"
                         and not m.get("ghost") and mid)
            self._append_html_region(self._bubble_html(
                m.get("role"), m.get("text", ""),
                error=bool(m.get("error")),
                image_paths=paths, files=m.get("files") or [],
                message_id=mid if deletable else None,
                tokens=m.get("tokens"), sources=m.get("sources"),
                reasoning=m.get("reasoning"), elapsed=m.get("elapsed"),
                greeting=bool(m.get("ghost"))))
        self._update_token_total()
        self._scroll_bottom()

    def _sync_reply_history_indices(self):
        """Rebuild stable reply mappings after history trimming or appending."""
        assistant_views = [m for m in self._history_view_messages
                           if m.get("role") == "assistant"
                           and m.get("id") and not m.get("ghost")]
        history_assistants = [i for i, m in enumerate(self._history)
                              if m.get("role") == "assistant"]
        mapping = {}
        for view, index in zip(assistant_views, history_assistants):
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

    def _delete_reply_pair(self, mid):
        """删除一条回复及它对应的提问（一对）。多选模式已移除。

        mid：消息视图 id（错误回复同样支持——失败记录也没必要留）。
        删光全部消息时：整个会话重置为空白对话（人设/独立设置一并
        清除），而不是留下一个还挂着旧人设标题的空壳。
        """
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("请等奶龙回复完成后再删除")
            return
        mapping = self._reply_history_indices.get(mid)
        if not mapping:
            return
        remove_indices = {mapping["assistant"]}
        remove_indices.update(mapping.get("users") or [])
        updated = [m for i, m in enumerate(self._history)
                   if i not in remove_indices]
        try:
            if self._cfg.get("remember", True):
                _history_save(updated)
            else:
                _history_clear()
        except OSError as exc:
            self._set_status("保存删除结果失败，聊天记录未更改：%s" % exc)
            return
        self._history = updated
        if not updated:
            self._reset_current_session_blank()
            self._flash_feedback("已删光：对话已重置为空白")
            return
        self._session_sync()
        self._render_history()
        self._flash_feedback("已删除这组提问和回复")

    def _reset_current_session_blank(self):
        """把当前会话整体重置为空白对话（原地替换，不新增侧栏条目）。

        清空消息、人设、独立大脑（随机度/回复长度等回落全局）、标题
        与人设标签；对话页面回到只有通用问候语的初始状态。
        """
        old = self._session or {}
        sessions = (self._sessions_data or {}).get("sessions", [])
        fresh = _new_session_dict()
        idx = next((i for i, s in enumerate(sessions)
                    if s.get("id") == old.get("id")), None)
        if idx is not None:
            sessions[idx] = fresh
        else:
            sessions.insert(0, fresh)
        self._sessions_data["active_id"] = fresh["id"]
        self._apply_session(fresh)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)      # 空列表快照
            except Exception:
                pass
        else:
            _history_clear()
        self._refresh_sidebar()

    def _greeting_text(self):
        """空历史时的欢迎语：从人设提取名字，提不到就用通用问候。

        用会话级生效人设（brain 优先）而非全局配置——删光消息重置
        成空白会话后，旧人设的名字不该再出现在问候语里；人设开关
        关闭时也只用通用问候。
        """
        import re
        prompt = (self._effective_persona() if self._persona_enabled()
                  else "").strip()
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
        sb = self._view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _trim_history(self):
        if len(self._history) > HISTORY_LIMIT:
            self._history = self._history[-HISTORY_LIMIT:]

    # ================= 工具 =================
    def refresh_config(self):
        """重读全局配置并按当前会话大脑合并（send 前调用，无副作用）。

        人设/随机度等"大脑"参数是会话独立的（brain 优先），全局配置只
        提供缺省值与连接层（Key/服务商/搜索引擎）。改全局不再清空对话。
        """
        self._cfg = self._effective_cfg()
        if getattr(self, "_btn_serious", None) is not None:
            self._sync_serious_btn()

    # ================= 认真模式开关 =================
    def _on_serious_clicked(self, checked):
        """切换认真模式：会话内写会话 brain（每个奶龙独立），否则写全局。

        会话级开关让左侧栏的「认真中」图标有 per-对话语义；旧会话
        （brain 无此键）回落全局配置。
        """
        if self._session is not None:
            brain = self._session_brain_of(self._session)
            brain["serious_mode"] = bool(checked)
            self._session["brain"] = dict(brain)
            self._session_sync()
            self._refresh_sidebar()      # 侧栏「认真中」图标实时增减
        else:
            cfg = ai_config.load_config()
            cfg["serious_mode"] = bool(checked)
            ai_config.save_config(cfg)
        self.refresh_config()
        # 状态反馈：开启=明确告知奶龙已经「卸下人设、化身强力助手」
        # （状态栏 + 鼠标附近气泡双保险，确保用户看见）
        self._flash_feedback(
            "奶龙停止角色扮演，化身强力AI助手：先联网查证再回答"
            if checked else "已切回闲聊模式，奶龙的人设回来啦")

    def _sync_serious_btn(self):
        """按当前配置同步认真模式按钮的选中态与外观。"""
        on = bool(self._cfg.get("serious_mode"))
        self._btn_serious.setChecked(on)     # clicked 信号不会因程序触发
        self._btn_serious.setText("认真中" if on else "认真模式")
        # 激活态白底蓝字胶囊 → 图标同步换成白色版本
        self._btn_serious.setIcon(icons.icon(
            "target", "#ffffff" if on else "#2b5bd7", 15))
        self._btn_serious.setStyleSheet(
            "QPushButton{background:#2b5bd7; color:#ffffff;"
            " border:1px solid #2b5bd7;"
            " border-radius:6px; padding:0 10px; font-weight:600;}"
            if on else "")

    # 测试可替换的大脑对话框类（None=用真实的 BrainDialog）
    _brain_dialog_cls = None

    def _open_brain_dialog(self, brain, persona_locked=False):
        """打开大脑对话框；brain 为 dict 时是会话模式，None 时全局模式。

        persona_locked：会话模式下人设是否只读（已创建的对话锁定，
        新建对话可填写）。
        """
        from .login_dialog import BrainDialog
        # getattr：实例属性（测试替身）与类属性均可覆盖
        cls = getattr(self, "_brain_dialog_cls", None) or BrainDialog
        return cls(self, session_brain=brain, persona_locked=persona_locked)

    def open_brain(self):
        """打开「这个奶龙的大脑」（会话独立人设/参数；Key/服务商仍全局）。

        已创建的对话人设只读（创建时定好），其余参数可调。
        未登录时对话框先显示登录页（Key 存全局，所有奶龙共用连接）。
        """
        if self._session is None:
            dlg = self._open_brain_dialog(None)
            dlg.exec_()
            if dlg.config_changed:
                self.refresh_config()
            return
        brain = self._session_brain_of(self._session)
        before = dict(brain)
        dlg = self._open_brain_dialog(brain, persona_locked=True)
        dlg.exec_()
        if dlg.config_changed and brain != before:
            # 参数变了：写回会话；人设已锁定不会变，仅参数调整时
            # 不必重总结人设标签
            self._session["brain"] = dict(brain)
            self._session["persona_prompt"] = brain.get("persona_prompt") or ""
            self._session_sync()
            self._cfg = self._effective_cfg()
            self._refresh_sidebar()
        elif dlg.config_changed:
            self.refresh_config()            # 只动了全局（如登录 Key）

    def _set_status(self, text):
        self._lbl_status.setText(text)
        self._lbl_status.setToolTip(text or "")   # 被截断时悬停可看全文

    def _update_token_total(self):
        """刷新工具行的会话累计 token（学 new-api 仪表盘的微缩版）。

        数据源：_history 里各 assistant 消息落盘的 tokens.total
        （服务端 usage 优先、本地估算兜底），删除/清空/切换会话后
        会随重画自动刷新。
        """
        total = 0
        for m in self._history:
            if m.get("role") != "assistant":
                continue
            tokens = m.get("tokens")
            if not isinstance(tokens, dict):
                continue
            try:
                total += int(tokens.get("total") or 0)
            except (TypeError, ValueError):
                continue
        if total > 0:
            self._lbl_tokens.setText("累计 %s tokens" % format(total, ","))
        else:
            self._lbl_tokens.setText("")

    # ================= 对话历史（多会话）=================
    def _session_init(self):
        """载入会话表：恢复上次对话（含各自人设），或迁移/新建。"""
        try:
            data = _sessions_load()
        except Exception:
            data = {"version": 1, "active_id": None, "sessions": []}
        sessions = [s for s in data.get("sessions") or []
                    if isinstance(s, dict) and s.get("id")]
        active = next((s for s in sessions
                       if s.get("id") == data.get("active_id")), None)
        if active is None and sessions:
            active = max(sessions, key=lambda s: s.get("updated") or 0)
        if active is None:
            active = _new_session_dict()
            sessions.insert(0, active)
        self._sessions_data = {"version": 1,
                               "active_id": active["id"],
                               "sessions": sessions}
        self._session = active
        self._apply_session(active)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()

    def _effective_persona(self):
        """当前生效人设：会话级优先，未设置则用全局配置。"""
        p = (self._session or {}).get("persona_prompt")
        if p is None:
            p = self._cfg.get("persona_prompt") or ""
        return p

    def _persona_enabled(self):
        """当前会话是否开启人设：会话 brain 优先，未设置回落全局。"""
        brain = (self._session or {}).get("brain") or {}
        v = brain.get("persona_enabled")
        if v is None:
            v = self._cfg.get("persona_enabled", True)
        return bool(v)

    def _apply_session(self, session):
        """把指定会话载入界面：消息、独立大脑、视图重置。"""
        self._session = session
        self._session_brain_of(session)      # 旧会话无 brain 时迁移（原地写回）
        self._history = []
        if self._cfg.get("remember", True):
            self._history = [dict(m) for m in (session.get("messages") or [])]
        self._cfg = self._effective_cfg()    # 会话大脑优先，缺省回落全局
        # 认真模式是会话级配置：切换会话后按钮必须跟随新会话的真实状态
        if getattr(self, "_btn_serious", None) is not None:
            self._sync_serious_btn()
        self._history_view_messages = []
        self._reply_history_indices.clear()
        self._reset_stream_pending()
        self._render_history()
        # 有专属人设但还没有标签时，让 AI 总结一个「傲娇奶龙」式标签
        self._ensure_persona_label()

    # ================= 会话独立大脑 =================
    def _session_brain_of(self, session):
        """取会话的大脑 dict；旧会话（无 brain 字段）自动迁移并原地写回。

        旧语义 persona_prompt=None 表示"继承全局"；迁移时快照全局现值，
        从此人设完全归会话所有（全局改动不再影响已有奶龙）。
        persona_prompt 镜像字段同步维护（persona_label/侧栏沿用）。
        """
        brain = dict(session.get("brain") or {})
        if "persona_prompt" not in brain:
            p = session.get("persona_prompt")
            if p is None:
                p = ai_config.load_config().get("persona_prompt") or ""
            brain["persona_prompt"] = p or ""
            session["brain"] = dict(brain)
        session["persona_prompt"] = brain.get("persona_prompt") or ""
        return brain

    def _effective_cfg(self):
        """全局配置 + 当前会话大脑合并（brain 里有的键优先）。"""
        cfg = ai_config.load_config()
        brain = (self._session or {}).get("brain") or {}
        for k in ("persona_enabled", "persona_prompt", "temperature",
                  "max_tokens", "history_limit", "web_search",
                  "serious_mode"):
            v = brain.get(k)
            if v is not None:
                cfg[k] = v
        return cfg

    def _session_sync(self):
        """把当前消息刷回会话表（remember=False 时只记元数据）。

        updated 只在消息内容真的变化时刷新（条数 + 末条摘要指纹）：
        点开/切换对话不会把「最后活动时间」顶成打开时刻。
        """
        if self._session is None or self._sessions_data is None:
            return
        import time
        if self._cfg.get("remember", True):
            self._session["messages"] = _plain_messages(self._history)
        else:
            self._session["messages"] = []
        fp = self._session_fingerprint()
        if fp != self._session.get("_sync_fp"):
            self._session["_sync_fp"] = fp
            self._session["updated"] = time.time()
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass

    def _session_fingerprint(self):
        """消息内容指纹：「条数|末条内容前 80 字」。

        必须是纯字符串：tuple 经 JSON 落盘再读回会变 list，
        `tuple != list` 恒为真，导致每次点开对话都把时间刷成打开时刻。
        """
        if not self._history:
            return "0|"
        last = self._history[-1]
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", "")
        return "%d|%s" % (len(self._history), str(content)[:80])

    def _switch_session(self, sid):
        """切换到指定会话（当前消息先刷回）。流式进行中禁止切换。"""
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("奶龙还在说话呢，等回复完成再切换对话")
            return False
        if self._session is None or sid == self._session.get("id"):
            return True
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return False
        self._session_sync()
        self._apply_session(target)
        self._sessions_data["active_id"] = sid
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        # 保持 chat_history.json 快照与当前会话一致
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except Exception:
                pass
        else:
            _history_clear()
        self._refresh_sidebar()
        self._set_status("已切换到「%s」" % (target.get("title") or "未命名对话"))
        return True

    def _rename_session_with(self, sid, name):
        """设置会话名（侧栏行内编辑入口；name 空 = 恢复自动命名）。"""
        name = (name or "").strip()[:30]
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return
        target["title"] = name
        target["title_set_by"] = "user" if name else "auto"
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        if self._session and self._session.get("id") == sid:
            self._set_status("对话已改名" if name else "已恢复自动命名")

    def _session_title_of(self, sid):
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        return (target or {}).get("title") or ""

    def _sidebar_delete(self, sid):
        # 确认改在侧栏按钮上做两段式点击（本项目真机弹窗不可靠）；
        # 这里直接删除并给出反馈。
        self._delete_session_direct(sid)

    # 方案九 9.4：会话导出 Markdown ------------------------------------------------
    def _export_session_md(self, sid):
        """把会话导出成可读的 .md 文件；返回路径（失败抛 OSError）。

        格式：# 标题 + 引言（时间/人设）+ 逐条 **用户**/**奶龙** 对话；
        认真模式的引用来源列表（气泡 sources）一并附在对应回答后。
        """
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            raise OSError("会话不存在或已被删除")
        title = (target.get("title") or "未命名对话").strip()
        import time as _time
        updated = _time.strftime(
            "%Y-%m-%d %H:%M", _time.localtime(target.get("updated") or 0))
        brain = target.get("brain") or {}
        persona = (brain.get("persona_prompt")
                   or target.get("persona_prompt") or "").strip()
        serious = bool(brain.get("serious_mode"))
        lines = ["# %s" % title, ""]
        lines.append("> 导出自 奶龙桌宠 · %s · 共 %d 条消息%s" % (
            updated, len(target.get("messages") or []),
            " · 认真模式（回答先联网查证）" if serious else ""))
        if persona:
            lines.append(">")
            lines.append("> 人设：%s" % persona.replace("\n", " "))
        lines.append("")
        for m in target.get("messages") or []:
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            c = m.get("content")
            if isinstance(c, list):        # vision 消息：只取文字部分
                c = "".join(p.get("text", "") for p in c
                            if isinstance(p, dict) and p.get("type") == "text")
            c = str(c or "").strip()
            if not c:
                continue
            who = "用户" if role == "user" else "奶龙"
            lines.append("**%s**：%s" % (who, c))
            if role == "assistant" and m.get("sources"):
                srcs = m.get("sources") or []
                if srcs:
                    lines.append("")
                    lines.append("引用来源：")
                    for i, s in enumerate(srcs, 1):
                        lines.append("%d. [%s](%s)" % (
                            i, s.get("title") or s.get("url") or "",
                            s.get("url") or ""))
            lines.append("")
        downloads = Path.home() / "Downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip()
        fname = "奶龙对话-%s-%s.md" % (
            safe or "未命名", _time.strftime("%Y%m%d"))
        path = downloads / fname
        # 同名追加序号，避免覆盖上次导出
        k = 1
        while path.exists():
            k += 1
            path = downloads / ("奶龙对话-%s-%s-%d.md" % (
                safe or "未命名", _time.strftime("%Y%m%d"), k))
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def _sidebar_export(self, sid):
        """侧栏「⤓ 导出」：写 Markdown 文件并打开所在目录。"""
        try:
            path = self._export_session_md(sid)
        except OSError as e:
            self._set_status("导出失败：%s" % e)
            return
        self._set_status("已导出：%s" % path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _delete_session_direct(self, sid):
        """删除会话（无确认框；删除当前会话时自动切到最近的一个）。"""
        sessions = self._sessions_data.get("sessions", [])
        target = next((s for s in sessions if s.get("id") == sid), None)
        if target is None:
            return
        name = target.get("title") or "未命名对话"
        sessions.remove(target)
        if self._session and self._session.get("id") == sid:
            if sessions:
                nxt = max(sessions, key=lambda s: s.get("updated") or 0)
            else:
                nxt = _new_session_dict()
                sessions.append(nxt)
            self._apply_session(nxt)
            self._sessions_data["active_id"] = nxt["id"]
            if self._cfg.get("remember", True):
                try:
                    _history_save(self._history)
                except Exception:
                    pass
            else:
                _history_clear()
        else:
            self._sessions_data.setdefault("active_id", None)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        self._set_status("已删除「%s」" % name)

    def _refresh_sidebar(self):
        """按创建时间正序刷侧栏列表（稳定排序，不随点击/更新改变）。"""
        if self._sidebar is None or self._sessions_data is None:
            return
        sessions = sorted(self._sessions_data.get("sessions", []),
                          key=lambda s: s.get("created") or 0)
        self._sidebar.refresh(
            sessions, active_id=(self._session or {}).get("id"))

    def _sidebar_resized(self):
        """侧栏展开/收起时同步窗口宽度（保证右侧工具行不被挤压）。"""
        from .sessions_panel import SessionsSidebar
        expanded = self._sidebar.is_expanded()
        self._sidebar.setFixedWidth(
            SessionsSidebar.WIDTH_EXPANDED if expanded
            else SessionsSidebar.WIDTH_COLLAPSED)
        if expanded:
            # 展开需要更宽的窗口：不足则加宽，且不低于舒适宽度
            self.resize(max(720, self.width() + SessionsSidebar.WIDTH_EXPANDED
                            - SessionsSidebar.WIDTH_COLLAPSED),
                        self.height())
        else:
            self.resize(max(470, self.width()
                            - (SessionsSidebar.WIDTH_EXPANDED
                               - SessionsSidebar.WIDTH_COLLAPSED)),
                        self.height())

    def _sidebar_new(self):
        self._new_chat(confirm=True)     # 新建先进入「这个奶龙的大脑」
        self._refresh_sidebar()

    def _sidebar_switch(self, sid):
        if self._switch_session(sid):
            self._refresh_sidebar()

    def _sidebar_rename(self, sid, name):
        self._rename_session_with(sid, name)
        self._refresh_sidebar()

    # ---- 前情纪要（方案一 compaction）：同步生成，失败退化为纯截断 ----
    def _make_memo(self, texts):
        """一次非流式请求把旧纪要+新消息合成新纪要；失败返回 None。

        同步等待（QEventLoop，30 秒超时）。build_model_history 拿到
        None 会退化为纯截断，不影响正常回答。纪要请求绝不带工具
        （web_search=False 防递归搜索）、不扮演角色（persona 清空）。
        """
        if not texts:
            return None
        cfg = dict(self._cfg)
        cfg["persona_prompt"] = ""      # 纪要生成不扮演角色
        cfg["max_tokens"] = 600
        cfg["web_search"] = False       # 绝不带工具，防止纪要里再触发搜索
        client = ChatClient(cfg, [],
            "把下面的对话进展压缩成一段不超过400字的前情纪要，"
            "保留：聊过的话题、关键结论、用户提过的个人事实"
            "（名字/偏好/约定）。只输出纪要本身：\n\n"
            + "\n".join(texts[-40:]))
        self._memo_client = client      # 持引用防 GC（线程运行中被回收会崩）
        result = []
        loop = QEventLoop()
        client.sig_done.connect(
            lambda full: (result.append(full), loop.quit()))
        client.sig_failed.connect(
            lambda *_: (result.append(""), loop.quit()))
        QTimer.singleShot(30000, loop.quit)   # 超时兜底：纪要失败就截断
        client.start()
        if not client.isRunning():
            # 测试替身不启动线程：等不到信号，直接放弃（退化截断）
            return None
        loop.exec_()
        if result and result[0].strip():
            return result[0].strip()
        return None

    # ---- 自动标题：首轮回复完成后，AI 总结对话生成；可手动改名覆盖 ----
    def _ensure_title(self):
        if self._session is None or self._session.get("title_set_by") == "user":
            return
        if self._session.get("title"):
            return
        if self._title_client is not None and self._title_client.isRunning():
            return
        msgs = [m for m in self._history
                if m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)
                and m["content"].strip()
                and not m["content"].startswith("⚠️")]
        if not msgs:
            return
        transcript = "\n".join(
            "%s：%s" % ("用户" if m["role"] == "user" else "奶龙",
                        m["content"][:200])
            for m in msgs[:4])
        title_cfg = dict(self._cfg)
        title_cfg["persona_prompt"] = "你只输出标题本身。"
        self._title_client = ChatClient(
            title_cfg, [],
            "为下面的对话生成一个不超过12字的简短标题，直接输出标题，"
            "不要引号、句号或任何解释：\n\n" + transcript)
        self._title_client.sig_done.connect(self._on_title_done)
        self._title_client.sig_failed.connect(lambda *_: self._on_title_failed())
        self._title_client.start()

    def _on_title_done(self, full):
        title = _clean_title(full)
        if not title:
            self._on_title_failed()
            return
        if self._session is None or self._session.get("title_set_by") == "user":
            return
        self._session["title"] = title
        self._session["title_set_by"] = "auto"
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        self._set_status("对话标题：%s" % title)

    def _on_title_failed(self):
        """AI 标题失败时兜底：取首条用户消息开头当标题。"""
        if self._session is None or self._session.get("title_set_by") == "user":
            return
        first = next((m["content"] for m in self._history
                      if m.get("role") == "user"
                      and isinstance(m.get("content"), str)
                      and m["content"].strip()), "")
        title = _clean_title(first.replace("\n", " "), limit=12)
        if title:
            self._session["title"] = title
            self._session["title_set_by"] = "auto"
            try:
                _sessions_save(self._sessions_data)
            except Exception:
                pass
            self._refresh_sidebar()

    # ---- AI 人设标签：有专属人设的会话总结成「傲娇奶龙」式短标签 ----
    def _ensure_persona_label(self):
        if self._session is None or self._sessions_data is None:
            return
        if self._persona_enabled():
            persona = (self._session.get("persona_prompt") or "").strip()
        else:
            persona = ""        # 未开启人设：固定「奶龙」标签，不发 AI 请求
        if not persona:
            # 默认（无角色扮演）：固定标签+简介，不发 AI 请求
            changed = False
            if not self._session.get("persona_label"):
                self._session["persona_label"] = (
                    "奶龙" if not self._persona_enabled() else "经典奶龙")
                changed = True
            if not self._session.get("persona_desc"):
                self._session["persona_desc"] = (
                    "本体模式·无特定性格" if not self._persona_enabled()
                    else "温顺可爱的基础款")
                changed = True
            if changed:
                try:
                    _sessions_save(self._sessions_data)
                except Exception:
                    pass
                self._refresh_sidebar()
            return
        if self._session.get("persona_label") and \
                self._session.get("persona_desc"):
            return
        if self._label_client is not None and self._label_client.isRunning():
            return
        sid = self._session.get("id")           # 回调时按 id 写回，防切换竞态
        label_cfg = dict(self._cfg)
        label_cfg["persona_prompt"] = "你只输出要求的内容。"
        need_label = not self._session.get("persona_label")
        need_desc = not self._session.get("persona_desc")
        if need_label and need_desc:
            mode = "both"
            ask = ("根据下面的人设描述，输出两行内容，不要编号、引号或任何解释：\n"
                   "第一行：形象标签，格式为「XX奶龙」"
                   "（2~4个字＋奶龙）。命名规则：如果人设里出现了代表性的身份/角色"
                   "名词（例如初恋女友、小猫侦探、老师、程序员），就用那个名词＋奶龙"
                   "命名（例：女友奶龙、侦探奶龙、老师奶龙）；没有这类名词时才用性格"
                   "形容词（例：傲娇奶龙、羞涩奶龙）。\n"
                   "第二行：6 个字左右的人设性格简介（一句话，不加句号）。\n\n")
        elif need_label:
            mode = "label"
            ask = ("根据下面的人设描述，给这个奶龙起一个形象标签，格式为「XX奶龙」"
                   "（2~4个字＋奶龙）。命名规则：如果人设里出现了代表性的身份/角色"
                   "名词（例如初恋女友、小猫侦探、老师、程序员），就用那个名词＋奶龙"
                   "命名（例：女友奶龙、侦探奶龙、老师奶龙）；没有这类名词时才用性格"
                   "形容词（例：傲娇奶龙、羞涩奶龙）。"
                   "只输出标签本身，不要引号或任何解释：\n\n")
        else:
            mode = "desc"
            ask = ("根据下面的人设描述，写一句 6 个字左右的人设性格简介，"
                   "只输出这一句，不要句号、引号或任何解释：\n\n")
        self._label_client = ChatClient(
            label_cfg, [], ask + persona[:300])
        self._label_client.sig_done.connect(
            lambda full, m=mode, s=sid: self._on_label_done(s, full, m))
        self._label_client.sig_failed.connect(
            lambda *_, m=mode, s=sid: self._on_label_failed(s, m))
        self._label_client.start()

    def _on_label_done(self, sid, full, mode="label"):
        target = next((s for s in (self._sessions_data or {}).get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return
        lines = [ln.strip() for ln in (full or "").strip().splitlines()
                 if ln.strip()]
        if not lines:
            self._on_label_failed(sid, mode)
            return
        if mode == "desc":
            desc = _clean_desc(lines[0])
            if not desc:
                self._on_label_failed(sid, mode)
                return
            target["persona_desc"] = desc
        elif mode == "label":
            label = _clean_label(lines[0])
            if not label:
                self._on_label_failed(sid, mode)
                return
            target["persona_label"] = label
        else:                                   # both：第一行标签 + 第二行简介
            label = _clean_label(lines[0])
            desc = _clean_desc(lines[1]) if len(lines) > 1 else ""
            if not label:
                self._on_label_failed(sid, mode)
                return
            target["persona_label"] = label
            if desc:
                target["persona_desc"] = desc
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        if self._session and self._session.get("id") == sid:
            self._set_status("奶龙人设：%s" % target.get("persona_label"))
        self._ensure_persona_label()     # 生成中切走的会话：链式补齐

    def _on_label_failed(self, sid, mode="label"):
        """AI 标签失败时兜底：取人设前两个字拼「XX奶龙」。"""
        target = next((s for s in (self._sessions_data or {}).get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return
        persona = (target.get("persona_prompt") or "").strip()
        if not persona:
            return
        if not target.get("persona_label") or \
                target.get("persona_label") == "经典奶龙":
            # 标签缺失，或仍是「经典奶龙」默认标签（带人设的会话不该保留
            # 默认标签）→ 用人设前两个字拼「XX奶龙」兜底
            target["persona_label"] = persona.replace("\n", " ").strip()[:2] + "奶龙"
        if not target.get("persona_desc"):
            target["persona_desc"] = "个性鲜明的小龙"
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        self._ensure_persona_label()     # 兜底写完继续补其他缺失会话

    def _new_chat(self, confirm=True):
        """新建聊天：先进入「这个奶龙的大脑」（预填默认无角色扮演人设），
        保存后创建独立大脑的新会话；取消则不创建。

        confirm=False（程序内部调用）不弹窗，直接用全局默认大脑创建。
        """
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("奶龙还在说话呢，等回复完成再开新聊天")
            return False
        self._session_sync()
        g = ai_config.load_config()
        # 显式初始化两个开关（不读全局）：新建奶龙=闲聊状态，认真模式
        # 关闭、不扮演角色——别的对话的认真模式/人设不会带进来（#24）
        brain = {"persona_enabled": False,      # 默认：无角色扮演的基础奶龙
                 "persona_prompt": "",
                 "temperature": g.get("temperature", 0.8),
                 "max_tokens": g.get("max_tokens", 1024),
                 "history_limit": g.get("history_limit", 20),
                 "web_search": g.get("web_search", True),
                 "serious_mode": False}
        if confirm:
            dlg = self._open_brain_dialog(brain)
            dlg.exec_()
            if not dlg.config_changed:          # 取消 / 没保存 → 不新建
                self._set_status("已取消新建对话")
                return False
        fresh = _new_session_dict()
        fresh["brain"] = dict(brain)
        fresh["persona_prompt"] = brain.get("persona_prompt") or ""
        self._sessions_data["sessions"].insert(0, fresh)
        self._sessions_data["active_id"] = fresh["id"]
        self._apply_session(fresh)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        _history_clear()
        self._refresh_sidebar()
        self._set_status("已开始新聊天（这个奶龙有独立的大脑）")
        return True

    def show_bubble(self, text):
        """兼容外部调用（PetWindow.show_bubble 同名不同义，这里就是聊天气泡）。"""
        self._append_bubble("assistant", text, ghost=True)

    # ================= 事件 =================
    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
        if obj is self._input and event.type() == QEvent.KeyPress:
            # ⌘V（macOS Command = Qt.MetaModifier）兜底入口：剪贴板里是
            # 文件时直接加附件。拖放依赖 macOS 拖拽会话（本应用真机一直
            # 不触发），剪贴板链路完全独立、可靠——Finder 里 ⌘C 复制
            # 文件后到这里 ⌘V 即可。剪贴板没有文件则放行走默认文本粘贴。
            if event.key() == Qt.Key_V and \
                    event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
                try:
                    md = QApplication.clipboard().mimeData()
                    if md.hasUrls():
                        paths = [u.toLocalFile() for u in md.urls()
                                 if u.isLocalFile()]
                        if paths:
                            self._add_attachments(paths)
                            return True
                except Exception:
                    pass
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
