"""Timetable panel lifecycle adapter for the unified desktop app."""
from __future__ import annotations

from .qtcompat import QObject, is_deleted
from .service import TimetableService


def _say(pet, text: str, msec: int = 3000) -> None:
    speaker = getattr(pet, "show_bubble", None)
    if not callable(speaker):
        return
    try:
        speaker(text, msec)
    except Exception:
        pass


def _present(panel) -> None:
    """把面板带到前台（含 macOS 最小化恢复；独立运行时退回三件套）。"""
    try:
        from ...windowops import present
    except Exception:
        panel.show()
        panel.raise_()
        panel.activateWindow()
        return
    present(panel)


class TimetableIntegration(QObject):
    """Own the current timetable panel and close it during app shutdown."""

    def __init__(self, pet, service: TimetableService, parent=None):
        super().__init__(parent if isinstance(parent, QObject) else None)
        self.pet = pet
        self.service = service
        self.panel = None

    def _make_panel(self):
        from .panel import TimetablePanel

        panel = TimetablePanel(
            self.service,
            notify=lambda text, msec=3000: _say(self.pet, text, msec),
        )
        panel.closed.connect(lambda p=panel: self._on_closed(p))
        panel.destroyed.connect(self._on_destroyed)
        return panel

    def open_panel(self):
        if self.panel is not None and not is_deleted(self.panel):
            _present(self.panel)
            return self.panel

        self.panel = self._make_panel()
        self.panel.center_on_screen()
        _present(self.panel)
        _say(self.pet, "课表已打开", 1500)
        return self.panel

    def _on_closed(self, panel) -> None:
        if self.panel is panel:
            self.panel = None

    def _on_destroyed(self, obj=None) -> None:
        if obj is None or self.panel is obj:
            self.panel = None

    def shutdown(self) -> None:
        if self.panel is not None and not is_deleted(self.panel):
            self.panel.wait_for_worker(3000)
            try:
                self.panel.close()
            except Exception:
                pass
            self.panel = None
