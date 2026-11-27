"""核心数据层测试：周次解析、ICS、SQLite。

不 import Qt，不需要显示器，``python -m unittest`` 就能跑。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from timetable import ics, weeks as wk          # noqa: E402
from timetable.model import Course, Session, parse_hhmm  # noqa: E402
from timetable.store import Store               # noqa: E402


class WeeksTest(unittest.TestCase):
    def test_range(self):
        self.assertEqual(wk.parse_weeks("1-16"), set(range(1, 17)))

    def test_gap(self):
        expected = set(range(1, 9)) | set(range(10, 17))
        self.assertEqual(wk.parse_weeks("1-8,10-16"), expected)

    def test_odd_even(self):
        self.assertEqual(wk.parse_weeks("1-16周(单)"), {1, 3, 5, 7, 9, 11, 13, 15})
        self.assertEqual(wk.parse_weeks("2-16双"), {2, 4, 6, 8, 10, 12, 14, 16})
        self.assertEqual(wk.parse_weeks("1-16周( 双 )"), {2, 4, 6, 8, 10, 12, 14, 16})

    def test_chinese_and_full_width(self):
        self.assertEqual(wk.parse_weeks("第3周"), {3})
        self.assertEqual(wk.parse_weeks("１－４"), {1, 2, 3, 4})
        self.assertEqual(wk.parse_weeks("1到4"), {1, 2, 3, 4})
        self.assertEqual(wk.parse_weeks("1-4、6"), {1, 2, 3, 4, 6})

    def test_empty_means_every_week(self):
        self.assertEqual(wk.parse_weeks("", 18), set(range(1, 19)))
        self.assertEqual(wk.parse_weeks("   ", 4), {1, 2, 3, 4})

    def test_junk_is_empty_not_everything(self):
        self.assertEqual(wk.parse_weeks("随便写点"), set())
        self.assertEqual(wk.parse_weeks("99-120", 18), set())

    def test_format_roundtrip(self):
        self.assertEqual(wk.format_weeks(set(range(1, 17))), "1-16周")
        self.assertEqual(wk.format_weeks({1, 3, 5, 7}), "1-7周(单)")
        self.assertEqual(wk.format_weeks({1, 2, 3, 5, 6}), "1-3,5-6周")
        self.assertEqual(wk.format_weeks(set()), "")
        for text in ("1-16", "1-8,10-16", "1-16周(双)"):
            self.assertEqual(wk.format_weeks(wk.parse_weeks(text)),
                             wk.format_weeks(wk.parse_weeks(wk.format_weeks(wk.parse_weeks(text)))))

    def test_dates(self):
        start = date(2026, 9, 7)   # 周一
        self.assertEqual(wk.monday_of(date(2026, 9, 10)), start)
        self.assertEqual(wk.week_of(start, date(2026, 9, 7)), 1)
        self.assertEqual(wk.week_of(start, date(2026, 9, 13)), 1)
        self.assertEqual(wk.week_of(start, date(2026, 9, 14)), 2)
        self.assertEqual(wk.week_dates(start, 2)[0], date(2026, 9, 14))
        self.assertEqual(len(wk.week_dates(start, 2)), 7)
        self.assertEqual(wk.week_label(start, 1), "09-07 ~ 09-13")
        self.assertEqual(wk.weekday_name(9), "周日")
        self.assertEqual(wk.parse_weekday("周三"), 3)
        self.assertEqual(wk.parse_weekday("SUN"), 7)
        self.assertIsNone(wk.parse_weekday("周八"))

    def test_parse_time(self):
        self.assertEqual(parse_hhmm("08:05", datetime.min.time()).hour, 8)
        self.assertEqual(parse_hhmm("坏的", datetime.min.time()), datetime.min.time())


ICS_SAMPLE = """BEGIN:VCALENDAR
VERSION:2.0
X-WR-TIMEZONE:Asia/Shanghai
BEGIN:VEVENT
UID:math-1
SUMMARY:高等数学
LOCATION:A201
DESCRIPTION:第 1-16 周
DTSTART:20260907T080000
DTEND:20260907T094000
RRULE:FREQ=WEEKLY;INTERVAL=1;COUNT=4;BYDAY=MO
END:VEVENT
BEGIN:VEVENT
UID:holiday
SUMMARY:国庆假期
DTSTART;VALUE=DATE:20261001
DTEND;VALUE=DATE:20261002
END:VEVENT
BEGIN:VEVENT
UID:lab-1
SUMMARY:大学物理实验
DTSTART:20260909T140000
DTEND:20260909T154000
RRULE:FREQ=WEEKLY;UNTIL=20260930T235959Z
EXDATE:20260916T140000
END:VEVENT
BEGIN:VEVENT
UID:folded
SUMMARY:很长的课程名字
 会折行
DTSTART:20260910T100000
DTEND:20260910T114000
END:VEVENT
END:VCALENDAR
"""


class IcsTest(unittest.TestCase):
    def setUp(self):
        self.events = ics.parse_text(ICS_SAMPLE)

    def test_weekly_expansion(self):
        math = [e for e in self.events if e.summary == "高等数学"]
        self.assertEqual(len(math), 4)
        self.assertEqual([e.start.date() for e in math],
                         [date(2026, 9, 7), date(2026, 9, 14), date(2026, 9, 21), date(2026, 9, 28)])
        self.assertEqual(math[0].location, "A201")
        self.assertEqual(math[0].end - math[0].start, math[0].duration())

    def test_until_and_exdate(self):
        lab = [e for e in self.events if e.summary == "大学物理实验"]
        dates = [e.start for e in lab]
        self.assertNotIn(datetime(2026, 9, 16, 14, 0), dates)   # EXDATE 排掉
        self.assertTrue(all(d <= datetime(2026, 9, 30, 23, 59, 59) for d in dates))
        self.assertGreaterEqual(len(lab), 3)

    def test_all_day_flagged(self):
        holiday = next(e for e in self.events if e.summary == "国庆假期")
        self.assertTrue(holiday.all_day)
        self.assertEqual(holiday.start.date(), date(2026, 10, 1))

    def test_folded_line(self):
        folded = next(e for e in self.events if e.start == datetime(2026, 9, 10, 10, 0))
        self.assertIn("会折行", folded.summary)

    def test_read_from_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "课表.ics"
            path.write_text(ICS_SAMPLE, encoding="utf-8")
            self.assertEqual(len(ics.read(path)), len(self.events))

    def test_broken_file_is_empty(self):
        self.assertEqual(ics.parse_text("这不是 ICS"), [])
        self.assertEqual(ics.parse_text(""), [])


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.folder.name) / "timetable.db")

    def tearDown(self):
        self.folder.cleanup()

    def test_empty(self):
        self.assertTrue(self.store.is_empty())
        self.assertEqual(self.store.counts(), (0, 0))
        self.assertGreaterEqual(self.store.revision(), 1)

    def test_crud_and_revision(self):
        revision = self.store.revision()
        course_id = self.store.add_course({"name": "高等数学", "teacher": "王", "color": "奶黄"})
        self.assertGreater(self.store.revision(), revision)
        session_id = self.store.add_session({
            "course_id": course_id, "weekday": 1, "start_period": 1, "end_period": 2,
            "weeks": "1-16", "location": "A201",
        })
        self.assertEqual(self.store.counts(), (1, 1))
        course = self.store.courses()[0]
        self.assertEqual(course.name, "高等数学")
        session = self.store.sessions()[0]
        self.assertEqual((session.weekday, session.start_period, session.end_period), (1, 1, 2))

        self.store.update_session(session_id, {"course_id": course_id, "weekday": 3,
                                               "start_period": 5, "end_period": 6,
                                               "weeks": "1-8", "location": "B1"})
        self.assertEqual(self.store.sessions()[0].weekday, 3)
        self.assertEqual(self.store.sessions()[0].weeks, "1-8")

        self.assertTrue(self.store.delete_session(session_id))
        self.assertFalse(self.store.delete_session(session_id))
        self.assertEqual(self.store.counts(), (1, 0))

    def test_cascade_delete_course(self):
        course_id = self.store.add_course({"name": "线性代数"})
        self.store.add_session({"course_id": course_id, "weekday": 2, "start_period": 1})
        self.store.add_session({"course_id": course_id, "weekday": 4, "start_period": 3})
        removed = self.store.delete_course(course_id)
        self.assertEqual(removed, 2)
        self.assertEqual(self.store.counts(), (0, 0))

    def test_replace_all_remaps_ids(self):
        courses = [Course(id=7, name="甲"), Course(id=8, name="乙")]
        sessions = [
            Session(course_id=7, weekday=1, start_period=1, end_period=2),
            Session(course_id=8, weekday=2, start_period=3, end_period=4),
        ]
        written = self.store.replace_all(courses, sessions, "json")
        self.assertEqual(written, (2, 2))
        rows = self.store.sessions()
        names = {row.course_id: name for row in rows
                 for name in [next(c.name for c in self.store.courses() if c.id == row.course_id)]}
        self.assertEqual(set(names.values()), {"甲", "乙"})

    def test_session_normalisation(self):
        course_id = self.store.add_course({"name": "体育"})
        session_id = self.store.add_session({
            "course_id": course_id, "weekday": 9, "start_period": 6, "end_period": 4,
        })
        session = next(s for s in self.store.sessions() if s.id == session_id)
        self.assertEqual(session.weekday, 7)          # 夹到 1..7
        self.assertEqual((session.start_period, session.end_period), (4, 6))   # 自动纠正顺序

    def test_dump(self):
        self.store.add_course({"name": "大学英语"})
        dump = self.store.dump()
        self.assertIn("courses", dump)
        self.assertIn("sessions", dump)
        self.assertIn("revision", dump)


if __name__ == "__main__":
    unittest.main()
