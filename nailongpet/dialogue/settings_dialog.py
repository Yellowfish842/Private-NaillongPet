"""独立「设置」窗口——统一管理 API 接入（连接层）。

2026-12-09 拆分（用户要求）：智能大脑（BrainDialog）只负责当前对话的
详细设置（人设/随机度…），「接入哪个 AI、用哪把 Key」这类连接层设置
全部搬到这里集中管理。

2026-12-09 二次改版（用户要求「都做成同一个页面形式」）：窗口恒为
**一页**——当前在用连接 + 接口账号库（多 Key 增删改/设为当前）
+ 搜索引擎 + 思考模式 + 重启后保留聊天记录。未接入时不再切到登录
表单页：账号库为空，点「添加」用账号编辑弹窗录入第一把 Key 即可
（与添加第二把账号完全同一路径，所见即所得）。

皮肤跟随 chat_theme：classic = 经典奶龙黄（无边框 + TitleBar，
与 login_dialog_legacy 同款构造）；其余 = 最简版（系统窗口）。

对外：
    from nailongpet.dialogue.settings_dialog import SettingsDialog
    dlg = SettingsDialog(parent)
    if dlg.exec_() and dlg.config_changed:
        ...   # 连接层配置真的被改过，聊天窗口需要 refresh_config
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QFrame, QMessageBox, QScrollArea,
)

from . import ai_config
from .login_parts.accounts_flow_mixin import AccountsFlowMixin


class SettingsDialog(AccountsFlowMixin, QDialog):
    """API 接入设置（单页）：账号库、当前连接、搜索引擎、思考模式、聊天保留。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._classic = (
            ai_config.load_config().get("chat_theme") == "classic")
        if self._classic:
            from .ui_kit_legacy import apply_chat_style
        else:
            from .ui_kit import apply_chat_style
        apply_chat_style(self)

        self.setWindowTitle("设置 · API 接入")
        self.setModal(False)
        self.setMinimumWidth(520)
        self.config_changed = False   # 对外：连接层配置真的被改过

        self._cfg = ai_config.load_config()

        root = QVBoxLayout(self)
        if self._classic:
            # 经典版：无边框 + 自绘标题栏（同 login_dialog_legacy）。
            # Qt.Window 而非 Qt.Dialog：macOS 上 Qt.Dialog=QNSPanel，
            # 系统的「CapsLock 切换中/英」只认普通 NSWindow。
            root.setContentsMargins(2, 2, 2, 10)
            root.setSpacing(0)
            self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
            from .ui_kit_legacy import TitleBar
            bar = TitleBar("设置 · API 接入")
            # 显式「✕ 关闭」（2026-12-09 用户反馈设置打开后关不掉）：
            # 无边框窗口不能只依赖 mac 红绿灯，给一个永远在的关闭钮。
            btn_close = QPushButton("✕")
            btn_close.setFixedSize(30, 30)
            btn_close.setCursor(Qt.PointingHandCursor)
            btn_close.setToolTip("关闭设置")
            btn_close.setStyleSheet(
                "QPushButton{background:transparent; border:none;"
                " color:#8a5a12; font-weight:700; font-size:14px;}"
                "QPushButton:hover{background:#f6e7bd; border-radius:8px;"
                " color:#7a4f0a;}")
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
        body_lay.setContentsMargins(18, 6, 18, 4 if self._classic else 8)
        body_lay.setSpacing(10)

        banner = QLabel("设置·API 接入（账号与连接，所有奶龙共用）")
        banner.setProperty("role", "title")
        body_lay.addWidget(banner)

        # 内容滚动区（小屏/账号多时页面照常可滚）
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

        # 当前在用连接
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

        # 接口账号库（多 Key）：聊天窗口工具行的模型菜单按账号分文件夹，
        # 这里负责账号的增删改与「设为当前」。未接入时就是空列表 +
        # 「添加」，与加第二把账号走同一条路径（单页形态）。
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

        # 联网与回答质量（连接层参数）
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

        self._lab_reasoning = QLabel("思考模式")
        self._cb_reasoning = QComboBox()
        self._cb_reasoning.setToolTip(
            "回答前让模型先「想一下」再作答：复杂推理/数学/多步问题更准，"
            "但首字延迟变长。默认关闭；开启后若思考占满输出额度，程序会"
            "自动加大额度重试，不会出现「只思考不回答」。")
        self._cb_reasoning.addItem("关闭（默认，响应最快）", "none")
        self._cb_reasoning.addItem("跟随服务商默认", "")
        self._cb_reasoning.addItem("低（简短思考）", "low")
        self._cb_reasoning.addItem("中（推荐）", "medium")
        self._cb_reasoning.addItem("高（最深入，最慢）", "high")
        grid.addWidget(self._lab_reasoning, row, 0)
        grid.addWidget(self._cb_reasoning, row, 1)
        row += 1

        self._ck_remember = QCheckBox("重启后保留聊天记录")
        self._ck_remember.setToolTip("重启电脑后是否保留聊天记录")
        grid.addWidget(self._ck_remember, row, 1)
        row += 1

        grid.setColumnMinimumWidth(1, 280)
        lay.addLayout(grid)
        lay.addStretch(1)

        btns = QHBoxLayout()
        self._btn_save = QPushButton("保存")
        self._btn_save.setDefault(True)
        self._btn_save.setToolTip("保存搜索引擎/浏览器读取/思考模式/聊天记录保留等设置")
        self._btn_save.clicked.connect(self._save_conn_settings)
        btns.addStretch(1)
        btns.addWidget(self._btn_save)
        lay.addLayout(btns)

        self._load_values()

    # ================= 回填与保存 =================
    def _load_values(self):
        cfg = ai_config.load_config()
        self._cfg = cfg
        # 当前连接卡：已接入显示掩码 Key，未接入提示走「添加」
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
        effort = str(cfg.get("reasoning_effort", "none") or "none")
        idx_r = self._cb_reasoning.findData(effort)
        self._cb_reasoning.setCurrentIndex(idx_r if idx_r >= 0 else 0)
        self._ck_remember.setChecked(bool(cfg.get("remember", True)))
        self._refresh_account_list()

    def _save_conn_settings(self):
        """保存连接层参数（搜索引擎/思考模式/聊天记录保留）。

        账号库与「当前在用连接」在每次增删改/设为当前时已即时落盘
        （AccountsFlowMixin），这里只兜底其余连接层开关。
        """
        cfg = ai_config.load_config()
        cfg["search_provider"] = self._cb_search.currentData() or "bing"
        cfg["search_api_key"] = self._ed_search_key.text().strip()
        cfg["browser_read_mode"] = self._cb_browser.currentData() or "off"
        cfg["reasoning_effort"] = self._cb_reasoning.currentData() or "none"
        cfg["remember"] = self._ck_remember.isChecked()
        ai_config.save_config(cfg)
        self._cfg = cfg
        self.config_changed = True
        QMessageBox.information(self, "已保存", "接入设置已记住～")
