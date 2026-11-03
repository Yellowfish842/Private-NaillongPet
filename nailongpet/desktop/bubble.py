"""气泡窗口：显示在奶龙头顶的对话气泡。

对外只需用 show_bubble(text)，不需要知道这个类的存在。
"""
from PyQt5.QtCore import Qt, QRectF, QTimer
from PyQt5.QtGui import QPainter, QColor, QPen, QFont, QFontMetrics, QPainterPath
from PyQt5.QtWidgets import QWidget

PAD_X = 16      # 文字左右留白
PAD_Y = 10      # 文字上下留白
TAIL_H = 10     # 小尖角高度
RADIUS = 12
MAX_W = 260     # 气泡最大宽度，超了自动换行


class BubbleWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)  # 弹出时不抢焦点
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)  # 气泡不吃鼠标点击
        self._text = ""
        self._font = QFont()
        self._font.setPointSize(13)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    # ---------- 对外 ----------
    def show_text(self, text, msec=3000):
        self._text = text
        self._resize_to_text()
        self.show()
        self.raise_()
        self._timer.start(msec)

    def follow(self, pet_geometry):
        """让气泡贴在宠物头顶正上方。"""
        x = pet_geometry.center().x() - self.width() // 2
        y = pet_geometry.top() - self.height() + 6
        self.move(x, y)

    # ---------- 内部 ----------
    def _resize_to_text(self):
        fm = QFontMetrics(self._font)
        rect = fm.boundingRect(0, 0, MAX_W, 1000, Qt.TextWordWrap, self._text)
        self.resize(rect.width() + PAD_X * 2, rect.height() + PAD_Y * 2 + TAIL_H + 4)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        body = QRectF(0, 0, self.width() - 1, self.height() - TAIL_H - 1)

        path = QPainterPath()
        path.addRoundedRect(body, RADIUS, RADIUS)
        # 小尖角
        cx = self.width() / 2
        path.moveTo(cx - 7, body.bottom())
        path.lineTo(cx, body.bottom() + TAIL_H)
        path.lineTo(cx + 7, body.bottom())
        path.closeSubpath()

        p.setBrush(QColor(255, 255, 255, 240))
        p.setPen(QPen(QColor(230, 180, 40), 2))
        p.drawPath(path)

        p.setPen(QColor(60, 50, 30))
        p.setFont(self._font)
        p.drawText(
            QRectF(PAD_X, PAD_Y, self.width() - PAD_X * 2,
                   self.height() - PAD_Y * 2 - TAIL_H),
            Qt.TextWordWrap | Qt.AlignCenter,
            self._text,
        )
