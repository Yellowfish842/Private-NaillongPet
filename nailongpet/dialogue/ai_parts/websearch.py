import re

from . import browser_fetch
from .http import ChatError, request_with_fallback, requests


def web_search(query, config=None, max_results=5):
    cfg = config or {}
    provider = (cfg.get("search_provider") or "bing").strip().lower()
    key = (cfg.get("search_api_key") or "").strip()
    if provider == "bocha" and key:
        items = _search_bocha(query, key, max_results)
    elif provider == "zhipu" and key:
        items = _search_zhipu(query, key, max_results)
    elif provider == "tavily" and key:
        items = _search_tavily(query, key, max_results)
    else:
        return _free_search(query, max_results)
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _format_results(items):
    import re
    lines = []
    for i, it in enumerate(items):
        title = re.sub(r"\s+", " ", (it.get("title") or "")).strip()
        url = (it.get("url") or "").strip()
        snippet = re.sub(r"\s+", " ", (it.get("snippet") or "")).strip()
        if not title and not url:
            continue
        line = "%d. %s（%s）" % (i + 1, title or "(无标题)", url)
        if snippet:
            line += "\n   摘要：%s" % snippet
        if it.get("weak"):
            line += _WEAK_MARK
        lines.append(line)
    return "\n".join(lines)


def _err_detail(resp):
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error") or data.get("message") or data.get("msg")
            if isinstance(err, dict):
                err = err.get("message")
            if err:
                return str(err)[:120]
    except ValueError:
        pass
    return (resp.text or "").strip()[:120]


def _post_json(url, headers, body, timeout=(8, 15), service="搜索服务"):
    rq = requests
    if rq is None:
        raise ChatError("缺少 requests 库，无法联网搜索")
    try:
        resp = request_with_fallback(rq, "post", url, headers=headers,
                                     json=body, timeout=timeout)
    except rq.exceptions.RequestException as e:
        raise ChatError("%s请求失败：%s" % (service, e))
    if resp.status_code != 200:
        detail = _err_detail(resp)
        raise ChatError("%s返回错误（HTTP %d）%s"
                        % (service, resp.status_code,
                           "：" + detail if detail else ""))
    try:
        return resp.json()
    except ValueError:
        raise ChatError("%s返回了无法解析的数据" % service)


def _search_bocha(query, key, max_results):
    data = _post_json(
        "https://api.bochaai.com/v1/web-search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "freshness": "noLimit",
         "summary": True, "count": max_results},
        service="博查搜索")
    pages = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
    return [{"title": p.get("name"), "url": p.get("url"),
             "snippet": p.get("summary") or p.get("snippet")}
            for p in pages if isinstance(p, dict)]


def _search_zhipu(query, key, max_results):
    data = _post_json(
        "https://open.bigmodel.cn/api/paas/v4/tools",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"tool": "web-search-pro",
         "messages": [{"role": "user", "content": query}],
         "stream": False},
        service="智谱搜索")
    items = []
    for choice in data.get("choices") or []:
        msg = (choice.get("message") or {}) if isinstance(choice, dict) else {}
        for tc in msg.get("tool_calls") or []:
            for r in (tc.get("search_result") or []):
                if isinstance(r, dict):
                    items.append({"title": r.get("title"),
                                  "url": r.get("link"),
                                  "snippet": r.get("content")})
    return items


def _search_tavily(query, key, max_results):
    data = _post_json(
        "https://api.tavily.com/search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "max_results": max_results},
        service="Tavily搜索")
    return [{"title": r.get("title"), "url": r.get("url"),
             "snippet": r.get("content")}
            for r in data.get("results") or [] if isinstance(r, dict)]


def _free_search(query, max_results):
    for engine in (_search_bing, _search_bing_rss, _search_360):
        try:
            text = engine(query, max_results)
        except ChatError:
            continue
        if text:
            return text
    return ""


def _search_bing_rss(query, max_results):
    items = _bing_rss_fetch(query, max_results + _FETCH_EXTRA)
    if _looks_degraded(items, query):
        return ""
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _bing_rss_fetch(query, max_results):
    rq = requests
    if rq is None:
        raise ChatError("缺少 requests 库，无法联网搜索")
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = request_with_fallback(
            rq, "get", "https://www.bing.com/search",
            params={"q": query, "format": "rss", "mkt": "zh-CN"},
            headers=headers, timeout=(8, 15))
    except rq.exceptions.RequestException as e:
        raise ChatError("搜索请求失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("搜索服务返回错误（HTTP %d）" % resp.status_code)
    items = []
    for blk in re.findall(r"<item>(.*?)</item>", resp.text or "", re.S):
        t = re.search(r"<title>(.*?)</title>", blk, re.S)
        l = re.search(r"<link>(.*?)</link>", blk, re.S)
        d = re.search(r"<description>(.*?)</description>", blk, re.S)
        title = _html_to_text(t.group(1)) if t else ""
        url = (l.group(1).strip() if l else "")
        snippet = _html_to_text(d.group(1)) if d else ""
        if not title or not url.startswith("http"):
            continue
        items.append({"title": title, "url": url, "snippet": snippet})
        if len(items) >= max_results:
            break
    return items


def _search_360(query, max_results):
    items = _so360_fetch(query, max_results + _FETCH_EXTRA)
    if _looks_degraded(items, query):
        return ""
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _so360_fetch(query, max_results):
    rq = requests
    if rq is None:
        raise ChatError("缺少 requests 库，无法联网搜索")
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = request_with_fallback(
            rq, "get", "https://www.so.com/s",
            params={"q": query}, headers=headers, timeout=(8, 15))
    except rq.exceptions.RequestException as e:
        raise ChatError("搜索请求失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("搜索服务返回错误（HTTP %d）" % resp.status_code)
    text = resp.text or ""
    items = []
    for m in re.finditer(
            r'<h3[^>]*class="[^"]*res-title[^"]*"[^>]*>\s*'
            r'<a[^>]+href="(http[^"]+)"[^>]*>(.*?)</a>', text, re.S):
        url = m.group(1)
        title = _html_to_text(m.group(2))
        if not title:
            continue
        items.append({"title": title, "url": url, "snippet": ""})
        if len(items) >= max_results:
            break
    return items


_FETCH_EXTRA = 5


def _search_bing(query, max_results):
    items = _bing_fetch(query, max_results + _FETCH_EXTRA)
    for fb in _fallback_queries(query):
        if not _looks_degraded(items, query):
            break
        retry = _bing_fetch(fb, max_results + _FETCH_EXTRA)
        if retry:
            items = retry
    if _looks_degraded(items, query):
        return ""
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _query_terms(query):
    kw = _keyword_query(query).lower()
    words = [w for w in kw.split() if len(w) >= 2]
    meaningful = [w for w in words if not w.isdigit()]
    if meaningful:
        words = meaningful
    bigrams, trigrams = set(), set()
    for w in words:
        for i in range(len(w) - 1):
            bigrams.add(w[i:i + 2])
        for i in range(len(w) - 2):
            trigrams.add(w[i:i + 3])
    return words, bigrams, trigrams


def _item_relevant(item, words, bigrams, trigrams):
    blob = "%s %s" % (item.get("title") or "", item.get("snippet") or "")
    blob = blob.lower()
    if any(w in blob for w in words):
        return True
    if any(g in blob for g in trigrams):
        return True
    need = 3 if len(bigrams) >= 6 else 2
    return sum(1 for g in bigrams if g in blob) >= need


def _relevant_items(items, query):
    words, bigrams, trigrams = _query_terms(query)
    if not words and not bigrams:
        return list(items)
    return [it for it in items
            if _item_relevant(it, words, bigrams, trigrams)]


_WEAK_MARK = "（疑似不相关：与查询关键词重合度低，引用前请核实）"

_WEAK_SCORE = 0.34


def _score_item(item, words, bigrams, trigrams):
    blob = "%s %s" % (item.get("title") or "", item.get("snippet") or "")
    blob = blob.lower()
    if not blob.strip():
        return 0.0
    ratios = []
    if words:
        ratios.append(sum(1 for w in words if w in blob) / len(words))
    if trigrams:
        ratios.append(sum(1 for g in trigrams if g in blob) / len(trigrams))
    if bigrams:
        ratios.append(0.6 * sum(1 for g in bigrams if g in blob)
                      / len(bigrams))
    return min(1.0, max(ratios)) if ratios else 1.0


def _annotate_weak(items, query):
    words, bigrams, trigrams = _query_terms(query)
    if not words and not bigrams or len(items) < 2:
        return list(items)
    out = []
    for it in items:
        if _score_item(it, words, bigrams, trigrams) < _WEAK_SCORE:
            it = dict(it)
            it["weak"] = True
        out.append(it)
    return out


def _fallback_queries(query):
    out = []
    kw = _keyword_query(query)
    if kw != query:
        out.append(kw)
    base = kw if kw != query else query
    if len(base) > 4:
        short = _keyword_query(base[:-2]).strip()
        if short and short not in out and short != query:
            out.append(short)
    return out


def _looks_degraded(items, query):
    if not items:
        return True
    return not _relevant_items(items, query)


_BING_FILLER_WORDS = (
    "请问", "帮忙", "帮我", "告诉我", "查一下", "查询", "搜一下",
    "怎么样", "怎样", "如何", "哪些", "什么", "多少", "多少度", "几度",
    "为什么", "是什么", "有哪些", "有没有", "是不是", "好不好",
    "现在", "今天吗", "最近", "最新",
    "的", "了", "吗", "呢", "吧", "啊", "呀",
)


def _keyword_query(query):
    import re
    q = re.sub(r"[，。？！、：；·…,.!??:;\"'“”‘’（）()【】\[\]]+", " ", query)
    for w in _BING_FILLER_WORDS:
        q = q.replace(w, " ")
    parts = [p for p in q.split() if p]
    kw = " ".join(parts).strip()
    return kw or query


def _bing_fetch(query, max_results):
    rq = requests
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = request_with_fallback(
            rq, "get", "https://cn.bing.com/search",
            params={"q": query, "setlang": "zh-hans"},
            headers=headers,
            timeout=(8, 15),
        )
    except rq.exceptions.RequestException as e:
        raise ChatError("搜索请求失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("搜索服务返回错误（HTTP %d）" % resp.status_code)

    import re
    from urllib.parse import unquote
    text = resp.text

    def _strip_tags(html):
        return _html_to_text(html or "")

    items = []
    for block in re.finditer(r'<li class="b_algo".*?</li>', text, re.S):
        frag = block.group(0)
        m = re.search(r"<h2[^>]*>\s*<a[^>]+href=\"(http[^\"]+)\"[^>]*>"
                      r"(.*?)</a>", frag, re.S)
        if not m:
            continue
        url = m.group(1)
        title = _strip_tags(m.group(2))
        if "bing.com/ck" in url:
            um = (re.search(r"uddg=([^&]+)", url)
                  or re.search(r"[?&]u=([^&]+)", url))
            if um:
                url = unquote(um.group(1))
        snippet = ""
        for pm in re.finditer(
                r'class="[^"]*(?:b_lineclamp|b_caption[^"]*)"[^>]*>(.*?)</p>',
                frag, re.S):
            s = _strip_tags(pm.group(1))
            if len(s) > len(snippet):
                snippet = s
        if not title:
            continue
        items.append({"title": title, "url": url, "snippet": snippet})
        if len(items) >= max_results:
            break
    return items


def _html_to_text(html):
    import re
    _ascii = re.compile(r"[A-Za-z0-9]")
    html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1\s*>",
                  " ", html, flags=re.S | re.I)
    m = re.search(r"<body[^>]*>(.*)</body\s*>", html, re.S | re.I)
    if m:
        html = m.group(1)

    def _tag_sub(m):
        s, e = m.span()
        prev = html[s - 1] if s > 0 else " "
        nxt = html[e] if e < len(html) else " "
        if _ascii.match(prev) and _ascii.match(nxt):
            return " "
        return ""

    text = re.sub(r"<[^>]+>", _tag_sub, html)
    text = (text.replace("&nbsp;", " ").replace("&ensp;", " ")
                .replace("&emsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').replace("&#0183;", "·")
                .replace("&#183;", "·"))
    return re.sub(r"\s+", " ", text).strip()


LAST_PAGE_IMAGES = []

_IMG_SRC_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)
_OG_IMAGE_RES = (
    re.compile(r"<meta[^>]+property=[\"']og:image[\"'][^>]+"
               r"content=[\"']([^\"']+)[\"']", re.I),
    re.compile(r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+"
               r"property=[\"']og:image[\"']", re.I),
)
_IMG_SRC_SKIP = ("data:", "javascript:")


def _page_images(html, base_url, cap=3):
    from urllib.parse import urljoin
    urls = []
    for rx in _OG_IMAGE_RES:
        m = rx.search(html or "")
        if m:
            u = urljoin(base_url, m.group(1).strip())
            if u not in urls:
                urls.append(u)
    for m in _IMG_SRC_RE.finditer(html or ""):
        if len(urls) >= cap:
            break
        raw = m.group(1).strip()
        if raw.lower().startswith(_IMG_SRC_SKIP):
            continue
        low = raw.lower().split("?")[0]
        if low.endswith((".svg", ".ico")):
            continue
        u = urljoin(base_url, raw)
        if u not in urls:
            urls.append(u)
    return [u for u in urls if u.startswith(("http://", "https://"))][:cap]


def _page_to_text(page, max_chars):
    LAST_PAGE_IMAGES[:] = [u for u in page.get("images") or []
                           if u.startswith(("http://", "https://"))]
    title = (page.get("title") or "").strip()
    text = (page.get("text") or "").strip()
    body = "%s\n%s" % (title, text) if title else text
    if max_chars:
        body = body[:max_chars]
    return body


def _fetch_page_text(url, max_chars=3000, config=None):
    if not url.startswith(("http://", "https://")):
        raise ChatError("不是有效的网页链接")
    LAST_PAGE_IMAGES[:] = []
    mode = str((config or {}).get("browser_read_mode") or "off").strip().lower()
    headless = mode.endswith("-bg")
    base_mode = mode[:-3] if headless else mode
    enabled = base_mode in ("edge", "chrome", "quark")

    last_error = None
    try:
        if requests is None:
            raise ChatError("缺少 requests 库，无法读取网页")
        body = _requests_page_text(url, None)
    except ChatError as e:
        body = ""
        last_error = e

    if enabled and (last_error is not None or len(body.strip()) < 160
                    or browser_fetch.prefer_browser(url)):
        try:
            page = browser_fetch.browser_fetch(url, max_chars=None,
                                               browser=base_mode,
                                               headless=headless,
                                               mobile=browser_fetch.prefer_browser(url))
            if page and (page.get("text") or "").strip():
                if len((page.get("text") or "").strip()) >= len(body.strip()):
                    return _page_to_text(page, max_chars)
                browser_error = "浏览器取得的正文比普通请求更短"
            else:
                browser_error = "浏览器未取得可读正文"
        except browser_fetch.BrowserPermissionError as e:
            if body:
                fallback = "普通请求仅取得可能不完整的内容：\n%s" % (
                    body[:max_chars] if max_chars is not None else body)
            else:
                fallback = "普通请求失败（%s），未取得正文" % last_error
            e.requests_fallback = fallback
            raise
        except Exception as e:
            browser_error = str(e)
        if body:
            body = ("【浏览器读取失败：%s；以下为普通请求结果，可能不完整】\n%s"
                    % (browser_error, body))
        else:
            raise ChatError("普通请求失败（%s）；浏览器读取失败（%s）"
                            % (last_error, browser_error))
    if last_error is not None and not body:
        raise last_error
    return body[:max_chars] if max_chars is not None else body


def _requests_page_text(url, max_chars):
    rq = requests
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = request_with_fallback(rq, "get", url, headers=headers,
                                     timeout=(5, 10))
    except rq.exceptions.RequestException as e:
        raise ChatError("网页打开失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("网页返回错误（HTTP %d）" % resp.status_code)
    if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
        try:
            resp.encoding = resp.apparent_encoding
        except Exception:
            pass
    raw = (resp.text or "").strip()
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if "json" in ctype or raw[:1] in "{[":
        LAST_PAGE_IMAGES[:] = []
        cap = max_chars if max_chars is not None else 20000
        return raw[:cap]
    try:
        LAST_PAGE_IMAGES[:] = _page_images(resp.text, url)
    except Exception:
        LAST_PAGE_IMAGES[:] = []
    text = _html_to_text(resp.text)
    if not text:
        raise ChatError("这个页面没有可读的正文文字")
    if max_chars is not None:
        text = text[:max_chars]
    return text
