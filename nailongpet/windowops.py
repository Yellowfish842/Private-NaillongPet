from __future__ import annotations

from PyQt5.QtCore import Qt


def present(window, focus_widget=None):
    if window is None:
        return False
    try:
        if window.isMinimized():
            window.showNormal()
        state = window.windowState()
        if state & Qt.WindowMinimized:
            window.setWindowState(
                (state & ~Qt.WindowMinimized) | Qt.WindowActive)
        window.show()
        window.raise_()
        window.activateWindow()
        if focus_widget is not None:
            focus_widget.setFocus()
        return True
    except RuntimeError:
        return False


def close_quietly(window):
    if window is None:
        return
    try:
        window.close()
    except RuntimeError:
        pass


def restore_minimized(windows):
    restored = 0
    for w in list(windows or ()):
        try:
            if w is not None and w.isMinimized():
                w.showNormal()
                w.raise_()
                restored += 1
        except RuntimeError:
            continue
    return restored
