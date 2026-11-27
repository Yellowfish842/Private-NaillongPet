"""上下文压缩（方案一 compaction）单测：纯函数，不联网、不依赖 Qt。"""
import unittest

from nailongpet.dialogue.compaction import (
    DEFAULT_CONTEXT_BUDGET, KEEP_RECENT_TOKENS, MEMO_TRIGGER_RATIO,
    build_model_history, estimate_tokens,
)


def _msgs(n):
    """n 条交替 user/assistant 消息，每条约 120 中文字 ≈72 token。"""
    out = []
    for i in range(n):
        out.append({"role": "user" if i % 2 == 0 else "assistant",
                    "content": ("聊到第%d件事，话题细节很多。" % i) * 6})
    return out


class BuildModelHistoryTests(unittest.TestCase):

    def test_short_history_passthrough(self):
        msgs = _msgs(4)
        history, memo = build_model_history(msgs, {}, memo=None)
        self.assertEqual(history, msgs)
        self.assertIsNone(memo)

    def test_over_budget_produces_memo(self):
        big = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "内容" * 580}         # 1160 中文字 ≈ 696 token
               for i in range(30)]
        calls = []

        def summarize(texts):
            calls.append(list(texts))
            return "纪要：用户和奶龙聊了很多内容。"

        history, memo = build_model_history(big, {}, memo=None,
                                            summarize=summarize)
        self.assertIsNotNone(memo)
        self.assertEqual(memo["text"], "纪要：用户和奶龙聊了很多内容。")
        self.assertGreater(memo["covers"], 0)
        self.assertEqual(len(calls), 1)
        # 组装结构：[纪要 system] + 保留尾巴
        self.assertEqual(history[0]["role"], "system")
        self.assertIn("【前情纪要】", history[0]["content"])
        self.assertIn("纪要：用户", history[0]["content"])
        # 尾巴 token 数 ≥ KEEP_RECENT_TOKENS（或覆盖到头）
        tail = history[1:]
        tail_tokens = sum(estimate_tokens(m["content"]) for m in tail)
        total_est = sum(estimate_tokens(m["content"]) for m in big)
        if total_est > KEEP_RECENT_TOKENS:
            self.assertGreaterEqual(tail_tokens, KEEP_RECENT_TOKENS * 0.8)
        # 预算内：纪要 + 尾巴 ≤ budget
        self.assertLessEqual(
            tail_tokens + estimate_tokens(history[0]["content"]),
            DEFAULT_CONTEXT_BUDGET)

    def test_incremental_memo_grows_covers(self):
        big = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "内容" * 580} for i in range(30)]
        memo1 = None
        last_text = ""

        def summarize(texts):
            return "合并纪要（第%d次）" % len(texts)

        h1, memo1 = build_model_history(big, {}, memo=None,
                                        summarize=summarize)
        self.assertIsNotNone(memo1)
        # 二次调用：传 memo1 + 多条新消息（增量要超过预算才会再触发压缩）
        #   → covers 单调递增
        grown = big + [{"role": "user", "content": "新话题%d，" % j + "展开" * 500}
                       for j in range(12)]
        h2, memo2 = build_model_history(grown, {}, memo=memo1,
                                        summarize=summarize)
        self.assertIsNotNone(memo2)
        self.assertGreater(memo2["covers"], memo1["covers"])
        # summarize 收到的 texts 里应含旧纪要段（增量合并的直接证据）
        seen = {}

        def capture(texts):
            seen["t"] = list(texts)
            return "新纪要"

        build_model_history(grown, {}, memo=memo1, summarize=capture)
        self.assertTrue(any("【旧纪要】" in t for t in seen["t"]))

    def test_summarize_failure_degrades_to_truncation(self):
        big = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "内容" * 580} for i in range(30)]

        def boom(_texts):
            raise RuntimeError("网络挂了")

        history, memo = build_model_history(big, {}, memo=None,
                                            summarize=boom)
        self.assertIsNone(memo)                 # 不产生半截纪要
        # 退化为纯截断：消息数变少，但仍有保留尾巴
        self.assertLess(len(history), len(big))
        self.assertGreater(len(history), 0)

    def test_no_summarize_truncates_silently(self):
        big = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "内容" * 580} for i in range(30)]
        history, memo = build_model_history(big, {}, memo=None,
                                            summarize=None)
        self.assertIsNone(memo)
        self.assertLessEqual(
            sum(estimate_tokens(m["content"]) for m in history),
            DEFAULT_CONTEXT_BUDGET)

    def test_sixty_message_session_within_budget(self):
        # 文档验收：60 条消息假会话 → model_history 估算 ≤ 预算
        big = [{"role": "user" if i % 2 == 0 else "assistant",
                "content": "话题%d，" % i + "细节内容" * 500}
               for i in range(60)]
        history, _ = build_model_history(
            big, {}, memo=None, summarize=lambda _t: "六十条话题的纪要。")
        est = sum(estimate_tokens(m["content"]) for m in history)
        self.assertLessEqual(est, DEFAULT_CONTEXT_BUDGET)

    def test_budget_config_override(self):
        big = [{"role": "user", "content": "内容" * 580} for i in range(10)]
        # 预算压到 500：连 10 条都装不下 → 触发压缩
        history, memo = build_model_history(big, {"context_budget": 500},
                                            memo=None,
                                            summarize=lambda _t: "纪要")
        self.assertIsNotNone(memo)

    def test_old_memo_kept_when_under_budget(self):
        msgs = _msgs(4)
        memo = {"text": "旧纪要内容", "covers": 0}
        history, out = build_model_history(msgs, {}, memo=memo)
        self.assertEqual(out, memo)             # memo 原样传回
        self.assertEqual(history[0]["role"], "system")
        self.assertIn("旧纪要内容", history[0]["content"])
        self.assertEqual(history[1:], msgs)     # 正文原样

    def test_bad_memo_types_tolerated(self):
        msgs = _msgs(4)
        for bad in (None, "垃圾", {"covers": "abc"}, {"text": "", "covers": 5}):
            history, out = build_model_history(msgs, {}, memo=bad)
            self.assertEqual(history, msgs)


class EstimateTokensTests(unittest.TestCase):

    def test_chinese_vs_ascii(self):
        self.assertEqual(estimate_tokens("一二三四五"), 3)      # 5×0.6
        self.assertEqual(estimate_tokens("abcdefghij"), 2)     # 10×0.25
        self.assertGreater(estimate_tokens("一二三四五"),
                           estimate_tokens("aaaa"))


if __name__ == "__main__":
    unittest.main()
