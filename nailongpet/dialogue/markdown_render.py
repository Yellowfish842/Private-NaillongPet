import re
import unicodedata


def _esc_html(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


_IMG_MD_RE = re.compile(r"!\[([^\]\n]*)\]\((https?://[^)\s]+)\)")
_IMG_TOKEN_RE = re.compile("\x01IMG(\\d+)\x01")
_CODE_SPAN_RE = re.compile(r"(`+)([^`\n]+)\1")


def extract_image_urls(text, cap=None):
    seen, out = set(), []
    for m in _IMG_MD_RE.finditer(text or ""):
        u = m.group(2).rstrip(".,;、。！？!?")
        if u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            out.append(u)
            if cap is not None and len(out) >= cap:
                break
    return out


def _full_for_preview(url):
    try:
        from .ai_parts.imgfetch import full_for_preview
        return full_for_preview(url)
    except Exception:
        return ""


def _href_part(s):
    import base64
    return base64.urlsafe_b64encode(
        str(s or "").encode("utf-8")).decode("ascii").rstrip("=")


def name_from_url(url, alt=""):
    from urllib.parse import unquote, urlparse
    alt = (alt or "").strip()
    try:
        path = urlparse(url or "").path
    except Exception:
        path = url or ""
    base = unquote(path.rsplit("/", 1)[-1]).strip()
    base = "".join(c for c in base if c not in '\\/:*?"<>|').strip()
    if not base:
        return alt or "图片"
    return _fit_display_width(base, 28)


class _ImgTokens:

    def __init__(self):
        self.items = []

    def tokenize(self, text):

        def _sub(m):
            token = "\x01IMG%d\x01" % len(self.items)
            self.items.append((m.group(1), m.group(2)))
            return token

        def _tok(seg):
            return _IMG_MD_RE.sub(_sub, seg)

        text = text or ""
        out, last = [], 0
        for m in _CODE_SPAN_RE.finditer(text):
            out.append(_tok(text[last:m.start()]))
            out.append(m.group(0))
            last = m.end()
        out.append(_tok(text[last:]))
        return "".join(out)

    def restore(self, text):

        def _sub(m):
            alt, url = self.items[int(m.group(1))]
            return "![%s](%s)" % (alt, url)
        return _IMG_TOKEN_RE.sub(_sub, text or "")

    def substitute(self, html, images=None):
        if not self.items:
            return html

        def _sub(m):
            alt, url = self.items[int(m.group(1))]
            local = (images or {}).get(url)
            full = _full_for_preview(url)
            payload = "%s~%s" % (_href_part(local or ""), _href_part(url))
            name = name_from_url(full or url, alt)
            icon = ('<a href="img:%s">\N{FRAME WITH PICTURE} %s</a>'
                    % (payload, _esc_html(name)))
            save = ('<a href="dl:%s" style="color:#a16207; '
                    'text-decoration:none;">&nbsp;⬇&nbsp;下载</a>'
                    % payload)
            if local:
                hint = ("悬停图标预览 · 点 ⬇ 保存原图" if full
                        else "悬停图标预览 · 点 ⬇ 保存图片")
                return ('%s%s<div style="font-size:10px; color:#a16207;">'
                        '%s</div>' % (icon, save, hint))
            return ('%s%s<div style="font-size:10px; color:#b09a70;">'
                    '图片尚未缓存，点 ⬇ 下载</div>' % (icon, save))
        return _IMG_TOKEN_RE.sub(_sub, html)


def _display_width(s):
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1
               for ch in s)


def _fit_display_width(s, budget):
    if _display_width(s) <= budget:
        return s
    out, w = "", 0
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if w + cw > budget - 1:
            break
        out += ch
        w += cw
    return out + "…"


_MATH_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ϵ", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "omicron": "ο", "pi": "π", "varpi": "ϖ", "rho": "ρ",
    "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
    "upsilon": "υ", "phi": "φ", "varphi": "ϕ", "chi": "χ",
    "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
    "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ",
    "Omega": "Ω", "int": "∫", "iint": "∬", "oint": "∮",
    "sum": "∑", "prod": "∏", "infty": "∞", "partial": "∂",
    "nabla": "∇", "times": "×", "cdot": "·", "pm": "±",
    "mp": "∓", "div": "÷", "le": "≤", "leq": "≤", "ge": "≥",
    "geq": "≥", "ne": "≠", "neq": "≠", "approx": "≈",
    "equiv": "≡", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃",
    "quad": "\u00a0\u00a0", "qquad": "\u00a0\u00a0\u00a0\u00a0",
    "gcd": "gcd", "log": "log", "ln": "ln", "sin": "sin",
    "cos": "cos", "tan": "tan", "lim": "lim", "max": "max",
    "min": "min", "mod": "mod",
}


def _math_html(source):
    import re

    class InvalidMath(ValueError):
        pass

    pos = 0
    size = len(source)

    def argument(depth):
        nonlocal pos
        while pos < size and source[pos].isspace():
            pos += 1
        if pos >= size:
            raise InvalidMath()
        if source[pos] == "{":
            pos += 1
            return expression(depth + 1, True)
        return atom(depth + 1)

    def atom(depth):
        nonlocal pos
        if depth > 64 or pos >= size:
            raise InvalidMath()
        char = source[pos]
        pos += 1
        if char == "{":
            return expression(depth + 1, True)
        if char in "}_^":
            raise InvalidMath()
        if char != "\\":
            return _esc_html(char)
        match = re.match(r"[A-Za-z]+|.", source[pos:])
        if not match:
            raise InvalidMath()
        command = match.group()
        pos += len(command)
        if command in _MATH_SYMBOLS:
            return _esc_html(_MATH_SYMBOLS[command])
        if command in ("frac", "dfrac", "tfrac"):
            numerator, denominator = argument(depth), argument(depth)
            return ('<span style="font-size:0.82em; vertical-align:middle; '
                    'padding:0 2px;">%s&#8260;%s</span>') % (numerator, denominator)
        if command in ("binom", "dbinom", "tbinom"):
            top, bottom = argument(depth), argument(depth)
            return ('<span style="font-size:0.82em; vertical-align:middle; '
                    'padding:0 1px;">(%s,%s)</span>') % (top, bottom)
        if command == "sqrt":
            if pos < size and source[pos] == "[":
                end = source.find("]", pos + 1)
                if end < 0:
                    raise InvalidMath()
                index = _math_html(source[pos + 1:end])
                if index is None:
                    raise InvalidMath()
                pos = end + 1
                return '<sup>%s</sup>√(%s)' % (index, argument(depth))
            return '√(%s)' % argument(depth)
        if command in ("mathrm", "mathbf", "mathit", "mathsf", "mathtt", "text", "operatorname"):
            content = argument(depth)
            if command == "mathbf":
                return '<b>%s</b>' % content
            if command == "mathit":
                return '<i>%s</i>' % content
            return content
        if command in ("choose",):
            return "C"
        if command in ("cdots", "ldots", "dots"):
            return "…"
        if command in ("left", "right", "big", "Big", "bigg", "Bigg",
                       "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr",
                       "Biggl", "Biggr"):
            return ""
        if command in (",", ";", ":", " ", "!", "quad", "qquad"):
            return " " if command not in ("!",) else ""
        if command in ("{", "}", "$", "_", "%", "#", "&"):
            return _esc_html(command)
        if command in ("langle", "rangle", "lvert", "rvert", "vert"):
            return {"langle": "⟨", "rangle": "⟩", "lvert": "|",
                    "rvert": "|", "vert": "|"}[command]
        if command in ("boxed", "color", "textstyle", "displaystyle",
                       "scriptstyle", "scriptscriptstyle"):
            return argument(depth)
        raise InvalidMath()

    def expression(depth, grouped=False):
        nonlocal pos
        if depth > 64:
            raise InvalidMath()
        result = []
        while pos < size:
            if source[pos] == "}":
                if not grouped:
                    raise InvalidMath()
                pos += 1
                return "".join(result)
            if source[pos] in "_^":
                raise InvalidMath()
            result.append(atom(depth))
            scripts = set()
            while pos < size and source[pos] in "_^":
                script = source[pos]
                if script in scripts:
                    raise InvalidMath()
                scripts.add(script)
                pos += 1
                tag = "sub" if script == "_" else "sup"
                result.append('<%s>%s</%s>' % (tag, argument(depth), tag))
        if grouped:
            raise InvalidMath()
        return "".join(result)

    try:
        return expression(0)
    except (InvalidMath, RecursionError):
        return None


def _is_currency_span(inner):
    probe = inner.strip().lstrip("+-").rstrip("%′″°")
    return bool(probe) and all(c.isdigit() or c in ",." for c in probe)


def _md_inline(s):
    import html
    import re

    reserved = []

    def protect(value):
        token = "\x00M%dM\x00" % len(reserved)
        while token in s:
            token += "\x00"
        reserved.append((token, value))
        return token

    parts = []
    plain = []

    def flush():
        if not plain:
            return
        text = "".join(plain)
        parts.append(text)
        plain.clear()

    def escaped(index):
        count = 0
        index -= 1
        while index >= 0 and s[index] == "\\":
            count += 1
            index -= 1
        return bool(count % 2)

    i = 0
    while i < len(s):
        if s[i] == "`":
            run = len(s[i:]) - len(s[i:].lstrip("`"))
            delimiter = "`" * run
            match = re.search(r"(?<!`)" + re.escape(delimiter) + r"(?!`)",
                              s[i + run:])
            if match:
                end = i + run + match.start()
                flush()
                parts.append(protect('<code style="font-family:Menlo,Consolas,monospace; '
                                     'background-color:#f7f0dd;">%s</code>' % s[i + run:end]))
                i = end + run
                continue
        delimiter = None
        if not escaped(i):
            if s.startswith("$$", i):
                delimiter, closing = "$$", "$$"
            elif (s[i] == "$" and not (i and s[i - 1] == "$")
                  and i + 1 < len(s) and not s[i + 1].isspace()):
                delimiter, closing = "$", "$"
            elif s.startswith(r"\(", i):
                delimiter, closing = r"\(", r"\)"
            elif s.startswith(r"\[", i):
                delimiter, closing = r"\[", r"\]"
        if delimiter:
            end = i + len(delimiter)
            while end < len(s):
                if (s.startswith(closing, end) and not escaped(end)
                        and (closing != "$" or
                             (not s.startswith("$$", end)
                              and s[end - 1] != "$"
                              and not s[end - 1].isspace()
                              and not (end + 1 < len(s)
                                       and s[end + 1].isdigit())))):
                    break
                end += 1
            inner = s[i + len(delimiter):end] if end < len(s) else ""
            if (end < len(s) and end > i + len(delimiter)
                    and not (delimiter == "$" and _is_currency_span(inner))):
                rendered = _math_html(html.unescape(inner))
                if rendered is None:
                    raw = html.unescape(inner)
                    rendered = ('<code style="font-family:Menlo,Consolas,monospace; '
                                'white-space:pre-wrap; overflow-wrap:anywhere;">%s</code>'
                                % _esc_html(raw))
                flush()
                parts.append(protect(rendered))
                i = end + len(closing)
                continue
            plain.append(s[i])
            i += 1
            continue
        plain.append(s[i])
        i += 1
    flush()
    result = "".join(parts)
    result = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", result)
    result = re.sub(r"(?<![\w*])\*([^*\s][^*\n]*)\*(?![\w*])",
                    r"<i>\1</i>", result)
    result = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)",
                    lambda m: '<a href="%s">%s</a>'
                    % (m.group(2).replace('"', '&quot;'), m.group(1)), result)
    for token, value in reserved:
        result = result.replace(token, value)
    return result


def _is_table_sep(line):
    s = line.strip()
    return bool(s) and "-" in s and not (set(s) - set("|-: \t"))


def _split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _table_aligns(sep_line):
    aligns = []
    for c in _split_row(sep_line):
        left = c.startswith(":")
        right = c.endswith(":")
        if left and right:
            aligns.append("center")
        elif right:
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def _table_html(header, rows, aligns=None):
    aligns = list(aligns or [])
    while len(aligns) < len(header):
        aligns.append("left")

    def _cell(tag, content, align, head=False):
        style = ' style="font-size:12px;"'
        bg = ' bgcolor="#fdf3d9"' if head else ""
        if align in ("center", "right"):
            return ('<%s align="%s"%s%s>%s</%s>'
                    % (tag, align, bg, style, content, tag))
        return "<%s%s%s>%s</%s>" % (tag, bg, style, content, tag)

    ths = "".join(_cell("th", _md_inline(_esc_html(c)), "center", True)
                  for c in header)
    trs = ""
    for r in rows:
        cells = (list(r) + [""] * len(header))[:len(header)]
        tds = "".join(_cell("td", _md_inline(_esc_html(c)), aligns[k])
                      for k, c in enumerate(cells))
        trs += "<tr>%s</tr>" % tds
    return ('<table width="100%%" border="1" bordercolor="#f0e2b6" '
            'cellspacing="0" cellpadding="4" '
            'style="font-size:12px; margin:4px 0;">'
            '<tr>%s</tr>%s</table>' % (ths, trs))


_LIST_RE = None


def _md_html(text, code_key=None, code_sink=None, images=None):
    import re
    global _LIST_RE
    if _LIST_RE is None:
        _LIST_RE = re.compile(r"^\s*([-*+]|\d+[.、)])\s+(.*)$")

    img_tok = _ImgTokens()
    text = img_tok.tokenize(text)

    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    merged = []
    j = 0
    in_code = False
    while j < len(lines):
        stripped = lines[j].strip()
        if stripped.startswith("```"):
            in_code = not in_code
        if not in_code and stripped in ("$$", r"\[", r"\]"):
            if stripped == r"\]":
                merged.append(lines[j])
                j += 1
                continue
            closing = "$$" if stripped == "$$" else r"\]"
            end = j + 1
            while (end < len(lines) and lines[end].strip() != closing
                   and not lines[end].strip().startswith("```")):
                end += 1
            if end < len(lines) and lines[end].strip() == closing:
                merged.append(stripped + " ".join(lines[j + 1:end]) + closing)
                j = end + 1
                continue
        merged.append(lines[j])
        j += 1
    lines = merged
    out = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        if ((stripped.startswith(r"\[") and stripped.endswith(r"\]"))
                or (stripped.startswith("$$") and stripped.endswith("$$"))):
            out.append('<div style="margin:6px 0; padding:2px 6px; '
                       'line-height:normal;">%s</div>'
                       % _md_inline(_esc_html(stripped)))
            i += 1
            continue

        if stripped.startswith("```"):
            lang = stripped[3:].strip()
            code = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            code_text = "\n".join(code)
            code_text = img_tok.restore(code_text)
            copy_link = ""
            if code_sink is not None:
                idx = len(code_sink)
                code_sink.append(code_text)
                if code_key:
                    copy_link = (' &nbsp;<a href="copy:%s:%d" '
                                 'style="color:#a16207; font-size:10px; '
                                 'text-decoration:none;">复制代码</a>'
                                 % (code_key, idx))
            code_html = _esc_html(code_text).replace("\t", "&nbsp;&nbsp;&nbsp;&nbsp;")
            code_html = re.sub(r"  +",
                               lambda m: "&nbsp;" * len(m.group()), code_html)
            code_html = code_html.replace("\n", "<br>")
            out.append('<div style="font-size:10px; color:#b09a70; '
                       'margin:4px 0 0 0;">%s%s</div>'
                       '<table width="100%%" cellspacing="0" cellpadding="6" '
                       'border="1" bordercolor="#f0e2b6" bgcolor="#fdf9ec">'
                       '<tr><td style="font-family:Menlo,monospace; '
                       'font-size:12px;">%s</td></tr></table>'
                       % (_esc_html(lang or "代码"), copy_link, code_html))
            continue

        if "|" in line and i + 1 < n and _is_table_sep(lines[i + 1]):
            header = _split_row(line)
            aligns = _table_aligns(lines[i + 1])
            i += 2
            rows = []
            while i < n and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(_table_html(header, rows, aligns))
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            size = max(13, 16 - min(len(m.group(1)), 3))
            out.append('<div style="font-weight:600; font-size:%dpx; '
                       'margin:4px 0 2px 0;">%s</div>'
                       % (size, _md_inline(_esc_html(m.group(2)))))
            i += 1
            continue

        if re.match(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$", line):
            out.append("<hr>")
            i += 1
            continue

        if not stripped:
            out.append("<br>")
            i += 1
            continue

        if stripped.startswith(">"):
            qs = []
            while i < n and lines[i].strip().startswith(">"):
                qs.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append('<div style="color:#8a5a12; border-left:0; '
                       'padding-left:8px; margin:2px 0;">%s</div>'
                       % "<br>".join(_md_inline(_esc_html(q)) for q in qs if q))
            continue

        m = _LIST_RE.match(line)
        if m:
            items = []
            while i < n:
                mm = _LIST_RE.match(lines[i])
                if not mm:
                    break
                marker, content = mm.group(1), mm.group(2)
                bullet = marker if marker[0].isdigit() else "•"
                items.append("%s %s" % (bullet, _md_inline(_esc_html(content))))
                i += 1
            out.append('<div style="margin:2px 0 2px 6px;">%s</div>'
                       % "<br>".join(items))
            continue

        para = []
        while i < n:
            l2 = lines[i].strip()
            if (para and (not l2 or l2.startswith(("```", "#", ">"))
                          or _LIST_RE.match(lines[i])
                          or ("|" in lines[i] and i + 1 < n
                              and _is_table_sep(lines[i + 1])))):
                break
            para.append(_md_inline(_esc_html(lines[i].strip())))
            i += 1
        out.append("<div>%s</div>" % "<br>".join(para))

    html = "".join(out) or "<br>"
    return img_tok.substitute(html, images)

