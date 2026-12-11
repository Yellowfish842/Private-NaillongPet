"""media_extract（随包 ffmpeg 视频抽帧）链路验证（纯标准库，不真跑 ffmpeg）。"""
import importlib.util
import os
import tempfile
from pathlib import Path

_MOD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "dialogue", "media_extract.py")
spec = importlib.util.spec_from_file_location("media_extract", _MOD)
me = importlib.util.module_from_spec(spec)
spec.loader.exec_module(me)

ok = 0
fail = []


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
    else:
        fail.append("%s %s" % (name, detail))


tmp = tempfile.mkdtemp(prefix="nl_media_test_")

# ---------- 二进制定位：env 覆盖 ----------
fake = os.path.join(tmp, "ffmpeg-fake")
Path(fake).write_text("#!/bin/sh\nexit 0\n")
os.chmod(fake, 0o755)
os.environ["NAILONGPET_FFMPEG"] = fake
me.reset_probe_cache()
check("env 指定 ffmpeg", me.find_ffmpeg() == fake)
os.environ.pop("NAILONGPET_FFMPEG")

# ---------- env 指向不存在的文件：不崩，回落查找 ----------
os.environ["NAILONGPET_FFMPEG"] = os.path.join(tmp, "nope")
me.reset_probe_cache()
found = me.find_ffmpeg()      # 可能是仓库 bin/ 或系统 PATH，也可能 None
check("env 无效不崩", found is None or Path(found).is_file())
os.environ["NAILONGPET_FFMPEG"] = fake
me.reset_probe_cache()

# ---------- 随包 bin/ 布局可见 ----------
repo_bin = Path(me.__file__).resolve().parents[2] / "bin"
check("bin 根目录在候选链", str(repo_bin) in [str(x) for x in me._bin_roots()])

# ---------- 缺 ffmpeg：视频返回看不了+指引 ----------
me._FF_STATE.clear()
me._FF_STATE["ffmpeg"] = None
saved_env = os.environ.pop("NAILONGPET_FFMPEG")
frames, note = me.extract_video("/no/such/video.mp4")
check("缺 ffmpeg 视频", frames == [] and "ffmpeg" in note)

# ---------- 音频不依赖 ffmpeg 也不抛 ----------
audio_note = me.extract_media("/no/such/song.mp3")
check("缺 ffmpeg 音频", audio_note[0] == [] and "音频" in audio_note[1])
os.environ["NAILONGPET_FFMPEG"] = saved_env
me.reset_probe_cache()


# ---------- mock subprocess：场景帧 + 均匀采样 + 缓存命中 ----------
class Proc(object):
    def __init__(self, rc=0, stdout=b"", stderr=b""):
        self.returncode, self.stdout, self.stderr = rc, stdout, stderr


cache = Path(tempfile.mkdtemp(prefix="nl_media_cache_"))
me._cache_dir = lambda: cache

video = Path(tmp) / "demo.mp4"
video.write_bytes(b"fakevideo")
key = me._media_key(video)

calls = []


def fake_run_scene(cmd, timeout):
    calls.append(list(cmd))
    # 模拟 showinfo(stderr pts_time) + image2 顺序产物（_c 前缀）
    for i in (1, 2, 3):
        (cache / ("%s_c%03d.jpg" % (key, i))).write_bytes(b"\xff\xd8jpg")
    return Proc(0, b"", b"n: 0 pts:0 pts_time:1.0\n"
                       b"n: 1 pts:0 pts_time:5.0\n"
                       b"n: 2 pts:0 pts_time:10.0\n")


me._run = fake_run_scene
me.find_binary = lambda name: fake
frames, note = me.extract_video(video)
check("场景帧抽取", len(frames) == 3 and all(Path(f).is_file() for f in frames),
      note)
check("时长说明含帧数", "3 帧" in note or "帧画面" in note, note)
check("场景帧少于3不触发采样", not any("fps=1/" in " ".join(c) for c in calls))
check("场景帧时间点解析", "1、5、10" in note, note)

# 缓存命中：_run 再被调用即失败（时长未知 → sidecar ts 回退 0）
def boom(cmd, timeout):
    raise AssertionError("缓存命中不该再跑 ffmpeg")
me._run = boom
frames2, note2 = me.extract_video(video)
check("缓存命中", [Path(f).name for f in frames2] ==
      [Path(f).name for f in frames], note2)
check("缓存说明含帧数", "3 帧" in note2, note2)

# ---------- 场景帧不足：均匀采样补齐 + 帧数上限 ----------
cache2 = Path(tempfile.mkdtemp(prefix="nl_media_cache2_"))
me._cache_dir = lambda: cache2
video2 = Path(tmp) / "long.mp4"
video2.write_bytes(b"fakevideo2")
key2 = me._media_key(video2)

def fake_run_uniform(cmd, timeout):
    # 时长兜底：ffmpeg -i（无 -vf）→ stderr 报时长
    if "-vf" not in cmd:
        return Proc(1, b"", b"Duration: 00:01:00.00, start: 0")
    return Proc(0)

def fake_run_sample(cmd, timeout):
    if "-vf" not in cmd:
        return Proc(1, b"", b"Duration: 00:01:00.00, start: 0")
    if "select=gt(scene" in " ".join(cmd):
        return Proc(0)          # 场景帧：0 个
    n = 13                      # fps=1/5 实际会多取到尾帧，触发封顶
    for i in range(1, n + 1):
        (cache2 / ("%s_u%03d.jpg" % (key2, i))).write_bytes(b"\xff\xd8jpg")
    return Proc()

me._run = fake_run_uniform
info = me.probe_media(video2)
check("ffmpeg -i 兜底读时长", info and abs(info["duration"] - 60.0) < 0.01)
me._run = fake_run_sample
frames3, note3 = me.extract_video(video2)
check("帧数封顶", len(frames3) == me.MAX_FRAMES, note3)
check("封顶后均匀挑", note3.count("、") == me.MAX_FRAMES - 1, note3)
check("采样时间从0起", "0" in note3.split("帧时间点(秒)：")[1].split("、")[0],
      note3)

# ---------- 全失败：安全报错 ----------
cache3 = Path(tempfile.mkdtemp(prefix="nl_media_cache3_"))
me._cache_dir = lambda: cache3
video3 = Path(tmp) / "broken.mp4"
video3.write_bytes(b"x")
me._run = lambda cmd, timeout: Proc(1)
frames4, note4 = me.extract_video(video3)
check("抽帧全失败不抛", frames4 == [] and "抽帧" in note4, note4)

# ---------- _even_pick ----------
picked = me._even_pick(list(range(10)), 4)
check("even_pick 数量", len(picked) == 4)
check("even_pick 保首位", picked[0] == 0)
check("even_pick 不超界", all(0 <= x < 10 for x in picked))

# ---------- 扩展名分流约定 ----------
check("ts 不归视频", ".ts" not in me.VIDEO_EXTS)
check("mp4 是视频", ".mp4" in me.VIDEO_EXTS and ".mp4" in me.MEDIA_EXTS)
check("mp3 是音频", ".mp3" in me.AUDIO_EXTS and ".mp3" in me.MEDIA_EXTS)
check("视频音频不相交", not (me.VIDEO_EXTS & me.AUDIO_EXTS))

# ---------- extract_media 三元组 + ASR 回调 ----------
audio = Path(tmp) / "song.mp3"
audio.write_bytes(b"ID3fake")

def fake_asr(p):
    return ("这是说话内容", "转写 7 字")

frames_a, note_a, speech_a = me.extract_media(audio, asr=fake_asr)
check("音频转写文字稿", speech_a == "这是说话内容" and frames_a == [], note_a)
frames_n, note_n, speech_n = me.extract_media(audio)
check("无回调空文字稿", speech_n == "" and "音频" in note_n)

# 视频带 asr 回调：has_audio_stream 走 ffprobe（fake 不是 ffprobe →
# 探测不了当作有音轨），转写照常并入说明
def _fake_ok(cmd, timeout):
    return Proc(0, b"1\n", b"")   # stdout 带流号：has_audio_stream 判有音轨

(cache / ("%s_u006.jpg" % key)).write_bytes(b"\xff\xd8jpg")  # 缓存多一帧
me._cache_dir = lambda: cache     # 前面的用例切到 cache3，这里切回来
me._run = _fake_ok
frames_v, note_v, speech_v = me.extract_media(video, asr=fake_asr)
check("视频音轨转写", speech_v == "这是说话内容" and "转写" in note_v,
      note_v)
check("视频帧仍抽出", len(frames_v) == 4, note_v)   # u001~003 + 新加 u006

print("PASS %d / FAIL %d" % (ok, len(fail)))
for f in fail:
    print("  ✗", f)
raise SystemExit(1 if fail else 0)
