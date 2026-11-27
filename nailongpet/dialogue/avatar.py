"""奶龙头像：从待机精灵图切第 0 帧，做成圆角小头像（侧栏 / 聊天共用）。"""
from pathlib import Path

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap

_SHEET = Path(__file__).resolve().parent.parent / "assets" / "nailong" / "idle_sheet.png"

_cache = {}          # size -> QImage


def load_avatar(size=28):
    """返回 size x size 的圆角头像 QImage（带缓存；素材缺失时返回透明图）。"""
    key = int(size)
    if key in _cache:
        return _cache[key]
    try:
        sheet = QImage(str(_SHEET))
    except Exception:
        sheet = QImage()
    if sheet.isNull():
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(0)
        _cache[key] = img
        return img
    frame = sheet.copy(0, 0, 256, 256)               # 精灵图第 0 帧
    scaled = frame.scaled(size, size,
                          Qt.KeepAspectRatioByExpanding,
                          Qt.SmoothTransformation)
    sq = scaled.copy((scaled.width() - size) // 2,
                     (scaled.height() - size) // 2, size, size)
    out = QImage(size, size, QImage.Format_ARGB32)
    out.fill(0)
    p = QPainter(out)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, float(size), float(size),
                            size * 0.28, size * 0.28)
        p.setClipPath(path)
        p.drawImage(0, 0, sq)
    finally:
        p.end()
    _cache[key] = out
    return out


def rounded_pixmap(size=26):
    """圆角头像 QPixmap（侧栏 QLabel 直接 setPixmap 用）。"""
    return QPixmap.fromImage(load_avatar(size))


def load_user_avatar(size=28):
    """「我」的头像：代码绘制的蓝底白色人形圆角图（无素材依赖，带缓存）。

    与奶龙头像同风格（圆角方块），聊天气泡发送者行两侧对称。
    """
    key = ("user", int(size))
    if key in _cache:
        return _cache[key]
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        r = float(size)
        # 圆角底
        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, r, r, r * 0.28, r * 0.28)
        p.setClipPath(path)
        p.fillRect(0, 0, size, size, QColor("#3b6ff0"))
        # 人形剪影：头（圆）+ 肩（半椭圆），白色
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        s = r / 28.0                       # 以 28px 为基准的缩放
        head_r = 4.6 * s
        p.drawEllipse(QRectF(r / 2.0 - head_r, r * 0.40 - head_r,
                             head_r * 2, head_r * 2))
        p.drawEllipse(QRectF(r / 2.0 - 8.5 * s, r * 0.62,
                             17.0 * s, 14.0 * s))
    finally:
        p.end()
    _cache[key] = img
    return img
