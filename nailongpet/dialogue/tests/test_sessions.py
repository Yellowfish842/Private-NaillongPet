"""对话历史（多会话）测试：迁移、切换、独立人设、AI 标题、面板。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest nailongpet.dialogue.tests.test_sessions -v
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import ChatWindow

FAKE_CFG = {"remember": True, "persona_prompt": "你是奶龙",
            "history_limit": 20, "api_key": "sk-test"}


class SessionsTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cls._orig = (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
                     ai_config.load_config)
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"
        ai_config.load_config = lambda: dict(FAKE_CFG)

    @classmethod
    def tearDownClass(cls):
        (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
         ai_config.load_config) = cls._orig

    def setUp(self):
        cw._history_clear()
        if cw._SESSIONS_PATH.exists():
            cw._SESSIONS_PATH.unlink()
        if cw._SESSIONS_DIR.exists():
            import shutil
            shutil.rmtree(cw._SESSIONS_DIR, ignore_errors=True)

    def tearDown(self):
        cw._history_clear()

    def _win(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        return win


class MigrationTests(SessionsTestBase):
    def test_chat_history_migrates_to_session(self):
        cw._HISTORY_PATH.write_text(json.dumps(
            [{"role": "user", "content": "你好"},
             {"role": "assistant", "content": "嗨！"}], ensure_ascii=False),
            encoding="utf-8")
        data = cw._sessions_load()
        self.assertEqual(len(data["sessions"]), 1)
        s = data["sessions"][0]
        self.assertEqual(s["title"], "历史对话")
        self.assertEqual(len(s["messages"]), 2)
        self.assertEqual(data["active_id"], s["id"])

    def test_archive_files_imported(self):
        cw._SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        (cw._SESSIONS_DIR / "chat-20261120-100000.json").write_text(
            json.dumps([{"role": "user", "content": "旧档内容"}],
                       ensure_ascii=False), encoding="utf-8")
        data = cw._sessions_load()
        titles = [s["title"] for s in data["sessions"]]
        self.assertTrue(any("存档对话" in t for t in titles), titles)
        archived = next(s for s in data["sessions"]
                        if "存档对话" in s["title"])
        self.assertEqual(archived["messages"][0]["content"], "旧档内容")

    def test_empty_starts_fresh_session(self):
        data = cw._sessions_load()
        self.assertEqual(len(data["sessions"]), 1)
        self.assertEqual(data["sessions"][0]["messages"], [])


class SessionLifecycleTests(SessionsTestBase):
    def test_new_chat_archives_current_and_starts_fresh(self):
        win = self._win()
        win._history = [{"role": "user", "content": "问题一"},
                        {"role": "assistant", "content": "答一"}]
        win._session_sync()
        self.assertTrue(win._new_chat(confirm=False))
        self.assertEqual(win._history, [])
        sessions = win._sessions_data["sessions"]
        self.assertEqual(len(sessions), 2)
        old = next(s for s in sessions if s["messages"])
        self.assertEqual(old["messages"][0]["content"], "问题一")
        win.close()

    def test_switch_restores_messages_and_persona(self):
        win = self._win()
        # 模拟旧格式会话（无 brain）：人设在旧字段上
        win._session["persona_prompt"] = "你是数学老师"
        win._session.pop("brain", None)
        win._history = [{"role": "user", "content": "什么是质数"}]
        win._session_sync()
        self.assertTrue(win._new_chat(confirm=False))
        # 新会话默认大脑：无角色扮演的基础奶龙（人设空）
        self.assertEqual(win._cfg["persona_prompt"], "")
        other = win._sessions_data["sessions"][-1]
        self.assertTrue(win._switch_session(other["id"]))
        self.assertEqual([m["content"] for m in win._history], ["什么是质数"])
        self.assertEqual(win._cfg["persona_prompt"], "你是数学老师")
        self.assertEqual(win._sessions_data["active_id"], other["id"])
        win.close()

    def test_rename_marks_manual_and_blocks_auto_title(self):
        win = self._win()
        win._history = [{"role": "user", "content": "聊微积分"}]
        win._session_sync()
        sid = win._session["id"]
        win._rename_session_with(sid, "微积分入门")   # 绕开输入框的直写入口
        self.assertEqual(win._session["title"], "微积分入门")
        self.assertEqual(win._session["title_set_by"], "user")
        win._on_title_done("不该覆盖的标题")
        self.assertEqual(win._session["title"], "微积分入门")
        win.close()

    def test_auto_title_fallback_on_failure(self):
        win = self._win()
        win._history = [{"role": "user", "content": "帮我规划三日游行程安排和预算"},
                        {"role": "assistant", "content": "好的"}]
        win._session_sync()
        win._on_title_failed()
        self.assertEqual(win._session["title"], "帮我规划三日游行程安排和预算"[:12])
        win.close()

    def test_delete_active_switches_to_latest(self):
        win = self._win()
        win._session_sync()
        first_id = win._session["id"]
        win._new_chat(confirm=False)
        second_id = win._session["id"]
        win._delete_session_direct(second_id)   # 绕开确认框的直删入口
        self.assertEqual(win._session["id"], first_id)
        self.assertEqual(win._sessions_data["active_id"], first_id)
        win.close()

    def test_delete_last_pair_resets_session_blank(self):
        """删光最后一组消息：会话重置为空白（人设/设置/标题全清）。"""
        win = self._win()
        win._session["brain"] = {"persona_prompt": "你是星尘小猫侦探",
                                 "temperature": 0.4, "max_tokens": 512,
                                 "serious_mode": True}
        win._session["persona_prompt"] = "你是星尘小猫侦探"
        win._session["title"] = "侦探问答"
        win._session["persona_label"] = "侦探奶龙"
        win._history = [{"role": "user", "content": "案件线索"},
                        {"role": "assistant", "content": "让我想想"}]
        win._render_history()
        old_id = win._session["id"]
        asst = next(m for m in win._history_view_messages if m.get("id"))
        win._delete_reply_pair(asst["id"])
        self.assertEqual(win._history, [])
        self.assertNotEqual(win._session["id"], old_id)   # 换成全新会话
        brain = win._session["brain"]
        self.assertEqual(brain.get("persona_prompt"), "")  # 人设清空
        self.assertIsNone(brain.get("serious_mode"))       # 设置回落全局
        self.assertIsNone(brain.get("temperature"))
        self.assertEqual(win._session["title"], "")
        # 旧标签清掉后由 _ensure_persona_label 赋默认「经典奶龙」
        self.assertEqual(win._session["persona_label"], "经典奶龙")
        self.assertEqual(win._session["messages"], [])
        self.assertEqual(win._cfg["persona_prompt"], "")   # 生效配置同步
        # 页面只剩通用问候语，不再带旧人设名字
        self.assertEqual(len(win._history_view_messages), 1)
        greeting = win._history_view_messages[0]["text"]
        self.assertNotIn("星尘", greeting)
        self.assertIn("有什么想聊的", greeting)
        # 侧栏只剩这一个新会话
        sessions = win._sessions_data["sessions"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["id"], win._session["id"])
        win.close()

    def test_delete_pair_keeps_session_when_history_remains(self):
        """还有剩余消息时不重置会话：人设、标题原样保留。"""
        win = self._win()
        win._session["brain"] = {"persona_prompt": "你是数学老师"}
        win._session["persona_prompt"] = "你是数学老师"
        win._history = [
            {"role": "user", "content": "一加一"},
            {"role": "assistant", "content": "等于二"},
            {"role": "user", "content": "二加二"},
            {"role": "assistant", "content": "等于四"}]
        win._render_history()
        sid = win._session["id"]
        asst = next(m for m in win._history_view_messages
                    if m.get("id") and m["text"] == "等于二")
        win._delete_reply_pair(asst["id"])
        self.assertEqual(win._session["id"], sid)          # 会话保留
        self.assertEqual(len(win._history), 2)
        self.assertEqual(win._session["brain"]["persona_prompt"],
                         "你是数学老师")
        win.close()

    def test_delete_last_session_leaves_blank_page(self):
        """删除最后一个会话：自动接位的新会话是干净空白页。"""
        win = self._win()
        win._session["brain"] = {"persona_prompt": "你是星尘",
                                 "serious_mode": True}
        win._session["persona_prompt"] = "你是星尘"
        win._session["title"] = "侦探问答"
        win._history = [{"role": "user", "content": "你好"}]
        win._session_sync()
        old_id = win._session["id"]
        win._delete_session_direct(old_id)
        self.assertNotEqual(win._session["id"], old_id)
        self.assertEqual(win._history, [])
        self.assertEqual(win._session["brain"], {"persona_prompt": ""})
        self.assertEqual(win._session["title"], "")
        self.assertEqual(len(win._sessions_data["sessions"]), 1)
        self.assertEqual(win._sessions_data["active_id"],
                         win._session["id"])
        win.close()

    def test_greeting_uses_session_persona_and_respects_toggle(self):
        """问候语读会话级生效人设；人设开关关闭时用通用问候。"""
        win = self._win()
        win._session["brain"] = {"persona_prompt": "你是星尘",
                                 "persona_enabled": True}
        win._session["persona_prompt"] = "你是星尘"
        self.assertIn("星尘", win._greeting_text())
        win._session["brain"]["persona_enabled"] = False
        self.assertNotIn("星尘", win._greeting_text())
        self.assertIn("有什么想聊的", win._greeting_text())
        win.close()


class TitleHelperTests(SessionsTestBase):
    def test_clean_title(self):
        self.assertEqual(cw._clean_title('“微积分入门指南”。'), "微积分入门指南")
        self.assertEqual(cw._clean_title("标题：函数与极限"), "函数与极限")
        self.assertEqual(cw._clean_title("## 一道好题"), "一道好题")
        self.assertEqual(cw._clean_title("很长" * 12), "很长" * 10)  # 截断 20 字


class LabelHelperTests(SessionsTestBase):
    """AI 人设标签（傲娇奶龙）：生成写回、竞态防串、失败兜底。"""

    def test_label_done_appends_suffix_and_persists(self):
        win = self._win()
        win._session["persona_prompt"] = "你是一只很傲娇的奶龙"
        sid = win._session["id"]
        win._on_label_done(sid, "「傲娇」。")
        self.assertEqual(win._session["persona_label"], "傲娇奶龙")
        data = json.loads(cw._SESSIONS_PATH.read_text(encoding="utf-8"))
        saved = next(s for s in data["sessions"] if s["id"] == sid)
        self.assertEqual(saved["persona_label"], "傲娇奶龙")
        win.close()

    def test_label_done_keeps_complete_label(self):
        win = self._win()
        win._session["persona_prompt"] = "你是数学老师"
        win._on_label_done(win._session["id"], "学霸奶龙")
        self.assertEqual(win._session["persona_label"], "学霸奶龙")
        win.close()

    def test_label_done_ignores_other_session(self):
        """AI 返回时用户已切走：标签只写回原会话，不污染当前会话。"""
        win = self._win()
        sid = win._session["id"]
        win._on_label_done("s-other", "傲娇奶龙")
        # 当前会话是默认人设，只有自己的「经典奶龙」，绝不会被写入
        # 其他会话的「傲娇奶龙」
        self.assertEqual(win._session["persona_label"], "经典奶龙")
        win.close()

    def test_label_failed_fallback(self):
        win = self._win()
        win._session["persona_prompt"] = "羞涩内向，说话小声\n喜欢数学"
        win._on_label_failed(win._session["id"])
        self.assertEqual(win._session["persona_label"], "羞涩奶龙")
        win.close()

    def test_ensure_defaults_to_classic_label(self):
        """空人设（默认基础奶龙）直接给「经典奶龙」标签，不发 AI 请求。"""
        win = self._win()
        self.assertEqual(win._session.get("persona_prompt") or "", "")
        win._ensure_persona_label()
        self.assertIsNone(win._label_client)          # 不发起请求
        self.assertEqual(win._session["persona_label"], "经典奶龙")
        saved = json.loads(cw._SESSIONS_PATH.read_text(encoding="utf-8"))
        saved_s = next(s for s in saved["sessions"]
                       if s["id"] == win._session["id"])
        self.assertEqual(saved_s["persona_label"], "经典奶龙")   # 已落盘
        win.close()


class _FakeBrainDialog:
    """BrainDialog 替身：记录调用，可配置保存/取消。"""

    instances = []

    def __init__(self, parent=None, session_brain=None, persona_locked=False):
        self.parent = parent
        self.session_brain = session_brain
        self.persona_locked = persona_locked
        self.exec_called = False
        self.config_changed = False
        _FakeBrainDialog.instances.append(self)

    def exec_(self):
        self.exec_called = True
        cls = type(self)
        if getattr(cls, "save_on_exec", False) and self.session_brain is not None:
            self.session_brain["persona_prompt"] = cls.save_persona
            self.config_changed = True
        return 1 if self.config_changed else 0


class BrainTests(SessionsTestBase):
    """会话独立大脑：迁移、合并生效、新建弹大脑。"""

    def setUp(self):
        super().setUp()
        _FakeBrainDialog.instances = []
        _FakeBrainDialog.save_on_exec = False
        _FakeBrainDialog.save_persona = ""

    def test_brain_migration_from_legacy_session(self):
        """旧会话（无 brain、persona_prompt=None）→ 迁移快照全局人设。"""
        win = self._win()
        legacy = {"id": "s-old", "title": "历史对话",
                  "persona_prompt": None, "messages": []}
        brain = win._session_brain_of(legacy)
        self.assertEqual(brain["persona_prompt"], "你是奶龙")  # FAKE_CFG 全局
        self.assertEqual(legacy["brain"]["persona_prompt"], "你是奶龙")
        self.assertEqual(legacy["persona_prompt"], "你是奶龙")  # 镜像同步
        win.close()

    def test_effective_cfg_brain_wins(self):
        """brain 有值的键覆盖全局，缺省键回落全局。"""
        win = self._win()
        win._session["brain"] = {"persona_prompt": "傲娇奶龙", "temperature": 0.3}
        cfg = win._effective_cfg()
        self.assertEqual(cfg["persona_prompt"], "傲娇奶龙")
        self.assertEqual(cfg["temperature"], 0.3)
        self.assertEqual(cfg.get("max_tokens", 1024), 1024)  # 缺省回落全局
        self.assertEqual(cfg["api_key"], "sk-test")          # 连接层始终全局
        win.close()

    def test_new_chat_direct_uses_default_brain(self):
        """confirm=False 直接创建：brain 人设为空（无角色扮演默认）。"""
        win = self._win()
        self.assertTrue(win._new_chat(confirm=False))
        brain = win._session["brain"]
        self.assertEqual(brain["persona_prompt"], "")
        self.assertEqual(win._cfg["persona_prompt"], "")
        win.close()

    def test_new_chat_dialog_save_creates(self):
        """confirm=True：大脑对话框保存后按 brain 创建新会话。"""
        win = self._win()
        win._brain_dialog_cls = _FakeBrainDialog
        _FakeBrainDialog.save_on_exec = True
        _FakeBrainDialog.save_persona = "学霸奶龙"
        self.assertTrue(win._new_chat(confirm=True))
        dlg = _FakeBrainDialog.instances[-1]
        self.assertTrue(dlg.exec_called)
        self.assertIsNotNone(dlg.session_brain)       # 会话模式（dict）
        self.assertEqual(win._session["brain"]["persona_prompt"], "学霸奶龙")
        self.assertEqual(win._session["persona_prompt"], "学霸奶龙")
        self.assertEqual(win._cfg["persona_prompt"], "学霸奶龙")
        win.close()

    def test_new_chat_dialog_cancel_aborts(self):
        """confirm=True：大脑对话框取消 → 不创建新会话。"""
        win = self._win()
        before_id = win._session["id"]
        n = len(win._sessions_data["sessions"])
        win._brain_dialog_cls = _FakeBrainDialog
        self.assertFalse(win._new_chat(confirm=True))
        self.assertEqual(win._session["id"], before_id)
        self.assertEqual(len(win._sessions_data["sessions"]), n)
        win.close()

    def test_new_chat_persona_editable(self):
        """新建对话：大脑对话框 persona_locked=False（创建时可填人设）。"""
        win = self._win()
        win._brain_dialog_cls = _FakeBrainDialog
        _FakeBrainDialog.save_on_exec = True
        _FakeBrainDialog.save_persona = "学霸奶龙"
        win._new_chat(confirm=True)
        dlg = _FakeBrainDialog.instances[-1]
        self.assertFalse(dlg.persona_locked)
        win.close()

    def test_open_brain_locks_persona(self):
        """已创建对话：open_brain 传 persona_locked=True（人设只读）。"""
        win = self._win()
        win._brain_dialog_cls = _FakeBrainDialog
        win.open_brain()
        dlg = _FakeBrainDialog.instances[-1]
        self.assertIsNotNone(dlg.session_brain)
        self.assertTrue(dlg.persona_locked)
        win.close()

    def test_brain_param_change_keeps_label(self):
        """只调参数（人设锁定不变）：不改 persona_label、不重总结。"""
        win = self._win()
        win._brain_dialog_cls = _FakeBrainDialog
        win._session["persona_label"] = "傲娇奶龙"

        class _ParamDlg(_FakeBrainDialog):
            def exec_(self):
                self.exec_called = True
                if self.session_brain is not None:
                    self.session_brain["max_tokens"] = 2048
                    self.config_changed = True
                return 1

        win._brain_dialog_cls = _ParamDlg
        win.open_brain()
        self.assertEqual(win._session["brain"]["max_tokens"], 2048)
        self.assertEqual(win._session["persona_label"], "傲娇奶龙")
        win.close()


class PanelTests(SessionsTestBase):
    def _sidebar(self, win):
        from nailongpet.dialogue.sessions_panel import SessionsSidebar
        sb = SessionsSidebar(None, win)
        return sb

    def test_sidebar_lists_and_switches(self):
        win = self._win()
        sb = self._sidebar(win)
        self.assertFalse(sb.is_expanded())          # 默认收起（窄条）
        sb.refresh(
            [{"id": "a", "title": "", "messages": [1, 2],
              "updated": 1730000000, "persona_prompt": None},
             {"id": "b", "title": "微积分", "messages": [],
              "updated": 1730000100, "persona_prompt": "你是数学老师",
              "persona_label": "傲娇奶龙"}],
            active_id="a")
        self.assertEqual(sb._list.count(), 2)
        from PyQt5.QtWidgets import QLabel
        first = sb._list.itemWidget(sb._list.item(0))
        labels = [lb.text() for lb in first.findChildren(QLabel)]
        self.assertTrue(any("●" in t for t in labels), labels)   # 当前高亮
        # 人设标签以独立胶囊展示（AI 总结的「XX奶龙」）
        second = sb._list.itemWidget(sb._list.item(1))
        labels2 = [lb.text() for lb in second.findChildren(QLabel)]
        self.assertTrue(any("傲娇奶龙" in t for t in labels2), labels2)
        self.assertFalse(any("专属人设" in t for t in labels2), labels2)
        # 未命名标题显示占位名
        self.assertTrue(any("未命名对话" in t for t in labels), labels)
        # 单击列表项 -> 回调宿主切换
        sb._on_item_clicked(sb._list.item(1))
        self.assertEqual(sb._active_id, "a")        # 宿主切换前不改自身状态
        win.close()

    def test_sidebar_expand_collapse(self):
        win = self._win()
        sb = self._sidebar(win)
        sb.set_expanded_on()
        self.assertTrue(sb.is_expanded())
        sb.set_expanded_off()
        self.assertFalse(sb.is_expanded())
        win.close()

    def test_sidebar_order_by_created_stable(self):
        """侧栏按创建时间正序且稳定：点击旧会话（updated 变新）不改变顺序。"""
        win = self._win()
        a = cw._new_session_dict(title="甲")
        b = cw._new_session_dict(title="乙")
        c = cw._new_session_dict(title="丙")
        a["created"], b["created"], c["created"] = 300.0, 200.0, 100.0
        a["updated"], b["updated"], c["updated"] = 300.0, 200.0, 100.0
        win._sessions_data["sessions"] = [a, b, c]
        win._sessions_data["active_id"] = a["id"]
        # 模拟点击最旧的丙：updated 变成最新
        c["updated"] = 999.0
        win._refresh_sidebar()
        sb = win._sidebar
        widgets = [sb._list.itemWidget(sb._list.item(i))
                   for i in range(sb._list.count())]
        titles = [w._title_raw for w in widgets]
        self.assertEqual(titles, ["丙", "乙", "甲"])   # created 正序，稳定
        win.close()

    def test_inline_rename_via_item(self):
        """行内 ✏️：提交后回调宿主 _sidebar_rename（不弹输入框）。"""
        win = self._win()
        win._history = [{"role": "user", "content": "聊微积分"}]
        win._session_sync()
        sid = win._session["id"]
        sb = self._sidebar(win)
        sb.refresh([dict(win._session)], active_id=sid)
        item = sb._list.item(0)
        widget = sb._list.itemWidget(item)
        widget.start_edit()
        self.assertTrue(widget.editing)
        self.assertTrue(widget._edit.isVisible() or widget._edit.text() == "")
        widget._edit.setText("微积分入门")
        widget._commit()
        self.assertEqual(win._session["title"], "微积分入门")
        self.assertEqual(win._session["title_set_by"], "user")

    def test_delete_two_step_deferred_no_crash(self):
        """两段式删除：确认后删除经 0ms 定时器推迟出 clicked 槽。

        回归：删除会刷新整个侧栏列表（销毁发出 clicked 信号的按钮），
        在 clicked 槽内同步执行会 use-after-free 终止程序——所以第二击
        后会话**尚未**被删（延迟排程），由事件循环稍后执行。
        注意：这里不推进全局事件循环（processEvents 会把其他测试
        遗留在队列里的过期事件也派发掉，与被测行为无关），删除本身
        的正确性由 _delete_session_direct 的直测覆盖。
        """
        win = self._win()
        win._session_sync()
        sid = win._session["id"]
        sb = self._sidebar(win)
        sb.refresh([dict(win._session)], active_id=sid)
        widget = sb._list.itemWidget(sb._list.item(0))
        widget._on_delete_clicked()               # 第一击：进入待确认态
        self.assertTrue(widget._delete_armed)
        self.assertEqual(widget._btn_delete.text(), "确认?")
        widget._on_delete_clicked()               # 第二击：确认 → 排程删除
        self.assertFalse(widget._delete_armed)    # 已离开待确认态
        self.assertTrue(any(s["id"] == sid           # 事件循环前尚未删除
                            for s in win._sessions_data["sessions"]))
        # 直调宿主删除入口，验证删除链路本身（实际 deferred 目标一致）
        win._delete_session_direct(sid)
        self.assertFalse(any(s["id"] == sid
                             for s in win._sessions_data["sessions"]))
        self.assertFalse(win._session["id"] == sid)   # 当前会话已切走
        win.close()


if __name__ == "__main__":
    unittest.main()
