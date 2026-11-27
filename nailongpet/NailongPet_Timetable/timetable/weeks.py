"""周次与日期：所有"第几周、这一周是哪几天"的算法都收在这里。

真实数据里的周次是一段文本（``1-16周``、``1-8,10-16``、``1-16周(单)``），
而界面和查询需要整数集合，所以这里只做两件事：解析、格式化。纯标准库，
不 import Qt，也不碰数据库 —— 这样测试可以完全跑在无界面环境里。
"""
from __future__ import annotations

import re
from datetime import date, timedelta

MAX_WEEKS = 60
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

# 全角数字、全角横线在教务系统导出里非常常见，先统一成半角。
_TRANSLATE = str.maketrans(
    {
        "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
        "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
        "～": "~", "－": "-", "—": "-", "–": "-", "－": "-",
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
    """把一段周次文本收拾成方便切分的样子（全角转半角、去掉"第/周"等噪音）。"""
    out = str(text or "").translate(_TRANSLATE)
    for old, new in _NORMALISE_EXTRA:
        out = out.replace(old, new)
    return out.strip()


def parse_weeks(text: str, total: int = MAX_WEEKS) -> set[int]:
    """把周次文本解析成整数集合。

    支持的写法（可以混着写）：

    ==================  ==========================================
    ``1-16``            第 1 到 16 周
    ``1-8,10-16``       中间第 9 周不上
    ``1-16(单)``        只上单周；``双`` / ``odd`` / ``even`` 同理
    ``3`` ``第3周``     单周
    ``1-16 周``         带单位
    ``（空）``          视为每周都上（返回 1..total）
    ==================  ==========================================

    越界的周会被裁掉；完全解析不出东西时返回空集合（调用方按"无课"处理，
    而不是悄悄当成每周都上 —— 那样会让一条坏数据污染整张表）。
    """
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
    """把周次集合写回紧凑文本，尽量还原成老师习惯的写法。"""
    values = sorted({int(w) for w in weeks or [] if int(w) > 0})
    if not values:
        return ""

    # 整段等差数列且步长为 2 → 用"单/双"表示，比 1,3,5... 好读得多。
    if len(values) >= 3:
        step = values[1] - values[0]
        if step == 2 and all(
            values[i + 1] - values[i] == 2 for i in range(len(values) - 1)
        ):
            suffix = "(单)" if values[0] % 2 else "(双)"
            return "{0}-{1}周{2}".format(values[0], values[-1], suffix)

    parts: list[str] = []
    start = prev = values[0]
    for value in values[1:]:
        if value == prev + 1:
            prev = value
            continue
        parts.append(str(start) if start == prev else "{0}-{1}".format(start, prev))
        start = prev = value
    parts.append(str(start) if start == prev else "{0}-{1}".format(start, prev))

    return ",".join(parts) + "周"


def monday_of(day: date) -> date:
    """这一周的周一。"""
    return day - timedelta(days=day.weekday())


def week_of(term_start: date | None, day: date) -> int:
    """``day`` 是学期第几周（第 1 周从 ``term_start`` 所在周的周一开始）。"""
    if term_start is None:
        return 1
    return (day - monday_of(term_start)).days // 7 + 1


def week_dates(term_start: date | None, week: int) -> list[date]:
    """第 ``week`` 周的七个日期（周一 → 周日）。没有开学日期时退回本周。"""
    base = monday_of(term_start) if term_start else monday_of(date.today())
    monday = base + timedelta(days=7 * (int(week) - 1))
    return [monday + timedelta(days=i) for i in range(7)]


def week_label(term_start: date | None, week: int) -> str:
    """``11-16 ~ 11-22`` 这种给人看的日期范围。"""
    days = week_dates(term_start, week)
    first, last = days[0], days[6]
    if first.year != last.year:
        return "{0}.{1:02d}.{2:02d} ~ {3}.{4:02d}.{5:02d}".format(
            first.year, first.month, first.day, last.year, last.month, last.day
        )
    return "{0:02d}-{1:02d} ~ {2:02d}-{3:02d}".format(
        first.month, first.day, last.month, last.day
    )


_WEEKDAY_ALIASES = {
    "周一": 1, "星期一": 1, "礼拜一": 1, "一": 1, "mon": 1, "monday": 1, "1": 1,
    "周二": 2, "星期二": 2, "礼拜二": 2, "二": 2, "tue": 2, "tuesday": 2, "2": 2,
    "周三": 3, "星期三": 3, "礼拜三": 3, "三": 3, "wed": 3, "wednesday": 3, "3": 3,
    "周四": 4, "星期四": 4, "礼拜四": 4, "四": 4, "thu": 4, "thursday": 4, "4": 4,
    "周五": 5, "星期五": 5, "礼拜五": 5, "五": 5, "fri": 5, "friday": 5, "5": 5,
    "周六": 6, "星期六": 6, "礼拜六": 6, "六": 6, "sat": 6, "saturday": 6, "6": 6,
    "周日": 7, "周天": 7, "星期日": 7, "星期天": 7, "礼拜日": 7, "日": 7, "天": 7,
    "sun": 7, "sunday": 7, "7": 7,
}


def parse_weekday(value) -> int | None:
    """``周三`` / ``星期三`` / ``WED`` / ``3`` → 3；认不出来返回 None。"""
    if isinstance(value, int):
        return value if 1 <= value <= 7 else None
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        number = int(text)
        return number if 1 <= number <= 7 else None
    lowered = text.lower()
    return _WEEKDAY_ALIASES.get(lowered) or _WEEKDAY_ALIASES.get(text)


def weekday_name(index: int) -> str:
    """1=周一 … 7=周日（越界夹紧，绝不抛 IndexError）。"""
    index = int(index or 1)
    index = min(7, max(1, index))
    return WEEKDAYS[index - 1]


def day_label(day: date) -> str:
    """``周四 11-20``。"""
    return "{0} {1:02d}-{2:02d}".format(weekday_name(day.isoweekday()), day.month, day.day)


def backup_stamp() -> str:
    """备份文件名用的时间戳（本地时间，秒级）。"""
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d-%H%M%S")
