"""「奶龙的智能大脑」登录流 mixin：测试连接 / 拉模型 / 保存登录 / 退出。

拆分自 login_dialog.py（2026-11-28）。两个后台 worker 一并搬到这里；
PRESETS 仍归主模块（_build_login_page 构建下拉时也用），经 _main()
延迟读取——避免 mixin → 主模块的循环导入，主模块命名空间不变。
"""
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QLineEdit, QMessageBox

from .. import ai_config, icons


def _main(host=None):
    """延迟导入主模块 login_dialog（取 PRESETS 等共享常量）。

    host：对话框实例。classic 双版本下 BrainDialog 有两个宿主模块
    （login_dialog / login_dialog_legacy），按实例所属模块取常量，
    各版各取自己的 PRESETS 展示名与样式。"""
    import sys
    if host is not None:
        mod = sys.modules.get(type(host).__module__)
        if mod is not None and hasattr(mod, "PRESETS"):
            return mod
    from .. import login_dialog
    return login_dialog


class _ModelListWorker(QThread):
    """后台拉取服务商可用模型列表（GET /v1/models）。"""

    sig_ok = pyqtSignal(list)
    sig_fail = pyqtSignal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config

    def run(self):
        from ..ai_parts.http import list_models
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
        from ..ai_parts.http import _stream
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
        _name, base, model = _main(self).PRESETS[idx]
        if base:
            self._ed_base.setText(base)
        if model:
            self._cb_model.setCurrentText(model)

    def _on_base_edited(self):
        # 手动改地址 = 自定义
        text = self._ed_base.text().strip()
        for i, (_n, p_base, _m) in enumerate(_main(self).PRESETS):
            if p_base and text.rstrip("/") == p_base.rstrip("/"):
                self._cb_provider.setCurrentIndex(i)
                return
        self._cb_provider.setCurrentIndex(len(_main(self).PRESETS) - 1)

    def _toggle_key_visible(self):
        hidden = self._ed_key.echoMode() == QLineEdit.Password
        self._ed_key.setEchoMode(QLineEdit.Normal if hidden else QLineEdit.Password)
        # 图标随可见性切换：睁眼=明文，闭眼=密码
        self._eye_btn.setIcon(icons.icon(
            "eye_off" if hidden else "eye", "#c8860d", 14))

    def _collect_login(self):
        return {
            "api_base": self._ed_base.text().strip() or _main(self).PRESETS[0][1],
            "api_key": self._ed_key.text().strip(),
            "model": self._cb_model.currentText().strip() or "deepseek-chat",
        }

    def _test_connection(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setText("先填接口密钥再测试哦")
            self._lbl_test.setStyleSheet("")
            return
        self._btn_test.setEnabled(False)
        self._btn_test.setText("测试中…")
        self._lbl_test.setStyleSheet("")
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
        self._lbl_test.setStyleSheet("")
        self._lbl_test.setText("✓ 连接成功！奶龙说：%s" % (reply or "……"))

    def _on_test_fail(self, msg):
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")
        self._lbl_test.setStyleSheet("")
        self._lbl_test.setText("✕ %s" % msg)

    # ================= 模型列表 =================
    def _fetch_models(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setStyleSheet("")
            self._lbl_test.setText("先填接口密钥再获取模型列表哦")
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
        self._lbl_test.setStyleSheet("")
        self._lbl_test.setText(
            "✓ 已拉取 %d 个可用模型，点模型框选择（也可手动输入）"
            % len(models))

    def _on_models_fail(self, msg):
        self._btn_models.setEnabled(True)
        self._btn_models.setText("⟳")
        self._lbl_test.setStyleSheet("")
        self._lbl_test.setText("✕ 获取模型失败：%s" % msg)

    def _remember_key_checked(self):
        """登录页「记住接口密钥」勾选状态（缺控件时回退配置现值，默认记住）。"""
        ck = getattr(self, "_ck_remember_key", None)
        if ck is None:
            return bool(self._cfg.get("remember_key", True))
        return bool(ck.isChecked())

    def _provider_name_for_base(self, base):
        """按接口地址反查服务商显示名（命中预设置信名，否则用域名）。"""
        b = (base or "").strip().rstrip("/")
        for name, p_base, _m in _main(self).PRESETS:
            if p_base and b == p_base.rstrip("/"):
                return name
        from urllib.parse import urlparse
        host = urlparse(b if "://" in b else "https://" + b).hostname or ""
        return host or "默认账号"

    def _sync_login_into_account_lib(self):
        """把登录页当前连接固化进账号库（就地改 self._cfg）。

        库里已有默认账号（active_account_id 命中）→ 更新它的地址/Key/模型；
        否则按接口地址找同名账号更新；再没有就以本次连接新建一个并设为默认。
        模型并入该账号的 models 清单（聊天窗模型下拉据此列模型）。
        """
        base = self._cfg.get("api_base") or ""
        key = self._cfg.get("api_key") or ""
        model = self._cfg.get("model") or ""
        if not key:
            return
        accts = ai_config.get_accounts(self._cfg)   # 含合成的 default
        aid = str(self._cfg.get("active_account_id") or "").strip()
        target = ai_config.get_account(accts, aid) if aid else None
        if target is None:
            target = next(
                (a for a in accts
                 if (a.get("api_base") or "").rstrip("/") == base.rstrip("/")),
                None)
        if target is not None:
            target["api_base"] = base
            target["api_key"] = key
            if model:
                target["model"] = model
                models = [m for m in (target.get("models") or []) if m]
                if model not in models:
                    models.insert(0, model)
                target["models"] = models
            ai_config.upsert_account(self._cfg, target)
            ai_config.set_active_account(self._cfg, target["id"])
        else:
            acct = ai_config.upsert_account(self._cfg, {
                "name": self._provider_name_for_base(base),
                "api_base": base,
                "api_key": key,
                "model": model,
                "models": [model] if model else [],
            })
            ai_config.set_active_account(self._cfg, acct["id"])

    def _save_login(self):
        data = self._collect_login()
        if not data["api_key"]:
            self._lbl_test.setText("接口密钥不能为空")
            self._lbl_test.setStyleSheet("")
            return
        self._cfg.update(data)
        # 记住密钥：勾选则把本次 Key 另存为存底（退出后登录页自动填回）；
        # 不勾选则清掉存底，退出即彻底忘掉。
        remember = self._remember_key_checked()
        self._cfg["remember_key"] = remember
        self._cfg["last_api_key"] = data["api_key"] if remember else ""
        # 同步进「账号库」：登录=维护当前在用账号。库里已有默认账号就更新
        # 它（并把本次模型并入可选清单），否则以本次连接新建一个并设为默认。
        self._sync_login_into_account_lib()
        backend = ai_config.save_config(self._cfg)
        self.config_changed = True
        self._refresh_state()
        self._load_values()
        where = "系统钥匙串" if backend == "keyring" else "本机配置文件"
        QMessageBox.information(
            self, "登录成功",
            "奶龙的大脑已经连上啦！\n（接口密钥保存在%s）" % where)

    def _logout(self):
        remember = self._remember_key_checked()
        if remember:
            tip = ("要退出登录吗？\n（勾选了记住密钥，下次登录会自动填回；"
                   "对话细节设置会保留）")
        else:
            tip = ("要忘掉这把接口密钥吗？\n（对话细节设置会保留）")
        ret = QMessageBox.question(
            self, "退出登录", tip,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        ai_config.clear_credentials()
        self._cfg = ai_config.load_config()
        self.config_changed = True
        # 记住密钥时退出后把存底 Key 回填到登录页，一键即可登录回来；
        # 否则清空（行为同旧版）。
        self._ed_key.setText(ai_config.login_prefill_key(self._cfg))
        self._refresh_state()
        self._load_values()

