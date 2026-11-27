"""read_webpage 工具（读网页正文）单测：纯函数解析 + 工具分发。

不联网：_fetch_page_text / web_search 用 unittest.mock.patch 替换。
"""
import unittest
from unittest import mock

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_client
from nailongpet.dialogue.ai_client import (
    ChatClient, ChatError, _html_to_text,
    WEB_SEARCH_TOOLS, READ_WEBPAGE_TOOLS,
)


def _tool_call(name, args_json):
    return {"id": "call_1", "type": "function",
            "function": {"name": name, "arguments": args_json}}


class HtmlToTextTests(unittest.TestCase):
    """_html_to_text 纯函数：剥离脚本样式、解码实体、空白归一。"""

    def test_strips_script_style(self):
        html = ("<html><head><title>t</title><style>p{color:red}</style></head>"
                "<body><script>var x=1;</script><p>今天 12°C</p></body></html>")
        text = _html_to_text(html)
        self.assertIn("今天 12°C", text)
        self.assertNotIn("var x=1", text)
        self.assertNotIn("color:red", text)

    def test_head_content_excluded(self):
        html = ("<html><head><title>内部标题</title></head>"
                "<body>正文</body></html>")
        text = _html_to_text(html)
        self.assertIn("正文", text)
        self.assertNotIn("内部标题", text)

    def test_entities_decoded(self):
        html = "<p>A&amp;B&nbsp;&lt;tag&gt;&#0183;点</p>"
        self.assertIn("A&B <tag>·点", _html_to_text(html))

    def test_whitespace_normalized(self):
        html = "<p>你好</p>   <div>\n\t  世界  </div>"
        self.assertEqual(_html_to_text(html), "你好 世界")

    def test_plain_text_passthrough(self):
        self.assertEqual(_html_to_text("没有标签的文本"), "没有标签的文本")

    def test_chinese_not_split_by_tags(self):
        # 搜索摘要的高亮标签不该把中文词拆散
        html = "杭州今天<b>实时</b>天气预报"
        self.assertEqual(_html_to_text(html), "杭州今天实时天气预报")

    def test_english_words_keep_space(self):
        html = "word<span>next</span>word"
        self.assertEqual(_html_to_text(html), "word next word")


class ReadWebpageDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.client = ChatClient({"api_key": "k", "web_search": True}, [], "hi")

    def test_tools_registered(self):
        names = [t["function"]["name"]
                 for t in WEB_SEARCH_TOOLS + READ_WEBPAGE_TOOLS]
        self.assertEqual(names, ["web_search", "read_webpage"])

    def test_read_webpage_success(self):
        # 方案四：read_webpage 取全文（max_chars=None），短文不落盘直接返回
        with mock.patch.object(ai_client, "_fetch_page_text",
                               return_value="今天最高气温 23 度") as m:
            out = self.client._exec_tool(
                _tool_call("read_webpage",
                           '{"url": "https://example.com/w"}'))
        self.assertIn("https://example.com/w", out)
        self.assertIn("23 度", out)
        m.assert_called_once_with("https://example.com/w", max_chars=None)

    def test_read_webpage_invalid_url(self):
        out = self.client._exec_tool(
            _tool_call("read_webpage", '{"url": "example.com"}'))
        self.assertIn("链接无效", out)

    def test_read_webpage_failure_is_text(self):
        with mock.patch.object(
                ai_client, "_fetch_page_text",
                side_effect=ChatError("网页返回错误（HTTP 404）")):
            out = self.client._exec_tool(
                _tool_call("read_webpage", '{"url": "https://x.com/404"}'))
        self.assertIn("网页读取失败", out)
        self.assertIn("404", out)

    def test_unknown_tool_rejected(self):
        out = self.client._exec_tool(_tool_call("weather", "{}"))
        self.assertIn("参数无效", out)


class WebSearchDispatchRegressionTests(unittest.TestCase):
    """原有 web_search 分发行为不变（防改 _exec_tool 时回归）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.client = ChatClient({"api_key": "k", "web_search": True}, [], "hi")

    def test_search_success(self):
        with mock.patch.object(ai_client, "web_search",
                               return_value="1. 标题（https://a.com）"):
            out = self.client._exec_tool(
                _tool_call("web_search", '{"query": "杭州天气"}'))
        self.assertIn("网络搜索结果", out)
        self.assertIn("https://a.com", out)

    def test_search_failure_is_text(self):
        with mock.patch.object(ai_client, "web_search",
                               side_effect=ChatError("搜索请求失败")):
            out = self.client._exec_tool(
                _tool_call("web_search", '{"query": "x"}'))
        self.assertIn("搜索失败", out)

    def test_search_empty_query_rejected(self):
        out = self.client._exec_tool(_tool_call("web_search", "{}"))
        self.assertIn("参数无效", out)


if __name__ == "__main__":
    unittest.main()
