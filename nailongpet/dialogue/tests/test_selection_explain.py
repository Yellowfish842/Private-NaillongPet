"""划词讲解（选中文字→奶龙讲解）的回归测试。

覆盖两层：
    selection_reader —— 零依赖 AX 桥的可用性判定与「永不抛」契约；
    ExplainMixin     —— 选区缓存、讲解按钮触发、浮动卡片流式与清理。

真机 AX 读取不在这里测（CI/offscreen 环境没有辅助功能语义），
只测逻辑壳；AX 调用全部注入替身。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest \
        nailongpet.dialogue.tests.test_selection_explain -v
"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QEventLoop, QObject, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import selection_reader
from nailongpet.dialogue.chat_parts import explain_mixin
from nailongpet.dialogue.chat_window import ChatWindow

_app = QApplication.instance() or QApplication(sys.argv)


def _wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


class SelectionReaderTests(unittest.TestCase):
    def test_non_darwin_is_unavailable_and_never_raises(self):
        """非 macOS：available() False，get_selected_text() 静默 None。"""
        with patch.object(selection_reader, "_STATE",
                          {"probed": True, "ok": False}):
            self.assertFalse(selection_reader.available())
            self.assertIsNone(selection_reader.get_selected_text())

    def test_get_selected_text_swallows_backend_errors(self):
        """底层 AX 桥炸了也只返回 None——它在 QThread 轮询里跑，
        异常逃逸会带走整个采样线程甚至进程。"""
        boom = RuntimeError("AX 桥内部炸了")
        with patch.object(selection_reader, "_STATE",
                          {"probed": True, "ok": True}), \
             patch.object(selection_reader, "_read_frontmost_selected",
                          side_effect=boom):
            self.assertIsNone(selection_reader.get_selected_text())

    def test_blank_text_normalizes_to_none(self):
        """全空白选中（拖了个空行）不冒充有效选区。"""
        with patch.object(selection_reader, "_STATE",
                          {"probed": True, "ok": True}), \
             patch.object(selection_reader, "_read_frontmost_selected",
                          return_value="   \n  "):
            self.assertIsNone(selection_reader.get_selected_text())

    def test_enable_ax_manual_reaches_syscall(self):
        """给 Electron 补发 AXManualAccessibility 必须真正调到系统
        函数（2026-12-03 实测：NSNumber.numberWithBool_ 被 pyobjc
        自动桥成 Python bool，没有 __c_void_p__，旧写法被 try 吞掉
        → 开关从来没发出去，豆包/DeepSeek 桌面版一直读不到）。
        CFBoolean 指针必须用 ctypes 从 kCFBooleanTrue 取。"""
        try:
            import Foundation  # noqa: F401
        except ImportError:
            self.skipTest("跑在无 pyobjc 的解释器里，CFBoolean 桥不验")
        calls = []

        class FakeAx:
            def AXUIElementSetAttributeValue(self, *a):
                calls.append(a)
                return 0

        import ctypes
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation."
                         "framework/Versions/A/CoreFoundation")
        libs = {"ax": FakeAx(), "cf": cf}
        with patch.object(selection_reader, "_load_ax", return_value=True):
            selection_reader._enable_ax_manual(libs, 0x1234)
        # 两个开关（AXManualAccessibility + AXEnhancedUserInterface）都发
        self.assertEqual(len(calls), 2, "系统调用没发生＝布尔指针又炸了")

    def test_clipboard_new_text_only_on_change(self):
        """剪贴板兜底源：只在 changeCount 变化时交出新文本一次
        （豆包这类不暴露选区的 App，用户 ⌘C 即被接住）。"""
        state = {"count": -1, "text": ""}

        class FakePB:
            def changeCount(self):
                return state["count"]

            def stringForType_(self, _t):
                return state["text"]

        with patch.object(selection_reader, "_pasteboard",
                          return_value=FakePB()):
            selection_reader._PB_STATE["count"] = None
            self.assertIsNone(selection_reader.clipboard_new_text())  # 首轮只记数
            state.update(count=7, text="豆包里的新复制")
            self.assertEqual(selection_reader.clipboard_new_text(),
                             "豆包里的新复制")
            self.assertIsNone(selection_reader.clipboard_new_text())  # 不重复
            state.update(count=8, text="  ")
            self.assertIsNone(selection_reader.clipboard_new_text())  # 空白不要


class FakeClient(QObject):
    """ChatClient 替身：记录构造参数；start() 模拟流式吐两段。"""
    sig_delta = pyqtSignal(str)
    sig_done = pyqtSignal(str)
    sig_failed = pyqtSignal(str)

    last = None

    def __init__(self, config, history, user_text, parent=None):
        super().__init__(parent)
        FakeClient.last = self
        self.config = config
        self.history = history
        self.user_text = user_text
        self.cancelled = False
        self.started = False

    def start(self):
        self.started = True
        self.sig_delta.emit("解释第一段。")
        self.sig_delta.emit("第二段。")
        self.sig_done.emit("解释第一段。第二段。")

    def cancel(self):
        self.cancelled = True

    def wait(self, ms=0):
        return True


class ExplainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())

    def setUp(self):
        FakeClient.last = None
        self.win = ChatWindow()
        self.win.show()
        _wait(50)

    def tearDown(self):
        self.win.close()
        _wait(50)

    def test_sampler_starts_and_stops_with_window(self):
        """讲解采样线程随窗口起，随窗口关（QThread 没停干净会崩）。"""
        sampler = self.win._explain_sampler
        self.assertTrue(sampler.isRunning())
        self.win.close()
        self.assertFalse(sampler.isRunning())

    def test_selection_cache_ignores_blank_keeps_latest(self):
        """空/空白文本不覆盖缓存；有效文本按最新覆盖。"""
        self.win._on_sampled_selection("")
        self.assertEqual(self.win._explain_last, "")
        self.win._on_sampled_selection("  ")
        self.assertEqual(self.win._explain_last, "")
        self.win._on_sampled_selection("量子纠缠")
        self.win._on_sampled_selection("薛定谔方程")
        self.assertEqual(self.win._explain_last, "薛定谔方程")

    def test_click_with_selection_opens_card_and_streams(self):
        """有缓存选区：点按钮 → 浮动卡片弹出 + ChatClient 以讲解
        prompt 启动（独立 history，不混入聊天会话）+ 流式上屏。"""
        self.win._on_sampled_selection("拉格朗日乘数法")
        with patch.object(explain_mixin, "ChatClient", FakeClient):
            self.win._explain_clicked()
        client = FakeClient.last
        self.assertIsNotNone(client)
        self.assertEqual(client.history, [])
        self.assertIn("拉格朗日乘数法", str(client.user_text))
        self.assertTrue(client.started)
        card = self.win._explain_card
        self.assertIsNotNone(card)
        self.assertTrue(card.isVisible())
        self.assertEqual(card.text(), "解释第一段。第二段。")

    def test_click_without_selection_shows_hint(self):
        """无缓存且直读也空：不发起请求，弹「怎么用」说明卡（小字
        状态栏提示用户看不见——2026-12-03 反馈「点了没反应」）。"""
        self.win._on_sampled_selection("")
        with patch.object(explain_mixin.selection_reader,
                          "get_selected_text", return_value=None), \
             patch.object(explain_mixin.selection_reader,
                          "clipboard_new_text", return_value=None), \
             patch.object(explain_mixin.selection_reader,
                          "is_trusted", return_value=True):
            self.win._explain_clicked()
        card = self.win._explain_card
        self.assertIsNotNone(card)
        self.assertTrue(card.isVisible())
        self.assertIn("选中", card.text())
        self.assertEqual(FakeClient.last, None)

    def test_click_without_permission_card_explains_how(self):
        """没辅助功能权限：说明卡必须讲清去哪开权限（状态栏小字不算）。"""
        with patch.object(explain_mixin.selection_reader,
                          "get_selected_text", return_value=None), \
             patch.object(explain_mixin.selection_reader,
                          "clipboard_new_text", return_value=None), \
             patch.object(explain_mixin.selection_reader,
                          "is_trusted", return_value=False):
            self.win._explain_clicked()
        card = self.win._explain_card
        self.assertIsNotNone(card)
        self.assertIn("辅助功能", card.text())
        self.assertIn("Privacy_Accessibility", card.text())
        self.assertEqual(FakeClient.last, None)

    def test_click_uses_live_reader_when_cache_empty(self):
        """缓存空时现场再读一次（覆盖「AX 采样间隔内刚选好」的场景）。"""
        with patch.object(explain_mixin.selection_reader,
                          "get_selected_text",
                          return_value="现场读到的句子"):
            self.win._on_sampled_selection("")
            with patch.object(explain_mixin, "ChatClient", FakeClient):
                self.win._explain_clicked()
        self.assertIn("现场读到的句子", str(FakeClient.last.user_text))

    def test_second_click_cancels_previous_client(self):
        """连点两次：上一个讲解请求必须被取消（线程不悬挂、卡片不叠）。"""
        self.win._on_sampled_selection("第一段选区")
        with patch.object(explain_mixin, "ChatClient", FakeClient):
            self.win._explain_clicked()
        first = FakeClient.last
        self.win._on_sampled_selection("第二段选区")
        with patch.object(explain_mixin, "ChatClient", FakeClient):
            self.win._explain_clicked()
        self.assertTrue(first.cancelled)
        self.assertIsNot(FakeClient.last, first)

    def test_card_centers_on_screen_not_mouse(self):
        """讲解卡出现在屏幕居中（和对话页面同款固定位置），不跟鼠标
        ——跟鼠标会随机位跳，且在屏幕边缘会溢出半个卡出屏外。"""
        from PyQt5.QtWidgets import QApplication
        self.win._on_sampled_selection("中心定位测试选区")
        with patch.object(explain_mixin, "ChatClient", FakeClient):
            self.win._explain_clicked()
        card = self.win._explain_card
        self.assertIsNotNone(card)
        screen = (QApplication.screenAt(self.win.frameGeometry().center())
                  or QApplication.primaryScreen())
        want = screen.availableGeometry().center()
        got = card.frameGeometry().center()
        self.assertLessEqual(max(abs(got.x() - want.x()),
                                 abs(got.y() - want.y())), 30)

    def test_sampler_falls_back_to_clipboard(self):
        """豆包这类不暴露选区的 App：AX 读不到时，⌘C 的新剪贴板
        被采样器当「准选区」接住（2026-12-03 用户实测豆包读不到）。"""
        sampler = self.win._explain_sampler
        with patch.object(explain_mixin.selection_reader, "get_selected_text",
                          return_value=None), \
             patch.object(explain_mixin.selection_reader, "clipboard_new_text",
                          return_value="豆包里复制的句子"):
            self.assertEqual(sampler._poll_once(), "豆包里复制的句子")
            # 同一句再来一轮：去重，不重复触发
            with patch.object(explain_mixin.selection_reader,
                              "clipboard_new_text",
                              return_value="豆包里复制的句子"):
                sampler._last = "豆包里复制的句子"
                self.assertIsNone(sampler._poll_once())

    def test_close_window_shuts_down_explain_thread(self):
        """关窗时讲解线程与 ChatClient 都被收干净（closeEvent 链）。"""
        self.win._on_sampled_selection("要被讲解的话")
        with patch.object(explain_mixin, "ChatClient", FakeClient):
            self.win._explain_clicked()
        self.win.close()
        self.assertFalse(self.win._explain_sampler.isRunning())


if __name__ == "__main__":
    unittest.main()
