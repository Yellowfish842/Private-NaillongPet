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

# 拆分说明（2026-11-28）：本文件保留 ChatClient 装配与 system prompt 组装，
# 网络协议 / 搜索后端 / 工具注册表拆到 ai_parts/ 下，对外名字全部不变：
#
#     ai_parts/http.py        HTTP/SSE 流式协议、错误翻译、模型列表、图片 content
#     ai_parts/websearch.py   联网搜索后端（Bing/博查/智谱/Tavily）+ 读网页
#     ai_parts/tools.py       function calling 工具注册表 + 长文落盘 spill
#
# 兼容说明：requests 与全部旧名字仍从本模块导入/patch —— 子模块运行时
# 经 _facade_attr()/_rq() 回读 facade，`mock.patch.object(ai_client,
# "web_search")`、`ac.requests = fake` 等既有注入方式不受拆分影响。

import base64
import hashlib
import json
import tempfile
import threading
import time
from pathlib import Path

from PyQt5.QtCore import QThread, pyqtSignal


try:
    import requests
except ImportError:          # 缺库时推迟到调用时报人话错误
    requests = None

try:
    from .ai_parts.http import (
        MAX_IMAGES_BYTES, CONNECT_TIMEOUT, READ_TIMEOUT,
        RETRY_BACKOFF_SECONDS, _OPTIONAL_BODY_KEYS, ChatError, _int_cfg,
        normalize_base, error_message, list_models, _RoundState,
        NO_PROXY, request_with_fallback,
        _merge_usage, _safe_temperature, _stream, _stream_round, _STOP,
        _handle_line, build_image_content,
    )
    from .ai_parts.websearch import (
        web_search, _format_results, _err_detail, _post_json,
        _search_bocha, _search_zhipu, _search_tavily, _search_bing,
        _bing_fetch, _keyword_query, _looks_degraded,
        _html_to_text, _fetch_page_text,
    )
    from .ai_parts.tools import (
        SPILL_DIR, SPILL_MAX_CHARS, SPILL_PAGE_CHARS, SPILL_TTL_HOURS,
        _TOOLS, _spill_save, _tool_web_search, _tool_read_webpage,
        _tool_read_spill, _tool_webpage_def, TOOLS, tool_definitions,
        WEB_SEARCH_TOOLS, READ_WEBPAGE_TOOLS, _canonical_args,
        MAX_SEARCH_ROUNDS, TOTAL_TOOL_CAP, WEB_TOOL_NAMES, _extract_sources,
        _renumber_results, filter_useful_sources, strip_answer_links,
    )
    from .ai_parts.verify import (
        DECOMPOSE_PROMPT, FIXED_MARKER, build_review_prompt,
        collect_problems, is_complex_question, is_self_check_ok,
        parse_review_reply, strip_out_of_range_citations,
        PLAN_PROMPT, parse_plan, build_plan_instruction,
    )
    from .ai_parts.local_tools import parse_generated_files
except ImportError:  # 被当成普通脚本运行
    from ai_parts.http import (
        MAX_IMAGES_BYTES, CONNECT_TIMEOUT, READ_TIMEOUT,
        RETRY_BACKOFF_SECONDS, _OPTIONAL_BODY_KEYS, ChatError, _int_cfg,
        normalize_base, error_message, list_models, _RoundState,
        NO_PROXY, request_with_fallback,
        _merge_usage, _safe_temperature, _stream, _stream_round, _STOP,
        _handle_line, build_image_content,
    )
    from ai_parts.websearch import (
        web_search, _format_results, _err_detail, _post_json,
        _search_bocha, _search_zhipu, _search_tavily, _search_bing,
        _bing_fetch, _keyword_query, _looks_degraded,
        _html_to_text, _fetch_page_text,
    )
    from ai_parts.tools import (
        SPILL_DIR, SPILL_MAX_CHARS, SPILL_PAGE_CHARS, SPILL_TTL_HOURS,
        _TOOLS, _spill_save, _tool_web_search, _tool_read_webpage,
        _tool_read_spill, _tool_webpage_def, TOOLS, tool_definitions,
        WEB_SEARCH_TOOLS, READ_WEBPAGE_TOOLS, _canonical_args,
        MAX_SEARCH_ROUNDS, TOTAL_TOOL_CAP, WEB_TOOL_NAMES, _extract_sources,
        _renumber_results, filter_useful_sources, strip_answer_links,
    )
    from ai_parts.verify import (
        DECOMPOSE_PROMPT, FIXED_MARKER, build_review_prompt,
        collect_problems, is_complex_question, is_self_check_ok,
        parse_review_reply, strip_out_of_range_citations,
        PLAN_PROMPT, parse_plan, build_plan_instruction,
    )
    from ai_parts.local_tools import parse_generated_files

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
MAX_CONTINUATIONS = 3      # length 截断后的最大续写段数（防死循环烧 token）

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


_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四",
             "星期五", "星期六", "星期日")


def _current_date_hint(config=None):
    """system prompt 末尾的「当前日期」行（质量提升，2026-12-03）。

    模型自身不知道今天是几号：问「今天星期几 / 明天有什么安排 / 最近的
    新闻」时容易凭训练记忆瞎答，联网搜索关键词里也写错日期。把当天日期
    直接注入，既省去一次 get_current_time 工具往返，也让相对日期与搜索
    时效稳定。具体时刻、教学周仍走 get_current_time 工具。
    测试可用 config["_today"]（datetime.date）固定日期做断言。
    """
    import datetime
    today = (config or {}).get("_today") or datetime.date.today()
    return ("当前日期：%d年%d月%d日 %s。凡涉及「今天/昨天/明天/后天/下周」"
            "等相对日期都以此为准，别凭记忆猜；联网搜索需要带日期时也用这个"
            "日期。需要具体几点几分或教学周，仍调 get_current_time 确认。"
            % (today.year, today.month, today.day,
               _WEEKDAYS[today.weekday()]))


def build_system_prompt(config):
    """组装 system prompt。

    认真模式（config["serious_mode"]）：底座身份 + 严谨工作守则 +
    能力层——不注入任何性格卡，语气专业；要求先查证再回答并用 [n]
    标注来源（见技术栈方案）。
    闲聊模式：底座身份 + 人设卡（可选）+ 扮演规则 + 能力层。
    两种模式末尾统一追加「当前日期」行（质量提升：模型据此正确解析
    相对日期与时效搜索，见 _current_date_hint）。
    """
    from . import ai_config
    if config.get("serious_mode"):
        parts = [ai_config.FIXED_IDENTITY, ai_config.SERIOUS_RULES,
                 ai_config.CAPABILITY_PROMPT]
        parts.append(_current_date_hint(config))
        return "\n\n".join(parts)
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

    def __init__(self, config, history, user_text, parent=None):
        super().__init__(parent)
        messages = []
        # system prompt：认真模式=严谨守则；闲聊=人设（可选）+ 能力层
        sys_prompt = build_system_prompt(config)
        # 复杂问题拆解（Agent 化改造）：认真模式下多部分问题追加拆解
        # 指令，让模型先列子问题清单再逐个查证；简单问题维持原样。
        if config.get("serious_mode") and is_complex_question(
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
        self.reasoning_text = ""        # 本次回复累计的思考过程全文
        self.tool_materials = []        # 全部工具返回原文（诊断用）
        self.web_material_text = ""     # 联网工具资料拼接（数据溯源校验用）
        self.verification = None        # 交付前校验报告 {"problems": [...]}
        self._complex_question = is_complex_question(_plain_text(user_text))
        self.plan = []                  # 规划轮解析出的执行计划（空=未规划）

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
        spec = TOOLS.get(name)
        if spec is None:
            return "工具调用参数无效，请直接凭已有知识回答。"
        # read_webpage 打开过的链接 = 模型明确用到的资料（来源精选的
        # 一级信号，比「搜索命中」可靠）；无论读取成败都记录。
        if name == "read_webpage":
            u = str(args.get("url") or "").strip()
            if u.startswith(("http://", "https://")):
                self.read_urls.add(u)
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
            result = spec["handler"](args, self._payload["config"])
            elapsed = time.monotonic() - t0
            if elapsed > spec.get("timeout_s", 30):
                # 方案二：超时提醒（工具还是完成了，但用户知道它慢）
                self.sig_status.emit("⏱ %s 用了 %.0f 秒" % (name, elapsed))
        except Exception as e:                     # handler 已自我兜底，再兜一层
            result = "工具执行失败（%s）。请凭已有知识回答。" % e
        if result is None:
            return spec.get("invalid_msg",
                            "工具调用参数无效，请直接凭已有知识回答。")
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
        serious = bool(cfg.get("serious_mode"))
        if serious:
            # 认真模式预设：低随机度 + 专用回答长度（技术栈方案 4.1）
            cfg = dict(cfg)
            cfg["temperature"] = cfg.get("serious_temperature", 0.3)
            # 坏值容错：serious_max_tokens 被改坏时回退 4096（与兜底
            # 显示值一致），不能让坏值流到协议层（KNOWN_ISSUES #28）
            cfg["max_tokens"] = _int_cfg(cfg, "serious_max_tokens", 4096, 1)
            # 兜底必须与 ai_config.DEFAULTS 及设置界面显示值一致（4096）：
            # 老版本这里是 2048，缺键时「显示 4096 实际跑 2048」，
            # 认真模式长回答会被莫名掐短（2026-12-03 审计）
            self._payload["config"] = cfg
        max_rounds = (_int_cfg(cfg, "max_tool_rounds", 10, 1) if serious
                      else MAX_SEARCH_ROUNDS)
        messages = list(self._payload["messages"])
        # 联网工具开关：闲聊模式用户可关；认真模式强制开（用户手动开
        # 认真模式即表示要联网查证）。本地工具（计算器/课表/记忆等）
        # 不依赖联网，恒注入——关「联网搜索」只摘掉 web_search 三件套。
        web_enabled = bool(cfg.get("web_search", True)) or serious
        use_tools = True
        # 方案三：本轮回合内的重复工具调用检测（同名同参 → 提醒模型）。
        # 生命周期是「一次回复」，跨消息不提醒——避免误伤合理的再次搜索。
        seen_calls = {}
        web_rounds = 0      # 联网工具轮数（受 max_rounds 限制）
        total_rounds = 0    # 全部工具轮数（安全兜底，防死循环烧 token）
        cont_rounds = 0          # length 截断已续写的段数（方案十质量修复一）
        trunc_tool_retries = 0   # 工具调用参数被截断的原样重试次数
        empty_budget_retries = 0  # 思考吃光额度（空正文+length）的加倍重试次数
        budget_notified = False  # 额度收尾指令只注入一次（质量修复二）
        chunks = []
        usage_total = None
        # 规划-执行-反思（第二期，2026-11-30）：认真模式的复杂问题先跑
        # 一轮「规划轮」产出显式子任务清单，注入用户消息后再进工具循环
        # （执行），交付时自检轮对照计划核对完成度（反思，见
        # _verify_and_fix）。规划失败/解析不出/开关关闭 → plan 为空，
        # 全流程与升级前完全一致。闲聊模式与简单问题不经过这里。
        plan = []
        if serious and bool(cfg.get("plan_workflow", True)) and \
                self._complex_question:
            plan = self._run_plan_round(cfg, messages)
        self.plan = plan
        if plan:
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
            while True:
                payload = {"config": cfg, "messages": messages}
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
                            return
                        if ev.get("text"):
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
                    # 个别网关不支持 tools 参数：第一轮就失败、还没吐出
                    # 正文、且错误文本确实指向工具/函数调用时，降级为
                    # 不带工具重试一次。
                    # 2026-11-30 收紧：此前对所有首轮失败无条件重发，
                    # 把 5xx / 400 未知键 / HTML 错误页全都变成双发请求
                    # （test_failure_matrix 三条请求次数/失败语义的锁定
                    # 被击穿，用户白等双倍超时）。协议层已负责「400 点名
                    # tools/reasoning_effort → 剔键重发」，这里只兜错误
                    # 措辞不同的网关；鉴权/网络/断流错误立即上报。
                    msg = str(e).lower()
                    if (use_tools and total_rounds == 0 and not chunks
                            and any(w in msg for w in
                                    ("tool", "function", "工具", "函数"))):
                        use_tools = False
                        continue
                    raise
                if self._stop.is_set():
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
                    # 思考安全网：只思考没正文且被 length 掐断 = 思考流
                    # 把 max_tokens 吃光了（当初因此默认关思考）。加倍
                    # max_tokens 原样重试（≤2 次），开思考模式也不怕
                    # 「只思考不回答」。
                    if (finish_reason == "length" and reasoning_seen
                            and not "".join(round_text).strip()
                            and empty_budget_retries < 2):
                        empty_budget_retries += 1
                        try:
                            mt = int(cfg.get("max_tokens", 1024))
                        except (TypeError, ValueError):
                            mt = 1024
                        cfg = dict(cfg, max_tokens=min(mt * 2, 16384))
                        self.sig_status.emit(
                            "思考占用了输出额度，正在加大额度重试（第 %d 次）…"
                            % empty_budget_retries)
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
                self.sig_failed.emit(str(e))
            return
        except Exception as e:                     # 兜底：任何库层异常
            if not self._stop.is_set():
                self.sig_failed.emit("网络异常：%s" % e)
            return
        # token 用量：规划轮在 _run_plan_round 里已计入 self.usage，
        # 这里与主循环合计合并（非规划路径 self.usage 恒为 None，
        # 行为与升级前一致）。
        self.usage = _merge_usage(usage_total, self.usage)
        # 交付前校验（认真模式，Agent 化改造）：程序侧检查 + 模型自检
        # 轮 + 越界引用兜底。闲聊模式不经过这里（不影响语气与速度）。
        # 规划路径传入 plan：自检轮升级为反思轮，逐项核对计划完成度。
        if serious and "".join(chunks).strip() and not self._stop.is_set():
            chunks = self._verify_and_fix(cfg, messages, chunks, plan=plan)
            if self._stop.is_set():
                return
        # 来源精选：只留回答真正用到的（[n] 引用 / read_webpage 读过 /
        # 正文里出现链接的），而不是把检索到的网页全部堆给用户。
        # 在原文上判定（回答文本的链接清理在 UI 层完成，不影响这里）。
        self.used_sources = filter_useful_sources(
            self.sources, "".join(chunks), self.read_urls)
        if not self._stop.is_set():
            self.sig_done.emit("".join(chunks))

    def _verify_and_fix(self, cfg, messages, chunks, plan=None):
        """认真模式交付前校验（Agent 化改造 + 方案十质量修复）。

        流程：
        1. 程序侧检查（零成本）：[n] 越界引用 + 具体数据溯源，得到疑点；
        2. 模型自检轮（serious_self_check，默认开）：触发面从「动用过
           联网工具」扩大到「有疑点 / 动用过任何工具 / 复杂问题」——
           此前纯推理类复杂问题完全不过自检；把草稿与疑点发回模型
           复核，回复按 parse_review_reply 解析：显式【修正稿】标记
           才替换（sig_replace 通知 UI 重置气泡后整段重放），带说明
           的「自检通过」或纯检查说明保留草稿；自检稿自身被截断
           （finish_reason=length）一律保留草稿——半截修正稿不如
           完整草稿；
        3. 兜底：清掉最终文本里仍越界的引用编号（编号是全局续号，
           越界即幻觉引用）。

        plan（规划-执行-反思第二期）：规划路径的执行计划非空时，
        自检轮额外对照计划逐项核对完成度——即「反思」环节。

        思考模式兼容（2026-11-30）：自检轮固定 reasoning_effort=
        "none"（复核不需要思考，且本环节没有吃额度安全网）；自检轮
        若仍冒出思考（必思考模型），在思考流里先插一条「自检过程的
        思考」分隔，与主回合思考在展示上区分开。思考始终走
        reasoning 通道，不会进入 parse_review_reply 干扰修正稿判定。

        自检轮失败（网络/网关不支持）一律静默保留草稿——校验只提升
        准确性，绝不把主回答弄丢。返回最终 chunks。
        """
        draft = "".join(chunks)
        problems = collect_problems(draft, len(self.sources),
                                    self.web_material_text)
        self.verification = {"problems": list(problems), "fixed": False}
        if plan:
            self.verification["plan"] = list(plan)
        review_enabled = bool(cfg.get("serious_self_check", True))
        had_web = bool(self.sources or self.web_material_text.strip())
        had_tools = bool(self.tool_materials)
        if review_enabled and (problems or had_web or had_tools
                               or self._complex_question or plan):
            try:
                self.sig_status.emit(
                    "反思中：对照执行计划逐项核对回答…"
                    if plan else "自检中：正在核对回答与检索资料…")
                review_msgs = list(messages) + [
                    {"role": "assistant", "content": draft},
                    {"role": "user",
                     "content": build_review_prompt(
                         problems, general=not had_web, plan=plan)},
                ]
                # 自检轮强制关思考：复核是「对照资料核对完整性」的
                # 弱推理任务，开思考只会多烧一倍思考 token；且自检轮
                # 没有主循环的「思考吃光额度」安全网，思考吃掉
                # max_tokens 会让自检静默失效（11-30）。必思考模型
                # （R1 类）仍会流思考，但走 reasoning 展示通道、
                # 且下面加分隔标记，不影响解析。
                review_cfg = dict(cfg, reasoning_effort="none")
                payload = {"config": review_cfg, "messages": review_msgs}
                review_chunks = []
                review_finish = None
                review_think_sep = False
                for ev in _stream_round(payload, self._stop):
                    if self._stop.is_set():
                        return chunks        # 用户停止：保留已有草稿
                    if ev.get("text"):
                        review_chunks.append(ev["text"])
                    elif "reasoning" in ev:
                        if ev.get("reasoning") and not review_think_sep:
                            # 自检轮思考前先发分隔标记：否则主回合思考
                            # 与复核思考在「思考区」连成一片，用户会
                            # 误以为模型把同一个问题想了两遍（11-30）。
                            review_think_sep = True
                            sep = ("\n\n——以下为自检过程的思考——\n"
                                   if self.reasoning_text.strip()
                                   else "以下为自检过程的思考：\n")
                            self.reasoning_text += sep
                            self.sig_reasoning.emit(sep)
                        self.reasoning_text += ev["reasoning"]
                        self.sig_reasoning.emit(ev["reasoning"])
                    elif "tool_calls" in ev:
                        review_finish = ev.get("finish_reason")
                        self.usage = _merge_usage(self.usage, ev.get("usage"))
                if self._stop.is_set():
                    return chunks
                reviewed = "".join(review_chunks)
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
            except Exception:
                pass                          # 自检轮失败：保留草稿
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
            "".join(chunks), len(self.sources), self.web_material_text)
        return chunks

    def cancel(self):
        self._stop.set()
