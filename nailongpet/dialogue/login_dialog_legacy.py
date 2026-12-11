from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QComboBox, QSlider, QSpinBox, QPlainTextEdit, QFrame,
    QCheckBox, QScrollArea,
)

try:
    from . import ai_config
    from .ui_kit_legacy import apply_chat_style, TitleBar
except ImportError:
    import ai_config
    from ui_kit_legacy import apply_chat_style, TitleBar


PRESETS = [
    ("DeepSeek", "https://api.deepseek.com", "deepseek-chat"),
    ("OpenAI", "https://api.openai.com", "gpt-4o-mini"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas", "glm-4-flash"),
    ("月之暗面 Kimi", "https://api.moonshot.cn", "moonshot-v1-8k"),
    ("自定义 (OpenAI 兼容)", "", ""),
]


try:
    from .login_parts.settings_flow_mixin import SettingsFlowMixin
except ImportError:
    from login_parts.settings_flow_mixin import SettingsFlowMixin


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
    _BRAIN_KEYS = ("persona_enabled", "persona_id", "persona_prompt",
                   "reasoning_effort", "temperature", "max_tokens",
                   "web_search")

    def __init__(self, parent=None, session_brain=None, persona_locked=False):
        super().__init__(parent)
        apply_chat_style(self)
        self._session_brain = session_brain
        self._persona_locked = bool(persona_locked)
        self.setWindowTitle(
            "这个奶龙的大脑" if session_brain is not None else "奶龙的智能大脑")
        self.setModal(False)
        self.setMinimumWidth(520)
        self.config_changed = False

        self._cfg = ai_config.load_config()

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        bar = TitleBar(
            "这个奶龙的大脑" if session_brain is not None else "奶龙的智能大脑")
        root.addWidget(bar)

        body = QFrame()
        body.setObjectName("body")
        root.addWidget(body, 1)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(18, 6, 18, 4)
        body_lay.setSpacing(12)

        banner_text = ("这个奶龙的大脑·人设与参数（每个奶龙独立）"
                       if session_brain is not None
                       else "我的智能大脑·对话细节")
        banner = QLabel(banner_text)
        banner.setProperty("role", "title")
        body_lay.addWidget(banner)

        self._page_settings = self._build_settings_page()
        body_lay.addWidget(self._page_settings, 1)

        self._load_values()

    def _build_settings_page(self):
        page = QFrame()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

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

        sec = QLabel("对话细节")
        sec.setProperty("role", "title")
        lay.addWidget(sec)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        row = 0

        lab_persona = QLabel("奶龙人设")
        self._cb_persona_preset = QComboBox()
        self._cb_persona_preset.setToolTip(
            "人设固定为两套，不能自定义；选中谁，对话口吻和桌面形象一起切换")
        for pid, name, _card in ai_config.load_persona_presets():
            self._cb_persona_preset.addItem(name, pid)
        self._cb_persona_preset.currentIndexChanged.connect(
            self._on_preset_changed)
        grid.addWidget(lab_persona, row, 0)
        grid.addWidget(self._cb_persona_preset, row, 1)
        row += 1
        self._lab_preset = lab_persona

        lab_prompt = QLabel("人设卡（只读预览：身份·性格·口吻）")
        self._ed_prompt = QPlainTextEdit()
        self._ed_prompt.setFixedHeight(110)
        self._ed_prompt.setReadOnly(True)
        self._ed_prompt.setToolTip(
            "人设已固定，不能自定义；换人设请用上方下拉框")
        grid.addWidget(lab_prompt, row, 0, Qt.AlignTop)
        grid.addWidget(self._ed_prompt, row, 1)
        row += 1
        self._lab_prompt = lab_prompt

        self._ck_persona = QCheckBox("开启人设")
        self._ck_persona.setChecked(True)
        self._ck_persona.hide()

        hint_persona = QLabel(
            "选「傲娇小萝莉奶龙」后，桌面奶龙会自动换成红蝴蝶结形象。")
        hint_persona.setProperty("role", "hint")
        hint_persona.setWordWrap(True)
        grid.addWidget(hint_persona, row, 1)
        row += 1

        self._ck_web = QCheckBox("联网搜索（AI 自主决定是否搜索及搜什么关键词）")
        self._ck_web.setChecked(bool(self._cfg.get("web_search", True)))
        self._ck_web.setToolTip("允许 AI 自己决定要不要上网搜资料来回答")
        grid.addWidget(QLabel("联网"), row, 0)
        grid.addWidget(self._ck_web, row, 1)
        row += 1

        lab_temp = QLabel("随机度 temperature")
        self._sl_temp = QSlider(Qt.Horizontal)
        self._sl_temp.setRange(1, 10)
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
        lab_temp_hint.setWordWrap(True)
        lab_temp_hint.setMinimumWidth(0)
        grid.addWidget(lab_temp_hint, row, 1)
        row += 1

        lab_reason = QLabel("思考强度")
        self._sl_reason = QSlider(Qt.Horizontal)
        self._sl_reason.setRange(0, len(ai_config.REASONING_LEVELS) - 1)
        self._sl_reason.setTickPosition(QSlider.TicksBelow)
        self._sl_reason.setTickInterval(1)
        self._sl_reason.setToolTip(
            "这个对话独立生效：左=更快，右=更深。关闭最快；低/中/高逐步"
            "更深入，首字延迟也更长。")
        self._lbl_reason_val = QLabel()
        self._lbl_reason_val.setMinimumWidth(64)
        self._sl_reason.valueChanged.connect(
            lambda v: self._lbl_reason_val.setText(
                ai_config.reasoning_label(v)))
        grid.addWidget(lab_reason, row, 0)
        rh = QHBoxLayout()
        rh.addWidget(self._sl_reason)
        rh.addWidget(self._lbl_reason_val)
        grid.addLayout(rh, row, 1)
        row += 1
        hint_reason = QLabel(
            "只对当前这个对话生效；换对话会各自记住自己的强度。"
            "「跟随默认」= 不下发参数，用服务商默认值。")
        hint_reason.setProperty("role", "hint")
        hint_reason.setWordWrap(True)
        hint_reason.setMinimumWidth(0)
        grid.addWidget(hint_reason, row, 1)
        row += 1

        self._sp_tokens = QSpinBox()
        self._sp_tokens.setRange(64, 8192)
        self._sp_tokens.setSingleStep(64)
        self._sp_tokens.hide()
        self._lbl_tokens_row = QLabel("单次回复上限 (tokens)")
        self._lbl_tokens_row.hide()


        grid.setColumnMinimumWidth(1, 260)
        lay.addLayout(grid)

        if self._session_brain is not None and self._persona_locked:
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

    def _load_values(self):
        cfg = self._cfg
        brain = self._session_brain
        if brain is None:
            pid = ai_config.persona_id_for(
                cfg.get("persona_id"), cfg.get("persona_prompt"))
            self._ck_web.setChecked(bool(cfg.get("web_search", True)))
        else:
            pid = ai_config.persona_id_for(
                brain.get("persona_id") or cfg.get("persona_id"),
                brain.get("persona_prompt") or cfg.get("persona_prompt"))
            self._ck_web.setChecked(bool(brain.get(
                "web_search", cfg.get("web_search", True))))
        self._select_persona(pid)
        self._ck_persona.setChecked(True)
        self._sync_persona_widgets()
        try:
            temp = min(max(float(cfg.get("temperature", 0.8)), 0.1), 1.0)
        except (TypeError, ValueError):
            temp = 0.8
        self._sl_temp.setValue(int(round(temp * 10)))
        self._lbl_temp_val.setText("%.1f" % temp)
        if brain is None:
            reason = cfg.get("reasoning_effort", "none")
        else:
            reason = brain.get("reasoning_effort",
                               cfg.get("reasoning_effort", "none"))
        self._sl_reason.setValue(ai_config.reasoning_index(reason))
        self._lbl_reason_val.setText(ai_config.reasoning_label(
            self._sl_reason.value()))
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
