"""方案七：失败矩阵 + 端到端回归（MockLLM 驱动真实 ChatClient / ChatWindow）。

覆盖（对照《AI对话优化方案》失败矩阵）：
    正常单轮 / 多轮工具调用 / 思考流 / SSE 注释容忍 / HTTP 401 /
    HTTP 500 重试后失败 / 半途断流 / 非 SSE 响应体 / 工具碎片缺 index /
    端到端多轮（含注释）+「⏳ 生成中」「✓ 已完成 · 用时」状态显示

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest \\
        nailongpet.dialogue.tests.test_failure_matrix -v
"""
import os
import time
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_client
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.ai_client import ChatClient, ChatError
from nailongpet.dialogue.chat_window import ChatWindow
from nailongpet.dialogue.tests.mock_llm import (
    MockLLM, sse_chunk, sse_done, tool_call_round, text_round,
)


def _collect(client, timeout=15):
    """跑完一个 ChatClient 线程，收集信号（QThread 跨线程信号需事件循环）。"""
    out = {"text": "", "failed": None, "done": False}
    app = QApplication.instance()

    def on_done(full):
        out["text"] = full
        out["done"] = True

    def on_failed(msg):
        out["failed"] = msg

    client.sig_done.connect(on_done)
    client.sig_failed.connect(on_failed)
    client.start()
    deadline = time.time() + timeout
    while time.time() < deadline:
        if out["done"] or out["failed"] is not None:
            break
        app.processEvents()
        if not client.isRunning():
            # 线程已退出但排队信号可能还没投递，多转几圈
            for _ in range(50):
                app.processEvents()
                if out["done"] or out["failed"] is not None:
                    break
                time.sleep(0.005)
            break
        time.sleep(0.01)
    client.wait(2000)
    return out


class ClientMatrixTests(unittest.TestCase):
    """ChatClient × MockLLM：失败矩阵的客户端层。"""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_plain_stream_single_round(self):
        with MockLLM(script=text_round("你好", "！")) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [],
                           "在吗")
            out = _collect(c)
        self.assertTrue(out["done"])
        self.assertEqual(out["text"], "你好！")
        self.assertIsNone(out["failed"])

    def test_multi_round_tool_loop(self):
        """多轮 agent 输出：round1 工具调用 → round2 最终回答。"""
        rounds = [
            tool_call_round(name="web_search",
                            args='{"query": "杭州天气"}'),
            text_round("杭州今天晴，25 度。"),
        ]
        with MockLLM(rounds=rounds) as srv:
            fake_search = (
                "1. 杭州天气（https://example.com/weather）\n"
                "   晴，25 度")
            with mock.patch.object(ai_client, "web_search",
                                   return_value=fake_search):
                # serious_self_check=False：自检轮是独立功能（见
                # test_verify.py），本用例锁定工具循环本身的请求次数
                c = ChatClient(dict(srv.config, serious_mode=True,
                                    serious_self_check=False), [],
                               "杭州天气怎么样")
                out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(out["text"], "杭州今天晴，25 度。")
        self.assertEqual(len(srv.requests), 2)          # 两轮请求
        msgs = srv.round_payload(1)
        self.assertEqual(msgs[-1]["role"], "tool")      # 工具结果回传
        self.assertEqual(msgs[-2]["role"], "assistant")
        self.assertTrue(msgs[-2].get("tool_calls"))
        self.assertEqual(c.sources,
                         [{"title": "杭州天气",
                           "url": "https://example.com/weather"}])

    def test_reasoning_plus_content(self):
        script = [
            sse_chunk(reasoning="让我想想。"),
            sse_chunk(reasoning="想好了。"),
            sse_chunk("答案"),
            sse_chunk(finish_reason="stop"),
            sse_done(),
        ]
        with MockLLM(script=script) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertTrue(out["done"])
        self.assertEqual(out["text"], "答案")
        self.assertEqual(c.reasoning_text, "让我想想。想好了。")

    def test_sse_comments_tolerated(self):
        """: 注释 / event: / id: 行必须被跳过——此前报错打断多轮输出
        （用户报告的「回答生成到一半突然卡住」根因之一）。"""
        rounds = [
            dict(lines=tool_call_round(), comments=True),
            dict(lines=text_round("带注释的回答。"), comments=True),
        ]
        with MockLLM(rounds=rounds) as srv:
            with mock.patch.object(ai_client, "web_search",
                                   return_value="1. t（https://e.com/a）"):
                c = ChatClient(dict(srv.config, serious_mode=True), [],
                               "q")
                out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(out["text"], "带注释的回答。")

    def test_http_401_humanized(self):
        with MockLLM(status=401,
                     body='{"error": {"message": "Invalid API key"}}') as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertFalse(out["done"])
        self.assertTrue(out["failed"])
        self.assertIn("401", out["failed"])

    def test_http_500_retries_then_fails(self):
        """5xx：静默重试一次（共 2 次请求），仍失败则报错。"""
        with MockLLM(rounds=[{"status": 500}, {"status": 500}]) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertEqual(len(srv.requests), 2)
        self.assertFalse(out["done"])
        self.assertTrue(out["failed"])

    def test_http_400_named_optional_key_dropped_and_retried(self):
        """方案八：400 且错误文本点名 reasoning_effort → 剔除该键重发成功。"""
        rounds = [
            {"status": 400,
             "body": '{"error": {"message": '
                     '"Unknown field: reasoning_effort"}}'},
            text_round("本地模型也能聊了"),
        ]
        with MockLLM(rounds=rounds) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(out["text"], "本地模型也能聊了")
        self.assertEqual(len(srv.requests), 2)
        self.assertIn("reasoning_effort", srv.requests[0])
        self.assertNotIn("reasoning_effort", srv.requests[1])

    def test_http_400_unknown_body_fails(self):
        """方案八：400 但错误文本没点名已知可选键 → 照常报错不重发。"""
        with MockLLM(rounds=[
                {"status": 400,
                 "body": '{"error": {"message": "invalid api key"}}'},
                text_round("不应该到达")]) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertEqual(len(srv.requests), 1)
        self.assertFalse(out["done"])
        self.assertTrue(out["failed"])
        self.assertIn("400", out["failed"])

    def test_read_timeout_from_config(self):
        """方案八：read_timeout_s 进配置——mock 不校验超时本身，
        只验证配置键合法时请求正常发出（真正的超时行为由 requests 层保证）。"""
        with MockLLM(script=text_round("ok")) as srv:
            cfg = dict(srv.config, web_search=False,
                       read_timeout_s=123, connect_timeout_s=7)
            c = ChatClient(cfg, [], "q")
            out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(out["text"], "ok")

    def test_drop_midstream_yields_partial(self):
        """半途断流（无 [DONE]）：拿到多少算多少，不挂死。"""
        script = [{"drop_after": 1}, sse_chunk("前半"), sse_chunk("后半")]
        with MockLLM(script=script) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(out["text"], "前半")

    def test_raw_html_body_rejected(self):
        with MockLLM(rounds=[{"raw": "<html>Bad Gateway</html>"}]) as srv:
            c = ChatClient(dict(srv.config, web_search=False), [], "q")
            out = _collect(c)
        self.assertFalse(out["done"])
        self.assertTrue(out["failed"])
        self.assertIn("流式", out["failed"])

    def test_tool_fragment_without_index(self):
        """个别网关的工具碎片不带 index：按 0 拼接，不炸。"""
        frag = {"id": "call_x", "type": "function",
                "function": {"name": "web_search",
                             "arguments": '{"query": "x"}'}}
        rounds = [
            [sse_chunk(tool_calls=[frag]),
             sse_chunk(finish_reason="tool_calls"), sse_done()],
            text_round("好的。"),
        ]
        with MockLLM(rounds=rounds) as srv:
            with mock.patch.object(ai_client, "web_search",
                                   return_value="结果"):
                c = ChatClient(dict(srv.config, serious_mode=True), [],
                               "q")
                out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(out["text"], "好的。")

    def test_repeat_same_args_tool_gets_reminder(self):
        """方案三：同回合内同名同参调用第二次，tool 结果带【提醒】前缀。"""
        frag = lambda i, tid, args: {
            "index": i, "id": tid, "type": "function",
            "function": {"name": "web_search", "arguments": args}}
        rounds = [
            [sse_chunk(tool_calls=[
                frag(0, "call_1", '{"query": "天气"}'),
                frag(1, "call_2", '{"query": "天气"}'),   # 重复
                frag(2, "call_3", '{"query": "气温"}'),   # 不同参
            ]), sse_chunk(finish_reason="tool_calls"), sse_done()],
            text_round("知道了。"),
        ]
        with MockLLM(rounds=rounds) as srv:
            with mock.patch.object(ai_client, "web_search",
                                   return_value="结果"):
                c = ChatClient(dict(srv.config, serious_mode=True), [],
                               "q")
                out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        msgs = srv.round_payload(1)
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]
        self.assertEqual(len(tool_msgs), 3)
        self.assertNotIn("【提醒】", tool_msgs[0]["content"])
        self.assertIn("【提醒】", tool_msgs[1]["content"])   # 同参重复
        self.assertIn("（第 2 次）", tool_msgs[1]["content"])
        self.assertNotIn("【提醒】", tool_msgs[2]["content"])  # 不同参不提醒

    def test_canonical_args_order_insensitive(self):
        """参数键序不同但内容相同 → 视为同参（_canonical_args）。"""
        f = ai_client._canonical_args
        self.assertEqual(f('{"a": 1, "b": 2}'), f('{"b": 2, "a": 1}'))
        self.assertNotEqual(f('{"a": 1}'), f('{"a": 2}'))
        self.assertEqual(f("不是json"), "不是json")
        self.assertEqual(f(None), "")


class BadNumericConfigTests(unittest.TestCase):
    """KNOWN_ISSUES #28：数字配置键坏值（"Lots"、空串、None）不能让每轮
    请求都栽在 int() 上——用户视角是「网络异常」永不自愈。必须回退默认值。"""

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_chat_body_falls_back_to_default(self):
        with MockLLM(script=text_round("好")) as srv:
            c = ChatClient(dict(srv.config, web_search=False,
                                max_tokens="Lots"), [], "q")
            out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(srv.requests[0]["max_tokens"], 1024)

    def test_serious_bad_preset_falls_back_to_serious_default(self):
        rounds = [tool_call_round(name="web_search",
                                  args='{"query": "x"}'),
                  text_round("完成。")]
        with MockLLM(rounds=rounds) as srv:
            with mock.patch.object(ai_client, "web_search",
                                   return_value="结果"):
                c = ChatClient(dict(srv.config, serious_mode=True,
                                    serious_self_check=False,
                                    serious_max_tokens=None), [], "q")
                out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        for req in srv.requests:
            self.assertEqual(req["max_tokens"], 4096)

    def test_bad_max_tool_rounds_falls_back(self):
        """max_tool_rounds 坏值：回退默认轮数，工具循环照常跑完不报错。"""
        rounds = [tool_call_round(name="web_search",
                                  args='{"query": "x"}'),
                  text_round("完成。")]
        with MockLLM(rounds=rounds) as srv:
            with mock.patch.object(ai_client, "web_search",
                                   return_value="结果"):
                c = ChatClient(dict(srv.config, serious_mode=True,
                                    serious_self_check=False,
                                    max_tool_rounds="很多次"), [], "q")
                out = _collect(c)
        self.assertTrue(out["done"], out["failed"])
        self.assertEqual(len(srv.requests), 2)


class WindowE2ETests(unittest.TestCase):
    """端到端：ChatWindow.send() → 真实 ChatClient 线程 → MockLLM →
    信号驱动 UI 槽 → 气泡/步骤/状态/用时/历史全部落地。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.tmp = Path(tempfile.mkdtemp())
        cls._orig = (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR)
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"

    @classmethod
    def tearDownClass(cls):
        (cw._HISTORY_PATH, cw._SESSIONS_PATH,
         cw._SESSIONS_DIR) = cls._orig

    def setUp(self):
        cw._history_clear()
        if cw._SESSIONS_PATH.exists():
            cw._SESSIONS_PATH.unlink()
        self._patches = []

    def tearDown(self):
        for p in self._patches:
            p.stop()
        cw._history_clear()

    def _make_window(self, srv):
        cfg = {"remember": True, "persona_prompt": "",
               "history_limit": 20, "api_key": srv.config["api_key"],
               "api_base": srv.config["api_base"],
               "model": srv.config["model"], "web_search": True}
        p = mock.patch.object(cw.ai_config, "load_config",
                              side_effect=lambda: dict(cfg))
        p.start()
        self._patches.append(p)
        p2 = mock.patch.object(cw.ai_config, "save_config",
                               side_effect=lambda c: None)
        p2.start()
        self._patches.append(p2)
        win = ChatWindow()
        return win

    def _wait_done(self, win, timeout=15):
        loop = QEventLoop()
        deadline = time.time() + timeout

        def check():
            busy = win._stream_start is not None or (
                win._client is not None and win._client.isRunning())
            if not busy or time.time() > deadline:
                loop.quit()
            else:
                QTimer.singleShot(20, check)

        QTimer.singleShot(20, check)
        loop.exec_()

    def test_e2e_multi_round_with_comments(self):
        """用户场景端到端：多轮工具 + SSE 注释 + 思考流，全链路不卡。"""
        rounds = [
            dict(lines=tool_call_round(), comments=True),
            dict(lines=text_round("杭州今天晴。", reasoning="查到了。"),
                 comments=True),
        ]
        with MockLLM(rounds=rounds) as srv:
            win = self._make_window(srv)
            with mock.patch.object(ai_client, "web_search",
                                   return_value="1. 天气（https://e.com/w）"):
                win._input.setPlainText("杭州天气怎么样")
                win.send()
                self._wait_done(win)
                doc_text = win._view.toPlainText()
            # 回答完整落地（两轮文本都进了气泡）
            self.assertIn("杭州今天晴。", doc_text)
            # 完成状态行：已完成 + 用时
            self.assertIn("✓ 已完成", doc_text)
            self.assertIn("用时", doc_text)
            # 步骤区留痕：搜索步骤 + 思考步骤
            self.assertTrue(any("正在搜索" in s for s in win._stream_steps)
                            or "正在搜索" in doc_text)
            # 历史落地：assistant 消息含用时与来源
            asst = [m for m in win._history if m.get("role") == "assistant"]
            self.assertTrue(asst)
            self.assertEqual(asst[-1]["content"], "杭州今天晴。")
            self.assertIn("elapsed", asst[-1])
            self.assertGreaterEqual(asst[-1]["elapsed"], 0.0)
            # 发送按钮复位
            self.assertEqual(win._btn_send.text(), "发送")
            win.close()

    def test_pending_shows_generating_status(self):
        """生成中：回答上部显示「⏳ 生成中…」；完成后换成已完成+用时。"""
        script = [sse_chunk("第一句"), {"sleep": 0.15}, sse_chunk("第二句"),
                  sse_chunk(finish_reason="stop"), sse_done()]
        with MockLLM(script=script) as srv:
            win = self._make_window(srv)
            win._input.setPlainText("讲两句")
            win.send()
            # 生成期间：pending 气泡里有状态行（等第一块落地即查）
            deadline = time.time() + 5
            while time.time() < deadline and win._stream_start is None:
                self.app.processEvents()
            mid_html = win._view.toHtml()
            self.assertIn("生成中", mid_html)
            self._wait_done(win)
            doc_text = win._view.toPlainText()
            self.assertIn("第一句第二句", doc_text.replace("\n", ""))
            self.assertIn("✓ 已完成", doc_text)
            self.assertIn("用时", doc_text)
            self.assertNotIn("生成中", doc_text)   # 完成后状态行撤下
            win.close()

    def test_streaming_renders_markdown_before_done(self):
        """渲染式流式：流式期间正文就是渲染后的（加粗生效），不是纯文本。"""
        script = [sse_chunk("**重要**开头"), {"sleep": 0.8},
                  sse_chunk("结尾"), sse_chunk(finish_reason="stop"),
                  sse_done()]
        with MockLLM(script=script) as srv:
            win = self._make_window(srv)
            win._input.setPlainText("讲两句")
            win.send()
            # 确定性等待：第一个增量已到达（full_reply 非空）且第一次
            # 整泡重画已完成（脏标记消费掉）
            deadline = time.time() + 5
            while time.time() < deadline and not win._full_reply:
                self.app.processEvents()
            deadline = time.time() + 5
            while time.time() < deadline and win._stream_pending_text:
                self.app.processEvents()
            # 流中态断言：0.8s 窗口内流必然还在生成中
            self.assertIsNotNone(win._stream_start,
                                 "流在首个增量渲染前就结束了（窗口不足）")
            mid_html = win._view.toHtml()
            self.assertIn("生成中", mid_html)
            # 流式中加粗已渲染（<b>/<strong> 或 font-weight），不再是裸 ** 文本
            self.assertTrue(
                ("<b>" in mid_html or "<strong>" in mid_html
                 or "font-weight" in mid_html),
                "流式期间 Markdown 未渲染：%s" % mid_html[:400])
            self.assertNotIn("**", win._view.toPlainText())
            self._wait_done(win)
            self.assertIn("重要", win._view.toPlainText())
            win.close()

    def test_e2e_failure_shows_error_bubble(self):
        """HTTP 401：端到端落到红色错误气泡 + 发送按钮复位。"""
        with MockLLM(status=401,
                     body='{"error": {"message": "bad key"}}') as srv:
            win = self._make_window(srv)
            win._input.setPlainText("你好")
            win.send()
            self._wait_done(win)
            doc_text = win._view.toPlainText()
            self.assertIn("⚠️", doc_text)
            self.assertEqual(win._btn_send.text(), "发送")
            win.close()


if __name__ == "__main__":
    unittest.main()
