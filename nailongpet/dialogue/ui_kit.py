"""Shared Qt helpers for the default, student-project style UI."""
from __future__ import annotations

from PyQt5.QtWidgets import QProxyStyle, QStyle


def apply_chat_style(widget):
    """Use Qt's default widget appearance for chat windows too."""
    widget.setStyleSheet("")


class NailongTooltipStyle(QProxyStyle):
    """Keep the existing 1.5 s tooltip wake-up delay."""

    WAKE_UP_MS = 1500

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.SH_ToolTip_WakeUpDelay:
            return self.WAKE_UP_MS
        return super().styleHint(hint, option, widget, returnData)
