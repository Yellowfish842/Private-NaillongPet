"""AI 识别的测试：配置发现、模型输出解析、HTTP 调用（本机假服务）、入库。

不联网：所有请求都打到本机起的 ThreadingHTTPServer。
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

from timetable import aiimport
from timetable.service import TimetableService

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
DOCX = SAMPLES / "timetable.sample.docx"

MODEL_PAYLOAD = {
    "term": {"name": "2026 秋季学期", "start": "2026-09-07", "weeks": 18},
    "courses": [
        {"name": "高等数学", "code": "MATH101", "teacher": "王建国", "color": "奶黄", "credit": 5},
        {"name": "数据结构", "code": "CS201", "teacher": "陈静", "color": "薄荷"},
    ],
    "sessions": [
        {"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 2,
         "weeks": "1-16", "location": "A201"},
        {"course": "高等数学", "weekday": 3, "start": "08:00", "end": "09:40",
         "weeks": "1-16", "location": "A201"},
        {"course": "数据结构", "weekday": 2, "start_period": 3, "end_period": 4,
         "weeks": "2-16", "location": "C204"},
    ],
}


class MockState:
    """记录假服务收到的请求，并按测试需要改写响应。"""

    def __init__(self):
        self.requests: list[dict] = []
        self.status = 200
        self.body: dict | str = {}
        self.raw_text = ""
        self.queue: list[dict] = []     # 依次返回的响应（模拟"先截断、再成功"）


STATE = MockState()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):                      # noqa: N802 - http.server 的命名
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"_raw": raw}
        STATE.requests.append({"path": self.path, "headers": dict(self.headers), "body": parsed})
        if STATE.queue:                     # 排队响应：一次请求取一个
            STATE.body = STATE.queue.pop(0)

        if STATE.raw_text:
            blob = STATE.raw_text.encode("utf-8")
            self.send_response(STATE.status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)
            return

        blob = json.dumps(STATE.body, ensure_ascii=False).encode("utf-8")
        self.send_response(STATE.status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(blob)))
        self.end_headers()
        self.wfile.write(blob)

    def log_message(self, *args):           # 别刷屏
        pass


def completion(content: str, usage: dict | None = None, model: str = "mock-model",
               finish: str = "stop") -> dict:
    return {
        "id": "chatcmpl-test",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": finish}],
        "usage": usage or {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
    }


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        STATE.requests.clear()
        STATE.status = 200
        STATE.raw_text = ""
        STATE.queue.clear()
        STATE.body = completion(json.dumps(MODEL_PAYLOAD, ensure_ascii=False))
        self.config = aiimport.AIConfig(
            base="http://127.0.0.1:{0}".format(self.port),
            key="test-key",
            model="mock-model",
            origin="测试",
        )


class EndpointTests(unittest.TestCase):
    def test_accepts_many_forms(self):
        cases = {
            "https://api.deepseek.com": "https://api.deepseek.com/v1/chat/completions",
            "https://api.deepseek.com/": "https://api.deepseek.com/v1/chat/completions",
            "https://api.deepseek.com/v1": "https://api.deepseek.com/v1/chat/completions",
            "https://x.com/v1/chat/completions": "https://x.com/v1/chat/completions",
            "api.deepseek.com": "https://api.deepseek.com/v1/chat/completions",
            "http://127.0.0.1:8080/v1": "http://127.0.0.1:8080/v1/chat/completions",
        }
        for raw, expected in cases.items():
            self.assertEqual(aiimport.normalize_endpoint(raw), expected, raw)

    def test_empty_base_is_error(self):
        with self.assertRaises(aiimport.AIError):
            aiimport.normalize_endpoint("  ")


class ParseTests(unittest.TestCase):
    def test_plain_json(self):
        payload = aiimport.parse_payload(json.dumps(MODEL_PAYLOAD, ensure_ascii=False))
        self.assertEqual(len(payload["sessions"]), 3)
        self.assertEqual(payload["term"]["start"], "2026-09-07")
        self.assertEqual(payload["courses"][0]["teacher"], "王建国")

    def test_fenced_and_chatty(self):
        text = "好的，我识别出来了：\n```json\n{0}\n```\n还需要我帮忙吗？".format(
            json.dumps(MODEL_PAYLOAD, ensure_ascii=False))
        payload = aiimport.parse_payload(text)
        self.assertEqual(len(payload["sessions"]), 3)

    def test_prose_then_object_without_fence(self):
        text = "结果如下\n" + json.dumps(MODEL_PAYLOAD, ensure_ascii=False) + "\n以上。"
        payload = aiimport.parse_payload(text)
        self.assertEqual(len(payload["courses"]), 2)

    def test_trailing_comma_and_chinese_quotes(self):
        text = '{"sessions":[{"course":"高等数学","weekday":"周一","start_period":1,},],}'
        payload = aiimport.parse_payload(text)
        self.assertEqual(payload["sessions"][0]["course"], "高等数学")

    def test_bare_list_of_sessions(self):
        text = json.dumps([{"course": "体育", "weekday": 5, "start_period": 7}])
        payload = aiimport.parse_payload(text)
        self.assertEqual(payload["sessions"][0]["course"], "体育")

    def test_grouped_by_weekday(self):
        text = json.dumps({"sessions": {"周一": [{"course": "高数", "start_period": 1}],
                                        "周三": [{"course": "英语", "start_period": 3}]}},
                          ensure_ascii=False)
        payload = aiimport.parse_payload(text)
        weekdays = sorted(item["weekday"] for item in payload["sessions"])
        self.assertEqual(weekdays, ["周一", "周三"])

    def test_missing_json_is_error(self):
        with self.assertRaises(aiimport.AIError):
            aiimport.parse_payload("抱歉，我看不懂这张图。")

    def test_empty_sessions_and_courses_is_error(self):
        with self.assertRaises(aiimport.AIError):
            aiimport.parse_payload('{"sessions": [], "courses": []}')

    def test_numeric_weekday_and_weeks_list(self):
        payload = aiimport.parse_payload(json.dumps({
            "sessions": [{"course": "高数", "weekday": 2, "week_list": [1, 2, 3]}]
        }, ensure_ascii=False))
        session = payload["sessions"][0]
        self.assertEqual(session["weekday"], "2")
        self.assertEqual(session["weeks"], [1, 2, 3])

    def test_term_null_start_dropped(self):
        payload = aiimport.parse_payload(json.dumps({
            "term": {"name": "秋季", "start": "null"},
            "sessions": [{"course": "高数", "weekday": 1, "start_period": 1}],
        }, ensure_ascii=False))
        self.assertNotIn("start", payload["term"])
        self.assertEqual(payload["term"]["name"], "秋季")

    def test_session_without_course_dropped(self):
        payload = aiimport.parse_payload(json.dumps({
            "sessions": [{"weekday": 1, "start_period": 1},
                         {"course": "高数", "weekday": 1, "start_period": 1}],
        }, ensure_ascii=False))
        self.assertEqual(len(payload["sessions"]), 1)


class PreviewTests(unittest.TestCase):
    def test_counts(self):
        table = aiimport.preview(MODEL_PAYLOAD)
        self.assertEqual(table["course_count"], 2)
        self.assertEqual(table["session_count"], 3)
        self.assertEqual(table["weekday_count"], 3)
        rows = {row["name"]: row["sessions"] for row in table["courses"]}
        self.assertEqual(rows["高等数学"], 2)
        self.assertEqual(rows["数据结构"], 1)

    def test_course_only_in_sessions_still_listed(self):
        table = aiimport.preview({"sessions": [{"course": "体育", "weekday": 5}]})
        self.assertEqual(table["courses"][0]["name"], "体育")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        # 这些用例的语义是"机器上还没配过 AI"，所以要把真实用户配置挡在外面：
        # %APPDATA%\NailongPet\ai_config.json 一旦存在，对话模块的默认配置就不再是默认值。
        self._tmp = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {
            "APPDATA": self._tmp.name,
            "LOCALAPPDATA": self._tmp.name,
            "USERPROFILE": self._tmp.name,
            "HOME": self._tmp.name,
        })
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _write(self, folder: str, data: dict) -> Path:
        path = Path(folder) / "ai_config.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_env_config_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self._write(folder, {"api_base": "https://example.com", "api_key": "sk-1",
                                        "model": "m1"})
            with mock.patch.dict(os.environ, {aiimport.ENV_CONFIG: str(path)}):
                config, why = aiimport.find_config()
            self.assertIsNotNone(config, why)
            self.assertEqual(config.key, "sk-1")
            self.assertEqual(config.model, "m1")
            self.assertIn("NAILONGPET_AI_CONFIG", config.origin)

    def test_env_vars(self):
        env = {aiimport.ENV_BASE: "https://example.org", aiimport.ENV_KEY: "sk-env"}
        with mock.patch.dict(os.environ, env):
            config, _why = aiimport.find_config()
        self.assertIsNotNone(config)
        self.assertEqual(config.base, "https://example.org")
        self.assertEqual(config.key, "sk-env")

    def test_bad_env_file_falls_through(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ai_config.json"
            path.write_text("{不是 json", encoding="utf-8")
            with mock.patch.dict(os.environ, {aiimport.ENV_CONFIG: str(path)}):
                config, why = aiimport.find_config()
            self.assertIsNone(config)
            self.assertIn("没找到能用的 API 配置", why)

    def test_missing_config_explains_three_ways(self):
        with mock.patch.dict(os.environ, {aiimport.ENV_CONFIG: "D:/nope.json"}, clear=False):
            for name in (aiimport.ENV_BASE, aiimport.ENV_KEY):
                os.environ.pop(name, None)
            config, why = aiimport.find_config()
        self.assertIsNone(config)
        for keyword in ("data/ai_config.json", aiimport.ENV_BASE, "智能大脑"):
            self.assertIn(keyword, why)

    def test_status_says_not_configured(self):
        with mock.patch.object(aiimport, "find_config", return_value=(None, "没配置")):
            ok, detail = aiimport.status()
        self.assertFalse(ok)
        self.assertIn("未配置", detail)

    def test_describe_mentions_model_and_origin(self):
        config = aiimport.AIConfig(model="deepseek-chat", origin="对话模块配置")
        self.assertIn("deepseek-chat", config.describe())
        self.assertIn("对话模块配置", config.describe())

    def test_chat_module_config_is_found_in_repo(self):
        """仓库里有 ai对话/ai_config.py 时，应该能被发现（不 import 包里的 Qt 模块）。"""
        paths = aiimport.chat_config_paths()
        if not paths:
            self.skipTest("这个副本旁边没有 ai对话 目录")
        self.assertTrue(any(path.name == "ai_config.py" for path in paths))

    def test_chat_module_loader_returns_defaults(self):
        """真去加载对话模块的 ai_config.py：没登录也要拿到默认配置，而不是崩。"""
        if not aiimport.chat_config_paths():
            self.skipTest("这个副本旁边没有 ai对话 目录")
        data, source = aiimport._load_chat_module_config()
        self.assertIsNotNone(data, "按文件加载 ai_config.py 失败了")
        self.assertEqual(Path(source).name, "ai_config.py")
        self.assertIn("api_base", data)
        self.assertIn("model", data)
        config = aiimport._config_from_dict(data, "测试")
        self.assertTrue(config.base.startswith("http"))

    def test_save_local_config_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "ai_config.json"
            config = aiimport.AIConfig(base="https://api.example.com", key="sk-x",
                                       model="m2", timeout=33, max_tokens=2048)
            path = aiimport.save_local_config(config, target)
            self.assertEqual(path, target)
            self.assertFalse((Path(folder) / "ai_config.tmp").exists())
            data = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(data["api_key"], "sk-x")
            self.assertEqual(data["timeout"], 33)
            with mock.patch.dict(os.environ, {aiimport.ENV_CONFIG: str(target)}):
                loaded, _why = aiimport.find_config()
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.model, "m2")
            self.assertEqual(loaded.timeout, 33)
            self.assertEqual(loaded.max_tokens, 2048)

    def test_aliases_in_config_file(self):
        config = aiimport._config_from_dict(
            {"base_url": "https://a.example.com", "token": "sk-alias"}, "别名")
        self.assertEqual(config.base, "https://a.example.com")
        self.assertEqual(config.key, "sk-alias")
        self.assertEqual(config.model, aiimport.DEFAULT_MODEL)

    def test_bad_numbers_fall_back(self):
        config = aiimport._config_from_dict(
            {"api_key": "k", "timeout": "慢", "max_tokens": -1, "temperature": 9}, "怪值")
        self.assertEqual(config.timeout, aiimport.READ_TIMEOUT)
        self.assertGreater(config.max_tokens, 0)
        self.assertEqual(config.temperature, 0.1)


class RecognizeTests(ServerCase):
    def test_happy_path_with_docx(self):
        result = aiimport.recognize(DOCX, config=self.config,
                                    periods=[("08:00", "08:45"), ("08:55", "09:40")])
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.courses, 2)
        self.assertEqual(result.sessions, 3)
        self.assertEqual(result.usage["total_tokens"], 200)
        self.assertEqual(result.model, "mock-model")
        self.assertIn("高等数学", result.source_text)
        self.assertTrue(result.seconds >= 0)

        request = STATE.requests[-1]
        self.assertTrue(request["path"].endswith("/v1/chat/completions"))
        self.assertEqual(request["headers"].get("Authorization"), "Bearer test-key")
        body = request["body"]
        self.assertEqual(body["model"], "mock-model")
        self.assertFalse(body["stream"])
        prompt = body["messages"][-1]["content"]
        self.assertIn("高等数学 王建国 A201", prompt)      # 抽出来的表格内容
        self.assertIn("1. 08:00-08:45", prompt)          # 作息表
        self.assertIn("weekday", prompt)                 # 输出要求
        self.assertEqual(body["messages"][0]["role"], "system")

    def test_pdf_goes_through_same_path(self):
        result = aiimport.recognize(SAMPLES / "timetable.sample.pdf", config=self.config)
        self.assertTrue(result.ok, result.message)
        self.assertIn("MATH101", result.source_text)

    # ---- token 预算：课表 JSON 比一句聊天长 ----
    def test_small_chat_budget_is_raised(self):
        """对话模块里 max_tokens 设成 512，导入时也得给到 4096。"""
        config = aiimport.AIConfig(base=self.config.base, key="k", model="m", max_tokens=512)
        result = aiimport.recognize(DOCX, config=config)
        self.assertTrue(result.ok, result.message)
        self.assertGreaterEqual(STATE.requests[-1]["body"]["max_tokens"],
                                aiimport.IMPORT_MIN_TOKENS)

    def test_truncated_reply_is_retried_bigger(self):
        """第一次 finish_reason=length（JSON 断在中间）→ 自动放大预算再要一次。"""
        cut = json.dumps(MODEL_PAYLOAD, ensure_ascii=False)[:40]
        STATE.queue = [
            completion(cut, finish="length"),
            completion(json.dumps(MODEL_PAYLOAD, ensure_ascii=False)),
        ]
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.courses, 2)
        self.assertEqual(len(STATE.requests), 2, "应该重试一次")
        first, second = (item["body"]["max_tokens"] for item in STATE.requests)
        self.assertGreater(second, first)
        self.assertGreaterEqual(second, aiimport.IMPORT_RETRY_TOKENS)

    def test_truncated_twice_is_a_clear_error(self):
        """两次都被截断 → 别再让人对着"找不到 JSON"猜。"""
        cut = json.dumps(MODEL_PAYLOAD, ensure_ascii=False)[:40]
        STATE.queue = [completion(cut, finish="length"), completion(cut, finish="length")]
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("截断", result.message)
        self.assertEqual(len(STATE.requests), 2, "只放大重试一次，别死循环")

    def test_xlsx_goes_through_same_path(self):
        result = aiimport.recognize(SAMPLES / "timetable.sample.xlsx", config=self.config)
        self.assertTrue(result.ok, result.message)
        self.assertIn("课程信息", result.source_text)

    def test_401_is_a_key_error(self):
        STATE.status = 401
        STATE.body = {"error": {"message": "invalid api key"}}
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("API Key", result.message)
        self.assertIn("invalid api key", result.message)

    def test_500_is_a_server_error(self):
        STATE.status = 500
        STATE.body = {"error": {"message": "boom"}}
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertIn("服务端出错", result.message)

    def test_non_json_response(self):
        STATE.raw_text = "<html>代理登录页</html>"
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("不是 JSON", result.message)

    def test_model_returns_garbage(self):
        STATE.body = completion("我看不懂这份文件。")
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("JSON", result.message)

    def test_empty_choices(self):
        STATE.body = {"choices": []}
        result = aiimport.recognize(DOCX, config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("没有返回任何内容", result.message)

    def test_unsupported_file_does_not_hit_network(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "课表.pptx"
            target.write_bytes(b"x")
            result = aiimport.recognize(target, config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("不支持", result.message)
        self.assertEqual(STATE.requests, [])

    def test_missing_file(self):
        result = aiimport.recognize("D:/没有这个.pdf", config=self.config)
        self.assertFalse(result.ok)
        self.assertIn("找不到文件", result.message)

    def test_no_config_gives_short_message(self):
        with mock.patch.object(aiimport, "find_config", return_value=(None, "第一行原因\n第二行")):
            result = aiimport.recognize(DOCX)
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "第一行原因")

    def test_network_error_is_friendly(self):
        config = aiimport.AIConfig(base="http://127.0.0.1:9", key="k", model="m", timeout=2)
        # 清空代理环境：沙箱/公司机注入 http_proxy 时，requests 会把
        # 127.0.0.1:9 交给代理，拿到的是代理编造的 502 而不是拒连，
        # 「连不上」文案断言必挂（在无代理的普通终端里本可通过）。
        with mock.patch.dict(os.environ, {}, clear=True):
            result = aiimport.recognize(DOCX, config=config)
        self.assertFalse(result.ok)
        self.assertTrue("连不上" in result.message or "网络" in result.message, result.message)

    def test_urllib_fallback_works(self):
        with mock.patch.dict(sys.modules, {"requests": None}):
            result = aiimport.recognize(DOCX, config=self.config)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.sessions, 3)

    def test_truncated_file_is_warned(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "长课表.txt"
            target.write_text("高等数学 周一 1-2 节 A201\n" * 200, encoding="utf-8")
            result = aiimport.recognize(target, config=self.config, max_text=120)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any("超过 120 字" in item for item in result.warnings), result.warnings)


class ApplyTests(unittest.TestCase):
    def test_apply_recognized_writes_store_and_backs_up(self):
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder))
            service.board()                       # 先铺演示数据，好验证备份
            result = service.apply_recognized(MODEL_PAYLOAD, origin=Path("课表.docx"))
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.courses, 2)
            self.assertEqual(result.sessions, 3)
            self.assertEqual(result.source, "ai")

            board = service.board(refresh=True)
            self.assertEqual(len(board.sessions), 3)
            self.assertEqual(board.source_label, "AI 识别")
            self.assertEqual(board.term.start.isoformat(), "2026-09-07")
            self.assertEqual(board.term.weeks, 18)
            self.assertEqual(len(list((service.data_dir / "backup").glob("backup-*.json"))), 1)
            # 第 1 周周一应该有高等数学
            monday = [s for s in board.sessions_of_week(1) if s.weekday == 1]
            self.assertEqual(board.course_name(monday[0]), "高等数学")

    def test_apply_rejects_empty_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder))
            result = service.apply_recognized({"sessions": []})
            self.assertFalse(result.ok)
            self.assertIn("没有课程", result.message)

    def test_apply_rejects_non_dict(self):
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder))
            result = service.apply_recognized(["不是对象"])
            self.assertFalse(result.ok)


class PeriodTests(unittest.TestCase):
    """作息表（课节时间）的清洗、猜测。"""

    PAIRS = [("08:20", "09:05"), ("09:15", "10:00"),
             ("10:20", "11:05"), ("11:15", "12:00")]

    def test_pairs_form(self):
        raw = [list(pair) for pair in self.PAIRS]
        periods, notes = aiimport._clean_periods(raw)
        self.assertEqual(periods, [list(pair) for pair in self.PAIRS])
        self.assertEqual(notes, [])

    def test_dict_items_form(self):
        raw = [{"start": start, "end": end} for start, end in self.PAIRS]
        self.assertEqual(aiimport._clean_periods(raw)[0], [list(p) for p in self.PAIRS])

    def test_string_form(self):
        raw = ["{0}-{1}".format(start, end) for start, end in self.PAIRS]
        self.assertEqual(aiimport._clean_periods(raw)[0], [list(p) for p in self.PAIRS])

    def test_dict_of_index_is_sorted(self):
        raw = {"2": ["09:15", "10:00"], "1": ["08:20", "09:05"],
               "4": ["11:15", "12:00"], "3": ["10:20", "11:05"]}
        self.assertEqual(aiimport._clean_periods(raw)[0], [list(p) for p in self.PAIRS])

    def test_unsorted_input_gets_sorted(self):
        raw = [["11:15", "12:00"], ["08:20", "09:05"], ["10:20", "11:05"], ["09:15", "10:00"]]
        self.assertEqual(aiimport._clean_periods(raw)[0], [list(p) for p in self.PAIRS])

    def test_too_few_is_rejected_with_reason(self):
        periods, notes = aiimport._clean_periods(self.PAIRS[:2])
        self.assertIsNone(periods)
        self.assertTrue(any("太少" in item for item in notes), notes)

    def test_reversed_and_garbage_are_rejected(self):
        self.assertIsNone(aiimport._clean_periods([["09:05", "08:20"]] * 5)[0])
        self.assertIsNone(aiimport._clean_periods("08:20-09:05")[0])
        self.assertIsNone(aiimport._clean_periods(None)[0])

    def test_norm_time_forms(self):
        cases = {"8:00": "08:00", "08：00": "08:00", "0800": "08:00",
                 " 9:5 ": "09:05", "24:00": "", "abc": "", "": ""}
        for raw, expected in cases.items():
            self.assertEqual(aiimport._norm_time(raw), expected, raw)

    def test_guess_from_various_line_shapes(self):
        text = "\n".join([
            "第 1 节 08:20-09:05",
            "2、09:15~10:00",
            "| 3 | 10:20 | 11:05 |",
            "4. 11:15—12:00",
            "第 5 节 14:00-14:45",
        ])
        guessed = aiimport.guess_periods(text)
        self.assertEqual(len(guessed), 5)
        self.assertEqual(guessed[0], ["08:20", "09:05"])
        self.assertEqual(guessed[3], ["11:15", "12:00"])

    def test_guess_ignores_course_cells(self):
        """课表格子里的时间不算作息（行首没有"第几节"）。"""
        text = "\n".join([
            "| 节次 | 星期一 |",
            "| 1-2 节(08:20-10:00) | 高等数学 |",
            "| 3-4 节(10:20-11:55) | 大学英语 |",
            "WE1 08:20-10:00 MATH101 Advanced Mathematics",
        ])
        self.assertIsNone(aiimport.guess_periods(text))

    def test_guess_rejects_overlapping_times(self):
        text = "1 08:00-09:00\n2 08:30-09:30\n3 10:00-10:45\n4 11:00-11:45"
        self.assertIsNone(aiimport.guess_periods(text))

    def test_parse_payload_keeps_periods(self):
        payload = aiimport.parse_payload(json.dumps({
            "periods": [list(pair) for pair in self.PAIRS],
            "sessions": [{"course": "高等数学", "weekday": 1, "start_period": 1}],
        }, ensure_ascii=False))
        self.assertEqual(payload["periods"], [list(p) for p in self.PAIRS])

    def test_parse_payload_reports_bad_periods(self):
        notes: list[str] = []
        payload = aiimport.parse_payload(json.dumps({
            "periods": "08:20-09:05",
            "sessions": [{"course": "高等数学", "weekday": 1, "start_period": 1}],
        }, ensure_ascii=False), warnings=notes)
        self.assertNotIn("periods", payload)
        self.assertTrue(notes, "坏 periods 应该记一条提示")

    def test_preview_has_period_fields(self):
        table = aiimport.preview({"periods": [list(p) for p in self.PAIRS],
                                  "sessions": [{"course": "高数", "weekday": 1}]})
        self.assertEqual(table["period_count"], 4)
        self.assertIn("4 节", table["periods_summary"])
        self.assertIn("08:20", table["periods_summary"])

    def test_preview_without_periods(self):
        table = aiimport.preview({"sessions": [{"course": "高数", "weekday": 1}]})
        self.assertEqual(table["period_count"], 0)
        self.assertIn("没识别到", table["periods_summary"])


class PeriodRecognizeTests(ServerCase):
    """模型/文件给出的作息，怎么和课节对齐。"""

    CURRENT = [("08:00", "08:45"), ("08:55", "09:40"), ("10:00", "10:45"),
               ("10:55", "11:40")]
    NEW = [["08:20", "09:05"], ["09:15", "10:00"], ["10:20", "11:05"], ["11:15", "12:00"]]

    def _payload(self, periods=None, sessions=None):
        data = {"term": {"name": "2026 秋季", "start": "2026-09-07"},
                "courses": [{"name": "高等数学"}],
                "sessions": sessions or [{"course": "高等数学", "weekday": 1,
                                          "start_period": 1, "end_period": 2}]}
        if periods is not None:
            data["periods"] = periods
        return data

    def test_model_periods_kept(self):
        STATE.body = completion(json.dumps(self._payload(self.NEW), ensure_ascii=False))
        result = aiimport.recognize(DOCX, config=self.config, periods=self.CURRENT)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.periods, self.NEW)
        self.assertIn("作息", result.summary())

    def test_model_periods_dropped_when_too_short(self):
        """模型给的作息盖不住课表 → 弃用；文件里另有一套更全的就用文件的。"""
        sessions = [{"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 9}]
        STATE.body = completion(json.dumps(self._payload(self.NEW, sessions), ensure_ascii=False))
        result = aiimport.recognize(DOCX, config=self.config, periods=self.CURRENT)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any("只到第 4 节" in item for item in result.warnings), result.warnings)
        self.assertEqual(result.periods[0], ["08:20", "09:05"])
        self.assertEqual(len(result.periods), 12)

    def test_too_short_everywhere_keeps_settings(self):
        """模型和文件里的作息都不够 → 一条都不换。"""
        sessions = [{"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 30}]
        STATE.body = completion(json.dumps(self._payload(self.NEW, sessions), ensure_ascii=False))
        result = aiimport.recognize(DOCX, config=self.config, periods=self.CURRENT)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.periods, [])
        self.assertTrue(any("只到第 4 节" in item for item in result.warnings), result.warnings)
        self.assertTrue(any("不够覆盖第 30 节" in item for item in result.warnings), result.warnings)

    def test_periods_equal_current_are_dropped(self):
        same = [list(pair) for pair in self.CURRENT]
        STATE.body = completion(json.dumps(self._payload(same), ensure_ascii=False))
        result = aiimport.recognize(DOCX, config=self.config, periods=self.CURRENT)
        self.assertEqual(result.periods, [])
        self.assertTrue(any("一致" in item for item in result.warnings), result.warnings)

    def test_guessed_from_file_when_model_omits(self):
        STATE.body = completion(json.dumps(self._payload(), ensure_ascii=False))
        result = aiimport.recognize(DOCX, config=self.config, periods=self.CURRENT)
        self.assertTrue(result.ok, result.message)
        # 示例 docx 里写了 12 节作息（08:20 起），应该被本地抓出来
        self.assertEqual(len(result.periods), 12, result.warnings)
        self.assertEqual(result.periods[0], ["08:20", "09:05"])
        self.assertTrue(any("自动匹配" in item for item in result.warnings), result.warnings)

    def test_guessed_from_pdf_sample(self):
        STATE.body = completion(json.dumps({
            "courses": [{"name": "高等数学"}],
            "sessions": [{"course": "高等数学", "weekday": 1, "start_period": 1}],
        }, ensure_ascii=False))
        result = aiimport.recognize(SAMPLES / "timetable.sample.pdf", config=self.config,
                                    periods=self.CURRENT)
        self.assertEqual(len(result.periods), 12, result.warnings)


class PeriodApplyTests(unittest.TestCase):
    """入库时作息真的落到 settings / 课表上。"""

    PAYLOAD = {
        "term": {"name": "2026 秋季", "start": "2026-09-07", "weeks": 18},
        "periods": [["08:20", "09:05"], ["09:15", "10:00"],
                    ["10:20", "11:05"], ["11:15", "12:00"]],
        "courses": [{"name": "高等数学"}],
        "sessions": [{"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 2}],
    }

    def test_periods_written_to_settings_and_board(self):
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder))
            result = service.apply_recognized(self.PAYLOAD)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.periods, 4)
            self.assertIn("课节时间换成 4 节", result.summary())
            self.assertEqual(service.settings().periods[0], ("08:20", "09:05"))
            board = service.board(refresh=True)
            self.assertEqual(board.periods[0], ("08:20", "09:05"))
            self.assertEqual(board.period_start(1), "08:20")
            self.assertEqual(board.period_end(2), "10:00")

    def test_without_periods_settings_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder))
            before = list(service.settings().periods)
            payload = dict(self.PAYLOAD)
            payload.pop("periods")
            result = service.apply_recognized(payload)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.periods, 0)
            self.assertEqual(list(service.settings().periods), before)

    def test_times_map_through_new_periods(self):
        """文件和作息都是新的时候，"08:20-10:00" 要落到第 1-2 节。"""
        with tempfile.TemporaryDirectory() as folder:
            service = TimetableService(data_dir=Path(folder))
            payload = {
                "periods": [["08:20", "09:05"], ["09:15", "10:00"],
                            ["10:20", "11:05"], ["11:15", "12:00"]],
                "courses": [{"name": "高等数学"}],
                "sessions": [{"course": "高等数学", "weekday": 1,
                              "start": "08:20", "end": "10:00"}],
            }
            result = service.apply_recognized(payload)
            self.assertTrue(result.ok, result.message)
            session = service.board(refresh=True).sessions[0]
            self.assertEqual((session.start_period, session.end_period), (1, 2))


class MessagesTests(unittest.TestCase):
    def test_prompt_contains_periods_and_hint(self):
        messages = aiimport.build_messages("表内容", periods=[("08:00", "08:45")], hint="周三在实验楼")
        self.assertEqual(messages[0]["role"], "system")
        user = messages[1]["content"]
        self.assertIn("表内容", user)
        self.assertIn("1. 08:00-08:45", user)
        self.assertIn("周三在实验楼", user)
        self.assertIn("只输出", messages[0]["content"])

    def test_prompt_truncates_long_text(self):
        messages = aiimport.build_messages("课" * 500, max_text=100)
        user = messages[1]["content"]
        self.assertIn("后面省略", user)
        self.assertNotIn("课" * 500, user)

    def test_strip_fence_variants(self):
        self.assertEqual(aiimport.strip_fence("```json\n{\"a\":1}\n```"), '{"a":1}')
        self.assertEqual(aiimport.strip_fence('{"a":1}'), '{"a":1}')

    def test_extract_error_is_passed_through(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "x.doc"
            target.write_bytes(b"\xd0\xcf\x11\xe0")
            result = aiimport.recognize(target, config=aiimport.AIConfig(key="k"))
        self.assertFalse(result.ok)
        self.assertIn(".docx", result.message)


if __name__ == "__main__":
    unittest.main()
