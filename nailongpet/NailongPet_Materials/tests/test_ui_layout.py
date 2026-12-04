"""Materials panel layout regression tests."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QHeaderView  # noqa: E402

from materials.panel import MaterialsPanel  # noqa: E402
from materials.service import MaterialsService  # noqa: E402


class MaterialsLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.panel = MaterialsPanel(MaterialsService(root / "materials.db"))
        self.addCleanup(self.panel.close)

    def test_minimum_width_keeps_toolbar_controls_visible(self):
        self.panel.resize(self.panel.minimumSize())
        self.panel.show()
        QApplication.processEvents()

        self.assertEqual(self.panel.search_edit.placeholderText(),
                         "搜索标题或正文")
        for widget in (
            self.panel.course_combo,
            self.panel.search_edit,
            self.panel.search_btn,
            self.panel.add_btn,
            self.panel.refresh_btn,
        ):
            self.assertTrue(widget.isVisibleTo(self.panel), widget.objectName())
        for left, right in (
            (self.panel.search_btn, self.panel.add_btn),
            (self.panel.add_btn, self.panel.refresh_btn),
            (self.panel.folder_btn, self.panel.delete_btn),
            (self.panel.delete_btn, self.panel.open_btn),
        ):
            gap = right.geometry().left() - (
                left.geometry().left() + left.geometry().width())
            self.assertGreaterEqual(gap, 0, (left.text(), right.text(), gap))

    def test_table_columns_follow_available_width(self):
        header = self.panel.table.horizontalHeader()
        self.assertEqual(header.sectionResizeMode(0), QHeaderView.Stretch)
        self.assertEqual(header.sectionResizeMode(1), QHeaderView.ResizeToContents)
        self.assertEqual(header.sectionResizeMode(2), QHeaderView.Stretch)


if __name__ == "__main__":
    unittest.main()
