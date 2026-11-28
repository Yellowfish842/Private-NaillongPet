"""AI 客户端 · 联网搜索后端：Bing 抓取 / 博查 / 智谱 / Tavily + 读网页。

拆分自 ai_client.py（2026-11-28）。requests 经 http._rq() 回读 facade；
web_search / _fetch_page_text 被 mock.patch.object(ai_client, ...) 替换
时，工具执行体（ai_parts.tools）同样经 facade 解析，替身照常生效。
"""
from .http import ChatError, _rq


# ---------------- 联网搜索后端 ----------------
# 默认走免费 Bing 抓取（无需 Key，质量一般）；在「奶龙的智能大脑」里选择
# 专业搜索服务并填 Key 后，走对应 API（质量与稳定性远好于抓页面）。
# 何时搜索、搜什么关键词，仍由模型自己通过 function calling 决定。

def web_search(query, config=None, max_results=5):
    """联网搜索统一入口：按配置选后端，返回格式化的结果文本。

    失败时抛 ChatError（人话），由 _exec_tool 转成文本反馈给模型，
    模型会自行降级为不搜索直接回答。
    """
    cfg = config or {}
    provider = (cfg.get("search_provider") or "bing").strip().lower()
    key = (cfg.get("search_api_key") or "").strip()
    if provider == "bocha" and key:
        return _search_bocha(query, key, max_results)
    if provider == "zhipu" and key:
        return _search_zhipu(query, key, max_results)
    if provider == "tavily" and key:
        return _search_tavily(query, key, max_results)
    return _search_bing(query, max_results)   # 兜底：没选/没 Key 都走免费 Bing


def _format_results(items):
    """把 [{title,url,snippet}] 统一格式化成喂给模型的文本。"""
    lines = []
    for i, it in enumerate(items):
        title = (it.get("title") or "").strip()
        url = (it.get("url") or "").strip()
        snippet = (it.get("snippet") or "").strip()
        if not title and not url:
            continue
        line = "%d. %s（%s）" % (i + 1, title or "(无标题)", url)
        if snippet:
            line += "\n   摘要：%s" % snippet
        lines.append(line)
    return "\n".join(lines)


def _err_detail(resp):
    """尽量从错误响应里挖出服务端给的说明文字。"""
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
    """POST JSON 并解析响应；网络/HTTP 错误统一转成人话 ChatError。"""
    rq = _rq()
    if rq is None:
        raise ChatError("缺少 requests 库，无法联网搜索")
    try:
        resp = rq.post(url, headers=headers, json=body, timeout=timeout)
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
    """博查 Web Search API（国内直连，结果带 AI 摘要）。"""
    data = _post_json(
        "https://api.bochaai.com/v1/web-search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "freshness": "noLimit",
         "summary": True, "count": max_results},
        service="博查搜索")
    pages = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
    items = [{"title": p.get("name"), "url": p.get("url"),
              "snippet": p.get("summary") or p.get("snippet")}
             for p in pages if isinstance(p, dict)]
    return _format_results(items[:max_results])


def _search_zhipu(query, key, max_results):
    """智谱 web-search-pro 工具接口（国内直连，结果带内容总结）。"""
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
    return _format_results(items[:max_results])


def _search_tavily(query, key, max_results):
    """Tavily Search API（海外，专为 LLM 优化的搜索结果）。"""
    data = _post_json(
        "https://api.tavily.com/search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "max_results": max_results},
        service="Tavily搜索")
    items = [{"title": r.get("title"), "url": r.get("url"),
              "snippet": r.get("content")}
             for r in data.get("results") or [] if isinstance(r, dict)]
    return _format_results(items[:max_results])


def _search_bing(query, max_results):
    """免费兜底：抓 cn.bing.com 搜索页，取标题、链接和摘要。

    按 <li class="b_algo"> 结果块解析：块内 h2>a 是标题+链接，
    b_caption/b_lineclamp 的 <p> 是摘要（2026-11 实测存在，10/页）。
    """
    rq = _rq()
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = rq.get(
            "https://cn.bing.com/search",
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
        # 标题 + 链接（h2 内首个链接）
        m = re.search(r"<h2[^>]*>\s*<a[^>]+href=\"(http[^\"]+)\"[^>]*>"
                      r"(.*?)</a>", frag, re.S)
        if not m:
            continue
        url = m.group(1)
        title = _strip_tags(m.group(2))
        if "bing.com/ck" in url:      # 跳转链接解包
            um = (re.search(r"uddg=([^&]+)", url)
                  or re.search(r"[?&]u=([^&]+)", url))
            if um:
                url = unquote(um.group(1))
        # 摘要：b_caption 内的 <p>（b_lineclamp 行截断样式），取最长段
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
    return _format_results(items)


def _html_to_text(html):
    """HTML → 纯正文文本：去 script/style、去标签、实体解码、空白归一。

    去标签时英文单词边界补空格防粘连；中文边界不留空格
    （搜索摘要的高亮 <b> 标签常把中文词拆散）。纯函数（不联网）。
    """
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


def _fetch_page_text(url, max_chars=3000):
    """抓取网页正文文字（供模型读具体数据：温度/价格/比分等）。

    失败抛 ChatError（人话）；成功返回截断后的正文纯文本。
    """
    rq = _rq()
    if rq is None:
        raise ChatError("缺少 requests 库，无法读取网页")
    if not url.startswith(("http://", "https://")):
        raise ChatError("不是有效的网页链接")
    headers = {
        "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    try:
        resp = rq.get(url, headers=headers, timeout=(5, 10))
    except rq.exceptions.RequestException as e:
        raise ChatError("网页打开失败：%s" % e)
    if resp.status_code != 200:
        raise ChatError("网页返回错误（HTTP %d）" % resp.status_code)
    if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
        # 中文页 header 常缺 charset：按内容嗅探，避免乱码
        try:
            resp.encoding = resp.apparent_encoding
        except Exception:
            pass
    text = _html_to_text(resp.text)
    if not text:
        raise ChatError("这个页面没有可读的正文文字")
    if max_chars is not None:
        text = text[:max_chars]
    return text
