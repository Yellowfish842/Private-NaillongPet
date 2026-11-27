"""数据模型：学期、课程、课节、课表快照。

这一层不依赖 Qt、不依赖数据库，只回答"这节课在哪一周、哪一天、几点上下课"。
面板把 ``Board`` 当只读快照用，所有写操作走 ``service``。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from . import weeks as wk

WEEKDAYS = wk.WEEKDAYS

# 默认作息：12 节，上午 4 节、下午 4 节、晚上 4 节。
# 可以在 data/settings.json 里整段替换成自己学校的作息。
DEFAULT_PERIODS: list[tuple[str, str]] = [
    ("08:00", "08:45"),
    ("08:55", "09:40"),
    ("10:00", "10:45"),
    ("10:55", "11:40"),
    ("14:00", "14:45"),
    ("14:55", "15:40"),
    ("16:00", "16:45"),
    ("16:55", "17:40"),
    ("19:00", "19:45"),
    ("19:55", "20:40"),
    ("20:50", "21:35"),
    ("21:40", "22:25"),
]

# (名字, 主色, 浅色底) —— 颜色只存名字，换配色时不用改数据库。
COLOR_PALETTE: list[tuple[str, str, str]] = [
    ("奶黄", "#c8901a", "#fff2cc"),
    ("蜜桃", "#d9704f", "#ffe4d8"),
    ("薄荷", "#2f8f6d", "#dcf2e7"),
    ("天空", "#3f7cb8", "#ddeafa"),
    ("丁香", "#7a5fae", "#ebe3fa"),
    ("珊瑚", "#c34f7f", "#ffe1ec"),
    ("苔绿", "#6f8f3a", "#eef5da"),
    ("焦糖", "#946234", "#f5e7d6"),
    ("青瓷", "#348b93", "#dcf0f1"),
    ("砖红", "#a84d38", "#fbe0d7"),
    ("灰蓝", "#5a7184", "#e6edf2"),
    ("藕粉", "#b06a8a", "#f7e4ec"),
]

DEFAULT_COLOR = COLOR_PALETTE[0][0]


def palette_entry(name: str | None) -> tuple[str, str, str]:
    """按名字取配色；名字丢了（老数据 / 手写 JSON）就退回第一个。"""
    text = str(name or "").strip()
    for entry in COLOR_PALETTE:
        if entry[0] == text:
            return entry
    return COLOR_PALETTE[0]


def parse_hhmm(text: str, fallback: time) -> time:
    """``08:00`` → ``time(8, 0)``；坏数据退回 fallback，不抛异常。"""
    try:
        hour, minute = str(text).strip().split(":")[:2]
        return time(int(hour), int(minute))
    except (ValueError, TypeError):
        return fallback


@dataclass
class Term:
    name: str = ""
    start: date | None = None
    weeks: int = 20

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "start": self.start.isoformat() if self.start else "",
            "weeks": int(self.weeks or 20),
        }

    @classmethod
    def from_dict(cls, data) -> "Term":
        data = data or {}
        start = None
        raw = str(data.get("start") or "").strip()
        if raw:
            try:
                start = date.fromisoformat(raw)
            except ValueError:
                start = None
        try:
            total = int(data.get("weeks") or 20)
        except (TypeError, ValueError):
            total = 20
        return cls(name=str(data.get("name") or ""), start=start, weeks=max(1, min(60, total)))


@dataclass
class Course:
    id: int | None = None
    name: str = ""
    code: str = ""
    teacher: str = ""
    color: str = ""
    credit: float = 0.0
    note: str = ""
    source: str = "local"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "code": self.code,
            "teacher": self.teacher,
            "color": self.color or DEFAULT_COLOR,
            "credit": float(self.credit or 0.0),
            "note": self.note,
            "source": self.source,
        }

    @classmethod
    def from_row(cls, row) -> "Course":
        data = dict(row)
        return cls(
            id=data.get("id"),
            name=str(data.get("name") or ""),
            code=str(data.get("code") or ""),
            teacher=str(data.get("teacher") or ""),
            color=str(data.get("color") or ""),
            credit=float(data.get("credit") or 0.0),
            note=str(data.get("note") or ""),
            source=str(data.get("source") or "local"),
        )


@dataclass
class Session:
    """一次"每周固定的课"。

    ``weeks`` 存文本（``1-16`` / ``1-8,10-16`` / ``1-16周(单)``），空文本 = 每周都上。
    """

    id: int | None = None
    course_id: int | None = None
    weekday: int = 1
    start_period: int = 1
    end_period: int = 1
    weeks: str = ""
    location: str = ""
    teacher: str = ""
    note: str = ""
    source: str = "local"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "course_id": self.course_id,
            "weekday": int(self.weekday),
            "start_period": int(self.start_period),
            "end_period": int(self.end_period),
            "weeks": self.weeks,
            "location": self.location,
            "teacher": self.teacher,
            "note": self.note,
            "source": self.source,
        }

    @classmethod
    def from_row(cls, row) -> "Session":
        data = dict(row)
        return cls(
            id=data.get("id"),
            course_id=data.get("course_id"),
            weekday=int(data.get("weekday") or 1),
            start_period=int(data.get("start_period") or 1),
            end_period=int(data.get("end_period") or 1),
            weeks=str(data.get("weeks") or ""),
            location=str(data.get("location") or ""),
            teacher=str(data.get("teacher") or ""),
            note=str(data.get("note") or ""),
            source=str(data.get("source") or "local"),
        )


@dataclass
class Board:
    """一屏课表需要的全部东西：学期 + 课程 + 课节 + 作息 + 数据来源。"""

    term: Term = field(default_factory=Term)
    courses: list[Course] = field(default_factory=list)
    sessions: list[Session] = field(default_factory=list)
    periods: list[tuple[str, str]] = field(default_factory=lambda: list(DEFAULT_PERIODS))
    source: str = "local"
    source_label: str = "本地数据库"
    source_detail: str = ""
    warnings: list[str] = field(default_factory=list)
    demo: bool = False
    generated_at: datetime = field(default_factory=datetime.now)

    # ---------- 基本查询 ----------
    def course_map(self) -> dict[int, Course]:
        return {c.id: c for c in self.courses if c.id is not None}

    def course_of(self, session: Session) -> Course | None:
        return self.course_map().get(session.course_id)

    def course_name(self, session: Session) -> str:
        course = self.course_of(session)
        return course.name if course else (session.note or "未命名课程")

    def colors_of(self, session: Session) -> tuple[str, str, str]:
        course = self.course_of(session)
        return palette_entry(course.color if course else None)

    def period_count(self) -> int:
        return max(1, len(self.periods))

    def period_start(self, index: int) -> str:
        index = min(max(1, int(index)), self.period_count())
        return self.periods[index - 1][0]

    def period_end(self, index: int) -> str:
        index = min(max(1, int(index)), self.period_count())
        return self.periods[index - 1][1]

    def period_text(self, session: Session) -> str:
        """``08:00-09:40``（跨节时给首尾）。"""
        return "{0}-{1}".format(
            self.period_start(session.start_period), self.period_end(session.end_period)
        )

    def period_label(self, session: Session) -> str:
        if session.start_period == session.end_period:
            return "第 {0} 节".format(session.start_period)
        return "第 {0}-{1} 节".format(session.start_period, session.end_period)

    def week_set(self, session: Session) -> set[int]:
        return wk.parse_weeks(session.weeks, self.term.weeks)

    def weeks_text(self, session: Session) -> str:
        text = wk.format_weeks(self.week_set(session))
        return text or "全学期"

    # ---------- 周 / 日 ----------
    def total_weeks(self) -> int:
        return max(1, int(self.term.weeks or 20))

    def current_week(self, day: date | None = None) -> int:
        day = day or date.today()
        week = wk.week_of(self.term.start, day)
        return min(self.total_weeks(), max(1, week))

    def week_dates(self, week: int) -> list[date]:
        return wk.week_dates(self.term.start, week)

    def week_label(self, week: int) -> str:
        return wk.week_label(self.term.start, week)

    def sessions_of_week(self, week: int) -> list[Session]:
        """这一周真正要上的课（已按周次过滤），按星期和节次排序。"""
        result = [
            s for s in self.sessions
            if int(week) in self.week_set(s)
        ]
        result.sort(key=lambda s: (s.weekday, s.start_period, s.end_period))
        return result

    def day_map(self, week: int) -> dict[int, list[Session]]:
        mapping: dict[int, list[Session]] = {i: [] for i in range(1, 8)}
        for session in self.sessions_of_week(week):
            mapping.setdefault(session.weekday, []).append(session)
        for items in mapping.values():
            items.sort(key=lambda s: (s.start_period, s.end_period))
        return mapping

    def sessions_of_day(self, day: date | None = None) -> list[Session]:
        day = day or date.today()
        week = self.current_week(day)
        weekday = day.isoweekday()
        return [
            s for s in self.sessions_of_week(week) if s.weekday == weekday
        ]

    def next_class(self, now: datetime | None = None) -> tuple[Session, datetime] | None:
        """从现在起最近的一节课（今天剩下的、或未来 14 天内的）。"""
        now = now or datetime.now()
        today = now.date()
        for offset in range(0, 15):
            day = today + timedelta(days=offset)
            week = wk.week_of(self.term.start, day) if self.term.start else self.current_week(today)
            if week < 1 or week > self.total_weeks():
                continue
            for session in self.sessions_of_week(week):
                if session.weekday != day.isoweekday():
                    continue
                start_text = self.period_start(session.start_period)
                start_dt = datetime.combine(day, parse_hhmm(start_text, time(8, 0)))
                if start_dt > now:
                    return session, start_dt
        return None

    def stats(self, week: int | None = None) -> dict:
        sessions = self.sessions_of_week(week) if week else list(self.sessions)
        courses = {s.course_id for s in sessions}
        periods = sum(max(0, s.end_period - s.start_period + 1) for s in sessions)
        return {
            "sessions": len(sessions),
            "courses": len(courses),
            "periods": periods,
            "hours": round(periods * 0.75, 1),
        }

    def empty_reason(self) -> str:
        if not self.sessions:
            return "还没有任何课节"
        if not self.courses:
            return "有课节但找不到课程信息"
        return ""

    def as_dict(self) -> dict:
        return {
            "term": self.term.as_dict(),
            "courses": [c.as_dict() for c in self.courses],
            "sessions": [s.as_dict() for s in self.sessions],
            "periods": [list(p) for p in self.periods],
            "source": self.source,
            "source_label": self.source_label,
            "source_detail": self.source_detail,
            "demo": self.demo,
            "warnings": list(self.warnings),
        }
