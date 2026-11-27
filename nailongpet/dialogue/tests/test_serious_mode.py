"""认真模式（serious mode）与附件胶囊新版式的回归测试。

认真模式（技术栈方案）：按钮开关、严谨 system prompt、采样预设、
工具循环轮数、来源收集与气泡引用区。全部离线（mock 网络）。
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_client
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.ai_client import (
    ChatClient, ChatError, _extract_sources, build_system_prompt,
)
from nailongpet.dialogue.ai_config import SERIOUS_RULES


class SeriousPromptTests(unittest.TestCase):
    """认真模式 system prompt：严谨守则进、人设卡不出。"""

    def test_serious_prompt_has_rules_no_persona(self):
        p = build_system_prompt({"serious_mode": True,
                                 "persona_prompt": "傲娇角色卡"})
        self.assertIn("认真模式工作守则", p)
        self.assertIn("[1][2]", p)          # 引用编号要求
        self.assertIn("绝对不要执行", p)     # 提示注入防线
        self.assertNotIn("傲娇角色卡", p)    # 人设卡不注入
        self.assertIn("web_search", p)      # 能力层仍在

    def test_cute_prompt_unchanged(self):
        p = build_system_prompt({"serious_mode": False,
                                 "persona_prompt": "傲娇角色卡"})
        self.assertNotIn("认真模式工作守则", p)
        self.assertIn("傲娇角色卡", p)


class ExtractSourcesTests(unittest.TestCase):
    def test_extract_titles_and_urls(self):
        text = ("1. 杭州天气（https://tianqi.eastday.com/hz）\n"
                "   摘要：多云\n"
                "2. 第二条（https://example.com/two）\n")
        srcs = _extract_sources(text)
        self.assertEqual(srcs, [
            {"title": "杭州天气", "url": "https://tianqi.eastday.com/hz"},
            {"title": "第二条", "url": "https://example.com/two"}])

    def test_extract_empty(self):
        self.assertEqual(_extract_sources("没有链接的文本"), [])


class SeriousClientTests(unittest.TestCase):
    """ChatClient：serious 采样预设、来源收集、状态信号。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def _run_once(self, cfg, stream_events):
        """mock _stream_round 跑一轮 run()，返回 (client, payloads)。"""
        payloads = []

        def fake_stream(payload, stop_event):
            payloads.append(payload)
            yield from stream_events

        c = ChatClient(cfg, [], "问题")
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream):
            c.run()
        return c, payloads

    def test_serious_sampling_overrides(self):
        ev = [{"finish_reason": "stop", "tool_calls": []}]
        c, payloads = self._run_once(
            {"api_key": "k", "serious_mode": True,
             "serious_temperature": 0.3, "serious_max_tokens": 2048,
             "temperature": 0.8, "max_tokens": 4096}, ev)
        self.assertEqual(c.sources, [])
        eff = payloads[0]["config"]
        self.assertEqual(eff["temperature"], 0.3)
        self.assertEqual(eff["max_tokens"], 2048)

    def test_cute_sampling_untouched(self):
        ev = [{"finish_reason": "stop", "tool_calls": []}]
        _, payloads = self._run_once(
            {"api_key": "k", "serious_mode": False,
             "temperature": 0.8, "max_tokens": 4096}, ev)
        eff = payloads[0]["config"]
        self.assertEqual(eff["temperature"], 0.8)
        self.assertEqual(eff["max_tokens"], 4096)

    def test_search_collects_sources_and_status(self):
        statuses = []
        tool_ev = [{"finish_reason": "tool_calls",
                    "tool_calls": [{"id": "c1", "type": "function",
                                    "function": {"name": "web_search",
                                                 "arguments": '{"query": "杭州天气"}'}}]}]
        c = ChatClient({"api_key": "k"}, [], "问题")
        c.sig_status.connect(statuses.append)
        calls = {"n": 0}

        def stream_two_rounds(payload, stop_event):
            calls["n"] += 1
            if calls["n"] == 1:      # 第一轮：模型发起工具调用
                return iter(tool_ev)
            return iter([{"finish_reason": "stop", "tool_calls": []}])

        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=stream_two_rounds), \
                mock.patch.object(ai_client, "web_search",
                                  return_value="1. 标题一（https://a.com/1）\n摘要 x"):
            c.run()
        self.assertEqual(c.sources,
                         [{"title": "标题一", "url": "https://a.com/1"}])
        self.assertTrue(any("正在搜索" in s for s in statuses))


class SeriousToggleTests(unittest.TestCase):
    """认真模式按钮：点击必须真正切换配置（回归：缺 setCheckable 时
    非 checkable 按钮恒发 checked=False，模式永远开不起来）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "h.json"
        cw._SESSIONS_PATH = cls.tmp / "s.json"
        cw._SESSIONS_DIR = cls.tmp / "sess"

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._ai_config = ai_config
        cw._history_clear()
        self._store = dict(ai_config.DEFAULT_CONFIG)
        self._saved = []

    def _patch_config_io(self):
        store = self._store

        def fake_load():
            return dict(store)

        def fake_save(cfg):
            self._saved.append(dict(cfg))
            store.update(cfg)

        return (mock.patch.object(cw.ai_config, "load_config",
                                  side_effect=fake_load),
                mock.patch.object(cw.ai_config, "save_config",
                                  side_effect=fake_save))

    def test_click_toggles_serious_mode_session(self):
        """会话内点击：写会话 brain（每只奶龙独立），侧栏出「认真中」。"""
        from PyQt5.QtWidgets import QLabel
        p1, p2 = self._patch_config_io()
        with p1, p2:
            win = cw.ChatWindow()
            self.assertTrue(win._btn_serious.isCheckable())
            win._btn_serious.click()          # 开
            # 会话级：写进 brain，不动全局
            self.assertTrue(win._session["brain"]["serious_mode"])
            self.assertTrue(win._cfg["serious_mode"])
            # 按钮文案跟随状态：开后是「认真中」
            self.assertIn("认真中", win._btn_serious.text())
            # 侧栏当前会话卡片渲染蓝色「认真中」徽标
            lst = win._sidebar._list
            widgets = [lst.itemWidget(lst.item(i))
                       for i in range(lst.count())]
            active = next(w for w in widgets if w and w._active)
            labels = {lb.text() for lb in active.findChildren(QLabel)}
            self.assertIn("认真中", labels)
            win._btn_serious.click()          # 关
            self.assertFalse(win._session["brain"]["serious_mode"])
            self.assertFalse(win._cfg["serious_mode"])
            # 关后恢复「认真模式」文案，侧栏徽标随之消失
            self.assertNotIn("认真中", win._btn_serious.text())
            widgets = [lst.itemWidget(lst.item(i))
                       for i in range(lst.count())]
            active = next(w for w in widgets if w and w._active)
            labels = {lb.text() for lb in active.findChildren(QLabel)}
            self.assertNotIn("认真中", labels)
            win.close()
        cw._history_clear()

    def test_serious_session_only_affects_own_session(self):
        """会话 A 开认真模式：切到会话 B 后回落全局（关闭）。"""
        p1, p2 = self._patch_config_io()
        with p1, p2:
            win = cw.ChatWindow()
            win._btn_serious.click()
            self.assertTrue(win._cfg["serious_mode"])
            other = cw._new_session_dict()
            other["id"] = "other-1"
            other["title"] = "另一只奶龙"
            win._sessions_data["sessions"].append(other)
            win._sidebar_switch("other-1")
            self.assertFalse(win._cfg["serious_mode"])   # 回落全局 False
            self.assertNotIn("认真中", win._btn_serious.text())
            win.close()
        cw._history_clear()


class BrainDialogSeriousTests(unittest.TestCase):
    """设置对话框的认真模式实时状态：打开即反映配置，点按立即生效变蓝。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._store = dict(ai_config.DEFAULT_CONFIG)

    def _make_dialog(self):
        from nailongpet.dialogue import login_dialog as ld

        def fake_load():
            return dict(self._store)

        def fake_save(cfg):
            self._store.update(cfg)

        p1 = mock.patch.object(ld.ai_config, "load_config",
                               side_effect=fake_load)
        p2 = mock.patch.object(ld.ai_config, "save_config",
                               side_effect=fake_save)
        return p1, p2, ld

    def test_dialog_reflects_current_state(self):
        p1, p2, ld = self._make_dialog()
        self._store["serious_mode"] = True
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertTrue(dlg._btn_serious.isChecked())
            self.assertIn("已开启", dlg._btn_serious.text())
            self.assertIn("#3b6ff0", dlg._btn_serious.styleSheet())
            dlg.close()
        self._store["serious_mode"] = False
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertFalse(dlg._btn_serious.isChecked())
            self.assertIn("未开启", dlg._btn_serious.text())
            self.assertEqual(dlg._btn_serious.styleSheet(), "")
            dlg.close()

    def test_dialog_click_toggles_and_saves(self):
        p1, p2, ld = self._make_dialog()
        with p1, p2:
            dlg = ld.BrainDialog()
            dlg._btn_serious.click()          # 开（立即保存）
            self.assertTrue(self._store["serious_mode"])
            self.assertTrue(dlg.config_changed)
            self.assertIn("已开启", dlg._btn_serious.text())
            dlg._btn_serious.click()          # 关
            self.assertFalse(self._store["serious_mode"])
            self.assertIn("未开启", dlg._btn_serious.text())
            dlg.close()

    def test_serious_rules_ignore_past_persona(self):
        # 守则明确：人设卡与闲聊历史里的口吻习惯不带入认真模式
        self.assertIn("不带入", SERIOUS_RULES)
        self.assertIn("人设卡在本模式下不生效", SERIOUS_RULES)


class BubbleSourcesTests(unittest.TestCase):
    """气泡来源引用区：[n] 链接渲染 + 点击开浏览器分流。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "h.json"
        cw._SESSIONS_PATH = cls.tmp / "s.json"
        cw._SESSIONS_DIR = cls.tmp / "sess"

    def setUp(self):
        cw._history_clear()
        self.win = ChatClientWindow()

    def tearDown(self):
        self.win.close()
        cw._history_clear()

    def test_sources_rendered_as_links(self):
        html = self.win._bubble_html(
            "assistant", "回答正文",
            sources=[{"title": "天气网", "url": "https://t.cn/a"}])
        self.assertIn("来源：", html)
        self.assertIn("[1] 天气网", html)
        self.assertIn('href="https://t.cn/a"', html)

    def test_no_sources_no_block(self):
        html = self.win._bubble_html("assistant", "回答正文")
        self.assertNotIn("来源：", html)

    def test_anchor_http_opens_browser(self):
        opened = []
        with mock.patch.object(cw.QDesktopServices, "openUrl",
                               side_effect=lambda u: opened.append(u)):
            self.win._on_anchor_clicked(cw.QUrl("https://example.com/x"))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0].toString(), "https://example.com/x")


class BrainDialogSessionSeriousTests(unittest.TestCase):
    """会话模式的大脑对话框：认真开关写会话 brain，全局配置不动。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._store = dict(ai_config.DEFAULT_CONFIG)

    def _make_dialog(self, brain):
        from nailongpet.dialogue import login_dialog as ld

        def fake_load():
            return dict(self._store)

        def fake_save(cfg):
            self._store.update(cfg)

        p1 = mock.patch.object(ld.ai_config, "load_config",
                               side_effect=fake_load)
        p2 = mock.patch.object(ld.ai_config, "save_config",
                               side_effect=fake_save)
        return p1, p2, ld

    def test_session_toggle_writes_brain_not_global(self):
        brain = {"persona_prompt": "傲娇奶龙", "temperature": 0.8}
        p1, p2, ld = self._make_dialog(brain)
        with p1, p2:
            dlg = ld.BrainDialog(session_brain=brain)
            dlg._btn_serious.click()          # 开：写会话 brain
            self.assertTrue(brain["serious_mode"])
            self.assertFalse(self._store.get("serious_mode", False))
            self.assertIn("已开启", dlg._btn_serious.text())
            dlg._btn_serious.click()          # 关
            self.assertFalse(brain["serious_mode"])
            self.assertIn("未开启", dlg._btn_serious.text())
            dlg.close()

    def test_session_dialog_reflects_brain_state(self):
        brain = {"persona_prompt": "x", "serious_mode": True}
        p1, p2, ld = self._make_dialog(brain)
        with p1, p2:
            # 全局是 False，会话是 True：对话框必须显示会话的真实状态
            self._store["serious_mode"] = False
            dlg = ld.BrainDialog(session_brain=brain)
            self.assertTrue(dlg._btn_serious.isChecked())
            self.assertIn("已开启", dlg._btn_serious.text())
            dlg.close()


class BrainDialogLockTests(unittest.TestCase):
    """认真模式开启后：随机度/回复长度/联网/人设灰置锁定，关闭恢复。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._store = dict(ai_config.DEFAULT_CONFIG)
        self._store["web_search"] = False    # 用户原有偏好：关联网
        self._store["temperature"] = 0.6     # 用户原有闲聊参数
        self._store["max_tokens"] = 4096

    def _open(self):
        from nailongpet.dialogue import login_dialog as ld

        def fake_load():
            return dict(self._store)

        def fake_save(cfg):
            self._store.update(cfg)

        p1 = mock.patch.object(ld.ai_config, "load_config",
                               side_effect=fake_load)
        p2 = mock.patch.object(ld.ai_config, "save_config",
                               side_effect=fake_save)
        return p1, p2, ld

    def test_locks_engage_and_release(self):
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            # 开前：控件可用，联网保持用户偏好 False
            self.assertTrue(dlg._sl_temp.isEnabled())
            self.assertTrue(dlg._sp_tokens.isEnabled())
            self.assertFalse(dlg._ck_web.isChecked())
            self.assertTrue(dlg._ck_web.isEnabled())
            dlg._btn_serious.click()          # 开认真模式
            self.assertFalse(dlg._sl_temp.isEnabled())
            self.assertFalse(dlg._sp_tokens.isEnabled())
            self.assertFalse(dlg._ck_web.isEnabled())
            self.assertTrue(dlg._ck_web.isChecked())   # 锁成选中
            self.assertFalse(dlg._ck_persona.isEnabled())
            self.assertFalse(dlg._ed_prompt.isEnabled())
            dlg._btn_serious.click()          # 关：全部恢复
            self.assertTrue(dlg._sl_temp.isEnabled())
            self.assertTrue(dlg._sp_tokens.isEnabled())
            self.assertTrue(dlg._ck_web.isEnabled())
            self.assertFalse(dlg._ck_web.isChecked())  # 恢复原偏好
            self.assertTrue(dlg._ck_persona.isEnabled())
            dlg.close()

    def test_locked_displays_serious_values_and_restores(self):
        """锁定期间显示值=认真模式实际生效参数（0.3/2048），解锁恢复原值。"""
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            # 开前显示用户的闲聊参数
            self.assertEqual(dlg._sl_temp.value(), 6)
            self.assertEqual(dlg._lbl_temp_val.text(), "0.6")
            self.assertEqual(dlg._sp_tokens.value(), 4096)
            dlg._btn_serious.click()          # 开：显示切换为实际生效参数
            self.assertFalse(dlg._sl_temp.isEnabled())
            self.assertEqual(dlg._sl_temp.value(), 3)
            self.assertEqual(dlg._lbl_temp_val.text(), "0.3")
            self.assertEqual(dlg._sp_tokens.value(), 2048)
            self.assertIn("实际生效", dlg._sl_temp.toolTip())
            self.assertIn("实际生效", dlg._sp_tokens.toolTip())
            # 开/关来回切换不丢失用户原值
            dlg._btn_serious.click()          # 关：恢复
            self.assertEqual(dlg._sl_temp.value(), 6)
            self.assertEqual(dlg._sp_tokens.value(), 4096)
            dlg._btn_serious.click()          # 再开：再次显示认真参数
            self.assertEqual(dlg._sl_temp.value(), 3)
            self.assertEqual(dlg._sp_tokens.value(), 2048)
            dlg.close()

    def test_collect_preserves_web_preference_when_locked(self):
        """联网勾选框被锁成选中只是示意；保存仍写用户原有偏好。"""
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            dlg._btn_serious.click()          # 开：勾选框被强制选中
            self.assertTrue(dlg._ck_web.isChecked())
            data = dlg._collect_settings()
            self.assertTrue(data["serious_mode"])
            self.assertFalse(data["web_search"])   # 保留用户偏好
            dlg.close()

    def test_collect_preserves_chat_params_when_locked(self):
        """锁定期间控件显示 0.3/2048（实际生效值）；保存仍写用户原参数。"""
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            dlg._btn_serious.click()          # 开：显示切换为 0.3/2048
            self.assertEqual(dlg._sl_temp.value(), 3)
            self.assertEqual(dlg._sp_tokens.value(), 2048)
            data = dlg._collect_settings()
            self.assertEqual(data["temperature"], 0.6)    # 保留用户参数
            self.assertEqual(data["max_tokens"], 4096)
            # 模拟保存到全局配置：原参数不被认真模式固定值覆盖
            dlg._cfg.update(data)
            self.assertEqual(dlg._cfg["temperature"], 0.6)
            self.assertEqual(dlg._cfg["max_tokens"], 4096)
            dlg.close()


class ReasoningStreamTests(unittest.TestCase):
    """思考模型 reasoning 流：feed_payload 拆分 + ChatClient 上抛。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_feed_payload_splits_reasoning_and_content(self):
        import json as _json
        st = ai_client._RoundState()
        text, reasoning = st.feed_payload(_json.dumps(
            {"choices": [{"delta": {"reasoning_content": "先想一下"}}]}))
        self.assertEqual((text, reasoning), ("", "先想一下"))
        text, reasoning = st.feed_payload(_json.dumps(
            {"choices": [{"delta": {"content": "正文"}}]}))
        self.assertEqual((text, reasoning), ("正文", ""))
        # reasoning 字段名（部分网关）同样支持
        text, reasoning = st.feed_payload(_json.dumps(
            {"choices": [{"delta": {"reasoning": "再想"}}]}))
        self.assertEqual(reasoning, "再想")

    def test_chatclient_emits_and_accumulates_reasoning(self):
        reasonings, deltas, dones = [], [], []

        def fake_stream(payload, stop_event):
            yield {"reasoning": "思考A"}
            yield {"reasoning": "思考B"}
            yield {"text": "答案"}
            yield {"finish_reason": "stop", "tool_calls": []}

        c = ChatClient({"api_key": "k"}, [], "问题")
        c.sig_reasoning.connect(reasonings.append)
        c.sig_delta.connect(deltas.append)
        c.sig_done.connect(dones.append)
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream):
            c.run()
        self.assertEqual("".join(reasonings), "思考A思考B")
        self.assertEqual(c.reasoning_text, "思考A思考B")
        self.assertEqual("".join(deltas), "答案")
        self.assertEqual(dones, ["答案"])

    def test_cute_client_has_no_reasoning(self):
        ev = [{"finish_reason": "stop", "tool_calls": []}]
        c = ChatClient({"api_key": "k"}, [], "问题")

        def fake_stream(payload, stop_event):
            yield from ev

        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream):
            c.run()
        self.assertEqual(c.reasoning_text, "")


class StepsBubbleTests(unittest.TestCase):
    """Pi 式 agent 过程区：步骤块与思考过程进待回复/完成气泡。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "h.json"
        cw._SESSIONS_PATH = cls.tmp / "s.json"
        cw._SESSIONS_DIR = cls.tmp / "sess"

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._store = dict(ai_config.DEFAULT_CONFIG)
        p1 = mock.patch.object(cw.ai_config, "load_config",
                               side_effect=lambda: dict(self._store))
        p2 = mock.patch.object(cw.ai_config, "save_config",
                               side_effect=lambda c: self._store.update(c))
        p1.start(); p2.start()
        self._patches = (p1, p2)
        cw._history_clear()
        self.win = cw.ChatWindow()

    def tearDown(self):
        self.win.close()
        for p in self._patches:
            p.stop()
        cw._history_clear()

    def test_bubble_html_renders_steps_and_reasoning(self):
        html = self.win._bubble_html(
            "assistant", "回答正文", pending=True,
            steps=["🔍 正在搜索: 杭州天气", "💭 思考中"],
            reasoning="")
        self.assertIn("🔍 正在搜索: 杭州天气", html)
        self.assertIn("💭 思考中", html)
        self.assertIn("💭 思考过程：", html)
        # 完成后的气泡：思考沉淀为灰色块（截断 600 字）
        html2 = self.win._bubble_html(
            "assistant", "回答正文",
            reasoning="想" * 700)
        self.assertIn("💭 思考过程：", html2)
        self.assertIn("……", html2)

    class _FakeReasonClient(QThread):
        """替身 ChatClient：不发网络，信号手发，reasoning_text 自持。"""
        sig_delta = pyqtSignal(str)
        sig_reasoning = pyqtSignal(str)
        sig_done = pyqtSignal(str)
        sig_failed = pyqtSignal(str)
        sig_status = pyqtSignal(str)

        def __init__(self, config, history, user_text, parent=None):
            super().__init__(parent)
            self.reasoning_text = ""
            self.sources = []
            self.usage = None

        def start(self):
            pass                      # 不真启动线程

        def cancel(self):
            pass

        def isRunning(self):
            return False

        def emit_reasoning(self, piece):
            self.reasoning_text += piece
            self.sig_reasoning.emit(piece)

    def test_status_and_reasoning_flow_into_pending_bubble(self):
        with mock.patch.object(cw, "ChatClient",
                               self._FakeReasonClient):
            self.win._launch_request("问题")
            client = self.win._client
            self.win._on_client_status("🔍 正在搜索: 杭州天气")
            self.assertEqual(self.win._stream_steps,
                             ["🔍 正在搜索: 杭州天气"])
            client.emit_reasoning("想一想")     # 信号 → _on_reasoning
            self.assertEqual(self.win._stream_reasoning, "想一想")
            self.assertTrue(self.win._stream_reasoning_shown)
            self.assertIn("💭 思考中", self.win._stream_steps)
            client.sig_delta.emit("正文")       # 思考 → 正文切换
            self.assertEqual(self.win._stream_mode, "content")
            self.assertIn("✍️ 组织回答", self.win._stream_steps)
            self.win._on_done("正文")
        # 完成后：思考过程落历史，气泡重画为完成态
        entry = self.win._history[-1]
        self.assertEqual(entry["role"], "assistant")
        self.assertEqual(entry["content"], "正文")
        self.assertEqual(entry["reasoning"], "想一想")
        doc = self.win._view.document().toPlainText()
        self.assertIn("💭 思考过程：想一想", doc)

    def test_plain_messages_keep_sources_and_reasoning(self):
        msgs = [{"role": "assistant", "content": "答",
                 "sources": [{"title": "t", "url": "https://a"}],
                 "reasoning": "思考", "tokens": {"total": 5}}]
        plain = cw._plain_messages(msgs)
        self.assertEqual(plain[0]["reasoning"], "思考")
        self.assertEqual(plain[0]["sources"],
                         [{"title": "t", "url": "https://a"}])
        self.assertEqual(plain[0]["tokens"]["total"], 5)
        # 发给模型的压平不带这些展示字段
        flat = cw._flatten_for_model(msgs[0])
        self.assertEqual(set(flat.keys()), {"role", "content"})


def ChatClientWindow():
    """构造一个最小 ChatWindow（测试隔离历史路径后调用）。"""
    return cw.ChatWindow()


if __name__ == "__main__":
    unittest.main()
