from PyQt5.QtCore import Qt, QTimer, QSize, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QTextCharFormat
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit,
    QSizePolicy, QApplication, QSlider,
)

from ..colors import PALETTE
from . import ai_config
from .ui_kit import (HINT, MUTED_CLASSIC, MUTED_MINIMAL, TitleBar,
                     apply_chat_style)
from .sessions_panel import SessionsSidebar

from .chat_parts.window_mixin import WindowChromeMixin
from .chat_parts.attachments_mixin import AttachmentsMixin
from .chat_parts.send_mixin import SendStreamMixin
from .chat_parts.render_mixin import BubbleRenderMixin
from .chat_parts.brain_mixin import BrainSettingsMixin
from .chat_parts.sessions_mixin import SessionsMixin
from .chat_parts.autotitle_mixin import AutoTitleMixin

# 两套主题的布局差异集中在这里，控件树只读数值，不再到处写 if _classic。
_LAYOUT = {
    "classic": {
        "body_margins": (14, 6, 14, 4),
        "body_spacing": 8,
        "attach_icon": True,
        "attach_size": (48, 48),
        "input_height": 48,
        "send_size": (72, 48),
        "tools_spacing": 6,
        "window": (1280, 820),
        "ratio": (0.90, 0.92),
        "placeholder": (
            "跟奶龙说点什么…（Enter 发送，Shift+Enter 换行；"
            "拖入的文件会以胶囊嵌在这里）"),
    },
    "minimal": {
        "body_margins": (8, 8, 8, 8),
        "body_spacing": 6,
        "attach_icon": False,
        "attach_size": (0, 0),
        "input_height": 64,
        "send_size": (0, 0),
        "tools_spacing": 16,
        "window": (1100, 760),
        "ratio": (0.80, 0.86),
        "placeholder": (
            "跟奶龙说点什么…（回车发送，Shift+回车换行；"
            "文件可直接拖进窗口）"),
    },
}


class ChatWindow(WindowChromeMixin, AttachmentsMixin, SendStreamMixin,
                 BubbleRenderMixin, BrainSettingsMixin,
                 SessionsMixin, AutoTitleMixin, QWidget):
    sig_persona_changed = pyqtSignal(str)

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self._cfg = ai_config.load_config()
        self._theme = theme or ai_config.chat_theme()
        self._classic = self._theme == "classic"
        self._ui = _LAYOUT[self._theme]
        self.setWindowTitle("和奶龙聊天")
        self.setWindowFlags(
            (Qt.Window | Qt.FramelessWindowHint) if self._classic else Qt.Window)
        self.setMinimumSize(720, 560)
        self._apply_initial_geometry()
        self.setAcceptDrops(True)

        self._sidebar = None
        self._client = None
        self._full_reply = ""
        self._history = []
        self._session = None
        self._sessions_data = None
        self._title_client = None
        self._reply_history_indices = {}
        self._code_blocks = {}
        self._thumb_cache = {}
        self._pending_images = []
        self._pending_files = []
        self._pending_dirs = []
        self._pending_media = []
        self._file_chips = {}
        self._chip_seq = 0
        self._attach_hrefs = {}
        self._attach_hrefs_seq = 0
        self._hover_preview = None
        self._drag_overlay = None
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.timeout.connect(self._flush_streaming_bubble)
        self._stream_clock = QTimer(self)
        self._stream_clock.setInterval(250)
        self._stream_clock.timeout.connect(self._on_stream_clock)
        self._stream_pending_text = ""
        self._stream_last_rewrite = 0.0
        self._stream_fin_text = ""
        self._stream_fin_html = ""
        self._stream_rewrite_interval = 0.12
        self._user_scrolling = False
        self._scroll_pause_timer = QTimer(self)
        self._scroll_pause_timer.setSingleShot(True)
        self._scroll_pause_timer.setInterval(260)
        self._scroll_pause_timer.timeout.connect(
            lambda: setattr(self, "_user_scrolling", False))
        self._stream_start = None
        self._stream_end = None
        self._stream_bubble_start = None
        self._stream_generation = 0
        self._stream_view_index = None
        self._stream_started_at = None
        self._stream_seed = ""
        self._stream_steps = []
        self._stream_reasoning = ""
        self._stream_reasoning_shown = False
        self._stream_thinking_expanded = True
        self._stream_mode = "content"
        self._stream_model = ""
        self._fmt_muted = QTextCharFormat()
        self._fmt_muted.setForeground(QBrush(QColor(MUTED_MINIMAL)))

        if self._classic:
            win_lay = QVBoxLayout(self)
            win_lay.setContentsMargins(0, 0, 0, 0)
            win_lay.setSpacing(0)
            bar = TitleBar("和奶龙聊天")
            tag = QLabel("AI 对话")
            tag.setStyleSheet(
                ("QLabel{color:%s; background:#fdf1e2;"
                 "border:1px solid #f3d9b6; border-radius:8px;"
                 "font-size:10px; font-weight:600; padding:1px 8px;}")
                % PALETTE["accent"])
            tag.setToolTip("奶龙 AI 对话 · 奶黄新装")
            bar.layout().insertWidget(2, tag)
            self._btn_close = QPushButton("✕")
            self._btn_close.setProperty("role", "ghost")
            self._btn_close.setFixedSize(30, 30)
            self._btn_close.setCursor(Qt.PointingHandCursor)
            self._btn_close.setToolTip("关闭对话窗口")
            self._btn_close.setStyleSheet(
                "QPushButton{border:1px solid #e8d7b5;background:#fff8e8;"
                "color:#6b5426;font-size:16px;font-weight:600;"
                "border-radius:8px;padding:0;}"
                "QPushButton:hover{background:%s;border-color:#e0c276;}"
                % PALETTE["gold_fill"])
            self._btn_close.clicked.connect(self.close)
            bar.add_button(self._btn_close)
            win_lay.addWidget(bar)
            self._title_bar = bar
            mid = QWidget()
            outer = QHBoxLayout(mid)
            win_lay.addWidget(mid, 1)
        else:
            outer = QHBoxLayout(self)
        outer.setContentsMargins(2, 2, 2, 10)
        outer.setSpacing(0)
        self._sidebar = SessionsSidebar(None, self, self._theme)
        self._sidebar.setFixedWidth(SessionsSidebar.WIDTH_COLLAPSED)
        outer.addWidget(self._sidebar)

        right = QWidget()
        root = QVBoxLayout(right)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        outer.addWidget(right, 1)
        from . import icons as _icons

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(*self._ui["body_margins"])
        body_lay.setSpacing(self._ui["body_spacing"])
        root.addWidget(body, 1)

        self._history_view_messages = []
        self._body_lay = body_lay
        self._build_view()

        input_card = QWidget()
        input_card.setObjectName("inputCard")
        input_row = QHBoxLayout(input_card)
        input_row.setContentsMargins(8, 8, 8, 8)
        input_row.setSpacing(8)
        if self._ui["attach_icon"]:
            self._btn_image = QPushButton()
            self._btn_image.setIcon(_icons.icon("plus", PALETTE["icon"], 18))
            self._btn_image.setIconSize(QSize(18, 18))
            self._btn_image.setCursor(Qt.PointingHandCursor)
        else:
            self._btn_image = QPushButton("附件")
        if self._ui["attach_size"][0]:
            self._btn_image.setFixedSize(*self._ui["attach_size"])
        self._btn_image.setProperty("role", "soft")
        self._btn_image.setToolTip("添加图片或文件（也可直接拖进窗口，"
                                   "会以胶囊嵌入文本）")
        self._btn_image.clicked.connect(self._pick_files)
        input_row.addWidget(self._btn_image)
        self._input = QTextEdit()
        self._input.setAcceptRichText(False)
        self._input.setPlaceholderText(self._input_placeholder())
        self._input.setFixedHeight(self._ui["input_height"])
        self._input.setAcceptDrops(False)
        self._input.viewport().setAcceptDrops(False)
        self._input.installEventFilter(self)
        self._input.textChanged.connect(self._sync_chips_with_document)
        input_row.addWidget(self._input, 1)
        self._btn_send = QPushButton("发送")
        if self._ui["send_size"][0]:
            self._btn_send.setFixedSize(*self._ui["send_size"])
        self._btn_send.setToolTip("发送消息；生成中点它可停止回复")
        self._btn_send.clicked.connect(self.send)
        input_row.addWidget(self._btn_send)
        body_lay.addWidget(input_card)

        tools = QHBoxLayout()
        tools.setSpacing(self._ui["tools_spacing"])
        self._btn_brain = QPushButton("大脑设置")
        if self._classic:
            self._btn_brain.setProperty("role", "ghost")
            self._btn_brain.setIcon(_icons.icon("gear", PALETTE["icon"], 15))
            self._btn_brain.setIconSize(QSize(15, 15))
            self._btn_brain.setFixedHeight(28)
        self._btn_brain.setToolTip("调整这个奶龙的智能大脑：人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)
        self._cmb_model_switcher = self._build_model_switcher()
        if self._classic:
            self._cmb_model_switcher.setFixedHeight(28)
        tools.addWidget(self._cmb_model_switcher)
        self._lbl_reason_quick = QLabel("思考")
        self._lbl_reason_quick.setToolTip("当前对话的思考强度")
        self._sl_reason_quick = QSlider(Qt.Horizontal)
        self._sl_reason_quick.setRange(0, len(ai_config.REASONING_LEVELS) - 1)
        self._sl_reason_quick.setFixedWidth(86)
        self._sl_reason_quick.setToolTip("当前对话的思考强度（拖动即可，独立于其他对话）")
        self._sl_reason_quick.valueChanged.connect(self._on_quick_reasoning)
        self._lbl_reason_quick_val = QLabel("关闭")
        self._lbl_reason_quick_val.setMinimumWidth(28)
        self._lbl_reason_quick_val.setToolTip("当前对话的思考强度")
        tools.addWidget(self._lbl_reason_quick)
        tools.addWidget(self._sl_reason_quick)
        tools.addWidget(self._lbl_reason_quick_val)
        tools.addStretch(1)
        self._lbl_status = QLabel("")
        if self._classic:
            self._lbl_status.setProperty("role", "hint")
        self._lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self._lbl_status)
        self._lbl_tokens = QLabel("")
        self._lbl_tokens.setProperty("role", "hint")
        self._lbl_tokens.setToolTip("本会话所有回复累计消耗的令牌数")
        tools.addWidget(self._lbl_tokens)
        body_lay.addLayout(tools)

        self._session_init()
        self._apply_chat_theme()

    def _is_classic(self):
        return getattr(self, "_classic", False)

    def _apply_chat_theme(self):
        apply_chat_style(self, self._theme)
        self.ensurePolished()
        self._fmt_muted.setForeground(QBrush(QColor(
            MUTED_CLASSIC if self._classic else MUTED_MINIMAL)))
        if self._view_is_built():
            try:
                self._render_history()
            except Exception:
                pass
        if getattr(self, "_input", None) is not None:
            self._input.setPlaceholderText(self._input_placeholder())
            from PyQt5.QtGui import QPalette
            if self._classic:
                pal = self._input.palette()
                pal.setColor(QPalette.PlaceholderText, QColor(HINT))
                self._input.setPalette(pal)

    def _apply_initial_geometry(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1100, 780)
            return
        area = screen.availableGeometry()
        target_w, target_h = self._ui["window"]
        ratio_w, ratio_h = self._ui["ratio"]
        width = min(target_w, max(520, int(area.width() * ratio_w)))
        height = min(target_h, max(560, int(area.height() * ratio_h)))
        width = min(width, max(self.minimumWidth(), area.width() - 48))
        height = min(height, max(self.minimumHeight(), area.height() - 72))
        self.resize(width, height)

    def _input_placeholder(self):
        if self._classic:
            return self._ui["placeholder"]
        if self.width() < 620:
            return "输入消息… 回车发送，Shift+回车换行"
        return self._ui["placeholder"]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._classic:
            return
        if getattr(self, "_input", None) is not None:
            self._input.setPlaceholderText(self._input_placeholder())

