"""文本抽取的测试：三种主力格式 + 兜底和报错。

示例文件由 tools/make_samples.py 生成，这里直接拿来用；
另外用内联构造的怪文件测"读不动时要给人话"。
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from timetable import textract

SAMPLES = Path(__file__).resolve().parent.parent / "data" / "samples"
DOCX = SAMPLES / "timetable.sample.docx"
XLSX = SAMPLES / "timetable.sample.xlsx"
PDF = SAMPLES / "timetable.sample.pdf"


class SampleTests(unittest.TestCase):
    def test_docx_table_and_paragraphs(self):
        result = textract.extract(DOCX)
        self.assertEqual(result.kind, "Word 文档")
        self.assertIn("2026 秋季学期", result.text)
        self.assertIn("| 节次 / 星期 | 星期一", result.text)
        self.assertIn("高等数学 王建国 A201", result.text)
        self.assertIn("备注：", result.text)
        self.assertGreaterEqual(result.tables, 1)
        self.assertTrue(result.useful)

    def test_xlsx_two_sheets_and_dates(self):
        result = textract.extract(XLSX)
        self.assertEqual(result.kind, "Excel 表格")
        self.assertEqual(result.sheets, ["课表", "课程信息", "作息"])
        self.assertIn("工作表：课表", result.text)
        self.assertIn("| 1-2 节 | 高等数学 王建国 A201", result.text)
        # 第三张表是作息：一行一节，供「自动匹配课节时间」用
        self.assertIn("| 1 | 08:20 | 09:05 |", result.text)
        self.assertIn("MATH102", result.text)
        # 日期单元格（序列号 + 日期格式）要变成 YYYY-MM-DD
        self.assertIn("| 开学日期 | 2026-09-07 |", result.text)
        # 学分是数字，不能变成 5.0
        self.assertIn("| 高等数学 | MATH101 | 王建国 | 5 | 1-16 周 |", result.text)

    def test_pdf_text(self):
        result = textract.extract(PDF)
        self.assertEqual(result.kind, "PDF")
        self.assertIn("MATH101", result.text)
        self.assertIn("Term start: 2026-09-07", result.text)
        self.assertEqual(result.pages, 1)

    def test_pdf_without_text_says_scanned(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "空.pdf"
            # 一个内容流里没有文字的合法 PDF
            target.write_bytes(
                b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
                b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
                b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
            )
            with self.assertRaises(textract.ExtractError) as caught:
                textract.extract(target)
            self.assertIn("扫描", str(caught.exception))

    def test_short_text_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "空.txt"
            target.write_text("  \n", encoding="utf-8")
            with self.assertRaises(textract.ExtractError):
                textract.extract(target)


class PlainTests(unittest.TestCase):
    def test_csv_to_markdown(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "课表.csv"
            target.write_text(
                "节次,星期一,星期二\n1-2,高等数学,大学英语\n3-4,,数据结构\n",
                encoding="utf-8",
            )
            result = textract.extract(target)
            self.assertEqual(result.tables, 1)
            self.assertIn("| 节次 | 星期一 | 星期二 |", result.text)
            self.assertIn("| 1-2 | 高等数学 | 大学英语 |", result.text)
            self.assertIn("| 3-4 |  | 数据结构 |", result.text)

    def test_gbk_text_is_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "课表.txt"
            target.write_bytes(
                "星期一 1-2 节 高等数学 王建国 A201\n星期二 3-4 节 大学英语 李梅 B305\n".encode("gb18030")
            )
            result = textract.extract(target)
            self.assertIn("高等数学", result.text)
            self.assertIn("大学英语", result.text)

    def test_tsv(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "课表.tsv"
            target.write_text("节次\t星期一\n1-2\t高等数学\n", encoding="utf-8")
            result = textract.extract(target)
            self.assertIn("| 节次 | 星期一 |", result.text)


class ErrorTests(unittest.TestCase):
    def test_old_doc_gets_actionable_message(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "老课表.doc"
            target.write_bytes(b"\xd0\xcf\x11\xe0")     # OLE 头，象征一下
            with self.assertRaises(textract.ExtractError) as caught:
                textract.extract(target)
            message = str(caught.exception)
            self.assertIn(".docx", message)

    def test_unsupported_suffix(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "课表.pptx"
            target.write_bytes(b"x")
            with self.assertRaises(textract.ExtractError) as caught:
                textract.extract(target)
            self.assertIn("不支持", str(caught.exception))

    def test_missing_file(self):
        with self.assertRaises(textract.ExtractError):
            textract.extract("D:/不存在的课表.pdf")

    def test_broken_zip(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "坏.docx"
            target.write_bytes(b"not a zip at all")
            with self.assertRaises(textract.ExtractError) as caught:
                textract.extract(target)
            self.assertIn("坏", str(caught.exception))

    def test_truncation_warns(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "长.txt"
            target.write_text("课" * 500, encoding="utf-8")
            result = textract.extract(target, max_chars=100)
            self.assertTrue(result.truncated)
            self.assertTrue(result.warnings)


class HelperTests(unittest.TestCase):
    def test_column_index(self):
        self.assertEqual(textract._column_index("A1"), 0)
        self.assertEqual(textract._column_index("B2"), 1)
        self.assertEqual(textract._column_index("Z9"), 25)
        self.assertEqual(textract._column_index("AA1"), 26)
        self.assertEqual(textract._column_index(None), 0)

    def test_excel_serial(self):
        self.assertEqual(textract._excel_serial_to_date("46272"), "2026-09-07")
        self.assertEqual(textract._excel_serial_to_date("46023"), "2026-01-01")
        self.assertIsNone(textract._excel_serial_to_date("abc"))
        self.assertIsNone(textract._excel_serial_to_date("999999"))

    def test_rows_to_markdown_escapes_pipe(self):
        lines = textract._rows_to_markdown([["a|b", "c"], ["d", "e"]])
        self.assertEqual(lines[0], "| a／b | c |")
        self.assertEqual(len(lines), 3)

    def test_supported_text_mentions_formats(self):
        text = textract.supported_text()
        for word in ("PDF", "Word", "Excel"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
