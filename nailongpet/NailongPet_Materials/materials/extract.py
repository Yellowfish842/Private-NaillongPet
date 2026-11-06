"""Text extraction for the materials library.

Only the standard library is required for ``.txt`` / ``.md`` / ``.py`` /
``.json`` / ``.csv``.  PDF, DOCX and PPTX are optional: when their library is
missing or extraction fails, the file is still kept and openable, but the
sidecar text is empty and an error message is recorded.
"""
from __future__ import annotations

import re
from pathlib import Path

TEXT_SUFFIXES = {
    ".txt",
    ".md",
    ".markdown",
    ".py",
    ".json",
    ".csv",
    ".log",
    ".html",
    ".htm",
}

# Extensions shown in the file dialog.
DIALOG_FILTER = (
    "资料文件 (*.md *.txt *.pdf *.docx *.pptx *.py *.json *.csv);;"
    "所有文件 (*.*)"
)


def kind_for_suffix(suffix: str) -> str:
    suffix = suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in {".ppt", ".pptx"}:
        return "slides"
    if suffix in {".doc", ".docx"}:
        return "note"
    if suffix in TEXT_SUFFIXES:
        return "note"
    return "note"


def _read_plain(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _extract_pdf(path: Path) -> tuple[str, str]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", "未安装 pypdf，无法解析 PDF"

    try:
        reader = PdfReader(str(path))
        pages: list[str] = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
        text = "\n\n".join(pages).strip()
        if not text:
            return "", "PDF 没有可提取文本（可能是扫描版）"
        return text, ""
    except Exception as exc:  # noqa: BLE001 - contract says never raise to UI
        return "", f"PDF 解析失败：{exc}"


def _extract_docx(path: Path) -> tuple[str, str]:
    try:
        from docx import Document
    except ImportError:
        return "", "未安装 python-docx，无法解析 DOCX"

    try:
        document = Document(str(path))
        parts = [p.text for p in document.paragraphs if p.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        text = "\n".join(parts).strip()
        if not text:
            return "", "DOCX 中没有可提取文本"
        return text, ""
    except Exception as exc:  # noqa: BLE001
        return "", f"DOCX 解析失败：{exc}"


def _extract_pptx(path: Path) -> tuple[str, str]:
    try:
        from pptx import Presentation
    except ImportError:
        return "", "未安装 python-pptx，无法解析 PPTX"

    try:
        presentation = Presentation(str(path))
        parts: list[str] = []
        for slide_no, slide in enumerate(presentation.slides, 1):
            slide_parts: list[str] = []
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    value = shape.text.strip()
                    if value:
                        slide_parts.append(value)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                        if cells:
                            slide_parts.append(" | ".join(cells))
            if slide_parts:
                parts.append(f"[第 {slide_no} 页]\n" + "\n".join(slide_parts))
        text = "\n\n".join(parts).strip()
        if not text:
            return "", "PPTX 中没有可提取文本"
        return text, ""
    except Exception as exc:  # noqa: BLE001
        return "", f"PPTX 解析失败：{exc}"


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(path: str | Path) -> tuple[str, str]:
    """Return ``(text, error)`` and never raise.

    ``error`` is an empty string on success.  A link is treated as a
    title-only material because there is no local body to read.
    """
    if isinstance(path, str) and re.match(r"^https?://", path, re.I):
        return "", ""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix in {".doc", ".ppt"}:
        return "", f"旧版 {suffix} 暂不支持，请另存为 {suffix}x"
    if suffix not in TEXT_SUFFIXES and suffix not in {".pdf", ".docx", ".pptx"}:
        return "", f"暂不支持 {suffix or '无扩展名'} 格式，仅索引标题"

    try:
        if suffix in TEXT_SUFFIXES:
            text, error = _read_plain(path), ""
        elif suffix == ".pdf":
            text, error = _extract_pdf(path)
        elif suffix == ".docx":
            text, error = _extract_docx(path)
        elif suffix == ".pptx":
            text, error = _extract_pptx(path)
        else:  # pragma: no cover - kept for completeness
            text, error = "", f"暂不支持 {suffix} 格式"
    except FileNotFoundError:
        return "", "文件不存在"
    except OSError as exc:
        return "", f"读取文件失败：{exc}"
    except Exception as exc:  # noqa: BLE001 - never raise to the UI
        return "", f"解析失败：{exc}"

    text = clean_text(text)
    if error and not text:
        return "", error
    return text, error
