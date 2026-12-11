"""气泡渲染 mixin：Markdown/公式渲染、流式重画、历史重建。

双主题（2026-12-07 用户要求保留两版）：渲染逻辑单一管线，仅「视觉皮肤」
按 chat_theme 分支——minimal（默认）=普通文本排版；classic=旧版奶龙黄
（头像发送者行、白卡/奶油黄卡气泡、hero 问候卡、橙色状态、灰棕思考、
附件小胶囊）。分支只碰 HTML 字符串，流式/撤销/索引逻辑完全共用。
"""

import re
import uuid
from pathlib import Path

from PyQt5.QtCore import QUrl, QSize
from PyQt5.QtGui import QTextCursor, QImage, QImageReader, QTextDocument

from .. import math_render
from .. import ui_kit_classic as _uic
from ..ai_parts.imgfetch import cached_image_path
from ..markdown_render import (_esc_html, _md_html, _fit_display_width,
                               extract_image_urls)
from .common import (HISTORY_LIMIT, THINKING_TEXT, _flatten_for_model,
                     _history_save, _history_clear, _new_session_dict,
                     _sessions_save)

TURN_SEPARATOR_HTML = (
    '<hr size="1" color="#d0d0d0" noshade>'
)


def _classic(win):
    """当前是否经典奶龙黄主题（混入类可独立实例化，缺省回 minimal）。"""
    try:
        return bool(win._is_classic())
    except Exception:
        return False


class BubbleRenderMixin(object):
    # ================= 气泡渲染 =================
    def _reply_image_map(self, text):
        """回复文本里的图片直链 → 已缓存本地路径（未缓存的给占位链接）。

        顺带把命中的本地图片注册进 QTextDocument 资源（<img src> 才
        能显示）；缓存文件持久落盘，重开会话重画历史时同样命中。
        """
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
        """给无尺寸的本地 <img> 补 width/height，超宽的等比缩到气泡宽内。

        只处理回复正文里的下载图：头像/公式/附件 chip 的 <img> 自带
        尺寸（rest 里已有 width=）直接跳过。QTextDocument 对无尺寸
        图片按原始像素排版，大图会撑破气泡布局——渲染期读一次
        QImage 尺寸把宽度钳到视图宽度内（与公式图片同一上限）。
        """
        import re
        max_w = self._math_max_width()
        skip_prefix = ("nailong-avatar", "user-avatar", "math:", "chip:")

        def _sub(m):
            src, rest = m.group(1), m.group(2)
            if src.startswith(skip_prefix) or "width=" in rest:
                return m.group(0)
            # 只读文件头拿尺寸（QImageReader.size 不解码像素）：
            # 之前整张 QImage(src) 全量解码一次只为拿宽高，和
            # _ensure_image_resources 的解码重复，带图会话切换翻倍耗时。
            # autoTransform 让 size() 返回 EXIF 转正后的显示尺寸
            # （与旧 QImage(src) 行为一致，Qt≥5.5）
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
        """附件链接：普通文本链接（类型 + 文件名），内嵌在消息文字流里。

        文件名按显示宽度（全角=2 半角=1）截断出固定预算，末尾固定
        带「[类型]」后缀。悬停弹预览：包在 <a href="attach:N"> 里，
        highlighted 信号拿到 href 后查 _attach_hrefs 找到本地路径。
        openable=True（奶龙的输出文件）：href 直接用 file:// 本地路径，
        点击用系统默认程序打开（悬停预览对 file: 链接不生效，可接受）。
        课堂展示版不再绘制胶囊和缩略图，避免消息区出现额外装饰。
        """
        path = str(path or "")
        meta = meta or {}
        name = meta.get("name") or (Path(path).name if path else "图片")
        kind = (meta.get("kind") or Path(path).suffix.lstrip(".")
                or ("图片" if is_image else "文件")).upper()
        body_budget = 14                       # 显示宽度预算（半角单位）
        shown = _fit_display_width(name, body_budget)
        shown = "%s[%s]" % (shown, kind[:6])   # 末尾固定显示类型
        if openable and path:
            import urllib.parse
            href = "file://" + urllib.parse.quote(Path(path).as_posix())
        else:
            href = "attach:%d" % self._attach_hrefs_seq
            self._attach_hrefs[href] = path
            self._attach_hrefs_seq += 1
        if _classic(self):
            # 旧版小胶囊：图标（图片=缩略图，文件=emoji）+ 焦糖字浅黄底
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
        """空会话问候：classic=旧版 hero 卡（金顶条+橙眉标+焦糖大标题）；
        minimal=普通文本欢迎语。"""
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
        """步骤行精简（DeepSeek 式）：去掉长注释，只留 emoji 短动词 +
        实际动作。"🔍 联网搜索 — 检索网页资料… — 正在搜索: xxx" →
        "🔍 联网搜索 · 搜索: xxx"；历史里已落盘的长行同样适用。"""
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

    def _bubble_html(self, role, text, pending=False, error=False,
                     terminated=False, image_paths=None, files=None,
                     message_id=None, tokens=None, steps=None,
                     reasoning=None, elapsed=None, greeting=False,
                     body_html=None,                      thinking_expanded=False,
                     thinking_elapsed=None, live_elapsed=None,
                     model=None,
                     show_turn_separator=False):
        # thinking_expanded：思考过程区块展开态。完成态调用方按视图状
        # 态传入（默认收起）；流式三处调用显式传 True（生成中展开）。
        classic = _classic(self)
        # 问候卡（空会话欢迎语）走 hero 渲染，不进普通气泡管线
        if greeting and role == "assistant" and not error and not pending:
            return self._greeting_hero_html(text)
        if classic:
            # 旧版发送者行：奶龙=圆角头像图；「我」=用户头像照片
            if role == "assistant":
                who = ('<img src="nailong-avatar" width="28" height="28">'
                       ' <span style="vertical-align:middle;">奶龙</span>')
            else:
                who = ('<img src="user-avatar" width="28" height="28">'
                       ' <span style="vertical-align:middle;">我</span>')
            # 气泡文字色（旧版：错误红、我=深咖金、其余深咖）
            inner_color = ("#c0392b" if (error and role == "assistant")
                           else "#6b4a00" if role == "user" else "#4a3b22")
        else:
            # 发送者只用普通文字标签，不使用头像和彩色气泡。
            who = "<b>%s</b>" % ("奶龙" if role == "assistant" else "我")
            inner_color = ""
        # 流式期间同样走渲染（用户要求「先渲染再流式输出」）：每个
        # 批次到达后整泡重画 Markdown/公式渲染结果，而非先吐纯文本
        # 最后一次性渲染。复制代码登记与「复制代码」链接留到完成后。
        code_sink = [] if (role == "assistant" and not error
                           and not pending) else None
        if role == "assistant" and not error and not pending:
            # 助手回复（已完成）：Markdown 渲染（代码块登记供「复制代码」）
            # 回复里的 ![描述](图片直链)：已缓存的渲染成内嵌 <img>，
            # 未缓存的显示占位链接（后台下载完成后整泡重画替换）。
            img_map = self._reply_image_map(text or "")
            shown = self._math_markdown_html(
                text or "", code_key=message_id, code_sink=code_sink,
                images=img_map)
            shown = self._fit_local_imgs(shown)
            if message_id:
                self._code_blocks[message_id] = code_sink
        elif role == "assistant" and pending:
            # 流式中的助手回复：增量先经文本级渲染再上屏；公式按原始
            # LaTeX 高亮显示（不做 WebEngine 位图渲染，杜绝重入风暴），
            # 完成后 _replace_pending_bubble 才渲染成图片。
            # body_html 由流式增量路径传入（前缀缓存+尾部重渲染），
            # 避免每帧整段重渲染——长回复滚动卡顿的根源。
            if body_html is not None:
                shown = body_html
            else:
                shown = self._math_markdown_html(text or "", math_images=False)
        elif role == "user" and not error:
            # 用户消息：纯文本排版，但同样渲染闭合公式
            shown = self._math_plain_html(text or "")
        else:
            # 错误提示：纯文本 + 换行
            shown = _esc_html(text or "").replace("\n", "<br>")
        if pending:
            shown += ('<span style="color:#e8a020;">▍</span>' if classic
                      else "▍")
        # 思考过程区块（流式与完成后同款，DeepSeek Harness 式极简）：
        # 标题行只有「▸/▾ 💭 深度思考中」（生成中）或「▸/▾ 💭 已思考
        # X.X 秒」（完成），think: 锚点点击整块展开/收起，不再显示步数
        # 和「点击展开/收起」提示。展开后是思考流原文（灰字 + 左竖线，
        # 生成中只显示尾部几行滚动预览、自动跟随最新；完成后全文），
        # agent 动作行精简成「emoji 短动词 · 实际动作」一行跟在后面，
        # 生成中只展示当前这一步。流式中默认展开、完成默认收起。
        # （2026-12-08 用户要求学习 DeepSeek harness 的展现方式）
        steps = list(steps or [])
        has_reasoning = bool(reasoning) and role == "assistant"
        thinking_html = ""
        think_frozen_pending = False   # 生成中但思考已定格（正文流式中）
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
                # 生成中标题：思考期间实时跟随生成时钟显示「深度思考中 ·
                # X.X 秒」；正文一开始（思考耗时定格）标题收口为「已思考
                # X.X 秒」，实时用时改由「生成中 · X.X 秒」状态行接手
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
                        # 生成中：只留尾部一小段滚动预览（DeepSeek 式
                        # 自动跟随最新，长思考不再顶屏）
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
                # 动作行：生成中只展示「当前这步」（状态条式），完成后列全
                for s in ([steps[-1]] if pending and steps else steps):
                    line = _esc_html(self._compact_step_line(s))
                    out.append('<div style="color:%s; font-size:11px;">%s'
                               '</div>' % (_uic.MUTED_CLASSIC, line)
                               if classic else
                               "<div>%s</div>" % line)
            thinking_html = "".join(out)
        # 气泡顶部状态区（生成中/已终止/已完成），思考过程区块随后追加
        pre = []
        if pending and role == "assistant":
            gen = (("生成中 · %.1f 秒" % lsecs) if lsecs is not None
                   else "生成中…")
            if thinking_html and not think_frozen_pending:
                # 思考进行中标题自带实时用时，不再重复状态行
                pre.append(thinking_html)
            else:
                if thinking_html:
                    # 思考定格后标题不再变化，先放标题再由状态行接着
                    # 实时报时（正文生成期间）
                    pre.append(thinking_html)
                # 生成状态行：回答生成期间固定显示在回答上部，用时随
                # 250ms 生成时钟实时刷新（见 _on_stream_clock）
                pre.append(('<div style="color:%s; font-size:11px;'
                            ' font-weight:600;">%s</div>'
                            % (_uic.ACCENT, gen)) if classic
                           else ("<div><b>%s</b></div>" % gen))
        elif (role == "assistant" and not error and not pending
                and terminated):
            # 用户点「■ 停止」中止：顶部标「已终止」（替代完成态），
            # 动作行以「继续」替代「复制」（2026-11-30 用户要求）
            pre.append('<div style="color:#b09a70; font-size:11px;'
                       ' font-weight:600;">⏹ 已终止</div>'
                       if classic else "<div><b>已终止</b></div>")
        elif (role == "assistant" and not error and not pending
                and elapsed):
            # 完成状态行：已完成 + 用时（随历史沉淀，重开仍可见）
            try:
                secs = max(0.0, float(elapsed))
            except (TypeError, ValueError):
                secs = 0.0
            pre.append('<div style="color:#b09a70; font-size:11px;">'
                       '✓ 已完成 · 用时 %.1f 秒</div>' % secs if classic
                       else "<div>已完成 · 用时 %.1f 秒</div>" % secs)
        if thinking_html:
            if pending:
                pass   # 已随状态区插入 pre
            else:
                shown = thinking_html + shown
        if pre:
            shown = "".join(pre) + shown
        # 附件 chip：文件/图片以「图标+文件名」小胶囊内嵌文字流。
        # 用户自己的附件悬停出预览（attach:）；奶龙的输出文件点击
        # 直接用系统程序打开（file:，openable=True）。
        chips = []
        for p in (image_paths or []):
            chips.append(self._attachment_chip_html(p, is_image=True))
        for f in (files or []):
            chips.append(self._attachment_chip_html(
                f.get("path") or "", is_image=False, meta=f,
                openable=(role == "assistant")))
        chip_html = (" ".join(chips) + "&nbsp;") if chips else ""
        if classic:
            # 旧版气泡卡片：奶龙=白卡靠左；我=奶油黄卡靠右；流式/错误=色块
            body = _uic.classic_bubble_body(role, "%s%s" % (chip_html,
                                                            shown),
                                            error=error, pending=pending,
                                            color=inner_color)
        else:
            # 消息正文保持普通文档排版，不套卡片、底色或右对齐表格。
            body = "<div>%s%s</div>" % (chip_html, shown)
        if not body.strip():
            body = ('<span style="background-color:%s; color:%s;">'
                    '（图片）</span>' % (_uic.SOFT_BG, inner_color)
                    if classic else "<div>（图片）</div>")
        # 回答末尾标注生成该回答所用模型（「🤖 本回答由 xxx 模型生成」）：
        # 让用户清楚每条回复背后的模型，多模型/多账号切换时尤其有用。
        # 仅助手正常完成的回复展示（流式/错误/终止/用户消息不展示）。
        if (role == "assistant" and not pending and not error
                and not terminated and model):
            mdisp = _esc_html(str(model))
            body += ('<div style="font-size:10px; color:#b3a066;'
                     ' margin-top:2px;">🤖 本回答由 %s 模型生成</div>'
                     % mdisp if classic
                     else "<div>🤖 本回答由 %s 模型生成</div>" % mdisp)
        # 本次回复的 token 消耗（气泡下方小字）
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
        # 动作行：独立小按钮（复制 / 删除 / 失败重试）。
        # 删除=连着上面的提问一起删（一对）；多选模式已按需求移除。
        if message_id:
            links = []
            # 旧版小按钮内联样式（classic）；minimal 用裸链接
            btn = ('color:#8a5a12; background:#fdf6e3;'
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
                    # 已终止：不显示「复制」，改为「继续」——点了从
                    # 半截回答处接着生成（见 _continue_terminated）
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
            # 旧版发送者行：奶龙靠左（名字=点缀橙）；我靠右（名字=浅棕）。
            # append() 会丢弃 div 的 align/text-align（实验实证），所以右
            # 对齐用无边框小表格实现。
            name_color = "#e8862e" if role == "assistant" else "#b08d4f"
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
        """ghost=True 表示不进入 _history 的提示气泡（欢迎语等），
        不参与「回复 <-> 历史」配对，也不会被删除操作命中。"""
        if not pending and self._stream_start is not None:
            self._flush_streaming_bubble()
        show_turn_separator = (
            role == "user"
            and any(not m.get("ghost") for m in self._history_view_messages)
        )
        # 公共：维护逻辑消息列表
        message = {"role": role, "text": text or "", "error": bool(error)}
        # ghost 气泡（欢迎语等）不分配 id：不显示“选择删除”入口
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

        # 写入 QTextDocument
        self._ensure_image_resources(paths)
        start, end = self._append_html_region(self._bubble_html(
            role, text, pending, error,
            image_paths=paths, files=files,
            message_id=None if pending else message.get("id"),
            greeting=ghost,
            thinking_expanded=bool(getattr(self, "_stream_thinking_expanded",
                                          True)) if pending else False,
            live_elapsed=(self._stream_live_elapsed() if pending else None),
            thinking_elapsed=(getattr(self, "_stream_thinking_secs", None)
                              if pending else None),
            show_turn_separator=show_turn_separator))
        if pending:
            self._stream_bubble_start = start
            self._stream_end = end
            self._stream_start = end - len(
                (text + "▍").encode("utf-16-le")) // 2
            # 生成时钟开表：状态区「X.X 秒」实时走字（收尾见
            # _reset_stream_pending）
            clock = getattr(self, "_stream_clock", None)
            if clock is not None:
                clock.start(250)
        self._scroll_bottom()

    def _append_html_region(self, html):
        """在文档末尾追加 HTML，返回精确区间 (start, end)。

        不用 QTextBrowser.append() 的两个原因（流式重画逐帧调用，
        缺陷会被放大成可见 bug）：
        1. append 只在「末块非空」时才补段落分隔，而调用方按
           previous_end+1 估算区间起点——用户气泡是表格，表格后必
           有一个隐式空末块，于是每帧重画都残留一个空段落，气泡前
           堆积大量空行；
        2. append 内部 ensureCursorVisible() 会把视口强行拽到底部，
           用户流式期间往上翻会被反复拉回，自家的 at_bottom 跟随
           逻辑形同虚设。
        这里用光标显式插入：末块有文字时先 insertBlock 起新段；
        空末块（表格后的隐式空段）直接并入，起点即插入点，逐帧
        精确、不残留。
        """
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
        """把本地图片注册进 QTextDocument 供 <img> 显示。

        解码钳到显示尺寸（气泡宽 ×2 高清屏余量）：`<img>` 排版宽度
        已被 `_fit_local_imgs` 钳进气泡宽，注册原图只是白白多解码——
        手机原图几千万像素，单张解码上百 ms，而文档每次 `clear()` 后
        资源缓存清零，切换/删除会话都要全部重解码（真机卡顿主因之一）。
        """
        doc = self._view.document()
        cap = max(1024, self._math_max_width() * 2)
        for p in (paths or []):
            url = QUrl(Path(p).as_posix())
            if not doc.resource(QTextDocument.ImageResource, url).isNull():
                continue
            img = None
            try:
                reader = QImageReader(str(p))
                # 还原 EXIF 方向——QImage(path) 构造函数默认会做，
                # 换 QImageReader 后必须显式打开，否则 iPhone 照片会歪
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

    # ---------------- 公式渲染（MathJax SVG -> 高清图片内嵌） ----------------
    def _math_max_width(self):
        """公式图片最大显示宽度（跟随视图宽度，带下限兜底）。"""
        try:
            w = self._view.viewport().width()
        except RuntimeError:
            w = 0
        return max(220, w - 48) if w and w > 300 else 324

    def _math_segment_html(self, kind, content, color):
        """单个公式片段 -> 内嵌高清 <img>；渲染失败回退原始 LaTeX 文本。"""
        display = (kind == "block")
        result = math_render.render_png(content, color=color, display=display)
        if result is None:
            # 回退：保留原始 LaTeX（便于复制，也不丢信息）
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
            # 显式 top/bottom（Qt 对 margin 简写支持不稳），给公式留呼吸感
            return ('<div align="center" '
                    'style="margin-top:6px; margin-bottom:6px;">'
                    '<img src="%s" width="%d" height="%d"></div>'
                    % (url, w, h))
        # vertical-align:middle + 位图内竖向补偿（_inline_pad_ex）共同
        # 实现数学中轴对齐：位图中心被补到公式中轴上，再对正文居中
        return ('<img src="%s" width="%d" height="%d" '
                'style="vertical-align:middle;">' % (url, w, h))

    @staticmethod
    def _has_math(segments):
        return any(kind != "text" for kind, _ in segments)

    def _math_markdown_html(self, text, code_key=None, code_sink=None,
                            math_images=True, images=None):
        """已完成助手回复：公式占位 -> Markdown 渲染 -> 占位替换为公式图片。

        占位符方案保证公式内容不会被 Markdown 规则（转义/加粗/表格）
        破坏，也保证代码块内的 $ 不会被误判（split_math 已处理）。

        math_images=False（流式中）：公式不做 WebEngine 位图渲染，显示
        为原始 LaTeX 等宽高亮——流式重画由定时器驱动，render_png 的
        嵌套事件循环期间增量信号可重入渲染（JS 结果槽 'r0' 被覆盖、
        每次等满超时），曾把 UI 线程压垮（内存暴涨死机）；完成后
        _replace_pending_bubble 走完整渲染，公式此时才变成图片。

        images：{图片直链: 本地路径}，透传给 _md_html（网络图片内嵌）。
        """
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
        """用户消息（纯文本排版）中同样支持公式。"""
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

    # ---------------- 流式增量渲染：稳定前缀缓存 + 活跃尾部 ----------------
    # 定稿只允许切在「空行 / 刚闭合的围栏·公式 / 纯文本行」之后，
    # 绝不切进列表、表格、引用、标题、展示公式、代码围栏这些跨行
    # 结构内部——列表/表格/引用/标题等成员行归入 special，行尾一律
    # 不可切，故整块结构永不被拆到前缀与尾部两侧，「前缀 + 尾部」
    # 分别渲染与整段一次性渲染逐字一致（toPlainText 与版式都一致）。
    _HEAD_RE = None
    _HR_RE = None
    _LIST_RE_S = None

    @classmethod
    def _stream_block_res(cls):
        import re
        cls._HEAD_RE = re.compile(r"^#{1,6}\s+")
        cls._HR_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
        cls._LIST_RE_S = re.compile(r"^\s*([-*+]|\d+[.、)])\s+")

    @classmethod
    def _is_special_line(cls, stripped):
        """跨行块级结构的成员行：围栏/引用/标题/列表/表格（含 |）/
        展示公式起讫行。这些行尾不可定稿，避免把整块拆进前缀与尾部。
        """
        if cls._HEAD_RE is None:
            cls._stream_block_res()
        return (stripped.startswith(("```", ">", "#"))
                or "|" in stripped
                or stripped.startswith(("$", "\\"))
                or bool(cls._HEAD_RE.match(stripped))
                or bool(cls._HR_RE.match(stripped))
                or bool(cls._LIST_RE_S.match(stripped)))

    def _stream_advance_state(self, line, in_code, math_mode):
        """把一条完整行（含换行）并入定稿状态机，返回
        (cuttable_after, in_code, math_mode)。

        cuttable_after=True ⇔ 该行行尾（下一行行首）可放定稿边界。
        未闭合围栏·展示公式内部、列表/表格/引用/标题/含公式定界符的
        行尾一律 False——它们的整块结构因此不会被切进前缀与尾部。

        展示公式定界符（$$ / \\[ / \\]）可在行内任意位置出现（模型常
        写「文字 $$\\n…\\n$$ 收尾」），故逐行统计定界符净开放数，
        只要行结束时仍在公式块内就不可切。
        """
        stripped = line.strip()
        if in_code:
            if stripped.startswith("```"):
                return True, False, math_mode      # 刚闭合围栏：行尾可切
            return False, True, math_mode
        if stripped.startswith("```"):
            return False, True, math_mode          # 开围栏：内部不可切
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
        # 行结束仍在公式块内 → 不可切；含定界符的行本身也不切（保守，
        # 其后的纯文本行再切），避免把成行 $$x$$ 或跨行公式的起讫切断
        if mode or has_delim:
            return False, False, mode
        if self._is_special_line(stripped):
            return False, False, mode              # 列表/表格/引用…不切
        return True, False, mode                   # 空行 / 纯文本行：可切

    def _stream_safe_boundary(self, text, start=0, in_code=False,
                              math_mode=""):
        """扫描 text[start:]，返回可安全定稿的最靠后行首下标。

        对每条完整行跑状态机，把「本行使状态机出所有跨行结构且行尾
        判为可切」的位置记为候选边界（取最靠后者）。当前行不完整
        （无换行结尾、正在生长）时停止推进——生长行永远留在尾部。
        返回 boundary（== start 表示暂无新增可定稿内容）。

        边界恒落在「状态机已出围栏/公式」处，故调用方定稿后可用
        in_code=False/math_mode="" 从 boundary 增量续扫，逐帧结果与
        一次性全量扫描一致（锁：test_stream_boundary_incremental_matches_full）。
        """
        if self._HEAD_RE is None:
            self._stream_block_res()
        pos = start
        boundary = start
        while pos < len(text):
            nl = text.find("\n", pos)
            if nl < 0:
                break                       # 末行仍在生长：停止推进
            line = text[pos:nl + 1]
            cuttable, in_code, math_mode = self._stream_advance_state(
                line, in_code, math_mode)
            if cuttable and not in_code and not math_mode:
                boundary = nl + 1
            pos = nl + 1
        return boundary

    def _stream_body_html(self, text):
        """流式正文增量渲染：逐行定稿的稳定前缀 + 每帧只渲染活跃尾部。

        旧实现每帧对全文跑 _md_html（_md_inline 逐字符扫描 + 多趟
        正则），长回复单帧成本 O(全文)、累计 O(n²)——UI 线程被周期性
        卡住，滚轮事件排队合并，表现为滚动卡顿。第一版修复只在
        「空行/闭合围栏」处定稿前缀，长段落内部仍每帧整段重渲染，
        实测单帧约 34ms 一样卡；现在把定稿粒度细化到「空行/纯文本行/
        闭合结构」级：定稿前缀每帧只推进到最后一个安全行界，活跃尾部
        恒为「最近一段未定稿内容（生长中的当前行 + 其所在列表/表格/
        公式整块）」，单帧成本降为 O(尾部)。切分规则见 _stream_advance_state，
        保证与整段一次性渲染逐字一致（锁：test_incremental_output_identical_to_full_render、
        test_stream_boundary_incremental_matches_full、test_stream_boundary_never_splits_blocks）。

        前缀渲染前去掉末尾一个换行：split("\n") 会给「以 \n 结尾的
        文本」多出一个幻影空行（渲染成多余 <br>），去掉后才与整段
        渲染逐字一致。
        """
        text = text or ""
        fin = self._stream_fin_text
        if not text.startswith(fin):
            # 文本整体替换（自检修正/续写种子/回退）：定稿区作废重扫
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
        """流式合批刷新（渲染式流式）：把自上次重画以来的增量先经过
        Markdown/公式渲染，再整泡重画上屏。

        旧实现按 UTF-16 游标把纯文本增量插进文档、完成后才整泡渲染；
        改为「先渲染再输出」后统一走 _rewrite_pending_bubble——增量
        不再直接插入，_stream_pending_text 只作脏标记。30ms 合批 +
        自适应节流（120ms 起，慢帧退避）由 _rewrite_pending_bubble
        内部保证；用户滚轮活跃期间整泡重画暂停（见 _user_scrolling），
        定时器保活轮询，停手即恢复续流。
        """
        if self._stream_start is None or not self._stream_pending_text:
            if self._stream_timer.isActive():
                self._stream_timer.stop()
            return
        if self._user_scrolling:
            # 滚动暂停：不消费脏标记，300ms 后轮询重试（保活）
            if not self._stream_timer.isActive():
                self._stream_timer.start(300)
            return
        if self._stream_timer.isActive():
            self._stream_timer.stop()
        self._rewrite_pending_bubble()

    def _on_view_wheel(self):
        """消息区滚轮：标记「用户滚动中」并起暂停窗口。流式整泡重画
        在滚动期间跳过——remove+insert 会让 QTextDocument 的行布局
        缓存作废，滚动帧撞上重画帧就是肉眼可见的卡顿（2026-11-30
        用户反馈「生成时上下滚动明显卡顿」）。停滚 260ms 自动恢复，
        期间的增量由脏标记合并补画，不丢内容。"""
        self._user_scrolling = True
        self._scroll_pause_timer.start()

    # ---------------- 生成时钟（状态区「X.X 秒」实时刷新） ----------------
    def _stream_live_elapsed(self):
        """本轮生成已进行秒数（未开始流式返回 None）。"""
        started = getattr(self, "_stream_started_at", None)
        if not started:
            return None
        import time as _time
        return max(0.0, _time.time() - started)

    def _on_stream_clock(self):
        """生成时钟（250ms）：没有增量到达时（思考停顿、工具跑长任务）
        也让「💭 深度思考中 · X.X 秒 / 生成中 · X.X 秒」实时走字。
        增量驱动的重画本身已带最新时刻，无需额外处理；用户滚轮暂停
        期间不重画（停滚后定时器自然恢复）；流式结束就地停表。"""
        if self._stream_start is None:
            clock = getattr(self, "_stream_clock", None)
            if clock is not None and clock.isActive():
                clock.stop()
            return
        if getattr(self, "_user_scrolling", False):
            return
        self._rewrite_pending_bubble()

    def _rewrite_pending_bubble(self, force=False):
        """整泡重画待回复气泡（渲染式流式的唯一上屏路径）。

        步骤块/思考区/正文增量变化时都走这里：增量先经 Markdown/公式
        渲染再重画。直接调用（步骤切换、完成收尾 force=True 等）立即
        重画；由脏标记驱动的正文重画带两道闸门——①用户滚轮活跃时
        跳过（_user_scrolling，停滚即由定时器恢复）②自适应节流
        （120ms 起，慢帧自动退避到 250/400ms）。重画期间
        setUpdatesEnabled(False) 把 remove+insert 的两次重绘合并为
        一帧；重画后重算流式游标标记，待落脏标记一并清空。
        """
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
                # 距上次重画太近：排定下一次（合批节流）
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
        # 实时用时（时钟/增量都重新取一次当前时刻）与已定格的思考耗时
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
            # remove+insert 合并成单个编辑块：一次文档变更信号、
            # 一次布局重排（消息文档已关撤销栈，编辑块同时免去
            # 逐命令合并开销）
            edit = QTextCursor(self._view.document())
            edit.beginEditBlock()
            edit.setPosition(self._stream_bubble_start)
            edit.setPosition(self._stream_end, QTextCursor.KeepAnchor)
            edit.removeSelectedText()
            start, end = self._append_html_region(self._bubble_html(
                "assistant", text, pending=True, steps=self._stream_steps,
                reasoning=reasoning, body_html=body_html,
                thinking_expanded=self._stream_thinking_expanded,
                thinking_elapsed=frozen, live_elapsed=live))
            edit.endEditBlock()
        finally:
            view.setUpdatesEnabled(True)
        self._stream_bubble_start = start
        self._stream_end = end
        self._stream_start = end - len(
            (text + "▍").encode("utf-16-le")) // 2
        self._stream_pending_text = ""   # 待落脏标记已随重画消费
        if at_bottom:
            sb.setValue(sb.maximum())
        # 自适应节流：单帧重画越贵，刷新间隔越长；快帧保持 120ms 跟手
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
            clock.stop()          # 生成时钟随流式收尾停下
        self._stream_pending_text = ""
        self._stream_last_rewrite = 0.0
        self._stream_rewrite_interval = 0.12   # 自适应节流复位
        # 增量渲染定稿区复位（逐行定稿状态机，见 _stream_body_html）
        self._stream_fin_text = ""
        self._stream_fin_html = ""
        self._stream_start = None
        self._stream_view_index = None
        self._stream_end = None
        self._stream_bubble_start = None

    def _replace_pending_bubble(self, text, error=False, terminated=False,
                                tokens=None, reasoning=None,
                                elapsed=None, files=None, steps=None,
                                thinking_elapsed=None, model=None):
        if self._stream_start is None:
            return
        # 移除流式占位区域，重画完整气泡（带 id/选择链接/附件/公式图片）
        idx = self._stream_view_index
        self._history_view_messages[idx] = {
            "role": "assistant", "text": text or "", "error": bool(error),
            "terminated": bool(terminated),
            "id": uuid.uuid4().hex}
        if tokens and not error:
            self._history_view_messages[idx]["tokens"] = dict(tokens)
        if reasoning:
            self._history_view_messages[idx]["reasoning"] = str(reasoning)
        if (thinking_elapsed and not error):
            # 思考耗时（「💭 已思考 X.X 秒」标题，随历史沉淀）
            self._history_view_messages[idx]["thinking_elapsed"] = \
                float(thinking_elapsed)
        if steps and not error:
            # agent 步骤沉淀进气泡（思考过程区块展开时逐行可见）
            self._history_view_messages[idx]["steps"] = list(steps)
        if not error:
            # 完成态：思考过程默认收起成一行（用户点标题再展开）
            self._history_view_messages[idx]["thinking_expanded"] = False
        if elapsed is not None and not error:
            self._history_view_messages[idx]["elapsed"] = elapsed
        if files and not error:
            self._history_view_messages[idx]["files"] = list(files)
        if model and not error:
            # 生成该回答所用模型（气泡末尾「🤖 本回答由 xxx 模型生成」，
            # 随历史沉淀，重开会话仍显示）
            self._history_view_messages[idx]["model"] = str(model)
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        self._user_scrolling = False   # 完成收尾：滚动暂停窗口作废
        view = self._view
        view.setUpdatesEnabled(False)  # remove+insert 合并成一帧
        try:
            edit = QTextCursor(self._view.document())
            edit.beginEditBlock()
            edit.setPosition(self._stream_bubble_start)
            edit.setPosition(self._stream_end, QTextCursor.KeepAnchor)
            edit.removeSelectedText()
            self._reset_stream_pending()
            m = self._history_view_messages[idx]
            self._append_html_region(self._bubble_html(
                "assistant", m["text"], error=bool(error),
                terminated=bool(m.get("terminated")),
                message_id=m["id"],
                tokens=m.get("tokens"),
                reasoning=m.get("reasoning"), elapsed=m.get("elapsed"),
                thinking_elapsed=m.get("thinking_elapsed"),
                files=m.get("files") or [], steps=m.get("steps"),
                model=m.get("model"),
                thinking_expanded=bool(m.get("thinking_expanded"))))
            edit.endEditBlock()
        finally:
            view.setUpdatesEnabled(True)
        sb.setValue(sb.maximum() if at_bottom else old_value)

    # ---------------- 思考过程展开/收起（think: 锚点） ----------------
    def _toggle_thinking(self, key):
        """点思考过程标题行：展开/收起这一块。

        key="stream"：生成中的气泡（下一帧整泡重画沿用该状态，完成后
        以点击后的状态沉淀）；key=消息 id：已完成气泡（状态记在视图
        消息上，仅本轮查看展开，不写回落盘历史——重开会话回到默认
        收起态，回答区保持干净）。
        """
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
            # 视图 id 撞上流式占位（理论不该发生）：按流式泡处理
            self._stream_thinking_expanded = not self._stream_thinking_expanded
            self._rewrite_pending_bubble(force=True)
            return
        m = self._history_view_messages[idx]
        if self._stream_start is not None:
            # 生成中不能整页重画：待回复气泡的视图消息没有 streaming
            # 快照（那是 _render_history 的 snap 机制），_render_native_history
            # 会把它重画成空泡、_stream_bubble_start/_end 游标随即失效，
            # 下一帧 removeSelectedText 删错区（回答花屏/丢内容）。
            # 展开状态记下来代价不对等——提示用户稍后再看（#26）。
            self._set_status("回答还在生成中，生成完成后就可以展开回看啦")
            return
        m["thinking_expanded"] = not bool(m.get("thinking_expanded"))
        # 整页重画（点击级低频操作，成本可忽略）；保持滚动位置——
        # _render_native_history 末尾会滚到底，展开后内容变长时
        # at_bottom 跟随、往上翻阅思考时停在原处不被拽走。
        sb = self._view.verticalScrollBar()
        old_value = sb.value()
        at_bottom = old_value >= sb.maximum() - 12
        self._render_native_history()
        sb.setValue(sb.maximum() if at_bottom else old_value)

    def _render_history(self):
        # 流式进行中触发的整页重画（换头像等，2026-11-30 用户反馈：
        # 换头像把生成中的回答抹掉还中断请求）：先快照流式状态，
        # 重建视图时把半截回答作为流式气泡补回末尾，重画后原地续流。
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
                # 错误回复（_on_failed 写入时带 ⚠️ 前缀）：重建视图时
                # 保留错误标记，重开后仍渲染成红色气泡 + 重试链接，
                # 否则会被当成正常回复走白卡 Markdown 渲染。
                if (role == "assistant" and isinstance(content, str)
                        and content.startswith("⚠️")):
                    message["error"] = True
                # 用户中止的半截回答：重开后仍标「已终止」+「继续」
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
                        # agent 步骤行：重开会话后思考过程仍可展开回看
                        message["steps"] = [str(s) for s
                                            in history_message["steps"]]
                    if isinstance(history_message.get("elapsed"),
                                  (int, float)):
                        message["elapsed"] = float(
                            history_message["elapsed"])
                    if history_message.get("model"):
                        # 重开会话后回答末尾仍标注生成该回答的模型
                        message["model"] = str(history_message["model"])
                    if isinstance(history_message.get("thinking_elapsed"),
                                  (int, float)):
                        # 重开会话后「💭 已思考 X.X 秒」标题仍带耗时
                        message["thinking_elapsed"] = float(
                            history_message["thinking_elapsed"])
                    self._reply_history_indices[message_id] = {
                        "assistant": index,
                        "users": pending_users[:],
                    }
                    pending_users.clear()
                self._history_view_messages.append(message)
        if snap is not None:
            # 生成中的回答还没落历史（历史里没有它）：作为流式视图
            # 消息补回末尾，文本用已生成的部分，重画后立刻可见
            stream_msg = {"role": "assistant",
                          "text": snap["reply"] or THINKING_TEXT,
                          "streaming": True,
                          "stream_steps": list(snap["steps"]),
                          "stream_thinking_expanded": bool(
                              snap.get("thinking_expanded", True))}
            if snap["reasoning_shown"]:
                stream_msg["stream_reasoning"] = snap["reasoning"]
            if snap.get("thinking_secs") is not None:
                # 思考已定格：整页重画后标题仍是「已思考 X.X 秒」
                stream_msg["stream_thinking_secs"] = snap["thinking_secs"]
            self._history_view_messages.append(stream_msg)
            snap["index"] = len(self._history_view_messages) - 1
        self._render_native_history()
        if snap is not None:
            self._resume_streaming(snap)

    def _render_native_history(self):
        """按逻辑消息列表重画 QTextDocument。"""
        self._view.clear()
        self._ensure_avatar_resource()   # clear() 会顺带清掉文档资源缓存
        self._code_blocks.clear()        # 重画后各消息重新登记自己的代码块
        self._attach_hrefs.clear()       # 重画后各 chip 重新登记悬停预览路径
        self._view_regions = []          # 消息→文档区间表（右键命中用）
        self._stream_resume_region = None   # 流式续接区域（见 _resume_streaming）
        has_prior_turn = False
        for m in self._history_view_messages:
            paths = [str(p) for p in (m.get("images") or [])]
            self._ensure_image_resources(paths)
            mid = m.get("id")
            streaming = bool(m.get("streaming"))   # 生成中的气泡（重画续流）
            deletable = (m.get("role") == "assistant"
                         and not m.get("ghost") and mid)
            start, end = self._append_html_region(self._bubble_html(
                m.get("role"), m.get("text", ""),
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
                    m.get("role") == "user" and has_prior_turn)))
            if not m.get("ghost"):
                has_prior_turn = True
                self._view_regions.append((start, end, m))
            if streaming:
                # 记下气泡在新文档中的精确区间，重画后据此恢复流式游标
                self._stream_resume_region = (start, end)
        self._update_token_total()
        self._scroll_bottom()

    def _resume_streaming(self, snap):
        """整页重画后恢复流式区间（换头像等触发 `_render_history` 时，
        生成中的回答不再消失、请求也不再被打断，2026-11-30 用户反馈）。

        区域缺失属异常兜底（流式气泡理论上必然随视图消息一并补回）：
        放弃续接，本轮信号被 `_stream_start is None` 守卫静默丢弃。
        """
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
        # 续流继续：生成时钟重新开表（整页重画时被 _reset_stream_pending 停过）
        clock = getattr(self, "_stream_clock", None)
        if clock is not None and self._stream_start is not None:
            clock.start(250)

    def _sync_reply_history_indices(self):
        """Rebuild stable reply mappings after history trimming or appending."""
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
        """删除一条回复及它对应的提问（一对）。多选模式已移除。

        mid：消息视图 id（错误回复同样支持——失败记录也没必要留）。
        删光全部消息时：整个会话重置为空白对话（人设/独立设置一并
        清除），而不是留下一个还挂着旧人设标题的空壳。
        """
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
        self._drop_session_memo()    # covers 按条数计，删一条即错位（#27）
        self._session_sync()
        self._render_history()
        self._flash_feedback("已删除这组提问和回复")

    def _reset_current_session_blank(self):
        """把当前会话整体重置为空白对话（原地替换，不新增侧栏条目）。

        清空消息、人设、独立大脑（随机度/回复长度等回落全局）、标题
        与人设标签；对话页面回到只有通用问候语的初始状态。
        """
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
                _history_save(self._history)      # 空列表快照
            except Exception:
                pass
        else:
            _history_clear()
        self._refresh_sidebar()

    def _greeting_text(self):
        """空历史时的欢迎语：从人设提取名字，提不到就用通用问候。

        用会话级生效人设（brain 优先）而非全局配置——删光消息重置
        成空白会话后，旧人设的名字不该再出现在问候语里；人设开关
        关闭时也只用通用问候。
        """
        import re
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
