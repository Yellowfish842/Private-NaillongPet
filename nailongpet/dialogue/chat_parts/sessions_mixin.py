"""多会话 mixin：会话表读写、切换/删除/导出、侧栏联动、独立大脑合并。"""

from pathlib import Path

from PyQt5.QtCore import QUrl, QTimer
from PyQt5.QtGui import QDesktopServices

from .. import ai_config
from ..sessions_panel import SessionsSidebar
from .common import (_flatten_for_model, _history_clear, _history_save,
                     _new_session_dict, _plain_messages, _sessions_load,
                     _sessions_save)


class SessionsMixin(object):
    # ================= 对话历史（多会话）=================
    def _session_init(self):
        """载入会话表：恢复上次对话（含各自人设），或迁移/新建。"""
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

    # ================= 事件流联动（harness/session_log）=================
    def _clear_session_log(self, sid):
        """删会话 = 连事件流账本一起删（不留孤儿文件）。"""
        try:
            from ..harness import get_session_log
            get_session_log().clear(sid)
        except Exception:
            pass

    def _effective_persona(self):
        """当前生效人设：会话级优先，未设置则用全局配置。"""
        p = (self._session or {}).get("persona_prompt")
        if p is None:
            p = self._cfg.get("persona_prompt") or ""
        return p

    def _persona_enabled(self):
        """当前会话是否开启人设：会话 brain 优先，未设置回落全局。"""
        brain = (self._session or {}).get("brain") or {}
        v = brain.get("persona_enabled")
        if v is None:
            v = self._cfg.get("persona_enabled", True)
        return bool(v)

    def _apply_session(self, session):
        """把指定会话载入界面：消息、独立大脑、视图重置。"""
        self._session = session
        self._session_brain_of(session)      # 旧会话无 brain 时迁移（原地写回）
        self._history = []
        if self._cfg.get("remember", True):
            self._history = [dict(m) for m in (session.get("messages") or [])]
        self._cfg = self._effective_cfg()    # 会话大脑优先，缺省回落全局
        self._refresh_model_switcher()       # 模型/账号下拉跟随会话选择
        self._history_view_messages = []
        self._reply_history_indices.clear()
        self._reset_stream_pending()
        self._render_history()
        # 有专属人设但还没有标签时，让 AI 总结一个「傲娇奶龙」式标签
        self._ensure_persona_label()

    # ================= 会话独立大脑 =================
    def _session_brain_of(self, session):
        """取会话的大脑 dict；旧会话（无 brain 字段）自动迁移并原地写回。

        旧语义 persona_prompt=None 表示"继承全局"；迁移时快照全局现值，
        从此人设完全归会话所有（全局改动不再影响已有奶龙）。
        persona_prompt 镜像字段同步维护（persona_label/侧栏沿用）。
        """
        brain = dict(session.get("brain") or {})
        if "persona_prompt" not in brain:
            p = session.get("persona_prompt")
            if p is None:
                p = ai_config.load_config().get("persona_prompt") or ""
            brain["persona_prompt"] = p or ""
            session["brain"] = dict(brain)
        session["persona_prompt"] = brain.get("persona_prompt") or ""
        return brain

    def _effective_cfg(self):
        """全局配置 + 当前会话大脑合并（brain 里有的键优先）。

        连接层（Key/地址/模型）走会话级多账号：brain.account_id 命中账号库
        里的某个账号时，用该账号的 api_base/api_key/model 覆盖全局当前连接；
        brain.model 再单独覆盖模型（同一账号内切模型）。都不存在时回落到
        全局当前连接（= 默认账号 / 老配置的单 Key），行为与旧版一致。
        """
        cfg = ai_config.load_config()
        brain = (self._session or {}).get("brain") or {}
        for k in ("persona_enabled", "persona_prompt", "temperature",
                  "max_tokens", "history_limit", "web_search"):
            v = brain.get(k)
            if v is not None:
                cfg[k] = v
        # 会话级账号：命中则把该账号的连接层盖到顶层三键
        acc_id = str(brain.get("account_id") or "").strip()
        if acc_id:
            acct = ai_config.get_account(cfg, acc_id)
            if acct is not None:
                ai_config.apply_account(cfg, acct)
        # 会话级模型覆盖（账号内切模型 / 无账号时直接选模型都走这里）
        model = str(brain.get("model") or "").strip()
        if model:
            cfg["model"] = model
        return cfg

    # ================= 会话表落盘（防抖） =================
    # 切换/删除/发消息都会改会话表：全量 json.dump+写盘在会话多时
    # 是同步大头（MB 级文件、一次点击触发 2~3 次全量写）。改为标脏 +
    # 300ms 合并落盘；关窗（closeEvent）与退出前强制 flush，不丢数据。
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
        """把当前消息刷回会话表（remember=False 时只记元数据）。

        updated 只在消息内容真的变化时刷新（条数 + 末条摘要指纹）：
        点开/切换对话不会把「最后活动时间」顶成打开时刻。
        """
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
        """删除/替换消息后作废前情纪要。

        memo.covers 是按"条数"计的覆盖位（compaction 从 covers 之后
        才开始拼历史）：删除会让中段/头部消息平移，covers 随之错位，
        被错过的消息既不进模型上下文、也进不了下次摘要——永久失联
        （KNOWN_ISSUES #27）。清空的代价只是超预算时重新摘一次。
        """
        if self._session is not None and self._session.get("memo"):
            self._session["memo"] = None

    def _session_fingerprint(self):
        """消息内容指纹：「条数|末条内容前 80 字」。

        必须是纯字符串：tuple 经 JSON 落盘再读回会变 list，
        `tuple != list` 恒为真，导致每次点开对话都把时间刷成打开时刻。
        """
        if not self._history:
            return "0|"
        last = self._history[-1]
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", "")
        return "%d|%s" % (len(self._history), str(content)[:80])

    def _switch_session(self, sid):
        """切换到指定会话（当前消息先刷回）。流式进行中禁止切换。"""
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
        # 保持 chat_history.json 快照与当前会话一致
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
        """设置会话名（侧栏行内编辑入口；name 空 = 恢复自动命名）。"""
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
        # 确认改在侧栏按钮上做两段式点击（本项目真机弹窗不可靠）；
        # 这里直接删除并给出反馈。
        self._delete_session_direct(sid)

    # 方案九 9.4：会话导出 Markdown ------------------------------------------------
    def _export_session_md(self, sid):
        """把会话导出成可读的 .md 文件；返回路径（失败抛 OSError）。

        格式：# 标题 + 引言（时间/人设）+ 逐条 **用户**/**奶龙** 对话；
        回答的引用来源列表（气泡 sources）一并附在对应回答后。
        """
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
            if isinstance(c, list):        # vision 消息：只取文字部分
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
                        try:               # n=回答里 [n] 引用的全局序号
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
        # 同名追加序号，避免覆盖上次导出
        k = 1
        while path.exists():
            k += 1
            path = downloads / ("奶龙对话-%s-%s-%d.md" % (
                safe or "未命名", _time.strftime("%Y%m%d"), k))
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def _sidebar_export(self, sid):
        """侧栏「⤓ 导出」：写 Markdown 文件并打开所在目录。"""
        try:
            path = self._export_session_md(sid)
        except OSError as e:
            self._set_status("导出失败：%s" % e)
            return
        self._set_status("已导出：%s" % path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _delete_session_direct(self, sid):
        """删除会话（无确认框；删除当前会话时自动切到最近的一个）。"""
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
        # 删除后必须重建侧栏列表：被删卡片要消失、当前会话圆点要挪位
        # （此前非当前会话删完列表不刷新，卡片要等下一次切换才消失）
        self._refresh_sidebar()
        self._set_status("已删除「%s」" % name)

    def _refresh_sidebar(self):
        """按创建时间正序刷侧栏列表（稳定排序，不随点击/更新改变）。"""
        if self._sidebar is None or self._sessions_data is None:
            return
        sessions = sorted(self._sessions_data.get("sessions", []),
                          key=lambda s: s.get("created") or 0)
        self._sidebar.refresh(
            sessions, active_id=(self._session or {}).get("id"))

    def _sidebar_resized(self):
        """侧栏展开/收起时同步窗口宽度（保证右侧工具行不被挤压）。"""
        expanded = self._sidebar.is_expanded()
        self._sidebar.setFixedWidth(
            SessionsSidebar.WIDTH_EXPANDED if expanded
            else SessionsSidebar.WIDTH_COLLAPSED)
        if expanded:
            # 展开需要更宽的窗口：不足则加宽，且不低于舒适宽度
            self.resize(max(720, self.width() + SessionsSidebar.WIDTH_EXPANDED
                            - SessionsSidebar.WIDTH_COLLAPSED),
                        self.height())
        else:
            # 2026-12-11：收起侧栏不再把窗口缩回旧版小窗，下限与
            # ChatWindow.setMinimumSize(720, 560) 对齐。
            self.resize(max(720, self.width()
                            - (SessionsSidebar.WIDTH_EXPANDED
                               - SessionsSidebar.WIDTH_COLLAPSED)),
                        self.height())

    def _sidebar_new(self):
        self._new_chat(confirm=True)     # 新建先进入「这个奶龙的大脑」
        self._refresh_sidebar()

    def _sidebar_switch(self, sid):
        # `_switch_session` 内部已刷侧栏，这里不再重复刷新
        # （每次切换重建两遍全部会话卡是可见卡顿的一部分）
        self._switch_session(sid)

    def _sidebar_rename(self, sid, name):
        self._rename_session_with(sid, name)
        self._refresh_sidebar()
