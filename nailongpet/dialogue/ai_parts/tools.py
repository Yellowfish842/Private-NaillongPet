"""AI 客户端 · 工具注册表：function calling 定义/执行体/来源收集 + 长文落盘。

拆分自 ai_client.py（2026-11-28）。web_search / _fetch_page_text 的调用
点经 _facade_attr() 运行时解析 facade（ai_client 模块）——这两个名字的
patch 面挂在 facade 命名空间上，运行时解析保证替身生效。
"""
import hashlib
import json
import re
import tempfile
import time
from pathlib import Path

from .http import ChatError
from .websearch import LAST_PAGE_IMAGES   # _fetch_page_text 顺手提取的配图直链


def _facade_attr(name):
    """运行时从 facade 取名字（见模块 docstring）。"""
    try:
        from .. import ai_client as facade
    except ImportError:      # 被当成普通脚本运行
        import ai_client as facade
    return getattr(facade, name)


# ---------------------------------------------------------------------------
# 工具注册表（优化方案二）：定义 / 执行 / 超时 / 状态提示 / 来源收集
# 集中在一处。新增工具只需在 TOOLS 里加一项，payload 组装与分发自动跟随。
# ---------------------------------------------------------------------------

# 方案四：长网页全文落盘（spill）。read_webpage 只在回复里带开头几段，
# 全文写进临时目录，模型用 read_spill 工具按区间继续读——
# 避免 8k token 截断让模型只看到前 1/3 内容。
SPILL_DIR = Path(tempfile.gettempdir()) / "nailongpet_spill"
SPILL_MAX_CHARS = 3000      # read_webpage 回复里直接附带的头部字符数
SPILL_PAGE_CHARS = 3000     # read_spill 每次读取的字符数（翻页窗口）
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
        result = _facade_attr("web_search")(query, config)
    except (ChatError, Exception) as e:
        return ("搜索失败（%s）。请凭已有知识回答，并注明信息可能过时。" % e)
    if not result:
        return ("没有搜到相关结果。请换更简短的关键词（只留核心词，"
                "如「杭州明天天气」而不是完整句子）再试一次；"
                "也可以用 read_webpage 直接打开你知道的权威网站页面"
                "（如天气/官网类站点）。都没有就凭已有知识回答并注明"
                "信息可能过时；宁可直接说明没查到，"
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
        text = _facade_attr("_fetch_page_text")(url, max_chars=None)
    except (ChatError, Exception) as e:
        LAST_PAGE_IMAGES[:] = []
        return ("网页读取失败（%s）。可以依据搜索摘要回答，"
                "或换一个结果链接再试。" % e)
    page_imgs = [u for u in LAST_PAGE_IMAGES if u != url][:3]
    LAST_PAGE_IMAGES[:] = []
    img_note = ""
    if page_imgs:
        img_note = ("\n（页面配图直链，若与回答相关可用 ![描述](链接) 嵌入"
                    "回答展示给用户：%s）" % " ".join(page_imgs))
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


def _tool_webpage_def():
    """web_search / read_webpage / read_spill 的 OpenAI function 定义。"""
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
        "invalid_msg": "工具调用参数无效，请直接凭已有知识回答。",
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
}


# 联网工具名单：受「联网搜索」开关与联网轮数上限共同约束的三件套。
# 其余工具（计算器/课表/记忆等）不依赖联网，恒可用。
WEB_TOOL_NAMES = frozenset({"web_search", "read_webpage", "read_spill"})


def tool_definitions(include_web=True):
    """payload["tools"] 用：注册工具的 OpenAI function 定义列表。

    include_web=False 时只返回本地工具——用户关掉「联网搜索」
    （或联网轮数用尽）后，模型仍能查课表、算数、翻记忆。
    """
    return [spec["definition"] for name, spec in TOOLS.items()
            if include_web or name not in WEB_TOOL_NAMES]


# ---------------------------------------------------------------------------
# 本地工具集（2026-11-28，四个梯队）：资料库检索 / 课表 / 时间 / 天气 /
# 计算器 / Python 沙箱 / 词典 / 百科 / 长期记忆。定义与执行体在
# local_tools.py，这里合并进注册表——payload 组装与分发逻辑不变，
# test_tool_registry 的「定义与执行体一一对应」自检自动覆盖新工具。
# ---------------------------------------------------------------------------
try:
    from .local_tools import LOCAL_TOOLS
except ImportError:          # 被当成普通脚本运行
    from ai_parts.local_tools import LOCAL_TOOLS
TOOLS.update(LOCAL_TOOLS)


# 兼容别名：外部/老测试仍按这两个名字引用（web_search 在前，顺序即旧约定）
WEB_SEARCH_TOOLS = [TOOLS["web_search"]["definition"]]
READ_WEBPAGE_TOOLS = [TOOLS["read_webpage"]["definition"]]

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


MAX_SEARCH_ROUNDS = 4   # 闲聊模式一次回复里联网工具（web 三件套）的轮数上限
TOTAL_TOOL_CAP = 24     # 全部工具轮数的安全兜底（防模型死循环烧 token；
#                         v7 随认真模式 max_tool_rounds 6→10 同步放宽）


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
# 认真模式来源精选与回答链接清理（2026-11-28）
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
    """清理回答文本里的链接类内容（认真模式完成后调用）。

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

    判定按优先级分两档（对应认真模式的 [n] 引用守则）：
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
