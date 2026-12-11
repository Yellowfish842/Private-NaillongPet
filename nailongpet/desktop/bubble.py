import sys
from html import escape

from PyQt5.QtCore import (
    Qt, QTimer, QPropertyAnimation, QEasingCurve, QPointF, pyqtSignal)
from PyQt5.QtGui import (
    QFont, QFontMetrics, QColor, QPainter, QPen, QBrush, QPainterPath)
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from ..colors import WHITE
MAX_W = 560

C_M = (14, 8, 14, 26)
TAIL_W, TAIL_H = 18, 12
RADIUS = 14
SHADOW_LAYERS = 7
C_CARD_FILL = QColor("#fffff7")
C_CARD_LINE = QColor("#ecd9a0")

M_MIN = (4, 4, 4, 4)
M_CARD_FILL = QColor(WHITE)
M_CARD_LINE = QColor("#808080")


def _theme_is_classic():
    try:
        from ..dialogue import ai_config
        return ai_config.load_config().get("chat_theme") == "classic"
    except Exception:
        return False


def _ui_font(size=12):
    f = QFont()
    f.setPointSize(size)
    return f


def _ui_font_classic(size=12):
    f = QFont()
    f.setPointSize(size)
    if sys.platform == "darwin":
        families = ["PingFang SC", "Hiragino Sans GB"]
    elif sys.platform == "win32":
        families = ["Microsoft YaHei UI", "Microsoft YaHei"]
    else:
        families = ["Noto Sans CJK SC", "WenQuanYi Zen Hei"]
    try:
        f.setFamilies(families)
    except AttributeError:
        f.setFamily(families[0])
    return f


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
        self.label.linkActivated.connect(self._on_link)

        self._box = QVBoxLayout(self)
        self._box.addWidget(self.label)

        self._classic = None
        self._apply_theme()

        self._text = ""
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._anim = None

    def _apply_theme(self):
        classic = _theme_is_classic()
        if classic == self._classic:
            return
        self._classic = classic
        if classic:
            self._m = C_M
            self.label.setFont(_ui_font_classic(12))
            self.label.setStyleSheet(
                "QLabel{background:transparent;color:#3c321e;"
                "padding:9px 13px;}")
            self.label.setMargin(0)
        else:
            self._m = M_MIN
            self.label.setFont(_ui_font(12))
            self.label.setStyleSheet(
                "color:#111111; background:transparent;")
            self.label.setMargin(6)
        self._box.setContentsMargins(*self._m)

    def _card_rect(self):
        return self.rect().adjusted(self._m[0], self._m[1],
                                    -self._m[2], -self._m[3])

    def paintEvent(self, _e):
        p = QPainter(self)
        card = self._card_rect()
        if not self._classic:
            p.setPen(QPen(M_CARD_LINE, 1))
            p.setBrush(QBrush(M_CARD_FILL))
            p.drawRect(card)
            return
        p.setRenderHint(QPainter.Antialiasing, True)

        for i in range(SHADOW_LAYERS, 0, -1):
            alpha = 4 + (SHADOW_LAYERS - i) * 2
            grow = i + 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(120, 85, 10, alpha))
            p.drawRoundedRect(
                card.adjusted(-grow, -grow + 3, grow, grow + 5),
                RADIUS, RADIUS)

        p.setPen(QPen(C_CARD_LINE, 1))
        p.setBrush(QBrush(C_CARD_FILL))
        p.drawRoundedRect(card, RADIUS, RADIUS)

        cx = card.center().x()
        tx0, ty0 = cx - TAIL_W / 2, card.bottom() - 1
        tip_y = ty0 + TAIL_H
        path = QPainterPath()
        path.moveTo(tx0, ty0)
        path.lineTo(cx, tip_y)
        path.lineTo(tx0 + TAIL_W, ty0)
        path.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(C_CARD_FILL))
        p.drawPath(path)
        pen = QPen(C_CARD_LINE, 1.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline([QPointF(tx0, ty0), QPointF(cx, tip_y),
                        QPointF(tx0 + TAIL_W, ty0)])

    def _on_link(self, href):
        try:
            index = int(href)
            if 0 <= index < len(self._items) and self._items[index][1] is not None:
                self.line_clicked.emit(self._items[index][1])
        except ValueError:
            pass

    def show_text(self, text, msec=3000):
        self._apply_theme()
        self._text, self._items = text, []
        self.label.setTextFormat(Qt.PlainText)
        self.label.setText(text)
        self._clickable(False)
        self._show(msec)

    def show_lines(self, header, items, msec=12000):
        self._apply_theme()
        self._items = list(items)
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
        if anim is None:
            return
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
