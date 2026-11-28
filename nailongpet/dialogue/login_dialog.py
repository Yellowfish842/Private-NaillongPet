"""「奶龙的智能大脑」—— AI 登录 / 设置界面。

两种形态（同一个窗口，登录成功后无缝切换）：
  - 未登录：填 API Key + 服务商地址，可先「测试连接」
  - 已登录：显示当前账号信息，可改 Key、调对话细节、退出登录

对外：
    dlg = BrainDialog(parent)
    if dlg.exec_() and dlg.config_changed:   # 配置真的被改过
        ...
"""
from PyQt5.QtCore import Qt, QSize, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QSlider, QSpinBox, QPlainTextEdit, QFrame,
    QStackedWidget, QCheckBox, QMessageBox, QScrollArea,
)

try:
    from . import ai_config
    from .ai_client import normalize_base
    from .ui_kit import apply_chat_style, TitleBar
    from . import icons
except ImportError:  # 被当成普通脚本运行
    import ai_config
    from ai_client import normalize_base
    from ui_kit import apply_chat_style, TitleBar
    import icons


PRESETS = [
    # (显示名, API 地址, 默认模型)
    ("DeepSeek", "https://api.deepseek.com", "deepseek-chat"),
    ("OpenAI", "https://api.openai.com", "gpt-4o-mini"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas", "glm-4-flash"),
    ("月之暗面 Kimi", "https://api.moonshot.cn", "moonshot-v1-8k"),
    ("自定义 (OpenAI 兼容)", "", ""),
]


class _ModelListWorker(QThread):
    """后台拉取服务商可用模型列表（GET /v1/models）。"""

    sig_ok = pyqtSignal(list)
    sig_fail = pyqtSignal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config

    def run(self):
        try:
            from .ai_client import list_models
        except ImportError:
            from ai_client import list_models
        try:
            self.sig_ok.emit(list_models(self._config))
        except Exception as e:
            self.sig_fail.emit(str(e))


class _TestWorker(QThread):
    """后台「测试连接」：拿小 prompt 请求一次。"""

    sig_ok = pyqtSignal(str)
    sig_fail = pyqtSignal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config
        self._stop = None  # 复用 ai_client 的机制太重，简单跑一次即可

    def run(self):
        try:
            from .ai_client import _stream
        except ImportError:
            from ai_client import _stream
        import threading
        payload = {
            "config": dict(self._config),
            "messages": [
                {"role": "system", "content": "只回复两个字符：收到"},
                {"role": "user", "content": "ping"},
            ],
        }
        try:
            chunks = list(_stream(payload, threading.Event()))
            self.sig_ok.emit("".join(chunks).strip()[:40] or "连接成功")
        except Exception as e:
            self.sig_fail.emit(str(e))


# 认真模式状态横幅（设置页顶部，仅开启时可见）：设置页不再提供
# 认真开关——开/关只在聊天窗口「🎯 认真模式」按钮操作，这里如实
# 反映当前状态并解释本模式的含义。
_SERIOUS_BANNER_TEXT = (
    "正在认真中——奶龙已停止角色扮演，化身强力 AI 助手："
    "先联网查证再回答，人设口吻暂歇，来源编号见回答末尾。")
_SERIOUS_BANNER_SS = (
    "QLabel{background:#e8effd; color:#2b53c4; border:1px solid #b9caf5;"
    " border-radius:8px; padding:8px 10px; font-size:12px; font-weight:600;}")
# 认真模式锁定参数的蓝色高亮：被系统接管的配置项以蓝色呈现（而非
# 单调灰置），一眼分清「锁定的认真参数」与「可调的闲聊参数」。
_BLUE_SLIDER_SS = (
    "QSlider::groove:horizontal:disabled{background:#c9d7f8;}"
    "QSlider::sub-page:horizontal:disabled{background:#8fadf4;}"
    "QSlider::handle:horizontal:disabled{background:#2b5bd7;"
    " width:14px; margin:-4px 0; border-radius:7px;}")
_BLUE_SPIN_SS = ("QSpinBox:disabled{color:#2b5bd7; background:#eef3ff;"
                 " border:1px solid #b9caf5;}")
_BLUE_CHECK_SS = "QCheckBox:disabled{color:#2b5bd7; font-weight:600;}"
_BLUE_PROMPT_SS = ("QPlainTextEdit:disabled{color:#2b5bd7;"
                   " background:#eef3ff; border:1px solid #b9caf5;}")


class BrainDialog(QDialog):
    """奶龙的智能大脑。

    session_brain=None  → 全局模式：编辑全局配置（Key/服务商/对话细节）；
    session_brain=dict  → 会话模式：编辑某个奶龙（会话）的独立大脑——
        人设/随机度/回复长度/记忆条数/联网开关/认真模式写回传入的
        dict（不写全局配置）；API 连接（Key/服务商）与搜索引擎、
        记住记录仍属全局，相关行隐藏。
    persona_locked=True → 会话模式下人设只读（创建后锁定，仅可查看；
        其余参数仍可调整）。新建对话时传 False 允许填写人设。
    认真模式开启时（全局或会话），设置页顶部显示「正在认真中」蓝色
    横幅（奶龙停止角色扮演化身强力 AI 助手），被它接管的配置（随机度/
    回复长度/联网/人设）蓝色锁定并解释原因，显示值=实际生效参数。
    设置页不提供认真开关——开/关只在聊天窗口「🎯 认真模式」按钮。
    """

    # 会话大脑拥有的键（其余设置仍为全局）
    _BRAIN_KEYS = ("persona_enabled", "persona_prompt", "temperature",
                   "max_tokens", "web_search", "serious_mode")

    def __init__(self, parent=None, session_brain=None, persona_locked=False):
        super().__init__(parent)
        apply_chat_style(self)
        self._session_brain = session_brain          # None=全局模式
        self._persona_locked = bool(persona_locked)  # 会话模式：人设只读
        self.setWindowTitle(
            "这个奶龙的大脑" if session_brain is not None else "奶龙的智能大脑")
        self.setModal(False)
        self.setMinimumWidth(520)
        self._test_worker = None
        self._models_worker = None
        self.config_changed = False   # 对外：保存后是否真的改过配置

        self._cfg = ai_config.load_config()

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        # 自定义标题栏（无边框窗口可拖动）
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        bar = TitleBar(
            "这个奶龙的大脑" if session_brain is not None else "奶龙的智能大脑")
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setToolTip("关闭窗口")
        btn_close.clicked.connect(self.close)
        bar.add_button(btn_close)
        root.addWidget(bar)

        body = QFrame()
        body.setObjectName("body")
        root.addWidget(body, 1)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(18, 6, 18, 4)
        body_lay.setSpacing(12)

        # 顶部标语（AI Life OS 风：无 emoji，交给主题色与排版）
        banner_text = ("这个奶龙的大脑·人设与参数（每个奶龙独立）"
                       if session_brain is not None
                       else "我的智能大脑·连接设置")
        banner = QLabel(banner_text)
        banner.setProperty("role", "title")
        body_lay.addWidget(banner)

        # ---------- 两页：登录页 / 已登录设置页 ----------
        self._stack = QStackedWidget()
        body_lay.addWidget(self._stack, 1)
        self._page_login = self._build_login_page()
        self._page_settings = self._build_settings_page()
        self._stack.addWidget(self._page_login)
        self._stack.addWidget(self._page_settings)

        self._refresh_state()
        self._load_values()

    # ================= 页面 1：登录 =================
    def _build_login_page(self):
        page = QFrame()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        hint = QLabel("还没有登录 AI 账号。填好 API Key，奶龙的大脑就能转起来啦～")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        row = 0

        lab_provider = QLabel("服务商")
        self._cb_provider = QComboBox()
        self._cb_provider.setToolTip("选择 AI 服务商，选中后会自动填入地址和默认模型")
        for name, _, _ in PRESETS:
            self._cb_provider.addItem(name)
        self._cb_provider.currentIndexChanged.connect(self._on_provider_changed)
        grid.addWidget(lab_provider, row, 0)
        grid.addWidget(self._cb_provider, row, 1, 1, 2)
        row += 1

        lab_base = QLabel("API 地址")
        self._ed_base = QLineEdit()
        self._ed_base.setPlaceholderText("https://api.deepseek.com")
        self._ed_base.setToolTip("AI 服务的接口地址，用服务商默认值即可；中转站可填自定义地址")
        self._ed_base.textEdited.connect(self._on_base_edited)
        grid.addWidget(lab_base, row, 0)
        grid.addWidget(self._ed_base, row, 1, 1, 2)
        row += 1

        lab_key = QLabel("API Key")
        self._ed_key = QLineEdit()
        self._ed_key.setEchoMode(QLineEdit.Password)
        self._ed_key.setPlaceholderText("sk-...（保存后存在本机，不上传）")
        self._ed_key.setToolTip("在服务商官网申请的密钥；只保存在本机，不会上传")
        btn_eye = QPushButton()
        btn_eye.setIcon(icons.icon("eye", "#2b5bd7", 14))
        btn_eye.setIconSize(QSize(14, 14))
        btn_eye.setFixedSize(34, 28)
        btn_eye.setCursor(Qt.PointingHandCursor)
        btn_eye.setToolTip("显示 / 隐藏 API Key")
        btn_eye.clicked.connect(self._toggle_key_visible)
        self._eye_btn = btn_eye          # 显隐切换时换图标用
        grid.addWidget(lab_key, row, 0)
        grid.addWidget(self._ed_key, row, 1)
        grid.addWidget(btn_eye, row, 2)
        row += 1

        lab_model = QLabel("模型")
        self._cb_model = QComboBox()
        self._cb_model.setEditable(True)
        self._cb_model.setToolTip("要调用的模型；可点右侧 ⟳ 拉取列表后选择，也可手动输入")
        grid.addWidget(lab_model, row, 0)
        grid.addWidget(self._cb_model, row, 1)
        self._btn_models = QPushButton("⟳")
        self._btn_models.setFixedSize(34, 28)
        self._btn_models.setCursor(Qt.PointingHandCursor)
        self._btn_models.setToolTip(
            "拉取这个服务商当前所有可用的模型，点模型框选择")
        self._btn_models.clicked.connect(self._fetch_models)
        grid.addWidget(self._btn_models, row, 2)
        row += 1

        grid.setColumnMinimumWidth(1, 260)
        lay.addLayout(grid)

        self._lbl_test = QLabel("")
        self._lbl_test.setProperty("role", "hint")
        self._lbl_test.setWordWrap(True)
        lay.addWidget(self._lbl_test)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self._btn_test = QPushButton("测试连接")
        self._btn_test.setToolTip("用当前填的配置发一条小消息，验证能不能连通")
        self._btn_test.clicked.connect(self._test_connection)
        btns.addWidget(self._btn_test)
        self._btn_login = QPushButton("登录")
        self._btn_login.setDefault(True)
        self._btn_login.setToolTip("保存当前配置，完成接入")
        self._btn_login.clicked.connect(self._save_login)
        btns.addWidget(self._btn_login)
        lay.addLayout(btns)

        # 底部小字
        tip = QLabel("没有 Key？去服务商官网申请一个就行（OpenAI 兼容接口都可以）")
        tip.setProperty("role", "hint")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        return page

    # ================= 页面 2：已登录设置 =================
    def _build_settings_page(self):
        page = QFrame()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # 认真模式状态横幅：仅开启时可见（设置页无开关，见类注释）
        self._banner_serious = QLabel(_SERIOUS_BANNER_TEXT)
        self._banner_serious.setWordWrap(True)
        self._banner_serious.setStyleSheet(_SERIOUS_BANNER_SS)
        self._banner_serious.hide()
        outer.addWidget(self._banner_serious)

        # 内容放进滚动区：认真模式锁定/人设卡很长时页面照常可滚动查看
        # （锁定 = 不可编辑 ≠ 不能看）。
        # 注意：body 只能挂进 scroll（setWidget 会 reparent）；若先
        # outer.addWidget(body) 再 setWidget，outer 布局残留指向 body
        # 的空壳 item，与 widgetResizable 尺寸计算冲突 → 滚动条不出现
        # （「锁定后页面滚不动」的根因）。
        body = QFrame()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet(
            "QScrollArea{background:transparent; border:none;}")
        scroll.setWidget(body)
        scroll.setMinimumHeight(430)
        outer.addWidget(scroll, 1)

        # 账号卡
        acc = QFrame()
        acc_lay = QHBoxLayout(acc)
        acc_lay.setContentsMargins(10, 6, 10, 6)
        lab = QLabel("已登录")
        lab.setProperty("role", "title")
        acc_lay.addWidget(lab)
        self._lbl_account = QLabel("")
        self._lbl_account.setProperty("hint", "role")
        acc_lay.addWidget(self._lbl_account)
        acc_lay.addStretch(1)
        btn_logout = QPushButton("退出登录")
        btn_logout.setProperty("role", "ghost")
        btn_logout.setToolTip("忘掉这把 API Key（对话细节设置会保留）")
        btn_logout.clicked.connect(self._logout)
        acc_lay.addWidget(btn_logout)
        lay.addWidget(acc)

        # 对话细节
        sec = QLabel("对话细节")
        sec.setProperty("role", "title")
        lay.addWidget(sec)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        row = 0

        # 人设（开关 + 预设 + 角色卡）
        self._ck_persona = QCheckBox("开启人设（不勾选 = 奶龙本体直接回答，无特定性格）")
        self._ck_persona.setToolTip(
            "开启后奶龙会完全扮演下面的人设角色；不开启则没有性格设定，"
            "只以「奶龙」这个名字正常回答问题")
        grid.addWidget(self._ck_persona, row, 1)
        row += 1

        # 预设人设：选中即自动填充下方角色卡，可再手动修改（=自定义）
        self._lab_preset = QLabel("人设预设")
        self._cb_persona_preset = QComboBox()
        self._cb_persona_preset.setToolTip(
            "选择一个现成人设自动填充角色卡；填完还能直接改，改成什么样就扮演什么样")
        self._cb_persona_preset.addItem("自定义（直接编辑下方角色卡）", "")
        # 方案九 9.2：内置预设 + config_dir/personas/*.json 自定义卡合并
        # （同名内置优先；坏卡跳过不影响其余卡片）
        for name, card in ai_config.load_persona_cards():
            self._cb_persona_preset.addItem(name, card)
        self._cb_persona_preset.currentIndexChanged.connect(
            self._on_preset_changed)
        grid.addWidget(self._lab_preset, row, 0)
        grid.addWidget(self._cb_persona_preset, row, 1)
        row += 1

        lab_prompt = QLabel("人设卡（奶龙将扮演的角色：身份·性格·口吻）")
        self._ed_prompt = QPlainTextEdit(self._cfg.get("persona_prompt", ""))
        self._ed_prompt.setFixedHeight(110)
        self._ed_prompt.setToolTip(
            "写一张角色卡：身份、性格、口癖、示例台词——写得越具体，奶龙演得越像")
        self._ed_prompt.setPlaceholderText(
            "写一张角色卡，奶龙会完全扮演它。写得越具体越像，例：\n"
            "你是「星尘」，一只来自喵星的小猫侦探，说话神秘兮兮，"
            "爱用「本侦探」自称，句尾偶尔加「喵」，聪明但爱卖关子……\n"
            "（建议写：身份、性格、口癖、示例台词）\n"
            "注意：请勿包含贬义词汇（如“傻子”），模型会拒绝配合。")
        grid.addWidget(lab_prompt, row, 0, Qt.AlignTop)
        grid.addWidget(self._ed_prompt, row, 1)
        row += 1
        self._lab_prompt = lab_prompt
        self._ck_persona.toggled.connect(self._on_persona_toggled)

        # 联网搜索
        self._ck_web = QCheckBox("联网搜索（AI 自主决定是否搜索及搜什么关键词）")
        self._ck_web.setChecked(bool(self._cfg.get("web_search", True)))
        self._ck_web.setToolTip("允许 AI 自己决定要不要上网搜资料来回答")
        grid.addWidget(QLabel("联网"), row, 0)
        grid.addWidget(self._ck_web, row, 1)
        row += 1

        # （认真模式没有开关行：开/关只在聊天窗口「🎯 认真模式」按钮；
        #   开启后这里以顶部横幅 + 蓝色锁定参数如实反映状态）

        # 搜索引擎后端（专业搜索质量远好于免费 Bing）——全局设置，
        # 会话（奶龙）模式下隐藏（搜索服务账号所有奶龙共用）
        self._lab_search = QLabel("搜索引擎")
        self._cb_search = QComboBox()
        self._cb_search.setToolTip("联网搜索用的后端；免费 Bing 不需要 Key")
        self._cb_search.addItem("免费 Bing（无需 Key，质量一般）", "bing")
        self._cb_search.addItem("博查 Bocha（国内直连，带 AI 摘要）", "bocha")
        self._cb_search.addItem("智谱 web-search-pro（国内直连）", "zhipu")
        self._cb_search.addItem("Tavily（海外服务）", "tavily")
        self._ed_search_key = QLineEdit()
        self._ed_search_key.setPlaceholderText(
            "搜索服务 API Key（选免费 Bing 可不填）")
        self._ed_search_key.setToolTip("搜索服务的 API Key；选免费 Bing 时可不填")
        se = QHBoxLayout()
        se.addWidget(self._cb_search, 1)
        se.addWidget(self._ed_search_key, 2)
        grid.addWidget(self._lab_search, row, 0)
        grid.addLayout(se, row, 1)
        row += 1

        # 随机度
        lab_temp = QLabel("随机度 temperature")
        self._sl_temp = QSlider(Qt.Horizontal)
        self._sl_temp.setRange(1, 10)          # 0.1 ~ 1.0（实测更高会长回复漂移出乱码）
        self._sl_temp.setToolTip("回复的活泼程度：低=稳重准确，高=跳脱有创意")
        self._lbl_temp_val = QLabel()
        self._sl_temp.valueChanged.connect(
            lambda v: self._lbl_temp_val.setText("%.1f" % (v / 10.0)))
        grid.addWidget(lab_temp, row, 0)
        th = QHBoxLayout()
        th.addWidget(self._sl_temp)
        th.addWidget(self._lbl_temp_val)
        grid.addLayout(th, row, 1)
        row += 1

        lab_temp_hint = QLabel("低 = 稳重准确，高 = 跳脱有创意（建议 0.5~0.9，最高 1.0）")
        lab_temp_hint.setProperty("role", "hint")
        grid.addWidget(lab_temp_hint, row, 1)
        row += 1

        # 回复长度/上下文预算/本地读超时不再暴露 UI（用户要求页面精简）：
        # 闲聊 max_tokens=1024、认真模式 serious_max_tokens=4096、
        # 上下文预算 8000、读超时 60 全部走配置默认值，代码内部生效。
        # 仍保留隐藏的 _sp_tokens 控件：认真模式锁定时显示实际生效值。
        self._sp_tokens = QSpinBox()
        self._sp_tokens.setRange(64, 8192)
        self._sp_tokens.setSingleStep(64)
        self._sp_tokens.hide()
        self._lbl_tokens_row = QLabel("单次回复上限 (tokens)")
        self._lbl_tokens_row.hide()

        # 记住聊天记录（全局策略；会话模式下隐藏）
        self._ck_remember = QCheckBox("重启后保留聊天记录")
        self._ck_remember.setToolTip("重启电脑后是否保留聊天记录")
        grid.addWidget(self._ck_remember, row, 1)
        row += 1

        grid.setColumnMinimumWidth(1, 280)
        lay.addLayout(grid)

        # 会话（奶龙）模式：搜索引擎行仍显示（全局账号所有奶龙共用，
        # 但在哪里都能配）；「记住聊天记录」为全局策略仍隐藏
        if self._session_brain is not None:
            self._ck_remember.hide()
            if self._persona_locked:
                # 人设创建后锁定：开关/预设/角色卡全部只读（配色由
                # _sync_persona_widgets 统一管理）
                self._ck_persona.setEnabled(False)
                self._cb_persona_preset.setEnabled(False)
                lab_prompt.setText("人设卡（已锁定，仅可查看）")
                self._ed_prompt.setReadOnly(True)
                lab_lock = QLabel(
                    "人设在对话创建时已锁定；想换人设请新建一个奶龙对话，"
                    "其余参数仍可随时调整。")
                lab_lock.setProperty("role", "hint")
                lab_lock.setWordWrap(True)
                grid.addWidget(lab_lock, row, 1)
                row += 1

        # 高级：换服务商 / 换 Key
        adv = QHBoxLayout()
        self._btn_edit_account = QPushButton("更换服务商 / Key")
        self._btn_edit_account.setProperty("role", "ghost")
        self._btn_edit_account.setToolTip("回到登录页修改 API 地址或 Key")
        self._btn_edit_account.clicked.connect(self._show_login_page)
        adv.addWidget(self._btn_edit_account)
        adv.addStretch(1)
        lay.addLayout(adv)

        lay.addStretch(1)

        btns = QHBoxLayout()
        self._btn_save = QPushButton("保存")
        self._btn_save.setDefault(True)
        self._btn_save.setToolTip("保存当前设置")
        self._btn_save.clicked.connect(self._save_settings)
        btns.addStretch(1)
        btns.addWidget(self._btn_save)
        lay.addLayout(btns)
        return page

    # ================= 状态切换 =================
    def _refresh_state(self):
        logged = ai_config.is_logged_in(self._cfg)
        self._stack.setCurrentWidget(
            self._page_settings if logged else self._page_login)

    def _load_values(self):
        cfg = self._cfg
        # 登录页
        base = cfg.get("api_base") or ""
        key = cfg.get("api_key") or ""
        model = cfg.get("model") or ""
        idx = len(PRESETS) - 1
        for i, (_name, p_base, p_model) in enumerate(PRESETS):
            if base.rstrip("/") == p_base.rstrip("/") and p_base:
                idx = i
                break
        self._cb_provider.setCurrentIndex(idx)
        self._ed_base.setText(base)
        self._ed_key.setText(key)
        self._cb_model.clear()
        self._cb_model.addItem(model or "deepseek-chat")

        # 设置页
        brain = self._session_brain
        if brain is None:
            persona_enabled = bool(cfg.get("persona_enabled", True))
            self._ed_prompt.setPlainText(cfg.get("persona_prompt") or "")
            self._ck_web.setChecked(bool(cfg.get("web_search", True)))
        else:
            # 会话大脑：人设等按会话读（缺省回落全局现值）
            persona_enabled = bool(brain.get(
                "persona_enabled", cfg.get("persona_enabled", True)))
            self._ed_prompt.setPlainText(
                str(brain.get("persona_prompt") or ""))
            self._ck_web.setChecked(bool(brain.get(
                "web_search", cfg.get("web_search", True))))
        self._ck_persona.setChecked(persona_enabled)
        self._sync_persona_widgets()
        # 搜索引擎后端
        sp = (cfg.get("search_provider") or "bing").strip().lower()
        idx_s = self._cb_search.findData(sp)
        self._cb_search.setCurrentIndex(idx_s if idx_s >= 0 else 0)
        self._ed_search_key.setText(cfg.get("search_api_key") or "")
        # 配置里可能残留 1.9/2.0（旧版上限），夹回滑条范围内
        try:
            temp = min(max(float(cfg.get("temperature", 0.8)), 0.1), 1.0)
        except (TypeError, ValueError):
            temp = 0.8
        self._sl_temp.setValue(int(round(temp * 10)))
        self._lbl_temp_val.setText("%.1f" % temp)
        self._sp_tokens.setValue(int(cfg.get("max_tokens", 1024)))
        self._ck_remember.setChecked(bool(cfg.get("remember", True)))
        if brain is not None:
            try:
                temp = min(max(float(brain.get(
                    "temperature", cfg.get("temperature", 0.8))), 0.1), 1.0)
            except (TypeError, ValueError):
                temp = 0.8
            self._sl_temp.setValue(int(round(temp * 10)))
            self._lbl_temp_val.setText("%.1f" % temp)
            self._sp_tokens.setValue(int(brain.get(
                "max_tokens", cfg.get("max_tokens", 1024))))
        self._lbl_account.setText(self._mask_key(key))
        # 认真模式实时状态：打开设置即反映最新配置（横幅 + 蓝色锁定）
        self._sync_serious_state()

    # ================= 回答模式（认真模式）状态 =================
    def _serious_on(self):
        """当前认真模式状态：会话模式读会话 brain，全局模式读全局配置。

        与聊天窗口 _effective_cfg 同一合并语义：旧会话（brain 无此键）
        回落全局，保证两处开关显示的永远是真实生效状态。
        """
        if self._session_brain is not None:
            v = self._session_brain.get("serious_mode")
            if v is not None:
                return bool(v)
        return bool(self._cfg.get("serious_mode"))

    def _sync_serious_state(self):
        """按当前配置同步认真模式状态：开启 → 顶部「正在认真中」横幅
        （附实际生效参数）+ 被接管参数蓝色锁定；关闭 → 横幅隐藏、
        样式全部还原。

        设置页无开关（开/关只在聊天窗口「🎯 认真模式」按钮），这里
        只如实反映当前生效状态；每次打开设置都会重新读取配置。
        """
        on = self._serious_on()
        self._banner_serious.setVisible(on)
        if on:
            try:
                smt = int(self._cfg.get("serious_max_tokens", 4096))
            except (TypeError, ValueError):
                smt = 4096
            try:
                st = float(self._cfg.get("serious_temperature", 0.3))
            except (TypeError, ValueError):
                st = 0.3
            self._banner_serious.setText(
                _SERIOUS_BANNER_TEXT
                + "（回复上限 %d · 随机度 %.1f · 联网查证已开启）"
                % (smt, st))
        self._apply_serious_locks(on)

    def _apply_serious_locks(self, on):
        """认真模式开启时锁定被接管的配置项（蓝色 + 说明悬停）。

        认真模式有自己固定的采样预设（serious_temperature=0.3、
        serious_max_tokens=4096）并强制先联网查证、不注入人设——被
        接管的控件显示为实际会发给模型的认真模式参数（用户闲聊参数
        原值在恢复时还原，保存时不被污染）；人设/联网勾选同步显示为
        生效状态：联网=开、人设=关（认真模式不扮演角色）。锁定的
        取值以 None 之外的哨兵记录，对话框存活期间可反复切换。
        """
        if on:
            # 只在第一次锁定时记录用户原值（之后开/关来回切换不覆盖）
            if getattr(self, "_chat_before_serious", None) is None:
                self._chat_before_serious = (
                    self._sl_temp.value(), self._sp_tokens.value())
            # 显示值切换为认真模式实际生效参数（夹回控件范围内）
            try:
                st = min(max(float(self._cfg.get(
                    "serious_temperature", 0.3)), 0.1), 1.0)
            except (TypeError, ValueError):
                st = 0.3
            self._sl_temp.setValue(int(round(st * 10)))
            self._lbl_temp_val.setText("%.1f" % st)
        else:
            prev = getattr(self, "_chat_before_serious", None)
            if prev is not None:
                self._sl_temp.setValue(int(prev[0]))
                self._sp_tokens.setValue(int(prev[1]))
            self._chat_before_serious = None

        serious_tip = "认真模式下由系统固定，关闭认真模式后可调整"
        # 蓝色锁定外观：被接管的参数以蓝色呈现（区别于普通灰置），
        # 关闭认真模式后全部还原
        self._sl_temp.setStyleSheet(_BLUE_SLIDER_SS if on else "")
        self._sp_tokens.setStyleSheet(_BLUE_SPIN_SS if on else "")
        self._lbl_temp_val.setStyleSheet(
            "color:#2b5bd7; font-weight:600;" if on else "")
        self._ck_web.setStyleSheet(_BLUE_CHECK_SS if on else "")
        self._ck_persona.setStyleSheet(_BLUE_CHECK_SS if on else "")
        self._sl_temp.setEnabled(not on)
        self._sl_temp.setToolTip(
            serious_tip + "（当前显示的 %.1f 就是实际生效的认真模式随机度，"
            "回答更稳重准确）" % (self._sl_temp.value() / 10.0)
            if on else "回复的活泼程度：低=稳重准确，高=跳脱有创意")
        # 联网搜索：认真模式强制先查证，勾选框锁成选中；
        # 人设：认真模式不扮演角色（奶龙停止角色扮演），勾选框锁成关闭
        if on:
            if getattr(self, "_web_before_serious", None) is None:
                self._web_before_serious = self._ck_web.isChecked()
            self._ck_web.setChecked(True)
            if getattr(self, "_persona_before_serious", None) is None:
                self._persona_before_serious = self._ck_persona.isChecked()
            self._ck_persona.setChecked(False)
        else:
            prev = getattr(self, "_web_before_serious", None)
            if prev is not None:
                self._ck_web.setChecked(bool(prev))
            self._web_before_serious = None
            prev = getattr(self, "_persona_before_serious", None)
            if prev is not None:
                self._ck_persona.setChecked(bool(prev))
            self._persona_before_serious = None
        self._ck_web.setEnabled(not on)
        self._ck_web.setToolTip(
            "认真模式固定先联网查证再回答；关闭认真模式后恢复你的偏好"
            if on else "允许 AI 自己决定要不要上网搜资料来回答")
        # 人设三件套交给 _sync_persona_widgets 统一裁决（叠加锁定）
        self._sync_persona_widgets()

    @staticmethod
    def _mask_key(key):
        # 方案九 9.3：统一走 ai_config.mask_secret（回显不出现完整 Key）
        return ai_config.mask_secret(key)

    # ================= 登录页行为 =================
    def _on_provider_changed(self, idx):
        _name, base, model = PRESETS[idx]
        if base:
            self._ed_base.setText(base)
        if model:
            self._cb_model.setCurrentText(model)

    def _on_base_edited(self):
        # 手动改地址 = 自定义
        text = self._ed_base.text().strip()
        for i, (_n, p_base, _m) in enumerate(PRESETS):
            if p_base and text.rstrip("/") == p_base.rstrip("/"):
                self._cb_provider.setCurrentIndex(i)
                return
        self._cb_provider.setCurrentIndex(len(PRESETS) - 1)

    def _toggle_key_visible(self):
        hidden = self._ed_key.echoMode() == QLineEdit.Password
        self._ed_key.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        # 图标随可见性切换：睁眼=明文，闭眼=密码
        self._eye_btn.setIcon(icons.icon(
            "eye_off" if hidden else "eye", "#2b5bd7", 14))

    def _collect_login(self):
        return {
            "api_base": self._ed_base.text().strip() or PRESETS[0][1],
            "api_key": self._ed_key.text().strip(),
            "model": self._cb_model.currentText().strip() or "deepseek-chat",
        }

    def _test_connection(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setText("⚠ 先填 API Key 再测试哦")
            self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
            return
        self._btn_test.setEnabled(False)
        self._btn_test.setText("测试中…")
        self._lbl_test.setStyleSheet("color:#8294b4; font-size:12px;")
        self._lbl_test.setText("正在敲奶龙的大脑门……")
        self._test_worker = _TestWorker({
            "api_key": data["api_key"],
            "api_base": data["api_base"],
            "model": data["model"],
            "temperature": 0.1,
            "max_tokens": 16,
        })
        self._test_worker.sig_ok.connect(self._on_test_ok)
        self._test_worker.sig_fail.connect(self._on_test_fail)
        self._test_worker.start()

    def _on_test_ok(self, reply):
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setStyleSheet("color:#2e7d32; font-size:12px;")
        self._lbl_test.setText("✓ 连接成功！奶龙说：%s" % (reply or "……"))

    def _on_test_fail(self, msg):
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
        self._lbl_test.setText("✕ %s" % msg)

    # ================= 模型列表 =================
    def _fetch_models(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
            self._lbl_test.setText("⚠ 先填 API Key 再获取模型列表哦")
            return
        self._btn_models.setEnabled(False)
        self._btn_models.setText("…")
        self._models_worker = _ModelListWorker(data)
        self._models_worker.sig_ok.connect(self._on_models_ok)
        self._models_worker.sig_fail.connect(self._on_models_fail)
        self._models_worker.start()

    def _on_models_ok(self, models):
        self._btn_models.setEnabled(True)
        self._btn_models.setText("⟳")
        current = self._cb_model.currentText().strip()
        self._cb_model.clear()
        self._cb_model.addItems(models)
        if current:
            idx = self._cb_model.findText(current)
            self._cb_model.setCurrentIndex(idx if idx >= 0 else 0)
            self._cb_model.setCurrentText(current)
        else:
            self._cb_model.setCurrentIndex(0)
        self._lbl_test.setStyleSheet("color:#2e7d32; font-size:12px;")
        self._lbl_test.setText(
            "✓ 已拉取 %d 个可用模型，点模型框选择（也可手动输入）"
            % len(models))

    def _on_models_fail(self, msg):
        self._btn_models.setEnabled(True)
        self._btn_models.setText("⟳")
        self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
        self._lbl_test.setText("✕ 获取模型失败：%s" % msg)

    def _save_login(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setText("⚠ API Key 不能为空")
            self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
            return
        self._cfg.update(data)
        backend = ai_config.save_config(self._cfg)
        self.config_changed = True
        self._refresh_state()
        self._load_values()
        where = "系统钥匙串" if backend == "keyring" else "本机配置文件"
        QMessageBox.information(
            self, "登录成功",
            "奶龙的大脑已经连上啦！\n（Key 保存在%s）" % where)

    # ================= 设置页行为 =================
    def _collect_settings(self):
        serious = self._serious_on()
        web = self._ck_web.isChecked()
        if serious and getattr(self, "_web_before_serious", None) is not None:
            # 认真模式把联网勾选框锁成选中只为示意；保存时保留用户
            # 原有的联网偏好，关闭认真模式后不被意外改掉
            web = bool(self._web_before_serious)
        temp = self._sl_temp.value() / 10.0
        max_tokens = self._sp_tokens.value()
        if serious and getattr(self, "_chat_before_serious", None) is not None:
            # 锁定期间滑条/数值框显示的是认真模式固定参数（0.3/4096）；
            # 保存时保留用户原有的闲聊参数，关闭认真模式后不被意外覆盖
            temp = self._chat_before_serious[0] / 10.0
            max_tokens = int(self._chat_before_serious[1])
        persona_enabled = self._ck_persona.isChecked()
        if serious and getattr(self, "_persona_before_serious",
                               None) is not None:
            # 认真模式下勾选框显示为关闭（实际不扮演角色）；保存时
            # 保留用户原值，关闭认真模式后恢复原人设开关
            persona_enabled = bool(self._persona_before_serious)
        return {
            "persona_enabled": persona_enabled,
            "persona_prompt": self._ed_prompt.toPlainText().strip(),
            "web_search": web,
            "search_provider": self._cb_search.currentData() or "bing",
            "search_api_key": self._ed_search_key.text().strip(),
            "temperature": temp,
            "max_tokens": max_tokens,
            "remember": self._ck_remember.isChecked(),
            "serious_mode": serious,
        }

    # ================= 人设开关 / 预设联动 =================
    def _on_persona_toggled(self, on):
        self._sync_persona_widgets()

    def _sync_persona_widgets(self):
        """按「开启人设」开关显隐预设下拉、启停角色卡编辑（锁定时全部只读）。

        认真模式开启时人设卡整体不参与回答（守则明确不注入人设），
        三件套一并灰置并说明原因。
        """
        serious = self._serious_on()
        on = (self._ck_persona.isChecked() and not self._persona_locked
              and not serious)
        self._lab_preset.setVisible(on)
        self._cb_persona_preset.setVisible(on)
        self._ed_prompt.setEnabled(on)
        self._lab_prompt.setEnabled(on)
        # 角色卡配色单一来源：会话锁定=浅蓝灰只读；认真模式接管=蓝色
        # 锁定；正常=默认外观
        if self._persona_locked:
            self._ed_prompt.setStyleSheet(
                "QPlainTextEdit { background-color:#eef3fa;"
                " color:#8294b4; }")
        elif serious:
            self._ed_prompt.setStyleSheet(_BLUE_PROMPT_SS)
        else:
            self._ed_prompt.setStyleSheet("")
        self._ck_persona.setEnabled(
            not self._persona_locked and not serious)
        if serious:
            if self._persona_locked:
                self._ck_persona.setToolTip(
                    "认真模式下人设卡不生效（回答转专业口吻）；"
                    "关闭认真模式后恢复")
            else:
                self._ck_persona.setToolTip(
                    "认真模式下人设卡不生效（奶龙停止角色扮演，"
                    "化身强力 AI 助手）；关闭认真模式后恢复")
        elif not self._persona_locked:
            self._ck_persona.setToolTip(
                "开启后奶龙会完全扮演下面的人设角色；不开启则没有性格设定，"
                "只以「奶龙」这个名字正常回答问题")

    def _on_preset_changed(self, idx):
        """选预设 → 自动填充角色卡；选「自定义」不动文本框。"""
        if not self._ck_persona.isChecked():
            return
        card = self._cb_persona_preset.itemData(idx)
        if card:
            self._ed_prompt.setPlainText(str(card))

    # 模型大概率会拒绝扮演的贬义/侮辱性词汇（保存时提醒，不强制阻止）
    _NEGATIVE_WORDS = ("傻子", "蠢", "白痴", "笨蛋", "废物", "垃圾", "低智")

    def _save_settings(self):
        data = self._collect_settings()
        if data.get("persona_enabled"):
            prompt = data.get("persona_prompt") or ""
            hit = next((w for w in self._NEGATIVE_WORDS if w in prompt), None)
            if hit:
                ret = QMessageBox.warning(
                    self, "人设可能无效",
                    "人设描述里包含贬义词汇「%s」，AI 大概率会拒绝配合，\n"
                    "扮演会退回默认奶龙。\n\n仍要保存吗？" % hit,
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if ret != QMessageBox.Yes:
                    return
        if self._session_brain is not None:
            # 会话（奶龙）模式：只写这个奶龙的独立大脑，不碰全局对话细节
            if self._persona_locked:
                # 人设已锁定：忽略编辑框内容，保留原人设
                data["persona_prompt"] = (
                    self._session_brain.get("persona_prompt") or "")
                data["persona_enabled"] = bool(
                    self._session_brain.get(
                        "persona_enabled",
                        self._cfg.get("persona_enabled", True)))
            for k in self._BRAIN_KEYS:
                self._session_brain[k] = data.get(k)
            # 搜索引擎是全局设置（所有奶龙共用），在这里改就写全局
            self._cfg["search_provider"] = data.get(
                "search_provider", "bing")
            self._cfg["search_api_key"] = data.get("search_api_key", "")
            ai_config.save_config(self._cfg)
            self.config_changed = True
            self.accept()          # 保存即关闭（新建对话流程据此创建会话）
            return
        self._cfg.update(data)
        ai_config.save_config(self._cfg)
        self.config_changed = True
        QMessageBox.information(self, "已保存", "新的对话细节已记住～")

    def _logout(self):
        ret = QMessageBox.question(
            self, "退出登录",
            "要忘掉这把 API Key 吗？\n（对话细节设置会保留）",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        ai_config.clear_credentials()
        self._cfg = ai_config.load_config()
        self.config_changed = True
        self._ed_key.clear()
        self._refresh_state()
        self._load_values()

    def _show_login_page(self):
        self._stack.setCurrentWidget(self._page_login)

    def closeEvent(self, e):
        if self._test_worker is not None and self._test_worker.isRunning():
            self._test_worker.wait(1500)
        if self._models_worker is not None and self._models_worker.isRunning():
            self._models_worker.wait(1500)
        super().closeEvent(e)
