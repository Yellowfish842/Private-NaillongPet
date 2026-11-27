"""接入自检：真的建一个 PetWindow，点一次「📅 课表」，看面板开没开。

这是唯一能证明"接入模式"成立的检查 —— 不改仓库里任何一行原有代码，
只在外面包一层。它会短暂弹一下桌宠和面板（几秒后自己关掉）。

用法（在 NailongPet_Timetable 目录下）::

    python tools/integration_check.py
    python tools/integration_check.py --keep      # 留下截图
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from PyQt5.QtCore import Qt  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

from timetable.integrate import (  # noqa: E402
    TIMETABLE_WORDS,
    TimetableIntegration,
    find_pet_class,
)
from timetable.service import TimetableService  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ✓ " if condition else "  ✗ ") + message)
    if not condition:
        FAILURES.append(message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="课表接入自检（会真的开一次桌宠）")
    parser.add_argument("--keep", action="store_true", help="保留截图")
    args = parser.parse_args(argv)

    # 新版桌宠的对话模块带 QtWebEngine，这个属性必须在 QApplication 之前设好，
    # 否则 PetWindow 一 import 就报 "initialized from a plugin"，找宿主直接失败。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication([sys.argv[0]])
    work = Path(tempfile.mkdtemp(prefix="timetable-integrate-"))
    service = TimetableService(data_dir=work)

    print("[1] 找宿主")
    pet_class, module_name = find_pet_class()
    check(pet_class is not None, "找到了 PetWindow（{0}）".format(module_name or "没找到"))
    if pet_class is None:
        print("没有桌宠也能用：python -m timetable.panel")
        shutil.rmtree(work, ignore_errors=True)
        return 1

    pet = pet_class()
    pet.show()
    for _ in range(3):
        app.processEvents()

    print("\n[2] 自动识别宿主接口")
    integration = TimetableIntegration(pet, service, announce=False)
    print("    接入方式:", integration.mode)
    check("signal:" in integration.mode or integration.mode == "registry",
          "挂上了信号或注册表")
    check("menu_handler" in integration.mode or integration.mode == "registry",
          "接管了菜单处理器（不接管的话会冒「待接入」占位提示）")

    print("\n[3] 点菜单「📅 课表」")
    menu_item = "📅  课表"
    pet._on_menu(menu_item, pet.sig_open_schedule)
    for _ in range(4):
        app.processEvents()
    panel = integration.panel
    check(panel is not None, "面板被打开了")
    if panel is not None:
        check(panel.isVisible(), "面板是可见的")
        check(any(word in menu_item for word in TIMETABLE_WORDS), "菜单项里确实有「课表」")
        bubble_text = getattr(pet.bubble, "_text", "")
        check("待接入" not in bubble_text,
              "没有冒「待接入」占位提示（气泡：{0!r}）".format(bubble_text))
        panel.grab().save(str(HERE / "data" / "integration_check.png"))
        print("    截图:", HERE / "data" / "integration_check.png")

        print("\n[4] 再点一次不会开出第二个面板")
        again = integration.open_panel()
        check(again is panel, "同一个面板实例被提到前面")

        print("\n[5] 直接发信号也能开（不依赖菜单）")
        panel.close()
        for _ in range(3):
            app.processEvents()
        pet.sig_open_schedule.emit()
        for _ in range(4):
            app.processEvents()
        check(integration.panel is not None and integration.panel.isVisible(),
              "sig_open_schedule 单独触发也能开面板")

        print("\n[6] 一句话播报")
        text = integration.briefing()
        print("    播报:", text)
        check(bool(text) and "课" in text, "能生成一句给桌宠说的话")

        print("\n[7] 退出时收拾干净")
        before = pet.menu_handler
        integration.shutdown()
        for _ in range(3):
            app.processEvents()
        check(pet.menu_handler is not before, "menu_handler 已经还原")
        check(integration.panel is None, "面板引用已清空")

    pet.close()
    for _ in range(2):
        app.processEvents()
    shutil.rmtree(work, ignore_errors=True)

    print("\n" + ("全部通过 ✓" if not FAILURES else "有 {0} 项不通过".format(len(FAILURES))))
    for item in FAILURES:
        print("  -", item)
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
