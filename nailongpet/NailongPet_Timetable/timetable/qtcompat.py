"""时间表面板用到的 Qt 辅助：只保留有行为的部分。

Qt 类直接从 PyQt5 导入即可，这层不再做别名转发（requirements 只钉 PyQt5）。
"""
from __future__ import annotations

from PyQt5 import QtGui, sip

DIALOG_ACCEPTED = 1

UI_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Micro Hei",
)


def pick_ui_family() -> str:
    """挑一个本机存在的中文 UI 字体；没有就返回空串让 Qt 用默认。"""
    try:
        families = set(QtGui.QFontDatabase().families())
    except Exception:                    # noqa: BLE001 - 没有字体库就退回默认
        return ""
    for name in UI_FONT_CANDIDATES:
        if name in families:
            return name
    return ""


def ui_font(pixel_size: int = 14, bold: bool = False) -> QtGui.QFont:
    family = pick_ui_family()
    font = QtGui.QFont(family) if family else QtGui.QFont()
    font.setPixelSize(max(8, int(pixel_size)))
    font.setBold(bool(bold))
    try:
        font.setHintingPreference(QtGui.QFont.PreferFullHinting)
    except Exception:                    # noqa: BLE001 - 老 Qt 没有这个枚举
        pass
    try:
        font.setStyleStrategy(QtGui.QFont.PreferAntialias)
    except Exception:                    # noqa: BLE001
        pass
    return font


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
