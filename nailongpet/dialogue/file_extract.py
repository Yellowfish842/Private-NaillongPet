"""附件文件文本提取：把常见文档转成纯文本发给模型。

支持（按扩展名）：
    文本类  .md .markdown .txt .log .csv .json .xml .yml .yaml
            .py .js .ts .jsx .tsx .java .c .h .cpp .hpp .cs .go .rs
            .rb .php .sh .sql .html .css .ipynb(抽取代码与输出)
    文档类  .docx .pptx .xlsx   （zip+XML 解析，零依赖）
            .pdf                （pypdf 逐页抽取；无 pypdf 时流解析兜底；
                                 扫描页用 macOS 系统 Vision 识别图片文字）
            .rtf .doc .odt .pages 等  （macOS textutil 兜底）

对外：
    describe_file(path) -> {"name","kind","size","path","icon"}
    extract_text(path)  -> (text | None, note)
        text 为 None 表示无法提取；note 是给人看的补充说明。
"""
import html as _html
import re
import sys
import zipfile
from pathlib import Path

# 提取给模型的单文件字符上限（防止撑爆上下文）
MAX_FILE_CHARS = 24000
# xlsx 最多解析的行数 / pdf 最多尝试解压的流大小
MAX_SHEET_ROWS = 300
MAX_STREAM_BYTES = 8 * 1024 * 1024
# pdf 扫描页 OCR：页文本少于此字数且含内嵌大图 → 走图片文字识别；
# 小于此字节数的内嵌图视为图标/线条不 OCR；单次提取最多 OCR 页数
MIN_PAGE_TEXT_FOR_OCR = 200
MIN_OCR_IMAGE_BYTES = 8 * 1024
MAX_OCR_PAGES = 12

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


_VISION_STATE = {"probed": False, "ok": False, "classes": None}


def _vision_available():
    """探测 macOS 系统 Vision（Live Text）能否用，只探测一次。

    不需要额外装 pyobjc-framework-Vision：用 objc.loadBundle 动态加载
    系统自带的 Vision.framework。任何缺环（非 macOS、无 pyobjc、无框架）
    都只是判定不可用，绝不抛异常。
    """
    st = _VISION_STATE
    if st["probed"]:
        return st["ok"]
    st["probed"] = True
    if sys.platform != "darwin":
        return False
    try:
        import objc
        import Quartz      # noqa: F401  解码图片用（CGImageSource）
        import Foundation  # noqa: F401
        ns = {}
        try:
            # scan_classes=True 才会把 VN* 类注入命名空间（False 只加载
            # 不导出）；默认值变动的 DeprecationWarning 无害
            objc.loadBundle("Vision", ns, scan_classes=True,
                            bundle_path="/System/Library/Frameworks/"
                                        "Vision.framework")
        except TypeError:      # 老 pyobjc 没有 scan_classes 参数
            objc.loadBundle("Vision", ns,
                            bundle_path="/System/Library/Frameworks/"
                                        "Vision.framework")
        req_cls = ns.get("VNRecognizeTextRequest")
        handler_cls = ns.get("VNImageRequestHandler")
        if req_cls is None or handler_cls is None:
            # 类没注入时退而求其次：框架已 dlopen，直接从运行时取类
            import Foundation
            req_cls = Foundation.NSClassFromString_("VNRecognizeTextRequest")
            handler_cls = Foundation.NSClassFromString_(
                "VNImageRequestHandler")
        if req_cls is None or handler_cls is None:
            raise ImportError("Vision 类不可用")
        st["classes"] = (req_cls, handler_cls)
        st["ok"] = True
    except Exception:
        st["ok"] = False
    return st["ok"]


def _vision_ocr(img_bytes):
    """JPEG/PNG 字节 → 系统 Vision 认字结果。任何失败返回 None。"""
    try:
        import Foundation
        import Quartz
        req_cls, handler_cls = _VISION_STATE["classes"]
        nsdata = Foundation.NSData.dataWithBytes_length_(img_bytes,
                                                         len(img_bytes))
        src = Quartz.CGImageSourceCreateWithData(nsdata, None)
        if src is None:
            return None
        cg = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
        if cg is None:
            return None
        req = req_cls.alloc().init()
        req.setRecognitionLevel_(1)          # Accurate：准确率优先
        try:
            req.setRecognitionLanguages_(["zh-Hans", "en-US"])
            req.setUsesLanguageCorrection_(True)
        except Exception:
            pass                             # 语言包缺失就用系统默认
        handler = handler_cls.alloc().initWithCGImage_options_(cg, None)
        handler.performRequests_error_([req], None)
        lines = []
        for obs in (req.results() or []):
            cands = obs.topCandidates_(1)
            if cands and len(cands):
                lines.append(str(cands[0].string()))
        return "\n".join(lines).strip() or None
    except Exception:
        return None


def _ocr_pdf_page(page):
    """扫描页补正文：把页面内嵌大图（JPEG/PNG）交给系统 Vision 认字。

    返回识别文本；页面没有合适图片、平台不支持、任何异常 → None。
    """
    if not _vision_available():
        return None
    try:
        images = list(page.images)
    except Exception:
        return None
    texts = []
    for img in images:
        try:
            data = img.data
        except Exception:
            continue
        if not data or len(data) < MIN_OCR_IMAGE_BYTES:
            continue      # 图标/线条/色块，不是正文扫描图
        # Vision 直接吃 JPEG/PNG；原始位流等格式没有零依赖的编码手段
        if data[:3] != b"\xff\xd8\xff" and not data.startswith(b"\x89PNG"):
            continue
        got = _vision_ocr(data)
        if got:
            texts.append(got)
    return "\n".join(texts).strip() or None


def _extract_pdf_pypdf(reader):
    """pypdf 分支：逐页独立容错 + 扫描页 Vision OCR + 超量提前停。

    旧版整段一个 try，第 N 页坏会把已抽好的前 N-1 页全部扔掉再降级
    正则兜底（KNOWN_ISSUES #34）；这里坏一页只跳一页。
    """
    pages_out = []
    failed = 0
    ocr_pages = 0
    ocr_tried = 0
    total = 0
    stopped_early = False
    try:
        page_count = len(reader.pages)
    except Exception:
        page_count = 0
    for index, page in enumerate(reader.pages, 1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            failed += 1
            text = ""
        # 只有页眉/页码的扫描页：文字层薄，正文全在图片里 → OCR 补。
        # 按「尝试次数」封顶（MAX_OCR_PAGES）：整本几百页的纯图 PDF
        # 逐页喂 Vision 会把发送前的等待拉到分钟级。
        if len(text) < MIN_PAGE_TEXT_FOR_OCR and ocr_tried < MAX_OCR_PAGES:
            ocr_tried += 1
            ocr = _ocr_pdf_page(page)
            if ocr:
                text = (text + "\n" + ocr).strip()
                ocr_pages += 1
        if text:
            pages_out.append("[第 %d 页]\n%s" % (index, text))
            total += len(text)
        if total >= MAX_FILE_CHARS:
            stopped_early = True
            break
    text = "\n\n".join(pages_out).strip()
    if not text:
        if _vision_available():
            return None, "PDF 无可提取文本（图片也认不出字，可能是纯图形）"
        return None, "PDF 无可提取文本（可能是扫描件，需 OCR）"
    note = "共读取 %d/%d 页" % (len(pages_out), page_count)
    if ocr_pages:
        note += "；其中 %d 页为图片文字识别（公式/图形可能不准）" % ocr_pages
    if failed:
        note += "；%d 页解析失败已跳过" % failed
    if stopped_early:
        note += "；内容过长，仅提取前部分页"
    return _clip(text, note)


def _extract_pdf(path):
    """优先逐页读取 PDF 文本；无 pypdf 时使用轻量流解析兜底。

    扫描页（正文是图片、只有页眉/页码带文字层）用 macOS 系统自带的
    Vision 文字识别补齐正文（KNOWN_ISSUES #34：此前「只读得到标题」）。
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        PdfReader = None

    if PdfReader is not None:
        reader = None
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                return None, "PDF 已加密，暂时无法读取"
        except Exception:
            reader = None
        if reader is not None:
            return _extract_pdf_pypdf(reader)

    # Compatibility fallback for environments without pypdf.
    import zlib
    raw = Path(path).read_bytes()
    pieces = []
    got_chars = 0
    hex_cid_seen = False
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
        data = m.group(1)
        try:
            data = zlib.decompress(data)
        except zlib.error:
            pass          # 未压缩流按原文继续解析（旧版直接跳过会漏字）
        if len(data) > MAX_STREAM_BYTES:
            continue
        if not hex_cid_seen and b"Tj" in data and \
                re.search(rb"<[0-9A-Fa-f]{4,}>\s*Tj", data):
            hex_cid_seen = True
        # 文本操作符只会出现在 BT..ET 文本块里；位图/字体流里随机撞出
        # 的 "Tj" 字节此前会被当文本硬解——扫描件兜底能卡死几十秒，还
        # 抠出一堆乱码（KNOWN_ISSUES #34）
        if b"BT" not in data:
            continue
        content = data.decode("latin-1", errors="ignore")
        # TJ 数组用线性匹配；旧写法 (?:[^\[\]]|\\.)* 两分支交叠，在不
        # 命中的长串上灾难性回溯（一个图像流能吃掉一分钟）
        for tm in re.finditer(r"\[([^\[\]]*)\]\s*TJ|\(((?:\\.|[^\\()])*)\)\s*Tj",
                              content):
            if tm.group(1) is not None:
                parts = re.findall(r"\(((?:\\.|[^\\()])*)\)", tm.group(1))
                chunk = "".join(_pdf_unescape(p) for p in parts)
            else:
                chunk = _pdf_unescape(tm.group(2))
            pieces.append(chunk)
            got_chars += len(chunk)
        if got_chars > MAX_FILE_CHARS:
            break
    text = "".join(pieces).strip()
    if not text:
        if hex_cid_seen:
            return None, "PDF 正文用 CID 字体编码，需安装 pypdf 才能读取"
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
