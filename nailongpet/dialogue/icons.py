"""单色矢量小图标：QPainter 手绘，与奶龙黄主题统一（替代彩色 emoji）。

背景：界面上原用的 📎🧠🎯✏️🗑🕘👁 等彩色 emoji 与奶龙黄设计语言冲突、
跨平台字形不一致。本模块用 QPainter 画单色图标，颜色随主题传入，
按钮/标签可与之同色系。

用法：
    from . import icons
    btn.setIcon(icons.icon("plus", "#c8860d", 18))
    lbl.setPixmap(icons.pixmap("clock", "#b08d4f", 14))

可用图标：plus / clock / gear / target / pencil / trash / download /
eye / eye_off / image。全部以 24x24 逻辑坐标绘制，2x 超采样输出
（高分屏清晰）。
"""
import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, \
    QPen, QPixmap

_BOX = 24.0     # 绘制坐标系（所有图标在 24x24 里设计）
_DPR = 2.0      # 2x 超采样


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
        # 附件按钮：加号（微信/Telegram 式「添加」语义）
        p.setPen(_pen(color, 2.6))
        p.drawLine(QPointF(c, 6.0), QPointF(c, s - 6.0))
        p.drawLine(QPointF(6.0, c), QPointF(s - 6.0, c))

    elif name == "clock":
        # 对话历史：表盘 + 指针
        p.setPen(_pen(color, 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawLine(QPointF(c, c), QPointF(c, c - 5.2))    # 分针向上
        p.drawLine(QPointF(c, c), QPointF(c + 4.2, c))    # 时针向右

    elif name == "gear":
        # 大脑设置：齿轮（齿 = 8 根径向短线 + 中轴点）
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
        # 认真模式：靶心（双环 + 圆心）
        p.setPen(_pen(color, 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
        p.drawEllipse(QRectF(9.0, 9.0, 6.0, 6.0))
        _dot(p, c, c, 1.5, color)

    elif name == "pencil":
        # 重命名：斜笔杆 + 实心笔尖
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
        # 删除：盖 + 提手 + 圆角桶身
        p.setPen(_pen(color, 2.0))
        p.drawLine(QPointF(5.0, 7.2), QPointF(19.0, 7.2))
        p.drawLine(QPointF(10.0, 7.2), QPointF(10.0, 4.8))
        p.drawLine(QPointF(14.0, 7.2), QPointF(14.0, 4.8))
        p.drawRoundedRect(QRectF(7.0, 7.2, 10.0, 12.4), 2.0, 2.0)

    elif name == "download":
        # 导出：竖线 + 箭头 + 底托
        p.setPen(_pen(color, 2.2))
        p.drawLine(QPointF(c, 4.5), QPointF(c, 13.0))
        p.drawLine(QPointF(c - 4.0, 9.4), QPointF(c, 13.4))
        p.drawLine(QPointF(c + 4.0, 9.4), QPointF(c, 13.4))
        p.drawLine(QPointF(5.0, 19.0), QPointF(19.0, 19.0))

    elif name in ("eye", "eye_off"):
        # 显示/隐藏 Key：扁椭圆眼眶 + 瞳孔；off 加斜杠
        p.setPen(_pen(color, 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(3.5, 8.0, 17.0, 8.0))
        _dot(p, c, c, 2.1, color)
        if name == "eye_off":
            p.setPen(_pen(color, 2.0))
            p.drawLine(QPointF(6.0, 18.5), QPointF(18.0, 5.5))

    elif name == "image":
        # 选图/头像：相框 + 山 + 太阳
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
    """绘制单个图标，返回 size x size（逻辑像素）的 QPixmap。"""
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
    """绘制单个图标，返回可直接 setIcon 的 QIcon。"""
    return QIcon(pixmap(name, color, size))
