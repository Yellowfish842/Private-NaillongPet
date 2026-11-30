"""MathJax SVG 公式渲染管线测试：切分器、渲染、气泡内嵌与回退。

运行：
    QT_QPA_PLATFORM=offscreen QTWEBENGINE_DISABLE_SANDBOX=1 python -m unittest \
        nailongpet.dialogue.tests.test_math_render -v
"""
import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QUrl, Qt
from PyQt5.QtGui import QTextDocument
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue import math_render
from nailongpet.dialogue.chat_window import ChatWindow

needs_engine = unittest.skipUnless(math_render.available(),
                                   "MathJax 渲染引擎不可用")


class SplitMathTests(unittest.TestCase):
    def test_inline_and_text(self):
        segs = math_render.split_math("速度 $v=at$ 很快")
        self.assertEqual(segs, [("text", "速度 "), ("inline", "v=at"),
                                ("text", " 很快")])

    def test_block_multiline(self):
        segs = math_render.split_math("前文\n\n$$\nE=mc^2\n$$\n\n后文")
        self.assertEqual(segs[0], ("text", "前文\n\n"))
        self.assertEqual(segs[1], ("block", "\nE=mc^2\n"))
        self.assertEqual(segs[2], ("text", "\n\n后文"))

    def test_paren_delimiters(self):
        segs = math_render.split_math(r"a \(x^2\) b \[y_1\] c")
        kinds = [k for k, _ in segs]
        self.assertEqual(kinds, ["text", "inline", "text", "block", "text"])
        self.assertEqual(segs[1], ("inline", "x^2"))
        self.assertEqual(segs[3], ("block", "y_1"))

    def test_escaped_dollar(self):
        segs = math_render.split_math(r"价格 \$5 与 $x$")
        self.assertEqual(segs, [("text", "价格 $5 与 "), ("inline", "x")])

    def test_code_fence_isolated(self):
        segs = math_render.split_math("```\n$a$\n```\n$b$")
        self.assertEqual(segs, [("text", "```\n$a$\n```\n"),
                                ("inline", "b")])

    def test_inline_code_isolated(self):
        segs = math_render.split_math("`$a$` 加 $b$")
        self.assertEqual(segs, [("text", "`$a$` 加 "), ("inline", "b")])

    def test_currency_not_math(self):
        self.assertEqual(math_render.split_math("花了 $1,000 元"),
                         [("text", "花了 $1,000 元")])
        self.assertEqual(math_render.split_math("只要 $5"),
                         [("text", "只要 $5")])

    def test_unclosed_stays_text(self):
        self.assertEqual(math_render.split_math("开头 $x^2 就没了"),
                         [("text", "开头 $x^2 就没了")])

    def test_inline_not_cross_line(self):
        self.assertEqual(math_render.split_math("$a\nb$"),
                         [("text", "$a\nb$")])


class MathJaxRenderTests(unittest.TestCase):
    """渲染引擎：覆盖矩阵/cases/aligned 等完整 LaTeX 数学。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    @needs_engine
    def test_basic_formula_returns_png_and_caches(self):
        out1 = math_render.render_png("x^2")
        self.assertIsNotNone(out1)
        png, w, h = out1
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(w, 4)
        self.assertGreater(h, 4)
        out2 = math_render.render_png("x^2")
        self.assertIs(out1, out2)          # LRU 命中同一结果对象

    @needs_engine
    def test_matrix_and_cases_render(self):
        # matplotlib 不支持、必须走 MathJax 的复杂公式
        for latex in (r"\begin{pmatrix}1&2\\3&4\end{pmatrix}",
                      r"\begin{cases} x>0 \\ x<1 \end{cases}",
                      r"\begin{aligned} a&=b \\ c&=d \end{aligned}",
                      r"\text{动能}=\frac{1}{2}mv^2"):
            out = math_render.render_png(latex, display=True)
            self.assertIsNotNone(out, "未能渲染: %s" % latex)
            self.assertTrue(out[0].startswith(b"\x89PNG"))

    @needs_engine
    def test_color_changes_key(self):
        a = math_render.render_png("a+b", color=math_render.COLOR_ASSISTANT)
        b = math_render.render_png("a+b", color=math_render.COLOR_USER)
        self.assertIsNot(a, b)

    @needs_engine
    def test_invalid_tex_falls_back_to_none(self):
        # MathJax merror 检测：非法命令转失败，由上层回退原文
        self.assertIsNone(math_render.render_png(r"\badcommandx{\frac}"))

    @needs_engine
    def test_prewarm_renders_uncached_only(self):
        math_render.render_png("pw-known")
        n = math_render.prewarm("已知 $pw-known$ 未知 $pw-new$ 未知2 $pw-new2$",
                                limit=8)
        self.assertEqual(n, 2)
        self.assertIsNotNone(math_render.render_png("pw-new"))
        self.assertIsNotNone(math_render.render_png("pw-new2"))

    @needs_engine
    def test_display_formula_is_bigger_than_inline(self):
        _p, wi, hi = math_render.render_png("x^2", display=False)
        _p2, wb, hb = math_render.render_png("x^2", display=True)
        self.assertGreaterEqual(hb, hi)    # 块级公式显示更大


class NativeBubbleMathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        import tempfile
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"

    def setUp(self):
        cw._history_clear()
        self.win = ChatWindow()
        self.win._cfg = {"remember": True, "persona_prompt": "",
                         "history_limit": 20}

    def tearDown(self):
        self.win.close()
        cw._history_clear()

    def _doc(self):
        return self.win._view.document()

    def _key(self, latex, display=False, color=math_render.COLOR_ASSISTANT):
        return "math:" + math_render.cache_key(latex, display, color)

    @needs_engine
    def test_assistant_bubble_embeds_math_image(self):
        self.win._append_bubble("assistant", "答案是 $x^2+1$ 哦", ghost=False)
        html = self._doc().toHtml()
        self.assertIn("math:", html)
        self.assertIn("答案是", html)
        res = self._doc().resource(QTextDocument.ImageResource,
                                   QUrl(self._key("x^2+1")))
        self.assertFalse(res.isNull())

    @needs_engine
    def test_block_math_centered_div(self):
        self.win._append_bubble("assistant", "$$\nE=mc^2\n$$", ghost=False)
        self.assertIn("align=\"center\"", self._doc().toHtml())
        res = self._doc().resource(
            QTextDocument.ImageResource,
            QUrl(self._key("\nE=mc^2\n", display=True)))
        self.assertFalse(res.isNull())

    @needs_engine
    def test_code_fence_dollar_not_converted(self):
        self.win._append_bubble("assistant", "```\n$a$\n```", ghost=False)
        self.assertNotIn("math:", self._doc().toHtml())
        self.assertIn("$a$", self._doc().toPlainText())

    @needs_engine
    def test_user_message_math_uses_user_color(self):
        self.win._append_bubble("user", "帮我算 $9+1$")
        res = self._doc().resource(
            QTextDocument.ImageResource,
            QUrl(self._key("9+1", color=math_render.COLOR_USER)))
        self.assertFalse(res.isNull())

    @needs_engine
    def test_fallback_keeps_raw_latex_when_render_fails(self):
        orig = math_render.render_png
        math_render.render_png = lambda *a, **k: None
        try:
            self.win._append_bubble("assistant", "矩阵 $A$ 见下", ghost=False)
        finally:
            math_render.render_png = orig
        html = self._doc().toHtml()
        self.assertNotIn("math:", html)
        self.assertIn("$A$", self._doc().toPlainText())

    @needs_engine
    def test_streaming_shows_latex_then_math_on_finish(self):
        """渲染式流式：增量先渲染再上屏；流式中公式显示为原始 LaTeX
        高亮（不做 WebEngine 位图渲染——重入会压垮 UI 线程，真机死机），
        完成后公式渲染成内嵌图片。"""
        self.win._append_bubble("assistant", "", pending=True)
        self.win._on_delta("流式中 $x$")
        self.win._flush_streaming_bubble()   # 手动触发定时器干的事
        self.assertIn("流式中", self._doc().toPlainText())
        self.assertIn("$x$", self._doc().toPlainText())   # 原始 LaTeX 显示
        self.assertNotIn("math:", self._doc().toHtml())
        # 完成后（_finish_reply 的 replace 路径）公式变成内嵌图片
        self.win._full_reply = "流式中 $x$"
        self.win._replace_pending_bubble("流式中 $x$")
        self.assertIn("math:", self._doc().toHtml())

    @needs_engine
    def test_native_streaming_finish_registers_reply(self):
        """native 流式完成：replace + history append 与 _finish_reply 一致。"""
        self.win._append_bubble("assistant", "", pending=True)
        self.win._on_delta("生成中")
        self.win._full_reply = "最终回复"
        reply_view_index = self.win._stream_view_index
        self.win._replace_pending_bubble(self.win._full_reply)
        self.win._history.append({"role": "assistant",
                                  "content": self.win._full_reply})
        self.win._sync_reply_history_indices()
        self.win._register_reply_message(reply_view_index)
        text = self.win._view.document().toPlainText()
        self.assertIn("最终回复", text)
        self.assertIn("⧉ 复制", text)          # 独立动作按钮（多选已移除）
        self.assertIn("删除", text)
        self.assertEqual(len(self.win._reply_history_indices), 1)

    @needs_engine
    def test_re_render_history_reregisters_resources(self):
        self.win._history = [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "答 $g^2$"},
        ]
        self.win._render_history()          # clear() 会清掉资源，需重新注册
        res = self._doc().resource(QTextDocument.ImageResource,
                                   QUrl(self._key("g^2")))
        self.assertFalse(res.isNull())


class LazyImportOrderTests(unittest.TestCase):
    """真机入口回归：先建 QApplication、后懒加载公式模块时仍能渲染。

    统一入口/基础入口都在 main() 里才创建 QApplication，聊天窗口由
    pet_window._ensure_chat 懒加载。若 WebEngine 首次导入发生在
    QApplication 之后，公式会静默退化为纯文本（历史 bug）。
    """

    def _run(self, body):
        import subprocess
        import sys
        root = Path(__file__).resolve().parents[3]
        code = (
            "import os, sys\n"
            "os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')\n"
            "os.environ.setdefault('QTWEBENGINE_DISABLE_SANDBOX', '1')\n"
            "sys.path.insert(0, %r)\n" % str(root)
            + body
        )
        return subprocess.run([sys.executable, "-c", code],
                              capture_output=True, text=True, timeout=180)

    @needs_engine
    def test_lazy_import_after_app_still_renders(self):
        # 场景1（app.py 同款）：WebEngine 在 QApplication 之前导入一次，
        # 之后懒加载 import dialogue 时模块已缓存，必须仍可用且能渲染。
        proc = self._run(
            "from PyQt5 import QtWebEngineWidgets  # noqa\n"
            "from PyQt5.QtWidgets import QApplication\n"
            "app = QApplication([])   # 必须保留引用，否则 app 被回收\n"
            "from nailongpet.dialogue import math_render\n"
            "assert math_render._QTWEBENGINE, 'lazy import lost engine'\n"
            "r = math_render.render_png('x^2')\n"
            "assert r is not None, 'render_png failed after lazy import'\n"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    @needs_engine
    def test_share_opengl_flag_allows_post_app_import(self):
        # 场景2（兜底）：创建 QApplication 前设置 AA_ShareOpenGLContexts，
        # WebEngine 完全在 app 之后才懒加载也必须可用。
        proc = self._run(
            "from PyQt5.QtCore import Qt\n"
            "from PyQt5.QtWidgets import QApplication\n"
            "QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)\n"
            "app = QApplication([])   # 必须保留引用，否则 app 被回收\n"
            "from nailongpet.dialogue import math_render\n"
            "assert math_render._QTWEBENGINE, 'flag path lost engine'\n"
            "r = math_render.render_png('a+b')\n"
            "assert r is not None, 'render_png failed on flag path'\n"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


class MarkdownTableTests(unittest.TestCase):
    """Markdown 表格渲染：边框、表头、对齐、补齐（修复无边框不整齐问题）。"""

    def test_table_html_has_border_and_header(self):
        html = cw._md_html("| A | B |\n| --- | --- |\n| 1 | 2 |")
        self.assertIn('border="1"', html)
        self.assertIn('bordercolor="#f0e2b6"', html)
        self.assertIn("<th", html)
        self.assertIn('bgcolor="#fdf3d9"', html)

    def test_table_alignment_markers(self):
        html = cw._md_html(
            "| A | B | C |\n| :--- | :---: | ---: |\n| 1 | 2 | 3 |")
        self.assertIn('<td align="center"', html)
        self.assertIn('<td align="right"', html)
        # 左对齐（默认）不写 align 属性
        plain_td = '<td style="font-size:12px;">1</td>'
        self.assertIn(plain_td, html)

    def test_table_pads_and_truncates_cells(self):
        # 短行补空单元格、长行截断，保证每行列数一致
        html = cw._md_html("| A | B | C |\n| --- | --- | --- |\n"
                           "| 1 |\n| 4 | 5 | 6 | 7 |")
        self.assertEqual(html.count("<td"), 6)   # 2 行 x 3 列
        self.assertNotIn("7</td>", html)         # 超出表头列数的被截断

    def test_separator_row_not_data(self):
        import re
        html = cw._md_html("| A | B |\n| --- | --- |\n| 1 | 2 |")
        # 分隔行的连字符不应出现在任何单元格文本中
        cells = re.findall(r"<t[dh][^>]*>([^<]*)</t[dh]>", html)
        self.assertEqual(cells, ["A", "B", "1", "2"])

    def test_renders_as_qtexttable_with_border(self):
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        old_hist = cw._HISTORY_PATH
        old_sess = cw._SESSIONS_PATH
        old_sdir = cw._SESSIONS_DIR
        cw._HISTORY_PATH = tmp / "chat_history.json"
        cw._SESSIONS_PATH = tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = tmp / "sessions_arch"
        try:
            cw._history_clear()
            win = ChatWindow()
            win._append_bubble(
                "assistant",
                "对照表：\n\n| 名称 | 值 |\n| :--- | ---: |\n| 动能 | 12 |",
                ghost=False)
            from PyQt5.QtGui import QTextTableFormat, QTextFrame

            def all_tables(frame):
                found = []
                for f in frame.childFrames():
                    if isinstance(f.format(), QTextTableFormat):
                        found.append(f)
                    found.extend(all_tables(f))
                return found

            # 消息现在包在白色卡片容器里，Markdown 表格嵌在容器内：
            # 深度优先遍历的最后一张表就是消息内的 Markdown 表格。
            tables = all_tables(win._view.document().rootFrame())
            self.assertGreaterEqual(len(tables), 2)
            md_table = tables[-1]
            fmt = md_table.format()
            self.assertEqual(fmt.border(), 1.0)
            self.assertEqual(fmt.borderBrush().color().name(), "#f0e2b6")
            self.assertEqual(md_table.columns(), 2)
            # 表头单元格带底色
            cell = md_table.cellAt(0, 0)
            self.assertNotEqual(cell.format().background().style(),
                                Qt.NoBrush)
            win.close()
        finally:
            cw._HISTORY_PATH = old_hist
            cw._SESSIONS_PATH = old_sess
            cw._SESSIONS_DIR = old_sdir
            cw._history_clear()


if __name__ == "__main__":
    unittest.main()
