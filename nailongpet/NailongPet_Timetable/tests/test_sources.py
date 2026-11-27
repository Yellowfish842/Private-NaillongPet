"""接口自动识别 + Canvas 同步测试。

Canvas 那部分起一个本地 HTTP 假服务（和仓库里 ``canvas.mock_canvas`` 同一套思路），
所以**不需要真账号、不联网**也能验证整条链路：配置文件 → 客户端 → 日历事件 → 课节。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime, time, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from timetable import sources                      # noqa: E402
from timetable.service import TimetableService     # noqa: E402

COURSES = [
    {"id": 101, "name": "Advanced Mathematics", "course_code": "MATH101",
     "enrollment_state": "active"},
    {"id": 102, "name": "Data Structures", "course_code": "CS201",
     "enrollment_state": "active"},
]


def _utc(day: str, hour: int, minute: int) -> str:
    moment = datetime.fromisoformat(day + "T%02d:%02d:00" % (hour, minute))
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


CALENDAR = [
    {"id": 1, "title": "Lecture 1", "context_code": "course_101",
     "start_at": _utc("2026-11-16", 8, 0), "end_at": _utc("2026-11-16", 9, 40),
     "location_name": "A201"},
    {"id": 2, "title": "Lecture 2", "context_code": "course_101",
     "start_at": _utc("2026-11-23", 8, 0), "end_at": _utc("2026-11-23", 9, 40),
     "location_name": "A201"},
    {"id": 3, "title": "Lab", "context_code": "course_102",
     "start_at": _utc("2026-11-18", 14, 0), "end_at": _utc("2026-11-18", 15, 40),
     "location_name": "实验楼 302"},
    {"id": 4, "title": "深夜答疑", "context_code": "course_102",
     "start_at": _utc("2026-11-19", 23, 30), "end_at": _utc("2026-11-20", 0, 30),
     "location_name": ""},
]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server 约定
        path = urlparse(self.path).path
        if path == "/api/v1/courses":
            payload = COURSES
        elif path == "/api/v1/calendar_events":
            payload = CALENDAR
        elif path == "/api/v1/users/self":
            payload = {"id": 1, "name": "Self Check"}
        else:
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"errors": [{"message": "not found"}]}')
            return
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):   # 别往控制台喷访问日志
        return


class EnvIsolation(unittest.TestCase):
    """所有测试都别碰真实配置和主目录。"""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.package = self.root / "pkg"
        (self.package / "data" / "imports").mkdir(parents=True)
        self.empty = self.root / "empty"
        self.empty.mkdir()

        self._saved = {key: os.environ.get(key) for key in (
            "NAILONGPET_CONFIG", "NAILONGPET_TIMETABLE_ROOTS", "NAILONGPET_TIMETABLE_ICS",
            "NAILONGPET_TIMETABLE_JSON", "CANVAS_TOKEN", "CANVAS_BASE_URL",
        )}
        for key in ("NAILONGPET_TIMETABLE_ICS", "NAILONGPET_TIMETABLE_JSON",
                    "CANVAS_TOKEN", "CANVAS_BASE_URL"):
            os.environ.pop(key, None)
        os.environ["NAILONGPET_CONFIG"] = str(self.root / "none.json")
        os.environ["NAILONGPET_TIMETABLE_ROOTS"] = str(self.empty)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.folder.cleanup()


class DiscoverTest(EnvIsolation):
    def test_no_files_means_only_local_and_demo(self):
        statuses = {s.key: s for s in sources.detect(self.package, has_local=False)}
        self.assertFalse(statuses["json"].available)
        self.assertFalse(statuses["ics"].available)
        self.assertFalse(statuses["local"].available)
        self.assertTrue(statuses["demo"].available)
        self.assertEqual(sources.pick_auto(list(statuses.values())), "demo")

    def test_local_db_wins(self):
        statuses = sources.detect(self.package, has_local=True)
        self.assertEqual(sources.pick_auto(statuses), "local")

    def test_finds_json_and_ics_in_data_dir(self):
        (self.package / "data" / "timetable.json").write_text("{}", encoding="utf-8")
        (self.package / "data" / "课表.ics").write_text("BEGIN:VCALENDAR\nEND:VCALENDAR",
                                                       encoding="utf-8")
        statuses = {s.key: s for s in sources.detect(self.package, has_local=False)}
        self.assertTrue(statuses["json"].available)
        self.assertTrue(statuses["ics"].available)
        self.assertIn("课表.ics", statuses["ics"].path)
        self.assertEqual(sources.pick_auto(list(statuses.values())), "json")

    def test_name_filter_in_user_dirs(self):
        papers = self.root / "Downloads"
        papers.mkdir()
        (papers / "random.ics").write_text("BEGIN:VCALENDAR\nEND:VCALENDAR", encoding="utf-8")
        (papers / "我的课表.ics").write_text("BEGIN:VCALENDAR\nEND:VCALENDAR", encoding="utf-8")
        old = os.environ.get("HOME")
        os.environ["NAILONGPET_TIMETABLE_ROOTS"] = ""
        try:
            # 直接验证过滤函数，避免依赖真实 HOME
            self.assertFalse(sources._is_candidate_name("random.ics", True))
            self.assertTrue(sources._is_candidate_name("我的课表.ics", True))
            self.assertTrue(sources._is_candidate_name("random.ics", False))
        finally:
            os.environ["NAILONGPET_TIMETABLE_ROOTS"] = str(self.empty)
            if old is not None:
                os.environ["HOME"] = old

    def test_ics_env_override(self):
        custom = self.root / "custom.ics"
        custom.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR", encoding="utf-8")
        os.environ["NAILONGPET_TIMETABLE_ICS"] = str(custom)
        files = sources.find_ics_files(self.package)
        self.assertIn(custom, files)
        os.environ.pop("NAILONGPET_TIMETABLE_ICS")

    def test_canvas_config_detection(self):
        config = self.root / "canvas.json"
        config.write_text(json.dumps({"base_url": "https://school.instructure.com",
                                      "token": "abc123456789"}), encoding="utf-8")
        os.environ["NAILONGPET_CONFIG"] = str(config)
        base, token, origin = sources.canvas_credentials()
        self.assertEqual(base, "https://school.instructure.com")
        self.assertEqual(token, "abc123456789")
        status = sources.canvas_status()
        self.assertTrue(status.available)
        self.assertIn("配置文件", status.detail)

        os.environ["CANVAS_TOKEN"] = "env-token"
        os.environ["CANVAS_BASE_URL"] = "https://env.example.edu"
        base, token, _origin = sources.canvas_credentials()
        self.assertEqual((base, token), ("https://env.example.edu", "env-token"))

    def test_canvas_without_base_is_not_available(self):
        config = self.root / "canvas.json"
        config.write_text(json.dumps({"token": "only-token"}), encoding="utf-8")
        os.environ["NAILONGPET_CONFIG"] = str(config)
        status = sources.canvas_status()
        self.assertFalse(status.available)
        self.assertIn("base_url", status.detail)

    def test_pending_files_helper(self):
        service = TimetableService(data_dir=self.package / "data",
                                   package_dir=self.package)
        self.assertEqual(service.pending_files(), [])
        (self.package / "data" / "课表.ics").write_text("BEGIN:VCALENDAR\nEND:VCALENDAR",
                                                        encoding="utf-8")
        self.assertEqual(len(service.pending_files()), 1)


class CanvasSyncTest(EnvIsolation):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _write_config(self) -> Path:
        config = self.root / "canvas.json"
        config.write_text(json.dumps({
            "base_url": "http://127.0.0.1:{0}".format(self.port),
            "token": "test-token-123",
        }), encoding="utf-8")
        os.environ["NAILONGPET_CONFIG"] = str(config)
        return config

    def test_sync_without_config(self):
        service = TimetableService(data_dir=self.package / "data", package_dir=self.package)
        result = service.sync_canvas()
        self.assertFalse(result.ok)
        self.assertIn("setup_token", result.message)

    def test_sync_creates_sessions(self):
        self._write_config()
        service = TimetableService(data_dir=self.package / "data", package_dir=self.package)
        result = service.sync_canvas()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.courses, 2)
        self.assertEqual(result.sessions, 2)      # 数学两周并成一节，数据课一节
        self.assertTrue(any("时间不合理" in w for w in result.warnings))

        board = service.board(refresh=True)
        self.assertEqual(board.source, "canvas")
        self.assertEqual(board.term.start, date(2026, 11, 16))
        math = next(s for s in board.sessions if board.course_name(s) == "MATH101")
        self.assertEqual(math.weekday, 1)
        self.assertEqual((math.start_period, math.end_period), (1, 2))
        self.assertEqual(math.location, "A201")
        self.assertEqual(board.week_set(math), {1, 2})

        cs = next(s for s in board.sessions if board.course_name(s) == "CS201")
        self.assertEqual(cs.weekday, 3)
        self.assertEqual((cs.start_period, cs.end_period), (5, 6))
        self.assertEqual(board.week_set(cs), {1})

    def test_sync_is_offline_until_asked(self):
        """只配置了 token 不会自动联网：board() 仍然是本地/演示数据。"""
        self._write_config()
        service = TimetableService(data_dir=self.package / "data", package_dir=self.package)
        board = service.board(prefer="auto")
        self.assertEqual(board.demo, True)
        status = {s.key: s for s in service.detect()}
        self.assertTrue(status["canvas"].available)


if __name__ == "__main__":
    unittest.main()
