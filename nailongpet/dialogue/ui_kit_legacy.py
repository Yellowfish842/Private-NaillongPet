"""共享 UI 基建：奶龙设计系统、可拖动的自定义标题栏、tooltip 延迟。

设计系统的三个入口：
    QSS / apply_nailong_style(widget)   全局样式（配色、圆角、字体、控件态）
    polish_window 淡入                  窗口 show 时自动 120ms 淡入（无需调用）
    TitleBar                            无边框窗口的可拖动标题栏

v2 视觉升级要点（2026-11）：
    1. 根窗口统一奶白渐变 + 金色描边 + 圆角（此前 QWidget#nailongRoot 是
       死规则——没有任何窗口设置过该 objectName，窗口一直是系统灰底）。
       apply_nailong_style 现在会给顶层窗口自动设置 objectName 和
       WA_TranslucentBackground，圆角才能真正透出透明角。
    2. 字体栈显式声明 PingFang SC（macOS）/ 雅黑（Windows），不再依赖
       系统默认字体。
    3. 输入框、按钮、下拉、滚动条、复选框、tooltip、菜单全套控件态统一。

tooltip 方案（2026-11-25 定稿）：纯原生触发链 + NailongTooltipStyle
把唤起延迟调到 1.5s。此前试过的自研 TooltipHub（应用级 eventFilter
驱动 QToolTip）已移除——用户拍板「原来的悬停挺好的，改回上一版」。
"""
from PyQt5.QtCore import Qt, QEvent, QObject, QPropertyAnimation, \
    QEasingCurve, QTimer
from PyQt5.QtGui import QPainter, QLinearGradient, QColor, QPen, QBrush
from PyQt5.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QPushButton, QProxyStyle, QStyle)

# ============================================================================
# 设计令牌（代码里需要取色时用这些常量，QSS 中已写死同值）
# ============================================================================
INK        = "#4a3b22"    # 正文·深咖
INK_TITLE  = "#8a5a12"    # 标题·焦糖
INK_HINT   = "#b08d4f"    # 提示·浅棕
PAPER      = "#fffef8"    # 窗口纸面·奶白
PAPER_2    = "#fff3cf"    # 窗口纸面·奶油黄（渐变末端）
CARD       = "#ffffff"    # 卡片·纯白
GOLD       = "#f7c948"    # 主金色（按钮渐变深端）
GOLD_HI    = "#ffe08a"    # 主金色（按钮渐变亮端）
GOLD_DEEP  = "#e0b53f"    # 金·描边
GOLD_LINE  = "#ecd9a0"    # 金·细线（输入框/分隔线）
GOLD_FILL  = "#ffe9a8"    # 金·选中底
DANGER     = "#c0392b"    # 错误红

# ----------------------------------------------------------------------------
# 聊天窗口主题（奶龙黄设计，2026-11-29）
# 对话窗口专属：奶白→奶油黄渐变纸面 + 金色主按钮 + 橙色点缀（眉标/进行态），
# 与奶龙本体的黄色小恐龙形象同一色系。登录、大脑设置等窗口同走本主题。
# ----------------------------------------------------------------------------
BLUE        = "#2b5bd7"   # 兼容旧名：仍导出（历史调用方可能取色），不再用于聊天主题
BLUE_HI     = "#3a68e0"
BLUE_DEEP   = "#2550c4"
BLUE_LINE   = "#c9d8ee"
BLUE_FILL   = "#e8f0fd"
INK_NAVY    = "#8a5a12"   # 兼容旧名：现指向焦糖标题色
INK_BLUE    = "#4a3b22"   # 兼容旧名：现指向深咖正文色
HINT_BLUE   = "#b08d4f"   # 兼容旧名：现指向浅棕提示色
PAPER_BLUE  = "#fffef8"   # 兼容旧名：奶白（渐变起点）
PAPER_BLUE_2 = "#fff3cf"  # 兼容旧名：奶油黄（渐变末端）
EDGE_BLUE   = "#e8c96a"   # 兼容旧名：金描边
ACCENT      = "#e8862e"   # 点缀橙（眉标/生成中状态）
# 聊天主题新增令牌
LINK_GOLD   = "#a16207"   # 链接/选中文字·琥珀
ICON_GOLD   = "#c8860d"   # 图标·金褐

import sys as _sys

# 按平台选字体栈：只列当前系统真实存在的字体，避免 Qt 每次启动为缺失
# 字体做别名扫描（macOS 上没有 "Microsoft YaHei UI"，反之 Windows 没有苹方）。
if _sys.platform == "darwin":
    FONT_STACK = '"PingFang SC","Hiragino Sans GB"'
elif _sys.platform == "win32":
    FONT_STACK = '"Microsoft YaHei UI","PingFang SC"'
else:
    FONT_STACK = '"Noto Sans CJK SC","WenQuanYi Zen Hei"'

# ============================================================================
# 全局样式表
# ============================================================================
QSS = """
/* ---- 根窗口：奶白渐变 + 金描边 + 圆角（objectName 由 apply 统一设置）---- */
QWidget#nailongRoot {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #fffef8, stop:1 #fff3cf);
    border: 1px solid #e8c96a;
    border-radius: 12px;
}
/* ---- 全局字体 ---- */
QWidget { font-family: %(FONT_STACK)s; }

QLabel { color: #4a3b22; font-size: 13px; background: transparent; }
QLabel[role="title"] { font-size: 15px; font-weight: 600; color: #8a5a12; }
QLabel[role="hint"]  { color: #b08d4f; font-size: 11px; }

/* ---- 输入类：白底圆角，聚焦金描边 ---- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {
    background: #ffffff;
    border: 1px solid #e8dcb8;
    border-radius: 10px;
    padding: 5px 10px;
    color: #4a3b22;
    font-size: 13px;
    selection-background-color: #ffe9a8;
    selection-color: #4a3b22;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QComboBox:focus {
    border: 1px solid #f0b429;
    background: #fffdf4;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #fffdf5;
    border: 1px solid #e8c96a;
    border-radius: 8px;
    selection-background-color: #ffe9a8;
    selection-color: #4a3b22;
    outline: none;
}

/* ---- 按钮：金色渐变胶囊，悬停提亮，按下加深 ---- */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #ffe08a, stop:1 #f7c948);
    color: #6b4a00;
    border: 1px solid #e0b53f;
    border-radius: 10px;
    padding: 6px 18px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #ffdf7e, stop:1 #ffd45e);
    border-color: #d9a92e;
}
QPushButton:pressed { background: #f2bd3c; }
QPushButton:disabled { background: #f4ead0; color: #b7a987; border-color: #e6d9b4; }
QPushButton[role="ghost"] {
    background: #fffdf5; color: #8a5a12; font-weight: normal;
    border: 1px solid #e8c96a;
}
QPushButton[role="ghost"]:hover { background: #fff3cf; }
QPushButton[role="ghost"]:pressed { background: #ffe9a8; }

/* ---- 标题栏：底部金色发丝线 + 幽灵关闭按钮 ---- */
QWidget#titlebar { border-bottom: 1px solid #47e0b53f; }
TitleBar QPushButton {
    background: transparent; border: none; border-radius: 14px;
    color: #b08d4f; font-size: 15px; font-weight: normal; padding: 0;
}
TitleBar QPushButton:hover { background: #ffe9a8; color: #8a5a12; }

/* ---- 滑杆 ---- */
QSlider::groove:horizontal { height: 6px; background: #f1e2b6; border-radius: 3px; }
QSlider::sub-page:horizontal { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #ffd45e, stop:1 #f7c948); border-radius: 3px; }
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0;
    border-radius: 8px; background: #fffdf5; border: 2px solid #e0a92f;
}
QSlider::handle:horizontal:hover { background: #ffe9a8; }

/* ---- 滚动条：细圆角，悬停加深 ---- */
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #e3d3a4; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #d4bd7f; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 2px; }
QScrollBar::handle:horizontal { background: #e3d3a4; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: #d4bd7f; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- 复选框 ---- */
QCheckBox { color: #4a3b22; font-size: 13px; spacing: 7px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid #d8c68e; background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #e0a92f; }
QCheckBox::indicator:checked {
    background: #f7c948; border-color: #e0a92f;
    image: none;
}

/* ---- tooltip ---- */
QToolTip {
    background: #fffdf5; color: #6b4a00;
    border: 1px solid #e8c96a; border-radius: 6px;
    padding: 5px 10px; font-size: 12px;
}

/* ---- 窗口内菜单 ---- */
QMenu {
    background: #fffdf5;
    border: 1px solid #e3c878;
    border-radius: 10px;
    padding: 6px;
}
QMenu::item { padding: 7px 26px 7px 12px; border-radius: 7px; color: #4a3212; font-size: 13px; }
QMenu::item:selected { background: #ffe9a8; }
QMenu::item:pressed { background: #f7c948; }
QMenu::separator { height: 1px; background: #f0e2b6; margin: 5px 10px; }

QTextBrowser { background: transparent; border: none; }
"""
QSS = QSS % {"FONT_STACK": FONT_STACK}


# ============================================================================
# 根窗口背景板：QPainter 自绘渐变纸面 + 描边 + 圆角
# 不走 QSS 背景 —— 半透明顶层窗口的 QSS 背景在部分平台/离屏抓图下不渲染，
# QPainter 自绘（和桌宠、气泡同一套路）在任何平台都稳定。
# 颜色可参数化：默认奶金（全局主题），聊天窗口传入蓝白主题色。
# ============================================================================
class _RootBackdrop(QWidget):
    def __init__(self, parent=None, top=None, bottom=None, border=None,
                 radius=12):
        super().__init__(parent)
        self._top = QColor(top or PAPER)
        self._bottom = QColor(bottom or PAPER_2)
        self._border = QColor(border or "#e8c96a")
        self._radius = radius

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, self._top)
        grad.setColorAt(1.0, self._bottom)
        p.setPen(QPen(self._border, 1))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1),
                          self._radius, self._radius)


# ============================================================================
# macOS 原生窗口改造：自定义标题栏窗口在系统眼里仍是「普通窗口」
# （CapsLock 切中/英等系统级输入功能只认带 Titled 掩码的 NSWindow）
# ============================================================================
# NSWindowStyleMask：Titled|Closable|Miniaturizable|Resizable|FullSizeContentView
_MACOS_TITLED_MASK = 1 | 2 | 4 | 8 | (1 << 15)


def _disable_window_tabbing():
    """全局关掉 AppKit 自动窗口分组（macOS 10.12+ automatic window tabbing）。

    2026-12-01「不透明+改造」上线后用户反馈抖动**更剧烈**：窗口一旦变成
    不透明 Titled，AppKit 就把它当「可以分组的普通窗口」——拖动会话中
    持续做 tab 停靠评估/弹簧装载，位置被系统来回拽。半透明窗口没有
    可画 tab 栏的标题栏区域，此前从未触发这条路径；P/Q/R/S 对比实验
    的 harness 进程全局关过本开关，所以实验里的 R 组顺滑。
    """
    try:
        from AppKit import NSWindow
        NSWindow.setAllowsAutomaticWindowTabbing_(False)
        return True
    except Exception:
        return False


def _indent_titlebar_for_traffic_lights(widget):
    """mac 红绿灯保留显示时，把自绘 TitleBar 左侧留白加宽避免被压住。

    2026-12-07 用户要求「mac 兼容：左上角有关闭/缩小键」——classic 版
    不再隐藏系统红绿灯，则自绘标题栏（头像 + 标题从左侧 14px 起排）
    会和三颗按钮重叠，统一让出 80px 左margin。幂等，可重复调用。
    """
    bar = widget.findChild(QWidget, "titlebar")
    if bar is not None and bar.layout() is not None:
        bar.layout().setContentsMargins(80, 0, 10, 0)


def apply_macos_native_titled(widget, show_traffic_lights=False):
    """把 Qt 无边框窗口原生改造成「标题栏被藏起来的普通 NSWindow」（幂等）。

    背景（2026-11-28 排查）：Qt.FramelessWindowHint 会把 NSWindow 的
    Titled 掩码位去掉（纯无边框窗口）。macOS 的「大写锁定键切换中/英」
    由系统 TextInputMenuAgent 执行，只对普通（带 Titled 掩码）窗口生效
    ——此前依次试过 QNSPanel（Qt.Dialog 所致）和无边框 QNSWindow，聚焦
    时按 CapsLock 都直接落成大写锁定（真机两次复现）。Electron/VS Code
    的自定义标题栏窗口之所以正常，是因为它们保留 Titled 掩码，只把标题
    栏视觉上藏掉。

    本函数做同样的原生改造（外观完全不变）：
      - styleMask := Titled|Closable|Miniaturizable|Resizable|FullSizeContentView
      - 标题文字隐藏 + 标题栏透明（内容仍铺满整个窗口）
      - 红绿灯按钮：show_traffic_lights=True 时保留关闭+缩小两键（mac
        原生窗口控制，2026-12-07 用户要求；绿色缩放隐藏，缩放靠拖边），
        自绘标题栏自动让位；False 时全部隐藏（旧行为）

    仅 macOS 且 pyobjc 可用时生效；无头平台（offscreen/minimal）必须跳过
    ——winId 不是真 NSView 指针，objc 调用会段错误（同 dnd_bridge 教训）。
    """
    import os
    if _sys.platform != "darwin":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False
    _disable_window_tabbing()      # 不透明 Titled 窗拖动防拽（见函数注释）
    _install_press_monitor()       # 缓存左键 NSEvent 供原生拖动接管
    if show_traffic_lights:
        _indent_titlebar_for_traffic_lights(widget)
    try:
        import objc
        view = objc.objc_object(c_void_p=int(widget.winId()))
        win = view.window()
        if win is None:
            return False
        mask = int(win.styleMask())
        already = bool(mask & 1) and bool(mask & (1 << 15))
        if not already:
            win.setStyleMask_(_MACOS_TITLED_MASK)
        try:
            win.setTabbingMode_(2)   # NSWindowTabbingModeDisallowed（双保险）
        except Exception:
            pass
        win.setTitlebarAppearsTransparent_(True)
        try:
            win.setTitleVisibility_(1)   # NSWindowTitleHidden
        except Exception:
            pass
        for which in (0, 1, 2):          # close / miniaturize / zoom 按钮
            try:
                btn = win.standardWindowButton_(which)
                if btn is None:
                    continue
                if not show_traffic_lights:
                    btn.setHidden_(True)
                elif which == 2:
                    # 绿色缩放钮隐藏：自绘标题栏窗口缩放全靠拖边 + 保留
                    # Resizable 掩码（CapsLock/尺寸记忆依赖），只留用户
                    # 点名要的「关闭 + 缩小」两键（2026-12-07）。
                    btn.setHidden_(True)
                else:
                    btn.setHidden_(False)
            except Exception:
                pass
        return True
    except Exception:
        return False


# ============================================================================
# 窗口淡入（show 时自动播放）+ 拖动边缘缩放期间的重绘闸门
# ============================================================================
class _WindowPolisher(QObject):
    """挂在顶层窗口上：show 播放 120ms 淡入；resize 同步背景板尺寸，并把
    「拖动边缘缩放」的逐像素整窗重绘压成松手后的一次收尾重绘。

    为什么需要闸门（2026-11-30 用户反馈「拖动边框大量抖动」）：
    顶层窗口是 WA_TranslucentBackground + 半透明层 + 自绘圆角背景板，
    原生 Resizable 掩码（apply_macos_native_titled 为 CapsLock 中英切换
    补回来的）让 macOS 在缩放时**每 1px** 回灌一次 Resize——每帧都要重排
    文档 + 重绘渐变背景板 + 重画整屏气泡，主线程跟不上合成节拍，画面
    就表现为拖边框时的高频抖动/撕裂。缩放中关掉整窗重绘（内容由窗口
    服务器按旧位图过渡），松手 160ms 后一次性重绘，观感即恢复顺滑。
    """

    RESIZE_IDLE_MS = 160   # 连续 Resize 静默这么久 = 用户已松手
    RESIZE_BURST = 2       # 第 2 次连续 Resize 才关重绘，单次 resize 不误伤

    def __init__(self, widget, backdrop):
        super().__init__(widget)
        self._widget = widget
        self._backdrop = backdrop
        self._anim = None
        self._resize_seq = 0
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(self.RESIZE_IDLE_MS)
        self._resize_timer.timeout.connect(self._resize_settled)

    def eventFilter(self, obj, event):
        if obj is not self._widget:
            return False
        et = event.type()
        if et == QEvent.Show:
            # 每次显示前确保窗口是「原生普通窗口」身份（CapsLock 中英
            # 切换等系统功能依赖 Titled 掩码；幂等，见函数注释）。
            # 带自绘 TitleBar 的对话/设置窗保留 mac 红绿灯（2026-12-07
            # 用户要求 mac 兼容的关闭/缩小键），标题栏自动让位。
            bar = self._widget.findChild(QWidget, "titlebar")
            apply_macos_native_titled(self._widget,
                                      show_traffic_lights=bar is not None)
            self._fade()
        elif et == QEvent.Resize:
            if self._backdrop is not None:
                self._backdrop.setGeometry(self._widget.rect())
            self._throttle_repaint_while_resizing()
        elif et == QEvent.Close:
            self._resize_timer.stop()
            self._resize_settled()
        return False

    def _throttle_repaint_while_resizing(self):
        """缩放过程中暂停整窗重绘（只在连续 Resize 时生效）。"""
        w = self._widget
        self._resize_seq += 1
        self._resize_timer.start(self.RESIZE_IDLE_MS)
        if self._resize_seq < self.RESIZE_BURST:
            return
        try:
            if w.updatesEnabled():
                w.setUpdatesEnabled(False)
        except RuntimeError:
            pass   # 窗口已销毁

    def _resize_settled(self):
        """松手收尾：恢复重绘并整体刷一次（背景板 + 文档按新尺寸重排）。"""
        self._resize_seq = 0
        try:
            w = self._widget
        except RuntimeError:
            return
        try:
            if not w.updatesEnabled():
                w.setUpdatesEnabled(True)
            w.update()
        except RuntimeError:
            pass   # 窗口已销毁

    def _fade(self):
        w = self._widget
        if self._anim is not None:
            try:
                self._anim.stop()   # 上一段淡入还在播：先停，避免两个动画打架
            except RuntimeError:
                pass                # 旧动画已被 DeleteWhenStopped 回收
        self._anim = QPropertyAnimation(w, b"windowOpacity", w)
        self._anim.setDuration(120)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.start(QPropertyAnimation.DeleteWhenStopped)


def _macos_native_gui():
    """真实 macOS 图形会话（非 offscreen/minimal 离屏）。"""
    import os
    return (_sys.platform == "darwin" and
            os.environ.get("QT_QPA_PLATFORM", "").lower()
            not in ("offscreen", "minimal"))


def _tl_diag(msg):
    """TitleBar 拖动探针日志（NP_TL_DIAG=1 时启用，平时零开销）。

    2026-12-01 排查「越拖越抖」：外部采样已实锤拖动中窗口以 ~1.5s
    周期 ±300px 摆动（np_watch_drag.py），需要进程内证据判断走的
    哪条拖动路径、move 目标与实际落点的滞后。日志：/tmp/np_titlebar.log
    """
    import os
    import time
    if os.environ.get("NP_TL_DIAG") != "1":
        return
    try:
        with open("/tmp/np_titlebar.log", "a") as f:
            f.write("%.3f %s\n" % (time.time(), msg))
    except OSError:
        pass


def _native_perform_window_drag(win):
    """Qt5 cocoa 不支持 startSystemMove 时，用 pyobjc 请 AppKit 接管拖动。

    2026-12-01 真机诊断实锤（np_titlebar.log）：Qt 5.15 的
    `QWindow::startSystemMove()` 在 macOS 真机**一直返回 False**
    （QCocoaWindow 要求 `[NSApp currentEvent]` 恰为按下/拖拽事件，
    Qt 分发到 QWidget 时常已不满足；Qt 6 才改用缓存事件修复）。于是
    拖动全程走 Qt 侧逐帧 `move()`：聊天窗每次 move 触发整文档布局，
    主线程跟不上 → 光标-窗口滞后实测 265px、路径过冲 25%，且积压
    随拖动时间增长——即用户反馈的「刚开始还好，之后越来越抖」。
    harness 轻内容下该路径勉强顺滑，掩盖了问题。

    `performWindowDragWithEvent:` 是 Qt6 cocoa startSystemMove 的同一
    原生机制（Electron/VS Code 自定义标题栏标准做法）：AppKit 跑拖动
    跟踪循环，窗口按显示刷新率跟手，与主线程忙闲无关。**调用会阻塞
    到用户松手**，返回即代表本次拖动结束。

    事件来源两级：`NSApp.currentEvent`（理想情况）→ 失败用**本地事件
    监视器缓存**的最近左键按下（`_install_press_monitor`）。第二级是
    必需的：真机实测 Qt 分发到 QWidget 时 currentEvent 常已变成无关
    类型（np_titlebar.log：`native-drag skip ev=34`）。
    """
    import os
    import time as _time
    if _sys.platform != "darwin":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False    # winId 不是真 NSView，objc 调用会段错误
    try:
        import objc
        from AppKit import NSApplication
        ev = NSApplication.sharedApplication().currentEvent()
        # 1 = NSEventTypeLeftMouseDown, 6 = NSEventTypeLeftMouseDragged
        if ev is None or int(ev.type()) not in (1, 6):
            cache = _NP_LAST_DOWN
            if (cache["ev"] is not None
                    and _time.time() - cache["t"] < 1.0):
                ev = cache["ev"]      # 监视器缓存的本次左键按下
                _tl_diag("native-drag use-cached ev=%d" % int(ev.type()))
            else:
                _tl_diag("native-drag skip ev=%s" %
                         (None if ev is None else int(ev.type())))
                return False
        view = objc.objc_object(c_void_p=int(win.winId()))
        nswin = view.window()
        if nswin is None:
            return False
        _disable_window_tabbing()
        _tl_diag("native-drag go")
        nswin.performWindowDragWithEvent_(ev)   # 阻塞至松手
        _tl_diag("native-drag done pos=%s" % win.pos())
        return True
    except Exception as exc:                    # pragma: no cover
        _tl_diag("native-drag err %r" % exc)
        return False


# 本地事件监视器缓存：{(最近左键按下/拖拽 NSEvent), 记录时间}
_NP_LAST_DOWN = {"ev": None, "t": 0.0}
_NP_MONITOR_TOKEN = [None]


def _install_press_monitor():
    """装一次 AppKit 本地事件监视器，缓存最近的左键按下/拖拽事件。

    监视器在 AppKit 分发层同步触发——早于（且不晚于）Qt 把事件分发到
    QWidget，所以 TitleBar.mousePressEvent 里拿到的缓存就是本次手势的
    真 NSEvent。不拦截事件（原样返回），对 Qt 行为零影响。
    """
    if _NP_MONITOR_TOKEN[0] is not None:
        return True
    try:
        from AppKit import NSEvent
        import time as _time

        def _handler(nsevent):
            try:
                _NP_LAST_DOWN["ev"] = nsevent
                _NP_LAST_DOWN["t"] = _time.time()
            except Exception:
                pass
            return nsevent
        mask = (1 << 1) | (1 << 6)   # leftMouseDown | leftMouseDragged
        _NP_MONITOR_TOKEN[0] = (
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                mask, _handler))
        return _NP_MONITOR_TOKEN[0] is not None
    except Exception:
        return False


def apply_nailong_style(widget):
    """应用奶龙设计系统。

    顶层窗口会额外获得：
      - _RootBackdrop 背景板（渐变纸面 + 金描边；macOS 上直角全幅铺满，
        圆角/阴影交给系统；其他平台自绘 12px 圆角）
      - show 时 120ms 淡入
      - 非 macOS：WA_TranslucentBackground（让自绘圆角外四角透明）
    非顶层控件只应用样式表，行为不变。

    macOS 顶层窗口**不再半透明**（2026-12-01 修复「拖动窗口位置来回弹」）：
    用户四宫格二分实验实锤——WA_TranslucentBackground 与
    apply_macos_native_titled（CapsLock 中英切换必需的 Titled 掩码）**组合**
    时，拖动任何方式（系统接管/Qt 增量/限速）窗口位置都来回跳；单独去掉
    任一个都顺滑。macOS 11+ 的 Titled 窗口自带系统圆角 + 原生阴影，
    半透明自绘圆角已无必要，改走「不透明 + 系统圆角」路径（= 实验中
    顺滑的 R 组）。
    """
    backdrop = None
    mac = False
    if widget.isWindow():
        widget.setObjectName("nailongRoot")
        mac = _macos_native_gui()
        widget.setAttribute(Qt.WA_TranslucentBackground, not mac)
        backdrop = _RootBackdrop(widget, radius=0 if mac else 12)
        backdrop.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        backdrop.lower()
        widget._ui_kit_backdrop = backdrop
        polisher = _WindowPolisher(widget, backdrop)
        widget.installEventFilter(polisher)
        # 保住 Python 引用：eventFilter 挂在 widget 上但 polisher 的父对象也是
        # widget，C++ 侧生命周期已绑定；这里再存一个属性防 PyQt 侧提前回收。
        widget._ui_kit_polisher = polisher
    if mac:
        # 不透明窗口的根样式必须去 stylesheet 圆角：留着 border-radius
        # 会让 Qt 按非矩形窗口算遮罩/不透明区，等于变相回到半透明的
        # 逐帧纠偏（实验 R 组就是用平角覆盖样式才顺滑的）。
        widget.setStyleSheet(QSS + "\nQWidget#nailongRoot {"
                             " border-radius: 0px; }")
    else:
        widget.setStyleSheet(QSS)


# ============================================================================
# 聊天窗口主题（奶龙黄设计）：结构与全局 QSS 一一对应，同走奶龙金色系，
# 并额外定义输入卡片 #inputCard（白底圆角容器，输入区套壳用）。
# ============================================================================
QSS_CHAT = """
/* ---- 根窗口：奶白→奶油黄渐变 + 金描边 + 圆角 ---- */
QWidget#chatRoot {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 %(PAPER_BLUE)s, stop:1 %(PAPER_BLUE_2)s);
    border: 1px solid %(EDGE_BLUE)s;
    border-radius: 12px;
}
/* ---- 全局字体 ---- */
QWidget { font-family: %(FONT_STACK)s; }

QLabel { color: %(INK_BLUE)s; font-size: 13px; background: transparent; }
QLabel[role="title"] { font-size: 15px; font-weight: 700; color: %(INK_NAVY)s; }
QLabel[role="hint"]  { color: %(HINT_BLUE)s; font-size: 11px; }

/* ---- 输入卡片：白底圆角容器（输入框 + 附件/发送按钮套壳）---- */
QWidget#inputCard {
    background: #ffffff;
    border: 1px solid #f0e2b6;
    border-radius: 14px;
}
QWidget#inputCard QTextEdit {
    background: transparent; border: none; border-radius: 0;
    padding: 4px 2px;
}
QWidget#inputCard QTextEdit:focus { border: none; }

/* ---- 输入类：白底圆角，聚焦金描边 ---- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {
    background: #ffffff;
    border: 1px solid #e8dcb8;
    border-radius: 10px;
    padding: 5px 10px;
    color: %(INK_BLUE)s;
    font-size: 13px;
    selection-background-color: %(GOLD_FILL)s;
    selection-color: %(INK_BLUE)s;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QComboBox:focus {
    border: 1px solid #f0b429;
    background: #fffdf4;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #fffdf5;
    border: 1px solid %(EDGE_BLUE)s;
    border-radius: 8px;
    selection-background-color: %(GOLD_FILL)s;
    selection-color: %(INK_BLUE)s;
    outline: none;
}

/* ---- 主按钮：金色渐变胶囊，悬停提亮，按下加深 ---- */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 %(GOLD_HI)s, stop:1 %(GOLD)s);
    color: #6b4a00;
    border: 1px solid %(GOLD_DEEP)s;
    border-radius: 10px;
    padding: 6px 18px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #ffdf7e, stop:1 #ffd45e);
    border-color: #d9a92e;
}
QPushButton:pressed { background: #f2bd3c; }
QPushButton:disabled { background: #f4ead0; color: #b7a987; border-color: #e6d9b4; }
/* 幽灵按钮：奶白底焦糖字金细线（工具行/收起条） */
QPushButton[role="ghost"] {
    background: #fffdf5; color: %(INK_NAVY)s; font-weight: 600;
    border: 1px solid %(EDGE_BLUE)s;
}
QPushButton[role="ghost"]:hover { background: #fff3cf; }
QPushButton[role="ghost"]:pressed { background: %(GOLD_FILL)s; }
/* 柔和方块（输入卡片内的附件按钮）：淡奶黄底无边框 */
QPushButton[role="soft"] {
    background: #fff7e0; color: %(ICON_GOLD)s; font-weight: 600;
    border: 1px solid #f3e5bb;
    border-radius: 10px;
}
QPushButton[role="soft"]:hover { background: %(GOLD_FILL)s; }
QPushButton[role="soft"]:pressed { background: #ffe9a8; }
/* 幽灵工具按钮（QToolButton 版，侧栏收起条用） */
QToolButton[role="ghost"] {
    background: #fffdf5; color: %(INK_NAVY)s; border: 1px solid %(EDGE_BLUE)s;
    border-radius: 8px; font-size: 11px; font-weight: 600; padding: 4px 2px;
}
QToolButton[role="ghost"]:hover { background: #fff3cf; }
QToolButton[role="ghost"]:pressed { background: %(GOLD_FILL)s; }

/* ---- 标题栏：底部金色发丝线 + 幽灵关闭按钮 ---- */
QWidget#titlebar { border-bottom: 1px solid #47e0b53f; }
TitleBar QPushButton {
    background: transparent; border: none; border-radius: 14px;
    color: %(HINT_BLUE)s; font-size: 15px; font-weight: normal; padding: 0;
}
TitleBar QPushButton:hover { background: %(GOLD_FILL)s; color: %(INK_NAVY)s; }

/* ---- 滑杆 ---- */
QSlider::groove:horizontal { height: 6px; background: #f1e2b6; border-radius: 3px; }
QSlider::sub-page:horizontal { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #ffd45e, stop:1 %(GOLD)s); border-radius: 3px; }
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0;
    border-radius: 8px; background: #fffdf5; border: 2px solid #e0a92f;
}
QSlider::handle:horizontal:hover { background: %(GOLD_FILL)s; }

/* ---- 滚动条：细圆角，悬停加深 ---- */
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #e3d3a4; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #d4bd7f; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 2px; }
QScrollBar::handle:horizontal { background: #e3d3a4; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: #d4bd7f; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- 复选框 ---- */
QCheckBox { color: %(INK_BLUE)s; font-size: 13px; spacing: 7px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid #d8c68e; background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #e0a92f; }
QCheckBox::indicator:checked {
    background: %(GOLD)s; border-color: %(GOLD_DEEP)s;
    image: none;
}

/* ---- tooltip ---- */
QToolTip {
    background: #fffdf5; color: #6b4a00;
    border: 1px solid %(EDGE_BLUE)s; border-radius: 6px;
    padding: 5px 10px; font-size: 12px;
}

/* ---- 窗口内菜单 ---- */
QMenu {
    background: #fffdf5;
    border: 1px solid #e3c878;
    border-radius: 10px;
    padding: 6px;
}
QMenu::item { padding: 7px 26px 7px 12px; border-radius: 7px; color: #4a3212; font-size: 13px; }
QMenu::item:selected { background: %(GOLD_FILL)s; }
QMenu::item:pressed { background: %(GOLD)s; }
QMenu::separator { height: 1px; background: #f0e2b6; margin: 5px 10px; }

QTextBrowser { background: transparent; border: none; }
"""
QSS_CHAT = QSS_CHAT % {
    "FONT_STACK": FONT_STACK,
    "PAPER_BLUE": PAPER_BLUE, "PAPER_BLUE_2": PAPER_BLUE_2,
    "EDGE_BLUE": EDGE_BLUE, "INK_BLUE": INK_BLUE, "INK_NAVY": INK_NAVY,
    "HINT_BLUE": HINT_BLUE, "GOLD": GOLD, "GOLD_HI": GOLD_HI,
    "GOLD_DEEP": GOLD_DEEP, "GOLD_FILL": GOLD_FILL, "ICON_GOLD": ICON_GOLD,
}


def apply_chat_style(widget):
    """聊天窗口专属主题（奶龙黄设计）。

    与 apply_nailong_style 同一套机制：顶层窗口获得 _RootBackdrop
    背景板（奶白→奶油黄渐变 + 金描边）、show 时 120ms 淡入；样式表换
    成 QSS_CHAT。顶层窗口背景透明度策略同 apply_nailong_style：
    macOS 真机走「不透明 + 系统圆角」（拖动防抖，见 2026-12-01 记录），
    其他平台保持半透明 + 自绘 12px 圆角。
    """
    backdrop = None
    mac = False
    if widget.isWindow():
        widget.setObjectName("chatRoot")
        mac = _macos_native_gui()
        widget.setAttribute(Qt.WA_TranslucentBackground, not mac)
        backdrop = _RootBackdrop(widget, top=PAPER_BLUE, bottom=PAPER_BLUE_2,
                                 border=EDGE_BLUE, radius=0 if mac else 12)
        backdrop.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        backdrop.lower()
        widget._ui_kit_backdrop = backdrop
        polisher = _WindowPolisher(widget, backdrop)
        widget.installEventFilter(polisher)
        widget._ui_kit_polisher = polisher
    if mac:
        # 去 stylesheet 圆角，理由同 apply_nailong_style（防非矩形窗口
        # 逐帧纠偏；实验 R 组即平角覆盖样式）。
        widget.setStyleSheet(QSS_CHAT + "\nQWidget#chatRoot {"
                             " border-radius: 0px; }")
    else:
        widget.setStyleSheet(QSS_CHAT)


class NailongTooltipStyle(QProxyStyle):
    """原生 tooltip 唤起延迟 1.5s（上一版悬停简介方案，用户拍板保留）。"""

    WAKE_UP_MS = 1500

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.SH_ToolTip_WakeUpDelay:
            return self.WAKE_UP_MS
        return super().styleHint(hint, option, widget, returnData)


class TitleBar(QWidget):
    """无边框窗口的可拖动标题栏：奶龙头像 + 标题 + 可选按钮。"""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("titlebar")
        self._drag_offset = None
        self.setFixedHeight(42)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(8)

        # 标题图标：奶龙圆角头像（替代彩色 emoji；素材缺失时隐藏）
        icon = QLabel()
        pm = None
        try:
            try:
                from . import avatar as _avatar_mod
            except ImportError:
                import avatar as _avatar_mod
            pm = _avatar_mod.rounded_pixmap(22)
        except Exception:
            pm = None
        if pm is not None and not pm.isNull():
            icon.setPixmap(pm)
            icon.setFixedSize(22, 22)
        else:
            icon.hide()
        icon.setStyleSheet("border:none; background:transparent;")
        lay.addWidget(icon)

        self.lbl_title = QLabel(title)
        self.lbl_title.setProperty("role", "title")
        lay.addWidget(self.lbl_title)
        lay.addStretch(1)

    def add_button(self, btn):
        """在标题栏右侧追加按钮（在窗口 show 之前调用）。"""
        self.layout().addWidget(btn)

    # 拖动：按住标题栏移动整个窗口
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        win = self.window()
        # 优先把拖动交给窗口系统：Windows/X11 走 Qt 的 startSystemMove；
        # macOS 真机走 pyobjc 原生 performWindowDragWithEvent_（Qt5 cocoa
        # 不支持 startSystemMove，2026-12-01 诊断，见
        # `_native_perform_window_drag`）。由窗口系统搬窗，Qt 不再
        # 每个鼠标事件 move() 一次，也就不存在「Qt 摆位 ↔ 系统回灌几何」
        # 互相纠偏的高频抖动（2026-11-30 用户反馈「AI 对话拖边框/标题栏
        # 大量抖动」的主因之一——无边框窗口的 NSWindow 掩码被原生改回
        # Titled 后，自算 move 与系统 KVO 通知是两套几何账本）。
        # 两级都不支持时才退回下面的自算拖动。
        ok = self._start_system_move(win)
        _tl_diag("press sys=%s gpos=%s winpos=%s" % (
            ok, e.globalPos(), win.pos()))
        if ok:
            self._drag_offset = None
            e.accept()
            return
        self._drag_offset = e.globalPos() - win.frameGeometry().topLeft()
        e.accept()

    @staticmethod
    def _start_system_move(win):
        """请求窗口系统接管本次拖动；成功返回 True。

        两级：先问 Qt（Windows/X11 直接支持；macOS 在 Qt5 恒为 False）；
        不行再走 pyobjc 原生接管（真机 macOS 的实际生效路径，见
        `_native_perform_window_drag` 注释的 2026-12-01 诊断）。
        两级都失败（Linux 老后端 / 无 pyobjc）才由调用方退回自算拖动。
        """
        try:
            wh = win.windowHandle()
            if wh is not None and wh.startSystemMove():
                return True
        except Exception:
            pass
        return _native_perform_window_drag(win)

    def mouseMoveEvent(self, e):
        if self._drag_offset is None:
            _tl_diag("move-sys gpos=%s winpos=%s" % (
                e.globalPos(), self.window().pos()))
            return
        win = self.window()
        target = e.globalPos() - self._drag_offset
        drag_to = getattr(win, "_drag_chat_window", None)
        if drag_to is not None:
            drag_to(target.x(), target.y())
        else:
            # 仅保留给其他无边框窗口；ChatWindow 必须走边界控制。
            win.move(target)
        # 每帧按窗口「实际落点」重新基线：被屏幕边界钳制时偏移量不会
        # 越积越多（旧写法积累到一定量就出现回弹/抖动）。
        self._drag_offset = e.globalPos() - win.frameGeometry().topLeft()
        _tl_diag("move-fb gpos=%s tgt=%s after=%s" % (
            e.globalPos(), target, win.pos()))
        e.accept()

    def mouseReleaseEvent(self, e):
        _tl_diag("release winpos=%s offset_was=%s" % (
            self.window().pos(), self._drag_offset))
        self._drag_offset = None
        e.accept()

    def mouseDoubleClickEvent(self, e):
        e.accept()   # 双击不做事，防止误触
