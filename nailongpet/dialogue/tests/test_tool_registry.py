"""工具注册表（方案二）+ 长文落盘 spill（方案四）单测。

不联网：read_webpage 的抓取用 mock 替换；spill 只在临时目录里读写。
"""
import time
import unittest
from unittest import mock

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_client
from nailongpet.dialogue.ai_client import (
    SPILL_DIR, SPILL_MAX_CHARS, SPILL_PAGE_CHARS, TOOLS,
    ChatClient, _spill_save, tool_definitions,
    WEB_SEARCH_TOOLS, READ_WEBPAGE_TOOLS,
)


def _tool_call(name, args_json):
    return {"id": "call_1", "type": "function",
            "function": {"name": name, "arguments": args_json}}


class RegistryIntegrityTests(unittest.TestCase):
    """注册表自检：定义与执行体一一对应，字段齐全。"""

    def test_keys_match_definition_names(self):
        for name, spec in TOOLS.items():
            self.assertEqual(spec["definition"]["function"]["name"], name)

    def test_handlers_callable_and_timeouts_positive(self):
        for spec in TOOLS.values():
            self.assertTrue(callable(spec["handler"]))
            self.assertGreater(spec["timeout_s"], 0)
            self.assertIsInstance(spec["status"], str)
            self.assertIsInstance(spec["invalid_msg"], str)

    def test_tool_definitions_lists_all(self):
        names = [d["function"]["name"] for d in tool_definitions()]
        self.assertEqual(set(names), set(TOOLS))
        self.assertEqual(len(names), len(TOOLS))

    def test_compat_aliases_unchanged(self):
        self.assertEqual([t["function"]["name"] for t in WEB_SEARCH_TOOLS],
                         ["web_search"])
        self.assertEqual([t["function"]["name"] for t in READ_WEBPAGE_TOOLS],
                         ["read_webpage"])


class WebToolToggleTests(unittest.TestCase):
    """联网开关语义修复：关联网只摘 web 三件套，本地工具恒可用。"""

    def test_include_web_false_keeps_local_tools(self):
        names = {d["function"]["name"]
                 for d in tool_definitions(include_web=False)}
        self.assertEqual(names & {"web_search", "read_webpage", "read_spill"},
                         set())
        for local in ("calculator", "run_python", "get_schedule",
                      "get_current_time", "get_weather", "remember",
                      "recall", "search_materials", "dict_lookup",
                      "wiki_summary"):
            self.assertIn(local, names)

    def test_include_web_default_full(self):
        names = {d["function"]["name"] for d in tool_definitions()}
        self.assertEqual(names, set(TOOLS))

    def test_web_search_description_delegates_weather(self):
        """web_search 描述不再把「天气」列为触发场景，交给 get_weather。"""
        desc = TOOLS["web_search"]["definition"]["function"]["description"]
        self.assertNotIn("价格、天气、", desc)      # 旧的并列触发列表已删
        self.assertIn("get_weather", desc)          # 明确指去本地天气工具


class SpillSaveTests(unittest.TestCase):
    """_spill_save：长文落盘、短文跳过、TTL 清理。"""

    @classmethod
    def setUpClass(cls):
        SPILL_DIR.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        for f in SPILL_DIR.glob("*.txt"):
            f.unlink()

    def test_short_text_not_saved(self):
        path, total = _spill_save("短文本")
        self.assertIsNone(path)
        self.assertEqual(total, 0)

    def test_long_text_saved_and_readable(self):
        text = "奶龙" * 5000            # 10000 字 > 3000
        path, total = _spill_save(text)
        self.assertIsNotNone(path)
        self.assertEqual(total, len(text))
        p = ai_client.Path(path)
        self.assertEqual(p.parent, SPILL_DIR)
        self.assertEqual(p.read_text(encoding="utf-8"), text)

    def test_same_content_reuses_file(self):
        text = "重复内容" * 2000
        p1, _ = _spill_save(text)
        p2, _ = _spill_save(text)
        self.assertEqual(p1, p2)

    def test_ttl_cleanup_removes_old_files(self):
        text = "过期内容" * 2000
        path, _ = _spill_save(text)
        old = ai_client.Path(path)
        import os
        past = time.time() - 25 * 3600          # 25 小时前 > TTL 24h
        os.utime(old, (past, past))
        other, _ = _spill_save("另一篇新长文" * 2000)
        self.assertFalse(old.exists())          # 旧文件被清理
        self.assertTrue(ai_client.Path(other).exists())


class ReadSpillToolTests(unittest.TestCase):
    """read_spill：分段读回、翻页拼回全文、路径逃逸被拒。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.client = ChatClient({"api_key": "k", "web_search": True}, [], "hi")

    def test_read_back_in_pages_roundtrip(self):
        text = "".join("第%d段。" % i for i in range(1500))   # ~6000 字
        path, _ = _spill_save(text)
        self.assertIsNotNone(path)
        pieces = []
        offset = 0
        while True:
            out = self.client._exec_tool(_tool_call(
                "read_spill",
                '{"path": %s, "offset": %d}' % ('"%s"' % path, offset)))
            if "没有更多内容" in out:
                break
            body = out.split("】\n", 1)[1]
            if body.startswith("（未完"):
                body = ""
            pieces.append(body)
            offset += SPILL_PAGE_CHARS
            if offset > len(text) + SPILL_PAGE_CHARS:
                self.fail("翻页未收敛")
        self.assertIn("第0段", pieces[0])
        self.assertIn("第1499段", "".join(pieces))

    def test_escape_paths_rejected(self):
        for bad in ("/etc/passwd", "../outside.txt",
                    str(ai_client.Path(SPILL_DIR) / ".." / "evil.txt")):
            out = self.client._exec_tool(_tool_call(
                "read_spill", '{"path": "%s"}' % bad))
            self.assertIn("路径无效", out)

    def test_missing_path_rejected(self):
        out = self.client._exec_tool(_tool_call("read_spill", "{}"))
        self.assertIn("参数无效", out)


class ReadWebpageSpillIntegrationTests(unittest.TestCase):
    """read_webpage 长文 → 落盘 → 提示里给 path/offset。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.client = ChatClient({"api_key": "k", "web_search": True}, [], "hi")

    def test_long_page_spills_with_hint(self):
        text = "正文内容" * 2000                  # 8000 字 > 3000
        with mock.patch.object(ai_client, "_fetch_page_text",
                               return_value=text):
            out = self.client._exec_tool(
                _tool_call("read_webpage", '{"url": "https://x.com/long"}'))
        self.assertIn("https://x.com/long", out)
        self.assertIn("read_spill", out)
        self.assertIn("path=", out)
        self.assertIn("offset=%d" % SPILL_MAX_CHARS, out)
        # 头部只带前 SPILL_MAX_CHARS 字
        self.assertIn("正文内容" * 10, out)

    def test_spilled_file_feeds_read_spill(self):
        text = ("尾部独有的结束语。" * 900)       # > 3000 字，尾部含标记
        with mock.patch.object(ai_client, "_fetch_page_text",
                               return_value=text):
            out = self.client._exec_tool(
                _tool_call("read_webpage", '{"url": "https://x.com/tail"}'))
        # 从提示里抠出 path，读最后一段
        import re
        m = re.search(r"path=(\S+?\.txt)", out)
        self.assertIsNotNone(m)
        tail = self.client._exec_tool(_tool_call(
            "read_spill",
            '{"path": "%s", "offset": %d}' % (m.group(1),
                                              len(text) - 100)))
        self.assertIn("尾部独有的结束语", tail)

    def test_timeout_warning_emitted(self):
        # 把 read_spill 的超时阈值临时调成 0，触发 ⏱ 提醒
        spec = TOOLS["read_spill"]
        orig = spec["timeout_s"]
        path, _ = _spill_save("超时测试" * 2000)
        spec["timeout_s"] = 0
        try:
            got = []
            self.client.sig_status.connect(got.append)
            self.client._exec_tool(_tool_call(
                "read_spill", '{"path": "%s"}' % path))
            self.assertTrue(any("⏱" in s and "read_spill" in s
                                for s in got))
        finally:
            spec["timeout_s"] = orig


if __name__ == "__main__":
    unittest.main()
