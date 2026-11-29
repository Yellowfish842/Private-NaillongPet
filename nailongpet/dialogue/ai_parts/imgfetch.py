"""网络图片抓取：把回复里引用的图片直链下载到本地缓存，返回本地路径。

纯函数、不 import Qt——requests 经 facade(ai_client) 运行时回读，
mock.patch.object(ai_client, "requests", fake) 的注入面照常生效。

聊天管线（2026-11-29 新增）：
    模型在回答里写 ![描述](https://.../x.png)（图片直链）→
    渲染层把已缓存的直接渲染成 <img>，未缓存的显示占位链接；
    回复完成后 ImageFetchWorker（chat_parts/img_worker.py）在后台
    把直链批量下载进缓存目录，每张就绪即重画气泡替换为真实图片。
    缓存文件名 = sha1(url) 前缀 + 嗅探出的扩展名，重开会话后
    历史里的图片经 cached_image_path 同步命中仍然可见。
"""
import hashlib
import re
from pathlib import Path

try:
    from .. import ai_config
except ImportError:          # 被当成普通脚本运行
    import ai_config

try:
    from ..markdown_render import extract_image_urls
except ImportError:
    from markdown_render import extract_image_urls

__all__ = [
    "MAX_IMAGE_BYTES", "MAX_IMAGES_PER_REPLY", "image_cache_dir",
    "cached_image_path", "download_image", "download_images",
    "extract_image_urls",
]

MAX_IMAGE_BYTES = 10 * 1048576      # 单张图片大小上限 10MB
MAX_IMAGES_PER_REPLY = 6            # 一次回复最多下载几张（防刷屏/防滥用）
DOWNLOAD_TIMEOUT = (5, 15)          # 建连 / 读取超时（秒）

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# Content-Type → 扩展名（嗅探的兜底位；魔数优先）
_CT_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
           "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp"}


def _rq():
    """requests 统一经 facade 读取（与 ai_parts/http.py 同约定）。"""
    try:
        from .. import ai_client as facade
    except ImportError:
        import ai_client as facade
    return getattr(facade, "requests", None)


def image_cache_dir():
    """图片缓存目录：config_dir/image_cache（懒创建）。"""
    d = ai_config._config_dir() / "image_cache"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def _cache_stem(url):
    """缓存文件名主干：sha1(url) 前 16 位（同 URL 复用同一文件）。"""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def cached_image_path(url):
    """同步查缓存：命中返回本地路径字符串，未命中返回 None。

    扩展名由下载时嗅探决定，这里按 sha1 前缀 glob——渲染层在
    重画历史时对每个图片直链做一次同步查询（目录很小，代价可忽略）。
    """
    if not url:
        return None
    stem = _cache_stem(url)
    try:
        for p in sorted(image_cache_dir().glob(stem + ".*")):
            if p.is_file() and p.stat().st_size > 0:
                return str(p)
    except OSError:
        pass
    return None


def _sniff_ext(content_type, data, url):
    """从魔数 → Content-Type → URL 后缀三路嗅探图片扩展名。

    全部落空返回 None（大概率是 HTML 错误页或二进制垃圾，不落盘）。
    """
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:2] == b"BM":
        return ".bmp"
    ext = _CT_EXT.get((content_type or "").strip().lower())
    if ext:
        return ext
    m = re.search(r"\.(png|jpe?g|gif|webp|bmp)(?:[?#]|$)", url or "", re.I)
    if m:
        e = m.group(1).lower()
        return ".jpg" if e == "jpeg" else "." + e
    return None


def download_image(url, dest_dir=None, timeout=DOWNLOAD_TIMEOUT,
                   max_bytes=MAX_IMAGE_BYTES):
    """下载单张图片到缓存目录；成功返回本地路径字符串，失败返回 None。

    永不抛异常（网络/磁盘错误一律转 None，调用方按「没下载到」处理）。
    校验：只收 http(s)；流式读取防超大文件；魔数/类型/后缀三路嗅探
    都认不出图片格式就不落盘——避免把 HTML 错误页存成 .png。
    """
    rq = _rq()
    if rq is None or not url or not str(url).startswith(("http://", "https://")):
        return None
    url = str(url)
    dest = Path(dest_dir) if dest_dir else image_cache_dir()
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    try:
        resp = rq.get(url, timeout=timeout,
                      headers={"User-Agent": _UA}, stream=True)
    except Exception:
        return None
    try:
        if resp.status_code != 200:
            return None
        ct = (resp.headers.get("Content-Type") or "").split(";")[0]
        data = b""
        for chunk in resp.iter_content(65536):
            if chunk:
                data += chunk
                if len(data) > max_bytes:
                    return None
    except Exception:
        return None
    finally:
        try:
            resp.close()
        except Exception:
            pass
    ext = _sniff_ext(ct, data, url)
    if ext is None or not data:
        return None
    path = dest / (_cache_stem(url) + ext)
    try:
        path.write_bytes(data)
    except OSError:
        return None
    return str(path)


def download_images(urls, progress=None):
    """批量下载：返回 {url: 本地路径}（失败的 URL 不出现在结果里）。

    progress(url, path|None) 可选回调，逐张通知（含失败）。纯同步
    函数——UI 侧用 chat_parts/img_worker.py 的 QThread 包装调用。
    """
    out = {}
    for u in (urls or [])[:MAX_IMAGES_PER_REPLY]:
        p = download_image(u)
        if p:
            out[u] = p
        if callable(progress):
            try:
                progress(u, p)
            except Exception:
                pass
    return out
