"""AI 客户端 · 工具注册表：function calling 定义/执行体/来源收集 + 长文落盘。"""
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


# fetch_image 校验成功时放本地路径（同 LAST_PAGE_IMAGES 的模块级回传
# 约定）：ai_client 在 _exec_tool 后读取，把图片本体作为 vision 消息
# 发回给模型亲眼确认——对齐 DeepSeek Harness 的 read_image 感知回路。
LAST_FETCHED_IMAGE = []


# ---------------------------------------------------------------------------
# 工具注册表（优化方案二）：定义 / 执行 / 超时 / 状态提示 / 来源收集
# 集中在一处。新增工具只需在 TOOLS 里加一项，payload 组装与分发自动跟随。
# ---------------------------------------------------------------------------

# 方案四：长网页全文落盘（spill）。read_webpage 只在回复里带开头几段，
# 全文写进临时目录，模型用 read_spill 工具按区间继续读——
# 避免 8k token 截断让模型只看到前 1/3 内容。
SPILL_DIR = Path(tempfile.gettempdir()) / "nailongpet_spill"
# 预算对齐 Agent harness（2026-12-07）：harness 的 web_fetch 一次回传
# 整页，模型一轮就能拿到页面深处表格里的数据；此前 3000/3000 的窗口
# 让模型读深位置要反复调 read_spill，复杂页面常在轮数耗尽前读不到
# 目标数据。头部与翻页窗口各放大一倍上下，token 成本只在真读长页时
# 才多付。
SPILL_MAX_CHARS = 12000     # read_webpage 回复里直接附带的头部字符数
SPILL_PAGE_CHARS = 10000    # read_spill 每次读取的字符数（翻页窗口）
# （v9 各放大一倍：对齐 harness 的 web_fetch 整页回传口径——上下文预算
# 已放宽到 60k，单页资料窗口不再需要按 24k 预算抠着给，深位置表格数据
# 一两轮就能读到）
SPILL_TTL_HOURS = 24        # 落盘文件最长保留时间，过期自动清理


def _spill_save(text):
    """把长文本写入临时目录，返回 (绝对路径, 总字数)；太短不落盘 (None, 0)。

    文件名 = sha1 前 12 位（同内容复用同一文件）；写入前顺手清理
    超过 TTL 的旧文件。落盘失败静默降级（返回 None，调用方退回旧行为）。
    """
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
    """web_search 执行体。返回给模型看的文本；None = 参数无效。"""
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
    """read_webpage 执行体：抓全文 → 落盘 → 回复里带头部 + 续读提示。

    返回给模型看的文本；None = 参数无效。页面里的配图直链（og:image /
    正文 <img>，由 _fetch_page_text 顺手提取进 LAST_PAGE_IMAGES）一并
    附在结果末尾——模型据此可用 ![描述](直链) 把图片嵌进回答，
    程序会下载并在气泡里显示（用户要求 2026-11-29）。
    """
    url = str(args.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    LAST_PAGE_IMAGES[:] = []           # 先清空，防上次抓页残留混入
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
    if spill_path is None:          # 全文不长：直接给全文（旧行为）
        return "【网页内容 %s】\n%s%s" % (url, text, img_note)
    head = text[:SPILL_MAX_CHARS]
    hint = ("（本页全文共约 %d 字，上面只是开头部分。要看后续内容，"
            "调用 read_spill 工具读取：path=%s，offset=%d；"
            "每次读完它会给新的 offset。）" % (total, spill_path,
                                             SPILL_MAX_CHARS))
    return "【网页内容 %s】\n%s\n\n%s%s" % (url, head, hint, img_note)


def _tool_read_spill(args, config):
    """read_spill 执行体：按字符区间读取落盘的网页全文（带路径逃逸守卫）。"""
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
    """fetch_image 执行体：下载图片直链并校验（Agent 感知回路）。

    成功：结果给出格式/尺寸/大小，并把本地路径放进 LAST_FETCHED_IMAGE
    ——ai_client 随后把图片本体经 vision 消息发回，模型亲眼确认画面
    内容后才写进回答。失败：具体原因（HTTP 状态/防盗链假图/超时/超限）
    作为观察回灌，模型换直链再试；壁纸这类任务明确鼓励连续多试。
    """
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
    """web_search / read_webpage / read_spill / fetch_image 的 function 定义。"""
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


# 注册表本体：name → {definition, handler, timeout_s, status, invalid_msg,
# collect_sources}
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


# 联网工具名单：受「联网搜索」开关与联网轮数上限共同约束。
# 其余工具（计算器/课表/记忆等）不依赖联网，恒可用。
# fetch_image 走公网下载，计入联网额度（2026-12-10）。
WEB_TOOL_NAMES = frozenset({"web_search", "read_webpage", "read_spill",
                            "fetch_image"})


def tool_definitions(include_web=True):
    """payload["tools"] 用：注册工具的 OpenAI function 定义列表。

    include_web=False 时只返回本地工具——用户关掉「联网搜索」
    （或联网轮数用尽）后，模型仍能查课表、算数、翻记忆。

    run_python 的定义在出口处追加「真实沙箱环境清单」（local_tools.
    python_env_hint，进程内探测一次并缓存）：注册表里的静态描述不写死
    库名，环境探测失败自动降级为通用提示——模型第一次调用就选对库，
    不再连续撞 ModuleNotFoundError 后手写 SVG 出错（2026-12-10）。
    """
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


# ---------------------------------------------------------------------------
# 本地工具集（2026-11-28，四个梯队）：资料库检索 / 课表 / 时间 / 天气 /
# 计算器 / Python 沙箱 / 词典 / 百科 / 长期记忆。定义与执行体在
# local_tools.py，这里合并进注册表——payload 组装与分发逻辑不变，
# TOOLS 注册表统一维护定义与执行体，新增工具只改一处。
# ---------------------------------------------------------------------------
from .local_tools import LOCAL_TOOLS
TOOLS.update(LOCAL_TOOLS)


def _canonical_args(raw):
    """工具参数规范化成可比较的键：JSON 解析后 sort_keys 重排再序列化。

    解析失败按原字符串处理（等价参数 {"a":1,"b":2} 与参数顺序无关地
    判等）；供方案三「重复工具调用提醒」使用。
    """
    if raw is None:
        return ""
    try:
        obj = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return str(raw or "")
    if not isinstance(obj, (dict, list)):
        return str(obj)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


MAX_SEARCH_ROUNDS = 16  # 一次回复里联网工具（web 三件套）的轮数上限
#                         （2026-12-07 对齐 harness 6 轮；v8 6→10；v9
#                         10→16：与原认真模式 max_tool_rounds 同档，
#                         主流 Agent 单任务工具回合普遍几十轮起步）
TOTAL_TOOL_CAP = 64     # 全部工具轮数的安全兜底（防模型死循环烧 token；
#                         v7 放宽到 24；v8 放到 40；v9 随联网轮 16 +
#                         本地工具轮 + 查证轮 + 续写/重试余量放到 64）


def _extract_sources(result_text, cap=8):
    """从格式化搜索结果文本里提取 [{title, url}]（气泡来源区用）。"""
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
    """把搜索结果文本的「N.」序号改为从 start+1 起的全局续号。

    一次回答里模型可能搜索多轮，而每轮结果原本都从 1 开始编号——
    模型据其写的 [n] 引用无法唯一定位到一条来源。改为跨轮连续编号
    后，「结果里的编号 == self.sources 的序号（1 起）」恒成立，
    回答里的 [n] 才能精确映射到一条来源。纯函数。
    """
    import re
    counter = {"n": start}

    def _sub(_m):
        counter["n"] += 1
        return "%d. " % counter["n"]

    return re.sub(r"(?m)^\d+\.\s", _sub, result_text)


# ---------------------------------------------------------------------------
# 来源精选与回答链接清理（2026-11-28；v10 起单一模式全量生效）
#
# 用户痛点：① 模型有时在回答末尾自写「参考资料/来源」网址清单，与
# 程序附在气泡下方的来源链接区重复且编号对不上（两处网址互相矛盾）；
# ② 链接区把检索到的网页全部堆上去，而不是只留真正有用的。
# ---------------------------------------------------------------------------

# 裸 URL（供「这条来源是否被回答用到」与参考小节判定用）：
# 在中文标点/括号/引号处截断，避免把句尾标点吞进链接
_USED_URL_RE = re.compile(
    r"https?://[^\s（）()【】\[\]{}<>\"'，。；、！？…·]+", re.I)

# 内联 Markdown 链接：[文字](url) / ![alt](url)
_MD_LINK_RE = re.compile(
    r"!?\[([^\]\n]{1,100})\]\(\s*(?:https?://[^)\s]+)\s*\)")

# 「参考资料 / 来源」小节标题行（整行只有标题本身，可带 #/*/【】/序号装饰）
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
    """整行是否只是「参考资料/来源」这类小节标题（不含正文内容）。"""
    s = (line or "").strip()
    s = _REF_HEADER_PREFIX_RE.sub("", s)
    s = s.rstrip(":： \t")
    s = s.strip("*_`【】[]()（）")
    if not s or len(s) > 10:
        return False
    return s.lower() in _REF_HEADER_WORDS


# 整行只有链接：可带列表符 / 序号 / [n] 引用号 / 「来源：」前缀，可有句尾标点
_URL_LINE_RE = re.compile(
    r"^(?:[-*•]\s*|\d{1,2}\s*[.、)]\s*|[［\[]\d{1,2}[］\]]\s*"
    r"|(?:参考|来源|引用|链接|出处|原文)\s*[:：]\s*)*"
    r"https?://\S+?[。．，,;；！？]?\s*$", re.I)
_MD_LINK_LINE_RE = re.compile(
    r"^(?:[-*•]\s*|\d{1,2}\s*[.、)]\s*|[［\[]\d{1,2}[］\]]\s*)*"
    r"!?\[[^\]\n]{1,100}\]\(\s*https?://[^)\s]+\s*\)"
    r"[。．，,;；！？]?\s*$")


def strip_answer_links(text):
    """清理回答文本里的链接类内容（每次回答完成后调用）。

    只清「引用清单」性质的内容，正文语义不动：
    1. 末尾的「参考资料/来源」小节：最后一个标题行之后若全是链接类
       内容（各行都含 URL 或是不超过 40 字的备注），从标题行起整段删；
    2. 末尾散落的纯链接行（裸 URL 行 / Markdown 链接行）连同尾部
       空行逐行删；
    3. 正文内联的 Markdown 链接 [文字](url) 只留文字——[1](url) 变
       [1]（引用编号保留，与下方链接区的编号对应），
       [新华网](url) 变 新华网。
    正文中间的裸 URL（如「官网是 https://...」）保留——那是有语义的
    正文，不是引用清单。函数幂等，重复调用结果一致。
    """
    if not text:
        return text
    lines = text.split("\n")
    # 1) 末尾「参考资料/来源」小节（只看最后一个标题行，避免误删正文）
    for i in range(len(lines) - 1, 0, -1):
        if _is_ref_header(lines[i]):
            after = [l for l in lines[i + 1:] if l.strip()]
            if after and all(_USED_URL_RE.search(l)
                             or len(l.strip()) <= 40 for l in after):
                lines = lines[:i]
            break
    # 2) 末尾散落的纯链接行 + 尾部空行（![描述](直链) 图片行是正文，
    #    保留——图片会被下载并内嵌显示，不能当引用清单删掉）
    while lines and (not lines[-1].strip()
                     or _URL_LINE_RE.match(lines[-1].strip())
                     or (_MD_LINK_LINE_RE.match(lines[-1].strip())
                         and not lines[-1].strip().startswith("!["))
                     ):
        lines.pop()
    text = "\n".join(lines)
    # 3) 内联 Markdown 链接只留文字；纯数字标签是引用编号，保留方括号
    #    （[2](url) → [2]，与下方链接区的编号对应）。
    #    图片 markdown ![alt](url) 原样保留（会被下载呈现，非引用清单）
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
    """提取回答里的引用编号集合：[3] / ［3］（含 [3](url) 形式）都算。

    图片嵌入 `![3](url)` 不算引用：感叹号开头的方括号是 Markdown 图片
    语法，alt 文字恰好是数字时会误判成引用编号，把无关来源挤进精选区
    （2026-12-03 审计小修）。
    """
    return {int(m.group(1))
            for m in re.finditer(r"(?<!!)[\[［](\d{1,2})[\]］]",
                                 text or "")}


def _norm_url(u):
    """来源 URL 归一化（比较用）：去空白与尾斜杠、小写。"""
    return str(u or "").strip().rstrip("/").lower()


def filter_useful_sources(sources, reply_text, read_urls=(), cap=8):
    """精选来源：只保留回答真正用到的，而不是检索到的全部网页。

    判定按优先级分两档（对应 CAPABILITY_PROMPT 的 [n] 引用守则）：
    1. 回答里以 [n] 编号引用的，或被 read_webpage 打开读过正文的
       ——模型明确用到的，最可靠；
    2. 回答文本里出现了完整 URL 的（模型自己列出的参考链接）；
    3. 两档都判不出 → 退回全量（宁多勿缺，与旧行为一致）。
    保留条目附带 n=原始编号，气泡/导出按它显示，与回答里的 [n]
    编号一一对应（不再按展示顺序重排）。纯函数。
    """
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
