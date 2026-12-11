"""经典主题「奶龙黄」（双版本 UI 之一，2026-12-07 用户要求保留两版）。

两个界面版本：
    minimal —— 现在的「最简版」：Qt 原生窗口 + 默认控件外观（默认）；
    classic —— 之前的「奶龙黄版」：奶白→奶油黄渐变纸面 + 金色渐变按钮 +
               白卡输入区 + 白色卡片/奶油黄卡片气泡（本模块）。

版本开关存配置键 chat_theme（"minimal"/"classic"），聊天窗工具行的
「奶龙黄 / 简洁」按钮一键互切，即时生效、重启记住。

本模块只做「皮肤」：QSS 样式表 + 窗口背景板 + 气泡 HTML 取色常量。
窗口保持系统原生标题栏（不做无边框改造）——旧版的无边框 + 隐藏标题栏
方案曾引发拖动抖动与 CapsLock 切中英失效（2026-11/12 排查记录），
两版共用原生窗框最稳。
"""
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPainter, QLinearGradient, QColor, QPen, QBrush
from PyQt5.QtWidgets import QWidget

# ---------------------------------------------------------------- 主题令牌
PAPER = "#fffef8"        # 纸面·奶白（渐变起点）
PAPER_2 = "#fff3cf"      # 纸面·奶油黄（渐变末端）
EDGE = "#e8c96a"         # 金描边
INK = "#4a3b22"          # 正文·深咖
INK_TITLE = "#8a5a12"    # 标题·焦糖
HINT = "#b08d4f"         # 提示·浅棕
GOLD = "#f7c948"         # 主金色（按钮渐变深端）
GOLD_HI = "#ffe08a"      # 主金色（按钮渐变亮端）
GOLD_DEEP = "#e0b53f"    # 金·描边
GOLD_FILL = "#ffe9a8"    # 金·选中底
ACCENT = "#e8862e"       # 点缀橙（眉标/生成中）
LINK_GOLD = "#a16207"    # 链接/强调·琥珀
ICON_GOLD = "#c8860d"    # 图标·金褐
CHIP_LINK = "#8a5a12"    # 附件 chip·焦糖
CHIP_BG = "#fdf6e3"      # 附件 chip·底
BUBBLE_AI_BG = "#ffffff"     # 奶龙气泡·白卡
BUBBLE_AI_EDGE = "#f0e2b6"   # 奶龙气泡·金细边
BUBBLE_ME_BG = "#fff3c9"     # 我的气泡·奶油黄卡
BUBBLE_ME_EDGE = "#f2d78f"   # 我的气泡·边
BUBBLE_ERR_BG = "#fdecec"    # 错误气泡·淡红
SOFT_BG = "#fff7e0"          # 柔和方块底（输入卡内按钮）

if sys.platform == "darwin":
    FONT_STACK = '"PingFang SC","Hiragino Sans GB"'
elif sys.platform == "win32":
    FONT_STACK = '"Microsoft YaHei UI","PingFang SC"'
else:
    FONT_STACK = '"Noto Sans CJK SC","WenQuanYi Zen Hei"'

# ---------------------------------------------------------------- 气泡取色
# 思考过程/状态行灰棕（渲染 mixin 与 _fmt_muted 在 classic 下取此值）
MUTED_CLASSIC = "#a8946a"


def classic_bubble_body(role, inner, error=False, pending=False,
                        color="#4a3b22"):
    """消息正文卡片（仅 classic 主题调用）：
    奶龙=白卡金细边靠左；我=奶油黄卡靠右（焦糖字）；流式/错误=色块
    （流式受 UTF-16 位置追踪限制不能包表格，见旧版注释）。"""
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


# ---------------------------------------------------------------- 背景板
class _RootBackdrop(QWidget):
    """QPainter 自绘渐变纸面（半透明平台上 QSS 背景不可靠时的兜底）。"""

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


# ---------------------------------------------------------------- 样式表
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
    """macOS 真机（非 offscreen 无头）：用不透明窗面，跳过自绘背景板。"""
    import os
    if sys.platform != "darwin":
        return False
    return os.environ.get("QT_QPA_PLATFORM", "").lower() not in (
        "offscreen", "minimal")


def apply_chat_theme(win, classic):
    """把聊天窗口切成 classic（奶龙黄）或 minimal（Qt 默认）皮肤。

    纯外观操作，可反复调用即时切换：objectName + 样式表 + 背景板
    显隐 + 输入卡套壳属性 + 消息区透明。布局与控件层级不动，
    流式渲染/事件过滤均不受影响。
    """
    from PyQt5.QtWidgets import QStyle
    if classic:
        win.setObjectName("chatRoot")
        win.setStyleSheet(QSS_CHAT)
        if is_mac_native_gui():
            # 不透明原生窗：QSS 渐变直接铺满，无需背景板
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
        # 输入卡白底圆角套壳 + 输入框透明化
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
    # polish 一次让 QSS 属性选择器（role=ghost/soft）立即重算
    for child in win.findChildren(QWidget):
        child.style().unpolish(child)
        child.style().polish(child)
    win.style().unpolish(win)
    win.style().polish(win)


def resize_backdrop(win):
    """窗口 resize 时同步背景板尺寸（minimal/非 mac 下自动空转）。"""
    bd = getattr(win, "_classic_backdrop", None)
    if bd is not None and bd.isVisible():
        bd.setGeometry(0, 0, win.width(), win.height())
