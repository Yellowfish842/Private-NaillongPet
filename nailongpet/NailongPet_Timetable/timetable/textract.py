"""把课表文件变成"模型能看懂的文本"：PDF / Word / Excel / CSV / 纯文本。

为什么要这一步：大模型读不了二进制文件，得先把文字和表格布局抽出来。
抽的时候不求还原美观，只求**结构和顺序别丢**，所以统一输出成：

    文件：我的课表.xlsx
    工作表：2026秋
    表格 1（13 行 × 8 列）：
    | 节次 | 星期一 | 星期二 | ... |
    | 1-2 | 高等数学 | 线性代数 | ... |

依赖策略：能用标准库就不引入第三方库。
- .docx / .xlsx：zipfile + ElementTree 直接解析 OOXML（稳定、无依赖）；
- .pdf：有 pypdf 就用（能读中文 ToUnicode 映射），没有就退回内置的最小解析器
  （只认未加密、文本用 Tj/TJ 写的 PDF，中文多半读不出来，会给 warning）；
- .doc / .xls 这种老二进制格式标准库解析不了，直接给能照做的提示。

对外只有 extract() / extract_text()，以及 ExtractError。
"""
from __future__ import annotations

import csv
import io
import re
import zlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

MAX_CHARS = 60_000          # 单次喂给模型的上限，超了截断并提示
MIN_USEFUL = 20             # 少于这么多字符就认为"没抽到东西"

WORD_SUFFIXES = (".docx", ".docm")
EXCEL_SUFFIXES = (".xlsx", ".xlsm")
PLAIN_SUFFIXES = (".csv", ".tsv", ".txt", ".md", ".text")
OLD_SUFFIXES = (".doc", ".xls", ".ppt")
SUPPORTED = (".pdf",) + WORD_SUFFIXES + EXCEL_SUFFIXES + PLAIN_SUFFIXES

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

KIND_LABELS = {
    ".pdf": "PDF",
    ".docx": "Word 文档",
    ".docm": "Word 文档",
    ".xlsx": "Excel 表格",
    ".xlsm": "Excel 表格",
    ".csv": "CSV 文本",
    ".tsv": "TSV 文本",
    ".txt": "纯文本",
    ".md": "Markdown",
    ".text": "纯文本",
}


class ExtractError(Exception):
    """抽不出文字时抛这个，message 是给人看的一句话。"""


@dataclass
class Extracted:
    """一次提取的结果。"""

    text: str = ""
    kind: str = ""
    suffix: str = ""
    warnings: list[str] = field(default_factory=list)
    pages: int = 0
    sheets: list[str] = field(default_factory=list)
    tables: int = 0
    truncated: bool = False

    @property
    def chars(self) -> int:
        return len(self.text)

    @property
    def useful(self) -> bool:
        return self.chars >= MIN_USEFUL

    def summary(self) -> str:
        bits = [self.kind or "文件", "{0} 字".format(self.chars)]
        if self.pages:
            bits.append("{0} 页".format(self.pages))
        if self.sheets:
            bits.append("{0} 张表".format(len(self.sheets)))
        if self.tables:
            bits.append("{0} 个表格".format(self.tables))
        if self.truncated:
            bits.append("已截断")
        return " · ".join(bits)


# ----------------------------------------------------------------------
# 对外入口
# ----------------------------------------------------------------------

def supported_text() -> str:
    """给界面用的一句话：能读哪些格式。"""
    return "PDF、Word（.docx）、Excel（.xlsx）、CSV / TSV、纯文本"


def extract(path: Path | str, max_chars: int = MAX_CHARS) -> Extracted:
    """读文件 → Extracted。格式不支持 / 读不动 → ExtractError。"""
    path = Path(path)
    if not path.is_file():
        raise ExtractError("找不到文件：{0}".format(path))
    suffix = path.suffix.lower()
    if suffix in OLD_SUFFIXES:
        better = {".doc": "PDF 或 .docx", ".xls": ".xlsx 或 .csv", ".ppt": "PDF"}.get(
            suffix, "PDF 或 .docx")
        raise ExtractError(
            "老式 {0} 格式读不了，请先在 Office / WPS 里另存为 {1} 再导入".format(suffix, better)
        )
    if suffix not in SUPPORTED:
        raise ExtractError(
            "不支持 {0} 格式；能读的是 {1}".format(suffix or "这种", supported_text())
        )

    kind = KIND_LABELS.get(suffix, suffix.lstrip(".").upper())
    try:
        if suffix == ".pdf":
            result = _extract_pdf(path)
        elif suffix in WORD_SUFFIXES:
            result = _extract_docx(path)
        elif suffix in EXCEL_SUFFIXES:
            result = _extract_xlsx(path)
        else:
            result = _extract_plain(path)
    except ExtractError:
        raise
    except BadZipFile:
        raise ExtractError("这个 {0} 文件像是坏的（压缩包打不开）".format(kind))
    except (OSError, ET.ParseError, ValueError, KeyError) as exc:
        raise ExtractError("解析 {0} 失败：{1}".format(kind, exc))

    result.kind = result.kind or kind
    result.suffix = suffix
    if not result.useful:
        hint = "文件是空白的？" if not result.text.strip() else "文字太少了"
        raise ExtractError(
            "{0} 里没抽到能用的文字（{1}）。{2}".format(kind, hint, _empty_hint(suffix))
        )
    if max_chars and result.chars > max_chars:
        result.text = result.text[:max_chars] + "\n…（后面的内容被截断了，文件太大）"
        result.truncated = True
        result.warnings.append("文件内容超过 {0} 字，只把前 {0} 字发给了模型".format(max_chars))
    return result


def extract_text(path: Path | str, max_chars: int = MAX_CHARS) -> str:
    return extract(path, max_chars=max_chars).text


def _empty_hint(suffix: str) -> str:
    if suffix == ".pdf":
        return "扫描版 PDF 只有图片没有文字，需要先 OCR 或者换成电子版 PDF。"
    if suffix in EXCEL_SUFFIXES:
        return "确认内容在工作表里，而不是图片或图表。"
    if suffix in WORD_SUFFIXES:
        return "确认内容在正文/表格里，而不是图片或文本框。"
    return "确认文件里确实有文字。"


# ----------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------

def _extract_pdf(path: Path) -> Extracted:
    result = Extracted(kind="PDF")
    try:
        from pypdf import PdfReader          # 装了就用，中文靠它的 ToUnicode 映射
    except ImportError:
        PdfReader = None

    if PdfReader is not None:
        try:
            reader = PdfReader(str(path))
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")       # 很多教务系统导出的 PDF 是空密码加密
                except Exception:            # noqa: BLE001
                    raise ExtractError("这个 PDF 有密码，先解密再导入")
            chunks = []
            for index, page in enumerate(reader.pages, start=1):
                try:
                    text = page.extract_text() or ""
                except Exception as exc:     # noqa: BLE001 - 单页坏了不该整份失败
                    result.warnings.append("第 {0} 页读不出来：{1}".format(index, exc))
                    continue
                text = text.strip()
                if text:
                    chunks.append("--- 第 {0} 页 ---\n{1}".format(index, text))
            result.pages = len(reader.pages)
            result.text = "\n\n".join(chunks)
        except ExtractError:
            raise
        except Exception as exc:             # noqa: BLE001 - 退回最小解析器
            result.warnings.append("pypdf 没读成功（{0}），改用内置解析器".format(exc))
            result.text = ""
    else:
        result.warnings.append("没装 pypdf，用的是内置最小解析器（中文可能读不出来）")

    if not result.text.strip():
        text, pages = _pdf_minimal(path)
        if text.strip():
            result.text = text
            result.pages = result.pages or pages
            result.warnings.append("PDF 是用内置解析器读的，版式和中文可能有丢失")
    if not result.text.strip():
        raise ExtractError(
            "这个 PDF 里没有可提取的文字，可能是扫描件（整页图片）。"
            "可以先用截图发给对话模型，或者换成电子版 PDF。"
        )
    return result


def _pdf_minimal(path: Path) -> tuple[str, int]:
    """不依赖任何库的 PDF 文字提取：解压内容流，抓 Tj / TJ 里的字符串。

    只对"文字直接用 Tj/TJ 写、没有子集字体编码"的 PDF 有效，
    够用来读老师发的简单 PDF；复杂排版交给 pypdf。
    """
    data = path.read_bytes()
    pages = data.count(b"/Type /Page") + data.count(b"/Type/Page")
    pieces: list[str] = []
    for stream in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        raw = stream.group(1)
        try:
            body = zlib.decompress(raw)
        except zlib.error:
            body = raw
        if b"Tj" not in body and b"TJ" not in body:
            continue
        for block in re.finditer(rb"\[(.*?)\]\s*TJ|\((.*?)\)\s*Tj", body, re.S):
            array, single = block.group(1), block.group(2)
            if array is not None:
                text = "".join(_pdf_string(chunk) for chunk in re.findall(rb"\(((?:\\.|[^\\)])*)\)", array))
            else:
                text = _pdf_string(single or b"")
            if text.strip():
                pieces.append(text)
    return "\n".join(pieces), pages


def _pdf_string(raw: bytes) -> str:
    """PDF 字符串字面量 → 文本（处理 \\( \\) \\\\ \\n 和八进制转义）。"""
    out = bytearray()
    i = 0
    while i < len(raw):
        byte = raw[i]
        if byte == 0x5C and i + 1 < len(raw):          # 反斜杠
            nxt = raw[i + 1]
            simple = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:                    # 八进制 \101
                digits = raw[i + 1:i + 4]
                match = re.match(rb"[0-7]{1,3}", digits)
                if match:
                    out.append(int(match.group(0), 8) & 0xFF)
                    i += 1 + len(match.group(0))
                    continue
            if nxt in (0x28, 0x29, 0x5C):              # \( \) \\
                out.append(nxt)
                i += 2
                continue
            i += 1
            continue
        out.append(byte)
        i += 1
    text = out.decode("utf-8", errors="replace")
    if "\ufffd" in text:
        text = out.decode("latin-1", errors="replace")
    return text


# ----------------------------------------------------------------------
# Word (.docx)
# ----------------------------------------------------------------------

def _extract_docx(path: Path) -> Extracted:
    result = Extracted(kind="Word 文档")
    with ZipFile(path) as zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            raise ExtractError("这个 .docx 里没有正文（word/document.xml），格式可能不对")
        root = ET.fromstring(zf.read("word/document.xml"))

    body = root.find(W + "body")
    if body is None:
        raise ExtractError("这个 .docx 的结构看不懂（没有 body）")

    lines: list[str] = []
    for child in list(body):
        if child.tag == W + "p":
            text = _docx_paragraph(child)
            if text:
                lines.append(text)
        elif child.tag == W + "tbl":
            table_lines = _docx_table(child)
            if table_lines:
                result.tables += 1
                lines.append("表格 {0}：".format(result.tables))
                lines.extend(table_lines)
                lines.append("")
    result.text = "\n".join(lines).strip()
    if not result.text.strip():
        result.warnings.append("正文里没有文字（可能全是图片或文本框）")
    return result


def _docx_paragraph(node: ET.Element) -> str:
    parts: list[str] = []
    for run in node.iter(W + "t"):
        if run.text:
            parts.append(run.text)
    for br in node.iter(W + "tab"):
        parts.append("\t")
    return "".join(parts).strip()


def _docx_table(node: ET.Element) -> list[str]:
    rows: list[list[str]] = []
    for tr in node.findall(W + "tr"):
        cells = []
        for tc in tr.findall(W + "tc"):
            texts = []
            for p in tc.iter(W + "p"):
                piece = _docx_paragraph(p)
                if piece:
                    texts.append(piece)
            cells.append(" / ".join(texts))
        if any(cell.strip() for cell in cells):
            rows.append(cells)
    return _rows_to_markdown(rows)


# ----------------------------------------------------------------------
# Excel (.xlsx)
# ----------------------------------------------------------------------

_BUILTIN_DATE_FORMATS = set(range(14, 23)) | {45, 46, 47}
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _extract_xlsx(path: Path) -> Extracted:
    result = Extracted(kind="Excel 表格")
    with ZipFile(path) as zf:
        names = set(zf.namelist())
        shared = _xlsx_shared_strings(zf, names)
        styles = _xlsx_date_styles(zf, names)
        sheets = _xlsx_sheet_list(zf, names)

        blocks: list[str] = []
        for title, target in sheets:
            if target not in names:
                continue
            rows = _xlsx_rows(zf.read(target), shared, styles)
            result.sheets.append(title)
            trimmed = _trim_grid(rows)
            if not trimmed:
                result.warnings.append("工作表「{0}」是空的，已跳过".format(title))
                continue
            result.tables += 1
            blocks.append("工作表：{0}".format(title))
            blocks.append("表格 {0}（{1} 行 × {2} 列）：".format(
                result.tables, len(trimmed), max(len(row) for row in trimmed)))
            blocks.extend(_rows_to_markdown(trimmed))
            blocks.append("")
    result.text = "\n".join(blocks).strip()
    if not result.sheets:
        result.warnings.append("这个 .xlsx 里没有能识别的工作表")
    return result


def _xlsx_shared_strings(zf: ZipFile, names: set[str]) -> list[str]:
    if "xl/sharedStrings.xml" not in names:
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    strings = []
    for si in root.findall(S + "si"):
        pieces = [t.text or "" for t in si.iter(S + "t")]
        strings.append("".join(pieces))
    return strings


def _xlsx_date_styles(zf: ZipFile, names: set[str]) -> set[int]:
    """返回"用了日期格式"的 cellXfs 下标集合。"""
    if "xl/styles.xml" not in names:
        return set()
    root = ET.fromstring(zf.read("xl/styles.xml"))
    date_ids = set(_BUILTIN_DATE_FORMATS)
    for fmt in root.iter(S + "numFmt"):
        code = str(fmt.get("formatCode") or "")
        if re.search(r"[yYmMdDhHsS]", code) and not re.search(r"[#0.]", re.sub(r"[yYmMdDhHsS]", "", code)):
            try:
                date_ids.add(int(fmt.get("numFmtId") or -1))
            except ValueError:
                pass
        elif re.match(r"^\s*(yyyy|yy|m/d|d/m)", code):
            try:
                date_ids.add(int(fmt.get("numFmtId") or -1))
            except ValueError:
                pass
    marked: set[int] = set()
    cell_xfs = root.find(S + "cellXfs")
    if cell_xfs is None:
        return marked
    for index, xf in enumerate(cell_xfs.findall(S + "xf")):
        try:
            if int(xf.get("numFmtId") or 0) in date_ids:
                marked.add(index)
        except ValueError:
            continue
    return marked


def _xlsx_sheet_list(zf: ZipFile, names: set[str]) -> list[tuple[str, str]]:
    rels = {}
    if "xl/_rels/workbook.xml.rels" in names:
        rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        for rel in rel_root.findall(PKG_REL + "Relationship"):
            target = str(rel.get("Target") or "")
            if target.startswith("/"):
                target = target.lstrip("/")
            elif not target.startswith("xl/"):
                target = "xl/" + target
            rels[str(rel.get("Id"))] = target
    if "xl/workbook.xml" not in names:
        # 没有 workbook.xml 就按文件名猜
        return [(n.rsplit("/", 1)[-1].replace(".xml", ""), n)
                for n in sorted(names) if n.startswith("xl/worksheets/sheet")]
    root = ET.fromstring(zf.read("xl/workbook.xml"))
    sheets = []
    for sheet in root.iter(S + "sheet"):
        title = str(sheet.get("name") or "Sheet")
        rid = sheet.get(R + "id") or ""
        target = rels.get(rid) or ""
        if not target:
            target = "xl/worksheets/sheet{0}.xml".format(len(sheets) + 1)
        sheets.append((title, target))
    return sheets


def _xlsx_rows(blob: bytes, shared: list[str], date_styles: set[int]) -> list[list[str]]:
    root = ET.fromstring(blob)
    grid: list[list[str]] = []
    for row in root.iter(S + "row"):
        cells: dict[int, str] = {}
        fallback = 0
        for cell in row.findall(S + "c"):
            index = _column_index(cell.get("r")) if cell.get("r") else fallback
            fallback = index + 1
            cells[index] = _xlsx_cell_value(cell, shared, date_styles)
        if cells:
            width = max(cells) + 1
            grid.append([cells.get(i, "") for i in range(width)])
        else:
            grid.append([])
    return grid


def _column_index(ref: str | None) -> int:
    """A1 / AB12 → 0 基列号。"""
    if not ref:
        return 0
    letters = "".join(ch for ch in str(ref) if ch.isalpha())
    index = 0
    for ch in letters.upper():
        index = index * 26 + (ord(ch) - 64)
    return max(0, index - 1)


def _xlsx_cell_value(cell: ET.Element, shared: list[str], date_styles: set[int]) -> str:
    kind = cell.get("t") or "n"
    if kind == "inlineStr":
        node = cell.find(S + "is")
        if node is None:
            return ""
        return "".join(t.text or "" for t in node.iter(S + "t")).strip()
    node = cell.find(S + "v")
    raw = (node.text or "").strip() if node is not None else ""
    if not raw:
        return ""
    if kind == "s":
        try:
            return shared[int(raw)].strip()
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "是" if raw == "1" else "否"
    if kind in ("str", "e"):
        return raw
    if kind == "d":
        return raw[:10]
    # 数字：可能是日期序列号，也可能是节次/周次这种整数
    try:
        style = int(cell.get("s") or 0)
    except ValueError:
        style = 0
    if style in date_styles:
        series = _excel_serial_to_date(raw)
        if series is not None:
            return series
    if _NUMBER_RE.fullmatch(raw):
        number = float(raw)
        if number.is_integer():
            return str(int(number))
        return ("%.4f" % number).rstrip("0").rstrip(".")
    return raw


def _excel_serial_to_date(raw: str) -> str | None:
    try:
        series = int(float(raw))
    except (TypeError, ValueError):
        return None
    if series <= 0 or series > 80000:
        return None
    epoch = date(1899, 12, 30)          # Excel 的"第 1 天"是 1900-01-01，含 1900 闰年 bug
    return (epoch + timedelta(days=series)).isoformat()


# ----------------------------------------------------------------------
# CSV / TSV / 纯文本
# ----------------------------------------------------------------------

def _extract_plain(path: Path) -> Extracted:
    result = Extracted(kind=KIND_LABELS.get(path.suffix.lower(), "文本"))
    raw = path.read_bytes()
    text = ""
    for encoding in ("utf-8-sig", "gb18030", "utf-16", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    if not text:
        raise ExtractError("这个文件的编码认不出来")
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else _sniff_delimiter(text)
        rows = []
        try:
            for row in csv.reader(io.StringIO(text), delimiter=delimiter):
                rows.append([cell.strip() for cell in row])
        except csv.Error as exc:
            raise ExtractError("CSV 解析失败：{0}".format(exc))
        rows = _trim_grid(rows)
        if rows:
            result.tables = 1
            result.text = "\n".join(_rows_to_markdown(rows))
            return result
    result.text = text.strip()
    return result


def _sniff_delimiter(text: str) -> str:
    head = "\n".join(text.splitlines()[:5])
    for candidate in (",", "\t", ";", "|"):
        if head.count(candidate) >= 2:
            return candidate
    return ","


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------

def _rows_to_markdown(rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    width = max(len(row) for row in rows)
    padded = [list(row) + [""] * (width - len(row)) for row in rows]
    clean = [[cell.replace("|", "／").replace("\n", " ").strip() for cell in row] for row in padded]
    lines = ["| " + " | ".join(clean[0]) + " |"]
    lines.append("|" + "|".join([" --- "] * width) + "|")
    for row in clean[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def _trim_grid(rows: list[list[str]]) -> list[list[str]]:
    """去掉整行/整列都空的边角，别把一堆空单元格喂给模型。"""
    filled = [row for row in rows if any(cell.strip() for cell in row)]
    if not filled:
        return []
    width = max(len(row) for row in filled)
    padded = [list(row) + [""] * (width - len(row)) for row in filled]
    last = max((i for row in padded for i, cell in enumerate(row) if cell.strip()), default=-1)
    return [row[:last + 1] for row in padded]
