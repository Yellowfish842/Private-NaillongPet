"""联网搜索加固（2026-12-11）离线回归：多引擎降级链 + 浏览器通道解析。

不发真实网络请求、不启动 GUI：引擎、普通网页请求和 subprocess 均用打桩替换，
并检查浏览器授权、无痕窗口和失败回退。
跑法：python3 nailongpet/tests/test_websearch_chain.py
"""
import json
import os
import socket
import subprocess
import sys
import types
from unittest.mock import patch

# 测试进程不允许运行任何外部程序或访问网络，具体场景再覆盖为记录调用的替身。
def _offline_block(*args, **kwargs):
    raise AssertionError("离线测试禁止启动子进程或访问网络")


subprocess.run = _offline_block
subprocess.Popen = _offline_block
socket.socket.connect = _offline_block
socket.socket.connect_ex = _offline_block
socket.create_connection = _offline_block
socket.getaddrinfo = _offline_block

# 只加载被测非 GUI 子模块，避免包初始化触及用户设置或钥匙串。
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _name, _path in (("nailongpet", _root),
                     ("nailongpet.dialogue", os.path.join(_root, "dialogue"))):
    _package = types.ModuleType(_name)
    _package.__path__ = [_path]
    sys.modules[_name] = _package

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from nailongpet.dialogue.ai_parts import websearch as ws        # noqa: E402
from nailongpet.dialogue.ai_parts import browser_fetch as bf    # noqa: E402
from nailongpet.dialogue.ai_parts import tools                  # noqa: E402
from nailongpet.dialogue.ai_config import DEFAULT_CONFIG         # noqa: E402
from nailongpet.dialogue.ai_client import ChatClient             # noqa: E402

fail = 0


def check(name, cond):
    global fail
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fail += 1


# ---------- 相关性过滤：纯数字不算信号 ----------
w, b, t = ws._query_terms("西交利物浦大学 2026 学费")
check("数字词被剔除", "2026" not in w and "20" not in b)
w2, b2, t2 = ws._query_terms("2026")
check("全数字查询保留信号", "2026" in w2)
bad = {"title": "西字笔画、笔顺", "snippet": "2026年8月4日 查询汉字《西》",
       "url": "x"}
check("数字撞线页被过滤",
      not ws._relevant_items([bad], "西交利物浦大学 2026 学费"))
good = {"title": "2026年西交利物浦大学学费汇总", "snippet": "一年费用",
        "url": "y"}
check("真相关页保留",
      bool(ws._relevant_items([good], "西交利物浦大学 2026 学费")))

# ---------- 多引擎降级链：前引擎全降级时后引擎结果顶上 ----------
_rel = {"title": "苍南明天天气预报查询", "snippet": "苍南明天多云 12-18 度",
        "url": "https://w.com/cn"}


def _stub(items_by_query):
    def f(query, max_results):
        items = items_by_query.get(query, [])
        if ws._looks_degraded(items, query):
            return ""
        return ws._format_results(ws._relevant_items(items, query))
    return f


_orig = (ws._search_bing, ws._search_bing_rss, ws._search_360)
try:
    # 1) bing 全降级 → 360 命中
    ws._search_bing = _stub({})
    ws._search_bing_rss = _stub({})
    ws._search_360 = _stub({"苍南明天天气预报": [_rel]})
    r = ws._free_search("苍南明天天气预报", 5)
    check("降级链跳到 360", "苍南明天天气预报查询" in r)

    # 2) 首引擎正常 → 不再请求后面的
    calls = []

    def _only_bing(query, max_results):
        calls.append("bing")
        return ws._format_results([_rel])

    def _never(query, max_results):
        calls.append("never")
        return ""

    ws._search_bing = _only_bing
    ws._search_bing_rss = _never
    ws._search_360 = _never
    r = ws._free_search("苍南明天天气预报", 5)
    check("首引擎命中即停", "bing" in calls and "never" not in calls
          and "苍南" in r)

    # 3) 全失败 → 空串（宁缺毋滥语义不变）
    ws._search_bing = _stub({})
    ws._search_bing_rss = _stub({})
    ws._search_360 = _stub({})
    check("全降级返回空串", ws._free_search("苍南明天天气预报", 5) == "")

    # 4) 单引擎抛异常 → 链继续
    def _boom(query, max_results):
        raise ws.ChatError("炸了")

    ws._search_bing = _boom
    ws._search_bing_rss = _stub({"苍南明天天气预报": [_rel]})
    r = ws._free_search("苍南明天天气预报", 5)
    check("引擎异常链不断", "苍南明天天气预报查询" in r)
finally:
    ws._search_bing, ws._search_bing_rss, ws._search_360 = _orig

# ---------- 浏览器通道纯函数 ----------
out = ("B站UP主搜索" + chr(1) + "https://search.bilibili.com/x" + chr(1)
       + "正文" * 60 + chr(2) + "https://i/1.png" + chr(3)
       + "https://i/2.png")
p = bf._parse(out, "https://fallback")
check("浏览器输出拆分", bool(p) and p["title"] == "B站UP主搜索"
      and len(p["images"]) == 2)
check("垃圾输出拒绝", bf._parse("garbage", "u") is None
      and bf._parse(None, "u") is None)
check("JS 重渲染域名判定",
      bf.prefer_browser("https://space.bilibili.com/1/")
      and bf.prefer_browser("https://m.weibo.cn/status/1")
      and not bf.prefer_browser("https://sspai.com/post/1"))
s = bf._chromium_script("Microsoft Edge", "https://a.com/?q=\"x\"",
                        bf._EXTRACT_JS)
check("Chromium 脚本泛化", s.startswith('tell application "Microsoft Edge"')
      and '\\"' in s)

_html = ("<html><head><title>页面 &amp; 标题</title>"
         "<script>var x = '<div>js</div>';</script>"
         "<style>p{color:red}</style></head>"
         "<body><div class='a'><p>第一段&nbsp;文字</p>"
         "<div>第二段 &lt;标签&gt; 文字</div>"
         "<img src='https://cdn.invalid/1.png'>"
         "<meta property='og:image' content='/og.png'></div></body></html>")
_text = bf._html_to_text(_html)
_pg = bf._page_from_html(_html, "https://a.com/post")
check("无头 HTML 抽正文", "第一段 文字" in _text and "第二段 <标签> 文字" in _text
      and "var x" not in _text and "color:red" not in _text)
check("无头页面标题与配图", _pg["title"] == "页面 & 标题"
      and _pg["images"] and _pg["images"][0] == "https://a.com/og.png"
      and "https://cdn.invalid/1.png" in _pg["images"]
      and _pg["url"] == "https://a.com/post")
check("空 HTML 无正文", bf._html_to_text("") == ""
      and bf._page_from_html("<html><body><p>   </p></body></html>", "u") is None)
_hargs = bf._headless_args("/Apps/Edge", "https://a.com", "/tmp/prof", False)
check("无头参数不建窗口且用临时目录",
      "--headless=new" in _hargs and "--dump-dom" in _hargs
      and "--user-data-dir=/tmp/prof" in _hargs and _hargs[-1] == "https://a.com"
      and not any(a.startswith("--app=") for a in _hargs))

# ---------- 默认关闭、明确授权和权限回退 ----------
url = "https://space.bilibili.com/offline-test"
page = {"title": "浏览器页面", "url": url, "text": "浏览器正文" * 50,
        "images": []}
check("默认配置关闭浏览器读取", DEFAULT_CONFIG.get("browser_read_mode") == "off")
for cfg in (None, {}, {"browser_read_mode": "off"},
            {"browser_read_mode": "safari"}, {"browser_read_mode": True}):
    with patch.object(ws, "requests", object()), \
         patch.object(ws, "_requests_page_text", return_value="普通正文") as http, \
         patch.object(bf, "browser_fetch", side_effect=AssertionError("不应访问浏览器")) as browser, \
         patch.object(bf, "prefer_browser", side_effect=AssertionError("未授权不应探测浏览器")) as prefer:
        result = ws._fetch_page_text(url, config=cfg)
        check("关闭或无效配置不访问浏览器 %r" % cfg,
              result == "普通正文" and http.call_count == 1
              and browser.call_count == 0 and prefer.call_count == 0)

with patch.object(ws, "requests", object()), \
     patch.object(ws, "_requests_page_text", side_effect=ws.ChatError("普通请求失败")), \
     patch.object(bf, "browser_fetch", side_effect=AssertionError("不应访问浏览器")) as browser:
    try:
        ws._fetch_page_text(url)
    except ws.ChatError as exc:
        check("默认关闭且普通请求失败时不访问浏览器",
              "普通请求失败" in str(exc) and browser.call_count == 0)
    else:
        check("默认关闭且普通请求失败时不访问浏览器", False)

for mode in ("edge", "chrome", "quark", "edge-bg", "chrome-bg", "quark-bg"):
    with patch.object(ws, "requests", object()), \
         patch.object(ws, "_requests_page_text", return_value="短正文"), \
         patch.object(bf, "browser_fetch", return_value=page) as browser:
        result = ws._fetch_page_text(url, config={"browser_read_mode": mode})
        check("明确启用使用所选浏览器 " + mode,
              "浏览器正文" in result and browser.call_count == 1
              and browser.call_args.args == (url,)
              and browser.call_args.kwargs == {
                  "max_chars": None, "browser": mode.replace("-bg", ""),
                  "headless": mode.endswith("-bg"),
                  "mobile": bf.prefer_browser(url)})

for fallback in ("普通请求得到的正文", None):
    http_result = (fallback if fallback is not None
                   else ws.ChatError("模拟普通请求失败"))
    permission = bf.BrowserPermissionError("模拟自动化权限不足")
    with patch.object(ws, "requests", object()), \
         patch.object(ws, "_requests_page_text", side_effect=(
             http_result if isinstance(http_result, Exception) else None),
             return_value=http_result), \
         patch.object(bf, "browser_fetch", side_effect=permission) as browser:
        ws.LAST_PAGE_IMAGES[:] = ["https://example.invalid/stale.png"]
        result = tools._tool_read_webpage({"url": url}, {"browser_read_mode": "edge"})
        expected = fallback if fallback is not None else "模拟普通请求失败"
        check("权限错误 marker 与普通请求回退 %s" % ("有正文" if fallback else "无正文"),
              result.startswith(tools.BROWSER_PERMISSION_MARKER)
              and "模拟自动化权限不足" in result and expected in result
              and "不要声称浏览器读取成功" in result
              and not ws.LAST_PAGE_IMAGES and browser.call_count == 1)


statuses = []
client = types.SimpleNamespace(
    sig_status=types.SimpleNamespace(emit=statuses.append),
    _payload={"config": {"browser_read_mode": "edge"}},
    _log=lambda *args, **kwargs: None, read_urls=set(),
    tool_materials=[], web_material_text="")
with patch.object(ws, "requests", object()), \
     patch.object(ws, "_requests_page_text", return_value="普通回退正文"), \
     patch.object(bf, "browser_fetch", side_effect=bf.BrowserPermissionError("权限不足")):
    result = ChatClient._exec_tool(client, {"function": {
        "name": "read_webpage", "arguments": json.dumps({"url": url})}})
    check("权限 marker 触发可见状态且不计为成功读取",
          result.startswith(tools.BROWSER_PERMISSION_MARKER)
          and "普通回退正文" in result and not client.read_urls
          and any("浏览器读取失败" in status and "权限不足" in status
                  for status in statuses))


# ---------- 模拟 osascript（可见无痕窗口通道）：核验无痕、限定窗口清理和错误路径 ----------
class FakeOsa:
    def __init__(self, fail_at=None, detail="模拟错误", preflight="2", created="42"):
        self.calls = []
        self.fail_at = fail_at
        self.detail = detail
        self.preflight = preflight
        self.created = created

    def __call__(self, args, **kwargs):
        script = args[2]
        if "get version" in script:
            stage, output = "version", "1.0"
        elif "make new window" in script:
            stage, output = "create", self.created
        elif '"about:blank"' in script:
            stage, output = "preflight", self.preflight
        elif "close window id" in script:
            stage, output = "cleanup", ""
        else:
            stage, output = "navigate", json.dumps(page, ensure_ascii=False)
        self.calls.append((stage, args, kwargs))
        if self.fail_at == stage:
            return subprocess.CompletedProcess(args, 1, "", self.detail)
        return subprocess.CompletedProcess(args, 0, output, "")


def run_browser(fake, target=url, browser="edge", headless=False):
    with patch.object(bf.sys, "platform", "darwin"), \
         patch.object(bf, "_installed", return_value=[("Microsoft Edge", "chromium")]), \
         patch.object(bf.subprocess, "run", fake):
        return bf.browser_fetch(target, browser=browser, headless=headless)


def raised_browser_error(fake, target=url, browser="edge"):
    try:
        run_browser(fake, target, browser)
    except (bf.BrowserFetchError, bf.BrowserPermissionError) as exc:
        return exc
    return None


fake = FakeOsa()
result = run_browser(fake)
stages = [call[0] for call in fake.calls]
scripts = {stage: args[2] for stage, args, _ in fake.calls}
check("无痕窗口调用顺序与正文",
      stages == ["version", "create", "preflight", "navigate", "cleanup"]
      and result == page)
check("使用所选浏览器创建新无痕窗口",
      all('tell application "Microsoft Edge"' in script for script in scripts.values())
      and 'make new window with properties {mode:"incognito"}' in scripts["create"]
      and "return id of w" in scripts["create"]
      and "close w" in scripts["create"])
check("预检先验证无痕并只打开空白页",
      'set windowId to 42' in scripts["preflight"]
      and 'set w to window id windowId' in scripts["preflight"]
      and scripts["preflight"].index("mode of w is not incognito")
      < scripts["preflight"].index('set URL of t to "about:blank"')
      < scripts["preflight"].index('execute t javascript "String(1 + 1)"')
      and url not in scripts["preflight"])
check("访问目标前再次验证同一窗口无痕",
      'set windowId to 42' in scripts["navigate"]
      and 'set w to window id windowId' in scripts["navigate"]
      and scripts["navigate"].index("mode of w is not incognito")
      < scripts["navigate"].index('set URL of t to "' + url + '"'))
check("只关闭新建窗口且设置清理超时",
      scripts["cleanup"] == 'tell application "Microsoft Edge" to close window id 42'
      and fake.calls[-1][2].get("timeout") == bf._CLEANUP_TIMEOUT
      and all(args[:2] == ["osascript", "-e"] for _, args, _ in fake.calls))

for stage, detail, expected_type in (
        ("version", "not authorized (-1743)", bf.BrowserPermissionError),
        ("version", "版本读取失败", bf.BrowserFetchError),
        ("create", "创建失败", bf.BrowserFetchError),
        ("preflight", "not allowed JavaScript from Apple Events", bf.BrowserPermissionError),
        ("preflight", "窗口不是无痕", bf.BrowserFetchError)):
    fake = FakeOsa(fail_at=stage, detail=detail)
    exc = raised_browser_error(fake)
    stages = [call[0] for call in fake.calls]
    check("%s 失败不访问目标地址" % (stage + " " + detail),
          isinstance(exc, expected_type) and "navigate" not in stages
          and all(url not in args[2] for _, args, _ in fake.calls)
          and (stages[-1] == "cleanup" if stage == "preflight"
               else "cleanup" not in stages)
          and (stage != "preflight" or fake.calls[-1][1][2]
               == 'tell application "Microsoft Edge" to close window id 42'))

fake = FakeOsa(preflight="不是 2")
exc = raised_browser_error(fake)
check("预检结果异常不访问目标并清理新窗口",
      isinstance(exc, bf.BrowserFetchError)
      and [c[0] for c in fake.calls] == ["version", "create", "preflight", "cleanup"]
      and all(url not in c[1][2] for c in fake.calls)
      and fake.calls[-1][1][2] == 'tell application "Microsoft Edge" to close window id 42')

fake = FakeOsa(fail_at="navigate", detail="窗口不再处于无痕模式")
exc = raised_browser_error(fake)
check("访问阶段检查失败仍只清理新窗口",
      isinstance(exc, bf.BrowserFetchError)
      and [c[0] for c in fake.calls] == ["version", "create", "preflight", "navigate", "cleanup"]
      and fake.calls[-1][1][2] == 'tell application "Microsoft Edge" to close window id 42')

for browser, target in ((None, url), ("safari", url), ("other", url),
                        ("edge", "file:///tmp/test"), ("edge", url + "\n")):
    fake = FakeOsa()
    exc = raised_browser_error(fake, target, browser)
    check("无效浏览器或链接不执行 osascript %r %r" % (browser, target),
          isinstance(exc, bf.BrowserFetchError) and not fake.calls)

fake = FakeOsa(created="not-an-id")
exc = raised_browser_error(fake)
check("无法确认窗口标识时不访问目标或猜测关闭窗口",
      isinstance(exc, bf.BrowserFetchError)
      and [c[0] for c in fake.calls] == ["version", "create"]
      and all(url not in c[1][2] for c in fake.calls))

# ---------- 无头静默通道：不弹窗、失败路径与参数校验 ----------
_HTML_PAGE = ("<html><head><title>静默页面</title></head><body>"
              "<div>" + ("后台正文" * 40) + "</div></body></html>")


class FakeHeadless:
    def __init__(self, html=None, fail_at=None, detail="模拟启动失败"):
        self.calls = []
        self.html = _HTML_PAGE if html is None else html
        self.fail_at = fail_at
        self.detail = detail

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.fail_at == "timeout":
            raise subprocess.TimeoutExpired(list(args), 1)
        if self.fail_at == "start":
            raise OSError("模拟无法启动")
        if self.fail_at == "exit":
            return subprocess.CompletedProcess(args, 2, "", self.detail)
        return subprocess.CompletedProcess(args, 0, self.html, "")


def _run_headless(fake, target=url, browser="edge", **kwargs):
    with patch.object(bf.sys, "platform", "darwin"), \
         patch.dict(bf._APP_EXECUTABLES, {"Microsoft Edge": "/fake/Edge"}), \
         patch.object(bf.os.path, "isfile", return_value=True), \
         patch.object(bf.subprocess, "run", fake):
        return bf.browser_fetch(target, browser=browser, **kwargs)


def _headless_error(fake, **kwargs):
    try:
        _run_headless(fake, **kwargs)
    except bf.BrowserFetchError as exc:
        return exc
    return None


fake = FakeHeadless()
hp = _run_headless(fake)                        # 不传 headless：应默认走后台
hargs = fake.calls[0][0]
check("默认走后台静默且正文正确",
      hp["title"] == "静默页面" and "后台正文" in hp["text"]
      and len(fake.calls) == 1 and "--headless=new" in hargs
      and fake.calls[0][1].get("timeout") == bf._HEADLESS_TIMEOUT)
check("后台静默不启动 osascript 且用一次性临时目录",
      hargs[0] == "/fake/Edge" and "osascript" not in hargs
      and any(a.startswith("--user-data-dir=") and "nailongpet_headless_" in a
              for a in hargs))
check("JS 重渲染站可切手机视口",
      "--window-size=414,896" in bf._headless_args("/fake/Edge", url, "/p", True))

for case, kwargs, expected in (
        ("超时", dict(fail_at="timeout"), "超时"),
        ("启动失败", dict(fail_at="start"), "无法启动"),
        ("非零退出", dict(fail_at="exit"), "后台读取失败"),
        ("空输出", dict(html=""), "未取得页面内容"),
        ("无正文", dict(html="<html><body><p>" + " " * 300 + "</p></body></html>"),
         "正文为空")):
    exc = _headless_error(FakeHeadless(**kwargs))
    check("无头失败路径 %s" % case,
          isinstance(exc, bf.BrowserFetchError) and expected in str(exc))

for browser, target in ((None, url), ("safari", url), ("other", url),
                        ("edge", "file:///tmp/test"), ("edge", url + "\n")):
    fake = FakeHeadless()
    exc = _headless_error(fake, browser=browser, target=target)
    check("无头通道无效浏览器或链接不启动进程 %r %r" % (browser, target),
          isinstance(exc, bf.BrowserFetchError) and not fake.calls)

check("后台浏览器可用性探测", bf.available() is True)

print("WEBSEARCH-CHAIN-PASS" if not fail else "FAILURES: %d" % fail)
raise SystemExit(1 if fail else 0)
