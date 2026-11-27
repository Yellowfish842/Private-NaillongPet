"""用对话模块的 API 识别课表文件（PDF / Word / Excel…）。

思路：文件 → textract 抽成文字 → 连同"输出格式要求"发给 OpenAI 兼容的
/chat/completions → 拿回 JSON → 交给 service.apply_recognized() 入库。

API 配置不用重复填：优先复用「奶龙的智能大脑」（ai对话/ai_config.py）那份，
再退到本包的 data/ai_config.json，最后认环境变量。查找顺序见 find_config()。

对外：
    config, why = find_config()
    status()                      # 界面上显示"能不能用"
    recognize(path, periods=...)  # → Recognized
    parse_payload(text)           # → dict（也是 JSON 导入用的那种结构）

纯标准库实现（requests 可用时用 requests，没有就 urllib），方便脱离 Qt 单测。
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import textract

DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
CONNECT_TIMEOUT = 20
READ_TIMEOUT = 120
MAX_TEXT = 60_000
MAX_TOKENS = 4096
IMPORT_MIN_TOKENS = 4096   # 课表 JSON 比聊天长，对话模块的 max_tokens 再小也要给到这个数
IMPORT_RETRY_TOKENS = 8192  # 真被截断了，放大一倍再要一次
MIN_PERIODS = 4        # 少于 4 节的"作息表"基本是误认，宁可沿用原设置
MAX_PERIODS = 16       # 和 settings.normalise_periods 的上限保持一致

ENV_CONFIG = "NAILONGPET_AI_CONFIG"
ENV_BASE = "NAILONGPET_AI_BASE"
ENV_KEY = "NAILONGPET_AI_KEY"
ENV_MODEL = "NAILONGPET_AI_MODEL"
ENV_TIMEOUT = "NAILONGPET_AI_TIMEOUT"

CONFIG_NAME = "ai_config.json"

COLOR_HINT = "奶黄 蜜桃 薄荷 天空 丁香 珊瑚 苔绿 焦糖 青瓷 砖红 灰蓝 藕粉"


class AIError(Exception):
    """识别失败（message 是给人看的一句话）。"""


# ----------------------------------------------------------------------
# 配置发现
# ----------------------------------------------------------------------

@dataclass
class AIConfig:
    base: str = DEFAULT_BASE
    key: str = ""
    model: str = DEFAULT_MODEL
    origin: str = ""
    timeout: int = READ_TIMEOUT
    max_tokens: int = MAX_TOKENS
    temperature: float = 0.1

    @property
    def endpoint(self) -> str:
        return normalize_endpoint(self.base)

    @property
    def usable(self) -> bool:
        return bool(self.key.strip()) and bool(self.base.strip())

    def describe(self) -> str:
        where = self.origin or "未知来源"
        return "{0}（{1}）".format(self.model or DEFAULT_MODEL, where)


def normalize_endpoint(base: str) -> str:
    """把各种写法整理成 .../v1/chat/completions。"""
    raw = (base or "").strip()
    if not raw:
        raise AIError("API 地址是空的")
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    raw = raw.rstrip("/")
    if raw.endswith("/chat/completions"):
        return raw
    if not raw.endswith("/v1"):
        raw += "/v1"
    return raw + "/chat/completions"


def appdata_config_path() -> Path:
    """对话模块放明文配置的地方（与 ai_config.py 保持一致）。"""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "NailongPet" / CONFIG_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "NailongPet" / CONFIG_NAME
    return Path.home() / ".config" / "NailongPet" / CONFIG_NAME


def local_config_path() -> Path:
    """本包自己的配置文件位置（data/ai_config.json）。"""
    return Path(__file__).resolve().parent.parent / "data" / CONFIG_NAME


def save_local_config(config: "AIConfig", path: Path | None = None) -> Path:
    """把界面里填的配置写进 data/ai_config.json（原子写）。"""
    target = Path(path) if path else local_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "api_base": config.base,
        "api_key": config.key,
        "model": config.model,
        "timeout": config.timeout,
        "max_tokens": config.max_tokens,
        "temperature": config.temperature,
    }
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


def chat_config_paths() -> list[Path]:
    """仓库里对话模块 ai_config.py 的可能位置（从本文件往上找）。

    新版对话模块在 ``nailongpet/dialogue/``，旧版在 ``nailongpet/ai对话/``；
    两个都认，谁在就用谁，免得跟着仓库改名一起坏。
    """
    found: list[Path] = []
    here = Path(__file__).resolve()
    for base in list(here.parents)[:5]:
        for package in ("dialogue", "ai对话"):
            candidate = base / "nailongpet" / package / "ai_config.py"
            if candidate.is_file():
                found.append(candidate)
            # 也认"平铺"的布局：对话目录就在旁边
            flat = base / package / "ai_config.py"
            if flat.is_file():
                found.append(flat)
    return found


def _load_json_file(path: Path) -> dict:
    raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("配置文件顶层不是对象")
    return raw


def _load_chat_module_config() -> tuple[dict, Path] | tuple[None, None]:
    """直接按文件加载 ai对话/ai_config.py，不触发包的 __init__（那个会 import Qt）。"""
    for path in chat_config_paths():
        try:
            spec = importlib.util.spec_from_file_location("_nailongpet_ai_config", path)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            loader = getattr(module, "load_config", None)
            if not callable(loader):
                continue
            data = loader()
            if isinstance(data, dict):
                return data, path
        except Exception:      # noqa: BLE001 - 探测失败就继续找下一处
            continue
    return None, None


def find_config() -> tuple[AIConfig | None, str]:
    """找 API 配置。返回 (配置 | None, 说明)。

    顺序：环境变量指定文件 → 本包 data/ai_config.json → 对话模块配置
    （含 keyring）→ %APPDATA% 明文文件 → 纯环境变量。
    每一步都记下"看过哪里"，失败时能说清原因。
    """
    tried: list[str] = []
    notes: list[str] = []

    def note(config: AIConfig, where: str) -> None:
        """读到了但用不了：把原因记下来，别让用户猜。"""
        if not config.key.strip():
            notes.append("{0} 里没有 api_key".format(where))
        elif not config.base.strip():
            notes.append("{0} 里没有 api_base".format(where))

    env_path = os.environ.get(ENV_CONFIG, "").strip()
    if env_path:
        path = Path(env_path)
        tried.append(str(path))
        if path.is_file():
            try:
                data = _load_json_file(path)
                config = _config_from_dict(data, "环境变量 {0}".format(ENV_CONFIG))
                if config.usable:
                    return config, ""
                note(config, "{0} 指向的文件".format(ENV_CONFIG))
            except Exception as exc:      # noqa: BLE001
                tried.append("读不动（{0}）".format(exc))

    local = Path(__file__).resolve().parent.parent / "data" / CONFIG_NAME
    tried.append(str(local))
    if local.is_file():
        try:
            data = _load_json_file(local)
            config = _config_from_dict(data, "本包 {0}".format(local.name))
            if config.usable:
                return config, ""
            note(config, "本包 " + local.name)
        except Exception as exc:          # noqa: BLE001
            tried.append("读不动（{0}）".format(exc))

    data, source = _load_chat_module_config()
    if data:
        tried.append("对话模块配置 {0}".format(source))
        config = _config_from_dict(data, "对话模块配置（{0}）".format(source))
        if config.usable:
            return config, ""
        note(config, "对话模块配置")

    appdata = appdata_config_path()
    tried.append(str(appdata))
    if appdata.is_file():
        try:
            data = _load_json_file(appdata)
            config = _config_from_dict(data, "对话模块配置（{0}）".format(appdata))
            if config.usable:
                return config, ""
            note(config, str(appdata))
        except Exception as exc:          # noqa: BLE001
            tried.append("读不动（{0}）".format(exc))

    env_base = os.environ.get(ENV_BASE, "").strip()
    env_key = os.environ.get(ENV_KEY, "").strip()
    if env_base or env_key:
        tried.append("环境变量 {0} / {1}".format(ENV_BASE, ENV_KEY))
        config = AIConfig(
            base=env_base or DEFAULT_BASE,
            key=env_key,
            model=os.environ.get(ENV_MODEL, "").strip() or DEFAULT_MODEL,
            origin="环境变量",
        )
        if config.usable:
            return config, ""
        note(config, "环境变量")

    reason = "没找到能用的 API 配置。找过：\n· " + "\n· ".join(dict.fromkeys(tried))
    if notes:
        reason += "\n\n读到但用不了：\n· " + "\n· ".join(dict.fromkeys(notes))
    reason += (
        "\n\n三种配法任选一种：\n"
        "1. 在「奶龙的智能大脑」里登录（对话模块的 Key 会被自动复用）；\n"
        "2. 在本包 data/ai_config.json 里写 {{\"api_base\": \"https://api.deepseek.com\", "
        "\"api_key\": \"sk-...\", \"model\": \"deepseek-chat\"}}；\n"
        "3. 设环境变量 {0} 和 {1}。".format(ENV_BASE, ENV_KEY)
    )
    return None, reason


def _config_from_dict(data: dict, origin: str) -> AIConfig:
    base = str(data.get("api_base") or data.get("base_url") or data.get("base") or "").strip()
    key = str(data.get("api_key") or data.get("key") or data.get("token") or "").strip()
    model = str(data.get("model") or "").strip() or DEFAULT_MODEL
    return AIConfig(
        base=base or DEFAULT_BASE,
        key=key,
        model=model,
        origin=origin,
        timeout=_positive_int(data.get("timeout"), READ_TIMEOUT),
        max_tokens=_positive_int(data.get("max_tokens"), MAX_TOKENS, cap=32768),
        temperature=_float_in_range(data.get("temperature"), 0.1),
    )


def _positive_int(value, default: int, cap: int = 600) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return min(number, cap)


def _float_in_range(value, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if 0.0 <= number <= 1.5:
        return number
    return default


def status() -> tuple[bool, str]:
    """给界面用：(能不能用, 一句细节)。永不抛异常。"""
    try:
        config, _why = find_config()
    except Exception as exc:      # noqa: BLE001
        return False, "不可用（{0}）".format(exc)
    if config is None:
        return False, "未配置（需要对话模块的 API Key）"
    return True, config.describe()


# ----------------------------------------------------------------------
# 提示词
# ----------------------------------------------------------------------

SYSTEM_PROMPT = (
    "你是课表识别助手。用户会给你从文件里提取出来的文字（表格用 Markdown 表示）。"
    "你的唯一任务是把课表整理成结构化 JSON。"
    "如果文件里还附带作息时间表（第几节从几点到几点），也一并整理到 periods。"
    "只输出 JSON 本身：不要解释、不要客套、不要 Markdown 代码围栏、不要注释。"
    "看不清的字段就省略，绝对不要编造课程、时间或教师。"
)

SCHEMA_HINT = """输出 JSON 的结构（字段都可省略，但 sessions 必须有）：
{
  "term": {"name": "学期名", "start": "YYYY-MM-DD 或 null", "weeks": 18},
  "periods": [["08:00", "08:45"], ["08:55", "09:40"]],
  "courses": [{"name": "课程名", "code": "课程代码", "teacher": "教师", "color": "配色名", "credit": 4}],
  "sessions": [
    {"course": "课程名", "weekday": 1, "start_period": 1, "end_period": 2,
     "start": "08:00", "end": "09:40", "weeks": "1-16", "location": "A201", "teacher": "王建国"}
  ]
}
规则：
- weekday：1=周一 … 7=周日（也可以写 "周一"）。
- 优先用 start_period / end_period（第几节，整数）；只有时间没有节次时，才用 start / end（"HH:MM"）。
- periods：**只有文件里明确写了本校作息时间才输出**，按第 1 节、第 2 节……的先后顺序，
  每项 [开始时间, 结束时间]，24 小时制 HH:MM。没看到就整个省略，不要拿常见作息去猜。
- 同一门课一周上多次，就写多条 sessions；不要合并。
- weeks：形如 "1-16"、"1-8,10-16"、"1-16周(单)"；看不出来就省略（表示全学期）。
- months/dates 一律不要出现在 sessions 里，用 weeks 表达。
- 颜色可选：""" + COLOR_HINT + """（不确定就省略）。"""


def build_messages(text: str, periods: list[tuple[str, str]] | None = None,
                   hint: str = "", max_text: int = MAX_TEXT) -> list[dict]:
    body = [SCHEMA_HINT]
    if periods:
        body.append("\n我现在用的作息（第几节 → 开始-结束时间），用来把时间换算成节次：")
        for index, pair in enumerate(periods, start=1):
            body.append("{0}. {1}-{2}".format(index, pair[0], pair[1]))
        body.append("如果文件里另有自己的一套作息，请以文件的为准，并在 periods 里写出文件里的那套。")
    if hint:
        body.append("\n补充说明（用户提供，优先于字面推断）：\n" + hint)
    chunk = text if len(text) <= max_text else text[:max_text] + "\n…（后面省略）"
    body.append("\n下面是文件内容：\n<<<\n" + chunk + "\n>>>")
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(body)},
    ]


# ----------------------------------------------------------------------
# HTTP
# ----------------------------------------------------------------------

def _post(config: AIConfig, messages: list[dict], timeout: int | None = None) -> dict:
    """发一次识别请求。

    课表的 JSON 比一句聊天长得多：如果对话模块把 max_tokens 设成 512/1024，
    模型会在 JSON 中间断掉（finish_reason=length）。所以这里：
      1) 预算至少 IMPORT_MIN_TOKENS；
      2) 真被截断了，放大到 IMPORT_RETRY_TOKENS 再要一次；
      3) 还断就说清楚是预算不够，别让人对着"找不到 JSON"猜。
    """
    budget = max(int(config.max_tokens or 0), IMPORT_MIN_TOKENS)
    data, finish = _post_once(config, messages, timeout, budget)
    if finish == "length":
        bigger = max(budget * 2, IMPORT_RETRY_TOKENS)
        data, finish = _post_once(config, messages, timeout, bigger)
        if finish == "length":
            raise AIError(
                "模型的回答被截断了（max_tokens 给到 {0} 还不够）。"
                "可以调大对话模块里的 max_tokens，或把课表拆小一点再导入。".format(bigger)
            )
    return data


def _post_once(config: AIConfig, messages: list[dict], timeout: int | None,
               budget: int) -> tuple[dict, str]:
    """发一次请求，返回 (响应体, finish_reason)。"""
    url = config.endpoint
    payload = {
        "model": config.model or DEFAULT_MODEL,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": budget,
        "stream": False,
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": "Bearer {0}".format(config.key.strip()),
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    wait = timeout or config.timeout or READ_TIMEOUT
    try:
        import requests
    except ImportError:
        requests = None

    if requests is not None:
        try:
            resp = requests.post(url, headers=headers, data=raw,
                                 timeout=(CONNECT_TIMEOUT, wait))
        except requests.exceptions.Timeout:
            raise AIError("等模型回话超时了（{0} 秒），换个网络或稍后再试".format(wait))
        except requests.exceptions.ConnectionError as exc:
            raise AIError("连不上 {0}：{1}".format(url, exc))
        except requests.exceptions.RequestException as exc:
            raise AIError("网络异常：{0}".format(exc))
        body = resp.text or ""
        if resp.status_code != 200:
            raise AIError(_http_error(resp.status_code, body, url))
    else:
        request = urllib.request.Request(url, data=raw, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=wait) as handle:
                body = handle.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise AIError(_http_error(exc.code, body, url))
        except urllib.error.URLError as exc:
            raise AIError("连不上 {0}：{1}".format(url, exc.reason))
        except TimeoutError:
            raise AIError("等模型回话超时了（{0} 秒）".format(wait))

    try:
        data = json.loads(body)
    except ValueError:
        raise AIError("服务返回的不是 JSON：{0}".format(body.strip()[:160]))
    if not isinstance(data, dict):
        raise AIError("服务返回的结构不对（不是对象）")
    if data.get("error"):
        err = data["error"]
        message = err.get("message") if isinstance(err, dict) else str(err)
        raise AIError("服务报错：{0}".format(message or err))

    choices = data.get("choices") or []
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    finish = str(choice.get("finish_reason") or "")
    return data, finish


def _http_error(status: int, body: str, url: str) -> str:
    detail = _error_detail(body)
    if status in (401, 403):
        head = "API Key 无效或没有权限（HTTP {0}）".format(status)
    elif status == 402:
        head = "账户余额不足（HTTP 402）"
    elif status == 404:
        head = "接口地址不对（HTTP 404），检查 api_base 是不是 {0}".format(url)
    elif status == 429:
        head = "请求太频繁或额度用完（HTTP 429）"
    elif status >= 500:
        head = "服务端出错（HTTP {0}）".format(status)
    else:
        head = "服务返回错误（HTTP {0}）".format(status)
    return head + ("：" + detail if detail else "")


def _error_detail(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return (body or "").strip()[:160]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or "")[:160]
        if isinstance(err, str):
            return err[:160]
        return str(data.get("message") or "")[:160]
    return ""


def _message_text(data: dict) -> str:
    choices = data.get("choices") or []
    if not isinstance(choices, list) or not choices:
        raise AIError("服务没有返回任何内容（choices 为空）")
    choice = choices[0] if isinstance(choices[0], dict) else {}
    message = choice.get("message") or {}
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):        # 少数服务把内容拆成多段
        content = "".join(
            str(part.get("text") or "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str):
        content = choice.get("text")
    if not isinstance(content, str) or not content.strip():
        raise AIError("模型返回了空内容")
    return content


# ----------------------------------------------------------------------
# 解析模型输出
# ----------------------------------------------------------------------

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*\s*|\s*```\s*$")


def strip_fence(text: str) -> str:
    raw = text.strip()
    # 去掉 ```json ... ``` 这种围栏（可能首尾各一个）
    if "```" in raw:
        blocks = re.findall(r"```[a-zA-Z]*\s*(.*?)```", raw, re.S)
        if blocks:
            raw = max(blocks, key=len).strip()
        else:
            raw = _FENCE_RE.sub("", raw).strip()
    return raw


def _first_json_value(text: str) -> str:
    """找出第一个完整的 JSON 对象或数组（容忍前后有废话）。"""
    starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
    if not starts:
        return ""
    start = min(starts)
    opening = text[start]
    closing = "}" if opening == "{" else "]"
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return ""


def parse_payload(text: str, warnings: list[str] | None = None) -> dict:
    """模型输出 → 导入用的 payload。容错：围栏、前后废话、尾逗号、全角引号。"""
    raw = strip_fence(text or "")
    candidate = _first_json_value(raw)
    if not candidate:
        raise AIError("模型返回里找不到 JSON（前 160 字：{0}）".format(raw[:160]))
    data = _loads_tolerant(candidate)
    if isinstance(data, list):
        data = {"sessions": data}
    if not isinstance(data, dict):
        raise AIError("模型返回的 JSON 不是对象")

    sessions = data.get("sessions")
    courses = data.get("courses")
    if isinstance(sessions, dict):        # 少数情况按星期分组的写法
        flat = []
        for key, items in sessions.items():
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        item = dict(item)
                        item.setdefault("weekday", key)
                        flat.append(item)
        sessions = flat
    if not isinstance(sessions, list):
        sessions = []
    if not isinstance(courses, list):
        courses = []
    if not sessions and not courses:
        raise AIError("模型没识别出课程（sessions 和 courses 都是空的）")

    periods, period_notes = _clean_periods(data.get("periods"))
    if warnings is not None:
        warnings.extend(period_notes)

    payload = {
        "version": data.get("version") or 1,
        "term": _clean_term(data.get("term")),
        "courses": [item for item in (_clean_course(c) for c in courses if isinstance(c, dict)) if item],
        "sessions": [item for item in (_clean_session(s) for s in sessions if isinstance(s, dict)) if item],
    }
    if periods:
        payload["periods"] = periods
    if not payload["sessions"] and not payload["courses"]:
        raise AIError("模型返回的课程列表是空的")
    return payload


def _loads_tolerant(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        pass
    fixed = re.sub(r",\s*([}\]])", r"\1", text)          # 尾逗号
    fixed = fixed.replace("“", '"').replace("”", '"')     # 中文引号
    fixed = fixed.replace("，", ",").replace("：", ":")
    try:
        return json.loads(fixed)
    except ValueError as exc:
        raise AIError("模型返回的 JSON 解析失败：{0}".format(exc))


def _clean_term(term) -> dict:
    if not isinstance(term, dict):
        return {}
    name = str(term.get("name") or "").strip()
    start = str(term.get("start") or "").strip()
    if start in ("null", "None", "无", "未知", "-"):
        start = ""
    weeks = term.get("weeks")
    result: dict = {}
    if name:
        result["name"] = name
    if start:
        result["start"] = start
    try:
        if weeks not in (None, ""):
            result["weeks"] = int(weeks)
    except (TypeError, ValueError):
        pass
    return result


def _clean_course(course: dict) -> dict:
    name = str(course.get("name") or "").strip()
    if not name:
        return {}
    result = {"name": name}
    for key in ("code", "teacher", "color", "note"):
        value = str(course.get(key) or "").strip()
        if value:
            result[key] = value
    try:
        credit = float(course.get("credit") or 0)
        if credit > 0:
            result["credit"] = credit
    except (TypeError, ValueError):
        pass
    return result


def _clean_session(session: dict) -> dict:
    course = str(session.get("course") or session.get("course_name") or "").strip()
    weekday = session.get("weekday")
    if isinstance(weekday, int) and 1 <= weekday <= 7:
        weekday = str(weekday)
    weekday = str(weekday or "").strip()
    if not course and session.get("course_code"):
        course = ""
    if not course and not session.get("course_code"):
        return {}
    result: dict = {}
    if course:
        result["course"] = course
    if session.get("course_code"):
        result["course_code"] = str(session["course_code"]).strip()
    if weekday:
        result["weekday"] = weekday
    for key in ("start_period", "end_period"):
        value = session.get(key)
        if isinstance(value, (int, float)) and value > 0:
            result[key] = int(value)
        elif isinstance(value, str) and value.strip().isdigit():
            result[key] = int(value.strip())
    for key in ("start", "end", "weeks", "location", "teacher", "note"):
        value = session.get(key)
        if isinstance(value, (int, float)) and key == "weeks":
            value = str(int(value))
        if isinstance(value, str) and value.strip():
            result[key] = value.strip()
    if "weeks" not in result and isinstance(session.get("week_list"), list):
        result["weeks"] = [int(w) for w in session["week_list"] if str(w).isdigit()]
    return result


# ----------------------------------------------------------------------
# 作息表：模型给的 / 从文字里直接找的
# ----------------------------------------------------------------------

_TIME_RE = re.compile(r"^(\d{1,2})\s*[:：.．]\s*(\d{1,2})$")
_TIME_COMPACT_RE = re.compile(r"^(\d{2})(\d{2})$")
_TIME_SPLIT_RE = re.compile(r"\s*(?:-|~|—|–|－|至|到)\s*")

# 「第 1 节 08:00-08:45」「1、08:00~08:45」「| 1 | 08:00 | 08:45 |」
_ROW_WITH_INDEX_RE = re.compile(
    r"^\s*\|?\s*(?:第\s*)?(\d{1,2})\s*(?:节|课|时段)?\s*[.、|:：]?\s*"
    r"(\d{1,2}\s*[:：.．]\s*\d{1,2})\s*(?:-|~|—|–|－|至|到)\s*(\d{1,2}\s*[:：.．]\s*\d{1,2})"
)
_ROW_TABLE_3CELL_RE = re.compile(
    r"^\s*\|\s*(?:第\s*)?(\d{1,2})\s*(?:节)?\s*\|\s*"
    r"(\d{1,2}\s*[:：.．]\s*\d{1,2})\s*\|\s*(\d{1,2}\s*[:：.．]\s*\d{1,2})\s*\|"
)


def _norm_time(value) -> str:
    """各种写法 → "HH:MM"；认不出来返回空串。"""
    text = str(value or "").strip()
    if not text:
        return ""
    match = _TIME_RE.match(text) or _TIME_COMPACT_RE.match(text)
    if not match:
        return ""
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return ""
    return "{0:02d}:{1:02d}".format(hour, minute)


def _period_pair(item) -> tuple[str, str] | None:
    """一项作息 → (开始, 结束)；支持数组、对象、字符串、"08:00-08:45"。"""
    start = end = ""
    if isinstance(item, dict):
        start = _norm_time(item.get("start") or item.get("start_time")
                           or item.get("begin") or item.get("from"))
        end = _norm_time(item.get("end") or item.get("end_time")
                         or item.get("finish") or item.get("to"))
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        start, end = _norm_time(item[0]), _norm_time(item[1])
    elif isinstance(item, str):
        parts = _TIME_SPLIT_RE.split(item.strip(), maxsplit=1)
        if len(parts) == 2:
            start, end = _norm_time(parts[0]), _norm_time(parts[1])
    if not start or not end or start >= end:
        return None
    return start, end


def _clean_periods(raw, warnings: list[str] | None = None) -> tuple[list[list[str]] | None, list[str]]:
    """模型给的作息 → [["08:00","08:45"], …]。不合格就丢掉，绝不猜。"""
    notes: list[str] = []
    items = raw
    if isinstance(raw, dict):            # {"1": ["08:00","08:45"], …}
        def key_of(pair):
            try:
                return int(str(pair[0]).strip())
            except (TypeError, ValueError):
                return 999

        items = [value for _key, value in sorted(raw.items(), key=key_of)]
    if raw and not isinstance(items, (list, tuple)):
        notes.append("模型给的 periods 不是数组，已忽略")
        items = []

    pairs: list[tuple[str, str]] = []
    for item in items or []:
        pair = _period_pair(item)
        if pair is None:
            continue
        pairs.append(pair)

    # 按开始时间排序 + 去重：模型偶尔会把上午下午的顺序写反
    pairs = sorted(set(pairs), key=lambda pair: pair[0])
    if not pairs:
        if raw:
            notes.append("模型给的 periods 里没有能用的时间，已忽略")
        if warnings is not None:
            warnings.extend(notes)
        return None, notes
    if len(pairs) < MIN_PERIODS:
        notes.append("模型只认出 {0} 节作息，太少（至少要 {1} 节），已沿用你原来的作息".format(
            len(pairs), MIN_PERIODS))
        if warnings is not None:
            warnings.extend(notes)
        return None, notes
    if len(pairs) > MAX_PERIODS:
        notes.append("作息有 {0} 节，只取前 {1} 节".format(len(pairs), MAX_PERIODS))
        pairs = pairs[:MAX_PERIODS]
    if warnings is not None:
        warnings.extend(notes)
    return [[start, end] for start, end in pairs], notes


def guess_periods(text: str) -> list[list[str]] | None:
    """不靠模型，直接从抽出来的文字里找作息表。

    教务系统和老师排的表里，作息一般长这样：
        第 1 节 08:00-08:45
        1、08:00~08:45
        | 1 | 08:00 | 08:45 |
    找到 >= 4 条、时间递增，就认为是一份作息表；否则返回 None。
    """
    if not text:
        return None
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for line in text.splitlines():
        # 只认"以节次开头"的行：课表格子里的时间（"高等数学 08:00-09:40"）不算作息
        match = _ROW_TABLE_3CELL_RE.match(line) or _ROW_WITH_INDEX_RE.match(line)
        if not match:
            continue
        pair = (_norm_time(match.group(2)), _norm_time(match.group(3)))
        if pair[0] and pair[1] and pair[0] < pair[1] and pair not in seen:
            seen.add(pair)
            found.append(pair)

    if len(found) < MIN_PERIODS:
        return None
    found.sort(key=lambda pair: pair[0])
    # 必须是"上午接着下午"这种递增的；时间打架就说明抓错了行
    for previous, current in zip(found, found[1:]):
        if current[0] < previous[1]:
            return None
    return [[start, end] for start, end in found[:MAX_PERIODS]]


# ----------------------------------------------------------------------
# 识别
# ----------------------------------------------------------------------

@dataclass
class Recognized:
    ok: bool = False
    payload: dict = field(default_factory=dict)
    message: str = ""
    warnings: list[str] = field(default_factory=list)
    model: str = ""
    usage: dict = field(default_factory=dict)
    source_text: str = ""
    extract: textract.Extracted | None = None
    seconds: float = 0.0
    file_name: str = ""

    @property
    def courses(self) -> int:
        return len(self.payload.get("courses") or [])

    @property
    def sessions(self) -> int:
        return len(self.payload.get("sessions") or [])

    @property
    def periods(self) -> list[list[str]]:
        return [list(pair) for pair in (self.payload.get("periods") or [])]

    def summary(self) -> str:
        if not self.ok:
            return self.message or "识别失败"
        text = "识别出 {0} 门课、{1} 节课".format(self.courses, self.sessions)
        if self.periods:
            text += "，附带 {0} 节作息".format(len(self.periods))
        if self.usage:
            tokens = self.usage.get("total_tokens")
            if tokens:
                text += "（{0} tokens）".format(tokens)
        return text


def recognize(path: Path | str, config: AIConfig | None = None,
              periods: list[tuple[str, str]] | None = None,
              hint: str = "", max_text: int = MAX_TEXT) -> Recognized:
    """识别一个文件。失败也返回 Recognized(ok=False, message=...)，不抛异常。"""
    path = Path(path)
    started = time.time()
    result = Recognized(file_name=path.name)
    if config is None:
        config, why = find_config()
        if config is None:
            result.message = why.splitlines()[0] if why else "AI 识别未配置"
            return result

    try:
        extracted = textract.extract(path, max_chars=max_text)
    except textract.ExtractError as exc:
        result.message = str(exc)
        return result
    result.extract = extracted
    result.source_text = extracted.text
    result.warnings.extend(extracted.warnings)

    messages = build_messages(extracted.text, periods=periods, hint=hint, max_text=max_text)
    try:
        data = _post(config, messages)
        content = _message_text(data)
        payload = parse_payload(content, warnings=result.warnings)
    except AIError as exc:
        result.message = str(exc)
        result.seconds = time.time() - started
        return result

    result.ok = True
    result.payload = payload
    result.model = str(data.get("model") or config.model or "")
    usage = data.get("usage")
    result.usage = usage if isinstance(usage, dict) else {}
    result.seconds = time.time() - started
    if not payload.get("sessions") and payload.get("courses"):
        result.warnings.append("只识别出课程，没有具体上课时间")
    _settle_periods(payload, result, extracted.text, periods)
    return result


def _settle_periods(payload: dict, result: "Recognized", text: str,
                    current: list[tuple[str, str]] | None) -> None:
    """决定这次导入要不要带上一份新的作息表（就地改 payload）。

    顺序：模型给的 → 文件里能直接找到的 → 都不行就沿用现有设置。
    出现矛盾（作息节数不够覆盖课表）时宁可不换，并在预览里说清楚。
    """
    sessions = payload.get("sessions") or []
    used = 0
    for item in sessions:
        try:
            used = max(used, int(item.get("end_period") or item.get("start_period") or 0))
        except (TypeError, ValueError):
            continue

    def as_lists(rows):
        return [list(pair) for pair in rows]

    candidate = payload.get("periods")
    if candidate:
        if used > len(candidate):
            result.warnings.append(
                "模型给的作息只到第 {0} 节，课表用到第 {1} 节".format(len(candidate), used))
            candidate = None
        elif current and as_lists(current) == as_lists(candidate):
            payload.pop("periods", None)
            result.warnings.append("识别到的作息和你现在用的一致，不用改")
            return

    if not candidate:
        guessed = guess_periods(text)
        if guessed and used > len(guessed):
            result.warnings.append(
                "文件里的作息只有 {0} 节，不够覆盖第 {1} 节，已忽略".format(len(guessed), used))
            guessed = None
        if guessed:
            if current and as_lists(current) == as_lists(guessed):
                payload.pop("periods", None)
                result.warnings.append("文件里的作息和你现在用的一致，不用改")
                return
            payload["periods"] = as_lists(guessed)
            result.warnings.append(
                "模型没给作息表，按文件里写的「第 N 节 时间」自动匹配了一份"
                "（{0} 节，{1} 开始），请在预览里核对".format(len(guessed), guessed[0][0]))
            return

    if not candidate:
        payload.pop("periods", None)
        if used:
            result.warnings.append("没找到作息表，课节时间沿用你现在的设置")


def preview(payload: dict) -> dict:
    """把 payload 变成预览用的摘要（不写库）。"""
    courses = payload.get("courses") or []
    sessions = payload.get("sessions") or []
    by_course: dict[str, int] = {}
    weekdays: set[str] = set()
    for session in sessions:
        name = str(session.get("course") or session.get("course_code") or "（未命名）")
        by_course[name] = by_course.get(name, 0) + 1
        if session.get("weekday"):
            weekdays.add(str(session["weekday"]))
    rows = []
    for course in courses:
        name = str(course.get("name") or "")
        rows.append({
            "name": name,
            "teacher": str(course.get("teacher") or ""),
            "code": str(course.get("code") or ""),
            "sessions": by_course.pop(name, 0),
        })
    for name, count in by_course.items():        # 没在 courses 里声明的
        rows.append({"name": name, "teacher": "", "code": "", "sessions": count})
    term = payload.get("term") or {}
    periods = [list(pair) for pair in (payload.get("periods") or [])]
    return {
        "term_name": str(term.get("name") or ""),
        "term_start": str(term.get("start") or ""),
        "weeks": term.get("weeks"),
        "courses": rows,
        "course_count": len(rows),
        "session_count": len(sessions),
        "weekday_count": len(weekdays),
        "periods": periods,
        "period_count": len(periods),
        "periods_summary": periods_summary(periods),
    }


def periods_summary(periods: list[list[str]] | list[tuple[str, str]]) -> str:
    """一句话概括一份作息，例如「12 节 · 08:00 开始 · 22:25 结束」。"""
    if not periods:
        return "（没识别到作息表）"
    first = periods[0]
    last = periods[-1]
    return "{0} 节 · {1} 开始 · {2} 结束".format(len(periods), first[0], last[1])


# ----------------------------------------------------------------------
# 命令行：python -m timetable.aiimport 课表.pdf [--apply]
# ----------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys as _sys

    parser = argparse.ArgumentParser(
        prog="python -m timetable.aiimport",
        description="用对话模块的 API 识别 PDF / Word / Excel 课表",
    )
    parser.add_argument("file", help="要识别的文件（.pdf / .docx / .xlsx / .csv / .txt）")
    parser.add_argument("--apply", action="store_true", help="识别完直接写进课表库（会先备份）")
    parser.add_argument("--json", action="store_true", help="把识别出的 payload 原样打印出来")
    parser.add_argument("--text", action="store_true", help="只打印从文件里抽出来的文字，不联网")
    parser.add_argument("--data", help="数据目录（默认本包 data/）")
    parser.add_argument("--hint", default="", help="补充说明，例如「周三的课都在实验楼」")
    parser.add_argument("--key", help="临时指定 API Key（不给就读配置）")
    parser.add_argument("--base", help="临时指定 API 地址")
    parser.add_argument("--model", help="临时指定模型名")
    args = parser.parse_args(argv)

    path = Path(args.file)
    if args.text:
        try:
            extracted = textract.extract(path)
        except textract.ExtractError as exc:
            print("读不了：{0}".format(exc), file=_sys.stderr)
            return 2
        print(extracted.text)
        guessed = guess_periods(extracted.text)
        if guessed:
            print("\n[本地找到的作息] " + periods_summary(guessed), file=_sys.stderr)
            for index, pair in enumerate(guessed, start=1):
                print("  第 {0} 节 {1}-{2}".format(index, pair[0], pair[1]), file=_sys.stderr)
        else:
            print("\n[本地找到的作息] 文字里没看到「第 N 节 时间」这种写法", file=_sys.stderr)
        for item in extracted.warnings:
            print("[提示] " + item, file=_sys.stderr)
        return 0

    config, why = find_config()
    if args.key or args.base or args.model:
        config = config or AIConfig()
        config.key = args.key or config.key
        config.base = args.base or config.base
        config.model = args.model or config.model
        config.origin = "命令行参数"
    if config is None or not config.usable:
        print(why or "没有可用的 API 配置", file=_sys.stderr)
        return 2
    print("用 {0} 识别 {1} …".format(config.describe(), path.name))

    periods = None
    service = None
    if args.data or args.apply:
        from .service import TimetableService

        service = TimetableService(data_dir=Path(args.data)) if args.data else TimetableService()
        periods = list(service.settings().periods)

    result = recognize(path, config=config, periods=periods, hint=args.hint)
    if not result.ok:
        print("识别失败：{0}".format(result.message), file=_sys.stderr)
        return 2
    print(result.summary())
    if result.model:
        print("模型：{0}".format(result.model))
    for item in result.warnings:
        print("[提示] " + item)
    if result.periods:
        print("作息：{0}（应用后课节时间会跟着换）".format(periods_summary(result.periods)))
    if args.json:
        print(json.dumps(result.payload, ensure_ascii=False, indent=2))
    else:
        table = preview(result.payload)
        for row in table["courses"]:
            print("  · {0}{1}（{2} 节课）".format(
                row["name"],
                " / " + row["teacher"] if row["teacher"] else "",
                row["sessions"],
            ))
    if args.apply:
        applied = service.apply_recognized(result.payload, origin=path)
        print(applied.summary())
        if not applied.ok:
            return 2
    return 0


if __name__ == "__main__":      # pragma: no cover - 手工跑
    raise SystemExit(main())
