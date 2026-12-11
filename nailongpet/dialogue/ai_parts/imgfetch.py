"""网络图片抓取：把回复里引用的图片直链下载到本地缓存，返回本地路径。

聊天管线（2026-11-29 新增）：
    模型在回答里写 ![描述](https://.../x.png)（图片直链）→
    渲染层把已缓存的直接渲染成 <img>，未缓存的显示占位链接；
    回复完成后 ImageFetchWorker（chat_parts/img_worker.py）在后台
    把直链批量下载进缓存目录，每张就绪即重画气泡替换为真实图片。
    缓存文件名 = sha1(url) 前缀 + 嗅探出的扩展名，重开会话后
    历史里的图片经 cached_image_path 同步命中仍然可见。

Agent 感知回路（2026-12-10，对齐 DeepSeek Harness 的 read_image）：
    fetch_image 工具在回复交付前就下载图片——download_image_ex 给出
    「成功路径」或「具体失败原因」（HTTP 状态/防盗链假图/超时/超限），
    原因作为 tool 消息回灌模型，模型据此换直链继续尝试；成功时
    image_dims 报尺寸、prepare_vision_copy 给出压缩副本，由 ai_client
    拼进 vision 消息发回给模型亲眼确认画面内容。
"""
import hashlib
import json
import re
import tempfile
from pathlib import Path

from .. import ai_config
from ..markdown_render import extract_image_urls
from .http import requests

__all__ = [
    "MAX_IMAGE_BYTES", "MAX_IMAGES_PER_REPLY", "image_cache_dir",
    "cached_image_path", "download_image", "download_image_ex",
    "download_images", "image_dims", "prepare_vision_copy",
    "embed_hint", "extract_image_urls",
    "register_preview", "full_for_preview", "is_registered_original",
]

MAX_IMAGE_BYTES = 10 * 1048576      # 单张图片大小上限 10MB
MAX_IMAGES_PER_REPLY = 6            # 一次回复最多下载几张（防刷屏/防滥用）
DOWNLOAD_TIMEOUT = (5, 15)          # 建连 / 读取超时（秒）

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# Content-Type → 扩展名（嗅探的兜底位；魔数优先）
_CT_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
           "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp"}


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
            if p.is_file() and p.stat().st_size > 0 \
                    and ".vision." not in p.name:   # vision 副本不算原图缓存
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


def download_image_ex(url, dest_dir=None, timeout=DOWNLOAD_TIMEOUT,
                      max_bytes=MAX_IMAGE_BYTES):
    """下载单张图片，返回 (本地路径, None) 或 (None, 失败原因)。

    永不抛异常。失败原因面向模型（tool 消息文本）：说清是 HTTP 状态、
    防盗链假图片、体积超限还是网络错误，模型据此决定换链接还是换姿势
    （学 DeepSeek Harness：失败是观察，不是终点）。
    校验：只收 http(s)；流式读取防超大文件；魔数/类型/后缀三路嗅探
    都认不出图片格式就不落盘——避免把 HTML 错误页存成 .png。
    """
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


def download_image(url, dest_dir=None, timeout=DOWNLOAD_TIMEOUT,
                   max_bytes=MAX_IMAGE_BYTES):
    """下载单张图片到缓存目录；成功返回本地路径字符串，失败返回 None。

    永不抛异常（download_image_ex 的无原因壳，UI 后台下载沿用旧契约）。
    """
    path, _reason = download_image_ex(url, dest_dir=dest_dir,
                                      timeout=timeout, max_bytes=max_bytes)
    return path


def image_dims(path):
    """从文件头解析图片宽高：(宽, 高)；认不出返回 None。纯函数。

    支持 PNG / GIF / BMP / WebP(VP8X 与有损 VP8) / JPEG（扫 SOF 段）。
    """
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
    if data[:3] == b"\xff\xd8\xff":      # JPEG：扫 SOF0–SOF15 段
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
    """模型过目用的压缩副本目录（系统临时目录，可随时清空）。"""
    d = Path(tempfile.gettempdir()) / "nailongpet_vision"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


# vision 回传前压缩：壁纸常见 4K/10MB，原图 base64 进请求既慢又贵；
# 模型只需看清画面内容与画质水平，1280px 长边足够。
VISION_MAX_BYTES = 1_200_000
VISION_MAX_SIDE = 1280


def prepare_vision_copy(path):
    """给模型过目的副本路径：够小就原样返回，过大且 PIL 可用则压缩。

    压缩失败/无 PIL 一律返回原路径（调用方按原图继续）。
    """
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
    """工具结果末尾的「配图直链」统一提示（read_webpage/wiki 共用，
    2026-12-10 收拢重复文案）：先 fetch_image 校验，再嵌入回答。"""
    return ("\n（页面配图直链：%s。要把图片嵌进回答给用户看，先调 "
            "fetch_image 校验直链真实可下载，校验通过才写 "
            "![描述](直链)；失败就换下一个直链继续试，别只试一两个"
            "就放弃。若来源同时给出缩略图与原图（如 preview_url 与 "
            "file_url），fetch_image 的 url 传缩略图、full_url 传原图"
            "——回答嵌缩略图，用户悬停图标预览、点「⬇ 下载」才下载"
            "原图，省流量也省磁盘。）"
            % " ".join(urls))


# ---------------------------------------------------------------------------
# 缩略图 → 原图映射（2026-12-11 壁纸轻量预览）：
# fetch_image 校验缩略图时把原图直链登记在这里；回答把图片渲染成
# 「🖼 图标 + ⬇ 下载」chip（不再整张内嵌），悬停图标出预览，点 ⬇
# 那一刻才下载原图存到 ~/Downloads（原图同样落 image_cache，离线可看）。
# ---------------------------------------------------------------------------

PREVIEW_MAP_CAP = 400               # 映射表条数上限（超出丢最旧）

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
    """登记「缩略图直链 → 原图直链」映射（同 URL 或空值不登记）。"""
    if not preview_url or not full_url or preview_url == full_url:
        return
    m = _preview_map()
    m[preview_url] = full_url
    while len(m) > PREVIEW_MAP_CAP:     # dict 保序：从头丢最旧的
        m.pop(next(iter(m)))
    try:
        preview_map_path().write_text(
            json.dumps(m, ensure_ascii=False), "utf-8")
    except OSError:
        pass


def full_for_preview(url):
    """缩略图直链对应的原图直链（没有则空串）。"""
    return str(_preview_map().get(url) or "")


def is_registered_original(url):
    """该 URL 是否是某张已登记缩略图对应的原图（点图取原图判用）。"""
    return url in set(_preview_map().values())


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
