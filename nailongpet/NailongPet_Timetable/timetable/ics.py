"""最小可用的 iCalendar (.ics) 读取器 —— 只做课表需要的那部分。

支持：``VEVENT`` / ``DTSTART`` / ``DTEND`` / ``SUMMARY`` / ``LOCATION`` /
``DESCRIPTION`` / ``RRULE=FREQ=WEEKLY``（``INTERVAL`` / ``COUNT`` / ``UNTIL`` /
``BYDAY``）/ ``EXDATE`` / 折行续行 / 全角文本。

不支持（遇到就跳过，不报错）：时区数据库、``RDATE``、非 ``WEEKLY`` 的重复规则、
``VALARM``。真实课程表导出用不到这些。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

WEEKDAY_CODES = {"MO": 1, "TU": 2, "WE": 3, "TH": 4, "FR": 5, "SA": 6, "SU": 7}

MAX_OCCURRENCES = 400     # 单个事件最多展开多少条，防止坏 RRULE 把内存吃光
MAX_LOOKAHEAD_WEEKS = 300


@dataclass
class Event:
    uid: str = ""
    summary: str = ""
    location: str = ""
    description: str = ""
    start: datetime | None = None
    end: datetime | None = None
    all_day: bool = False

    def duration(self) -> timedelta:
        if self.start and self.end:
            return self.end - self.start
        return timedelta(hours=1)


@dataclass
class _RawEvent:
    event: Event = field(default_factory=Event)
    rrule: dict = field(default_factory=dict)
    exdates: set[datetime] = field(default_factory=set)


def unfold(text: str) -> list[str]:
    """RFC 5545 的折行：以空格/制表符开头的行是上一行的续行。"""
    lines: list[str] = []
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def parse_property(line: str):
    """``SUMMARY;LANGUAGE=zh:高等数学`` → ``("SUMMARY", {"LANGUAGE": "zh"}, "高等数学")``。"""
    if ":" not in line:
        return None
    head, value = line.split(":", 1)
    pieces = head.split(";")
    name = pieces[0].strip().upper()
    params: dict[str, str] = {}
    for piece in pieces[1:]:
        if "=" in piece:
            key, raw = piece.split("=", 1)
            params[key.strip().upper()] = raw.strip().strip('"')
    return name, params, value


def unescape(value: str) -> str:
    text = str(value or "")
    text = text.replace("\\N", "\n").replace("\\n", "\n")
    text = text.replace("\\,", ",").replace("\\;", ";")
    text = text.replace("\\\\", "\\")
    return text.strip()


def _parse_datetime(value: str, params: dict) -> tuple[datetime | None, bool]:
    """返回 (本地朴素时间, 是否全天)。解析不了就返回 (None, False)。"""
    text = str(value or "").strip()
    if not text:
        return None, False

    try:
        if text.endswith("Z"):
            utc = datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return utc.astimezone().replace(tzinfo=None), False
        if params.get("VALUE", "").upper() == "DATE" or "T" not in text:
            day = datetime.strptime(text[:8], "%Y%m%d")
            return day, True
        for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M"):
            try:
                return datetime.strptime(text, fmt), False
            except ValueError:
                continue
    except ValueError:
        return None, False
    return None, False


def _parse_until(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        try:
            utc = datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return utc.astimezone().replace(tzinfo=None)
        except ValueError:
            return None
    try:
        if "T" in text:
            return datetime.strptime(text, "%Y%m%dT%H%M%S")
        day = datetime.strptime(text[:8], "%Y%m%d")
        return day + timedelta(days=1) - timedelta(seconds=1)   # 全天按当天结束
    except ValueError:
        return None


def _parse_rrule(value: str) -> dict:
    rule: dict[str, str] = {}
    for piece in str(value or "").split(";"):
        if "=" in piece:
            key, raw = piece.split("=", 1)
            rule[key.strip().upper()] = raw.strip().upper()
    return rule


def parse_text(text: str) -> list[Event]:
    """解析整段 ICS 文本，展开重复规则，按时间排序。"""
    raws: list[_RawEvent] = []
    current: _RawEvent | None = None
    in_event = False

    for line in unfold(text):
        stripped = line.strip()
        if not stripped:
            continue
        upper = stripped.upper()
        if upper == "BEGIN:VEVENT":
            current = _RawEvent()
            in_event = True
            continue
        if upper == "END:VEVENT":
            if current is not None and current.event.start is not None:
                raws.append(current)
            current = None
            in_event = False
            continue
        if not in_event or current is None:
            continue

        parsed = parse_property(stripped)
        if parsed is None:
            continue
        name, params, value = parsed

        if name == "UID":
            current.event.uid = value.strip()
        elif name == "SUMMARY":
            current.event.summary = unescape(value)
        elif name == "LOCATION":
            current.event.location = unescape(value)
        elif name == "DESCRIPTION":
            current.event.description = unescape(value)
        elif name == "DTSTART":
            moment, all_day = _parse_datetime(value, params)
            if moment is not None:
                current.event.start = moment
                current.event.all_day = all_day
        elif name == "DTEND":
            moment, _all_day = _parse_datetime(value, params)
            if moment is not None:
                current.event.end = moment
        elif name == "DURATION":
            match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?", value.strip().upper())
            if match and current.event.start:
                days = int(match.group(1) or 0)
                hours = int(match.group(2) or 0)
                minutes = int(match.group(3) or 0)
                current.event.end = current.event.start + timedelta(
                    days=days, hours=hours, minutes=minutes
                )
        elif name == "RRULE":
            current.rrule = _parse_rrule(value)
        elif name == "EXDATE":
            for chunk in str(value).split(","):
                moment, _all_day = _parse_datetime(chunk.strip(), params)
                if moment is not None:
                    current.exdates.add(moment)

    events: list[Event] = []
    for raw in raws:
        events.extend(_expand(raw))
    events.sort(key=lambda e: (e.start or datetime.max, e.summary))
    return events


def _expand(raw: _RawEvent) -> list[Event]:
    """把一条 VEVENT 展开成具体发生的若干次。"""
    base = raw.event
    if base.start is None:
        return []

    rule = raw.rrule
    if not rule or rule.get("FREQ") != "WEEKLY":
        end = base.end or (base.start + timedelta(minutes=45))
        return [Event(base.uid, base.summary, base.location, base.description,
                      base.start, end, base.all_day)]

    interval = 1
    try:
        interval = max(1, int(rule.get("INTERVAL", "1")))
    except ValueError:
        interval = 1

    count = None
    if "COUNT" in rule:
        try:
            count = max(1, int(rule["COUNT"]))
        except ValueError:
            count = None
    until = _parse_until(rule.get("UNTIL"))

    byday: list[int] = []
    for token in re.split(r"[,\s]+", rule.get("BYDAY", "")):
        token = token.strip().lstrip("+-").strip()
        if token[-2:] in WEEKDAY_CODES:
            byday.append(WEEKDAY_CODES[token[-2:]])
    if not byday:
        byday = [base.start.isoweekday()]

    duration = base.duration()
    start_time = base.start.time()
    first_day = base.start.date()
    first_monday = first_day - timedelta(days=first_day.weekday())

    out: list[Event] = []
    week_index = 0
    while week_index <= MAX_LOOKAHEAD_WEEKS and len(out) < MAX_OCCURRENCES:
        monday = first_monday + timedelta(days=7 * week_index * interval)
        if until is not None and datetime.combine(monday, time.min) > until:
            break
        for weekday in sorted(set(byday)):
            day = monday + timedelta(days=weekday - 1)
            if day < first_day:
                continue
            moment = datetime.combine(day, start_time)
            if until is not None and moment > until:
                continue
            if moment in raw.exdates:
                continue
            out.append(Event(base.uid, base.summary, base.location, base.description,
                             moment, moment + duration, base.all_day))
            if count is not None and len(out) >= count:
                break
        week_index += 1
        if count is not None and len(out) >= count:
            break

    return out


def read(path: Path) -> list[Event]:
    """读一个 .ics 文件。编码先试 UTF-8（Excel/教务系统常见），再退回 GBK。"""
    text = ""
    for encoding in ("utf-8-sig", "gb18030", "latin-1"):
        try:
            text = Path(path).read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            return []
    return parse_text(text)


def first_date(events: list[Event]) -> date | None:
    for event in events:
        if event.start is not None:
            return event.start.date()
    return None


def in_window(events: list[Event], start: date, end: date) -> list[Event]:
    """只要落在 [start, end] 里的那些次。"""
    return [
        event for event in events
        if event.start is not None and start <= event.start.date() <= end
    ]
