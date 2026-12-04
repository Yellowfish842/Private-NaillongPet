"""Tests for the Materials service (no GUI required).

Run from the repository root:

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
import ast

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


class MaterialsChatIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app_path = Path(__file__).resolve().parents[2] / "app.py"
        tree = ast.parse(app_path.read_text(encoding="utf-8"))
        app_class = next(node for node in tree.body
                         if isinstance(node, ast.ClassDef) and node.name == "UnifiedApp")
        method = next(node for node in app_class.body
                      if isinstance(node, ast.FunctionDef) and node.name == "attach_materials_to_chat")
        module = ast.Module(body=[method], type_ignores=[])
        namespace = {}
        exec(compile(module, str(app_path), "exec"), namespace)
        cls.attach = staticmethod(namespace["attach_materials_to_chat"])

    def setUp(self):
        self.service = MagicMock()
        self.service.search_hits.return_value = [{"title": "资料"}]
        self.service.build_context.return_value = "【资料库检索结果】\n测试资料"
        self.pet = MagicMock()
        self.chat = self.pet._chat_window = MagicMock()
        self.chat.isVisible.return_value = True
        self.chat._input.toPlainText.return_value = "原有草稿"
        self.ui = MagicMock(service=self.service, pet=self.pet)
        self.namespace = self.attach.__globals__
        self.dialog = MagicMock()
        self.dialog.getText.return_value = (" 关键词 ", True)
        self.message = MagicMock(Yes=1, No=0)
        self.message.question.return_value = 0
        self.patcher = patch.dict(self.namespace, QInputDialog=self.dialog, QMessageBox=self.message)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_default_rejection_does_not_open_or_change_chat(self):
        self.attach(self.ui)
        self.service.search_hits.assert_called_once_with("关键词", limit=3)
        self.assertEqual(self.message.question.call_args.args[-1], self.message.No)
        self.assertIn("传给配置的智能助手服务", self.message.question.call_args.args[2])
        self.pet.open_chat.assert_not_called()
        self.chat._input.setPlainText.assert_not_called()

    def test_confirmation_appends_without_sending(self):
        self.message.question.return_value = self.message.Yes
        self.attach(self.ui)
        self.chat._input.setPlainText.assert_called_once_with(
            "原有草稿\n\n【资料库检索结果】\n测试资料")
        self.chat.send.assert_not_called()

    def test_cancel_search_and_empty_results_leave_chat_unchanged(self):
        self.dialog.getText.return_value = ("关键词", False)
        self.attach(self.ui)
        self.service.search_hits.assert_not_called()
        self.dialog.getText.return_value = ("关键词", True)
        self.service.search_hits.return_value = []
        self.attach(self.ui)
        self.message.question.assert_not_called()
        self.pet.open_chat.assert_not_called()

    def test_search_error_and_hidden_chat_do_not_change_draft(self):
        self.service.search_hits.side_effect = RuntimeError("失败")
        self.attach(self.ui)
        self.pet.open_chat.assert_not_called()
        self.service.search_hits.side_effect = None
        self.message.question.return_value = self.message.Yes
        self.chat.isVisible.return_value = False
        self.attach(self.ui)
        self.chat._input.setPlainText.assert_not_called()


if __name__ == "__main__":
    unittest.main()
