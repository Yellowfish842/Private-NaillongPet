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
    PLAN_PROMPT, build_plan_instruction, parse_plan,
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

    def test_narration_without_marker_keeps_draft(self):
        """思考模式兼容（2026-11-30）：检查解说混进正文不算修正稿。

        思考与正文分不开的门关会把「我核对了…」这类过程解说漏到
        正文里；此前按规则 4 会被当成修正稿整段顶掉正常回答。
        """
        reply = ("我核对了回答里的所有数据，气温和降水概率都与资料一致，"
                 "引用编号也没有问题，可以直接给出。")
        self.assertLessEqual(len(reply), 300)
        self.assertEqual(parse_review_reply(reply), ("ok", None))

    def test_long_text_with_narration_word_still_fixed(self):
        """解说保护只限短段落：超长无标记回复仍视作修正稿（旧锁不动）。"""
        reply = "经核实补充如下。\n" + "杭州明天多云，降水概率 20%。[1]" * 18
        self.assertGreater(len(reply), 300)
        self.assertEqual(parse_review_reply(reply)[0], "fixed")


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
               "web_search": False, "plan_workflow": False}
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

    def test_review_round_config_disables_thinking(self):
        """思考模式兼容（2026-11-30）：自检轮固定关思考。

        复核是弱推理任务不需要思考；且自检轮没有主循环的「思考吃
        光额度」安全网，带思考配置可能让自检静默超时。主回合照常
        透传用户的 reasoning_effort，只有自检轮强制 "none"。
        """
        cfg = {"api_key": "k", "serious_mode": True,
               "reasoning_effort": "high"}
        draft = "今天多云，25 度。[1]"
        c, _, replaces, dones, state = self._run(cfg, [
            self.TOOL_EV,
            [{"text": draft}, {"finish_reason": "stop", "tool_calls": []}],
            [{"text": "自检通过"}, {"finish_reason": "stop",
                                   "tool_calls": []}],
        ])
        self.assertEqual(dones, [draft])
        # 最后一个 payload 是自检轮：思考强制关闭
        self.assertEqual(
            state["last_payload"]["config"]["reasoning_effort"], "none")
        # 主回合配置不被就地污染（cfg 副本机制回归）
        self.assertEqual(c._payload["config"]["reasoning_effort"], "high")

    def test_review_reasoning_separator(self):
        """自检轮的思考流前插入分隔标记，与主回合思考区分展示。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "今天多云，25 度。[1]"
        rounds = [
            self.TOOL_EV,
            [{"reasoning": "先想想天气"}, {"text": draft},
             {"finish_reason": "stop", "tool_calls": []}],
            [{"reasoning": "再核对一遍"}, {"text": "自检通过"},
             {"finish_reason": "stop", "tool_calls": []}],
        ]
        state = {"n": 0}

        def fake_stream(payload, stop_event):
            r = rounds[state["n"]]
            state["n"] += 1
            yield from r

        c = ChatClient(cfg, [], "杭州天气怎么样")
        reasonings, dones = [], []
        c.sig_reasoning.connect(reasonings.append)
        c.sig_done.connect(dones.append)
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream), \
                mock.patch.object(ai_client, "web_search",
                                  return_value=self.SEARCH):
            c.run()
        joined = "".join(reasonings)
        self.assertLess(joined.index("先想想天气"),
                        joined.index("自检过程的思考"))
        self.assertLess(joined.index("自检过程的思考"),
                        joined.index("再核对一遍"))
        self.assertEqual(dones, [draft])
        self.assertEqual(c.reasoning_text, joined)   # 落历史全文一致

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
               "serious_self_check": False, "plan_workflow": False}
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


class PlanParseTests(unittest.TestCase):
    """parse_plan：规划轮清单输出的容错解析（少于 2 项算解析失败）。"""

    def test_numbered_list(self):
        text = ("1. 查证杭州明天的气温与降水\n"
                "2. 查证上海明天的气温与降水\n"
                "3. 对比两地差异并给出结论")
        self.assertEqual(parse_plan(text), [
            "查证杭州明天的气温与降水", "查证上海明天的气温与降水",
            "对比两地差异并给出结论"])

    def test_step_style_and_surrounding_prose(self):
        text = ("好的，计划如下：\n第1步：查杭州天气\n第2步：查上海天气\n"
                "以上就是我的计划。")
        self.assertEqual(parse_plan(text), ["查杭州天气", "查上海天气"])

    def test_bullets_bold_and_code_fences(self):
        text = "```\n- **查证杭州天气**\n- 查证上海天气\n```"
        self.assertEqual(parse_plan(text), ["查证杭州天气", "查证上海天气"])

    def test_single_item_is_failure(self):
        self.assertEqual(parse_plan("1. 直接回答即可"), [])

    def test_prose_only_is_failure(self):
        self.assertEqual(parse_plan("这个问题先查杭州、再查上海就可以了。"), [])

    def test_capped_at_max(self):
        text = "\n".join("%d. 任务%d" % (i, i) for i in range(1, 8))
        self.assertEqual(len(parse_plan(text)), 5)

    def test_empty(self):
        self.assertEqual(parse_plan(""), [])
        self.assertEqual(parse_plan(None), [])

    def test_plan_prompt_requests_numbered_list_only(self):
        self.assertIn("编号清单", PLAN_PROMPT)
        self.assertIn("只输出清单本身", PLAN_PROMPT)


class PlanPromptTests(unittest.TestCase):
    """执行计划注入指令与反思轮指令的构造。"""

    def test_instruction_lists_all_steps(self):
        s = build_plan_instruction(["查杭州天气", "查上海天气"])
        self.assertIn("【执行计划】", s)
        self.assertIn("1. 查杭州天气", s)
        self.assertIn("2. 查上海天气", s)
        self.assertIn("不许跳过", s)

    def test_review_prompt_with_plan(self):
        p = build_review_prompt([], plan=["查杭州天气", "查上海天气"])
        self.assertIn("【执行计划】", p)
        self.assertIn("1. 查杭州天气", p)
        self.assertIn("自检通过", p)
        # 不带 plan：与升级前完全一致（老调用方兼容）
        self.assertNotIn("【执行计划】", build_review_prompt([]))


class PlanWorkflowClientTests(unittest.TestCase):
    """规划-执行-反思编排（ChatClient.run）：规划轮解析注入、失败与
    解析不出静默降级、开关关闭不多花一轮、反思轮对照计划补全。"""

    PLAN_TEXT = "1. 查证杭州明天的气温与降水\n2. 查证上海明天的气温与降水"
    PLAN_ITEMS = ["查证杭州明天的气温与降水", "查证上海明天的气温与降水"]
    TOOL_EV = VerifyClientTests.TOOL_EV
    SEARCH = VerifyClientTests.SEARCH
    COMPLEX_Q = "杭州明天天气怎么样？上海呢？"

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    @staticmethod
    def _round(text):
        return [{"text": text},
                {"finish_reason": "stop", "tool_calls": []}]

    def _run(self, cfg, rounds, user_text=None):
        """按轮次表跑 run()；轮次元素可以是异常实例（该轮直接抛）。

        注意：主循环各轮 payload 的 messages 是同一个 list（工具轮会
        原地 append），必须快照，否则断言时所有轮都显示最终状态。
        """
        state = {"n": 0, "payloads": []}

        def fake_stream(payload, stop_event):
            i = state["n"]
            state["n"] += 1
            state["payloads"].append({
                "messages": [dict(m) for m in payload.get("messages") or []],
                "has_tools": "tools" in payload,
            })
            r = rounds[i]
            if isinstance(r, Exception):
                raise r
            yield from r

        c = ChatClient(cfg, [], user_text or self.COMPLEX_Q)
        dones, statuses, replaces = [], [], []
        c.sig_done.connect(dones.append)
        c.sig_status.connect(statuses.append)
        c.sig_replace.connect(lambda: replaces.append(1))
        with mock.patch.object(ai_client, "_stream_round",
                               side_effect=fake_stream), \
                mock.patch.object(ai_client, "web_search",
                                  return_value=self.SEARCH):
            c.run()
        return c, dones, statuses, replaces, state

    def test_plan_round_injects_instruction_and_reflects(self):
        """完整链路：规划 → 注入执行计划 → 工具查证 → 反思复核。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "杭州多云 25 度 [1]；上海小雨 [1]。"
        c, dones, statuses, replaces, state = self._run(cfg, [
            self._round(self.PLAN_TEXT),        # 规划轮（无工具）
            self.TOOL_EV,                       # 执行：工具查证
            self._round(draft),                 # 汇总回答
            self._round("自检通过"),             # 反思：通过
        ])
        self.assertEqual(c.plan, self.PLAN_ITEMS)
        self.assertFalse(state["payloads"][0]["has_tools"])  # 规划轮不带工具
        # 执行计划的注入方式：原问题 + 计划指令合并进同一条 user 消息
        q = state["payloads"][1]["messages"][-1]["content"]
        self.assertIn(self.COMPLEX_Q, q)
        self.assertIn("【执行计划】", q)
        self.assertIn("查证上海明天的气温与降水", q)
        self.assertTrue(any("执行计划（2 步）" in s for s in statuses))
        # 反思轮：复核指令里带上执行计划逐项核对
        review = state["payloads"][-1]["messages"][-1]["content"]
        self.assertIn("【执行计划】", review)
        self.assertIn("逐项核对", review)
        self.assertEqual(dones, [draft])        # 反思通过：草稿照常交付
        self.assertEqual(replaces, [])
        self.assertEqual(c.verification["plan"], self.PLAN_ITEMS)
        self.assertFalse(c.verification["fixed"])
        self.assertEqual(len(state["payloads"]), 4)

    def test_plan_round_error_falls_back_to_plain_loop(self):
        """规划轮网络失败：静默降级，用户消息保持原问题，回答照常。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "杭州多云 25 度 [1]；上海小雨 [1]。"
        c, dones, _, _, state = self._run(cfg, [
            ai_client.ChatError("规划轮网关抖动"),
            self.TOOL_EV,
            self._round(draft),
            self._round("自检通过"),
        ])
        self.assertEqual(c.plan, [])
        self.assertEqual(state["payloads"][1]["messages"][-1]["content"],
                         self.COMPLEX_Q)        # 没有追加执行计划
        self.assertEqual(dones, [draft])
        self.assertNotIn("plan", c.verification)

    def test_unparsable_plan_falls_back(self):
        """规划轮输出解析不出清单：同样静默降级。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "杭州多云 25 度 [1]；上海小雨 [1]。"
        c, dones, _, _, state = self._run(cfg, [
            self._round("这个问题先查杭州、再查上海就可以了。"),
            self.TOOL_EV,
            self._round(draft),
            self._round("自检通过"),
        ])
        self.assertEqual(c.plan, [])
        self.assertNotIn("【执行计划】",
                         state["payloads"][1]["messages"][-1]["content"])
        self.assertEqual(dones, [draft])

    def test_plan_workflow_off_no_extra_round(self):
        """开关关闭：不多花一轮规划，与升级前逐请求一致。"""
        cfg = {"api_key": "k", "serious_mode": True,
               "plan_workflow": False}
        draft = "杭州多云 25 度 [1]；上海小雨 [1]。"
        c, dones, _, _, state = self._run(cfg, [
            self.TOOL_EV,
            self._round(draft),
            self._round("自检通过"),
        ])
        self.assertEqual(c.plan, [])
        self.assertEqual(len(state["payloads"]), 3)
        self.assertEqual(state["payloads"][0]["messages"][-1]["content"],
                         self.COMPLEX_Q)
        self.assertEqual(dones, [draft])

    def test_simple_question_never_planned(self):
        """认真模式简单问题：不触发规划轮（闲聊与简单路径零开销）。"""
        cfg = {"api_key": "k", "serious_mode": True,
               "serious_self_check": False}
        c, dones, _, _, state = self._run(
            cfg, [self.TOOL_EV, self._round("今天多云。")],
            user_text="杭州明天天气怎么样？")
        self.assertEqual(c.plan, [])
        self.assertEqual(len(state["payloads"]), 2)
        self.assertEqual(dones, ["今天多云。"])

    def test_chat_mode_complex_question_not_planned(self):
        """闲聊模式即使问题复杂也不规划（人设与响应速度不受影响）。"""
        cfg = {"api_key": "k", "serious_mode": False}
        c, dones, _, _, state = self._run(cfg, [self._round("嗷，都知道啦～")])
        self.assertEqual(c.plan, [])
        self.assertEqual(len(state["payloads"]), 1)
        self.assertEqual(dones, ["嗷，都知道啦～"])

    def test_reflection_fires_on_plan_even_without_web(self):
        """反思环节：计划在手时即便没动用联网工具也复核一轮，
        发现漏项用修正稿替换草稿（sig_replace 重放）。"""
        cfg = {"api_key": "k", "serious_mode": True}
        draft = "杭州明天小雨。"
        fixed = "【修正稿】杭州明天小雨；上海明天多云，降水概率 20%。"
        c, dones, statuses, replaces, state = self._run(cfg, [
            self._round(self.PLAN_TEXT),        # 规划
            self._round(draft),                 # 回答只写了杭州（漏一项）
            self._round(fixed),                 # 反思轮：补全上海
        ])
        self.assertEqual(c.plan, self.PLAN_ITEMS)
        self.assertTrue(any("反思中" in s for s in statuses))
        self.assertEqual(replaces, [1])
        self.assertEqual(dones,
                         ["杭州明天小雨；上海明天多云，降水概率 20%。"])
        self.assertTrue(c.verification["fixed"])
        self.assertEqual(len(state["payloads"]), 3)   # 无联网也仅 3 轮

    def test_reflection_disabled_skips_round(self):
        """serious_self_check=False：反思轮照常尊重总开关，不多请求。"""
        cfg = {"api_key": "k", "serious_mode": True,
               "serious_self_check": False}
        c, dones, _, _, state = self._run(cfg, [
            self._round(self.PLAN_TEXT),
            self._round("杭州明天小雨。"),
        ])
        self.assertEqual(c.plan, self.PLAN_ITEMS)
        self.assertEqual(len(state["payloads"]), 2)
        self.assertEqual(dones, ["杭州明天小雨。"])


if __name__ == "__main__":
    unittest.main()
