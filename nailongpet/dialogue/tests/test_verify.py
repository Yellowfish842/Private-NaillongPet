"""交付前校验与自检轮（Agent 化改造 2026-11-29）的回归测试。

覆盖 ai_parts/verify.py 的纯函数（复杂问题识别 / 引用范围 / 数据溯源 /
自检信号）与 ai_client.ChatClient 的自检轮编排（触发条件 / 修正替换 /
失败兜底 / 越界引用清理 / 拆解指令注入）。全部离线（mock 网络）。

运行：
    python -m unittest nailongpet.dialogue.tests.test_verify -v
"""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_client
from nailongpet.dialogue.ai_client import ChatClient
from nailongpet.dialogue.ai_parts.verify import (
    DECOMPOSE_PROMPT, build_review_prompt, check_citation_range,
    check_grounding, collect_problems, extract_salient_numbers,
    is_complex_question, is_self_check_ok, parse_review_reply,
    strip_out_of_range_citations,
)


class ComplexQuestionTests(unittest.TestCase):
    """复杂问题识别：多部分问题才注入拆解指令，简单问题不打扰。"""

    def test_two_questions_complex(self):
        self.assertTrue(is_complex_question("杭州明天天气怎么样？上海呢？"))

    def test_long_single_question_complex(self):
        self.assertTrue(is_complex_question("？" + "这个问题背景很长，" * 9))

    def test_separator_with_length_complex(self):
        self.assertTrue(is_complex_question(
            "帮我分别查一下杭州和上海的天气情况，做一个对比"))

    def test_simple_question_not_complex(self):
        self.assertFalse(is_complex_question("杭州明天天气怎么样？"))
        self.assertFalse(is_complex_question("1+1等于几"))
        self.assertFalse(is_complex_question(""))

    def test_plain_long_text_without_marks_not_complex(self):
        self.assertFalse(is_complex_question("今天心情不太好，" * 5))


class SalientNumberTests(unittest.TestCase):
    """「具体数据」提取：只收带单位/百分号/小数点的数值。"""

    def test_percent_unit_and_decimal(self):
        nums = extract_salient_numbers("降水概率 37.2%，气温 25 度，风速 3.5m/s")
        self.assertIn("37.2%", nums)
        self.assertIn("25度", nums)
        self.assertIn("3.5", nums)

    def test_bare_integers_and_years_excluded(self):
        nums = extract_salient_numbers("2026年11月29日，共有 3 个方案，第 1 项")
        self.assertEqual(nums, [])

    def test_urls_excluded(self):
        nums = extract_salient_numbers("详见 https://example.com/a3.5x 页面")
        self.assertEqual(nums, [])

    def test_empty(self):
        self.assertEqual(extract_salient_numbers(""), [])
        self.assertEqual(extract_salient_numbers(None), [])


class CitationRangeTests(unittest.TestCase):
    """引用编号范围：越界即幻觉引用。"""

    def test_out_of_range_flagged(self):
        self.assertEqual(check_citation_range("晴 [1]，雨 [3]", 2), [3])

    def test_in_range_ok(self):
        self.assertEqual(check_citation_range("晴 [1]，雨 [2]", 2), [])

    def test_no_sources_skip(self):
        self.assertEqual(check_citation_range("晴 [1] [9]", 0), [])

    def test_markdown_link_ignored_here(self):
        # [2](url) 由 UI 层 strip_answer_links 处理，这里不误报
        self.assertEqual(check_citation_range("[9](https://a.com)", 2), [])


class StripOutOfRangeTests(unittest.TestCase):
    def test_strips_out_of_range_only(self):
        text = "晴 [1]。雨 [3]。[2] 转多云。"
        self.assertEqual(strip_out_of_range_citations(text, 2),
                         "晴 [1]。雨 。[2] 转多云。")

    def test_keeps_markdown_links(self):
        text = "来源 [9](https://a.com) 与 [1]"
        self.assertEqual(strip_out_of_range_citations(text, 2), text)

    def test_no_sources_untouched(self):
        self.assertEqual(strip_out_of_range_citations("[9] x", 0), "[9] x")

    def test_idempotent(self):
        once = strip_out_of_range_citations("a [1] b [5]", 2)
        self.assertEqual(strip_out_of_range_citations(once, 2), once)


class GroundingTests(unittest.TestCase):
    """数据溯源：回答数据应能在联网资料里找到。"""

    MATERIALS = "杭州天气预报：明天多云，降水概率 20%，气温 10~18℃"

    def test_numbers_in_materials_pass(self):
        self.assertEqual(check_grounding("降水概率 20%。", self.MATERIALS), [])
        self.assertEqual(check_grounding("气温 18度。", self.MATERIALS), [])

    def test_missing_numbers_flagged(self):
        missing = check_grounding("降水概率 90%，气温 25℃。", self.MATERIALS)
        self.assertIn("90%", missing)
        self.assertIn("25℃", missing)

    def test_no_materials_skip(self):
        self.assertEqual(check_grounding("降水概率 90%。", ""), [])

    def test_cap_five(self):
        text = "共 %s。" % "，".join("%d.5米" % i for i in range(10))
        self.assertEqual(len(check_grounding(text, "无关资料")), 5)


class CollectProblemsTests(unittest.TestCase):
    def test_both_kinds_reported(self):
        problems = collect_problems("降水概率 90% [7]。", 3, "无关资料")
        self.assertEqual(len(problems), 2)
        self.assertIn("[7]", problems[0])
        self.assertIn("90%", problems[1])

    def test_clean_answer_no_problems(self):
        self.assertEqual(collect_problems("降水概率 20% [1]。", 3,
                                          "降水概率 20%"), [])


class SelfCheckSignalTests(unittest.TestCase):
    def test_ok_markers(self):
        self.assertTrue(is_self_check_ok("自检通过"))
        self.assertTrue(is_self_check_ok("  自检通过。 "))
        self.assertTrue(is_self_check_ok(""))
        self.assertFalse(is_self_check_ok("自检通过，但第二段需要修正：……" * 3))

    def test_review_prompt_contains_problems(self):
        p = build_review_prompt(["引用编号 [7] 超出来源总数（共 3 条）"])
        self.assertIn("[7]", p)
        self.assertIn("自检通过", p)
        self.assertIn("修正后的完整回答", p)
        self.assertIn("【修正稿】", p)
        self.assertNotIn("程序预检", build_review_prompt([]))

    def test_review_prompt_general_mode(self):
        p = build_review_prompt([], general=True)
        self.assertIn("完整回答", p)
        self.assertIn("自洽", p)
        self.assertNotIn("资料一致", p)      # 联网溯源清单不出现


class ParseReviewReplyTests(unittest.TestCase):
    """自检回复解析：显式修正稿标记才替换，检查说明不误替换。"""

    def test_empty_is_ok(self):
        self.assertEqual(parse_review_reply(""), ("ok", None))
        self.assertEqual(parse_review_reply(None), ("ok", None))
        self.assertEqual(parse_review_reply("   "), ("ok", None))

    def test_short_ok_marker(self):
        self.assertEqual(parse_review_reply("自检通过"), ("ok", None))
        self.assertEqual(parse_review_reply(" 核对无误。 "), ("ok", None))

    def test_ok_marker_with_explanation(self):
        # 带说明的通过（≤100 字）：保留草稿，不把说明当修正稿
        reply = "自检通过，我逐条核对了数据与引用编号，均与资料一致。"
        self.assertEqual(parse_review_reply(reply), ("ok", None))

    def test_fixed_marker_prefix(self):
        kind, fixed = parse_review_reply(
            "【修正稿】\n今天多云，25 度。[1]")
        self.assertEqual(kind, "fixed")
        self.assertEqual(fixed, "今天多云，25 度。[1]")

    def test_fixed_marker_after_commentary(self):
        kind, fixed = parse_review_reply(
            "发现气温写错了。\n【修正稿】今天多云，25 度。[1]")
        self.assertEqual(kind, "fixed")
        self.assertEqual(fixed, "今天多云，25 度。[1]")

    def test_bare_marker_is_ok(self):
        self.assertEqual(parse_review_reply("【修正稿】"), ("ok", None))

    def test_long_reply_without_marker_is_fixed(self):
        # 无标记的长回复：按旧行为视作修正稿（兜底）
        kind, fixed = parse_review_reply("今天多云，25 度。[1]")
        self.assertEqual(kind, "fixed")
        self.assertEqual(fixed, "今天多云，25 度。[1]")


class VerifyClientTests(unittest.TestCase):
    """ChatClient 自检轮编排：触发、替换、失败兜底、引用清理。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    TOOL_EV = [{"finish_reason": "tool_calls",
                "tool_calls": [{"id": "c1", "type": "function",
                                "function": {"name": "web_search",
                                             "arguments": '{"query": "杭州天气"}'}}]}]
    SEARCH = "1. 杭州天气（https://example.com/w）\n   多云，25 度"

    def _run(self, cfg, rounds, user_text="杭州天气怎么样"):
        """按轮次表跑 run()，返回 (client, deltas, replaces, dones)。"""
        state = {"n": 0}

        def fake_stream(payload, stop_event):
            i = state["n"]
            state["n"] += 1
            state["last_payload"] = payload
            yield from rounds[i]

        c = ChatClient(cfg, [], user_text)
        deltas, replaces, dones = [], [], []
        c.sig_delta.connect(deltas.append)
        c.sig_replace.connect(lambda: replaces.append(1))
        c.sig_done.connect(dones.append)
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream), \
                mock.patch.object(ai_client, "web_search",
                                  return_value=self.SEARCH):
            c.run()
        return c, deltas, replaces, dones, state

    def test_self_check_ok_keeps_draft(self):
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，25 度。[1]"
        c, deltas, replaces, dones, state = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
            [{"text": "自检通过"}, {"finish_reason": "stop",
                                    "tool_calls": []}],
        ])
        self.assertEqual(dones, [draft])
        self.assertEqual(replaces, [])          # 草稿保留，无替换
        self.assertEqual(c.verification,
                         {"problems": [], "fixed": False})
        self.assertNotIn("tools", state["last_payload"])   # 自检轮不带工具

    def test_self_check_fix_replaces_draft(self):
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，30 度。[1]"          # 30 度资料里没有
        fixed = "今天多云，25 度。[1]"
        c, deltas, replaces, dones, _ = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
            [{"text": fixed}, {"finish_reason": "stop", "tool_calls": []}],
        ])
        self.assertEqual(dones, [fixed])        # 修正稿替换草稿
        self.assertEqual(replaces, [1])
        self.assertTrue(c.verification["fixed"])
        self.assertEqual(c.verification["problems"], [])

    def test_self_check_meta_commentary_keeps_draft(self):
        """回归（2026-11-29）：带说明的「自检通过」不是修正稿。

        此类回复旧逻辑会被当成修正稿整段替换掉正常回答，用户看到
        的是一句检查说明而不是答案。
        """
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，25 度。[1]"
        meta = "自检通过，我逐条核对了数据与引用编号，均与资料一致。"
        c, _, replaces, dones, _ = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
            [{"text": meta}, {"finish_reason": "stop", "tool_calls": []}],
        ])
        self.assertEqual(dones, [draft])        # 草稿保留
        self.assertEqual(replaces, [])
        self.assertFalse(c.verification["fixed"])

    def test_self_check_marker_replaces_draft(self):
        """显式【修正稿】标记：替换为标记之后的完整回答。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，30 度。[1]"
        c, _, replaces, dones, _ = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
            [{"text": "气温有误。\n【修正稿】今天多云，25 度。[1]"},
             {"finish_reason": "stop", "tool_calls": []}],
        ])
        self.assertEqual(dones, ["今天多云，25 度。[1]"])
        self.assertEqual(replaces, [1])
        self.assertTrue(c.verification["fixed"])

    def test_self_check_truncated_review_keeps_draft(self):
        """自检稿自身被 length 截断：保留草稿（半截修正稿不可信）。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，30 度。[1]"
        c, _, replaces, dones, _ = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
            [{"text": "【修正稿】今天多云，25 度"},
             {"finish_reason": "length", "tool_calls": []}],
        ])
        self.assertEqual(dones, [draft])
        self.assertEqual(replaces, [])
        self.assertFalse(c.verification["fixed"])

    def test_complex_nonweb_question_triggers_review(self):
        """没有联网资料时：复杂问题 / 用过工具也触发自检（旧逻辑不触发）。"""
        cfg = {"api_key": "k", "serious_mode": True,
               "web_search": False}
        draft = "第一，A 的优点是便宜；第二，B 的优点是快。"
        c, _, replaces, dones, state = self._run(
            cfg, [
                [{"text": draft},
                 {"finish_reason": "stop", "tool_calls": []}],
                [{"text": "自检通过"},
                 {"finish_reason": "stop", "tool_calls": []}],
            ],
            user_text="请分别对比杭州和上海的气候、物价以及两地的宜居程度")
        self.assertEqual(dones, [draft])
        self.assertEqual(state["n"], 2)         # 发生过自检轮请求
        # 自检指令应为 general 模式（没有联网资料可溯源）
        review_msgs = state["last_payload"]["messages"]
        self.assertIn("自洽", review_msgs[-1]["content"])

    def test_self_check_disabled_skips_review_round(self):
        cfg = {"api_key": "k", "serious_mode": True,
               "serious_self_check": False}
        draft = "今天多云，25 度。[1]"
        c, _, replaces, dones, state = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
        ])
        self.assertEqual(dones, [draft])
        self.assertEqual(replaces, [])
        self.assertEqual(state["n"], 2)         # 只有两轮，无自检请求

    def test_review_round_failure_keeps_draft(self):
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，25 度。[1]"

        def stream_then_fail(payload, stop_event):
            if not hasattr(stream_then_fail, "called"):
                stream_then_fail.called = True
                yield from self.TOOL_EV
                return
            if getattr(stream_then_fail, "second", False):
                raise ai_client.ChatError("网关炸了")
            stream_then_fail.second = True
            yield {"text": draft}
            yield {"finish_reason": "stop", "tool_calls": []}

        c = ChatClient(cfg, [], "杭州天气怎么样")
        dones = []
        c.sig_done.connect(dones.append)
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=stream_then_fail), \
                mock.patch.object(ai_client, "web_search",
                                  return_value=self.SEARCH):
            c.run()
        self.assertEqual(dones, [draft])        # 自检失败：草稿照常交付
        self.assertFalse(c.verification["fixed"])

    def test_out_of_range_citation_stripped(self):
        cfg = {"api_key": "k", "serious_mode": True,
               "serious_self_check": False}
        draft = "今天多云。[3]"
        c, _, replaces, dones, _ = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
        ])
        self.assertEqual(dones, ["今天多云。"])   # [3] 越界被清理
        self.assertEqual(replaces, [1])

    def test_chat_mode_never_verifies(self):
        cfg = {"api_key": "k", "serious_mode": False}
        draft = "今天多云，25 度。[9]"
        c, _, replaces, dones, state = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
        ])
        self.assertEqual(dones, [draft])        # 闲聊模式不做校验
        self.assertEqual(replaces, [])
        self.assertEqual(state["n"], 2)
        self.assertIsNone(c.verification)

    def test_complex_question_gets_decompose_prompt(self):
        cfg = {"api_key": "k", "serious_mode": True,
               "serious_self_check": False}
        _, _, _, _, state = self._run(cfg, [
            [{"text": "好"}, {"finish_reason": "stop", "tool_calls": []}],
        ], user_text="杭州明天天气怎么样？上海呢？")
        sys_msg = state["last_payload"]["messages"][0]
        self.assertEqual(sys_msg["role"], "system")
        self.assertIn("复杂问题拆解", sys_msg["content"])
        self.assertIn(DECOMPOSE_PROMPT, sys_msg["content"])

    def test_simple_question_no_decompose_prompt(self):
        cfg = {"api_key": "k", "serious_mode": True,
               "serious_self_check": False}
        _, _, _, _, state = self._run(cfg, [
            [{"text": "好"}, {"finish_reason": "stop", "tool_calls": []}],
        ], user_text="杭州明天天气怎么样？")
        self.assertNotIn("复杂问题拆解",
                         state["last_payload"]["messages"][0]["content"])

    def test_chat_mode_no_decompose_prompt_even_if_complex(self):
        cfg = {"api_key": "k", "serious_mode": False}
        _, _, _, _, state = self._run(cfg, [
            [{"text": "好"}, {"finish_reason": "stop", "tool_calls": []}],
        ], user_text="杭州明天天气怎么样？上海呢？")
        self.assertNotIn("复杂问题拆解",
                         state["last_payload"]["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main()
