from html import escape

from PyQt5.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

MAX_W = 560
M = (4, 4, 4, 4)


class BubbleWindow(QWidget):
    line_clicked = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(MAX_W)
        font = QFont()
        font.setPointSize(12)
        self.label.setFont(font)
        self.label.setStyleSheet("color:#111111; background:transparent;")
        self.label.setMargin(6)
        self.label.linkActivated.connect(self._on_link)

        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(*M)
        self._box.addWidget(self.label)
        self._text = ""
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._anim = None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(QColor("#808080"))
        painter.setBrush(QColor("white"))
        painter.drawRect(self.rect().adjusted(M[0], M[1], -M[2], -M[3]))

    def _on_link(self, href):
        try:
            index = int(href)
            if 0 <= index < len(self._items) and self._items[index][1] is not None:
                self.line_clicked.emit(self._items[index][1])
        except ValueError:
            pass

    def show_text(self, text, msec=3000):
        self._text, self._items = text, []
        self.label.setTextFormat(Qt.PlainText)
        self.label.setText(text)
        self._clickable(False)
        self._show(msec)

    def show_lines(self, header, items, msec=12000):
        self._items = list(items)
        self._text = header + "\n" + "\n".join(text for text, _data in self._items)
        metrics = QFontMetrics(self.label.font())
        rows = []
        for index, (text, data) in enumerate(self._items):
            text = escape(metrics.elidedText(text, Qt.ElideRight, MAX_W - 40))
            if data is None:
                rows.append('<span style="color:#8a8a8a">%s</span>' % text)
            else:
                rows.append('<a href="%d" style="color:#1c58a8">%s</a>' % (index, text))
        self.label.setTextFormat(Qt.RichText)
        self.label.setText("<b>%s</b><br>%s" % (escape(header), "<br>".join(rows)))
        self._clickable(any(data is not None for _text, data in self._items))
        self._show(msec)

    def _clickable(self, enabled):
        for widget in (self, self.label):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, not enabled)
        self.label.setTextInteractionFlags(
            Qt.LinksAccessibleByMouse if enabled else Qt.NoTextInteraction)
        self.label.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)

    def _show(self, msec):
        self._timer.stop()
        self._stop_anim()
        self.adjustSize()
        if msec:
            self._timer.start(msec)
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
        if anim is not None:
            try:
                anim.stop()
            except RuntimeError:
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
        anim.finished.connect(anim.deleteLater)
        self._anim = anim
        anim.start()

    def _after_fade_out(self):
        self.hide()
        self.setWindowOpacity(1.0)

    def follow(self, pet_rect):
        hint = self.sizeHint()
        if hint.isValid() and self.size() != hint:
            self.resize(hint)
        screen = QApplication.screenAt(pet_rect.center()) or QApplication.primaryScreen()
        x = pet_rect.center().x() - self.width() // 2
        y = pet_rect.top() - self.height() + 20
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)
