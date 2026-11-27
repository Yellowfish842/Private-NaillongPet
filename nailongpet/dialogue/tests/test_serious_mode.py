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

    def test_click_toggles_serious_mode(self):
        p1, p2 = self._patch_config_io()
        with p1, p2:
            win = cw.ChatWindow()
            self.assertTrue(win._btn_serious.isCheckable())
            win._btn_serious.click()          # 开
            self.assertEqual(len(self._saved), 1)
            self.assertTrue(self._saved[-1]["serious_mode"])
            # 按钮文案跟随状态：开后是「认真中」
            self.assertIn("认真中", win._btn_serious.text())
            win._btn_serious.click()          # 关
            self.assertEqual(len(self._saved), 2)
            self.assertFalse(self._saved[-1]["serious_mode"])
            # 关后恢复「认真模式」文案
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


def ChatClientWindow():
    """构造一个最小 ChatWindow（测试隔离历史路径后调用）。"""
    return cw.ChatWindow()


if __name__ == "__main__":
    unittest.main()
