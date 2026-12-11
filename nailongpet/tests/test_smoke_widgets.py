"""冒烟测试：把 coverage 为 0% 的重模块真的构造一次。

目标不是覆盖业务分支，而是挡住 import 期/构造期的崩溃（viewer 本周刚改过色值）。
依赖设备或 HEIC 的三项无法在离屏环境跑，显式 skip 并在 README 注明。
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from PyQt5.QtWidgets import QApplication, QWidget                # noqa: E402

_APP = QApplication.instance() or QApplication(sys.argv[:1])

SKIPPED = []


def _skip(name, why):
    SKIPPED.append((name, why))
    print("SKIP %s（%s）" % (name, why))


def _sweep(widget):
    """构造后抓一帧再关：触发 paint 路径，能抓到 paint 里的异常。"""
    widget.resize(800, 600)
    widget.show()
    _APP.processEvents()
    shot = widget.grab()
    assert not shot.isNull(), "grab() 返回空图，说明没画出来"
    widget.close()
    widget.deleteLater()
    _APP.processEvents()


def test_canvas_viewer_builds():
    from nailongpet.canvas.viewer import Viewer
    from nailongpet.canvas import viewer as viewer_mod
    assert len(viewer_mod.STYLE) > 200, "STYLE 被同名赋值清空了，界面会掉样式"
    _sweep(Viewer(offline=True))


def test_account_dialog_builds():
    from nailongpet.dialogue.account_dialog import AccountDialog
    dlg = AccountDialog()
    assert dlg.windowTitle()
    dlg.close()
    dlg.deleteLater()
    _APP.processEvents()


def test_user_profile_dialog_builds():
    from nailongpet.dialogue.user_profile_dialog import AvatarPickerDialog
    dlg = AvatarPickerDialog(first_time=True)
    assert dlg.findChildren(QWidget), "对话框没造出任何控件"
    dlg.resize(520, 420)
    dlg.show()
    _APP.processEvents()
    assert not dlg.grab().isNull()
    dlg.close()
    dlg.deleteLater()
    _APP.processEvents()


def test_petlog_setup_is_idempotent():
    from nailongpet import petlog
    with tempfile.TemporaryDirectory() as td:
        os.environ["NAILONGPET_LOG_DIR"] = td
        try:
            first = petlog.setup_logging(console=False, force=True)
            second = petlog.setup_logging(console=False)
            assert first == second, "重复 setup 应该复用同一个日志文件"
            assert petlog.log_path().parent.exists()
            petlog.reset()
        finally:
            os.environ.pop("NAILONGPET_LOG_DIR", None)


def test_asr_skipped():
    _skip("asr", "需要本机语音设备/模型，离屏环境无法验证")


def test_capslock_skipped():
    _skip("capslock_fallback", "需要真实键盘事件流，离屏无法验证")


def test_image_convert_skipped():
    _skip("image_convert", "依赖 HEIC/系统解码器，CI 环境不可用")


if __name__ == "__main__":
    for fn in [test_canvas_viewer_builds, test_account_dialog_builds,
               test_user_profile_dialog_builds, test_petlog_setup_is_idempotent,
               test_asr_skipped, test_capslock_skipped, test_image_convert_skipped]:
        fn()
    print("冒烟通过 4 项，显式跳过 %d 项：%s"
          % (len(SKIPPED), "、".join(n for n, _w in SKIPPED)))
