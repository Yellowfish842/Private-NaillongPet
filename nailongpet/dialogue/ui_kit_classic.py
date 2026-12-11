import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPainter, QLinearGradient, QColor, QPen, QBrush
from PyQt5.QtWidgets import QWidget

PAPER = "#fffef8"
PAPER_2 = "#fff3cf"
EDGE = "#e8c96a"
INK = "#4a3b22"
INK_TITLE = "#8a5a12"
HINT = "#b08d4f"
GOLD = "#f7c948"
GOLD_HI = "#ffe08a"
GOLD_DEEP = "#e0b53f"
GOLD_FILL = "#ffe9a8"
ACCENT = "#e8862e"
LINK_GOLD = "#a16207"
ICON_GOLD = "#c8860d"
CHIP_LINK = "#8a5a12"
CHIP_BG = "#fdf6e3"
BUBBLE_AI_BG = "#ffffff"
BUBBLE_AI_EDGE = "#f0e2b6"
BUBBLE_ME_BG = "#fff3c9"
BUBBLE_ME_EDGE = "#f2d78f"
BUBBLE_ERR_BG = "#fdecec"
SOFT_BG = "#fff7e0"

if sys.platform == "darwin":
    FONT_STACK = '"PingFang SC","Hiragino Sans GB"'
elif sys.platform == "win32":
    FONT_STACK = '"Microsoft YaHei UI","PingFang SC"'
else:
    FONT_STACK = '"Noto Sans CJK SC","WenQuanYi Zen Hei"'

MUTED_CLASSIC = "#a8946a"


def classic_bubble_body(role, inner, error=False, pending=False,
                        color="#4a3b22"):
    if role == "assistant" and not error and not pending:
        return ('<table width="100%%" cellspacing="0" cellpadding="8" '
                'border="1" bordercolor="%s" bgcolor="%s">'
                '<tr><td>%s</td></tr></table>'
                % (BUBBLE_AI_EDGE, BUBBLE_AI_BG, inner))
    if role == "user" and not error:
        return ('<table align="right" width="72%%" cellspacing="0" '
                'cellpadding="8" border="1" bordercolor="%s" '
                'bgcolor="%s"><tr><td><span style="color:%s;">'
                '%s</span></td></tr></table>'
                % (BUBBLE_ME_EDGE, BUBBLE_ME_BG, color, inner))
    bg = BUBBLE_ERR_BG if error else SOFT_BG
    return '<span style="background-color:%s; color:%s;">%s</span>' % (
        bg, color, inner)


class _RootBackdrop(QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, QColor(PAPER))
        grad.setColorAt(1.0, QColor(PAPER_2))
        p.setPen(QPen(QColor(EDGE), 1))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 12, 12)


QSS_CHAT = """
/* ---- 根窗口：奶白→奶油黄渐变 + 金描边 ---- */
QWidget#chatRoot {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 %(PAPER)s, stop:1 %(PAPER_2)s);
    border: 1px solid %(EDGE)s;
}
QWidget { font-family: %(FONT_STACK)s; }

QLabel { color: %(INK)s; font-size: 13px; background: transparent; }
QLabel[role="title"] { font-size: 15px; font-weight: 700; color: %(INK_TITLE)s; }
QLabel[role="hint"]  { color: %(HINT)s; font-size: 11px; }

/* ---- 输入卡片：白底圆角容器（输入框 + 附件/发送按钮套壳）---- */
QWidget#inputCard {
    background: #ffffff;
    border: 1px solid #f0e2b6;
    border-radius: 14px;
}
QWidget#inputCard QTextEdit {
    background: transparent; border: none; border-radius: 0;
    padding: 4px 2px;
}
QWidget#inputCard QTextEdit:focus { border: none; }

/* ---- 输入类：白底圆角，聚焦金描边 ---- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {
    background: #ffffff;
    border: 1px solid #e8dcb8;
    border-radius: 10px;
    padding: 5px 10px;
    color: %(INK)s;
    font-size: 13px;
    selection-background-color: %(GOLD_FILL)s;
    selection-color: %(INK)s;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QComboBox:focus {
    border: 1px solid #f0b429;
    background: #fffdf4;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView {
    background: #fffdf5;
    border: 1px solid %(EDGE)s;
    border-radius: 8px;
    selection-background-color: %(GOLD_FILL)s;
    selection-color: %(INK)s;
    outline: none;
}

/* ---- 主按钮：金色渐变胶囊，悬停提亮，按下加深 ---- */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 %(GOLD_HI)s, stop:1 %(GOLD)s);
    color: #6b4a00;
    border: 1px solid %(GOLD_DEEP)s;
    border-radius: 10px;
    padding: 6px 18px;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #ffdf7e, stop:1 #ffd45e);
    border-color: #d9a92e;
}
QPushButton:pressed { background: #f2bd3c; }
QPushButton:disabled { background: #f4ead0; color: #b7a987; border-color: #e6d9b4; }
QPushButton:checked { background: %(GOLD_FILL)s; border-color: %(GOLD_DEEP)s; }
/* 幽灵按钮：奶白底焦糖字金细线（工具行/换肤钮） */
QPushButton[role="ghost"] {
    background: #fffdf5; color: %(INK_TITLE)s; font-weight: 600;
    border: 1px solid %(EDGE)s;
}
QPushButton[role="ghost"]:hover { background: #fff3cf; }
QPushButton[role="ghost"]:pressed { background: %(GOLD_FILL)s; }
/* 柔和方块（输入卡片内的附件按钮）：淡奶黄底 */
QPushButton[role="soft"] {
    background: #fff7e0; color: %(ICON_GOLD)s; font-weight: 600;
    border: 1px solid #f3e5bb;
    border-radius: 10px;
}
QPushButton[role="soft"]:hover { background: %(GOLD_FILL)s; }
QPushButton[role="soft"]:pressed { background: #ffe9a8; }
QToolButton[role="ghost"] {
    background: #fffdf5; color: %(INK_TITLE)s; border: 1px solid %(EDGE)s;
    border-radius: 8px; font-size: 11px; font-weight: 600; padding: 4px 2px;
}
QToolButton[role="ghost"]:hover { background: #fff3cf; }
QToolButton[role="ghost"]:pressed { background: %(GOLD_FILL)s; }

/* ---- 滑杆 ---- */
QSlider::groove:horizontal { height: 6px; background: #f1e2b6; border-radius: 3px; }
QSlider::sub-page:horizontal { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #ffd45e, stop:1 %(GOLD)s); border-radius: 3px; }
QSlider::handle:horizontal {
    width: 16px; height: 16px; margin: -6px 0;
    border-radius: 8px; background: #fffdf5; border: 2px solid #e0a92f;
}
QSlider::handle:horizontal:hover { background: %(GOLD_FILL)s; }

/* ---- 滚动条：细圆角，悬停加深 ---- */
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: #e3d3a4; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #d4bd7f; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 2px; }
QScrollBar::handle:horizontal { background: #e3d3a4; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: #d4bd7f; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---- 复选框 ---- */
QCheckBox { color: %(INK)s; font-size: 13px; spacing: 7px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid #d8c68e; background: #ffffff;
}
QCheckBox::indicator:hover { border-color: #e0a92f; }
QCheckBox::indicator:checked {
    background: %(GOLD)s; border-color: %(GOLD_DEEP)s;
    image: none;
}

/* ---- tooltip ---- */
QToolTip {
    background: #fffdf5; color: #6b4a00;
    border: 1px solid %(EDGE)s; border-radius: 6px;
    padding: 5px 10px; font-size: 12px;
}

/* ---- 窗口内菜单 ---- */
QMenu {
    background: #fffdf5;
    border: 1px solid #e3c878;
    border-radius: 10px;
    padding: 6px;
}
QMenu::item { padding: 7px 26px 7px 12px; border-radius: 7px; color: #4a3212; font-size: 13px; }
QMenu::item:selected { background: %(GOLD_FILL)s; }
QMenu::item:pressed { background: %(GOLD)s; }
QMenu::separator { height: 1px; background: #f0e2b6; margin: 5px 10px; }

QTextBrowser { background: transparent; border: none; }
QListWidget, QListWidget::item { background: transparent; border: none; }
QListWidget::item:selected { background: %(GOLD_FILL)s; color: %(INK)s; }
""" % {"FONT_STACK": FONT_STACK, "PAPER": PAPER, "PAPER_2": PAPER_2,
       "EDGE": EDGE, "INK": INK, "INK_TITLE": INK_TITLE, "HINT": HINT,
       "GOLD": GOLD, "GOLD_HI": GOLD_HI, "GOLD_DEEP": GOLD_DEEP,
       "GOLD_FILL": GOLD_FILL, "ICON_GOLD": ICON_GOLD}


def is_mac_native_gui():
    import os
    if sys.platform != "darwin":
        return False
    return os.environ.get("QT_QPA_PLATFORM", "").lower() not in (
        "offscreen", "minimal")


def apply_chat_theme(win, classic):
    if classic:
        win.setObjectName("chatRoot")
        win.setStyleSheet(QSS_CHAT)
        if is_mac_native_gui():
            bd = getattr(win, "_classic_backdrop", None)
            if bd is not None:
                bd.hide()
        else:
            bd = getattr(win, "_classic_backdrop", None)
            if bd is None:
                bd = _RootBackdrop(win)
                win._classic_backdrop = bd
            bd.setGeometry(0, 0, win.width(), win.height())
            bd.show()
            bd.lower()
        for child in win.findChildren(QWidget):
            if child.objectName() == "inputCardHost":
                child.setObjectName("inputCard")
    else:
        win.setObjectName("")
        win.setStyleSheet("")
        bd = getattr(win, "_classic_backdrop", None)
        if bd is not None:
            bd.hide()
        for child in win.findChildren(QWidget):
            if child.objectName() == "inputCard":
                child.setObjectName("inputCardHost")
    for child in win.findChildren(QWidget):
        child.style().unpolish(child)
        child.style().polish(child)
    win.style().unpolish(win)
    win.style().polish(win)


