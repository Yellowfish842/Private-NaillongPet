"""Regression tests for the unified desktop menu router."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_PARENT = Path(__file__).resolve().parents[3]
if str(REPO_PARENT) not in sys.path:
    sys.path.insert(0, str(REPO_PARENT))

from nailongpet.app import UnifiedApp  # noqa: E402


class UnifiedAppRoutingTest(unittest.TestCase):
    def test_timetable_has_its_own_route(self):
        for label in ("课表", "课程表", "timetable", "schedule"):
            with self.subTest(label=label):
                self.assertEqual(UnifiedApp.route(label), "timetable")

    def test_canvas_entries_stay_on_canvas(self):
        self.assertEqual(UnifiedApp.route("作业"), "canvas")
        self.assertEqual(UnifiedApp.route("查看详情"), "canvas")

    def test_existing_local_routes_are_unchanged(self):
        self.assertEqual(UnifiedApp.route("资料"), "materials")
        self.assertEqual(UnifiedApp.route("对话"), "chat")


if __name__ == "__main__":
    unittest.main()
