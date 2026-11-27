"""一个入口，四种功能：桌宠 + 课表 + 资料库 + 对话。

为什么需要它：仓库里原本有两条线——
    desktop/main.py   基础桌宠，右键「资料/作业/课表」全交给 Canvas，不建窗口；
    app.py            统一入口，有本地资料库和对话，但课表还是 Canvas 那条。
本脚本**不改动任何原有文件**，只是把它们拼起来，让右键菜单变成：

    📅  课表  ->  本包的课表面板（周视图 / 导入 / AI 识别）
    📚  资料  ->  NailongPet_Materials 里的「奶龙资料库」窗口
    💬  对话  ->  对话模块的聊天窗口（新版 nailongpet/dialogue，旧版 ai对话 也认）
    📝  作业  ->  仍然交给 Canvas（没配 token 就只会冒个气泡，不打扰）

启动：
    python run_all.py                 # 正常启动
    python run_all.py --selftest      # 把三个窗口都开一遍、截图后自动退出
    python run_all.py --no-demo        # 不铺课表演示数据
双击：run_all.bat
"""
from __future__ import annotations

import argparse
import inspect
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent                  # .../nailongpet/NailongPet_Timetable
REPO_ROOT = HERE.parents[1]                             # .../Private-NaillongPet
MATERIALS_ROOT = REPO_ROOT / "nailongpet" / "NailongPet_Materials"

# 顺序有讲究：insert(0) 是往最前面塞，所以要倒着塞。
# 最终 [本包目录, 仓库根, 资料库根]，保证 `nailongpet` 用的是仓库根那份，
# 只有 `materials` 包从 NailongPet_Materials 里取。
for _extra in (str(MATERIALS_ROOT), str(REPO_ROOT), str(HERE)):
    if _extra not in sys.path:
        sys.path.insert(0, _extra)

from PyQt5.QtCore import Qt, QTimer                      # noqa: E402
from PyQt5.QtWidgets import QApplication                 # noqa: E402

try:
    from PyQt5 import sip
except Exception:                                        # noqa: BLE001 - 没有 sip 也能跑
    sip = None

from nailongpet.desktop.canvas_bridge import CanvasBridge   # noqa: E402
from nailongpet.desktop.pet_window import PetWindow         # noqa: E402
from timetable.integrate import TimetableIntegration        # noqa: E402
from timetable.service import TimetableService              # noqa: E402

# 这两个是可选件：之一坏掉，其余功能照样能用（和 app.py 一样的思路）
try:
    from materials.panel import MaterialsPanel
    from materials.service import MaterialsService
except Exception:                                        # noqa: BLE001
    MaterialsPanel = None
    MaterialsService = None
    MATERIALS_ERROR = traceback.format_exc(limit=2)
else:
    MATERIALS_ERROR = ""

# 对话窗口：新版在 nailongpet/dialogue/，旧版在 nailongpet/ai对话/，谁在就用谁。
# 新版不接受外部上下文，旧版有 context_provider（见下面 _chat_kwargs）。
ChatWindow = None
CHAT_ERROR = ""
try:
    from nailongpet.dialogue import ChatWindow              # noqa: F811 - 新版
except Exception:                                            # noqa: BLE001
    try:
        from nailongpet.ai对话.chat_window import ChatWindow  # noqa: F811 - 旧版
    except Exception:                                        # noqa: BLE001
        ChatWindow = None
        CHAT_ERROR = traceback.format_exc(limit=2)


def _alive(widget) -> bool:
    """窗口被 Qt 删掉之后 Python 变量还在，碰它就崩，所以先问一句。"""
    return widget is not None and not (sip is not None and sip.isdeleted(widget))


class AllInOne:
    """一个奶龙，四个入口。菜单分流的顺序就是构造的顺序，别随便调。"""

    def __init__(self, app: QApplication, materials_service, timetable_service,
                 announce: bool = True):
        self.app = app
        self.materials_service = materials_service
        self.panel = None            # 资料库
        self.chat = None             # 对话

        self.pet = PetWindow()
        self.pet.sig_quit.connect(app.quit)

        # 1) Canvas 先装自己的 menu_handler（作业、以及课表失败时的兜底）
        self.bridge = CanvasBridge(self.pet)
        self._canvas_handler = self.pet.menu_handler

        # 2) 我在外面再包一层：资料 / 对话落到本地模块，其余交回 Canvas
        self.pet.menu_handler = self._on_menu

        # 3) 课表接入器最后包一层：认「课表」就开面板，否则转给我这层
        self.timetable = TimetableIntegration(
            self.pet, timetable_service, announce=announce
        )

    # ------------------------------------------------------------------
    # 菜单分流
    # ------------------------------------------------------------------
    @staticmethod
    def route(text: str) -> str:
        if "资料" in text:
            return "materials"
        if "对话" in text or "聊天" in text:
            return "chat"
        return "canvas"

    def _on_menu(self, text: str) -> bool:
        target = self.route(text)
        try:
            if target == "materials":
                self.open_materials()
                return True
            if target == "chat":
                self.open_chat()
                return True
        except Exception as exc:                         # noqa: BLE001 - 别让菜单把桌宠带崩
            self.pet.show_bubble("打开失败：" + str(exc)[:60], 6000)
            return True

        handler = self._canvas_handler
        if callable(handler):
            try:
                return bool(handler(text))
            except Exception as exc:                     # noqa: BLE001
                self.pet.show_bubble("Canvas 功能出错：" + str(exc)[:60], 6000)
                return True
        return False

    # ------------------------------------------------------------------
    # 资料库
    # ------------------------------------------------------------------
    def open_materials(self):
        if MaterialsPanel is None or self.materials_service is None:
            detail = MATERIALS_ERROR.strip().splitlines()[-1] if MATERIALS_ERROR else "materials 不可用"
            self.pet.show_bubble("资料库没加载：" + detail[:70], 6000)
            return None
        if _alive(self.panel):
            self.panel.show()
            self.panel.raise_()
            self.panel.activateWindow()
            return self.panel

        panel = MaterialsPanel(self.materials_service, notify=self.pet.show_bubble)
        panel.closed.connect(lambda p=panel: self._panel_closed(p))
        panel.center_on_screen()
        panel.show()
        panel.raise_()
        panel.activateWindow()
        self.panel = panel
        self.pet.show_bubble("资料库已打开", 1500)
        return panel

    def _panel_closed(self, panel) -> None:
        if self.panel is panel:
            self.panel = None

    # ------------------------------------------------------------------
    # 对话（带上资料库的检索结果当上下文）
    # ------------------------------------------------------------------
    def materials_context(self, question: str) -> str:
        if self.materials_service is None:
            return ""
        try:
            hits = self.materials_service.search_hits(question, limit=3)
            return self.materials_service.build_context(hits) if hits else ""
        except Exception:                                # noqa: BLE001 - 聊天不该被资料库拖死
            return ""

    def open_chat(self):
        if ChatWindow is None:
            detail = CHAT_ERROR.strip().splitlines()[-1] if CHAT_ERROR else "对话模块不可用"
            self.pet.show_bubble("对话没加载：" + detail[:70], 6000)
            return None
        if self.chat is None:
            self.chat = ChatWindow(**self._chat_kwargs())
        self.chat.show_chat()
        return self.chat

    def _chat_kwargs(self) -> dict:
        """旧版 ChatWindow 收 context_provider（能把资料库检索结果带进对话）；
        新版（nailongpet/dialogue）没这个参数，就只开窗，别硬塞。"""
        if ChatWindow is None:
            return {}
        try:
            params = inspect.signature(ChatWindow.__init__).parameters
        except (TypeError, ValueError):
            return {}
        if "context_provider" in params:
            return {"context_provider": self.materials_context}
        return {}

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def place_and_show(self) -> None:
        screen = self.app.primaryScreen().availableGeometry()
        self.pet.move(
            screen.right() - self.pet.width() - 60,
            screen.bottom() - self.pet.height() - 60,
        )
        self.pet.show()

    def open_all(self) -> None:
        self.open_materials()
        self.open_chat()
        self.timetable.open_panel()

    def shutdown(self) -> None:
        try:
            self.timetable.shutdown()
        except Exception:                                # noqa: BLE001
            pass
        if _alive(self.panel):
            try:
                self.panel.wait_for_worker(3000)
            except Exception:                            # noqa: BLE001
                pass
        if self.chat is not None:
            try:
                self.chat.close()
            except Exception:                            # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # 自检：四条菜单各点一遍，确认开的是对的东西，再截图退出
    # ------------------------------------------------------------------
    def start_selftest(self) -> None:
        out_dir = HERE / "data"
        out_dir.mkdir(parents=True, exist_ok=True)
        failures: list[str] = []

        def check(condition: bool, message: str) -> None:
            print(("  ✓ " if condition else "  ✗ ") + message)
            if not condition:
                failures.append(message)

        def step_route() -> None:
            print("[run_all] 接入方式:", self.timetable.mode)
            # 直接压 menu_handler：这就是右键点某一项时走的那条链
            self.pet.menu_handler("📅  课表")
            check(_alive(self.timetable.panel), "「📅 课表」→ 打开课表面板")
            self.pet.menu_handler("📚  资料")
            check(_alive(self.panel), "「📚 资料」→ 打开奶龙资料库")
            self.pet.menu_handler("💬  对话")
            check(self.chat is not None, "「💬 对话」→ 打开对话窗口")
            handled = self.pet.menu_handler("📝  作业")
            check(bool(handled), "「📝 作业」→ 交给 Canvas（没 token 就冒个气泡）")
            check(self.pet.bubble._text != "", "点了作业后有气泡提示：" +
                  self.pet.bubble._text.replace("\n", " ")[:46])

        def capture() -> None:
            for name, widget in (("pet", self.pet), ("materials", self.panel),
                                 ("chat", self.chat), ("timetable", self.timetable.panel)):
                if not _alive(widget):
                    check(False, "截图前「{0}」是开着的".format(name))
                    continue
                target = out_dir / "run_all_{0}.png".format(name)
                try:
                    ok = widget.grab().save(str(target))
                except Exception as exc:                 # noqa: BLE001
                    ok = False
                    print("[run_all] 截图失败:", name, exc)
                if ok:
                    print("  截图：" + str(target))
            if failures:
                print("[run_all] {0} 项没通过".format(len(failures)))
                self.app.exit(1)
            else:
                print("[run_all] 四路菜单都通 ✓")
                self.app.quit()

        QTimer.singleShot(400, step_route)
        QTimer.singleShot(1600, capture)
        QTimer.singleShot(2600, self.app.quit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="奶龙桌宠：课表 + 资料库 + 对话，一个入口"
    )
    parser.add_argument("--db", default=None, help="资料库 SQLite 路径")
    parser.add_argument("--data", default=None, help="课表数据目录（默认本包 data/）")
    parser.add_argument("--no-demo", action="store_true", help="不铺课表演示数据")
    parser.add_argument("--no-seed", action="store_true", help="不往资料库塞演示资料")
    parser.add_argument("--no-announce", action="store_true", help="启动时不冒泡报课")
    parser.add_argument("--selftest", action="store_true", help="三个窗口各开一遍、截图后退出")
    args = parser.parse_args(argv)

    # 新版桌宠的对话模块用 QtWebEngine 渲染公式：这个属性必须早于 QApplication，
    # 否则 PetWindow 一 import 就报 "initialized from a plugin"。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([sys.argv[0], *(argv or [])])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)

    materials_service = None
    if MaterialsService is not None:
        db_path = Path(args.db) if args.db else (MATERIALS_ROOT / "data" / "nailongpet.db")
        try:
            materials_service = MaterialsService(db_path)
            if not args.no_seed:
                materials_service.seed_demo()
        except Exception:                                # noqa: BLE001 - 资料库坏了也要能开别的
            MATERIALS_ERROR = traceback.format_exc(limit=2)  # noqa: F841
            materials_service = None

    timetable_service = TimetableService(
        data_dir=Path(args.data) if args.data else None,
        allow_demo=not args.no_demo,
    )

    ui = AllInOne(app, materials_service, timetable_service,
                  announce=not args.no_announce)
    ui.place_and_show()
    app.aboutToQuit.connect(ui.shutdown)

    print("[run_all] 课表数据:", timetable_service.data_dir)
    print("[run_all] 资料库:", materials_service.db_path if materials_service else "（不可用）")
    print("[run_all] 右键奶龙 -> 课表（本包面板）/ 资料库 / 对话 / 作业（Canvas）")

    if args.selftest:
        ui.start_selftest()

    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
