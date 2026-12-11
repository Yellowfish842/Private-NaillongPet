"""「奶龙的智能大脑」设置流 mixin：人设联动 / 保存设置。

拆分自 login_dialog.py（2026-11-28）。认真模式（v10 退役）曾在本
mixin 挂状态横幅与参数锁定逻辑，已随模式一起删除；_NEGATIVE_WORDS
类属性随 _save_settings 一起搬进来。
"""
from PyQt5.QtWidgets import QMessageBox

from .. import ai_config


class SettingsFlowMixin(object):
    # ================= 设置页行为 =================
    def _collect_settings(self):
        return {
            "persona_enabled": self._ck_persona.isChecked(),
            "persona_prompt": self._ed_prompt.toPlainText().strip(),
            "web_search": self._ck_web.isChecked(),
            # 连接层参数（搜索引擎/思考模式/记住记录）已拆到独立「设置」
            # 窗口（settings_dialog，2026-12-09）：本页不再有这些控件，
            # 保存时按配置现值原样带回，避免 update 时误清。
            "search_provider": self._cfg.get("search_provider", "bing"),
            "search_api_key": self._cfg.get("search_api_key", ""),
            "reasoning_effort": self._cfg.get("reasoning_effort", "none"),
            "temperature": self._sl_temp.value() / 10.0,
            "max_tokens": self._sp_tokens.value(),
            "remember": bool(self._cfg.get("remember", True)),
        }

    # ================= 人设开关 / 预设联动 =================
    def _on_persona_toggled(self, on):
        self._sync_persona_widgets()

    def _sync_persona_widgets(self):
        """按「开启人设」开关显隐预设下拉、启停角色卡编辑（锁定时只读）。

        人设锁定（会话模式）时角色卡保持可用但只读——禁用态会让滚轮/
        滚动条全部失效，长人设没法滚动查看全文。
        """
        unlocked = not self._persona_locked
        on = self._ck_persona.isChecked() and unlocked
        # 预设下拉本身始终可选；点具体卡片会自动开启人设，避免新建对话时
        # 因为默认关闭人设而连入口都看不到。
        self._lab_preset.setVisible(unlocked)
        self._cb_persona_preset.setVisible(unlocked)
        # 只读但可滚动：锁定态保持启用（否则看不到人设全文），
        # 未开启人设时才整体禁用
        self._ed_prompt.setEnabled(on or self._persona_locked)
        self._ed_prompt.setReadOnly(not on)
        self._lab_prompt.setEnabled(on)
        # 角色卡配色统一使用默认外观；锁定通过只读/禁用表达。
        self._ed_prompt.setStyleSheet("")
        self._ck_persona.setEnabled(not self._persona_locked)
        if not self._persona_locked:
            self._ck_persona.setToolTip(
                "开启后奶龙会完全扮演下面的人设角色；不开启则没有性格设定，"
                "只以「奶龙」这个名字正常回答问题")

    def _on_preset_changed(self, idx):
        """选预设 → 自动开启人设并填充角色卡；选「自定义」不动文本框。"""
        if self._persona_locked:
            return
        card = self._cb_persona_preset.itemData(idx)
        if card:
            if not self._ck_persona.isChecked():
                self._ck_persona.setChecked(True)
            self._ed_prompt.setPlainText(str(card))

    # 模型大概率会拒绝扮演的贬义/侮辱性词汇（保存时提醒，不强制阻止）
    _NEGATIVE_WORDS = ("傻子", "蠢", "白痴", "笨蛋", "废物", "垃圾", "低智")

    def _save_settings(self):
        data = self._collect_settings()
        if data.get("persona_enabled"):
            prompt = data.get("persona_prompt") or ""
            hit = next((w for w in self._NEGATIVE_WORDS if w in prompt), None)
            if hit:
                ret = QMessageBox.warning(
                    self, "人设可能无效",
                    "人设描述里包含贬义词汇「%s」，模型大概率会拒绝配合，\n"
                    "扮演会退回默认奶龙。\n\n仍要保存吗？" % hit,
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if ret != QMessageBox.Yes:
                    return
        if self._session_brain is not None:
            # 会话（奶龙）模式：只写这个奶龙的独立大脑，不碰全局对话细节
            if self._persona_locked:
                # 人设已锁定：忽略编辑框内容，保留原人设
                data["persona_prompt"] = (
                    self._session_brain.get("persona_prompt") or "")
                data["persona_enabled"] = bool(
                    self._session_brain.get(
                        "persona_enabled",
                        self._cfg.get("persona_enabled", True)))
            for k in self._BRAIN_KEYS:
                self._session_brain[k] = data.get(k)
            # 搜索引擎/思考模式是全局设置（所有奶龙共用），在这里改就写全局
            self._cfg["search_provider"] = data.get(
                "search_provider", "bing")
            self._cfg["search_api_key"] = data.get("search_api_key", "")
            self._cfg["reasoning_effort"] = data.get(
                "reasoning_effort", "none")
            ai_config.save_config(self._cfg)
            self.config_changed = True
            self.accept()          # 保存即关闭（新建对话流程据此创建会话）
            return
        self._cfg.update(data)
        ai_config.save_config(self._cfg)
        self.config_changed = True
        QMessageBox.information(self, "已保存", "新的对话细节已记住～")
