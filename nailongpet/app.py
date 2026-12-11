from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QTimer, Qt
from PyQt5.QtGui import QColor, QPalette
from PyQt5.QtWidgets import QApplication

try:
    from PyQt5 import QtWebEngineWidgets  # noqa: F401
except ImportError:
    pass

from .colors import WHITE
from .uihelpers import center_on_screen
from .canvas.canvas_bridge import CanvasBridge
from .desktop.pet_window import PetWindow
from .windowops import present
from .NailongPet_Materials.materials.panel import MaterialsPanel
from .NailongPet_Materials.materials.service import MaterialsService
from .NailongPet_Timetable.timetable.integrate import TimetableIntegration
from .NailongPet_Timetable.timetable.service import TimetableService

MATERIALS_ROOT = Path(__file__).resolve().parent / "NailongPet_Materials"
TIMETABLE_WORDS = ("课表", "课程表", "timetable", "schedule")


def _apply_readable_theme(app):
    palette = app.palette()
    colors = {
        QPalette.Window: "#f4f4f4",
        QPalette.WindowText: "#111111",
        QPalette.Base: WHITE,
        QPalette.AlternateBase: "#f7f7f7",
        QPalette.Text: "#111111",
        QPalette.Button: "#efefef",
        QPalette.ButtonText: "#111111",
        QPalette.BrightText: WHITE,
        QPalette.Highlight: "#2f6fd0",
        QPalette.HighlightedText: WHITE,
        QPalette.ToolTipBase: "#ffffdc",
        QPalette.ToolTipText: "#111111",
        QPalette.Light: WHITE,
        QPalette.Midlight: "#e8e8e8",
        QPalette.Mid: "#c8c8c8",
        QPalette.Dark: "#8a8a8a",
        QPalette.Shadow: "#555555",
        QPalette.Link: "#1c58a8",
        QPalette.LinkVisited: "#6b4fa2",
    }
    if hasattr(QPalette, "PlaceholderText"):
        colors[QPalette.PlaceholderText] = "#666666"
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    disabled = {
        QPalette.WindowText: "#6f6f6f",
        QPalette.Text: "#6f6f6f",
        QPalette.ButtonText: "#6f6f6f",
        QPalette.Base: "#f2f2f2",
        QPalette.Button: "#e6e6e6",
        QPalette.Highlight: "#b8c9e5",
        QPalette.HighlightedText: WHITE,
    }
    if hasattr(QPalette, "PlaceholderText"):
        disabled[QPalette.PlaceholderText] = "#8a8a8a"
    for role, color in disabled.items():
        palette.setColor(QPalette.Disabled, role, QColor(color))
    app.setPalette(palette)


class _LightThemeGuard(QObject):

    def __init__(self, app):
        super().__init__(app)
        self._app = app
        app.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self._app and event.type() == QEvent.ApplicationPaletteChange:
            QTimer.singleShot(0, self._restore)
        return False

    def _restore(self):
        palette = self._app.palette()
        if (
            palette.color(QPalette.Window).name() != "#f4f4f4"
            or palette.color(QPalette.WindowText).name() != "#111111"
            or palette.color(QPalette.Base).name() != WHITE
        ):
            _apply_readable_theme(self._app)


class UnifiedApp:

    def __init__(self, app, service, timetable_service, auto_canvas=True):
        self.app = app
        self.service = service
        self.timetable_service = timetable_service
        self.panel = None
        self.pet = PetWindow()
        self.pet.sig_quit.connect(app.quit)
        self.bridge = CanvasBridge(self.pet, auto=auto_canvas, attach_menu=False)
        self.timetable = TimetableIntegration(self.pet, timetable_service)
        self.pet.menu_handler = self._on_menu

    @staticmethod
    def route(text):
        source = str(text or "")
        lowered = source.lower()
        if any(word in lowered for word in TIMETABLE_WORDS):
            return "timetable"
        if "资料" in source:
            return "materials"
        if "对话" in source or "聊天" in source:
            return "chat"
        return "canvas"

    def _on_menu(self, text):
        target = self.route(text)
        if target == "timetable":
            self.open_timetable()
            return True
        if target == "materials":
            self.open_materials()
            return True
        if target == "chat":
            self.pet.open_chat()
            return True
        try:
            return self.bridge._on_menu(text)
        except Exception as exc:
            self.pet.show_bubble("功能打开失败：" + str(exc)[:60], 5000)
            return True

    def open_timetable(self):
        try:
            return self.timetable.open_panel()
        except Exception as exc:
            self.pet.show_bubble("课表打开失败：" + str(exc)[:70], 6000)
            return None

    def open_materials(self):
        if self.panel is not None:
            if sip.isdeleted(self.panel):
                self.panel = None
            else:
                present(self.panel)
                return
        panel = MaterialsPanel(self.service, notify=self.pet.show_bubble)
        self.panel = panel
        panel.closed.connect(lambda: self._panel_closed(panel))
        center_on_screen(panel)
        present(panel)
        self.pet.show_bubble("资料库已打开", 1500)

    def _panel_closed(self, panel):
        if self.panel is panel:
            self.panel = None

    def place_and_show(self):
        screen = self.app.primaryScreen().availableGeometry()
        self.pet.move(screen.right() - self.pet.width() - 60,
                      screen.bottom() - self.pet.height() - 60)
        self.pet.show()

    def shutdown(self):
        self.bridge.shutdown()
        self.timetable.shutdown()
        if self.panel is not None and not sip.isdeleted(self.panel):
            self.panel.wait_for_worker(3000)

    def start_selftest(self):

        def open_pages():
            self._on_menu("课表")
            self._on_menu("资料")

        QTimer.singleShot(500, open_pages)
        QTimer.singleShot(1200, lambda: print(
            "[NailongPet] 菜单路由:",
            {label: self.route(label) for label in ("课表", "作业", "资料", "对话", "详情")},
            "课表面板:", self.timetable is not None and self.timetable.panel is not None,
            "资料面板:", self.panel is not None,
            flush=True,
        ))
        QTimer.singleShot(2000, self.app.quit)


def main(argv=None):
    parser = argparse.ArgumentParser(description="奶龙桌宠统一入口")
    parser.add_argument("--db", default=None, help="资料库 SQLite 路径")
    parser.add_argument("--timetable-data", default=None, help="课表数据目录")
    parser.add_argument("--seed", action="store_true", help="首次运行生成演示资料（默认不生成）")
    parser.add_argument("--no-seed", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--selftest", action="store_true", help="自动验证后退出")
    parser.add_argument("--debug", action="store_true", help="保留桌宠启动调试参数")
    args = parser.parse_args(argv)

    from . import petlog
    petlog.setup_logging()

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)
    try:
        from .dialogue.capslock_fallback import install_fallback
        install_fallback(app)
    except Exception:
        pass
    from .dialogue.ui_kit import NailongTooltipStyle
    app.setStyle(NailongTooltipStyle("Fusion"))
    _apply_readable_theme(app)
    app._light_theme_guard = _LightThemeGuard(app)

    test_dir = tempfile.TemporaryDirectory(prefix="nailongpet-selftest-") if args.selftest and not args.db else None
    db_path = (Path(args.db) if args.db else
               Path(test_dir.name) / "nailongpet.db" if test_dir else
               MATERIALS_ROOT / "data" / "nailongpet.db")
    service = MaterialsService(db_path)
    if args.seed and not args.selftest:
        service.seed_demo()

    timetable_dir = (Path(args.timetable_data) if args.timetable_data else
                     Path(test_dir.name) / "timetable" if test_dir else None)
    timetable_service = TimetableService(data_dir=timetable_dir)

    from .dialogue.ai_parts import local_tools
    local_tools.set_services(service, timetable_service)

    ui = UnifiedApp(app, service, timetable_service,
                    auto_canvas=not args.selftest)
    app.aboutToQuit.connect(ui.shutdown)
    ui.place_and_show()
    from .launch import BackgroundControl
    app._nailongpet_control = BackgroundControl(app)
    if args.selftest:
        ui.start_selftest()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
