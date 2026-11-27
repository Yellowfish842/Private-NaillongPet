"""i西湖 / 教务系统抓取：HTML 解析、三种取法、入库。

全部离线：网页和登录流程都用本机起的小服务 / 固定 fixture，
westlake 命令用假脚本代替，不需要校园网和真账号。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from timetable import campus, htmlgrade  # noqa: E402
from timetable.service import TimetableService  # noqa: E402

SAMPLES = HERE / "data" / "samples" / "campus"
GRID = SAMPLES / "grid.html"
LIST = SAMPLES / "list.html"

ICS_TEXT = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//timetable//CN
BEGIN:VEVENT
UID:ev-1
SUMMARY:高等数学
LOCATION:A201
DTSTART:20260907T082000
DTEND:20260907T100000
RRULE:FREQ=WEEKLY;COUNT=3
END:VEVENT
BEGIN:VEVENT
UID:ev-2
SUMMARY:数据结构
LOCATION:C204
DTSTART:20260908T102000
DTEND:20260908T120000
RRULE:FREQ=WEEKLY;COUNT=2
END:VEVENT
END:VCALENDAR
"""

LOGIN_PAGE = """<html><body>
<form action="/login" method="post">
  <input type="hidden" name="lt" value="LT-1234">
  <input type="text" name="username">
  <input type="password" name="password">
  <input type="submit" value="登录">
</form>
</body></html>"""


class GridTests(unittest.TestCase):
    def setUp(self):
        self.payload = htmlgrade.parse_html(GRID.read_text(encoding="utf-8"))

    def test_counts(self):
        self.assertEqual(len(self.payload["sessions"]), 12)
        self.assertEqual(len(self.payload["courses"]), 8)

    def test_cell_fields(self):
        first = self.payload["sessions"][0]
        self.assertEqual(first["course"], "高等数学")
        self.assertEqual(first["weekday"], 1)
        self.assertEqual((first["start_period"], first["end_period"]), (1, 2))
        self.assertEqual(first["location"], "A201")
        self.assertEqual(first["teacher"], "王建国")
        self.assertEqual(first["weeks"], "1-16")

    def test_course_names_are_clean(self):
        names = {course["name"] for course in self.payload["courses"]}
        self.assertIn("大学物理", names)           # "（2-16周 双）" 要被洗掉
        self.assertNotIn("大学物理（ 双）", names)
        self.assertEqual(len(names), 8)

    def test_no_periods_when_rows_have_slots(self):
        """节次列写着 1-2节 时不该动用户作息。"""
        self.assertNotIn("periods", self.payload)

    def test_time_only_rows_derive_periods(self):
        html = """<table>
          <tr><th>节次</th><th>星期一</th><th>星期二</th><th>星期三</th><th>星期四</th></tr>
          <tr><td>08:00-09:40</td><td>高数<br>A201</td><td></td><td></td><td></td></tr>
          <tr><td>10:00-11:40</td><td></td><td>英语<br>B305</td><td></td><td></td></tr>
          <tr><td>14:00-15:40</td><td></td><td></td><td>物理<br>D401</td><td></td></tr>
          <tr><td>16:00-17:40</td><td></td><td></td><td></td><td>体育<br>操场</td></tr>
        </table>"""
        payload = htmlgrade.parse_html(html)
        self.assertEqual(len(payload["sessions"]), 4)
        self.assertEqual(payload["periods"],
                         [["08:00", "09:40"], ["10:00", "11:40"],
                          ["14:00", "15:40"], ["16:00", "17:40"]])
        self.assertTrue(any("作息是按这页" in str(w) for w in payload["warnings"]))


class ListTests(unittest.TestCase):
    def test_list_table(self):
        payload = htmlgrade.parse_html(LIST.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["sessions"]), 4)
        self.assertEqual(len(payload["courses"]), 3)
        first = payload["sessions"][0]
        self.assertEqual(first["course"], "高等数学")
        self.assertEqual(first["weekday"], 1)
        self.assertEqual(first["weeks"], "1-16")
        self.assertEqual(first["location"], "A201")
        self.assertNotIn("code", first)            # 课程号只留在 courses 里

    def test_courses_keep_code(self):
        payload = htmlgrade.parse_html(LIST.read_text(encoding="utf-8"))
        codes = {course["name"]: course.get("code") for course in payload["courses"]}
        self.assertEqual(codes["高等数学"], "MATH101")


class MiscParseTests(unittest.TestCase):
    def test_empty_page(self):
        payload = htmlgrade.parse_html("<html><body>请先登录</body></html>")
        self.assertEqual(payload["sessions"], [])
        self.assertTrue(payload["warnings"])

    def test_logged_out_detection(self):
        self.assertTrue(htmlgrade.looks_logged_out(LOGIN_PAGE))
        self.assertFalse(htmlgrade.looks_logged_out(GRID.read_text(encoding="utf-8")))

    def test_extract_tables_with_rowspan(self):
        html = ("<table><tr><td rowspan=2>A</td><td>1</td></tr>"
                "<tr><td>2</td></tr></table>")
        tables = htmlgrade.extract_tables(html)
        self.assertEqual(tables[0].rows, [["A", "1"], ["A", "2"]])


class PayloadFromItemsTests(unittest.TestCase):
    def test_with_period_numbers(self):
        items = [
            {"course": "高等数学", "weekday": "星期一", "start_period": 1, "end_period": 2,
             "teacher": "王建国", "location": "A201", "weeks": "1-16"},
            {"course": "数据结构", "weekday": 2, "start_period": 3, "end_period": 4},
            {"course": "体育", "weekday": "Fri", "start_period": 5, "end_period": 6},
        ]
        payload = campus.payload_from_items(items)
        self.assertEqual(len(payload["sessions"]), 3)
        self.assertEqual({item["weekday"] for item in payload["sessions"]}, {1, 2, 5})
        self.assertNotIn("periods", payload)        # 有节次就别推作息

    def test_time_only_items_derive_periods(self):
        items = [
            {"title": "高数", "day": 1, "start_time": "08:00", "end_time": "09:40"},
            {"title": "英语", "day": 2, "start_time": "10:00", "end_time": "11:40"},
            {"title": "物理", "day": 3, "start_time": "14:00", "end_time": "15:40"},
            {"title": "体育", "day": 4, "start_time": "16:00", "end_time": "17:40"},
        ]
        payload = campus.payload_from_items(items)
        self.assertEqual(len(payload["periods"]), 4)
        first = payload["sessions"][0]
        self.assertEqual((first["start_period"], first["end_period"]), (1, 1))
        self.assertTrue(any("只有时间没有节次" in str(w) for w in payload["warnings"]))

    def test_unrecognisable_items(self):
        payload = campus.payload_from_items([{"foo": "bar"}, "nonsense"])
        self.assertEqual(payload["sessions"], [])
        self.assertTrue(payload["warnings"])


class _ServerCase(unittest.TestCase):
    """本机起一个假教务站点：登录页 → 登录 → 课表页。"""

    @classmethod
    def setUpClass(cls):
        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body, cookie=""):
                blob = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(blob)))
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                self.end_headers()
                self.wfile.write(blob)

            def do_GET(self):                     # noqa: N802
                if self.path.startswith("/login"):
                    self._send(200, LOGIN_PAGE)
                elif self.path.startswith("/schedule"):
                    if "session=ok" in (self.headers.get("Cookie") or ""):
                        self._send(200, GRID.read_text(encoding="utf-8"))
                    else:
                        self._send(200, LOGIN_PAGE)
                elif self.path.startswith("/ical"):
                    blob = ICS_TEXT.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/calendar; charset=utf-8")
                    self.send_header("Content-Length", str(len(blob)))
                    self.end_headers()
                    self.wfile.write(blob)
                else:
                    self._send(404, "nope")

            def do_POST(self):                    # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8", "replace")
                from urllib.parse import parse_qs
                form = parse_qs(raw)
                if form.get("username") == ["2026001"] and form.get("password") == ["right"]:
                    self._send(200, "<html><body>欢迎</body></html>",
                               cookie="session=ok; Path=/")
                else:
                    self._send(200, LOGIN_PAGE)

            def log_message(self, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:{0}".format(cls.server.server_address[1])

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()


class WebLoginTests(_ServerCase):
    def test_login_then_parse_schedule(self):
        profile = campus.CampusProfile(
            source="web", login_url=self.base + "/login",
            schedule_url=self.base + "/schedule",
            username="2026001", password="right", timeout=10,
        )
        result = campus.fetch(profile)
        self.assertTrue(result.ok)
        self.assertEqual(len(result.payload["sessions"]), 12)
        self.assertTrue(any("登录后页面" in note for note in result.notes))

    def test_wrong_password_says_so(self):
        profile = campus.CampusProfile(
            source="web", login_url=self.base + "/login",
            schedule_url=self.base + "/schedule",
            username="2026001", password="wrong", timeout=10,
        )
        with self.assertRaises(campus.CampusError) as ctx:
            campus.fetch(profile)
        self.assertIn("登录没成功", str(ctx.exception))

    def test_dump_writes_page(self):
        with tempfile.TemporaryDirectory() as folder:
            dump = Path(folder) / "page.html"
            profile = campus.CampusProfile(
                source="web", login_url=self.base + "/login",
                schedule_url=self.base + "/schedule",
                username="2026001", password="right", timeout=10,
            )
            campus.fetch(profile, dump=dump)
            self.assertTrue(dump.is_file())
            self.assertIn("高等数学", dump.read_text(encoding="utf-8"))


class IcsTests(_ServerCase):
    def test_ics_from_url(self):
        profile = campus.CampusProfile(source="ics", ics_url=self.base + "/ical", timeout=10)
        result = campus.fetch(profile)
        self.assertTrue(result.ok)
        self.assertGreaterEqual(result.sessions, 2)
        self.assertIn("高等数学", {event.summary for event in result.events()})

    def test_ics_from_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "kb.ics"
            path.write_text(ICS_TEXT, encoding="utf-8")
            result = campus.fetch(campus.CampusProfile(source="ics", ics_file=str(path)))
        self.assertTrue(result.ok)
        self.assertEqual(result.courses, 2)

    def test_not_an_ics(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "kb.ics"
            path.write_text("<html>登录</html>", encoding="utf-8")
            with self.assertRaises(campus.CampusError):
                campus.fetch(campus.CampusProfile(source="ics", ics_file=str(path)))


class FakeSession:
    """替身：只用属性，模拟 westlake_survival 的 ClassSession。"""

    def __init__(self, **fields):
        self.__dict__.update(fields)


def _session(title="高等数学", weekday=1, start="08:00", end="09:40",
             raw=None, weeks=(1, 2, 3, 4), code="MATH101", teacher="王建国", room="A201"):
    from datetime import time
    return FakeSession(
        title=title, course_code=code, teacher=teacher, room=room, weekday=weekday,
        start_time=time(*[int(part) for part in start.split(":")]),
        end_time=time(*[int(part) for part in end.split(":")]),
        weeks=weeks, raw=raw or {},
    )


class ClassSessionConversionTests(unittest.TestCase):
    def test_periods_come_from_raw(self):
        payload = campus.payload_from_class_sessions(
            [_session(raw={"时间": "1-2节 08:00-09:40"})])
        self.assertEqual(len(payload["sessions"]), 1)
        item = payload["sessions"][0]
        self.assertEqual((item["start_period"], item["end_period"]), (1, 2))
        self.assertNotIn("periods", payload)          # 有节次就别推作息

    def test_weeks_are_formatted(self):
        payload = campus.payload_from_class_sessions([_session(weeks=(1, 3, 5, 6, 7))])
        self.assertEqual(payload["sessions"][0]["weeks"], "1,3,5-7周")

    def test_no_weeks_means_every_week(self):
        payload = campus.payload_from_class_sessions([_session(weeks=None)])
        self.assertNotIn("weeks", payload["sessions"][0])

    def test_time_only_derives_periods(self):
        sessions = [_session(title="课{0}".format(index), weekday=index,
                             start="{0:02d}:00".format(8 + index),
                             end="{0:02d}:40".format(9 + index), weeks=None)
                    for index in range(1, 6)]
        payload = campus.payload_from_class_sessions(sessions)
        self.assertEqual(len(payload["periods"]), 5)
        self.assertTrue(any("只有时间没有节次" in str(w) for w in payload["warnings"]))

    def test_rows_without_time_or_period_are_dropped(self):
        payload = campus.payload_from_class_sessions(
            [FakeSession(title="没时间", weekday=1, start_time=None, end_time=None,
                         weeks=None, raw={})])
        self.assertEqual(payload["sessions"], [])
        self.assertTrue(payload["warnings"])


class SurvivalTests(unittest.TestCase):
    def test_python_api_is_used_first(self):
        sessions = [_session(), _session(weekday=3),
                    _session(title="数据结构", weekday=2, code="CS201",
                             raw={"时间": "3-4节 10:00-11:40"})]
        with mock.patch.object(campus, "survival_sessions", return_value=sessions), \
                mock.patch.object(campus, "find_survival_command", return_value=""):
            result = campus.fetch_survival()
        self.assertTrue(result.ok)
        self.assertEqual(len(result.payload["sessions"]), 3)
        self.assertEqual(result.source, "westlake_survival")
        self.assertEqual(len(result.payload["courses"]), 2)

    def test_empty_python_api_falls_back_to_ical(self):
        with mock.patch.object(campus, "survival_sessions", return_value=[]), \
                mock.patch.object(campus, "_survival_ical", return_value=ICS_TEXT):
            result = campus.fetch_survival()
        self.assertTrue(result.ics_text)
        self.assertIn("改用 CLI 导出的 ICS", " ".join(result.notes))

    def test_credentials_error_is_passed_through(self):
        error = campus.CampusError("westlake_survival 取课表失败：未配置校园账号")
        with mock.patch.object(campus, "survival_sessions", side_effect=error):
            with self.assertRaises(campus.CampusError) as ctx:
                campus.fetch_survival()
        self.assertIn("未配置", str(ctx.exception))

    def test_nothing_installed_message(self):
        with mock.patch.object(campus, "survival_sessions", return_value=None), \
                mock.patch.object(campus, "find_survival_command", return_value=""):
            with self.assertRaises(campus.CampusError) as ctx:
                campus.fetch_survival()
        self.assertIn("pip install westlake-survival", str(ctx.exception))

    def test_ical_command_failure_is_reported(self):
        with mock.patch.object(campus, "survival_sessions", return_value=None), \
                mock.patch.object(campus, "find_survival_command", return_value="westlake"), \
                mock.patch.object(campus, "_run", return_value=(2, "", "VPN 没连上")):
            with self.assertRaises(campus.CampusError) as ctx:
                campus.fetch_survival()
        self.assertIn("VPN 没连上", str(ctx.exception))

    def test_auto_prefers_survival(self):
        with mock.patch.object(campus, "find_survival_command", return_value="westlake"), \
                mock.patch.object(campus, "fetch_survival",
                                  return_value=campus.CampusResult(
                                      source="fake", payload={"sessions": [1]})):
            result = campus.fetch(campus.CampusProfile())
        self.assertEqual(result.source, "fake")


class DoctorTests(unittest.TestCase):
    DOCTOR = {
        "ok": True,
        "checks": [
            {"key": "python", "name": "解释器", "status": "ok", "detail": "3.13.17"},
            {"key": "credentials", "name": "校园账号", "status": "warn",
             "detail": "未配置", "fix": "运行 westlake 打开设置页填一次"},
        ],
    }

    def test_marks_and_fix_hint(self):
        with mock.patch.object(campus, "_run",
                               return_value=(0, json.dumps(self.DOCTOR), "")):
            lines = campus._doctor_lines("westlake")
        self.assertTrue(any(line.startswith("✓ 解释器") for line in lines))
        self.assertTrue(any(line.startswith("! 校园账号") for line in lines))
        self.assertTrue(any("运行 westlake" in line for line in lines))

    def test_broken_doctor_output(self):
        with mock.patch.object(campus, "_run", return_value=(1, "not json", "boom")):
            lines = campus._doctor_lines("westlake")
        self.assertTrue(any("没给出结构化结果" in line for line in lines))


class CheckTests(unittest.TestCase):
    def test_missing_package_and_command(self):
        with mock.patch.object(campus, "_survival_available", return_value=False), \
                mock.patch.object(campus, "find_survival_command", return_value=""):
            lines = campus.check(campus.CampusProfile())
        self.assertTrue(any("pip install westlake-survival" in line for line in lines))
        self.assertTrue(any("VPN" in line for line in lines))

    def test_check_runs_doctor_when_command_present(self):
        with mock.patch.object(campus, "_survival_available", return_value=True), \
                mock.patch.object(campus, "find_survival_command", return_value="westlake"), \
                mock.patch.object(campus, "_doctor_lines", return_value=["✓ 假 doctor"]):
            lines = campus.check(campus.CampusProfile())
        self.assertIn("✓ 假 doctor", lines)

    def test_check_flags_shibboleth_login_page(self):
        with mock.patch.object(campus, "_survival_available", return_value=True), \
                mock.patch.object(campus, "find_survival_command", return_value=""), \
                mock.patch.object(campus, "_request",
                                  return_value=(200, "<html>欢迎</html>", "https://idp/")):
            lines = campus.check(campus.CampusProfile(login_url="https://idp/"))
        self.assertTrue(any("Shibboleth" in line for line in lines))


class HtmlFileTests(unittest.TestCase):
    def test_from_html(self):
        result = campus.fetch(campus.CampusProfile(source="html", html_file=str(GRID)))
        self.assertTrue(result.ok)
        self.assertEqual(len(result.payload["sessions"]), 12)

    def test_missing_file(self):
        with self.assertRaises(campus.CampusError):
            campus.fetch(campus.CampusProfile(source="html", html_file="D:/nope.html"))


class ApplyTests(unittest.TestCase):
    def test_apply_payload_writes_board(self):
        result = campus.fetch(campus.CampusProfile(source="html", html_file=str(GRID)))
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder), allow_demo=False)
            applied = campus.apply(service, result)
            self.assertTrue(applied.ok, applied.message)
            board = service.board()
            self.assertEqual(len(board.sessions), 12)
            self.assertEqual(len(board.courses), 8)
            self.assertEqual(board.sessions[0].source, "campus")

    def test_apply_ics(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "kb.ics"
            path.write_text(ICS_TEXT, encoding="utf-8")
            result = campus.fetch(campus.CampusProfile(source="ics", ics_file=str(path)))
            service = TimetableService(data_dir=Path(folder) / "data", allow_demo=False)
            applied = campus.apply(service, result)
            self.assertTrue(applied.ok, applied.message)
            self.assertGreaterEqual(len(service.board().sessions), 2)


class ProfileTests(unittest.TestCase):
    def test_round_trip_without_password(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = campus.CampusProfile(source="ics", ics_url="https://x/y.ics",
                                           username="2026001", password="secret")
            path = campus.save_profile(profile, Path(folder))
            self.assertTrue(path.is_file())
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("password", raw)
            loaded = campus.load_profile(Path(folder))
            self.assertEqual(loaded.username, "2026001")
            self.assertEqual(loaded.password, "")
            self.assertEqual(loaded.ics_url, "https://x/y.ics")

    def test_broken_file_falls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / campus.CONFIG_NAME).write_text("{不是 json", encoding="utf-8")
            profile = campus.load_profile(Path(folder))
            self.assertEqual(profile.source, "auto")


class BellTests(unittest.TestCase):
    """西湖 SIS 只给连堂时间（08:00-09:35），单节作息要能推得出来。"""

    def test_two_period_block(self):
        bell = campus.infer_bell([["08:00", "09:35"]])
        self.assertEqual(bell, [["08:00", "08:45"], ["08:50", "09:35"]])

    def test_three_period_block(self):
        bell = campus.infer_bell([["09:50", "12:15"]])
        self.assertEqual(len(bell), 3)
        self.assertEqual(bell[0], ["09:50", "10:35"])
        self.assertEqual(bell[-1], ["11:30", "12:15"])

    def test_merges_multiple_blocks(self):
        bell = campus.infer_bell([["08:00", "09:35"], ["13:30", "15:55"]])
        self.assertEqual(len(bell), 5)
        self.assertIn(["13:30", "14:15"], bell)

    def test_rejects_blocks_that_do_not_fit(self):
        self.assertIsNone(campus.infer_bell([["08:00", "09:40"]]))
        self.assertIsNone(campus.infer_bell([["08:00", "08:00"]]))
        self.assertIsNone(campus.infer_bell([]))

    def test_slot_range(self):
        bell = campus.infer_bell([["08:00", "09:35"]])
        self.assertEqual(campus._slot_range(bell, "08:00", "09:35"), (1, 2))
        self.assertIsNone(campus._slot_range(bell, "10:00", "10:45"))


class RealShapeTests(unittest.TestCase):
    """按真实 SIS 数据的形状回归：没有节次、只有钟点、class_section 是编号。"""

    @staticmethod
    def _real(title="普通物理 Ⅰ", weekday=2, start="08:00", end="09:35",
              raw=None, date_start=None, date_end=None, weeks=None):
        from datetime import date, time
        return FakeSession(
            title=title, course_code="PHY1001", teacher="某老师", room="E13-207",
            weekday=weekday, start_time=time(*[int(x) for x in start.split(":")]),
            end_time=time(*[int(x) for x in end.split(":")]), weeks=weeks,
            date_start=date_start or date(2026, 9, 1),
            date_end=date_end or date(2026, 12, 22),
            raw=raw or {"class_section": "1068", "time_slot": "星期王 08:00 到 09:35"},
        )

    BLOCKS = [("08:00", "09:35"), ("09:50", "12:15"), ("13:30", "15:05"), ("16:10", "17:45")]

    def _four(self):
        return [self._real(title="课{0}".format(index + 1), weekday=index + 1,
                           start=start, end=end)
                for index, (start, end) in enumerate(self.BLOCKS)]

    def test_class_section_number_is_not_a_period(self):
        payload = campus.payload_from_class_sessions(self._four())
        self.assertIn("periods", payload)
        for item in payload["sessions"]:
            self.assertNotEqual(item.get("start_period"), 10)

    def test_weeks_come_from_dates(self):
        payload = campus.payload_from_class_sessions(self._four())
        self.assertEqual(payload["sessions"][0]["weeks"], "1-17周")

    def test_term_is_filled(self):
        payload = campus.payload_from_class_sessions(self._four())
        self.assertEqual(payload["term"]["start"], "2026-08-31")   # 那周的周一
        self.assertEqual(payload["term"]["name"], "2026 秋季学期")
        self.assertEqual(payload["term"]["weeks"], 17)

    def test_bell_split_gives_span(self):
        payload = campus.payload_from_class_sessions(self._four())
        # 2 + 3 + 2 + 2 = 9 节
        self.assertEqual(len(payload["periods"]), 9)
        second = payload["sessions"][1]        # 09:50-12:15
        self.assertEqual((second["start_period"], second["end_period"]), (3, 5))
        self.assertTrue(any("45 分钟" in str(w) for w in payload["warnings"]))

    def test_odd_block_keeps_one_row_per_block(self):
        sessions = [self._real(title="课{0}".format(i + 1), weekday=i + 1,
                               start=start, end=end)
                    for i, (start, end) in enumerate(
                        [("08:00", "09:40"), ("09:50", "11:25"),
                         ("13:30", "15:05"), ("16:10", "17:45")])]
        payload = campus.payload_from_class_sessions(sessions)
        # 有一段拆不齐 → 整份不推，保持"一段一行"
        self.assertEqual(payload["periods"],
                         [["08:00", "09:40"], ["09:50", "11:25"],
                          ["13:30", "15:05"], ["16:10", "17:45"]])


class LoginServerTests(unittest.TestCase):
    """『同步 i 西湖课程』背后那个只绑回环的小网页。"""

    def _server(self, worker=None):
        from timetable import campus_web

        server = campus_web.CampusLoginServer(
            prefill="2026001", has_saved=True, worker=worker or self._fake)
        server.start()
        self.addCleanup(server.stop)
        return server

    @staticmethod
    def _fake(sid, password, remember=False, use_saved=False):
        return campus.CampusResult(source="测试", payload={
            "courses": [{"name": "高等数学"}],
            "sessions": [{"course": "高等数学", "weekday": 1,
                          "start_period": 1, "end_period": 2}],
            "warnings": [],
        }, notes=["测试"])

    def _get(self, url, data=None):
        import urllib.error
        import urllib.parse
        import urllib.request

        if data is not None:
            data = urllib.parse.urlencode(data).encode()
        try:
            with urllib.request.urlopen(url, data=data, timeout=20) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:      # 4xx 也会带页面，别直接抛
            return exc.code, exc.read().decode("utf-8")

    def test_page_has_form_and_prefill(self):
        server = self._server()
        self.assertTrue(server.url.startswith("http://127.0.0.1:"))
        status, page = self._get(server.url)
        self.assertEqual(status, 200)
        self.assertIn("2026001", page)
        self.assertIn('type="password"', page)
        self.assertIn("已保存的账号", page)
        self.assertIn("校园网或学校 VPN", page)

    def test_wrong_token_is_404(self):
        server = self._server()
        status, body = self._get(server.url.replace(server.token, "not-the-token"))
        self.assertEqual(status, 404)
        self.assertNotIn("password", body)

    def test_login_posts_and_returns_result(self):
        server = self._server()
        status, page = self._get(server.url + "login",
                                 {"sid": "2026001", "password": "pw", "remember": "1"})
        self.assertEqual(status, 200)
        self.assertIn("同步成功", page)
        self.assertIn("1 门课", page)
        self.assertIsNotNone(server.result)
        self.assertEqual(server.result.source, "测试")

    def test_failure_is_shown_on_page(self):
        def boom(sid, password, remember=False, use_saved=False):
            raise campus.CampusError("学号或密码不对")

        server = self._server(worker=boom)
        status, page = self._get(server.url + "login", {"sid": "1", "password": "x"})
        self.assertEqual(status, 400)
        self.assertIn("学号或密码不对", page)
        self.assertIsInstance(server.result, Exception)

    def test_second_post_is_rejected(self):
        server = self._server()
        self._get(server.url + "login", {"sid": "1", "password": "x"})
        status, page = self._get(server.url + "login", {"sid": "1", "password": "x"})
        self.assertEqual(status, 400)
        self.assertIn("已经同步过了", page)

    def test_result_page_escapes_html(self):
        from timetable import campus_web

        page = campus_web.render_result(False, "失败", "<script>alert(1)</script>").decode()
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)


class SyncWithCredentialsTests(unittest.TestCase):
    def test_missing_package(self):
        with mock.patch.object(campus, "_survival_available", return_value=False):
            with self.assertRaises(campus.CampusError) as ctx:
                campus.sync_with_credentials("1", "pw")
        self.assertIn("pip install westlake-survival", str(ctx.exception))

    def test_requires_sid_and_password(self):
        with mock.patch.object(campus, "_survival_available", return_value=True):
            with self.assertRaises(campus.CampusError) as ctx:
                campus.sync_with_credentials("", "")
        self.assertIn("学号和密码", str(ctx.exception))

    def test_uses_memory_credentials(self):
        sessions = [FakeSession(
            title="高等数学", course_code="MATH101", teacher="王", room="A201",
            weekday=1, start_time=__import__("datetime").time(8, 0),
            end_time=__import__("datetime").time(9, 35),
            weeks=(1, 2), date_start=None, date_end=None,
            raw={"time_slot": "星期一 08:00 到 09:35"})]
        calls = {}

        class FakeSSO:
            @staticmethod
            def cred_set(sid, password):
                calls["sid"], calls["password"] = sid, password

            @staticmethod
            def save_credentials_keyring(sid, password):
                calls["saved"] = True
                return True

        fake_module = mock.MagicMock()
        fake_module.sso = FakeSSO
        with mock.patch.object(campus, "_survival_available", return_value=True), \
                mock.patch.dict("sys.modules", {"westlake_survival": fake_module}), \
                mock.patch.object(campus, "survival_sessions", return_value=sessions):
            result = campus.sync_with_credentials("2026001", "pw", remember=True)
        self.assertEqual(calls["sid"], "2026001")
        self.assertEqual(calls["password"], "pw")
        self.assertTrue(calls.get("saved"))
        self.assertTrue(result.ok)
        self.assertEqual(result.source, "i西湖（网页登录）")

    def test_saved_credentials_skip_form_fields(self):
        sessions = [FakeSession(
            title="高等数学", course_code="MATH101", teacher="王", room="A201",
            weekday=1, start_time=__import__("datetime").time(8, 0),
            end_time=__import__("datetime").time(9, 35),
            weeks=(1,), date_start=None, date_end=None, raw={})]
        fake_module = mock.MagicMock()
        fake_module.sso.cred_set = mock.MagicMock(side_effect=AssertionError("不该被调用"))
        with mock.patch.object(campus, "_survival_available", return_value=True), \
                mock.patch.dict("sys.modules", {"westlake_survival": fake_module}), \
                mock.patch.object(campus, "survival_sessions", return_value=sessions):
            result = campus.sync_with_credentials("", "", use_saved=True)
        self.assertTrue(result.ok)


if __name__ == "__main__":
    unittest.main()
