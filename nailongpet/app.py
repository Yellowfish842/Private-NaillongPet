"""统一桌宠入口：课表、Canvas、资料库和目标桌宠自带的对话。"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QTimer, Qt
from PyQt5.QtGui import QColor, QPalette
from PyQt5.QtWidgets import QApplication

# QtWebEngineWidgets 必须在 QApplication 创建之前完成首次导入（Qt 官方要求）。
# 聊天窗口是懒加载的（pet_window._ensure_chat 在点开"对话"菜单时才 import
# dialogue），那时 QApplication 早已存在，math_render 顶层的 WebEngine 导入
# 会失败，公式渲染会静默退化为纯文本。这里提前导入一次进入 sys.modules，
# 之后任何时点的懒加载都安全；main() 里的 AA_ShareOpenGLContexts 再兜底
# 其他导入顺序。未安装 PyQtWebEngine 时跳过（聊天公式回退纯文本）。
try:
    from PyQt5 import QtWebEngineWidgets  # noqa: F401
except ImportError:
    pass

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
    """Apply a complete light palette for consistent contrast on every OS theme."""
    palette = app.palette()
    colors = {
        QPalette.Window: "#f4f4f4",
        QPalette.WindowText: "#111111",
        QPalette.Base: "#ffffff",
        QPalette.AlternateBase: "#f7f7f7",
        QPalette.Text: "#111111",
        QPalette.Button: "#efefef",
        QPalette.ButtonText: "#111111",
        QPalette.BrightText: "#ffffff",
        QPalette.Highlight: "#2f6fd0",
        QPalette.HighlightedText: "#ffffff",
        QPalette.ToolTipBase: "#ffffdc",
        QPalette.ToolTipText: "#111111",
        QPalette.Light: "#ffffff",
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
        QPalette.HighlightedText: "#ffffff",
    }
    if hasattr(QPalette, "PlaceholderText"):
        disabled[QPalette.PlaceholderText] = "#8a8a8a"
    for role, color in disabled.items():
        palette.setColor(QPalette.Disabled, role, QColor(color))
    app.setPalette(palette)


class _LightThemeGuard(QObject):
    """Restore the fixed light palette if the OS theme change resets it."""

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
            or palette.color(QPalette.Base).name() != "#ffffff"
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
        # 这一层是唯一的菜单分流器，Canvas / 课表都不再覆盖 menu_handler。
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
                present(self.panel)   # 含最小化恢复（macOS show() 不解除最小化）
                return
        panel = MaterialsPanel(self.service, notify=self.pet.show_bubble)
        self.panel = panel
        panel.closed.connect(lambda: self._panel_closed(panel))
        panel.center_on_screen()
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
    parser.add_argument("--no-seed", action="store_true", help=argparse.SUPPRESS)  # 兼容旧参数，已无效果
    parser.add_argument("--selftest", action="store_true", help="自动验证后退出")
    parser.add_argument("--debug", action="store_true", help="保留桌宠启动调试参数")
    args = parser.parse_args(argv)

    # 证据管道：所有未捕获异常 / Qt 警告 / stderr 输出自动落 logs/nailongpet.log
    from . import petlog
    petlog.setup_logging()

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    # 兜底：即使 WebEngine 在创建 QApplication 之后才被懒加载导入，
    # 只要该属性在创建前设置，PyQt5 就允许补导入（ Qt 官方提供的开关）。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)
    # CapsLock 中英切换兜底：系统 gate 偶发失效（短按变大写、输入源不动）
    # 时，松开 400ms 后主动补切输入源并复位大写位（仅 macOS，可
    # NAILONG_CAPS_FALLBACK=0 关闭；详见 capslock_fallback.py）。
    try:
        from .dialogue.capslock_fallback import install_fallback
        install_fallback(app)
    except Exception:
        pass
    # 悬停简介：原生 tooltip 触发链，唤起延迟调到 1.5s（上一版方案）
    from .dialogue.ui_kit import NailongTooltipStyle
    # Fusion 不跟随系统深色原生图标绘制；先定样式，再安装完整浅色调色板。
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

    # 本地工具注入：聊天 AI 的 search_materials / get_schedule 工具直接用
    # 主界面这同一批 service 实例（同一份数据、同一套备份策略）。
    from .dialogue.ai_parts import local_tools
    local_tools.set_services(service, timetable_service)

    ui = UnifiedApp(app, service, timetable_service,
                    auto_canvas=not args.selftest)
    app.aboutToQuit.connect(ui.shutdown)
    ui.place_and_show()
    from .launch import BackgroundControl
    # 必须持有强引用：GC 回收临时对象会连带关闭控制 socket 的监听句柄，
    # 导致状态/停止失效，双击启动被误判为"打开失败"。
    app._nailongpet_control = BackgroundControl(app)
    if args.selftest:
        ui.start_selftest()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
