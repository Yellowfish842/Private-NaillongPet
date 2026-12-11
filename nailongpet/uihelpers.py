"""面板公共动作：居中显示、把提示转发成桌宠气泡。"""
from PyQt5.QtWidgets import QApplication


def center_on_screen(widget):
    screen = QApplication.primaryScreen()
    if screen is None:
        return
    area = screen.availableGeometry()
    widget.move(
        area.center().x() - widget.width() // 2,
        area.center().y() - widget.height() // 2,
    )


def notify(panel, text):
    """调用面板注册的气泡回调；气泡炸了不能影响面板。"""
    callback = getattr(panel, "_notify_callback", None)
    if not callback:
        return
    try:
        callback(text)
    except Exception:
        pass
