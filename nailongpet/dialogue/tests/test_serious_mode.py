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

from PyQt5.QtCore import QThread, pyqtSignal, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_client
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.ai_client import (
    ChatClient, _extract_sources, build_system_prompt,
    filter_useful_sources, strip_answer_links,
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

    def test_serious_rules_ignore_past_persona(self):
        # 守则明确：人设卡与闲聊历史里的口吻习惯不带入认真模式
        self.assertIn("不带入", SERIOUS_RULES)
        self.assertIn("人设卡在本模式下不生效", SERIOUS_RULES)


class DateHintPromptTests(unittest.TestCase):
    """质量提升（2026-12-03）：两种模式的 system prompt 末尾都注入
    「当前日期」行，模型才能正确解析今天/明天/下周与时效搜索。"""

    def test_both_modes_carry_fixed_date(self):
        import datetime
        fixed = {"_today": datetime.date(2026, 12, 3)}   # 星期四
        for cfg in ({"serious_mode": True},
                    {"serious_mode": False, "persona_enabled": False}):
            p = build_system_prompt(dict(cfg, **fixed))
            self.assertIn("当前日期：2026年12月3日 星期四", p)
            # 日期行拼在最后（能力层之后），不破坏既有段落顺序
            self.assertTrue(p.split("\n\n")[-1].startswith("当前日期："))

    def test_default_date_is_today(self):
        import datetime
        today = datetime.date.today()
        p = build_system_prompt({"serious_mode": True})
        self.assertIn("当前日期：%d年%d月%d日" % (today.year, today.month,
                                                today.day), p)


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

    def test_serious_preset_fallback_matches_config_defaults(self):
        """serious_* 键缺失时的运行时兜底必须等于 ai_config 默认值：
        老代码兜底 2048 与设置界面显示/DEFAULTS 的 4096 不一致，
        「显示 4096 实际跑 2048」把认真模式长回答莫名掐短（2026-12-03）。"""
        ev = [{"finish_reason": "stop", "tool_calls": []}]
        _, payloads = self._run_once(
            {"api_key": "k", "serious_mode": True,
             "temperature": 0.8, "max_tokens": 1024}, ev)
        from nailongpet.dialogue import ai_config
        eff = payloads[0]["config"]
        self.assertEqual(eff["temperature"],
                         ai_config.DEFAULT_CONFIG["serious_temperature"])
        self.assertEqual(eff["max_tokens"],
                         ai_config.DEFAULT_CONFIG["serious_max_tokens"])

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
    """设置对话框的认真模式状态：无开关（开/关只在聊天窗口按钮），
    打开即如实反映——开启显示「正在认真中」横幅，关闭横幅隐藏。"""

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
            # 设置页没有认真开关（创建人设时不出现「是否认真」选项）
            self.assertFalse(hasattr(dlg, "_btn_serious"))
            # 开启 → 顶部「正在认真中」横幅可见，文案点明停止角色扮演
            self.assertFalse(dlg._banner_serious.isHidden())
            self.assertIn("正在认真中", dlg._banner_serious.text())
            self.assertIn("停止角色扮演", dlg._banner_serious.text())
            self.assertIn("强力", dlg._banner_serious.text())
            dlg.close()
        self._store["serious_mode"] = False
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertTrue(dlg._banner_serious.isHidden())
            dlg.close()

    def test_dialog_state_follows_store_without_toggling(self):
        """设置页不写认真状态：保存其他参数不改变 serious_mode。"""
        p1, p2, ld = self._make_dialog()
        self._store["serious_mode"] = True
        with p1, p2:
            dlg = ld.BrainDialog()
            data = dlg._collect_settings()
            self.assertTrue(data["serious_mode"])   # 状态原样保留
            dlg.close()


class BrainDialogSessionSeriousTests(unittest.TestCase):
    """会话模式的大脑对话框：横幅反映会话 brain 的认真状态（会话
    优先回落全局）；状态切换发生在聊天窗口，不在设置页。"""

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

    def test_session_dialog_reflects_brain_state(self):
        brain = {"persona_prompt": "x", "serious_mode": True}
        p1, p2, ld = self._make_dialog(brain)
        with p1, p2:
            # 全局是 False，会话是 True：对话框必须显示会话的真实状态
            self._store["serious_mode"] = False
            dlg = ld.BrainDialog(session_brain=brain)
            self.assertFalse(dlg._banner_serious.isHidden())
            self.assertFalse(hasattr(dlg, "_btn_serious"))
            dlg.close()

    def test_session_dialog_falls_back_to_global(self):
        brain = {"persona_prompt": "x"}      # 旧会话：brain 无此键
        p1, p2, ld = self._make_dialog(brain)
        with p1, p2:
            self._store["serious_mode"] = True
            dlg = ld.BrainDialog(session_brain=brain)
            self.assertFalse(dlg._banner_serious.isHidden())
            dlg.close()


class BrainDialogLockTests(unittest.TestCase):
    """认真模式开启后：随机度/回复长度/联网/人设蓝色锁定（不可编辑），
    显示值=实际生效参数（0.3/2048）；保存仍写用户原参数。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._store = dict(ai_config.DEFAULT_CONFIG)
        self._store["web_search"] = False    # 用户原有偏好：关联网
        self._store["temperature"] = 0.6     # 用户原有闲聊参数
        self._store["max_tokens"] = 1500     # 用户原有闲聊回复上限（非默认值）

    def _open(self, serious=None):
        from nailongpet.dialogue import login_dialog as ld
        if serious is not None:
            self._store["serious_mode"] = serious

        def fake_load():
            return dict(self._store)

        def fake_save(cfg):
            self._store.update(cfg)

        p1 = mock.patch.object(ld.ai_config, "load_config",
                               side_effect=fake_load)
        p2 = mock.patch.object(ld.ai_config, "save_config",
                               side_effect=fake_save)
        return p1, p2, ld

    def test_locks_engage_when_serious(self):
        p1, p2, ld = self._open(serious=True)
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertFalse(dlg._sl_temp.isEnabled())
            # 单次回复上限已从设置页移除（控件隐藏），参数进横幅
            self.assertTrue(dlg._sp_tokens.isHidden())
            self.assertFalse(dlg._ck_web.isEnabled())
            self.assertTrue(dlg._ck_web.isChecked())   # 锁成选中
            self.assertFalse(dlg._ck_persona.isEnabled())
            self.assertFalse(dlg._ck_persona.isChecked())  # 锁成关闭
            self.assertFalse(dlg._ed_prompt.isEnabled())
            # 恢复默认 Qt 外观后，锁定只靠禁用状态表达，不再注入主题色。
            self.assertEqual(dlg._sl_temp.styleSheet(), "")
            self.assertEqual(dlg._ck_web.styleSheet(), "")
            self.assertEqual(dlg._ck_persona.styleSheet(), "")
            dlg.close()

    def test_unlocked_when_serious_off(self):
        p1, p2, ld = self._open(serious=False)
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertTrue(dlg._sl_temp.isEnabled())
            self.assertTrue(dlg._sp_tokens.isHidden())  # 移除后恒隐藏
            self.assertTrue(dlg._ck_web.isEnabled())
            self.assertFalse(dlg._ck_web.isChecked())  # 恢复原偏好
            self.assertTrue(dlg._ck_persona.isEnabled())
            self.assertTrue(dlg._ed_prompt.isEnabled())
            self.assertEqual(dlg._sl_temp.styleSheet(), "")
            self.assertEqual(dlg._ck_web.styleSheet(), "")
            self.assertEqual(dlg._ck_persona.styleSheet(), "")
            dlg.close()

    def test_locked_displays_serious_values(self):
        """锁定期间显示值=认真模式实际生效参数（随机度 0.3，回复上限
        4096 显示在横幅里）。"""
        p1, p2, ld = self._open(serious=True)
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertEqual(dlg._sl_temp.value(), 3)
            self.assertEqual(dlg._lbl_temp_val.text(), "0.3")
            self.assertIn("回复上限 4096", dlg._banner_serious.text())
            self.assertIn("随机度 0.3", dlg._banner_serious.text())
            self.assertIn("实际生效", dlg._sl_temp.toolTip())
            dlg.close()

    def test_collect_preserves_web_preference_when_locked(self):
        """联网勾选框被锁成选中只是示意；保存仍写用户原有偏好。"""
        p1, p2, ld = self._open(serious=True)
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertTrue(dlg._ck_web.isChecked())
            data = dlg._collect_settings()
            self.assertTrue(data["serious_mode"])
            self.assertFalse(data["web_search"])   # 保留用户偏好
            dlg.close()

    def test_collect_preserves_chat_params_when_locked(self):
        """锁定期间控件显示 0.3（实际生效值）；保存仍写用户原参数。"""
        p1, p2, ld = self._open(serious=True)
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertEqual(dlg._sl_temp.value(), 3)
            data = dlg._collect_settings()
            self.assertEqual(data["temperature"], 0.6)    # 保留用户参数
            self.assertEqual(data["max_tokens"], 1500)
            # 模拟保存到全局配置：原参数不被认真模式固定值覆盖
            dlg._cfg.update(data)
            self.assertEqual(dlg._cfg["temperature"], 0.6)
            self.assertEqual(dlg._cfg["max_tokens"], 1500)
            dlg.close()


class NewChatIsolationTests(unittest.TestCase):
    """新建对话隔离（#24）：新奶龙 brain 显式「闲聊 + 不扮演角色」，
    当前对话的认真模式/人设不带入新对话。"""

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
        cw._history_clear()

    def test_new_chat_brain_starts_clean(self):
        """当前会话认真中、全局人设开着：新建奶龙仍是干净闲聊脑。"""
        self._store["persona_enabled"] = True
        self._store["persona_prompt"] = "傲娇角色卡"
        p1 = mock.patch.object(cw.ai_config, "load_config",
                               side_effect=lambda: dict(self._store))
        p2 = mock.patch.object(cw.ai_config, "save_config",
                               side_effect=lambda c: self._store.update(c))
        with p1, p2:
            win = cw.ChatWindow()
            self.assertFalse(win._cfg["serious_mode"])
            win._btn_serious.click()          # 当前会话进入认真模式
            self.assertTrue(win._session["brain"]["serious_mode"])
            ok = win._new_chat(confirm=False)  # 不弹窗，直接创建
            self.assertTrue(ok)
            brain = win._session["brain"]
            # 新奶龙的独立大脑：认真模式与人设都显式关闭
            self.assertFalse(brain["serious_mode"])
            self.assertFalse(brain["persona_enabled"])
            self.assertEqual(brain.get("persona_prompt"), "")
            # 生效配置同样回落：新建对话处于闲聊、无角色扮演状态
            self.assertFalse(win._cfg["serious_mode"])
            self.assertFalse(win._cfg["persona_enabled"])
            win.close()
        cw._history_clear()


class SeriousMemoIsolationTests(unittest.TestCase):
    """认真模式与前情纪要双向隔离（#25）：闲聊纪要（可能固化人设
    语气）不注入认真请求，认真期间也不生成/写回新纪要；闲聊路径
    照旧注入。"""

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
        cw._history_clear()

    def _open_window(self):
        p1 = mock.patch.object(cw.ai_config, "load_config",
                               side_effect=lambda: dict(self._store))
        p2 = mock.patch.object(cw.ai_config, "save_config",
                               side_effect=lambda c: self._store.update(c))
        p1.start(); p2.start()
        return cw.ChatWindow(), (p1, p2)

    class _FakeClient(QThread):
        """替身 ChatClient：记录传入的 history，不发网络。"""
        sig_delta = pyqtSignal(str)
        sig_reasoning = pyqtSignal(str)
        sig_done = pyqtSignal(str)
        sig_failed = pyqtSignal(str)
        sig_status = pyqtSignal(str)

        def __init__(self, config, history, user_text, parent=None):
            super().__init__(parent)
            self.config = config
            self.history = history
            self.user_text = user_text
            self.sources = []
            self.usage = None
            self.reasoning_text = ""

        def start(self):
            pass

        def cancel(self):
            pass

        def isRunning(self):
            return False

    def test_serious_skips_memo_and_keeps_it(self):
        win, patches = self._open_window()
        try:
            # 先聊一轮（历史里有旧消息），纪要覆盖旧消息
            win._history.append({"role": "user", "content": "前面的问题"})
            win._history.append({"role": "assistant",
                                 "content": "前面的回答"})
            win._session["memo"] = {"text": "闲聊纪要：奶龙爱吃零食",
                                    "covers": 0}
            win._session.setdefault("brain", {})["serious_mode"] = True
            win._cfg["serious_mode"] = True
            with mock.patch.object(cw, "ChatClient", self._FakeClient):
                win._launch_request("认真问题")
            hist = win._client.history
            self.assertTrue(hist)
            # 闲聊纪要不注入认真请求
            self.assertFalse(any("【前情纪要】" in m.get("content", "")
                                 for m in hist))
            # 闲聊纪要原样保留（认真期间不生成/覆盖新纪要）
            self.assertEqual(win._session["memo"],
                             {"text": "闲聊纪要：奶龙爱吃零食",
                              "covers": 0})
        finally:
            win.close()
            for p in patches:
                p.stop()
        cw._history_clear()

    def test_chat_mode_still_injects_memo(self):
        win, patches = self._open_window()
        try:
            win._history.append({"role": "user", "content": "前面的问题"})
            win._history.append({"role": "assistant",
                                 "content": "前面的回答"})
            win._session["memo"] = {"text": "闲聊纪要：奶龙爱吃零食",
                                    "covers": 0}
            self.assertFalse(win._cfg.get("serious_mode"))
            with mock.patch.object(cw, "ChatClient", self._FakeClient):
                win._launch_request("接着聊")
            hist = win._client.history
            self.assertTrue(any(
                "【前情纪要】" in m.get("content", "")
                and "奶龙爱吃零食" in m.get("content", "") for m in hist))
        finally:
            win.close()
            for p in patches:
                p.stop()
        cw._history_clear()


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
        with mock.patch.object(QDesktopServices, "openUrl",
                               side_effect=lambda u: opened.append(u)):
            self.win._on_anchor_clicked(QUrl("https://example.com/x"))
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0].toString(), "https://example.com/x")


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
            steps=["🔍 联网搜索 — 正在搜索: 杭州天气", "💭 思考中"],
            reasoning="", thinking_expanded=True)
        self.assertIn("🔍 联网搜索 — 正在搜索: 杭州天气", html)
        self.assertIn("💭 思考中", html)
        self.assertIn("思考过程", html)
        self.assertIn("think:stream", html)   # 标题行 = 展开/收起锚点
        # 完成后的气泡：思考沉淀为灰色块（截断 600 字），默认收起
        html2 = self.win._bubble_html(
            "assistant", "回答正文", message_id="m1",
            reasoning="想" * 700)
        self.assertIn("思考过程", html2)
        self.assertIn("think:m1", html2)
        self.assertIn("点击展开", html2)          # 收起态：正文不展示
        self.assertNotIn("想" * 10, html2)
        # 手动展开：截断正文回来
        html3 = self.win._bubble_html(
            "assistant", "回答正文", message_id="m1",
            reasoning="想" * 700, thinking_expanded=True)
        self.assertIn("点击收起", html3)
        self.assertIn("……", html3)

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
        from nailongpet.dialogue.chat_parts.send_mixin import (
            _annotate_step, STEP_THINKING, STEP_ORGANIZE)
        with mock.patch.object(cw, "ChatClient",
                               self._FakeReasonClient):
            self.win._launch_request("问题")
            client = self.win._client
            self.win._on_client_status("🔍 正在搜索: 杭州天气")
            # 步骤行带「工具+做了什么」注释（2026-12-01 用户要求）
            self.assertEqual(self.win._stream_steps,
                             [_annotate_step("🔍 正在搜索: 杭州天气")])
            client.emit_reasoning("想一想")     # 信号 → _on_reasoning
            self.assertEqual(self.win._stream_reasoning, "想一想")
            self.assertTrue(self.win._stream_reasoning_shown)
            self.assertIn(STEP_THINKING, self.win._stream_steps)
            client.sig_delta.emit("正文")       # 思考 → 正文切换
            self.assertEqual(self.win._stream_mode, "content")
            self.assertIn(STEP_ORGANIZE, self.win._stream_steps)
            # 生成中：思考区默认展开，步骤与思考流实时可见
            plain = self.win._view.document().toPlainText()
            self.assertIn("思考过程：想一想", plain)
            self.assertIn("点击收起", plain)
            self.win._on_done("正文")
        # 完成后：思考过程与步骤落历史，气泡重画为完成态（默认收起）
        entry = self.win._history[-1]
        self.assertEqual(entry["role"], "assistant")
        self.assertEqual(entry["content"], "正文")
        self.assertEqual(entry["reasoning"], "想一想")
        self.assertTrue(entry["steps"])
        doc = self.win._view.document().toPlainText()
        self.assertIn("思考过程", doc)
        self.assertIn("点击展开", doc)         # 收起态标题
        self.assertNotIn("思考过程：想一想", doc)  # 收起后正文不占地方
        # 点标题展开 → 思考全文回来；再点收起
        vm = self.win._history_view_messages[-1]
        self.win._toggle_thinking(vm["id"])
        self.assertIn("思考过程：想一想",
                      self.win._view.document().toPlainText())
        self.win._toggle_thinking(vm["id"])
        self.assertNotIn("思考过程：想一想",
                         self.win._view.document().toPlainText())

    def test_completed_steps_persist_and_toggle(self):
        """步骤落历史 → 重开会话仍可展开回看每一步做了什么。"""
        from nailongpet.dialogue.chat_parts.send_mixin import _annotate_step
        self.win._history = [
            {"role": "user", "content": "查下天气"},
            {"role": "assistant", "content": "晴。", "reasoning": "先想一下",
             "steps": [_annotate_step("正在搜索: 杭州天气")],
             "tokens": {"total": 5}},
        ]
        plain = cw._plain_messages(self.win._history)
        self.assertEqual(plain[1]["steps"],
                         [_annotate_step("正在搜索: 杭州天气")])
        self.win._render_history()
        doc = self.win._view.document().toPlainText()
        # 默认收起：只显示标题行
        self.assertIn("思考过程", doc)
        self.assertNotIn("先想一下", doc)
        # 点 think: 锚点（等价于点击标题行）→ 步骤与思考全文展开
        mid = self.win._history_view_messages[-1]["id"]
        self.win._on_anchor_clicked(QUrl("think:%s" % mid))
        doc = self.win._view.document().toPlainText()
        self.assertIn("先想一下", doc)
        self.assertIn("联网搜索", doc)
        # 再点收起
        self.win._on_anchor_clicked(QUrl("think:%s" % mid))
        self.assertNotIn("先想一下",
                         self.win._view.document().toPlainText())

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


class SourceFilterTests(unittest.TestCase):
    """来源精选 filter_useful_sources：只留回答真正用到的来源。

    用户需求：气泡下方链接区不该堆上检索到的全部网页，只放最有用的
    （回答里 [n] 引用过的 / read_webpage 读过正文的 / 正文出现链接的）。
    """

    SRCS = [
        {"title": "天气网", "url": "https://a.com/1"},
        {"title": "百科", "url": "https://b.com/2"},
        {"title": "新闻", "url": "https://c.com/3"},
    ]

    def test_keeps_cited_only_and_carries_original_number(self):
        used = filter_useful_sources(self.SRCS, "今天晴。[1] 明天雨。[3]")
        self.assertEqual(used, [
            {"title": "天气网", "url": "https://a.com/1", "n": 1},
            {"title": "新闻", "url": "https://c.com/3", "n": 3}])

    def test_read_urls_count_as_used(self):
        used = filter_useful_sources(self.SRCS, "没写引用编号。",
                                     read_urls=["https://b.com/2/"])
        self.assertEqual(used, [
            {"title": "百科", "url": "https://b.com/2", "n": 2}])

    def test_urls_in_text_count_as_used(self):
        # 模型没标 [n]，但自己在回答里列出了链接 → 算被用到
        text = "结论如下。\n来源：\n- https://c.com/3"
        used = filter_useful_sources(self.SRCS, text)
        self.assertEqual(used, [
            {"title": "新闻", "url": "https://c.com/3", "n": 3}])

    def test_cited_beats_listed(self):
        # 又标了 [n] 又列了一堆链接：以编号引用为准（编号是更强信号）
        text = "答案。[1]\n参考资料：\n1. https://a.com/1\n2. https://b.com/2"
        used = filter_useful_sources(self.SRCS, text)
        self.assertEqual([s["n"] for s in used], [1])

    def test_falls_back_to_all_when_no_signal(self):
        used = filter_useful_sources(self.SRCS, "没有任何引用的回答。")
        self.assertEqual([s["n"] for s in used], [1, 2, 3])

    def test_image_markdown_is_not_a_citation(self):
        # 2026-12-03 审计：`![3](url)` 是图片嵌入语法，alt 恰为数字时
        # 不能当成引用编号（否则把无关来源挤进精选区）
        text = "看图：![1](https://x.com/pic.png)\n正文没有真引用。"
        used = filter_useful_sources(self.SRCS, text)
        # ![1] 不算引用 → 无信号 → 退回全量（旧行为会误判只留 #1）
        self.assertEqual([s["n"] for s in used], [1, 2, 3])
        # 但真正的 [2] 引用仍要算数（图片感叹号不影响其它编号）
        used2 = filter_useful_sources(self.SRCS,
                                      "![1](https://x.com/p.png) 依据[2]。")
        self.assertEqual([s["n"] for s in used2], [2])

    def test_empty_sources(self):
        self.assertEqual(filter_useful_sources([], "答案 [1]"), [])
        self.assertEqual(filter_useful_sources(None, "答案"), [])


class StripAnswerLinksTests(unittest.TestCase):
    """strip_answer_links：清掉模型自写的参考清单/链接，只留链接区。"""

    def test_strip_trailing_reference_section(self):
        text = ("今天杭州晴，25 度。[1]\n\n"
                "参考资料：\n"
                "1. [杭州天气](https://a.com/1)\n"
                "2. [气温实况](https://b.com/2)")
        self.assertEqual(strip_answer_links(text), "今天杭州晴，25 度。[1]")

    def test_strip_trailing_bare_url_lines(self):
        text = "结论。[1]\n\n来源：\n- https://a.com/1\n- https://b.com/2"
        self.assertEqual(strip_answer_links(text), "结论。[1]")

    def test_strip_trailing_urls_without_header(self):
        text = "结论。\n\nhttps://a.com/1\nhttps://b.com/2"
        self.assertEqual(strip_answer_links(text), "结论。")

    def test_inline_markdown_link_keeps_label_and_citation(self):
        text = "根据[新华网](https://xhnews.net)报道 [2](https://c.com/3)。"
        self.assertEqual(strip_answer_links(text),
                         "根据新华网报道 [2]。")

    def test_keeps_body_without_links_untouched(self):
        text = "这是**普通**回答，含 [3] 号引用与 $x^2$ 公式。\n"
        self.assertEqual(strip_answer_links(text),
                         "这是**普通**回答，含 [3] 号引用与 $x^2$ 公式。")

    def test_keeps_mid_text_bare_url_and_attribution(self):
        # 正文语义不动：中间的裸 URL、无链接的「来源：xxx」署名都保留
        text = "官网是 https://www.gov.cn，注意甄别。\n来源：中国气象局"
        self.assertEqual(strip_answer_links(text), text)

    def test_idempotent(self):
        text = "答案。[1]\n\n参考资料：\n1. [x](https://a.com)"
        once = strip_answer_links(text)
        self.assertEqual(strip_answer_links(once), once)


class GlobalRenumberTests(unittest.TestCase):
    """多轮搜索全局续号：模型看到的编号 == sources 序号，[n] 可精确定位。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_two_searches_renumber_and_filter(self):
        def tool_ev(qid, q):
            return [{"finish_reason": "tool_calls",
                     "tool_calls": [{"id": qid, "type": "function",
                                     "function": {"name": "web_search",
                                                  "arguments": q}}]}]
        rounds = {
            "n": 0,
            "events": [tool_ev("c1", '{"query": "杭州天气"}'),
                       tool_ev("c2", '{"query": "杭州气温"}'),
                       [{"text": "今天晴 [3]。"}, {"finish_reason": "stop",
                                                   "tool_calls": []}]],
        }

        def fake_stream(payload, stop_event):
            i = rounds["n"]
            rounds["n"] += 1
            rounds["last_payload"] = payload
            yield from rounds["events"][i]

        res1 = "1. 天气网（https://a.com/1）\n   摘要：晴\n" \
               "2. 百科（https://b.com/2）\n   摘要：x"
        res2 = "1. 气温实况（https://c.com/3）\n   摘要：25 度\n" \
               "2. 旅游网（https://d.com/4）\n   摘要：y"
        # serious_self_check=False：自检轮是独立功能（见 test_verify.py），
        # 本用例锁定的是「多轮搜索全局续号」，关掉以免多出第三轮请求
        c = ChatClient({"api_key": "k", "serious_mode": True,
                        "serious_self_check": False}, [], "问题")
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream), \
                mock.patch.object(ai_client, "web_search",
                                  side_effect=[res1, res2]):
            c.run()
        # 第二轮结果在模型看到时已续号为 3、4
        tool_msg = rounds["last_payload"]["messages"][-1]
        self.assertEqual(tool_msg["role"], "tool")
        self.assertIn("3. 气温实况（https://c.com/3）", tool_msg["content"])
        self.assertIn("4. 旅游网（https://d.com/4）", tool_msg["content"])
        # 原始收集 4 条；回答只引用了 [3] → 精选只留第 3 条（带原编号）
        self.assertEqual(len(c.sources), 4)
        self.assertEqual(c.used_sources,
                         [{"title": "气温实况", "url": "https://c.com/3",
                           "n": 3}])

    def test_no_citation_falls_back_to_all(self):
        ev = [{"finish_reason": "stop", "tool_calls": []}]
        c = ChatClient({"api_key": "k"}, [], "问题")
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=lambda p, s: iter(ev)):
            c.run()
        self.assertEqual(c.used_sources, [])


class SeriousFinishReplyTests(unittest.TestCase):
    """完成收尾：认真模式清掉正文链接清单 + 只用精选来源渲染/落历史。"""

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
        self._store["serious_mode"] = True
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

    class _FakeClient(QThread):
        sig_delta = pyqtSignal(str)
        sig_reasoning = pyqtSignal(str)
        sig_done = pyqtSignal(str)
        sig_failed = pyqtSignal(str)
        sig_status = pyqtSignal(str)

        def __init__(self, config, history, user_text, parent=None):
            super().__init__(parent)
            self.config = config
            self.sources = []
            self.used_sources = None
            self.usage = None
            self.reasoning_text = ""

        def start(self):
            pass

        def cancel(self):
            pass

        def isRunning(self):
            return False

    def test_finish_strips_links_and_uses_used_sources(self):
        used = [{"title": "天气网", "url": "https://a.com/1", "n": 1}]
        with mock.patch.object(cw, "ChatClient", self._FakeClient):
            self.win._launch_request("问题")
            client = self.win._client
            client.used_sources = used
            self.win._on_done(
                "今天杭州晴。[1]\n\n参考资料：\n1. [天气网](https://a.com/1)"
                "\n2. https://b.com/2")
        entry = self.win._history[-1]
        self.assertEqual(entry["content"], "今天杭州晴。[1]")
        self.assertEqual(entry["sources"], used)
        doc = self.win._view.document().toPlainText()
        self.assertNotIn("参考资料：", doc)
        self.assertNotIn("https://b.com/2", doc)
        self.assertIn("[1] 天气网", doc)          # 链接区按原编号展示

    def test_chat_mode_keeps_text_and_raw_sources(self):
        self._store["serious_mode"] = False
        raw = [{"title": "t", "url": "https://a.com"}]
        with mock.patch.object(cw, "ChatClient", self._FakeClient):
            self.win._launch_request("问题")
            client = self.win._client
            client.sources = raw                  # 无 used_sources（旧替身）
            self.win._on_done("看看这个 https://a.com 好玩吧！")
        entry = self.win._history[-1]
        self.assertEqual(entry["content"], "看看这个 https://a.com 好玩吧！")
        self.assertEqual(entry["sources"], raw)


class ReasoningEffortSettingTests(unittest.TestCase):
    """思考模式（reasoning_effort）设置项：下拉读写、全局生效、会话模式
    也写全局（与搜索引擎同层的连接级参数）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from nailongpet.dialogue import ai_config
        self._store = dict(ai_config.DEFAULT_CONFIG)
        self._store["api_key"] = "sk-test"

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

    def test_dialog_has_reasoning_combo_with_five_options(self):
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            data = [dlg._cb_reasoning.itemData(i)
                    for i in range(dlg._cb_reasoning.count())]
            self.assertEqual(data, ["none", "", "low", "medium", "high"])
            # 默认选中 none
            self.assertEqual(dlg._cb_reasoning.currentData(), "none")
            dlg.close()

    def test_load_values_reads_saved_effort(self):
        self._store["reasoning_effort"] = "medium"
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            self.assertEqual(dlg._cb_reasoning.currentData(), "medium")
            dlg.close()

    def test_collect_returns_selected_effort(self):
        self._store["reasoning_effort"] = "high"
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            dlg._cb_reasoning.setCurrentIndex(
                dlg._cb_reasoning.findData("low"))
            data = dlg._collect_settings()
            self.assertEqual(data["reasoning_effort"], "low")
            dlg.close()

    def test_save_global_mode_persists_effort(self):
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog()
            dlg._cb_reasoning.setCurrentIndex(
                dlg._cb_reasoning.findData("medium"))
            # 全局模式保存会弹模态确认框（阻塞自动化测试），拦掉
            from nailongpet.dialogue.login_parts import settings_flow_mixin
            with mock.patch.object(settings_flow_mixin.QMessageBox,
                                   "information"):
                dlg._save_settings()
            dlg.close()
        self.assertEqual(self._store.get("reasoning_effort"), "medium")

    def test_save_session_mode_writes_global_not_brain(self):
        """会话（奶龙）模式下思考模式仍是全局参数，不进会话 brain。"""
        brain = {"persona_prompt": "某个奶龙"}
        p1, p2, ld = self._open()
        with p1, p2:
            dlg = ld.BrainDialog(session_brain=brain)
            dlg._cb_reasoning.setCurrentIndex(
                dlg._cb_reasoning.findData("high"))
            dlg._save_settings()
            dlg.close()
        self.assertEqual(self._store.get("reasoning_effort"), "high")
        self.assertNotIn("reasoning_effort", brain)


if __name__ == "__main__":
    unittest.main()
