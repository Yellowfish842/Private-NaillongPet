"""统一窗口呈现层：把一个窗口带到「用户看得见、点得着」的状态。

macOS 教训（2026-12-09 用户反馈「最小化之后页面就无法再次打开」）：
- Qt 在 cocoa 上对**已最小化**的窗口调用 show()/raise_() 并不会清掉
  最小化状态——窗口留在 Dock 里，看起来就像"打不开"了；
- 必须先用 showNormal()/清掉 windowState 的 Qt.WindowMinimized 位，
  再 show/raise/activateWindow。

因此项目里所有「重新打开窗口」的路径（聊天窗口、资料库、课表、
轨迹窗…）一律走 present()，不要再手写 show+raise+activate 三件套。

learn from DeepSeek Harness：UI 也是一种可替换的壳，窗口生命周期
由统一的控制层管理，业务模块只声明"把这个窗口呈现出来"。
"""
from __future__ import annotations

from PyQt5.QtCore import Qt


def present(window, focus_widget=None):
    """把 window 恢复到前台并获得焦点（最小化状态会被清除）。

    focus_widget：呈现后希望获得键盘焦点的控件（可省略）。
    对已销毁（C++ 层删除）的窗口静默跳过，调用方无需自查。
    """
    if window is None:
        return False
    try:
        if window.isMinimized():
            window.showNormal()
        state = window.windowState()
        if state & Qt.WindowMinimized:
            # macOS 上 isMinimized() 偶有滞后，但 windowState 里留着
            # 最小化位——两个通道都清一遍才算数。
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
    """关闭窗口并吞掉「已被销毁」竞态，适合退出/重建路径。"""
    if window is None:
        return
    try:
        window.close()
    except RuntimeError:
        pass


def restore_minimized(windows):
    """批量解除最小化（应用重新激活时用；跳过未最小化的窗口）。

    返回实际被恢复的窗口数。只动「最小化」的窗口，不改变显隐，
    避免把用户主动关掉的窗口擅自弹回来。
    """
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
