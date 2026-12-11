import logging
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

_LOG = logging.getLogger(__name__)
from .common import (THINKING_TEXT, _flatten_for_model, _history_save,
                     _sessions_save, _usage_to_tokens, _generated_files_meta)
from .img_worker import ImageFetchWorker
from .render_mixin import ReplyMeta


CONTINUE_PROMPT = ("（上一条回复被中断了。请从中断处紧接着往下写，"
                   "不要重复已经写出的内容，也不要重新开场。）")


_STEP_LABELS = (
    ("正在搜索", "🔍 联网搜索 — 检索网页资料，获取问题的最新信息"),
    ("正在读取网页正文", "📖 打开网页 — 读取搜索结果全文，找具体数据"),
    ("继续读取网页全文", "📖 续读网页 — 上页没读完，接着读剩余部分"),
    ("正在检索资料库", "🗂 检索资料库 — 在你保存的资料里查找相关内容"),
    ("正在查看课表", "📅 查看课表 — 读取课程表安排"),
    ("正在读取 Canvas", "📚 读取 Canvas — 直接查学校平台的课程/作业/资料"),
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
    s = str(msg or "")
    for key, label in _STEP_LABELS:
        if key in s:
            return "%s — %s" % (label, s)
    return s


STEP_THINKING = "💭 思考中 — 模型正在梳理思路、规划回答内容"
STEP_ORGANIZE = "📝 组织回答 — 把思考与查到的资料整理成回答，逐字输出"
STEP_SELF_CHECK = "✅ 自检修正 — 复核回答内容，发现问题就用修正稿替换"


class SendStreamMixin:

    def _trace_event(self, kind, **data):
        sid = (self._session or {}).get("id")
        if not sid:
            return
        try:
            from ..harness import get_session_log
            get_session_log().append(sid, kind, **data)
        except Exception:      # why: 遥测自己出错不该打断对话，静默即可
            pass

    def send(self):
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

        if images:
            try:
                content = build_image_content(full_text, images)
            except ChatError as e:
                self._set_status(str(e))
                return
        else:
            content = full_text

        self.refresh_config()
        self._input.clear()
        self._clear_pending_attachments()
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
        try:
            from ..ai_parts.asr import discover_model
            if not discover_model(self._cfg):
                return None
        except Exception:      # why: ASR 能力探测，缺依赖时当作没有语音输入
            return None
        from ..ai_parts.asr import transcribe
        cfg = dict(self._cfg)

        def _cb(path):
            self._set_status("🎙 语音转写 — 正在把音频转成文字，稍等…")
            return transcribe(cfg, path)
        return _cb

    def _launch_request(self, content, extra_history=None, seed_reply="",
                        keep_user_tail=False):
        self._full_reply = seed_reply or ""
        self._stream_seed = seed_reply or ""
        self._stream_generation += 1
        generation = self._stream_generation
        self._stream_steps = []
        self._stream_reasoning = ""
        self._stream_reasoning_shown = False
        self._stream_thinking_secs = None
        self._stream_thinking_expanded = True
        self._stream_mode = "content"
        self._stream_model = str(self._cfg.get("model")
                                 or "deepseek-chat").strip()
        import time as _time
        self._stream_started_at = _time.time()
        self._reset_stream_pending()
        self._append_bubble("assistant", seed_reply or THINKING_TEXT,
                            pending=True)
        self._set_status("")

        flat = [_flatten_for_model(m) for m in self._history]
        if (not keep_user_tail and flat and self._history
                and self._history[-1].get("role") == "user"):
            flat = flat[:-1]
        flat = [m for m in flat
                if not (m.get("role") == "assistant"
                        and not str(m.get("content") or "").strip())]
        memo = self._session.get("memo") if self._session else None
        summarize = self._make_memo
        history, new_memo = build_model_history(
            flat, self._cfg, memo=memo, summarize=summarize)
        if extra_history:
            history = list(history) + list(extra_history)
        if self._session is not None and new_memo is not None:
            self._session["memo"] = new_memo
            try:
                _sessions_save(self._sessions_data)
            except Exception as exc:      # 历史落盘失败会丢用户对话，必须留痕
                _LOG.warning("会话历史保存失败（%s），本轮对话可能没落盘", exc)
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
        self._client.sig_status.connect(
            lambda msg: self._on_client_status(msg)
            if generation == self._stream_generation else None)
        self._client.sig_replace.connect(
            lambda: self._on_replace()
            if generation == self._stream_generation else None)
        self._client.sig_reset.connect(
            lambda text: self._on_reset(text)
            if generation == self._stream_generation else None)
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
        partial = self._full_reply
        reply_view_index = self._stream_view_index
        self._stream_thinking_secs = None
        self._stream_reasoning_shown = False
        self._stream_mode = "content"
        self._stream_started_at = None
        self._replace_pending_bubble(
            partial, meta=ReplyMeta(terminated=True, steps=self._stream_steps))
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
        if msg and self._stream_start is not None:
            line = _annotate_step(msg)
            if not self._stream_steps or self._stream_steps[-1] != line:
                self._stream_steps.append(line)
                self._rewrite_pending_bubble()
        self._set_status(msg)

    def _on_replace(self):
        if self._stream_start is None:
            return
        self._full_reply = self._stream_seed
        self._stream_pending_text = ""
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"
                and self._stream_thinking_secs is None
                and self._stream_started_at):
            import time as _time
            self._stream_thinking_secs = max(
                0.0, _time.time() - self._stream_started_at)
        self._stream_mode = "content"
        if (not self._stream_steps
                or self._stream_steps[-1] != STEP_SELF_CHECK):
            self._stream_steps.append(STEP_SELF_CHECK)
        self._rewrite_pending_bubble()

    def _on_reset(self, text):
        if self._stream_start is None:
            return
        self._full_reply = self._stream_seed + (text or "")
        self._stream_pending_text = ""
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"
                and self._stream_thinking_secs is None
                and self._stream_started_at):
            import time as _time
            self._stream_thinking_secs = max(
                0.0, _time.time() - self._stream_started_at)
        self._stream_mode = "content"
        self._rewrite_pending_bubble()

    def _on_reasoning(self, piece):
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
        self._stream_pending_text += piece
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _on_delta(self, piece):
        if not piece or self._stream_start is None:
            return
        piece = piece.replace("\r\n", "\n").replace("\r", "\n")
        if (self._stream_reasoning_shown
                and self._stream_mode != "content"):
            self._stream_mode = "content"
            if (self._stream_thinking_secs is None
                    and self._stream_started_at):
                import time as _time
                self._stream_thinking_secs = max(
                    0.0, _time.time() - self._stream_started_at)
            if (not self._stream_steps
                    or self._stream_steps[-1] != STEP_ORGANIZE):
                self._stream_steps.append(STEP_ORGANIZE)
                self._rewrite_pending_bubble()
        self._full_reply += piece
        self._stream_pending_text += piece
        if not self._stream_timer.isActive():
            self._stream_timer.start(30)

    def _on_done(self, full):
        if self._stream_start is None:
            return
        if self._stream_seed:
            if full and not self._full_reply.endswith(full):
                self._full_reply += full
        else:
            self._full_reply = full or self._full_reply
            if not self._full_reply.strip():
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
        cleaned = strip_answer_links(self._full_reply)
        if cleaned.strip():
            self._full_reply = cleaned
        reply_view_index = self._stream_view_index
        usage = self._client.usage if self._client is not None else None
        tokens = _usage_to_tokens(usage, self._full_reply)
        files_meta = []
        if self._client is not None:
            files_meta = _generated_files_meta(
                getattr(self._client, "output_files", None) or [])
        reasoning = str(getattr(self._client, "reasoning_text", "") or "") \
            if self._client is not None else ""
        elapsed = None
        if self._stream_started_at:
            import time as _time
            elapsed = max(0.0, _time.time() - self._stream_started_at)
        thinking_secs = None
        if reasoning and self._client is not None:
            try:
                thinking_secs = self._client.thinking_seconds()
            except Exception:  # why: 计时失败只影响「思考 N 秒」装饰文字
                thinking_secs = None
        if thinking_secs is None:
            thinking_secs = self._stream_thinking_secs
        if thinking_secs is None and reasoning:
            thinking_secs = elapsed
        if thinking_secs is not None and elapsed is not None:
            thinking_secs = max(0.0, min(float(thinking_secs), elapsed))
        self._replace_pending_bubble(
            self._full_reply,
            meta=ReplyMeta(tokens=tokens, reasoning=reasoning, elapsed=elapsed,
                           files=files_meta, steps=self._stream_steps,
                           thinking_elapsed=thinking_secs,
                           model=self._stream_model))
        entry = {"role": "assistant", "content": self._full_reply,
                 "tokens": tokens}
        if self._stream_model:
            entry["model"] = self._stream_model
        if elapsed is not None:
            entry["elapsed"] = round(elapsed, 1)
        if reasoning:
            entry["reasoning"] = reasoning
            if thinking_secs is not None:
                entry["thinking_elapsed"] = round(float(thinking_secs), 1)
        if self._stream_steps:
            entry["steps"] = list(self._stream_steps)
        if files_meta:
            entry["files"] = files_meta
        self._history.append(entry)
        self._trim_history()
        self._sync_reply_history_indices()
        self._register_reply_message(reply_view_index)
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except OSError as exc:
                self._set_status("保存聊天记录失败：%s" % exc)
        self._session_sync()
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
        self._maybe_fetch_reply_images(self._full_reply)

    def _maybe_fetch_reply_images(self, text):
        urls = [u for u in extract_image_urls(text)
                if not cached_image_path(u)]
        if not urls:
            return
        worker = ImageFetchWorker(urls, self)
        self._img_workers = getattr(self, "_img_workers", [])
        self._img_workers.append(worker)
        worker.sig_one.connect(lambda url, path: self._on_reply_image_ready())
        worker.sig_done_all.connect(
            lambda ok: self._on_reply_images_done(worker))
        worker.start()

    def _on_reply_image_ready(self):
        if getattr(self, "_img_redraw_pending", False):
            return
        self._img_redraw_pending = True
        QTimer.singleShot(200, self._redraw_for_images)

    def _redraw_for_images(self):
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
        self._input.setFocus()

    def _retry_failed(self, mid):
        target = self._prepare_reply_action(
            mid, "重试", require_error=True)
        if target is None:
            return
        a_idx, view_idx, content, _entry = target
        self._discard_reply_view(a_idx, view_idx)
        self._launch_request(content)

    def _prepare_reply_action(self, mid, action, require_terminated=False,
                              require_error=False):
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
        c = self._client
        if c is not None:
            c.cancel()
            if not c.wait(2000):
                return False
        self._client = None
        return True
