import re


DECOMPOSE_PROMPT = (
    "【复杂问题拆解】这个问题包含多个部分。请先在心里列出子问题清单，"
    "需要查证的部分逐个调用工具（每个子问题分别确认数据来源），"
    "最终回答逐条覆盖所有子问题，不许遗漏任何一问。"
)

_COMPLEX_SEPARATORS = ("分别", "以及", "另外", "其次", "①", "②", "③")


def is_complex_question(text):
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


PLAN_MAX_STEPS = 5

PLAN_PROMPT = (
    "【规划】这个问题包含多个部分。请先不要回答、不要调用工具，"
    "只输出一个编号清单：把需要分别查证/回答的内容拆成不超过 %d 项"
    "子任务，每行一项，用动词开头、写成具体可执行的动作"
    "（例：1. 查证杭州明天的气温与降水）。确实简单时最少也拆 2 项。"
    "只输出清单本身，不要任何解释、前言或结语。"
) % PLAN_MAX_STEPS

_PLAN_NUM_RE = re.compile(
    r"^(?:第\s*\d{1,2}\s*步\s*[：:.、]?|\d{1,2}\s*[.、)）:：])\s*(.+)$")
_PLAN_BULLET_RE = re.compile(r"^\s*[-*•]\s+(.+)$")


def parse_plan(text, max_steps=PLAN_MAX_STEPS):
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
                break
            continue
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
    lines = ["【执行计划】先逐项完成下面的子任务（需要查证的逐项调用"
             "工具，一项都不许跳过），全部完成后再统一组织最终回答："]
    lines.extend("%d. %s" % (i + 1, p) for i, p in enumerate(plan))
    lines.append("最终回答要逐条覆盖全部子任务并保留 [n] 来源编号，"
                 "不要把本计划清单原样重复进回答。")
    return "\n".join(lines)


_CITE_MARK_RE = re.compile(r"[\[［](\d{1,2})[\]］](?!\s*\()")

_URL_RE = re.compile(r"https?://\S+")

_SALIENT_NUMBER_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|℃|°C|°|度|万|亿|元|美元|欧元|日元|英镑"
    r"|公斤|千克|kg|公里|千米|km|厘米|cm|毫米|mm|米|升|毫升|ml|吨|磅"
    r"|小时|分钟|秒|岁)"
    r"|\d+\.\d+",
    re.I)


def extract_salient_numbers(text, cap=20):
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
    if source_count <= 0 or not text:
        return []
    bad = sorted({int(m.group(1)) for m in _CITE_MARK_RE.finditer(text)
                  if int(m.group(1)) > source_count})
    return bad


_UNIT_ALIASES = (("℃", "度"), ("°C", "度"), ("°c", "度"), ("°", "度"),
                 ("％", "%"))
_UNIT_GROUPS = (
    ("公里", "千米", "km"), ("千克", "公斤", "kg"),
    ("厘米", "cm"), ("毫米", "mm"), ("百分之", "%"),
)
_UNIT_WINDOW = 8


def _norm_units(text):
    t = text or ""
    for a, b in _UNIT_ALIASES:
        t = t.replace(a, b)
    return t


def _unit_variants(unit):
    variants = {unit}
    for group in _UNIT_GROUPS:
        if unit in group or any(g in unit or unit in g for g in group):
            variants.update(group)
    return {v for v in variants if v}


def _number_grounded(s_norm, blob):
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
    if source_count <= 0 or not text:
        return text

    def _sub(m):
        return "" if int(m.group(1)) > source_count else m.group(0)

    return _CITE_MARK_RE.sub(_sub, text)


_OK_MARKERS = ("自检通过", "核对无误", "检查无误", "确认无误",
               "没有问题", "无问题")


FIXED_MARKER = "【修正稿】"

_NARRATE_MARKERS = ("我核对", "经过核对", "经核对", "经过检查", "经检查",
                    "经核实", "经比对", "检查结果", "核对过程", "检查过程",
                    "逐项检查", "已确认", "i checked", "i verified",
                    "i reviewed")

_NARRATE_MAX_CHARS = 300


def parse_review_reply(text):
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
