"""发送与流式请求生命周期 mixin：send/stop/重试/收尾。"""

from pathlib import Path

from PyQt5.QtCore import QTimer

from .. import ai_config
from ..ai_client import ChatClient
from ..ai_parts.http import ChatError, build_image_content
from ..ai_parts.imgfetch import cached_image_path, extract_image_urls
from ..ai_parts.tools import strip_answer_links
from ..compaction import build_model_history
from ..file_extract import MAX_FILE_CHARS, extract_dir_tree, \
    extract_full_text, select_relevant
from ..media_extract import extract_media, VIDEO_EXTS
from .common import (THINKING_TEXT, _flatten_for_model, _history_save,
                     _sessions_save, _usage_to_tokens, _generated_files_meta)
from .img_worker import ImageFetchWorker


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
    ("语音转写", "🎙 语音转写 — 把音频/视频里的说话内容转成文字"),
)


def _annotate_step(msg):
    """给工具状态文案加「工具 + 做了什么」注释；已带注释则原样返回。"""
    s = str(msg or "")
    for key, label in _STEP_LABELS:
        if key in s:
            return "%s — %s" % (label, s)
    return s


# 内置步骤行（不经工具注册表，由 UI 侧在流切换时自加），同样带注释。
# 「思考中/组织回答/自检修正」原词保留在行内——历史数据按关键词匹配。
STEP_THINKING = "💭 思考中 — 模型正在梳理思路、规划回答内容"
STEP_ORGANIZE = "📝 组织回答 — 把思考与查到的资料整理成回答，逐字输出"
STEP_SELF_CHECK = "✅ 自检修正 — 复核回答内容，发现问题就用修正稿替换"


class SendStreamMixin(object):
    # ================= 会话事件流（harness/session_log）=================
    def _trace_event(self, kind, **data):
        """把一条事件记进当前会话的账本（append-only 事件流）。

        UI 侧只记业务节点（user/assistant/terminated/model_switch…），
        请求内部的工具轮由 ChatClient 通过 trace 回调写同一本账。
        任何异常都吞掉：账本是观测面，永远不能打断聊天。
        """
        sid = (self._session or {}).get("id")
        if not sid:
            return
        try:
            from ..harness import get_session_log
            get_session_log().append(sid, kind, **data)
        except Exception:
            pass

    # ================= 发送 =================
    def send(self):
        # toPlainText() 会把内嵌胶囊图片字符输出为 U+FFFC（对象占位符）；
        # 附件内容走独立的文件块/图片通道，这里只留纯文字
        text = self._input.toPlainText().replace("\ufffc", "").strip()
        images = list(self._pending_images)
        files = list(self._pending_files)
        dirs = list(self._pending_dirs)
        media = list(self._pending_media)
        if not text and not images and not files and not dirs and not media:
            return
        if (self._stream_start is not None or
                (self._client is not None and self._client.isRunning())):
            self._set_status("奶龙还在说话呢，等一下下…")
            return
        if not ai_config.is_logged_in(self._cfg):
            self.open_settings()
            return
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return

        # 提取文件文本，作为附件块拼进消息（模型即可读到文档内容）。
        # 长文档（2026-12-09）：先完整提取（磁盘缓存），再按本次提问
        # 检索相关段落拼进预算——不再「只提取到前几十页」。
        files_meta = []
        file_blocks = []
        failed = []
        for p in files:
            meta = self._file_meta(p)
            body, note = extract_full_text(p)
            if body is None:
                failed.append("%s（%s）" % (meta["name"], note))
                continue
            body, sel_note = select_relevant(body, text, MAX_FILE_CHARS)
            if sel_note:
                note = (note + "；" + sel_note) if note else sel_note
            header = "[附件文件 %s · %s]%s" % (
                meta["name"], meta["kind"].upper(),
                (" " + note) if note else "")
            file_blocks.append("%s\n%s\n[/附件结束]" % (header, body))
            files_meta.append(meta)
        # 文件夹附件：发目录树清单（对齐主流 Agent「先看结构」），
        # 模型要读具体文件时说一声，用 run_python 工具按需取
        for d in dirs:
            meta = self._file_meta(d)
            body, note = extract_dir_tree(d)
            if body is None:
                failed.append("%s（%s）" % (meta["name"], note))
                continue
            header = "[附件文件夹 %s · %s]%s" % (
                meta["name"], meta["path"],
                (" " + note) if note else "")
            file_blocks.append("%s\n%s\n[/附件结束]" % (header, body))
            files_meta.append(meta)
        # 视频/音频附件（方案二：随包 ffmpeg）：视频抽帧并入图片通道
        # （vision 看图理解内容）；语音走 ASR 转写（ai_parts.asr，
        # 失败平滑降级只报时长）。转写/抽帧是重活，同步跑在 send()
        # 槽里——与长文档提取同契约（KNOWN_ISSUES #29）。
        media_failed = []
        for m in media:
            meta = self._file_meta(m)
            frames, note, speech = extract_media(m, asr=self._asr_cb())
            is_video = Path(m).suffix.lower() in VIDEO_EXTS
            if is_video and not frames:
                media_failed.append("%s（%s）" % (meta["name"], note))
                continue
            header = "[附件媒体 %s · %s]%s" % (
                meta["name"], meta["kind"].upper(),
                (" " + note) if note else "")
            file_blocks.append(header)
            if speech:
                file_blocks.append("[语音转写 %s]\n%s\n[/附件结束]"
                                   % (meta["name"], speech))
            files_meta.append(meta)
            images = images + frames
        if media_failed:
            self._set_status("这些音视频看不了，已跳过：%s"
                             % "；".join(media_failed[:2]))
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
        self._trace_event("user", text=str(full_text)[:8000],
                          files=len(files_meta), images=len(images))
        self._launch_request(content)

    def _asr_cb(self):
        """给 media_extract 的语音转写回调（绑定当前连接配置）。

        走 ai_parts.asr.transcribe：显式配置或自动发现有转写模型才
        返回回调，否则返回 None——视频抽帧链路完全不受影响。
        """
        try:
            from ..ai_parts.asr import discover_model
            if not discover_model(self._cfg):
                return None
        except Exception:
            return None
        from ..ai_parts.asr import transcribe
        cfg = dict(self._cfg)

        def _cb(path):
            self._set_status("🎙 语音转写 — 正在把音频转成文字，稍等…")
            return transcribe(cfg, path)
        return _cb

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
        self._stream_thinking_secs = None      # 思考耗时（正文首字-请求起点）
        self._stream_thinking_expanded = True   # 生成中默认展开思考区
        self._stream_mode = "content"
        # 本轮实际使用的模型名（回答末尾标注「本回答由 xxx 模型生成」）：
        # 在发起请求时快照，生成期间用户切换模型下拉也不会张冠李戴；
        # 兜底值与协议层 ai_parts/http.py 的 model 默认值保持一致。
        self._stream_model = str(self._cfg.get("model")
                                 or "deepseek-chat").strip()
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
        # todo_write 按会话隔离：把当前会话 id 塞进本轮 config 透传给
        # 工具执行体与 todo_prompt_hint（2026-12-10 任务清单持久化）
        client_cfg = dict(self._cfg)
        client_cfg["_session_id"] = str(
            (self._session or {}).get("id") or "")
        self._client = ChatClient(client_cfg, history, content,
                                  trace=self._trace_event)
        self._client.sig_delta.connect(
            lambda piece: self._on_delta(piece) if generation == self._stream_generation else None)
        self._client.sig_done.connect(
            lambda full: self._on_done(full) if generation == self._stream_generation else None)
        self._client.sig_failed.connect(
            lambda msg: self._on_failed(msg) if generation == self._stream_generation else None)
        # agent 过程透明：🔍 正在搜索 / 📖 正在读取网页 → 状态栏 +
        # 待回复气泡顶部的 agent 步骤块（多轮过程可见）
        self._client.sig_status.connect(
            lambda msg: self._on_client_status(msg)
            if generation == self._stream_generation else None)
        # 自检修正：先重置累计区，随后的 sig_delta 携带完整回答。
        self._client.sig_replace.connect(
            lambda: self._on_replace()
            if generation == self._stream_generation else None)
        # 截断重试回滚：被丢弃的截断工具轮带过半截正文时，客户端把
        # 累计正文裁剪后发 sig_reset，UI 重置气泡，避免重试轮重复输出。
        self._client.sig_reset.connect(
            lambda text: self._on_reset(text)
            if generation == self._stream_generation else None)
        # 思考模型（DeepSeek R1 等）的 reasoning 流：灰色小字实时展示。
        self._client.sig_reasoning.connect(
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
        # 终止收尾即把思考相关状态全部归零：本轮的思考不再有机会
        # 以「陈旧定格值」的形态被任何后续路径（整页重画快照、误触
        # 的旧信号）带进下一轮的气泡标题。
        self._stream_thinking_secs = None
        self._stream_reasoning_shown = False
        self._stream_mode = "content"
        self._stream_started_at = None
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
        self._trace_event("terminated", chars=len(partial or ""))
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
        target = self._prepare_reply_action(
            mid, "继续", require_terminated=True)
        if target is None:
            return
        a_idx, view_idx, content, entry = target
        partial = entry.get("content")
        if not isinstance(partial, str):
            partial = ""
        self._discard_reply_view(a_idx, view_idx)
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
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"
                and self._stream_thinking_secs is None
                and self._stream_started_at):
            # 自检修正赶在正文首字前把模式切成 content：不先定格的话，
            # 随后的 delta 再也触发不了 _on_delta 的定格分支，标题会
            # 一路「深度思考中」到兜底值
            import time as _time
            self._stream_thinking_secs = max(
                0.0, _time.time() - self._stream_started_at)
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
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"
                and self._stream_thinking_secs is None
                and self._stream_started_at):
            # 同 _on_replace：切 content 前先定格思考耗时
            import time as _time
            self._stream_thinking_secs = max(
                0.0, _time.time() - self._stream_started_at)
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
            if (self._stream_thinking_secs is None
                    and self._stream_started_at):
                # DeepSeek「已思考 X 秒」口径：请求起点 → 正文首字
                import time as _time
                self._stream_thinking_secs = max(
                    0.0, _time.time() - self._stream_started_at)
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
            self._full_reply = full or self._full_reply
            if not self._full_reply.strip():
                # 空回答不再用占位文案冒充正常回答落进历史（污染上下文、
                # 重开会话还在）：按错误态走 _on_failed 通道（主循环已在
                # 剔思考/加倍额度自救失败后才走到这里）。
                self._on_failed("模型本次没有生成正文（可能只输出了"
                                "思考）。请再问一次，或在「奶龙的智能大脑」"
                                "里把思考强度设为关闭。")
                return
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
        # 模型有时会在回答末尾自写「参考资料/来源」网址清单（编号还和
        # 正文 [n] 引用对不上）。程序不再展示来源链接区（2026-12-11
        # 用户要求移除），正文也不留这种清单（strip 幂等，正文语义与
        # ![图片](直链) 原样保留——图片随后会被下载并内嵌显示）。
        cleaned = strip_answer_links(self._full_reply)
        if cleaned.strip():
            self._full_reply = cleaned
        reply_view_index = self._stream_view_index
        usage = self._client.usage if self._client is not None else None
        tokens = _usage_to_tokens(usage, self._full_reply)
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
        # 「💭 已思考 X.X 秒」口径 = 请求起点 → 正文首字。以客户端自记
        # 为权威：client 每轮都是新对象，数值天然逐轮刷新，绝不把上一轮
        # （尤其是被终止的那轮）的定格值串进本轮——旧版把定格值存在 UI
        # 实例属性上，终止/重开等收尾路径曾把状态机岔开，导致完成后
        # 思考耗时不再变化。
        thinking_secs = None
        if reasoning and self._client is not None:
            try:
                thinking_secs = self._client.thinking_seconds()
            except Exception:
                thinking_secs = None
        if thinking_secs is None:
            thinking_secs = self._stream_thinking_secs   # UI 侧本轮定格值
        if thinking_secs is None and reasoning:
            # 全程只有思考没有正文（两边都没记上）：兜底为总用时
            thinking_secs = elapsed
        if thinking_secs is not None and elapsed is not None:
            # 合理性钳制：思考耗时不可能超过本轮总用时。即便有什么
            # 陈旧值漏进状态机，也不可能显示大得离谱/固定的异常数。
            thinking_secs = max(0.0, min(float(thinking_secs), elapsed))
        self._replace_pending_bubble(self._full_reply, tokens=tokens,
                                     reasoning=reasoning,
                                     elapsed=elapsed, files=files_meta,
                                     steps=self._stream_steps,
                                     thinking_elapsed=thinking_secs,
                                     model=self._stream_model)
        entry = {"role": "assistant", "content": self._full_reply,
                 "tokens": tokens}
        if self._stream_model:
            # 落历史：重开会话后回答末尾仍标注生成它的模型
            entry["model"] = self._stream_model
        if elapsed is not None:
            entry["elapsed"] = round(elapsed, 1)   # 重开会话仍显示用时
        if reasoning:
            entry["reasoning"] = reasoning   # 重开会话仍可见思考过程
            if thinking_secs is not None:
                # 重开会话后「💭 已思考 X.X 秒」标题仍带耗时
                entry["thinking_elapsed"] = round(float(thinking_secs), 1)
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
        # 来源链接区已移除，trace 仍记一条「本轮检索到的来源数」供诊断
        _src_cnt = 0
        if self._client is not None:
            _used = getattr(self._client, "used_sources", None)
            _all = getattr(self._client, "sources", None)
            _src_cnt = len(_used) if _used is not None else len(_all or [])
        self._trace_event("assistant", chars=len(self._full_reply or ""),
                          model=self._stream_model, tokens=tokens,
                          sources=_src_cnt)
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

        图片统一渲染成「🖼 图标 + ⬇ 下载」chip（不再整张内嵌）：已缓存
        的悬停即出预览；未缓存的先显示「尚未缓存」占位 chip，每张下载
        成功合批重画气泡替换为可预览 chip。
        """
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
        target = self._prepare_reply_action(
            mid, "重试", require_error=True)
        if target is None:
            return
        a_idx, view_idx, content, _entry = target
        self._discard_reply_view(a_idx, view_idx)
        self._launch_request(content)

    def _prepare_reply_action(self, mid, action, require_terminated=False,
                              require_error=False):
        """校验「继续/重试」目标，返回 (历史下标, 视图下标, 原提问, 条目)。"""
        busy = self._stream_start is not None or (
            self._client is not None and self._client.isRunning())
        if busy:
            self._set_status("奶龙还在回复中，稍后再试")
            return None
        mapping = self._reply_history_indices.get(mid)
        if not mapping:
            return None
        a_idx = mapping.get("assistant")
        if not isinstance(a_idx, int) or not (0 <= a_idx < len(self._history)):
            return None
        entry = self._history[a_idx]
        if require_terminated and not entry.get("terminated"):
            return None
        view_idx = next(
            (i for i, m in enumerate(self._history_view_messages)
             if m.get("id") == mid), None)
        if view_idx is None:
            return None
        if require_error and not self._history_view_messages[view_idx].get("error"):
            return None
        last = self._history[a_idx - 1] if a_idx > 0 else None
        if not isinstance(last, dict) or last.get("role") != "user":
            self._set_status("找不到这条回复对应的提问，无法%s" % action)
            return None
        if not ai_config.is_logged_in(self._cfg):
            self.open_settings()
            return None
        if not self._cleanup_client():
            self._set_status("上一条请求仍在停止，请稍后再试")
            return None
        content = last.get("content")
        if isinstance(content, list):
            content = _flatten_for_model(last).get("content", content)
        return a_idx, view_idx, content, entry

    def _discard_reply_view(self, a_idx, view_idx):
        """删除指定回复的模型历史与视图条目，并同步落盘/会话。"""
        del self._history[a_idx]
        del self._history_view_messages[view_idx]
        self._sync_reply_history_indices()
        self._render_native_history()
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._drop_session_memo()
        self._session_sync()

    def _cleanup_client(self):
        """在主线程安全地收尾旧 client（等线程退出、再丢弃引用）。"""
        c = self._client
        if c is not None:
            c.cancel()
            if not c.wait(2000):
                return False
        self._client = None
        return True
