"""回答交付前校验（Agent 化改造）：「自检层 + 规划层」。

借鉴 Agent 模式的「交付前验证」环节，分三层：
1. 程序侧引用校验（零成本）：[n] 引用编号必须落在来源列表范围内
   （编号是搜索结果的全局续号，越界即幻觉引用）；
2. 程序侧数据溯源：回答里的具体数据（百分比/带单位数值/小数）应能
   在联网工具返回的资料里找到，找不到的列为疑点；
3. 模型查证轮（self_check）：把草稿与疑点发回模型复核——
   2026-12-08 升级：查证轮携带与主回答相同的工具集（web_search/
   read_webpage/read_spill/本地工具），模型须对疑点发起真实查证后
   再下结论——要么回「自检通过」（保留草稿），要么输出修正后的完整回答
   （由 ChatClient 用 sig_replace 通知 UI 替换草稿）；替换后程序重算
   疑点，仍有残留则最多再跑一轮针对性复核（详见 ChatClient）。

另外提供复杂问题识别（is_complex_question）：多部分问题在
system prompt 里追加拆解指令，让模型先列子问题清单再逐个查证。

规划-执行-反思（2026-11-30 第二期）：复杂问题在
plan_workflow 开启（默认）时，先跑一轮「规划轮」——只让模型输出
编号子任务清单（PLAN_PROMPT，不带工具），程序解析成显式计划
（parse_plan）后作为「执行计划」注回用户消息（build_plan_instruction）
指导工具循环；交付时自检轮对照计划逐项核对完成度
（build_review_prompt 的 plan 参数）——「反思」环节。规划轮失败、
清单解析不出或开关关闭，一律退回上面的原路径，行为与升级前一致。

全部纯函数、不依赖 Qt 与网络；自检轮/规划轮的编排由
ai_client.ChatClient 完成。v10 起单一模式全量生效（认真模式已退役）。
"""
import re

# ---------------------------------------------------------------------------
# 复杂问题拆解（建议三）
# ---------------------------------------------------------------------------

# 追加在 system prompt 末尾的拆解指令（仅复杂问题注入）
DECOMPOSE_PROMPT = (
    "【复杂问题拆解】这个问题包含多个部分。请先在心里列出子问题清单，"
    "需要查证的部分逐个调用工具（每个子问题分别确认数据来源），"
    "最终回答逐条覆盖所有子问题，不许遗漏任何一问。"
)

# 列举/递进标记：出现即暗示问题有多个部分
_COMPLEX_SEPARATORS = ("分别", "以及", "另外", "其次", "①", "②", "③")


def is_complex_question(text):
    """判断提问是否为多部分复杂问题（启发式，纯函数）。

    满足任一即复杂：
    1. 问号 ≥ 2 个（多个子问句）；
    2. 有问号且较长（≥60 字）——长问题常含隐含的多个子任务；
    3. 出现列举/递进标记且长度 ≥20 字。
    保守设计：拿不准就不算复杂——宁可少加一次拆解指令，
    也不给简单问题添乱。
    """
    t = (text or "").strip()
    if not t:
        return False
    marks = t.count("？") + t.count("?")
    if marks >= 2:
        return True
    if marks >= 1 and len(t) >= 60:
        return True
    if any(s in t for s in _COMPLEX_SEPARATORS) and len(t) >= 20:
        return True
    return False


# ---------------------------------------------------------------------------
# 规划轮（规划-执行-反思 第二期，2026-11-30）
# ---------------------------------------------------------------------------

# 计划最多几步：再多就超出一次回答能查证的体量（白白多烧轮数）
PLAN_MAX_STEPS = 5

# 规划轮指令：只准输出清单，不准回答、不准调工具。程序解析清单后
# 把它作为「执行计划」注回用户消息指导工具循环（规划文本本身不进
# 气泡——它属于过程，不属于交付物）。
PLAN_PROMPT = (
    "【规划】这个问题包含多个部分。请先不要回答、不要调用工具，"
    "只输出一个编号清单：把需要分别查证/回答的内容拆成不超过 %d 项"
    "子任务，每行一项，用动词开头、写成具体可执行的动作"
    "（例：1. 查证杭州明天的气温与降水）。确实简单时最少也拆 2 项。"
    "只输出清单本身，不要任何解释、前言或结语。"
) % PLAN_MAX_STEPS

# 编号清单行：「1. xx」「1、xx」「1) xx」「第1步：xx」；圆点行单独匹配
_PLAN_NUM_RE = re.compile(
    r"^(?:第\s*\d{1,2}\s*步\s*[：:.、]?|\d{1,2}\s*[.、)）:：])\s*(.+)$")
_PLAN_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.+)$")


def parse_plan(text, max_steps=PLAN_MAX_STEPS):
    """解析规划轮的编号清单输出（纯函数）。

    容忍：清单前的说明行（清单未开始时的非清单行跳过）、代码围栏、
    Markdown 加粗、「第N步」句式；清单开始后的第一个非清单行视为
    清单结束（模型补的「以上。」之类不回收）。少于 2 项返回 []
    表示解析失败——调用方退回原「隐式拆解」路径：宁可不规划，
    不可规划歪。
    """
    items = []
    started = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        m = _PLAN_NUM_RE.match(line)
        if m:
            item = m.group(1)
        else:
            b = _PLAN_BULLET_RE.match(line)
            item = b.group(1) if b else None
        if item is None:
            if started:
                break               # 清单后的收尾语：到此为止
            continue                # 清单前的说明行：跳过
        item = item.replace("**", "").strip("：:、。 　")
        if len(item) < 2:
            if started:
                break
            continue
        items.append(item[:80])
        started = True
        if len(items) >= max_steps:
            break
    return items if len(items) >= 2 else []


def build_plan_instruction(plan):
    """解析后的计划 → 注入用户消息的执行指令（规划路径）。"""
    lines = ["【执行计划】先逐项完成下面的子任务（需要查证的逐项调用"
             "工具，一项都不许跳过），全部完成后再统一组织最终回答："]
    lines.extend("%d. %s" % (i + 1, p) for i, p in enumerate(plan))
    lines.append("最终回答要逐条覆盖全部子任务并保留 [n] 来源编号，"
                 "不要把本计划清单原样重复进回答。")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 程序侧校验（建议一：零成本拦截幻觉引用与编造数据）
# ---------------------------------------------------------------------------

# 引用编号标记：[3] / ［3］；(?!\s*\() 排除 Markdown 链接 [2](url)
# ——那是 strip_answer_links（UI 层）的管辖范围，这里不碰。
_CITE_MARK_RE = re.compile(r"[\[［](\d{1,2})[\]］](?!\s*\()")

# 回答里的 URL 先剔除，避免把链接里的数字误当回答数据
_URL_RE = re.compile(r"https?://\S+")

# 「具体数据」= 带单位/百分号/温度符号的数值，或含小数点的数值。
# 刻意保守：裸整数（年份、编号、名单序号）误报太多，不做检查。
_SALIENT_NUMBER_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|℃|°C|°|度|万|亿|元|美元|欧元|日元|英镑"
    r"|公斤|千克|kg|公里|千米|km|厘米|cm|毫米|mm|米|升|毫升|ml|吨|磅"
    r"|小时|分钟|秒|岁)"
    r"|\d+\.\d+",
    re.I)


def extract_salient_numbers(text, cap=20):
    """提取回答里的「具体数据」字符串（去重保序，纯函数）。

    只收带单位/百分号/小数点的数值；"25 度" 归一成 "25度"。
    """
    t = _URL_RE.sub(" ", text or "")
    out = []
    for m in _SALIENT_NUMBER_RE.finditer(t):
        s = re.sub(r"\s+", "", m.group(0))
        if s not in out:
            out.append(s)
        if len(out) >= cap:
            break
    return out


def check_citation_range(text, source_count):
    """返回越界的引用编号列表（[n] 不在 1..source_count 内，纯函数）。

    source_count <= 0（本轮没用联网搜索）时不判——模型可能把 [n]
    用作普通序号，交由自检轮/展示层处理。
    """
    if source_count <= 0 or not text:
        return []
    bad = sorted({int(m.group(1)) for m in _CITE_MARK_RE.finditer(text)
                  if int(m.group(1)) > source_count})
    return bad


# 单位归一：资料与回答写法的常见差异先抹平（℃/°C/° 一律按「度」比）。
_UNIT_ALIASES = (("℃", "度"), ("°C", "度"), ("°c", "度"), ("°", "度"),
                 ("％", "%"))
# 同义单位组：回答写「公里」、资料写「千米」不算没出处。
_UNIT_GROUPS = (
    ("公里", "千米", "km"), ("千克", "公斤", "kg"),
    ("厘米", "cm"), ("毫米", "mm"), ("百分之", "%"),
)
# 数字与单位的邻近窗口（去空白后的字符数）：「10~18度」里 18 与「度」
# 相距 0~2 字符；超过窗口说明这个数字在资料里说的是别的语境
# （如回答「25度」而资料里的 25 出现在「2025年」），列为疑点。
# 8 字符的取舍得罪两边：再宽会把邻句的单位划进来（18度，2025年…），
# 再窄会漏掉「约/达到/预计」等修饰语隔开的合法写法。
_UNIT_WINDOW = 8


def _norm_units(text):
    t = text or ""
    for a, b in _UNIT_ALIASES:
        t = t.replace(a, b)
    return t


def _unit_variants(unit):
    """单位 → 可接受的同义写法集合（含自身、已归一）。"""
    variants = {unit}
    for group in _UNIT_GROUPS:
        if unit in group or any(g in unit or unit in g for g in group):
            variants.update(group)
    return {v for v in variants if v}


def _number_grounded(s_norm, blob):
    """单个数据串（已去空白、单位已归一）在资料 blob 里是否有出处。

    判定从严（相对旧版「数字子串满场找」）：
    1. 整串命中（"25度" 直接出现在资料里）→ 有出处；
    2. 无单位（裸小数如 "3.14"）→ 整串命中才算，旧版退化成找 "3"
       几乎必过，形同虚设；
    3. 带单位 → 数字必须出现在某个「同义单位」的邻近窗口内
       （资料 "10~18℃" 支持回答 "18度"；"2025年" 里的 25 不支持）。
    """
    if s_norm in blob:
        return True
    m = re.match(r"(\d+(?:\.\d+)?)(.*)$", s_norm)
    if not m:
        return False
    digit, unit = m.group(1), m.group(2)
    if not unit:
        return False
    variants = _unit_variants(unit)
    pos = blob.find(digit)
    guard = 0
    while pos != -1 and guard < 50:
        guard += 1
        window = blob[max(0, pos - _UNIT_WINDOW):
                      pos + len(digit) + _UNIT_WINDOW]
        if any(v in window for v in variants):
            return True
        pos = blob.find(digit, pos + 1)
    return False


def check_grounding(text, web_materials, cap=5):
    """返回在联网资料里找不到出处的具体数据列表（纯函数）。

    web_materials 为本轮 web_search/read_webpage/read_spill 返回的
    全部资料拼接文本；为空（本轮没动用联网工具）时不判。

    2026-12-08 收紧：旧版兜底「数字子串出现在资料任何位置即算找到」
    过松——回答「25度」只要资料里出现过任意含 25 的字符串（哪怕
    「2025年」）就放行，疑点几乎恒为空，自检轮收到零提示只能走过场。
    现在要求数字与同义单位邻近共现（见 _number_grounded）。宁可多报
    几个疑点：自检/查证轮现在带工具，能真去核实，误报会被查证洗掉。
    """
    nums = extract_salient_numbers(text)
    if not nums or not (web_materials or "").strip():
        return []
    blob = _norm_units(re.sub(r"\s+", "", web_materials))
    missing = []
    for s in nums:
        if not _number_grounded(_norm_units(s), blob):
            missing.append(s)
            if len(missing) >= cap:
                break
    return missing


def collect_problems(text, source_count, web_materials):
    """汇总程序侧校验问题（人话列表，可为空）。

    - 越界引用编号 → 硬问题（编号指向不存在的来源条目）；
    - 资料里找不到的具体数据 → 疑点（交由自检轮核实或删除）。
    """
    problems = []
    bad = check_citation_range(text, source_count)
    if bad:
        problems.append(
            "引用编号 %s 超出来源总数（共 %d 条），指向了不存在的来源"
            % ("、".join("[%d]" % n for n in bad), source_count))
    missing = check_grounding(text, web_materials)
    if missing:
        problems.append(
            "这些具体数据在检索资料里没有找到，请核实是否有据可查，"
            "没有就删除或改用资料里的数据：%s" % "、".join(missing))
    return problems


def strip_out_of_range_citations(text, source_count):
    """删掉越界的 [n] 引用标记（幂等，纯函数）。

    只在确有来源列表时使用：编号是搜索结果的全局续号，越界即幻觉
    引用，留着会与下方来源链接区对不上。正文其余内容一律不动。
    """
    if source_count <= 0 or not text:
        return text

    def _sub(m):
        return "" if int(m.group(1)) > source_count else m.group(0)

    return _CITE_MARK_RE.sub(_sub, text)


# ---------------------------------------------------------------------------
# 模型自检轮（建议二）
# ---------------------------------------------------------------------------

# 模型「没问题」的短回复标记词（整段 ≤30 字且含其一即视为通过）
_OK_MARKERS = ("自检通过", "核对无误", "检查无误", "确认无误",
               "没有问题", "无问题")


# ---------------------------------------------------------------------------
# 自检回复解析（质量修复 2026-11-29）
# ---------------------------------------------------------------------------

# 修正稿标记：自检轮要求「有问题时第一行先写这个标记，随后才是完整回答」。
# 有了显式标记，检查说明（"我核对了数据，都正确"）就不会被误当成
# 修正稿替换掉正常回答——此前这类说明直接顶替草稿，用户看到的是
# 一段过程描述而不是答案。
FIXED_MARKER = "【修正稿】"

# 检查过程解说特征词：协议要求修正稿「直接输出完整回答、不解释修改
# 过程」，真修正稿不该带过程性措辞。自检回复若是在「解说自己检查了
# 什么」（思考与正文分不开的门关、内联思考漏进正文的模型），又没写
# 【修正稿】→ 保留草稿，不让过程描述顶掉答案（2026-11-30 思考模式
# 兼容）。方向与全链路一致：宁可漏一次修正，不许把主回答弄丢。
_NARRATE_MARKERS = ("我核对", "经过核对", "经核对", "经过检查", "经检查",
                    "经核实", "经比对", "检查结果", "核对过程", "检查过程",
                    "逐项检查", "已确认", "i checked", "i verified",
                    "i reviewed")

# 解说保护只作用于短段落：超长无标记回复仍按旧行为视作修正稿
# （真修正稿应与草稿一样是完整回答，通常远长于一段解说）。
_NARRATE_MAX_CHARS = 300


def parse_review_reply(text):
    """把自检轮回复解析成 ("ok", None) 或 ("fixed", 修正稿全文)。

    判定顺序（纯函数）：
    1. 空 → ok（保留草稿比替换成空安全）；
    2. 含【修正稿】标记 → fixed(标记之后的全文)——显式协议，最优先；
       标记后为空同样视为 ok（半截修正稿不可信）；
    3. 含通过标记词（自检通过/核对无误…）且 ≤100 字 → ok——覆盖
       「自检通过，数据都核对过了」这类带说明的通过，此前会被当成
       修正稿把草稿顶掉；
    4. ≤300 字且含检查过程解说措辞 → ok——网关把「我核对了…」这类
       解说混进正文时不再被误当修正稿顶掉草稿（2026-11-30 新增）；
    5. 其余 → fixed(原文)——与旧行为一致（长回复视作修正内容）。
    """
    t = (text or "").strip()
    if not t:
        return "ok", None
    if FIXED_MARKER in t:
        fixed = t.split(FIXED_MARKER, 1)[1].strip()
        return ("fixed", fixed) if fixed else ("ok", None)
    if any(k in t for k in _OK_MARKERS) and len(t) <= 100:
        return "ok", None
    if len(t) <= _NARRATE_MAX_CHARS:
        low = t.lower()
        if any(k in low for k in _NARRATE_MARKERS):
            return "ok", None
    return "fixed", t


def build_review_prompt(problems, general=False, plan=None):
    """构造自检轮的用户指令。

    problems 为 collect_problems 的输出；有疑点时逐条列出，让模型
    重点核对。general=True 用于没用联网资料的自检（本地工具/复杂
    推理类问题）：核对完整性与逻辑自洽，而不是数据溯源。

    plan 为规划轮解析出的执行计划（规划-执行-反思路径传入）：
    自检轮升级为「反思轮」，额外逐项核对计划完成度。

    输出协议（严格）：要么仅回「自检通过」，要么第一行写
    【修正稿】、随后输出修正后的完整回答——不许解释修改过程，
    避免过程描述被当成修正稿污染气泡。
    """
    lines = [
        "【自检请求】请对照上面工具返回的检索资料，逐项检查你刚才的回答：",
        "1. 数字、日期、价格、温度等具体数据是否与资料一致，有无编造或抄错；",
        "2. [n] 引用编号是否都指向真实存在的来源，有无张冠李戴；",
        "3. 结论是否有资料支撑，有没有资料不支持的断言。",
    ]
    if general:
        lines = [
            "【自检请求】请对照上面的提问与工具结果，逐项检查你刚才的回答：",
            "1. 问题是否被完整回答（多部分问题逐条核对，不许遗漏任何一问）；",
            "2. 推理步骤与结论是否自洽，有无逻辑跳跃或前后矛盾；",
            "3. 数字与事实断言是否有依据（计算类是否经过工具验证），"
            "没有依据的改为明确说明或删除。",
        ]
    # 查证轮升级（2026-12-08）：本轮注入了与主回答相同的工具，模型不再
    # 只能「对着上下文回忆」自我确认——疑点必须动手核实，不许凭印象
    # 宣布通过，也不许因为「资料里一下找不到」就删掉可能是真的数据。
    lines.append(
        "【先查证再下结论】你现在可以继续调用上面的工具核实疑点："
        "web_search 补搜、read_webpage/read_spill 打开原始资料全文、"
        "calculator 重算、search_materials 查资料库。每一条疑点都要"
        "先动手核实再下结论：核实到的照常保留，查证不符的修正，"
        "确实查无实据的才删除或注明「未能核实」。")
    if plan:
        lines.append(
            "4. 对照下面的【执行计划】逐项核对：回答必须每一项都有对应"
            "内容，缺哪一项就基于已有资料补写哪一项；确实查不到的，"
            "在回答里说明该部分未能查证。")
        lines.append("【执行计划】")
        lines.append("\n".join("%d. %s" % (i + 1, p)
                               for i, p in enumerate(plan)))
    if problems:
        lines.append("程序预检发现以下疑点，请重点核对：")
        lines.extend("- " + p for p in problems)
    lines.append(
        "输出格式（严格遵守）：若核对后全部无误，仅回复「自检通过」四个字；"
        "若有问题，第一行先写【修正稿】，从第二行起直接输出修正后的"
        "完整回答（保持原有格式与 [n] 引用编号，不要解释修改过程，"
        "不要复述本请求）。")
    return "\n".join(lines)
