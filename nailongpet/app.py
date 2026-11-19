"""NailongPet 统一入口：桌宠 + 课表/作业 + 资料库 + AI 对话。

四个功能共用同一个 PetWindow 和同一个菜单：
    📅 课表 / 📝 作业  -> CanvasBridge
    📚 资料           -> MaterialsPanel（本地资料库）
    💬 对话           -> ChatWindow，并自动检索资料库作为上下文

启动：python -m nailongpet.app --selftest
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
MATERIALS_ROOT = HERE / "NailongPet_Materials"

# 根目录的 nailongpet 包优先，NailongPet_Materials 只用来提供 materials 包。
for _path in (str(MATERIALS_ROOT), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication

try:
    from PyQt5 import sip
except Exception:  # noqa: BLE001 - sip is bundled with PyQt5 normally
    sip = None

try:
    from materials.panel import MaterialsPanel
    from materials.service import MaterialsService
except Exception as exc:  # noqa: BLE001 - allow the other three features to run
    MaterialsPanel = None
    MaterialsService = None
    MATERIALS_IMPORT_ERROR = str(exc)
else:
    MATERIALS_IMPORT_ERROR = ""

try:
    from .ai对话.chat_window import ChatWindow
    from .desktop.canvas_bridge import CanvasBridge
    from .desktop.pet_window import PetWindow
except ImportError:  # 被当成脚本直接运行时
    from nailongpet.ai对话.chat_window import ChatWindow
    from nailongpet.desktop.canvas_bridge import CanvasBridge
    from nailongpet.desktop.pet_window import PetWindow


def default_db_path() -> Path:
    return MATERIALS_ROOT / "data" / "nailongpet.db"


class UnifiedApp:
    """Owns the single pet window and the panels opened from its menu."""

    def __init__(self, app: QApplication, service):
        self.app = app
        self.service = service
        self.panel = None
        self.chat = None

        self.pet = PetWindow()
        self.pet.sig_quit.connect(self.app.quit)

        # CanvasBridge 安装自己的 menu_handler；这里把它包一层，
        # 让资料/对话优先落到本地模块，其余菜单动作仍交给 Canvas。
        self.bridge = CanvasBridge(self.pet)
        self._canvas_handler = self.pet.menu_handler
        self.pet.menu_handler = self._on_menu

    # ---------- 菜单分流 ----------
    @staticmethod
    def route(text: str) -> str:
        if "资料" in text:
            return "materials"
        if "对话" in text or "聊天" in text:
            return "chat"
        return "canvas"

    def _on_menu(self, text: str) -> bool:
        target = self.route(text)
        if target == "materials":
            self.open_materials()
            return True
        if target == "chat":
            self.open_chat()
            return True

        handler = self._canvas_handler
        if handler is not None:
            try:
                return bool(handler(text))
            except Exception as exc:  # noqa: BLE001 - never kill the pet window
                self.pet.show_bubble("功能打开失败：" + str(exc)[:60], 5000)
                return True
        return False

    # ---------- 资料库 ----------
    def open_materials(self) -> None:
        if MaterialsPanel is None or self.service is None:
            detail = MATERIALS_IMPORT_ERROR or "materials 模块不可用"
            self.pet.show_bubble("资料库没加载：" + detail[:70], 6000)
            return

        if self.panel is not None:
            if sip is not None and sip.isdeleted(self.panel):
                self.panel = None
            else:
                self.panel.show()
                self.panel.raise_()
                self.panel.activateWindow()
                return

        panel = MaterialsPanel(self.service, notify=self.pet.show_bubble)
        panel.closed.connect(lambda p=panel: self._panel_closed(p))
        panel.center_on_screen()
        panel.show()
        panel.raise_()
        panel.activateWindow()
        self.panel = panel
        self.pet.show_bubble("资料库已打开", 1500)

    def _panel_closed(self, panel) -> None:
        if self.panel is panel:
            self.panel = None

    # ---------- 对话 ----------
    def materials_context(self, question: str) -> str:
        """给聊天窗口带上本地资料检索结果，实现资料库和对话的串联。"""
        if self.service is None:
            return ""
        try:
            hits = self.service.search_hits(question, limit=3)
            return self.service.build_context(hits) if hits else ""
        except Exception:  # noqa: BLE001 - chat must still work without context
            return ""

    def open_chat(self) -> None:
        if self.chat is None:
            self.chat = ChatWindow(context_provider=self.materials_context)
        self.chat.show_chat()

    # ---------- 生命周期 ----------
    def place_and_show(self) -> None:
        screen = self.app.primaryScreen().availableGeometry()
        self.pet.move(
            screen.right() - self.pet.width() - 60,
            screen.bottom() - self.pet.height() - 60,
        )
        self.pet.show()

    def shutdown(self) -> None:
        if self.panel is not None and not (sip is not None and sip.isdeleted(self.panel)):
            self.panel.wait_for_worker(3000)
        if self.chat is not None:
            self.chat.close()

    # ---------- 自检 ----------
    def start_selftest(self) -> None:
        out_dir = MATERIALS_ROOT / "data"
        out_dir.mkdir(parents=True, exist_ok=True)

        QTimer.singleShot(500, self.open_materials)
        QTimer.singleShot(900, self.open_chat)

        def capture() -> None:
            labels = ("📅  课表", "📝  作业", "📚  资料", "💬  对话")
            routes = {label: self.route(label) for label in labels}
            print("[NailongPet] 菜单路由:", routes)
            for name, widget in (
                ("pet", self.pet),
                ("materials", self.panel),
                ("chat", self.chat),
            ):
                if widget is None:
                    continue
                path = out_dir / f"unified_{name}_selftest.png"
                try:
                    if widget.grab().save(str(path)):
                        print("[NailongPet] 截图:", path)
                except Exception as exc:  # noqa: BLE001
                    print("[NailongPet] 截图失败:", name, exc)

        QTimer.singleShot(2000, capture)
        QTimer.singleShot(2700, self.app.quit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="奶龙桌宠统一入口（课表 / 作业 / 资料 / 对话）"
    )
    parser.add_argument("--db", default=None, help="资料库 SQLite 路径")
    parser.add_argument("--no-seed", action="store_true", help="不生成演示资料")
    parser.add_argument("--selftest", action="store_true", help="自动验证后退出")
    args = parser.parse_args(argv)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([sys.argv[0], *(argv or [])])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)

    service = None
    if MaterialsService is not None:
        db_path = Path(args.db) if args.db else default_db_path()
        service = MaterialsService(db_path)
        if not args.no_seed:
            service.seed_demo()

    ui = UnifiedApp(app, service)
    ui.place_and_show()
    app.aboutToQuit.connect(ui.shutdown)

    if args.selftest:
        ui.start_selftest()

    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
