"""接入模式：把课表面板挂到桌宠上，而不是另开一个程序。

**不改任何原有文件**（和资料库那套移植包的做法一致），靠自动探测宿主接口：

======  ===========================================  ==================================
顺序    探测的接口                                    命中后
======  ===========================================  ==================================
1       ``nailongpet.desktop.registry.register_panel``  交给注册表托管
2       ``PetWindow.sig_open_schedule``               连信号，点「📅 课表」就开
3       ``pet.menu_handler``                         包装它，拦截"课表"三个字
4       都没有                                       只开面板，终端里说明原因
======  ===========================================  ==================================

用法：

.. code-block:: python

    from timetable import attach
    attach(pet)                  # pet 是项目里那个 PetWindow

命令行：``python -m timetable.integrate``（桌宠 + 课表面板）。
"""
from __future__ import annotations

import argparse
import importlib
import sys
import traceback
from pathlib import Path

from .qtcompat import QApplication, QObject, QTimer, Qt, exec_app, is_deleted
from .service import TimetableService

PACKAGE_DIR = Path(__file__).resolve().parents[1]
TIMETABLE_WORDS = ("课表", "课程表", "timetable", "schedule")


def _is_timetable(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(word in lowered for word in TIMETABLE_WORDS)


def _say(pet, text: str, msec: int = 4000) -> None:
    """桌宠的唯一"说话"入口；没有这个方法就安静地跳过。"""
    speaker = getattr(pet, "show_bubble", None)
    if not callable(speaker):
        return
    try:
        speaker(text, msec)
    except Exception:  # noqa: BLE001 - 气泡不该影响功能
        pass


def _find_register_panel():
    try:
        from nailongpet.desktop.registry import register_panel

        return register_panel
    except Exception:  # noqa: BLE001 - 注册表是可选接口
        return None


def find_pet_class():
    """找到宿主项目的 PetWindow 类；返回 ``(类, 模块名)`` 或 ``(None, "")``。"""
    for candidate in (PACKAGE_DIR.parent.parent, PACKAGE_DIR.parent):
        if (candidate / "nailongpet" / "desktop" / "pet_window.py").is_file():
            text = str(candidate)
            if text not in sys.path:
                sys.path.insert(0, text)

    for module_name in ("nailongpet.desktop.pet_window", "desktop.pet_window"):
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - 逐个试，失败是常态
            continue
        pet_class = getattr(module, "PetWindow", None)
        if pet_class is not None:
            return pet_class, module_name

    if (PACKAGE_DIR / "pet_window.py").is_file() or (Path.cwd() / "pet_window.py").is_file():
        try:
            module = importlib.import_module("pet_window")
        except Exception:  # noqa: BLE001
            return None, ""
        pet_class = getattr(module, "PetWindow", None)
        if pet_class is not None:
            return pet_class, "pet_window"

    return None, ""


class TimetableIntegration(QObject):
    """持有当前面板实例，并负责把菜单点击接到面板上。"""

    def __init__(self, pet, service: TimetableService, parent=None, announce: bool = True,
                 auto_attach: bool = True):
        super().__init__(parent if isinstance(parent, QObject) else None)
        self.pet = pet
        self.service = service
        self.panel = None
        self.mode = "none"
        self._previous_handler = None
        self._wrapped = False
        # 统一入口可以自己分流菜单，这时只复用面板生命周期，不抢宿主接口。
        if auto_attach:
            self.attach()
        else:
            self.mode = "detached"
        if announce:
            QTimer.singleShot(1800, self._announce)

    # ------------------------------------------------------------------
    def attach(self) -> str:
        register = _find_register_panel()
        if register is not None:
            try:
                register("timetable", self._make_panel)
                self.mode = "registry"
                return self.mode
            except Exception:  # noqa: BLE001 - 注册表坏了就退回信号
                pass

        signal_name, signal = self._find_signal()
        if signal is not None:
            try:
                signal.connect(self.open_panel)
                self.mode = "signal:" + signal_name
            except Exception:  # noqa: BLE001
                self.mode = "none"
        else:
            self.mode = "none"

        # 菜单处理器照样要包装：PetWindow._on_menu 发完信号后会显示
        # "（待接入）课表"，包装一层返回 True 才是正确收尾。
        if self._wrap_menu_handler():
            if self.mode == "none":
                self.mode = "menu_handler"
            else:
                self.mode += "+menu_handler"
        return self.mode

    def _find_signal(self):
        for name in ("sig_open_schedule", "sig_open_timetable", "sig_open_schedule_panel"):
            signal = getattr(self.pet, name, None)
            if signal is not None and hasattr(signal, "connect"):
                return name, signal
        return "", None

    def _wrap_menu_handler(self) -> bool:
        previous = getattr(self.pet, "menu_handler", None)
        self._previous_handler = previous
        integration = self

        def handler(text):
            if _is_timetable(text):
                integration.open_panel()
                return True
            if callable(previous):
                try:
                    return bool(previous(text))
                except Exception:  # noqa: BLE001 - 别的模块炸了也不能拖累菜单
                    return False
            return False

        try:
            self.pet.menu_handler = handler
        except Exception:  # noqa: BLE001 - 宿主不让改就只靠信号
            return False
        self._wrapped = True
        return True

    # ------------------------------------------------------------------
    def _make_panel(self):
        from .panel import TimetablePanel

        panel = TimetablePanel(
            self.service,
            notify=lambda text, msec=3000: _say(self.pet, text, msec),
            host_note=self.mode,
        )
        panel.closed.connect(lambda p=panel: self._on_closed(p))
        panel.destroyed.connect(self._on_destroyed)
        return panel

    def open_panel(self):
        """点菜单时打开；已经开着就提到前面（所以信号 + 菜单同时触发也安全）。"""
        if self.panel is not None and not is_deleted(self.panel):
            self.panel.show()
            self.panel.raise_()
            self.panel.activateWindow()
            return self.panel

        self.panel = self._make_panel()
        self.panel.center_on_screen()
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()
        _say(self.pet, "课表已打开", 1500)
        return self.panel

    def _on_closed(self, panel) -> None:
        if self.panel is panel:
            self.panel = None

    def _on_destroyed(self, obj=None) -> None:
        if obj is None or self.panel is obj:
            self.panel = None

    # ------------------------------------------------------------------
    def briefing(self) -> str:
        try:
            return self.service.briefing()
        except Exception as exc:  # noqa: BLE001 - 读不到就别说
            return "课表暂时读不出来（{0}）".format(str(exc)[:40])

    def _announce(self) -> None:
        """启动后轻声报一句今天有几节课，不打扰。"""
        try:
            text = self.briefing()
        except Exception:  # noqa: BLE001
            return
        _say(self.pet, text, 6500)

    def shutdown(self) -> None:
        if self.panel is not None and not is_deleted(self.panel):
            self.panel.wait_for_worker(3000)
            try:
                self.panel.close()
            except Exception:  # noqa: BLE001 - 关窗失败不该拦住退出
                pass
            self.panel = None
        if self._wrapped:
            try:
                self.pet.menu_handler = self._previous_handler
            except Exception:  # noqa: BLE001
                pass
            self._wrapped = False


def attach(pet, service: TimetableService | None = None, **kwargs) -> TimetableIntegration:
    """把一个 ``TimetableIntegration`` 装到已有的桌宠实例上。"""
    service = service or TimetableService()
    return TimetableIntegration(pet, service, **kwargs)


def _place_pet(pet, app: QApplication) -> None:
    screen = app.primaryScreen()
    if screen is None:
        return
    area = screen.availableGeometry()
    try:
        pet.move(area.right() - pet.width() - 60, area.bottom() - pet.height() - 60)
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="奶龙桌宠 + 课表（接入运行）")
    parser.add_argument("--data", default=None, help="数据目录，默认本包 data/")
    parser.add_argument("--db", default=None, help="SQLite 路径")
    parser.add_argument("--source", default=None,
                        help="数据源：auto / local / demo / json / ics / canvas")
    parser.add_argument("--no-demo", action="store_true", help="不自动铺演示数据")
    parser.add_argument("--no-announce", action="store_true", help="启动时不冒泡报课")
    parser.add_argument("--panel-only", action="store_true", help="只开面板，不启动桌宠")
    parser.add_argument("--selftest", action="store_true", help="打开面板截图后退出")
    args = parser.parse_args(argv)

    # 新版桌宠的对话模块用 QtWebEngine 渲染公式，它要求这个属性在
    # QApplication 之前设好，否则 PetWindow 一 import 就报
    # "Qt WebEngine seems to be initialized from a plugin"。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([sys.argv[0], *(argv or [])])
    app.setApplicationName("NailongPet")
    app.setQuitOnLastWindowClosed(True)

    service = TimetableService(
        data_dir=Path(args.data) if args.data else None,
        db_path=Path(args.db) if args.db else None,
        allow_demo=not args.no_demo,
    )

    from .panel import TimetablePanel

    pet_class, module_name = (None, "")
    if not args.panel_only:
        pet_class, module_name = find_pet_class()

    if pet_class is None:
        panel = TimetablePanel(service, initial_source=args.source,
                               host_note="独立面板（没有找到桌宠）")
        panel.center_on_screen()
        app.aboutToQuit.connect(panel.wait_for_worker)
        if args.selftest:
            target = service.data_dir / "integrated_selftest.png"

            def _shot() -> None:
                panel.grab().save(str(target))
                print("panel screenshot:", target)

            QTimer.singleShot(900, _shot)
            QTimer.singleShot(1500, app.quit)
        panel.show()
        return exec_app(app)

    pet = pet_class()
    quit_signal = getattr(pet, "sig_quit", None)
    if quit_signal is not None:
        quit_signal.connect(app.quit)
    _place_pet(pet, app)
    pet.show()

    try:
        integration = TimetableIntegration(
            pet, service, announce=not args.no_announce
        )
    except Exception:  # noqa: BLE001 - 接入失败也不该让桌宠打不开
        traceback.print_exc()
        integration = None

    if integration is not None:
        print("[timetable] 宿主: {0}".format(module_name))
        print("[timetable] 接入方式: {0}".format(integration.mode))
        app.aboutToQuit.connect(integration.shutdown)

        if args.selftest:
            target = service.data_dir / "integrated_selftest.png"

            def _open() -> None:
                integration.open_panel()
                if integration.panel is not None:
                    if args.source:
                        index = integration.panel.source_combo.findData(args.source)
                        if index >= 0:
                            integration.panel.source_combo.setCurrentIndex(index)

            def _shot() -> None:
                if integration.panel is not None:
                    integration.panel.grab().save(str(target))
                    print("panel screenshot:", target)
                else:
                    print("panel 没有打开")

            QTimer.singleShot(700, _open)
            QTimer.singleShot(1700, _shot)
            QTimer.singleShot(2300, app.quit)

    return exec_app(app)


if __name__ == "__main__":
    sys.exit(main())
