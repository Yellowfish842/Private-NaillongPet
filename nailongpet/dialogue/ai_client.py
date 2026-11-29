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
        DECOMPOSE_PROMPT, build_review_prompt, collect_problems,
        is_complex_question, is_self_check_ok,
        strip_out_of_range_citations,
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
        DECOMPOSE_PROMPT, build_review_prompt, collect_problems,
        is_complex_question, is_self_check_ok,
        strip_out_of_range_citations,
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


def build_system_prompt(config):
    """组装 system prompt。

    认真模式（config["serious_mode"]）：底座身份 + 严谨工作守则 +
    能力层——不注入任何性格卡，语气专业；要求先查证再回答并用 [n]
    标注来源（见技术栈方案）。
    闲聊模式：底座身份 + 人设卡（可选）+ 扮演规则 + 能力层。
    """
    from . import ai_config
    if config.get("serious_mode"):
        parts = [ai_config.FIXED_IDENTITY, ai_config.SERIOUS_RULES,
                 ai_config.CAPABILITY_PROMPT]
        return "\n\n".join(parts)
    parts = [ai_config.FIXED_IDENTITY]
    if config.get("persona_enabled", True):
        persona = (config.get("persona_prompt") or "").strip() \
            or ai_config.DEFAULT_PERSONA   # 没写人设 = 默认奶龙本体
        parts.append(ai_config.PERSONA_HEADER + persona)
        parts.append(ai_config.PERSONA_RULES)
    parts.append(ai_config.CAPABILITY_PROMPT)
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

    def run(self):
        cfg = self._payload["config"]
        serious = bool(cfg.get("serious_mode"))
        if serious:
            # 认真模式预设：低随机度 + 专用回答长度（技术栈方案 4.1）
            cfg = dict(cfg)
            cfg["temperature"] = cfg.get("serious_temperature", 0.3)
            cfg["max_tokens"] = cfg.get("serious_max_tokens", 2048)
            self._payload["config"] = cfg
        max_rounds = (int(cfg.get("max_tool_rounds", 10)) if serious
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
        chunks = []
        usage_total = None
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
                            self.reasoning_text += ev["reasoning"]
                            self.sig_reasoning.emit(ev["reasoning"])
                        elif "tool_calls" in ev:
                            tool_calls = ev["tool_calls"]
                            usage_total = _merge_usage(
                                usage_total, ev.get("usage"))
                except ChatError:
                    # 个别网关不支持 tools 参数：第一轮就失败时，
                    # 降级为不带工具重试一次（鉴权/网络错误会再次失败并上报）
                    if use_tools and total_rounds == 0 and not chunks:
                        use_tools = False
                        continue
                    raise
                if self._stop.is_set():
                    return
                if not tool_calls:
                    break               # 模型给出最终回答，收工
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
        except ChatError as e:
            if not self._stop.is_set():
                self.sig_failed.emit(str(e))
            return
        except Exception as e:                     # 兜底：任何库层异常
            if not self._stop.is_set():
                self.sig_failed.emit("网络异常：%s" % e)
            return
        self.usage = usage_total
        # 交付前校验（认真模式，Agent 化改造）：程序侧检查 + 模型自检
        # 轮 + 越界引用兜底。闲聊模式不经过这里（不影响语气与速度）。
        if serious and "".join(chunks).strip() and not self._stop.is_set():
            chunks = self._verify_and_fix(cfg, messages, chunks)
            if self._stop.is_set():
                return
        # 来源精选：只留回答真正用到的（[n] 引用 / read_webpage 读过 /
        # 正文里出现链接的），而不是把检索到的网页全部堆给用户。
        # 在原文上判定（回答文本的链接清理在 UI 层完成，不影响这里）。
        self.used_sources = filter_useful_sources(
            self.sources, "".join(chunks), self.read_urls)
        if not self._stop.is_set():
            self.sig_done.emit("".join(chunks))

    def _verify_and_fix(self, cfg, messages, chunks):
        """认真模式交付前校验（Agent 化改造）。

        流程：
        1. 程序侧检查（零成本）：[n] 越界引用 + 具体数据溯源，得到疑点；
        2. 模型自检轮（serious_self_check，默认开；本轮动用过联网工具
           或存在疑点才触发）：把草稿与疑点发回模型复核——回复
           「自检通过」保留草稿，否则用修正稿替换（先发 sig_replace
           通知 UI 重置气泡，再整段重放修正稿）；
        3. 兜底：清掉最终文本里仍越界的引用编号（编号是全局续号，
           越界即幻觉引用）。

        自检轮失败（网络/网关不支持）一律静默保留草稿——校验只提升
        准确性，绝不把主回答弄丢。返回最终 chunks。
        """
        draft = "".join(chunks)
        problems = collect_problems(draft, len(self.sources),
                                    self.web_material_text)
        self.verification = {"problems": list(problems), "fixed": False}
        review_enabled = bool(cfg.get("serious_self_check", True))
        had_web = bool(self.sources or self.web_material_text.strip())
        if problems or (review_enabled and had_web):
            try:
                self.sig_status.emit("自检中：正在核对回答与检索资料…")
                review_msgs = list(messages) + [
                    {"role": "assistant", "content": draft},
                    {"role": "user",
                     "content": build_review_prompt(problems)},
                ]
                payload = {"config": cfg, "messages": review_msgs}
                review_chunks = []
                for ev in _stream_round(payload, self._stop):
                    if self._stop.is_set():
                        return chunks        # 用户停止：保留已有草稿
                    if ev.get("text"):
                        review_chunks.append(ev["text"])
                    elif "reasoning" in ev:
                        self.reasoning_text += ev["reasoning"]
                        self.sig_reasoning.emit(ev["reasoning"])
                    elif ev.get("usage") is not None:
                        self.usage = _merge_usage(self.usage, ev["usage"])
                if self._stop.is_set():
                    return chunks
                reviewed = "".join(review_chunks)
                if (reviewed.strip() and not is_self_check_ok(reviewed)
                        and reviewed.strip() != draft.strip()):
                    # 修正稿替换草稿：UI 重置后整段重放
                    chunks = [reviewed]
                    draft = reviewed
                    self.verification["fixed"] = True
                    self.sig_replace.emit()
                    self.sig_delta.emit(reviewed)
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
