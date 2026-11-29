"""认真模式与大脑设置 mixin：会话级认真开关、对话框入口、状态与 token 统计。"""

try:
    from .. import ai_config, icons
except ImportError:
    import ai_config
    import icons


class SeriousModeMixin(object):
    # ================= 工具 =================
    def refresh_config(self):
        """重读全局配置并按当前会话大脑合并（send 前调用，无副作用）。

        人设/随机度等"大脑"参数是会话独立的（brain 优先），全局配置只
        提供缺省值与连接层（Key/服务商/搜索引擎）。改全局不再清空对话。
        """
        self._cfg = self._effective_cfg()
        if getattr(self, "_btn_serious", None) is not None:
            self._sync_serious_btn()

    # ================= 认真模式开关 =================
    def _on_serious_clicked(self, checked):
        """切换认真模式：会话内写会话 brain（每个奶龙独立），否则写全局。

        会话级开关让左侧栏的「认真中」图标有 per-对话语义；旧会话
        （brain 无此键）回落全局配置。
        """
        if self._session is not None:
            brain = self._session_brain_of(self._session)
            brain["serious_mode"] = bool(checked)
            self._session["brain"] = dict(brain)
            self._session_sync()
            self._refresh_sidebar()      # 侧栏「认真中」图标实时增减
        else:
            cfg = ai_config.load_config()
            cfg["serious_mode"] = bool(checked)
            ai_config.save_config(cfg)
        self.refresh_config()
        # 状态反馈：开启=明确告知奶龙已经「卸下人设、化身强力助手」
        # （状态栏 + 鼠标附近气泡双保险，确保用户看见）
        self._flash_feedback(
            "奶龙停止角色扮演，化身强力AI助手：先联网查证再回答"
            if checked else "已切回闲聊模式，奶龙的人设回来啦")

    def _sync_serious_btn(self):
        """按当前配置同步认真模式按钮的选中态与外观。"""
        on = bool(self._cfg.get("serious_mode"))
        self._btn_serious.setChecked(on)     # clicked 信号不会因程序触发
        self._btn_serious.setText("认真中" if on else "认真模式")
        # 激活态橙底白字胶囊（奶龙黄主题的点缀橙）→ 图标同步换白色版本
        self._btn_serious.setIcon(icons.icon(
            "target", "#ffffff" if on else "#c8860d", 15))
        self._btn_serious.setStyleSheet(
            "QPushButton{background:#e8862e; color:#ffffff;"
            " border:1px solid #d97a2b;"
            " border-radius:6px; padding:0 10px; font-weight:600;}"
            if on else "")

    # 测试可替换的大脑对话框类（None=用真实的 BrainDialog）
    _brain_dialog_cls = None

    def _open_brain_dialog(self, brain, persona_locked=False):
        """打开大脑对话框；brain 为 dict 时是会话模式，None 时全局模式。

        persona_locked：会话模式下人设是否只读（已创建的对话锁定，
        新建对话可填写）。
        """
        try:
            from ..login_dialog import BrainDialog
        except ImportError:
            from login_dialog import BrainDialog
        # getattr：实例属性（测试替身）与类属性均可覆盖
        cls = getattr(self, "_brain_dialog_cls", None) or BrainDialog
        return cls(self, session_brain=brain, persona_locked=persona_locked)

    def open_brain(self):
        """打开「这个奶龙的大脑」（会话独立人设/参数；Key/服务商仍全局）。

        已创建的对话人设只读（创建时定好），其余参数可调。
        未登录时对话框先显示登录页（Key 存全局，所有奶龙共用连接）。
        """
        if self._session is None:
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
        elif dlg.config_changed:
            self.refresh_config()            # 只动了全局（如登录 Key）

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
            self._lbl_tokens.setText("累计 %s tokens" % format(total, ","))
        else:
            self._lbl_tokens.setText("")
