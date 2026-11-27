"""统一桌宠入口：Canvas、资料库和目标桌宠自带的对话。"""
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

try:
    from .NailongPet_Materials.materials.panel import MaterialsPanel
    from .NailongPet_Materials.materials.service import MaterialsService
except ImportError as exc:
    MaterialsPanel = MaterialsService = None
    MATERIALS_IMPORT_ERROR = str(exc)
else:
    MATERIALS_IMPORT_ERROR = ""


class UnifiedApp:
    def __init__(self, app, service):
        self.app = app
        self.service = service
        self.panel = None
        self.pet = PetWindow()
        self.pet.sig_quit.connect(app.quit)
        self.bridge = CanvasBridge(self.pet)
        self.pet.menu_handler = self._on_menu
        self.pet.attach_materials_to_chat = self.attach_materials_to_chat

    @staticmethod
    def route(text):
        if "资料" in text:
            return "materials"
        if "对话" in text or "聊天" in text:
            return "chat"
        return "canvas"

    def _on_menu(self, text):
        target = self.route(text)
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
        if self.panel is not None and not sip.isdeleted(self.panel):
            self.panel.wait_for_worker(3000)

    def start_selftest(self):
        QTimer.singleShot(500, self.open_materials)
        QTimer.singleShot(1200, lambda: print(
            "[NailongPet] 菜单路由:",
            {label: self.route(label) for label in ("课表", "作业", "资料", "对话", "详情")},
            "资料面板:", self.panel is not None,
            flush=True,
        ))
        QTimer.singleShot(2000, self.app.quit)


def main(argv=None):
    parser = argparse.ArgumentParser(description="奶龙桌宠统一入口")
    parser.add_argument("--db", default=None, help="资料库 SQLite 路径")
    parser.add_argument("--no-seed", action="store_true", help="不生成演示资料")
    parser.add_argument("--selftest", action="store_true", help="自动验证后退出")
    parser.add_argument("--debug", action="store_true", help="保留桌宠启动调试参数")
    args = parser.parse_args(argv)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    # 兜底：即使 WebEngine 在创建 QApplication 之后才被懒加载导入，
    # 只要该属性在创建前设置，PyQt5 就允许补导入（ Qt 官方提供的开关）。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)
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
    ui = UnifiedApp(app, service)
    app.aboutToQuit.connect(ui.shutdown)
    ui.place_and_show()
    from .launch import BackgroundControl
    control = BackgroundControl(app)
    if args.selftest:
        ui.start_selftest()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
