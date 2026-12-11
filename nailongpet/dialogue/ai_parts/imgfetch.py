import hashlib
import json
import re
import tempfile
from pathlib import Path

from .. import ai_config
from .http import requests

__all__ = [
    "MAX_IMAGE_BYTES", "MAX_IMAGES_PER_REPLY", "image_cache_dir",
    "cached_image_path", "download_image", "download_image_ex",
"image_dims", "prepare_vision_copy",
    "embed_hint", "extract_image_urls",
    "register_preview", "full_for_preview", "is_registered_original",
]

MAX_IMAGE_BYTES = 10 * 1048576
MAX_IMAGES_PER_REPLY = 6
DOWNLOAD_TIMEOUT = (5, 15)

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

_CT_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
           "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp"}


def image_cache_dir():
    d = ai_config._config_dir() / "image_cache"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def _cache_stem(url):
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def cached_image_path(url):
    if not url:
        return None
    stem = _cache_stem(url)
    try:
        for p in sorted(image_cache_dir().glob(stem + ".*")):
            if p.is_file() and p.stat().st_size > 0 \
                    and ".vision." not in p.name:
                return str(p)
    except OSError:
        pass
    return None


def _sniff_ext(content_type, data, url):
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


def download_image_ex(url, dest_dir=None, timeout=DOWNLOAD_TIMEOUT,
                      max_bytes=MAX_IMAGE_BYTES):
    rq = requests
    if rq is None:
        return None, "本机缺少 requests 库，图片下载不可用"
    url = str(url or "")
    if not url.startswith(("http://", "https://")):
        return None, "链接不是 http/https 直链"
    dest = Path(dest_dir) if dest_dir else image_cache_dir()
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None, "缓存目录不可用"
    try:
        resp = rq.get(url, timeout=timeout,
                      headers={"User-Agent": _UA}, stream=True)
    except Exception as e:
        return None, "连接失败（%s）" % type(e).__name__
    try:
        if resp.status_code != 200:
            return None, "HTTP %d（防盗链/链接失效都可能是这个）" % resp.status_code
        ct = (resp.headers.get("Content-Type") or "").split(";")[0]
        data = b""
        for chunk in resp.iter_content(65536):
            if chunk:
                data += chunk
                if len(data) > max_bytes:
                    return None, ("图片超过 %dMB 上限"
                                  % (max_bytes // 1048576))
    except Exception as e:
        return None, "读取中断（%s）" % type(e).__name__
    finally:
        try:
            resp.close()
        except Exception:
            pass
    ext = _sniff_ext(ct, data, url)
    if ext is None or not data:
        return None, ("下载的内容不是图片（Content-Type=%s，可能是防盗链"
                      "跳转页或 HTML 页面）" % (ct or "未知"))
    path = dest / (_cache_stem(url) + ext)
    try:
        path.write_bytes(data)
    except OSError:
        return None, "本地写入失败"
    return str(path), None


_IMG_MD_RE = re.compile(r"!\[([^\]\n]*)\]\((https?://[^)\s]+)\)")


def extract_image_urls(text, cap=None):
    seen, out = set(), []
    for m in _IMG_MD_RE.finditer(text or ""):
        u = m.group(2).rstrip(".,;、。！？!?")
        if u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            out.append(u)
            if cap is not None and len(out) >= cap:
                break
    return out


def download_image(url, dest_dir=None, timeout=DOWNLOAD_TIMEOUT,
                   max_bytes=MAX_IMAGE_BYTES):
    path, _reason = download_image_ex(url, dest_dir=dest_dir,
                                      timeout=timeout, max_bytes=max_bytes)
    return path


def image_dims(path):
    try:
        with open(path, "rb") as f:
            data = f.read(65536)
    except OSError:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w = int.from_bytes(data[16:20], "big")
        h = int.from_bytes(data[20:24], "big")
        return (w, h) if w and h else None
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        w = int.from_bytes(data[6:8], "little")
        h = int.from_bytes(data[8:10], "little")
        return (w, h) if w and h else None
    if data[:2] == b"BM" and len(data) >= 26:
        w = int.from_bytes(data[18:22], "little")
        h = abs(int.from_bytes(data[22:26], "little", signed=True))
        return (w, h) if w and h else None
    if len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        tag = data[12:16]
        if tag == b"VP8X":
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return (w, h) if w and h else None
        if tag == b"VP8 " and len(data) >= 30:
            w = int.from_bytes(data[26:28], "little") & 0x3FFF
            h = int.from_bytes(data[28:30], "little") & 0x3FFF
            return (w, h) if w and h else None
        return None
    if data[:3] == b"\xff\xd8\xff":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h = int.from_bytes(data[i + 5:i + 7], "big")
                w = int.from_bytes(data[i + 7:i + 9], "big")
                return (w, h) if w and h else None
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


def vision_dir():
    d = Path(tempfile.gettempdir()) / "nailongpet_vision"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


VISION_MAX_BYTES = 1_200_000
VISION_MAX_SIDE = 1280


def prepare_vision_copy(path):
    try:
        p = Path(path)
        size = p.stat().st_size
    except OSError:
        return path
    dims = image_dims(path)
    if size <= VISION_MAX_BYTES and (dims is None
                                     or max(dims) <= VISION_MAX_SIDE):
        return str(p)
    try:
        from PIL import Image
        img = Image.open(str(p))
        img.thumbnail((VISION_MAX_SIDE, VISION_MAX_SIDE))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        out = vision_dir() / (p.stem + ".vision.jpg")
        img.save(str(out), "JPEG", quality=82)
        return str(out)
    except Exception:
        return str(p)


def embed_hint(urls):
    return ("\n（页面配图直链：%s。要把图片嵌进回答给用户看，先调 "
            "fetch_image 校验直链真实可下载，校验通过才写 "
            "![描述](直链)；失败就换下一个直链继续试，别只试一两个"
            "就放弃。若来源同时给出缩略图与原图（如 preview_url 与 "
            "file_url），fetch_image 的 url 传缩略图、full_url 传原图"
            "——回答嵌缩略图，用户悬停图标预览、点「⬇ 下载」才下载"
            "原图，省流量也省磁盘。）"
            % " ".join(urls))


PREVIEW_MAP_CAP = 400

_preview_map_cache = None


def preview_map_path():
    return ai_config._config_dir() / "preview_map.json"


def _preview_map():
    global _preview_map_cache
    if _preview_map_cache is None:
        try:
            data = json.loads(preview_map_path().read_text("utf-8"))
            _preview_map_cache = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _preview_map_cache = {}
    return _preview_map_cache


def register_preview(preview_url, full_url):
    if not preview_url or not full_url or preview_url == full_url:
        return
    m = _preview_map()
    m[preview_url] = full_url
    while len(m) > PREVIEW_MAP_CAP:
        m.pop(next(iter(m)))
    try:
        preview_map_path().write_text(
            json.dumps(m, ensure_ascii=False), "utf-8")
    except OSError:
        pass


def full_for_preview(url):
    return str(_preview_map().get(url) or "")


def is_registered_original(url):
    return url in set(_preview_map().values())
