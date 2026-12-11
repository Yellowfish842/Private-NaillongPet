"""AI 对话客户端：OpenAI 兼容 /chat/completions 接口 + SSE 流式输出。

对外：
    client = ChatClient(cfg, history, user_text)
    client.sig_delta.connect(...)   # 每收到一小段文字
    client.sig_done.connect(...)    # 正常结束（完整文本）
    client.sig_failed.connect(...)  # 出错（人话错误信息）
    client.cancel()                 # 停止本次回复

联网搜索走 OpenAI function calling：给模型注册 web_search（联网搜索）
与 read_webpage（打开结果链接读正文）两个工具，由模型自己决定是否
搜索、用什么关键词（可多轮）；摘要缺具体数据时模型会自己打开网页
读取。本地执行搜索/抓页后把结果作为 tool 消息回传，模型再据此作答。

底层 _stream() 是纯生成器，脱离 Qt 也能单测。

图片输入：build_image_content(text, paths) 构造 vision 格式 content，
ChatClient 的 user_text 传该数组即可；history 里同样存该结构。
"""

# 本文件保留 ChatClient 装配与 system prompt 组装，
# 网络协议 / 搜索后端 / 工具注册表在 ai_parts/ 下：
#
#     ai_parts/http.py        HTTP/SSE 流式协议、错误翻译、模型列表、图片 content
#     ai_parts/websearch.py   联网搜索后端（Bing/博查/智谱/Tavily）+ 读网页
#     ai_parts/tools.py       function calling 工具注册表 + 长文落盘 spill

import json
import threading
import time

from PyQt5.QtCore import QThread, pyqtSignal


from .ai_parts.http import (
    ChatError, _int_cfg, _merge_usage, _stream_round, build_image_content,
)
from .ai_parts.tools import (
    TOOLS, tool_definitions, _canonical_args, MAX_SEARCH_ROUNDS,
    TOTAL_TOOL_CAP, WEB_TOOL_NAMES, _extract_sources, _renumber_results,
    filter_useful_sources, LAST_FETCHED_IMAGE, BROWSER_PERMISSION_MARKER,
)
from .ai_parts.verify import (
    DECOMPOSE_PROMPT, build_review_prompt, collect_problems,
    is_complex_question, parse_review_reply, strip_out_of_range_citations,
    PLAN_PROMPT, parse_plan, build_plan_instruction,
)
from .ai_parts.local_tools import parse_generated_files, todo_prompt_hint
from .harness import modes as harness_modes
from .harness import session_log as slog


# ---------------------------------------------------------------------------
# 感知回路（2026-12-10，对齐 DeepSeek Harness 的 read_image）：
# fetch_image 下载成功的图片，在 tool 消息之后追加一条 vision user 消息
# 把图片本体发回给模型「亲眼过目」——模型确认画面内容后才写进回答，
# 不满意换直链再校验。图片消息带固定前缀标记，供「网关不支持图片」时
# 精准剔除（不能误删用户自己上传的 vision 消息）。
# ---------------------------------------------------------------------------
VISION_NOTE_PREFIX = "【工具取回的图片实况】"
MAX_VISION_IMAGES_PER_REPLY = 4    # 一次回复最多回传几张实况图（token 成本）


def _is_vision_note(msg):
    """是否本循环注入的 fetch_image 实况消息（按文本前缀识别）。"""
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    c = msg.get("content")
    return (isinstance(c, list)
            and any(isinstance(p, dict)
                    and str(p.get("text") or "").startswith(
                        VISION_NOTE_PREFIX) for p in c))

def _plain_text(user_text):
    """从 user content（纯文本或 vision 数组）里取出纯文本部分。"""
    if isinstance(user_text, str):
        return user_text
    if isinstance(user_text, list):
        return " ".join(p.get("text", "") for p in user_text
                        if isinstance(p, dict))
    return ""


# ---------------------------------------------------------------------------
# 回答质量保障（方案十 2026-11-29）：
# 1) finish_reason=length 截断自动续写——此前回答超过 max_tokens 被拦腰
#    砍断，不续写不提示（「没完成目标就结束」的最大来源）；
# 2) 工具额度用尽后注入一次性收尾指令——此前模型查到一半被断粮，
#    只能带着半成品草草交差；
# 3) 自检轮协议化——修正稿必须带【修正稿】标记，检查说明不再误替换。
# ---------------------------------------------------------------------------
MAX_CONTINUATIONS = 6      # length 截断后的最大续写段数（防死循环烧 token）
#                          （v9 3→6：主流 Agent 对超长产出不设硬性早停，
#                          8192×6 段≈5 万 token 续写余量，足够写完长教程/
#                          长报告；每次截断都会真实消耗一次请求，上限仍
#                          保留纯粹为了兜底死循环）

CONTINUE_PROMPT = (
    "【继续输出】你的回答刚被长度上限截断了。请从中断处直接继续："
    "不要重复已输出的任何内容，不要重新开头或改写，接着写完剩余部分，"
    "直到自然收尾。"
)

BUDGET_WRAPUP_WEB = (
    "【额度提示】联网查询轮数已用完（计算器/课表/记忆等本地工具仍可用）。"
    "请现在就基于以上已获取的资料整理最终回答：\n"
    "1. 已查到的数据正常给出并标注 [n] 来源；\n"
    "2. 没查到或不确定的部分，明确写「未能核实」，禁止编造；\n"
    "3. 资料已够就不要再联网搜索，直接完成回答。"
)

BUDGET_WRAPUP_ALL = (
    "【额度提示】工具调用总轮数已达上限。请立即基于以上已获取的资料"
    "给出最终回答：已确认的内容正常给出，未确认的明确说明「未能核实」，"
    "禁止编造，不要再调用任何工具。"
)

# ---------------------------------------------------------------------------
# 交付前校验（2026-12-08 查证轮升级；v10 起单一模式全量生效）：
# 旧版自检轮不带工具、强制关思考——模型没有查证手段，只能对着上下文
# 「自我确认」，实测几乎恒回「自检通过」，校验形同虚设。现在自检轮是
# 一个带工具的小型 Agent 循环：模型对疑点发起真实查证（补搜/读原文/
# 重算）后再下结论；修正稿替换后程序重算疑点，有残留最多再复核一轮。
# ---------------------------------------------------------------------------
VERIFY_TOOL_ROUNDS = 4   # 一次查证轮里允许执行的工具回合数（含本地工具）
VERIFY_WEB_ROUNDS = 3    # 其中联网工具（web 三件套）的回合上限
VERIFY_MAX_PASSES = 2    # 查证轮最多趟数：第一趟全面查证，修正后若程序
#                        侧重算仍有疑点，第二趟只针对残留疑点复核


# ---------------------------------------------------------------------------
# 上下文超限兜底（v8 额度放大 2026-12-08）：compaction 只管聊天历史，
# 工具循环内逐轮累积的工具结果不在预算内——轮数/预算放大后，
# 长任务中途被服务端以「context length exceeded」类 400 掐死的概率上升。
# 遇到这类错误且还没流出正文时：把最早的非 system 消息就地缩成占位
# （只换内容不删条目，assistant/tool 配对结构不拆散），重试一次。
# ---------------------------------------------------------------------------
_CONTEXT_OVERFLOW_WORDS = (
    "context length", "context_length", "context window", "maximum context",
    "too many tokens", "token limit", "reduce the length", "input length",
    "prompt is too long", "上下文", "超出长度", "超过长度",
)


def _looks_like_context_overflow(msg):
    m = (msg or "").lower()
    return any(w in m for w in _CONTEXT_OVERFLOW_WORDS)


def _trim_messages_for_overflow(messages):
    """按估算 token 从最早的非 system 消息开始逐条替换为占位，
    缩到估算量的一半左右；最近 6 条永远保留原文。无可裁返回 None。"""
    from .compaction import estimate_tokens
    total = sum(estimate_tokens(str(m.get("content") or ""))
                for m in messages if isinstance(m, dict))
    if total < 2000:
        return None            # 本来就很小，超的是服务商小窗口，裁了也没用
    out = [dict(m) if isinstance(m, dict) else m for m in messages]
    target = total // 2
    acc = total
    cut = 0
    placeholder = "（早期消息因超出模型上下文窗口被裁剪）"
    for i in range(max(0, len(out) - 6)):
        m = out[i]
        if not isinstance(m, dict) or m.get("role") == "system":
            continue
        c = str(m.get("content") or "")
        if len(c) <= 20:
            continue
        m["content"] = placeholder
        acc -= (estimate_tokens(c) - estimate_tokens(placeholder))
        cut += 1
        if acc <= target:
            break
    return out if cut else None

VERIFY_WRAPUP = (
    "【查证提示】查证可用的工具轮数已用完。请立即基于已查证到的结果"
    "对之前的回答下结论：核对无误仅回复「自检通过」；有问题则第一行"
    "写【修正稿】，从第二行起直接输出修正后的完整回答（保持原有格式"
    "与 [n] 引用编号，不要解释修改过程）。")


_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四",
             "星期五", "星期六", "星期日")

# 干活轮人设围栏（2026-12-10）：傲娇口癖渗进代码注释/公式/文件内容会
# 直接产出错误内容（实测把 LaTeX 下标写进角色语气词后画错图）。「先想对
# 再演像」的边界要在 prompt 里说死。
_TECH_CONTENT_RULE = (
    "干活内容保真规则：代码、数学公式（LaTeX）、JSON、表格和写入文件的"
    "文本内容必须技术准确、使用规范表达——代码注释与标识符里不要夹带"
    "角色口癖，公式符号该用 h 就用 h、该用 c 就用 c，不要为了语气改写；"
    "角色语气只出现在面向主人解说的自然语言部分。"
)


def _current_date_hint(config=None):
    """system prompt 末尾的「当前日期」行（质量提升，2026-12-03）。

    模型自身不知道今天是几号：问「今天星期几 / 明天有什么安排 / 最近的
    新闻」时容易凭训练记忆瞎答，联网搜索关键词里也写错日期。把当天日期
    直接注入，既省去一次 get_current_time 工具往返，也让相对日期与搜索
    时效稳定。具体时刻、教学周仍走 get_current_time 工具。
    诊断时可传 config["_today"]（datetime.date）固定日期。
    """
    import datetime
    today = (config or {}).get("_today") or datetime.date.today()
    return ("当前日期：%d年%d月%d日 %s。凡涉及「今天/昨天/明天/后天/下周」"
            "等相对日期都以此为准，别凭记忆猜；联网搜索需要带日期时也用这个"
            "日期。需要具体几点几分或教学周，仍调 get_current_time 确认。"
            % (today.year, today.month, today.day,
               _WEEKDAYS[today.weekday()]))


def build_system_prompt(config):
    """组装 system prompt（v10 起单一模式：认真模式分支已删除）。

    底座身份 + 人设卡（可选）+ 扮演规则 + 能力层——查证守则、
    工作哲学全部在能力层（CAPABILITY_PROMPT）里，任何话题共用
    同一套 Agent 行为（对齐 DeepSeek Harness 单一循环）。
    末尾统一追加「当前日期」行（质量提升：模型据此正确解析
    相对日期与时效搜索，见 _current_date_hint）。
    """
    from . import ai_config
    parts = [ai_config.FIXED_IDENTITY]
    if config.get("persona_enabled", True):
        persona = (config.get("persona_prompt") or "").strip() \
            or ai_config.DEFAULT_PERSONA   # 没写人设 = 默认奶龙本体
        parts.append(ai_config.PERSONA_HEADER + persona)
        parts.append(ai_config.PERSONA_RULES)
    parts.append(ai_config.CAPABILITY_PROMPT)
    parts.append(_current_date_hint(config))
    return "\n\n".join(parts)


class ChatClient(QThread):
    """一次对话请求 = 一个线程。发新的之前先 cancel() 旧的。

    user_text: 纯文本，或带图片时传 OpenAI vision 格式的 content 数组：
        [{"type": "text", "text": "..."},
         {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}]
    （用 build_image_content() 构造，history 里也存同样结构。）
    """

    sig_delta = pyqtSignal(str)     # 增量文本
    sig_reasoning = pyqtSignal(str)  # 增量思考（思考模型的 reasoning 流）
    sig_done = pyqtSignal(str)      # 完整回复
    sig_failed = pyqtSignal(str)    # 错误信息（人话）
    sig_status = pyqtSignal(str)    # 过程状态（🔍 正在搜索: …）
    sig_replace = pyqtSignal()      # 自检修正：UI 应重置气泡，随后的
                                    # sig_delta 为替换后的完整回答
    sig_reset = pyqtSignal(str)     # 截断重试回滚：丢弃的截断稿包含已流出的
                                    # 正文时携带「回滚后应保留的全部累计正文」
                                    # （不含续写种子），UI 把气泡重置为它

    def __init__(self, config, history, user_text, parent=None, trace=None):
        super().__init__(parent)
        # trace(kind, **data)：会话事件流埋点回调（harness/session_log）。
        # 由 UI 层注入「写进当前会话账本」的闭包；None = 不记（单测等）。
        self._trace = trace
        messages = []
        # system prompt：人设（可选）+ 能力层（单一模式，v10）
        sys_prompt = build_system_prompt(config)
        # 任务清单进度注入（todo_write，2026-12-10）：上一轮建立的未完
        # 成清单随会话续跑——上下文被压缩、隔了几天回来接着干都不丢进度
        todo_hint = todo_prompt_hint(config)
        if todo_hint:
            sys_prompt += "\n\n" + todo_hint
        # 复杂问题拆解（Agent 化改造）：多部分问题追加拆解指令，
        # 让模型先列子问题清单再逐个查证；简单问题维持原样。
        # （v10 起不再以认真模式为门槛，只看 plan_workflow 与问题复杂度）
        if config.get("plan_workflow", True) and is_complex_question(
                _plain_text(user_text)):
            sys_prompt += "\n\n" + DECOMPOSE_PROMPT
        messages.append({"role": "system", "content": sys_prompt})
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})
        self._payload = {"config": dict(config), "messages": messages}
        self._stop = threading.Event()
        self.usage = None               # 全部轮次合计的 token 用量（可能为 None）
        self.sources = []               # 本次检索到的全部来源（原始收集，去重）
        self.used_sources = None        # 精选后的来源（run() 末尾计算；None=未跑完）
        self.output_files = []          # run_python 产物文件路径（附件卡片展示）
        self.read_urls = set()          # read_webpage 实际打开读过的链接
        self._fetched_images = []       # fetch_image 校验成功待回传的本地路径
        self.reasoning_text = ""        # 本次回复累计的思考过程全文
        # 思考耗时自记（「请求起点→正文首字」口径）：记在 client 上
        # 而不是 UI 实例属性——client 每轮请求都是新对象，数值天然逐轮
        # 刷新，UI 侧状态机被终止/自检修正等路径岔开时，完成气泡的
        # 「💭 已思考 X.X 秒」仍有本轮权威值可用（不会串轮/定格不动）。
        self.request_started_at = None  # run() 开始时刻
        self.first_content_at = None    # 首个正文增量出现时刻
        self.tool_materials = []        # 全部工具返回原文（诊断用）
        self.web_material_text = ""     # 联网工具资料拼接（数据溯源校验用）
        self.verification = None        # 交付前校验报告 {"problems": [...]}
        self._complex_question = is_complex_question(_plain_text(user_text))
        self.plan = []                  # 规划轮解析出的执行计划（空=未规划）

    def thinking_seconds(self):
        """本轮思考耗时（请求起点 → 正文首字，秒）；记不全返回 None。"""
        if (self.first_content_at is not None
                and self.request_started_at is not None):
            return max(0.0, self.first_content_at
                       - self.request_started_at)
        return None

    def _log(self, kind, **data):
        """事件流埋点：有 trace 回调就记一条；回调炸了也不碰主流程。

        学 DeepSeek Harness「every run is traceable」：请求、工具、
        校验、收尾全部留痕，UI 的「轨迹」窗口据此回放本轮全过程。
        """
        trace = getattr(self, "_trace", None)
        if trace is None:
            return
        try:
            trace(kind, **data)
        except Exception:
            pass

    def _exec_tool(self, tool_call):
        """执行模型发起的一次工具调用，返回给模型看的文本结果。

        查 TOOLS 注册表分发（方案二）。永不抛异常：工具失败也转成
        文字反馈，让模型自己降级回答。
        """
        fn = tool_call.get("function") or {}
        name = fn.get("name") or ""
        try:
            args = json.loads(fn.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except ValueError:
            args = {}
        if name in WEB_TOOL_NAMES and not harness_modes.resolve(
                self._payload.get("config") or {}).web_enabled:
            return "联网搜索已关闭，无法执行此联网工具；请告知用户未联网核实。"
        spec = TOOLS.get(name)
        if spec is None:
            return ("没有叫 %s 的工具。请核对工具名后重试；不确定就换用"
                    "其他工具或直接回答。" % name)
        # 状态提示只在必填参数齐全时发（与旧行为一致：无效参数不打扰用户）
        required = (spec["definition"].get("function", {})
                    .get("parameters", {}).get("required") or [])
        args_ok = all(str(args.get(k) or "").strip() for k in required)
        if spec.get("status") and args_ok:
            try:
                self.sig_status.emit(spec["status"].format(**args))
            except (KeyError, IndexError):
                self.sig_status.emit(spec["status"].split("{")[0].strip()
                                     or spec["status"])
        try:
            t0 = time.monotonic()
            self._log(slog.KIND_TOOL_CALL, name=name,
                      args=str(fn.get("arguments") or "")[:400])
            result = spec["handler"](args, self._payload["config"])
            elapsed = time.monotonic() - t0
            self._log(slog.KIND_TOOL_RESULT, name=name,
                      seconds=round(elapsed, 2),
                      chars=len(result) if isinstance(result, str) else 0)
            if elapsed > spec.get("timeout_s", 30):
                # 方案二：超时提醒（工具还是完成了，但用户知道它慢）
                self.sig_status.emit("⏱ %s 用了 %.0f 秒" % (name, elapsed))
        except Exception as e:                     # handler 已自我兜底，再兜一层
            self._log(slog.KIND_TOOL_RESULT, name=name, error=str(e)[:200])
            result = ("工具执行失败（%s）。可重试该调用，或换姿势"
                      "（换关键词/换工具/换来源）；仍不行再凭已有知识"
                      "回答并注明。" % e)
        if name == "read_webpage" and isinstance(result, str):
            if result.startswith(BROWSER_PERMISSION_MARKER):
                self.sig_status.emit(
                    "浏览器读取失败：自动化或 JavaScript 权限不足；请检查权限。"
                    "普通请求可能仅取得不完整内容，详见回答。")
            elif result.startswith("【网页内容 "):
                u = str(args.get("url") or "").strip()
                if u.startswith(("http://", "https://")):
                    self.read_urls.add(u)
        # fetch_image 校验成功的图片：暂存本地路径，本回合工具消息发完
        # 后由 _attach_fetched_images 作为 vision 观察发回模型过目
        if name == "fetch_image":
            if LAST_FETCHED_IMAGE and \
                    len(self._fetched_images) < MAX_VISION_IMAGES_PER_REPLY:
                self._fetched_images.append(LAST_FETCHED_IMAGE[0])
            LAST_FETCHED_IMAGE[:] = []
        if result is None:
            return spec.get(
                "invalid_msg",
                "工具调用参数无效。请按工具说明修正参数重试；"
                "仍不行再凭已有知识回答。")
        # 资料留存：供交付前校验做数据溯源（联网工具另入 web_material）
        if isinstance(result, str) and result:
            self.tool_materials.append(result)
            if name in WEB_TOOL_NAMES:
                self.web_material_text += "\n\n" + result
        # run_python 产物文件：【已生成的文件】段里的路径收进
        # output_files，UI 据此渲染可点击打开的附件卡片
        if spec.get("collect_files") and isinstance(result, str):
            for fp in parse_generated_files(result):
                if fp not in self.output_files and \
                        len(self.output_files) < 10:
                    self.output_files.append(fp)
        if spec.get("collect_sources"):
            # 全局续号：多轮搜索的序号连续（不每轮从 1 重来），模型
            # 据此写的 [n] 引用才能与 self.sources 的序号一一对应
            result = _renumber_results(result, len(self.sources))
            for s in _extract_sources(result):     # 收集来源（去重）
                if all(s.get("url") != old.get("url")
                       for old in self.sources):
                    self.sources.append(s)
        return result

    def _attach_fetched_images(self, messages):
        """把本回合 fetch_image 下载成功的图片作为 vision 消息发回模型。

        图片经 prepare_vision_copy 压缩（壁纸原图 4K/10MB 级，base64
        原样进请求既慢又贵）。构造失败（图片过大超限等）静默跳过——
        模型手里仍有工具返回的尺寸信息，只是少了「亲眼确认」。
        """
        if not self._fetched_images:
            return
        paths = list(self._fetched_images)
        self._fetched_images = []
        try:
            from .ai_parts.imgfetch import prepare_vision_copy
            content = build_image_content(
                VISION_NOTE_PREFIX + "以下是 fetch_image 刚下载到的图片"
                "本体（按调用顺序）。请亲眼确认画面内容是不是用户要的"
                "（人物/画风/清晰度），满意的才写进回答，不满意就换"
                "直链再校验。",
                [prepare_vision_copy(p) for p in paths])
        except Exception:
            return
        messages.append({"role": "user", "content": content})

    def _run_plan_round(self, cfg, messages):
        """规划轮：复杂问题先让模型拆出子任务清单（不注入工具）。

        规划文本不进气泡（过程不是交付物），只把解析出的清单交给调用方；
        思考流的 reasoning 照常上抛（Pi 式过程展示）。任何失败（网络错误、
        网关异常、清单解析不出、用户中途停止）都返回 [] ——调用方据此
        静默退回普通工具循环，主回答永不因规划失败而丢失。
        """
        if self._stop.is_set():
            return []
        payload = {"config": cfg,
                   "messages": list(messages) +
                   [{"role": "user", "content": PLAN_PROMPT}]}
        parts = []
        try:
            for ev in _stream_round(payload, self._stop):
                if self._stop.is_set():
                    return []
                if ev.get("text"):
                    parts.append(ev["text"])
                elif "reasoning" in ev:
                    self.reasoning_text += ev["reasoning"]
                    self.sig_reasoning.emit(ev["reasoning"])
                elif ev.get("usage") is not None:
                    self.usage = _merge_usage(self.usage, ev.get("usage"))
        except Exception:
            return []                 # 规划失败不影响主流程，静默降级
        return parse_plan("".join(parts))

    def run(self):
        cfg = self._payload["config"]
        # 运行模式预设（harness/modes，2026-12-09 控制系统改造；v10 起
        # 只剩 chat/minimal 两档）：循环层只消费预设、不再自己判断模式。
        # 温度/回答长度直接用用户配置（认真模式的独立采样预设已删除）。
        spec = harness_modes.resolve(cfg)
        if spec.temperature is not None or spec.max_tokens is not None:
            cfg = dict(cfg)
            if spec.temperature is not None:
                cfg["temperature"] = spec.temperature
            if spec.max_tokens is not None:
                cfg["max_tokens"] = spec.max_tokens
            self._payload["config"] = cfg
        max_rounds = spec.max_web_rounds
        messages = list(self._payload["messages"])
        # 联网工具开关：用户可关（关「联网搜索」只摘掉 web_search
        # 三件套）。本地工具（计算器/课表/记忆等）不依赖联网，恒注入。
        web_enabled = spec.web_enabled
        use_tools = spec.use_tools
        self.request_started_at = time.time()   # 思考耗时起点（本轮自记）
        self._log(slog.KIND_REQUEST_START, mode=spec.name,
                  model=str(cfg.get("model") or ""),
                  web=web_enabled, tools=use_tools,
                  messages=len(messages))
        # 方案三：本轮回合内的重复工具调用检测（同名同参 → 提醒模型）。
        # 生命周期是「一次回复」，跨消息不提醒——避免误伤合理的再次搜索。
        seen_calls = {}
        web_rounds = 0      # 联网工具轮数（受 max_rounds 限制）
        total_rounds = 0    # 全部工具轮数（安全兜底，防死循环烧 token）
        cont_rounds = 0          # length 截断已续写的段数（方案十质量修复一）
        trunc_tool_retries = 0   # 工具调用参数被截断的原样重试次数
        empty_budget_retries = 0  # 思考吃光额度（空正文+length）的加倍重试次数
        reasoning_dropped = False  # 空正文时「剔除思考参数」重试（每消息一次）
        budget_notified = False  # 额度收尾指令只注入一次（质量修复二）
        context_trimmed = False  # 上下文超限裁剪只重试一次（v8 兜底）
        vision_stripped = False  # 图片实况消息降级剔除只重试一次
        chunks = []
        usage_total = None
        # 规划-执行-反思（第二期，2026-11-30；v10 起单一模式共用）：
        # 复杂问题先跑一轮「规划轮」产出显式子任务清单，注入用户消息后
        # 再进工具循环（执行），交付时自检轮对照计划核对完成度（反思，
        # 见 _verify_and_fix）。规划失败/解析不出/开关关闭 → plan 为空，
        # 全流程与升级前完全一致。简单问题不经过这里。
        plan = []
        if spec.plan and self._complex_question:
            plan = self._run_plan_round(cfg, messages)
        self.plan = plan
        if plan:
            self._log(slog.KIND_PLAN, steps=list(plan))
            block = build_plan_instruction(plan)
            last = dict(messages[-1])
            c = last.get("content")
            if isinstance(c, list):      # vision 数组：追加文本段
                last["content"] = list(c) + [{"type": "text", "text": block}]
            else:
                last["content"] = (c or "") + "\n\n" + block
            messages[-1] = last
            brief = "；".join(p if len(p) <= 24 else p[:24] + "…"
                              for p in plan)
            self.sig_status.emit("🗂 执行计划（%d 步）：%s"
                                 % (len(plan), brief))
        try:
            # 半途断流标注通道（协议层 stream_abort，见 ai_parts/http.py）：
            # 每轮 _stream_round 开始前清空，夭折时协议层写入 mid_stream_abort。
            abort = {}
            while True:
                abort.clear()
                payload = {"config": cfg, "messages": messages,
                           "stream_abort": abort}
                if reasoning_dropped:
                    # 空正文剔参重试后的所有轮次都不再下发思考参数
                    payload["drop_reasoning_effort"] = True
                if use_tools and total_rounds < TOTAL_TOOL_CAP:
                    # 联网额度用尽后只注入本地工具，模型仍能查课表/
                    # 算数/翻记忆，不会被一刀切断掉全部工具。
                    payload["tools"] = tool_definitions(
                        include_web=web_enabled and web_rounds < max_rounds)
                round_text = []
                tool_calls = []
                finish_reason = None
                reasoning_seen = False
                try:
                    for ev in _stream_round(payload, self._stop):
                        if self._stop.is_set():
                            self._log(slog.KIND_CANCELLED)
                            return
                        if ev.get("text"):
                            if self.first_content_at is None:
                                # 正文首字 = 思考耗时终点（本轮自记）
                                self.first_content_at = time.time()
                            round_text.append(ev["text"])
                            chunks.append(ev["text"])
                            self.sig_delta.emit(ev["text"])
                        elif "reasoning" in ev:
                            # 思考模型的思考流：原样上抛（Pi 式思考展示）
                            reasoning_seen = True
                            self.reasoning_text += ev["reasoning"]
                            self.sig_reasoning.emit(ev["reasoning"])
                        elif "tool_calls" in ev:
                            tool_calls = ev["tool_calls"]
                            finish_reason = ev.get("finish_reason")
                            usage_total = _merge_usage(
                                usage_total, ev.get("usage"))
                except ChatError as e:
                    # 半途断流后的续写轮自己又炸了：气泡里已有大半段
                    # 正文，报「网络异常」等于把已有部分也判了死刑——
                    # 降级为正常收尾，交付已生成的部分。
                    if abort.get("mid_stream_abort") and chunks:
                        self.sig_status.emit(
                            "续写没能接上，先交付已生成的部分。")
                        break
                    # 个别网关不支持 tools 参数：第一轮就失败、还没吐出
                    # 正文、且错误文本确实指向工具/函数调用时，降级为
                    # 不带工具重试一次。
                    # 2026-11-30 收紧：此前对所有首轮失败无条件重发，
                    # 把 5xx / 400 未知键 / HTML 错误页全都变成双发请求
                    # （请求次数与失败语义的契约被击穿，用户白等双倍超时）。
                    # 协议层已负责「400 点名
                    # tools/reasoning_effort → 剔键重发」，这里只兜错误
                    # 措辞不同的网关；鉴权/网络/断流错误立即上报。
                    msg = str(e).lower()
                    if (use_tools and total_rounds == 0 and not chunks
                            and any(w in msg for w in
                                    ("tool", "function", "工具", "函数"))):
                        use_tools = False
                        continue
                    # 模型路线不支持图片输入：剔除我们注入的 fetch_image
                    # 实况消息重试一次——模型退回凭工具返回的尺寸信息
                    # 判断，功能降级但流程不断（用户自己上传的图片消息
                    # 带前缀识别不会误删）
                    if (not vision_stripped and not chunks
                            and any(_is_vision_note(m) for m in messages)
                            and any(w in msg for w in
                                    ("image", "vision", "modal", "图片",
                                     "多模态"))):
                        vision_stripped = True
                        messages = [m for m in messages
                                    if not _is_vision_note(m)]
                        self._fetched_images = []
                        self.sig_status.emit(
                            "当前模型不支持图片回传，改用文字校验结果继续…")
                        continue
                    # 上下文超限（v8 额度放大后的新失败模式）：还没流出
                    # 正文时裁剪早期消息重试一次，而不是整轮报错白干
                    if (not context_trimmed and not chunks
                            and _looks_like_context_overflow(msg)):
                        trimmed = _trim_messages_for_overflow(messages)
                        if trimmed is not None:
                            messages = trimmed
                            context_trimmed = True
                            self.sig_status.emit(
                                "上下文超出模型窗口，已裁剪较早消息重试…")
                            continue
                    raise
                if self._stop.is_set():
                    self._log(slog.KIND_CANCELLED)
                    return
                if not tool_calls:
                    # 质量修复一：finish_reason=length 说明回答被
                    # max_tokens 掐断（没有 tool_calls、本轮有正文才有
                    # 续写的意义）。把截断稿挂回上下文要求接着写，用户
                    # 在气泡里看到的是无缝拼接的完整回答。
                    if (finish_reason == "length"
                            and "".join(round_text).strip()
                            and cont_rounds < MAX_CONTINUATIONS):
                        cont_rounds += 1
                        messages.append({"role": "assistant",
                                         "content": "".join(round_text)})
                        messages.append({"role": "user",
                                         "content": CONTINUE_PROMPT})
                        self.sig_status.emit(
                            "回答较长被截断，正在继续输出（第 %d 段）…"
                            % (cont_rounds + 1))
                        continue
                    # 空正文安全网（2026-12-10 升级为全量分派）：模型
                    # 「只思考不回答」不再只认 finish_reason=length——
                    # 实测思考型网关常把思考烧完后直接 stop（正文 0 字、
                    # 事件流记 DONE chars=0），此前这类空回答被原样交付，
                    # UI 只能拿占位文案顶包。现在按序自救：
                    # ① length 掐断思考 → 加倍 max_tokens 原样重试；
                    # ② 剔除 reasoning_effort 重试（部分网关的该参数只
                    #    调思考强弱、关不掉思考，剔掉才走裸模型通道）；
                    # ③ 再给一次加倍额度机会；全部用尽仍空才收工，
                    #    由 UI 层按「未生成正文」错误态处理。
                    round_has_text = bool("".join(round_text).strip())
                    if (not round_has_text and reasoning_seen
                            and not "".join(chunks).strip()):
                        if (finish_reason == "length"
                                and empty_budget_retries < 2
                                and not reasoning_dropped):
                            empty_budget_retries += 1
                            try:
                                mt = int(cfg.get("max_tokens", 8192))
                            except (TypeError, ValueError):
                                mt = 8192
                            cfg = dict(cfg, max_tokens=min(mt * 2, 16384))
                            self.sig_status.emit(
                                "思考占用了输出额度，正在加大额度重试"
                                "（第 %d 次）…" % empty_budget_retries)
                            continue
                        if str(cfg.get("reasoning_effort") or "").strip() \
                                and not reasoning_dropped:
                            reasoning_dropped = True
                            self.sig_status.emit(
                                "模型只输出了思考没有正文，正在关闭思考重试…")
                            continue
                        if empty_budget_retries < 2:
                            empty_budget_retries += 1
                            try:
                                mt = int(cfg.get("max_tokens", 8192))
                            except (TypeError, ValueError):
                                mt = 8192
                            cfg = dict(cfg, max_tokens=min(mt * 2, 16384))
                            self.sig_status.emit(
                                "思考占用了输出额度，正在加大额度重试"
                                "（第 %d 次）…" % empty_budget_retries)
                            continue
                        self.sig_status.emit(
                            "模型本次只产生了思考，没能生成正文。")
                    # 半途断流（EOF 无 [DONE]/无 finish_reason，或流中
                    # 连接被掐断）：正文可疑地残缺但此前没有任何收尾信号
                    # ——当作被截断处理，复用续写机制接着写，不再把半截
                    # 回答当完整交付（2026-12-10：「生成到一半突然停止」
                    # 的根治；续写段数与 length 截断共用 MAX_CONTINUATIONS
                    # 上限，接不上时上方 ChatError 分支兜底交付残稿）。
                    if (finish_reason is None
                            and abort.get("mid_stream_abort")
                            and (round_has_text or "".join(chunks).strip())
                            and cont_rounds < MAX_CONTINUATIONS):
                        cont_rounds += 1
                        messages.append({"role": "assistant",
                                         "content": "".join(round_text)})
                        messages.append({"role": "user",
                                         "content": CONTINUE_PROMPT})
                        self.sig_status.emit(
                            "连接中断回答可能不完整，正在续写（第 %d 段）…"
                            % (cont_rounds + 1))
                        continue
                    break               # 模型给出最终回答，收工
                # 工具调用回合自身被 length 截断（参数 JSON 不完整）：
                # 原样重发本轮（有限次），避免拿残缺参数执行出无意义结果
                if finish_reason == "length" and trunc_tool_retries < 2:
                    trunc_tool_retries += 1
                    if round_text:
                        # 本轮已流出的半截文字属于被丢弃的草稿：从 chunks
                        # 里弹出并通知 UI 回滚。否则重试轮重新生成同样的
                        # 开头时，气泡里会出现重复文字（2026-12-03 审计）
                        for _ in round_text:
                            if chunks:
                                chunks.pop()
                        self.sig_reset.emit("".join(chunks))
                    self.sig_status.emit("工具调用参数被截断，正在重试…")
                    continue
                # 模型要求调用工具：执行后把结果作为 tool 消息回传，
                # 继续下一轮。轮数分开计：联网工具轮受 max_rounds 限制，
                # 本地工具轮只受总兜底——查课表/算数不烧联网额度。
                total_rounds += 1
                if any((tc.get("function") or {}).get("name")
                       in WEB_TOOL_NAMES for tc in tool_calls):
                    web_rounds += 1
                messages.append({
                    "role": "assistant",
                    "content": "".join(round_text) or None,
                    "tool_calls": tool_calls,
                })
                for tc in tool_calls:
                    if total_rounds > TOTAL_TOOL_CAP:
                        # 总兜底已破：不再执行（防个别网关无视 tools
                        # 缺失继续发工具调用，原地死循环烧 token）
                        content = BUDGET_WRAPUP_ALL
                    else:
                        content = self._exec_tool(tc)
                    fn = (tc.get("function") or {})
                    key = (fn.get("name") or "",
                           _canonical_args(fn.get("arguments")))
                    seen_calls[key] = seen_calls.get(key, 0) + 1
                    if seen_calls[key] > 1:
                        # 方案三：同名同参重复调用——结果不会变，提醒模型
                        # 换关键词/链接或直接作答，别烧轮数和 token
                        content = (
                            "【提醒】你刚才已经用完全相同的参数调用过 %s"
                            "（第 %d 次）。请更换关键词/链接，或基于已有结果"
                            "直接回答，不要重复调用。\n\n" % (key[0],
                                                        seen_calls[key])
                        ) + content
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": content,
                    })
                # 感知回路：本回合校验成功的图片发回模型亲眼过目
                self._attach_fetched_images(messages)
                # 质量修复二：额度刚用尽时注入一次性收尾指令，让模型
                # 立即基于已有资料整理回答并如实标注「未能核实」，
                # 而不是被静默断粮后草草交差。
                budget_out = (
                    (web_rounds > 0 and web_enabled
                     and web_rounds >= max_rounds)
                    or total_rounds >= TOTAL_TOOL_CAP)
                if budget_out and not budget_notified:
                    budget_notified = True
                    messages.append({
                        "role": "user",
                        "content": (BUDGET_WRAPUP_ALL
                                    if total_rounds >= TOTAL_TOOL_CAP
                                    else BUDGET_WRAPUP_WEB),
                    })
        except ChatError as e:
            if not self._stop.is_set():
                self._log(slog.KIND_FAILED, error=str(e)[:300])
                self.sig_failed.emit(str(e))
            return
        except Exception as e:                     # 兜底：任何库层异常
            if not self._stop.is_set():
                self._log(slog.KIND_FAILED, error=str(e)[:300])
                self.sig_failed.emit("网络异常：%s" % e)
            return
        # token 用量：规划轮在 _run_plan_round 里已计入 self.usage，
        # 这里与主循环合计合并（非规划路径 self.usage 恒为 None，
        # 行为与升级前一致）。
        self.usage = _merge_usage(usage_total, self.usage)
        # 交付前校验（Agent 化改造，v10 起单一模式全量生效）：程序侧
        # 检查 + 模型查证轮 + 越界引用兜底（self_check 可关查证轮，
        # 程序侧零成本检查不受影响）。
        # 规划路径传入 plan：自检轮升级为反思轮，逐项核对计划完成度。
        if spec.verify and "".join(chunks).strip() and not self._stop.is_set():
            chunks = self._verify_and_fix(cfg, messages, chunks, plan=plan)
            if self._stop.is_set():
                self._log(slog.KIND_CANCELLED)
                return
            self._log(slog.KIND_VERIFY,
                      problems=len((self.verification or {})
                                   .get("problems") or []))
        # 来源精选：只留回答真正用到的（[n] 引用 / read_webpage 读过 /
        # 正文里出现链接的），而不是把检索到的网页全部堆给用户。
        # 在原文上判定（回答文本的链接清理在 UI 层完成，不影响这里）。
        self.used_sources = filter_useful_sources(
            self.sources, "".join(chunks), self.read_urls)
        if not self._stop.is_set():
            final_text = "".join(chunks)
            if not final_text.strip():
                # 自救用尽仍是空正文：不发「正常结束」——空串当回答
                # 交付会污染对话历史（UI 侧按错误态提示用户）。
                self._log(slog.KIND_FAILED,
                          error="模型只产生思考，未生成正文")
                return
            self._log(slog.KIND_DONE, chars=len(final_text),
                      rounds=total_rounds, usage=self.usage)
            self.sig_done.emit(final_text)

    def _run_review_round(self, review_cfg, review_msgs, label="查证"):
        """一趟查证轮：交付前校验的核心（2026-12-08 升级）。

        旧版自检轮不带工具——模型没有查证手段，只能对着上下文
        「自我确认」，几乎恒回「自检通过」，校验形同虚设。现在每趟
        查证轮是一个微型 Agent 循环：注入与主回答同款的工具（回合数
        单独限额 VERIFY_TOOL_ROUNDS/VERIFY_WEB_ROUNDS，远低于主循环），
        模型对疑点发起真实查证（补搜/读原文/重算）后再输出结论。
        工具执行复用 _exec_tool：新取回的资料自动并入
        tool_materials/web_material_text、来源并入 sources（全局续号
        语义不变），修正稿重算疑点时比对范围随之扩大。

        正文不上抛气泡（结论若是修正稿，由调用方 sig_replace 后整段
        重放）；思考流照常上抛，先插一条分隔标记与主回合思考区分。
        跟随用户的思考设置（不再强制 reasoning_effort=none——复核
        恰恰是最需要推理的环节），空正文被 length 掐断时加倍额度
        重试一次兜底。

        返回 (最终文本, finish_reason, 查证轮结束时的消息列表)——
        消息列表含本趟取回的全部工具结果，第二趟复核直接从它续跑，
        模型不必失忆重查；用户中途停止返回 (None, None, None)。
        """
        messages = list(review_msgs)
        tool_rounds = 0
        web_rounds = 0
        empty_retries = 0
        wrapup_notified = False
        think_sep = False
        while True:
            payload = {"config": review_cfg, "messages": messages,
                       "stream_abort": {}}
            if tool_rounds < VERIFY_TOOL_ROUNDS:
                payload["tools"] = tool_definitions(
                    include_web=(harness_modes.resolve(review_cfg).web_enabled
                                 and web_rounds < VERIFY_WEB_ROUNDS))
            round_text = []
            tool_calls = []
            reasoning_seen = False
            finish = None
            for ev in _stream_round(payload, self._stop):
                if self._stop.is_set():
                    return None, None, None
                if ev.get("text"):
                    round_text.append(ev["text"])
                elif "reasoning" in ev:
                    if ev.get("reasoning") and not think_sep:
                        think_sep = True
                        sep = ("\n\n——以下为%s轮的思考——\n" % label
                               if self.reasoning_text.strip()
                               else "以下为%s轮的思考：\n" % label)
                        self.reasoning_text += sep
                        self.sig_reasoning.emit(sep)
                    reasoning_seen = True
                    self.reasoning_text += ev["reasoning"]
                    self.sig_reasoning.emit(ev["reasoning"])
                elif "tool_calls" in ev:
                    tool_calls = ev["tool_calls"]
                    finish = ev.get("finish_reason")
                    self.usage = _merge_usage(self.usage, ev.get("usage"))
            if self._stop.is_set():
                return None, None, None
            if tool_calls and tool_rounds < VERIFY_TOOL_ROUNDS:
                tool_rounds += 1
                if any((tc.get("function") or {}).get("name")
                       in WEB_TOOL_NAMES for tc in tool_calls):
                    web_rounds += 1
                messages.append({
                    "role": "assistant",
                    "content": "".join(round_text) or None,
                    "tool_calls": tool_calls,
                })
                for tc in tool_calls:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": self._exec_tool(tc),
                    })
                self._attach_fetched_images(messages)
                continue
            if tool_calls and not wrapup_notified:
                # 额度已尽仍在调工具：不执行，注入收尾指令再来一趟
                # （下一趟 payload 已不带 tools）
                wrapup_notified = True
                messages.append({"role": "user",
                                 "content": VERIFY_WRAPUP})
                continue
            if (not tool_calls and finish == "length" and reasoning_seen
                    and not "".join(round_text).strip()
                    and empty_retries < 1):
                # 思考吃光输出额度（本趟唯一的安全网）：加倍重试一次
                empty_retries += 1
                try:
                    mt = int(review_cfg.get("max_tokens", 8192))
                except (TypeError, ValueError):
                    mt = 8192
                review_cfg = dict(review_cfg, max_tokens=min(mt * 2, 16384))
                continue
            return "".join(round_text), finish, messages

    def _verify_and_fix(self, cfg, messages, chunks, plan=None):
        """交付前校验（2026-12-08 查证轮升级；v10 起单一模式全量生效）。

        流程（一趟 = 一次带工具的查证轮，见 _run_review_round）：
        1. 程序侧检查（零成本）：[n] 越界引用 + 具体数据溯源
           （2026-12-08 起溯源改为「数字+邻近单位」语境匹配，疑点
           不再是几乎恒空的摆设），得到疑点清单；
        2. 第一趟查证轮：触发面与旧版一致（有疑点 / 动用过任何工具 /
           复杂问题 / 有计划）；把草稿与疑点发回模型，模型带工具逐项
           核实后按 parse_review_reply 出结论——显式【修正稿】标记且
           未被 length 截断才替换（sig_replace 重置气泡后整段重放），
           「自检通过」/检查说明保留草稿；
        3. 修正稿重算疑点：查证轮新取的资料已并入比对范围，仍有残留
           疑点则跑第二趟（只针对残留疑点，不带计划核对），最多
           VERIFY_MAX_PASSES 趟——旧版只跑一趟且修正稿从不复检，
           「改没改对」全凭运气；
        4. 兜底：清掉最终文本里仍越界的引用编号（编号是全局续号，
           越界即幻觉引用）。

        plan（规划-执行-反思第二期）：规划路径的执行计划非空时，
        第一趟查证轮额外对照计划逐项核对完成度——即「反思」环节。

        查证轮失败（网络/网关不支持）一律静默保留草稿——校验只提升
        准确性，绝不把主回答弄丢。返回最终 chunks。
        """
        draft = "".join(chunks)

        def _materials():
            # 溯源比对照料：动用过联网工具时启用（语义不变），比对范围
            # 放宽到「全部工具结果」——天气逐小时数值等本地数据工具返回的
            # 数字此前不在 web_material 里，会被误报「数据没有出处」，自检
            # 修正稿可能把真实数据删掉（2026-12-07）。查证轮新取的资料
            # 已并入 tool_materials，第二趟复核随之生效（2026-12-08）。
            return ("\n\n".join(self.tool_materials)
                    if self.web_material_text.strip()
                    else self.web_material_text)

        materials = _materials()
        problems = collect_problems(draft, len(self.sources), materials)
        self.verification = {"problems": list(problems), "fixed": False}
        if plan:
            self.verification["plan"] = list(plan)
        review_enabled = bool(cfg.get("self_check", True))
        had_web = bool(self.sources or self.web_material_text.strip())
        had_tools = bool(self.tool_materials)
        if review_enabled and (problems or had_web or had_tools
                               or self._complex_question or plan):
            try:
                mt = int(cfg.get("max_tokens", 8192))
            except (TypeError, ValueError):
                mt = 8192
            # 查证轮给双倍输出额度（上限 16384）：修正稿要求整段重写
            # 完整回答，与草稿同额度时被 length 掐断→修正被弃用的概率
            # 最高——回答越长越需要修，修正却越容易丢（2026-12-08）。
            review_cfg = dict(cfg, max_tokens=min(mt * 2, 16384))
            passes = 0
            # 第二趟从第一趟的消息列表续跑（含其查证取回的全部工具
            # 结果）——模型不失忆，不必把刚查过的证据重新查一遍
            review_base = list(messages)
            while passes < VERIFY_MAX_PASSES:
                passes += 1
                try:
                    self.sig_status.emit(
                        "反思中：对照执行计划逐项核对回答…"
                        if (plan and passes == 1)
                        else "自检中：正在核对回答与检索资料…"
                        if passes == 1
                        else "复核中：修正稿仍有疑点，继续查证…")
                    reviewed, review_finish, reviewed_msgs = \
                        self._run_review_round(
                            review_cfg,
                            review_base + [
                                {"role": "assistant", "content": draft},
                                {"role": "user",
                                 "content": build_review_prompt(
                                     problems,
                                     general=not (self.sources or
                                                  self.web_material_text
                                                  .strip()),
                                     plan=plan if passes == 1 else None)},
                            ],
                            label="查证" if passes == 1 else "复核")
                    if reviewed is None:
                        return chunks        # 用户停止：保留已有草稿
                    if reviewed_msgs:
                        review_base = reviewed_msgs
                    kind, fixed = parse_review_reply(reviewed)
                    if (kind == "fixed" and fixed
                            and fixed.strip() != draft.strip()
                            and review_finish != "length"):
                        # 修正稿替换草稿：UI 重置后整段重放
                        chunks = [fixed]
                        draft = fixed
                        self.verification["fixed"] = True
                        self.sig_replace.emit()
                        self.sig_delta.emit(fixed)
                        # 修正稿复检：重算疑点（比对范围已随查证轮扩大），
                        # 没疑点收工，有疑点且还有趟数就再核一趟
                        problems = collect_problems(draft, len(self.sources),
                                                    _materials())
                        if not problems:
                            break
                        continue
                except Exception:
                    pass                     # 查证轮失败：保留草稿
                break
        # 兜底：清掉最终文本里仍越界的引用编号
        if self.sources:
            final = strip_out_of_range_citations(draft, len(self.sources))
            if final != draft:
                chunks = [final]
                self.sig_replace.emit()
                self.sig_delta.emit(final)
            else:
                chunks = [draft]
        self.verification["problems"] = collect_problems(
            "".join(chunks), len(self.sources), _materials())
        return chunks

    def cancel(self):
        self._stop.set()
