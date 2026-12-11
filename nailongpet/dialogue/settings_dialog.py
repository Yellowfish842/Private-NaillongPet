from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QFrame, QMessageBox, QScrollArea,
    QSlider,
)

from ..colors import PALETTE
from . import ai_config
from .login_parts.accounts_flow_mixin import AccountsFlowMixin
from .ui_kit import TitleBar, apply_chat_style


class SettingsDialog(AccountsFlowMixin, QDialog):

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self._theme = theme or ai_config.chat_theme()
        self._classic = self._theme == "classic"
        apply_chat_style(self, self._theme)

        self.setWindowTitle("设置 · API 接入")
        self.setModal(False)
        self.setMinimumWidth(520)
        self.config_changed = False

        self._cfg = ai_config.load_config()

        root = QVBoxLayout(self)
        if self._classic:
            root.setContentsMargins(2, 2, 2, 10)
            root.setSpacing(0)
            self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
            bar = TitleBar("设置 · API 接入")
            btn_close = QPushButton("✕")
            btn_close.setFixedSize(30, 30)
            btn_close.setCursor(Qt.PointingHandCursor)
            btn_close.setToolTip("关闭设置")
            btn_close.setStyleSheet(
                ("QPushButton{background:transparent; border:none;"
                 " color:%s; font-weight:700; font-size:14px;}"
                 "QPushButton:hover{background:#f6e7bd; border-radius:8px;"
                 " color:#7a4f0a;}") % PALETTE["title"])
            btn_close.clicked.connect(self.close)
            bar.add_button(btn_close)
            root.addWidget(bar)
        else:
            root.setContentsMargins(8, 8, 8, 8)
            root.setSpacing(6)
            self.setWindowFlags(Qt.Window)

        body = QFrame()
        body.setObjectName("body")
        root.addWidget(body, 1)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 8, 14, 8)
        body_lay.setSpacing(10)

        banner = QLabel("设置·API 接入（账号与连接，所有奶龙共用）")
        banner.setProperty("role", "title")
        body_lay.addWidget(banner)

        page = QFrame()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        if self._classic:
            scroll.setStyleSheet("QScrollArea{background:transparent; border:none;}")
        scroll.setWidget(page)
        scroll.setMinimumHeight(380)
        body_lay.addWidget(scroll, 1)

        acc = QFrame()
        acc_lay = QHBoxLayout(acc)
        acc_lay.setContentsMargins(10, 6, 10, 6)
        lab = QLabel("当前连接")
        lab.setProperty("role", "title")
        acc_lay.addWidget(lab)
        self._lbl_account = QLabel("")
        self._lbl_account.setProperty("hint", "role")
        self._lbl_account.setWordWrap(True)
        acc_lay.addWidget(self._lbl_account, 1)
        lay.addWidget(acc)

        ui_row = QHBoxLayout()
        ui_row.setSpacing(10)
        ui_row.addWidget(QLabel("聊天窗口主题"))
        self._cb_theme = QComboBox()
        self._cb_theme.addItem("经典（奶黄卡片）", "classic")
        self._cb_theme.addItem("简洁（系统原生）", "minimal")
        self._cb_theme.setToolTip(
            "对话/设置/大脑窗口的配色；改完重新打开对话窗口生效")
        ui_row.addWidget(self._cb_theme, 1)
        hint_theme = QLabel("改完重新打开对话窗口生效，已有对话和记录不受影响。")
        hint_theme.setProperty("role", "hint")
        hint_theme.setWordWrap(True)
        lay.addLayout(ui_row)
        lay.addWidget(hint_theme)

        sec_acc = QLabel("接口账号库")
        sec_acc.setProperty("role", "title")
        lay.addWidget(sec_acc)
        self._hint_acc = QLabel(
            "保存多把接口密钥；聊天窗口的模型菜单会按账号分文件夹，"
            "选哪个就用哪把 Key。")
        self._hint_acc.setProperty("role", "hint")
        self._hint_acc.setWordWrap(True)
        lay.addWidget(self._hint_acc)
        lay.addLayout(self._build_account_area())

        sec = QLabel("联网与回答质量")
        sec.setProperty("role", "title")
        lay.addWidget(sec)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        row = 0

        self._lab_search = QLabel("搜索引擎")
        self._cb_search = QComboBox()
        self._cb_search.setToolTip("联网搜索用的后端；免费必应不需要密钥")
        self._cb_search.addItem("免费必应（无需密钥，质量一般）", "bing")
        self._cb_search.addItem("博查（国内直连，带智能摘要）", "bocha")
        self._cb_search.addItem("智谱专业搜索（国内直连）", "zhipu")
        self._cb_search.addItem("Tavily（海外服务）", "tavily")
        self._ed_search_key = QLineEdit()
        self._ed_search_key.setPlaceholderText(
            "搜索服务接口密钥（选免费必应可不填）")
        self._ed_search_key.setToolTip("搜索服务的接口密钥；选免费必应时可不填")
        se = QHBoxLayout()
        se.addWidget(self._cb_search, 1)
        se.addWidget(self._ed_search_key, 2)
        grid.addWidget(self._lab_search, row, 0)
        grid.addLayout(se, row, 1)
        row += 1

        self._lab_browser = QLabel("浏览器读取")
        self._cb_browser = QComboBox()
        self._cb_browser.addItem("关闭（默认）", "off")
        self._cb_browser.addItem("Edge 后台静默（推荐，不弹窗）", "edge-bg")
        self._cb_browser.addItem("Chrome 后台静默（推荐，不弹窗）", "chrome-bg")
        self._cb_browser.addItem("Quark 后台静默（推荐，不弹窗）", "quark-bg")
        self._cb_browser.addItem("Edge 无痕窗口（会弹窗）", "edge")
        self._cb_browser.addItem("Chrome 无痕窗口（会弹窗）", "chrome")
        self._cb_browser.addItem("Quark 无痕窗口（会弹窗）", "quark")
        grid.addWidget(self._lab_browser, row, 0)
        grid.addWidget(self._cb_browser, row, 1)
        row += 1
        browser_warning = QLabel(
            "隐私提示：默认关闭，需您主动启用。「后台静默」在后台无头进程里读取网页，"
            "不弹任何窗口、不抢焦点，每次使用一次性临时用户目录（无登录态、不留缓存），"
            "也不需要额外授权，推荐使用。「无痕窗口」会真的弹出一个无痕窗口，"
            "能看见抓取过程；无痕不等于匿名，已有无痕窗口可能共享无痕会话。"
            "两种方式都不使用普通窗口的登录态；网页内容可能发送给模型。Safari 暂不支持。")
        browser_warning.setWordWrap(True)
        browser_warning.setStyleSheet(
            "QLabel { color: #8a3d00; background: #fff0cf; "
            "border: 1px solid #d99a39; border-radius: 5px; padding: 8px; }")
        grid.addWidget(browser_warning, row, 0, 1, 2)
        row += 1

        self._lab_reasoning = QLabel("新对话默认思考强度")
        self._sl_reasoning = QSlider(Qt.Horizontal)
        self._sl_reasoning.setRange(0, len(ai_config.REASONING_LEVELS) - 1)
        self._sl_reasoning.setTickPosition(QSlider.TicksBelow)
        self._sl_reasoning.setTickInterval(1)
        self._sl_reasoning.setToolTip(
            "新建对话的默认值；已有对话可在右键奶龙 →「对话」→"
            "「大脑设置」里用同一个滑块单独调节，互不影响。")
        self._lbl_reasoning_val = QLabel()
        self._lbl_reasoning_val.setMinimumWidth(64)
        self._sl_reasoning.valueChanged.connect(
            lambda v: self._lbl_reasoning_val.setText(
                ai_config.reasoning_label(v)))
        rh = QHBoxLayout()
        rh.addWidget(self._sl_reasoning)
        rh.addWidget(self._lbl_reasoning_val)
        grid.addWidget(self._lab_reasoning, row, 0)
        grid.addLayout(rh, row, 1)
        row += 1
        reason_hint = QLabel(
            "这里只是新对话的默认值；每个历史对话在自己的「大脑设置」"
            "里有独立滑块，改了只影响那一段对话。")
        reason_hint.setProperty("role", "hint")
        reason_hint.setWordWrap(True)
        reason_hint.setMinimumWidth(0)
        grid.addWidget(reason_hint, row, 1)
        row += 1

        self._ck_remember = QCheckBox("重启后保留聊天记录")
        self._ck_remember.setToolTip("重启电脑后是否保留聊天记录")
        grid.addWidget(self._ck_remember, row, 1)
        row += 1

        grid.setColumnMinimumWidth(1, 200)
        lay.addLayout(grid)

        lay.addStretch(1)

        btns = QHBoxLayout()
        self._btn_save = QPushButton("保存")
        self._btn_save.setDefault(True)
        self._btn_save.setToolTip("保存搜索引擎/浏览器读取/新对话默认思考强度/聊天记录保留等设置")
        self._btn_save.clicked.connect(self._save_conn_settings)
        btns.addStretch(1)
        btns.addWidget(self._btn_save)
        body_lay.addLayout(btns)

        self._load_values()

    def _load_values(self):
        cfg = ai_config.load_config()
        self._cfg = cfg
        if ai_config.is_logged_in(cfg):
            acct = ai_config.active_account(cfg)
            who = ("%s · " % acct["name"]) if acct else ""
            self._lbl_account.setText(
                "已接入 %s%s" % (who, ai_config.mask_secret(
                    cfg.get("api_key") or "")))
            self._hint_acc.setText(
                "保存多把接口密钥；聊天窗口的模型菜单会按账号分文件夹，"
                "选哪个就用哪把 Key。")
        else:
            self._lbl_account.setText("还没接入——在下方账号库里点「添加」，"
                                      "录入一把接口密钥就能聊啦～")
            self._hint_acc.setText(
                "接口账号 = 一把密钥（服务商地址 + Key + 可用模型）。"
                "添加后可在聊天窗口的模型菜单里按账号切模型。")
        sp = (cfg.get("search_provider") or "bing").strip().lower()
        idx_s = self._cb_search.findData(sp)
        self._cb_search.setCurrentIndex(idx_s if idx_s >= 0 else 0)
        self._ed_search_key.setText(cfg.get("search_api_key") or "")
        browser = str(cfg.get("browser_read_mode") or "off").strip().lower()
        idx_b = self._cb_browser.findData(browser)
        self._cb_browser.setCurrentIndex(idx_b if idx_b >= 0 else 0)
        effort = cfg.get("reasoning_effort", "none")
        if effort is None:
            effort = "none"
        effort = str(effort)
        self._sl_reasoning.setValue(ai_config.reasoning_index(effort))
        self._lbl_reasoning_val.setText(ai_config.reasoning_label(
            self._sl_reasoning.value()))
        self._ck_remember.setChecked(bool(cfg.get("remember", True)))
        theme = str(cfg.get("chat_theme") or "classic")
        idx_t = self._cb_theme.findData(theme)
        self._cb_theme.setCurrentIndex(idx_t if idx_t >= 0 else 0)
        self._refresh_account_list()

    def _save_conn_settings(self):
        cfg = ai_config.load_config()
        cfg["search_provider"] = self._cb_search.currentData() or "bing"
        cfg["search_api_key"] = self._ed_search_key.text().strip()
        cfg["browser_read_mode"] = self._cb_browser.currentData() or "off"
        cfg["reasoning_effort"] = ai_config.reasoning_value(
            self._sl_reasoning.value())
        cfg["remember"] = self._ck_remember.isChecked()
        cfg["chat_theme"] = self._cb_theme.currentData() or "classic"
        ai_config.save_config(cfg)
        self._cfg = cfg
        self.config_changed = True
        QMessageBox.information(self, "已保存", "接入设置已记住～")
