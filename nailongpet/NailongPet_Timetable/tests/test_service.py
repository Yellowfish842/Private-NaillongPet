"""服务层测试：演示数据、增删改、导出、给桌宠的一句话。

课表是纯手动维护的，所以这里没有导入相关的用例。
全部在临时目录里跑，**不会碰仓库里的 data/，也不会读用户主目录**。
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
from timetable.model import Term                  # noqa: E402
from timetable.service import TimetableService    # noqa: E402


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






    def test_export_writes_payload(self):
        self.service.board()          # 先让面板/服务有一张表可导
        path = self.data / "export.json"
        target = self.service.export_json(path)
        self.assertTrue(target.exists())
        payload = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(payload["version"], 1)
        self.assertEqual(len(payload["sessions"]), 17)
        self.assertEqual(payload["term"]["weeks"], 18)
        self.assertTrue(all("course" in row for row in payload["sessions"]))

    def test_manual_clear_then_demo_reseeds(self):
        """手动删空之后，允许演示数据的服务会重新铺一份并给出提示。"""
        self.service.board()
        for session in list(self.service.store.sessions()):
            self.service.delete_session(session.id)
        board = self.service.board(refresh=True)
        self.assertEqual(len(board.sessions), 17)
        self.assertTrue(any("演示数据" in w for w in board.warnings))

    def test_no_demo_keeps_empty(self):
        service = TimetableService(data_dir=self.data, package_dir=self.package, allow_demo=False)
        board = service.board(refresh=True)
        self.assertEqual(board.sessions, [])
        self.assertTrue(any("空的" in w for w in board.warnings))
        self.assertEqual(board.empty_reason(), "还没有任何课节")

    def test_week_overview(self):
        self.service.board()
        overview = self.service.week_overview(1)
        self.assertEqual(overview["week"], 1)
        self.assertIn("label", overview)

    def test_payload_is_stable(self):
        self.service.board()
        first = self.service.payload()
        second = self.service.payload()
        self.assertEqual(first["courses"], second["courses"])
        self.assertEqual(len(first["sessions"]), len(second["sessions"]))
        self.assertEqual(first["term"]["weeks"], second["term"]["weeks"])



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
