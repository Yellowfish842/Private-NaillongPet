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
    chat_parts/brain_mixin.py        大脑对话框/设置入口/状态与 token 统计
    chat_parts/sessions_mixin.py     多会话管理与侧栏
    chat_parts/autotitle_mixin.py    前情纪要/自动标题/人设标签
"""

from PyQt5.QtCore import Qt, QTimer, QSize
from PyQt5.QtGui import QBrush, QColor, QTextCharFormat
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit,
    QSizePolicy, QApplication,
)

from . import ai_config
from .ui_kit import apply_chat_style

# ---- 各职责 mixin ----
from .chat_parts.window_mixin import WindowChromeMixin
from .chat_parts.attachments_mixin import AttachmentsMixin
from .chat_parts.send_mixin import SendStreamMixin
from .chat_parts.render_mixin import BubbleRenderMixin
from .chat_parts.brain_mixin import BrainSettingsMixin
from .chat_parts.sessions_mixin import SessionsMixin
from .chat_parts.autotitle_mixin import AutoTitleMixin


class ChatWindow(WindowChromeMixin, AttachmentsMixin, SendStreamMixin,
                 BubbleRenderMixin, BrainSettingsMixin,
                 SessionsMixin, AutoTitleMixin, QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # 提前读配置：窗口壳按 chat_theme 在构造期二选一（classic 的
        # 无边框/尺寸/TitleBar 必须建窗前定，无法事后切换）。
        self._cfg = ai_config.load_config()
        self._classic = self._chat_theme() == "classic"
        self.setWindowTitle("和奶龙聊天")
        if self._classic:
            # ==== 旧版原样（fc235c5^）：无边框 + 自定义标题栏 + 自绘背景板 ====
            # 必须用 Qt.Window 而非 Qt.Dialog：macOS 上 Qt.Dialog 会实例化为
            # QNSPanel（NSPanel），而系统的「大写锁定键切换中/英」只对普通
            # NSWindow 生效——NSPanel 聚焦时按 CapsLock 会被当成大写锁定，
            # 打出的英文全变大写（2026-11-28 实测 probe 结论）。Qt.Tool 同理。
            self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
            # 2026-12-11：窗口放大到与 WorkBuddy 同量级（旧版 460×560 太小，
            # 一打开只有巴掌大）。最小值同步抬到展开侧栏的舒适宽度。
            self.setMinimumSize(720, 560)
            self._apply_initial_geometry()
        else:
            # 使用系统原生标题栏和窗口边框，保持普通桌面窗口外观。
            self.setWindowFlags(Qt.Window)
            self.setMinimumSize(720, 560)
            self._apply_initial_geometry()
        self.setAcceptDrops(True)     # 支持拖图片进窗口

        self._sidebar = None         # 对话历史侧栏（布局阶段创建）
        self._client = None          # 当前 ChatClient
        self._full_reply = ""        # 正在流式拼接的回复
        self._history = []           # [{"role","content","images"?,"files"?}]
        self._session = None         # 当前会话 dict（见 _sessions_load 注释）
        self._sessions_data = None   # 会话表 {"version","active_id","sessions"}
        self._title_client = None    # 自动标题生成线程
        self._label_client = None    # 人设标签（傲娇奶龙）生成线程
        self._reply_history_indices = {}
        self._code_blocks = {}       # 消息 id -> [代码块文本]（供「复制代码」链接）
        self._thumb_cache = {}       # (path, mtime_ns, size) -> data URL
        self._cfg = ai_config.load_config()
        self._pending_images = []    # 待发送的本地图片路径列表
        self._pending_files = []     # 待发送的文档文件路径列表
        self._pending_dirs = []      # 待发送的文件夹路径列表（发目录树清单）
        self._pending_media = []     # 待发送的视频/音频路径（发送时抽帧/读元信息）
        self._file_chips = {}        # 输入框胶囊 id -> 本地路径（与文档对账）
        self._chip_seq = 0           # 胶囊 id 自增序号
        self._attach_hrefs = {}      # "attach:N" -> 本地路径（chip 悬停预览）
        self._attach_hrefs_seq = 0
        self._hover_preview = None   # 悬停附件 chip 时的浮动预览窗（懒创建）
        self._drag_overlay = None    # 拖文件悬停时的「+」模糊遮罩（懒创建）
        self._stream_timer = QTimer(self)
        self._stream_timer.setSingleShot(True)
        self._stream_timer.timeout.connect(self._flush_streaming_bubble)
        # 生成时钟：流式期间 250ms 一次重画待回复气泡，让状态区
        # 「💭 深度思考中 · X.X 秒 / 生成中 · X.X 秒」实时走字
        # （开表见 _append_bubble，停表见 _reset_stream_pending）
        self._stream_clock = QTimer(self)
        self._stream_clock.setInterval(250)
        self._stream_clock.timeout.connect(self._on_stream_clock)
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
        self._stream_generation = 0
        self._stream_view_index = None   # 流式占位在 _history_view_messages 的下标
        self._stream_started_at = None   # 本轮生成开始时刻（算用时）
        self._stream_seed = ""           # 「继续」续写的种子（半截回答）
        # Pi 式 agent 过程透明：步骤块 + 思考流（工具步骤/思考模型）
        self._stream_steps = []          # 🔍搜索/📖读网页/💭思考 步骤行
        self._stream_reasoning = ""      # 思考过程累计全文（随完成落历史）
        self._stream_reasoning_shown = False  # 思考区是否已出现在气泡里
        self._stream_thinking_expanded = True  # 思考过程区块展开态（生成中展开）
        self._stream_mode = "content"    # 当前增量流的段落：reasoning/content
        self._stream_model = ""          # 本轮回答所用模型（完成时气泡标注）
        self._fmt_muted = QTextCharFormat()   # 思考过程=灰色小字
        self._fmt_muted.setForeground(QBrush(QColor("#8a97b0")))

        # 外层：左侧对话历史侧栏（可收起为窄条） + 右侧聊天主体
        # classic=旧版奶龙黄侧栏逐字版；minimal=Qt 默认外观版
        if self._classic:
            from .sessions_panel_legacy import SessionsSidebar
        else:
            from .sessions_panel import SessionsSidebar

        if self._classic:
            # classic 标题栏通栏在窗口最顶部（2026-12-07 用户反馈 mac
            # 红绿灯和侧栏内容重叠）：红绿灯落在标题栏让出的左侧留白里，
            # 侧栏整体下移，不再压住窗口按钮。仅 classic 版有自绘标题栏，
            # minimal 版用系统标题栏；右上角无自绘 ✕（关闭=红绿灯）。
            from .ui_kit_legacy import TitleBar
            win_lay = QVBoxLayout(self)
            win_lay.setContentsMargins(0, 0, 0, 0)
            win_lay.setSpacing(0)
            bar = TitleBar("和奶龙聊天")
            bar.setObjectName("titlebar")
            tag = QLabel("AI 对话")
            tag.setStyleSheet(
                "QLabel{color:#e8862e; background:#fdf1e2;"
                "border:1px solid #f3d9b6; border-radius:8px;"
                "font-size:10px; font-weight:600; padding:1px 8px;}")
            tag.setToolTip("奶龙 AI 对话 · 奶黄新装")
            bar.layout().insertWidget(2, tag)
            win_lay.addWidget(bar)
            self._title_bar = bar
            mid = QWidget()
            outer = QHBoxLayout(mid)
            win_lay.addWidget(mid, 1)
        else:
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
        # icons 供工具行按钮（classic 取旧版金色线性图标）
        from . import icons as _icons

        body = QWidget()
        body_lay = QVBoxLayout(body)
        if self._classic:
            body_lay.setContentsMargins(14, 6, 14, 4)
            body_lay.setSpacing(8)
        else:
            body_lay.setContentsMargins(8, 8, 8, 8)
            body_lay.setSpacing(6)
        root.addWidget(body, 1)

        # 消息区：Qt 原生 QTextBrowser（公式以高清图片内嵌，单一显示模式）
        self._history_view_messages = []
        self._body_lay = body_lay
        self._build_view()

        # 输入区：白色圆角卡片套壳（classic 主题生效，见 ui_kit_classic
        # 的 QSS_CHAT #inputCard；minimal 主题下套壳透明不可见），内含
        # 附件按钮 + 输入框 + 发送按钮；附件以胶囊形式直接嵌入输入文本
        # 之中（见 _insert_capsules）。
        input_card = QWidget()
        input_card.setObjectName("inputCard")
        input_row = QHBoxLayout(input_card)
        input_row.setContentsMargins(8, 8, 8, 8)
        input_row.setSpacing(8)
        if self._classic:
            # 旧版：无字「+」图标方钮（金褐线性图标，48×48 与输入框同高）
            self._btn_image = QPushButton()
            self._btn_image.setIcon(_icons.icon("plus", "#c8860d", 18))
            self._btn_image.setIconSize(QSize(18, 18))
            self._btn_image.setFixedSize(48, 48)
            self._btn_image.setCursor(Qt.PointingHandCursor)
        else:
            self._btn_image = QPushButton("附件")
        self._btn_image.setProperty("role", "soft")
        self._btn_image.setToolTip("添加图片或文件（也可直接拖进窗口，"
                                   "会以胶囊嵌入文本）")
        self._btn_image.clicked.connect(self._pick_files)
        input_row.addWidget(self._btn_image)
        # QTextEdit（而非 QPlainTextEdit）：只有它能内嵌图片字符——
        # 附件胶囊就是文档里的一个图片字符，跟随文本换行/删除。
        self._input = QTextEdit()
        self._input.setAcceptRichText(False)   # 粘贴降级为纯文本
        self._input.setPlaceholderText(self._input_placeholder())
        self._input.setFixedHeight(48 if self._classic else 64)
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
        if self._classic:
            self._btn_send.setFixedSize(72, 48)
        self._btn_send.setToolTip("发送消息；生成中点它可停止回复")
        self._btn_send.clicked.connect(self.send)
        input_row.addWidget(self._btn_send)
        body_lay.addWidget(input_card)

        # 工具行（classic=旧版：金色线性图标 + 幽灵按钮 + 28px 固定高度，
        # 高度 28：QSS padding 上下各 6px + 13px 字体行高 ≈27px；
        # minimal=普通按钮。新建对话入口在侧栏）
        tools = QHBoxLayout()
        tools.setSpacing(6 if self._classic else 16)
        self._btn_brain = QPushButton("大脑设置")
        if self._classic:
            self._btn_brain.setProperty("role", "ghost")
            self._btn_brain.setIcon(_icons.icon("gear", "#c8860d", 15))
            self._btn_brain.setIconSize(QSize(15, 15))
            self._btn_brain.setFixedHeight(28)
        self._btn_brain.setToolTip("调整这个奶龙的智能大脑：人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)
        # 模型/账号快速切换（文件夹式子菜单：账号=可收起分组；只切当前对话）
        self._cmb_model_switcher = self._build_model_switcher()
        if self._classic:
            self._cmb_model_switcher.setFixedHeight(28)
        tools.addWidget(self._cmb_model_switcher)
        # 认真模式开关已删除（2026-12-10 v10：与 DeepSeek Harness 统一，
        # 单一 Agent 模式——查证/规划/校验全由模型按问题复杂度自取）
        tools.addStretch(1)
        self._lbl_status = QLabel("")
        if self._classic:
            self._lbl_status.setProperty("role", "hint")
        # 状态长文本不参与宽度分配，避免挤压截断左侧按钮；全文放 tooltip
        self._lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self._lbl_status)
        # 会话累计 token（常驻右侧；学 new-api 仪表盘的客户端微缩版）
        self._lbl_tokens = QLabel("")
        self._lbl_tokens.setProperty("role", "hint")
        self._lbl_tokens.setToolTip("本会话所有回复累计消耗的令牌数")
        tools.addWidget(self._lbl_tokens)
        body_lay.addLayout(tools)

        # 会话初始化：载入上次对话（或迁移旧数据/新建），渲染欢迎语。
        self._session_init()
        # 界面版本（双版本保留 2026-12-07）：按配置应用皮肤。
        self._apply_chat_theme()

    # ================= 界面版本（最简版 ⇄ 经典奶龙黄） =================
    def _chat_theme(self):
        try:
            t = self._cfg.get("chat_theme")
        except AttributeError:
            t = "minimal"
        return "classic" if t == "classic" else "minimal"

    def _is_classic(self):
        # 构造期定版（窗口壳无法原地互切），渲染层每帧读此判定
        return getattr(self, "_classic", False)

    def _apply_chat_theme(self):
        """按构造期版本应用皮肤并联动主题相关取色（纯外观，功能不动）。

        classic 走 ui_kit_legacy（旧版原样：chatRoot objectName + 自绘
        渐变背景板 + 淡入/原生标题改造 + 旧 QSS_CHAT）；minimal 走
        ui_kit.apply_chat_style（Qt 默认外观）。构造期调用一次。
        """
        if self._classic:
            from . import ui_kit_legacy as uik
            uik.apply_chat_style(self)
        else:
            apply_chat_style(self)
        self.ensurePolished()
        # 思考过程灰字：classic 用旧版暖棕，minimal 保持现蓝灰
        self._fmt_muted.setForeground(QBrush(QColor(
            "#a8946a" if self._classic else "#8a97b0")))
        if self._view_is_built():
            try:
                self._render_history()   # 气泡 HTML 按当前主题渲染
            except Exception:
                pass
        if getattr(self, "_input", None) is not None:
            self._input.setPlaceholderText(self._input_placeholder())
            # classic 占位符用旧版浅棕（palette 走，QSS 不支持该属性）
            from PyQt5.QtGui import QPalette
            if self._classic:
                pal = self._input.palette()
                pal.setColor(QPalette.PlaceholderText, QColor("#b08d4f"))
                self._input.setPalette(pal)

    def _apply_initial_geometry(self):
        """Choose a readable initial size without exceeding the current screen.

        2026-12-11：目标尺寸对齐 WorkBuddy 主窗（约 1100×780），按屏幕等比收缩。
        """
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1100, 780)
            return
        area = screen.availableGeometry()
        if self._classic:
            # 经典皮肤：对齐 WorkBuddy 主窗（上限 1280×820）；小屏按
            # 可用区 90%/92% 等比收缩，大窗在小逻辑分辨率屏上也撑得满。
            target_w, target_h = 1280, 820
            ratio_w, ratio_h = 0.90, 0.92
        else:
            target_w, target_h = 1100, 760
            ratio_w, ratio_h = 0.80, 0.86
        width = min(target_w, max(520, int(area.width() * ratio_w)))
        height = min(target_h, max(560, int(area.height() * ratio_h)))
        width = min(width, max(self.minimumWidth(), area.width() - 48))
        height = min(height, max(self.minimumHeight(), area.height() - 72))
        self.resize(width, height)

    def _input_placeholder(self):
        if self._is_classic():
            return ("跟奶龙说点什么…（Enter 发送，Shift+Enter 换行；"
                    "拖入的文件会以胶囊嵌在这里）")
        if self.width() < 620:
            return "输入消息… 回车发送，Shift+回车换行"
        return ("跟奶龙说点什么…（回车发送，Shift+回车换行；"
                "文件可直接拖进窗口）")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._classic:
            # 旧版背景板由 ui_kit_legacy._WindowPolisher 在 Resize 事件里
            # 自动同步尺寸，这里无需处理。
            return
        if getattr(self, "_input", None) is not None:
            self._input.setPlaceholderText(self._input_placeholder())

