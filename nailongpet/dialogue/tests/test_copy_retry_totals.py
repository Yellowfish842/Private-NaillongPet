"""P0 三件套测试：整条消息复制 / 失败重试 / 会话累计 token / 网络自动重试。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest nailongpet.dialogue.tests.test_copy_retry_totals -v
"""
import json
import os
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QThread, QUrl, pyqtSignal
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import ChatWindow

FAKE_CFG = {"remember": True, "persona_prompt": "你是奶龙",
            "history_limit": 20, "api_key": "sk-test"}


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

    def tearDown(self):
        pass

    def _win(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        return win

    def _fill(self, win, history, view_messages):
        win._history = history
        win._history_view_messages = view_messages
        win._sync_reply_history_indices()


class CopyMsgTests(WindowCase):
    """整条消息复制：链接渲染 + 点击进剪贴板。"""

    def test_copy_link_rendered_on_finished_assistant(self):
        win = self._win()
        html = win._bubble_html("assistant", "正文内容", message_id="mid1")
        self.assertIn('href="copymsg:mid1"', html)
        self.assertIn(">复制</a>", html)              # 独立复制按钮
        self.assertIn('href="delmsg:mid1"', html)     # 独立删除按钮
        self.assertNotIn("select:", html)             # 多选模式已移除
        win.close()

    def test_copy_link_absent_on_pending_error_user(self):
        win = self._win()
        pending = win._bubble_html("assistant", "流式中", pending=True)
        self.assertNotIn("copymsg:", pending)
        err = win._bubble_html("assistant", "出错", error=True,
                               message_id="midE")
        self.assertNotIn("copymsg:", err)
        user = win._bubble_html("user", "问", message_id=None)
        self.assertNotIn("copymsg:", user)
        win.close()

    def test_click_copies_original_markdown(self):
        from PyQt5.QtWidgets import QApplication
        win = self._win()
        source = "**加粗** 和 `代码` 原文"
        self._fill(
            win,
            [{"role": "user", "content": "q"},
             {"role": "assistant", "content": source}],
            [{"role": "user", "text": "q"},
             {"role": "assistant", "text": source, "id": "mid1"}])
        win._on_anchor_clicked(QUrl("copymsg:mid1"))
        self.assertEqual(QApplication.clipboard().text(), source)
        self.assertEqual(win._lbl_status.text(), "已复制到剪贴板")
        win.close()

    def test_click_with_unknown_id_is_noop(self):
        win = self._win()
        before = QApplication.clipboard().text()
        win._on_anchor_clicked(QUrl("copymsg:ghost-id"))
        self.assertEqual(QApplication.clipboard().text(), before)
        win.close()


class RetryLinkTests(WindowCase):
    """错误气泡的「↻ 重试」：链接只出现在错误消息上。"""

    def test_retry_link_on_error_bubble_only(self):
        win = self._win()
        err = win._bubble_html("assistant", "⚠️ 连接超时", error=True,
                               message_id="midE")
        self.assertIn('href="retry:midE"', err)
        self.assertIn(">重试</a>", err)
        ok = win._bubble_html("assistant", "正常回复", message_id="midK")
        self.assertNotIn("retry:", ok)
        win.close()

    def test_error_flag_survives_history_reload(self):
        """重启后重画历史：错误回复保留 error 标记（红色气泡 + 重试链接）。"""
        win = self._win()
        win._history = [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "⚠️ 连接超时了"},
        ]
        win._render_history()
        err_view = win._history_view_messages[1]
        self.assertTrue(err_view.get("error"))
        html = win._view.document().toHtml()
        self.assertIn("retry:", html)            # 重试链接可点
        self.assertNotIn('bgcolor="#ffffff"',    # 不再被渲染成白卡
                         win._bubble_html("assistant", "x", error=True,
                                          message_id="midZ"))
        win.close()


class RetryActionTests(WindowCase):
    """_retry_failed 行为：撤错误回复、保留提问、重新发起请求。"""

    class FakeClient(QThread):
        sig_delta = pyqtSignal(str)
        sig_done = pyqtSignal(str)
        sig_failed = pyqtSignal(str)
        sig_status = pyqtSignal(str)   # 认真模式过程状态（对齐 ChatClient）

        def __init__(self, config, history, user_text, parent=None):
            super().__init__(parent)
            self.config = config
            self.history = history
            self.user_text = user_text
            self.started = False

        def start(self):
            self.started = True      # 不真启动线程

        def cancel(self):
            pass                     # closeEvent 会调用

    def _error_state(self, win):
        self._fill(
            win,
            [{"role": "user", "content": "帮我算 1+1"},
             {"role": "assistant", "content": "⚠️ 连接超时了"}],
            [{"role": "user", "text": "帮我算 1+1"},
             {"role": "assistant", "text": "⚠️ 连接超时了",
              "error": True, "id": "midE"}])

    def test_retry_removes_error_and_relaunches(self):
        win = self._win()
        self._error_state(win)
        with unittest.mock.patch.object(cw, "ChatClient",
                                        self.FakeClient):
            win._retry_failed("midE")
        self.assertEqual(len(win._history), 1)             # 错误回复已撤
        self.assertEqual(win._history[0]["role"], "user")  # 提问保留
        client = win._client
        self.assertIsInstance(client, self.FakeClient)
        self.assertTrue(client.started)
        self.assertEqual(client.user_text, "帮我算 1+1")   # 原提问重发
        self.assertEqual(client.history, [])   # 末尾提问由 user_text 传（同 send）
        self.assertEqual(win._btn_send.text(), "■ 停止")   # 按钮切停止态
        win.close()

    def test_retry_busy_is_rejected(self):
        win = self._win()
        self._error_state(win)
        win._stream_start = 1        # 模拟回复进行中
        try:
            with unittest.mock.patch.object(cw, "ChatClient",
                                            self.FakeClient):
                win._retry_failed("midE")
            self.assertEqual(len(win._history), 2)             # 未动历史
            self.assertIn("还在回复中", win._lbl_status.text())
        finally:
            win._stream_start = None   # 复位，避免 close 清理踩空
            win.close()

    def test_retry_non_error_id_is_noop(self):
        win = self._win()
        self._fill(
            win,
            [{"role": "user", "content": "q"},
             {"role": "assistant", "content": "正常回复"}],
            [{"role": "user", "text": "q"},
             {"role": "assistant", "text": "正常回复", "id": "midK"}])
        with unittest.mock.patch.object(cw, "ChatClient",
                                        self.FakeClient):
            win._retry_failed("midK")
        self.assertEqual(len(win._history), 2)
        self.assertIsNone(win._client)
        win.close()


class TokenTotalTests(WindowCase):
    """会话累计 token：求和、格式化、脏数据忽略。"""

    def test_sums_assistant_tokens(self):
        win = self._win()
        win._history = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "a",
             "tokens": {"total": 30}},
            {"role": "user", "content": "hi2"},
            {"role": "assistant", "content": "b",
             "tokens": {"total": 12}},
        ]
        win._update_token_total()
        self.assertEqual(win._lbl_tokens.text(), "累计 42 tokens")
        win.close()

    def test_empty_history_shows_nothing(self):
        win = self._win()
        win._update_token_total()
        self.assertEqual(win._lbl_tokens.text(), "")
        win.close()

    def test_invalid_tokens_ignored(self):
        win = self._win()
        win._history = [
            {"role": "assistant", "content": "x", "tokens": "bad"},
            {"role": "assistant", "content": "y", "tokens": None},
            {"role": "assistant", "content": "z",
             "tokens": {"total": "7"}},
        ]
        win._update_token_total()      # 不抛异常
        self.assertEqual(win._lbl_tokens.text(), "累计 7 tokens")
        win.close()

    def test_refreshed_after_render(self):
        """重画历史（切换/删除/清空后）会自动刷新累计值。"""
        win = self._win()
        win._history = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "a", "tokens": {"total": 5}},
        ]
        win._render_native_history()
        self.assertEqual(win._lbl_tokens.text(), "累计 5 tokens")
        win.close()


class StreamRetryTests(unittest.TestCase):
    """ai_client 网络层自动重试：连接失败/超时/5xx 各重试一次。"""

    class FakeResp:
        def __init__(self, status=200, lines=()):
            self.status_code = status
            self._lines = list(lines)
            self.text = ""                   # 属性（error_message 会读）

        def iter_content(self, chunk_size=None):
            for line in self._lines:
                yield line

        def json(self):
            raise ValueError("not json")     # 模拟非 JSON 错误响应

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    @staticmethod
    def _sse(text):
        payload = json.dumps({"choices": [{"delta": {"content": text}}]})
        return ("data: %s\n\n" % payload).encode("utf-8")

    def setUp(self):
        import nailongpet.dialogue.ai_client as ac
        self.ac = ac
        self.payload = {"config": {"api_base": "https://x.example",
                                   "api_key": "k", "model": "m",
                                   "max_tokens": 16, "temperature": 0.5},
                        "messages": []}
        self.stop = threading.Event()

    def _run(self, post):
        # SimpleNamespace does not unwrap staticmethod; Python 3.9 keeps it as a
        # non-callable descriptor object, while newer interpreters differ.
        fake = SimpleNamespace(exceptions=self.ac.requests.exceptions,
                               post=post)
        with unittest.mock.patch.object(self.ac, "requests", fake), \
                unittest.mock.patch.object(self.ac.time, "sleep",
                                           lambda s: None):
            return list(self.ac._stream_round(self.payload, self.stop))

    def test_connection_error_retries_once(self):
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise self.ac.requests.exceptions.ConnectionError("boom")
            return self.FakeResp(200, [self._sse("hi"), b"data: [DONE]\n\n"])

        events = self._run(post)
        self.assertEqual(calls["n"], 2)          # 失败一次后自动重试成功
        texts = [e["text"] for e in events if e.get("text")]
        self.assertEqual(texts, ["hi"])

    def test_connection_error_falls_back_to_direct(self):
        """系统代理掐断连接（SSL EOF 等）：默认方案失败两次后第三拍
        强制绕过代理直连成功（macOS 系统代理 × 校园网 API 的实际故障）。"""
        calls = []

        def post(*a, **k):
            calls.append(k.get("proxies"))
            if len(calls) <= 2:
                raise self.ac.requests.exceptions.ConnectionError(
                    "SSL: UNEXPECTED_EOF_WHILE_READING")
            return self.FakeResp(200, [self._sse("直连成功"),
                                       b"data: [DONE]\n\n"])

        events = self._run(post)
        self.assertEqual(len(calls), 3)
        # 前两拍跟随系统/环境代理（proxies=None），第三拍强制直连
        self.assertIsNone(calls[0])
        self.assertIsNone(calls[1])
        self.assertEqual(calls[2], {"http": None, "https": None})
        texts = [e["text"] for e in events if e.get("text")]
        self.assertEqual(texts, ["直连成功"])

    def test_direct_fallback_exhausted_raises_with_hint(self):
        """直连兜底也失败：报错带排查提示（代理/网络）。"""
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            raise self.ac.requests.exceptions.ConnectionError("refused")

        with self.assertRaises(self.ac.ChatError) as ctx:
            self._run(post)
        self.assertEqual(calls["n"], 3)          # 默认×2 + 直连×1
        self.assertIn("连不上服务器", str(ctx.exception))
        self.assertIn("直连", str(ctx.exception))

    def test_timeout_retries_once(self):
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise self.ac.requests.exceptions.Timeout("slow")
            return self.FakeResp(200, [self._sse("ok"), b"data: [DONE]\n\n"])

        events = self._run(post)
        self.assertEqual(calls["n"], 2)
        self.assertTrue(any(e.get("text") == "ok" for e in events))

    def test_5xx_retries_once(self):
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                return self.FakeResp(502)
            return self.FakeResp(200, [self._sse("back"), b"data: [DONE]\n\n"])

        events = self._run(post)
        self.assertEqual(calls["n"], 2)
        self.assertTrue(any(e.get("text") == "back" for e in events))

    def test_5xx_twice_raises(self):
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            return self.FakeResp(502)

        with self.assertRaises(self.ac.ChatError):
            self._run(post)
        self.assertEqual(calls["n"], 2)          # 只自动重试一次

    def test_4xx_never_retries(self):
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            return self.FakeResp(401)

        with self.assertRaises(self.ac.ChatError):
            self._run(post)
        self.assertEqual(calls["n"], 1)          # 鉴权类错误不重试

    def test_no_retry_after_stop(self):
        calls = {"n": 0}

        def post(*a, **k):
            calls["n"] += 1
            self.stop.set()                      # 第一次就按了停止
            raise self.ac.requests.exceptions.ConnectionError("x")

        with self.assertRaises(self.ac.ChatError):
            self._run(post)
        self.assertEqual(calls["n"], 1)          # 用户停止后不重试


if __name__ == "__main__":
    unittest.main()
