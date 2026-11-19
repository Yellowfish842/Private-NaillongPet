"""奶龙 AI 对话窗口：聊天气泡界面 + 流式回复 + 本地历史记录。

对外：
    win = ChatWindow()
    win.show_chat()          # 打开/激活窗口（必要时自动加载已登录配置）

数据：
    历史存 ~/.config 或 ~/Library/Application Support/NailongPet/chat_history.json
    格式 [{"role": "...", "content": "..."}]；用户选择不记住时退出即清空。
"""
import json

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QTextCursor
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QPlainTextEdit,
    QTextBrowser, QFileDialog, QMessageBox, QApplication,
)

try:
    from . import ai_config
    from .ai_client import ChatClient
    from .ui_kit import apply_nailong_style, TitleBar
except ImportError:  # 被当成普通脚本运行
    import ai_config
    from ai_client import ChatClient
    from ui_kit import apply_nailong_style, TitleBar

APP_NAME = ai_config.APP_NAME
HISTORY_LIMIT = 200            # 界面最多保留的消息条数
THINKING_TEXT = "奶龙思考中…"

# 历史文件位置（跟随配置目录）
_HISTORY_PATH = ai_config._config_dir() / "chat_history.json"


def _history_load():
    try:
        data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [m for m in data
                    if isinstance(m, dict) and m.get("role") and
                    isinstance(m.get("content"), str)][-HISTORY_LIMIT:]
    except Exception:
        pass
    return []


def _history_save(messages):
    try:
        _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        _HISTORY_PATH.write_text(
            json.dumps(messages[-HISTORY_LIMIT:], ensure_ascii=False, indent=1),
            encoding="utf-8")
    except Exception:
        pass


def _history_clear():
    try:
        _HISTORY_PATH.unlink()
    except Exception:
        pass


class ChatWindow(QWidget):
    def __init__(self, parent=None, context_provider=None):
        super().__init__(parent)
        apply_nailong_style(self)
        self._context_provider = context_provider
        self.setWindowTitle("和奶龙聊天")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setMinimumSize(430, 520)
        self.resize(460, 560)

        self._client = None          # 当前 ChatClient
        self._full_reply = ""        # 正在流式拼接的回复
        self._history = []           # [{"role","content"}]
        self._cfg = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        # 标题栏
        bar = TitleBar("💬 和奶龙聊天")
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        bar.add_button(btn_close)
        root.addWidget(bar)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 6, 14, 4)
        body_lay.setSpacing(8)
        root.addWidget(body, 1)

        # 消息区
        self._view = QTextBrowser()
        self._view.setOpenExternalLinks(True)
        self._view.setFont(QFont("", 13))
        self._view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        body_lay.addWidget(self._view, 1)

        # 输入区
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self._input = QPlainTextEdit()
        self._input.setPlaceholderText(
            "跟奶龙说点什么…（Enter 发送，Shift+Enter 换行）")
        self._input.setFixedHeight(64)
        self._input.installEventFilter(self)
        input_row.addWidget(self._input, 1)
        self._btn_send = QPushButton("发送")
        self._btn_send.setFixedSize(76, 64)
        self._btn_send.clicked.connect(self.send)
        input_row.addWidget(self._btn_send)
        body_lay.addLayout(input_row)

        # 工具行
        tools = QHBoxLayout()
        tools.setSpacing(6)
        self._btn_brain = QPushButton("🧠 大脑设置")
        self._btn_brain.setProperty("role", "ghost")
        self._btn_brain.setToolTip("调整奶龙的智能大脑：Key、人设、随机度…")
        self._btn_brain.clicked.connect(self.open_brain)
        tools.addWidget(self._btn_brain)

        btn_export = QPushButton("💾 导出")
        btn_export.setProperty("role", "ghost")
        btn_export.setToolTip("把聊天记录存成 Markdown 文件")
        btn_export.clicked.connect(self._export)
        tools.addWidget(btn_export)

        btn_clear = QPushButton("🗑 清空")
        btn_clear.setProperty("role", "ghost")
        btn_clear.setToolTip("清空聊天记录")
        btn_clear.clicked.connect(self._clear_history)
        tools.addWidget(btn_clear)
        tools.addStretch(1)
        body_lay.addLayout(tools)
        self._lbl_status = QLabel("")
        self._lbl_status.setProperty("role", "hint")
        body_lay.addWidget(self._lbl_status)

    # ================= 打开 =================
    def show_chat(self):
        """打开窗口。配置刚被改过（比如刚登录）时重新加载。"""
        was_logged = bool(self._cfg.get("api_key"))
        self._cfg = ai_config.load_config()
        if ai_config.is_logged_in(self._cfg):
            if not self._history and self._cfg.get("remember", False):
                self._history = _history_load()
                self._render_history()
            if not was_logged and not self._history:
                self.show_bubble("咔嚓——大脑通电成功！快问我点什么～")
            self._set_status("")
        else:
            self._set_status("未登录：点「🧠 大脑设置」填 API Key 就能聊啦")
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    # ================= 发送 / 接收 =================
    def send(self):
        text = self._input.toPlainText().strip()
        if not text:
            return
        if self._client is not None and self._client.isRunning():
            self._set_status("奶龙还在说话呢，等一下下…")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_brain()
            return

        self._input.clear()
        self._append_bubble("user", text)
        self._history.append({"role": "user", "content": text})
        self._trim_history()
        self._full_reply = ""
        self._append_bubble("assistant", THINKING_TEXT, pending=True)
        self._set_status("")

        limit = int(self._cfg.get("history_limit", 20))
        history = self._history[-(limit if limit > 0 else 20):]
        # 最后一条就是刚加的 user 消息，ChatClient 会自己带上
        history = history[:-1] if history and history[-1] is self._history[-1] else history
        self._cleanup_client()          # 收尾上一轮的线程
        context = ""
        if self._context_provider is not None:
            try:
                context = self._context_provider(text) or ""
            except Exception:  # noqa: BLE001 - context is optional
                context = ""
        self._client = ChatClient(self._cfg, history, text, context=context)
        self._client.sig_delta.connect(self._on_delta)
        self._client.sig_done.connect(self._on_done)
        self._client.sig_failed.connect(self._on_failed)
        self._btn_send.setText("■ 停止")
        try:
            self._btn_send.clicked.disconnect()
        except TypeError:
            pass
        self._btn_send.clicked.connect(self.stop)
        self._client.start()

    def stop(self):
        if self._client is not None:
            self._client.cancel()

    def _on_delta(self, piece):
        self._full_reply += piece
        self._update_streaming_bubble()

    def _on_done(self, _full):
        if not self._full_reply:
            self._full_reply = "（奶龙没吭声，再问一次试试？）"
        self._finish_reply()

    def _on_failed(self, msg):
        self._remove_pending_bubble()
        err = "⚠️ " + msg
        self._append_bubble("assistant", err, error=True)
        self._history.append({"role": "assistant", "content": err})
        self._trim_history()
        self._reset_send_button()

    def _finish_reply(self):
        self._remove_pending_bubble()
        self._append_bubble("assistant", self._full_reply)
        self._history.append({"role": "assistant",
                              "content": self._full_reply})
        self._trim_history()
        if self._cfg.get("remember", False):
            _history_save(self._history)
        self._reset_send_button()

    def _reset_send_button(self):
        self._btn_send.setText("发送")
        try:
            self._btn_send.clicked.disconnect()
        except TypeError:
            pass
        self._btn_send.clicked.connect(self.send)
        # 注意：不能在这里把 self._client 置 None——QThread 跨线程释放
        # 有崩溃风险（Abort trap），让它留着，下次 send() 前先收尾。
        self._input.setFocus()

    def _cleanup_client(self):
        """在主线程安全地收尾旧 client（等线程退出、再丢弃引用）。"""
        c = self._client
        if c is not None:
            c.cancel()
            c.wait(2000)
        self._client = None

    # ================= 气泡渲染 =================
    def _esc(self, s):
        return (s.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;"))

    def _bubble_html(self, role, text, pending=False, error=False):
        who = "🐲 奶龙" if role == "assistant" else "🧑 我"
        if role == "assistant":
            color = "#c0392b" if error else "#6b4a00"
            bg = "#ffe3e0" if error else "#ffedb8"
            border = "#e8a0a0" if error else "#e8c96a"
        else:
            color, bg, border = "#2c4a6b", "#e3f0ff", "#a9c8e8"
        shown = self._esc(text) + ('<span style="color:#c98f1b;">▍</span>'
                                   if pending else "")
        return (
            '<div style="margin:6px 0;">'
            '<span style="font-size:11px; color:#b08d4f;">%s</span><br>'
            '<span style="background:%s; border:1px solid %s; color:%s;'
            ' border-radius:10px; padding:6px 10px; display:inline-block;'
            ' max-width:340px;">%s</span></div>'
        ) % (who, bg, border, color, shown)

    def _append_bubble(self, role, text, pending=False, error=False):
        self._view.append(self._bubble_html(role, text, pending, error))
        self._scroll_bottom()

    def _update_streaming_bubble(self):
        """重绘最后一条（流式中的）气泡。"""
        vsb = self._view.verticalScrollBar()
        at_bottom = vsb.value() >= vsb.maximum() - 12
        cursor = self._view.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        cursor.insertHtml(self._bubble_html(
            "assistant", self._full_reply or THINKING_TEXT, pending=True))
        if at_bottom:
            self._scroll_bottom()

    def _remove_pending_bubble(self):
        cursor = self._view.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.movePosition(QTextCursor.StartOfBlock)
        cursor.movePosition(QTextCursor.End, QTextCursor.KeepAnchor)
        cursor.removeSelectedText()

    def _render_history(self):
        self._view.clear()
        if not self._history:
            self._append_bubble(
                "assistant",
                "嘿嘿，我是奶龙！有什么想聊的尽管说～（不知道说什么就问问我今天吃什么）")
            return
        for m in self._history:
            self._append_bubble(m.get("role"), m.get("content", ""))

    def _scroll_bottom(self):
        sb = self._view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _trim_history(self):
        if len(self._history) > HISTORY_LIMIT:
            self._history = self._history[-HISTORY_LIMIT:]

    # ================= 工具 =================
    def open_brain(self):
        """打开「奶龙的智能大脑」。放在这里方便测试；PetWindow 也会调。"""
        from .login_dialog import BrainDialog
        dlg = BrainDialog(self)
        dlg.exec_()
        self._cfg = ai_config.load_config()
        if dlg.config_changed and not ai_config.is_logged_in(self._cfg):
            self._set_status("未登录：去大脑设置里填 API Key 就能聊啦")

    def _set_status(self, text):
        self._lbl_status.setText(text)

    def _export(self):
        if not self._history:
            self._set_status("还没有聊天记录可以导出哦")
            return
        path, _f = QFileDialog.getSaveFileName(
            self, "导出聊天记录", "nailong_chat.md", "Markdown (*.md)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("# 和奶龙的聊天记录\n\n")
                for m in self._history:
                    who = "奶龙" if m.get("role") == "assistant" else "我"
                    f.write("**%s**：%s\n\n" % (who, m.get("content", "")))
            self._set_status("已导出到 " + path)
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _clear_history(self):
        ret = QMessageBox.question(
            self, "清空聊天记录", "确定要忘掉所有聊天内容吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return
        self._history = []
        _history_clear()
        self._render_history()
        self._set_status("")

    def show_bubble(self, text):
        """兼容外部调用（PetWindow.show_bubble 同名不同义，这里就是聊天气泡）。"""
        self._append_bubble("assistant", text)

    # ================= 事件 =================
    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
        if obj is self._input and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and \
                    not event.modifiers() & Qt.ShiftModifier:
                self.send()
                return True
        return super().eventFilter(obj, event)

    def closeEvent(self, e):
        self._cleanup_client()
        super().closeEvent(e)
