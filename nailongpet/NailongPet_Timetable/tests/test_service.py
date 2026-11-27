"""服务层测试：演示数据、增删改、三个导入口、导出、给桌宠的一句话。

全部在临时目录里跑，**不会碰仓库里的 data/，也不会读用户主目录**：
接口探测的搜索目录用 ``NAILONGPET_TIMETABLE_ROOTS`` 限死。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from timetable import weeks as wk                 # noqa: E402
from timetable.service import TimetableService    # noqa: E402

ICS_TEXT = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:c1
SUMMARY:高等数学
LOCATION:A201
DTSTART:20260907T080000
DTEND:20260907T094000
RRULE:FREQ=WEEKLY;COUNT=3;BYDAY=MO
END:VEVENT
BEGIN:VEVENT
UID:c2
SUMMARY:数据结构
LOCATION:实验楼302
DTSTART:20260909T140000
DTEND:20260909T154000
RRULE:FREQ=WEEKLY;COUNT=3;BYDAY=WE
END:VEVENT
BEGIN:VEVENT
UID:x1
SUMMARY:国庆假期
DTSTART;VALUE=DATE:20261001
END:VEVENT
END:VCALENDAR
"""

JSON_SAMPLE = {
    "term": {"name": "2026 秋", "start": "2026-09-07", "weeks": 18},
    "courses": [
        {"name": "大学英语", "code": "ENG101", "teacher": "陈静", "color": "薄荷", "credit": 3},
        {"name": "体育", "teacher": "孙强", "color": "苔绿"},
    ],
    "sessions": [
        {"course": "大学英语", "weekday": "周一", "start": "08:00", "end": "09:40",
         "weeks": "1-16", "location": "C302"},
        {"course": "体育", "weekday": 3, "start_period": 5, "end_period": 6,
         "weeks": [1, 2, 3, 4, 5], "location": "体育馆"},
    ],
}


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.package = self.root / "pkg"
        (self.package / "data" / "imports").mkdir(parents=True)
        self.data = self.package / "data"

        self._saved_env = {key: os.environ.get(key) for key in
                           ("NAILONGPET_CONFIG", "NAILONGPET_TIMETABLE_ROOTS",
                            "NAILONGPET_TIMETABLE_ICS", "NAILONGPET_TIMETABLE_JSON")}
        os.environ["NAILONGPET_CONFIG"] = str(self.root / "canvas.json")
        os.environ["NAILONGPET_TIMETABLE_ROOTS"] = str(self.root / "empty")
        for key in ("NAILONGPET_TIMETABLE_ICS", "NAILONGPET_TIMETABLE_JSON"):
            os.environ.pop(key, None)

        self.service = TimetableService(data_dir=self.data, package_dir=self.package)

    def tearDown(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.folder.cleanup()

    # ------------------------------------------------------------------
    def test_first_run_seeds_demo(self):
        board = self.service.board()
        self.assertEqual(board.source, "demo")
        self.assertTrue(board.demo)
        self.assertEqual(len(board.courses), 10)
        self.assertEqual(len(board.sessions), 17)
        self.assertIsNotNone(board.term.start)
        self.assertGreaterEqual(board.current_week(), 1)
        self.assertEqual(len(board.periods), 12)

    def test_board_is_cached_until_data_changes(self):
        first = self.service.board()
        second = self.service.board()
        self.assertIs(first, second)
        self.service.add_course(name="新课程")
        third = self.service.board(refresh=True)
        self.assertIsNot(first, third)

    def test_local_source_reports_demo_label(self):
        board = self.service.board(prefer="local")
        self.assertEqual(board.source, "demo")
        self.assertEqual(board.source_label, "演示数据")

    def test_crud_roundtrip(self):
        board = self.service.board()
        before = len(board.sessions)
        course_id = self.service.add_course(name="编译原理", code="CS301", teacher="钱")
        session_id = self.service.add_session(
            course_id=course_id, weekday=5, start_period=3, end_period=4,
            weeks="1-16", location="A101",
        )
        board = self.service.board(refresh=True)
        self.assertEqual(len(board.sessions), before + 1)
        added = next(s for s in board.sessions if s.id == session_id)
        self.assertEqual(board.course_name(added), "编译原理")
        self.assertEqual(added.weeks, "1-16")

        self.service.update_session(session_id, course_id=course_id, weekday=2,
                                    start_period=7, end_period=8, weeks="2-16", location="B2")
        board = self.service.board(refresh=True)
        updated = next(s for s in board.sessions if s.id == session_id)
        self.assertEqual((updated.weekday, updated.start_period), (2, 7))

        self.service.delete_session(session_id)
        self.service.delete_course(course_id)
        board = self.service.board(refresh=True)
        self.assertEqual(len(board.sessions), before)
        self.assertFalse(any(c.name == "编译原理" for c in board.courses))

    def test_week_filtering_and_stats(self):
        board = self.service.board()
        week = board.current_week()
        sessions = board.sessions_of_week(week)
        self.assertGreater(len(sessions), 0)
        self.assertTrue(all(week in board.week_set(s) for s in sessions))
        stats = board.stats(week)
        self.assertEqual(stats["sessions"], len(sessions))
        # 第 9 周没有体育（1-8,10-16）
        pe_name = "体育（篮球）"
        week9 = [s for s in board.sessions_of_week(9) if board.course_name(s) == pe_name]
        week10 = [s for s in board.sessions_of_week(10) if board.course_name(s) == pe_name]
        self.assertEqual(week9, [])
        self.assertTrue(week10)

    def test_next_class_and_briefing(self):
        board = self.service.board()
        monday = wk.monday_of(date.today())
        early = datetime.combine(monday, time(7, 0))
        upcoming = board.next_class(early)
        self.assertIsNotNone(upcoming)
        session, moment = upcoming
        self.assertEqual(moment.date(), monday)
        self.assertEqual(moment.time(), time(8, 0))
        text = self.service.briefing(datetime.combine(monday, time(10, 30)))
        self.assertIn("节课", text)
        self.assertIn("下一节", text)

    def test_hand_edited_settings_win(self):
        settings = {
            "term_name": "手改学期",
            "term_start": "2026-09-01",
            "total_weeks": 3,
            "periods": [["07:30", "08:15"], ["08:25", "09:10"], ["09:20", "10:05"],
                        ["10:15", "11:00"]],
            "show_weekend": False,
        }
        (self.data / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        board = self.service.board(refresh=True)
        self.assertEqual(board.term.name, "手改学期")
        self.assertEqual(board.term.start, date(2026, 9, 1))
        self.assertEqual(board.total_weeks(), 3)
        self.assertEqual(len(board.periods), 4)
        self.assertEqual(board.period_start(1), "07:30")
        self.assertFalse(self.service.settings().show_weekend)

    def test_broken_settings_do_not_crash(self):
        (self.data / "settings.json").write_text("{ not json", encoding="utf-8")
        board = self.service.board(refresh=True)
        self.assertTrue(any("settings.json" in w for w in board.warnings))
        self.assertEqual(len(board.periods), 12)

    def test_import_json(self):
        path = self.root / "timetable.json"
        path.write_text(json.dumps(JSON_SAMPLE, ensure_ascii=False), encoding="utf-8")
        result = self.service.import_json(path)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.courses, result.sessions), (2, 2))

        board = self.service.board(refresh=True)
        self.assertEqual(len(board.courses), 2)
        english = [s for s in board.sessions if board.course_name(s) == "大学英语"][0]
        self.assertEqual(english.weekday, 1)
        self.assertEqual((english.start_period, english.end_period), (1, 2))
        self.assertEqual(english.location, "C302")
        self.assertEqual(board.term.start, date(2026, 9, 7))
        sports = [s for s in board.sessions if board.course_name(s) == "体育"][0]
        self.assertEqual(sports.weekday, 3)
        self.assertEqual((sports.start_period, sports.end_period), (5, 6))
        self.assertEqual(board.week_set(sports), {1, 2, 3, 4, 5})
        self.assertEqual(board.source, "json")
        self.assertEqual(board.source_label, "JSON 课表")

    def test_import_json_keeps_course_ids(self):
        path = self.root / "timetable.json"
        path.write_text(json.dumps(JSON_SAMPLE, ensure_ascii=False), encoding="utf-8")
        self.service.import_json(path)
        board = self.service.board(refresh=True)
        self.assertTrue(all(board.course_of(s) is not None for s in board.sessions))
        self.assertEqual({s.course_id for s in board.sessions},
                         {c.id for c in board.courses})

    def test_import_json_garbage(self):
        path = self.root / "bad.json"
        path.write_text("[]", encoding="utf-8")
        result = self.service.import_json(path)
        self.assertFalse(result.ok)
        self.assertIn("对象", result.message)

        self.assertFalse(self.service.import_json(self.root / "missing.json").ok)

    def test_import_ics(self):
        path = self.root / "课表.ics"
        path.write_text(ICS_TEXT, encoding="utf-8")
        result = self.service.import_ics(path)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.sessions, 2)
        self.assertTrue(any("全天" in w for w in result.warnings))

        board = self.service.board(refresh=True)
        names = sorted(c.name for c in board.courses)
        self.assertEqual(names, ["数据结构", "高等数学"])
        math = [s for s in board.sessions if board.course_name(s) == "高等数学"][0]
        self.assertEqual(math.weekday, 1)
        self.assertEqual((math.start_period, math.end_period), (1, 2))
        self.assertEqual(math.location, "A201")
        self.assertEqual(board.week_set(math), {1, 2, 3})
        self.assertEqual(board.term.start, date(2026, 9, 7))

    def test_import_ics_without_matching_periods(self):
        path = self.root / "weird.ics"
        path.write_text(
            "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:a\nSUMMARY:午休课\n"
            "DTSTART:20260907T123000\nDTEND:20260907T131500\nEND:VEVENT\nEND:VCALENDAR\n",
            encoding="utf-8",
        )
        result = self.service.import_ics(path)
        self.assertFalse(result.ok)
        self.assertIn("作息", result.message)

    def test_export_and_reimport(self):
        self.service.board()          # 先让面板/服务有一张表可导
        path = self.data / "export.json"
        target = self.service.export_json(path)
        self.assertTrue(target.exists())
        payload = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(len(payload["sessions"]), 17)
        self.assertEqual(payload["term"]["weeks"], 18)
        self.assertTrue(all("course" in row for row in payload["sessions"]))

        before = self.service.board(refresh=True)
        self.service.add_course(name="临时课程")
        result = self.service.import_json(path)
        self.assertTrue(result.ok)
        after = self.service.board(refresh=True)
        self.assertEqual(len(after.courses), len(before.courses))
        self.assertEqual(len(after.sessions), len(before.sessions))
        self.assertFalse(any(c.name == "临时课程" for c in after.courses))

    def test_backup_written_before_import(self):
        self.service.board()          # 演示数据先落库，才有东西可备份
        backup_dir = self.data / "backup"
        self.service.import_ics(self._write_ics())
        files = list(backup_dir.glob("backup-*.json"))
        self.assertTrue(files, "导入前应该备份")
        payload = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(len(payload["sessions"]), 17)

    def test_seed_after_import(self):
        self.service.import_ics(self._write_ics())
        self.assertEqual(len(self.service.board(refresh=True).sessions), 2)
        self.service.seed_demo()
        board = self.service.board(refresh=True)
        self.assertEqual(len(board.sessions), 17)
        self.assertEqual(board.source, "demo")

    def test_no_demo_keeps_empty(self):
        service = TimetableService(data_dir=self.data, package_dir=self.package, allow_demo=False)
        board = service.board(refresh=True)
        self.assertEqual(board.sessions, [])
        self.assertTrue(any("空的" in w for w in board.warnings))
        self.assertEqual(board.empty_reason(), "还没有任何课节")

    def test_detect_lists_all_sources(self):
        statuses = self.service.detect()
        keys = [status.key for status in statuses]
        self.assertEqual(keys, ["json", "ics", "local", "canvas", "demo"])
        self.assertTrue(next(s for s in statuses if s.key == "demo").available)
        self.assertFalse(next(s for s in statuses if s.key == "canvas").available)

    def test_auto_picks_json_file_when_present(self):
        (self.data / "timetable.json").write_text(
            json.dumps(JSON_SAMPLE, ensure_ascii=False), encoding="utf-8"
        )
        board = self.service.board(prefer="auto", refresh=True)
        self.assertEqual(board.source, "json")
        self.assertEqual(len(board.sessions), 2)

    def test_auto_prefers_local_after_import(self):
        self.service.import_ics(self._write_ics())
        board = self.service.board(prefer="auto", refresh=True)
        self.assertEqual(len(board.sessions), 2)
        self.assertIn(board.source_label, ("iCalendar 文件", "本地数据库"))

    def test_week_overview(self):
        self.service.board()
        overview = self.service.week_overview(1)
        self.assertEqual(overview["week"], 1)
        self.assertIn("label", overview)

    def test_payload_roundtrip_is_stable(self):
        self.service.board()
        first = self.service.payload()
        path = self.root / "cycle.json"
        path.write_text(json.dumps(first, ensure_ascii=False), encoding="utf-8")
        self.service.import_json(path)
        second = self.service.payload()
        self.assertEqual(first["courses"], second["courses"])
        self.assertEqual(len(first["sessions"]), len(second["sessions"]))
        self.assertEqual(first["term"]["weeks"], second["term"]["weeks"])

    # ------------------------------------------------------------------
    def _write_ics(self) -> Path:
        path = self.root / "course.ics"
        path.write_text(ICS_TEXT, encoding="utf-8")
        return path


class DemoBoardTest(unittest.TestCase):
    """不写库的演示课表（自检 / 预览用）。"""

    def test_demo_board_has_no_side_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            service = TimetableService(data_dir=data, package_dir=Path(folder) / "pkg")
            board = service.demo_board()
            self.assertEqual(len(board.sessions), 17)
            self.assertTrue(service.store.is_empty(), "演示课表不应写进库")
            self.assertTrue(board.demo)

    def test_demo_has_courses_for_every_weekday(self):
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder) / "data",
                                       package_dir=Path(folder) / "pkg")
            board = service.demo_board()
            for weekday in range(1, 6):
                self.assertTrue(
                    [s for s in board.sessions if s.weekday == weekday],
                    "工作日 {0} 应该有课".format(weekday),
                )
            self.assertTrue([s for s in board.sessions if s.weekday == 6])


if __name__ == "__main__":
    unittest.main()
