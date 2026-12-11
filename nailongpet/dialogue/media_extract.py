"""视频/音频附件处理（方案二：ffmpeg 随软件打包，跨平台）。

定位 ffmpeg（find_ffmpeg，只探测一次）：
    ① 环境变量 NAILONGPET_FFMPEG 显式指定（高级用户/测试注入）；
    ② 随包目录：应用根及其父级下的 bin/、resources/bin/
       （pyinstaller 打 .app 时 Resources/bin 即在 exe 父级一层；
        开发环境为仓库根 bin/）；
    ③ 系统 PATH 兜底（brew install ffmpeg / 手动安装的用户）。

能力（任何失败都返回 (None/[列表], 人话说明)，绝不抛异常——调用点在
send() 的 Qt 槽里，契约同 file_extract）：
    probe_media(path)     ffprobe 读时长等元信息
    extract_video(path)   ffmpeg 抽帧（场景切换关键帧 + 均匀采样补齐），
                          JPEG 缓存到临时目录，按 路径+mtime+大小 做键
    extract_media(path)   统一入口：视频 → 帧 + 说明；音频 → 说明

没有 ffmpeg 时不报错硬扛：返回「看不了」+ 指引文案（用户把静态版
ffmpeg 放进应用根 bin/ 目录即可，或安装到系统）。
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

# 抽帧策略：场景切换关键帧优先，不足补均匀采样；帧数/尺寸上限防
# vision 请求体膨胀（单帧压到 1280 宽、JPEG 质量 90）
MAX_FRAMES = 8
MIN_UNIFORM = 3            # 场景帧太少时的均匀采样个数
SCENE_THRESHOLD = 0.30
FRAME_MAX_SIDE = 1280
SCENE_TIMEOUT = 120        # 全片解码找关键帧，长视频留足余量
SAMPLE_TIMEOUT = 60
PROBE_TIMEOUT = 15

VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv",
              ".wmv", ".m4v", ".mpg", ".mpeg", ".3gp"}   # .ts 归 TypeScript
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg",
              ".opus", ".wma", ".amr", ".aiff"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

_MISSING_HINT = ("看不了视频/音频：找不到 ffmpeg。"
                 "把 ffmpeg 静态版放进应用目录的 bin/ 文件夹，"
                 "或安装到系统（macOS 用 brew install ffmpeg）后即可")

_CACHE_NAME = "nailongpet_media"
_FF_STATE = {}             # 二进制定位缓存：{name: path|None}
_ENV_VAR = "NAILONGPET_FFMPEG"


def _exe_names(name):
    return (name + ".exe",) if os.name == "nt" else (name,)


def _bin_roots():
    """随包 bin/ 的候选根：应用根 + 上级（.app 的 Contents 布局）、
    包根 + 上两级（开发环境 nailongpet/ 的上一层即仓库根）。"""
    here = Path(__file__).resolve()
    roots = [here.parents[1], here.parents[2], here.parents[3]]
    out = []
    for r in roots:
        for sub in ("bin", "resources" + os.sep + "bin"):
            out.append(r / sub)
    # pyinstaller onefile：随包文件解到 _MEIPASS 下
    meipass = getattr(os.sys, "_MEIPASS", None) if "sys" in os.sys.modules else None
    if meipass:
        out.append(Path(meipass) / "bin")
        out.append(Path(meipass) / "resources" / "bin")
    return out


def find_binary(name):
    """找 ffmpeg/ffprobe：env 覆盖 → 随包 bin/ → 系统 PATH。找不到 None。"""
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


def ffmpeg_available():
    return find_ffmpeg() is not None


def reset_probe_cache():
    """测试用：清空二进制定位缓存。"""
    _FF_STATE.clear()


def _cache_dir():
    """帧缓存目录；拿不到返回 None（同 image_convert 的兜底链）。"""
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
    """跑外部命令：返回 CompletedProcess 或 None（找不到/超时/异常）。"""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _parse_ts(v):
    try:
        return max(0.0, float(v))
    except (TypeError, ValueError):
        return 0.0


def probe_media(path):
    """ffprobe 读元信息 → {"duration": 秒|None}；拿不到返回 None。"""
    exe = find_binary("ffprobe") or find_ffmpeg()
    if not exe or not exe.endswith("ffprobe"):
        # 只有 ffmpeg 没带 ffprobe：用 ffmpeg -i 的 stderr 兜底读时长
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
    """从 showinfo 滤镜的 stderr 输出按序提取每帧 pts_time（秒）。"""
    import re
    text = (stderr_b or b"").decode("utf-8", errors="replace")
    return [float(m) for m in re.findall(r"pts_time:([0-9.]+)", text)]


def _scene_frames(ffmpeg, src, key, cache_dir):
    """全片找场景切换关键帧 → [(秒, jpeg 路径), ...]。失败返回 []。

    时间戳不靠 -frame_pts（pts 取决于解码时基，各容器不同不可换算）：
    select 后串 showinfo，stderr 里的 pts_time 就是真实秒数，与
    image2 顺序输出的 JPEG 按序配对。
    """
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
    """每 时长/(count+1) 秒取一帧 → [(秒, jpeg 路径), ...]。失败 []。

    fps 滤镜首帧对齐源起点 t=0（实测），第 i 张（1 起）落在
    (i-1)*interval 秒。
    """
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
    """按时间序均匀挑 n 个（首尾都有机会，中间等距）。"""
    if len(items) <= n:
        return list(items)
    step = len(items) / float(n)
    return [items[int(i * step)] for i in range(n)]


def extract_video(path):
    """视频 → (帧 JPEG 路径列表, 人话说明)。契约见模块头。"""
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
            # 缓存命中：帧与时间点从 sidecar json 恢复，不再跑 ffmpeg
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
                # 场景/采样两条都空：硬抽中间一帧兜底（超短/奇怪容器）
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
            # 场景帧带 -frame_pts 文件名（_s 段）：归一化成 _u 序号名，
            # 保证下次缓存命中 glob 一致；时间点写进 sidecar json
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
    """ffprobe 判断容器里有没有音轨；探测不了当作有（宁可试一下）。"""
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
    """统一入口 → (帧 JPEG 列表, 人话说明, 语音转写文字稿|空串)。

    asr：可选回调 fn(path) -> (文本|None, 说明)（ai_parts.asr.transcribe
    的部分应用）。给了就尝试转写——音频必试；视频先查有音轨才试。
    转写失败平滑降级（文字稿为空串），绝不抛。
    """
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
