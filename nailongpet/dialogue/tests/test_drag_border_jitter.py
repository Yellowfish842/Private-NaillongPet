"""无边框窗口「拖动/缩放不抖动」的行为锁。

对应 2026-11-30 用户反馈：AI 对话窗口拖动边框时大量抖动（移动窗口和
改大小都抖，空闲与生成中都抖）。锁三件事：

1. **标题栏按下优先交给窗口系统拖**（`QWindow.startSystemMove`）：
   成功时 Qt 不再逐事件 `move()`，也不再留下偏移量给下一帧纠偏——
   「Qt 摆位 ↔ 系统回灌几何」两套账本互相纠偏就是抖动的来源；
2. **退回自算偏移时必须每帧重新基线**：窗口被屏幕边界钳住时，旧写法
   偏移量越积越多，表现为回弹/来回抖；
3. **连续 Resize（拖边缘缩放）期间暂停整窗重绘**，松手后恢复：半透明
   自绘背景板的窗口每 1px 重排文档 + 重绘整窗是缩放抖动的直接来源。
4. **移动手势（连续 Move）不得冻结重绘**：把缩放闸门推广到移动曾让
   真机「拖动剧烈抖动」（2026-11-30 回滚），半透明窗口被搬动时依赖
   持续内容呈现，冻结↔收尾重绘循环就是抖动。
5. **macOS 真机顶层窗口必须走「不透明 + 系统圆角」**：用户四宫格二分
   实验（2026-12-01）实锤 WA_TranslucentBackground × 原生 Titled 改造
   **组合**时拖动窗口位置来回弹（三种拖动方式全中招），单独任一都顺。
   锁 apply_chat_style / apply_nailong_style 在 macOS 真机会话下不设
   WA_TranslucentBackground 且背景板无自绘圆角；非 macOS 保持旧路径。

运行：
    QT_QPA_PLATFORM=offscreen python3 -m unittest \
        nailongpet.dialogue.tests.test_drag_border_jitter -v
"""
import os
import sys
import types
import unittest
import unittest.mock as mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QEventLoop, QPoint, Qt, QTimer
from PyQt5.QtGui import QWindow
from PyQt5.QtWidgets import QApplication, QVBoxLayout, QWidget

from nailongpet.dialogue import ui_kit
from nailongpet.dialogue.ui_kit import (
    TitleBar, apply_chat_style, apply_nailong_style)


class _FakeMouse(object):
    """只实现 ui_kit 用到的那几个鼠标事件接口，避免构造 QMouseEvent 的
    Qt5/Qt6 签名差异。"""

    def __init__(self, global_pos, button=Qt.LeftButton,
                 buttons=Qt.LeftButton):
        self._g = QPoint(*global_pos)
        self._button = button
        self._buttons = buttons
        self.accepted = False

    def button(self):
        return self._button

    def buttons(self):
        return self._buttons

    def globalPos(self):
        return self._g

    def accept(self):
        self.accepted = True


class _ClampedWindow(QWidget):
    """move() 会把 y 钳到 CLAMP_Y 以内，模拟「拖到屏幕下边缘拖不动」。"""

    CLAMP_Y = 150

    def move(self, *args):
        pos = args[0] if len(args) == 1 else QPoint(args[0], args[1])
        if pos.y() > self.CLAMP_Y:
            pos = QPoint(pos.x(), self.CLAMP_Y)
        return super().move(pos)


def _make_window(cls=QWidget):
    win = cls()
    win.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
    win.setMinimumSize(320, 300)
    lay = QVBoxLayout(win)
    bar = TitleBar("和奶龙聊天")
    lay.addWidget(bar)
    win.resize(400, 420)
    win.move(100, 80)
    win.show()
    QApplication.processEvents()
    return win, bar


class TitleBarSystemMoveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_press_hands_drag_to_window_system(self):
        """startSystemMove 成功 → 不留偏移量，Qt 不再自己搬窗口。"""
        win, bar = _make_window()
        with mock.patch.object(QWindow, "startSystemMove",
                               return_value=True) as fake:
            bar.mousePressEvent(_FakeMouse((500, 300)))
            self.assertTrue(fake.called, "标题栏按下应优先请求系统接管拖动")
        self.assertIsNone(bar._drag_offset,
                          "系统接管后不得留下自算偏移量")
        # 系统接管期间 Qt 侧的 move 事件不得再搬窗口
        before = win.pos()
        bar.mouseMoveEvent(_FakeMouse((620, 380)))
        self.assertEqual(win.pos(), before,
                         "系统接管后 Qt 不应再逐事件移动窗口")

    def test_press_falls_back_when_unsupported(self):
        """后端不支持（返回 False）→ 退回自算偏移拖动。"""
        win, bar = _make_window()
        with mock.patch.object(QWindow, "startSystemMove",
                               return_value=False):
            bar.mousePressEvent(_FakeMouse((500, 300)))
        self.assertIsNotNone(bar._drag_offset, "不支持时必须建立自算偏移")
        tl = win.frameGeometry().topLeft()
        self.assertEqual(bar._drag_offset, QPoint(500, 300) - tl)
        bar.mouseMoveEvent(_FakeMouse((560, 350)))
        # 目标 = 鼠标全局 - 偏移 = (560-400, 350-220) = (160, 130)
        self.assertEqual(win.frameGeometry().topLeft(), QPoint(160, 130))
        self.assertEqual(bar._drag_offset,
                         QPoint(560, 350) - QPoint(160, 130),
                         "每帧按实际落点重新基线（钳制时不积累偏移）")

    def test_fallback_rebaselines_so_clamp_does_not_jitter(self):
        """被边界钳住时偏移量必须每帧重新基线：位置单调、无反转。"""
        win, bar = _make_window(_ClampedWindow)
        with mock.patch.object(QWindow, "startSystemMove",
                               return_value=False):
            bar.mousePressEvent(_FakeMouse((500, 300)))
        ys = []
        y = 300
        for _ in range(12):
            y += 40
            bar.mouseMoveEvent(_FakeMouse((500, y)))
            ys.append(win.pos().y())
        self.assertTrue(all(b >= a for a, b in zip(ys, ys[1:])),
                        "拖动过程中窗口位置不得来回反转（抖动）：%r" % ys)
        self.assertTrue(all(v <= _ClampedWindow.CLAMP_Y for v in ys))
        # 反向拖回：偏移量未积累误差，窗口应立刻跟着手走
        y -= 40
        bar.mouseMoveEvent(_FakeMouse((500, y)))
        self.assertLess(win.pos().y(), _ClampedWindow.CLAMP_Y,
                        "回拖应立刻生效（偏移量被钳制时重新基线）")

    def test_no_window_handle_is_safe(self):
        win, bar = _make_window()
        with mock.patch.object(QWidget, "windowHandle", return_value=None), \
             mock.patch.object(ui_kit, "_native_perform_window_drag",
                               return_value=False):
            self.assertFalse(TitleBar._start_system_move(win))

    def test_press_falls_back_to_native_drag_when_qt_unsupported(self):
        """Qt startSystemMove 返回 False（macOS Qt5 真机的实际情形，
        2026-12-01 np_titlebar.log 实锤）→ 必须再尝试 pyobjc 原生接管；
        原生接管成功时同样不得留下自算偏移量。"""
        win, bar = _make_window()
        with mock.patch.object(QWindow, "startSystemMove",
                               return_value=False), \
             mock.patch.object(ui_kit, "_native_perform_window_drag",
                               return_value=True) as native:
            bar.mousePressEvent(_FakeMouse((500, 300)))
            self.assertTrue(native.called,
                            "Qt 不支持时必须尝试原生窗口拖动接管")
        self.assertIsNone(bar._drag_offset,
                          "原生接管后不得留下自算偏移量")

    def test_native_drag_guarded_offscreen(self):
        """离屏平台 _native_perform_window_drag 必须直接 False——
        winId 不是真 NSView，objc 调用会段错误（dnd_bridge 教训）。"""
        win, _bar = _make_window()
        self.assertFalse(ui_kit._native_perform_window_drag(win))


class ResizeRepaintGateTests(unittest.TestCase):
    """拖边缘缩放：连续 Resize 期间关整窗重绘，松手后恢复。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _wait(self, ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec_()

    def _make_styled(self):
        win = QWidget()
        win.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        apply_chat_style(win)          # 装背景板 + _WindowPolisher
        win.resize(400, 420)
        win.show()
        QApplication.processEvents()
        return win

    def test_single_resize_keeps_repaint_on(self):
        win = self._make_styled()
        # 先让上一轮的缩放闸门彻底收尾
        self._wait(400)
        win.resize(430, 450)
        QApplication.processEvents()
        self.assertTrue(win.updatesEnabled(),
                        "单次 resize（布局/显示）不得关掉重绘")
        self.assertEqual(win._ui_kit_backdrop.size(), win.size(),
                        "背景板必须跟着窗口尺寸走")

    def test_resize_burst_gates_repaint_and_recovers(self):
        win = self._make_styled()
        self._wait(400)
        for i in range(6):                    # 模拟拖动边缘的连续 Resize
            win.resize(420 + i * 8, 440 + i * 8)
            QApplication.processEvents()
        self.assertFalse(win.updatesEnabled(),
                         "连续 resize（拖边框缩放）期间应暂停整窗重绘")
        # 缩放中背景板几何仍要跟到位（恢复重绘后第一帧就是对的）
        self.assertEqual(win._ui_kit_backdrop.size(), win.size())
        self._wait(600)                       # 超过 RESIZE_IDLE_MS
        self.assertTrue(win.updatesEnabled(), "松手后必须恢复重绘")

    def test_move_burst_does_not_gate_repaint(self):
        """连续 Move（拖标题栏）**不得**冻结整窗重绘——2026-11-30 反面教材。

        曾把缩放重绘闸门推广到移动手势（拖动期间 setUpdatesEnabled
        (False)，松手收尾 update()），真机立刻反馈「拖动剧烈抖动」：
        半透明层窗口被窗口服务器搬动时依赖持续内容呈现，冻结 + 周期性
        收尾重绘在断续拖动下形成冻结↔重绘循环，观感即抖动。缩放闸门
        保留（live resize 由系统按快照缩放过渡，冻结有效且被用户验证
        「顺滑」），移动闸门必须保持关闭。
        """
        win = self._make_styled()
        self._wait(400)
        for i in range(6):                    # 模拟拖标题栏的连续 Move
            win.move(120 + i * 10, 90 + i * 4)
            QApplication.processEvents()
        self.assertTrue(win.updatesEnabled(),
                        "连续 move（拖标题栏）期间不得冻结整窗重绘")

    def test_single_move_keeps_repaint_on(self):
        """单次 move（程序摆位/贴边吸附）同样不冻结重绘。"""
        win = self._make_styled()
        self._wait(400)
        win.move(150, 110)
        QApplication.processEvents()
        self.assertTrue(win.updatesEnabled(),
                        "单次 move 不得关掉整窗重绘")


class OpaqueMacOSWindowTests(unittest.TestCase):
    """macOS 真机顶层窗口 = 不透明 + 背景板去圆角（圆角交给系统）。

    2026-12-01 四宫格二分实验（P=透明+改造 Q=透明+无边框 R=不透明+改造
    S=都不）：只有 P 抖——WA_TranslucentBackground 与 Titled 改造**组合**
    时拖动窗口位置来回跳。修法 = macOS 真机 GUI 上所有 apply_*_style
    顶层窗口改走 R 组配置。此处用 monkeypatch 模拟真机会话锁住该配置，
    防止日后“美化圆角”时误把透明属性加回来（flip-flop）。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make(self, apply_fn):
        win = QWidget()
        win.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        apply_fn(win)
        win.resize(380, 400)
        win.show()
        QApplication.processEvents()
        return win

    def test_macos_native_session_windows_are_opaque(self):
        for apply_fn, root in ((apply_chat_style, "chatRoot"),
                               (apply_nailong_style, "nailongRoot")):
            with self.subTest(apply_fn=apply_fn.__name__):
                with mock.patch.object(ui_kit, "_macos_native_gui",
                                       return_value=True):
                    win = self._make(apply_fn)
                self.assertFalse(
                    win.testAttribute(Qt.WA_TranslucentBackground),
                    "macOS 真机顶层窗口不得设 WA_TranslucentBackground"
                    "（透明×Titled 组合 = 拖动位置回弹）")
                self.assertEqual(
                    win._ui_kit_backdrop._radius, 0,
                    "macOS 上背景板应直角全幅铺满，圆角由系统绘制")
                self.assertIn(
                    "QWidget#%s { border-radius: 0px; }" % root,
                    win.styleSheet(),
                    "不透明根控件必须用平角覆盖样式清掉 stylesheet 圆角"
                    "（留 border-radius = 非矩形窗口逐帧纠偏，2026-12-01 "
                    "「更抖」的直接嫌疑之一）")

    def test_other_platforms_keep_translucent_round_corners(self):
        for apply_fn, root in ((apply_chat_style, "chatRoot"),
                               (apply_nailong_style, "nailongRoot")):
            with self.subTest(apply_fn=apply_fn.__name__):
                with mock.patch.object(ui_kit, "_macos_native_gui",
                                       return_value=False):
                    win = self._make(apply_fn)
                self.assertTrue(
                    win.testAttribute(Qt.WA_TranslucentBackground),
                    "非 macOS 仍需半透明透出四角")
                self.assertEqual(
                    win._ui_kit_backdrop._radius, 12,
                    "非 macOS 保持自绘 12px 圆角")
                self.assertNotIn(
                    "QWidget#%s { border-radius: 0px; }" % root,
                    win.styleSheet(),
                    "非 macOS 不得追加平角覆盖（stylesheet 圆角照常生效）")

    def test_apply_style_on_child_widget_is_safe(self):
        """非顶层控件走 apply_*_style 不得碰 mac 分支（mac 只在顶层分支
        赋值，2026-12-01 曾在尾部误引用炸过 NameError）。"""
        host = QWidget()
        child = QWidget(host)          # 有父 → 非顶层
        self.assertFalse(child.isWindow())
        with mock.patch.object(ui_kit, "_macos_native_gui",
                               return_value=True):
            for apply_fn in (apply_chat_style, apply_nailong_style):
                apply_fn(child)        # 不得抛异常
                self.assertFalse(child.isWindow())

    def test_offscreen_default_is_translucent(self):
        """测试环境（offscreen）不加 mock 时默认走透明路径——
        _macos_native_gui 必须把 offscreen/minimal 判为 False，
        否则上面所有依赖真实几何的测试都会串扰。"""
        self.assertFalse(ui_kit._macos_native_gui(),
                         "offscreen 平台不得被判成 macOS 真机会话")

    def test_disable_window_tabbing_switches_appkit_off(self):
        """不透明 Titled 窗口必须关掉 AppKit 自动分组，否则拖动时系统
        会对窗口做 tab 停靠评估/弹簧装载，位置被来回拽（2026-12-01
        「不透明后更抖」根因链的一环）。"""
        seen = {}

        class _FakeNSWindow(object):
            @staticmethod
            def setAllowsAutomaticWindowTabbing_(v):
                seen["v"] = v

        fake = types.ModuleType("AppKit")
        fake.NSWindow = _FakeNSWindow
        with mock.patch.dict(sys.modules, {"AppKit": fake}):
            self.assertTrue(ui_kit._disable_window_tabbing())
        self.assertIs(seen.get("v"), False,
                      "必须把 allowsAutomaticWindowTabbing 置 False")

    def test_disable_window_tabbing_no_appkit_is_safe(self):
        """非 macOS / 无 pyobjc：静默返回 False，不抛异常。"""
        # 让 `from AppKit import NSWindow` 失败
        with mock.patch.dict(sys.modules, {"AppKit": None}):
            self.assertFalse(ui_kit._disable_window_tabbing())


if __name__ == "__main__":
    unittest.main(verbosity=2)
