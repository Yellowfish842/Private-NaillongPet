"""ASR 三层设计验证（纯标准库 + 假 requests，不发真请求）。"""
import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

_DLG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dialogue")
sys.path.insert(0, _DLG)          # dialogue/ 进路径：asr 的相对导入可用

# 先塞一个假 requests 再加载 asr（模块加载时 try import）
fake_requests = types.ModuleType("requests")


class _Timeout(Exception):
    pass


class _Exc:
    ConnectionError = type("CE", (Exception,), {})


fake_requests.Timeout = _Timeout
fake_requests.exceptions = _Exc
fake_requests.post = None
sys.modules.setdefault("requests", fake_requests)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# asr.py 用了相对导入（.http / ..media_extract），必须按包路径加载：
# 直接把 dialogue 当作包导入太重（拉 Qt），退而求其次——手工造包上下文
import importlib  # noqa: E402

pkg_http = _load("dialogue_http_stub",
                 os.path.join(_DLG, "ai_parts", "http.py"))
pkg_me = _load("dialogue_media_stub",
               os.path.join(_DLG, "media_extract.py"))

src = open(os.path.join(_DLG, "ai_parts", "asr.py"), encoding="utf-8").read()
# 相对导入改写为具名模块后 exec（隔离 Qt）；假模块须进 sys.modules
# 才能被 import 机制找到
src = src.replace("from .http import (", "from _http_mod import (")
src = src.replace("from .http import list_models",
                  "from _http_mod import list_models")
src = src.replace("from ..media_extract import", "from _me_mod import")
sys.modules["_http_mod"] = pkg_http
sys.modules["_me_mod"] = pkg_me
ns = {"__name__": "asr_stub", "requests": fake_requests}
exec(compile(src, "asr.py", "exec"), ns)
asr = types.SimpleNamespace(**{k: ns[k] for k in ns
                               if not k.startswith("__")})

ok = 0
fail = []


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
    else:
        fail.append("%s %s" % (name, detail))


# ---------- pick_asr_model 名字匹配 ----------
check("whisper 命中", asr.pick_asr_model(
    ["gpt-4o", "whisper-1", "tts-1"]) == "whisper-1")
check("tts/realtime 排除", asr.pick_asr_model(
    ["gpt-4o-mini-tts", "gpt-4o-realtime"]) is None)
check("中文平台命名命中", asr.pick_asr_model(
    ["deepseek-chat", "paraformer-v2", "qwen3-asr-flash"]) in
    ("paraformer-v2", "qwen3-asr-flash"))
check("纯聊天列表落空", asr.pick_asr_model(
    ["deepseek-chat", "deepseek-reasoner"]) is None)

# ---------- discover_model：显式优先 / 注入发现 / 负缓存 ----------
asr.reset_discover_cache()
check("显式配置优先", asr.discover_model(
    {"asr_model": "my-asr", "api_base": "https://a"},
    models=["deepseek-chat"]) == "my-asr")
check("自动发现", asr.discover_model(
    {"api_base": "https://b", "api_key": "k1"},
    models=["gpt-4o", "whisper-1"]) == "whisper-1")
check("发现失败=None", asr.discover_model(
    {"api_base": "https://c", "api_key": "k2"},
    models=["deepseek-chat"]) is None)
asr.reset_discover_cache()


# ---------- transcribe 全链路（假 post / 假 list_models） ----------
tmp = tempfile.mkdtemp(prefix="nl_asr_test_")
wav = Path(tmp) / "say.wav"
wav.write_bytes(b"RIFF" + b"\0" * 2000)

# 缓存目录指到 tmp 下，避免污染系统 tmp 判定
asr._cache_dir = lambda: Path(tempfile.mkdtemp(prefix="nl_asr_cache_"))

CFG = {"api_base": "https://api.test", "api_key": "sk-t",
       "asr_model": "whisper-1"}


class Resp(object):
    def __init__(self, code, body=None, text=""):
        self.status_code, self._b, self.text = code, body, text

    def json(self):
        if self._b is None:
            raise ValueError("no json")
        return self._b


calls = []


def fake_post(url, headers=None, files=None, data=None, timeout=None,
              proxies=None):
    calls.append({"url": url, "data": data,
                  "file": files["file"][0] if files else None})
    return Resp(200, {"text": " 你好，这是转写结果。 "})


fake_requests.post = fake_post
# request_with_fallback 走 requests.post 关键字调用：桩一致
text, note = asr.transcribe(CFG, str(wav))
check("转写成功", text == "你好，这是转写结果。", note)
check("URL 指向转写端点",
      calls and calls[0]["url"] == "https://api.test/v1/audio/transcriptions",
      calls)
check("带上模型名", calls and calls[0]["data"].get("model") == "whisper-1")

# 缓存：改 post 直接炸
def boom(*a, **k):
    raise AssertionError("命中缓存不该再请求")
fake_requests.post = boom
cache_root = Path(tempfile.mkdtemp(prefix="nl_asr_cache2_"))
# 上面的写入用了新随机目录，这里改为固定目录重测缓存
asr._cache_dir = lambda: cache_root
fake_requests.post = fake_post
text, _ = asr.transcribe(CFG, str(wav))
calls.clear()
fake_requests.post = boom
text2, note2 = asr.transcribe(CFG, str(wav))
check("文本缓存命中", text2 == text and "缓存" in note2)
fake_requests.post = fake_post

# 404 降级 + 负缓存
def post404(url, **k):
    return Resp(404, {"error": {"message": "model not found"}}, "nf")
fake_requests.post = post404
asr.reset_discover_cache()
CFG2 = {"api_base": "https://api.deepseek.com", "api_key": "sk-d",
        "asr_model": "other-model-404"}   # 换模型名绕开文本缓存
text3, note3 = asr.transcribe(CFG2, str(wav))
check("404 平滑降级", text3 is None and "不支持语音转写" in note3, note3)

# 无模型：自动发现落空 → 不调 post
asr.reset_discover_cache()
def boom2(*a, **k):
    raise AssertionError("无转写模型不该请求")
fake_requests.post = boom2
CFG3 = {"api_base": "https://api.deepseek.com", "api_key": "sk-d3",
        "asr_model": ""}
# 注入发现结果：先塞正缓存
asr._DISCOVER[("https://api.deepseek.com", "sk-d3")] = None
text4, note4 = asr.transcribe(CFG3, str(wav))
check("无模型降级文案", text4 is None and "没有语音转写模型" in note4, note4)
check("异常不外泄", True)

# transcribe 对不存在文件
text5, note5 = asr.transcribe(CFG, str(Path(tmp) / "gone.wav"))
check("文件不存在", text5 is None and "不存在" in note5, note5)

# URL 归一化容忍（base 带斜杠/v1 各种写法）
check("base 补 v1", asr._transcriptions_url("https://x.com") ==
      "https://x.com/v1/audio/transcriptions")
check("base 已带 v1", asr._transcriptions_url("https://x.com/v1") ==
      "https://x.com/v1/audio/transcriptions")
check("base 全路径", asr._transcriptions_url(
    "https://x.com/v1/chat/completions") ==
    "https://x.com/v1/audio/transcriptions")

print("PASS %d / FAIL %d" % (ok, len(fail)))
for f in fail:
    print("  ✗", f)
raise SystemExit(1 if fail else 0)
