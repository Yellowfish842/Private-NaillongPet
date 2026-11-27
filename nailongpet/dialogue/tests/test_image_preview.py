"""聊天图片预览与多选删除的回归测试（离屏 Qt WebEngine）。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest \
        nailongpet.dialogue.tests.test_image_preview -v
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QPixmap
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import (
    ChatWindow, _flatten_for_model, _history_load, _history_save,
)


def _make_png(path, color="#ffcc00"):
    pm = QPixmap(64, 64)
    pm.fill(QColor(color))
    pm.save(str(path), "PNG")
    return path


def _thumb_for(path):
    """测试辅助：与 ChatWindow 相同的缩略图逻辑生成 data URL。"""
    holder = ChatWindow.__new__(ChatWindow)   # 不启动完整窗口
    holder._thumb_cache = {}
    return holder._thumb_data_url(path)


class ImagePreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"
        cls.img = _make_png(cls.tmp / "sample.png")

    def setUp(self):
        cw._history_clear()
        self.win = ChatWindow()
        self.win._cfg = {"remember": True, "persona_prompt": "",
                         "history_limit": 20}

    def tearDown(self):
        self.win.close()
        cw._history_clear()

    # ---------- 缩略图 ----------
    def test_thumb_data_url_cached(self):
        url = self.win._thumb_data_url(self.img)
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(self.win._thumb_data_url(self.img), url)

    def test_thumb_missing_file(self):
        self.assertEqual(self.win._thumb_data_url(self.tmp / "gone.png"), "")

    # ---------- 发送/气泡携带图片 ----------
    def test_append_bubble_carries_images(self):
        self.win._append_bubble("user", "看图", image_paths=[str(self.img)])
        msg = self.win._history_view_messages[-1]
        self.assertEqual(msg["images"], [str(self.img)])
        self.assertTrue(msg["thumbs"][0].startswith("data:image/png;base64,"))

    def test_append_bubble_ghost_flag(self):
        self.win.show_bubble("小提示")
        msg = self.win._history_view_messages[-1]
        self.assertTrue(msg.get("ghost"))
        self.assertEqual(self.win._history, [])

    # ---------- 历史重建与模型上下文 ----------
    def test_render_history_keeps_images(self):
        self.win._history = [
            {"role": "user", "content": "带图问题",
             "images": [str(self.img)]},
            {"role": "assistant", "content": "回复"},
        ]
        self.win._render_history()
        user_view = self.win._history_view_messages[0]
        self.assertTrue(user_view["thumbs"][0].startswith("data:image/png"))

    def test_flatten_strips_extra_fields(self):
        msg = {"role": "user", "content": "文本", "images": ["/tmp/x.png"]}
        flat = _flatten_for_model(msg)
        self.assertEqual(set(flat.keys()), {"role", "content"})

    def test_history_save_skips_images(self):
        _history_save([{"role": "user", "content": "带图",
                        "images": [str(self.img)]}])
        self.assertEqual(_history_load(),
                         [{"role": "user", "content": "带图"}])

    # ---------- 删除配对：图片与映射 ----------
    def test_delete_pair_keeps_other_image(self):
        img2 = _make_png(self.tmp / "sample2.png", "#3366ff")
        self.win._history = [
            {"role": "user", "content": "第一问", "images": [str(self.img)]},
            {"role": "assistant", "content": "第一答"},
            {"role": "user", "content": "第二问", "images": [str(img2)]},
            {"role": "assistant", "content": "第二答"},
        ]
        self.win._render_history()
        ids = list(self.win._reply_history_indices)
        self.win._delete_reply_pair(ids[1])       # 删除第二条回复及提问
        self.assertEqual(len(self.win._history), 2)
        remaining = self.win._history_view_messages[0]
        self.assertEqual(remaining["images"], [str(self.img)])
        self.assertTrue(remaining["thumbs"][0].startswith("data:image/png"))

    def test_ghost_show_bubble_does_not_break_pairing(self):
        self.win._history = [
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
        ]
        self.win._render_history()
        self.win.show_bubble("中途提示")          # ghost，不进历史
        self.win._append_bubble("user", "q2")
        self.win._history.append({"role": "user", "content": "q2"})
        self.win._append_bubble("assistant", "a2")
        self.win._history.append({"role": "assistant", "content": "a2"})
        self.win._sync_reply_history_indices()
        ids = list(self.win._reply_history_indices)
        self.assertEqual(len(ids), 2)
        # 两条回复按顺序配对，不被 ghost 提示干扰
        self.assertEqual(self.win._reply_history_indices[ids[0]]["assistant"], 1)
        self.assertEqual(self.win._reply_history_indices[ids[1]]["assistant"], 3)
        self.assertEqual(self.win._reply_history_indices[ids[1]]["users"], [2])


if __name__ == "__main__":
    unittest.main()
