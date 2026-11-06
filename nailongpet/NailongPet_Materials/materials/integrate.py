"""Run the materials panel together with the existing desktop-pet draft.

The adapter intentionally does two things only:

1. connect ``PetWindow.sig_open_materials`` to a ``MaterialsPanel``;
2. pass ``pet.show_bubble`` in as a callback (no import of the pet from the
   materials package itself).

If a future ``nailongpet.desktop.registry.register_panel`` exists, it is used
automatically; otherwise the signal connection is the fallback.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PyQt5.QtCore import QObject, QTimer, Qt
from PyQt5.QtWidgets import QApplication

try:
    from PyQt5 import sip
except Exception:  # noqa: BLE001 - sip is bundled with PyQt5 normally
    sip = None

try:
    from .panel import MaterialsPanel
    from .service import MaterialsService
except ImportError:  # allows: python materials/integrate.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from materials.panel import MaterialsPanel
    from materials.service import MaterialsService

try:
    from nailongpet.desktop.pet_window import PetWindow
except ImportError:  # running from another cwd
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from nailongpet.desktop.pet_window import PetWindow

try:  # optional, added by the desktop-base owner in week 3
    from nailongpet.desktop.registry import register_panel
except Exception:  # noqa: BLE001 - registry is optional
    register_panel = None


class IntegratedPetWindow(PetWindow):
    """The original pet, with one small integration fix.

    ``PetWindow._on_menu`` currently emits the signal and then always shows
    "（待接入）资料".  Once the materials panel is connected that message is
    wrong, so it is suppressed for the materials entry only.  Everything else
    (drag, bubble, other menus) is inherited unchanged.
    """

    def _on_menu(self, text, sig):  # noqa: N802 - matches the base method
        sig.emit()
        if "资料" not in text:
            self.show_bubble("（待接入）" + text.strip("📅📝📚💬 "), 1800)


class MaterialsIntegration(QObject):
    """Owns the current panel instance and the optional registry adapter."""

    def __init__(self, pet: PetWindow, service: MaterialsService):
        super().__init__(pet)
        self.pet = pet
        self.service = service
        self.panel: MaterialsPanel | None = None
        self.mode = "signal"

        if register_panel is not None:
            try:
                register_panel("materials", self._make_panel)
                self.mode = "registry"
                return
            except Exception:  # noqa: BLE001 - fall back to signals
                self.mode = "signal"

        self.pet.sig_open_materials.connect(self.open_panel)

    def _make_panel(self) -> MaterialsPanel:
        panel = MaterialsPanel(self.service, notify=self.pet.show_bubble)
        panel.closed.connect(lambda p=panel: self._on_panel_closed(p))
        panel.destroyed.connect(self._on_panel_destroyed)
        return panel

    def open_panel(self) -> None:
        """Create a fresh page per click, as the contract requires.

        If the previous page is still extracting a file, keep it in front
        instead of opening a second copy; closing it mid-index would either
        block the UI or leave an orphan worker.
        """
        if self.panel is not None:
            if sip is not None and sip.isdeleted(self.panel):
                self.panel = None
            elif self.panel.is_busy():
                self.panel.raise_()
                self.panel.activateWindow()
                return
            else:
                old = self.panel
                self.panel = None
                old.close()

        self.panel = self._make_panel()
        self.panel.center_on_screen()
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()
        self.pet.show_bubble("资料库已打开", 1500)

    def _on_panel_closed(self, panel: MaterialsPanel) -> None:
        if self.panel is panel:
            self.panel = None

    def _on_panel_destroyed(self, obj=None) -> None:
        # A previously closed panel may emit destroyed after a new panel has
        # already been assigned; only clear the reference if it is still ours.
        if obj is None or self.panel is obj:
            self.panel = None

    def wait_for_panel(self, timeout_ms: int = 5000) -> None:
        if self.panel is not None and not (sip is not None and sip.isdeleted(self.panel)):
            self.panel.wait_for_worker(timeout_ms)


def default_db_path() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "nailongpet.db"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="奶龙桌宠 + 资料库（接入运行）")
    parser.add_argument("--db", default=None, help="SQLite 路径，默认 data/nailongpet.db")
    parser.add_argument("--no-seed", action="store_true", help="不自动生成演示资料")
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="自动打开资料库、截图并退出（用于无头验证）",
    )
    args = parser.parse_args(argv)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([sys.argv[0], *(argv or [])])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)

    service = MaterialsService(Path(args.db) if args.db else default_db_path())
    if not args.no_seed:
        service.seed_demo()

    pet = IntegratedPetWindow()
    pet.sig_quit.connect(app.quit)
    screen = app.primaryScreen().availableGeometry()
    pet.move(
        screen.right() - pet.width() - 60,
        screen.bottom() - pet.height() - 60,
    )
    pet.show()

    integration = MaterialsIntegration(pet, service)  # noqa: F841 - keep alive
    app.aboutToQuit.connect(integration.wait_for_panel)

    if args.selftest:
        QTimer.singleShot(700, integration.open_panel)

        def _save() -> None:
            if integration.panel is not None:
                target = Path(__file__).resolve().parents[1] / "data" / "materials_panel_selftest.png"
                target.parent.mkdir(parents=True, exist_ok=True)
                integration.panel.grab().save(str(target))
                print(f"panel screenshot: {target}")

        QTimer.singleShot(1600, _save)
        QTimer.singleShot(2400, app.quit)

    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
