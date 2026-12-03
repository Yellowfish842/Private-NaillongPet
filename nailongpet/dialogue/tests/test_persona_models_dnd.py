"""会话时间指纹 / 人设简介 / tooltip 延迟 / 模型列表 / 拖放 修复的回归测试。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest \
        nailongpet.dialogue.tests.test_persona_models_dnd -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
from PyQt5.QtGui import QDropEvent, QKeyEvent, QDragLeaveEvent
from PyQt5.QtWidgets import QApplication, QStyle

from nailongpet.dialogue import ai_config
from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue import ai_client as ac
from nailongpet.dialogue.chat_window import ChatWindow, _clean_label, _clean_desc
from nailongpet.dialogue.login_dialog import BrainDialog
from nailongpet.dialogue.sessions_panel import _SessionItem
from nailongpet.dialogue.ui_kit import NailongTooltipStyle

FAKE_CFG = {"remember": True, "persona_prompt": "",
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

    def _win(self):
        win = ChatWindow()
        win._cfg = dict(FAKE_CFG)
        return win

    def _session_by_id(self, win, sid):
        return next(s for s in win._sessions_data["sessions"]
                    if s["id"] == sid)


class FingerprintTests(WindowCase):
    """对话时间只在消息变化时刷新：指纹必须是 JSON 稳定的字符串。"""

    def test_fingerprint_is_string(self):
        win = self._win()
        win._history = [{"role": "user", "content": "你好"}]
        fp = win._session_fingerprint()
        self.assertIsInstance(fp, str)
        self.assertEqual(fp, "1|你好")
        win.close()

    def test_fingerprint_survives_json_roundtrip(self):
        # 模拟落盘再读回：字符串指纹不变，_session_sync 不会刷 updated
        win = self._win()
        win._history = [{"role": "user", "content": "hi"}]
        fp = win._session_fingerprint()
        self.assertEqual(fp, json.loads(json.dumps(fp)))
        win._session["_sync_fp"] = json.loads(json.dumps(fp))
        before = win._session.get("updated") or 0
        win._session_sync()
        self.assertEqual(win._session.get("updated"), before)
        win.close()

    def test_sync_twice_keeps_updated(self):
        win = self._win()
        s = win._session
        s.pop("_sync_fp", None)
        win._history = [{"role": "user", "content": "hi"}]
        win._session_sync()
        u1 = s.get("updated")
        self.assertIsNotNone(u1)
        win._session_sync()                     # 内容没变：时间不刷新
        self.assertEqual(s.get("updated"), u1)
        win.close()

    def test_sync_refreshes_updated_on_content_change(self):
        win = self._win()
        s = win._session
        s.pop("_sync_fp", None)
        win._history = [{"role": "user", "content": "hi"}]
        win._session_sync()
        u1 = s.get("updated")
        win._history.append({"role": "assistant", "content": "好呀"})
        win._session_sync()                     # 消息变了：时间要刷新
        self.assertGreaterEqual(s.get("updated"), u1)
        win.close()


class PersonaDescTests(WindowCase):
    """人设标签 + 6 字简介：默认填充、AI 两行输出解析、单字段补齐。"""

    def test_clean_label_variants(self):
        self.assertEqual(_clean_label("傲娇"), "傲娇奶龙")
        self.assertEqual(_clean_label("第一行：女友奶龙"), "女友奶龙")
        self.assertEqual(_clean_label("「侦探奶龙」"), "侦探奶龙")
        self.assertEqual(_clean_label(""), "")

    def test_clean_desc_strips_prefix(self):
        self.assertEqual(_clean_desc("第二行：温柔黏人爱撒娇"), "温柔黏人爱撒娇")
        self.assertEqual(_clean_desc("神秘兮兮"), "神秘兮兮")

    def test_default_session_gets_label_and_desc(self):
        win = self._win()
        win._session["persona_prompt"] = ""
        win._session.pop("persona_label", None)
        win._session.pop("persona_desc", None)
        win._ensure_persona_label()
        self.assertEqual(win._session.get("persona_label"), "经典奶龙")
        self.assertEqual(win._session.get("persona_desc"), "温顺可爱的基础款")
        win.close()

    def test_label_done_both_mode_writes_label_and_desc(self):
        win = self._win()
        sid = win._session["id"]
        s = self._session_by_id(win, sid)
        s["persona_prompt"] = "小猫侦探，神秘兮兮"
        win._on_label_done(sid, "侦探奶龙\n神秘兮兮爱推理", "both")
        self.assertEqual(s.get("persona_label"), "侦探奶龙")
        self.assertEqual(s.get("persona_desc"), "神秘兮兮爱推理")
        win.close()

    def test_label_done_desc_mode_keeps_label(self):
        win = self._win()
        sid = win._session["id"]
        s = self._session_by_id(win, sid)
        s["persona_label"] = "傲娇奶龙"
        win._on_label_done(sid, "第二行：嘴硬心软爱被夸", "desc")
        self.assertEqual(s.get("persona_label"), "傲娇奶龙")
        self.assertEqual(s.get("persona_desc"), "嘴硬心软爱被夸")
        win.close()

    def test_label_done_both_one_line_writes_label_chain_fills_desc(self):
        # 模型只回一行：标签照常写入；简介走默认人设兜底链补齐
        win = self._win()
        sid = win._session["id"]
        s = self._session_by_id(win, sid)
        s["persona_prompt"] = ""
        win._on_label_done(sid, "傲娇奶龙", "both")
        self.assertEqual(s.get("persona_label"), "傲娇奶龙")
        self.assertEqual(s.get("persona_desc"), "温顺可爱的基础款")
        win.close()


class SidebarHoverTests(WindowCase):
    """侧栏悬停：副文本换文案（时间↔简介），不再隐藏控件。"""

    def _item(self):
        return _SessionItem(
            "测试对话", "3 条消息 · 今天 10:00", False,
            on_rename=lambda t: None, on_delete=lambda: None,
            label="傲娇奶龙", desc="温柔又黏人")

    def test_hover_swaps_sub_text_and_shows_buttons(self):
        item = self._item()
        item._set_hover(True)
        self.assertEqual(item._lbl_sub.text(), "温柔又黏人")
        self.assertTrue(item._btn_rename.isVisibleTo(item))
        self.assertTrue(item._btn_delete.isVisibleTo(item))
        item._set_hover(False)
        self.assertIn("3 条消息", item._lbl_sub.text())
        self.assertIn("今天 10:00", item._lbl_sub.text())
        self.assertFalse(item._btn_rename.isVisibleTo(item))
        self.assertFalse(item._btn_delete.isVisibleTo(item))

    def test_sub_label_never_hidden(self):
        # 旧实现在悬停时隐藏副文本 → 布局跳动、卡片被拉长
        item = self._item()
        item._set_hover(True)
        self.assertFalse(item._lbl_sub.isHidden())
        item._set_hover(False)
        self.assertFalse(item._lbl_sub.isHidden())

    def test_missing_desc_falls_back_to_hint(self):
        item = _SessionItem(
            "测试对话", "1 条消息 · 昨天 08:00", False,
            on_rename=lambda t: None, on_delete=lambda: None)
        item._set_hover(True)
        self.assertEqual(item._lbl_sub.text(), "人设简介生成中…")


class TooltipStyleTests(unittest.TestCase):
    """全局 tooltip 唤起延迟 1.5s。"""

    def test_wake_up_delay_is_1500ms(self):
        st = NailongTooltipStyle()
        self.assertEqual(
            st.styleHint(QStyle.SH_ToolTip_WakeUpDelay), 1500)

    def test_other_hints_pass_through(self):
        st = NailongTooltipStyle()
        base = super(NailongTooltipStyle, st).styleHint(
            QStyle.SH_ToolTip_FallAsleepDelay)
        self.assertEqual(
            st.styleHint(QStyle.SH_ToolTip_FallAsleepDelay), base)


class _FakeResp:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class _Timeout(Exception):
    pass


class _ConnErr(Exception):
    pass


class ListModelsTests(unittest.TestCase):
    """GET /v1/models 拉取模型列表：成功、错误、超时、URL 拼接。"""

    def setUp(self):
        self._real = ac.requests

    def tearDown(self):
        ac.requests = self._real

    def _patch(self, fake_get):
        ac.requests = SimpleNamespace(
            get=staticmethod(fake_get), Timeout=_Timeout,
            ConnectionError=_ConnErr)

    def test_list_models_ok_sorted_dedup(self):
        resp = _FakeResp(200, {"data": [{"id": "b-model"},
                                        {"id": "a-model"},
                                        {"id": "a-model"}]})
        self._patch(lambda url, headers=None, timeout=None: resp)
        models = ac.list_models({"api_base": "https://api.x.com",
                                 "api_key": "sk-1"})
        self.assertEqual(models, ["a-model", "b-model"])

    def test_list_models_url_uses_v1_models(self):
        seen = {}

        def fake_get(url, headers=None, timeout=None):
            seen["url"] = url
            seen["auth"] = (headers or {}).get("Authorization")
            return _FakeResp(200, {"data": [{"id": "m"}]})

        self._patch(fake_get)
        ac.list_models({"api_base": "https://api.x.com", "api_key": "sk-9"})
        self.assertEqual(seen["url"], "https://api.x.com/v1/models")
        self.assertEqual(seen["auth"], "Bearer sk-9")

    def test_list_models_http_error_raises(self):
        resp = _FakeResp(401, {"error": {"message": "bad key"}})
        self._patch(lambda url, headers=None, timeout=None: resp)
        with self.assertRaises(ac.ChatError) as ctx:
            ac.list_models({"api_base": "https://api.x.com",
                            "api_key": "sk-bad"})
        self.assertIn("Key", str(ctx.exception))

    def test_list_models_timeout_raises(self):
        def fake_get(url, headers=None, timeout=None):
            raise _Timeout()

        self._patch(fake_get)
        with self.assertRaises(ac.ChatError):
            ac.list_models({"api_base": "https://api.x.com",
                            "api_key": "sk-1"})

    def test_list_models_connection_error_direct_fallback(self):
        """连接类失败（代理掐断）：自动绕过代理直连重取模型列表。"""
        seen = []

        def fake_get(url, headers=None, timeout=None, **kw):
            seen.append(kw.get("proxies"))
            if len(seen) == 1:
                raise _ConnErr("SSL: UNEXPECTED_EOF_WHILE_READING")
            return _FakeResp(200, {"data": [{"id": "m"}]})

        self._patch(fake_get)
        models = ac.list_models({"api_base": "https://api.x.com",
                                 "api_key": "sk-1"})
        self.assertEqual(models, ["m"])
        self.assertIsNone(seen[0])               # 首拍跟随系统代理
        self.assertEqual(seen[1], {"http": None, "https": None})

    def test_list_models_empty_result_raises(self):
        self._patch(lambda url, headers=None, timeout=None:
                    _FakeResp(200, {"data": []}))
        with self.assertRaises(ac.ChatError):
            ac.list_models({"api_base": "https://api.x.com",
                            "api_key": "sk-1"})


class LoginModelButtonTests(WindowCase):
    """登录页 ⟳ 按钮：填充下拉框、保留手填的当前模型。"""

    def test_dialog_has_model_button(self):
        dlg = BrainDialog()
        self.assertEqual(dlg._btn_models.text(), "⟳")
        self.assertTrue(dlg._cb_model.isEditable())   # 手填仍然可用
        dlg.close()

    def test_on_models_ok_fills_combo(self):
        dlg = BrainDialog()
        dlg._cb_model.setCurrentText("deepseek-chat")
        dlg._on_models_ok(["glm-4", "deepseek-chat"])
        self.assertEqual(dlg._cb_model.count(), 2)
        self.assertEqual(dlg._cb_model.currentText(), "deepseek-chat")
        self.assertIn("2 个可用模型", dlg._lbl_test.text())
        dlg.close()

    def test_on_models_fail_shows_error_keeps_button(self):
        dlg = BrainDialog()
        dlg._on_models_fail("网络连接失败")
        self.assertEqual(dlg._btn_models.text(), "⟳")
        self.assertTrue(dlg._btn_models.isEnabled())
        self.assertIn("网络连接失败", dlg._lbl_test.text())
        dlg.close()


class DragDropTests(WindowCase):
    """文件/图片拖入：外壳与 viewport 都拒收、事件上抛窗口、落点进附件。"""

    def test_view_and_input_reject_drops(self):
        win = self._win()
        # QAbstractScrollArea 真正接收拖放的是 viewport（外壳关了没用，
        # 真机实测拖不进）——两层必须都为 False
        self.assertFalse(win._view.acceptDrops())
        self.assertFalse(win._view.viewport().acceptDrops())
        self.assertFalse(win._input.acceptDrops())
        self.assertFalse(win._input.viewport().acceptDrops())
        win.close()

    def test_window_drop_routes_to_add_attachments(self):
        win = self._win()
        captured = []
        win._add_attachments = lambda paths: captured.append(list(paths))
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile("/tmp/a.png"),
                      QUrl.fromLocalFile("/tmp/b.txt")])
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        win.dropEvent(e)
        self.assertEqual(captured, [["/tmp/a.png", "/tmp/b.txt"]])
        win.close()

    def test_drag_enter_accepts_urls(self):
        win = self._win()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile("/tmp/a.png")])
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        e.ignore()
        win.dragEnterEvent(e)
        self.assertTrue(e.isAccepted())
        win.close()

    def test_drag_enter_ignores_non_url_mime(self):
        win = self._win()
        mime = QMimeData()
        mime.setText("just text")
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        e.accept()
        win.dragEnterEvent(e)
        self.assertFalse(e.isAccepted())
        win.close()

    def test_drag_move_accepts_urls(self):
        # 技术栈方案关键坑（macOS/Qt）：拖拽悬停期间 Qt 持续发
        # DragMove，必须与 dragEnterEvent 同时放行——只在 enter 里
        # 接受的话，鼠标一动投放就被判拒绝，dropEvent 永不触发
        # （此前「拖入对话没反应」的真因）。
        win = self._win()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile("/tmp/a.png")])
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        e.ignore()
        win.dragMoveEvent(e)
        self.assertTrue(e.isAccepted())
        win.close()

    def test_drag_move_ignores_non_url_mime(self):
        win = self._win()
        mime = QMimeData()
        mime.setText("just text")
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        e.accept()
        win.dragMoveEvent(e)
        self.assertFalse(e.isAccepted())
        win.close()

    def test_drop_without_local_files_does_nothing(self):
        win = self._win()
        captured = []
        win._add_attachments = lambda paths: captured.append(list(paths))
        mime = QMimeData()
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        win.dropEvent(e)
        self.assertEqual(captured, [])
        self.assertTrue(e.isAccepted())
        win.close()

    def test_show_keeps_accept_drops(self):
        # macOS 保险：窗口显示后拖放注册不能丢
        win = self._win()
        win.show()
        self.assertTrue(win.acceptDrops())
        win.close()


class DragOverlayTests(WindowCase):
    """拖放悬停遮罩：文件进窗显示「+」+ 模糊页面，拖离/放置即收起。"""

    def _enter_event(self, mime):
        e = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                       Qt.LeftButton, Qt.NoModifier)
        e.ignore()
        return e

    @staticmethod
    def _mime_urls(*paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        return mime

    def test_enter_shows_overlay_leave_hides(self):
        win = self._win()
        mime = self._mime_urls("/tmp/a.png")   # 局部持有，防悬空（同下）
        win.dragEnterEvent(self._enter_event(mime))
        self.assertIsNotNone(win._drag_overlay)
        self.assertTrue(win._drag_overlay.isVisibleTo(win))
        # 大「+」+ 模糊底已画进遮罩（重绘一次不抛异常即视为可渲染）
        win._drag_overlay.repaint()
        win.dragLeaveEvent(QDragLeaveEvent())
        self.assertFalse(win._drag_overlay.isVisibleTo(win))
        win.close()

    def test_enter_non_url_keeps_overlay_hidden(self):
        win = self._win()
        mime = QMimeData()
        mime.setText("just text")
        win.dragEnterEvent(self._enter_event(mime))
        self.assertTrue(win._drag_overlay is None
                        or not win._drag_overlay.isVisibleTo(win))
        win.close()

    def test_drop_hides_overlay_and_still_adds(self):
        # 注意：QMimeData 必须存局部变量——QDropEvent 不接管其所有权，
        # 临时对象被 GC 后 e.mimeData() 是悬空指针（实测段错误）
        win = self._win()
        captured = []
        win._add_attachments = lambda paths: captured.append(list(paths))
        mime = self._mime_urls("/tmp/a.png")
        win.dragEnterEvent(self._enter_event(mime))
        win.dropEvent(QDropEvent(QPointF(10, 10), Qt.CopyAction, mime,
                                 Qt.LeftButton, Qt.NoModifier))
        self.assertEqual(captured, [["/tmp/a.png"]])
        self.assertFalse(win._drag_overlay.isVisibleTo(win))
        win.close()

    def test_native_state_callback_toggles_overlay_idempotent(self):
        # macOS 真机走原生桥状态回调：enter 显示（重复通知幂等）、leave 收起
        win = self._win()
        win._on_native_drag_state("enter")
        self.assertTrue(win._drag_overlay.isVisibleTo(win))
        win._on_native_drag_state("enter")
        self.assertTrue(win._drag_overlay.isVisibleTo(win))
        win._on_native_drag_state("leave")
        self.assertFalse(win._drag_overlay.isVisibleTo(win))
        win.close()

    def test_overlay_never_intercepts_drops(self):
        # 遮罩盖满全窗但绝不能截胡拖放/鼠标事件链
        win = self._win()
        win._on_native_drag_state("enter")
        self.assertFalse(win._drag_overlay.acceptDrops())
        self.assertTrue(win._drag_overlay.testAttribute(
            Qt.WA_TransparentForMouseEvents))
        win.close()


class PasteFilesTests(WindowCase):
    """⌘V 粘贴文件兜底：剪贴板是文件→加附件；纯文本→默认粘贴。"""

    def test_paste_urls_adds_attachments(self):
        win = self._win()
        captured = []
        win._add_attachments = lambda paths: captured.append(list(paths))
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile("/tmp/paste.png")])
        QApplication.clipboard().setMimeData(md)
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.MetaModifier)
        self.assertTrue(win.eventFilter(win._input, ev))
        self.assertEqual(captured, [["/tmp/paste.png"]])
        win.close()

    def test_paste_text_falls_through_to_default(self):
        win = self._win()
        QApplication.clipboard().setText("普通文本")
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.MetaModifier)
        self.assertFalse(win.eventFilter(win._input, ev))
        win.close()

    def test_plain_enter_still_sends(self):
        # 原有回车发送行为不受粘贴兜底影响
        win = self._win()
        win._client = None
        win._stream_start = None
        win._input.setPlainText("")
        ev = QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier)
        self.assertTrue(win.eventFilter(win._input, ev))
        win.close()


class DndBridgeTests(unittest.TestCase):
    """macOS 原生拖放桥：环境不支持时静默降级，pasteboard 解析正确。"""

    def test_paths_from_pasteboard_filenames_first(self):
        from nailongpet.dialogue import dnd_bridge

        class FakePB:
            def propertyListForType_(self, t):
                if t == "NSFilenamesPboardType":
                    return ["/tmp/a.txt", "/tmp/b.md"]
                return None

            def stringForType_(self, t):
                return "file:///tmp/c.png"

        self.assertEqual(
            dnd_bridge._paths_from_pasteboard(FakePB()),
            ["/tmp/a.txt", "/tmp/b.md"])

    def test_paths_from_pasteboard_file_url_fallback(self):
        from nailongpet.dialogue import dnd_bridge

        class FakePB:
            def propertyListForType_(self, t):
                return None

            def stringForType_(self, t):
                if t == "public.file-url":
                    return "file:///Users/x/%E6%A1%8C%E9%9D%A2/a.png"
                return None

        self.assertEqual(
            dnd_bridge._paths_from_pasteboard(FakePB()),
            ["/Users/x/桌面/a.png"])

    def test_install_degrades_gracefully_offscreen(self):
        # offscreen 下 winId 不是真 NSView：安装失败但不抛异常
        from nailongpet.dialogue import dnd_bridge
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        from PyQt5.QtWidgets import QWidget
        w = QWidget()
        w.show()
        ok = dnd_bridge.install_for_window(w, lambda paths: None)
        self.assertIsInstance(ok, bool)
        if not ok:
            self.assertFalse(hasattr(w, "_dnd_bridge_wnum"))
        w.close()

    def test_notify_state_calls_hook_and_swallows_errors(self):
        # 状态回调：正常转发 enter/leave；回调内部异常不外抛（ObjC 铁律）
        from nailongpet.dialogue import dnd_bridge
        seen = []
        dnd_bridge._STATE_HOOKS[424242] = seen.append
        boom_called = []

        def boom(_s):
            boom_called.append(True)
            raise RuntimeError("hook error")

        dnd_bridge._STATE_HOOKS[424243] = boom
        try:
            dnd_bridge._notify_state(424242, "enter")
            dnd_bridge._notify_state(424242, "leave")
            dnd_bridge._notify_state(424243, "enter")   # 异常被吞
            dnd_bridge._notify_state(999999, "enter")   # 无注册：静默
            self.assertEqual(seen, ["enter", "leave"])
            self.assertEqual(boom_called, [True])
        finally:
            dnd_bridge._STATE_HOOKS.pop(424242, None)
            dnd_bridge._STATE_HOOKS.pop(424243, None)

    def test_install_registers_state_hook_when_supported(self):
        # 环境支持时 on_state 应被登记；offscreen 装不上则跳过断言
        from nailongpet.dialogue import dnd_bridge
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        from PyQt5.QtWidgets import QWidget
        w = QWidget()
        w.show()
        seen = []
        ok = dnd_bridge.install_for_window(w, lambda paths: None,
                                           seen.append)
        if ok:
            self.assertIs(dnd_bridge._STATE_HOOKS[w._dnd_bridge_wnum],
                          seen)
        w.close()
        dnd_bridge._STATE_HOOKS.pop(getattr(w, "_dnd_bridge_wnum", -1),
                                    None)

    @unittest.skipUnless(sys.platform == "darwin", "仅 macOS 真机")
    def test_dragging_exited_notifies_leave(self):
        # 拖拽取消（Esc）/拖离窗口松手：AppKit 只发 draggingExited:，
        # 不经过 perform/conclude——遮罩必须在此收起（用户实测
        # 「点取消之后页面仍然存在」的根源）。offscreen 装不上桥则跳过，
        # 需 QT_QPA_PLATFORM=cocoa 真跑。
        from nailongpet.dialogue import dnd_bridge
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        from PyQt5.QtWidgets import QWidget
        w = QWidget()
        w.show()
        seen = []
        ok = dnd_bridge.install_for_window(w, lambda paths: None,
                                           seen.append)
        if not ok:
            self.skipTest("环境不支持原生桥（offscreen/无 pyobjc）")
        import objc
        nsview = objc.objc_object(c_void_p=int(w.winId()))
        nsview.draggingExited_(None)          # 模拟取消拖拽
        self.assertIn("leave", seen)
        self.assertNotIn(w._dnd_bridge_wnum, dnd_bridge._STATE)
        w.close()
        dnd_bridge._STATE_HOOKS.pop(getattr(w, "_dnd_bridge_wnum", -1),
                                    None)

    def test_make_deliver_forwards_every_promise_batch(self):
        """KNOWN_ISSUES #31：多文件 promise 拖放每个 reader 各自异步回调
        一个路径——旧 delivered[0] 一次性闸门只放行第一批，拖 3 个只进 1
        个。_make_deliver 必须逐批转发。"""
        from nailongpet.dialogue import dnd_bridge
        batches = []
        deliver, delivered = dnd_bridge._make_deliver(batches.append)
        deliver(["/tmp/a.txt"])
        deliver(["/tmp/b.txt"])
        deliver(["/tmp/c.txt"])
        self.assertEqual(batches, [["/tmp/a.txt"], ["/tmp/b.txt"],
                                   ["/tmp/c.txt"]])
        self.assertTrue(delivered[0])

    def test_make_deliver_dedupes_across_batches(self):
        """direct 全量 + promise 异步重复：按路径去重，只投新增。"""
        from nailongpet.dialogue import dnd_bridge
        batches = []
        deliver, delivered = dnd_bridge._make_deliver(batches.append)
        deliver(["/tmp/a.txt", "/tmp/b.txt"])   # direct：一次全量
        deliver(["/tmp/a.txt"])                  # promise 异步重复
        deliver([])                              # 空批不触发
        self.assertEqual(batches, [["/tmp/a.txt", "/tmp/b.txt"]])
        self.assertTrue(delivered[0])


class PersonaSwitchTests(unittest.TestCase):
    """人设开关 / 预设自动填充 / system prompt 三态 / v5 迁移。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def _make_dialog(self, *args, **kw):
        """构造隔离配置的 BrainDialog：真实用户配置里认真模式可能开着，
        会锁定人设卡（预期行为），污染「人设开关联动」的断言。"""
        p = mock.patch.object(
            ai_config, "load_config",
            side_effect=lambda: dict(ai_config.DEFAULT_CONFIG))
        s = mock.patch.object(
            ai_config, "save_config", side_effect=lambda c: None)
        with p, s:
            dlg = BrainDialog(*args, **kw)
        # 对话框持有的是 mock 前的配置副本；其内部再次 load 时已不受控，
        # 因此认真开关类断言只在构造期状态（DEFAULT：认真关）下进行
        return dlg

    def test_system_prompt_off_has_no_persona(self):
        # 关闭人设：角色卡与扮演规则都不进 system prompt（只有奶龙名称）
        p = ac.build_system_prompt({"persona_enabled": False,
                                    "persona_prompt": "傲娇角色卡"})
        self.assertNotIn("傲娇角色卡", p)
        self.assertNotIn(ai_config.PERSONA_HEADER.strip()[:10], p)
        self.assertIn("奶龙", p)              # 名称底座仍在
        self.assertIn("web_search", p)        # 能力层仍在

    def test_system_prompt_on_and_default(self):
        # 开启（显式 / 缺省=老配置兼容）都注入角色卡
        for cfg in ({"persona_enabled": True, "persona_prompt": "傲娇角色卡"},
                    {"persona_prompt": "傲娇角色卡"}):
            p = ac.build_system_prompt(cfg)
            self.assertIn("傲娇角色卡", p)
            self.assertIn(ai_config.PERSONA_HEADER.strip()[:10], p)

    def test_presets_exist_and_fill(self):
        # 预设至少含用户点名的三种 + 每张卡都是完整角色卡文本
        names = [n for n, _ in ai_config.PERSONA_PRESETS]
        for want in ("经典奶龙", "傲娇小萝莉奶龙", "高冷御姐奶龙"):
            self.assertIn(want, names)
        for _n, card in ai_config.PERSONA_PRESETS:
            self.assertGreater(len(card), 60)
        dlg = self._make_dialog()
        idx = next(i for i in range(dlg._cb_persona_preset.count())
                   if dlg._cb_persona_preset.itemText(i) == "傲娇小萝莉奶龙")
        dlg._cb_persona_preset.setCurrentIndex(idx)
        self.assertIn("傲娇小萝莉", dlg._ed_prompt.toPlainText())
        dlg.close()

    def test_persona_toggle_ui(self):
        # 关闭 → 预设隐藏 + 角色卡禁用；开启 → 恢复；锁定 → 全部只读
        dlg = self._make_dialog()
        dlg._ck_persona.setChecked(False)
        self.assertTrue(dlg._cb_persona_preset.isHidden())
        self.assertFalse(dlg._ed_prompt.isEnabled())
        dlg._ck_persona.setChecked(True)
        self.assertFalse(dlg._ed_prompt.isEnabled() is False)
        dlg.close()
        dlg2 = self._make_dialog(session_brain={"persona_prompt": "锁卡"},
                                 persona_locked=True)
        self.assertFalse(dlg2._ck_persona.isEnabled())
        self.assertTrue(dlg2._ed_prompt.isReadOnly())
        # 锁定只读但保持启用：禁用态滚轮/滚动条失效，长人设没法查看
        self.assertTrue(dlg2._ed_prompt.isEnabled())
        dlg2.close()

    def test_collect_settings_carries_enabled(self):
        # 收集/保存链路携带 persona_enabled（会话 brain 与全局共用收集器）
        dlg = self._make_dialog()
        dlg._ck_persona.setChecked(False)
        data = dlg._collect_settings()
        self.assertIn("persona_enabled", data)
        self.assertFalse(data["persona_enabled"])
        dlg.close()

    def test_v5_migration(self):
        # 老配置：persona_enabled 缺省按 persona_prompt 非空判定；
        # max_tokens 走 v5（升 4096）后由 v6 定版重置为闲聊默认 1024
        with tempfile.TemporaryDirectory() as td:
            plain = Path(td) / "ai_config.json"
            plain.write_text(json.dumps({
                "api_key": "sk-x", "persona_prompt": "自定义卡",
                "max_tokens": 1024}), encoding="utf-8")
            orig = (ai_config._plain_path, ai_config._keyring_load,
                    ai_config._keyring_save)
            ai_config._plain_path = lambda: plain
            ai_config._keyring_load = lambda: None
            ai_config._keyring_save = lambda d: (_ for _ in ()).throw(
                RuntimeError("no keyring"))
            try:
                cfg = ai_config.load_config()
                self.assertTrue(cfg["persona_enabled"])
                self.assertEqual(cfg["max_tokens"], 1024)   # v6 定版
                self.assertTrue(cfg["migrated_v5"])
                self.assertTrue(cfg["migrated_v6"])
                # 二次读取不重复迁移（标记生效）
                cfg2 = ai_config.load_config()
                self.assertEqual(cfg2["max_tokens"], 1024)
            finally:
                (ai_config._plain_path, ai_config._keyring_load,
                 ai_config._keyring_save) = orig

    def test_empty_persona_migrates_off(self):
        # 老配置人设为空 → persona_enabled=False（不开启人设）
        with tempfile.TemporaryDirectory() as td:
            plain = Path(td) / "ai_config.json"
            plain.write_text(json.dumps({
                "api_key": "sk-x", "persona_prompt": "", "max_tokens": 8192}),
                encoding="utf-8")
            orig = (ai_config._plain_path, ai_config._keyring_load,
                    ai_config._keyring_save)
            ai_config._plain_path = lambda: plain
            ai_config._keyring_load = lambda: None
            ai_config._keyring_save = lambda d: (_ for _ in ()).throw(
                RuntimeError("no keyring"))
            try:
                cfg = ai_config.load_config()
                self.assertFalse(cfg["persona_enabled"])
                # v6 定版：回复上限不再保留旧值，统一重置为闲聊默认
                self.assertEqual(cfg["max_tokens"], 1024)
            finally:
                (ai_config._plain_path, ai_config._keyring_load,
                 ai_config._keyring_save) = orig

    def test_bad_max_tokens_config_does_not_break_dialog(self):
        """KNOWN_ISSUES #33：_load_values 在 BrainDialog 构造里跑，
        max_tokens 坏值不得抛 ValueError 让设置页打不开；回退默认 1024。
        会话 brain 分支同样容错（点「大脑」按钮是 Qt 槽，异常会 abort）。"""
        for bad in ("Lots", None, ""):
            cfg = dict(ai_config.DEFAULT_CONFIG, max_tokens=bad)
            with mock.patch.object(ai_config, "load_config",
                                   side_effect=lambda c=cfg: dict(c)), \
                 mock.patch.object(ai_config, "save_config",
                                   side_effect=lambda c: None):
                dlg = BrainDialog()
            self.assertEqual(dlg._sp_tokens.value(), 1024)
            dlg.close()
        brain = {"persona_enabled": False, "persona_prompt": "",
                 "max_tokens": "很多"}
        with mock.patch.object(ai_config, "load_config",
                               side_effect=lambda: dict(
                                   ai_config.DEFAULT_CONFIG)), \
             mock.patch.object(ai_config, "save_config",
                               side_effect=lambda c: None):
            dlg = BrainDialog(session_brain=brain)
        self.assertEqual(dlg._sp_tokens.value(), 1024)
        dlg.close()


class AvatarResourceTests(unittest.TestCase):
    """奶龙 / 我 的气泡头像：56px 高清资源 + 用户头像可绘制。"""

    def test_user_avatar_drawable(self):
        from nailongpet.dialogue import avatar
        img = avatar.load_user_avatar(56)
        self.assertEqual((img.width(), img.height()), (56, 56))
        # 有不透明像素（底色已填充，不是全透明占位）
        self.assertTrue(any(img.pixel(x, 28) != 0 for x in range(0, 56, 4)))

    def test_nailong_avatar_56(self):
        from nailongpet.dialogue import avatar
        img = avatar.load_avatar(56)
        self.assertEqual((img.width(), img.height()), (56, 56))

    def test_set_user_avatar_falls_back_to_jpg_ext(self):
        """KNOWN_ISSUES #32：无后缀原图必须存成 user_avatar.jpg——旧写法
        "user_avatar" + suffix or ".jpg" 拼接恒真，兜底从不生效，
        存出没有扩展名的文件。"""
        import tempfile
        from pathlib import Path
        from unittest import mock
        from nailongpet.dialogue import avatar
        tmp = Path(tempfile.mkdtemp())
        src = tmp / "photo"                 # 无后缀「原图」
        src.write_bytes(b"\x89PNG fake")
        store = tmp / "store"
        store.mkdir()
        with mock.patch.object(avatar, "user_avatars_store_dir",
                               return_value=store), \
             mock.patch.object(avatar, "_user_config", return_value={}), \
             mock.patch.object(avatar, "_user_config_save"):
            dst = avatar.set_user_avatar(src)
        self.assertIsNotNone(dst)
        self.assertEqual(Path(dst).suffix, ".jpg")
        self.assertTrue(Path(dst).is_file())


class MemoPersonaTests(unittest.TestCase):
    """2026-12-03 审计：前情纪要生成绝不带人设——_make_memo 只清
    persona_prompt 不够，build_system_prompt 对「开人设+空人设卡」会
    回落 DEFAULT_PERSONA，纪要会带上卖萌语气。必须同时关 persona_enabled。
    """

    def test_make_memo_disables_persona(self):
        from nailongpet.dialogue.chat_parts import autotitle_mixin as atm
        captured = {}

        class _Sig:
            def connect(self, _fn):
                pass

        class _FakeClient:
            def __init__(self, config, history, user_text, parent=None):
                captured["cfg"] = config
                captured["sys"] = ac.build_system_prompt(config)
                self.sig_done = _Sig()
                self.sig_failed = _Sig()

            def start(self):
                pass

            def isRunning(self):
                return False      # 不启线程：_make_memo 走「退化截断」分支

        fake_self = SimpleNamespace(
            _cfg={"persona_enabled": True, "persona_prompt": "傲娇角色卡",
                  "api_key": "sk-test"},
            _memo_client=None)
        with mock.patch.object(atm, "ChatClient", _FakeClient):
            out = atm.AutoTitleMixin._make_memo(fake_self, ["用户：你好"])
        self.assertIsNone(out)
        cfg = captured["cfg"]
        self.assertFalse(cfg["persona_enabled"])
        self.assertNotIn("傲娇角色卡", captured["sys"])
        # DEFAULT_PERSONA 独有文本（"零食和汉堡"）与扮演头不得出现；
        # 注意不能拿前 12 字断言——FIXED_IDENTITY 与它同前缀
        self.assertNotIn("最爱零食和汉堡", captured["sys"])
        self.assertNotIn("扮演并始终保持", captured["sys"])


if __name__ == "__main__":
    unittest.main()
