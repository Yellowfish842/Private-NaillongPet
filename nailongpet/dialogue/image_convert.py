"""HEIC/HEIF 图片（iPhone 拍照默认格式）转换。

Qt（PyQt5 无 HEIC 插件）和 OpenAI vision 接口都不认识 HEIC，
直接原样发送/渲染必然失败。macOS 自带 ImageIO 能解，这里用系统
命令行工具 sips 把它转成 PNG/JPEG，零第三方依赖；非 macOS 或转换
失败返回 None，由调用方决定怎么提示。

转换结果按 路径+mtime+大小 做键缓存在临时目录，同一张图重复发送
（重试、继续、悬停预览）不必重复转码。
"""

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

HEIC_EXTS = {".heic", ".heif", ".hif"}

# 转换产物目录（键含 mtime，源文件一改自动失效；tempdir 会被系统
# 定期清理）。tempdir 不可用时退回用户配置目录，见 _cache_dir()
_CACHE_NAME = "nailongpet_image_cache"
# vision 上传瘦身：iPhone 原图 4000+px 既占带宽又超多数模型的有效
# 分辨率，等比压到 2048 足够看清细节
MAX_IMAGE_SIDE = 2048


def needs_convert(path):
    return Path(path).suffix.lower() in HEIC_EXTS


def _cache_dir():
    """可写缓存目录；路径被同名文件占用时清掉重试，tempdir 整体
    不可用退回家目录配置夹。拿不到返回 None。"""
    home_fallback = Path.home() / ".nailongpet" / _CACHE_NAME
    for d in (Path(tempfile.gettempdir()) / _CACHE_NAME, home_fallback):
        try:
            if d.is_dir():
                return d
            if d.exists():
                # 历史事故：失败重试曾在该路径留下同名普通文件，
                # 挡死 mkdir 让之后所有转换全军覆没——清掉重建
                d.unlink()
            d.mkdir(parents=True)
            return d
        except OSError:
            continue
    return None


def convert_image(path, fmt="png", max_side=MAX_IMAGE_SIDE):
    """HEIC/HEIF → PNG(fmt='png') 或 JPEG(fmt='jpg')，返回转换后路径。

    任何失败（非 macOS、无 sips、文件损坏、超时）返回 None，
    绝不抛异常——调用点有的在 Qt 槽里（契约同 file_extract）。
    """
    p = Path(path)
    if p.suffix.lower() not in HEIC_EXTS:
        return str(p)
    try:
        exe = shutil.which("sips")
        if not exe:
            return None
        cache_dir = _cache_dir()
        if cache_dir is None:
            return None
        st = p.stat()
        key = hashlib.sha1(
            ("%s|%d|%d|%s" % (p.resolve(), st.st_mtime_ns, st.st_size,
                              fmt)).encode("utf-8")).hexdigest()
        out = cache_dir / ("%s.%s" % (key, fmt))
        if out.is_file() and out.stat().st_size > 0:
            return str(out)
        # 先写唯一临时名再原子改名：并发/半截产物不会被当缓存命中
        tmp = cache_dir / ("%s.%d.tmp" % (key, id(out)))
        cmd = [exe, "--setProperty", "format", "png" if fmt == "png" else "jpeg",
               "--resampleWidth", str(max_side),
               "--out", str(tmp), str(p)]
        proc = subprocess.run(cmd, capture_output=True, timeout=30)
        if proc.returncode != 0 or not tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass
            return None
        tmp.replace(out)
        return str(out)
    except Exception:
        import os
        if os.environ.get("NAILONG_IMAGE_DEBUG"):
            import traceback
            traceback.print_exc()
        return None
