from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QTextCharFormat
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit,
    QSizePolicy, QApplication, QSlider,
)

from ..colors import MUTED
from . import ai_config
from .sessions_panel import SessionsSidebar

from .chat_parts.window_mixin import WindowChromeMixin
from .chat_parts.attachments_mixin import AttachmentsMixin
from .chat_parts.send_mixin import SendStreamMixin
from .chat_parts.render_mixin import BubbleRenderMixin
from .chat_parts.brain_mixin import BrainSettingsMixin
from .chat_parts.sessions_mixin import SessionsMixin
from .chat_parts.autotitle_mixin import AutoTitleMixin

CHAT_QSS = """
QWidget#chatSurface { background:#f6f1e7; color:#2c2924; }
QWidget#chatSurface QLabel { color:#2c2924; background:transparent; }
QWidget#chatSurface QStackedWidget {
    background:#eee7d9; border-right:1px solid #ded4c2;
}
QWidget#chatSurface QTextBrowser, QWidget#chatSurface QListWidget {
    background:#fffdf9; color:#2c2924; border:1px solid #ddd3c2;
    border-radius:8px; padding:10px;
}
QWidget#chatSurface QTextEdit, QWidget#chatSurface QLineEdit,
QWidget#chatSurface QComboBox, QWidget#chatSurface QSpinBox {
    background:#fffdf9; color:#2c2924; border:1px solid #d8cdbb;
    border-radius:7px; padding:5px 8px;
    selection-background-color:#e8cf8f; selection-color:#2c2924;
}
QWidget#chatSurface QTextBrowser { border:none; }
QWidget#chatComposer {
    background:#fffdf9; border:1px solid #d8cdbb; border-radius:10px;
}
QWidget#chatComposer QTextEdit { border:none; background:transparent; }
QWidget#chatSurface QPushButton, QWidget#chatSurface QToolButton {
    background:#fffaf0; color:#3d3528; border:1px solid #d6c5a4;
    border-radius:7px; padding:5px 10px;
}
QWidget#chatSurface QPushButton:hover, QWidget#chatSurface QToolButton:hover {
    background:#f2e3c3;
}
QWidget#chatSurface QPushButton:pressed, QWidget#chatSurface QToolButton:pressed {
    background:#e7d1a2;
}
QWidget#chatSurface QSlider::groove:horizontal {
    height:4px; background:#ddd3c2; border-radius:2px;
}
QWidget#chatSurface QSlider::sub-page:horizontal {
    background:#d7ac43; border-radius:2px;
}
QWidget#chatSurface QSlider::handle:horizontal {
    width:14px; margin:-5px 0; border-radius:7px;
    background:#fffaf0; border:1px solid #b99845;
}
"""


class ChatWindow(WindowChromeMixin, AttachmentsMixin, SendStreamMixin,
                 BubbleRenderMixin, BrainSettingsMixin,
                 SessionsMixin, AutoTitleMixin, QWidget):
    sig_persona_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cfg = ai_config.load_config()
        self.setWindowTitle("和奶龙聊天")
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
        self._fmt_muted.setForeground(QBrush(QColor(MUTED)))

        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        self._surface = QWidget()
        self._surface.setObjectName("chatSurface")
        self._surface.setStyleSheet(CHAT_QSS)
        shell.addWidget(self._surface)

        outer = QHBoxLayout(self._surface)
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

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(12, 10, 12, 8)
        body_lay.setSpacing(8)
        root.addWidget(body, 1)

        self._history_view_messages = []
        self._body_lay = body_lay
        self._build_view()

        input_card = QWidget()
        input_card.setObjectName("chatComposer")
        input_row = QHBoxLayout(input_card)
        input_row.setContentsMargins(8, 8, 8, 8)
        input_row.setSpacing(8)
        self._btn_image = QPushButton("附件")
        self._btn_image.setToolTip("添加图片或文件（也可直接拖进窗口，"
                                   "会以胶囊嵌入文本）")
        self._btn_image.clicked.connect(self._pick_files)
        input_row.addWidget(self._btn_image)
        self._input = QTextEdit()
        self._input.setAcceptRichText(False)
        self._input.setPlaceholderText(self._input_placeholder())
        self._input.setFixedHeight(68)
        self._input.setAcceptDrops(False)
        self._input.viewport().setAcceptDrops(False)
        self._input.installEventFilter(self)
        self._input.textChanged.connect(self._sync_chips_with_document)
        input_row.addWidget(self._input, 1)
        self._btn_send = QPushButton("发送")
        self._btn_send.setMinimumWidth(72)
        self._btn_send.setToolTip("发送消息；生成中点它可停止回复")
        self._btn_send.clicked.connect(self.send)
        input_row.addWidget(self._btn_send)
        body_lay.addWidget(input_card)

        tools = QHBoxLayout()
        tools.setSpacing(10)
        self._btn_brain = QPushButton("大脑设置")
        self._btn_brain.setToolTip("调整这个奶龙的智能大脑：人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)
        self._cmb_model_switcher = self._build_model_switcher()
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
        self._lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self._lbl_status)
        self._lbl_tokens = QLabel("")
        self._lbl_tokens.setToolTip("本会话所有回复累计消耗的令牌数")
        tools.addWidget(self._lbl_tokens)
        body_lay.addLayout(tools)

        self._session_init()

    def _apply_initial_geometry(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1100, 780)
            return
        area = screen.availableGeometry()
        width = min(1080, max(520, int(area.width() * 0.84)))
        height = min(760, max(560, int(area.height() * 0.88)))
        width = min(width, max(self.minimumWidth(), area.width() - 48))
        height = min(height, max(self.minimumHeight(), area.height() - 72))
        self.resize(width, height)

    def _input_placeholder(self):
        if self.width() < 620:
            return "输入消息… 回车发送，Shift+回车换行"
        return "跟奶龙说点什么…（回车发送，Shift+回车换行；文件可直接拖进窗口）"

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_input", None) is not None:
            self._input.setPlaceholderText(self._input_placeholder())

