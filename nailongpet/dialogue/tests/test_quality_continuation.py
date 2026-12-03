"""回答质量修复（方案十 2026-11-29）端到端回归。

用 MockLLM 走真实 HTTP + SSE 全链路，验证四处修复：
1. finish_reason=length 的纯文本回答自动续写（气泡里无缝拼接）；
2. 续写段数有上限（MAX_CONTINUATIONS），不会无限续写烧 token；
3. 联网额度用尽后注入一次性收尾指令（user 消息），本地工具仍可用；
4. 工具调用回合被 length 截断时原样重试（有限次），不拿残缺参数执行；
5. 总轮数兜底（TOTAL_TOOL_CAP）被突破时拒绝执行并要求收尾。

运行：
    python -m unittest nailongpet.dialogue.tests.test_quality_continuation -v
"""
import unittest
import unittest.mock

from nailongpet.dialogue import ai_client
from nailongpet.dialogue.tests.mock_llm import (
    MockLLM, sse_chunk, sse_done, tool_call_round, text_round,
)
from nailongpet.dialogue.tests.test_multiround_e2e import (
    run_client, _ensure_app,
)

from PyQt5.QtCore import QCoreApplication


def _process_events():
    QCoreApplication.processEvents()


def _trunc_text_round(piece):
    """一段被 length 截断的纯文本回合脚本。"""
    return [sse_chunk(piece), sse_chunk(finish_reason="length"),
            sse_done()]


class ContinuationTests(unittest.TestCase):
    """修复一：finish_reason=length 自动续写。"""

    def test_truncated_answer_auto_continues(self):
        with MockLLM(rounds=[
            _trunc_text_round("前半段"),
            text_round("后半段"),
        ]) as srv:
            r = run_client(srv.config, [], "写一段长文")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], ["前半段后半段"])   # 无缝拼接
        self.assertEqual(len(srv.requests), 2)
        # 续写请求：截断稿挂回 assistant，追加「继续输出」指令
        msgs2 = srv.round_payload(1)
        self.assertEqual(msgs2[-2]["role"], "assistant")
        self.assertEqual(msgs2[-2]["content"], "前半段")
        self.assertEqual(msgs2[-1]["role"], "user")
        self.assertIn("继续", msgs2[-1]["content"])
        self.assertIn("继续输出", "".join(r["status"]))

    def test_continuation_cap_prevents_runaway(self):
        """连续 4 段都 length：续写 3 次后停（1 + MAX_CONTINUATIONS）。"""
        with MockLLM(rounds=[
            _trunc_text_round("x0"), _trunc_text_round("x1"),
            _trunc_text_round("x2"), _trunc_text_round("x3"),
        ]) as srv:
            r = run_client(srv.config, [], "写一段超长文")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], ["x0x1x2x3"])
        self.assertEqual(len(srv.requests), 4)   # 1 + 续写上限 3

    def test_serious_mode_truncation_continues(self):
        draft1 = "认真回答的前半部分"
        with MockLLM(rounds=[
            _trunc_text_round(draft1),
            text_round("的后半部分。"),
        ]) as srv:
            cfg = dict(srv.config, serious_mode=True)
            r = run_client(cfg, [], "复杂问题")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], ["认真回答的前半部分的后半部分。"])
        self.assertEqual(len(srv.requests), 2)


class BudgetWrapupTests(unittest.TestCase):
    """修复二：联网额度用尽后注入一次性收尾指令。"""

    def test_web_budget_wrapup_injected_once(self):
        rounds = [tool_call_round(tid="call_w%d" % i, name="web_search",
                                  args='{"query": "新闻%d"}' % i)
                  for i in range(4)]            # 闲聊模式联网上限 4 轮
        rounds.append(text_round("基于已查到的资料……其余未能核实。"))
        with MockLLM(rounds=rounds) as srv:
            with unittest.mock.patch.object(
                    ai_client, "web_search",
                    return_value="1. 某新闻（https://example.com/n）\n"
                                 "   摘要：x"):
                r = run_client(srv.config, [], "多轮查询")
        self.assertEqual(r["failed"], [])
        self.assertEqual(len(srv.requests), 5)
        # 第 5 轮请求带一条收尾 user 消息，且整次回复只带一次
        msgs5 = srv.round_payload(4)
        wrapups = [m for m in msgs5 if m.get("role") == "user"
                   and "额度提示" in (m.get("content") or "")]
        self.assertEqual(len(wrapups), 1)
        self.assertIn("未能核实", wrapups[0]["content"])

    def test_no_wrapup_when_budget_not_exhausted(self):
        rounds = [tool_call_round(name="web_search")]
        rounds.append(text_round("答案。"))
        with MockLLM(rounds=rounds) as srv:
            with unittest.mock.patch.object(
                    ai_client, "web_search",
                    return_value="1. 某新闻（https://example.com/n）\n"
                                 "   摘要：x"):
                r = run_client(srv.config, [], "一次性查询")
        self.assertEqual(r["done"], ["答案。"])
        for req in srv.requests:
            for m in req.get("messages") or []:
                if m.get("role") == "user":
                    self.assertNotIn("额度提示", m.get("content") or "")


class ToolTruncationRetryTests(unittest.TestCase):
    """修复三：工具调用回合被 length 截断时原样重试。"""

    def test_truncated_tool_call_round_retried(self):
        round1 = [
            sse_chunk(tool_calls=[{"index": 0, "id": "call_1",
                                   "type": "function",
                                   "function": {"name": "calculator",
                                                "arguments": '{"expr'}}]),
            sse_chunk(finish_reason="length"),
            sse_done(),
        ]
        round2 = tool_call_round(tid="call_2", name="calculator",
                                 args='{"expression": "1+1"}')
        with MockLLM(rounds=[round1, round2, text_round("等于 2。")]) as srv:
            r = run_client(srv.config, [], "1+1 等于几")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], ["等于 2。"])
        self.assertEqual(len(srv.requests), 3)   # 截断重试 + 正常两轮

    def test_truncation_retry_rolls_back_partial_text(self):
        """2026-12-03 审计修复：截断轮若已流出半截正文，重试前必须
        发 sig_reset 把它从累计里剪掉——否则重试轮重新生成同样开头时
        气泡重复。"""
        round1 = [
            sse_chunk("好的，我来查一下。"),
            sse_chunk(tool_calls=[{"index": 0, "id": "call_1",
                                   "type": "function",
                                   "function": {"name": "calculator",
                                                "arguments": '{"expr'}}]),
            sse_chunk(finish_reason="length"),
            sse_done(),
        ]
        round2 = tool_call_round(tid="call_2", name="calculator",
                                 args='{"expression": "1+1"}')
        resets = []
        with MockLLM(rounds=[round1, round2,
                             text_round("等于 2。")]) as srv:
            _ensure_app()
            client = ai_client.ChatClient(srv.config, [], "1+1 等于几")
            done, failed = [], []
            client.sig_done.connect(done.append)
            client.sig_failed.connect(failed.append)
            client.sig_reset.connect(resets.append)
            client.start()
            import time
            t0 = time.time()
            while (client.isRunning() or (not done and not failed)) \
                    and time.time() - t0 < 15:
                _process_events()
                time.sleep(0.01)
            for _ in range(10):
                _process_events()
                if done or failed:
                    break
                time.sleep(0.05)
        self.assertEqual(failed, [])
        self.assertEqual(done, ["等于 2。"])
        # 半截草稿被剪掉：reset 携带回滚后的累计正文（此处为空）
        self.assertEqual(resets, [""])


class ThinkingBudgetTests(unittest.TestCase):
    """思考安全网：只思考没正文且 length → 加倍 max_tokens 原样重试。"""

    def _reasoning_only_round(self):
        return [sse_chunk(reasoning="让我想想……"),
                sse_chunk(finish_reason="length"), sse_done()]

    def test_reasoning_ate_budget_doubles_max_tokens(self):
        with MockLLM(rounds=[
            self._reasoning_only_round(),
            text_round("想好了，答案是 42。"),
        ]) as srv:
            cfg = dict(srv.config, max_tokens=1024)
            r = run_client(cfg, [], "深奥问题")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], ["想好了，答案是 42。"])
        self.assertEqual(len(srv.requests), 2)
        # 第 2 轮请求体 max_tokens 加倍，且不再发思考参数外的变化
        self.assertEqual(srv.requests[1].get("max_tokens"), 2048)
        self.assertIn("加大额度", "".join(r["status"]))

    def test_reasoning_budget_retry_cap(self):
        """连吃两次仍空正文：停止重试（1 + 2 次 = 3 轮请求）。"""
        with MockLLM(rounds=[
            self._reasoning_only_round(),
            self._reasoning_only_round(),
            self._reasoning_only_round(),
        ]) as srv:
            cfg = dict(srv.config, max_tokens=1024)
            r = run_client(cfg, [], "深奥问题")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], [""])        # 空回答照常交付（不挂死）
        self.assertEqual(len(srv.requests), 3)
        self.assertEqual(srv.requests[1].get("max_tokens"), 2048)
        self.assertEqual(srv.requests[2].get("max_tokens"), 4096)

    def test_no_retry_without_reasoning(self):
        """没有思考流的空 length 回合：不重试（避免无意义循环）。"""
        with MockLLM(rounds=[
            [sse_chunk(finish_reason="length"), sse_done()],
            text_round("正常回答。"),
        ]) as srv:
            r = run_client(srv.config, [], "问题")
        self.assertEqual(r["done"], [""])
        self.assertEqual(len(srv.requests), 1)   # 只有一轮，未重试


class TotalCapRefusalTests(unittest.TestCase):
    """修复四：总轮数兜底被突破时拒绝执行工具并要求收尾。"""

    def test_refusal_after_total_cap(self):
        calc = tool_call_round(tid="call_c", name="calculator",
                               args='{"expression": "1+1"}')
        rounds = [calc] * 25 + [text_round("收尾回答。")]
        with MockLLM(rounds=rounds) as srv:
            r = run_client(srv.config, [], "连算二十五次")
        self.assertEqual(r["failed"], [])
        self.assertEqual(r["done"], ["收尾回答。"])
        # 超出 TOTAL_TOOL_CAP(24) 的那一轮：工具结果为收尾指令
        refusal = [m for m in srv.round_payload(25)
                   if m.get("role") == "tool"]
        self.assertTrue(any("不要再调用任何工具" in (m.get("content") or "")
                            for m in refusal))


if __name__ == "__main__":
    unittest.main()
