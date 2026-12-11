"""临时缓存目录：优先系统临时目录，失败退回家目录。"""
from pathlib import Path
import tempfile


def cache_dir(name):
    """返回名为 name 的可写缓存目录，全部失败时返回 None。"""
    home_fallback = Path.home() / ".nailongpet" / name
    for d in (Path(tempfile.gettempdir()) / name, home_fallback):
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
