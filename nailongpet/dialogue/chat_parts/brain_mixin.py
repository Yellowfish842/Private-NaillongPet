from .. import ai_config


class BrainSettingsMixin:

    def refresh_config(self):
        self._cfg = self._effective_cfg()
        self._refresh_model_switcher()
        self._sync_quick_reasoning()

    def _sync_quick_reasoning(self):
        slider = getattr(self, "_sl_reason_quick", None)
        if slider is None:
            return
        brain = (self._session or {}).get("brain") or {}
        value = brain.get("reasoning_effort")
        if value is None:
            value = self._cfg.get("reasoning_effort", "none")
        slider.blockSignals(True)
        slider.setValue(ai_config.reasoning_index(value))
        slider.blockSignals(False)
        label = ai_config.reasoning_label(slider.value())
        slider.setToolTip("当前对话思考强度：%s（每个历史对话独立）" % label)
        val_lbl = getattr(self, "_lbl_reason_quick_val", None)
        if val_lbl is not None:
            val_lbl.setText(label)

    def _on_quick_reasoning(self, value):
        if self._session is None:
            self._sync_quick_reasoning()
            return
        effort = ai_config.reasoning_value(value)
        brain = self._session_brain_of(self._session)
        brain["reasoning_effort"] = effort
        self._session["brain"] = dict(brain)
        self._session_sync()
        self._cfg = self._effective_cfg()
        label = ai_config.reasoning_label(value)
        self._sl_reason_quick.setToolTip(
            "当前对话思考强度：%s（每个历史对话独立）" % label)
        if hasattr(self, "_lbl_reason_quick_val"):
            self._lbl_reason_quick_val.setText(label)
        self._set_status("当前对话思考强度：%s（其他对话不受影响）" % label)

    def _open_brain_dialog(self, brain, persona_locked=False):
        try:
            classic = self._is_classic()
        except Exception:
            classic = False
        if classic:
            from ..login_dialog_legacy import BrainDialog
        return BrainDialog(self, session_brain=brain,
                           persona_locked=persona_locked)

    def open_brain(self):
        if self._session is None:
            if not ai_config.is_logged_in(self._effective_cfg()):
                self.open_settings()
                return
            dlg = self._open_brain_dialog(None)
            dlg.exec_()
            if dlg.config_changed:
                self.refresh_config()
                self.sig_persona_changed.emit(self._persona_id())
            return
        brain = self._session_brain_of(self._session)
        before = dict(brain)
        dlg = self._open_brain_dialog(brain, persona_locked=True)
        dlg.exec_()
        if dlg.config_changed and brain != before:
            self._session["brain"] = dict(brain)
            self._session["persona_prompt"] = brain.get("persona_prompt") or ""
            self._session_sync()
            self._cfg = self._effective_cfg()
            self._refresh_sidebar()
            self._refresh_model_switcher()
            self._sync_quick_reasoning()
            self.sig_persona_changed.emit(self._persona_id())
        elif dlg.config_changed:
            self.refresh_config()
            self.sig_persona_changed.emit(self._persona_id())

    def open_settings(self):
        from ..settings_dialog import SettingsDialog
        dlg = SettingsDialog(self)
        dlg.exec_()
        if dlg.config_changed:
            self.refresh_config()

    def _set_status(self, text):
        self._lbl_status.setText(text)
        self._lbl_status.setToolTip(text or "")

    def _update_token_total(self):
        total = 0
        for m in self._history:
            if m.get("role") != "assistant":
                continue
            tokens = m.get("tokens")
            if not isinstance(tokens, dict):
                continue
            try:
                total += int(tokens.get("total") or 0)
            except (TypeError, ValueError):
                continue
        if total > 0:
            self._lbl_tokens.setText("累计 %s 令牌" % format(total, ","))
        else:
            self._lbl_tokens.setText("")
