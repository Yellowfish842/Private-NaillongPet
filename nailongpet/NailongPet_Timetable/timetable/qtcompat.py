"""时间表面板用到的 Qt 辅助：只保留有行为的部分。

Qt 类直接从 PyQt5 导入即可，这层不再做别名转发（requirements 只钉 PyQt5）。
"""
from __future__ import annotations

from PyQt5 import sip

DIALOG_ACCEPTED = 1

def exec_dialog(dialog) -> int:
    """exec_() 的返回码在 PyQt5 里是 int，这里只做类型归一。"""
    return int(dialog.exec_())


def exec_menu(menu, global_pos) -> None:
    menu.exec_(global_pos)


def is_deleted(widget) -> bool:
    """窗口可能已经被 Qt 销毁，访问属性前先用 sip 判定。"""
    if widget is None:
        return True
    return bool(sip.isdeleted(widget))
