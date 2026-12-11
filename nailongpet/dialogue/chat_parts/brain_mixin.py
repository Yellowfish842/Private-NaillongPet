"""大脑设置 mixin：大脑对话框入口、状态栏与 token 统计。

（原 SeriousModeMixin——2026-12-10 认真模式退役，会话级认真开关随
之删除；本 mixin 保留与认真模式无关的大脑/设置/状态职责并改名。）
"""

from .. import ai_config
from ..login_dialog import BrainDialog


class BrainSettingsMixin(object):
    # ================= 工具 =================
    def refresh_config(self):
        """重读全局配置并按当前会话大脑合并（send 前调用，无副作用）。

        人设/随机度等"大脑"参数是会话独立的（brain 优先），全局配置只
        提供缺省值与连接层（Key/服务商/搜索引擎）。改全局不再清空对话。
        """
        self._cfg = self._effective_cfg()
        # 账号库可能被大脑设置改过：模型/账号下拉同步刷新
        self._refresh_model_switcher()

    def _open_brain_dialog(self, brain, persona_locked=False):
        """打开大脑对话框；brain 为 dict 时是会话模式，None 时全局模式。

        persona_locked：会话模式下人设是否只读（已创建的对话锁定，
        新建对话可填写）。
        classic 主题用旧版奶龙黄对话框（login_dialog_legacy 逐字版）。
        """
        try:
            classic = self._is_classic()
        except Exception:
            classic = False
        if classic:
            from ..login_dialog_legacy import BrainDialog
        return BrainDialog(self, session_brain=brain,
                           persona_locked=persona_locked)

    def open_brain(self):
        """打开「这个奶龙的大脑」（会话独立人设/参数）。

        已创建的对话人设只读（创建时定好），其余参数可调。
        2026-12-09 拆分：API 接入不再在本窗口管理——全局模式未登录时
        直接转开统一「设置」窗口（open_settings），页面形式只有这一套。
        """
        if self._session is None:
            if not ai_config.is_logged_in(self._effective_cfg()):
                self.open_settings()
                return
            dlg = self._open_brain_dialog(None)
            dlg.exec_()
            if dlg.config_changed:
                self.refresh_config()
            return
        brain = self._session_brain_of(self._session)
        before = dict(brain)
        dlg = self._open_brain_dialog(brain, persona_locked=True)
        dlg.exec_()
        if dlg.config_changed and brain != before:
            # 参数变了：写回会话；人设已锁定不会变，仅参数调整时
            # 不必重总结人设标签
            self._session["brain"] = dict(brain)
            self._session["persona_prompt"] = brain.get("persona_prompt") or ""
            self._session_sync()
            self._cfg = self._effective_cfg()
            self._refresh_sidebar()
            self._refresh_model_switcher()
        elif dlg.config_changed:
            self.refresh_config()            # 只动了全局（如引导页里登录）

    def open_settings(self):
        """打开独立「设置」窗口：API 接入（账号库/当前连接/搜索引擎…）。

        连接层设置所有奶龙共用；保存后刷新配置与模型下拉。
        """
        from ..settings_dialog import SettingsDialog
        dlg = SettingsDialog(self)
        dlg.exec_()
        if dlg.config_changed:
            self.refresh_config()

    def _set_status(self, text):
        self._lbl_status.setText(text)
        self._lbl_status.setToolTip(text or "")   # 被截断时悬停可看全文

    def _update_token_total(self):
        """刷新工具行的会话累计 token（学 new-api 仪表盘的微缩版）。

        数据源：_history 里各 assistant 消息落盘的 tokens.total
        （服务端 usage 优先、本地估算兜底），删除/清空/切换会话后
        会随重画自动刷新。
        """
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
