"""本地工具集（local_tools，四个梯队 10 个工具）单测。

不联网：天气/词典/百科用假 requests 替身；资料库/课表用假服务注入；
长期记忆指到临时目录。calculator / get_current_time / run_python 纯本地。
"""
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue.ai_parts import local_tools
from nailongpet.dialogue.ai_client import ChatClient, TOOLS, tool_definitions

LOCAL_TOOL_NAMES = {
    "search_materials", "get_schedule", "get_current_time", "get_weather",
    "calculator", "run_python", "dict_lookup", "wiki_summary",
    "remember", "recall",
}


def _tool_call(name, args_json):
    return {"id": "call_1", "type": "function",
            "function": {"name": name, "arguments": args_json}}


class LocalRegistryTests(unittest.TestCase):
    """新工具并入注册表：定义/执行体齐全，tool_definitions 跟随。"""

    def test_local_tools_registered(self):
        self.assertTrue(LOCAL_TOOL_NAMES <= set(TOOLS))

    def test_tool_definitions_cover_local(self):
        names = {d["function"]["name"] for d in tool_definitions()}
        self.assertTrue(LOCAL_TOOL_NAMES <= names)


class CalculatorToolTests(unittest.TestCase):
    """calculator：四则/乘方/函数/容错，统统不许抛异常。"""

    def setUp(self):
        self.tool = TOOLS["calculator"]["handler"]

    def test_basic_arithmetic(self):
        self.assertEqual(self.tool({"expression": "1+2*3"}, {}), "「1+2*3」= 7")
        self.assertEqual(self.tool({"expression": "(2+3)^2"}, {}), "「(2+3)^2」= 25")
        self.assertEqual(self.tool({"expression": "10/4"}, {}), "「10/4」= 2.5")
        self.assertEqual(self.tool({"expression": "-5 + 3"}, {}), "「-5 + 3」= -2")

    def test_functions_and_constants(self):
        self.assertEqual(self.tool({"expression": "2**10"}, {}), "「2**10」= 1024")
        out = self.tool({"expression": "round(pi, 2)"}, {})
        self.assertIn("3.14", out)
        self.assertEqual(self.tool({"expression": "max(3, 7, 5)"}, {}),
                         "「max(3, 7, 5)」= 7")
        self.assertEqual(self.tool({"expression": "sqrt(4)+1"}, {}), "「sqrt(4)+1」= 3")

    def test_errors_become_messages(self):
        for expr in ("1/0", "abc+", "9**9**9", "__import__('os').getcwd()"):
            out = self.tool({"expression": expr}, {})
            self.assertIn("无法计算", out)

    def test_wrong_arity_function_gets_calc_hint_not_invalid_param(self):
        # 2026-12-03 审计：函数参数个数/类型错（TypeError）也要归到
        # 「无法计算」的改写提示；此前 TypeError 逃到调用方兜底，模型
        # 只会收到误导性的「参数无效：需要 expression」。
        for expr in ("sum(1,2)", "pow(2)", "min()", "sqrt(1,2)"):
            out = self.tool({"expression": expr}, {})
            self.assertIn("无法计算", out)
            self.assertNotIn("参数无效", out)

    def test_negative_fractional_power_is_complex(self):
        out = self.tool({"expression": "(-8) ** 0.5"}, {})
        self.assertIn("复数", out)

    def test_missing_expression_returns_none(self):
        self.assertIsNone(self.tool({}, {}))


class RunPythonToolTests(unittest.TestCase):
    """run_python：子进程执行、print 才有输出、出错回传 stderr。"""

    def setUp(self):
        self.tool = TOOLS["run_python"]["handler"]

    def test_print_result(self):
        out = self.tool({"code": "print('奶龙', 6*7)"}, {})
        self.assertIn("奶龙 42", out)
        self.assertIn("stdout", out)

    def test_error_returns_stderr(self):
        out = self.tool({"code": "1/0"}, {})
        self.assertIn("exit=", out)
        self.assertIn("ZeroDivisionError", out)

    def test_no_print_hint(self):
        out = self.tool({"code": "x = 1"}, {})
        self.assertIn("print()", out)

    def test_missing_code_returns_none(self):
        self.assertIsNone(self.tool({}, {}))


class CurrentTimeToolTests(unittest.TestCase):
    """get_current_time：报今天日期和星期。"""

    def test_contains_today(self):
        now = datetime.now()
        out = TOOLS["get_current_time"]["handler"]({}, {})
        self.assertIn(now.strftime("%Y年%m月%d日"), out)
        self.assertIn("周", out)


def _fake_board():
    """假课表：任何一天都有一节高数（第 13 周），参数与真 Board 对齐。"""

    def sessions_of_day(day=None):
        return [_fake_session()]

    def sessions_of_week(week):
        return [_fake_session()] if int(week) == 13 else []

    def day_map(week):
        return {1: [_fake_session()], 3: [_fake_session(weekday=3)]}

    def week_dates(week):
        base = date(2026, 11, 23)        # 周一起头，仅用于展示
        return [base + timedelta(days=i) for i in range(7)]

    def next_class(now=None):
        moment = (now or datetime.now()) + timedelta(hours=2)
        return _fake_session(), moment

    board = SimpleNamespace(
        sessions_of_day=sessions_of_day,
        sessions_of_week=sessions_of_week,
        day_map=day_map,
        week_dates=week_dates,
        next_class=next_class,
        current_week=lambda day=None: 13,
        total_weeks=lambda: 20,
        week_label=lambda week: "第 %d 周" % week,
        period_text=lambda s: "09:55-11:35",
        period_label=lambda s: "第 %d-%d 节" % (s.start_period, s.end_period),
        course_name=lambda s: "高等数学B",
        course_of=lambda s: SimpleNamespace(teacher="张三"),
        term=SimpleNamespace(name="2026-2027-1", start=date(2026, 9, 7)),
    )
    return board


def _fake_session(weekday=1):
    return SimpleNamespace(
        id=1, course_id=1, weekday=weekday, start_period=2, end_period=3,
        weeks="1-16", location="东1-301", teacher="", note="", source="local")


class _FakeService:
    def __init__(self, board):
        self._board = board

    def board(self, *a, **kw):
        return self._board


class ScheduleToolTests(unittest.TestCase):
    """get_schedule：按天/按周查询，走注入的假服务。"""

    def setUp(self):
        local_tools.set_services(None, _FakeService(_fake_board()))
        self.addCleanup(local_tools.reset_services)
        self.tool = TOOLS["get_schedule"]["handler"]

    def test_day_view(self):
        out = self.tool({"date": "today"}, {})
        self.assertIn("课表", out)
        self.assertIn("高等数学B", out)
        self.assertIn("东1-301", out)
        self.assertIn("张三", out)
        self.assertIn("第 13 周", out)

    def test_week_view(self):
        out = self.tool({"week": 13}, {})
        self.assertIn("第 13 周", out)
        self.assertIn("周一", out)

    def test_week_out_of_range(self):
        out = self.tool({"week": 99}, {})
        self.assertIn("超出学期范围", out)

    def test_invalid_date(self):
        out = self.tool({"date": "not-a-date"}, {})
        self.assertIn("date 参数无效", out)

    def test_no_service_degrades(self):
        local_tools.set_services(None, None)
        out = self.tool({"date": "today"}, {})
        self.assertIn("课表模块没有加载", out)


class MaterialsToolTests(unittest.TestCase):
    """search_materials：命中/未命中/服务缺失三条路。"""

    def setUp(self):
        self.tool = TOOLS["search_materials"]["handler"]

    def _inject(self, hits):
        svc = SimpleNamespace(search_hits=lambda q, limit=5: hits)
        local_tools.set_services(svc, None)
        self.addCleanup(local_tools.reset_services)

    def test_hits_formatted(self):
        self._inject([{"title": "导数公式", "course": "高等数学",
                       "kind": "md", "snippet": "d(x^n)/dx = n*x^(n-1)",
                       "path": "/data/m_1.md", "score": 3.2}])
        out = self.tool({"query": "导数"}, {})
        self.assertIn("资料库检索结果 · 导数", out)
        self.assertIn("《导数公式》（高等数学）", out)
        self.assertIn("n*x^(n-1)", out)

    def test_no_hits(self):
        self._inject([])
        out = self.tool({"query": "不存在的主题"}, {})
        self.assertIn("没有找到", out)

    def test_service_missing(self):
        local_tools.set_services(None, None)
        out = self.tool({"query": "极限"}, {})
        self.assertIn("资料库模块没有加载", out)

    def test_missing_query_returns_none(self):
        self.assertIsNone(self.tool({}, {}))


class WeatherToolTests(unittest.TestCase):
    """get_weather：假 requests 走通地理编码 + 预报两跳。"""

    def setUp(self):
        class FakeResp:
            status_code = 200

            def __init__(self, data):
                self._data = data

            def json(self):
                return self._data

        geo = {"results": [{"name": "杭州", "latitude": 30.25,
                            "longitude": 120.17}]}
        forecast = {
            "current": {"temperature_2m": 12.3, "apparent_temperature": 10.1,
                        "relative_humidity_2m": 78, "weather_code": 3,
                        "wind_speed_10m": 12.4},
            "daily": {
                "time": ["2026-11-28", "2026-11-29"],
                "weather_code": [61, 3],
                "temperature_2m_max": [15.0, 16.0],
                "temperature_2m_min": [8.0, 9.0],
                "precipitation_probability_max": [70, 20],
            },
        }
        responses = [FakeResp(geo), FakeResp(forecast)]

        def fake_get(url, params=None, timeout=None, headers=None):
            self.calls.append(url)
            return responses.pop(0)

        self.calls = []
        self.fake_requests = SimpleNamespace(get=fake_get)

    def test_weather_formatted(self):
        with mock.patch.object(local_tools, "requests", self.fake_requests):
            out = TOOLS["get_weather"]["handler"]({}, {})
        self.assertEqual(len(self.calls), 2)
        self.assertIn("【杭州天气】", out)
        self.assertIn("阴", out)
        self.assertIn("12.3°C", out)
        self.assertIn("今天（2026-11-28）", out)
        self.assertIn("小雨", out)
        self.assertIn("70%", out)

    def test_unknown_city(self):
        geo = {"results": []}

        class FakeResp:
            status_code = 200

            def json(self):
                return geo

        fake = SimpleNamespace(
            get=lambda url, params=None, timeout=None, headers=None: FakeResp())
        with mock.patch.object(local_tools, "requests", fake):
            out = TOOLS["get_weather"]["handler"]({"location": "不存在市"}, {})
        self.assertIn("没有找到城市", out)

    def test_requests_missing_degrades(self):
        with mock.patch.object(local_tools, "requests", None):
            out = TOOLS["get_weather"]["handler"]({}, {})
        self.assertIn("requests", out)


class DictWikiDegradedTests(unittest.TestCase):
    """断网/缺库时词典与百科给出人话降级，不抛异常。"""

    def test_dict_missing_requests(self):
        with mock.patch.object(local_tools, "requests", None):
            out = TOOLS["dict_lookup"]["handler"]({"word": "pet"}, {})
        self.assertIn("requests", out)

    def test_wiki_missing_requests(self):
        with mock.patch.object(local_tools, "requests", None):
            out = TOOLS["wiki_summary"]["handler"]({"title": "西湖"}, {})
        self.assertIn("requests", out)

    def test_dict_rejects_chinese(self):
        out = TOOLS["dict_lookup"]["handler"]({"word": "奶龙"}, {})
        self.assertIn("英文", out)

    def test_missing_args_return_none(self):
        self.assertIsNone(TOOLS["dict_lookup"]["handler"]({}, {}))
        self.assertIsNone(TOOLS["wiki_summary"]["handler"]({}, {}))


class MemoryToolTests(unittest.TestCase):
    """remember / recall：临时目录里的 SQLite，写读改查全覆盖。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="nailongpet-memtest-")
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "memory.db"
        patcher = mock.patch.object(local_tools, "_memory_db_path",
                                    return_value=db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.remember = TOOLS["remember"]["handler"]
        self.recall = TOOLS["recall"]["handler"]

    def test_remember_then_recall(self):
        out = self.remember({"key": "咖啡偏好", "value": "只喝美式"}, {})
        self.assertIn("已记住", out)
        got = self.recall({"key": "咖啡偏好"}, {})
        self.assertIn("只喝美式", got)
        self.assertIn("记录于", got)

    def test_remember_overwrites(self):
        self.remember({"key": "咖啡偏好", "value": "只喝美式"}, {})
        self.remember({"key": "咖啡偏好", "value": "改喝拿铁了"}, {})
        self.assertIn("拿铁", self.recall({"key": "咖啡偏好"}, {}))

    def test_recall_fuzzy_and_listing(self):
        self.remember({"key": "咖啡偏好", "value": "美式"}, {})
        self.remember({"key": "考试安排", "value": "12月20日高数期中"}, {})
        self.assertIn("考试安排", self.recall({"key": "考试"}, {}))
        every = self.recall({}, {})
        self.assertIn("长期记忆", every)
        self.assertIn("咖啡偏好", every)

    def test_recall_missing_key_lists_known(self):
        self.remember({"key": "咖啡偏好", "value": "美式"}, {})
        out = self.recall({"key": "奶茶"}, {})
        self.assertIn("没有「奶茶」", out)
        self.assertIn("咖啡偏好", out)

    def test_empty_memory(self):
        self.assertIn("还没有长期记忆", self.recall({}, {}))

    def test_missing_args_return_none(self):
        self.assertIsNone(self.remember({"key": "只有key"}, {}))
        self.assertIsNone(self.remember({}, {}))


class ExecToolIntegrationTests(unittest.TestCase):
    """经 ChatClient._exec_tool 分发：状态提示与参数校验照常生效。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.client = ChatClient({"api_key": "k", "web_search": True}, [], "hi")

    def test_calculator_via_registry(self):
        out = self.client._exec_tool(
            _tool_call("calculator", '{"expression": "6*7"}'))
        self.assertIn("= 42", out)

    def test_missing_args_get_invalid_msg(self):
        out = self.client._exec_tool(_tool_call("remember", '{"key": "只有key"}'))
        self.assertIn("参数无效", out)

    def test_status_emitted_with_args(self):
        got = []
        self.client.sig_status.connect(got.append)
        self.client._exec_tool(_tool_call("calculator",
                                          '{"expression": "1+1"}'))
        self.assertTrue(any("正在计算" in s for s in got))


if __name__ == "__main__":
    unittest.main()
