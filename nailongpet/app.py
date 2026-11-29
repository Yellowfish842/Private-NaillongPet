"""统一桌宠入口：课表、Canvas、资料库和目标桌宠自带的对话。"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from PyQt5 import sip
from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QApplication, QMessageBox, QInputDialog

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

from .desktop.canvas_bridge import CanvasBridge
from .desktop.pet_window import PetWindow

MATERIALS_ROOT = Path(__file__).resolve().parent / "NailongPet_Materials"
TIMETABLE_WORDS = ("课表", "课程表", "timetable", "schedule")

try:
    from .NailongPet_Materials.materials.panel import MaterialsPanel
    from .NailongPet_Materials.materials.service import MaterialsService
except ImportError as exc:
    MaterialsPanel = MaterialsService = None
    MATERIALS_IMPORT_ERROR = str(exc)
else:
    MATERIALS_IMPORT_ERROR = ""

try:
    from .NailongPet_Timetable.timetable.integrate import TimetableIntegration
    from .NailongPet_Timetable.timetable.service import TimetableService
except ImportError as exc:
    TimetableIntegration = TimetableService = None
    TIMETABLE_IMPORT_ERROR = str(exc)
else:
    TIMETABLE_IMPORT_ERROR = ""


class UnifiedApp:
    def __init__(self, app, service, timetable_service=None, auto_canvas=True):
        self.app = app
        self.service = service
        self.timetable_service = timetable_service
        self.panel = None
        self.timetable = None
        self.pet = PetWindow()
        self.pet.sig_quit.connect(app.quit)
        # 这一层是唯一的菜单分流器，Canvas / 课表都不再覆盖 menu_handler。
        self.bridge = CanvasBridge(self.pet, auto=auto_canvas, attach_menu=False)
        if TimetableIntegration is not None and timetable_service is not None:
            self.timetable = TimetableIntegration(
                self.pet, timetable_service, announce=False, auto_attach=False)
        self.pet.menu_handler = self._on_menu
        self.pet.attach_materials_to_chat = self.attach_materials_to_chat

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
        if self.timetable is None:
            detail = TIMETABLE_IMPORT_ERROR.strip().splitlines()[-1] if TIMETABLE_IMPORT_ERROR else "模块不可用"
            self.pet.show_bubble("课表没加载：" + detail[:70], 6000)
            return None
        try:
            return self.timetable.open_panel()
        except Exception as exc:
            self.pet.show_bubble("课表打开失败：" + str(exc)[:70], 6000)
            return None

    def attach_materials_to_chat(self):
        if self.service is None:
            self.pet.show_bubble("资料库不可用", 3000)
            return
        query, ok = QInputDialog.getText(self.pet, "检索资料", "输入用于检索的关键词：")
        if not ok or not query.strip():
            return
        try:
            hits = self.service.search_hits(query.strip(), limit=3)
            context = self.service.build_context(hits) if hits else ""
        except Exception:
            self.pet.show_bubble("资料检索失败，未更改聊天内容", 4000)
            return
        if not context:
            self.pet.show_bubble("没有找到相关资料", 3000)
            return
        confirm = QMessageBox.question(
            self.pet, "确认附加资料",
            "以下资料将附加到聊天输入框。发送时会随消息传给配置的 AI 服务，"
            "也可能进入聊天记录和后续对话；请检查内容后自行决定是否发送。\n\n" + context,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        self.pet.open_chat()
        chat = self.pet._chat_window
        if chat is not None and chat.isVisible():
            current = chat._input.toPlainText()
            chat._input.setPlainText(current + ("\n\n" if current else "") + context)
            chat._input.setFocus()
        else:
            self.pet.show_bubble("请先接入 AI，再重新附加资料", 4000)

    def open_materials(self):
        if self.service is None or MaterialsPanel is None:
            self.pet.show_bubble("资料库没加载：" + (MATERIALS_IMPORT_ERROR or "模块不可用")[:70], 6000)
            return
        if self.panel is not None:
            if sip.isdeleted(self.panel):
                self.panel = None
            else:
                self.panel.show()
                self.panel.raise_()
                self.panel.activateWindow()
                return
        panel = MaterialsPanel(self.service, notify=self.pet.show_bubble)
        self.panel = panel
        panel.closed.connect(lambda: self._panel_closed(panel))
        panel.center_on_screen()
        panel.show()
        panel.raise_()
        panel.activateWindow()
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
        if self.timetable is not None:
            self.timetable.shutdown()
        if self.panel is not None and not sip.isdeleted(self.panel):
            self.panel.wait_for_worker(3000)

    def start_selftest(self):
        def open_pages():
            self._on_menu("📅  课表")
            self._on_menu("📚  资料")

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
    parser.add_argument("--no-timetable-demo", action="store_true", help="不自动铺演示课表")
    parser.add_argument("--no-seed", action="store_true", help="不生成演示资料")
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
    app.setStyle(NailongTooltipStyle())

    service = None
    test_dir = tempfile.TemporaryDirectory(prefix="nailongpet-selftest-") if args.selftest and not args.db else None
    if MaterialsService is not None:
        db_path = (Path(args.db) if args.db else
                   Path(test_dir.name) / "nailongpet.db" if test_dir else
                   MATERIALS_ROOT / "data" / "nailongpet.db")
        service = MaterialsService(db_path)
        if not args.no_seed and not args.selftest:
            service.seed_demo()

    timetable_service = None
    if TimetableService is not None:
        timetable_dir = (Path(args.timetable_data) if args.timetable_data else
                         Path(test_dir.name) / "timetable" if test_dir else None)
        timetable_service = TimetableService(
            data_dir=timetable_dir, allow_demo=not args.no_timetable_demo)

    # 本地工具注入：聊天 AI 的 search_materials / get_schedule 工具直接用
    # 主界面这同一批 service 实例（同一份数据、同一套备份策略）。service
    # 为 None（模块没加载）时工具会返回人话降级文案，不会崩。
    from .dialogue.ai_parts import local_tools
    local_tools.set_services(service, timetable_service)

    ui = UnifiedApp(app, service, timetable_service,
                    auto_canvas=not args.selftest)
    app.aboutToQuit.connect(ui.shutdown)
    ui.place_and_show()
    from .launch import BackgroundControl
    control = BackgroundControl(app)
    if args.selftest:
        ui.start_selftest()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
