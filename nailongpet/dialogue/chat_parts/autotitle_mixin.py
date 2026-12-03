"""自动命名 mixin：前情纪要、AI 自动标题、人设标签/简介总结。"""

from PyQt5.QtCore import QEventLoop, QTimer

try:
    from .. import ai_config
    from ..ai_client import ChatClient
    from .common import (_clean_title, _clean_label, _clean_desc,
                         _new_session_dict, _sessions_save, _history_clear)
except ImportError:
    import ai_config
    from ai_client import ChatClient
    from chat_parts.common import (_clean_title, _clean_label, _clean_desc,
                                   _new_session_dict, _sessions_save,
                                   _history_clear)


class AutoTitleMixin(object):
    # ---- 前情纪要（方案一 compaction）：同步生成，失败退化为纯截断 ----
    def _make_memo(self, texts):
        """一次非流式请求把旧纪要+新消息合成新纪要；失败返回 None。

        同步等待（QEventLoop，30 秒超时）。build_model_history 拿到
        None 会退化为纯截断，不影响正常回答。纪要请求绝不带工具
        （web_search=False 防递归搜索）、不扮演角色（persona 清空）。
        """
        if not texts:
            return None
        cfg = dict(self._cfg)
        cfg["persona_prompt"] = ""      # 纪要生成不扮演角色
        cfg["persona_enabled"] = False  # 必须同时关开关：build_system_prompt
                                        # 对「开人设+空人设卡」会回落默认奶龙
                                        # 本体，纪要会带上卖萌语气（2026-12-03）
        cfg["max_tokens"] = 600
        cfg["web_search"] = False       # 绝不带工具，防止纪要里再触发搜索
        client = ChatClient(cfg, [],
            "把下面的对话进展压缩成一段不超过400字的前情纪要，"
            "保留：聊过的话题、关键结论、用户提过的个人事实"
            "（名字/偏好/约定）。只输出纪要本身：\n\n"
            + "\n".join(texts[-40:]))
        self._memo_client = client      # 持引用防 GC（线程运行中被回收会崩）
        result = []
        loop = QEventLoop()
        client.sig_done.connect(
            lambda full: (result.append(full), loop.quit()))
        client.sig_failed.connect(
            lambda *_: (result.append(""), loop.quit()))
        QTimer.singleShot(30000, loop.quit)   # 超时兜底：纪要失败就截断
        client.start()
        if not client.isRunning():
            # 测试替身不启动线程：等不到信号，直接放弃（退化截断）
            return None
        loop.exec_()
        if result and result[0].strip():
            return result[0].strip()
        return None

    # ---- 自动标题：首轮回复完成后，AI 总结对话生成；可手动改名覆盖 ----
    def _ensure_title(self):
        if self._session is None or self._session.get("title_set_by") == "user":
            return
        if self._session.get("title"):
            return
        if self._title_client is not None and self._title_client.isRunning():
            return
        msgs = [m for m in self._history
                if m.get("role") in ("user", "assistant")
                and isinstance(m.get("content"), str)
                and m["content"].strip()
                and not m["content"].startswith("⚠️")]
        if not msgs:
            return
        transcript = "\n".join(
            "%s：%s" % ("用户" if m["role"] == "user" else "奶龙",
                        m["content"][:200])
            for m in msgs[:4])
        title_cfg = dict(self._cfg)
        title_cfg["persona_prompt"] = "你只输出标题本身。"
        self._title_client = ChatClient(
            title_cfg, [],
            "为下面的对话生成一个不超过12字的简短标题，直接输出标题，"
            "不要引号、句号或任何解释：\n\n" + transcript)
        self._title_client.sig_done.connect(self._on_title_done)
        self._title_client.sig_failed.connect(lambda *_: self._on_title_failed())
        self._title_client.start()

    def _on_title_done(self, full):
        title = _clean_title(full)
        if not title:
            self._on_title_failed()
            return
        if self._session is None or self._session.get("title_set_by") == "user":
            return
        self._session["title"] = title
        self._session["title_set_by"] = "auto"
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        self._set_status("对话标题：%s" % title)

    def _on_title_failed(self):
        """AI 标题失败时兜底：取首条用户消息开头当标题。"""
        if self._session is None or self._session.get("title_set_by") == "user":
            return
        first = next((m["content"] for m in self._history
                      if m.get("role") == "user"
                      and isinstance(m.get("content"), str)
                      and m["content"].strip()), "")
        title = _clean_title(first.replace("\n", " "), limit=12)
        if title:
            self._session["title"] = title
            self._session["title_set_by"] = "auto"
            try:
                _sessions_save(self._sessions_data)
            except Exception:
                pass
            self._refresh_sidebar()

    # ---- AI 人设标签：有专属人设的会话总结成「傲娇奶龙」式短标签 ----
    def _ensure_persona_label(self):
        if self._session is None or self._sessions_data is None:
            return
        if self._persona_enabled():
            persona = (self._session.get("persona_prompt") or "").strip()
        else:
            persona = ""        # 未开启人设：固定「奶龙」标签，不发 AI 请求
        if not persona:
            # 默认（无角色扮演）：固定标签+简介，不发 AI 请求
            changed = False
            if not self._session.get("persona_label"):
                self._session["persona_label"] = (
                    "奶龙" if not self._persona_enabled() else "经典奶龙")
                changed = True
            if not self._session.get("persona_desc"):
                self._session["persona_desc"] = (
                    "本体模式·无特定性格" if not self._persona_enabled()
                    else "温顺可爱的基础款")
                changed = True
            if changed:
                try:
                    _sessions_save(self._sessions_data)
                except Exception:
                    pass
                self._refresh_sidebar()
            return
        if self._session.get("persona_label") and \
                self._session.get("persona_desc"):
            return
        if self._label_client is not None and self._label_client.isRunning():
            return
        sid = self._session.get("id")           # 回调时按 id 写回，防切换竞态
        label_cfg = dict(self._cfg)
        label_cfg["persona_prompt"] = "你只输出要求的内容。"
        need_label = not self._session.get("persona_label")
        need_desc = not self._session.get("persona_desc")
        if need_label and need_desc:
            mode = "both"
            ask = ("根据下面的人设描述，输出两行内容，不要编号、引号或任何解释：\n"
                   "第一行：形象标签，格式为「XX奶龙」"
                   "（2~4个字＋奶龙）。命名规则：如果人设里出现了代表性的身份/角色"
                   "名词（例如初恋女友、小猫侦探、老师、程序员），就用那个名词＋奶龙"
                   "命名（例：女友奶龙、侦探奶龙、老师奶龙）；没有这类名词时才用性格"
                   "形容词（例：傲娇奶龙、羞涩奶龙）。\n"
                   "第二行：6 个字左右的人设性格简介（一句话，不加句号）。\n\n")
        elif need_label:
            mode = "label"
            ask = ("根据下面的人设描述，给这个奶龙起一个形象标签，格式为「XX奶龙」"
                   "（2~4个字＋奶龙）。命名规则：如果人设里出现了代表性的身份/角色"
                   "名词（例如初恋女友、小猫侦探、老师、程序员），就用那个名词＋奶龙"
                   "命名（例：女友奶龙、侦探奶龙、老师奶龙）；没有这类名词时才用性格"
                   "形容词（例：傲娇奶龙、羞涩奶龙）。"
                   "只输出标签本身，不要引号或任何解释：\n\n")
        else:
            mode = "desc"
            ask = ("根据下面的人设描述，写一句 6 个字左右的人设性格简介，"
                   "只输出这一句，不要句号、引号或任何解释：\n\n")
        self._label_client = ChatClient(
            label_cfg, [], ask + persona[:300])
        self._label_client.sig_done.connect(
            lambda full, m=mode, s=sid: self._on_label_done(s, full, m))
        self._label_client.sig_failed.connect(
            lambda *_, m=mode, s=sid: self._on_label_failed(s, m))
        self._label_client.start()

    def _on_label_done(self, sid, full, mode="label"):
        target = next((s for s in (self._sessions_data or {}).get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return
        lines = [ln.strip() for ln in (full or "").strip().splitlines()
                 if ln.strip()]
        if not lines:
            self._on_label_failed(sid, mode)
            return
        if mode == "desc":
            desc = _clean_desc(lines[0])
            if not desc:
                self._on_label_failed(sid, mode)
                return
            target["persona_desc"] = desc
        elif mode == "label":
            label = _clean_label(lines[0])
            if not label:
                self._on_label_failed(sid, mode)
                return
            target["persona_label"] = label
        else:                                   # both：第一行标签 + 第二行简介
            label = _clean_label(lines[0])
            desc = _clean_desc(lines[1]) if len(lines) > 1 else ""
            if not label:
                self._on_label_failed(sid, mode)
                return
            target["persona_label"] = label
            if desc:
                target["persona_desc"] = desc
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        if self._session and self._session.get("id") == sid:
            self._set_status("奶龙人设：%s" % target.get("persona_label"))
        self._ensure_persona_label()     # 生成中切走的会话：链式补齐

    def _on_label_failed(self, sid, mode="label"):
        """AI 标签失败时兜底：取人设前两个字拼「XX奶龙」。"""
        target = next((s for s in (self._sessions_data or {}).get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return
        persona = (target.get("persona_prompt") or "").strip()
        if not persona:
            return
        if not target.get("persona_label") or \
                target.get("persona_label") == "经典奶龙":
            # 标签缺失，或仍是「经典奶龙」默认标签（带人设的会话不该保留
            # 默认标签）→ 用人设前两个字拼「XX奶龙」兜底
            target["persona_label"] = persona.replace("\n", " ").strip()[:2] + "奶龙"
        if not target.get("persona_desc"):
            target["persona_desc"] = "个性鲜明的小龙"
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._refresh_sidebar()
        self._ensure_persona_label()     # 兜底写完继续补其他缺失会话

    def _new_chat(self, confirm=True):
        """新建聊天：先进入「这个奶龙的大脑」（预填默认无角色扮演人设），
        保存后创建独立大脑的新会话；取消则不创建。

        confirm=False（程序内部调用）不弹窗，直接用全局默认大脑创建。
        """
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("奶龙还在说话呢，等回复完成再开新聊天")
            return False
        self._session_sync()
        g = ai_config.load_config()
        # 显式初始化两个开关（不读全局）：新建奶龙=闲聊状态，认真模式
        # 关闭、不扮演角色——别的对话的认真模式/人设不会带进来（#24）
        brain = {"persona_enabled": False,      # 默认：无角色扮演的基础奶龙
                 "persona_prompt": "",
                 "temperature": g.get("temperature", 0.8),
                 "max_tokens": g.get("max_tokens", 1024),
                 "history_limit": g.get("history_limit", 20),
                 "web_search": g.get("web_search", True),
                 "serious_mode": False}
        if confirm:
            dlg = self._open_brain_dialog(brain)
            dlg.exec_()
            if not dlg.config_changed:          # 取消 / 没保存 → 不新建
                self._set_status("已取消新建对话")
                return False
        fresh = _new_session_dict()
        fresh["brain"] = dict(brain)
        fresh["persona_prompt"] = brain.get("persona_prompt") or ""
        self._sessions_data["sessions"].insert(0, fresh)
        self._sessions_data["active_id"] = fresh["id"]
        self._apply_session(fresh)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        _history_clear()
        self._refresh_sidebar()
        self._set_status("已开始新聊天（这个奶龙有独立的大脑）")
        return True
