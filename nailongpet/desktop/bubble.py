"""显示普通文字和可点击列表行的桌宠气泡。

课堂展示版使用普通矩形白底、系统默认字体和简单淡入淡出；对外接口不变。

对外：
    bub = BubbleWindow()
    bub.show_text("你好", msec=3000)        # 纯文字
    bub.show_lines(头, [(行文本, 数据或None)], msec)  # 可点击行；数据 None 灰显
    bub.line_clicked                        # 点击行时发出(数据)
    bub.follow(pet_rect)                    # 贴到宠物头顶（每次移动后调用）

绘制分层（paintEvent，从下到上）：
    投影（多层半透明圆角矩形近似高斯模糊）→ 卡片 → 尾巴；
    QLabel 透明背景叠在卡片中央，只负责文字、富文本和链接。
"""
from html import escape

from PyQt5.QtCore import (
    Qt, QTimer, QPropertyAnimation, QEasingCurve, pyqtSignal)
from PyQt5.QtGui import (
    QFont, QFontMetrics, QColor, QPainter, QPen, QBrush)
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

MAX_W = 560
# 窗口四周留出的透明边距：左右给投影，底部给尾巴+投影，顶部给投影
M_L, M_T, M_R, M_B = 4, 4, 4, 4
TAIL_W, TAIL_H = 0, 0
RADIUS = 0
SHADOW_LAYERS = 0

CARD_FILL = QColor("#ffffff")
CARD_LINE = QColor("#808080")


def _ui_font(size=12):
    """使用系统默认界面字体。"""
    f = QFont()
    f.setPointSize(size)
    return f


class BubbleWindow(QWidget):
    line_clicked = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.label = QLabel(self)
        self.label.setFont(_ui_font(12))
        self.label.setStyleSheet("")
        self.label.setMargin(6)
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(MAX_W)
        self.label.linkActivated.connect(self._on_link)

        box = QVBoxLayout(self)
        box.setContentsMargins(M_L, M_T, M_R, M_B)
        box.addWidget(self.label)

        self._text = ""
        self._header = ""
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._anim = None          # 当前淡入/淡出动画

    # ================= 普通矩形气泡 =================
    def _card_rect(self):
        """卡片矩形（窗口内容区去掉四周留白）。"""
        return self.rect().adjusted(M_L, M_T, -M_R, -M_B)

    def paintEvent(self, _e):
        p = QPainter(self)
        card = self._card_rect()
        p.setPen(QPen(CARD_LINE, 1))
        p.setBrush(QBrush(CARD_FILL))
        p.drawRect(card)

    # ================= 链接 =================
    def _on_link(self, href):
        try:
            index = int(href)
            if 0 <= index < len(self._items) and self._items[index][1] is not None:
                self.line_clicked.emit(self._items[index][1])
        except ValueError:
            pass

    # ================= 内容 =================
    def show_text(self, text, msec=3000):
        self._text, self._header, self._items = text, "", []
        self.label.setTextFormat(Qt.PlainText)
        self.label.setText(text)
        self._clickable(False)
        self._show(msec)

    def show_lines(self, header, items, msec=12000):
        """显示列表；数据为 None 的行不提供链接。"""
        self._header, self._items = header, list(items)
        self._text = header + "\n" + "\n".join(text for text, _data in self._items)
        fm = QFontMetrics(self.label.font())
        rows = []
        for i, (text, data) in enumerate(self._items):
            text = escape(fm.elidedText(text, Qt.ElideRight, MAX_W - 40))
            if data is None:
                rows.append('<span style="color:#8a8a8a">%s</span>' % text)
            else:
                rows.append('<a href="%d" style="color:#1c58a8">%s</a>' % (i, text))
        self.label.setTextFormat(Qt.RichText)
        self.label.setText("<b>%s</b><br>%s" % (escape(header), "<br>".join(rows)))
        self._clickable(any(data is not None for _text, data in self._items))
        self._show(msec)

    def _clickable(self, on):
        for widget in (self, self.label):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, not on)
        self.label.setTextInteractionFlags(
            Qt.LinksAccessibleByMouse if on else Qt.NoTextInteraction)
        self.label.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    # ================= 显示 / 隐藏（带淡入淡出） =================
    def _show(self, msec):
        self._timer.stop()
        self._stop_anim()
        self.adjustSize()
        if msec:
            self._timer.start(msec)
        # 淡入：首次显示从 0 开始；重复 show 从当前透明度回 1
        if not self.isVisible():
            self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._animate(1.0, 150)

    def _fade_out(self):
        self._animate(0.0, 200, then_hide=True)

    def _stop_anim(self):
        anim = self._anim
        self._anim = None
        if anim is None:
            return
        try:
            anim.stop()
        except RuntimeError:
            # 旧动画自然结束后 C++ 对象已被 deleteLater 回收，包装器悬空
            pass

    def _animate(self, to, msec, then_hide=False):
        self._stop_anim()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(msec)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(to)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        if then_hide:
            anim.finished.connect(self._after_fade_out)
        # 播完（含手动 stop）自动回收 C++ 对象；连接顺序保证先 hide 再回收
        anim.finished.connect(anim.deleteLater)
        self._anim = anim
        anim.start()

    def _after_fade_out(self):
        self.hide()
        self.setWindowOpacity(1.0)   # 复位，下次 show 从淡入开始

    # ================= 跟随宠物 =================
    def follow(self, pet_rect):
        """尾巴尖贴在宠物头顶，并限制在宠物所在屏幕的可用区域内。"""
        # show 后字体度量才最终稳定，宽度可能再变 1~3px；每次跟随前先
        # 同步到最终 sizeHint，否则居中会漂移、尾巴对不准奶龙头顶。
        hint = self.sizeHint()
        if hint.isValid() and self.size() != hint:
            self.resize(hint)
        screen = QApplication.screenAt(pet_rect.center()) or QApplication.primaryScreen()
        # 水平：窗口中心对准宠物中心（左右边距对称，卡片和尾巴自然居中）
        x = pet_rect.center().x() - self.width() // 2
        # 垂直：窗口底部落在宠物顶部下方 14px，尾巴尖刚好碰到脑袋
        y = pet_rect.top() - self.height() + 20
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)
