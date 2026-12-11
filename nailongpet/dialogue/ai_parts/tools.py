import hashlib
import json
import re
import tempfile
import time
from pathlib import Path

from .http import ChatError
from .imgfetch import (download_image_ex, embed_hint, image_dims,
                       register_preview)
from .browser_fetch import BrowserPermissionError
from .websearch import (LAST_PAGE_IMAGES, _fetch_page_text,
                        web_search)

BROWSER_PERMISSION_MARKER = "【BROWSER_PERMISSION_ERROR】"


LAST_FETCHED_IMAGE = []


SPILL_DIR = Path(tempfile.gettempdir()) / "nailongpet_spill"
SPILL_MAX_CHARS = 12000
SPILL_PAGE_CHARS = 10000
SPILL_TTL_HOURS = 24


def _spill_save(text):
    try:
        if len(text) <= SPILL_MAX_CHARS:
            return None, 0
        SPILL_DIR.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for old in SPILL_DIR.glob("*.txt"):
            try:
                if now - old.stat().st_mtime > SPILL_TTL_HOURS * 3600:
                    old.unlink()
            except OSError:
                pass
        key = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
        path = SPILL_DIR / (key + ".txt")
        path.write_text(text, encoding="utf-8")
        return str(path), len(text)
    except OSError:
        return None, 0


def _tool_web_search(args, config):
    query = str(args.get("query") or "").strip()
    if not query:
        return None
    try:
        result = web_search(query, config)
    except (ChatError, Exception) as e:
        return ("搜索后端失败（%s）。这不是终点：换关键词（精简核心词、"
                "中文换英文）重试，或用 read_webpage 直接打开已知的权威"
                "站点/公开数据接口；多种姿势都失败，再退回已有知识作答"
                "并注明未验证。" % e)
    if not result:
        return ("没有搜到相关结果。换姿势再试：更简短的核心词（如「杭州"
                "明天天气」而不是完整句子）、英文关键词、或改用 "
                "read_webpage 直接打开你知道的权威网站/公开数据接口页面"
                "（天气/图库/官网类站点常能直达）。都试过仍没有，才凭"
                "已有知识回答并注明信息可能过时；宁可直接说明没查到，"
                "也不要把不相关的网页当成引用来源。")
    return "【%s 的网络搜索结果】\n%s" % (time.strftime("%Y-%m-%d"), result)


def _tool_read_webpage(args, config):
    url = str(args.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    LAST_PAGE_IMAGES[:] = []
    try:
        text = _fetch_page_text(url, max_chars=None, config=config)
    except BrowserPermissionError as e:
        LAST_PAGE_IMAGES[:] = []
        return ("%s 浏览器读取失败：%s。普通网页请求的回退情况：%s。"
                "请明确告知用户浏览器权限不足及上述回退情况，不要声称浏览器读取成功；"
                "可检查 macOS 自动化权限和浏览器 Apple Events JavaScript 权限。"
                % (BROWSER_PERMISSION_MARKER, e,
                   getattr(e, "requests_fallback", "未取得可用正文")))
    except (ChatError, Exception) as e:
        LAST_PAGE_IMAGES[:] = []
        return ("网页读取失败（%s）。先换一个结果链接再读，或直接打开"
                "该站官网/公开数据接口；仍读不到，才依据搜索摘要回答并"
                "注明未读到原文。" % e)
    page_imgs = [u for u in LAST_PAGE_IMAGES if u != url][:6]
    LAST_PAGE_IMAGES[:] = []
    img_note = embed_hint(page_imgs) if page_imgs else ""
    spill_path, total = _spill_save(text)
    if spill_path is None:
        return "【网页内容 %s】\n%s%s" % (url, text, img_note)
    head = text[:SPILL_MAX_CHARS]
    hint = ("（本页全文共约 %d 字，上面只是开头部分。要看后续内容，"
            "调用 read_spill 工具读取：path=%s，offset=%d；"
            "每次读完它会给新的 offset。）" % (total, spill_path,
                                             SPILL_MAX_CHARS))
    return "【网页内容 %s】\n%s\n\n%s%s" % (url, head, hint, img_note)


def _tool_read_spill(args, config):
    path = str(args.get("path") or "").strip()
    if not path:
        return None
    try:
        p = Path(path).resolve()
    except OSError:
        return "路径无效。"
    if p.parent != SPILL_DIR.resolve() or not p.is_file():
        return "路径无效或文件不存在（只允许读取本工具自己保存的临时文件）。"
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        return "读取失败（%s）。请基于已读内容回答。" % e
    try:
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    window = text[offset:offset + SPILL_PAGE_CHARS]
    if not window:
        return "已经读到文件末尾，没有更多内容了。请基于已读内容作答。"
    out = "【网页内容（第 %d–%d 字 / 共 %d 字）】\n%s" % (
        offset + 1, offset + len(window), len(text), window)
    if offset + len(window) < len(text):
        out += "\n\n（未完，用 read_spill 继续读：path=%s，offset=%d）" % (
            path, offset + len(window))
    return out


def _tool_fetch_image(args, config):
    url = str(args.get("url") or "").strip()
    full_url = str(args.get("full_url") or "").strip()
    LAST_FETCHED_IMAGE[:] = []
    if not url.startswith(("http://", "https://")):
        return None
    path, reason = download_image_ex(url)
    if path is None:
        return ("【图片校验失败】%s → %s。\n这不是终点：换下一个候选直链"
                "继续调 fetch_image 校验（可用 read_webpage 打开壁纸合集、"
                "图片搜索类页面从「配图直链」里挑新的，也可换关键词重新"
                "搜索找别的图源站点）。找壁纸常要连续试三五个来源才命中，"
                "不要失败一两次就放弃，也不要把没校验通过的链接写进回答。"
                % (url, reason))
    dims = image_dims(path)
    size_mb = 0.0
    try:
        size_mb = Path(path).stat().st_size / 1048576
    except OSError:
        pass
    LAST_FETCHED_IMAGE[:] = [path]
    dim_text = ("%d×%d" % dims) if dims else "尺寸未知"
    full_note = ""
    if full_url.startswith(("http://", "https://")):
        register_preview(url, full_url)
        full_note = ("\n原图直链已登记（%s）：回答里 ![描述](%s) 嵌这张"
                     "校验过的图即可，用户悬停图标预览、点「⬇ 下载」才"
                     "下载原图，你不必也不要把原图整张下载一遍。"
                     % (full_url, url))
    return ("【图片校验通过】该直链真实可下载：%s（%s，%.1f MB）。"
            "程序马上会把这张图的本体发给你过目——亲眼确认画面内容就是"
            "用户要的（人物/画风/清晰度达标）后，再用 ![一句话描述](%s) "
            "写进回答；不满意就换直链再校验。%s" % (url, dim_text, size_mb,
                                                url, full_note))


def _tool_webpage_def():
    return {
        "web_search": {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": (
                    "联网搜索引擎。当用户的问题涉及新闻、时事、价格、"
                    "最新动态等你不确定或知识可能过时的内容时，先调用它"
                    "搜索，再依据结果回答。天气、时间、课表等本地工具"
                    "能查的问题不要用本工具（天气用 get_weather）。"
                    "闲聊、创作、常识类问题不要调用。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "搜索关键词（从用户问题里提炼，中英文均可）",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        "read_webpage": {
            "type": "function",
            "function": {
                "name": "read_webpage",
                "description": (
                    "打开一个网页并读取它的正文文字。当搜索结果的摘要里没有"
                    "你需要的具体数据（如温度数值、价格、比分、课程表、详细"
                    "内容）时，用搜索结果里的链接调用它获取页面全文。"
                    "也支持直接打开返回 JSON 的数据接口链接（如开放天气"
                    "API），返回原始数据文本，可直接从中读取数值。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "要读取的网页链接（http/https 开头）",
                        },
                    },
                    "required": ["url"],
                },
            },
        },
        "read_spill": {
            "type": "function",
            "function": {
                "name": "read_spill",
                "description": (
                    "继续读取之前 read_webpage 保存的网页全文的后续部分。"
                    "当 read_webpage 的结果提示「未完」时，用它给出的 "
                    "path 和 offset 调用本工具继续读，直到读完或够用为止。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "read_webpage 结果里给出的 path",
                        },
                        "offset": {
                            "type": "integer",
                            "description": "从全文第几个字开始读（上次结果里给出）",
                        },
                    },
                    "required": ["path"],
                },
            },
        },
        "fetch_image": {
            "type": "function",
            "function": {
                "name": "fetch_image",
                "description": (
                    "下载并校验一个图片直链：真实下载、报告格式与尺寸，"
                    "并把图片本体发回给你亲眼确认画面内容。要找壁纸、"
                    "插画、照片给用户时，每个准备写进回答的直链都必须先"
                    "用它校验；校验失败会给出具体原因，换下一个直链继续"
                    "试（这是正常过程，不是失败终点）。不要凭印象编造"
                    "直链，只用工具结果给出的图片链接。图库 API 同时有"
                    "缩略图和原图时（如 safebooru 的 preview_url/file_url、"
                    "wallhaven 的 thumbnails），url 传缩略图直链、"
                    "full_url 传原图直链：预览走小图省流量，用户在回答里"
                    "点图才下载原图。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "图片直链（http/https 开头，指向图片文件本身；有缩略图时优先传缩略图直链）",
                        },
                        "full_url": {
                            "type": "string",
                            "description": "对应的原图直链（url 传缩略图时必填；程序登记映射，用户点回答里的「⬇ 下载」才下载原图）",
                        },
                    },
                    "required": ["url"],
                },
            },
        },
    }


_TOOLS = _tool_webpage_def()
TOOLS = {
    "web_search": {
        "definition": _TOOLS["web_search"],
        "handler": _tool_web_search,
        "timeout_s": 20,
        "status": "正在搜索: {query}",
        "invalid_msg": "参数无效：web_search 需要 query 关键词。请修正参数重试。",
        "collect_sources": True,
    },
    "read_webpage": {
        "definition": _TOOLS["read_webpage"],
        "handler": _tool_read_webpage,
        "timeout_s": 15,
        "status": "正在读取网页正文…",
        "invalid_msg": "链接无效。请用搜索结果里 http/https 开头的完整链接。",
        "collect_sources": False,
    },
    "read_spill": {
        "definition": _TOOLS["read_spill"],
        "handler": _tool_read_spill,
        "timeout_s": 5,
        "status": "继续读取网页全文…",
        "invalid_msg": "参数无效：read_spill 需要 read_webpage 结果里给出的 path。",
        "collect_sources": False,
    },
    "fetch_image": {
        "definition": _TOOLS["fetch_image"],
        "handler": _tool_fetch_image,
        "timeout_s": 20,
        "status": "正在下载并校验图片…",
        "invalid_msg": "参数无效：fetch_image 需要 http/https 开头的图片直链 url。",
        "collect_sources": False,
    },
}


WEB_TOOL_NAMES = frozenset({"web_search", "read_webpage", "read_spill",
                            "fetch_image"})


def tool_definitions(include_web=True):
    from .local_tools import python_env_hint
    env_hint = python_env_hint()
    out = []
    for name, spec in TOOLS.items():
        if not include_web and name in WEB_TOOL_NAMES:
            continue
        d = spec["definition"]
        if name == "run_python":
            fn = dict(d.get("function") or {})
            fn["description"] = (fn.get("description") or "") + env_hint
            d = dict(d, function=fn)
        out.append(d)
    return out


from .local_tools import LOCAL_TOOLS
from .canvas_tools import CANVAS_TOOLS
TOOLS.update(LOCAL_TOOLS)
TOOLS.update(CANVAS_TOOLS)


def _canonical_args(raw):
    if raw is None:
        return ""
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return str(raw or "")
    if not isinstance(obj, (dict, list)):
        return str(obj)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


MAX_SEARCH_ROUNDS = 16
TOTAL_TOOL_CAP = 64


def _extract_sources(result_text, cap=8):
    import re
    sources = []
    for m in re.finditer(r"^\s*\d+\.\s*(.*?)（(https?://[^）]+)）",
                         result_text, re.M):
        sources.append({"title": m.group(1).strip(),
                        "url": m.group(2).strip()})
        if len(sources) >= cap:
            break
    return sources


def _renumber_results(result_text, start):
    import re
    counter = {"n": start}

    def _sub(_m):
        counter["n"] += 1
        return "%d. " % counter["n"]

    return re.sub(r"(?m)^\d+\.\s", _sub, result_text)


_USED_URL_RE = re.compile(
    r"https?://[^\s（）()【】\[\]{}<>\"'，。；、！？…·]+", re.I)

_MD_LINK_RE = re.compile(
    r"!?\[([^\]\n]{1,100})\]\(\s*(?:https?://[^)\s]+)\s*\)")

_REF_HEADER_WORDS = frozenset((
    "参考资料", "参考来源", "参考链接", "参考文档", "参考书目", "参考文献",
    "引用来源", "引用链接", "来源链接", "相关链接",
    "参考", "引用", "来源", "出处", "链接",
    "数据来源", "信息来源", "资料来源", "内容来源",
    "references", "reference", "sources", "source",
))
_REF_HEADER_PREFIX_RE = re.compile(
    r"^(?:#{1,6}\s*|[-*>•]+\s*|\d{1,2}\s*[.、)]\s*"
    r"|[一二三四五六七八九十]+\s*[、.]\s*)+")


def _is_ref_header(line):
    s = (line or "").strip()
    s = _REF_HEADER_PREFIX_RE.sub("", s)
    s = s.rstrip(":： \t")
    s = s.strip("*_`【】[]()（）")
    if not s or len(s) > 10:
        return False
    return s.lower() in _REF_HEADER_WORDS


_URL_LINE_RE = re.compile(
    r"^(?:[-*•]\s*|\d{1,2}\s*[.、)]\s*|[［\[]\d{1,2}[］\]]\s*"
    r"|(?:参考|来源|引用|链接|出处|原文)\s*[:：]\s*)*"
    r"https?://\S+?[。．，,;；！？]?\s*$", re.I)
_MD_LINK_LINE_RE = re.compile(
    r"^(?:[-*•]\s*|\d{1,2}\s*[.、)]\s*|[［\[]\d{1,2}[］\]]\s*)*"
    r"!?\[[^\]\n]{1,100}\]\(\s*https?://[^)\s]+\s*\)"
    r"[。．，,;；！？]?\s*$")


def strip_answer_links(text):
    if not text:
        return text
    lines = text.split("\n")
    for i in range(len(lines) - 1, 0, -1):
        if _is_ref_header(lines[i]):
            after = [l for l in lines[i + 1:] if l.strip()]
            if after and all(_USED_URL_RE.search(l)
                             or len(l.strip()) <= 40 for l in after):
                lines = lines[:i]
            break
    while lines and (not lines[-1].strip()
                     or _URL_LINE_RE.match(lines[-1].strip())
                     or (_MD_LINK_LINE_RE.match(lines[-1].strip())
                         and not lines[-1].strip().startswith("!["))
                     ):
        lines.pop()
    text = "\n".join(lines)

    def _md_link_sub(m):
        if m.group(0).startswith("!"):
            return m.group(0)
        label = (m.group(1) or "").strip()
        if re.fullmatch(r"\d{1,2}", label):
            return "[%s]" % label
        return label

    text = _MD_LINK_RE.sub(_md_link_sub, text)
    return text.rstrip()


def _cited_numbers(text):
    return {int(m.group(1))
            for m in re.finditer(r"(?<!!)[\[［](\d{1,2})[\]］]",
                                 text or "")}


def _norm_url(u):
    return str(u or "").strip().rstrip("/").lower()


def filter_useful_sources(sources, reply_text, read_urls=(), cap=8):
    items = [s for s in (sources or [])
             if isinstance(s, dict) and str(s.get("url") or "").strip()]
    if not items:
        return []
    text = reply_text or ""
    cited = _cited_numbers(text)
    in_text = {_norm_url(u) for u in _USED_URL_RE.findall(text)}
    reads = {_norm_url(u) for u in (read_urls or []) if u}

    def _with_n(s, i):
        out = dict(s)
        out["n"] = i + 1
        return out

    tier1 = [_with_n(s, i) for i, s in enumerate(items)
             if (i + 1) in cited or _norm_url(s.get("url")) in reads]
    if tier1:
        return tier1[:cap]
    tier2 = [_with_n(s, i) for i, s in enumerate(items)
             if _norm_url(s.get("url")) in in_text]
    if tier2:
        return tier2[:cap]
    return [_with_n(s, i) for i, s in enumerate(items)][:cap]
