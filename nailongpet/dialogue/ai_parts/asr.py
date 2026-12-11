"""语音转文字（ASR）：云端 OpenAI 兼容 /audio/transcriptions 端点。

三层设计（2026-12-10 与用户确认；设置页手动入口已按用户要求移除）：
    ① 显式配置：配置文件 asr_model 键填了模型名（高级用户手改，
       UI 不再提供）→ 直接用当前连接的接口地址和 Key 调转写；
    ② 自动发现：没填 → GET /models 里按名字找转写模型（whisper/
       paraformer/asr/transcribe…），结果按 地址+Key 缓存，探测失败
       也缓存「没有」（负缓存），不反复浪费请求；
    ③ 平滑降级：发现不了 / 端点 404 / 请求失败 → (None, 人话说明)，
       聊天照常，音频附件退回「只报时长」，绝不弹错。

DeepSeek 等没有转写端点的平台：用户在设置里另填一家大厂（通义等）
的模型名即可——但注意当前实现复用「当前连接」的地址与 Key；地址不
同的大厂 Key 后续再支持（先用当前连接发现，多数综合平台都有）。

转写文本按 路径+mtime+大小+模型 缓存到临时目录（重试/追问不重转）。
契约：transcribe() 绝不抛异常——调用点在 send() 的 Qt 槽里。
"""

import hashlib
import re
import subprocess
import tempfile
from pathlib import Path

from .http import (ChatError, error_message, normalize_base,
                   request_with_fallback)

try:
    import requests
except ImportError:
    requests = None

MAX_AUDIO_BYTES = 14 * 1048576    # 超此大小的音频先压成 mp3 再上传
COMPRESS_TIMEOUT = 120
UPLOAD_TIMEOUT = (15, 180)        # 长音频转写服务端要时间
CACHE_NAME = "nailongpet_asr"

# 模型名自动发现的匹配词（小写子串命中即候选，取排序最靠前的）；
# 排除明显是语音合成/实时对话的混合名。
_ASR_HINTS = ("whisper", "paraformer", "sensevoice", "sense-voice",
              "asr", "transcrib")
_EXCLUDE = ("tts", "realtime", "live")

_DISCOVER = {}      # {(api_base, api_key): model|None}  含负缓存


def _transcriptions_url(api_base):
    return normalize_base(api_base).rsplit("/chat/completions", 1)[0] \
        + "/audio/transcriptions"


def _models_url(api_base):
    return normalize_base(api_base).rsplit("/chat/completions", 1)[0] \
        + "/models"


def pick_asr_model(models):
    """模型 id 列表 → 最像转写模型的一个；没有返回 None。"""
    cands = []
    for mid in models:
        low = str(mid).lower()
        if any(x in low for x in _EXCLUDE):
            continue
        if any(h in low for h in _ASR_HINTS):
            cands.append(low)
    return sorted(cands)[0] if cands else None


def discover_model(cfg, models=None):
    """发现可用转写模型：asr_model 显式配置 > /models 自动发现。

    models 可显式传入（测试注入）；发现失败缓存 None（负缓存）。
    """
    explicit = str(cfg.get("asr_model") or "").strip()
    if explicit:
        return explicit
    api_base = str(cfg.get("api_base") or "")
    key = (api_base, str(cfg.get("api_key") or ""))
    if key in _DISCOVER:
        return _DISCOVER[key]
    found = None
    try:
        if models is None:
            from .http import list_models
            models = list_models(cfg)
        found = pick_asr_model(models)
    except Exception:
        found = None
    _DISCOVER[key] = found
    return found


def reset_discover_cache():
    _DISCOVER.clear()


# ---------- 音频压缩（大文件上传瘦身） ----------

def _compressed_path(src, max_bytes):
    """>max_bytes 的音频用随包 ffmpeg 压成 32kbps mono mp3。

    返回 (路径|None, 说明)。压不了返回 (None, None)——原样上传算了。
    """
    from ..media_extract import find_ffmpeg, _cache_dir
    src = Path(src)
    try:
        if src.stat().st_size <= max_bytes:
            return None, None
    except OSError:
        return None, None
    ffmpeg = find_ffmpeg()
    cache = _cache_dir()
    if not ffmpeg or cache is None:
        return None, ("音频超过 %dMB 且本机 ffmpeg 不可用，无法压缩后上传"
                      % (max_bytes // 1048576))
    try:
        st = src.stat()
        key = hashlib.sha1(("%s|%d|%d" % (src.resolve(), st.st_mtime_ns,
                                          st.st_size)).encode()).hexdigest()
        out = cache / ("%s_c.mp3" % key)
        if out.is_file() and out.stat().st_size > 0:
            return str(out), None
        proc = subprocess.run(
            [ffmpeg, "-nostdin", "-i", str(src), "-ac", "1", "-ar", "16000",
             "-b:a", "32k", "-y", str(out)],
            capture_output=True, timeout=COMPRESS_TIMEOUT)
        if proc.returncode == 0 and out.is_file() and \
                out.stat().st_size > 0:
            return str(out), None
        try:
            out.unlink()
        except OSError:
            pass
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None, "音频压缩失败"


# ---------- 缓存 ----------

def _cache_dir():
    home_fallback = Path.home() / ".nailongpet" / CACHE_NAME
    for d in (Path(tempfile.gettempdir()) / CACHE_NAME, home_fallback):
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


def _text_key(path, model):
    try:
        st = Path(path).stat()
        raw = "%s|%d|%d|%s" % (Path(path).resolve(), st.st_mtime_ns,
                               st.st_size, model)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()
    except OSError:
        return None


# ---------- 主入口 ----------

def transcribe(cfg, path):
    """音频/视频文件 → (转写文本|None, 人话说明)。绝不抛异常。"""
    try:
        return _transcribe(cfg, path)
    except Exception:
        import os
        if os.environ.get("NAILONG_MEDIA_DEBUG"):
            import traceback
            traceback.print_exc()
        return None, "语音转写异常（已安全跳过）"


def _transcribe(cfg, path):
    if requests is None:
        return None, "缺少 requests 库，无法语音转写"
    src = Path(path)
    if not src.is_file():
        return None, "音频文件不存在（可能已被移动或删除）"
    model = discover_model(cfg)
    if not model:
        return None, ("当前接口没有语音转写模型，音频看不了内容"
                      "（换一家带转写端点的大厂账号即可）")
    cached = _cache_dir()
    key = _text_key(src, model) if cached else None
    cache_file = cached / (key + ".txt") if key else None
    if cache_file is not None and cache_file.is_file():
        text = cache_file.read_text("utf-8").strip()
        if text:
            return text, "转写结果取自缓存"

    upload, note = _compressed_path(src, MAX_AUDIO_BYTES)
    upload_path = upload or str(src)
    url = _transcriptions_url(cfg.get("api_base"))
    headers = {"Authorization": "Bearer "
               + (cfg.get("api_key") or "").strip()}
    try:
        with open(upload_path, "rb") as fh:
            resp = request_with_fallback(
                requests, "post", url,
                headers=headers,
                files={"file": (Path(upload_path).name, fh, "audio/mpeg")},
                data={"model": model},
                timeout=UPLOAD_TIMEOUT)
    except requests.Timeout:
        return None, "语音转写超时（音频可能太长），先跳过"
    except requests.exceptions.ConnectionError:
        return None, "转写请求连接失败，先跳过"
    except (OSError, ChatError) as exc:
        return None, "转写请求发不出去：%s" % exc
    if resp.status_code not in (200, 201):
        # 端点不存在（404）/模型不认（400/404）：翻译成人话并负缓存，
        # 同连接后续音频不再反复撞墙
        try:
            detail = resp.json()
        except ValueError:
            detail = {}
        msg = error_message(resp, resp.status_code, resp.text)
        if resp.status_code in (404, 405):
            api_base = str(cfg.get("api_base") or "")
            _DISCOVER[(api_base, str(cfg.get("api_key") or ""))] = None
            msg = "当前接口不支持语音转写（%s）" % msg
        return None, msg + "，先跳过"
    try:
        data = resp.json()
        text = str((data or {}).get("text") or "").strip()
    except ValueError:
        return None, "转写返回的不是有效数据，先跳过"
    if not text:
        return None, "音频里没有识别到语音内容"
    if cache_file is not None:
        try:
            cache_file.write_text(text, "utf-8")
        except OSError:
            pass
    extra = ("（原文件过大，已压缩后上传）" if upload else "")
    return text, "语音已转写 %d 字（模型 %s）%s" % (
        len(text), model, extra)
