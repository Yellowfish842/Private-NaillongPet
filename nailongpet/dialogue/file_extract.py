"""附件文件文本提取：把常见文档转成纯文本发给模型。

支持（按扩展名）：
    文本类  .md .markdown .txt .log .csv .json .xml .yml .yaml
            .py .js .ts .jsx .tsx .java .c .h .cpp .hpp .cs .go .rs
            .rb .php .sh .sql .html .css .ipynb(抽取代码与输出)
    文档类  .docx .pptx .xlsx   （zip+XML 解析，零依赖）
            .pdf                （解压内容流抽取文本，尽力而为）
            .rtf .doc .odt .pages 等  （macOS textutil 兜底）

对外：
    describe_file(path) -> {"name","kind","size","path","icon"}
    extract_text(path)  -> (text | None, note)
        text 为 None 表示无法提取；note 是给人看的补充说明。
"""
import html as _html
import re
import zipfile
from pathlib import Path

# 提取给模型的单文件字符上限（防止撑爆上下文）
MAX_FILE_CHARS = 24000
# xlsx 最多解析的行数 / pdf 最多尝试解压的流大小
MAX_SHEET_ROWS = 300
MAX_STREAM_BYTES = 8 * 1024 * 1024

TEXT_EXTS = {
    ".md", ".markdown", ".txt", ".log", ".csv", ".json", ".xml",
    ".yml", ".yaml", ".py", ".js", ".ts", ".jsx", ".tsx", ".java",
    ".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php",
    ".sh", ".sql", ".html", ".css", ".ipynb",
}
OFFICE_EXTS = {".docx", ".pptx", ".xlsx"}
SUPPORTED_EXTS = TEXT_EXTS | OFFICE_EXTS | {".pdf", ".rtf", ".doc", ".odt"}

_FILE_ICONS = {
    "docx": "📄", "doc": "📄", "rtf": "📄", "odt": "📄", "pages": "📄",
    "pptx": "📊", "ppt": "📊", "key": "📊",
    "xlsx": "📈", "xls": "📈", "csv": "📈", "numbers": "📈",
    "pdf": "📕", "md": "📝", "markdown": "📝",
    "py": "💻", "js": "💻", "ts": "💻", "java": "💻", "c": "💻",
    "cpp": "💻", "go": "💻", "rs": "💻", "sh": "💻", "sql": "💻",
    "json": "🧾", "xml": "🧾", "yml": "🧾", "yaml": "🧾",
    "html": "🌐", "css": "🎨", "txt": "📃", "log": "📃",
}


def describe_file(path):
    """生成界面文件卡片需要的元信息。"""
    p = Path(path)
    kind = p.suffix.lower().lstrip(".")
    try:
        size = p.stat().st_size
        if size >= 1024 * 1024:
            size_text = "%.1f MB" % (size / 1024 / 1024)
        elif size >= 1024:
            size_text = "%.1f KB" % (size / 1024)
        else:
            size_text = "%d B" % size
    except OSError:
        size_text = ""
    return {
        "name": p.name,
        "kind": kind or "file",
        "size": size_text,
        "path": str(p),
        "icon": _FILE_ICONS.get(kind, "📄"),
    }


def _clip(text, note):
    if text is None:
        return None, note
    if len(text) > MAX_FILE_CHARS:
        return text[:MAX_FILE_CHARS], note + "（内容过长，已截断）"
    return text, note


def _read_text_file(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8", "utf-16", "gb18030"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_ipynb(path):
    try:
        data = __import__("json").loads(_read_text_file(path))
    except ValueError:
        return None, "无法解析的 ipynb"
    if not isinstance(data, dict):     # 合法 JSON 但不是笔记本结构
        return None, "无法解析的 ipynb"
    parts = []
    for cell in data.get("cells", []):
        src = "".join(cell.get("source", []))
        if cell.get("cell_type") == "code":
            parts.append("```python\n%s\n```" % src)
            for out in cell.get("outputs", []):
                text = out.get("text")
                if isinstance(text, list):
                    parts.append("输出：\n" + "".join(text))
        elif src:
            parts.append(src)
    # 必须过 _clip：笔记本 output 动辄几百 KB，不截断会撑爆上下文
    # （KNOWN_ISSUES #30，2026-12-03 审计）
    return _clip("\n\n".join(parts), "")


def _xml_text(xml):
    return _html.unescape(re.sub(r"<[^>]+>", "", xml or ""))


def _extract_docx(path):
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml")[:MAX_STREAM_BYTES].decode(
                "utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError, OSError):
        return None, "无法读取 docx 内容"
    paras = []
    for pm in re.finditer(r"<w:p[ >].*?</w:p>", xml, re.S):
        runs = re.findall(r"<w:t[^>]*>(.*?)</w:t>", pm.group(0), re.S)
        line = _html.unescape("".join(runs))
        paras.append(line)
    text = "\n".join(paras).strip()
    if not text:
        return None, "docx 中没有可提取的文本"
    return _clip(text, "")


def _extract_pptx(path):
    try:
        with zipfile.ZipFile(path) as zf:
            names = sorted(
                (n for n in zf.namelist()
                 if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                key=lambda n: int(re.search(r"\d+", n).group()))
            slides = []
            for n in names:
                xml = zf.read(n)[:MAX_STREAM_BYTES].decode(
                    "utf-8", errors="replace")
                runs = re.findall(r"<a:t>(.*?)</a:t>", xml, re.S)
                if runs:
                    slides.append(_html.unescape("\n".join(runs)))
    except (zipfile.BadZipFile, OSError):
        return None, "无法读取 pptx 内容"
    text = "\n\n".join(slides).strip()
    if not text:
        return None, "pptx 中没有可提取的文本"
    return _clip(text, "共 %d 页" % len(slides))


def _extract_xlsx(path):
    try:
        with zipfile.ZipFile(path) as zf:
            shared = []
            if "xl/sharedStrings.xml" in zf.namelist():
                sxml = zf.read("xl/sharedStrings.xml")[:MAX_STREAM_BYTES].decode(
                    "utf-8", errors="replace")
                for si in re.finditer(r"<si>(.*?)</si>", sxml, re.S):
                    shared.append(_html.unescape(
                        "".join(re.findall(r"<t[^>]*>(.*?)</t>", si.group(1), re.S))))
            sheet_names = sorted(
                (n for n in zf.namelist()
                 if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                key=lambda n: int(re.search(r"\d+", n).group()))
            sheets = []
            for n in sheet_names[:3]:
                xml = zf.read(n)[:MAX_STREAM_BYTES].decode(
                    "utf-8", errors="replace")
                rows = []
                for rm in re.finditer(r"<row[^>]*>(.*?)</row>", xml, re.S):
                    cells = {}
                    for cm in re.finditer(
                            r'<c r="([A-Z]+)\d+"[^>]*?(?: t="(\w+)")?[^>]*>(.*?)</c>',
                            rm.group(1), re.S):
                        col_letters = re.match(r"[A-Z]+", cm.group(1)).group()
                        col = 0
                        for ch in col_letters:
                            col = col * 26 + (ord(ch) - 64)
                        body = cm.group(3)
                        vm = re.search(r"<v[^>]*>(.*?)</v>", body, re.S)
                        val = vm.group(1) if vm else ""
                        if cm.group(2) == "s" and val != "":
                            idx = int(val)
                            val = shared[idx] if idx < len(shared) else ""
                        elif cm.group(2) == "inlineStr":
                            val = _html.unescape("".join(
                                re.findall(r"<t[^>]*>(.*?)</t>", body, re.S)))
                        cells[col] = str(val)
                    if cells:
                        width = max(cells)
                        rows.append("\t".join(
                            cells.get(i, "") for i in range(1, width + 1)))
                if rows:
                    sheets.append("\n".join(rows[:MAX_SHEET_ROWS]))
    except (zipfile.BadZipFile, ValueError, OSError):
        return None, "无法读取 xlsx 内容"
    text = "\n\n".join(sheets).strip()
    if not text:
        return None, "xlsx 中没有可提取的数据"
    return _clip(text, "仅前 %d 行/前 3 个工作表" % MAX_SHEET_ROWS)


_PDF_STR_ESC = re.compile(r"\\(?:n|r|t|b|f|\(|\)|\\|[0-7]{1,3})")


def _pdf_unescape(s):
    def repl(m):
        t = m.group(0)
        return {"\\n": "\n", "\\r": "\r", "\\t": "\t", "\\b": "",
                "\\f": "", "\\(": "(", "\\)": ")", "\\\\": "\\"}.get(
            t, chr(int(t[1:], 8)) if t.startswith("\\") and t[1:].isdigit() else "")
    return _PDF_STR_ESC.sub(repl, s)


def _extract_pdf(path):
    """优先逐页读取 PDF 文本；无 pypdf 时使用轻量流解析兜底。"""
    try:
        from pypdf import PdfReader
    except ImportError:
        PdfReader = None

    if PdfReader is not None:
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                return None, "PDF 已加密，暂时无法读取"
            pages = []
            for index, page in enumerate(reader.pages, 1):
                page_text = (page.extract_text() or "").strip()
                if page_text:
                    pages.append("[第 %d 页]\n%s" % (index, page_text))
            text = "\n\n".join(pages).strip()
            if not text:
                return None, "PDF 无可提取文本（可能是扫描件）"
            return _clip(text, "共读取 %d 页；扫描件需 OCR" % len(reader.pages))
        except Exception:
            pass

    # Compatibility fallback for environments without pypdf.
    import zlib
    raw = Path(path).read_bytes()
    pieces = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
        data = m.group(1)
        try:
            data = zlib.decompress(data)
        except zlib.error:
            continue
        if len(data) > MAX_STREAM_BYTES:
            continue
        content = data.decode("latin-1", errors="ignore")
        for tm in re.finditer(r"\[((?:[^\[\]]|\\.)*)\]\s*TJ|\(((?:\\.|[^\\()])*)\)\s*Tj",
                              content):
            if tm.group(1) is not None:
                parts = re.findall(r"\(((?:\\.|[^\\()])*)\)", tm.group(1))
                pieces.append("".join(_pdf_unescape(p) for p in parts))
            else:
                pieces.append(_pdf_unescape(tm.group(2)))
    text = "".join(pieces).strip()
    if not text:
        return None, "PDF 无文本层（可能是扫描件）或格式较特殊"
    return _clip(text, "PDF 文本为尽力抽取，公式/排版可能不完整")


def _extract_textutil(path):
    import shutil
    import subprocess
    exe = shutil.which("textutil")
    if not exe:
        return None, "暂不支持该格式"
    try:
        out = subprocess.run(
            [exe, "-convert", "txt", "-stdout", str(path)],
            capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None, "文件转换失败"
    text = out.stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return None, "文件中没有可提取的文本"
    return _clip(text, "")


def extract_text(path):
    """提取文件文本。返回 (text|None, note)。

    契约：任何失败都走 (None, 人话说明)，绝不抛异常——本函数在
    send() 的 Qt 槽里被调用，异常逃逸会 qFatal abort 整个进程
    （KNOWN_ISSUES #29：拖入后发送前文件被删除/移动，read_bytes
    抛 OSError 直接带走桌宠）。
    """
    try:
        return _extract_text(path)
    except OSError as exc:
        return None, "文件读取失败：%s" % (exc.strerror or exc)


def _extract_text(path):
    p = Path(path)
    ext = p.suffix.lower()
    if ext in TEXT_EXTS:
        if ext == ".ipynb":
            return _extract_ipynb(p)
        return _clip(_read_text_file(p), "")
    if ext == ".docx":
        text, note = _extract_docx(p)
        if text is None:      # 兜底交给 macOS textutil
            return _extract_textutil(p)
        return text, note
    if ext == ".pptx":
        return _extract_pptx(p)
    if ext == ".xlsx":
        return _extract_xlsx(p)
    if ext == ".pdf":
        return _extract_pdf(p)
    if ext in (".rtf", ".doc", ".odt"):
        return _extract_textutil(p)
    return None, "暂不支持该格式"
