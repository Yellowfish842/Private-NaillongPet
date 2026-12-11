import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, \
    QPen, QPixmap

_BOX = 24.0
_DPR = 2.0


def _pen(color, width):
    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _dot(p, cx, cy, r, color):
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor(color)))
    p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))


def _draw(p, name, color):
    s = _BOX
    c = s / 2
    if name == "plus":
        p.setPen(_pen(color, 2.6))
        p.drawLine(QPointF(c, 6.0), QPointF(c, s - 6.0))
        p.drawLine(QPointF(6.0, c), QPointF(s - 6.0, c))

    elif name == "clock":
        p.setPen(_pen(color, 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawLine(QPointF(c, c), QPointF(c, c - 5.2))
        p.drawLine(QPointF(c, c), QPointF(c + 4.2, c))

    elif name == "gear":
        p.setPen(_pen(color, 2.2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(c - 5.0, c - 5.0, 10.0, 10.0))
        for k in range(8):
            ang = math.pi / 4 * k
            x1 = c + 6.4 * math.cos(ang)
            y1 = c + 6.4 * math.sin(ang)
            x2 = c + 9.8 * math.cos(ang)
            y2 = c + 9.8 * math.sin(ang)
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        _dot(p, c, c, 1.7, color)

    elif name == "target":
        p.setPen(_pen(color, 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawEllipse(QRectF(9.0, 9.0, 6.0, 6.0))
        _dot(p, c, c, 1.5, color)

    elif name == "pencil":
        p.setPen(_pen(color, 2.4))
        p.drawLine(QPointF(7.2, 16.8), QPointF(17.6, 6.4))
        tip = QPainterPath()
        tip.moveTo(5.2, 18.8)
        tip.lineTo(9.0, 17.4)
        tip.lineTo(6.6, 15.0)
        tip.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(color)))
        p.drawPath(tip)

    elif name == "trash":
        p.setPen(_pen(color, 2.0))
        p.drawLine(QPointF(5.0, 7.2), QPointF(19.0, 7.2))
        p.drawLine(QPointF(10.0, 7.2), QPointF(10.0, 4.8))
        p.drawLine(QPointF(14.0, 7.2), QPointF(14.0, 4.8))
        p.drawRoundedRect(QRectF(7.0, 7.2, 10.0, 12.4), 2.0, 2.0)

    elif name == "download":
        p.setPen(_pen(color, 2.2))
        p.drawLine(QPointF(c, 4.5), QPointF(c, 13.0))
        p.drawLine(QPointF(c - 4.0, 9.4), QPointF(c, 13.4))
        p.drawLine(QPointF(c + 4.0, 9.4), QPointF(c, 13.4))
        p.drawLine(QPointF(5.0, 19.0), QPointF(19.0, 19.0))

    elif name in ("eye", "eye_off"):
        p.setPen(_pen(color, 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(3.5, 8.0, 17.0, 8.0))
        _dot(p, c, c, 2.1, color)
        if name == "eye_off":
            p.setPen(_pen(color, 2.0))
            p.drawLine(QPointF(6.0, 18.5), QPointF(18.0, 5.5))

    elif name == "image":
        p.setPen(_pen(color, 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(3.5, 4.5, 17.0, 15.0), 3.0, 3.0)
        p.drawLine(QPointF(6.0, 16.0), QPointF(11.0, 10.5))
        p.drawLine(QPointF(11.0, 10.5), QPointF(15.0, 14.5))
        p.drawLine(QPointF(13.2, 12.6), QPointF(15.5, 10.5))
        p.drawLine(QPointF(15.5, 10.5), QPointF(18.5, 13.5))
        _dot(p, 9.0, 8.4, 1.5, color)

    else:
        raise KeyError("unknown icon: %s" % name)


def pixmap(name, color, size=16):
    pm = QPixmap(int(size * _DPR), int(size * _DPR))
    pm.setDevicePixelRatio(_DPR)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    try:
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(size / _BOX, size / _BOX)
        _draw(p, name, color)
    finally:
        p.end()
    return pm


def icon(name, color, size=16):
    return QIcon(pixmap(name, color, size))
