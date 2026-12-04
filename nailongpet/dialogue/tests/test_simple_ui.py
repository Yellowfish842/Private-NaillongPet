"""默认 UI 锁：主窗口使用系统标题栏，不再套自定义主题。

课堂展示版要求窗口像普通学生 Qt 项目一样朴素。这里锁住三条：
1. 聊天 / 设置 / 头像窗口不启用无边框；
2. apply_*_style 不注入 QSS、半透明背景或自绘标题栏组件；
3. 关闭这些窗口不会遗留后台采样器（沿用各模块既有收尾逻辑）。
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QWidget

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import ChatWindow
from nailongpet.dialogue.login_dialog import BrainDialog
from nailongpet.dialogue.ui_kit import apply_chat_style
from nailongpet.dialogue.user_profile_dialog import AvatarPickerDialog


class SimpleWindowTests(unittest.TestCase):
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
        ai_config.load_config = lambda: {
            "remember": True, "persona_prompt": "", "history_limit": 20}

    @classmethod
    def tearDownClass(cls):
        (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
         ai_config.load_config) = cls._orig

    def _assert_plain_window(self, win):
        self.assertFalse(bool(win.windowFlags() & Qt.FramelessWindowHint))
        self.assertEqual(win.styleSheet(), "")

    def test_chat_window_uses_native_title_bar(self):
        win = ChatWindow()
        try:
            self._assert_plain_window(win)
            self.assertGreaterEqual(win.width(), win.minimumWidth())
            self.assertGreaterEqual(win.height(), win.minimumHeight())
        finally:
            win.close()

    def test_chat_placeholder_adapts_to_narrow_width(self):
        win = ChatWindow()
        try:
            win.show()
            QApplication.processEvents()
            win.resize(500, 520)
            QApplication.processEvents()
            compact = win._input.placeholderText()
            self.assertIn("回车发送", compact)
            self.assertNotIn("文件可直接拖进窗口", compact)

            win.resize(900, 640)
            QApplication.processEvents()
            wide = win._input.placeholderText()
            self.assertIn("文件可直接拖进窗口", wide)
            for left, right in (
                (win._btn_brain, win._btn_serious),
                (win._btn_serious, win._btn_explain),
            ):
                gap = right.geometry().left() - (
                    left.geometry().left() + left.geometry().width())
                self.assertGreaterEqual(gap, 0, (left.text(), right.text(), gap))
        finally:
            win.close()

    def test_brain_dialog_uses_native_title_bar(self):
        dlg = BrainDialog()
        try:
            self._assert_plain_window(dlg)
        finally:
            dlg.close()

    def test_avatar_dialog_uses_native_title_bar(self):
        dlg = AvatarPickerDialog(first_time=True)
        try:
            self._assert_plain_window(dlg)
        finally:
            dlg.close()

    def test_style_helpers_are_noops_and_keep_repaint_enabled(self):
        win = QWidget()
        win.setStyleSheet("QWidget { color: red; }")
        apply_chat_style(win)
        self.assertEqual(win.styleSheet(), "")
        win.show()
        win.resize(420, 440)
        win.move(120, 90)
        QApplication.processEvents()
        self.assertTrue(win.updatesEnabled())
        win.close()


if __name__ == "__main__":
    unittest.main()
