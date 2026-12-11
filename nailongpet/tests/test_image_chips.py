"""回答图片 chip（🖼 图标 + ⬇ 下载）与中间文件过滤 行为测试。

运行：QT_QPA_PLATFORM=offscreen python3 nailongpet/tests/test_image_chips.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

tmp = Path(tempfile.mkdtemp(prefix="nlp_chip_test_"))
from nailongpet.dialogue import ai_config
ai_config._config_dir = lambda: tmp
ai_config._keyring_load = lambda: None

ok = 0


def check(name, cond):
    global ok
    assert cond, "FAIL: " + name
    ok += 1
    print("PASS:", name)


# ---------- 1. markdown 渲染：图片 → chip ----------
from nailongpet.dialogue.markdown_render import _md_html, name_from_url
from nailongpet.dialogue.ai_parts import imgfetch

thumb = "https://cdn.example.com/preview/abc-150.jpg"
# 真实直链是百分号编码的（裸空格不被 ![..] 识别）；展示名应还原成中文
full = "https://cdn.example.com/images/%E4%B8%AD%E6%96%87%20wall.jpg"
imgfetch.register_preview(thumb, full)
local = str(tmp / "image_cache" / "ab12 cd.png")
Path(local).parent.mkdir(parents=True, exist_ok=True)
Path(local).write_bytes(b"\x89PNG")

html = _md_html("看这张 ![壁纸](%s)" % thumb, images={thumb: local})
check("已缓存 → img:/dl: chip（无整张 <img>）",
      "img:" in html and "dl:" in html and "<img" not in html)
check("chip 名用原图文件名（中文+空格 unquote）", "中文 wall.jpg" in html)
check("登记过原图 → 提示保存原图", "保存原图" in html)

html2 = _md_html("![x](%s)" % full, images={full: local})
check("登记的本体（原图直链）也能渲染 chip", "img:" in html2 and "dl:" in html2)

plain = "https://x/plain.png"
html3 = _md_html("![x](%s)" % plain, images={plain: local})
check("未登记缩略图 → 提示保存图片（不提原图）",
      "保存图片" in html3 and "原图" not in html3)

html4 = _md_html("![我的小猫](https://example.com/get/)", images={})
check("未缓存 → 占位 chip（点 ⬇ 下载）",
      "img:" in html4 and "dl:" in html4 and "尚未缓存" in html4)
check("URL 无可用文件名时 chip 用 alt 兜底", "我的小猫" in html4)

check("name_from_url 无路径退 alt",
      name_from_url("https://x", "alt图") == "alt图")


# ---------- 2. href 编解码往返（含 QUrl 序列化场景） ----------
from nailongpet.dialogue.chat_parts.window_mixin import WindowChromeMixin
from nailongpet.dialogue.markdown_render import _href_part
from PyQt5.QtCore import QUrl

parts = WindowChromeMixin._image_chip_parts
weird_local = "/tmp/图片 a|b.png"
weird_url = "https://x/y?a=1&z=%20"
payload = "%s~%s" % (_href_part(weird_local), _href_part(weird_url))
check("hover 侧（原始 href 字符串）往返",
      parts("img", "img:" + payload) == (weird_local, weird_url))
qstr = QUrl("img:" + payload).toString()          # click 侧经 QUrl 序列化
check("click 侧（QUrl 序列化后）往返",
      qstr == "img:" + payload
      and parts("img", qstr) == (weird_local, weird_url))
check("空本地段往返", parts("dl", "dl:~" + _href_part(weird_url))
      == ("", weird_url))
check("空直链段往返", parts("dl", "dl:" + _href_part(weird_local) + "~")
      == (weird_local, ""))
check("坏 base64 不炸", parts("img", "img:!!!~???") == ("", ""))


# ---------- 3. run_python 中间文件过滤 ----------
from nailongpet.dialogue.ai_parts import local_tools as lt

check("_ 前缀算中间文件", lt.is_scratch_name("_data.json"))
check("tmp_/temp_ 前缀算中间文件",
      lt.is_scratch_name("tmp_a.png") and lt.is_scratch_name("temp_b.png"))
check(".tmp/.part 后缀算中间文件",
      lt.is_scratch_name("dl.tmp") and lt.is_scratch_name("big.part"))
check("正常成品不算中间文件",
      not lt.is_scratch_name("report.csv")
      and not lt.is_scratch_name("壁纸_final.png"))
before = {"old.csv": (1, 10)}
after = {"old.csv": (1, 10), "_scratch.json": (3, 5), "chart.png": (2, 8),
         "junk.tmp": (4, 5)}
check("_diff_products 剔除中间文件且新→旧排序",
      lt._diff_products(before, after) == ["chart.png"])


# ---------- 4. 点击分发：⬇ 保存 ~/Downloads（含重名去重） ----------
os.environ["HOME"] = str(tmp / "home")           # Path.home() 改道
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QObject
app = QApplication.instance() or QApplication(sys.argv)


class H(WindowChromeMixin, QObject):
    def __init__(self):
        QObject.__init__(self)
        self.status, self.flash = [], []

    def _set_status(self, s):
        self.status.append(s)

    def _flash_feedback(self, s):
        self.flash.append(s)


h = H()
p1 = tmp / "src.png"
p1.write_bytes(b"\x89PNG src")
dest = h._save_file_to_downloads(p1, full)
saved = Path(os.environ["HOME"]) / "Downloads" / "中文 wall.jpg"
# src 是 .png 但直链名自带 .jpg 扩展名 → 用直链名
check("⬇ 保存到 ~/Downloads（优先直链文件名）",
      dest is not None and saved.is_file() and dest == saved)
dest2 = h._save_file_to_downloads(p1, full)
check("重名自动加 (1)", dest2 is not None and dest2.name == "中文 wall(1).jpg"
      and dest2.is_file())
check("保存有路径反馈", h.flash and "已保存到" in h.flash[-1])

# 立即保存子路径 A：普通图（未登记原图）直接用气泡里的 local 存
plain_cache = tmp / "plain_cache.png"
plain_cache.write_bytes(b"\x89PNG plain")
h._save_dl_worker = None
h._download_image_to_downloads(str(plain_cache), plain)   # plain 未登记
check("普通图已缓存 → 立即按直链名存",
      (Path(os.environ["HOME"]) / "Downloads" / "plain.png").is_file()
      and h._save_dl_worker is None)   # 没起线程

# 立即保存子路径 B：登记过的缩略图，其原图已在缓存 → 存原图名
full_cache = imgfetch.image_cache_dir() / (imgfetch._cache_stem(full) + ".jpg")
full_cache.write_bytes(b"\xff\xd8 full jpg")
h._save_dl_worker = None
thumb_cache = imgfetch.image_cache_dir() / (imgfetch._cache_stem(thumb) + ".png")
thumb_cache.write_bytes(b"\x89PNG thumb")
# 传气泡里的缩略图 local，但登记过原图且原图已缓存 → 应存原图而非缩略图
h._download_image_to_downloads(str(thumb_cache), thumb)
check("登记缩略图且原图已缓存 → 按原图名存（不起线程）",
      h._save_dl_worker is None
      and any(f.name.startswith("中文 wall")
              for f in (Path(os.environ["HOME"]) / "Downloads").iterdir()))

# 未缓存 → 后台下载完再保存（假 download_image 决定成败）
lt_down = tmp / "dl_target.png"
img_worker_mod = __import__(
    "nailongpet.dialogue.chat_parts.img_worker", fromlist=["ImageFetchWorker"])


def fake_dl_ok(url):
    lt_down.write_bytes(b"\x89PNG dl")
    return str(lt_down)


img_worker_mod.download_image = fake_dl_ok
h._save_dl_worker = None
h._download_image_to_downloads("", "https://x/new-image.png")
w = h._save_dl_worker
w.wait(5000)
app.processEvents()
check("未缓存 → 下载完成后落 ~/Downloads",
      (Path(os.environ["HOME"]) / "Downloads" / "new-image.png").is_file())

img_worker_mod.download_image = lambda url: None
h._save_dl_worker = None
h._download_image_to_downloads("", "https://x/dead.png")
w = h._save_dl_worker
w.wait(5000)
app.processEvents()
check("下载失败 → 有反馈不落盘",
      any("下载失败" in f for f in h.flash)
      and not (Path(os.environ["HOME"]) / "Downloads" / "dead.png").exists())


# ---------- 5. 悬停分发（highlighted 给 QUrl 或 str 都要认） ----------
shown = []
h._attach_hrefs = {}
h._hide_attach_preview = lambda: shown.append(None)
h._show_attach_preview = lambda p: shown.append(p)
href_s = "img:" + payload           # payload 里本地段 = weird_local（不存在）
real_img = "img:%s~" % _href_part(str(plain_cache))
h._on_link_hovered(QUrl(real_img))          # QUrl 形态 → 预览
h._on_link_hovered(real_img)                # str 形态 → 预览
h._on_link_hovered(href_s)                  # 本地文件不存在 → 收起
h._on_link_hovered(QUrl())                  # 移开（空）→ 收起
check("悬停 img: chip → 浮动预览（QUrl/str 双形态）",
      shown[0] == str(plain_cache) and shown[1] == str(plain_cache))
check("悬停不可达/空链接 → 收起预览", shown[2:] == [None, None])

print("\n全部通过：%d 项" % ok)
