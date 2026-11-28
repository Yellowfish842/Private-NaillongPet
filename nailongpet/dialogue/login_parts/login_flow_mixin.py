"""「奶龙的智能大脑」登录流 mixin：测试连接 / 拉模型 / 保存登录 / 退出。

拆分自 login_dialog.py（2026-11-28）。两个后台 worker 一并搬到这里；
PRESETS 仍归主模块（_build_login_page 构建下拉时也用），经 _main()
延迟读取——避免 mixin → 主模块的循环导入，主模块命名空间不变。
"""
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QLineEdit, QMessageBox

try:
    from .. import ai_config
    from .. import icons
except ImportError:      # 被当成普通脚本运行
    import ai_config
    import icons


def _main():
    """延迟导入主模块 login_dialog（取 PRESETS 等共享常量）。"""
    try:
        from .. import login_dialog as main
    except ImportError:
        import login_dialog as main
    return main


class _ModelListWorker(QThread):
    """后台拉取服务商可用模型列表（GET /v1/models）。"""

    sig_ok = pyqtSignal(list)
    sig_fail = pyqtSignal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config

    def run(self):
        try:
            from ..ai_client import list_models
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
            from ..ai_client import _stream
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


class LoginFlowMixin(object):
    @staticmethod
    def _mask_key(key):
        # 方案九 9.3：统一走 ai_config.mask_secret（回显不出现完整 Key）
        return ai_config.mask_secret(key)

    # ================= 登录页行为 =================
    def _on_provider_changed(self, idx):
        _name, base, model = _main().PRESETS[idx]
        if base:
            self._ed_base.setText(base)
        if model:
            self._cb_model.setCurrentText(model)

    def _on_base_edited(self):
        # 手动改地址 = 自定义
        text = self._ed_base.text().strip()
        for i, (_n, p_base, _m) in enumerate(_main().PRESETS):
            if p_base and text.rstrip("/") == p_base.rstrip("/"):
                self._cb_provider.setCurrentIndex(i)
                return
        self._cb_provider.setCurrentIndex(len(_main().PRESETS) - 1)

    def _toggle_key_visible(self):
        hidden = self._ed_key.echoMode() == QLineEdit.Password
        self._ed_key.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        # 图标随可见性切换：睁眼=明文，闭眼=密码
        self._eye_btn.setIcon(icons.icon(
            "eye_off" if hidden else "eye", "#2b5bd7", 14))

    def _collect_login(self):
        return {
            "api_base": self._ed_base.text().strip() or _main().PRESETS[0][1],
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

