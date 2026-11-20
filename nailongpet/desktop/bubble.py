"""显示普通文字和可点击列表行的桌宠气泡。"""
from html import escape

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QFontMetrics
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

MAX_W = 560
STYLE = ("QLabel{background:#fffff7;border:1px solid #e6b428;border-radius:12px;"
         "padding:8px 12px;color:#3c321e;}")


class BubbleWindow(QWidget):
    line_clicked = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.label = QLabel(self)
        self.label.setFont(QFont("Microsoft YaHei UI", 9))
        self.label.setStyleSheet(STYLE)
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(MAX_W)
        self.label.linkActivated.connect(self._on_link)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.label)

        self._text = ""
        self._header = ""
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def _on_link(self, href):
        try:
            index = int(href)
            if 0 <= index < len(self._items) and self._items[index][1] is not None:
                self.line_clicked.emit(self._items[index][1])
        except ValueError:
            pass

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
            text = escape(fm.elidedText(text, Qt.ElideRight, MAX_W - 30))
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
        self.label.setTextInteractionFlags(Qt.LinksAccessibleByMouse if on else Qt.NoTextInteraction)
        self.label.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    def _show(self, msec):
        self._timer.stop()
        self.adjustSize()
        if msec:
            self._timer.start(msec)
        self.show()
        self.raise_()

    def follow(self, pet_rect):
        """贴在宠物头顶，并限制在宠物所在屏幕的可用区域内。"""
        screen = QApplication.screenAt(pet_rect.center()) or QApplication.primaryScreen()
        x = pet_rect.center().x() - self.width() // 2
        y = pet_rect.top() - self.height() + 6
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)
