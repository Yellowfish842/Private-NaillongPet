"""「奶龙的智能大脑」—— AI 登录 / 设置界面。

两种形态（同一个窗口，登录成功后无缝切换）：
  - 未登录：填 API Key + 服务商地址，可先「测试连接」
  - 已登录：显示当前账号信息，可改 Key、调对话细节、退出登录

对外：
    dlg = BrainDialog(parent)
    if dlg.exec_() and dlg.config_changed:   # 配置真的被改过
        ...
"""
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QSlider, QSpinBox, QPlainTextEdit, QFrame,
    QStackedWidget, QCheckBox, QMessageBox,
)

try:
    from . import ai_config
    from .ai_client import normalize_base
    from .ui_kit import apply_nailong_style, TitleBar
except ImportError:  # 被当成普通脚本运行
    import ai_config
    from ai_client import normalize_base
    from ui_kit import apply_nailong_style, TitleBar


PRESETS = [
    # (显示名, API 地址, 默认模型)
    ("DeepSeek", "https://api.deepseek.com", "deepseek-chat"),
    ("OpenAI", "https://api.openai.com", "gpt-4o-mini"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas", "glm-4-flash"),
    ("月之暗面 Kimi", "https://api.moonshot.cn", "moonshot-v1-8k"),
    ("自定义 (OpenAI 兼容)", "", ""),
]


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


class BrainDialog(QDialog):
    """奶龙的智能大脑。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        apply_nailong_style(self)
        self.setWindowTitle("奶龙的智能大脑")
        self.setModal(False)
        self.setMinimumWidth(520)
        self._test_worker = None
        self.config_changed = False   # 对外：保存后是否真的改过配置

        self._cfg = ai_config.load_config()

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        # 自定义标题栏（无边框窗口可拖动）
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        bar = TitleBar("奶龙的智能大脑")
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        bar.add_button(btn_close)
        root.addWidget(bar)

        body = QFrame()
        body.setObjectName("body")
        root.addWidget(body, 1)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(18, 6, 18, 4)
        body_lay.setSpacing(12)

        # 顶部龙龙标语
        banner = QLabel("🐲 我的智能大脑·连接设置")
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
        for name, _, _ in PRESETS:
            self._cb_provider.addItem(name)
        self._cb_provider.currentIndexChanged.connect(self._on_provider_changed)
        grid.addWidget(lab_provider, row, 0)
        grid.addWidget(self._cb_provider, row, 1, 1, 2)
        row += 1

        lab_base = QLabel("API 地址")
        self._ed_base = QLineEdit()
        self._ed_base.setPlaceholderText("https://api.deepseek.com")
        self._ed_base.textEdited.connect(self._on_base_edited)
        grid.addWidget(lab_base, row, 0)
        grid.addWidget(self._ed_base, row, 1, 1, 2)
        row += 1

        lab_key = QLabel("API Key")
        self._ed_key = QLineEdit()
        self._ed_key.setEchoMode(QLineEdit.Password)
        self._ed_key.setPlaceholderText("sk-...（保存后存在本机，不上传）")
        btn_eye = QPushButton("👁")
        btn_eye.setFixedSize(34, 28)
        btn_eye.setCursor(Qt.PointingHandCursor)
        btn_eye.clicked.connect(self._toggle_key_visible)
        grid.addWidget(lab_key, row, 0)
        grid.addWidget(self._ed_key, row, 1)
        grid.addWidget(btn_eye, row, 2)
        row += 1

        lab_model = QLabel("模型")
        self._cb_model = QComboBox()
        self._cb_model.setEditable(True)
        grid.addWidget(lab_model, row, 0)
        grid.addWidget(self._cb_model, row, 1, 1, 2)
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
        self._btn_test.clicked.connect(self._test_connection)
        btns.addWidget(self._btn_test)
        self._btn_login = QPushButton("登录")
        self._btn_login.setDefault(True)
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
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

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

        # 人设（奶龙将完全扮演的角色卡）
        lab_prompt = QLabel("人设（奶龙将扮演的角色：身份·性格·口吻）")
        self._ed_prompt = QPlainTextEdit(self._cfg.get("persona_prompt", ""))
        self._ed_prompt.setFixedHeight(110)
        self._ed_prompt.setPlaceholderText(
            "写一张角色卡，奶龙会完全扮演它。写得越具体越像，例：\n"
            "你是「星尘」，一只来自喵星的小猫侦探，说话神秘兮兮，"
            "爱用「本侦探」自称，句尾偶尔加「喵」，聪明但爱卖关子……\n"
            "（建议写：身份、性格、口癖、示例台词）\n"
            "⚠️ 请勿包含贬义词汇（如“傻子”），模型会拒绝配合。")
        grid.addWidget(lab_prompt, row, 0, Qt.AlignTop)
        grid.addWidget(self._ed_prompt, row, 1)
        row += 1

        # 联网搜索
        self._ck_web = QCheckBox("联网搜索（AI 自主决定是否搜索及搜什么关键词）")
        self._ck_web.setChecked(bool(self._cfg.get("web_search", True)))
        grid.addWidget(QLabel("联网"), row, 0)
        grid.addWidget(self._ck_web, row, 1)
        row += 1

        # 搜索引擎后端（专业搜索质量远好于免费 Bing）
        self._cb_search = QComboBox()
        self._cb_search.addItem("免费 Bing（无需 Key，质量一般）", "bing")
        self._cb_search.addItem("博查 Bocha（国内直连，带 AI 摘要）", "bocha")
        self._cb_search.addItem("智谱 web-search-pro（国内直连）", "zhipu")
        self._cb_search.addItem("Tavily（海外服务）", "tavily")
        self._ed_search_key = QLineEdit()
        self._ed_search_key.setPlaceholderText(
            "搜索服务 API Key（选免费 Bing 可不填）")
        se = QHBoxLayout()
        se.addWidget(self._cb_search, 1)
        se.addWidget(self._ed_search_key, 2)
        grid.addWidget(QLabel("搜索引擎"), row, 0)
        grid.addLayout(se, row, 1)
        row += 1

        # 随机度
        lab_temp = QLabel("随机度 temperature")
        self._sl_temp = QSlider(Qt.Horizontal)
        self._sl_temp.setRange(1, 10)          # 0.1 ~ 1.0（实测更高会长回复漂移出乱码）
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

        # 回复长度
        lab_tokens = QLabel("单次回复上限 (tokens)")
        self._sp_tokens = QSpinBox()
        self._sp_tokens.setRange(64, 8192)
        self._sp_tokens.setSingleStep(64)
        grid.addWidget(lab_tokens, row, 0)
        grid.addWidget(self._sp_tokens, row, 1)
        row += 1

        # 记忆长度
        lab_hist = QLabel("记忆条数（带上多少条历史）")
        self._sp_hist = QSpinBox()
        self._sp_hist.setRange(2, 100)
        grid.addWidget(lab_hist, row, 0)
        grid.addWidget(self._sp_hist, row, 1)
        row += 1

        # 记住聊天记录
        self._ck_remember = QCheckBox("重启后保留聊天记录")
        grid.addWidget(self._ck_remember, row, 1)
        row += 1

        grid.setColumnMinimumWidth(1, 280)
        lay.addLayout(grid)

        # 高级：换服务商 / 换 Key
        adv = QHBoxLayout()
        self._btn_edit_account = QPushButton("更换服务商 / Key")
        self._btn_edit_account.setProperty("role", "ghost")
        self._btn_edit_account.clicked.connect(self._show_login_page)
        adv.addWidget(self._btn_edit_account)
        adv.addStretch(1)
        lay.addLayout(adv)

        lay.addStretch(1)

        btns = QHBoxLayout()
        self._btn_save = QPushButton("保存")
        self._btn_save.setDefault(True)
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
        self._ed_prompt.setPlainText(cfg.get("persona_prompt") or "")
        self._ck_web.setChecked(bool(cfg.get("web_search", True)))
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
        self._sp_hist.setValue(int(cfg.get("history_limit", 20)))
        self._ck_remember.setChecked(bool(cfg.get("remember", False)))
        self._lbl_account.setText(self._mask_key(key))

    @staticmethod
    def _mask_key(key):
        key = (key or "").strip()
        if not key:
            return ""
        if len(key) <= 8:
            return key[0] + "****"
        return "%s****%s" % (key[:5], key[-4:])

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

    def _collect_login(self):
        return {
            "api_base": self._ed_base.text().strip() or PRESETS[0][1],
            "api_key": self._ed_key.text().strip(),
            "model": self._cb_model.currentText().strip() or "deepseek-chat",
        }

    def _test_connection(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setText("⚠️ 先填 API Key 再测试哦")
            self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
            return
        self._btn_test.setEnabled(False)
        self._btn_test.setText("测试中…")
        self._lbl_test.setStyleSheet("color:#b08d4f; font-size:12px;")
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
        self._lbl_test.setText("✅ 连接成功！奶龙说：%s" % (reply or "……"))

    def _on_test_fail(self, msg):
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setStyleSheet("color:#c0392b; font-size:12px;")
        self._lbl_test.setText("❌ %s" % msg)

    def _save_login(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setText("⚠️ API Key 不能为空")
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
        return {
            "persona_prompt": self._ed_prompt.toPlainText().strip(),
            "web_search": self._ck_web.isChecked(),
            "search_provider": self._cb_search.currentData() or "bing",
            "search_api_key": self._ed_search_key.text().strip(),
            "temperature": self._sl_temp.value() / 10.0,
            "max_tokens": self._sp_tokens.value(),
            "history_limit": self._sp_hist.value(),
            "remember": self._ck_remember.isChecked(),
        }

    # 模型大概率会拒绝扮演的贬义/侮辱性词汇（保存时提醒，不强制阻止）
    _NEGATIVE_WORDS = ("傻子", "蠢", "白痴", "笨蛋", "废物", "垃圾", "低智")

    def _save_settings(self):
        self._cfg.update(self._collect_settings())
        prompt = self._cfg.get("persona_prompt") or ""
        hit = next((w for w in self._NEGATIVE_WORDS if w in prompt), None)
        if hit:
            ret = QMessageBox.warning(
                self, "人设可能无效",
                "人设描述里包含贬义词汇「%s」，AI 大概率会拒绝配合，\n"
                "扮演会退回默认奶龙。\n\n仍要保存吗？" % hit,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ret != QMessageBox.Yes:
                return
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
        super().closeEvent(e)
