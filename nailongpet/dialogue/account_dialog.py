"""「账号」编辑弹窗：新增 / 修改一个接口账号（多账号库的编辑单元）。

一个账号 = 一套「服务商 + 接口地址 + 密钥 + 默认模型 + 可选模型清单」。
在「奶龙的智能大脑」设置页的「账号库」里点「添加/编辑」弹出本窗；
保存后由调用方写回 ai_config 的 accounts 列表（本窗只负责编辑并回填
一个账号 dict，不直接落盘）。

对外：
    dlg = AccountDialog(parent, account=None)     # None=新增，dict=编辑
    if dlg.exec_() == QDialog.Accepted:
        account = dlg.result_account              # 规范化后的账号 dict

复用登录流的后台 worker（测试连接 / 拉模型列表）与服务商预设。
"""
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QComboBox, QPushButton, QPlainTextEdit, QCheckBox, QMessageBox,
)

from . import ai_config, icons
from .login_parts.login_flow_mixin import _ModelListWorker, _TestWorker
from .ui_kit import apply_chat_style


def _presets():
    from .login_dialog import PRESETS
    return PRESETS


class AccountDialog(QDialog):
    """单账号编辑窗。account=None 新增；传入 dict 编辑（按 id 匹配）。"""

    def __init__(self, parent=None, account=None):
        super().__init__(parent)
        apply_chat_style(self)
        self._account = dict(account) if isinstance(account, dict) else {}
        self.result_account = None
        self._models_worker = None
        self._test_worker = None
        self.setWindowTitle("编辑账号" if self._account else "添加账号")
        self.setModal(True)
        self.setMinimumWidth(460)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        hint = QLabel("保存一份接口账号，之后聊天时可在工具行随时切换模型"
                      "（按账号分组）。")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)

        self._ed_name = QLineEdit((self._account.get("name") or "").strip())
        self._ed_name.setPlaceholderText("给这个账号起个名（如「我的 DeepSeek」）")
        form.addRow("账号名称", self._ed_name)

        self._cb_provider = QComboBox()
        for name, _b, _m in _presets():
            self._cb_provider.addItem(name)
        self._cb_provider.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("服务商", self._cb_provider)

        self._ed_base = QLineEdit((self._account.get("api_base") or "").strip())
        self._ed_base.setPlaceholderText("https://api.deepseek.com")
        self._ed_base.textEdited.connect(self._on_base_edited)
        form.addRow("接口地址", self._ed_base)

        # 密钥 + 显隐小眼睛
        self._ed_key = QLineEdit((self._account.get("api_key") or "").strip())
        self._ed_key.setEchoMode(QLineEdit.Password)
        self._ed_key.setPlaceholderText("sk-...（只存本机，不上传）")
        eye = QPushButton()
        eye.setIcon(icons.icon("eye", "#c8860d", 14))
        eye.setIconSize(QSize(14, 14))
        eye.setFixedSize(34, 28)
        eye.setToolTip("显示 / 隐藏接口密钥")
        eye.clicked.connect(self._toggle_key_visible)
        self._eye_btn = eye
        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.addWidget(self._ed_key, 1)
        key_row.addWidget(eye)
        form.addRow("接口密钥", key_row)

        lay.addLayout(form)

        # 可选模型清单（聊天窗模型下拉据此列出，一行一个）
        lab_models = QLabel("可用模型（一行一个，聊天时在这里挑的就能切）")
        lab_models.setProperty("role", "hint")
        lay.addWidget(lab_models)
        existing_models = self._account.get("models") or []
        if not existing_models and self._account.get("model"):
            existing_models = [self._account["model"]]
        self._ed_models = QPlainTextEdit("\n".join(
            str(m).strip() for m in existing_models if str(m).strip()))
        self._ed_models.setPlaceholderText("deepseek-chat\ndeepseek-reasoner")
        self._ed_models.setFixedHeight(96)
        lay.addWidget(self._ed_models)

        model_btns = QHBoxLayout()
        self._btn_fetch = QPushButton("拉取模型列表")
        self._btn_fetch.setToolTip("用上面的地址和密钥向服务商查询可用模型，"
                                   "自动填进上方清单")
        self._btn_fetch.clicked.connect(self._fetch_models)
        self._btn_test = QPushButton("测试连接")
        self._btn_test.clicked.connect(self._test_connection)
        model_btns.addWidget(self._btn_fetch)
        model_btns.addWidget(self._btn_test)
        model_btns.addStretch(1)
        lay.addLayout(model_btns)

        # 默认模型：从清单第一项取（清单为准，避免两处打架）
        self._lbl_test = QLabel("")
        self._lbl_test.setProperty("role", "hint")
        self._lbl_test.setWordWrap(True)
        lay.addWidget(self._lbl_test)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存账号")
        save.setDefault(True)
        save.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        lay.addLayout(btns)

        # 服务商下拉回填 + 默认勾「拉取后自动去重」
        self._prefill_provider()

    # ================= 回填 / 联动 =================
    def _prefill_provider(self):
        base = (self._account.get("api_base") or "").strip().rstrip("/")
        idx = len(_presets()) - 1
        for i, (_n, p_base, _m) in enumerate(_presets()):
            if p_base and base == p_base.rstrip("/"):
                idx = i
                break
        self._cb_provider.setCurrentIndex(idx)

    def _on_provider_changed(self, idx):
        _name, base, model = _presets()[idx]
        if base:
            self._ed_base.setText(base)
        if model and model not in self._model_lines():
            self._set_model_lines([model] + self._model_lines())

    def _on_base_edited(self):
        text = self._ed_base.text().strip()
        for i, (_n, p_base, _m) in enumerate(_presets()):
            if p_base and text.rstrip("/") == p_base.rstrip("/"):
                self._cb_provider.setCurrentIndex(i)
                return
        self._cb_provider.setCurrentIndex(len(_presets()) - 1)

    def _toggle_key_visible(self):
        hidden = self._ed_key.echoMode() == QLineEdit.Password
        self._ed_key.setEchoMode(QLineEdit.Normal if hidden
                                 else QLineEdit.Password)
        self._eye_btn.setIcon(icons.icon(
            "eye_off" if hidden else "eye", "#c8860d", 14))

    # ================= 模型清单 =================
    def _model_lines(self):
        return [ln.strip() for ln in
                self._ed_models.toPlainText().splitlines() if ln.strip()]

    def _set_model_lines(self, lines):
        seen, out = set(), []
        for m in lines:
            m = str(m).strip()
            if m and m not in seen:
                seen.add(m)
                out.append(m)
        self._ed_models.setPlainText("\n".join(out))

    def _fetch_models(self):
        base = self._ed_base.text().strip()
        key = self._ed_key.text().strip()
        if not key or not base:
            self._lbl_test.setText("先填接口地址和密钥再拉取哦")
            return
        self._btn_fetch.setEnabled(False)
        self._btn_fetch.setText("拉取中…")
        self._models_worker = _ModelListWorker({"api_base": base,
                                                "api_key": key})
        self._models_worker.sig_ok.connect(self._on_models_ok)
        self._models_worker.sig_fail.connect(self._on_models_fail)
        self._models_worker.start()

    def _on_models_ok(self, models):
        self._btn_fetch.setEnabled(True)
        self._btn_fetch.setText("拉取模型列表")
        merged = self._model_lines() + list(models)
        self._set_model_lines(merged)
        self._lbl_test.setText("✓ 已拉取 %d 个模型（已合并去重）" % len(models))

    def _on_models_fail(self, msg):
        self._btn_fetch.setEnabled(True)
        self._btn_fetch.setText("拉取模型列表")
        self._lbl_test.setText("✕ 获取模型失败：%s" % msg)

    # ================= 测试连接 =================
    def _test_connection(self):
        base = self._ed_base.text().strip()
        key = self._ed_key.text().strip()
        lines = self._model_lines()
        model = lines[0] if lines else "deepseek-chat"
        if not key:
            self._lbl_test.setText("先填接口密钥再测试哦")
            return
        self._btn_test.setEnabled(False)
        self._btn_test.setText("测试中…")
        self._test_worker = _TestWorker({
            "api_key": key, "api_base": base, "model": model,
            "temperature": 0.1, "max_tokens": 16})
        self._test_worker.sig_ok.connect(self._on_test_ok)
        self._test_worker.sig_fail.connect(self._on_test_fail)
        self._test_worker.start()

    def _on_test_ok(self, reply):
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setText("✓ 连接成功！%s" % (reply or "……"))

    def _on_test_fail(self, msg):
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setText("✕ %s" % msg)

    # ================= 保存 =================
    def _save(self):
        name = self._ed_name.text().strip()
        base = self._ed_base.text().strip()
        key = self._ed_key.text().strip()
        models = self._model_lines()
        if not base:
            self._lbl_test.setText("接口地址不能为空")
            return
        if not key:
            self._lbl_test.setText("接口密钥不能为空")
            return
        if not models:
            QMessageBox.information(
                self, "还没有模型", "至少填一个模型（可点「拉取模型列表」）。")
            return
        acct = {
            "id": self._account.get("id") or "",
            "name": name or self._fallback_name(base),
            "api_base": base,
            "api_key": key,
            "model": models[0],
            "models": models,
        }
        self.result_account = acct
        self.accept()

    def _fallback_name(self, base):
        from urllib.parse import urlparse
        host = urlparse(base if "://" in base else "https://" + base).hostname
        return host or "未命名账号"

    def closeEvent(self, e):
        for w in (self._models_worker, self._test_worker):
            if w is not None and w.isRunning():
                w.wait(1500)
        super().closeEvent(e)
