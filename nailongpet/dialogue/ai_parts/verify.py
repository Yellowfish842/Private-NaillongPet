"""回答交付前校验（Agent 化改造 2026-11-29）：认真模式的「自检层」。

借鉴 Agent 模式的「交付前验证」环节，分三层：
1. 程序侧引用校验（零成本）：[n] 引用编号必须落在来源列表范围内
   （编号是搜索结果的全局续号，越界即幻觉引用）；
2. 程序侧数据溯源：回答里的具体数据（百分比/带单位数值/小数）应能
   在联网工具返回的资料里找到，找不到的列为疑点；
3. 模型自检轮（serious_self_check）：把草稿与疑点发回模型复核——
   模型要么回「自检通过」（保留草稿），要么输出修正后的完整回答
   （由 ChatClient 用 sig_replace 通知 UI 替换草稿）。

另外提供复杂问题识别（is_complex_question）：多部分问题在认真模式
的 system prompt 里追加拆解指令，让模型先列子问题清单再逐个查证。

全部纯函数、不依赖 Qt 与网络；自检轮的编排由 ai_client.ChatClient
完成。闲聊模式不经过本模块（不影响人设语气与响应速度）。
"""
import re

# ---------------------------------------------------------------------------
# 复杂问题拆解（建议三）
# ---------------------------------------------------------------------------

# 追加在认真模式 system prompt 末尾的拆解指令（仅复杂问题注入）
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


def check_grounding(text, web_materials, cap=5):
    """返回在联网资料里找不到的具体数据列表（纯函数）。

    web_materials 为本轮 web_search/read_webpage/read_spill 返回的
    全部资料拼接文本；为空（本轮没动用联网工具）时不判。比对在
    「去空白 + ％归一」后的文本上做；再退一步用数字部分匹配
    （资料写 "10~18℃"、回答写 "18度" 也算找到）——这里宁可放过，
    不可错报：疑点交由自检轮最终核实。
    """
    nums = extract_salient_numbers(text)
    if not nums or not (web_materials or "").strip():
        return []
    blob = re.sub(r"\s+", "", web_materials).replace("％", "%")
    missing = []
    for s in nums:
        s_norm = s.replace("％", "%")
        m = re.match(r"\d+(?:\.\d+)?", s_norm)
        digit = m.group(0) if m else ""
        if s_norm not in blob and (not digit or digit not in blob):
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


def is_self_check_ok(text):
    """判断自检轮回复是否为「通过」信号（保留草稿，纯函数）。

    空回复视作通过（保留草稿比替换成空更安全）；短回复含标记词即
    通过；其余（长回复/修正稿）视作修正内容。

    兼容保留：新管线（ChatClient._verify_and_fix）请用下面的
    parse_review_reply——它能区分「带说明的通过」「纯检查说明」
    与「真正的修正稿」，避免把一句自检说明当成修正稿整段替换掉
    正常回答（2026-11-29 质量修复）。
    """
    t = (text or "").strip()
    if not t:
        return True
    if len(t) <= 30 and any(k in t for k in _OK_MARKERS):
        return True
    return False


# ---------------------------------------------------------------------------
# 自检回复解析（质量修复 2026-11-29）
# ---------------------------------------------------------------------------

# 修正稿标记：自检轮要求「有问题时第一行先写这个标记，随后才是完整回答」。
# 有了显式标记，检查说明（"我核对了数据，都正确"）就不会被误当成
# 修正稿替换掉正常回答——此前这类说明直接顶替草稿，用户看到的是
# 一段过程描述而不是答案。
FIXED_MARKER = "【修正稿】"


def parse_review_reply(text):
    """把自检轮回复解析成 ("ok", None) 或 ("fixed", 修正稿全文)。

    判定顺序（纯函数）：
    1. 空 → ok（保留草稿比替换成空安全）；
    2. 含【修正稿】标记 → fixed(标记之后的全文)——显式协议，最优先；
       标记后为空同样视为 ok（半截修正稿不可信）；
    3. 含通过标记词（自检通过/核对无误…）且 ≤100 字 → ok——覆盖
       「自检通过，数据都核对过了」这类带说明的通过，此前会被当成
       修正稿把草稿顶掉；
    4. 其余 → fixed(原文)——与旧行为一致（长回复视作修正内容）。
    """
    t = (text or "").strip()
    if not t:
        return "ok", None
    if FIXED_MARKER in t:
        fixed = t.split(FIXED_MARKER, 1)[1].strip()
        return ("fixed", fixed) if fixed else ("ok", None)
    if any(k in t for k in _OK_MARKERS) and len(t) <= 100:
        return "ok", None
    return "fixed", t


def build_review_prompt(problems, general=False):
    """构造自检轮的用户指令（认真模式专用）。

    problems 为 collect_problems 的输出；有疑点时逐条列出，让模型
    重点核对。general=True 用于没用联网资料的自检（本地工具/复杂
    推理类问题）：核对完整性与逻辑自洽，而不是数据溯源。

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
    if problems:
        lines.append("程序预检发现以下疑点，请重点核对：")
        lines.extend("- " + p for p in problems)
    lines.append(
        "输出格式（严格遵守）：若核对后全部无误，仅回复「自检通过」四个字；"
        "若有问题，第一行先写【修正稿】，从第二行起直接输出修正后的"
        "完整回答（保持原有格式与 [n] 引用编号，不要解释修改过程，"
        "不要复述本请求）。")
    return "\n".join(lines)
