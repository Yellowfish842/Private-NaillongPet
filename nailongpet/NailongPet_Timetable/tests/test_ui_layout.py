"""Timetable panel layout regression tests."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from timetable.qtcompat import QApplication  # noqa: E402

from timetable.panel import TimetablePanel  # noqa: E402
from timetable.service import TimetableService  # noqa: E402


class TimetableLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.panel = TimetablePanel(
            TimetableService(data_dir=root / "timetable", allow_demo=True))
        self.addCleanup(self.panel.close)

    def test_minimum_width_keeps_toolbar_controls_visible(self):
        self.panel.resize(self.panel.minimumSize())
        self.panel.show()
        QApplication.processEvents()

        for widget in (
            self.panel.prev_btn,
            self.panel.week_label,
            self.panel.next_btn,
            self.panel.weekend_check,
            self.panel.new_session_btn,
            self.panel.refresh_btn,
        ):
            self.assertTrue(widget.isVisibleTo(self.panel), widget.objectName())

        self.assertLess(self.panel.prev_btn.geometry().right(),
                        self.panel.week_label.geometry().left())
        self.assertLess(self.panel.week_label.geometry().right(),
                        self.panel.next_btn.geometry().left())
        for left, right in (
            (self.panel.new_session_btn, self.panel.new_course_btn),
            (self.panel.new_course_btn, self.panel.term_btn),
            (self.panel.term_btn, self.panel.export_btn),
            (self.panel.export_btn, self.panel.refresh_btn),
            (self.panel.edit_btn, self.panel.course_btn),
            (self.panel.course_btn, self.panel.delete_btn),
        ):
            gap = right.geometry().left() - (
                left.geometry().left() + left.geometry().width())
            self.assertGreaterEqual(gap, 0, (left.text(), right.text(), gap))

    def test_sidebar_narrows_on_small_window_and_expands_again(self):
        self.panel.resize(self.panel.minimumSize())
        self.panel.show()
        QApplication.processEvents()
        self.assertEqual(self.panel.sidebar_scroll.width(), 260)

        self.panel.resize(1180, 780)
        QApplication.processEvents()
        self.assertEqual(self.panel.sidebar_scroll.width(), 300)


if __name__ == "__main__":
    unittest.main()
