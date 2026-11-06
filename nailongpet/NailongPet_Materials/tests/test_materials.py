"""Tests for the Materials service (no GUI required).

Run from the repository root:

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from materials.db import open_db
from materials.service import MaterialsService


class MaterialsServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = MaterialsService(self.root / "nailongpet.db")
        self.src = self.root / "sources"
        self.src.mkdir()

    def write(self, name: str, text: str) -> Path:
        path = self.src / name
        path.write_text(text, encoding="utf-8")
        return path

    def add_math(self) -> dict:
        path = self.write(
            "极限与连续.md",
            "# 极限与连续\n\n"
            "数列极限的定义：对于任意给定的正数 ε，总存在正整数 N，"
            "当 n > N 时，都有 |a_n - A| < ε。\n\n"
            "函数极限与数列极限的关系是本节重点。",
        )
        return self.service.add(path, "高等数学", "极限与连续")

    def add_python(self) -> dict:
        path = self.write(
            "Python列表.md",
            "# Python 列表 list\n\n"
            "列表是有序、可变的序列。常用操作有 append、insert、pop、sort。\n"
            "遍历列表通常使用 for 循环。",
        )
        return self.service.add(path, "计算机导论", "Python 列表")

    # ------------------------------------------------------------------
    # storage
    # ------------------------------------------------------------------
    def test_add_and_list(self) -> None:
        row = self.add_math()
        self.assertEqual(self.service.stats(), 1)
        self.assertTrue(Path(row["path"]).exists())
        self.assertTrue(Path(row["text_path"]).exists())
        self.assertIn("极限与连续", Path(row["path"]).name)
        rows = self.service.list()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["course"], "高等数学")
        self.assertEqual(rows[0]["status"], "ok")

    def test_duplicate_add_replaces_instead_of_duplicating(self) -> None:
        self.add_math()
        self.service.add(self.src / "极限与连续.md", "高等数学", "极限与连续")
        self.assertEqual(self.service.stats(), 1)

    def test_seed_demo_is_idempotent(self) -> None:
        self.assertEqual(self.service.seed_demo(), 4)
        self.assertEqual(self.service.seed_demo(), 0)
        self.assertEqual(self.service.stats(), 4)

    def test_delete_removes_row_copy_and_sidecar(self) -> None:
        row = self.add_math()
        copied = Path(row["path"])
        text_path = Path(row["text_path"])
        source = self.src / "极限与连续.md"
        self.assertTrue(copied.exists())
        self.assertTrue(text_path.exists())

        self.assertTrue(self.service.delete(row["id"]))
        self.assertEqual(self.service.stats(), 0)
        self.assertFalse(copied.exists())
        self.assertFalse(text_path.exists())
        self.assertTrue(source.exists())  # the original is never deleted
        self.assertEqual(self.service.search_docs("极限"), [])
        self.assertFalse(self.service.delete(row["id"]))

    # ------------------------------------------------------------------
    # public search contract
    # ------------------------------------------------------------------
    def test_search_docs_returns_exactly_three_keys(self) -> None:
        self.add_math()
        hits = self.service.search_docs("极限")
        self.assertEqual(len(hits), 1)
        self.assertEqual(set(hits[0]), {"title", "path", "snippet"})
        self.assertIn("极限", hits[0]["snippet"])

    def test_chinese_search(self) -> None:
        self.add_math()
        hits = self.service.search_docs("极限")
        self.assertEqual(hits[0]["title"], "极限与连续")

    def test_abbreviation_search(self) -> None:
        self.add_math()
        hits = self.service.search_docs("高数")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["title"], "极限与连续")

    def test_english_search_is_case_insensitive(self) -> None:
        self.add_python()
        self.assertEqual(len(self.service.search_docs("PYTHON")), 1)
        self.assertEqual(len(self.service.search_docs("python")), 1)

    def test_empty_and_no_result(self) -> None:
        self.add_math()
        self.assertEqual(self.service.search_docs(""), [])
        self.assertEqual(self.service.search_docs("   "), [])
        self.assertEqual(self.service.search_docs("量子力学"), [])

    def test_course_filter(self) -> None:
        self.add_math()
        self.add_python()
        self.assertEqual(len(self.service.search_hits("Python", course="计算机导论")), 1)
        self.assertEqual(len(self.service.search_hits("Python", course="高等数学")), 0)
        self.assertEqual(len(self.service.list("高等数学")), 1)
        self.assertEqual(len(self.service.list("计算机导论")), 1)

    def test_snippet_is_short(self) -> None:
        self.add_math()
        snippet = self.service.search_docs("极限")[0]["snippet"]
        self.assertLessEqual(len(snippet), 230)

    def test_build_context(self) -> None:
        self.add_math()
        hits = self.service.search_hits("极限")
        context = self.service.build_context(hits)
        self.assertIn("资料库检索结果", context)
        self.assertIn("极限与连续", context)
        self.assertEqual(self.service.build_context([]), "")

    # ------------------------------------------------------------------
    # failure tolerance
    # ------------------------------------------------------------------
    def test_missing_table_returns_empty_list(self) -> None:
        self.add_math()
        with open_db(self.root / "nailongpet.db", write=True) as conn:
            conn.execute("DROP TABLE material")
        self.service._invalidate_cache()
        self.assertEqual(self.service.search_docs("极限"), [])

    def test_unsupported_file_is_kept_but_marked(self) -> None:
        path = self.write("未知格式.bin", "not really a document")
        row = self.service.add(path, "其他", "未知格式")
        self.assertEqual(row["status"], "error")
        self.assertTrue(Path(row["path"]).exists())
        hits = self.service.search_docs("未知格式")
        self.assertEqual(len(hits), 1)
        self.assertEqual(set(hits[0]), {"title", "path", "snippet"})

    def test_link_material(self) -> None:
        row = self.service.add_link("https://example.com/course", "计算机导论", "课程主页")
        self.assertEqual(row["kind"], "link")
        self.assertEqual(row["status"], "link")
        hits = self.service.search_docs("课程主页")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["path"], "https://example.com/course")

    def test_delete_link_removes_only_the_row(self) -> None:
        row = self.service.add_link("https://example.com/course", "计算机导论", "课程主页")
        self.assertTrue(self.service.delete(row["id"]))
        self.assertEqual(self.service.stats(), 0)
        self.assertEqual(self.service.search_docs("课程主页"), [])


if __name__ == "__main__":
    unittest.main()
