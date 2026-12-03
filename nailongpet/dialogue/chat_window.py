"""奶龙 AI 对话窗口：聊天气泡界面 + 流式回复 + 本地历史记录。

对外：
    win = ChatWindow()
    win.show_chat()          # 打开/激活窗口（必要时自动加载已登录配置）

数据：
    历史存 ~/.config 或 ~/Library/Application Support/NailongPet/chat_history.json
    格式 [{"role": "...", "content": "..."}]；用户选择不记住时退出即清空。

拆分说明（2026-11-28）：本文件只保留 ChatWindow 的装配（__init__ + mixin
组合），实现按职责拆到 chat_parts/ 下，对外 API 全部不变：

    chat_parts/common.py             模块级常量 + 历史/会话存取 + token 工具
    chat_parts/window_mixin.py       窗口壳：视图构建、打开/拖动/事件收尾
    chat_parts/attachments_mixin.py  附件选择/胶囊/拖放/悬停预览
    chat_parts/send_mixin.py         发送与流式请求生命周期
    chat_parts/render_mixin.py       气泡渲染（Markdown/公式/流式重画）
    chat_parts/serious_mixin.py      认真模式/大脑对话框/状态与 token 统计
    chat_parts/sessions_mixin.py     多会话管理与侧栏
    chat_parts/autotitle_mixin.py    前情纪要/自动标题/人设标签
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

# ---- 拆分后的模块级工具与常量（名字与拆分前完全一致）----
try:
    from .chat_parts.common import (
        APP_NAME, HISTORY_LIMIT, THINKING_TEXT, MAX_IMAGES_PER_MSG,
        MAX_ATTACHMENTS, IMAGE_EXTS, _SUPPORTED_EXTS, _input_capsule_label,
        _HISTORY_PATH, _SESSIONS_DIR, _history_load, _plain_messages,
        _history_save, _archive_session, _history_clear, _SESSIONS_PATH,
        _new_session_dict, _sessions_load, _sessions_save, _clean_title,
        _clean_label, _clean_desc, _estimate_tokens, _usage_to_tokens,
        _flatten_for_model, _md_html, _md_inline, _esc_html, _display_width,
        _fit_display_width, _is_table_sep, _split_row, _table_aligns,
        _table_html, _math_html,
    )
except ImportError:  # 被当成普通脚本运行
    from chat_parts.common import (
        APP_NAME, HISTORY_LIMIT, THINKING_TEXT, MAX_IMAGES_PER_MSG,
        MAX_ATTACHMENTS, IMAGE_EXTS, _SUPPORTED_EXTS, _input_capsule_label,
        _HISTORY_PATH, _SESSIONS_DIR, _history_load, _plain_messages,
        _history_save, _archive_session, _history_clear, _SESSIONS_PATH,
        _new_session_dict, _sessions_load, _sessions_save, _clean_title,
        _clean_label, _clean_desc, _estimate_tokens, _usage_to_tokens,
        _flatten_for_model, _md_html, _md_inline, _esc_html, _display_width,
        _fit_display_width, _is_table_sep, _split_row, _table_aligns,
        _table_html, _math_html,
    )

# ---- 各职责 mixin ----
try:
    from .chat_parts.window_mixin import WindowChromeMixin
    from .chat_parts.attachments_mixin import AttachmentsMixin
    from .chat_parts.send_mixin import SendStreamMixin
    from .chat_parts.render_mixin import BubbleRenderMixin
    from .chat_parts.serious_mixin import SeriousModeMixin
    from .chat_parts.sessions_mixin import SessionsMixin
    from .chat_parts.autotitle_mixin import AutoTitleMixin
    from .chat_parts.explain_mixin import ExplainMixin
except ImportError:
    from chat_parts.window_mixin import WindowChromeMixin
    from chat_parts.attachments_mixin import AttachmentsMixin
    from chat_parts.send_mixin import SendStreamMixin
    from chat_parts.render_mixin import BubbleRenderMixin
    from chat_parts.serious_mixin import SeriousModeMixin
    from chat_parts.sessions_mixin import SessionsMixin
    from chat_parts.autotitle_mixin import AutoTitleMixin
    from chat_parts.explain_mixin import ExplainMixin


class ChatWindow(ExplainMixin, WindowChromeMixin, AttachmentsMixin,
                 SendStreamMixin, BubbleRenderMixin, SeriousModeMixin,
                 SessionsMixin, AutoTitleMixin, QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        apply_chat_style(self)
        self.setWindowTitle("和奶龙聊天")
        # 必须用 Qt.Window 而非 Qt.Dialog：macOS 上 Qt.Dialog 会实例化为
        # QNSPanel（NSPanel），而系统的「大写锁定键切换中/英」只对普通
        # NSWindow 生效——NSPanel 聚焦时按 CapsLock 会被当成大写锁定，
        # 打出的英文全变大写（2026-11-28 实测 probe 结论）。Qt.Tool 同理。
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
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
        self._drag_overlay = None    # 拖文件悬停时的「+」模糊遮罩（懒创建）
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.timeout.connect(self._flush_streaming_bubble)
        self._stream_pending_text = ""
        self._stream_last_rewrite = 0.0  # 上次整泡重画时刻（渲染式流式节流）
        # 流式增量渲染（滚动卡顿修复）：逐行定稿前缀 + 自适应重画节流
        self._stream_fin_text = ""           # 已定稿原文前缀
        self._stream_fin_html = ""           # 已定稿前缀的渲染 HTML
        self._stream_rewrite_interval = 0.12 # 重画最小间隔（秒，自适应）
        # 滚动暂停重画：滚轮活跃期间不重画文档（停滚 260ms 恢复）
        self._user_scrolling = False
        self._scroll_pause_timer = QTimer(self)
        self._scroll_pause_timer.setSingleShot(True)
        self._scroll_pause_timer.setInterval(260)
        self._scroll_pause_timer.timeout.connect(
            lambda: setattr(self, "_user_scrolling", False))
        self._stream_start = None
        self._stream_end = None
        self._stream_bubble_start = None
        self._stream_placeholder = False
        self._stream_trailing_cr = False
        self._stream_generation = 0
        self._stream_view_index = None   # 流式占位在 _history_view_messages 的下标
        self._stream_started_at = None   # 本轮生成开始时刻（算用时）
        self._stream_seed = ""           # 「继续」续写的种子（半截回答）
        # Pi 式 agent 过程透明：步骤块 + 思考流（认真模式/思考模型）
        self._stream_steps = []          # 🔍搜索/📖读网页/💭思考 步骤行
        self._stream_reasoning = ""      # 思考过程累计全文（随完成落历史）
        self._stream_reasoning_shown = False  # 思考区是否已出现在气泡里
        self._stream_thinking_expanded = True  # 思考过程区块展开态（生成中展开）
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

        # 标题栏（奶龙黄主题：标题右侧一枚橙色小徽标，呼应奶龙的胶囊 tag）
        bar = TitleBar("和奶龙聊天")
        tag = QLabel("AI 对话")
        tag.setStyleSheet(
            "QLabel{color:#e8862e; background:#fdf1e2;"
            "border:1px solid #f3d9b6; border-radius:8px;"
            "font-size:10px; font-weight:600; padding:1px 8px;}")
        tag.setToolTip("奶龙 AI 对话 · 奶黄新装")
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
        self._btn_image.setIcon(icons.icon("plus", "#c8860d", 18))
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
        self._btn_brain.setIcon(icons.icon("gear", "#c8860d", 15))
        self._btn_brain.setIconSize(QSize(15, 15))
        self._btn_brain.setFixedHeight(28)
        self._btn_brain.setToolTip("调整这个奶龙的智能大脑：人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)
        # 认真模式开关：先联网查证再回答，回复带 [n] 编号来源（技术栈方案）
        self._btn_serious = QPushButton("认真模式")
        self._btn_serious.setProperty("role", "ghost")
        self._btn_serious.setIcon(icons.icon("target", "#c8860d", 15))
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
        # 划词讲解：工具行插「讲解划词」按钮 + 启动后台选区采样线程
        self._explain_init(tools)

        # 会话初始化：载入上次对话（或迁移旧数据/新建），渲染欢迎语。
        self._session_init()


# ---- 兼容层：facade 属性写穿 -------------------------------------------
# 拆分前，路径常量与 ChatClient 等名字由本模块直接持有；测试与脚本通过
# `chat_window._HISTORY_PATH = tmp`、`mock.patch.object(chat_window,
# "ChatClient", Fake)` 注入替身。拆分后这些名字的真正消费方在
# chat_parts/*，若只在 facade 上赋值，消费方读到的仍是原值（且路径类
# 注入会静默指向真实用户数据）。这里把模块对象换成可写穿的类型：
# 登记的名字 setattr 时同步写进消费模块，getattr 在本地缺失时回读。
import importlib
import sys
import types

_FORWARD_NAMES = {
    "_HISTORY_PATH": ("nailongpet.dialogue.chat_parts.common",
                      "chat_parts.common"),
    "_SESSIONS_PATH": ("nailongpet.dialogue.chat_parts.common",
                       "chat_parts.common"),
    "_SESSIONS_DIR": ("nailongpet.dialogue.chat_parts.common",
                      "chat_parts.common"),
    "ChatClient": ("nailongpet.dialogue.chat_parts.send_mixin",
                   "chat_parts.send_mixin",
                   "nailongpet.dialogue.chat_parts.autotitle_mixin",
                   "chat_parts.autotitle_mixin"),
}


class _ChatWindowModule(types.ModuleType):
    """ChatWindow facade 的模块类型：登记名写穿到消费模块（见上方表）。

    setattr 始终保留本地拷贝（unittest.mock 判定 attribute 是否为
    “模块自有”看的是 __dict__，保留拷贝可让恢复路径确定地走 setattr）。
    """

    _forward_map = {}

    def __getattr__(self, name):
        targets = type(self)._forward_map.get(name)
        if targets:
            return getattr(targets[0], name)
        raise AttributeError(
            "module %r has no attribute %r" % (__name__, name))

    def __setattr__(self, name, value):
        targets = type(self)._forward_map.get(name)
        if targets:
            for mod in targets:
                setattr(mod, name, value)
        super().__setattr__(name, value)


def _install_facade_forwarding():
    """把 sys.modules（及父包属性）中的本模块换成写穿实例（幂等）。"""
    current = sys.modules.get(__name__)
    if type(current) is _ChatWindowModule:
        return
    resolved = {}
    for name, candidates in _FORWARD_NAMES.items():
        mods = []
        for mod_name in candidates:
            try:
                mods.append(importlib.import_module(mod_name))
            except ImportError:
                continue
        if mods:
            resolved[name] = tuple(mods)
    _ChatWindowModule._forward_map = resolved
    facade = _ChatWindowModule(__name__)
    facade.__dict__.update(current.__dict__)
    sys.modules[__name__] = facade
    parent, _, leaf = __name__.rpartition(".")
    if parent:
        pkg = sys.modules.get(parent)
        if pkg is not None:
            setattr(pkg, leaf, facade)


_install_facade_forwarding()

