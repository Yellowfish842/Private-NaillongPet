"""「奶龙的智能大脑」设置流 mixin：认真模式状态 / 锁定 / 人设联动 / 保存。

拆分自 login_dialog.py（2026-11-28）。横幅文案与蓝色锁定样式常量仍归
主模块（_build_settings_page 构建时也用），经 _main() 延迟读取；
_NEGATIVE_WORDS 类属性随 _save_settings 一起搬进来。
"""
from PyQt5.QtWidgets import QMessageBox

try:
    from .. import ai_config
except ImportError:      # 被当成普通脚本运行
    import ai_config


def _main():
    """延迟导入主模块 login_dialog（取样式/文案常量）。"""
    try:
        from .. import login_dialog as main
    except ImportError:
        import login_dialog as main
    return main


class SettingsFlowMixin(object):
    # ================= 回答模式（认真模式）状态 =================
    def _serious_on(self):
        """当前认真模式状态：会话模式读会话 brain，全局模式读全局配置。

        与聊天窗口 _effective_cfg 同一合并语义：旧会话（brain 无此键）
        回落全局，保证两处开关显示的永远是真实生效状态。
        """
        if self._session_brain is not None:
            v = self._session_brain.get("serious_mode")
            if v is not None:
                return bool(v)
        return bool(self._cfg.get("serious_mode"))

    def _sync_serious_state(self):
        """按当前配置同步认真模式状态：开启 → 顶部「正在认真中」横幅
        （附实际生效参数）+ 被接管参数蓝色锁定；关闭 → 横幅隐藏、
        样式全部还原。

        设置页无开关（开/关只在聊天窗口「🎯 认真模式」按钮），这里
        只如实反映当前生效状态；每次打开设置都会重新读取配置。
        """
        on = self._serious_on()
        self._banner_serious.setVisible(on)
        if on:
            try:
                smt = int(self._cfg.get("serious_max_tokens", 4096))
            except (TypeError, ValueError):
                smt = 4096
            try:
                st = float(self._cfg.get("serious_temperature", 0.3))
            except (TypeError, ValueError):
                st = 0.3
            self._banner_serious.setText(
                _main()._SERIOUS_BANNER_TEXT
                + "（回复上限 %d · 随机度 %.1f · 联网查证已开启）"
                % (smt, st))
        self._apply_serious_locks(on)

    def _apply_serious_locks(self, on):
        """认真模式开启时锁定被接管的配置项（蓝色 + 说明悬停）。

        认真模式有自己固定的采样预设（serious_temperature=0.3、
        serious_max_tokens=4096）并强制先联网查证、不注入人设——被
        接管的控件显示为实际会发给模型的认真模式参数（用户闲聊参数
        原值在恢复时还原，保存时不被污染）；人设/联网勾选同步显示为
        生效状态：联网=开、人设=关（认真模式不扮演角色）。锁定的
        取值以 None 之外的哨兵记录，对话框存活期间可反复切换。
        """
        if on:
            # 只在第一次锁定时记录用户原值（之后开/关来回切换不覆盖）
            if getattr(self, "_chat_before_serious", None) is None:
                self._chat_before_serious = (
                    self._sl_temp.value(), self._sp_tokens.value())
            # 显示值切换为认真模式实际生效参数（夹回控件范围内）
            try:
                st = min(max(float(self._cfg.get(
                    "serious_temperature", 0.3)), 0.1), 1.0)
            except (TypeError, ValueError):
                st = 0.3
            self._sl_temp.setValue(int(round(st * 10)))
            self._lbl_temp_val.setText("%.1f" % st)
        else:
            prev = getattr(self, "_chat_before_serious", None)
            if prev is not None:
                self._sl_temp.setValue(int(prev[0]))
                self._sp_tokens.setValue(int(prev[1]))
            self._chat_before_serious = None

        serious_tip = "认真模式下由系统固定，关闭认真模式后可调整"
        # 蓝色锁定外观：被接管的参数以蓝色呈现（区别于普通灰置），
        # 关闭认真模式后全部还原
        self._sl_temp.setStyleSheet(_main()._LOCK_SLIDER_SS if on else "")
        self._sp_tokens.setStyleSheet(_main()._LOCK_SPIN_SS if on else "")
        self._lbl_temp_val.setStyleSheet(
            "color:#a16207; font-weight:600;" if on else "")
        self._ck_web.setStyleSheet(_main()._LOCK_CHECK_SS if on else "")
        self._ck_persona.setStyleSheet(_main()._LOCK_CHECK_SS if on else "")
        self._sl_temp.setEnabled(not on)
        self._sl_temp.setToolTip(
            serious_tip + "（当前显示的 %.1f 就是实际生效的认真模式随机度，"
            "回答更稳重准确）" % (self._sl_temp.value() / 10.0)
            if on else "回复的活泼程度：低=稳重准确，高=跳脱有创意")
        # 联网搜索：认真模式强制先查证，勾选框锁成选中；
        # 人设：认真模式不扮演角色（奶龙停止角色扮演），勾选框锁成关闭
        if on:
            if getattr(self, "_web_before_serious", None) is None:
                self._web_before_serious = self._ck_web.isChecked()
            self._ck_web.setChecked(True)
            if getattr(self, "_persona_before_serious", None) is None:
                self._persona_before_serious = self._ck_persona.isChecked()
            self._ck_persona.setChecked(False)
        else:
            prev = getattr(self, "_web_before_serious", None)
            if prev is not None:
                self._ck_web.setChecked(bool(prev))
            self._web_before_serious = None
            prev = getattr(self, "_persona_before_serious", None)
            if prev is not None:
                self._ck_persona.setChecked(bool(prev))
            self._persona_before_serious = None
        self._ck_web.setEnabled(not on)
        self._ck_web.setToolTip(
            "认真模式固定先联网查证再回答；关闭认真模式后恢复你的偏好"
            if on else "允许 AI 自己决定要不要上网搜资料来回答")
        # 人设三件套交给 _sync_persona_widgets 统一裁决（叠加锁定）
        self._sync_persona_widgets()

    # ================= 设置页行为 =================
    def _collect_settings(self):
        serious = self._serious_on()
        web = self._ck_web.isChecked()
        if serious and getattr(self, "_web_before_serious", None) is not None:
            # 认真模式把联网勾选框锁成选中只为示意；保存时保留用户
            # 原有的联网偏好，关闭认真模式后不被意外改掉
            web = bool(self._web_before_serious)
        temp = self._sl_temp.value() / 10.0
        max_tokens = self._sp_tokens.value()
        if serious and getattr(self, "_chat_before_serious", None) is not None:
            # 锁定期间滑条/数值框显示的是认真模式固定参数（0.3/4096）；
            # 保存时保留用户原有的闲聊参数，关闭认真模式后不被意外覆盖
            temp = self._chat_before_serious[0] / 10.0
            max_tokens = int(self._chat_before_serious[1])
        persona_enabled = self._ck_persona.isChecked()
        if serious and getattr(self, "_persona_before_serious",
                               None) is not None:
            # 认真模式下勾选框显示为关闭（实际不扮演角色）；保存时
            # 保留用户原值，关闭认真模式后恢复原人设开关
            persona_enabled = bool(self._persona_before_serious)
        return {
            "persona_enabled": persona_enabled,
            "persona_prompt": self._ed_prompt.toPlainText().strip(),
            "web_search": web,
            "search_provider": self._cb_search.currentData() or "bing",
            "search_api_key": self._ed_search_key.text().strip(),
            "reasoning_effort": self._cb_reasoning.currentData() or "none",
            "temperature": temp,
            "max_tokens": max_tokens,
            "remember": self._ck_remember.isChecked(),
            "serious_mode": serious,
        }

    # ================= 人设开关 / 预设联动 =================
    def _on_persona_toggled(self, on):
        self._sync_persona_widgets()

    def _sync_persona_widgets(self):
        """按「开启人设」开关显隐预设下拉、启停角色卡编辑（锁定时全部只读）。

        认真模式开启时人设卡整体不参与回答（守则明确不注入人设），
        三件套一并灰置并说明原因。人设锁定（会话模式）时角色卡保持
        可用但只读——禁用态会让滚轮/滚动条全部失效，长人设没法滚动
        查看全文。
        """
        serious = self._serious_on()
        on = (self._ck_persona.isChecked() and not self._persona_locked
              and not serious)
        self._lab_preset.setVisible(on)
        self._cb_persona_preset.setVisible(on)
        # 只读但可滚动：锁定态保持启用（否则看不到人设全文），
        # 未开启人设/认真模式接管时才整体禁用
        self._ed_prompt.setEnabled(on or self._persona_locked)
        self._ed_prompt.setReadOnly(not on)
        self._lab_prompt.setEnabled(on)
        # 角色卡配色单一来源：会话锁定=淡奶黄只读；认真模式接管=琥珀
        # 锁定；正常=默认外观
        if self._persona_locked:
            self._ed_prompt.setStyleSheet(
                "QPlainTextEdit { background-color:#fdf9ec;"
                " color:#b08d4f; }")
            self._ed_prompt.setToolTip(
                "人设在对话创建时已锁定，仅可查看；内容较长时可用滚轮"
                "或拖动右侧滚动条上下翻看")
        elif serious:
            self._ed_prompt.setStyleSheet(_main()._LOCK_PROMPT_SS)
        else:
            self._ed_prompt.setStyleSheet("")
        self._ck_persona.setEnabled(
            not self._persona_locked and not serious)
        if serious:
            if self._persona_locked:
                self._ck_persona.setToolTip(
                    "认真模式下人设卡不生效（回答转专业口吻）；"
                    "关闭认真模式后恢复")
            else:
                self._ck_persona.setToolTip(
                    "认真模式下人设卡不生效（奶龙停止角色扮演，"
                    "化身强力 AI 助手）；关闭认真模式后恢复")
        elif not self._persona_locked:
            self._ck_persona.setToolTip(
                "开启后奶龙会完全扮演下面的人设角色；不开启则没有性格设定，"
                "只以「奶龙」这个名字正常回答问题")

    def _on_preset_changed(self, idx):
        """选预设 → 自动填充角色卡；选「自定义」不动文本框。"""
        if not self._ck_persona.isChecked():
            return
        card = self._cb_persona_preset.itemData(idx)
        if card:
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
                    "人设描述里包含贬义词汇「%s」，AI 大概率会拒绝配合，\n"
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

