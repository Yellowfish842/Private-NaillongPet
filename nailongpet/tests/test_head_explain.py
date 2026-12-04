"""奶龙头顶「讲解按钮」回归测试（2026-12-03 用户拍板的形态）。

交互：奶龙头顶悬浮一枚小圆按钮——
    有选中文字时按 → 头顶钉出背景透明的讲解气泡，流式讲解；
    没选中时按 → 摸头动画（素材未就绪，暂以说话气泡占位）；
    气泡开着再按 → 收起。
锁住的行为：
    1) 选区来源三级优先：采样缓存 → 现场 AX → 剪贴板准选区；
    2) 无选区按按钮走提示分支、不弹气泡不发起请求（摸头动画 TODO）；
    3) 无辅助功能权限时提示里必须写明「辅助功能」；
    4) 按钮/气泡跟随宠物窗口移动（eventFilter 捕 QEvent.Move）；
    5) 头顶服务与聊天窗采样器各自独立剪贴板 tracker，互不抢变化；
    6) shutdown 停掉采样线程；PetWindow 接线存在且 quit_app 会收摊。
"""
import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QApplication, QWidget

from nailongpet.desktop import head_explain
from nailongpet.desktop.head_explain import HeadExplainService
from nailongpet.dialogue import selection_reader

_app = QApplication.instance() or QApplication(sys.argv)


class FakePet(QWidget):
    """假宠物锚点：只提供 HeadExplainService 用到的三样东西——
    frameGeometry / move / show_bubble，避免真 PetWindow 的素材依赖。"""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.resize(180, 180)
        self.move(200, 200)
        self.bubble_texts = []

    def show_bubble(self, text, msec=3000):
        self.bubble_texts.append(text)


class FakeClient(QObject):
    """假 ChatClient：start() 同步吐两段增量 + done。"""
    sig_delta = pyqtSignal(str)
    sig_done = pyqtSignal(str)
    sig_failed = pyqtSignal(str)

    instances = []

    def __init__(self, cfg, history, user_text, parent=None):
        super().__init__(parent)
        self.user_text = user_text
        self.cancelled = False
        FakeClient.instances.append(self)

    def start(self):
        self.sig_delta.emit("讲解：")
        self.sig_delta.emit("光合作用")
        self.sig_done.emit("讲解：光合作用")

    def cancel(self):
        self.cancelled = True

    def wait(self, ms=0):
        return True


class FakeAiConfig:
    logged_in = True

    @classmethod
    def load_config(cls):
        return {}

    @classmethod
    def is_logged_in(cls, cfg=None):
        return cls.logged_in


def _silent_sources(trusted=True):
    """把三个选区来源都掐掉（AX None、剪贴板 None、权限按参数）。"""
    return (
        patch.object(head_explain.selection_reader, "get_selected_text",
                     return_value=None),
        patch.object(head_explain.selection_reader, "clipboard_new_text",
                     return_value=None),
        patch.object(head_explain.selection_reader, "is_trusted",
                     return_value=trusted),
    )


class HeadExplainTests(unittest.TestCase):

    def setUp(self):
        FakeClient.instances = []
        FakeAiConfig.logged_in = True
        self.pet = FakePet()
        self.pet.show()
        p1, p2, p3 = _silent_sources()
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)
        p_cfg = patch.object(head_explain, "ai_config", FakeAiConfig)
        p_cli = patch.object(head_explain, "ChatClient", FakeClient)
        p_cfg.start(); p_cli.start()
        self.addCleanup(p_cfg.stop)
        self.addCleanup(p_cli.stop)

    def _service(self):
        svc = HeadExplainService(self.pet)
        self.addCleanup(svc.shutdown)
        return svc

    # ---- 按钮存在 + 跟随 ------------------------------------------
    def test_button_exists_and_follows_pet(self):
        svc = self._service()
        self.assertTrue(svc.button.isVisible())
        old = svc.button.pos()
        self.pet.move(500, 500)          # Move 事件同步走 eventFilter
        self.assertNotEqual(svc.button.pos(), old)
        # 按钮应钉在头顶一带（x 接近宠物右缘、y 在头顶之上）
        rect = self.pet.frameGeometry()
        self.assertGreater(svc.button.x(), rect.center().x())
        self.assertLess(svc.button.y(), rect.top() + 10)

    # ---- 无选区分支 ------------------------------------------------
    def test_toggle_without_selection_hints_no_bubble(self):
        svc = self._service()
        svc.toggle()
        self.assertTrue(self.pet.bubble_texts, "无选区时应有口头反馈")
        self.assertTrue(svc._bubble is None or not svc._bubble.isVisible())
        self.assertEqual(FakeClient.instances, [], "没选区不该发请求")

    def test_toggle_without_permission_mentions_accessibility(self):
        p1, p2, p3 = _silent_sources(trusted=False)
        p1.start(); p2.start(); p3.start()
        try:
            svc = self._service()
            svc.toggle()
        finally:
            p1.stop(); p2.stop(); p3.stop()
        joined = "".join(self.pet.bubble_texts)
        self.assertIn("辅助功能", joined)

    # ---- 有选区分支 ------------------------------------------------
    def test_toggle_with_selection_opens_bubble_and_streams(self):
        svc = self._service()
        svc._last = "光合作用的公式是什么"
        svc.toggle()
        bubble = svc._bubble
        self.assertIsNotNone(bubble)
        self.assertTrue(bubble.isVisible())
        self.assertEqual(bubble.text(), "讲解：光合作用")
        client = FakeClient.instances[-1]
        self.assertTrue(client.user_text.startswith(
            head_explain.EXPLAIN_PROMPT))
        self.assertIn("光合作用", client.user_text)

    def test_toggle_again_closes_bubble(self):
        svc = self._service()
        svc._last = "光合作用"
        svc.toggle()
        self.assertTrue(svc._bubble.isVisible())
        svc.toggle()
        self.assertTrue(svc._bubble is None or not svc._bubble.isVisible())

    def test_second_explanation_cancels_previous_client(self):
        svc = self._service()
        svc._last = "第一个词"
        svc.toggle()                      # 开讲解
        first = FakeClient.instances[-1]
        svc.toggle()                      # 气泡开着：再按 = 收起
        self.assertTrue(first.cancelled, "收起气泡必须同时收掉请求")
        self.assertEqual(len(FakeClient.instances), 1)
        svc._last = "第二个词"
        svc.toggle()                      # 三按：新讲解
        self.assertEqual(len(FakeClient.instances), 2)

    def test_not_logged_in_hints_without_bubble(self):
        FakeAiConfig.logged_in = False
        svc = self._service()
        svc._last = "光合作用"
        svc.toggle()
        self.assertTrue(svc._bubble is None or not svc._bubble.isVisible())
        self.assertTrue(self.pet.bubble_texts)
        self.assertEqual(FakeClient.instances, [])

    # ---- 选区来源优先级 --------------------------------------------
    def test_current_text_priority_cache_ax_clipboard(self):
        svc = self._service()
        svc._last = "缓存词"
        with patch.object(head_explain.selection_reader,
                          "get_selected_text", return_value="现场词"):
            self.assertEqual(svc.current_text(), "缓存词")
            svc._last = ""
            self.assertEqual(svc.current_text(), "现场词")
            with patch.object(head_explain.selection_reader,
                              "get_selected_text", return_value=None), \
                 patch.object(head_explain.selection_reader,
                              "clipboard_new_text", return_value="复制词"):
                self.assertEqual(svc.current_text(), "复制词")

    def test_sampled_selection_ignores_trivial(self):
        svc = self._service()
        svc._on_selection("  ")
        self.assertEqual(svc._last, "")
        svc._on_selection("夸克")
        self.assertEqual(svc._last, "夸克")

    # ---- 收摊 --------------------------------------------------------
    def test_shutdown_stops_sampler_and_button(self):
        svc = HeadExplainService(self.pet)
        self.assertTrue(svc._sampler.isRunning())
        svc.shutdown()
        self.assertTrue(svc._sampler.wait(2000), "采样线程必须停干净")
        self.assertFalse(svc.button.isVisible())
        svc.shutdown()   # 幂等，不该炸


class ClipboardTrackerTests(unittest.TestCase):
    """两个采样器（聊天窗+头顶）必须各记各的 changeCount，
    否则先轮询的一方把变化吃掉，另一方永远接不到 ⌘C。
    （独立类：不套 HeadExplainTests 的 clipboard patch，测函数本身。）"""

    def test_clipboard_new_text_accepts_private_state(self):
        class FakePB:
            count = 7
            def changeCount(self):
                return self.count
            def stringForType_(self, _t):
                return "剪贴板新词"
        saved = dict(selection_reader._PB_STATE)
        try:
            with patch.object(selection_reader, "_pasteboard",
                              return_value=FakePB()):
                state = {"count": None}
                self.assertEqual(
                    selection_reader.clipboard_new_text(state), "剪贴板新词")
                self.assertIsNone(
                    selection_reader.clipboard_new_text(state),
                    "同一次变化只该交一次")
                self.assertEqual(selection_reader._PB_STATE.get("count"),
                                 saved.get("count"),
                                 "私有 tracker 不该动全局状态")
        finally:
            selection_reader._PB_STATE.clear()
            selection_reader._PB_STATE.update(saved)


class PetWindowWiringTests(unittest.TestCase):
    """真 PetWindow 接线锁：服务随窗口构建、quit_app 负责收摊。"""

    def test_pet_window_has_head_explain_and_quits_clean(self):
        from nailongpet.desktop import pet_window as pw
        with patch.object(pw.ai_config, "is_logged_in", lambda *a: False):
            pet = pw.PetWindow()
        try:
            self.assertIsInstance(pet.head_explain, HeadExplainService)
            self.assertTrue(pet.head_explain.button.isVisible())
        finally:
            pet.quit_app()
        self.assertTrue(pet.head_explain._sampler.wait(2000),
                        "quit_app 必须把头顶采样线程收干净")


if __name__ == "__main__":
    unittest.main(verbosity=2)
