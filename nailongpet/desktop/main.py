"""启动入口（desktop base）。

三种启动方式，**都能用**：

    # 1) 作为包运行（推荐，在仓库根目录）
    python -m nailongpet.desktop.main

    # 2) 直接跑这个文件（在哪个目录都行，Windows 上也一样）
    python nailongpet\\desktop\\main.py
    python main.py                      # 已经 cd 进 desktop 目录时

    # 3) 简写
    python -m nailongpet.desktop

可选参数：
    --selftest   3 秒后自动截图并退出（截图存到系统临时目录）
    --debug      把窗口几何写到临时目录的 pet_geom.txt，用来确认窗口真的显示出来了

为什么第 2 种也能用：直接执行 .py 时 __package__ 是空的，相对导入会报
"attempted relative import with no known parent package"。下面做了自举处理，
把仓库根加进 sys.path 并改成绝对导入。
"""
import os
import sys
import tempfile
from pathlib import Path

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtWidgets import QApplication

# QtWebEngineWidgets 必须在 QApplication 创建之前完成首次导入（Qt 官方要求）。
# 聊天窗口是懒加载的（pet_window._ensure_chat 在点开"对话"菜单时才 import
# dialogue），那时 QApplication 早已存在，会导致 math_render 顶层的 WebEngine
# 导入失败、公式静默退化为纯文本。提前导入一次进 sys.modules 即永久安全；
# main() 里的 AA_ShareOpenGLContexts 再兜底其他导入顺序。
try:
    from PyQt5 import QtWebEngineWidgets  # noqa: F401
except ImportError:
    pass

if __package__ in (None, ""):
    # 直跑 main.py：自举成包导入。
    # 优先按 "仓库根/nailongpet/desktop/main.py" 的布局找仓库根；
    # 如果 desktop 这个文件夹被单独拷出来（没有外层 nailongpet/），
    # 退回到"同目录顶层模块"的导入方式。
    _HERE = Path(__file__).resolve()
    _ROOT = None
    for _cand in (_HERE.parents[2], _HERE.parents[1]):
        if (_cand / "nailongpet" / "desktop").is_dir():
            _ROOT = _cand
            break
    if _ROOT is not None:
        if str(_ROOT) not in sys.path:
            sys.path.insert(0, str(_ROOT))
        from nailongpet.desktop.pet_window import PetWindow
    else:
        if str(_HERE.parent) not in sys.path:
            sys.path.insert(0, str(_HERE.parent))
        from pet_window import PetWindow
else:
    from .pet_window import PetWindow

TMP_DIR = Path(tempfile.gettempdir())


def main():
    # 证据管道：desktop 目录被单独拷出（无 nailongpet 包）时静默跳过
    try:
        from nailongpet import petlog
        petlog.setup_logging()
    except ImportError:
        pass

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    # 兜底：WebEngine 在 QApplication 之后才被懒加载导入时也允许补导入。
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)

    pet = PetWindow()
    from nailongpet.desktop.canvas_bridge import CanvasBridge
    bridge = CanvasBridge(pet)
    app.aboutToQuit.connect(bridge.shutdown)
    pet.sig_quit.connect(app.quit)

    # 诊断：把本次实际加载的 pet_window 来源写到临时文件（排查"多个副本"问题）
    try:
        import nailongpet.desktop.pet_window as _pw_mod
        with open(str(TMP_DIR / "pet_loaded_from.txt"), "w", encoding="utf-8") as f:
            f.write("%s\nlogged_in=%s\n" % (
                _pw_mod.__file__,
                __import__("nailongpet.desktop.pet_window",
                           fromlist=["ai_config"]).ai_config.is_logged_in()))
    except Exception as _e:
        try:
            with open(str(TMP_DIR / "pet_loaded_from.txt"), "w", encoding="utf-8") as f:
                f.write("diag error: %r\n" % _e)
        except OSError:
            pass

    # 放到主屏右下角（桌面宠物的默认位置）
    screen = app.primaryScreen().availableGeometry()
    pet.move(screen.right() - pet.width() - 60, screen.bottom() - pet.height() - 60)
    pet.show()
    from nailongpet.launch import BackgroundControl
    control = BackgroundControl(app)

    # 调试用：把"窗口真的在屏幕上"这件事落成文件，而不是只看 isVisible()
    if "--debug" in sys.argv or os.environ.get("NAILONGPET_DEBUG"):
        def _dump():
            g = pet.frameGeometry()
            try:
                with open(str(TMP_DIR / "pet_geom.txt"), "w", encoding="utf-8") as f:
                    f.write(
                        "visible=%s geom=(%d,%d %dx%d) screen=%s\n" % (
                            pet.isVisible(), g.x(), g.y(), g.width(), g.height(),
                            app.primaryScreen().availableGeometry().getRect(),
                        )
                    )
            except OSError:
                pass
        QTimer.singleShot(600, _dump)

    if "--selftest" in sys.argv:
        _shot_path = TMP_DIR / "pet_selftest.png"

        def _shot():
            ok = pet.grab().save(str(_shot_path))
            try:
                # 告诉用户截图在哪（Windows 控制台编码不支持时静默跳过）
                print("selftest screenshot: %s (saved=%s)" % (_shot_path, ok))
            except Exception:
                pass
            pet.bubble.show_text("骨架自检：透明+置顶+气泡 OK", 3000)

        QTimer.singleShot(1200, _shot)
        QTimer.singleShot(2200, lambda: pet.grab().save(str(TMP_DIR / "pet_selftest2.png")))
        QTimer.singleShot(3000, app.quit)

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
