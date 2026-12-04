"""Canvas 详情窗口的布局契约：未连接时只显示聚焦的连接入口。"""
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from nailongpet.canvas import viewer


class CanvasViewerLayoutTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        self._token = mock.patch.object(viewer, "current_canvas_token", return_value="")
        self._base = mock.patch.object(viewer, "current_canvas_base", return_value="")
        self._token.start()
        self._base.start()
        self.win = viewer.Viewer()
        self.addCleanup(self.win.close)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self._base.stop)
        self.addCleanup(self._token.stop)

    def test_disconnected_view_hides_data_controls(self):
        self.assertFalse(self.win.connect_page.isHidden())
        self.assertFalse(self.win.token_guide.isHidden())
        self.assertFalse(self.win.btn_guide_add.isHidden())
        self.assertTrue(self.win.tabs.isHidden())
        self.assertTrue(self.win.btn.isHidden())
        self.assertTrue(self.win.btn_settings.isHidden())
        self.assertTrue(self.win.footer_widget.isHidden())
        self.assertNotIn("1.", self.win.guide_body.text())
        self.assertFalse(hasattr(self.win, "btn_guide_open"))

    def test_connected_view_restores_data_controls(self):
        self.win._hide_token_guide()
        self.assertTrue(self.win.connect_page.isHidden())
        self.assertFalse(self.win.tabs.isHidden())
        self.assertFalse(self.win.btn.isHidden())
        self.assertFalse(self.win.btn_settings.isHidden())
        self.assertFalse(self.win.footer_widget.isHidden())

    def test_invalid_token_returns_to_connection_view(self):
        self.win._hide_token_guide()
        self.win._show_token_guide("invalid")
        self.assertFalse(self.win.connect_page.isHidden())
        self.assertTrue(self.win.tabs.isHidden())
        self.assertTrue(self.win.guide_title.text())

    def test_status_is_short_and_actionable(self):
        self.win._on_data({
            "base_url": "",
            "courses": [{"id": 1, "code": "BIO", "name": "Biology"}],
            "assignments": [],
            "upcoming": [],
            "materials": [],
            "errors": [],
            "offline": False,
            "generated_at": "2026-12-04T12:00:00",
        })
        status = self.win.lbl_status.text()
        self.assertIn("1", status)
        self.assertNotIn("2026-12-04T12:00:00", status)


if __name__ == "__main__":
    unittest.main()
