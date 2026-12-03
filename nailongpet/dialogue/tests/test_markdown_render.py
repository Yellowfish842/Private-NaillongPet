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


class CurrencyDollarTests(unittest.TestCase):
    """$ 货币 vs 数学的歧义消解（KNOWN_ISSUES #23 回归锁）。

    回归背景：「I have $5 and he has $10」整对被当数学，$ 悄悄消失、
    数字换成数学字体——回答里的价格/预算语义被改写。修复对齐
    math_render._looks_like_math：定界符后紧跟空白不开 span、闭合符
    前是空白/后是数字不算闭合、纯数字内容判货币；构不成 span 时只
    输出当前字符继续扫描，货币不再吞掉同一行后面的合法公式。
    """

    def test_paired_currency_keeps_dollar_signs(self):
        for src in ("I have $5 and he has $10 total",
                    "价格从 $3 涨到了 $5，便宜不了多少",
                    "总价 $1,200 和 $3,400 差不多"):
            html = _md_html(src)
            self.assertIn("$", html, "货币 $ 被数学吞掉：%r" % src)
            self.assertNotIn("<sup", html)
            self.assertNotIn("font-size:0.82em", html)   # 无数学字体

    def test_currency_never_eats_later_math(self):
        # 旧实现：首个无配对的 $ 直接原样输出整行后缀，同一行/后续
        # 内容的合法公式失去配对机会；修复后逐字符推进，货币行与
        # 公式行各得其所
        html = _md_html("两个价格 $5 和 $10。\n\n公式 $E=mc^2$ 照常渲染")
        self.assertIn("<sup>2</sup>", html)
        self.assertEqual(html.count("$"), 2, "两处货币 $ 都应保留")

    def test_math_still_renders(self):
        self.assertIn("<sup>2</sup>", _md_html("用公式 $E=mc^2$ 计算"))
        html = _md_html("由 $F=ma$ 和 $p=mv$ 可得")
        self.assertNotIn("$", html)      # 两对真公式照常成 span

    def test_trailing_currency(self):
        html = _md_html("cost 50$ for it 10$ ok")
        self.assertIn("50$", html)
        self.assertIn("10$", html)


class InlineCodeImageTests(unittest.TestCase):
    """行内代码里的图片 markdown 保持原文（KNOWN_ISSUES #24 回归锁）。"""

    def test_image_in_inline_code_stays_literal(self):
        html = _md_html("写法是 `![描述](https://a.com/x.png)` 这样")
        self.assertIn("![描述](https://a.com/x.png)", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("查看原图", html)

    def test_image_outside_code_still_renders(self):
        html = _md_html("看 ![图](https://a.com/x.png) 效果")
        self.assertIn("查看原图", html)

    def test_fenced_code_image_still_restored(self):
        # 围栏代码块（走 code_sink 登记）里也必须是原始 markdown 文本
        sink = []
        html = _md_html("```md\n![描述](https://a.com/x.png)\n```",
                        code_key="k", code_sink=sink)
        self.assertEqual(sink, ["![描述](https://a.com/x.png)"])
        self.assertIn("![描述](https://a.com/x.png)", html)


if __name__ == "__main__":
    unittest.main()
