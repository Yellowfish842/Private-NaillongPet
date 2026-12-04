"""聊天气泡与 token 消耗测试：估算、usage 捕获、气泡 HTML、头像资源。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest nailongpet.dialogue.tests.test_bubbles_tokens -v
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.ai_client import _RoundState, _merge_usage, ChatClient
from nailongpet.dialogue.chat_window import (ChatWindow, _estimate_tokens,
                                             _usage_to_tokens)

FAKE_CFG = {"remember": True, "persona_prompt": "你是奶龙",
            "history_limit": 20, "api_key": "sk-test"}


class EstimateTests(unittest.TestCase):
    def test_estimate_tokens(self):
        self.assertEqual(_estimate_tokens(""), 1)
        self.assertEqual(_estimate_tokens("abcd"), 1)      # 4 * 0.25
        self.assertEqual(_estimate_tokens("十十个字十十个字十十"), 6)  # 10 字 * 0.6

    def test_usage_to_tokens_prefers_usage(self):
        t = _usage_to_tokens({"prompt_tokens": 10, "completion_tokens": 20,
                              "total_tokens": 30}, "回复")
        self.assertEqual(t, {"prompt": 10, "completion": 20, "total": 30,
                             "estimated": False})

    def test_usage_to_tokens_sums_when_total_missing(self):
        t = _usage_to_tokens({"prompt_tokens": 4, "completion_tokens": 6},
                             "回复")
        self.assertEqual(t["total"], 10)
        self.assertFalse(t["estimated"])

    def test_usage_to_tokens_estimates_without_usage(self):
        t = _usage_to_tokens(None, "你好")
        self.assertTrue(t["estimated"])
        self.assertEqual(t["total"], t["completion"])
        self.assertGreater(t["total"], 0)


class UsageCaptureTests(unittest.TestCase):
    def test_round_state_captures_usage(self):
        import json as _json
        st = _RoundState()
        st.feed_payload(_json.dumps(
            {"choices": [{"delta": {"content": "你"}}]}))
        self.assertIsNone(st.usage)
        st.feed_payload(_json.dumps({
            "choices": [{"delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 7,
                      "total_tokens": 12}}))
        self.assertEqual(st.usage["total_tokens"], 12)
        ev = st.finish_event()
        self.assertEqual(ev["usage"]["completion_tokens"], 7)

    def test_merge_usage_accumulates(self):
        acc = _merge_usage(None, {"prompt_tokens": 1, "completion_tokens": 2,
                                  "total_tokens": 3})
        acc = _merge_usage(acc, {"prompt_tokens": 10, "completion_tokens": 20,
                                 "total_tokens": 30})
        self.assertEqual(acc, {"prompt_tokens": 11, "completion_tokens": 22,
                               "total_tokens": 33})
        self.assertIsNone(_merge_usage(None, None))

    def test_chatclient_has_usage_attr(self):
        c = ChatClient({"api_key": "k"}, [], "hi")
        self.assertIsNone(c.usage)


class PlainMessagesTests(unittest.TestCase):
    def test_tokens_survive_plain_messages(self):
        msgs = [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": "答",
                 "tokens": {"prompt": 1, "completion": 2, "total": 3,
                            "estimated": False}}]
        plain = cw._plain_messages(msgs)
        self.assertEqual(plain[1]["tokens"]["total"], 3)
        self.assertNotIn("tokens", plain[0])
        plain2 = cw._plain_messages([{"role": "assistant", "content": "x"}])
        self.assertNotIn("tokens", plain2[0])


class BubbleHtmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cls._orig = (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
                     ai_config.load_config)
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"
        ai_config.load_config = lambda: dict(FAKE_CFG)

    @classmethod
    def tearDownClass(cls):
        (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
         ai_config.load_config) = cls._orig

    def setUp(self):
        cw._history_clear()
        if cw._SESSIONS_PATH.exists():
            cw._SESSIONS_PATH.unlink()

    def _win(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        return win

    def test_user_bubble_plain_text(self):
        """用户消息使用普通文字标签，不套卡片。"""
        win = self._win()
        html = win._bubble_html("user", "你好")
        self.assertIn("<b>我</b>", html)
        self.assertIn("你好", html)
        self.assertNotIn("<table", html)
        self.assertNotIn("bgcolor=", html)
        self.assertNotIn("&nbsp;&nbsp;&nbsp;&nbsp;", html)  # 旧空白占位已移除
        self.assertNotIn("🐲", html)
        win.close()

    def test_assistant_bubble_plain_text(self):
        win = self._win()
        html = win._bubble_html("assistant", "你好呀")
        self.assertIn("<b>奶龙</b>", html)
        self.assertNotIn("src=\"nailong-avatar\"", html)
        self.assertNotIn("<table", html)
        self.assertNotIn("bgcolor=", html)
        self.assertNotIn("🐲", html)
        win.close()

    def test_assistant_pending_and_error_are_plain(self):
        """流式/错误消息同样使用普通文本状态行。"""
        win = self._win()
        pending_html = win._bubble_html("assistant", "正在想", pending=True)
        self.assertIn("生成中", pending_html)
        self.assertIn("▍", pending_html)
        self.assertNotIn("<table", pending_html)
        error_html = win._bubble_html("assistant", "出错啦", error=True)
        self.assertIn("出错啦", error_html)
        self.assertNotIn("background-color", error_html)
        win.close()

    def test_assistant_and_user_use_role_labels(self):
        """两条消息都用纯文字角色标签区分。"""
        win = self._win()
        ai_html = win._bubble_html("assistant", "答")
        my_html = win._bubble_html("user", "问")
        self.assertIn("<b>奶龙</b>", ai_html)
        self.assertIn("<b>我</b>", my_html)
        self.assertNotIn("src=\"nailong-avatar\"", ai_html)
        self.assertNotIn("src=\"user-avatar\"", my_html)
        win.close()

    def test_code_block_gray_with_language_and_copy(self):
        """代码块：灰底 + 语言标签 + 复制链接，代码登记进 _code_blocks。"""
        from PyQt5.QtCore import QUrl
        win = self._win()
        text = "看代码：\n```python\nprint(1)\nprint(2)\n```\n完毕"
        html = win._bubble_html("assistant", text, message_id="mid1")
        self.assertIn('bgcolor="#fdf9ec"', html)             # 奶黄底代码表格
        self.assertIn("python", html)                        # 语言标签
        self.assertIn('href="copy:mid1:0"', html)            # 复制链接
        self.assertIn("复制代码", html)
        self.assertEqual(win._code_blocks.get("mid1"), ["print(1)\nprint(2)"])
        # 点击复制链接 → 剪贴板获得代码文本
        win._on_anchor_clicked(QUrl("copy:mid1:0"))
        self.assertEqual(QApplication.clipboard().text(), "print(1)\nprint(2)")
        win.close()

    def test_code_block_without_id_no_copy_link(self):
        """无 message_id（欢迎语等）：代码块仍灰底，但无复制链接。"""
        win = self._win()
        html = win._bubble_html("assistant", "```js\nvar a=1\n```")
        self.assertIn('bgcolor="#fdf9ec"', html)
        self.assertNotIn('href="copy:', html)
        win.close()

    def test_code_block_wraps_in_table_no_pre(self):
        """代码块用表格承载（td 内折行），不再用会溢出的 <pre>。"""
        win = self._win()
        long_code = "x = " + " + ".join(["a%d" % k for k in range(40)])
        html = win._bubble_html(
            "assistant", "```\n%s\n```" % long_code, message_id="mid9")
        self.assertNotIn("<pre", html)
        self.assertIn('bgcolor="#fdf9ec"', html)
        self.assertEqual(win._code_blocks.get("mid9"), [long_code])
        win.close()

    def test_token_line_shown(self):
        win = self._win()
        html = win._bubble_html(
            "assistant", "你好呀",
            tokens={"prompt": 10, "completion": 20, "total": 30,
                    "estimated": False})
        self.assertIn("本次消耗 30 tokens（提问 10 + 回复 20）", html)
        win.close()

    def test_token_line_estimated(self):
        win = self._win()
        html = win._bubble_html(
            "assistant", "你好呀",
            tokens={"prompt": 0, "completion": 5, "total": 5,
                    "estimated": True})
        self.assertIn("本次回复约消耗 5 tokens", html)
        win.close()

    def test_token_line_hidden_without_tokens(self):
        win = self._win()
        html = win._bubble_html("assistant", "你好呀")
        self.assertNotIn("⚡", html)
        win.close()

    def test_avatar_resource_registered(self):
        win = self._win()
        from PyQt5.QtCore import QUrl
        from PyQt5.QtGui import QTextDocument
        res = win._view.document().resource(
            QTextDocument.ImageResource, QUrl("nailong-avatar"))
        self.assertFalse(res.isNull())
        win.close()


class StreamingRewriteTests(unittest.TestCase):
    """渲染式流式重画的文档完整性：区间逐帧精确、零残留。

    回归背景（2026-11-28 用户报告）：旧实现用 QTextBrowser.append()
    重画流式气泡，append 只在「末块非空」时补段落分隔，而区间起点按
    previous_end+1 估算——用户气泡（表格）后必有隐式空末块，导致每帧
    重画残留一个空段落，长回复气泡前堆积大量空行；且 append 内部
    ensureCursorVisible 会把视口反复拽到底部，用户无法上翻。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cls._orig = (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
                     ai_config.load_config)
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"
        ai_config.load_config = lambda: dict(FAKE_CFG)

    @classmethod
    def tearDownClass(cls):
        (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
         ai_config.load_config) = cls._orig

    def setUp(self):
        cw._history_clear()
        if cw._SESSIONS_PATH.exists():
            cw._SESSIONS_PATH.unlink()

    def _win(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        return win

    def _blocks(self, doc):
        blocks, b = [], doc.firstBlock()
        while b.isValid():
            blocks.append(b.text())
            b = b.next()
        return blocks

    def test_streaming_rewrite_no_blank_block_accumulation(self):
        """连续重画 20 帧：文档块数稳定、气泡紧贴上一条消息无空行。

        旧实现每帧残留一个空段落（气泡前的空行随流式无限堆积），
        这里以「气泡首块与前方最近非空块的间隔」为直接度量。
        """
        win = self._win()
        try:
            win._append_bubble("user", "你好")
            doc = win._view.document()
            win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)

            def gap_before_bubble():
                """气泡首块与前方最近非空块之间的空块数。"""
                b = doc.findBlock(win._stream_bubble_start)
                gap = 0
                prev = b.previous()
                while prev.isValid() and not prev.text().strip():
                    gap += 1
                    prev = prev.previous()
                return gap

            counts, gaps = [], []
            for frame in range(20):
                win._full_reply = "回答内容第%d行" % frame
                win._stream_pending_text = "x"
                win._stream_last_rewrite = 0.0   # 绕过 120ms 节流
                win._rewrite_pending_bubble()
                counts.append(doc.blockCount())
                gaps.append(gap_before_bubble())
            # 块数与空行间隔必须逐帧稳定（旧实现每帧各 +1）
            self.assertEqual(counts[-1], counts[4],
                             "重画导致文档块数持续增长：%s" % counts)
            self.assertLessEqual(counts[-1], 15)
            self.assertEqual(gaps[-1], gaps[4],
                             "气泡前空行持续增多：%s" % gaps)
            self.assertEqual(gaps[-1], 0,
                             "气泡与上一条消息之间有空行：%s" % gaps)
            # 气泡内容完整、区间起点精确落在内容上
            plain = doc.toPlainText()
            self.assertIn("回答内容第19行", plain)
            region = plain[win._stream_bubble_start:win._stream_end]
            self.assertIn("回答内容第19行", region)
        finally:
            win.close()

    def test_streaming_rewrite_never_calls_view_append(self):
        """重画不得走 QTextBrowser.append：其内部 ensureCursorVisible
        会强制视口到底部，剥夺用户流式期间的上翻能力。"""
        win = self._win()
        try:
            win._append_bubble("user", "你好")
            win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
            original = win._view.append
            def _forbid(_html):
                raise AssertionError("流式重画不应调用 view.append")
            win._view.append = _forbid
            try:
                for frame in range(3):
                    win._full_reply = "内容%d" % frame
                    win._stream_pending_text = "x"
                    win._stream_last_rewrite = 0.0
                    win._rewrite_pending_bubble()
            finally:
                win._view.append = original
        finally:
            win.close()

    def test_replace_pending_bubble_clean_final_document(self):
        """完成后整泡替换：回复紧贴上一条消息、内容完整无吞并。"""
        win = self._win()
        try:
            win._append_bubble("user", "你好")
            win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
            for frame in range(10):
                win._full_reply = "流式内容%d" % frame
                win._stream_pending_text = "x"
                win._stream_last_rewrite = 0.0
                win._rewrite_pending_bubble()
            win._replace_pending_bubble("最终回答")
            doc = win._view.document()
            self.assertIn("最终回答", doc.toPlainText())
            blocks = self._blocks(doc)
            i_user = next(i for i, t in enumerate(blocks)
                          if t.strip() == "你好")
            i_ai = next(i for i, t in enumerate(blocks)
                        if "奶龙" in t and i > i_user)
            self.assertEqual(i_ai - i_user, 1,
                             "回复气泡前残留空行：%r" % blocks)
        finally:
            win.close()

    def test_history_rerender_preserves_messages(self):
        """历史重画走同一插入路径：多条消息依次入档、无相互吞并。"""
        win = self._win()
        try:
            win._history_view_messages = [
                {"role": "user", "text": "问题一"},
                {"role": "assistant", "text": "回答一", "id": "a1"},
                {"role": "user", "text": "问题二"},
                {"role": "assistant", "text": "回答二", "id": "a2"},
            ]
            win._render_native_history()
            plain = win._view.document().toPlainText()
            for piece in ("问题一", "回答一", "问题二", "回答二"):
                self.assertIn(piece, plain)
        finally:
            win.close()


class StreamingIncrementalRenderTests(unittest.TestCase):
    """流式增量渲染（2026-11-28 滚动卡顿修复）。

    回归背景：流式期间每帧对全文跑 _md_html（逐字符扫描 + 多趟正则），
    长回复单帧 O(全文)、累计 O(n²)，UI 线程被周期性卡住，滚轮事件
    排队合并 → 模型输出时上下滚动卡顿。修复为「稳定前缀缓存 + 每帧
    只渲染活跃尾部」+ 自适应节流 + 合并重绘。
    """

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cls._orig = (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
                     ai_config.load_config)
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"
        ai_config.load_config = lambda: dict(FAKE_CFG)

    @classmethod
    def tearDownClass(cls):
        (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
         ai_config.load_config) = cls._orig

    def setUp(self):
        cw._history_clear()
        if cw._SESSIONS_PATH.exists():
            cw._SESSIONS_PATH.unlink()

    def _win(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        return win

    def test_safe_boundary_only_at_safe_line_ends(self):
        # 定稿边界恒落在「空行/纯文本行/闭合围栏·公式」行尾（下标为
        # 换行后的下一个行首）；绝不落进列表/表格/未闭合围栏/公式内部
        f = ChatWindow()._stream_safe_boundary
        self.assertEqual(f(""), 0)
        # 纯文本行行尾可切（细化到行级，长段落不再整段重渲染）
        self.assertEqual(f("第一段\n第二段"), 4)
        self.assertEqual(f("第一段\n第二段\n"), 8)
        # 未闭合围栏内部不可切
        self.assertEqual(f("```py\nx=1\n"), 0)
        # 闭合围栏行尾可切（``` 行换行后 = 14）
        self.assertEqual(f("```py\nx=1\n```\ntail"), 14)
        # 未闭合展示公式不可切
        self.assertEqual(f("$$\nx +\n"), 0)
        # 含展示公式定界符的行本身不切（保守）：闭合 $$ 行尾紧跟的 tail
        # 还没换行 → 整块留在尾部（0，瞬时态）；tail 行一旦有换行，边界
        # 立即跨过整个公式块定稿到该换行后（$$\nx\n$$\ntail\n = 13）。
        # 即公式块在「其后第一行纯文本换行」时定稿，长公式不会每帧重渲。
        self.assertEqual(f("$$\nx\n$$\ntail"), 0)
        self.assertEqual(f("$$\nx\n$$\ntail\n"), 13)
        # 公式内出现围栏：合并中止，不得切进围栏
        self.assertEqual(f("$$\na\n```\nb\n"), 0)
        # 列表整块不切（生长中的列表留在尾部，只切到空行行尾）
        self.assertEqual(f("前言\n\n- 甲\n- 乙"), 4)     # 空行后（列表前）
        # 表格整块不切（表头/分隔/表体都在尾部）
        self.assertEqual(f("说明\n| a | b |\n| - | - |\n| 1 | 2 |"), 3)

    def test_boundary_never_splits_blocks(self):
        """任意含表格/列表/公式的文本：边界左侧单独渲染 + 右侧渲染
        == 整段渲染（按纯文本等价），证明定稿从不把跨行块拆坏。"""
        win = ChatWindow()
        from PyQt5.QtGui import QTextDocument
        from nailongpet.dialogue.markdown_render import _md_html

        def as_plain(html):
            d = QTextDocument()
            d.setHtml(html)
            return d.toPlainText()

        samples = [
            "前言\n\n- 甲\n- 乙\n\n收尾",
            "说明\n| a | b |\n| - | - |\n| 1 | 2 |\n后文",
            "文字 $$\nx^2\n$$ 更多\n\n段落二",
            "段落\n```py\nprint(1)\n```\n之后",
        ]
        for text in samples:
            cut = win._stream_safe_boundary(text)
            left = text[:cut][:-1] if text[:cut].endswith("\n") \
                else text[:cut]
            joined = as_plain(_md_html(left) + _md_html(text[cut:]))
            self.assertEqual(joined, as_plain(_md_html(text)),
                             "定稿把块拆坏了：%r cut=%d" % (text, cut))

    def test_prefix_rendered_once_and_tail_only_afterwards(self):
        """前缀稳定后不再重渲染：每帧只把「增量尾部」送进渲染器。"""
        win = self._win()
        try:
            win._append_bubble("user", "你好")
            win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
            texts = []
            orig = win._math_markdown_html

            def counting(text, code_key=None, code_sink=None,
                         math_images=True):
                texts.append(text or "")
                return orig(text, code_key=code_key, code_sink=code_sink,
                            math_images=math_images)

            win._math_markdown_html = counting
            try:
                reply = "第一段落"
                for frame in range(6):
                    if frame == 2:
                        reply += "\n\n第二段落"       # 空行 → 前缀稳定
                    elif frame > 2:
                        reply += "长" * frame          # 尾部继续生长
                    win._full_reply = reply
                    win._stream_pending_text = "x"
                    win._stream_last_rewrite = 0.0    # 绕过节流
                    win._rewrite_pending_bubble()
            finally:
                win._math_markdown_html = orig
            prefix = "第一段落\n"   # 渲染前去掉边界换行（防幻影空行）
            # 前缀只渲染一次；之后的帧全是尾部增量（不再含前缀内容）
            self.assertEqual(texts.count(prefix), 1, texts)
            for t in texts[texts.index(prefix) + 1:]:
                self.assertNotIn("第一段落", t,
                                 "前缀稳定后仍有整段重渲染:%s" % texts)
            # 内容完整上屏
            plain = win._view.document().toPlainText()
            self.assertIn("第一段落", plain)
            self.assertIn("第二段落", plain)
            self.assertIn("长长长长长", plain)
        finally:
            win.close()

    def test_incremental_output_identical_to_full_render(self):
        """同一段流式文本：增量渲染上屏结果与整段一次性渲染逐字一致。"""
        win = self._win()
        try:
            # 从空白文档搭出相同前缀（去掉 __init__ 渲染的问候卡），
            # 两份文档只在「流式增量 vs 一次性渲染」上有差异
            win._view.clear()
            win._ensure_avatar_resource()
            win._append_bubble("user", "问")
            win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
            full = ("标题段\n\n```py\nprint(1)\n```\n\n- 列表甲\n- 列表乙\n\n"
                    "结尾段落 $x^2$ 继续")
            for i in range(3, len(full) + 3, 3):
                win._full_reply = full[:i]
                win._stream_pending_text = "x"
                win._stream_last_rewrite = 0.0
                win._rewrite_pending_bubble()
            incremental = win._view.document().toPlainText()
            # 参照：同样前缀（用户气泡）+ 整段一次性渲染的待回复气泡
            win._reset_stream_pending()
            win._view.clear()
            win._ensure_avatar_resource()
            win._append_bubble("user", "问")
            win._append_html_region(win._bubble_html(
                "assistant", full, pending=True))
            reference = win._view.document().toPlainText()
            self.assertEqual(incremental, reference)
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
