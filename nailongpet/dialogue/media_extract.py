import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

MAX_FRAMES = 8
MIN_UNIFORM = 3
SCENE_THRESHOLD = 0.30
FRAME_MAX_SIDE = 1280
SCENE_TIMEOUT = 120
SAMPLE_TIMEOUT = 60
PROBE_TIMEOUT = 15

VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv",
              ".wmv", ".m4v", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg",
              ".opus", ".wma", ".amr", ".aiff"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

_MISSING_HINT = ("看不了视频/音频：找不到 ffmpeg。"
                 "把 ffmpeg 静态版放进应用目录的 bin/ 文件夹，"
                 "或安装到系统（macOS 用 brew install ffmpeg）后即可")

_CACHE_NAME = "nailongpet_media"
_FF_STATE = {}
_ENV_VAR = "NAILONGPET_FFMPEG"


def _exe_names(name):
    return (name + ".exe",) if os.name == "nt" else (name,)


def _bin_roots():
    here = Path(__file__).resolve()
    roots = [here.parents[1], here.parents[2], here.parents[3]]
    out = []
    for r in roots:
        for sub in ("bin", "resources" + os.sep + "bin"):
            out.append(r / sub)
    meipass = getattr(os.sys, "_MEIPASS", None) if "sys" in os.sys.modules else None
    if meipass:
        out.append(Path(meipass) / "bin")
        out.append(Path(meipass) / "resources" / "bin")
    return out


def find_binary(name):
    if name in _FF_STATE:
        return _FF_STATE[name]
    found = None
    env_key = _ENV_VAR if name == "ffmpeg" else "NAILONGPET_FFPROBE"
    env_val = os.environ.get(env_key)
    if env_val and Path(env_val).is_file():
        found = env_val
    if found is None:
        for exe_name in _exe_names(name):
            for d in _bin_roots():
                cand = d / exe_name
                if cand.is_file() and os.access(str(cand), os.X_OK):
                    found = str(cand)
                    break
            if found:
                break
    if found is None:
        found = shutil.which(name)
    _FF_STATE[name] = found
    return found


def find_ffmpeg():
    return find_binary("ffmpeg")


def reset_probe_cache():
    _FF_STATE.clear()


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


def _media_key(p):
    try:
        st = p.stat()
        return hashlib.sha1(
            ("%s|%d|%d" % (p.resolve(), st.st_mtime_ns, st.st_size))
            .encode("utf-8")).hexdigest()
    except OSError:
        return None


def _run(cmd, timeout):
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def probe_media(path):
    exe = find_binary("ffprobe") or find_ffmpeg()
    if not exe or not exe.endswith("ffprobe"):
        proc = _run([exe, "-i", str(path)], PROBE_TIMEOUT) if exe else None
        text = (proc.stderr or b"").decode("utf-8", errors="replace") \
            if proc else ""
        import re
        m = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d)\.(\d+)", text)
        if m:
            h, mi, s, cs = (int(x) for x in m.groups())
            return {"duration": h * 3600 + mi * 60 + s + cs / 100.0}
        return None
    cmd = [exe, "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
    proc = _run(cmd, PROBE_TIMEOUT)
    if proc is None or proc.returncode != 0:
        return None
    try:
        return {"duration": float(proc.stdout.decode().strip())}
    except (TypeError, ValueError):
        return None


def _showinfo_times(stderr_b):
    import re
    text = (stderr_b or b"").decode("utf-8", errors="replace")
    return [float(m) for m in re.findall(r"pts_time:([0-9.]+)", text)]


def _scene_frames(ffmpeg, src, key, cache_dir):
    proc = _run([ffmpeg, "-nostdin", "-i", str(src),
                 "-vf", "select=gt(scene\\,%s),showinfo,scale=%d:-2"
                 % (SCENE_THRESHOLD, FRAME_MAX_SIDE),
                 "-vsync", "vfr",
                 "-q:v", "2", "-y",
                 str(cache_dir / ("%s_c%%03d.jpg" % key))],
                SCENE_TIMEOUT)
    if proc is None or proc.returncode != 0:
        return []
    ts_list = _showinfo_times(proc.stderr)
    out = []
    frames = sorted(cache_dir.glob("%s_c*.jpg" % key),
                    key=lambda f: int(f.stem.split("_c", 1)[1]))
    for i, f in enumerate(frames):
        try:
            if f.stat().st_size == 0:
                continue
        except OSError:
            continue
        ts = ts_list[i] if i < len(ts_list) else 0.0
        out.append((ts, str(f)))
    out.sort(key=lambda it: it[0])
    return out


def _uniform_frames(ffmpeg, src, key, cache_dir, count, duration):
    if not duration or duration <= 0:
        return []
    interval = max(1.0, duration / (count + 1))
    proc = _run([ffmpeg, "-nostdin", "-i", str(src),
                 "-vf", "fps=1/%g,scale=%d:-2" % (interval, FRAME_MAX_SIDE),
                 "-q:v", "2", "-y",
                 str(cache_dir / ("%s_u%%03d.jpg" % key))],
                SAMPLE_TIMEOUT)
    if proc is None or proc.returncode != 0:
        return []
    out = []
    for f in cache_dir.glob("%s_u*.jpg" % key):
        try:
            idx = int(f.stem.rsplit("_u", 1)[1])
        except ValueError:
            continue
        try:
            if f.stat().st_size == 0:
                continue
        except OSError:
            continue
        out.append((interval * (idx - 1), str(f)))
    out.sort(key=lambda it: it[0])
    return out


def _even_pick(items, n):
    if len(items) <= n:
        return list(items)
    step = len(items) / float(n)
    return [items[int(i * step)] for i in range(n)]


def extract_video(path):
    src = Path(path)
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return [], _MISSING_HINT
    if not src.is_file():
        return [], "视频文件不存在（可能已被移动或删除）"
    key = _media_key(src)
    cache_dir = _cache_dir()
    if key is None or cache_dir is None:
        return [], "无法创建帧缓存目录"
    try:
        meta = cache_dir / ("%s.json" % key)
        cached = sorted(cache_dir.glob("%s_u*.jpg" % key),
                        key=lambda f: f.name)
        usable = [f for f in cached if f.stat().st_size > 0]
        if usable:
            frames = [(i * 0.0, str(f)) for i, f in enumerate(usable)]
            duration = None
            try:
                import json as _json
                data = _json.loads(meta.read_text("utf-8"))
                ts = data.get("ts") or []
                duration = data.get("duration")
                if len(ts) == len(frames):
                    frames = [(float(t), p) for (_, p), t in
                              zip(frames, ts)]
            except (OSError, ValueError, TypeError):
                pass
        else:
            info = probe_media(src) or {}
            duration = info.get("duration")
            frames = _scene_frames(ffmpeg, src, key, cache_dir)
            if len(frames) < MIN_UNIFORM:
                frames += _uniform_frames(ffmpeg, src, key, cache_dir,
                                          MIN_UNIFORM, duration)
            frames.sort(key=lambda it: it[0])
            if not frames:
                mid = max(0.0, (duration or 0.0) / 2.0)
                _run([ffmpeg, "-nostdin", "-ss", "%g" % mid,
                      "-i", str(src), "-frames:v", "1",
                      "-vf", "scale=%d:-2" % FRAME_MAX_SIDE,
                      "-q:v", "2", "-y",
                      str(cache_dir / ("%s_u001.jpg" % key))],
                     SAMPLE_TIMEOUT)
                frames = [(mid, str(cache_dir / ("%s_u001.jpg" % key)))]
                if not Path(frames[0][1]).is_file() or \
                        Path(frames[0][1]).stat().st_size == 0:
                    return [], "抽帧失败（ffmpeg 报错或视频损坏）"
            if len(frames) > MAX_FRAMES:
                frames = _even_pick(frames, MAX_FRAMES)
            norm = []
            for i, (ts, fp) in enumerate(frames, 1):
                target = cache_dir / ("%s_u%03d.jpg" % (key, i))
                try:
                    if Path(fp) != target:
                        shutil.copyfile(fp, target)
                    norm.append((ts, str(target)))
                except OSError:
                    norm.append((ts, fp))
            frames = norm
            try:
                import json as _json
                meta.write_text(_json.dumps(
                    {"duration": duration,
                     "ts": [round(t, 2) for t, _ in frames]}), "utf-8")
            except OSError:
                pass
        ts_list = [ts for ts, _ in frames]
        if duration:
            note = "已抽取 %d 帧画面（视频约 %d 秒）供你看图理解" % (
                len(frames), round(duration))
        else:
            note = "已抽取 %d 帧画面供你看图理解" % len(frames)
        if ts_list:
            note += "；帧时间点(秒)：%s" % "、".join(
                str(round(t)) for t in ts_list[:MAX_FRAMES])
        return [fp for _, fp in frames], note
    except Exception:
        if os.environ.get("NAILONG_MEDIA_DEBUG"):
            import traceback
            traceback.print_exc()
        return [], "抽帧异常（已安全跳过）"


def has_audio_stream(path):
    exe = find_binary("ffprobe")
    if not exe:
        return True
    proc = _run([exe, "-v", "error", "-select_streams", "a",
                 "-show_entries", "stream=index",
                 "-of", "csv=p=0", str(path)], PROBE_TIMEOUT)
    if proc is None or proc.returncode != 0:
        return True
    return bool((proc.stdout or b"").strip())


def extract_media(path, asr=None):
    p = Path(path)
    ext = p.suffix.lower()
    speech = ""
    if asr is not None and (ext in AUDIO_EXTS
                            or (ext in VIDEO_EXTS and has_audio_stream(p))):
        text, _note = asr(p) or ("", "")
        speech = str(text or "")
    if ext in VIDEO_EXTS:
        frames, note = extract_video(p)
        if speech:
            note += "；音轨语音已转写成文字稿（单独附件块）"
        return frames, note, speech
    info = probe_media(p) or {}
    dur = info.get("duration")
    if speech:
        return [], ("音频语音已转写成文字稿（附件块）"
                    + ("；全片约 %d 秒" % round(dur) if dur else "")), speech
    if dur:
        return [], ("音频文件（约 %d 秒）：没能转成文字（当前接口没有"
                    "可用的语音转写模型或转写失败），无法读取内容"
                    % round(dur)), ""
    return [], "音频文件：没能转成文字，无法读取内容", ""
