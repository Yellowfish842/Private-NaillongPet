import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

HEIC_EXTS = {".heic", ".heif", ".hif"}

_CACHE_NAME = "nailongpet_image_cache"
MAX_IMAGE_SIDE = 2048


def needs_convert(path):
    return Path(path).suffix.lower() in HEIC_EXTS


def _cache_dir():
    home_fallback = Path.home() / ".nailongpet" / _CACHE_NAME
    for d in (Path(tempfile.gettempdir()) / _CACHE_NAME, home_fallback):
        try:
            if d.is_dir():
                return d
            if d.exists():
                d.unlink()
            d.mkdir(parents=True)
            return d
        except OSError:
            continue
    return None


def convert_image(path, fmt="png", max_side=MAX_IMAGE_SIDE):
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
