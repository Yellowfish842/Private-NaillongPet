"""端到端复现：搜索 → read_webpage → 回答 的完整多轮工具循环。"""
import json
import sys
import unittest
import unittest.mock

sys.path.insert(0, ".")

from nailongpet.dialogue.tests import mock_llm
from nailongpet.dialogue.tests.mock_llm import (
    MockLLM, sse_chunk, sse_done, tool_call_fragment, text_round,
)
from nailongpet.dialogue import ai_client

from PyQt5.QtCore import QCoreApplication, QTimer

_app = None


def _ensure_app():
    """惰性创建 app：import 本模块不得抢占 Qt 单例。

    若在 import 期就 new QCoreApplication，同进程里后续模块的
    `QApplication.instance() or QApplication([])` 会拿到
    QCoreApplication，setUpClass 调 setQuitOnLastWindowClosed 即报错，
    整套一起跑时 15 个类全挂（单跑无恙、组合复现）。
    """
    global _app
    inst = QCoreApplication.instance()
    if inst is None:
        _app = QCoreApplication([])   # 保持全局引用防回收
    return QCoreApplication.instance()


def run_client(cfg, history, user_text, timeout_ms=15000):
    """跑一个 ChatClient 到结束，收集信号。"""
    _ensure_app()
    client = ai_client.ChatClient(cfg, history, user_text)
    deltas, done, failed, status = [], [], [], []
    client.sig_delta.connect(deltas.append)
    client.sig_done.connect(done.append)
    client.sig_failed.connect(failed.append)
    client.sig_status.connect(status.append)
    client.start()
    import time
    t0 = time.time()
    while (client.isRunning() or (not done and not failed)) \
            and (time.time() - t0) < timeout_ms / 1000:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    # 线程结束后再冲一次事件队列，确保 queued 信号送达
    for _ in range(10):
        QCoreApplication.processEvents()
        if done or failed:
            break
        time.sleep(0.05)
    return {"deltas": deltas, "done": done, "failed": failed,
            "status": status, "client": client}


class MultiRoundE2E(unittest.TestCase):
    def test_search_then_read_webpage_then_answer(self):
        long_body = ("今天北京天气：晴。具体温度数据：最高气温 12℃，最低 3℃，"
                     "北风 4 级。") + "填充" * 500
        # 落盘 mock：防止测试期真落临时目录也无所谓，直接 mock 掉
        round1 = mock_llm.tool_call_round(
            tid="call_1", name="web_search", args='{"query": "北京今天天气"}')
        round2 = mock_llm.tool_call_round(
            tid="call_2", name="read_webpage",
            args='{"url": "https://www.tianqi.com/beijing/today/"}')
        round3 = text_round("北京今天最高 12℃，最低 3℃。")
        with MockLLM(rounds=[round1, round2, round3]) as srv:
            with unittest.mock.patch.object(
                    ai_client, "web_search",
                    return_value="1. 北京天气（https://www.tianqi.com/beijing/today/）\n   摘要：晴"), \
                 unittest.mock.patch.object(
                    ai_client, "_fetch_page_text",
                    return_value=long_body):
                r = run_client(srv.config, [], "北京今天多少度？")
        self.assertEqual(r["failed"], [], "不应失败: %s" % r["failed"])
        self.assertEqual(len(srv.requests), 3, "应有3轮请求")
        # 第2轮请求应带 tool 消息（web_search 的结果）
        msgs2 = srv.round_payload(1)
        tool_msgs = [m for m in msgs2 if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertIn("tianqi.com", json.dumps(msgs2, ensure_ascii=False))
        # 第3轮请求应有 read_webpage 的结果（含落盘路径提示）
        msgs3 = srv.round_payload(2)
        tool_msgs3 = [m for m in msgs3 if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs3), 2)
        joined = json.dumps(tool_msgs3, ensure_ascii=False)
        self.assertIn("12℃", joined)  # 全文头部应有具体数据
        self.assertEqual(r["done"], ["北京今天最高 12℃，最低 3℃。"])
        print("STATUS 提示:", r["status"])

    def test_local_tools_not_counted_against_web_rounds(self):
        """轮数修复：联网额度用尽后本地工具仍可用（tools 只摘 web 三件套）。

        闲聊上限 4 轮联网：连打 4 轮 web_search 后，第 5 轮请求的
        tools 应不含 web_search 但仍含 calculator；calculator 这轮
        不消耗联网额度，模型能继续用本地工具直到给出最终回答。
        """
        rounds = [mock_llm.tool_call_round(
            tid="call_w%d" % i, name="web_search",
            args='{"query": "新闻%d"}' % i) for i in range(4)]
        rounds.append(mock_llm.tool_call_round(
            tid="call_c", name="calculator", args='{"expression": "1+1"}'))
        rounds.append(mock_llm.text_round("答案是 2。"))
        with MockLLM(rounds=rounds) as srv:
            with unittest.mock.patch.object(
                    ai_client, "web_search",
                    return_value="1. 某新闻（https://example.com/n）\n   摘要：x"):
                r = run_client(srv.config, [], "多轮问题")
        self.assertEqual(r["failed"], [], "不应失败: %s" % r["failed"])
        self.assertEqual(r["done"], ["答案是 2。"])
        self.assertEqual(len(srv.requests), 6, "应有 6 轮请求")
        tool_names = lambda i: {t["function"]["name"]
                                for t in srv.requests[i].get("tools") or []}
        # 前 4 轮：联网额度未用尽，web 三件套在场
        for i in range(4):
            self.assertIn("web_search", tool_names(i))
        # 第 5、6 轮（web 轮数已满 4）：只摘联网，本地工具仍在
        for i in (4, 5):
            self.assertNotIn("web_search", tool_names(i))
            self.assertNotIn("read_webpage", tool_names(i))
            self.assertIn("calculator", tool_names(i))
            self.assertIn("get_schedule", tool_names(i))


if __name__ == "__main__":
    unittest.main()
