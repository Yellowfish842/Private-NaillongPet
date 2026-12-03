"""附件文件导入、文件卡片、新建聊天、会话接续的回归测试。

运行：
    QT_QPA_PLATFORM=offscreen python -m unittest \
        nailongpet.dialogue.tests.test_attachments_sessions -v
"""
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtGui import QColor, QPixmap, QTextCursor
from PyQt5.QtWidgets import QApplication

from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue.chat_window import ChatWindow, _archive_session
from nailongpet.dialogue.file_extract import describe_file, extract_text


def _wait(app, ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec_()


def _run_js(view, code):
    out = {}
    loop = QEventLoop()

    def done(value):
        out["value"] = value
        loop.quit()

    view.page().runJavaScript(code, done)
    QTimer.singleShot(5000, loop.quit)
    loop.exec_()
    return out.get("value")


def _make_docx(path, text):
    xml = ('<?xml version="1.0"?><w:document xmlns:w="x"><w:body>'
           + "".join("<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % line
                     for line in text.split("\n"))
           + "</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return path


class FileExtractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())

    def test_docx(self):
        p = _make_docx(self.tmp / "lab.docx", "第一段\n第二段 & 更多")
        text, note = extract_text(p)
        self.assertIn("第一段", text)
        self.assertIn("第二段 & 更多", text)
        self.assertEqual(note, "")

    def test_md_and_unknown(self):
        p = self.tmp / "a.md"
        p.write_text("# 标题", encoding="utf-8")
        self.assertEqual(extract_text(p)[0], "# 标题")
        bad = self.tmp / "x.bin"
        bad.write_bytes(b"\x00\x01")
        self.assertIsNone(extract_text(bad)[0])

    def test_clip_long(self):
        from nailongpet.dialogue import file_extract as fe
        p = self.tmp / "big.txt"
        p.write_text("字" * (fe.MAX_FILE_CHARS + 100), encoding="utf-8")
        text, note = extract_text(p)
        self.assertEqual(len(text), fe.MAX_FILE_CHARS)
        self.assertIn("截断", note)

    def test_pdf_extracts_text_by_page(self):
        pdf = self.tmp / "sample.pdf"
        pdf.write_bytes(b"%PDF-test")

        class Page:
            def __init__(self, text):
                self.text = text

            def extract_text(self):
                return self.text

        class Reader:
            is_encrypted = False
            pages = [Page("第一页内容"), Page("第二页内容")]

            def __init__(self, _path):
                pass

        fake_pypdf = types.SimpleNamespace(PdfReader=Reader)
        with patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            text, note = extract_text(pdf)
        self.assertIn("[第 1 页]", text)
        self.assertIn("第一页内容", text)
        self.assertIn("[第 2 页]", text)
        self.assertIn("第二页内容", text)
        # #34 起 note 带上总页数（"共读取 2/2 页"），坏页/OCR 页也如实报
        self.assertIn("共读取 2/2 页", note)

    def test_encrypted_pdf_reports_readable_error(self):
        pdf = self.tmp / "locked.pdf"
        pdf.write_bytes(b"%PDF-test")

        class Reader:
            is_encrypted = True

            def __init__(self, _path):
                pass

        fake_pypdf = types.SimpleNamespace(PdfReader=Reader)
        with patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            text, note = extract_text(pdf)
        self.assertIsNone(text)
        self.assertIn("已加密", note)

    def test_describe_file(self):
        p = _make_docx(self.tmp / "Lab10_Time_Complexity_Analysis.docx",
                       "时间复杂度分析 " * 100)
        meta = describe_file(p)
        self.assertEqual(meta["kind"], "docx")
        self.assertEqual(meta["icon"], "📄")
        self.assertIn("KB", meta["size"])

    def test_missing_file_returns_note_not_raise(self):
        """KNOWN_ISSUES #29：拖入后发送前文件被删/移走，extract_text
        必须走 (None, 说明)——它在 send() 的 Qt 槽里被调用，异常逃逸会
        qFatal abort 整个桌宠进程。"""
        for name in ("ghost.txt", "ghost.md", "ghost.pdf", "ghost.ipynb"):
            text, note = extract_text(self.tmp / name)
            self.assertIsNone(text, name)
            self.assertIn("读取失败", note, name)

    def test_ipynb_top_level_list_is_unparsable(self):
        """合法 JSON 但顶层不是 dict：不能 AttributeError 逃出。"""
        p = self.tmp / "list.ipynb"
        p.write_text("[1, 2, 3]", encoding="utf-8")
        text, note = extract_text(p)
        self.assertIsNone(text)
        self.assertIn("无法解析", note)

    def test_ipynb_long_output_is_clipped(self):
        """KNOWN_ISSUES #30：笔记本 output 很大时必须截到 MAX_FILE_CHARS，
        否则整本几百 KB 灌进上下文。"""
        from nailongpet.dialogue import file_extract as fe
        cell = {"cell_type": "code", "source": ["x" * 1000] * 40,
                "outputs": [{"text": ["o" * 100] * 300}]}
        p = self.tmp / "big.ipynb"
        p.write_text(json.dumps({"cells": [cell]}), encoding="utf-8")
        text, note = extract_text(p)
        self.assertEqual(len(text), fe.MAX_FILE_CHARS)
        self.assertIn("截断", note)

    # ---------- KNOWN_ISSUES #34：扫描件「只读得到标题」 ----------

    def test_pdf_one_bad_page_keeps_other_pages(self):
        """第 2 页 extract_text 抛异常：前后台好页必须保留，
        旧版整段一个 try，一页坏会把已抽好的页全扔掉再降兜底。"""
        pdf = self.tmp / "flaky.pdf"
        pdf.write_bytes(b"%PDF-test")

        class Page:
            def __init__(self, text, boom=False):
                self.text, self.boom = text, boom

            def extract_text(self):
                if self.boom:
                    raise RuntimeError("坏页")
                return self.text + (" 填充" * 80)   # 远超 OCR 阈值 200

        class Reader:
            is_encrypted = False
            pages = [Page("第一页完好"), Page("", boom=True),
                     Page("第三页完好")]

            def __init__(self, _path):
                pass

        with patch.dict(sys.modules, {"pypdf": types.SimpleNamespace(
                PdfReader=Reader)}):
            text, note = extract_text(pdf)
        self.assertIn("第一页完好", text)
        self.assertIn("第三页完好", text)
        self.assertIn("1 页解析失败", note)

    def test_pdf_scanned_page_ocr_merged(self):
        """扫描页只有页眉文字层：内嵌大图要走 Vision OCR 补正文，
        模型才能看到题目本身，而不是只看到「Problem 4 continued」。"""
        from nailongpet.dialogue import file_extract as fe
        pdf = self.tmp / "scan.pdf"
        pdf.write_bytes(b"%PDF-test")

        class Page:
            images = [types.SimpleNamespace(data=b"\xff\xd8\xff" + b"\x00" * 9000)]

            def extract_text(self):
                return "Problem 4 continued 1 / 1"

        class Reader:
            is_encrypted = False
            pages = [Page()]

            def __init__(self, _path):
                pass

        with patch.dict(sys.modules, {"pypdf": types.SimpleNamespace(
                PdfReader=Reader)}), \
                patch.object(fe, "_vision_available", lambda: True), \
                patch.object(fe, "_vision_ocr",
                             lambda data: "(c) To determine the full distribution"):
            text, note = extract_text(pdf)
        self.assertIn("Problem 4 continued", text)
        self.assertIn("To determine the full distribution", text)
        self.assertIn("图片文字识别", note)

    def test_image_only_pdf_hint_matches_ocr_capability(self):
        """全页无字：Vision 可用时说「图片也认不出字」，
        不可用时说「可能是扫描件，需 OCR」，都不能是空话。"""
        from nailongpet.dialogue import file_extract as fe
        pdf = self.tmp / "images.pdf"
        pdf.write_bytes(b"%PDF-test")

        class Page:
            def extract_text(self):
                return ""

        class Reader:
            is_encrypted = False
            pages = [Page()]

            def __init__(self, _path):
                pass

        fake = patch.dict(sys.modules, {"pypdf": types.SimpleNamespace(
            PdfReader=Reader)})
        with fake, patch.object(fe, "_vision_available", lambda: True):
            text, note = extract_text(pdf)
        self.assertIsNone(text)
        self.assertIn("图片也认不出字", note)
        with fake, patch.object(fe, "_vision_available", lambda: False):
            text, note = extract_text(pdf)
        self.assertIsNone(text)
        self.assertIn("扫描件", note)

    def test_fallback_skips_image_streams_fast(self):
        """兜底路径两大坑（无 pypdf 环境）：
        ① 旧 TJ 正则 (?:[^\\[\\]]|\\\\.)* 两分支交叠，对图像流里的
           「[+一长串反斜杠」灾难性回溯，一个流能吃掉一分钟（Qt 槽
           里=UI 卡死）；② 位图流随机撞出 Tj 字节被当文本抠出乱码。
        新实现：无 BT 的流直接跳过；TJ 数组线性匹配。"""
        import time
        import zlib
        pdf = self.tmp / "fallback.pdf"
        bad = zlib.compress(b"BT [" + b"\\" * 44 + b"Q")
        good = zlib.compress(b"BT /F1 12 Tf (REAL TEXT HERE) Tj ET")
        pdf.write_bytes(b"%PDF-1.4\nstream\n" + bad + b"\nendstream\n"
                        b"stream\n" + good + b"\nendstream\n")
        with patch.dict(sys.modules, {"pypdf": None}):
            t0 = time.monotonic()
            text, note = extract_text(pdf)
            elapsed = time.monotonic() - t0
        self.assertIsNotNone(text)
        self.assertIn("REAL TEXT HERE", text)
        self.assertLess(elapsed, 5.0, "兜底正则疑似回到指数级回溯")

    def test_fallback_cid_hex_reports_pypdf_hint(self):
        """中文 Word 导出的 CID 字体 PDF 正文是 <十六进制> Tj，兜底
        正则认不了：要老实说「需安装 pypdf」，而不是误报扫描件。"""
        import zlib
        pdf = self.tmp / "cid.pdf"
        body = zlib.compress(b"BT /F1 12 Tf <4E2D65876587> Tj ET")
        pdf.write_bytes(b"%PDF-1.4\nstream\n" + body + b"\nendstream\n")
        with patch.dict(sys.modules, {"pypdf": None}):
            text, note = extract_text(pdf)
        self.assertIsNone(text)
        self.assertIn("pypdf", note)


class AttachmentFlowTests(unittest.TestCase):
    """附件分流、气泡携带 files、历史重绘、落盘剥离。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"

    def setUp(self):
        cw._history_clear()
        self.win = ChatWindow()
        self.win._cfg = {"remember": True, "persona_prompt": "",
                         "history_limit": 20}

    def tearDown(self):
        self.win.close()
        cw._history_clear()

    def test_add_attachments_routes_by_type(self):
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        md = self.tmp / "notes.md"
        md.write_text("hi", encoding="utf-8")
        unknown = self.tmp / "x.bin"
        unknown.write_bytes(b"\x00")
        self.win._add_attachments([str(doc), str(md), str(unknown)])
        self.assertEqual(len(self.win._pending_files), 2)
        self.assertEqual(len(self.win._pending_images), 0)
        # 胶囊嵌入输入文本：文档里出现 2 个图片占位字符（U+FFFC）
        self.assertEqual(len(self.win._file_chips), 2)
        self.assertEqual(self.win._input.toPlainText().count("\ufffc"), 2)

    def test_bubble_and_history_carry_files(self):
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        self.win._append_bubble("user", "看文件",
                                files=[describe_file(doc)])
        msg = self.win._history_view_messages[-1]
        self.assertEqual(msg["files"][0]["kind"], "docx")
        # 历史重建后保留
        self.win._history = [{"role": "user", "content": "看文件",
                              "files": [describe_file(doc)]}]
        self.win._render_history()
        self.assertEqual(self.win._history_view_messages[0]["files"][0]["name"],
                         "lab.docx")

    def test_history_save_skips_files(self):
        cw._history_save([{"role": "user", "content": "文本",
                           "files": [describe_file(self.tmp / "lab.docx")]}])
        loaded = cw._history_load()
        self.assertEqual(loaded, [{"role": "user", "content": "文本"}])

    def test_flatten_strips_files(self):
        from nailongpet.dialogue.chat_window import _flatten_for_model
        flat = _flatten_for_model({"role": "user", "content": "t",
                                   "files": [{"name": "a.docx"}]})
        self.assertEqual(set(flat.keys()), {"role", "content"})


class ChipPreviewTests(unittest.TestCase):
    """附件 chip：胶囊内嵌渲染、数量上限、悬停浮动预览。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"

    def setUp(self):
        cw._history_clear()
        self.win = ChatWindow()
        self.win._cfg = {"remember": True, "persona_prompt": "",
                         "history_limit": 20}

    def tearDown(self):
        self.win.close()
        cw._history_clear()

    @staticmethod
    def _make_png(path, color="#d04040"):
        pm = QPixmap(40, 30)
        pm.fill(QColor(color))
        pm.save(str(path))
        return path

    def test_limits_raised(self):
        self.assertEqual(cw.MAX_ATTACHMENTS, 9)
        self.assertEqual(cw.MAX_IMAGES_PER_MSG, 9)

    def test_file_chip_in_bubble(self):
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        html = self.win._bubble_html("user", "看文件",
                                     files=[describe_file(doc)])
        self.assertIn("attach:", html)
        self.assertIn("lab.docx", html)
        self.assertIn("background-color:#fdf6e3", html)
        # 旧版独立卡片（大写类型徽标）不再出现
        self.assertNotIn("<b>DOCX</b>", html)

    def test_image_chip_in_bubble(self):
        img = self._make_png(self.tmp / "pic.png")
        html = self.win._bubble_html("user", "看图", image_paths=[str(img)])
        self.assertIn("attach:", html)
        self.assertIn('width="16"', html)   # chip 内 16px 小缩略图
        self.assertIn("pic.png", html)

    def test_chip_shows_type_suffix(self):
        # 胶囊末尾固定显示文件类型
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        html = self.win._bubble_html("user", "看文件",
                                     files=[describe_file(doc)])
        self.assertIn("[DOCX]", html)
        img = self._make_png(self.tmp / "pic.png")
        html = self.win._bubble_html("user", "看图", image_paths=[str(img)])
        self.assertIn("[PNG]", html)

    def test_chip_long_name_ellipsized_fixed_width(self):
        # 长文件名按显示宽度截断省略号，总宽受控（约对话区 1/3）
        long_doc = _make_docx(
            self.tmp / "非常非常非常非常非常非常长的实验报告文件名称.docx",
            "内容")
        html = self.win._bubble_html(
            "user", "看文件", files=[describe_file(long_doc)])
        self.assertIn("…", html)
        self.assertIn("[DOCX]", html)
        self.assertNotIn("非常非常非常非常非常非常长的实验报告文件名称", html)

    def test_fit_display_width(self):
        self.assertEqual(cw._fit_display_width("abc", 5), "abc")
        self.assertEqual(cw._fit_display_width("abcdef", 4), "abc…")
        # 全角=2：budget 6 → 内容最多 5（给省略号留 1）→ 「你好…」
        self.assertEqual(cw._fit_display_width("你好世界啊", 6), "你好…")
        self.assertEqual(cw._display_width(cw._fit_display_width(
            "你好世界啊", 6)), 5)

    def test_input_chip_label_and_embed(self):
        # 输入框胶囊：标签 = 图标 + 截断名 + [类型]（渲染进位图）；
        # 附件以图片字符形式嵌入输入文本
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        self.win._add_attachments([str(doc)])
        label = cw._input_capsule_label(str(doc), False)
        self.assertTrue(label.endswith("[DOCX]"))
        self.assertIn("lab", label)
        self.assertIn("\ufffc", self.win._input.toPlainText())
        # 每个胶囊注册了文档资源 chip:<id>，路径可从 _file_chips 反查
        self.assertIn(str(doc), self.win._file_chips.values())

    def test_input_chips_sync_on_delete(self):
        # 删掉胶囊字符 = 移除附件：退格/全选清空后待发列表同步
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        img = self._make_png(self.tmp / "pic.png")
        self.win._add_attachments([str(doc), str(img)])
        self.assertEqual(len(self.win._pending_files), 1)
        self.assertEqual(len(self.win._pending_images), 1)
        # 模拟键盘：光标移到末尾，退格删掉「空格 + 胶囊」两个字符
        cursor = self.win._input.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.deletePreviousChar()          # 胶囊后的空格
        cursor.deletePreviousChar()          # 图片胶囊字符
        self.win._input.setTextCursor(cursor)
        self.assertEqual(self.win._pending_images, [])
        self.assertEqual(len(self.win._pending_files), 1)   # 文档胶囊还在
        # 全选清空 → 全部移除
        self.win._input.selectAll()
        cursor = self.win._input.textCursor()
        cursor.removeSelectedText()
        self.win._input.setTextCursor(cursor)
        self.assertEqual(self.win._pending_files, [])
        self.assertEqual(self.win._file_chips, {})

    def test_attachment_cap_nine(self):
        mds = []
        for i in range(11):
            p = self.tmp / ("f%d.md" % i)
            p.write_text("x", encoding="utf-8")
            mds.append(str(p))
        self.win._add_attachments(mds)
        self.assertEqual(len(self.win._pending_files), 9)

    def test_capsule_pixmap_style(self):
        # 胶囊位图：非空、2x 高清渲染、圆角浅灰底；标签截断长名
        from PyQt5.QtGui import QPixmap as _P
        doc = _make_docx(
            self.tmp / "非常非常非常非常非常非常长的实验报告文件名称.docx",
            "内容")
        label = cw._input_capsule_label(str(doc), False)
        self.assertIn("…", label)
        self.assertTrue(label.endswith("[DOCX]"))
        self.assertNotIn("非常非常非常非常非常非常长的实验报告文件名称.docx",
                         label)
        pm = self.win._capsule_pixmap(str(doc), False)
        self.assertIsInstance(pm, _P)
        self.assertFalse(pm.isNull())
        self.assertEqual(pm.devicePixelRatio(), 2.0)

    def test_hover_image_preview(self):
        img = self._make_png(self.tmp / "pic.png", color="#4040d0")
        self.win._append_bubble("user", "看图", image_paths=[str(img)])
        href = [k for k, v in self.win._attach_hrefs.items()
                if v == str(img)][0]
        self.win._on_link_hovered(href)
        self.assertFalse(self.win._hover_preview.isHidden())
        self.win._on_link_hovered("")
        self.assertTrue(self.win._hover_preview.isHidden())

    def test_hover_file_preview(self):
        doc = _make_docx(self.tmp / "lab.docx", "内容")
        self.win._append_bubble("user", "看文件", files=[describe_file(doc)])
        href = [k for k, v in self.win._attach_hrefs.items()
                if v.endswith("lab.docx")][0]
        self.win._on_link_hovered(href)
        self.assertFalse(self.win._hover_preview.isHidden())
        self.win._on_link_hovered("")
        self.assertTrue(self.win._hover_preview.isHidden())


class NewChatTests(unittest.TestCase):
    """新建聊天：存档、清空、可从存档恢复。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.tmp = Path(tempfile.mkdtemp())
        cw._HISTORY_PATH = cls.tmp / "chat_history.json"
        cw._SESSIONS_PATH = cls.tmp / "chat_sessions.json"
        cw._SESSIONS_DIR = cls.tmp / "sessions_arch"
        cw._SESSIONS_DIR = cls.tmp / "sessions"

    def setUp(self):
        cw._history_clear()
        import shutil
        if cw._SESSIONS_DIR.exists():
            shutil.rmtree(cw._SESSIONS_DIR)
        self.win = ChatWindow()
        self.win._cfg = {"remember": True, "persona_prompt": "",
                         "history_limit": 20}

    def tearDown(self):
        self.win.close()
        cw._history_clear()

    def test_new_chat_archives_and_clears(self):
        self.win._history = [
            {"role": "user", "content": "旧问题"},
            {"role": "assistant", "content": "旧回答"},
        ]
        self.win._session_sync()          # 旧对话刷回会话表
        cw._history_save(self.win._history)
        self.win._render_history()
        self.win._new_chat(confirm=False)
        self.assertEqual(self.win._history, [])
        self.assertFalse(cw._HISTORY_PATH.exists())
        # 旧对话保留在会话表里（sessions.json，而非旧版单文件存档）
        data = cw._sessions_load()
        archived = [s for s in data["sessions"] if s["messages"]]
        self.assertEqual(len(archived), 1)
        self.assertEqual([m["content"] for m in archived[0]["messages"]],
                         ["旧问题", "旧回答"])
        # 界面回到欢迎语
        self.assertTrue(self.win._history_view_messages[0].get("ghost"))

    def test_archive_session_roundtrip(self):
        path = _archive_session([
            {"role": "user", "content": "q",
             "files": [{"name": "a.docx"}]}])
        self.assertIsNotNone(path)
        saved = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(saved, [{"role": "user", "content": "q"}])
        self.assertIsNone(_archive_session([]))


class RememberMigrationTests(unittest.TestCase):
    """remember 默认开启 + 一次性迁移标记（mock 存储，不碰真实配置）。"""

    def test_migrate_once(self):
        from nailongpet.dialogue import ai_config
        data = {"api_key": "sk-test", "remember": False}
        cfg = dict(ai_config.DEFAULT_CONFIG)
        # 模拟 load_config 的迁移分支
        if not data.get("remember_migrated_v4"):
            data["remember"] = True
            data["remember_migrated_v4"] = True
        for k in ai_config.DEFAULT_CONFIG:
            if k in data:
                cfg[k] = data[k]
        self.assertTrue(cfg["remember"])
        self.assertTrue(data["remember_migrated_v4"])
        # 迁移标记存在时不再覆盖用户选择
        data2 = {"remember": False, "remember_migrated_v4": True}
        if not data2.get("remember_migrated_v4"):
            data2["remember"] = True
        self.assertFalse(data2["remember"])

    def test_load_config_migration_end_to_end(self):
        """旧配置（remember=False 无标记）经 load_config 后强制开启并落标记。"""
        from nailongpet.dialogue import ai_config
        orig = (ai_config._keyring_load, ai_config._keyring_save,
                ai_config._plain_load, ai_config._plain_save)
        saved = {}
        try:
            ai_config._keyring_load = lambda: {
                "api_key": "sk-x", "remember": False}
            ai_config._keyring_save = lambda d: saved.update(d)
            ai_config._plain_load = lambda: None
            ai_config._plain_save = lambda d: saved.update(d)
            cfg = ai_config.load_config()
            self.assertTrue(cfg["remember"])
            self.assertTrue(saved.get("remember_migrated_v4"))
            # 第二次：标记已在，用户手动关掉也不会被改回
            # （v5/v6/v7 标记也在，迁移彻底不再触发 → 不应再有任何保存）
            calls = []
            ai_config._keyring_load = lambda: {
                "api_key": "sk-x", "remember": False,
                "remember_migrated_v4": True, "migrated_v5": True,
                "migrated_v6": True, "migrated_v7": True}
            ai_config._keyring_save = lambda d: calls.append(d)
            cfg2 = ai_config.load_config()
            self.assertFalse(cfg2["remember"])
            self.assertEqual(calls, [])
        finally:
            (ai_config._keyring_load, ai_config._keyring_save,
             ai_config._plain_load, ai_config._plain_save) = orig

    def test_save_config_keeps_extra_keys(self):
        from nailongpet.dialogue import ai_config
        orig = (ai_config._keyring_save, ai_config._keyring_delete,
                ai_config._plain_save)
        holder = {}
        try:
            ai_config._keyring_save = lambda d: holder.update(d)
            ai_config._keyring_delete = lambda: None
            ai_config._plain_save = lambda d: holder.update(d)
            cfg = dict(ai_config.DEFAULT_CONFIG)
            cfg["remember_migrated_v4"] = True
            ai_config.save_config(cfg)
            self.assertTrue(holder.get("remember_migrated_v4"))
        finally:
            (ai_config._keyring_save, ai_config._keyring_delete,
             ai_config._plain_save) = orig


if __name__ == "__main__":
    unittest.main()
