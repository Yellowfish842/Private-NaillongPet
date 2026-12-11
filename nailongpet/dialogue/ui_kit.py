"""奶龙窗口皮肤：主题令牌、QSS、可拖动标题栏、淡入与原生标题栏适配。

同一套控件树按主题上色：
    classic  奶白→奶油黄渐变 + 金描边 + 自定义标题栏
    minimal  Qt 原生外观，只保留 tooltip 延迟
"""
from __future__ import annotations

import os
import sys

from PyQt5.QtCore import (
    Qt, QEvent, QObject, QPropertyAnimation, QEasingCurve, QTimer)
from PyQt5.QtGui import QPainter, QLinearGradient, QColor, QPen, QBrush
from PyQt5.QtWidgets import QWidget, QHBoxLayout, QLabel, QProxyStyle, QStyle

CLASSIC = "classic"
MINIMAL = "minimal"

PALETTE = {
    "paper": "#fffef8",
    "paper2": "#fff3cf",
    "border": "#e8c96a",
    "ink": "#4a3b22",
    "title": "#8a5a12",
    "hint": "#b08d4f",
    "gold": "#f7c948",
    "gold_hi": "#ffe08a",
    "gold_deep": "#e0b53f",
    "gold_fill": "#ffe9a8",
    "icon": "#c8860d",
    "card": "#ffffff",
    "accent": "#e8862e",
    "link": "#a16207",
    "chip_bg": "#fdf6e3",
    "bubble_ai_bg": "#ffffff",
    "bubble_ai_edge": "#f0e2b6",
    "bubble_me_bg": "#fff3c9",
    "bubble_me_edge": "#f2d78f",
    "bubble_err_bg": "#fdecec",
    "soft_bg": "#fff7e0",
    "muted": "#a8946a",
}

# 聊天正文/气泡用的颜色别名，全部派生自 PALETTE，避免第二份色表。
PAPER = PALETTE["paper"]
PAPER_2 = PALETTE["paper2"]
EDGE = PALETTE["border"]
INK = PALETTE["ink"]
INK_TITLE = PALETTE["title"]
HINT = PALETTE["hint"]
GOLD = PALETTE["gold"]
GOLD_HI = PALETTE["gold_hi"]
GOLD_DEEP = PALETTE["gold_deep"]
GOLD_FILL = PALETTE["gold_fill"]
ACCENT = PALETTE["accent"]
LINK_GOLD = PALETTE["link"]
ICON_GOLD = PALETTE["icon"]
CHIP_LINK = PALETTE["title"]
CHIP_BG = PALETTE["chip_bg"]
BUBBLE_AI_BG = PALETTE["bubble_ai_bg"]
BUBBLE_AI_EDGE = PALETTE["bubble_ai_edge"]
BUBBLE_ME_BG = PALETTE["bubble_me_bg"]
BUBBLE_ME_EDGE = PALETTE["bubble_me_edge"]
BUBBLE_ERR_BG = PALETTE["bubble_err_bg"]
SOFT_BG = PALETTE["soft_bg"]
MUTED_CLASSIC = PALETTE["muted"]
MUTED_MINIMAL = "#8a97b0"


def classic_bubble_body(role, inner, error=False, pending=False,
                        color="#4a3b22"):
    if role == "assistant" and not error and not pending:
        return ('<table width="100%%" cellspacing="0" cellpadding="8" '
                'border="1" bordercolor="%s" bgcolor="%s">'
                '<tr><td>%s</td></tr></table>'
                % (BUBBLE_AI_EDGE, BUBBLE_AI_BG, inner))
    if role == "user" and not error:
        return ('<table align="right" width="72%%" cellspacing="0" '
                'cellpadding="8" border="1" bordercolor="%s" '
                'bgcolor="%s"><tr><td><span style="color:%s;">'
                '%s</span></td></tr></table>'
                % (BUBBLE_ME_EDGE, BUBBLE_ME_BG, color, inner))
    bg = BUBBLE_ERR_BG if error else SOFT_BG
    return '<span style="background-color:%s; color:%s;">%s</span>' % (
        bg, color, inner)

if sys.platform == "darwin":
    FONT_STACK = '"PingFang SC","Hiragino Sans GB"'
elif sys.platform == "win32":
    FONT_STACK = '"Microsoft YaHei UI","PingFang SC"'
else:
    FONT_STACK = '"Noto Sans CJK SC","WenQuanYi Zen Hei"'

QSS_CHAT = """
/* ---- 根窗口：奶白→奶油黄渐变 + 金描边 + 圆角 ---- */
QWidget#chatRoot {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 %(paper)s, stop:1 %(paper2)s);
    border: 1px solid %(border)s;
    border-radius: 12px;
}
/* ---- 全局字体 ---- */
QWidget { font-family: %(FONT_STACK)s; }

QLabel { color: %(ink)s; font-size: 13px; background: transparent; }
QLabel[role="title"] { font-size: 15px; font-weight: 700; color: %(title)s; }
QLabel[role="hint"]  { color: %(hint)s; font-size: 11px; }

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
    color: %(ink)s;
    font-size: 13px;
    selection-background-color: %(gold_fill)s;
    selection-color: %(ink)s;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QComboBox:focus {
    border: 1px solid #f0b429;
    background: #fffdf4;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #fffdf5;
    border: 1px solid %(border)s;
    border-radius: 8px;
    selection-background-color: %(gold_fill)s;
    selection-color: %(ink)s;
    outline: none;
}

/* ---- 主按钮：金色渐变胶囊，悬停提亮，按下加深 ---- */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 %(gold_hi)s, stop:1 %(gold)s);
    color: #6b4a00;
    border: 1px solid %(gold_deep)s;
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
    background: #fffdf5; color: %(title)s; font-weight: 600;
    border: 1px solid %(border)s;
}
QPushButton[role="ghost"]:hover { background: #fff3cf; }
QPushButton[role="ghost"]:pressed { background: %(gold_fill)s; }
QPushButton[role="soft"] {
    background: #fff7e0; color: %(icon)s; font-weight: 600;
    border: 1px solid #f3e5bb;
    border-radius: 10px;
}
QPushButton[role="soft"]:hover { background: %(gold_fill)s; }
QPushButton[role="soft"]:pressed { background: #ffe9a8; }
QToolButton[role="ghost"] {
    background: #fffdf5; color: %(title)s; border: 1px solid %(border)s;
    border-radius: 8px; font-size: 11px; font-weight: 600; padding: 4px 2px;
}
QToolButton[role="ghost"]:hover { background: #fff3cf; }
QToolButton[role="ghost"]:pressed { background: %(gold_fill)s; }
QToolButton[role="bare"] {
    background: transparent; border: none; color: %(hint)s; font-size: 15px;
}
QToolButton[role="bare"]:hover { background: %(gold_fill)s; border-radius: 6px; }

/* ---- 标题栏：底部金色发丝线 + 幽灵关闭按钮 ---- */
QWidget#titlebar { border-bottom: 1px solid #e0b53f; }
TitleBar QPushButton {
    background: transparent; border: none; border-radius: 14px;
    color: %(hint)s; font-size: 15px; font-weight: normal; padding: 0;
}
TitleBar QPushButton:hover { background: %(gold_fill)s; color: %(title)s; }

/* ---- 滑杆 ---- */
QSlider::groove:horizontal { height: 6px; background: #f1e2b6; border-radius: 3px; }
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #ffd45e, stop:1 %(gold)s);
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0;
    border-radius: 8px; background: #fffdf5; border: 2px solid #e0a92f;
}
QSlider::handle:horizontal:hover { background: %(gold_fill)s; }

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
QCheckBox { color: %(ink)s; font-size: 13px; spacing: 7px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid #d8c68e; background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #e0a92f; }
QCheckBox::indicator:checked {
    background: %(gold)s; border-color: %(gold_deep)s;
    image: none;
}

/* ---- tooltip ---- */
QToolTip {
    background: #fffdf5; color: #6b4a00;
    border: 1px solid %(border)s; border-radius: 6px;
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
QMenu::item:selected { background: %(gold_fill)s; }
QMenu::item:pressed { background: %(gold)s; }
QMenu::separator { height: 1px; background: #f0e2b6; margin: 5px 10px; }

QTextBrowser { background: transparent; border: none; }
""" % dict(PALETTE, FONT_STACK=FONT_STACK)


def resolve_theme(theme=None):
    if theme in (CLASSIC, MINIMAL):
        return theme
    try:
        from . import ai_config
        return ai_config.chat_theme()
    except Exception:
        return CLASSIC


def macos_native_gui():
    return (sys.platform == "darwin" and
            os.environ.get("QT_QPA_PLATFORM", "").lower()
            not in ("offscreen", "minimal"))


class _RootBackdrop(QWidget):

    def __init__(self, parent=None, top=None, bottom=None, border=None,
                 radius=12):
        super().__init__(parent)
        self._top = QColor(top or PALETTE["paper"])
        self._bottom = QColor(bottom or PALETTE["paper2"])
        self._border = QColor(border or PALETTE["border"])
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


_MACOS_TITLED_MASK = 1 | 2 | 4 | 8 | (1 << 15)


def _disable_window_tabbing():
    try:
        from AppKit import NSWindow
        NSWindow.setAllowsAutomaticWindowTabbing_(False)
        return True
    except Exception:
        return False


def _indent_titlebar_for_traffic_lights(widget):
    bar = widget.findChild(QWidget, "titlebar")
    if bar is not None and bar.layout() is not None:
        bar.layout().setContentsMargins(80, 0, 10, 0)


def apply_macos_native_titled(widget, show_traffic_lights=False):
    if sys.platform != "darwin":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False
    _disable_window_tabbing()
    _install_press_monitor()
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
            win.setTabbingMode_(2)
        except Exception:
            pass
        win.setTitlebarAppearsTransparent_(True)
        try:
            win.setTitleVisibility_(1)
        except Exception:
            pass
        for which in (0, 1, 2):
            try:
                btn = win.standardWindowButton_(which)
                if btn is None:
                    continue
                if not show_traffic_lights:
                    btn.setHidden_(True)
                elif which == 2:
                    btn.setHidden_(True)
                else:
                    btn.setHidden_(False)
            except Exception:
                pass
        return True
    except Exception:
        return False


class _WindowPolisher(QObject):
    RESIZE_IDLE_MS = 160
    RESIZE_BURST = 2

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
        w = self._widget
        self._resize_seq += 1
        self._resize_timer.start(self.RESIZE_IDLE_MS)
        if self._resize_seq < self.RESIZE_BURST:
            return
        try:
            if w.updatesEnabled():
                w.setUpdatesEnabled(False)
        except RuntimeError:
            pass

    def _resize_settled(self):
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
            pass

    def _fade(self):
        w = self._widget
        if self._anim is not None:
            try:
                self._anim.stop()
            except RuntimeError:
                pass
        self._anim = QPropertyAnimation(w, b"windowOpacity", w)
        self._anim.setDuration(120)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.start(QPropertyAnimation.DeleteWhenStopped)


def _tl_diag(msg):
    if os.environ.get("NP_TL_DIAG") != "1":
        return
    import time
    try:
        with open("/tmp/np_titlebar.log", "a") as f:
            f.write("%.3f %s\n" % (time.time(), msg))
    except OSError:
        pass


def _native_perform_window_drag(win):
    import time as _time
    if sys.platform != "darwin":
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        return False
    try:
        import objc
        from AppKit import NSApplication
        ev = NSApplication.sharedApplication().currentEvent()
        if ev is None or int(ev.type()) not in (1, 6):
            cache = _NP_LAST_DOWN
            if (cache["ev"] is not None
                    and _time.time() - cache["t"] < 1.0):
                ev = cache["ev"]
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
        nswin.performWindowDragWithEvent_(ev)
        _tl_diag("native-drag done pos=%s" % win.pos())
        return True
    except Exception as exc:                    # pragma: no cover
        _tl_diag("native-drag err %r" % exc)
        return False


_NP_LAST_DOWN = {"ev": None, "t": 0.0}
_NP_MONITOR_TOKEN = [None]


def _install_press_monitor():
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
        mask = (1 << 1) | (1 << 6)
        _NP_MONITOR_TOKEN[0] = (
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                mask, _handler))
        return _NP_MONITOR_TOKEN[0] is not None
    except Exception:
        return False


def apply_chat_style(widget, theme=None):
    """给窗口套皮肤。classic 走自绘渐变 + 自定义标题栏，minimal 保持原生。"""
    if resolve_theme(theme) != CLASSIC:
        widget.setStyleSheet("")
        return
    backdrop = None
    mac = macos_native_gui()
    if widget.isWindow():
        widget.setObjectName("chatRoot")
        widget.setAttribute(Qt.WA_TranslucentBackground, not mac)
        backdrop = _RootBackdrop(widget, radius=0 if mac else 12)
        backdrop.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        backdrop.lower()
        widget._ui_kit_backdrop = backdrop
        polisher = _WindowPolisher(widget, backdrop)
        widget.installEventFilter(polisher)
        widget._ui_kit_polisher = polisher
    if mac:
        widget.setStyleSheet(QSS_CHAT + "\nQWidget#chatRoot {"
                             " border-radius: 0px; }")
    else:
        widget.setStyleSheet(QSS_CHAT)


class NailongTooltipStyle(QProxyStyle):
    WAKE_UP_MS = 1500

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.SH_ToolTip_WakeUpDelay:
            return self.WAKE_UP_MS
        return super().styleHint(hint, option, widget, returnData)


class TitleBar(QWidget):

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("titlebar")
        self._drag_offset = None
        self.setFixedHeight(42)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(8)

        icon = QLabel()
        pm = None
        try:
            from . import avatar as _avatar_mod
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
        self.layout().addWidget(btn)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        win = self.window()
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
            win.move(target)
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
        e.accept()
