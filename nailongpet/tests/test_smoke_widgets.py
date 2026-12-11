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
    viewer = Viewer(offline=True)
    assert viewer.styleSheet() == "", "Canvas 界面不应再带局部 QSS"
    _sweep(viewer)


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


def _scratch_db(suffix):
    td = tempfile.TemporaryDirectory()
    return td, os.path.join(td.name, suffix)


def test_materials_panel_builds():
    """资料面板：app.py 模块级 import 到它，但此前没有任何测试构造过。"""
    from nailongpet.NailongPet_Materials.materials.panel import MaterialsPanel
    from nailongpet.NailongPet_Materials.materials.service import MaterialsService
    td, db = _scratch_db("materials.db")
    try:
        panel = MaterialsPanel(MaterialsService(db))
        _sweep(panel)
    finally:
        td.cleanup()


def test_timetable_panel_builds():
    """课表面板：app.py 里是 integrate.py 函数内延迟导入，导入测试碰不到它。"""
    from nailongpet.NailongPet_Timetable.timetable.panel import TimetablePanel
    from nailongpet.NailongPet_Timetable.timetable.service import TimetableService
    td = tempfile.TemporaryDirectory()
    try:
        panel = TimetablePanel(TimetableService(data_dir=os.path.join(td.name, "tt")))
        _sweep(panel)
        panel.wait_for_worker(3000) if hasattr(panel, "wait_for_worker") else None
    finally:
        td.cleanup()


def test_chat_shell_builds():
    """对话主窗口 + 两个设置对话框：原先只有 tools/ui_check.py 这个手工入口会构造。"""
    from nailongpet.dialogue.chat_window import ChatWindow
    from nailongpet.dialogue.login_dialog import BrainDialog
    from nailongpet.dialogue.settings_dialog import SettingsDialog
    win = ChatWindow(theme="minimal")
    _sweep(win)
    for cls in (BrainDialog, SettingsDialog):
        dlg = cls(theme="minimal")
        assert dlg.windowTitle(), "对话框没设标题，说明构造走进异常分支"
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
               test_user_profile_dialog_builds, test_materials_panel_builds,
               test_timetable_panel_builds, test_chat_shell_builds,
               test_petlog_setup_is_idempotent,
               test_asr_skipped, test_capslock_skipped, test_image_convert_skipped]:
        fn()
    print("冒烟通过 7 项，显式跳过 %d 项：%s"
          % (len(SKIPPED), "、".join(n for n, _w in SKIPPED)))
