"""发送与流式请求生命周期 mixin：send/stop/重试/收尾。"""

from PyQt5.QtCore import QTimer

try:
    from .. import ai_config
    from ..ai_client import (ChatClient, build_image_content, ChatError,
                             strip_answer_links)
    from ..compaction import build_model_history
    from ..file_extract import extract_text
    from .common import (THINKING_TEXT, _flatten_for_model, _history_save,
                         _sessions_save, _usage_to_tokens,
                         _generated_files_meta)
except ImportError:
    import ai_config
    from ai_client import (ChatClient, build_image_content, ChatError,
                           strip_answer_links)
    from compaction import build_model_history
    from file_extract import extract_text
    from chat_parts.common import (THINKING_TEXT, _flatten_for_model,
                                   _history_save, _sessions_save,
                                   _usage_to_tokens, _generated_files_meta)


# 「继续」被中止回答时发给模型的续写指令（作为最后一条 user 消息）：
# 半截回答以 assistant 上下文附上，指令要求紧接其后续写、不重复。
CONTINUE_PROMPT = ("（上一条回复被中断了。请从中断处紧接着往下写，"
                   "不要重复已经写出的内容，也不要重新开场。）")


# 步骤行注释（2026-12-01 用户要求）：工具状态文案 → 加「用了什么工具、
# 做了什么」的前缀，思考过程展开后每一步都能一眼看懂。状态文案由
# ai_parts/tools.py / local_tools.py 注册表给出（如「正在搜索: {query}」），
# 这里只做展示层加工，匹配不到的原文照上（新工具不注释也不会出错）。
_STEP_LABELS = (
    ("正在搜索", "🔍 联网搜索 — 检索网页资料，获取问题的最新信息"),
    ("正在读取网页正文", "📖 打开网页 — 读取搜索结果全文，找具体数据"),
    ("继续读取网页全文", "📖 续读网页 — 上页没读完，接着读剩余部分"),
    ("正在检索资料库", "🗂 检索资料库 — 在你保存的资料里查找相关内容"),
    ("正在查看课表", "📅 查看课表 — 读取课程表安排"),
    ("正在看时间", "🕐 查看时间 — 获取当前日期与时间"),
    ("正在查天气", "🌤 查询天气 — 获取天气实况信息"),
    ("正在计算", "🧮 使用计算器 — 计算给出的算式"),
    ("正在运行 Python", "🐍 运行 Python — 执行代码做计算/画图处理数据"),
    ("正在查词典", "📔 查词典 — 查询词语的解释"),
    ("正在查百科", "📚 查百科 — 查询词条的背景知识"),
    ("正在记下", "🧠 记住信息 — 把这条信息写进长期记忆"),
    ("正在翻记忆", "🧠 翻找记忆 — 回看之前记住过的信息"),
)


def _annotate_step(msg):
    """给工具状态文案加「工具 + 做了什么」注释；已带注释则原样返回。"""
    s = str(msg or "")
    for key, label in _STEP_LABELS:
        if key in s:
            return "%s — %s" % (label, s)
    return s


# 内置步骤行（不经工具注册表，由 UI 侧在流切换时自加），同样带注释。
# 「思考中/组织回答/自检修正」原词保留在行内——测试与历史数据按关键词匹配。
STEP_THINKING = "💭 思考中 — 模型正在梳理思路、规划回答内容"
STEP_ORGANIZE = "📝 组织回答 — 把思考与查到的资料整理成回答，逐字输出"
STEP_SELF_CHECK = "✅ 自检修正 — 复核回答内容，发现问题就用修正稿替换"


class SendStreamMixin(object):
    # ================= 发送 =================
    def send(self):
        # toPlainText() 会把内嵌胶囊图片字符输出为 U+FFFC（对象占位符）；
        # 附件内容走独立的文件块/图片通道，这里只留纯文字
        text = self._input.toPlainText().replace("\ufffc", "").strip()
        images = list(self._pending_images)
        files = list(self._pending_files)
        if not text and not images and not files:
            return
        if (self._stream_start is not None or
                (self._client is not None and self._client.isRunning())):
            self._set_status("奶龙还在说话呢，等一下下…")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_brain()
            return
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return

        # 提取文件文本，作为附件块拼进消息（模型即可读到文档内容）
        files_meta = []
        file_blocks = []
        failed = []
        for p in files:
            meta = self._file_meta(p)
            body, note = extract_text(p)
            if body is None:
                failed.append("%s（%s）" % (meta["name"], note))
                continue
            header = "[附件文件 %s · %s]%s" % (
                meta["name"], meta["kind"].upper(),
                (" " + note) if note else "")
            file_blocks.append("%s\n%s\n[/附件结束]" % (header, body))
            files_meta.append(meta)
        if failed:
            self._set_status("这些文件无法读取，已跳过：%s" % "；".join(failed[:2]))
        if files_meta and not text and not images and not file_blocks:
            return
        file_text = "\n\n".join(file_blocks)
        full_text = text
        if file_text:
            full_text = (text + "\n\n" + file_text) if text else file_text

        # 组装消息：有图 -> vision 数组；无图 -> 纯文本
        if images:
            try:
                content = build_image_content(full_text, images)
            except ChatError as e:
                self._set_status(str(e))
                return
        else:
            content = full_text

        # 在创建新消息前刷新配置，避免人设变化重绘时抹掉流式气泡。
        self.refresh_config()
        self._input.clear()
        self._clear_pending_attachments()
        # 纯文件消息不再把文件名重复进文字——文件以 chip 胶囊展示
        bubble_text = text or ""
        self._append_bubble("user", bubble_text, image_paths=images,
                            files=files_meta)
        user_entry = {"role": "user", "content": content}
        if images:
            user_entry["images"] = [str(p) for p in images]
        if files_meta:
            user_entry["files"] = files_meta
        self._history.append(user_entry)
        self._trim_history()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._session_sync()
        self._sync_reply_history_indices()
        self._launch_request(content)

    def _launch_request(self, content, extra_history=None, seed_reply="",
                        keep_user_tail=False):
        """对当前 _history（末尾应是一条 user 消息）发起新一轮请求。

        send()、错误气泡的「↻ 重试」与「已终止」气泡的「继续」共用：
        挂 pending 气泡、构建模型历史、启动 ChatClient、把发送按钮
        切为「■ 停止」。

        extra_history：只进模型历史、不进界面与落盘历史的额外消息
        （「继续」时把半截回答作为 assistant 上下文附上，压缩之后
        追加——半截回答永远保留，不参与摘要截断）；
        seed_reply：流式气泡的种子文本——「继续」时预填已生成的半截
        回答，增量直接接在其后，完成时合并成一条完整回复落历史；
        keep_user_tail：True 时保留历史末尾的 user 消息（默认剥掉，
        因为常规请求的 content 就是它；「继续」的 content 是续写
        指令，原提问必须留在模型历史里）。
        """
        self._full_reply = seed_reply or ""
        # 续写种子：done/replace 携带的都是「本轮新生成部分」，
        # 有种子时不能拿它们覆盖半截回答（见 _on_done/_on_replace）
        self._stream_seed = seed_reply or ""
        self._stream_generation += 1
        generation = self._stream_generation
        # Pi 式 agent 过程区：本轮的步骤行与思考流从头累计
        self._stream_steps = []
        self._stream_reasoning = ""
        self._stream_reasoning_shown = False
        self._stream_thinking_expanded = True   # 生成中默认展开思考区
        self._stream_mode = "content"
        import time as _time
        self._stream_started_at = _time.time()   # 完成后展示用时
        self._reset_stream_pending()
        self._append_bubble("assistant", seed_reply or THINKING_TEXT,
                            pending=True)
        self._set_status("")

        # 发给模型的历史：先压成纯文本（vision→text，省 token 防旧图反复
        # 上传），再按 token 预算拼装——超预算部分滚动成「前情纪要」
        # （方案一 compaction），取代旧的固定 20 条硬截断；
        # 末条 user 消息由 content 单独传入，不重复进 history。
        flat = [_flatten_for_model(m) for m in self._history]
        if (not keep_user_tail and flat and self._history
                and self._history[-1].get("role") == "user"):
            flat = flat[:-1]
        # 空内容的「已终止」占位（一个字没出就停止）不发给模型：
        # 部分 OpenAI 兼容后端拒绝空 assistant content，且它对续写
        # 语境毫无贡献。
        flat = [m for m in flat
                if not (m.get("role") == "assistant"
                        and not str(m.get("content") or "").strip())]
        memo = self._session.get("memo") if self._session else None
        serious = bool(self._cfg.get("serious_mode"))
        if serious:
            # 认真模式隔离：闲聊期滚动生成的前情纪要可能固化人设语气
            # （卖萌、零食梗），不注入；认真期间也不生成/保存新纪要
            # （summarize=None → 超预算退化为纯截断）。关掉认真模式后
            # 闲聊纪要原样保留，两侧互不污染。
            memo = None
            summarize = None
        else:
            summarize = self._make_memo
        history, new_memo = build_model_history(
            flat, self._cfg, memo=memo, summarize=summarize)
        if extra_history:
            # 续写上下文压缩后再追加：半截回答不受摘要/截断影响
            history = list(history) + list(extra_history)
        if self._session is not None and new_memo is not None:
            self._session["memo"] = new_memo
            try:
                _sessions_save(self._sessions_data)
            except Exception:
                pass
        self._client = ChatClient(self._cfg, history, content)
        self._client.sig_delta.connect(
            lambda piece: self._on_delta(piece) if generation == self._stream_generation else None)
        self._client.sig_done.connect(
            lambda full: self._on_done(full) if generation == self._stream_generation else None)
        self._client.sig_failed.connect(
            lambda msg: self._on_failed(msg) if generation == self._stream_generation else None)
        # 认真模式过程透明：🔍 正在搜索 / 📖 正在读取网页 → 状态栏 +
        # 待回复气泡顶部的 agent 步骤块（多轮过程可见）
        self._client.sig_status.connect(
            lambda msg: self._on_client_status(msg)
            if generation == self._stream_generation else None)
        # 自检修正（Agent 化改造）：模型复核后用修正稿替换草稿——
        # 先重置累计区，随后的 sig_delta 携带替换后的完整回答。
        # 测试替身可能没有该信号，用 getattr 兜底。
        sig_replace = getattr(self._client, "sig_replace", None)
        if sig_replace is not None:
            sig_replace.connect(
                lambda: self._on_replace()
                if generation == self._stream_generation else None)
        # 截断重试回滚：被丢弃的截断工具轮带过半截正文时，客户端把
        # 累计正文裁剪后发 sig_reset，UI 重置气泡，避免重试轮重复输出。
        sig_reset = getattr(self._client, "sig_reset", None)
        if sig_reset is not None:
            sig_reset.connect(
                lambda text: self._on_reset(text)
                if generation == self._stream_generation else None)
        # 思考模型（DeepSeek R1 等）的 reasoning 流：灰色小字实时展示。
        # 测试替身可能没有该信号，用 getattr 兜底。
        sig_reasoning = getattr(self._client, "sig_reasoning", None)
        if sig_reasoning is not None:
            sig_reasoning.connect(
                lambda piece: self._on_reasoning(piece)
                if generation == self._stream_generation else None)
        self._btn_send.setText("■ 停止")
        try:
            self._btn_send.clicked.disconnect()
        except TypeError:
            pass
        self._btn_send.clicked.connect(self.stop)
        self._client.start()

    def stop(self):
        if self._client is not None and self._stream_start is not None:
            self._client.cancel()
            self._stream_generation += 1
            self._finish_terminated()

    def _finish_terminated(self):
        """用户中止（点「■ 停止」/关窗）的收尾：已生成的部分保留在气泡
        里，标记「已终止」，动作行以「继续」替代「复制」——点继续从
        中断处接着生成（2026-11-30 用户要求，替代旧的"半截当完成"）。
        """
        partial = self._full_reply
        reply_view_index = self._stream_view_index
        self._replace_pending_bubble(partial, terminated=True,
                                     steps=self._stream_steps)
        entry = {"role": "assistant", "content": partial,
                 "terminated": True}
        self._history.append(entry)
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError:
                pass
        self._session_sync()
        self._reset_send_button()
        self._set_status("已终止：点这条回复下方的「继续」可以接着生成")

    def _continue_terminated(self, mid):
        """「已终止」气泡上的「▶ 继续」：把被中止的回答接着生成完。

        撤掉终止条目后重画，以已生成的部分作流式种子；模型侧把半截
        回答作为 assistant 上下文附上，再用一条隐藏续写指令请求（不
        产生新的用户气泡），增量直接接在种子之后，完成时合并成一条
        完整回复落历史。半截为空（一个字都没出）时退化为对原提问的
        重新请求。
        """
        busy = self._stream_start is not None or (
            self._client is not None and self._client.isRunning())
        if busy:
            self._set_status("奶龙还在回复中，稍后再试")
            return
        mapping = self._reply_history_indices.get(mid)
        if not mapping:
            return
        a_idx = mapping.get("assistant")
        if not isinstance(a_idx, int) or not (0 <= a_idx < len(self._history)):
            return
        entry = self._history[a_idx]
        if not entry.get("terminated"):
            return
        view_idx = next(
            (i for i, m in enumerate(self._history_view_messages)
             if m.get("id") == mid), None)
        if view_idx is None:
            return
        last = self._history[a_idx - 1] if a_idx > 0 else None
        if not isinstance(last, dict) or last.get("role") != "user":
            self._set_status("找不到这条回复对应的提问，无法继续")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_brain()
            return
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return
        partial = entry.get("content")
        if not isinstance(partial, str):
            partial = ""
        # 原提问内容（半截为空时作为普通请求重发）
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", content)
        # 撤掉终止条目（历史 + 视图）再重开流式
        del self._history[a_idx]
        del self._history_view_messages[view_idx]
        self._sync_reply_history_indices()
        self._render_native_history()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._drop_session_memo()    # 撤条目使 covers 错位（#27）
        self._session_sync()
        if partial.strip():
            self._launch_request(
                CONTINUE_PROMPT,
                extra_history=[{"role": "assistant", "content": partial}],
                seed_reply=partial, keep_user_tail=True)
        else:
            self._launch_request(content)
        self._set_status("")

    def _on_client_status(self, msg):
        """工具轮过程状态：状态栏 + 待回复气泡的思考过程区块步骤行。

        步骤行统一过一遍 _annotate_step，补上「用了什么工具、做了
        什么」的注释（2026-12-01 用户要求）。
        """
        if msg and self._stream_start is not None:
            line = _annotate_step(msg)
            if not self._stream_steps or self._stream_steps[-1] != line:
                self._stream_steps.append(line)
                self._rewrite_pending_bubble()
        self._set_status(msg)

    def _on_replace(self):
        """自检修正：修正稿替换草稿——清空累计区（_full_reply 是整泡
        重画的数据源），随后的 sig_delta 重建气泡正文。

        思考区（_stream_reasoning）与步骤块保留；增量渲染的前缀缓存
        由 _stream_body_html 在检测到内容变化时自然失效。
        """
        if self._stream_start is None:
            return
        # 续写轮（有种子）：清到种子而不是空，随后的修正稿 delta 是
        # 完整回答正文（模型已知半截，修正稿直接接着种子重建正文）
        self._full_reply = self._stream_seed
        self._stream_pending_text = ""
        self._stream_mode = "content"
        if (not self._stream_steps
                or self._stream_steps[-1] != STEP_SELF_CHECK):
            self._stream_steps.append(STEP_SELF_CHECK)
        self._rewrite_pending_bubble()

    def _on_reset(self, text):
        """截断重试回滚：被丢弃的截断稿已从客户端累计里剪掉，气泡
        同步重置为回滚后的累计正文（text 不含续写种子）。与
        _on_replace 的区别：这不是「自检修正」，不追加修正步骤行。
        """
        if self._stream_start is None:
            return
        self._full_reply = self._stream_seed + (text or "")
        self._stream_pending_text = ""
        self._stream_mode = "content"
        self._rewrite_pending_bubble()

    def _on_reasoning(self, piece):
        """思考模型的 reasoning 流：灰色思考区实时流入待回复气泡。

        首个思考增量到达时立即重画气泡（步骤块 + 思考区标签）；之后
        标记脏区，由 30ms 合批定时器驱动整泡重画（渲染式流式统一走
        _rewrite_pending_bubble，见 _flush_streaming_bubble）。
        """
        if not piece or self._stream_start is None:
            return
        if not self._stream_reasoning_shown:
            self._stream_reasoning_shown = True
            self._stream_mode = "reasoning"
        if (not self._stream_steps
                or self._stream_steps[-1] != STEP_THINKING):
            self._stream_steps.append(STEP_THINKING)
            self._rewrite_pending_bubble()
        self._stream_reasoning += piece
        self._stream_pending_text += piece   # 脏标记：驱动定时器重画
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _on_delta(self, piece):
        if not piece or self._stream_start is None:
            return
        piece = piece.replace("\r\n", "\n").replace("\r", "\n")
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"):
            # 思考流 → 正文：思考文本由气泡前置区块（reasoning）承载，
            # 正文走渲染路径，不再需要往正文流里插分隔线
            self._stream_mode = "content"
            if (not self._stream_steps
                    or self._stream_steps[-1] != STEP_ORGANIZE):
                self._stream_steps.append(STEP_ORGANIZE)
                self._rewrite_pending_bubble()
        self._full_reply += piece
        self._stream_pending_text += piece   # 脏标记：驱动定时器重画
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _on_done(self, full):
        if self._stream_start is None:
            return
        if self._stream_seed:
            # 续写轮：full 只是本轮新写出的续篇，_full_reply 已是
            # 「种子 + 增量」，直接覆盖会把半截回答弄丢；模型一个字
            # 都没续（full 空）时保留半截原样。
            if full and not self._full_reply.endswith(full):
                self._full_reply += full
        else:
            self._full_reply = (full or self._full_reply
                                or "（奶龙没吭声，再问一次试试？）")
        self._finish_reply()

    def _on_failed(self, msg):
        if self._stream_start is None:
            return
        reply_view_index = self._stream_view_index
        err = "⚠️ " + msg
        self._replace_pending_bubble(err, error=True)
        self._history.append({"role": "assistant", "content": err})
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError:
                pass
        self._session_sync()
        self._reset_send_button()

    def _finish_reply(self):
        # 认真模式：模型有时会在回答末尾自写「参考资料/来源」网址清单，
        # 与程序附在气泡下方的来源链接区重复且编号对不上（用户观感：
        # 两处网址互相矛盾）。这里把链接类内容从正文里清掉，只保留下方
        # 链接区作为唯一来源展示（strip 幂等，正文语义与 ![图片](直链)
        # 原样保留——图片随后会被下载并内嵌显示）。
        if self._cfg.get("serious_mode"):
            cleaned = strip_answer_links(self._full_reply)
            if cleaned.strip():
                self._full_reply = cleaned
        reply_view_index = self._stream_view_index
        usage = self._client.usage if self._client is not None else None
        tokens = _usage_to_tokens(usage, self._full_reply)
        # 认真模式：本次回答引用的来源（气泡底部可点击链接）。
        # 优先取精选结果（只含回答真正用到的：[n] 引用 / 读过正文 /
        # 正文出现链接），检索到但没用到的网页不再全部堆上去。
        if self._client is not None:
            used = getattr(self._client, "used_sources", None)
            sources = list(used) if used is not None else list(
                getattr(self._client, "sources", []) or [])
        else:
            sources = []
        # run_python 产物文件（附件卡片展示，点击打开）
        files_meta = []
        if self._client is not None:
            files_meta = _generated_files_meta(
                getattr(self._client, "output_files", None) or [])
        # 思考模型的思考过程全文（气泡上方灰色块 + 历史留存）
        reasoning = str(getattr(self._client, "reasoning_text", "") or "") \
            if self._client is not None else ""
        # 生成用时（气泡上方「✓ 已完成 · 用时 X 秒」）
        elapsed = None
        if self._stream_started_at:
            import time as _time
            elapsed = max(0.0, _time.time() - self._stream_started_at)
        self._replace_pending_bubble(self._full_reply, tokens=tokens,
                                     sources=sources, reasoning=reasoning,
                                     elapsed=elapsed, files=files_meta,
                                     steps=self._stream_steps)
        entry = {"role": "assistant", "content": self._full_reply,
                 "tokens": tokens}
        if elapsed is not None:
            entry["elapsed"] = round(elapsed, 1)   # 重开会话仍显示用时
        if sources:
            # 历史里保留来源元数据（重开会话引用仍可点）；
            # _flatten_for_model 发给模型时只留 role/content，不膨胀
            entry["sources"] = sources
        if reasoning:
            entry["reasoning"] = reasoning   # 重开会话仍可见思考过程
        if self._stream_steps:
            # agent 步骤（每步做了什么）随回复落历史，重开会话仍可展开回看
            entry["steps"] = list(self._stream_steps)
        if files_meta:
            entry["files"] = files_meta      # 重开会话附件卡片仍在（可打开）
        self._history.append(entry)
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", True):
            # 保存必须包 try：本函数挂在 sig_done 槽链上，PyQt5 对槽内
            # 未捕获异常默认直接 abort 整个进程（磁盘满等 OSError 会把
            # 桌宠当场打挂）。其余保存点都有 try，这里补齐（#25）。
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._session_sync()
        self._ensure_title()
        self._ensure_persona_label()
        self._update_token_total()
        self._reset_send_button()
        # 回答里的 ![描述](图片直链)：未缓存的丢给后台线程下载，
        # 每张就绪合批重画气泡（已缓存的上面 _replace_pending_bubble
        # 重画时已直接内嵌显示）。
        self._maybe_fetch_reply_images(self._full_reply)

    def _maybe_fetch_reply_images(self, text):
        """回复完成后：把正文里未缓存的图片直链丢给后台线程下载。

        已缓存的在 _bubble_html 里已直接渲染成 <img>；未缓存的显示
        「查看原图」占位链接，每张下载成功合批重画气泡替换为真图。
        """
        try:
            from ..ai_parts.imgfetch import (cached_image_path,
                                             extract_image_urls)
            from .img_worker import ImageFetchWorker
        except ImportError:
            from ai_parts.imgfetch import (cached_image_path,
                                           extract_image_urls)
            from img_worker import ImageFetchWorker
        urls = [u for u in extract_image_urls(text)
                if not cached_image_path(u)]
        if not urls:
            return
        worker = ImageFetchWorker(urls, self)
        self._img_workers = getattr(self, "_img_workers", [])
        self._img_workers.append(worker)   # 持引用防 GC；关闭窗口时统一收
        worker.sig_one.connect(lambda url, path: self._on_reply_image_ready())
        worker.sig_done_all.connect(
            lambda ok: self._on_reply_images_done(worker))
        worker.start()

    def _on_reply_image_ready(self):
        """第一张图就绪即安排重画；200ms 内陆续就绪的合并成一次整页重画。"""
        if getattr(self, "_img_redraw_pending", False):
            return
        self._img_redraw_pending = True
        QTimer.singleShot(200, self._redraw_for_images)

    def _redraw_for_images(self):
        """图片就绪后的整页重画（保持滚动位置；流式中不动——完成气泡
        由 _replace_pending_bubble 管辖）。"""
        self._img_redraw_pending = False
        if self._stream_start is not None:
            return
        sb = self._view.verticalScrollBar()
        old, at_bottom = sb.value(), sb.value() >= sb.maximum() - 12
        self._render_native_history()
        sb.setValue(sb.maximum() if at_bottom else old)

    def _on_reply_images_done(self, worker):
        self._img_workers = getattr(self, "_img_workers", [])
        try:
            self._img_workers.remove(worker)
        except ValueError:
            pass
        worker.deleteLater()

    def _reset_send_button(self):
        self._btn_send.setText("发送")
        try:
            self._btn_send.clicked.disconnect()
        except TypeError:
            pass
        self._btn_send.clicked.connect(self.send)
        # QThread 留到退出后再释放，避免运行中的线程被销毁。
        self._input.setFocus()

    def _retry_failed(self, mid):
        """错误气泡上的「↻ 重试」：撤掉失败回复，对原提问重新请求。

        学 one-api/gpt-load 的失败容错思想，但重试决定权交给用户：
        失败回复（红色气泡）删除后保留原提问，直接对现有历史再发起
        一轮请求——不重复追加提问气泡。
        """
        busy = self._stream_start is not None or (
            self._client is not None and self._client.isRunning())
        if busy:
            self._set_status("奶龙还在回复中，稍后再试")
            return
        mapping = self._reply_history_indices.get(mid)
        if not mapping:
            return
        a_idx = mapping.get("assistant")
        if not isinstance(a_idx, int) or not (0 <= a_idx < len(self._history)):
            return
        view_idx = next(
            (i for i, m in enumerate(self._history_view_messages)
             if m.get("id") == mid), None)
        if view_idx is None or not self._history_view_messages[view_idx].get("error"):
            return
        last = self._history[a_idx - 1] if a_idx > 0 else None
        if not isinstance(last, dict) or last.get("role") != "user":
            self._set_status("找不到这条回复对应的提问，无法重试")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_brain()
            return
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return
        # 撤掉失败回复（历史 + 视图），原提问保留在历史末尾
        del self._history[a_idx]
        del self._history_view_messages[view_idx]
        self._sync_reply_history_indices()
        self._render_native_history()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._drop_session_memo()    # 撤条目使 covers 错位（#27）
        self._session_sync()
        # 直接重发原提问的 content（纯文本或 vision 数组均可）
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", content)
        self._launch_request(content)

    def _cleanup_client(self):
        """在主线程安全地收尾旧 client（等线程退出、再丢弃引用）。"""
        c = self._client
        if c is not None:
            c.cancel()
            if not c.wait(2000):
                return False
        self._client = None
        return True
