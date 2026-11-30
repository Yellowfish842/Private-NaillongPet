"""markdown_render 纯模块（方案九 9.1）单测：零 Qt 依赖、纯函数。"""
import unittest

from nailongpet.dialogue.markdown_render import (
    _display_width, _esc_html, _fit_display_width, _is_table_sep,
    _md_html, _md_inline, _split_row, _table_aligns,
)


class EscAndWidthTests(unittest.TestCase):

    def test_esc_html(self):
        self.assertEqual(_esc_html("a<b>&c"), "a&lt;b&gt;&amp;c")

    def test_display_width_cjk_is_two(self):
        self.assertEqual(_display_width("你好"), 4)
        self.assertEqual(_display_width("ab"), 2)
        self.assertEqual(_display_width("你a"), 3)

    def test_fit_display_width_truncates(self):
        self.assertEqual(_fit_display_width("abcdef", 4), "abc…")
        self.assertEqual(_fit_display_width("你好世界啊", 6), "你好…")
        self.assertLessEqual(_display_width(_fit_display_width("很长" * 20, 8)), 8)


class InlineTests(unittest.TestCase):

    def test_bold_italic(self):
        self.assertIn("<b>重要</b>", _md_inline(_esc_html("**重要**开头")))
        self.assertIn("<i>斜体</i>", _md_inline(_esc_html("*斜体*")))

    def test_inline_code_protected(self):
        out = _md_inline(_esc_html("看 `a**b**c` 这里"))
        self.assertIn("<code", out)
        self.assertIn("a**b**c", out)          # 代码内容不被加粗改写

    def test_link(self):
        out = _md_inline(_esc_html("[点这](https://x.com/a)"))
        self.assertIn('href="https://x.com/a"', out)
        self.assertIn("点这", out)


class TableTests(unittest.TestCase):

    def test_is_table_sep(self):
        self.assertTrue(_is_table_sep("| --- | :---: |"))
        self.assertTrue(_is_table_sep("--- | ---"))
        self.assertFalse(_is_table_sep("| a | b |"))
        self.assertFalse(_is_table_sep("普通文本"))

    def test_split_row(self):
        self.assertEqual(_split_row("| A | B |"), ["A", "B"])
        self.assertEqual(_split_row("A | B"), ["A", "B"])

    def test_table_aligns(self):
        self.assertEqual(_table_aligns("| :--- | :---: | ---: |"),
                         ["left", "center", "right"])


class MdHtmlTests(unittest.TestCase):

    def test_heading(self):
        html = _md_html("## 标题")
        self.assertIn("font-weight:600", html)
        self.assertIn("标题", html)

    def test_hash_like_lines_do_not_hang(self):
        """以 # 开头却非标题的行不得让 _md_html 死循环（流式卡顿回归锁）。

        「普通文本行」收集循环旧实现遇到首行 startswith("#")（但标题正则
        要求 `#{1,6}\\s+` 不匹配，如裸 "#"/"#hashtag"/"#1"/"#######"）时
        第一次迭代即 break 且不推进 i，外层 while 永不前进 → 无限循环。
        流式生成标题时首个 token 必是裸 "#"，真机表现为整窗卡死。
        用 alarm 兜底：若回退成死循环则快速失败，不拖挂整个测试套件。
        """
        import signal

        def _on_alarm(signum, frame):
            raise AssertionError("_md_html 死循环（标题式行首未推进）")

        old = signal.signal(signal.SIGALRM, _on_alarm)
        try:
            for s in ("#", "#hashtag", "#1 is best", "####### x",
                      "TODO #5 done", "a\n#\n", "# 标题\nx"):
                signal.alarm(5)
                try:
                    html = _md_html(s)
                finally:
                    signal.alarm(0)
                self.assertIsInstance(html, str)
        finally:
            signal.signal(signal.SIGALRM, old)
        # 裸 # 当作普通文本渲染（不丢内容）
        self.assertIn("#", _md_html("#hashtag"))

    def test_code_block_with_copy(self):
        sink = []
        html = _md_html("```python\nprint(1)\n```",
                        code_key="k1", code_sink=sink)
        self.assertIn("python", html)
        self.assertIn("print(1)", html)
        self.assertIn("copy:k1:0", html)
        self.assertEqual(sink, ["print(1)"])

    def test_table_renders(self):
        html = _md_html("| A | B |\n| --- | --- |\n| 1 | 2 |")
        self.assertIn("<table", html)
        self.assertIn("bgcolor=\"#fdf3d9\"", html)
        self.assertIn("border", html)

    def test_list_and_quote(self):
        html = _md_html("- 第一项\n- 第二项")
        self.assertIn("• 第一项", html)
        self.assertIn("• 第二项", html)
        html = _md_html("> 引用一句")
        self.assertIn("引用一句", html)

    def test_display_math_line(self):
        html = _md_html("$$x^2 + 1$$")
        self.assertIn("<div", html)
        self.assertIn("<sup>2</sup>", html)

    def test_plain_text_fallback(self):
        self.assertEqual(_md_html(""), "<br>")
        self.assertIn("普通文字", _md_html("普通文字"))


if __name__ == "__main__":
    unittest.main()
