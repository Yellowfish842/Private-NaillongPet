"""流式滚动卡顿修复回归锁（2026-11-30）。

回归背景：回复生成期间上下滚动明显卡顿。三处叠加根因——
① 增量渲染只按「空行/闭合围栏」定稿前缀，长段落内部每帧整段重渲染
   （实测 34ms/帧）→ 细化为逐行定稿（_stream_advance_state）；
② 整泡重画每帧 remove+insert 让 QTextDocument 行布局缓存作废，撞上
   滚动帧即掉帧 → 滚轮活跃期间暂停重画（_user_scrolling）；
③ 消息文档撤销栈每帧积压整段快照 → 关闭 undoRedo + 重画合并单个
   编辑块。

运行：
    QT_QPA_PLATFORM=offscreen python3 -m unittest \
        nailongpet.dialogue.tests.test_stream_scroll -v

内存说明：ChatWindow 很重（含富文本/资源加载，单实例 RSS ≈100MB），
WorkBuddy 沙箱有整机内存上限，多实例易被 SIGTERM。故本模块所有测试
类共享一个进程级窗口单例（见 _shared_win），测试间用 _blank 清场。
"""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QTextDocument

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import ChatWindow

FAKE_CFG = {"remember": True, "persona_prompt": "你是奶龙",
            "history_limit": 20, "api_key": "sk-test"}

# 覆盖各类块级结构的流式素材（含行内 $$ 起手的跨行展示公式）
FUZZ_SAMPLES = [
    "纯文本一行\n纯文本二行\n纯文本三行",
    "段落甲\n\n段落乙\n\n段落丙",
    "前言\n- 列表一\n- 列表二\n- 列表三\n\n收尾段落",
    "1. 有序甲\n2. 有序乙\n结束",
    "看这个表\n| 项目 | 值 |\n| --- | --- |\n| 甲 | 1 |\n| 乙 | 2 |\n表格后面",
    "文字 $$\nx^2 + y^2 = z^2\n$$ 更多文字\n\n下一段",
    "行内 $a$ 公式和独立公式：\n\\[\n\\int_0^1 x dx\n\\]\n完毕",
    "代码演示\n```python\ndef f(x):\n    return x + 1\n```\n代码后段落",
    "> 引用一\n> 引用二\n引用后段落",
    "# 标题\n正文行一\n正文行二",
    "混合\n\n```py\na=1\n```\n\n- 甲\n- 乙\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n收尾",
    "长段落测试 " + "很多很多文字，" * 40 + "\n第二行\n第三行",
]


def _plain(html):
    d = QTextDocument()
    d.setHtml(html)
    return d.toPlainText()


# ── 进程级窗口单例：整个测试模块只建一个 ChatWindow，规避沙箱内存上限 ──
# _APP 必须是模块级常驻引用：局部 QApplication 变量在函数返回后若被 GC，
# PyQt 会连带销毁 QApplication 与其下全部子控件（否则测试里窗口对象仍在、
# 子控件却报 "wrapped C/C++ object ... has been deleted"）。
_WIN = None
_APP = None
_TMP = None
_ORIG = None


def _shared_win():
    global _WIN, _APP, _TMP, _ORIG
    if _WIN is not None:
        return _WIN
    _APP = QApplication.instance() or QApplication([])
    _APP.setQuitOnLastWindowClosed(False)
    _TMP = Path(tempfile.mkdtemp())
    _ORIG = (cw._HISTORY_PATH, cw._SESSIONS_PATH, cw._SESSIONS_DIR,
             ai_config.load_config)
    cw._HISTORY_PATH = _TMP / "chat_history.json"
    cw._SESSIONS_PATH = _TMP / "chat_sessions.json"
    cw._SESSIONS_DIR = _TMP / "sessions_arch"
    ai_config.load_config = lambda: dict(FAKE_CFG)
    cw._history_clear()
    if cw._SESSIONS_PATH.exists():
        cw._SESSIONS_PATH.unlink()
    _WIN = ChatWindow()
    _WIN._cfg = dict(FAKE_CFG)
    return _WIN


class _SharedWinTests(unittest.TestCase):
    """所有测试类共用进程级唯一窗口，用例前 _blank 清场，互不污染。"""

    def setUp(self):
        self.win = _shared_win()

    def _blank(self):
        """清空气泡 + 复位流式/滚动状态，回到干净起点（窗口跨用例共享，
        必须把滚轮暂停位一并清零，否则上一用例遗留的 _user_scrolling
        会让下一用例的重画被误判为「滚动中」而跳过）。"""
        win = self.win
        win._reset_stream_pending()
        win._user_scrolling = False
        if win._scroll_pause_timer.isActive():
            win._scroll_pause_timer.stop()
        win._full_reply = ""
        win._history_view_messages = []
        win._view.clear()
        win._ensure_avatar_resource()
        return win


class LineFinalizationTests(_SharedWinTests):
    """逐行定稿：增量渲染与整段渲染逐字一致（渲染器等价）。"""

    def test_stream_boundary_incremental_matches_full(self):
        """逐帧喂入（每次只到半行）与整段一次性扫描的边界序列一致。"""
        win = self.win
        for text in FUZZ_SAMPLES:
            full_cut = win._stream_safe_boundary(text)
            win._reset_stream_pending()
            for i in range(1, len(text) + 1):
                win._stream_body_html(text[:i])
            self.assertEqual(
                len(win._stream_fin_text), full_cut,
                "增量定稿 %d != 全量定稿 %d：%r" % (
                    len(win._stream_fin_text), full_cut, text[:50]))

    def test_incremental_body_html_identical_for_all_samples(self):
        """任意素材逐字喂入后，增量上屏文本与整段渲染逐字一致。

        连续纯文本行分别渲染成 <div>A</div><div>B</div>，整段渲染成
        <div>A<br>B</div>——二者 QTextDocument 版式（行位置/高度）与
        toPlainText 完全一致（已实证），故按 toPlainText 比对，不比
        中间态 HTML 字符串。完成收尾本就用整段 _md_html 重画。
        """
        win = self.win
        for text in FUZZ_SAMPLES:
            win._reset_stream_pending()
            step = max(1, len(text) // 30)
            for i in range(step, len(text), step):
                win._stream_body_html(text[:i])
            got = _plain(win._stream_body_html(text))
            win._reset_stream_pending()
            want = _plain(win._math_markdown_html(text, math_images=False))
            self.assertEqual(got, want,
                             "增量渲染与整段渲染不一致：%r" % text[:50])

    def test_boundary_never_splits_fences_math_tables(self):
        """定稿边界永远落在状态机「已出围栏/公式」的行首。"""
        win = self.win
        for text in FUZZ_SAMPLES:
            for i in range(len(text) + 1):
                cut = win._stream_safe_boundary(text[:i])
                self.assertTrue(
                    cut == 0 or text[:cut].endswith("\n"),
                    "边界不在行尾换行之后：%r cut=%d" % (text[:i], cut))
                self.assertEqual(text[:cut].count("```") % 2, 0,
                                 "边界切进围栏：%r cut=%d" % (text[:i], cut))
                self.assertEqual(text[:cut].count("$$") % 2, 0,
                                 "边界切进展示公式：%r cut=%d"
                                 % (text[:i], cut))

    def test_reset_clears_finalization_cache(self):
        """定稿缓存随流式复位清空（换会话/重画历史不残留旧前缀）。"""
        win = self._blank()
        win._append_bubble("user", "你好")
        win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
        win._stream_body_html("第一段\n第二段\n第三段\n")
        self.assertTrue(win._stream_fin_text)
        win._reset_stream_pending()
        self.assertEqual(win._stream_fin_text, "")
        self.assertEqual(win._stream_fin_html, "")


class ScrollPauseTests(_SharedWinTests):
    """滚轮活跃暂停重画：滚动期间文档零改写，停滚后补画不丢内容。"""

    def _start_stream(self):
        win = self._blank()
        win._append_bubble("user", "你好")
        win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
        return win

    def _send_wheel(self, win):
        from PyQt5.QtCore import QPointF, QPoint, Qt
        from PyQt5.QtGui import QWheelEvent
        ev = QWheelEvent(QPointF(50, 50), QPointF(50, 50),
                         QPoint(0, 0), QPoint(0, -120),
                         Qt.NoButton, Qt.NoModifier,
                         Qt.NoScrollPhase, False)
        QApplication.sendEvent(win._view.viewport(), ev)

    def test_wheel_marks_scrolling_and_pause_expires(self):
        win = self._start_stream()
        self.assertFalse(win._user_scrolling)
        self._send_wheel(win)
        self.assertTrue(win._user_scrolling)
        self.assertTrue(win._scroll_pause_timer.isActive())
        win._scroll_pause_timer.timeout.emit()   # 模拟暂停窗口到期
        self.assertFalse(win._user_scrolling)

    def test_rewrite_skipped_while_scrolling_then_catches_up(self):
        win = self._start_stream()
        win._full_reply = "第一段内容"
        win._stream_pending_text = "x"
        win._stream_last_rewrite = 0.0
        win._rewrite_pending_bubble()
        doc = win._view.document()
        self.assertIn("第一段内容", doc.toPlainText())

        # 滚轮活跃期间：再有增量只落脏标记，文档零改写
        self._send_wheel(win)
        win._full_reply += "\n第二段内容"
        win._stream_pending_text = "y"
        win._rewrite_pending_bubble()
        self.assertIn("第一段内容", doc.toPlainText())
        self.assertNotIn("第二段内容", doc.toPlainText(),
                         "滚动期间文档被改写（布局缓存必失效）")
        self.assertEqual(win._stream_pending_text, "y", "暂停时脏标记必须保留")

        # 停滚：flush 补画，内容不丢。真实场景停滚→定时器补画的间隔
        # 远大于自适应节流窗口，测试内把 last_rewrite 归零模拟时间流逝，
        # 隔离掉节流、只验「暂停不丢内容」这一条。
        win._scroll_pause_timer.timeout.emit()
        win._stream_last_rewrite = 0.0
        win._flush_streaming_bubble()
        self.assertIn("第二段内容", doc.toPlainText())
        self.assertEqual(win._stream_pending_text, "")

    def test_flush_keeps_timer_alive_while_scrolling(self):
        win = self._start_stream()
        win._stream_pending_text = "x"
        self._send_wheel(win)
        win._flush_streaming_bubble()
        self.assertTrue(win._stream_timer.isActive())  # 保活轮询

    def test_finish_replaces_even_while_scrolling(self):
        """完成收尾不受滚动暂停影响（最终内容必须上屏）。"""
        win = self._start_stream()
        win._full_reply = "半截"
        win._stream_pending_text = "x"
        win._rewrite_pending_bubble()
        self._send_wheel(win)
        win._replace_pending_bubble("完整最终回答")
        self.assertIn("完整最终回答", win._view.document().toPlainText())
        self.assertFalse(win._user_scrolling)


class DocCostTests(_SharedWinTests):
    """撤销栈关闭与编辑块合并的锁。"""

    def test_message_document_undo_disabled(self):
        """聊天 UI 无撤销语义：消息文档撤销栈必须关闭（长会话每帧
        整段快照是纯内存浪费），且文本编辑区（输入框）不受影响。"""
        self.assertFalse(self.win._view.document().isUndoRedoEnabled())
        self.assertTrue(self.win._input.document().isUndoRedoEnabled())

    def test_rewrite_undo_stack_not_grown(self):
        """撤销栈关闭后，连续重画不再累积撤销数据（undoAvailable
        恒为 False；旧实现每帧都可撤销）。"""
        win = self._blank()
        win._append_bubble("user", "你好")
        win._append_bubble("assistant", cw.THINKING_TEXT, pending=True)
        for i in range(10):
            win._full_reply = "内容%d" % i
            win._stream_pending_text = "x"
            win._stream_last_rewrite = 0.0
            win._rewrite_pending_bubble()
            self.assertFalse(win._view.document().isUndoAvailable())


if __name__ == "__main__":
    unittest.main()
