"""macOS 浏览器网页抓取（两条通道）。

一、后台静默通道（推荐，默认）：直接以无头模式启动 Edge/Chrome/Quark 的可执行
文件（``--headless=new --dump-dom``），全程**不弹任何窗口、不抢前台焦点**；
每次使用临时用户目录，比无痕窗口更干净（不共享已有无痕会话、不留缓存）。
二、可见无痕窗口通道（AppleScript）：仅当用户明确选择「无痕窗口」模式时才
新建 Chromium 无痕窗口，看得见抓取过程。Safari 暂不支持：其 AppleScript
接口无法可靠创建并核验隔离的隐私窗口。
"""
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlparse


class BrowserPermissionError(PermissionError):
    """macOS 自动化或浏览器 Apple Events JavaScript 权限不足（无痕窗口通道）。"""


class BrowserFetchError(RuntimeError):
    """浏览器选择、启动、隐私窗口或页面抓取失败。"""


_JS_HEAVY_HOSTS = (
    "weibo.com", "weibo.cn", "bilibili.com", "zhihu.com",
    "xiaohongshu.com", "douyin.com", "kuaishou.com",
    "bilibili.tv", "tieba.baidu.com", "ngabbs.com", "bbs.nga.cn",
    "v2ex.com", "juejin.cn", "maimai.cn", "mafengwo.cn",
)

_READY_TRIES = 30
_STABLE_TRIES = 10
_OSA_TIMEOUT = 45
_CLEANUP_TIMEOUT = 5
# 无头通道：给 JS 站点留足渲染时间；子进程硬超时兜底。
_HEADLESS_TIMEOUT = 45
_HEADLESS_VTB = "12000"
_MIN_HTML = 200

_CHROMIUM_APPS = (
    ("Google Chrome", "/Applications/Google Chrome.app"),
    ("Microsoft Edge", "/Applications/Microsoft Edge.app"),
    ("Quark", "/Applications/Quark.app"),
)
_SAFARI_PATHS = ("/Applications/Safari.app", "/System/Applications/Safari.app")
_APP_EXECUTABLES = {
    "Google Chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "Microsoft Edge": "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "Quark": "/Applications/Quark.app/Contents/MacOS/Quark",
}
_NAMES = {"chrome": "Google Chrome", "google chrome": "Google Chrome",
          "edge": "Microsoft Edge", "microsoft edge": "Microsoft Edge",
          "quark": "Quark", "夸克": "Quark", "safari": "Safari"}

_EXTRACT_JS = (
    "JSON.stringify({title: document.title, url: location.href, "
    "text: document.body ? document.body.innerText.slice(0, 12000) : '', "
    "images: (function () {"
    "var o = [];"
    "var og = document.querySelector('meta[property=\"og:image\"]');"
    "if (og && og.content) o.push(og.content);"
    "var imgs = document.querySelectorAll('img');"
    "for (var i = 0; i < imgs.length && o.length < 3; i++) {"
    "var s = imgs[i].src;"
    "if (s && s.indexOf('data:') !== 0"
    " && !/\\.(svg|ico)(\\?|$)/i.test(s) && o.indexOf(s) < 0) o.push(s);"
    "} return o; })()})"
)
_JS_READY = "document.readyState"
_JS_LEN = "String(document.body ? document.body.innerText.length : 0)"


def _installed():
    out = [(name, "chromium") for name, path in _CHROMIUM_APPS
           if os.path.isdir(path)]
    if any(os.path.isdir(path) for path in _SAFARI_PATHS):
        out.append(("Safari", "safari"))
    return out


def available():
    """是否存在可用浏览器（后台通道只要求可执行文件存在）。"""
    if sys.platform != "darwin":
        return False
    return any(os.path.isfile(exe) for exe in _APP_EXECUTABLES.values())


def prefer_browser(url):
    """该 URL 是否属于 JS 重渲染站；不构成浏览器使用授权。"""
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _JS_HEAVY_HOSTS)


# ---------------------------------------------------------------------------
# 通道一：后台无头（不弹窗、不抢焦点）
# ---------------------------------------------------------------------------

def _front_app():
    """当前前台 App 的 (name, bundle id)；拿不到返回 None。"""
    if sys.platform != "darwin":
        return None
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return None
        return (app.localizedName() or "", str(app.bundleIdentifier() or ""))
    except Exception:
        return None


def _bundle_id(app_path):
    """从 .app 的 Info.plist 读 bundle id；失败返回空串。"""
    try:
        with open(app_path + "/Contents/Info.plist", "rb") as fh:
            return str(plistlib.load(fh).get("CFBundleIdentifier") or "")
    except Exception:
        return ""


def _restore_focus(before, launched_app):
    """无头进程万一抢了焦点，把焦点还给抓取前的前台 App（尽力而为）。"""
    if not before:
        return
    now = _front_app()
    if not now or now[0] == before[0]:
        return
    # 只有前台确实变成了本次拉起的浏览器才抢回来，避免打扰用户的手动切换。
    if launched_app:
        app_path = _APP_EXECUTABLES.get(launched_app, "").split(
            "/Contents/MacOS/")[0]
        bid = _bundle_id(app_path)
        if bid and bid != now[1]:
            return
    if not before[1]:
        return
    try:
        from AppKit import NSRunningApplication
        for app in NSRunningApplication.runningApplicationsWithBundleIdentifier_(
                before[1]):
            app.activateWithOptions_(1 << 1)   # NSApplicationActivateIgnoringOtherApps
            break
    except Exception:
        pass


def _headless_args(exe, url, profile_dir, mobile):
    """无头启动参数：临时用户目录 + 不占默认浏览器 + dump 渲染后的 DOM。"""
    args = [exe, "--headless=new", "--disable-gpu", "--disable-software-rasterizer",
            "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--no-sandbox",
            "--hide-scrollbars", "--mute-audio",
            "--disable-sync", "--metrics-recording-only",
            "--user-data-dir=" + profile_dir,
            "--virtual-time-budget=" + _HEADLESS_VTB]
    if mobile:
        args.append("--window-size=414,896")
    args.append("--dump-dom")
    args.append(url)
    return args


# 无头页面 HTML → 正文文本
_DROP_TAGS = ("script", "style", "noscript", "svg", "canvas", "iframe",
              "template")
_DROP_RE = re.compile(
    r"<(%s)\b.*?</\1\s*>" % "|".join(_DROP_TAGS), re.I | re.S)
_NEWLINE_RE = re.compile(
    r"</?(?:p|div|section|article|li|ul|ol|table|tr|h[1-6]|br|blockquote|"
    r"pre|header|footer|nav|aside|main|dt|dd|figure|figcaption|form)[^>]*>",
    re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\f\v]+")
_BLANK_RE = re.compile(r"\n{3,}")
_RUNAWAY_RE = re.compile(r"(\S{2000})")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_CANONICAL_RE = re.compile(
    r"<link[^>]+rel=[\"']canonical[\"'][^>]+href=[\"']([^\"']+)[\"']", re.I)


def _unescape(text):
    import html as _html
    return _html.unescape(_html.unescape(text or ""))


def _html_to_text(html):
    """渲染后的 HTML → 近似 innerText 的纯文本（无头通道用，尽力而为）。"""
    text = _DROP_RE.sub(" ", html or "")
    text = _NEWLINE_RE.sub("\n", text)
    text = _TAG_RE.sub(" ", text)
    text = _unescape(text)
    text = text.replace("\r", "\n").replace("\u00a0", " ")
    text = _WS_RE.sub(" ", text)
    lines = [ln.strip() for ln in text.split("\n")]
    text = "\n".join(ln for ln in lines if ln)
    text = _BLANK_RE.sub("\n\n", text)
    # 单个超长无空格串（内联脚本残留/压缩文本）切短，避免撑爆 token
    return _RUNAWAY_RE.sub(r"\1\n", text).strip()


def _page_from_html(html, url):
    """无头 dump 的 HTML → 与无痕通道同构的 page dict；无正文返回 None。"""
    from .websearch import _page_images   # 延迟导入避开循环依赖
    text = _html_to_text(html)
    if not text:
        return None
    m = _TITLE_RE.search(html or "")
    title = _unescape(m.group(1)).strip() if m else ""
    final_url = url
    m = _CANONICAL_RE.search(html or "")
    if m:
        from urllib.parse import urljoin
        cand = urljoin(url, m.group(1).strip())
        if cand.startswith(("http://", "https://")):
            final_url = cand
    return {"title": title, "url": final_url, "text": text,
            "images": _page_images(html, url)}


def _headless_fetch(exe, name, url, max_chars, mobile):
    """后台无头抓取：不建窗口、不抢焦点；失败抛 BrowserFetchError。"""
    before = _front_app()
    with tempfile.TemporaryDirectory(prefix="nailongpet_headless_") as profile:
        args = _headless_args(exe, url, profile, mobile)
        try:
            result = subprocess.run(args, capture_output=True, text=True,
                                    timeout=_HEADLESS_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise BrowserFetchError("浏览器后台读取超时") from exc
        except OSError as exc:
            raise BrowserFetchError("无法启动浏览器后台进程：%s" % exc) from exc
    try:
        _restore_focus(before, name)
    except Exception:
        pass
    if result.returncode:
        detail = (result.stderr or "").strip().splitlines()
        tail = detail[-1] if detail else "退出码 %d" % result.returncode
        raise BrowserFetchError("浏览器后台读取失败：%s" % tail[:200])
    html = result.stdout or ""
    if len(html) < _MIN_HTML:
        raise BrowserFetchError("浏览器后台未取得页面内容")
    page = _page_from_html(html, url)
    if page is None:
        raise BrowserFetchError("页面正文为空或无法解析")
    if max_chars:
        page["text"] = page["text"][:max_chars]
    return page


# ---------------------------------------------------------------------------
# 通道二：可见无痕窗口（AppleScript，用户明确选择时才用）
# ---------------------------------------------------------------------------

def _q(value):
    """转义 AppleScript 字符串；不允许源码中出现裸控制字符。"""
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise BrowserFetchError("AppleScript 字符串包含不允许的控制字符")
    return '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')


def _chromium_script(app, url, js):
    """只生成访问已核验窗口的脚本，不创建或选择已有窗口。"""
    return (
        'tell application %s\n'
        '  set w to window id windowId\n'
        '  if mode of w is not incognito then error "窗口不再处于无痕模式" number -27001\n'
        '  set t to active tab of w\n'
        '  set URL of t to %s\n'
        '  set rs to execute t javascript %s\n'
        '  repeat %s times\n'
        '    if rs is "complete" then exit repeat\n'
        '    delay 0.4\n'
        '    set rs to execute t javascript %s\n'
        '  end repeat\n'
        '  set prevLen to -1\n'
        '  repeat %s times\n'
        '    delay 0.5\n'
        '    set curLen to (execute t javascript %s) as integer\n'
        '    if curLen = prevLen and curLen > 100 then exit repeat\n'
        '    set prevLen to curLen\n'
        '  end repeat\n'
        '  return execute t javascript %s\n'
        'end tell'
    ) % (_q(app), _q(url), _q(_JS_READY), _READY_TRIES, _q(_JS_READY),
         _STABLE_TRIES, _q(_JS_LEN), _q(js))


def _safari_script(url, js):
    raise BrowserFetchError("Safari 无法可靠创建并核验隔离的隐私窗口，暂不支持")


def _run(script, timeout=_OSA_TIMEOUT):
    """执行有时限的 AppleScript，保留可识别的权限及运行错误。"""
    try:
        result = subprocess.run(["osascript", "-e", script], capture_output=True,
                                text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise BrowserFetchError("浏览器 AppleScript 执行超时") from exc
    except OSError as exc:
        raise BrowserFetchError("无法执行 osascript：%s" % exc) from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "未知错误").strip()
        lower = detail.lower()
        if (any(code in lower for code in ("(-1743)", "(-1744)", "(-1745)",
                                            "(-10004)", "(-10003)"))
                or "not authorized" in lower or "not permitted" in lower
                or "not allowed" in lower or "permission denied" in lower
                or "javascript from apple events" in lower
                or "javascript through apple events" in lower):
            raise BrowserPermissionError(
                "浏览器自动化或 JavaScript 权限不足；请检查 macOS“隐私与安全性”中的"
                "自动化权限，以及浏览器开发者菜单中的“允许 Apple Events 中的 JavaScript”。"
                "原始错误：%s" % detail)
        raise BrowserFetchError("浏览器 AppleScript 执行失败：%s" % detail)
    return (result.stdout or "").strip()


def _incognito_fetch(name, url, max_chars):
    """在所选 Chromium 浏览器新建无痕窗口读取网页（会弹出窗口）。"""
    import os
    app = _q(name)
    try:
        _run('tell application %s to get version' % app)
    except BrowserPermissionError:
        raise
    except BrowserFetchError as exc:
        raise BrowserFetchError(
            "无法读取浏览器版本；请检查 macOS 自动化权限及浏览器安装状态：%s" % exc) from exc
    # 创建后先取得 id；后续任何步骤失败时只清理该窗口。
    try:
        created = _run(
        'tell application %s\n'
        '  set w to make new window with properties {mode:"incognito"}\n'
        '  try\n'
        '    return id of w\n'
        '  on error errMsg number errNum\n'
        '    try\n'
        '      close w\n'
        '    end try\n'
        '    error errMsg number errNum\n'
        '  end try\n'
        'end tell' % app)
    except BrowserPermissionError:
        raise
    except BrowserFetchError as exc:
        raise BrowserFetchError(
            "无法创建无痕窗口；请检查所选浏览器是否支持该功能，以及 macOS 自动化权限：%s" % exc) from exc
    try:
        window_id = int(created)
    except ValueError as exc:
        raise BrowserFetchError("创建无痕窗口后无法确认窗口标识；请检查浏览器窗口") from exc
    prefix = 'set windowId to %s\n' % window_id
    try:
        try:
            preflight = _run(prefix +
                 'tell application %s\n'
                 '  set w to window id windowId\n'
                 '  if mode of w is not incognito then error "浏览器未创建无痕窗口" number -27001\n'
                 '  set t to active tab of w\n'
                 '  set URL of t to "about:blank"\n'
                 '  return execute t javascript "String(1 + 1)"\n'
                 'end tell' % app)
            if preflight != "2":
                raise BrowserFetchError("JavaScript 预检返回了意外结果")
        except BrowserPermissionError:
            raise
        except BrowserFetchError as exc:
            raise BrowserFetchError(
                "无痕窗口核验或 JavaScript 权限预检失败；请确认浏览器支持无痕窗口，"
                "并检查 macOS 自动化权限及浏览器“允许 Apple Events 中的 JavaScript”设置：%s" % exc) from exc
        output = _run(prefix + _chromium_script(name, url, _EXTRACT_JS))
        page = _parse(output, url)
        if page is None:
            raise BrowserFetchError("页面正文为空或浏览器返回了无法解析的数据")
        if max_chars:
            page["text"] = page["text"][:max_chars]
        return page
    finally:
        active_error = sys.exc_info()[1]
        try:
            _run('tell application %s to close window id %s' % (app, window_id),
                 timeout=_CLEANUP_TIMEOUT)
        except (BrowserPermissionError, BrowserFetchError) as exc:
            if active_error is None:
                raise
            if hasattr(active_error, "add_note"):
                active_error.add_note("关闭所创建的浏览器窗口失败：%s" % exc)


def browser_fetch(url, max_chars=3000, browser=None, headless=True, mobile=False):
    """用明确选择的浏览器读取网页，失败时抛异常。

    headless=True（默认）：后台无头进程，不弹窗口、不抢焦点。
    headless=False：新建可见无痕窗口（用户明确选择「无痕窗口」模式时）。
    mobile=True：JS 重渲染站改用窄视口，更接近手机页效果。
    """
    if not isinstance(browser, str) or not browser.strip():
        raise BrowserFetchError("必须由用户明确选择浏览器，不能自动选择")
    name = _NAMES.get(browser.strip().lower())
    if not name:
        raise BrowserFetchError("不支持的浏览器：%s" % browser)
    if name == "Safari":
        raise BrowserFetchError("Safari 无法可靠创建并核验隔离的隐私窗口，暂不支持")
    if sys.platform != "darwin":
        raise BrowserFetchError("浏览器读取仅支持 macOS")
    if not isinstance(url, str):
        raise BrowserFetchError("网页链接必须是字符串")
    try:
        parsed_url = urlparse(url)
        valid_url = parsed_url.scheme.lower() in ("http", "https") and bool(parsed_url.hostname)
    except ValueError:
        raise BrowserFetchError("无效的网页链接") from None
    if not valid_url:
        raise BrowserFetchError("仅支持有效的 HTTP 或 HTTPS 网页链接")
    _q(url)
    if headless:
        exe = _APP_EXECUTABLES[name]
        if not os.path.isfile(exe):
            raise BrowserFetchError("所选浏览器未安装：%s" % name)
        return _headless_fetch(exe, name, url, max_chars, bool(mobile))
    if (name, "chromium") not in _installed():
        raise BrowserFetchError("所选浏览器未安装：%s" % name)
    return _incognito_fetch(name, url, max_chars)


def _parse(out, url):
    """解析 AppleScript 输出，兼容旧版分隔符；无正文时返回 None。"""
    if not out:
        return None
    try:
        data = json.loads(out)
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        title, final_url, text, images = (data.get("title"), data.get("url"),
                                           data.get("text"), data.get("images"))
        if not all(isinstance(value, str) for value in (title, final_url, text)):
            return None
        if not isinstance(images, list) or not all(isinstance(image, str) for image in images):
            return None
    else:
        if not isinstance(out, str) or "\x02" not in out:
            return None
        head, imgs = out.split("\x02", 1)
        parts = head.split("\x01")
        if len(parts) != 3:
            return None
        title, final_url, text = parts
        images = imgs.split("\x03")
    title, final_url, text = title.strip(), final_url.strip(), text.strip()
    if not text:
        return None
    return {"title": title, "url": final_url or url, "text": text,
            "images": [image for image in images if image.strip()]}
