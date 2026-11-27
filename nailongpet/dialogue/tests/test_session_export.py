"""会话导出 Markdown（方案九 9.4）单测：内容完整性 + 同名不覆盖。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import ChatWindow

FAKE_CFG = {"remember": True, "persona_prompt": "你是奶龙",
            "history_limit": 20, "api_key": "sk-test"}


class SessionExportTests(unittest.TestCase):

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

    def tearDown(self):
        cw._history_clear()

    def _win_with_session(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        sess = cw._new_session_dict(
            [{"role": "user", "content": "今天杭州天气怎么样？"},
             {"role": "assistant", "content": "今天晴，25 度。",
              "sources": [{"title": "天气网", "url": "https://w.com/hz"}]},
             {"role": "user",
              "content": [{"type": "text", "text": "看图说话"},
                          {"type": "image_url", "image_url": {"url": "x"}}]},
             {"role": "assistant", "content": "图里是一只猫。"}],
            title="天气闲聊",
            brain={"persona_prompt": "你是奶龙", "serious_mode": True})
        win._sessions_data = {"version": 1, "active_id": sess["id"],
                              "sessions": [sess]}
        return win, sess

    def test_export_writes_markdown(self):
        win, sess = self._win_with_session()
        dl = self.tmp / "downloads"
        with mock.patch.object(Path, "home", return_value=dl):
            path = win._export_session_md(sess["id"])
        self.assertTrue(Path(path).exists())
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("# 天气闲聊", text)
        self.assertIn("人设：你是奶龙", text)
        self.assertIn("认真模式", text)
        self.assertIn("**用户**：今天杭州天气怎么样？", text)
        self.assertIn("**奶龙**：今天晴，25 度。", text)
        self.assertIn("引用来源：", text)
        self.assertIn("1. [天气网](https://w.com/hz)", text)
        # vision 消息只取文字部分
        self.assertIn("**用户**：看图说话", text)
        self.assertNotIn("image_url", text)

    def test_export_duplicate_not_overwritten(self):
        win, sess = self._win_with_session()
        dl = self.tmp / "downloads"
        with mock.patch.object(Path, "home", return_value=dl):
            p1 = win._export_session_md(sess["id"])
            p2 = win._export_session_md(sess["id"])
        self.assertNotEqual(p1, p2)
        self.assertTrue(Path(p1).exists() and Path(p2).exists())

    def test_export_missing_session_raises(self):
        win, _ = self._win_with_session()
        with mock.patch.object(Path, "home",
                               return_value=self.tmp / "downloads"):
            with self.assertRaises(OSError):
                win._export_session_md("s-not-exist")


if __name__ == "__main__":
    unittest.main()
