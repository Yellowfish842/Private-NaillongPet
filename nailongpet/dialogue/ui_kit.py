"""共享 UI 基建：奶龙风格的窗口样式、可拖动的自定义标题栏。"""
from PyQt5.QtCore import Qt, QPoint
from PyQt5.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton

# 统一的奶龙配色（和气泡、菜单一致）
QSS = """
QWidget#nailongRoot {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #fffef8, stop:1 #fff3cf);
    border: 2px solid #e8c96a;
    border-radius: 14px;
}
QLabel { color: #4a3b22; font-size: 13px; }
QLabel[role="title"] { font-size: 14px; font-weight: bold; color: #8a5a12; }
QLabel[role="hint"]  { color: #b08d4f; font-size: 11px; }
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {
    background: #ffffff;
    border: 1px solid #e3cf95;
    border-radius: 8px;
    padding: 5px 8px;
    color: #4a3b22;
    font-size: 13px;
    selection-background-color: #ffe9a8;
    selection-color: #4a3b22;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QComboBox:focus {
    border: 1px solid #f0b429;
}
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #ffe08a, stop:1 #f7c948);
    color: #6b4a00;
    border: 1px solid #e0b53f;
    border-radius: 9px;
    padding: 6px 18px;
    font-size: 13px;
    font-weight: bold;
}
QPushButton:hover { background: #ffdf7e; }
QPushButton:pressed { background: #f2bd3c; }
QPushButton:disabled { background: #f4ead0; color: #b7a987; }
QPushButton[role="ghost"] {
    background: #fffdf5; color: #8a5a12; font-weight: normal;
    border: 1px solid #e8c96a;
}
QSlider::groove:horizontal {
    height: 6px; background: #f1e2b6; border-radius: 3px;
}
QSlider::sub-page:horizontal { background: #f7c948; border-radius: 3px; }
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0;
    border-radius: 8px; background: #ffdf7e; border: 2px solid #e0a92f;
}
QTextBrowser {
    background: transparent; border: none;
}
"""


def apply_nailong_style(widget):
    widget.setStyleSheet(QSS)


class TitleBar(QWidget):
    """无边框窗口的可拖动标题栏：图标 + 标题 + 可选按钮。"""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self._drag_offset = None
        self.setFixedHeight(42)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(8)

        icon = QLabel("🐲")
        icon.setStyleSheet("font-size:18px; border:none; background:transparent;")
        lay.addWidget(icon)

        self.lbl_title = QLabel(title)
        self.lbl_title.setProperty("role", "title")
        lay.addWidget(self.lbl_title)
        lay.addStretch(1)

    def add_button(self, btn):
        """在标题栏右侧追加按钮（在窗口 show 之前调用）。"""
        self.layout().addWidget(btn)

    # 拖动：按住标题栏移动整个窗口
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            win = self.window()
            self._drag_offset = e.globalPos() - win.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            win = self.window()
            target = e.globalPos() - self._drag_offset
            drag_to = getattr(win, "_drag_chat_window", None)
            if drag_to is not None:
                drag_to(target.x(), target.y())
            else:
                # 仅保留给其他无边框窗口；ChatWindow 必须走边界控制。
                win.move(target)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag_offset = None
        e.accept()

    def mouseDoubleClickEvent(self, e):
        e.accept()   # 双击不做事，防止误触
