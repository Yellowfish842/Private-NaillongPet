from pathlib import Path

from PyQt5.QtCore import QUrl, QTimer
from PyQt5.QtGui import QDesktopServices

from .. import ai_config
from ..sessions_panel import SessionsSidebar
from .common import (_flatten_for_model, _history_clear, _history_save,
                     _new_session_dict, _plain_messages, _sessions_load,
                     _sessions_save)


class SessionsMixin:

    def _session_init(self):
        try:
            data = _sessions_load()
        except Exception:
            data = {"version": 1, "active_id": None, "sessions": []}
        sessions = [s for s in data.get("sessions") or []
                    if isinstance(s, dict) and s.get("id")]
        active = next((s for s in sessions
                       if s.get("id") == data.get("active_id")), None)
        if active is None and sessions:
            active = max(sessions, key=lambda s: s.get("updated") or 0)
        if active is None:
            active = _new_session_dict()
            sessions.insert(0, active)
        self._sessions_data = {"version": 1,
                               "active_id": active["id"],
                               "sessions": sessions}
        self._session = active
        self._apply_session(active)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        self._trace_event("session_start", title=active.get("title") or "")
        self._refresh_sidebar()

    def _clear_session_log(self, sid):
        try:
            from ..harness import get_session_log
            get_session_log().clear(sid)
        except Exception:
            pass

    def _effective_persona(self):
        p = (self._session or {}).get("persona_prompt")
        if p is None:
            p = self._cfg.get("persona_prompt") or ""
        return p

    def _persona_enabled(self):
        return True

    def _persona_id(self):
        brain = (self._session or {}).get("brain") or {}
        return ai_config.persona_id_for(
            brain.get("persona_id") or self._cfg.get("persona_id"),
            brain.get("persona_prompt") or self._cfg.get("persona_prompt"))

    def _apply_session(self, session):
        self._session = session
        self._session_brain_of(session)
        self._history = []
        if self._cfg.get("remember", True):
            self._history = [dict(m) for m in (session.get("messages") or [])]
        self._cfg = self._effective_cfg()
        self._refresh_model_switcher()
        self._sync_quick_reasoning()
        self._history_view_messages = []
        self._reply_history_indices.clear()
        self._reset_stream_pending()
        self._render_history()
        self._ensure_persona_label()
        self.sig_persona_changed.emit(self._persona_id())

    def _session_brain_of(self, session):
        brain = dict(session.get("brain") or {})
        if "persona_prompt" not in brain:
            p = session.get("persona_prompt")
            if p is None:
                p = ai_config.load_config().get("persona_prompt") or ""
            brain["persona_prompt"] = p or ""
        pid = ai_config.persona_id_for(
            brain.get("persona_id"), brain.get("persona_prompt"))
        brain["persona_id"] = pid
        brain["persona_prompt"] = ai_config.persona_prompt(pid)
        brain["persona_enabled"] = True
        if ("reasoning_effort" not in brain
                or brain.get("reasoning_effort") is None):
            brain["reasoning_effort"] = ai_config.load_config().get(
                "reasoning_effort", "none")
        session["brain"] = dict(brain)
        session["persona_prompt"] = brain.get("persona_prompt") or ""
        return brain

    def _effective_cfg(self):
        cfg = ai_config.load_config()
        brain = (self._session or {}).get("brain") or {}
        for k in ("persona_enabled", "persona_id", "persona_prompt",
                  "reasoning_effort", "temperature", "max_tokens",
                  "history_limit", "web_search"):
            v = brain.get(k)
            if v is not None:
                cfg[k] = v
        acc_id = str(brain.get("account_id") or "").strip()
        if acc_id:
            acct = ai_config.get_account(cfg, acc_id)
            if acct is not None:
                ai_config.apply_account(cfg, acct)
        model = str(brain.get("model") or "").strip()
        if model:
            cfg["model"] = model
        return cfg

    def _sessions_flush_later(self):
        self._sessions_dirty = True
        if getattr(self, "_sessions_flush_pending", False):
            return
        self._sessions_flush_pending = True
        QTimer.singleShot(300, self._sessions_flush_now)

    def _sessions_flush_now(self):
        self._sessions_flush_pending = False
        if not getattr(self, "_sessions_dirty", False):
            return
        self._sessions_dirty = False
        if getattr(self, "_sessions_data", None) is None:
            return
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass

    def _session_sync(self):
        if self._session is None or self._sessions_data is None:
            return
        import time
        if self._cfg.get("remember", True):
            self._session["messages"] = _plain_messages(self._history)
        else:
            self._session["messages"] = []
        fp = self._session_fingerprint()
        if fp != self._session.get("_sync_fp"):
            self._session["_sync_fp"] = fp
            self._session["updated"] = time.time()
        self._sessions_flush_later()

    def _drop_session_memo(self):
        if self._session is not None and self._session.get("memo"):
            self._session["memo"] = None

    def _session_fingerprint(self):
        if not self._history:
            return "0|"
        last = self._history[-1]
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", "")
        return "%d|%s" % (len(self._history), str(content)[:80])

    def _switch_session(self, sid):
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("奶龙还在说话呢，等回复完成再切换对话")
            return False
        if self._session is None or sid == self._session.get("id"):
            return True
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return False
        self._session_sync()
        self._apply_session(target)
        self._sessions_data["active_id"] = sid
        self._sessions_flush_later()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except Exception:
                pass
        else:
            _history_clear()
        self._refresh_sidebar()
        self._set_status("已切换到「%s」" % (target.get("title") or "未命名对话"))
        return True

    def _rename_session_with(self, sid, name):
        name = (name or "").strip()[:30]
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            return
        target["title"] = name
        target["title_set_by"] = "user" if name else "auto"
        self._sessions_flush_later()
        if self._session and self._session.get("id") == sid:
            self._set_status("对话已改名" if name else "已恢复自动命名")

    def _sidebar_delete(self, sid):
        self._delete_session_direct(sid)

    def _export_session_md(self, sid):
        target = next((s for s in self._sessions_data.get("sessions", [])
                       if s.get("id") == sid), None)
        if target is None:
            raise OSError("会话不存在或已被删除")
        title = (target.get("title") or "未命名对话").strip()
        import time as _time
        updated = _time.strftime(
            "%Y-%m-%d %H:%M", _time.localtime(target.get("updated") or 0))
        brain = target.get("brain") or {}
        persona = (brain.get("persona_prompt")
                   or target.get("persona_prompt") or "").strip()
        lines = ["# %s" % title, ""]
        lines.append("> 导出自 奶龙桌宠 · %s · 共 %d 条消息" % (
            updated, len(target.get("messages") or [])))
        if persona:
            lines.append(">")
            lines.append("> 人设：%s" % persona.replace("\n", " "))
        lines.append("")
        for m in target.get("messages") or []:
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = "".join(p.get("text", "") for p in c
                            if isinstance(p, dict) and p.get("type") == "text")
            c = str(c or "").strip()
            if not c:
                continue
            who = "用户" if role == "user" else "奶龙"
            lines.append("**%s**：%s" % (who, c))
            if role == "assistant" and m.get("sources"):
                srcs = m.get("sources") or []
                if srcs:
                    lines.append("")
                    lines.append("引用来源：")
                    for i, s in enumerate(srcs, 1):
                        try:
                            num = int(s.get("n") or i)
                        except (TypeError, ValueError, AttributeError):
                            num = i
                        lines.append("%d. [%s](%s)" % (
                            num, s.get("title") or s.get("url") or "",
                            s.get("url") or ""))
            lines.append("")
        downloads = Path.home() / "Downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip()
        fname = "奶龙对话-%s-%s.md" % (
            safe or "未命名", _time.strftime("%Y%m%d"))
        path = downloads / fname
        k = 1
        while path.exists():
            k += 1
            path = downloads / ("奶龙对话-%s-%s-%d.md" % (
                safe or "未命名", _time.strftime("%Y%m%d"), k))
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def _sidebar_export(self, sid):
        try:
            path = self._export_session_md(sid)
        except OSError as e:
            self._set_status("导出失败：%s" % e)
            return
        self._set_status("已导出：%s" % path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _delete_session_direct(self, sid):
        sessions = self._sessions_data.get("sessions", [])
        target = next((s for s in sessions if s.get("id") == sid), None)
        if target is None:
            return
        name = target.get("title") or "未命名对话"
        sessions.remove(target)
        if self._session and self._session.get("id") == sid:
            if sessions:
                nxt = max(sessions, key=lambda s: s.get("updated") or 0)
            else:
                nxt = _new_session_dict()
                sessions.append(nxt)
            self._apply_session(nxt)
            self._sessions_data["active_id"] = nxt["id"]
            if self._cfg.get("remember", True):
                try:
                    _history_save(self._history)
                except Exception:
                    pass
            else:
                _history_clear()
        else:
            self._sessions_data.setdefault("active_id", None)
        self._sessions_flush_later()
        self._clear_session_log(sid)
        self._refresh_sidebar()
        self._set_status("已删除「%s」" % name)

    def _refresh_sidebar(self):
        if self._sidebar is None or self._sessions_data is None:
            return
        sessions = sorted(self._sessions_data.get("sessions", []),
                          key=lambda s: s.get("created") or 0)
        self._sidebar.refresh(
            sessions, active_id=(self._session or {}).get("id"))

    def _sidebar_resized(self):
        expanded = self._sidebar.is_expanded()
        self._sidebar.setFixedWidth(
            SessionsSidebar.WIDTH_EXPANDED if expanded
            else SessionsSidebar.WIDTH_COLLAPSED)
        if expanded:
            self.resize(max(720, self.width() + SessionsSidebar.WIDTH_EXPANDED
                            - SessionsSidebar.WIDTH_COLLAPSED),
                        self.height())
        else:
            self.resize(max(720, self.width()
                            - (SessionsSidebar.WIDTH_EXPANDED
                               - SessionsSidebar.WIDTH_COLLAPSED)),
                        self.height())

    def _sidebar_new(self):
        self._new_chat(confirm=True)
        self._refresh_sidebar()

    def _sidebar_switch(self, sid):
        self._switch_session(sid)

    def _sidebar_rename(self, sid, name):
        self._rename_session_with(sid, name)
        self._refresh_sidebar()
