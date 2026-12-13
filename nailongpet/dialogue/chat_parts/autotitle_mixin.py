from PyQt5.QtCore import QEventLoop, QTimer

from .. import ai_config
from ..ai_client import ChatClient
from .common import (_clean_title, _new_session_dict, _sessions_save, _history_clear)


class AutoTitleMixin:

    def _make_memo(self, texts):
        if not texts:
            return None
        cfg = dict(self._cfg)
        cfg["persona_prompt"] = ""
        cfg["persona_enabled"] = False
        cfg["max_tokens"] = 2400
        cfg["web_search"] = False
        client = ChatClient(cfg, [],
            "把下面的对话进展压缩成一段不超过1600字的前情纪要，"
            "保留：聊过的话题、关键结论、用户提过的个人事实"
            "（名字/偏好/约定）。只输出纪要本身：\n\n"
            + "\n".join(texts[-40:]))
        self._memo_client = client
        result = []
        loop = QEventLoop()
        client.sig_done.connect(
            lambda full: (result.append(full), loop.quit()))
        client.sig_failed.connect(
            lambda *_: (result.append(""), loop.quit()))
        QTimer.singleShot(30000, loop.quit)
        client.start()
        if not client.isRunning():
            return None
        loop.exec_()
        if result and result[0].strip():
            return result[0].strip()
        return None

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

    def _ensure_persona_label(self):
        if self._session is None or self._sessions_data is None:
            return
        pid = self._persona_id()
        label = ai_config.PERSONA_NAMES.get(pid, "经典奶龙")
        desc = ai_config.PERSONA_DESCS.get(pid, "")
        if (self._session.get("persona_label") != label
                or self._session.get("persona_desc") != desc):
            self._session["persona_label"] = label
            self._session["persona_desc"] = desc
            try:
                _sessions_save(self._sessions_data)
            except Exception:
                pass
            self._refresh_sidebar()
        return

    def _new_chat(self, confirm=True):
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("奶龙还在说话呢，等回复完成再开新聊天")
            return False
        self._session_sync()
        g = ai_config.load_config()
        pid = ai_config.persona_id_for(
            g.get("persona_id"), g.get("persona_prompt"))
        brain = {"persona_enabled": True,
                 "persona_id": pid,
                 "persona_prompt": ai_config.persona_prompt(pid),
                 "reasoning_effort": g.get("reasoning_effort", "none"),
                 "temperature": g.get("temperature", 0.8),
                 "max_tokens": g.get("max_tokens", 8192),
                 "history_limit": g.get("history_limit", 20),
                 "web_search": g.get("web_search", True)}
        if confirm:
            dlg = self._open_brain_dialog(brain)
            dlg.exec_()
            if not dlg.config_changed:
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
