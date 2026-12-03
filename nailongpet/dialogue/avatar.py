"""头像中心：奶龙头像 + 用户头像（照片版）统一入口。

奶龙头像：从待机精灵图切第 0 帧，做成圆角小头像（侧栏 / 聊天共用）。

用户头像（2026-11-29 升级）：
- 内置两张预设照片：吴彦祖 / 刘亦菲（avatars/ 目录，方图 400px）。
- 新用户首次使用时由 ui 挑一张设为初始头像（确定后不再自动更改），
  此后头像完全由用户在界面上点击头像自行更换（可换预设或本地图片）。
- 头像文件统一拷贝进配置目录（config_dir/avatars/），原始图片挪走/
  删除也不影响显示；当前选择记录在 ai_config 的 user_avatar 键。
- 所有尺寸走内存缓存；更换头像后 invalidate_user_cache() 即刻生效。
"""
from pathlib import Path
import shutil

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap

_AVATARS_DIR = Path(__file__).resolve().parent / "avatars"

# 内置预设头像（新用户初始头像二选一 + 点击换头像的快捷项）
PRESET_AVATARS = [
    ("吴彦祖", _AVATARS_DIR / "wuyanzu.jpg"),
    ("刘亦菲", _AVATARS_DIR / "liuyifei.jpg"),
]

_SHEET = Path(__file__).resolve().parent.parent / "assets" / "nailong" / "idle_sheet.png"

_cache = {}          # size -> QImage（奶龙）


# ============================================================================
# 用户头像：路径解析 + 配置读写
# ============================================================================

def _user_config():
    """读全局配置（ai_config 缺失/损坏时返回空 dict，不抛异常）。"""
    try:
        from . import ai_config
    except ImportError:
        try:
            import ai_config
        except ImportError:
            return {}
    try:
        return ai_config.load_config() or {}
    except Exception:
        return {}


def _user_config_save(cfg):
    try:
        from . import ai_config
    except ImportError:
        import ai_config
    try:
        ai_config.save_config(cfg)
    except Exception:
        pass


def user_avatars_store_dir():
    """用户头像的持久化目录：config_dir/avatars/（拷贝件，防原图移动）。"""
    try:
        from . import ai_config
    except ImportError:
        import ai_config
    d = ai_config._config_dir() / "avatars"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def user_avatar_path():
    """当前用户头像文件路径（Path）；未设置/文件丢失时返回 None。"""
    cfg = _user_config()
    p = str(cfg.get("user_avatar") or "").strip()
    if not p:
        return None
    path = Path(p)
    if not path.is_file():
        return None
    return path


def user_profile_ready():
    """新用户初始化是否已完成（头像已确认，之后不再自动更改）。"""
    return bool(_user_config().get("user_profile_ready"))


def set_user_avatar(path):
    """把照片设为当前用户头像：拷贝进配置目录并写配置（含确认标记）。

    path 也可以传预设名（如「吴彦祖」）。返回实际生效的文件路径；
    全部失败时返回 None（调用方回落默认）。
    """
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
    # 括号不能省：旧写法 "user_avatar" + suffix or ".jpg" 里拼接恒真，
    # 无后缀原图会存成没有扩展名的文件（KNOWN_ISSUES #32）
    dst = dst_dir / ("user_avatar" + (src.suffix.lower() or ".jpg"))
    try:
        if src.resolve() != dst.resolve():
            shutil.copyfile(str(src), str(dst))
    except OSError:
        # 拷贝失败（目录只读等）：直接引用原文件，尽力而为
        dst = src
    cfg = _user_config()
    cfg["user_avatar"] = str(dst)
    cfg["user_profile_ready"] = True   # 一经确定不再自动更改
    _user_config_save(cfg)
    invalidate_user_cache()
    return dst


def invalidate_user_cache():
    """更换头像后清空用户头像缓存（下一次 load 重新读文件）。"""
    for key in [k for k in _cache if isinstance(k, tuple)]:
        _cache.pop(key, None)


def _default_user_photo():
    """默认用户照片：吴彦祖预设（尚未初始化时聊天气泡的兜底头像）。"""
    for name, p in PRESET_AVATARS:
        if p.is_file():
            return p
    return None


def _load_photo_square(path, size):
    """读照片 → 居中方裁 → 圆角 → QImage（读图失败返回 None）。"""
    try:
        img = QImage(str(path))
    except Exception:
        return None
    if img.isNull():
        return None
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
    """「我」的头像：用户照片圆角图（带缓存）。

    优先级：用户已选头像 > 吴彦祖预设 > 代码绘制的蓝底人形剪影。
    与奶龙头像同风格（圆角方块），聊天气泡发送者行两侧对称。
    """
    key = ("user", int(size), str(user_avatar_path() or ""))
    if key in _cache:
        return _cache[key]
    photo = user_avatar_path() or _default_user_photo()
    img = None
    if photo is not None:
        img = _load_photo_square(photo, int(size))
    if img is None:
        img = _drawn_user_avatar(int(size))   # 素材全缺失时的兜底
    _cache[key] = img
    return img


def _drawn_user_avatar(size):
    """代码绘制的蓝底白色人形圆角图（无素材依赖的最后兜底）。"""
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
    return img


# ============================================================================
# 奶龙头像（原有逻辑不变）
# ============================================================================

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


def user_rounded_pixmap(size=26):
    """用户头像 QPixmap（侧栏用户卡直接 setPixmap 用）。"""
    return QPixmap.fromImage(load_user_avatar(size))
