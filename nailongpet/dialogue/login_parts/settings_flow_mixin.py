from PyQt5.QtWidgets import QMessageBox

from .. import ai_config


class SettingsFlowMixin:

    def _reasoning_value(self):
        slider = getattr(self, "_sl_reason", None)
        if slider is None:
            return self._cfg.get("reasoning_effort", "none")
        return ai_config.reasoning_value(slider.value())

    def _collect_settings(self):
        pid = ai_config.DEFAULT_PERSONA_ID
        combo = getattr(self, "_cb_persona_preset", None)
        if combo is not None:
            pid = combo.itemData(combo.currentIndex()) or pid
        pid = ai_config.persona_id_for(pid)
        return {
            "persona_enabled": True,
            "persona_id": pid,
            "persona_prompt": ai_config.persona_prompt(pid),
            "web_search": self._ck_web.isChecked(),
            "reasoning_effort": self._reasoning_value(),
            "search_provider": self._cfg.get("search_provider", "bing"),
            "search_api_key": self._cfg.get("search_api_key", ""),
            "temperature": self._sl_temp.value() / 10.0,
            "max_tokens": self._sp_tokens.value(),
            "remember": bool(self._cfg.get("remember", True)),
        }

    def _on_persona_toggled(self, on):
        self._sync_persona_widgets()

    def _sync_persona_widgets(self):
        unlocked = not self._persona_locked
        self._lab_preset.setVisible(unlocked)
        self._cb_persona_preset.setVisible(unlocked)
        self._ed_prompt.setEnabled(True)
        self._ed_prompt.setReadOnly(True)
        self._lab_prompt.setEnabled(True)
        self._ed_prompt.setStyleSheet("")
        ck = getattr(self, "_ck_persona", None)
        if ck is not None:
            ck.blockSignals(True)
            ck.setChecked(True)
            ck.setEnabled(False)
            ck.blockSignals(False)

    def _on_preset_changed(self, idx):
        if self._persona_locked:
            return
        pid = self._cb_persona_preset.itemData(idx)
        if pid:
            self._ed_prompt.setPlainText(ai_config.persona_prompt(pid))

    def _select_persona(self, pid):
        pid = ai_config.persona_id_for(pid)
        idx = self._cb_persona_preset.findData(pid)
        self._cb_persona_preset.blockSignals(True)
        if idx >= 0:
            self._cb_persona_preset.setCurrentIndex(idx)
        self._cb_persona_preset.blockSignals(False)
        self._ed_prompt.setPlainText(ai_config.persona_prompt(pid))

    def _save_settings(self):
        data = self._collect_settings()
        if self._session_brain is not None:
            if self._persona_locked:
                data["persona_id"] = ai_config.persona_id_for(
                    self._session_brain.get("persona_id"),
                    self._session_brain.get("persona_prompt"))
                data["persona_prompt"] = ai_config.persona_prompt(
                    data["persona_id"])
                data["persona_enabled"] = True
            for k in self._BRAIN_KEYS:
                self._session_brain[k] = data.get(k)
            self._cfg["search_provider"] = data.get(
                "search_provider", "bing")
            self._cfg["search_api_key"] = data.get("search_api_key", "")
            ai_config.save_config(self._cfg)
            self.config_changed = True
            self.accept()
            return
        self._cfg.update(data)
        ai_config.save_config(self._cfg)
        self.config_changed = True
        QMessageBox.information(self, "已保存", "新的对话细节已记住～")
