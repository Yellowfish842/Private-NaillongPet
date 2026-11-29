"""网络图片呈现链路单测：直链提取 / 渲染 / 下载缓存 / 认真模式保留 / 配图提取。

不联网：download_image 的 requests 经 facade(ai_client) 注入替身。
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nailongpet.dialogue import ai_client
from nailongpet.dialogue.ai_parts import imgfetch, websearch
from nailongpet.dialogue.ai_parts.tools import strip_answer_links
from nailongpet.dialogue.markdown_render import (
    _md_html, extract_image_urls,
)

PNG_BYTES = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
             b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89")


def _tool_call(name, args_json):
    return {"id": "call_1", "type": "function",
            "function": {"name": name, "arguments": args_json}}


class ExtractImageUrlsTests(unittest.TestCase):
    """extract_image_urls：提取/去重/保序/剥标点。"""

    def test_basic_extract(self):
        text = "前言 ![西湖](https://x.com/a.png) 中间 ![雷峰塔](https://y.cn/b.jpg)!"
        self.assertEqual(extract_image_urls(text),
                         ["https://x.com/a.png", "https://y.cn/b.jpg"])

    def test_dedupe_keep_order(self):
        text = "![a](https://x/1.png) ![b](https://x/2.png) ![c](https://x/1.png)"
        self.assertEqual(extract_image_urls(text),
                         ["https://x/1.png", "https://x/2.png"])

    def test_trailing_punctuation_stripped(self):
        text = "![图](https://x.com/a.png)。"
        self.assertEqual(extract_image_urls(text), ["https://x.com/a.png"])

    def test_cap(self):
        text = "".join("![i](https://x/%d.png) " % i for i in range(10))
        self.assertEqual(len(extract_image_urls(text, cap=3)), 3)

    def test_no_images(self):
        self.assertEqual(extract_image_urls("普通 [链接](https://x.com) 文本"),
                         [])


class MarkdownImageRenderTests(unittest.TestCase):
    """_md_html 图片语法：未下载=占位链接；已缓存=<img>；代码块还原原文。"""

    def test_placeholder_link_without_local(self):
        html = _md_html("看 ![西湖](https://x.com/a.png) 图")
        self.assertNotIn("<img", html)
        self.assertIn('href="https://x.com/a.png"', html)
        self.assertIn("西湖", html)
        self.assertIn("查看原图", html)

    def test_local_img_rendered(self):
        html = _md_html("看 ![西湖](https://x.com/a.png) 图",
                        images={"https://x.com/a.png": "/tmp/cache/a.png"})
        self.assertIn('<img src="/tmp/cache/a.png">', html)
        self.assertNotIn("查看原图", html)

    def test_code_block_restores_original(self):
        sink = []
        _md_html("```\n![x](https://y/z.png)\n```", code_sink=sink)
        self.assertEqual(sink, ["![x](https://y/z.png)"])

    def test_url_survives_bold_and_escape(self):
        # URL 里的下划线不能被 Markdown 规则吃掉
        html = _md_html("![图](https://x.com/a_b.png)",
                        images={"https://x.com/a_b.png": "/tmp/x.png"})
        self.assertIn('<img src="/tmp/x.png">', html)


class StripAnswerLinksKeepsImagesTests(unittest.TestCase):
    """认真模式链接清理：引用清单照删，图片 markdown 原样保留。"""

    def test_inline_link_collapsed_image_kept(self):
        text = "结论 [1](https://a.com) 如下\n![配图](https://x.com/i.png)"
        out = strip_answer_links(text)
        self.assertIn("[1]", out)
        self.assertNotIn("(https://a.com)", out)
        self.assertIn("![配图](https://x.com/i.png)", out)

    def test_trailing_image_line_kept(self):
        text = "正文第一行\n\n![配图](https://x.com/i.png)"
        out = strip_answer_links(text)
        self.assertIn("![配图](https://x.com/i.png)", out)

    def test_ref_list_still_stripped(self):
        text = ("正文\n\n参考资料\nhttps://a.com\nhttps://b.com")
        out = strip_answer_links(text)
        self.assertNotIn("https://a.com", out)
        self.assertNotIn("参考资料", out)


class _FakeResp(object):
    def __init__(self, status_code=200, content=b"", content_type="image/png"):
        self.status_code = status_code
        self.headers = {"Content-Type": content_type}
        self._content = content

    def iter_content(self, chunk_size):
        yield self._content

    def close(self):
        pass


class _FakeRq(object):
    def __init__(self, resp):
        self._resp = resp

    def get(self, url, **kwargs):
        return self._resp


class DownloadImageTests(unittest.TestCase):
    """download_image：魔数嗅探/大小上限/错误页拒绝/缓存命中。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dest = Path(self._tmp.name)
        patcher = mock.patch.object(imgfetch, "image_cache_dir",
                                    return_value=self.dest)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _download(self, url, resp):
        with mock.patch.object(ai_client, "requests", _FakeRq(resp)):
            return imgfetch.download_image(url, dest_dir=self.dest)

    def test_png_saved_by_magic(self):
        url = "https://x.com/pic.bin"          # 后缀不可信，靠魔数识别
        path = self._download(url, _FakeResp(content=PNG_BYTES))
        self.assertIsNotNone(path)
        self.assertTrue(str(path).endswith(".png"))
        self.assertEqual(Path(path).read_bytes(), PNG_BYTES)

    def test_cached_path_hit(self):
        url = "https://x.com/pic.png"
        self._download(url, _FakeResp(content=PNG_BYTES))
        self.assertIsNotNone(imgfetch.cached_image_path(url))

    def test_cached_path_miss(self):
        self.assertIsNone(imgfetch.cached_image_path("https://x.com/none.png"))

    def test_html_error_page_rejected(self):
        url = "https://x.com/page"
        path = self._download(url, _FakeResp(
            content=b"<html><body>404 not found</body></html>",
            content_type="text/html"))
        self.assertIsNone(path)

    def test_too_large_rejected(self):
        url = "https://x.com/big.png"
        path = self._download(url, _FakeResp(
            content=PNG_BYTES + b"\x00" * (imgfetch.MAX_IMAGE_BYTES + 1)))
        self.assertIsNone(path)

    def test_http_error_rejected(self):
        path = self._download("https://x.com/e.png",
                              _FakeResp(status_code=404, content=PNG_BYTES))
        self.assertIsNone(path)

    def test_content_type_fallback(self):
        # 魔数不认得但 Content-Type 是图片 → 按 CT 存（前端 QImage 再验）
        url = "https://x.com/odd"
        path = self._download(url, _FakeResp(
            content=b"\x00\x00\x01\x00\x01\x01\x02\x00",   # ICO 头
            content_type="image/gif"))
        self.assertIsNotNone(path)
        self.assertTrue(str(path).endswith(".gif"))

    def test_extract_image_urls_exported_same(self):
        # imgfetch 复用 markdown_render 的提取器，两边行为一致
        self.assertEqual(imgfetch.extract_image_urls("![a](https://x/1.png)"),
                         extract_image_urls("![a](https://x/1.png)"))


class PageImagesTests(unittest.TestCase):
    """_page_images：og:image 优先、相对路径绝对化、svg/ico/data 跳过。"""

    def test_og_image_first_then_content_imgs(self):
        # /og.png 是根相对路径（从域名根解析）；a.jpg/c.jpg 是目录相对
        # 路径（基于 base_url 所在目录解析）。符合 urljoin 规范行为。
        html = ('<html><head><meta property="og:image" content="/og.png">'
                '</head><body><img src="a.jpg">'
                '<img src="data:image/png;base64,xx">'
                '<img src="/b.svg"><img src="icon.ico">'
                '<img src="c.jpg"></body></html>')
        imgs = websearch._page_images(html, "https://example.com/post/")
        self.assertEqual(imgs, ["https://example.com/og.png",
                                "https://example.com/post/a.jpg",
                                "https://example.com/post/c.jpg"])

    def test_no_images(self):
        self.assertEqual(websearch._page_images("<p>纯文字</p>",
                                                "https://x.com/"), [])


class ReadWebpageImageNoteTests(unittest.TestCase):
    """read_webpage 把 _fetch_page_text 提取的配图直链附给模型。"""

    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.client = ai_client.ChatClient({"api_key": "k"}, [], "hi")

    def test_image_note_attached(self):
        def fake_fetch(url, max_chars=None):
            websearch.LAST_PAGE_IMAGES[:] = ["https://pic.com/og.png"]
            return "正文内容"
        with mock.patch.object(ai_client, "_fetch_page_text",
                               side_effect=fake_fetch):
            out = self.client._exec_tool(
                _tool_call("read_webpage", '{"url": "https://a.com/p"}'))
        self.assertIn("配图直链", out)
        self.assertIn("https://pic.com/og.png", out)
        # 用完即清：下次调用不会拿到上一次的残留
        self.assertEqual(list(websearch.LAST_PAGE_IMAGES), [])

    def test_no_note_without_images(self):
        def fake_fetch(url, max_chars=None):
            websearch.LAST_PAGE_IMAGES[:] = []
            return "正文内容"
        with mock.patch.object(ai_client, "_fetch_page_text",
                               side_effect=fake_fetch):
            out = self.client._exec_tool(
                _tool_call("read_webpage", '{"url": "https://a.com/q"}'))
        self.assertNotIn("配图直链", out)


if __name__ == "__main__":
    unittest.main()
