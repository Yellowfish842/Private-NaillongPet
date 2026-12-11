import hashlib
import html as _html
import re
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path

MAX_FILE_CHARS = 48000
EXTRACT_HARD_CAP = 400000
CHUNK_CHARS = 6000
MAX_SHEET_ROWS = 300
MAX_STREAM_BYTES = 8 * 1024 * 1024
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
TEXTUTIL_EXTS = {".rtf", ".doc", ".odt", ".pages", ".ppt", ".xls"}
SUPPORTED_EXTS = TEXT_EXTS | OFFICE_EXTS | {".pdf"} | TEXTUTIL_EXTS

_FILE_ICONS = {
    "docx": "📄", "doc": "📄", "rtf": "📄", "odt": "📄", "pages": "📄",
    "pptx": "📊", "ppt": "📊", "key": "📊",
    "xlsx": "📈", "xls": "📈", "csv": "📈", "numbers": "📈",
    "pdf": "📕", "md": "📝", "markdown": "📝",
    "py": "💻", "js": "💻", "ts": "💻", "java": "💻", "c": "💻",
    "cpp": "💻", "go": "💻", "rs": "💻", "sh": "💻", "sql": "💻",
    "json": "🧾", "xml": "🧾", "yml": "🧾", "yaml": "🧾",
    "html": "🌐", "css": "🎨", "txt": "📃", "log": "📃",
    "mp4": "🎬", "mov": "🎬", "avi": "🎬", "mkv": "🎬", "webm": "🎬",
    "flv": "🎬", "wmv": "🎬", "m4v": "🎬", "mpg": "🎬", "mpeg": "🎬",
    "3gp": "🎬",
    "mp3": "🎵", "wav": "🎵", "m4a": "🎵", "aac": "🎵", "flac": "🎵",
    "ogg": "🎵", "opus": "🎵", "wma": "🎵", "amr": "🎵", "aiff": "🎵",
}


def describe_file(path):
    p = Path(path)
    kind = p.suffix.lower().lstrip(".")
    if p.is_dir():
        try:
            n = sum(1 for _ in p.iterdir())
        except OSError:
            n = 0
        return {
            "name": p.name or str(p),
            "kind": "folder",
            "size": "%d 项" % n,
            "path": str(p),
            "icon": "📁",
        }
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


_CLIP_LIMIT = [MAX_FILE_CHARS]


class _clip_to:

    def __init__(self, limit):
        self.limit = limit

    def __enter__(self):
        _CLIP_LIMIT[0] = self.limit
        return self

    def __exit__(self, *exc):
        _CLIP_LIMIT[0] = MAX_FILE_CHARS
        return False


def _clip(text, note):
    if text is None:
        return None, note
    limit = _CLIP_LIMIT[0]
    if len(text) > limit:
        return text[:limit], note + "（内容过长，已截断）"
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
    if not isinstance(data, dict):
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
    return _clip("\n\n".join(parts), "")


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
            objc.loadBundle("Vision", ns, scan_classes=True,
                            bundle_path="/System/Library/Frameworks/"
                                        "Vision.framework")
        except TypeError:
            objc.loadBundle("Vision", ns,
                            bundle_path="/System/Library/Frameworks/"
                                        "Vision.framework")
        req_cls = ns.get("VNRecognizeTextRequest")
        handler_cls = ns.get("VNImageRequestHandler")
        if req_cls is None or handler_cls is None:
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
        req.setRecognitionLevel_(1)
        try:
            req.setRecognitionLanguages_(["zh-Hans", "en-US"])
            req.setUsesLanguageCorrection_(True)
        except Exception:
            pass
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
            continue
        if data[:3] != b"\xff\xd8\xff" and not data.startswith(b"\x89PNG"):
            continue
        got = _vision_ocr(data)
        if got:
            texts.append(got)
    return "\n".join(texts).strip() or None


def _extract_pdf_pypdf(reader):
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
        if len(text) < MIN_PAGE_TEXT_FOR_OCR and ocr_tried < MAX_OCR_PAGES:
            ocr_tried += 1
            ocr = _ocr_pdf_page(page)
            if ocr:
                text = (text + "\n" + ocr).strip()
                ocr_pages += 1
        if text:
            pages_out.append("[第 %d 页]\n%s" % (index, text))
            total += len(text)
        if total >= EXTRACT_HARD_CAP:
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
        note += "；已达全文提取硬上限，仅提取前部分页"
    return _clip(text, note)


def _extract_pdf(path):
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
            pass
        if len(data) > MAX_STREAM_BYTES:
            continue
        if not hex_cid_seen and b"Tj" in data and \
                re.search(rb"<[0-9A-Fa-f]{4,}>\s*Tj", data):
            hex_cid_seen = True
        if b"BT" not in data:
            continue
        content = data.decode("latin-1", errors="ignore")
        for tm in re.finditer(r"\[([^\[\]]*)\]\s*TJ|\(((?:\\.|[^\\()])*)\)\s*Tj",
                              content):
            if tm.group(1) is not None:
                parts = re.findall(r"\(((?:\\.|[^\\()])*)\)", tm.group(1))
                chunk = "".join(_pdf_unescape(p) for p in parts)
            else:
                chunk = _pdf_unescape(tm.group(2))
            pieces.append(chunk)
            got_chars += len(chunk)
        if got_chars > EXTRACT_HARD_CAP:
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
        if text is None:
            return _extract_textutil(p)
        return text, note
    if ext == ".pptx":
        return _extract_pptx(p)
    if ext == ".xlsx":
        return _extract_xlsx(p)
    if ext == ".pdf":
        return _extract_pdf(p)
    if ext in TEXTUTIL_EXTS:
        return _extract_textutil(p)
    return None, "暂不支持该格式"


MAX_TREE_DEPTH = 3
MAX_TREE_ENTRIES = 400
MAX_TREE_CHARS = 10000
_SKIP_DIR_NAMES = {"node_modules", "__pycache__", ".git", ".svn", ".hg",
                   ".venv", "venv", "env", ".idea", ".vscode", "build",
                   "dist", "target", ".next", ".nuxt", ".cache", "logs"}


def _tree_size_text(n):
    if n >= 1024 * 1024:
        return "%.1fM" % (n / 1048576)
    if n >= 1024:
        return "%.0fK" % (n / 1024)
    return "%dB" % n


def extract_dir_tree(path):
    try:
        return _extract_dir_tree(path)
    except OSError as exc:
        return None, "文件夹读取失败：%s" % (exc.strerror or exc)


def _extract_dir_tree(path):
    root = Path(path)
    lines = []
    state = {"entries": 0, "files": 0, "bytes": 0, "truncated": False}

    def walk(d, depth):
        try:
            children = sorted(d.iterdir(),
                              key=lambda x: (not x.is_dir(), x.name.lower()))
        except OSError:
            return
        for child in children:
            if state["entries"] >= MAX_TREE_ENTRIES or state["truncated"]:
                state["truncated"] = True
                return
            state["entries"] += 1
            indent = "  " * depth
            try:
                is_dir = child.is_dir()
            except OSError:
                continue
            if is_dir:
                skipped = (child.name in _SKIP_DIR_NAMES
                           or child.name.startswith("."))
                if skipped or depth >= MAX_TREE_DEPTH:
                    lines.append("%s%s/  (未展开)" % (indent, child.name))
                    continue
                lines.append("%s%s/" % (indent, child.name))
                walk(child, depth + 1)
            else:
                try:
                    size = child.stat().st_size
                except OSError:
                    size = 0
                state["files"] += 1
                state["bytes"] += size
                lines.append("%s%s  (%s)"
                             % (indent, child.name, _tree_size_text(size)))
            if sum(len(l) for l in lines) > MAX_TREE_CHARS:
                state["truncated"] = True

    lines.append("%s/" % (root.name or str(root)))
    walk(root, 1)
    if len(lines) == 1:
        return None, "文件夹是空的（或被系统拒绝访问）"
    text = "\n".join(lines)
    note = "共 %d 个文件（约 %s）；只展开前 %d 层/前 %d 项，说「看某个文件」我用工具读" % (
        state["files"], _tree_size_text(state["bytes"]),
        MAX_TREE_DEPTH, MAX_TREE_ENTRIES)
    if state["truncated"]:
        note += "（结构过大已截断）"
    return text, note


_CACHE_DIR = Path(tempfile.gettempdir()) / "nailongpet_extract_cache"


def _cache_key(p):
    try:
        st = p.stat()
        raw = "%s|%d|%d" % (p.resolve(), st.st_mtime_ns, st.st_size)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()
    except OSError:
        return None


def extract_full_text(path):
    p = Path(path)
    key = _cache_key(p)
    cache_file = None
    if key:
        cache_file = _CACHE_DIR / (key + ".txt")
        try:
            if cache_file.is_file():
                text = cache_file.read_text("utf-8")
                if text:
                    return text, "全文取自缓存"
        except OSError:
            pass
    with _clip_to(EXTRACT_HARD_CAP):
        text, note = _extract_text(p)
    if text and cache_file is not None:
        try:
            _CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(text, "utf-8")
        except OSError:
            pass
    return text, note


_PAGE_MARK = re.compile(r"\[第 (\d+) 页\]")

_CN_EN_TERMS = {
    "黎曼": "riemann", "柯西": "cauchy", "泰勒": "taylor",
    "麦克劳林": "maclaurin", "拉格朗日": "lagrange",
    "洛必达": "l'hopital|hopital|lhopital", "罗必达": "l'hopital|hopital|lhopital",
    "牛顿": "newton", "莱布尼茨": "leibniz", "莱布尼兹": "leibniz",
    "欧拉": "euler", "高斯": "gauss", "傅里叶": "fourier",
    "魏尔斯特拉斯": "weierstrass", "波尔查诺": "bolzano",
    "雅可比": "jacobi", "斯托尔兹": "stolz", "切萨罗": "cesaro",
    "康托尔": "cantor", "康托": "cantor", "戴德金": "dedekind",
    "狄利克雷": "dirichlet", "迪利克莱": "dirichlet",
    "阿贝尔": "abel", "达布": "darboux", "豪斯多夫": "hausdorff",
    "拉普拉斯": "laplace", "阿基米德": "archimedes",
    "贝尔": "baire", "哥德尔": "godel", "罗素": "russell",
    "极限": "limit", "连续": "continuous continuity",
    "导数": "derivative differentiation", "微分": "differential",
    "不定积分": "indefinite integral antiderivative",
    "定积分": "definite integral", "反常积分": "improper integral",
    "广义积分": "improper integral", "可积": "integrable integrability",
    "黎曼和": "riemann sum", "原函数": "antiderivative",
    "中值定理": "mean value theorem", "介值定理": "intermediate value",
    "单调": "monotone monotonic increasing decreasing",
    "有界": "bounded boundedness", "上确界": "supremum least upper bound",
    "下确界": "infimum greatest lower bound", "确界": "supremum infimum",
    "收敛": "converge convergence convergent",
    "发散": "diverge divergent divergence",
    "级数": "series", "幂级数": "power series",
    "泰勒级数": "taylor series", "一致收敛": "uniform convergence uniformly",
    "一致连续": "uniformly continuous uniform continuity",
    "弧长": "arc length length of a curve",
    "曲线": "curve", "面积": "area", "体积": "volume",
    "旋转体": "solid of revolution surface of revolution revolution",
    "侧面积": "surface area surface of revolution lateral",
    "极坐标": "polar coordinates polar",
    "凸函数": "convex function convexity", "凹函数": "concave",
    "周期": "periodic period", "复数": "complex number complex",
    "实数": "real number", "有理数": "rational number",
    "无理数": "irrational number",
    "数列": "sequence sequences", "序列": "sequence sequences",
    "子列": "subsequence", "子序列": "subsequence",
    "完备": "complete completeness", "紧致": "compact compactness",
    "紧集": "compact set compactness",
    "度量": "metric", "拓扑": "topology topological",
    "映射": "mapping function map", "双射": "bijection bijective",
    "单射": "injective injection", "满射": "surjective surjection",
    "可数": "countable countability", "不可数": "uncountable",
    "零测度": "measure zero|content zero|total length",
    "同胚": "homeomorphism homeomorphic",
    "上极限": "limsup limit superior", "下极限": "liminf limit inferior",
    "渐近": "asymptotic asymptotics",
    "展开式": "expansion", "余项": "remainder",
    "判别法": "test criterion", "积分判别": "integral test",
    "比较判别": "comparison test", "比值判别": "ratio test",
    "根值判别": "root test", "莱布尼茨判别": "alternating",
    "交错级数": "alternating series",
    "绝对收敛": "absolutely convergent absolute convergence",
    "条件收敛": "conditionally convergent",
    "解析函数": "analytic function analyticity",
    "闭球": "closed ball", "开球": "open ball ball",
    "定理": "theorem", "引理": "lemma", "推论": "corollary",
    "证明": "proof prove", "定义": "definition define",
    "命题": "proposition", "例子": "example", "例题": "example",
    "习题": "exercise problem", "作业": "homework assignment",
    "考试": "exam", "课程": "course lecture", "讲义": "lecture notes",
    "目录": "contents", "章节": "chapter section",
    "公式": "formula formulas", "性质": "properties property",
    "应用": "applications application",
    "磁场": "magnetic field magnetic", "电场": "electric field",
    "动量": "momentum", "能量": "energy", "波动": "wave waves",
    "光学": "optics optical", "干涉": "interference",
    "衍射": "diffraction", "偏振": "polarization",
}


def _latin_ratio(text):
    stripped = re.sub(r"\s+", "", text[:200000])
    if not stripped:
        return 0.0
    latin = sum(1 for ch in stripped if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    return latin / len(stripped)


def _expand_bilingual(query, terms):
    q = str(query or "")
    added = 0
    for cn, en in _CN_EN_TERMS.items():
        if cn not in q:
            continue
        for phrase in (en.split("|") if "|" in en else [en]):
            phrase = phrase.strip().lower()
            if not phrase:
                continue
            if terms.get(phrase, 0) < 2.0:
                terms[phrase] = 2.0
                added += 1
            if " " in phrase:
                for word in phrase.split():
                    if len(word) >= 4 and terms.get(word, 0) < 1.0:
                        terms[word] = 1.0
                        added += 1
    return added


def _query_terms(query):
    q = _ascii_fold(str(query or "").lower())
    terms = {}
    for tok in re.findall(r"[a-z0-9_+#]{2,}", q):
        terms[tok] = 2.0
    for run in re.findall(r"[\u4e00-\u9fff]+", q):
        if len(run) >= 2:
            terms.setdefault(run, 2.0)
            for i in range(len(run) - 1):
                bg = run[i:i + 2]
                if terms.get(bg, 0) < 1.0:
                    terms[bg] = 1.0
    singles = {ch: 0.25 for ch in re.findall(r"[\u4e00-\u9fff]", q)}
    return terms, singles


def _split_chunks(text):
    parts = re.split(r"\n+(?=\[第 \d+ 页\])", text)
    chunks, cur, cur_pages = [], [], []
    size = 0
    for part in parts:
        if not part.strip():
            continue
        if size and size + len(part) > CHUNK_CHARS:
            chunks.append(("\n\n".join(cur), cur_pages))
            cur, cur_pages, size = [], [], 0
        cur.append(part)
        m = _PAGE_MARK.match(part.strip())
        if m:
            cur_pages.append(int(m.group(1)))
        size += len(part)
    if cur and (size or not chunks):
        chunks.append(("\n\n".join(cur), cur_pages))
    if len(chunks) == 1 and not chunks[0][1] and \
            len(chunks[0][0]) > CHUNK_CHARS * 2:
        flat, blocks = chunks[0][0].split("\n\n"), []
        paragraphs = [flat] if len(flat) == 1 else flat
        cur2 = ""
        for para in paragraphs:
            if len(cur2) and len(cur2) + len(para) > CHUNK_CHARS:
                blocks.append(cur2)
                cur2 = para
            else:
                cur2 = (cur2 + "\n\n" + para) if cur2 else para
        if cur2:
            blocks.append(cur2)
        chunks = [(b, []) for b in blocks]
    out = []
    for txt, pgs in chunks:
        start = 0
        first = True
        while start < len(txt):
            cut = min(len(txt), start + CHUNK_CHARS)
            if cut < len(txt):
                nl = txt.rfind("\n", start + CHUNK_CHARS // 2, cut)
                if nl > start:
                    cut = nl
            out.append((txt[start:cut], pgs if first else []))
            first = False
            start = cut
    return out


def _ascii_fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s)
                   if not unicodedata.combining(c))


def _score_chunk(chunk_text, terms, singles, hit_terms):
    score = 0.0
    low = _ascii_fold(chunk_text.lower())
    for term, weight in terms.items():
        n = low.count(term)
        if n:
            score += weight * min(n, 20)
            hit_terms.update((term, weight))
    if not score:
        for ch, weight in singles.items():
            n = low.count(ch)
            if n:
                score += weight * min(n, 40)
    return score


def select_relevant(text, query, budget=MAX_FILE_CHARS):
    if not text:
        return text, ""
    if len(text) <= budget:
        return text, ""
    chunks = _split_chunks(text)
    terms, singles = _query_terms(query)
    bridge_words = 0
    if query and _latin_ratio(text) > 0.5:
        bridge_words = _expand_bilingual(query, terms)
    if not terms and not singles:
        head = text[:budget]
        return head, ("长文档（%d 字）：未提问，先送了前 %d%% 内容，"
                      "接着问具体问题我会自动检索相关段落"
                      % (len(text), budget * 100 // len(text)))
    hit_terms = set()
    scored = []
    for idx, (chunk, pages) in enumerate(chunks):
        scored.append((idx, _score_chunk(chunk, terms, singles, hit_terms),
                       pages, chunk))
    ranked = sorted(scored, key=lambda it: (-it[1], it[0]))
    head_idx, _head_score, _hp, head_chunk = scored[0]
    head_keep = head_chunk[:max(1200, budget // 8)]
    picked = [(head_idx, head_keep)]
    picked_idx = {head_idx}
    used = len(head_keep)
    for idx, score, _pages, chunk in ranked:
        if score <= 0 or idx in picked_idx or used >= budget:
            continue
        room = budget - used - 80
        if room < 1500:
            continue
        if len(chunk) > room:
            chunk = chunk[:room]
        picked.append((idx, chunk))
        picked_idx.add(idx)
        used += len(chunk) + 80
    filler = []
    if used < budget * 0.8:
        rest = [it for it in scored if it[0] not in picked_idx]
        room = budget - used - 80 * (len(picked) + 1)
        n_fit = max(1, room // (CHUNK_CHARS or 1))
        stride = max(1, len(rest) // n_fit)
        order = rest[::stride]
        filler = []
        for idx, _score, _pages, chunk in order:
            if used >= budget:
                break
            room = budget - used
            picked.append((idx, chunk[:room]))
            filler.append((idx, chunk[:room]))
            picked_idx.add(idx)
            used += min(len(chunk), room)
    picked.sort(key=lambda it: it[0])
    excerpt = "\n……（中间内容略）……\n".join(c for _i, c in picked)
    while len(excerpt) > budget and filler:
        drop = filler.pop()[0]
        picked = [it for it in picked if it[0] != drop]
        excerpt = "\n……（中间内容略）……\n".join(c for _i, c in picked)
    excerpt = excerpt[:budget]
    note = ("长文档（%d 字 / %d 段）：按你的问题挑了最相关的 %d 段发出，"
            "其余部分需要时说「看第 N 页」我再取" %
            (len(text), len(chunks), len(picked)))
    if bridge_words:
        note += "（中文提问已按中英术语桥扩成 %d 个英文词检索）" % bridge_words
    return excerpt, note
