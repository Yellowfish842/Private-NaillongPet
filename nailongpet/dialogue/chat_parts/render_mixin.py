import re
import uuid
from pathlib import Path

from dataclasses import dataclass

from PyQt5.QtCore import QUrl, QSize
from PyQt5.QtGui import QTextCursor, QImage, QImageReader, QTextDocument

from ...colors import CHIP_BG, PALETTE
from .. import math_render
from .. import ui_kit as _uic
from ..ai_parts.imgfetch import cached_image_path, extract_image_urls
from ..markdown_render import _esc_html, _fit_display_width, _md_html
from .common import (HISTORY_LIMIT, THINKING_TEXT, _flatten_for_model,
                     _history_save, _history_clear, _new_session_dict,
                     _sessions_save)

@dataclass
class ReplyMeta:
    """流式回复收尾时的可选元数据；以前是 8 个参数一排排传。"""

    terminated: bool = False
    tokens: dict | None = None
    reasoning: str | None = None
    elapsed: float | None = None
    files: list | None = None
    steps: list | None = None
    thinking_elapsed: float | None = None
    model: str | None = None


@dataclass
class BubbleContent:
    """一条气泡的可选内容：参数再多也不该长成 20 个位置参数。"""
    pending: bool = False
    error: bool = False
    terminated: bool = False
    image_paths: list | None = None
    files: list | None = None
    message_id: str | None = None
    tokens: dict | None = None
    steps: list | None = None
    reasoning: str | None = None
    elapsed: float | None = None
    greeting: bool = False
    body_html: str | None = None
    thinking_expanded: bool = False
    thinking_elapsed: float | None = None
    live_elapsed: float | None = None
    model: str | None = None
    show_turn_separator: bool = False


TURN_SEPARATOR_HTML = (
    '<hr size="1" color="#d0d0d0" noshade>'
)


def _classic(win):
    try:
        return bool(win._is_classic())
    except Exception:
        return False


class BubbleRenderMixin:

    def _reply_image_map(self, text):
        mapping = {}
        urls = extract_image_urls(text)
        if not urls:
            return mapping
        for u in urls:
            p = cached_image_path(u)
            if p:
                mapping[u] = Path(p).as_posix()
        if mapping:
            self._ensure_image_resources(list(mapping.values()))
        return mapping

    def _fit_local_imgs(self, html):
        max_w = self._math_max_width()
        skip_prefix = ("nailong-avatar", "user-avatar", "math:", "chip:")

        def _sub(m):
            src, rest = m.group(1), m.group(2)
            if src.startswith(skip_prefix) or "width=" in rest:
                return m.group(0)
            _reader = QImageReader(src)
            _reader.setAutoTransform(True)
            size = _reader.size()
            if not size.isValid() or size.width() <= 0 or size.height() <= 0:
                return m.group(0)
            w, h = size.width(), size.height()
            if w > max_w:
                h = max(1, round(h * max_w / w))
                w = max_w
            return '<img src="%s"%s width="%d" height="%d">' % (src, rest, w, h)

        return re.sub(r'<img src="([^"]+)"([^>]*)>', _sub, html)

    def _attachment_chip_html(self, path, is_image=False, meta=None,
                              openable=False):
        path = str(path or "")
        meta = meta or {}
        name = meta.get("name") or (Path(path).name if path else "图片")
        kind = (meta.get("kind") or Path(path).suffix.lstrip(".")
                or ("图片" if is_image else "文件")).upper()
        body_budget = 14
        shown = _fit_display_width(name, body_budget)
        shown = "%s[%s]" % (shown, kind[:6])
        if openable and path:
            import urllib.parse
            href = "file://" + urllib.parse.quote(Path(path).as_posix())
        else:
            href = "attach:%d" % self._attach_hrefs_seq
            self._attach_hrefs[href] = path
            self._attach_hrefs_seq += 1
        if _classic(self):
            if is_image and path:
                icon = ('<img src="%s" width="16" height="16">'
                        % Path(path).as_posix())
            else:
                icon = meta.get("icon") or ("🖼" if is_image else "📄")
            return ('<a href="%s" style="color:%s; '
                    'background-color:%s;">&nbsp;%s&nbsp;<b>%s</b>&nbsp;</a>'
                    % (href, _uic.CHIP_LINK, _uic.CHIP_BG, icon,
                       _esc_html(shown)))
        return '<a href="%s">%s</a>' % (href, _esc_html(shown))

    def _greeting_hero_html(self, text):
        title = _esc_html(text or "嗨！有什么想聊的尽管说～")
        if _classic(self):
            return (
                '<table width="100%%" cellspacing="0" cellpadding="0" '
                'border="1" bordercolor="%s" bgcolor="%s">'
                '<tr><td bgcolor="%s">'
                '<div style="font-size:4px;">&nbsp;</div></td></tr>'
                '<tr><td style="padding:16px;">'
                '<div style="color:%s; font-size:10px; font-weight:600;">'
                'WITH NAILONG · EVERY DAY</div>'
                '<div style="font-size:20px; font-weight:700; color:%s;'
                ' margin:6px 0 4px 0;">%s</div>'
                '<div style="font-size:12px; color:%s;">'
                '随手聊天 · 发图片 · 丢文档进来问</div>'
                '</td></tr></table>'
                % (_uic.BUBBLE_AI_EDGE, _uic.BUBBLE_AI_BG, _uic.GOLD,
                   _uic.ACCENT, _uic.CHIP_LINK, title, _uic.HINT))
        return '<div><b>奶龙</b><br>%s</div>' % title

    @staticmethod
    def _compact_step_line(line):
        s = str(line or "")
        parts = [p.strip() for p in s.split(" — ")]
        if len(parts) >= 3:
            tail = parts[-1]
            for pre in ("继续", "正在"):
                if tail.startswith(pre):
                    tail = tail[len(pre):]
                    break
            return "%s · %s" % (parts[0], tail)
        return parts[0] if parts and parts[0] else s

    def _bubble_html(self, role, text, content=None):
        c = content or BubbleContent()
        pending, error, terminated = c.pending, c.error, c.terminated
        image_paths, files, message_id = c.image_paths, c.files, c.message_id
        tokens, steps, reasoning = c.tokens, c.steps, c.reasoning
        elapsed, greeting, body_html = c.elapsed, c.greeting, c.body_html
        thinking_expanded = c.thinking_expanded
        thinking_elapsed, live_elapsed = c.thinking_elapsed, c.live_elapsed
        model = c.model
        show_turn_separator = c.show_turn_separator
        classic = _classic(self)
        if greeting and role == "assistant" and not error and not pending:
            return self._greeting_hero_html(text)
        if classic:
            if role == "assistant":
                who = ('<img src="nailong-avatar" width="28" height="28">'
                       ' <span style="vertical-align:middle;">奶龙</span>')
            else:
                who = ('<img src="user-avatar" width="28" height="28">'
                       ' <span style="vertical-align:middle;">我</span>')
            inner_color = ("#c0392b" if (error and role == "assistant")
                           else "#6b4a00" if role == "user" else PALETTE["ink"])
        else:
            who = "<b>%s</b>" % ("奶龙" if role == "assistant" else "我")
            inner_color = ""
        code_sink = [] if (role == "assistant" and not error
                           and not pending) else None
        if role == "assistant" and not error and not pending:
            img_map = self._reply_image_map(text or "")
            shown = self._math_markdown_html(
                text or "", code_key=message_id, code_sink=code_sink,
                images=img_map)
            shown = self._fit_local_imgs(shown)
            if message_id:
                self._code_blocks[message_id] = code_sink
        elif role == "assistant" and pending:
            if body_html is not None:
                shown = body_html
            else:
                shown = self._math_markdown_html(text or "", math_images=False)
        elif role == "user" and not error:
            shown = self._math_plain_html(text or "")
        else:
            shown = _esc_html(text or "").replace("\n", "<br>")
        if pending:
            shown += ('<span style="color:#e8a020;">▍</span>' if classic
                      else "▍")
        steps = list(steps or [])
        has_reasoning = bool(reasoning) and role == "assistant"
        thinking_html = ""
        think_frozen_pending = False
        try:
            tsecs = max(0.0, float(thinking_elapsed))
        except (TypeError, ValueError):
            tsecs = None
        try:
            lsecs = max(0.0, float(live_elapsed))
        except (TypeError, ValueError):
            lsecs = None
        if (steps or has_reasoning) and role == "assistant" \
                and not error and not terminated:
            anchor = ("think:stream" if pending
                      else "think:%s" % (message_id or "-"))
            arrow = "▾" if thinking_expanded else "▸"
            if pending:
                if tsecs is not None:
                    head = ("%s 💭 已思考 %.1f 秒" % (arrow, tsecs)) \
                        if tsecs else "%s 💭 已思考" % arrow
                    think_frozen_pending = True
                elif lsecs is not None:
                    head = "%s 💭 深度思考中 · %.1f 秒" % (arrow, lsecs)
                else:
                    head = "%s 💭 深度思考中" % arrow
            else:
                head = ("%s 💭 已思考 %.1f 秒" % (arrow, tsecs)) \
                    if tsecs else "%s 💭 已思考" % arrow
            if classic:
                out = ['<div style="color:%s; font-size:11px;">'
                       '<a href="%s" style="color:#8a7a55; '
                       'text-decoration:none;">%s</a></div>'
                       % (_uic.MUTED_CLASSIC, anchor, head)]
            else:
                out = ['<div><a href="%s">%s</a></div>' % (anchor, head)]
            if thinking_expanded:
                if has_reasoning:
                    if pending:
                        r = reasoning if len(reasoning) <= 160 \
                            else "…" + reasoning[-160:]
                    else:
                        r = reasoning if len(reasoning) <= 2000 \
                            else reasoning[:2000] + "……"
                    r_html = _esc_html(r).replace("\n", "<br>")
                    if classic:
                        out.append('<div style="color:%s; font-size:11px;'
                                   ' border-left:2px solid #e0d5b8;'
                                   ' padding-left:8px; margin:2px 0;">%s'
                                   '</div>'
                                   % (_uic.MUTED_CLASSIC, r_html))
                    else:
                        out.append('<div style="border-left:2px solid '
                                   '#c9c2b4; padding-left:8px;">%s</div>'
                                   % r_html)
                for s in ([steps[-1]] if pending and steps else steps):
                    line = _esc_html(self._compact_step_line(s))
                    out.append('<div style="color:%s; font-size:11px;">%s'
                               '</div>' % (_uic.MUTED_CLASSIC, line)
                               if classic else
                               "<div>%s</div>" % line)
            thinking_html = "".join(out)
        pre = []
        if pending and role == "assistant":
            gen = (("生成中 · %.1f 秒" % lsecs) if lsecs is not None
                   else "生成中…")
            if thinking_html and not think_frozen_pending:
                pre.append(thinking_html)
            else:
                if thinking_html:
                    pre.append(thinking_html)
                pre.append(('<div style="color:%s; font-size:11px;'
                            ' font-weight:600;">%s</div>'
                            % (_uic.ACCENT, gen)) if classic
                           else ("<div><b>%s</b></div>" % gen))
        elif (role == "assistant" and not error and not pending
                and terminated):
            pre.append('<div style="color:#b09a70; font-size:11px;'
                       ' font-weight:600;">⏹ 已终止</div>'
                       if classic else "<div><b>已终止</b></div>")
        elif (role == "assistant" and not error and not pending
                and elapsed):
            try:
                secs = max(0.0, float(elapsed))
            except (TypeError, ValueError):
                secs = 0.0
            pre.append('<div style="color:#b09a70; font-size:11px;">'
                       '✓ 已完成 · 用时 %.1f 秒</div>' % secs if classic
                       else "<div>已完成 · 用时 %.1f 秒</div>" % secs)
        if thinking_html:
            if pending:
                pass
            else:
                shown = thinking_html + shown
        if pre:
            shown = "".join(pre) + shown
        chips = []
        for p in (image_paths or []):
            chips.append(self._attachment_chip_html(p, is_image=True))
        for f in (files or []):
            chips.append(self._attachment_chip_html(
                f.get("path") or "", is_image=False, meta=f,
                openable=(role == "assistant")))
        chip_html = (" ".join(chips) + "&nbsp;") if chips else ""
        if classic:
            body = _uic.classic_bubble_body(role, "%s%s" % (chip_html,
                                                            shown),
                                            error=error, pending=pending,
                                            color=inner_color)
        else:
            body = "<div>%s%s</div>" % (chip_html, shown)
        if not body.strip():
            body = ('<span style="background-color:%s; color:%s;">'
                    '（图片）</span>' % (_uic.SOFT_BG, inner_color)
                    if classic else "<div>（图片）</div>")
        if (role == "assistant" and not pending and not error
                and not terminated and model):
            mdisp = _esc_html(str(model))
            body += ('<div style="font-size:10px; color:#b3a066;'
                     ' margin-top:2px;">🤖 本回答由 %s 模型生成</div>'
                     % mdisp if classic
                     else "<div>🤖 本回答由 %s 模型生成</div>" % mdisp)
        if role == "assistant" and not pending and not error and tokens:
            try:
                total = int(tokens.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
            if total > 0:
                if tokens.get("estimated"):
                    tip = "本次回复约消耗 %d 令牌" % total
                else:
                    tip = ("本次消耗 %d 令牌（提问 %d + 回复 %d）"
                           % (total, int(tokens.get("prompt") or 0),
                              int(tokens.get("completion") or 0)))
                body += ('<div style="font-size:10px; color:#b3a066;'
                         ' margin-top:2px;">%s</div>' % tip if classic
                         else "<div>%s</div>" % tip)
        if message_id:
            links = []
            btn = ('color:' + PALETTE["title"] + '; background:' + CHIP_BG + ';'
                   ' border:1px solid #ecd9a0; font-size:11px;'
                   ' text-decoration:none;')
            btn_retry = ('color:#c0392b; background:#fdf0ee;'
                         ' border:1px solid #ecc8c2; font-size:11px;'
                         ' text-decoration:none;')
            btn_del = ('color:#a2402c; background:#faf1ee;'
                       ' border:1px solid #e8cfc6; font-size:11px;'
                       ' text-decoration:none;')
            if role == "assistant" and not error and not pending:
                if terminated:
                    links.append('<a href="cont:%s" style="%s">▶ 继续</a>'
                                 % (message_id, btn) if classic
                                 else '<a href="cont:%s">继续</a>'
                                 % message_id)
                else:
                    links.append('<a href="copymsg:%s" style="%s">'
                                 '⧉ 复制</a>' % (message_id, btn)
                                 if classic
                                 else '<a href="copymsg:%s">复制</a>'
                                 % message_id)
            if role == "assistant" and error:
                links.append('<a href="retry:%s" style="%s">↻ 重试</a>'
                             % (message_id, btn_retry) if classic
                             else '<a href="retry:%s">重试</a>'
                             % message_id)
            links.append('<a href="delmsg:%s" style="%s">删除</a>'
                         % (message_id, btn_del) if classic
                         else '<a href="delmsg:%s">删除</a>' % message_id)
            body += ('<div style="margin-top:3px;">%s</div>'
                     % "&nbsp;&nbsp;".join(links) if classic
                     else "<div>%s</div>" % " | ".join(links))
        if classic:
            name_color = PALETTE["accent"] if role == "assistant" else PALETTE["hint"]
            if role == "assistant":
                head = ('<div><span style="font-size:11px; color:%s;">'
                        '%s</span></div>') % (name_color, who)
            else:
                head = ('<table align="right" border="0" cellspacing="0" '
                        'cellpadding="0"><tr><td>'
                        '<span style="font-size:11px; color:%s;">'
                        '%s</span></td></tr></table>') % (name_color, who)
            return '<div style="margin:6px 0;">%s%s</div>' % (head, body)
        prefix = TURN_SEPARATOR_HTML if show_turn_separator else ""
        return "%s<div>%s</div>%s" % (prefix, who, body)

    def _append_bubble(self, role, text, pending=False, error=False,
                       image_paths=None, files=None, ghost=False):
        if not pending and self._stream_start is not None:
            self._flush_streaming_bubble()
        show_turn_separator = (
            role == "user"
            and any(not m.get("ghost") for m in self._history_view_messages)
        )
        message = {"role": role, "text": text or "", "error": bool(error)}
        if role == "assistant" and not pending and not ghost:
            message["id"] = uuid.uuid4().hex
        if ghost:
            message["ghost"] = True
        paths = [str(p) for p in (image_paths or [])]
        if paths:
            message["images"] = paths
            message["thumbs"] = [self._thumb_data_url(p) for p in paths]
        if files:
            message["files"] = list(files)
        self._history_view_messages.append(message)
        if pending:
            self._stream_view_index = len(self._history_view_messages) - 1

        self._ensure_image_resources(paths)
        start, end = self._append_html_region(self._bubble_html(
            role, text, BubbleContent(
                pending=pending, error=error,
                image_paths=paths, files=files,
                message_id=None if pending else message.get("id"),
                greeting=ghost,
                thinking_expanded=bool(getattr(
                    self, "_stream_thinking_expanded", True)) if pending else False,
                live_elapsed=(self._stream_live_elapsed() if pending else None),
                thinking_elapsed=(getattr(self, "_stream_thinking_secs", None)
                                  if pending else None),
                show_turn_separator=show_turn_separator)))
        if pending:
            self._stream_bubble_start = start
            self._stream_end = end
            self._stream_start = end - len(
                (text + "▍").encode("utf-16-le")) // 2
            clock = getattr(self, "_stream_clock", None)
            if clock is not None:
                clock.start(250)
        self._scroll_bottom()

    def _append_html_region(self, html):
        doc = self._view.document()
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.End)
        if not doc.isEmpty() and cursor.block().text():
            cursor.insertBlock()
        start = cursor.position()
        cursor.insertHtml(html)
        cursor.movePosition(QTextCursor.End)
        return start, cursor.position()

    def _ensure_image_resources(self, paths):
        doc = self._view.document()
        cap = max(1024, self._math_max_width() * 2)
        for p in (paths or []):
            url = QUrl(Path(p).as_posix())
            if not doc.resource(QTextDocument.ImageResource, url).isNull():
                continue
            img = None
            try:
                reader = QImageReader(str(p))
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid():
                    longest = max(size.width(), size.height())
                    if longest > cap:
                        s = cap / float(longest)
                        reader.setScaledSize(
                            QSize(max(1, int(size.width() * s)),
                                  max(1, int(size.height() * s))))
                img = reader.read()
            except Exception:
                img = None
            if img is None or img.isNull():
                img = QImage(str(p))
            doc.addResource(QTextDocument.ImageResource, url, img)

    def _math_max_width(self):
        try:
            w = self._view.viewport().width()
        except RuntimeError:
            w = 0
        return max(220, w - 48) if w and w > 300 else 324

    def _math_segment_html(self, kind, content, color):
        display = (kind == "block")
        result = math_render.render_png(content, color=color, display=display)
        if result is None:
            raw = ("$$%s$$" % content.strip()) if kind == "block" \
                else ("$%s$" % content)
            return ('<span style="font-family:Menlo,Consolas,monospace; '
                    'font-size:12px; color:#55708f;">%s</span>'
                    % _esc_html(raw))
        png, w, h = result
        doc = self._view.document()
        img = QImage.fromData(png)
        url = "math:" + math_render.cache_key(content, display, color)
        doc.addResource(QTextDocument.ImageResource, QUrl(url), img)
        max_w = self._math_max_width()
        if w > max_w:
            h = max(1, round(h * max_w / w))
            w = max_w
        if kind == "block":
            return ('<div align="center" '
                    'style="margin-top:6px; margin-bottom:6px;">'
                    '<img src="%s" width="%d" height="%d"></div>'
                    % (url, w, h))
        return ('<img src="%s" width="%d" height="%d" '
                'style="vertical-align:middle;">' % (url, w, h))

    @staticmethod
    def _has_math(segments):
        return any(kind != "text" for kind, _ in segments)

    def _math_markdown_html(self, text, code_key=None, code_sink=None,
                            math_images=True, images=None):
        segments = math_render.split_math(text)
        if not self._has_math(segments):
            return _md_html(text, code_key=code_key, code_sink=code_sink,
                            images=images)
        pieces, table = [], {}
        for idx, (kind, content) in enumerate(segments):
            if kind == "text":
                pieces.append(content)
                continue
            ph = "\x02MATH%d\x03" % idx
            pieces.append(ph)
            if math_images:
                table[ph] = self._math_segment_html(
                    kind, content, math_render.COLOR_ASSISTANT)
            else:
                raw = ("$$%s$$" % content.strip()) if kind == "block" \
                    else ("$%s$" % content)
                table[ph] = ('<code style="font-family:Menlo,Consolas,'
                             'monospace; font-size:12px; color:#55708f;">%s'
                             '</code>' % _esc_html(raw))
        joined = _md_html("".join(pieces), code_key=code_key,
                          code_sink=code_sink, images=images)
        for ph, html in table.items():
            joined = joined.replace(ph, html)
        return joined

    def _math_plain_html(self, text):
        segments = math_render.split_math(text)
        if not self._has_math(segments):
            return _esc_html(text or "").replace("\n", "<br>")
        parts = []
        for kind, content in segments:
            if kind == "text":
                parts.append(_esc_html(content).replace("\n", "<br>"))
            else:
                parts.append(self._math_segment_html(
                    kind, content, math_render.COLOR_USER))
        return "".join(parts)

    _HEAD_RE = None
    _HR_RE = None
    _LIST_RE_S = None

    @classmethod
    def _stream_block_res(cls):
        cls._HEAD_RE = re.compile(r"^#{1,6}\s+")
        cls._HR_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
        cls._LIST_RE_S = re.compile(r"^\s*([-*+]|\d+[.、)])\s+")

    @classmethod
    def _is_special_line(cls, stripped):
        if cls._HEAD_RE is None:
            cls._stream_block_res()
        return (stripped.startswith(("```", ">", "#"))
                or "|" in stripped
                or stripped.startswith(("$", "\\"))
                or bool(cls._HEAD_RE.match(stripped))
                or bool(cls._HR_RE.match(stripped))
                or bool(cls._LIST_RE_S.match(stripped)))

    def _stream_advance_state(self, line, in_code, math_mode):
        stripped = line.strip()
        if in_code:
            if stripped.startswith("```"):
                return True, False, math_mode
            return False, True, math_mode
        if stripped.startswith("```"):
            return False, True, math_mode
        mode = math_mode
        has_delim = False
        i, n = 0, len(line)
        while i < n:
            if line.startswith("$$", i):
                has_delim = True
                mode = "" if mode == "$$" else ("$$" if mode == "" else mode)
                i += 2
                continue
            if line.startswith(r"\[", i):
                has_delim = True
                if mode == "":
                    mode = r"\["
                i += 2
                continue
            if line.startswith(r"\]", i):
                has_delim = True
                if mode == r"\[":
                    mode = ""
                i += 2
                continue
            i += 1
        if mode or has_delim:
            return False, False, mode
        if self._is_special_line(stripped):
            return False, False, mode
        return True, False, mode

    def _stream_safe_boundary(self, text, start=0, in_code=False,
                              math_mode=""):
        if self._HEAD_RE is None:
            self._stream_block_res()
        pos = start
        boundary = start
        while pos < len(text):
            nl = text.find("\n", pos)
            if nl < 0:
                break
            line = text[pos:nl + 1]
            cuttable, in_code, math_mode = self._stream_advance_state(
                line, in_code, math_mode)
            if cuttable and not in_code and not math_mode:
                boundary = nl + 1
            pos = nl + 1
        return boundary

    def _stream_body_html(self, text):
        text = text or ""
        fin = self._stream_fin_text
        if not text.startswith(fin):
            fin = ""
            self._stream_fin_text = ""
            self._stream_fin_html = ""
        cut = self._stream_safe_boundary(text, start=len(fin))
        if cut > len(fin):
            prefix_src = text[len(fin):cut]
            render_src = prefix_src[:-1] \
                if prefix_src.endswith("\n") else prefix_src
            self._stream_fin_html += self._math_markdown_html(
                render_src, math_images=False)
            self._stream_fin_text = text[:cut]
        tail = text[cut:]
        if not tail:
            return self._stream_fin_html
        return self._stream_fin_html + self._math_markdown_html(
            tail, math_images=False)

    def _flush_streaming_bubble(self):
        if self._stream_start is None or not self._stream_pending_text:
            if self._stream_timer.isActive():
                self._stream_timer.stop()
            return
        if self._user_scrolling:
            if not self._stream_timer.isActive():
                self._stream_timer.start(300)
            return
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        self._rewrite_pending_bubble()

    def _on_view_wheel(self):
        self._user_scrolling = True
        self._scroll_pause_timer.start()

    def _stream_live_elapsed(self):
        started = getattr(self, "_stream_started_at", None)
        if not started:
            return None
        import time as _time
        return max(0.0, _time.time() - started)

    def _on_stream_clock(self):
        if self._stream_start is None:
            clock = getattr(self, "_stream_clock", None)
            if clock is not None and clock.isActive():
                clock.stop()
            return
        if getattr(self, "_user_scrolling", False):
            return
        self._rewrite_pending_bubble()

    def _rewrite_pending_bubble(self, force=False):
        if self._stream_start is None:
            return
        import time as _time
        if self._stream_pending_text and not force:
            if self._user_scrolling:
                return
            now = _time.monotonic()
            if (self._stream_last_rewrite
                    and now - self._stream_last_rewrite
                    < self._stream_rewrite_interval):
                if not self._stream_timer.isActive():
                    self._stream_timer.start(30)
                return
            self._stream_last_rewrite = now
        t0 = _time.monotonic()
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        reasoning = self._stream_reasoning \
            if self._stream_reasoning_shown else None
        live = max(0.0, _time.time() - self._stream_started_at) \
            if self._stream_started_at else None
        frozen = getattr(self, "_stream_thinking_secs", None)
        text = self._full_reply
        placeholder = not (reasoning or text)
        body_html = None
        if placeholder:
            text = THINKING_TEXT
        else:
            body_html = self._stream_body_html(self._full_reply)
        view = self._view
        view.setUpdatesEnabled(False)
        try:
            edit = QTextCursor(self._view.document())
            edit.beginEditBlock()
            edit.setPosition(self._stream_bubble_start)
            edit.setPosition(self._stream_end, QTextCursor.KeepAnchor)
            edit.removeSelectedText()
            start, end = self._append_html_region(self._bubble_html(
                "assistant", text, BubbleContent(
                    pending=True, steps=self._stream_steps,
                    reasoning=reasoning, body_html=body_html,
                    thinking_expanded=self._stream_thinking_expanded,
                    thinking_elapsed=frozen, live_elapsed=live)))
            edit.endEditBlock()
        finally:
            view.setUpdatesEnabled(True)
        self._stream_bubble_start = start
        self._stream_end = end
        self._stream_start = end - len(
            (text + "▍").encode("utf-16-le")) // 2
        self._stream_pending_text = ""
        if at_bottom:
            sb.setValue(sb.maximum())
        cost = _time.monotonic() - t0
        if cost > 0.10:
            self._stream_rewrite_interval = 0.40
        elif cost > 0.05:
            self._stream_rewrite_interval = 0.25
        else:
            self._stream_rewrite_interval = 0.12

    def _reset_stream_pending(self):
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        clock = getattr(self, "_stream_clock", None)
        if clock is not None and clock.isActive():
            clock.stop()
        self._stream_pending_text = ""
        self._stream_last_rewrite = 0.0
        self._stream_rewrite_interval = 0.12
        self._stream_fin_text = ""
        self._stream_fin_html = ""
        self._stream_start = None
        self._stream_view_index = None
        self._stream_end = None
        self._stream_bubble_start = None

    def _replace_pending_bubble(self, text, error=False, meta=None):
        meta = meta or ReplyMeta()
        if self._stream_start is None:
            return
        idx = self._stream_view_index
        self._history_view_messages[idx] = {
            "role": "assistant", "text": text or "", "error": bool(error),
            "terminated": bool(meta.terminated),
            "id": uuid.uuid4().hex}
        if meta.tokens and not error:
            self._history_view_messages[idx]["tokens"] = dict(meta.tokens)
        if meta.reasoning:
            self._history_view_messages[idx]["reasoning"] = str(meta.reasoning)
        if meta.thinking_elapsed and not error:
            self._history_view_messages[idx]["thinking_elapsed"] = \
                float(meta.thinking_elapsed)
        if meta.steps and not error:
            self._history_view_messages[idx]["steps"] = list(meta.steps)
        if not error:
            self._history_view_messages[idx]["thinking_expanded"] = False
        if meta.elapsed is not None and not error:
            self._history_view_messages[idx]["elapsed"] = meta.elapsed
        if meta.files and not error:
            self._history_view_messages[idx]["files"] = list(meta.files)
        if meta.model and not error:
            self._history_view_messages[idx]["model"] = str(meta.model)
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        self._user_scrolling = False
        view = self._view
        view.setUpdatesEnabled(False)
        try:
            edit = QTextCursor(self._view.document())
            edit.beginEditBlock()
            edit.setPosition(self._stream_bubble_start)
            edit.setPosition(self._stream_end, QTextCursor.KeepAnchor)
            edit.removeSelectedText()
            self._reset_stream_pending()
            msg = self._history_view_messages[idx]
            self._append_html_region(self._bubble_html(
                "assistant", msg["text"], BubbleContent(
                    error=bool(error),
                    terminated=bool(msg.get("terminated")),
                    message_id=msg["id"],
                    tokens=msg.get("tokens"),
                    reasoning=msg.get("reasoning"), elapsed=msg.get("elapsed"),
                    thinking_elapsed=msg.get("thinking_elapsed"),
                    files=msg.get("files") or [], steps=msg.get("steps"),
                    model=msg.get("model"),
                    thinking_expanded=bool(msg.get("thinking_expanded")))))
            edit.endEditBlock()
        finally:
            view.setUpdatesEnabled(True)
        sb.setValue(sb.maximum() if at_bottom else old_value)


    def _toggle_thinking(self, key):
        if key == "stream":
            if self._stream_start is None:
                return
            self._stream_thinking_expanded = not self._stream_thinking_expanded
            self._rewrite_pending_bubble(force=True)
            return
        idx = next((i for i, m in enumerate(self._history_view_messages)
                    if m.get("id") == key), None)
        if idx is None:
            return
        if self._stream_view_index == idx:
            self._stream_thinking_expanded = not self._stream_thinking_expanded
            self._rewrite_pending_bubble(force=True)
            return
        m = self._history_view_messages[idx]
        if self._stream_start is not None:
            self._set_status("回答还在生成中，生成完成后就可以展开回看啦")
            return
        m["thinking_expanded"] = not bool(m.get("thinking_expanded"))
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        self._render_native_history()
        sb.setValue(sb.maximum() if at_bottom else old_value)

    def _render_history(self):
        snap = None
        if self._stream_start is not None:
            snap = {"reply": self._full_reply,
                    "steps": list(self._stream_steps),
                    "reasoning": self._stream_reasoning,
                    "reasoning_shown": self._stream_reasoning_shown,
                    "thinking_expanded": self._stream_thinking_expanded,
                    "thinking_secs": getattr(self, "_stream_thinking_secs",
                                             None),
                    "mode": self._stream_mode,
                    "started_at": self._stream_started_at}
        self._reset_stream_pending()
        self._reply_history_indices.clear()
        if not self._history:
            self._history_view_messages = [
                {"role": "assistant", "text": self._greeting_text(),
                 "ghost": True}]
        else:
            self._history_view_messages = []
            pending_users = []
            for index, history_message in enumerate(self._history):
                role = history_message.get("role")
                content = history_message.get("content", "")
                if isinstance(content, list):
                    content = _flatten_for_model(history_message).get("content", "")
                message = {"role": role, "text": content}
                if (role == "assistant" and isinstance(content, str)
                        and content.startswith("⚠️")):
                    message["error"] = True
                if role == "assistant" and history_message.get("terminated"):
                    message["terminated"] = True
                paths = history_message.get("images") or []
                if paths:
                    message["images"] = [str(p) for p in paths]
                    message["thumbs"] = [self._thumb_data_url(p)
                                         for p in paths]
                file_meta = history_message.get("files") or []
                if file_meta:
                    message["files"] = list(file_meta)
                if role == "user":
                    pending_users.append(index)
                elif role == "assistant":
                    message_id = uuid.uuid4().hex
                    message["id"] = message_id
                    if isinstance(history_message.get("tokens"), dict):
                        message["tokens"] = dict(history_message["tokens"])
                    if history_message.get("reasoning"):
                        message["reasoning"] = str(
                            history_message["reasoning"])
                    if isinstance(history_message.get("steps"), list):
                        message["steps"] = [str(s) for s
                                            in history_message["steps"]]
                    if isinstance(history_message.get("elapsed"),
                                  (int, float)):
                        message["elapsed"] = float(
                            history_message["elapsed"])
                    if history_message.get("model"):
                        message["model"] = str(history_message["model"])
                    if isinstance(history_message.get("thinking_elapsed"),
                                  (int, float)):
                        message["thinking_elapsed"] = float(
                            history_message["thinking_elapsed"])
                    self._reply_history_indices[message_id] = {
                        "assistant": index,
                        "users": pending_users[:],
                    }
                    pending_users.clear()
                self._history_view_messages.append(message)
        if snap is not None:
            stream_msg = {"role": "assistant",
                          "text": snap["reply"] or THINKING_TEXT,
                          "streaming": True,
                          "stream_steps": list(snap["steps"]),
                          "stream_thinking_expanded": bool(
                              snap.get("thinking_expanded", True))}
            if snap["reasoning_shown"]:
                stream_msg["stream_reasoning"] = snap["reasoning"]
            if snap.get("thinking_secs") is not None:
                stream_msg["stream_thinking_secs"] = snap["thinking_secs"]
            self._history_view_messages.append(stream_msg)
            snap["index"] = len(self._history_view_messages) - 1
        self._render_native_history()
        if snap is not None:
            self._resume_streaming(snap)

    def _render_native_history(self):
        self._view.clear()
        self._ensure_avatar_resource()
        self._code_blocks.clear()
        self._attach_hrefs.clear()
        self._view_regions = []
        self._stream_resume_region = None
        has_prior_turn = False
        for m in self._history_view_messages:
            paths = [str(p) for p in (m.get("images") or [])]
            self._ensure_image_resources(paths)
            mid = m.get("id")
            streaming = bool(m.get("streaming"))
            deletable = (m.get("role") == "assistant"
                         and not m.get("ghost") and mid)
            start, end = self._append_html_region(self._bubble_html(
                m.get("role"), m.get("text", ""), BubbleContent(
                    pending=streaming,
                    error=bool(m.get("error")),
                    terminated=bool(m.get("terminated")),
                    image_paths=paths, files=m.get("files") or [],
                    message_id=mid if deletable and not streaming else None,
                    tokens=m.get("tokens"),
                    reasoning=(m.get("stream_reasoning") if streaming
                               else m.get("reasoning")),
                    elapsed=m.get("elapsed"),
                    thinking_elapsed=(m.get("stream_thinking_secs") if streaming
                                      else m.get("thinking_elapsed")),
                    live_elapsed=(self._stream_live_elapsed() if streaming
                                  else None),
                    steps=(m.get("stream_steps") if streaming
                           else m.get("steps")),
                    model=m.get("model"),
                    thinking_expanded=(
                        bool(m.get("stream_thinking_expanded", True))
                        if streaming
                        else bool(m.get("thinking_expanded"))),
                    greeting=bool(m.get("ghost")),
                    show_turn_separator=(
                        m.get("role") == "user" and has_prior_turn))))
            if not m.get("ghost"):
                has_prior_turn = True
                self._view_regions.append((start, end, m))
            if streaming:
                self._stream_resume_region = (start, end)
        self._update_token_total()
        self._scroll_bottom()

    def _resume_streaming(self, snap):
        region = getattr(self, "_stream_resume_region", None)
        self._stream_resume_region = None
        if not region:
            self._reset_send_button()
            return
        start, end = region
        text = snap.get("reply") or ""
        self._stream_bubble_start = start
        self._stream_end = end
        self._stream_start = end - len(
            (text + "▍").encode("utf-16-le")) // 2
        self._stream_view_index = snap.get("index")
        self._stream_steps = list(snap.get("steps") or [])
        self._stream_reasoning = snap.get("reasoning") or ""
        self._stream_reasoning_shown = bool(snap.get("reasoning_shown"))
        self._stream_thinking_expanded = bool(
            snap.get("thinking_expanded", True))
        self._stream_thinking_secs = snap.get("thinking_secs")
        self._stream_mode = snap.get("mode") or "content"
        self._stream_started_at = snap.get("started_at")
        self._stream_pending_text = ""
        clock = getattr(self, "_stream_clock", None)
        if clock is not None and self._stream_start is not None:
            clock.start(250)

    def _sync_reply_history_indices(self):
        assistant_views = [m for m in self._history_view_messages
                           if m.get("role") == "assistant"
                           and m.get("id") and not m.get("ghost")]
        history_assistants = [i for i, m in enumerate(self._history)
                              if m.get("role") == "assistant"]
        mapping = {}
        for view, index in zip(assistant_views, history_assistants):
            users = []
            for prior in range(index - 1, -1, -1):
                if self._history[prior].get("role") == "assistant":
                    break
                if self._history[prior].get("role") == "user":
                    users.insert(0, prior)
            mapping[view["id"]] = {"assistant": index, "users": users}
        self._reply_history_indices = mapping

    def _register_reply_message(self, view_index):
        if view_index is None or not (0 <= view_index < len(self._history_view_messages)):
            return
        message = self._history_view_messages[view_index]
        if message.get("role") != "assistant" or not message.get("id"):
            return
        self._sync_reply_history_indices()

    def _delete_reply_pair(self, mid):
        if self._stream_start is not None or (
                self._client is not None and self._client.isRunning()):
            self._set_status("请等奶龙回复完成后再删除")
            return
        mapping = self._reply_history_indices.get(mid)
        if not mapping:
            return
        remove_indices = {mapping["assistant"]}
        remove_indices.update(mapping.get("users") or [])
        updated = [m for i, m in enumerate(self._history)
                   if i not in remove_indices]
        try:
            if self._cfg.get("remember", True):
                _history_save(updated)
            else:
                _history_clear()
        except OSError as exc:
            self._set_status("保存删除结果失败，聊天记录未更改：%s" % exc)
            return
        self._history = updated
        if not updated:
            self._reset_current_session_blank()
            self._flash_feedback("已删光：对话已重置为空白")
            return
        self._drop_session_memo()
        self._session_sync()
        self._render_history()
        self._flash_feedback("已删除这组提问和回复")

    def _reset_current_session_blank(self):
        old = self._session or {}
        sessions = (self._sessions_data or {}).get("sessions", [])
        fresh = _new_session_dict()
        idx = next((i for i, s in enumerate(sessions)
                    if s.get("id") == old.get("id")), None)
        if idx is not None:
            sessions[idx] = fresh
        else:
            sessions.insert(0, fresh)
        self._sessions_data["active_id"] = fresh["id"]
        self._apply_session(fresh)
        try:
            _sessions_save(self._sessions_data)
        except Exception:
            pass
        if self._cfg.get("remember", True):
            try:
                _history_save(self._history)
            except Exception:
                pass
        else:
            _history_clear()
        self._refresh_sidebar()

    def _greeting_text(self):
        prompt = (self._effective_persona() if self._persona_enabled()
                  else "").strip()
        m = re.search(r"你是([\u4e00-\u9fa5A-Za-z0-9]{1,12})", prompt)
        name = m.group(1) if m else ""
        if name and not any(w in name for w in ("一个", "一名", "只")):
            return "嗨，我是%s！有什么想聊的尽管说～" % name
        if name:
            name = name.split("一个")[0].split("一名")[0]
            if name:
                return "嗨，我是%s！有什么想聊的尽管说～" % name
        return "嗨！有什么想聊的尽管说～（也可以发图片给我看）"

    def _scroll_bottom(self):
        sb = self._view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _trim_history(self):
        if len(self._history) > HISTORY_LIMIT:
            self._history = self._history[-HISTORY_LIMIT:]
