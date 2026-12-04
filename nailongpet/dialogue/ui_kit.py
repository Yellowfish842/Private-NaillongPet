"""Shared Qt helpers for the default, student-project style UI.

The main windows use native Qt title bars and stock widgets. The style
helpers remain as no-ops so older call sites keep working, while ``TitleBar``
and the macOS drag helpers are retained for compatibility tests and any
standalone prototype that still builds a frameless window.
"""
from __future__ import annotations

import os
import sys
import time

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QHBoxLayout, QLabel, QProxyStyle, QStyle, QWidget,
)


def apply_nailong_style(widget):
    """Use Qt's default widget appearance."""
    widget.setStyleSheet("")


def apply_chat_style(widget):
    """Use Qt's default widget appearance for chat windows too."""
    widget.setStyleSheet("")


def _macos_native_gui():
    """True only on a real macOS graphical session (not offscreen/minimal)."""
    return (sys.platform == "darwin" and
            os.environ.get("QT_QPA_PLATFORM", "").lower()
            not in ("offscreen", "minimal"))


def _tl_diag(_msg):
    """Optional drag diagnostics, enabled with ``NP_TL_DIAG=1``."""
    if os.environ.get("NP_TL_DIAG") != "1":
        return
    try:
        with open("/tmp/np_titlebar.log", "a", encoding="utf-8") as handle:
            handle.write("%.3f %s\n" % (time.time(), _msg))
    except OSError:
        pass


def _disable_window_tabbing():
    """Disable AppKit automatic window tabbing when pyobjc is available."""
    try:
        from AppKit import NSWindow
        NSWindow.setAllowsAutomaticWindowTabbing_(False)
        return True
    except Exception:
        return False


_NP_LAST_DOWN = {"ev": None, "t": 0.0}
_NP_MONITOR_TOKEN = [None]


def _install_press_monitor():
    """Cache the latest left-button NSEvent for native window dragging."""
    if _NP_MONITOR_TOKEN[0] is not None:
        return True
    try:
        from AppKit import NSEvent

        def _handler(event):
            try:
                _NP_LAST_DOWN["ev"] = event
                _NP_LAST_DOWN["t"] = time.time()
            except Exception:
                pass
            return event

        mask = (1 << 1) | (1 << 6)   # leftMouseDown | leftMouseDragged
        _NP_MONITOR_TOKEN[0] = (
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                mask, _handler))
        return _NP_MONITOR_TOKEN[0] is not None
    except Exception:
        return False


def _native_perform_window_drag(win):
    """Ask AppKit to own a title-bar drag when Qt5 cannot do it."""
    if not _macos_native_gui():
        return False
    try:
        import objc
        from AppKit import NSApplication

        event = NSApplication.sharedApplication().currentEvent()
        if event is None or int(event.type()) not in (1, 6):
            cached = _NP_LAST_DOWN
            if cached["ev"] is not None and time.time() - cached["t"] < 1.0:
                event = cached["ev"]
            else:
                return False
        view = objc.objc_object(c_void_p=int(win.winId()))
        window = view.window()
        if window is None:
            return False
        _disable_window_tabbing()
        window.performWindowDragWithEvent_(event)
        return True
    except Exception:
        return False


class NailongTooltipStyle(QProxyStyle):
    """Keep the existing 1.5 s tooltip wake-up delay."""

    WAKE_UP_MS = 1500

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.SH_ToolTip_WakeUpDelay:
            return self.WAKE_UP_MS
        return super().styleHint(hint, option, widget, returnData)


class TitleBar(QWidget):
    """Small compatibility title bar for legacy frameless prototypes."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self._drag_offset = None
        self.setFixedHeight(34)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(6)
        self.lbl_title = QLabel(title)
        layout.addWidget(self.lbl_title)
        layout.addStretch(1)

    def add_button(self, button):
        self.layout().addWidget(button)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        win = self.window()
        if self._start_system_move(win):
            self._drag_offset = None
            event.accept()
            return
        self._drag_offset = event.globalPos() - win.frameGeometry().topLeft()
        event.accept()

    @staticmethod
    def _start_system_move(win):
        try:
            handle = win.windowHandle()
            if handle is not None and handle.startSystemMove():
                return True
        except Exception:
            pass
        return _native_perform_window_drag(win)

    def mouseMoveEvent(self, event):
        if self._drag_offset is None:
            return
        win = self.window()
        target = event.globalPos() - self._drag_offset
        drag_to = getattr(win, "_drag_chat_window", None)
        if drag_to is not None:
            drag_to(target.x(), target.y())
        else:
            win.move(target)
        self._drag_offset = event.globalPos() - win.frameGeometry().topLeft()
        event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        event.accept()

    def mouseDoubleClickEvent(self, event):
        event.accept()
