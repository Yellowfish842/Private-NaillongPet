"""启动入口（desktop base）。

在仓库根目录执行：

    python3 -m nailongpet.desktop.main              # 正常启动
    python3 -m nailongpet.desktop.main --selftest   # 3 秒后自动截图并退出
    python3 -m nailongpet.desktop.main --debug      # 把窗口几何写到 /tmp/pet_geom.txt

或者直接双击仓库根目录的 run.command（macOS / Linux）/ run.bat（Windows）。
"""
import os
import sys

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QApplication

from .pet_window import PetWindow


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)

    pet = PetWindow()

    # 放到主屏右下角（桌面宠物的默认位置）
    screen = app.primaryScreen().availableGeometry()
    pet.move(screen.right() - pet.width() - 60, screen.bottom() - pet.height() - 60)
    pet.show()

    selftest = "--selftest" in sys.argv

    # 调试用：--debug 或 NAILONGPET_DEBUG=1 时把窗口状态写到 /tmp/pet_geom.txt，
    # 用来确认"窗口真的在屏幕上"而不是只在内存里 isVisible()。
    if "--debug" in sys.argv or os.environ.get("NAILONGPET_DEBUG"):
        def _dump():
            g = pet.frameGeometry()
            with open("/tmp/pet_geom.txt", "w") as f:
                f.write(
                    "visible=%s geom=(%d,%d %dx%d) screen=%s\n" % (
                        pet.isVisible(), g.x(), g.y(), g.width(), g.height(),
                        app.primaryScreen().availableGeometry().getRect(),
                    )
                )
        QTimer.singleShot(600, _dump)

    if selftest:
        def _shot():
            pet.grab().save("/tmp/pet_selftest.png")
            pet.bubble.show_text("骨架自检：透明+置顶+气泡 OK", 3000)
        QTimer.singleShot(1200, _shot)
        QTimer.singleShot(2200, lambda: pet.grab().save("/tmp/pet_selftest2.png"))
        QTimer.singleShot(3000, app.quit)

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
