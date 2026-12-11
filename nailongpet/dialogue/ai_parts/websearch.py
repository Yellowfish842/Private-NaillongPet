"""AI 客户端 · 联网搜索后端：Bing 抓取 / 博查 / 智谱 / Tavily + 读网页。

相关性过滤（2026-11-28）：所有后端的结果统一经 _relevant_items 过滤，
实体降级时混进来的「地名百科/旅游/政府网」类不相关页面整条剔除；
全部被剔除 = 没搜到（返回空串），不再把垃圾结果喂给模型或展示为
引用来源（修复「苍南天气」搜出一堆苍南百科的 bug）。
"""
import re

from . import browser_fetch
from .http import ChatError, request_with_fallback, requests


# ---------------- 联网搜索后端 ----------------
# 默认走免费 Bing 抓取（无需 Key，质量一般）；在「奶龙的智能大脑」里选择
# 专业搜索服务并填 Key 后，走对应 API（质量与稳定性远好于抓页面）。
# 何时搜索、搜什么关键词，仍由模型自己通过 function calling 决定。
#
# 相关性过滤（2026-11-28）：所有后端的结果都会按查询词过滤一遍——
# 实体降级时搜索引擎返回的「地名百科/旅游/政府网」类垃圾页整条剔除；
# 过滤后一条不剩就视为没搜到（返回空串），由 _tool_web_search 提示
# 模型换关键词重试或凭已有知识回答。宁缺毋滥：垃圾结果既误导模型
# 引用，又会以「来源 [1][2]…」的形式展示给用户。

def web_search(query, config=None, max_results=5):
    """联网搜索统一入口：按配置选后端，返回格式化的结果文本。

    失败时抛 ChatError（人话），由 _exec_tool 转成文本反馈给模型，
    模型会自行降级为不搜索直接回答。全部结果都被相关性过滤剔除时
    返回空串（= 没搜到）。
    """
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
        # 兜底：没选/没 Key 走免费多引擎降级链（Bing→BingRSS→360，
        # 内部自带降级重试与相关性过滤）
        return _free_search(query, max_results)
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _format_results(items):
    """把 [{title,url,snippet}] 统一格式化成喂给模型的文本。

    带 weak 标记的条目（_annotate_weak 判定的弱相关结果）在摘要后
    追加「疑似不相关」提示——不剔除（硬过滤已兜底），只提醒模型
    引用前核实，避免「只沾上地名」的页面被当成可靠来源。

    标题/摘要里的换行和连续空白一律折成单空格：bocha/zhipu 的 AI 摘要
    常自带换行，甚至摘要正文里有「1. 2. 3.」这样的编号列表——若原样拼进
    结果文本，tools._renumber_results 的 `(?m)^\\d+\\.\\s` 会把摘要内部的行
    也当成结果重新编号，_extract_sources 还可能把它们误提成来源，最终导致
    回答里的 [n] 引用对不上来源列表。折行从源头消除这个歧义（2026-12-03）。
    """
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
    """博查 Web Search API（国内直连，结果带 AI 摘要）。返回原始 items。"""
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
    """智谱 web-search-pro 工具接口（国内直连，结果带内容总结）。
    返回原始 items。"""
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
    """Tavily Search API（海外，专为 LLM 优化的搜索结果）。返回原始 items。"""
    data = _post_json(
        "https://api.tavily.com/search",
        {"Authorization": "Bearer %s" % key,
         "Content-Type": "application/json"},
        {"query": query, "max_results": max_results},
        service="Tavily搜索")
    return [{"title": r.get("title"), "url": r.get("url"),
             "snippet": r.get("content")}
            for r in data.get("results") or [] if isinstance(r, dict)]


# 免费兜底引擎的抓取函数链（2026-12-11 加固）：单抓 Bing HTML 太脆——
# Bing 改版 / 对无登录态请求随机「实体降级」时整条搜索就废了。改成按
# 顺序尝试多个引擎，任一引擎拿到非降级结果即返回（宁缺毋滥原则不变，
# 见 _search_bing 文档）。顺序按本机境内实测排：
#   1. _bing_fetch    —— cn.bing.com HTML，质量最好，作首选；
#   2. _bing_rss_fetch —— 同查询的 RSS 端点，XML 结构稳定，Bing HTML
#                         改版或被降级时救场；
#   3. _search_360     —— 360 搜索，境内直连可用，中文长尾查询兜底。
# DDG/百度实测在境内无登录态下不可达/跳验证页，故不入链。
def _free_search(query, max_results):
    """多引擎降级链：返回首个「非降级」引擎的结果文本，全失败返回空串。

    每个引擎各自经 _looks_degraded 判定 + _relevant_items 过滤，全被
    过滤视为该引擎降级，继续下一个。全部降级返回空串（= 没搜到，
    由 _tool_web_search 提示模型换词或凭已有知识回答），与原 Bing 单
    引擎的「宁缺毋滥」语义一致。
    """
    for engine in (_search_bing, _search_bing_rss, _search_360):
        try:
            text = engine(query, max_results)
        except ChatError:
            continue        # 单引擎网络/解析失败：换下一个，不惊扰模型
        if text:
            return text
    return ""


def _search_bing_rss(query, max_results):
    """Bing RSS 端点（?format=rss）：XML 结构稳定，抗 Bing HTML 改版。

    与 _search_bing 同源同排序，但走 XML 而非页面 DOM——Bing 改页面
    结构或 HTML 端点被降级时仍能拿到结果。经同样的降级判定与过滤。
    """
    items = _bing_rss_fetch(query, max_results + _FETCH_EXTRA)
    if _looks_degraded(items, query):
        return ""
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _bing_rss_fetch(query, max_results):
    """抓 cn.bing.com 的 RSS 结果并解析 title/link/description 为 items。"""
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
    """360 搜索（www.so.com）：境内直连可用的中文兜底引擎。"""
    items = _so360_fetch(query, max_results + _FETCH_EXTRA)
    if _looks_degraded(items, query):
        return ""
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _so360_fetch(query, max_results):
    """抓 360 搜索结果页并解析标题/链接/摘要为 items。

    结果块以 <h3 class="res-title">…<a href> 为标题+链接；链接多为
    www.so.com/link? 跳转壳，读网页时 requests 会自动跟随，保留原样。
    摘要取块内最长的 <p>/描述文本。
    """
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


# 过滤后想保留的条数之外再多解析的候选数（同一页解析，零额外请求）
_FETCH_EXTRA = 5


def _search_bing(query, max_results):
    """免费兜底：抓 cn.bing.com 搜索页，取标题、链接和摘要。

    按 <li class="b_algo"> 结果块解析：块内 h2>a 是标题+链接，
    b_caption/b_lineclamp 的 <p> 是摘要（2026-11 实测存在，10/页）。

    Bing 免费抓取的坑（2026-11 实测）：对无登录态请求，查询会被
    「实体降级」且**随机发生**——自然语言长句几乎必降（"明天杭州的
    天气怎么样？" → "明天"，搜出鲁迅小说），短关键词也偶发降级
    （"杭州明天天气预报" → "杭州"，搜出百科）。降级时返回一堆不相关
    结果或 0 结果，模型拿不到任何可用链接，永远不会走到 read_webpage
    读正文。修复：判定降级后依次用备选查询重试（压缩版 → 截短版）；
    **全部重试仍降级时返回空串**（= 没搜到，提示模型换词重试），
    不再把不相关结果塞给模型——2026-11-28 之前这里会「保留最后一份
    非空结果」，导致「苍南天气」搜出苍南百科/旅游/政府网并被当成
    引用来源展示（本 bug 的直接根源）。每次抓取多解析几条候选，
    经 _relevant_items 过滤后取前 max_results 条。

    先抓取结果页，再统一过滤实体降级带来的不相关结果。
    """
    items = _bing_fetch(query, max_results + _FETCH_EXTRA)
    for fb in _fallback_queries(query):
        if not _looks_degraded(items, query):
            break
        retry = _bing_fetch(fb, max_results + _FETCH_EXTRA)
        if retry:
            items = retry
    if _looks_degraded(items, query):
        return ""        # 全部降级：宁可不给结果，也不喂不相关网页
    return _format_results(_annotate_weak(
        _relevant_items(items, query)[:max_results], query))


def _query_terms(query):
    """把查询拆成相关性判定用的「词」与 2-gram / 3-gram 集合。

    词 = _keyword_query 压缩后按空格分段（长度 ≥2，小写化），
    供「整词命中」判定（英文词、字母数字组合主要靠它）；
    n-gram 只在每个分段内部取连续片段，不跨空格。纯函数。

    纯数字分段（"2026" 等）默认不算信号（2026-12-11 修复）：摘要里
    到处都是年份/日期，「西交利物浦大学 2026 学费」曾被摘要自带
    "2026年8月4日" 的《西字笔画》页靠数字 2-gram 撞成"相关"，挡住
    了降级重试。整条查询只剩数字时例外保留（如版本号搜索"3.14"），
    否则无任何可判信号。
    """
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
    """单条搜索结果与查询是否相关（启发式，纯函数，不联网）。

    满足任一路径即相关：
    1. 整词命中：某个压缩词完整出现在标题/摘要（英文词主路径）；
    2. 3-gram 命中：查询的任一连续三字片段出现在标题/摘要
       （「天气预报」这类主题词是强信号，百科/旅游页给不出来）；
    3. 2-gram 命中数达标：查询 2-gram ≤4 个时需命中 2 个，
       ≥6 个（长句，地名+时间+主题）需命中 3 个——地名百科的
       标题+摘要常恰好撞上 2 个实体片段（"苍南县…隶属温州市…"
       撞上 苍南/温州），阈值 3 专门挡住这类「只沾地名」的垃圾。
    """
    blob = "%s %s" % (item.get("title") or "", item.get("snippet") or "")
    blob = blob.lower()
    if any(w in blob for w in words):
        return True
    if any(g in blob for g in trigrams):
        return True
    need = 3 if len(bigrams) >= 6 else 2
    return sum(1 for g in bigrams if g in blob) >= need


def _relevant_items(items, query):
    """过滤出与查询相关的结果；实体降级垃圾页整条剔除。

    查询压缩后没有任何可判词（全是单字/空）时不过滤，原样返回。
    """
    words, bigrams, trigrams = _query_terms(query)
    if not words and not bigrams:
        return list(items)
    return [it for it in items
            if _item_relevant(it, words, bigrams, trigrams)]


# 弱相关标注（Agent 化改造 2026-11-29）：通过 _item_relevant 硬过滤的
# 结果里仍有「擦边」条目——只靠一两个地名片段撞线。给这类条目追加
# 「疑似不相关」提示，模型引用前会多一分核实；程序不剔除它们
# （硬过滤已兜底，误删好结果的代价比多一句提示高）。
_WEAK_MARK = "（疑似不相关：与查询关键词重合度低，引用前请核实）"

# 相关度低于该值（0~1）视为弱相关。阈值取「只命中一条弱信号」的量级：
# 整词/3-gram 全中 ≈1，仅 2~3 个片段撞线 ≈0.2~0.3。
_WEAK_SCORE = 0.34


def _score_item(item, words, bigrams, trigrams):
    """单条结果的相关度粗评分（0~1，纯函数）。

    取三路命中率的最大值：整词命中、3-gram 命中、2-gram 命中
    （2-gram 打 0.6 折——它最容易「只沾地名」地误命中）。
    """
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
    """给弱相关条目打 weak 标记（items 为已过滤的相关条目，纯函数）。

    查询没有可判词（全单字/空）或只剩一条结果时不标注——没有对照，
    提示反而会吓退唯一可用的来源。
    """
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
    """降级时的备选查询序列：压缩版 → 截短版（都不含原查询本身）。

    截短 = 压缩后去掉尾部 2 字——中文搜索对短查询更稳（实测
    "杭州明天天气预报" 降级而 "杭州明天天气" 正常）。纯函数。
    """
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
    """判断搜索结果是否被「实体降级」。

    0 结果，或**没有任何一条**通过 _item_relevant 相关性判定 → 降级。
    相关性判定（中文无空格分词，启发式）：
    - 任一压缩词**完整**出现在标题/摘要里 → 相关
      （"主流 大模型" vs "主流大模型盘点"）；
    - 任一 3-gram 命中 → 相关（"天气预报" 等主题词强信号）；
    - 否则数 2-gram：查询片段 ≤4 个时命中 ≥2 个、≥6 个时命中 ≥3 个
      → 相关（"杭州明天天气" vs "杭州天气预报" 命中 杭州/天天/天气）。
    实测降级会整句只留一个实体词（"明天杭州的天气怎么样？" → "明天"
    → 鲁迅小说；"苍南明天天气预报" → "苍南" → 百科/旅游页），此时
    主题词全部落空、仅地名片段撞上一两个——据此识别。
    纯函数，不联网。误判的代价只是多一次请求（重试取优，不比原来差）。
    """
    if not items:
        return True
    return not _relevant_items(items, query)


# 自然语言查询里的疑问词/虚词/语气词：整词剔除后剩下的基本就是关键词。
# 只做整词/整片段替换，不动专有名词内部的字。
_BING_FILLER_WORDS = (
    "请问", "帮忙", "帮我", "告诉我", "查一下", "查询", "搜一下",
    "怎么样", "怎样", "如何", "哪些", "什么", "多少", "多少度", "几度",
    "为什么", "是什么", "有哪些", "有没有", "是不是", "好不好",
    "现在", "今天吗", "最近", "最新",
    "的", "了", "吗", "呢", "吧", "啊", "呀",
)


def _keyword_query(query):
    """把自然语言查询压缩成关键词串（供 Bing 降级后重试）。

    去标点 → 去疑问词/虚词 → 空白归一。压缩后为空则返回原查询
    （调用方比较与原查询是否相同决定要不要重试）。纯函数。
    """
    import re
    q = re.sub(r"[，。？！、：；·…,.!??:;\"'“”‘’（）()【】\[\]]+", " ", query)
    for w in _BING_FILLER_WORDS:
        q = q.replace(w, " ")
    parts = [p for p in q.split() if p]
    kw = " ".join(parts).strip()
    return kw or query


def _bing_fetch(query, max_results):
    """单次 Bing 搜索页抓取与解析；返回 items 列表（可能为空）。"""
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
    return items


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


# ---------------- 页面配图直链（网络图片呈现，2026-11-29） ----------------
# read_webpage 抓正文时顺手把页面配图（og:image 优先，其次正文 <img>）
# 提取出来；_tool_read_webpage 把直链附在工具结果末尾，模型可用
# ![描述](直链) 嵌进回答，程序下载后在气泡里显示。列表原地更新
# （LAST_PAGE_IMAGES[:] = ...）：tools.py 持有的是同一 list 对象引用。
LAST_PAGE_IMAGES = []

_IMG_SRC_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)
_OG_IMAGE_RES = (
    re.compile(r"<meta[^>]+property=[\"']og:image[\"'][^>]+"
               r"content=[\"']([^\"']+)[\"']", re.I),
    re.compile(r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+"
               r"property=[\"']og:image[\"']", re.I),
)
# 跳过内联数据与图标类小图（svg/ico 多为 logo，嵌进回答意义不大）
_IMG_SRC_SKIP = ("data:", "javascript:")


def _page_images(html, base_url, cap=3):
    """从 HTML 里提取配图直链（og:image 优先，其余取正文前几张）。

    相对路径经 urljoin 绝对化；只留 http(s) 直链。尽力而为，不抛异常。
    """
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
    """browser_fetch 结果 → 喂给模型的正文文本（同 _fetch_page_text 格式）。

    配图直链原地写进 LAST_PAGE_IMAGES，供 read_webpage 附给模型嵌图。
    """
    LAST_PAGE_IMAGES[:] = [u for u in page.get("images") or []
                           if u.startswith(("http://", "https://"))]
    title = (page.get("title") or "").strip()
    text = (page.get("text") or "").strip()
    body = "%s\n%s" % (title, text) if title else text
    if max_chars:
        body = body[:max_chars]
    return body


def _fetch_page_text(url, max_chars=3000, config=None):
    """先用 requests；仅用户明确选择浏览器时补取（默认后台静默，不弹窗）。"""
    if not url.startswith(("http://", "https://")):
        raise ChatError("不是有效的网页链接")
    LAST_PAGE_IMAGES[:] = []
    mode = str((config or {}).get("browser_read_mode") or "off").strip().lower()
    headless = mode.endswith("-bg")          # *-bg = 后台静默，不弹窗
    base_mode = mode[:-3] if headless else mode
    enabled = base_mode in ("edge", "chrome", "quark")

    last_error = None
    try:
        if requests is None:
            raise ChatError("缺少 requests 库，无法读取网页")
        # 先保留足够正文再判断，不让调用方的截断长度影响兜底决策。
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
    """requests 直抓正文（原 _fetch_page_text 主体，未改动逻辑）。"""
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
        # 中文页 header 常缺 charset：按内容嗅探，避免乱码
        try:
            resp.encoding = resp.apparent_encoding
        except Exception:
            pass
    raw = (resp.text or "").strip()
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if "json" in ctype or raw[:1] in "{[":
        # JSON 数据接口（如 Open-Meteo 天气 API）：不做 HTML→文本剥离
        # （剥标签会破坏数据结构），截断后原样返回，模型可直接读数值。
        # 联网搜索抽风时模型也能像 Agent 一样直接抓取数据 API 拿准确
        # 数字（2026-12-07 质量升级，对齐 DeepSeek harness 的 web_fetch）。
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
