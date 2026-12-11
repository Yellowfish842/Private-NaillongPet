from __future__ import annotations

import re
from datetime import date, timedelta

MAX_WEEKS = 60
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

_TRANSLATE = str.maketrans(
    {
        "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
        "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
        "～": "~", "－": "-", "—": "-", "–": "-",
        "　": " ", "．": ".",
    }
)

_NORMALISE_EXTRA = (
    ("，", ","),
    ("、", ","),
    ("；", ","),
    (";", ","),
    ("至", "-"),
    ("到", "-"),
    ("第", ""),
    ("周", ""),
    ("[", "("),
    ("]", ")"),
    ("【", "("),
    ("】", ")"),
)


def normalise(text: str) -> str:
    out = str(text or "").translate(_TRANSLATE)
    for old, new in _NORMALISE_EXTRA:
        out = out.replace(old, new)
    return out.strip()


def parse_weeks(text: str, total: int = MAX_WEEKS) -> set[int]:
    total = max(1, int(total or MAX_WEEKS))
    raw = normalise(text)
    if not raw:
        return set(range(1, total + 1))

    parity = 0
    match = re.search(r"(单|双|odd|even)\s*\)?\s*$", raw)
    if match:
        parity = 1 if match.group(1) in ("单", "odd") else 2
        raw = raw[: match.start()]

    weeks: set[int] = set()
    for token in re.split(r"[,/\\\s]+", raw):
        token = token.strip().strip("()[]")
        if not token:
            continue
        span = re.fullmatch(r"(\d{1,2})\s*[-~]\s*(\d{1,2})", token)
        if span:
            start, end = int(span.group(1)), int(span.group(2))
            if start > end:
                start, end = end, start
            weeks.update(range(start, end + 1))
            continue
        single = re.fullmatch(r"(\d{1,2})", token)
        if single:
            weeks.add(int(single.group(1)))

    if parity == 1:
        weeks = {w for w in weeks if w % 2 == 1}
    elif parity == 2:
        weeks = {w for w in weeks if w % 2 == 0}

    return {w for w in weeks if 1 <= w <= total}


def format_weeks(weeks) -> str:
    values = sorted({int(w) for w in weeks or [] if int(w) > 0})
    if not values:
        return ""

    if len(values) >= 3:
        step = values[1] - values[0]
        if step == 2 and all(
            values[i + 1] - values[i] == 2 for i in range(len(values) - 1)
        ):
            suffix = "(单)" if values[0] % 2 else "(双)"
            return f"{values[0]}-{values[-1]}周{suffix}"

    parts: list[str] = []
    start = prev = values[0]
    for value in values[1:]:
        if value == prev + 1:
            prev = value
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = value
    parts.append(str(start) if start == prev else f"{start}-{prev}")

    return ",".join(parts) + "周"


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_of(term_start: date | None, day: date) -> int:
    if term_start is None:
        return 1
    return (day - monday_of(term_start)).days // 7 + 1


def week_dates(term_start: date | None, week: int) -> list[date]:
    base = monday_of(term_start) if term_start else monday_of(date.today())
    monday = base + timedelta(days=7 * (int(week) - 1))
    return [monday + timedelta(days=i) for i in range(7)]


def week_label(term_start: date | None, week: int) -> str:
    days = week_dates(term_start, week)
    first, last = days[0], days[6]
    if first.year != last.year:
        return f"{first.year}.{first.month:02d}.{first.day:02d} ~ {last.year}.{last.month:02d}.{last.day:02d}"
    return f"{first.month:02d}-{first.day:02d} ~ {last.month:02d}-{last.day:02d}"


def weekday_name(index: int) -> str:
    index = int(index or 1)
    index = min(7, max(1, index))
    return WEEKDAYS[index - 1]


def day_label(day: date) -> str:
    return f"{weekday_name(day.isoweekday())} {day.month:02d}-{day.day:02d}"


def backup_stamp() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d-%H%M%S")
