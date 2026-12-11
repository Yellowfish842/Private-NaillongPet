"""账号对话框用的两个后台 worker（拉模型 / 测试连接）。

原来跟 LoginFlowMixin 挤在 login_flow_mixin.py，登录流重构后那份 mixin 已删，
这两个 QThread 仍被 account_dialog 使用，所以单独留一个模块。
"""
from __future__ import annotations

import threading

from PyQt5.QtCore import QThread, pyqtSignal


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
        except Exception as e:          # noqa: BLE001 - 网络/配置问题都要回给对话框
            self.sig_fail.emit(str(e))


class _TestWorker(QThread):
    """后台「测试连接」：拿小 prompt 请求一次。"""

    sig_ok = pyqtSignal(str)
    sig_fail = pyqtSignal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._config = config

    def run(self):
        from ..ai_parts.http import _stream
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
        except Exception as e:          # noqa: BLE001
            self.sig_fail.emit(str(e))
