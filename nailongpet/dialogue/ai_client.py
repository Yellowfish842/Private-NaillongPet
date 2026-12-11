
import json
import threading
import time

from PyQt5.QtCore import QThread, pyqtSignal


from .ai_parts.http import (
    ChatError, _merge_usage, _stream_round, build_image_content,
)
from .ai_parts.tools import (
    TOOLS, tool_definitions, _canonical_args, TOTAL_TOOL_CAP, WEB_TOOL_NAMES, _extract_sources, _renumber_results,
    filter_useful_sources, LAST_FETCHED_IMAGE, BROWSER_PERMISSION_MARKER,
)
from .ai_parts.canvas_tools import canvas_available
from .ai_parts.verify import (
    DECOMPOSE_PROMPT, build_review_prompt, collect_problems,
    is_complex_question, parse_review_reply, strip_out_of_range_citations,
    PLAN_PROMPT, parse_plan, build_plan_instruction,
)
from .ai_parts.local_tools import parse_generated_files, todo_prompt_hint
from .harness import modes as harness_modes
from .harness import session_log as slog


VISION_NOTE_PREFIX = "【工具取回的图片实况】"
MAX_VISION_IMAGES_PER_REPLY = 4


def _is_vision_note(msg):
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    c = msg.get("content")
    return (isinstance(c, list)
            and any(isinstance(p, dict)
                    and str(p.get("text") or "").startswith(
                        VISION_NOTE_PREFIX) for p in c))


def _plain_text(user_text):
    if isinstance(user_text, str):
        return user_text
    if isinstance(user_text, list):
        return " ".join(p.get("text", "") for p in user_text
                        if isinstance(p, dict))
    return ""


MAX_CONTINUATIONS = 6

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

VERIFY_TOOL_ROUNDS = 4
VERIFY_WEB_ROUNDS = 3
VERIFY_MAX_PASSES = 2


_CONTEXT_OVERFLOW_WORDS = (
    "context length", "context_length", "context window", "maximum context",
    "too many tokens", "token limit", "reduce the length", "input length",
    "prompt is too long", "上下文", "超出长度", "超过长度",
)


def _looks_like_context_overflow(msg):
    m = (msg or "").lower()
    return any(w in m for w in _CONTEXT_OVERFLOW_WORDS)


def _trim_messages_for_overflow(messages):
    from .compaction import estimate_tokens
    total = sum(estimate_tokens(str(m.get("content") or ""))
                for m in messages if isinstance(m, dict))
    if total < 2000:
        return None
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

_TECH_CONTENT_RULE = (
    "干活内容保真规则：代码、数学公式（LaTeX）、JSON、表格和写入文件的"
    "文本内容必须技术准确、使用规范表达——代码注释与标识符里不要夹带"
    "角色口癖，公式符号该用 h 就用 h、该用 c 就用 c，不要为了语气改写；"
    "角色语气只出现在面向主人解说的自然语言部分。"
)


def _current_date_hint(config=None):
    import datetime
    today = (config or {}).get("_today") or datetime.date.today()
    return ("当前日期：%d年%d月%d日 %s。凡涉及「今天/昨天/明天/后天/下周」"
            "等相对日期都以此为准，别凭记忆猜；联网搜索需要带日期时也用这个"
            "日期。需要具体几点几分或教学周，仍调 get_current_time 确认。"
            % (today.year, today.month, today.day,
               _WEEKDAYS[today.weekday()]))


def build_system_prompt(config):
    from . import ai_config
    parts = [ai_config.FIXED_IDENTITY]
    if config.get("persona_enabled", True):
        persona = (config.get("persona_prompt") or "").strip() \
            or ai_config.DEFAULT_PERSONA
        parts.append(ai_config.PERSONA_HEADER + persona)
        parts.append(ai_config.PERSONA_RULES)
    parts.append(ai_config.CAPABILITY_PROMPT)
    try:
        if canvas_available():
            parts.append(
                "【Canvas 直连】本机已保存 Canvas 访问令牌。用户问作业、"
                "DDL、课程、近期日程、课程资料/课件时，先调用 canvas_data "
                "工具读取真实数据（action=assignments / upcoming / courses / "
                "materials），不要凭记忆猜，也不要说自己没有 Canvas 权限；"
                "令牌已在本机，不需要用户再提供。回答时把截止时间和课程"
                "写清楚，链接可直接给用户打开。")
    except Exception:
        pass
    parts.append(_current_date_hint(config))
    return "\n\n".join(parts)


class ChatClient(QThread):
    sig_delta = pyqtSignal(str)
    sig_reasoning = pyqtSignal(str)
    sig_done = pyqtSignal(str)
    sig_failed = pyqtSignal(str)
    sig_status = pyqtSignal(str)
    sig_replace = pyqtSignal()
    sig_reset = pyqtSignal(str)

    def __init__(self, config, history, user_text, parent=None, trace=None):
        super().__init__(parent)
        self._trace = trace
        messages = []
        sys_prompt = build_system_prompt(config)
        todo_hint = todo_prompt_hint(config)
        if todo_hint:
            sys_prompt += "\n\n" + todo_hint
        if config.get("plan_workflow", True) and is_complex_question(
                _plain_text(user_text)):
            sys_prompt += "\n\n" + DECOMPOSE_PROMPT
        messages.append({"role": "system", "content": sys_prompt})
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})
        self._payload = {"config": dict(config), "messages": messages}
        self._stop = threading.Event()
        self.usage = None
        self.sources = []
        self.used_sources = None
        self.output_files = []
        self.read_urls = set()
        self._fetched_images = []
        self.reasoning_text = ""
        self.request_started_at = None
        self.first_content_at = None
        self.tool_materials = []
        self.web_material_text = ""
        self.verification = None
        self._complex_question = is_complex_question(_plain_text(user_text))
        self.plan = []

    def thinking_seconds(self):
        if (self.first_content_at is not None
                and self.request_started_at is not None):
            return max(0.0, self.first_content_at
                       - self.request_started_at)
        return None

    def _log(self, kind, **data):
        trace = getattr(self, "_trace", None)
        if trace is None:
            return
        try:
            trace(kind, **data)
        except Exception:
            pass

    def _exec_tool(self, tool_call):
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
                self.sig_status.emit("⏱ %s 用了 %.0f 秒" % (name, elapsed))
        except Exception as e:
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
        if isinstance(result, str) and result:
            self.tool_materials.append(result)
            if name in WEB_TOOL_NAMES:
                self.web_material_text += "\n\n" + result
        if spec.get("collect_files") and isinstance(result, str):
            for fp in parse_generated_files(result):
                if fp not in self.output_files and \
                        len(self.output_files) < 10:
                    self.output_files.append(fp)
        if spec.get("collect_sources"):
            result = _renumber_results(result, len(self.sources))
            for s in _extract_sources(result):
                if all(s.get("url") != old.get("url")
                       for old in self.sources):
                    self.sources.append(s)
        return result

    def _attach_fetched_images(self, messages):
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
            return []
        return parse_plan("".join(parts))

    def run(self):
        cfg = self._payload["config"]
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
        web_enabled = spec.web_enabled
        use_tools = spec.use_tools
        self.request_started_at = time.time()
        self._log(slog.KIND_REQUEST_START, mode=spec.name,
                  model=str(cfg.get("model") or ""),
                  web=web_enabled, tools=use_tools,
                  messages=len(messages))
        seen_calls = {}
        web_rounds = 0
        total_rounds = 0
        cont_rounds = 0
        trunc_tool_retries = 0
        empty_budget_retries = 0
        reasoning_dropped = False
        budget_notified = False
        context_trimmed = False
        vision_stripped = False
        chunks = []
        usage_total = None
        plan = []
        if spec.plan and self._complex_question:
            plan = self._run_plan_round(cfg, messages)
        self.plan = plan
        if plan:
            self._log(slog.KIND_PLAN, steps=list(plan))
            block = build_plan_instruction(plan)
            last = dict(messages[-1])
            c = last.get("content")
            if isinstance(c, list):
                last["content"] = list(c) + [{"type": "text", "text": block}]
            else:
                last["content"] = (c or "") + "\n\n" + block
            messages[-1] = last
            brief = "；".join(p if len(p) <= 24 else p[:24] + "…"
                              for p in plan)
            self.sig_status.emit("🗂 执行计划（%d 步）：%s"
                                 % (len(plan), brief))
        try:
            abort = {}
            while True:
                abort.clear()
                payload = {"config": cfg, "messages": messages,
                           "stream_abort": abort}
                if reasoning_dropped:
                    payload["drop_reasoning_effort"] = True
                if use_tools and total_rounds < TOTAL_TOOL_CAP:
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
                                self.first_content_at = time.time()
                            round_text.append(ev["text"])
                            chunks.append(ev["text"])
                            self.sig_delta.emit(ev["text"])
                        elif "reasoning" in ev:
                            reasoning_seen = True
                            self.reasoning_text += ev["reasoning"]
                            self.sig_reasoning.emit(ev["reasoning"])
                        elif "tool_calls" in ev:
                            tool_calls = ev["tool_calls"]
                            finish_reason = ev.get("finish_reason")
                            usage_total = _merge_usage(
                                usage_total, ev.get("usage"))
                except ChatError as e:
                    if abort.get("mid_stream_abort") and chunks:
                        self.sig_status.emit(
                            "续写没能接上，先交付已生成的部分。")
                        break
                    msg = str(e).lower()
                    if (use_tools and total_rounds == 0 and not chunks
                            and any(w in msg for w in
                                    ("tool", "function", "工具", "函数"))):
                        use_tools = False
                        continue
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
                    break
                if finish_reason == "length" and trunc_tool_retries < 2:
                    trunc_tool_retries += 1
                    if round_text:
                        for _ in round_text:
                            if chunks:
                                chunks.pop()
                        self.sig_reset.emit("".join(chunks))
                    self.sig_status.emit("工具调用参数被截断，正在重试…")
                    continue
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
                        content = BUDGET_WRAPUP_ALL
                    else:
                        content = self._exec_tool(tc)
                    fn = (tc.get("function") or {})
                    key = (fn.get("name") or "",
                           _canonical_args(fn.get("arguments")))
                    seen_calls[key] = seen_calls.get(key, 0) + 1
                    if seen_calls[key] > 1:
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
                self._attach_fetched_images(messages)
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
        except Exception as e:
            if not self._stop.is_set():
                self._log(slog.KIND_FAILED, error=str(e)[:300])
                self.sig_failed.emit("网络异常：%s" % e)
            return
        self.usage = _merge_usage(usage_total, self.usage)
        if spec.verify and "".join(chunks).strip() and not self._stop.is_set():
            chunks = self._verify_and_fix(cfg, messages, chunks, plan=plan)
            if self._stop.is_set():
                self._log(slog.KIND_CANCELLED)
                return
            self._log(slog.KIND_VERIFY,
                      problems=len((self.verification or {})
                                   .get("problems") or []))
        self.used_sources = filter_useful_sources(
            self.sources, "".join(chunks), self.read_urls)
        if not self._stop.is_set():
            final_text = "".join(chunks)
            if not final_text.strip():
                self._log(slog.KIND_FAILED,
                          error="模型只产生思考，未生成正文")
                return
            self._log(slog.KIND_DONE, chars=len(final_text),
                      rounds=total_rounds, usage=self.usage)
            self.sig_done.emit(final_text)

    def _run_review_round(self, review_cfg, review_msgs, label="查证"):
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
                wrapup_notified = True
                messages.append({"role": "user",
                                 "content": VERIFY_WRAPUP})
                continue
            if (not tool_calls and finish == "length" and reasoning_seen
                    and not "".join(round_text).strip()
                    and empty_retries < 1):
                empty_retries += 1
                try:
                    mt = int(review_cfg.get("max_tokens", 8192))
                except (TypeError, ValueError):
                    mt = 8192
                review_cfg = dict(review_cfg, max_tokens=min(mt * 2, 16384))
                continue
            return "".join(round_text), finish, messages

    def _verify_and_fix(self, cfg, messages, chunks, plan=None):
        draft = "".join(chunks)

        def _materials():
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
            review_cfg = dict(cfg, max_tokens=min(mt * 2, 16384))
            passes = 0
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
                        return chunks
                    if reviewed_msgs:
                        review_base = reviewed_msgs
                    kind, fixed = parse_review_reply(reviewed)
                    if (kind == "fixed" and fixed
                            and fixed.strip() != draft.strip()
                            and review_finish != "length"):
                        chunks = [fixed]
                        draft = fixed
                        self.verification["fixed"] = True
                        self.sig_replace.emit()
                        self.sig_delta.emit(fixed)
                        problems = collect_problems(draft, len(self.sources),
                                                    _materials())
                        if not problems:
                            break
                        continue
                except Exception:
                    pass
                break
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
