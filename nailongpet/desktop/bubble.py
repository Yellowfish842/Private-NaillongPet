"""气泡窗口：一个圆角 QLabel。列表里的作业名用 HTML 链接，"可点"交给 Qt 自己管。

比手写 paintEvent + 命中测试简单得多：不用算行矩形、不用跟踪鼠标、不用画下划线。
"""
from html import escape

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

MAX_W = 560
STYLE = ("QLabel{background:#fffff7;border:1px solid #e6b428;border-radius:12px;"
         "padding:8px 12px;color:#3c321e;}")


class BubbleWindow(QWidget):
    line_clicked = pyqtSignal(object)      # 被点中那一行绑定的数据

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.label = QLabel(self)
        self.label.setFont(QFont("Microsoft YaHei UI", 9))
        self.label.setStyleSheet(STYLE)
        self.label.linkActivated.connect(self._on_link)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.label)

        self._text = ""        # 纯文本形式，方便日志和测试
        self._header = ""
        self._items = []       # [(文字, 数据)]
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def _on_link(self, href):
        try:
            self.line_clicked.emit(self._items[int(href)][1])
        except (ValueError, IndexError):
            pass

    def show_text(self, text, msec=3000):
        self._text, self._header, self._items = text, "", []
        self.label.setTextFormat(Qt.PlainText)
        self.label.setText(text)
        self._clickable(False)
        self._show(msec)

    def show_lines(self, header, items, msec=12000):
        """header 是小标题，items 是 [(文字, 数据)]；数据是 None 的行不可点。"""
        self._header, self._items = header, items
        self._text = header + "\n" + "\n".join(t for t, _d in items)
        fm = QFontMetrics(self.label.font())
        rows = []
        for i, (text, data) in enumerate(items):
            text = escape(fm.elidedText(text, Qt.ElideRight, MAX_W - 30))
            if data is None:
                rows.append('<span style="color:#8a8a8a">%s</span>' % text)
            else:
                rows.append('<a href="%d" style="color:#1c58a8">%s</a>' % (i, text))
        self.label.setTextFormat(Qt.RichText)
        self.label.setText("<b>%s</b><br>%s" % (escape(header), "<br>".join(rows)))
        self._clickable(any(data is not None for _t, data in items))
        self._show(msec)

    def _clickable(self, on):
        """纯文本气泡穿透鼠标，带链接的气泡才吃鼠标。"""
        for w in (self, self.label):
            w.setAttribute(Qt.WA_TransparentForMouseEvents, not on)
        self.label.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    def _show(self, msec):
        self.adjustSize()
        if msec:
            self._timer.start(msec)
        self.show()
        self.raise_()

    def follow(self, pet_rect):
        """贴在宠物头顶，并保证不出屏幕（宠物贴边时自动往里收）。"""
        area = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        x = pet_rect.center().x() - self.width() // 2
        y = pet_rect.top() - self.height() + 6
        self.move(max(area.left(), min(x, area.right() - self.width() + 1)),
                  max(area.top(), min(y, area.bottom() - self.height() + 1)))
