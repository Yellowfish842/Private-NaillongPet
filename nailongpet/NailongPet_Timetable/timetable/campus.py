"""从 i西湖 / 教务系统把课表直接抓进课表程序。

三种取法，从"最省事"到"最兜底"：

1. **本机 westlake 命令**（推荐）
   西湖的 SIS 是 PeopleSoft + 统一身份认证（IAM OAuth2），登录、选课季、二步验证
   这些坑社区工具 `westlake-survival` 已经踩过一遍了（凭据存系统钥匙串）。
   装了它，本模块直接调它的 CLI，不碰你的密码：

       westlake sis ical --out kb.ics   # 课表 .ics（CLI 只有这一个导出）
   本模块优先用它的 Python API：westlake_survival.sis.get_schedule()，
   拿不到再退回 CLI 导出的 .ics。

   注意：SIS / AMS 只在**校园网或学校 VPN** 内可达。

2. **ICS 地址**：任何能给出 .ics 的地址（带 Cookie 也行），或者本地 .ics 文件。

3. **网页登录**：通用表单登录（找密码框、带 hidden 字段、POST），
   再抓课表页交给 ``htmlgrade`` 解析。不支持验证码/短信二步验证，
   也不做 JS 渲染——这类站点请用"另存网页"那条路（``--from-html``）。

命令行：

    python -m timetable.campus --check                     # 体检：命令在不在、VPN 通不通
    python -m timetable.campus                             # 自动挑一种抓，打印结果
    python -m timetable.campus --source survival --json     # 只输出 payload JSON
    python -m timetable.campus --ics https://.../x.ics     # 从地址抓 ICS
    python -m timetable.campus --from-html 课表.html        # 解析另存的网页
    python -m timetable.campus --web --login-url ... --user 学号 --dump page.html
    python -m timetable.campus --apply                     # 抓完直接写进数据库

密码不落盘：``--password`` 不填就交互输入（getpass），只存在这一次进程里；
``data/campus.json`` 只记账号、地址、命令这些不敏感的东西。
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import htmlgrade, ics

CONFIG_NAME = "campus.json"
DEFAULT_LOGIN_URL = "https://idp.westlake.edu.cn/"      # 统一身份认证
DEFAULT_SCHEDULE_HINT = "课表"
HTTP_TIMEOUT = 30
CLI_TIMEOUT = 120

# 登录表单里常见字段名
USER_FIELDS = ("username", "userName", "user", "account", "loginName", "login",
               "j_username", "un", "uid", "学号", "账号")
PASS_FIELDS = ("password", "passwd", "pwd", "j_password", "pass", "密码")

# 课表链接的文字/地址关键词
SCHEDULE_WORDS = ("课表", "我的课表", "学生课表", "我的课程表", "schedule", "timetable",
                  "kcb", "kb_list", "weekSchedule")

TEXT = "text"
OK = "ok"


class CampusError(Exception):
    """抓取失败：消息直接给人看。"""


@dataclass
class CampusProfile:
    """一次抓取需要的参数。密码只在内存里，不写文件。"""

    source: str = "auto"                 # auto / survival / ics / web / html
    command: str = ""                    # westlake 命令（留空自动找）
    ics_url: str = ""
    ics_file: str = ""
    login_url: str = ""
    schedule_url: str = ""
    username: str = ""
    password: str = field(default="", repr=False)
    cookie: str = ""
    html_file: str = ""
    timeout: int = HTTP_TIMEOUT

    # ---------------- 持久化（不含密码） ----------------
    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "command": self.command,
            "ics_url": self.ics_url,
            "login_url": self.login_url,
            "schedule_url": self.schedule_url,
            "username": self.username,
            "cookie": self.cookie,
            "timeout": self.timeout,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CampusProfile":
        profile = cls()
        if not isinstance(data, dict):
            return profile
        for key in ("source", "command", "ics_url", "login_url", "schedule_url",
                    "username", "cookie", "html_file"):
            if isinstance(data.get(key), str):
                setattr(profile, key, data[key])
        try:
            profile.timeout = max(5, min(300, int(data.get("timeout") or HTTP_TIMEOUT)))
        except (TypeError, ValueError):
            pass
        return profile


def config_path(data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir else Path(__file__).resolve().parent.parent / "data"
    return base / CONFIG_NAME


def load_profile(data_dir: Path | None = None) -> CampusProfile:
    path = config_path(data_dir)
    try:
        return CampusProfile.from_dict(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError):
        return CampusProfile()


def save_profile(profile: CampusProfile, data_dir: Path | None = None) -> Path:
    path = config_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(profile.as_dict(), ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


@dataclass
class CampusResult:
    """抓取结果：payload 和 ics_text 二者其一。"""

    source: str = ""
    payload: dict = field(default_factory=dict)
    ics_text: str = ""
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dumped: Path | None = None

    @property
    def courses(self) -> int:
        if self.payload:
            return len(self.payload.get("courses") or [])
        return len({event.summary for event in self.events() if event.summary})

    @property
    def sessions(self) -> int:
        if self.payload:
            return len(self.payload.get("sessions") or [])
        return len(self.events())

    def events(self) -> list:
        if not self.ics_text:
            return []
        try:
            return ics.parse_text(self.ics_text)
        except Exception:                    # noqa: BLE001 - 预览时坏一份也不要紧
            return []

    @property
    def ok(self) -> bool:
        return bool(self.payload.get("sessions") or self.ics_text)

    def summary(self) -> str:
        if not self.ok:
            return "没抓到课表"
        text = "抓到了 {0} 门课、{1} 条课节".format(self.courses, self.sessions)
        periods = self.payload.get("periods") or []
        if periods:
            text += "，附带 {0} 节作息".format(len(periods))
        return text

    def describe(self) -> list[str]:
        lines = [self.summary()]
        if self.source:
            lines.append("来源：{0}".format(self.source))
        lines.extend(self.notes)
        lines.extend(self.warnings)
        return lines


# ----------------------------------------------------------------------
# HTTP（requests 优先，没装就用标准库）
# ----------------------------------------------------------------------
def _session():
    try:
        import requests
    except ImportError:
        return None
    session = requests.Session()
    session.trust_env = False                 # 校园网不走代理，和 westlake 一样
    return session


def _request(session, url: str, *, data: dict | None = None, headers: dict | None = None,
             timeout: int = HTTP_TIMEOUT):
    """返回 (status, text, final_url)。失败抛 CampusError。"""
    merged = {"User-Agent": "Mozilla/5.0 (NailongPet timetable)"}
    merged.update(headers or {})
    if session is not None:
        try:
            response = session.request(
                "POST" if data is not None else "GET", url, data=data,
                headers=merged, timeout=timeout, allow_redirects=True,
            )
        except Exception as exc:             # noqa: BLE001 - requests 的异常都收
            raise CampusError("连不上 {0}：{1}".format(url, exc)) from exc
        return response.status_code, response.text, str(response.url)

    import urllib.error
    import urllib.parse
    import urllib.request

    payload = urllib.parse.urlencode(data).encode() if data is not None else None
    body = None
    if data is not None:
        merged["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(url, data=payload, headers=merged,
                                     method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as handle:
            body = handle.read()
            return handle.status, body.decode("utf-8", "replace"), handle.geturl()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), url
    except urllib.error.URLError as exc:
        raise CampusError("连不上 {0}：{1}".format(url, getattr(exc, "reason", exc))) from exc


def _cookie_header(session) -> str:
    """把 requests 会话里的 cookie 拍成一行，方便回报给用户 / 复用到别处。"""
    if session is None:
        return ""
    try:
        pairs = []
        for cookie in session.cookies:
            pairs.append("{0}={1}".format(cookie.name, cookie.value))
        return "; ".join(pairs)
    except Exception:                        # noqa: BLE001
        return ""


# ----------------------------------------------------------------------
# 1) 本机 westlake 命令
# ----------------------------------------------------------------------
def _has_password_form(html: str) -> bool:
    """页面上有没有"带密码框"的表单——判断"这条路能不能自动登录"。"""
    lowered = (html or "").lower()
    return 'type="password"' in lowered or "type='password'" in lowered


def find_survival_command(profile: CampusProfile | None = None) -> str:
    """找可执行的 westlake 命令；找不到返回空串。"""
    if profile is not None and profile.command.strip():
        return profile.command.strip()
    env = os.environ.get("WESTLAKE_BIN", "").strip()
    if env:
        return env
    for name in ("westlake", "westlake.exe"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def _run(cmd: list[str], timeout: int = CLI_TIMEOUT) -> tuple[int, str, str]:
    env = os.environ.copy()
    env.setdefault("WESTLAKE_NO_WEBUI", "1")
    try:
        completed = subprocess.run(                          # noqa: S603 - 命令来自用户/环境
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env,
        )
    except FileNotFoundError as exc:
        raise CampusError("找不到命令：{0}".format(cmd[0])) from exc
    except subprocess.TimeoutExpired as exc:
        raise CampusError("命令跑了 {0} 秒还没结束：{1}".format(timeout, " ".join(cmd))) from exc
    return completed.returncode, completed.stdout or "", completed.stderr or ""


def _json_from_output(text: str):
    """从命令输出里挖出 JSON：整体是 JSON 最好，否则挑第一段 {...} / [...]。"""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start >= 0:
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
                elif char == opener:
                    depth += 1
                elif char == closer:
                    depth -= 1
                    if depth == 0:
                        blob = text[start:index + 1]
                        try:
                            return json.loads(blob)
                        except ValueError:
                            break
            start = text.find(opener, start + 1)
    return None


WEEKDAY_TEXT = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7,
                "monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4,
                "friday": 5, "saturday": 6, "sunday": 7}


def _weekday_of(value) -> int | None:
    if isinstance(value, int):
        return value if 1 <= value <= 7 else None
    if isinstance(value, float) and value.is_integer():
        return _weekday_of(int(value))
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return _weekday_of(int(text))
    digit = re.search(r"[1-7]", text)
    if digit and re.search(r"weekday|day|星期|周", text, re.I):
        return int(digit.group(0))
    if text.lower() in WEEKDAY_TEXT:
        return WEEKDAY_TEXT[text.lower()]
    match = re.search(r"(?:星期|周)\s*([一二三四五六日天])", text)
    if match:
        names = "一二三四五六日"
        return names.index(match.group(1).replace("天", "日")) + 1
    return None


def _time_text(value) -> str:
    """把 '08:00'、'8:00:00'、'08:00:00.000'、datetime.time 都整理成 HH:MM。"""
    if value is None:
        return ""
    text = str(value).strip()
    match = re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})", text)
    if match:
        return "{0:02d}:{1}".format(int(match.group(1)), match.group(2))
    return ""


def _period_value(value) -> int | None:
    if isinstance(value, int):
        return value if 1 <= value <= 30 else None
    text = str(value or "").strip()
    match = re.search(r"\d{1,2}", text)
    if match:
        number = int(match.group(0))
        return number if 1 <= number <= 30 else None
    return None


def _pick(item: dict, *names):
    for name in names:
        if name in item and item[name] not in (None, ""):
            return item[name]
    lowered = {str(key).lower(): value for key, value in item.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value not in (None, ""):
            return value
    return None


@dataclass
class _SessionRow:
    course: str = ""
    weekday: int = 1
    start_period: int | None = None
    end_period: int | None = None
    start: str = ""
    end: str = ""
    weeks: str = ""
    location: str = ""
    teacher: str = ""
    code: str = ""

    def as_dict(self) -> dict:
        data = {"course": self.course, "weekday": self.weekday}
        for key in ("weeks", "location", "teacher", "code"):
            value = getattr(self, key)
            if value:
                data[key] = value
        if self.start_period:
            data["start_period"] = self.start_period
            data["end_period"] = self.end_period or self.start_period
        elif self.start:
            data["start"] = self.start
            data["end"] = self.end or self.start
        return data


def _row_from_item(item: dict) -> _SessionRow | None:
    if not isinstance(item, dict):
        return None
    course = _pick(item, "course", "course_name", "courseName", "title", "name",
                   "subject", "课程", "课程名称", "教学班")
    if not isinstance(course, str) or not course.strip():
        return None
    weekday = _weekday_of(_pick(item, "weekday", "day", "week_day", "dayOfWeek",
                                "weekDay", "星期", "周几"))
    if weekday is None:
        return None
    row = _SessionRow(course=course.strip(), weekday=weekday)
    row.teacher = str(_pick(item, "teacher", "instructor", "teacherName", "教师",
                            "任课教师") or "").strip()
    row.location = str(_pick(item, "location", "room", "classroom", "place", "教室",
                            "地点", "上课地点") or "").strip()
    row.weeks = str(_pick(item, "weeks", "week", "week_range", "weekText", "周次",
                          "上课周次") or "").strip()
    row.code = str(_pick(item, "code", "course_code", "courseCode", "课程号") or "").strip()
    row.start_period = _period_value(_pick(item, "start_period", "startPeriod",
                                           "period_start", "start_节", "起始节"))
    row.end_period = _period_value(_pick(item, "end_period", "endPeriod",
                                         "period_end", "end_节", "结束节"))
    row.start = _time_text(_pick(item, "start", "start_time", "startTime", "begin",
                                 "begin_time", "开始时间", "上课时间"))
    row.end = _time_text(_pick(item, "end", "end_time", "endTime", "finish",
                               "finish_time", "结束时间", "下课时间"))
    if row.start_period is None and not row.start:
        return None
    return row


def payload_from_items(items: list, term: dict | None = None,
                       warnings: list[str] | None = None) -> dict:
    """把"一堆节次字典"整理成课表 payload：去重、补课程、必要时补作息。"""
    warnings = warnings if warnings is not None else []
    rows: list[_SessionRow] = []
    for item in items:
        row = _row_from_item(item)
        if row is not None:
            rows.append(row)
    if not rows:
        return {"version": 1, "term": term or {}, "courses": [], "sessions": [],
                "warnings": warnings + ["返回的数据里没有能认出来的节次"]}

    # 作息只在"一行节次都没有、只有时间"时才推：课程行的时间是连堂时间，
    # 硬当成单节作息反而会把课排歪。有节次编号就完全不动你的作息。
    has_slots = any(row.start_period for row in rows)
    pairs = sorted({(row.start, row.end) for row in rows if row.start and row.end})
    periods = [[start, end] for start, end in pairs]
    if has_slots or not (4 <= len(periods) <= 16):
        periods = []
    elif periods:
        warnings.append("数据里只有时间没有节次，作息是按这 {0} 个时间点推的，"
                        "导入后可在「课节」里改".format(len(periods)))

    courses: list[dict] = []
    seen: dict[str, dict] = {}
    sessions: list[dict] = []
    for row in rows:
        if row.course not in seen:
            course = {"name": row.course}
            if row.code:
                course["code"] = row.code
            if row.teacher:
                course["teacher"] = row.teacher
            seen[row.course] = course
            courses.append(course)
        elif not seen[row.course].get("teacher") and row.teacher:
            seen[row.course]["teacher"] = row.teacher
        item = row.as_dict()
        if periods and row.start:
            for index, pair in enumerate(periods, start=1):
                if pair == [row.start, row.end]:
                    item["start_period"] = index
                    item["end_period"] = index
                    item.pop("start", None)
                    item.pop("end", None)
                    break
        sessions.append(item)

    payload = {"version": 1, "term": term or {}, "courses": courses,
               "sessions": sessions, "warnings": warnings}
    if periods:
        payload["periods"] = periods
    return payload


def survival_sessions():
    """用 westlake_survival 的 Python API 拿课表节次；没装就返回 None。

    这是最靠谱的一条：``get_schedule()`` 已经把 SIS 的表格解析成
    ``ClassSession(title/course_code/teacher/room/weekday/start_time/end_time/weeks)``，
    我们只做"翻译"，不重复解析网页。
    """
    try:
        from westlake_survival.sis import get_schedule
    except Exception:                    # noqa: BLE001 - 没装 / 装坏了都算没有
        return None
    try:
        sessions = get_schedule()
    except Exception as exc:             # noqa: BLE001 - 没配账号、不在校园网都走这里
        raise CampusError(
            "westlake_survival 取课表失败：{0}\n"
            "多半是这两件事之一：\n"
            "  · 还没配账号：在校园网 / VPN 里跑一次 westlake（打开设置页填学号密码），"
            "或 westlake setup --terminal\n"
            "  · 不在校园网且没连 VPN：先连 vpn.westlake.edu.cn，再用 westlake vpn status 确认"
            .format(str(exc).strip() or type(exc).__name__)
        ) from exc
    return list(sessions or [])


def _hhmm(value) -> str:
    """datetime.time / "08:20:00" / "08:20" → "08:20"。"""
    if value is None:
        return ""
    return _time_text(value) or _time_text(str(value))


# 只认"第1-2节" / "1、2节" 这种明确写了"节"的写法。
# 不能拿裸数字去猜：SIS 的 class_section 是 "1068" 这种编号，猜出来就是第 10 节（假的）。
SLOT_STRICT_RE = re.compile(
    r"第?\s*(\d{1,2})\s*(?:[-~～至、,，]\s*(\d{1,2}))?\s*节"
)


def _slot_from_raw(raw) -> tuple[int, int] | None:
    """westlake 的 raw 里有原始字段，只有明确写了"第几节"才用。"""
    if not isinstance(raw, dict):
        return None
    for key, value in raw.items():
        if not isinstance(value, str):
            continue
        if not re.search(r"时间|节次|节数|period|slot", str(key), re.I):
            continue
        # 先把"1-2节 08:00-09:40"里的钟点去掉，再看还剩不剩时间
        body = re.sub(
            r"\d{1,2}\s*[:：]\s*\d{2}\s*[-~～—至到]\s*\d{1,2}\s*[:：]\s*\d{2}", " ", value)
        if re.search(r"\d\s*[:：]\s*\d{2}", body):
            continue                     # 纯钟点，不含节次
        match = SLOT_STRICT_RE.search(body)
        if not match:
            continue
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if 1 <= start <= 30 and 1 <= end <= 30 and end >= start:
            return start, end
    return None


LESSON_MINUTES = 45
BREAK_MINUTES = 5


def _minutes(value: str) -> int | None:
    match = re.match(r"^(\d{1,2}):(\d{2})$", (value or "").strip())
    if not match:
        return None
    return int(match.group(1)) * 60 + int(match.group(2))


def _hhmm_of(minutes: int) -> str:
    return "{0:02d}:{1:02d}".format(minutes // 60, minutes % 60)


def infer_bell(pairs) -> list[list[str]] | None:
    """把"课块时间"拆成单节作息。

    西湖的 time_slot 给的是连堂区间（08:00-09:35、09:50-12:15 这种），
    如果每个区间都能整整齐齐拆成 "45 分钟 + 5 分钟课间"，就说明能推出一份
    单节课表（1 节 45 分钟）；拆不齐就返回 None，让调用方退回"一段一行"。

    这样做的好处：一节课在网格里占 2~3 行，和教务系统上看到的一样。
    """
    spans = []
    for start, end in pairs or []:
        a, b = _minutes(start), _minutes(end)
        if a is None or b is None or b <= a:
            return None
        spans.append((a, b))
    if not spans:
        return None

    slots: dict[tuple[int, int], None] = {}
    for a, b in spans:
        for count in range(1, 6):
            length = count * LESSON_MINUTES + (count - 1) * BREAK_MINUTES
            if a + length != b:
                continue
            for index in range(count):
                slot_start = a + index * (LESSON_MINUTES + BREAK_MINUTES)
                slots[(slot_start, slot_start + LESSON_MINUTES)] = None
            break
        else:
            return None                      # 有一个区间拆不齐，就整份不推
    ordered = sorted(slots)
    return [[_hhmm_of(start), _hhmm_of(end)] for start, end in ordered]


def _slot_range(pairs, start: str, end: str) -> tuple[int, int] | None:
    """一段连堂时间落在单节作息的第几到第几节。"""
    a, b = _minutes(start), _minutes(end)
    if a is None or b is None:
        return None
    covered = []
    for index, pair in enumerate(pairs, start=1):
        s, e = _minutes(pair[0]), _minutes(pair[1])
        if s is None or e is None:
            continue
        if s >= a and e <= b:
            covered.append(index)
    if not covered:
        return None
    return covered[0], covered[-1]


def _real_date(value):
    """ClassSession 的日期可能是 1970 的占位值，那种不算日期。"""
    from datetime import date

    if isinstance(value, date) and value.year > 1990:
        return value
    return None


def payload_from_class_sessions(sessions) -> dict:
    """``ClassSession`` 列表 → 课表 payload。

    SIS 的 ``time_slot`` 只给钟点（"星期一 10:40 到 12:15"），没有"第几节"，
    所以这里做两件事：
      1. 周次：``weeks`` 为空时用 ``date_start`` / ``date_end`` 折算成第几周；
      2. 节次：没有节次编号就按出现过的钟点区间推作息（每段一行），
         这样课表上看到的还是真实时间。
    """
    from datetime import date

    from . import weeks as wk

    sessions = list(sessions or [])

    # 学期起始 = 最早那次课的周一；有了它，日期才能换算成"第几周"
    starts = [d for d in (_real_date(getattr(s, "date_start", None)) for s in sessions) if d]
    term_start = wk.monday_of(min(starts)) if starts else None
    term_weeks = 0
    if term_start:
        ends = [d for d in (_real_date(getattr(s, "date_end", None)) for s in sessions) if d]
        if ends:
            term_weeks = min(60, max(1, wk.week_of(term_start, max(ends))))

    items: list[dict] = []
    for session in sessions or []:
        title = str(getattr(session, "title", "") or "").strip()
        if not title:
            continue
        weekday = _weekday_of(getattr(session, "weekday", None))
        if weekday is None:
            continue
        start, end = _hhmm(getattr(session, "start_time", None)), _hhmm(getattr(session, "end_time", None))
        item = {
            "course": title,
            "code": str(getattr(session, "course_code", "") or "").strip(),
            "teacher": str(getattr(session, "teacher", "") or "").strip(),
            "location": str(getattr(session, "room", "") or "").strip(),
            "weekday": weekday,
        }
        if start:
            item["start"], item["end"] = start, end or start
        weeks = getattr(session, "weeks", None)
        if weeks:
            try:
                item["weeks"] = wk.format_weeks(weeks)
            except Exception:            # noqa: BLE001 - 周次写不出来就别写
                pass
        elif term_start is not None:
            # SIS 没写周次：用起止日期折算（整学期都上的课就是 1-16 这种）
            date_start = _real_date(getattr(session, "date_start", None))
            date_end = _real_date(getattr(session, "date_end", None)) or date_start
            if date_start:
                first = wk.week_of(term_start, date_start)
                last = wk.week_of(term_start, date_end or date_start)
                if first and last and last >= first:
                    item["weeks"] = wk.format_weeks(range(first, last + 1))
        slot = _slot_from_raw(getattr(session, "raw", None))
        if slot is not None:
            item["start_period"], item["end_period"] = slot
        if "start_period" not in item and "start" not in item:
            continue                     # 时间和节次都没有，这行没法排
        items.append(item)
    if not items:
        return {"version": 1, "term": {}, "courses": [], "sessions": [],
                "warnings": ["westlake 返回了课表，但里面没有能用的节次（时间和节次都空）"]}
    payload = payload_from_items(items)
    # 连堂区间能拆成单节就换一份更细的作息，并把每节课映射到"第几节到第几节"
    pairs = payload.get("periods") or []
    bell = infer_bell(pairs)
    if bell:
        for item in payload.get("sessions") or []:
            index = item.get("start_period")
            if not index or not pairs:
                continue
            block = pairs[index - 1]
            span = _slot_range(bell, block[0], block[1])
            if span:
                item["start_period"], item["end_period"] = span
        payload["periods"] = bell
        # 换成单节作息之后，"按时间点推作息"那句就不成立了，去掉
        payload["warnings"] = [w for w in (payload.get("warnings") or [])
                               if "只有时间没有节次" not in str(w)]
        payload.setdefault("warnings", []).append(
            "作息是按连堂时间推的（每节 45 分钟 + 5 分钟课间，共 {0} 节），"
            "和教务系统一致；如果学校改了作息，在「课节」里改一下即可".format(len(bell)))
    if term_start is not None:
        term = payload.setdefault("term", {})
        term.setdefault("start", term_start.isoformat())
        # 学期名 SIS 页面不给，按开学月份推一个（8~12 月=秋季，其余=春季）
        term.setdefault("name", "{0} {1}学期".format(
            term_start.year, "秋季" if term_start.month >= 7 else "春季"))
        if term_weeks:
            term.setdefault("weeks", int(term_weeks))
    return payload


def sync_with_credentials(sid: str, password: str = "", remember: bool = False,
                          use_saved: bool = False) -> CampusResult:
    """网页上填的学号/密码 → 登录 SIS → 课表 payload。

    * ``use_saved=True``：用本机已保存的凭据（钥匙串），不碰传入的密码；
    * 否则把学号密码放进 ``westlake_survival`` 的**进程内存**凭据（退出即丢），
      ``remember=True`` 时再写一次系统钥匙串。

    我们自己的代码不写盘：密码只在这次调用里活着。
    """
    if not _survival_available():
        raise CampusError("还没装 westlake-survival：pip install westlake-survival")

    if not use_saved:
        sid = (sid or "").strip()
        if not sid or not password:
            raise CampusError("学号和密码都要填。已经保存过账号的话，可以点"
                              "「用本机已保存的账号直接同步」。")

    from westlake_survival import sso     # 用到才 import，没装时上面已经拦住了

    if not use_saved:
        sso.cred_set(sid, password)
        if remember:
            try:
                sso.save_credentials_keyring(sid, password)
            except Exception:             # noqa: BLE001 - 钥匙串写失败不该让同步失败
                pass

    sessions = survival_sessions()
    payload = payload_from_class_sessions(sessions)
    if not payload.get("sessions"):
        raise CampusError(
            "登录是成功的，但这学期课表是空的（或还没选课）。"
            "如果确认有课，用 `westlake sis schedule` 在终端看一眼。")
    notes = ["来源：westlake_survival 的 get_schedule()"]
    return CampusResult(source="i西湖（网页登录）", payload=payload, notes=notes)


def _survival_ical(profile: CampusProfile) -> str:
    """退路：让 CLI 导出一份 .ics，再交给 ICS 解析。"""
    command = find_survival_command(profile)
    if not command:
        raise CampusError(
            "没找到 westlake 命令，也没有可用的 Python API。装一下：pip install westlake-survival\n"
            "装完在校园网 / VPN 里跑一次 westlake sis ical 确认能导出。"
        )
    with tempfile.TemporaryDirectory(prefix="westlake-ical-") as folder:
        target = Path(folder) / "schedule.ics"
        code, out, err = _run([command, "sis", "ical", "--out", str(target)],
                              timeout=CLI_TIMEOUT)
        if target.is_file():
            text = target.read_text(encoding="utf-8", errors="replace")
            if "BEGIN:VCALENDAR" in text.upper():
                return text
        message = ((err or out).strip().splitlines() or ["没有输出"])[-1]
        raise CampusError("westlake sis ical 失败（退出码 {0}）：{1}".format(code, message))


def fetch_survival(profile: CampusProfile | None = None) -> CampusResult:
    """走 westlake_survival：优先 Python API，其次 CLI 导出的 ICS。

    注意：``sis schedule`` **没有 --json**（装好后 --help 只列出 --help 本身），
    所以别照着文档猜参数——要么用 Python API，要么让它导出 .ics。
    """
    profile = profile or CampusProfile()
    notes: list[str] = []

    sessions = survival_sessions()
    if sessions is not None:
        payload = payload_from_class_sessions(sessions)
        if payload.get("sessions"):
            notes.append("来源：westlake_survival 的 get_schedule()")
            if find_survival_command(profile):
                notes.append("命令：{0}".format(find_survival_command(profile)))
            return CampusResult(source="westlake_survival", payload=payload, notes=notes)
        notes.append("Python API 返回了 {0} 条，但都没法排进课表".format(len(sessions)))

    text = _survival_ical(profile)
    notes.append("改用 CLI 导出的 ICS")
    return CampusResult(source="westlake sis ical", ics_text=text, notes=notes)


# ----------------------------------------------------------------------
# 2) ICS
# ----------------------------------------------------------------------
def fetch_ics(profile: CampusProfile) -> CampusResult:
    notes: list[str] = []
    if profile.ics_file:
        path = Path(profile.ics_file).expanduser()
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            raise CampusError("读不到 {0}：{1}".format(path, exc)) from exc
        notes.append("文件：{0}".format(path))
        source = "ICS 文件"
    elif profile.ics_url:
        headers = {"Accept": "text/calendar, */*"}
        if profile.cookie.strip():
            headers["Cookie"] = profile.cookie.strip()
        session = _session()
        status, text, final = _request(session, profile.ics_url, headers=headers,
                                       timeout=profile.timeout)
        if status >= 400:
            raise CampusError("取 ICS 失败（HTTP {0}）：{1}".format(status, final))
        notes.append("地址：{0}".format(final))
        if session is not None:
            cookie = _cookie_header(session)
            if cookie:
                notes.append("会话 cookie 长度 {0}".format(len(cookie)))
        source = "ICS 地址"
    else:
        raise CampusError("没给 ICS 地址 / 文件")

    if "BEGIN:VCALENDAR" not in text.upper():
        raise CampusError("拿到的不是 ICS（前 120 字：{0}）".format(text.strip()[:120]))
    if profile.cookie.strip():
        notes.append("带了手工 Cookie")
    return CampusResult(source=source, ics_text=text, notes=notes)


# ----------------------------------------------------------------------
# 3) 网页登录 + 解析
# ----------------------------------------------------------------------
@dataclass
class _Form:
    action: str
    method: str
    fields: dict
    user_field: str
    pass_field: str


def _forms_of(html: str, base_url: str) -> list[_Form]:
    """从登录页里挑出"带密码框"的表单。"""
    from .htmlgrade import _parse_dom            # 复用同一套极简 DOM

    root = _parse_dom(html)
    forms: list[_Form] = []
    for node in root.iter("form"):
        fields: dict[str, str] = {}
        user_field = pass_field = ""
        for child in node.iter("input"):
            name = (child.attrs.get("name") or "").strip()
            if not name:
                continue
            input_type = (child.attrs.get("type") or "text").strip().lower()
            if input_type in ("submit", "button", "image", "reset", "file"):
                continue
            fields[name] = child.attrs.get("value") or ""
            lowered = name.lower()
            if input_type == "password" or any(word.lower() in lowered for word in PASS_FIELDS):
                pass_field = pass_field or name
            elif any(word.lower() in lowered for word in USER_FIELDS):
                user_field = user_field or name
        if not pass_field:
            continue
        action = (node.attrs.get("action") or base_url).strip()
        method = (node.attrs.get("method") or "post").strip().lower()
        forms.append(_Form(action=_absolute(base_url, action), method=method,
                           fields=fields, user_field=user_field, pass_field=pass_field))
    return forms


def _absolute(base: str, link: str) -> str:
    link = (link or "").strip()
    if not link:
        return base
    if link.startswith(("http://", "https://")):
        return link
    from urllib.parse import urljoin
    return urljoin(base, link)


def _schedule_links(html: str, base_url: str) -> list[str]:
    links: list[str] = []
    for match in re.finditer(r"<a\b[^>]*href\s*=\s*['\"]([^'\"]+)['\"][^>]*>(.*?)</a>",
                             html or "", re.I | re.S):
        href, label = match.group(1), re.sub(r"<[^>]+>", "", match.group(2))
        haystack = label + " " + href
        if any(word.lower() in haystack.lower() for word in SCHEDULE_WORDS):
            links.append(_absolute(base_url, href))
    return links


def web_login(profile: CampusProfile, dump: Path | None = None) -> CampusResult:
    """通用表单登录 → 找课表页 → 解析。失败时把页面 dump 出来方便排查。"""
    if not profile.username or not profile.password:
        raise CampusError("网页登录需要学号 / 账号和密码")
    login_url = profile.login_url.strip() or DEFAULT_LOGIN_URL
    session = _session()
    notes = ["登录页：{0}".format(login_url)]

    status, html, final = _request(session, login_url, timeout=profile.timeout)
    if status >= 400:
        raise CampusError("打开登录页失败（HTTP {0}）：{1}".format(status, final))

    forms = _forms_of(html, final)
    if not forms:
        _dump(html, dump)
        raise CampusError(
            "登录页里没找到带密码框的表单：{0}\n"
            "西湖的统一身份认证（idp.westlake.edu.cn）是 Shibboleth 欢迎页，"
            "登录要带 SAML/OAuth2 跳转，通用表单登录过不去。\n"
            "建议：装 westlake-survival 走「本机 westlake 命令」，"
            "或者在浏览器里登录后把课表页另存为 .html，用 --from-html 解析。".format(final)
        )
    # 优先"字段名像账号"的那个表单
    forms.sort(key=lambda form: (not form.user_field, len(form.fields)))
    form = forms[0]
    fields = dict(form.fields)
    fields[form.pass_field] = profile.password
    if form.user_field:
        fields[form.user_field] = profile.username
    notes.append("登录表单：{0}（{1} 个字段）".format(form.action, len(fields)))

    status, page, final = _request(session, form.action, data=fields,
                                   headers={"Referer": login_url}, timeout=profile.timeout)
    if status >= 400:
        _dump(page, dump)
        raise CampusError("提交登录表单失败（HTTP {0}）".format(status))

    if htmlgrade.looks_logged_out(page):
        _dump(page, dump)
        raise CampusError(
            "登录没成功（返回的还是登录页）。常见原因：密码错、需要验证码 / 短信二步验证、"
            "或者站点是 JS 登录。可以用 --dump 存下页面，或改用 --from-html 那条路。"
        )
    notes.append("登录后页面：{0}".format(final))

    candidates = [profile.schedule_url.strip()] if profile.schedule_url.strip() else []
    candidates += _schedule_links(page, final)
    if not candidates:
        candidates = [final]

    last_html = page
    last_url = final
    for url in candidates:
        status, text, where = _request(session, url, timeout=profile.timeout,
                                       headers={"Referer": final})
        if status >= 400:
            continue
        last_html, last_url = text, where
        payload = htmlgrade.parse_html(text)
        if payload.get("sessions"):
            notes.append("课表页：{0}".format(where))
            _dump(text, dump)
            payload.setdefault("warnings", []).extend(_payload_warnings(payload))
            return CampusResult(source="网页登录（{0}）".format(where), payload=payload,
                                notes=notes)

    _dump(last_html, dump)
    if htmlgrade.looks_logged_out(last_html):
        raise CampusError("能登录但课表页还是要求登录，可能是权限或地址不对：{0}".format(last_url))
    raise CampusError(
        "登录是成功的，但没从页面里解析出课表：{0}\n"
        "用 --dump 存下来看一眼，或者把那个页面「另存为」后用 --from-html 导入。".format(last_url)
    )


def _payload_warnings(payload: dict) -> list[str]:
    sessions = payload.get("sessions") or []
    missing = sum(1 for item in sessions if not item.get("location"))
    warnings = []
    if missing:
        warnings.append("{0} 条没有教室，可能是页面里没写".format(missing))
    return warnings


def _dump(html: str, dump: Path | None) -> None:
    if dump is None:
        return
    try:
        dump.parent.mkdir(parents=True, exist_ok=True)
        dump.write_text(html or "", encoding="utf-8")
    except OSError:
        pass


def fetch_from_html(profile: CampusProfile) -> CampusResult:
    path = Path(profile.html_file).expanduser()
    try:
        html = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise CampusError("读不到 {0}：{1}".format(path, exc)) from exc
    payload = htmlgrade.parse_html(html)
    payload.setdefault("warnings", []).extend(_payload_warnings(payload))
    if not payload.get("sessions"):
        raise CampusError(
            "这份网页里没解析出课表（{0}）。可能存的是登录页，或者课表是 JS 渲染的；"
            "在浏览器里打开课表页、确认能看到表格后再另存。".format(path.name)
        )
    return CampusResult(source="网页文件 {0}".format(path.name), payload=payload,
                        notes=["文件：{0}".format(path)])


def fetch(profile: CampusProfile | None = None, dump: Path | None = None) -> CampusResult:
    """按 profile.source 选路子；auto 时先看能不能用 westlake 命令。"""
    profile = profile or CampusProfile()
    source = (profile.source or "auto").lower()
    if source == "auto":
        if profile.html_file:
            source = "html"
        elif profile.ics_url or profile.ics_file:
            source = "ics"
        elif _survival_available() or find_survival_command(profile):
            source = "survival"
        elif profile.username and profile.password:
            source = "web"
        else:
            raise CampusError(
                "没有可用的抓取方式：\n"
                "· 装了 westlake-survival 会自动用它（推荐）\n"
                "· 或者给一个 ICS 地址（--ics）\n"
                "· 或者网页登录（--web --login-url ... --user ...）\n"
                "· 或者解析另存的网页（--from-html 文件.html）"
            )
    if source == "survival":
        return fetch_survival(profile)
    if source == "ics":
        return fetch_ics(profile)
    if source == "html":
        return fetch_from_html(profile)
    if source == "web":
        return web_login(profile, dump=dump)
    raise CampusError("不认识的来源：{0}".format(profile.source))


# ----------------------------------------------------------------------
# 入库
# ----------------------------------------------------------------------
def apply(service, result: CampusResult, origin: Path | str = "") -> object:
    """把抓到的结果写进课表库；ICS 走已有的 import_ics，其余走 apply_campus。"""
    if not result.ok:
        raise CampusError(result.summary())
    data_dir = Path(getattr(service, "data_dir", tempfile.gettempdir()))
    if result.payload.get("sessions"):
        return service.apply_campus(result.payload, origin=origin or "i西湖",
                                    label=result.source or "i西湖教务")
    path = Path(origin) if origin else (data_dir / "imports" / "campus.ics")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.ics_text, encoding="utf-8")
    return service.import_ics(path)


# ----------------------------------------------------------------------
# 体检
# ----------------------------------------------------------------------
def _survival_available() -> bool:
    """装没装 westlake_survival（只看能不能 import，不触发取数）。"""
    try:
        import westlake_survival  # noqa: F401
    except Exception:                       # noqa: BLE001
        return False
    return True


def _doctor_lines(command: str) -> list[str]:
    """把 ``westlake doctor --json`` 的结论翻成几行人话。"""
    try:
        code, out, err = _run([command, "doctor", "--json"], timeout=90)
    except CampusError as exc:
        return ["✗ westlake doctor 跑不起来：{0}".format(exc)]
    data = _json_from_output(out)
    if not isinstance(data, dict) or not data.get("checks"):
        message = ((err or out).strip().splitlines() or ["没有输出"])[-1]
        return ["✗ westlake doctor 没给出结构化结果（退出码 {0}）：{1}".format(code, message)]

    marks = {"ok": "✓", "warn": "!", "fail": "✗", "error": "✗"}
    lines: list[str] = []
    for check in data.get("checks") or []:
        if not isinstance(check, dict):
            continue
        name = str(check.get("name") or check.get("key") or "?")
        status = str(check.get("status") or "").lower()
        detail = str(check.get("detail") or "").strip()
        fix = str(check.get("fix") or "").strip()
        line = "{0} {1}：{2}".format(marks.get(status, "·"), name, detail)
        lines.append(line)
        if fix and status in ("warn", "fail", "error"):
            lines.append("    → " + fix)
    return lines


def check(profile: CampusProfile | None = None) -> list[str]:
    """体检：装没装、配没配账号、网络通不通、能不能解析。

    只做"能自己核对"的事，不承诺一定成功（校园网 / VPN 我这边替不了）。
    """
    profile = profile or CampusProfile()
    lines: list[str] = []

    if _survival_available():
        lines.append("✓ 装了 westlake_survival（优先用它的 Python API 取课表）")
    else:
        lines.append("· 没装 westlake_survival（pip install westlake-survival 后可用）")

    command = find_survival_command(profile)
    if command:
        lines.append("✓ 找到 westlake 命令：{0}".format(command))
        lines.extend(_doctor_lines(command))
    else:
        lines.append("· 没找到 westlake 命令（不影响 Python API；只是少了一条 CLI 退路）")

    # 只在用户真填了地址时才联网探测：默认值不主动去打，免得离线时卡住
    for url, label in ((profile.login_url, "登录页"), (profile.schedule_url, "课表页")):
        if not url:
            continue
        try:
            status, text, final = _request(_session(), url, timeout=15)
            lines.append("{0} {1} 可访问（HTTP {2}）：{3}".format(
                "✓" if status < 400 else "✗", label, status, final))
            if label == "登录页" and status < 400 and not _has_password_form(text):
                lines.append(
                    "  · 这个登录页里没有密码表单（西湖的 IdP 是 Shibboleth 欢迎页，"
                    "登录要带 SAML/OAuth2 跳转）——网页登录那条路走不通，"
                    "请用 westlake-survival，或者用「网页文件」把课表页另存后解析")
        except CampusError as exc:
            lines.append("✗ {0} 打不开：{1}".format(label, exc))

    if not profile.login_url:
        lines.append("· 没填登录页，跳过探测（西湖默认是 {0}，不用填也能用）".format(
            DEFAULT_LOGIN_URL))
    lines.append("· 提示：SIS / AMS 只在校园网或学校 VPN 内可达")
    return lines


# ----------------------------------------------------------------------
# 命令行
# ----------------------------------------------------------------------
def _print_payload(payload: dict) -> None:
    courses = payload.get("courses") or []
    sessions = payload.get("sessions") or []
    print("课程 {0} 门 / 课节 {1} 条".format(len(courses), len(sessions)))
    if payload.get("periods"):
        print("作息 {0} 节".format(len(payload["periods"])))
    for item in sessions[:12]:
        print("  · 周{0} 第{1}-{2}节 {3} {4} {5}".format(
            item.get("weekday"), item.get("start_period", item.get("start", "?")),
            item.get("end_period", item.get("end", "?")), item.get("course"),
            item.get("location", ""), item.get("weeks", "")))
    if len(sessions) > 12:
        print("  … 还有 {0} 条".format(len(sessions) - 12))
    for warning in payload.get("warnings") or []:
        print("  注意：" + str(warning))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 i西湖 / 教务系统抓课表")
    parser.add_argument("--source", default=None,
                        choices=["auto", "survival", "ics", "web", "html"])
    parser.add_argument("--command", default="", help="westlake 命令路径（默认自动找）")
    parser.add_argument("--ics", dest="ics_url", default="", help="ICS 地址")
    parser.add_argument("--ics-file", default="", help="本地 .ics 文件")
    parser.add_argument("--from-html", dest="html_file", default="", help="另存的课表网页")
    parser.add_argument("--web", action="store_true", help="网页登录（配合 --login-url/--user）")
    parser.add_argument("--login-url", default="", help="统一身份认证登录页")
    parser.add_argument("--schedule-url", default="", help="课表页地址（不给就在登录后的页面里找）")
    parser.add_argument("--user", default="", help="学号 / 账号")
    parser.add_argument("--password", default="", help="密码（不填则交互输入，不落盘）")
    parser.add_argument("--cookie", default="", help="手工 Cookie，例如从浏览器复制")
    parser.add_argument("--check", action="store_true", help="只体检，不抓取")
    parser.add_argument("--json", action="store_true", help="把 payload 打到 stdout")
    parser.add_argument("--apply", action="store_true", help="抓完直接写进课表库")
    parser.add_argument("--dump", default="", help="把抓到的页面存到这个文件")
    parser.add_argument("--data", default="", help="数据目录（默认本包 data/）")
    args = parser.parse_args(argv)

    profile = load_profile(Path(args.data) if args.data else None)
    profile.command = args.command or profile.command
    profile.ics_url = args.ics_url or profile.ics_url
    profile.ics_file = args.ics_file or profile.ics_file
    profile.html_file = args.html_file or profile.html_file
    profile.login_url = args.login_url or profile.login_url
    profile.schedule_url = args.schedule_url or profile.schedule_url
    profile.username = args.user or profile.username
    profile.cookie = args.cookie or profile.cookie
    if args.source:
        profile.source = args.source
    elif args.web:
        profile.source = "web"
    elif args.ics_url or args.ics_file:
        profile.source = "ics"
    elif args.html_file:
        profile.source = "html"

    if args.check:
        for line in check(profile):
            print(line)
        return 0

    if profile.source == "web" or (args.web and profile.username):
        if not profile.password:
            profile.password = args.password or getpass.getpass("统一身份认证密码（不回显）：")
    dump = Path(args.dump) if args.dump else None

    try:
        result = fetch(profile, dump=dump)
    except CampusError as exc:
        print("抓取失败：{0}".format(exc), file=sys.stderr)
        return 2

    for line in result.describe():
        print(line)
    if result.payload:
        _print_payload(result.payload)
    if args.json:
        if result.payload:
            print(json.dumps(result.payload, ensure_ascii=False, indent=2))
        else:
            print(json.dumps({"ics_bytes": len(result.ics_text)}, ensure_ascii=False))

    # 记住不敏感的部分，省得每次重填
    try:
        save_profile(profile, Path(args.data) if args.data else None)
    except OSError:
        pass

    if args.apply:
        from .service import TimetableService

        service = TimetableService(data_dir=Path(args.data) if args.data else None)
        applied = apply(service, result)
        print("已写入：{0}".format(getattr(applied, "summary", lambda: applied)()))
        return 0 if getattr(applied, "ok", True) else 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
