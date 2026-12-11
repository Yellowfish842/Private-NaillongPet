"""「奶龙的智能大脑」—— 当前对话的详细设置（人设 / 随机度 / 联网…）。

2026-12-09 拆分（用户要求）：API 接入（登录、接口账号库、搜索引擎、
思考模式、聊天记录保留）已从本窗口拆到独立的「设置」窗口
（settings_dialog.SettingsDialog）集中管理；智能大脑只负责
「这个奶龙怎么说话」——人设、随机度、联网开关等对话细节。
未登录时（全局模式）显示引导页，一键跳转「设置」完成接入。

本文件是经典奶龙黄皮肤版（无边框 + TitleBar）；最简版见 login_dialog.py。

对外：
    dlg = BrainDialog(parent)
    if dlg.exec_() and dlg.config_changed:   # 配置真的被改过
        ...
"""

# 拆分说明（2026-11-28）：本文件保留 BrainDialog 的装配、两个
# 页面构建与状态回填；设置流方法组拆到 login_parts/ 下，
# 对外名字与行为全部不变：
#
#     login_parts/settings_flow_mixin.py  人设联动/保存设置
#     login_parts/login_flow_mixin.py     登录流（现由 settings_dialog 消费）
#     login_parts/accounts_flow_mixin.py  账号库流（现由 settings_dialog 消费）
#
# 共享常量（PRESETS、锁定样式）仍在本模块，
# mixin 运行时经 _main() 延迟读取；方法经 MRO 查找，self 上
# 的控件与状态属性不区分归属。
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QComboBox, QSlider, QSpinBox, QPlainTextEdit, QFrame,
    QCheckBox, QScrollArea,
)

try:
    from . import ai_config
    from .ui_kit_legacy import apply_chat_style, TitleBar
except ImportError:  # 被当成普通脚本运行
    import ai_config
    from ui_kit_legacy import apply_chat_style, TitleBar


PRESETS = [
    # (显示名, API 地址, 默认模型)
    ("DeepSeek", "https://api.deepseek.com", "deepseek-chat"),
    ("OpenAI", "https://api.openai.com", "gpt-4o-mini"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas", "glm-4-flash"),
    ("月之暗面 Kimi", "https://api.moonshot.cn", "moonshot-v1-8k"),
    ("自定义 (OpenAI 兼容)", "", ""),
]



try:
    from .login_parts.settings_flow_mixin import SettingsFlowMixin
except ImportError:  # 被当成普通脚本运行
    from login_parts.settings_flow_mixin import SettingsFlowMixin



# 认真模式（v10 退役）遗留的锁定高亮样式常量：v10 前由
# settings_flow_mixin 的认真锁定逻辑引用，保留为空定义避免旧主题代码报错。
_LOCK_SLIDER_SS = (
    "QSlider::groove:horizontal:disabled{background:#f0e2b6;}"
    "QSlider::sub-page:horizontal:disabled{background:#ffd45e;}"
    "QSlider::handle:horizontal:disabled{background:#e0a92f;"
    " width:14px; margin:-4px 0; border-radius:7px;}")
_LOCK_SPIN_SS = ("QSpinBox:disabled{color:#a16207; background:#fff7e0;"
                 " border:1px solid #f0dca6;}")
_LOCK_CHECK_SS = "QCheckBox:disabled{color:#a16207; font-weight:600;}"
_LOCK_PROMPT_SS = ("QPlainTextEdit:disabled{color:#a16207;"
                   " background:#fff7e0; border:1px solid #f0dca6;}")



class BrainDialog(SettingsFlowMixin, QDialog):
    """奶龙的智能大脑（对话细节）。

    session_brain=None  → 全局模式：编辑全局对话细节。未登录时入口侧
        （聊天窗口 / 右键菜单）会直接转开统一「设置」窗口，本窗恒为
        对话细节单页。
    session_brain=dict  → 会话模式：编辑某个奶龙（会话）的独立大脑——
        人设/随机度/回复长度/联网开关写回传入的 dict
        （不写全局配置）。会话模式不挡登录（连接层与本页无关）。
    persona_locked=True → 会话模式下人设只读（创建后锁定，仅可查看；
        其余参数仍可调整）。新建对话时传 False 允许填写人设。
    """

    # 会话大脑拥有的键（其余设置仍为全局）
    _BRAIN_KEYS = ("persona_enabled", "persona_prompt", "temperature",
                   "max_tokens", "web_search")

    def __init__(self, parent=None, session_brain=None, persona_locked=False):
        super().__init__(parent)
        apply_chat_style(self)
        self._session_brain = session_brain          # None=全局模式
        self._persona_locked = bool(persona_locked)  # 会话模式：人设只读
        self.setWindowTitle(
            "这个奶龙的大脑" if session_brain is not None else "奶龙的智能大脑")
        self.setModal(False)
        self.setMinimumWidth(520)
        self.config_changed = False   # 对外：保存后是否真的改过配置

        self._cfg = ai_config.load_config()

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        # 自定义标题栏（无边框窗口可拖动）
        # Qt.Window 而非 Qt.Dialog：macOS 上 Qt.Dialog=QNSPanel，系统的
        # 「CapsLock 切换中/英」只认普通 NSWindow，否则按 CapsLock 直接
        # 大写锁定（同 chat_window 的修复，2026-11-28）。
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        bar = TitleBar(
            "这个奶龙的大脑" if session_brain is not None else "奶龙的智能大脑")
        # 自绘 ✕ 已删（2026-12-07 用户要求去重）：本窗保留 mac 原生
        # 红绿灯（ui_kit_legacy.apply_macos_native_titled），右上角不再
        # 放重复关闭钮。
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
                       else "我的智能大脑·对话细节")
        banner = QLabel(banner_text)
        banner.setProperty("role", "title")
        body_lay.addWidget(banner)

        # 单页：对话细节（2026-12-09 二次改版）。未登录时的「接入」已
        # 由入口侧直接转开统一「设置」窗口，本窗不再放引导页。
        self._page_settings = self._build_settings_page()
        body_lay.addWidget(self._page_settings, 1)

        self._load_values()

    # ================= 对话细节页 =================
    def _build_settings_page(self):
        page = QFrame()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # 内容放进滚动区：人设卡很长时页面照常可滚动查看。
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
        # max_tokens=8192、上下文预算 60000、读超时 180 全部走配置
        # 默认值，代码内部生效。仍保留隐藏的 _sp_tokens 控件供
        # _collect_settings 读取现值（保存时原样带回）。
        self._sp_tokens = QSpinBox()
        self._sp_tokens.setRange(64, 8192)
        self._sp_tokens.setSingleStep(64)
        self._sp_tokens.hide()
        self._lbl_tokens_row = QLabel("单次回复上限 (tokens)")
        self._lbl_tokens_row.hide()

        # 连接层参数（Key/账号库/搜索引擎/思考模式/记住记录）已拆到
        # 独立「设置」窗口（settings_dialog，2026-12-09 用户要求）。

        grid.setColumnMinimumWidth(1, 280)
        lay.addLayout(grid)

        # 会话（奶龙）模式：人设锁定
        if self._session_brain is not None and self._persona_locked:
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

    # ================= 状态回填 =================
    def _load_values(self):
        cfg = self._cfg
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
        # 配置里可能残留 1.9/2.0（旧版上限），夹回滑条范围内
        try:
            temp = min(max(float(cfg.get("temperature", 0.8)), 0.1), 1.0)
        except (TypeError, ValueError):
            temp = 0.8
        self._sl_temp.setValue(int(round(temp * 10)))
        self._lbl_temp_val.setText("%.1f" % temp)
        # max_tokens 与 temperature 同口径容错：坏值回退默认——这个函数
        # 在对话框构造里跑，坏值抛 ValueError 会让设置页打不开
        # （KNOWN_ISSUES #33，与 #28 同族）
        try:
            tokens = int(cfg.get("max_tokens", 8192))
        except (TypeError, ValueError):
            tokens = 8192
        self._sp_tokens.setValue(tokens)
        if brain is not None:
            try:
                temp = min(max(float(brain.get(
                    "temperature", cfg.get("temperature", 0.8))), 0.1), 1.0)
            except (TypeError, ValueError):
                temp = 0.8
            self._sl_temp.setValue(int(round(temp * 10)))
            self._lbl_temp_val.setText("%.1f" % temp)
            try:
                tokens = int(brain.get(
                    "max_tokens", cfg.get("max_tokens", 8192)))
            except (TypeError, ValueError):
                tokens = 8192
            self._sp_tokens.setValue(tokens)
