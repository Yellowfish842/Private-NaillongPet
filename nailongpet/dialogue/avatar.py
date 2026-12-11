from pathlib import Path
import shutil

from PyQt5.QtCore import QRectF, Qt
from ..colors import WHITE
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap

from . import ai_config

_AVATARS_DIR = Path(__file__).resolve().parent / "avatars"

PRESET_AVATARS = [
    ("吴彦祖", _AVATARS_DIR / "wuyanzu.jpg"),
    ("刘亦菲", _AVATARS_DIR / "liuyifei.jpg"),
]

_SHEET = Path(__file__).resolve().parent.parent / "assets" / "nailong" / "idle_sheet.png"

_cache = {}


def _user_config():
    try:
        return ai_config.load_config() or {}
    except Exception:
        return {}


def _user_config_save(cfg):
    try:
        ai_config.save_config(cfg)
    except Exception:
        pass


def user_avatars_store_dir():
    d = ai_config._config_dir() / "avatars"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def user_avatar_path():
    cfg = _user_config()
    p = str(cfg.get("user_avatar") or "").strip()
    if not p:
        return None
    path = Path(p)
    if not path.is_file():
        return None
    return path


def user_profile_ready():
    return bool(_user_config().get("user_profile_ready"))


def set_user_avatar(path):
    src = None
    for name, preset in PRESET_AVATARS:
        if str(path) == name:
            src = preset
            break
    if src is None:
        src = Path(path)
    if not src.is_file():
        return None
    dst_dir = user_avatars_store_dir()
    dst = dst_dir / ("user_avatar" + (src.suffix.lower() or ".jpg"))
    try:
        if src.resolve() != dst.resolve():
            shutil.copyfile(str(src), str(dst))
    except OSError:
        dst = src
    cfg = _user_config()
    cfg["user_avatar"] = str(dst)
    cfg["user_profile_ready"] = True
    _user_config_save(cfg)
    invalidate_user_cache()
    return dst


def invalidate_user_cache():
    for key in [k for k in _cache if isinstance(k, tuple)]:
        _cache.pop(key, None)


def _default_user_photo():
    for name, p in PRESET_AVATARS:
        if p.is_file():
            return p
    return None


def _load_photo_square(path, size):
    try:
        img = QImage(str(path))
    except Exception:
        return None
    if img.isNull():
        return None
    return _rounded_square(img, size)


def _rounded_square(img, size):
    scaled = img.scaled(size, size, Qt.KeepAspectRatioByExpanding,
                        Qt.SmoothTransformation)
    sq = scaled.copy((scaled.width() - size) // 2,
                     (scaled.height() - size) // 2, size, size)
    out = QImage(size, size, QImage.Format_ARGB32)
    out.fill(0)
    p = QPainter(out)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        path_ = QPainterPath()
        path_.addRoundedRect(0.0, 0.0, float(size), float(size),
                             size * 0.28, size * 0.28)
        p.setClipPath(path_)
        p.drawImage(0, 0, sq)
    finally:
        p.end()
    return out


def load_user_avatar(size=28):
    key = ("user", int(size), str(user_avatar_path() or ""))
    if key in _cache:
        return _cache[key]
    photo = user_avatar_path() or _default_user_photo()
    img = None
    if photo is not None:
        img = _load_photo_square(photo, int(size))
    if img is None:
        img = _drawn_user_avatar(int(size))
    _cache[key] = img
    return img


def _drawn_user_avatar(size):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        r = float(size)
        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, r, r, r * 0.28, r * 0.28)
        p.setClipPath(path)
        p.fillRect(0, 0, size, size, QColor("#3b6ff0"))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(WHITE))
        s = r / 28.0
        head_r = 4.6 * s
        p.drawEllipse(QRectF(r / 2.0 - head_r, r * 0.40 - head_r,
                             head_r * 2, head_r * 2))
        p.drawEllipse(QRectF(r / 2.0 - 8.5 * s, r * 0.62,
                             17.0 * s, 14.0 * s))
    finally:
        p.end()
    return img


def load_avatar(size=28):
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
    frame = sheet.copy(0, 0, 256, 256)
    out = _rounded_square(frame, size)
    _cache[key] = out
    return out


def rounded_pixmap(size=26):
    return QPixmap.fromImage(load_avatar(size))


def user_rounded_pixmap(size=26):
    return QPixmap.fromImage(load_user_avatar(size))
