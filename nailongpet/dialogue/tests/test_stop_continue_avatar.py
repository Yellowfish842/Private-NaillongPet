"""停止→「已终止」→「继续」链路 + 换头像不打断流式回复。

对应 2026-11-30 用户反馈：
1. AI 对话中切换头像会把正在生成的回答抹掉并中断生成（现要求：
   不消失、不中断）；
2. 点「■ 停止」终止后，对话应返回「已终止」（不再伪装成完整回复）；
3. 终止的消息下方不出现「复制」按钮，改为「继续」（点了从半截
   回答处接着生成）。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest nailongpet.dialogue.tests.test_stop_continue_avatar -v
"""
import os
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_parts.common import _plain_messages
from nailongpet.dialogue.chat_parts.send_mixin import CONTINUE_PROMPT
from nailongpet.dialogue.chat_window import ChatWindow

FAKE_CFG = {"remember": True, "persona_prompt": "", "history_limit": 20,
            "api_key": "sk-test"}


class FakeClient(QThread):
    """替身 ChatClient：不联网；信号齐备，测试手动 emit 驱动槽函数。"""
    sig_delta = pyqtSignal(str)
    sig_done = pyqtSignal(str)
    sig_failed = pyqtSignal(str)
    sig_status = pyqtSignal(str)

    def __init__(self, config, history, user_text, parent=None):
        super().__init__(parent)
        self.config = config
        self.history = history
        self.user_text = user_text
        self.started = False
        self.usage = None            # _finish_reply 会读
        self.sources = []
        self.reasoning_text = ""

    def start(self, *args):
        self.started = True       # 不真起线程

    def cancel(self):
        pass                      # stop()/closeEvent 会调用


class WindowCase(unittest.TestCase):
    """公共 fixture：配置/存储指向临时目录，构造现成 ChatWindow。"""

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

    def _launch(self, win, question="讲个故事", pieces=()):
        """挂上假客户端进入流式态，并按序投递几段增量。"""
        with mock.patch.object(cw, "ChatClient", FakeClient):
            win._history = [{"role": "user", "content": question}]
            win._launch_request(question)
        for p in pieces:
            win._on_delta(p)
        return win._client


class TerminatedBubbleHtmlTests(WindowCase):
    """「已终止」气泡渲染：顶部标记 + 「继续」替代「复制」。"""

    def test_terminated_bubble_marker_and_continue_link(self):
        win = self._win()
        html = win._bubble_html("assistant", "写了一半", terminated=True,
                                message_id="m1")
        self.assertIn("已终止", html)
        self.assertIn('href="cont:m1"', html)
        self.assertIn("继续", html)
        self.assertNotIn("copymsg:m1", html)       # 复制按钮不再出现
        self.assertNotIn("已完成", html)
        self.assertIn('href="delmsg:m1"', html)    # 删除保留
        win.close()

    def test_finished_bubble_unaffected(self):
        win = self._win()
        html = win._bubble_html("assistant", "完整回答", message_id="m2",
                                elapsed=2.5)
        self.assertIn('href="copymsg:m2"', html)
        self.assertIn("已完成", html)
        self.assertNotIn("cont:m2", html)
        self.assertNotIn("已终止", html)
        win.close()


class StopTerminatedTests(WindowCase):
    """点「■ 停止」：半截回答保留并标记「已终止」，按钮回「发送」。"""

    def test_stop_marks_partial_terminated(self):
        win = self._win()
        self._launch(win, pieces=("从前有座", "山"))
        win.stop()
        entry = win._history[-1]
        self.assertTrue(entry.get("terminated"))
        self.assertEqual(entry["content"], "从前有座山")
        self.assertEqual(win._btn_send.text(), "发送")
        self.assertIn("已终止", win._lbl_status.text())
        # 气泡落定：终止标记 + cont: 继续链接在文档里可见
        view = win._history_view_messages[-1]
        self.assertTrue(view.get("terminated"))
        html = win._view.document().toHtml()
        self.assertIn("cont:", html)
        self.assertIn("从前有座山", win._view.document().toPlainText())
        win.close()

    def test_stop_before_first_token_still_records_terminated(self):
        """一个字都没生成就停止：也留一条空内容的「已终止」记录，
        下方同样给「继续」。"""
        win = self._win()
        self._launch(win)
        win.stop()
        self.assertEqual(win._history[-1],
                         {"role": "assistant", "content": "",
                          "terminated": True})
        self.assertEqual(win._btn_send.text(), "发送")
        win.close()

    def test_terminated_flag_survives_save_and_reload(self):
        """落盘保留标志；重开会话重画仍是「已终止 + 继续」形态。"""
        plain = _plain_messages([
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "半截", "terminated": True}])
        self.assertTrue(plain[1].get("terminated"))

        win = self._win()
        win._history = [{"role": "user", "content": "q"},
                        {"role": "assistant", "content": "半截",
                         "terminated": True}]
        win._render_history()
        view = win._history_view_messages[-1]
        self.assertTrue(view.get("terminated"))
        html = win._view.document().toHtml()
        self.assertIn("cont:", html)
        self.assertNotIn("copymsg:", html)
        win.close()


class ContinueTerminatedTests(WindowCase):
    """「▶ 继续」：撤终止条目，以半截回答作种子请求续写。"""

    def _terminated(self, win, partial="从前有座"):
        win._history = [{"role": "user", "content": "讲故事"},
                        {"role": "assistant", "content": partial,
                         "terminated": True}]
        win._history_view_messages = [
            {"role": "user", "text": "讲故事"},
            {"role": "assistant", "text": partial,
             "terminated": True, "id": "mT"}]
        win._sync_reply_history_indices()

    def test_continue_seeds_bubble_and_sends_partial_context(self):
        win = self._win()
        self._terminated(win)
        with mock.patch.object(cw, "ChatClient", FakeClient):
            win._continue_terminated("mT")
        client = win._client
        self.assertIsInstance(client, FakeClient)
        self.assertTrue(client.started)
        # 模型侧：原提问保留 + 半截回答作 assistant 上下文 + 隐藏续写指令
        self.assertEqual(client.history[-2],
                         {"role": "user", "content": "讲故事"})
        self.assertEqual(client.history[-1],
                         {"role": "assistant", "content": "从前有座"})
        self.assertEqual(client.user_text, CONTINUE_PROMPT)
        # 界面侧：气泡以半截回答作种子；终止条目已撤；按钮切停止态
        self.assertEqual(win._full_reply, "从前有座")
        self.assertEqual(len(win._history), 1)
        self.assertEqual(win._btn_send.text(), "■ 停止")
        # 续写完成：种子+续篇合并成一条完整回复，不再带终止标记
        client.sig_delta.emit("，山上有座庙")
        client.sig_done.emit("，山上有座庙")
        merged = win._history[-1]
        self.assertEqual(merged["content"], "从前有座，山上有座庙")
        self.assertFalse(merged.get("terminated"))
        self.assertEqual(win._btn_send.text(), "发送")
        win.close()

    def test_continue_empty_partial_reasks_original_question(self):
        win = self._win()
        self._terminated(win, partial="")
        with mock.patch.object(cw, "ChatClient", FakeClient):
            win._continue_terminated("mT")
        client = win._client
        self.assertEqual(client.user_text, "讲故事")   # 原提问重发
        self.assertEqual(client.history, [])
        self.assertEqual(win._full_reply, "")
        win._stream_start = None       # 避免 closeEvent 再落一条终止记录
        win.close()

    def test_continue_while_busy_rejected(self):
        win = self._win()
        self._terminated(win)
        win._stream_start = 1
        try:
            win._continue_terminated("mT")
            self.assertEqual(len(win._history), 2)     # 未动历史
            self.assertIn("还在回复中", win._lbl_status.text())
        finally:
            win._stream_start = None
            win.close()

    def test_continue_on_normal_reply_is_noop(self):
        """普通（未终止）回复没有 cont 入口，直接调用也安全跳过。"""
        win = self._win()
        win._history = [{"role": "user", "content": "q"},
                        {"role": "assistant", "content": "正常回复"}]
        win._history_view_messages = [
            {"role": "user", "text": "q"},
            {"role": "assistant", "text": "正常回复", "id": "mK"}]
        win._sync_reply_history_indices()
        win._continue_terminated("mK")
        self.assertEqual(len(win._history), 2)
        self.assertIsNone(win._client)
        win.close()

    def test_anchor_cont_routes_to_continue(self):
        from PyQt5.QtCore import QUrl
        win = self._win()
        self._terminated(win)
        with mock.patch.object(cw, "ChatClient", FakeClient):
            win._on_anchor_clicked(QUrl("cont:mT"))
        self.assertIsInstance(win._client, FakeClient)
        self.assertEqual(win._full_reply, "从前有座")
        win._stream_start = None
        win.close()


class AvatarDuringStreamTests(WindowCase):
    """流式生成中换头像：回答不消失、请求不中断（用户反馈修复）。"""

    def test_avatar_change_keeps_reply_and_stream_alive(self):
        win = self._win()
        client = self._launch(win, pieces=("已经生成的", "半截回答"))
        win._on_user_avatar_changed()          # 生成中换头像
        # 流式状态仍在：游标有效、视图末尾是流式气泡、文字没丢
        self.assertIsNotNone(win._stream_start)
        last = win._history_view_messages[-1]
        self.assertTrue(last.get("streaming"))
        self.assertIn("已经生成的半截回答",
                      win._view.document().toPlainText())
        # 后续增量照常续上，完成后合并落历史
        client.sig_delta.emit("，后来呢")
        client.sig_done.emit("已经生成的半截回答，后来呢")
        self.assertEqual(win._history[-1]["content"],
                         "已经生成的半截回答，后来呢")
        self.assertFalse(win._history[-1].get("terminated"))
        self.assertEqual(win._btn_send.text(), "发送")
        win.close()

    def test_avatar_change_before_first_token_keeps_placeholder(self):
        win = self._win()
        client = self._launch(win)
        win._on_user_avatar_changed()
        self.assertIsNotNone(win._stream_start)
        self.assertIn("生成中", win._view.document().toPlainText())
        client.sig_delta.emit("终于出来了")
        client.sig_done.emit("终于出来了")
        self.assertEqual(win._history[-1]["content"], "终于出来了")
        win.close()

    def test_avatar_change_keeps_reasoning_and_steps(self):
        win = self._win()
        client = self._launch(win)
        sig_reasoning = getattr(client, "sig_reasoning", None)
        win._on_reasoning("先想想")            # 思考流先到
        win._on_client_status("🔍 正在搜索")   # 步骤行
        win._on_user_avatar_changed()
        plain = win._view.document().toPlainText()
        # 生成中思考区默认展开：思考流与步骤行都在文档里
        # （2026-12-01：步骤行带「工具+做了什么」注释，按关键词匹配）
        self.assertIn("思考过程：先想想", plain)
        self.assertIn("🔍 正在搜索", plain)
        self.assertIsNotNone(win._stream_start)
        client.sig_done.emit("答案")
        self.assertEqual(win._history[-1]["content"], "答案")
        win.close()


class FinishSaveErrorTests(WindowCase):
    """完成收尾时落盘失败不许炸窗口（KNOWN_ISSUES #25 回归锁）。

    _finish_reply 挂在 sig_done 槽链上：PyQt5 ≥5.5 对槽内未捕获异常
    默认 qFatal → 整个进程 abort。磁盘满/权限等 OSError 曾把桌宠当场
    打挂（回答其实已在内存里，只是存不下）。
    """

    def test_oserror_in_history_save_keeps_window_alive(self):
        win = self._win()
        client = self._launch(win, pieces=("片段一",))
        with mock.patch.object(cw, "ChatClient", FakeClient), \
            mock.patch(
                "nailongpet.dialogue.chat_parts.send_mixin._history_save",
                side_effect=OSError("磁盘已满")):
            client.sig_done.emit("片段一")   # 不许抛出来
        self.assertEqual(win._history[-1]["content"], "片段一")
        self.assertIn("保存聊天记录失败", win._lbl_status.text())
        self.assertEqual(win._btn_send.text(), "发送")   # 收尾照常走完
        win.close()


class ThinkingToggleDuringStreamTests(WindowCase):
    """生成中点旧气泡「思考过程」不许破坏流式区（#26 回归锁）。

    _toggle_thinking 已完成分支整页重画：pending 气泡的视图消息没有
    streaming 快照，重画后变成空泡、_stream_bubble_start/_end 游标
    失效，下一帧 removeSelectedText 按旧坐标删文——回答花屏丢内容。
    """

    def test_completed_bubble_toggle_deferred_while_streaming(self):
        win = self._win()
        win._history = [{"role": "user", "content": "旧问题"},
                        {"role": "assistant", "content": "旧回答",
                         "steps": ["🔍 联网搜索 — 检索网页资料"]}]
        win._render_history()
        mid = next(m["id"] for m in win._history_view_messages
                   if m.get("id"))
        client = self._launch(win, question="新问题", pieces=("新片段",))
        bubble_start = win._stream_bubble_start
        win._toggle_thinking(mid)             # 生成中点旧气泡
        self.assertEqual(win._stream_bubble_start, bubble_start,
                         "流式游标被动过：整页重画破坏了续流区")
        self.assertIn("生成", win._lbl_status.text())
        self.assertTrue(win._stream_start is not None)
        # 收尾链路完好：完成后新旧内容都在文档里
        with mock.patch.object(cw, "ChatClient", FakeClient):
            client.sig_done.emit("新片段")
        plain = win._view.document().toPlainText()
        self.assertIn("新片段", plain)
        self.assertIn("旧回答", plain)
        win.close()

    def test_stream_bubble_toggle_still_works(self):
        """点的是生成中气泡自己的思考区（think:stream）：不受守卫影响。"""
        win = self._win()
        self._launch(win, pieces=("半截",))
        before = win._stream_thinking_expanded
        win._toggle_thinking("stream")
        self.assertEqual(win._stream_thinking_expanded, not before)
        self.assertTrue(win._stream_start is not None)
        win.close()


class MemoInvalidatedOnHistoryEditTests(WindowCase):
    """删除/替换消息必须作废前情纪要（KNOWN_ISSUES #27 回归锁）。

    memo.covers 按条数计覆盖位：中段删除后 covers 错位，被跨过的
    消息既不进模型上下文也进不了下次摘要，永久失联。
    """

    def _win_with_two_pairs(self):
        win = self._win()
        win._history = [
            {"role": "user", "content": "问一"},
            {"role": "assistant", "content": "答一"},
            {"role": "user", "content": "问二"},
            {"role": "assistant", "content": "答二"},
        ]
        win._render_history()
        win._session["memo"] = {"text": "旧纪要", "covers": 99}
        mids = [m["id"] for m in win._history_view_messages if m.get("id")]
        return win, mids

    def test_delete_reply_pair_clears_memo(self):
        win, mids = self._win_with_two_pairs()
        win._delete_reply_pair(mids[0])
        self.assertIsNone(win._session.get("memo"))
        self.assertEqual([m["content"] for m in win._history],
                         ["问二", "答二"])
        win.close()

    def test_retry_failed_clears_memo(self):
        win = self._win()
        win._history = [{"role": "user", "content": "问"},
                        {"role": "assistant", "content": "⚠️ 网络错误"}]
        win._render_history()
        mid = next(m["id"] for m in win._history_view_messages
                   if m.get("id"))
        win._session["memo"] = {"text": "旧纪要", "covers": 99}
        with mock.patch.object(cw, "ChatClient", FakeClient):
            win._retry_failed(mid)
        self.assertIsNone(win._session.get("memo"))
        self.assertEqual(len(win._history), 1)   # 原提问保留并重发
        win.close()

    def test_continue_terminated_clears_memo(self):
        win = self._win()
        win._history = [{"role": "user", "content": "问"},
                        {"role": "assistant", "content": "半截回答",
                         "terminated": True}]
        win._render_history()
        mid = next(m["id"] for m in win._history_view_messages
                   if m.get("id"))
        win._session["memo"] = {"text": "旧纪要", "covers": 99}
        with mock.patch.object(cw, "ChatClient", FakeClient):
            win._continue_terminated(mid)
        self.assertIsNone(win._session.get("memo"))
        self.assertIsInstance(win._client, FakeClient)   # 续写已发起
        win.close()


if __name__ == "__main__":
    unittest.main()
