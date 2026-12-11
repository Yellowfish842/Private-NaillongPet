PAPER = "#fffef8"
PAPER_2 = "#fff3cf"
EDGE = "#e8c96a"
INK = "#4a3b22"
INK_TITLE = "#8a5a12"
HINT = "#b08d4f"
GOLD = "#f7c948"
GOLD_HI = "#ffe08a"
GOLD_DEEP = "#e0b53f"
GOLD_FILL = "#ffe9a8"
ACCENT = "#e8862e"
LINK_GOLD = "#a16207"
ICON_GOLD = "#c8860d"
CHIP_LINK = "#8a5a12"
CHIP_BG = "#fdf6e3"
BUBBLE_AI_BG = "#ffffff"
BUBBLE_AI_EDGE = "#f0e2b6"
BUBBLE_ME_BG = "#fff3c9"
BUBBLE_ME_EDGE = "#f2d78f"
BUBBLE_ERR_BG = "#fdecec"
SOFT_BG = "#fff7e0"

MUTED_CLASSIC = "#a8946a"


def classic_bubble_body(role, inner, error=False, pending=False,
                        color="#4a3b22"):
    if role == "assistant" and not error and not pending:
        return ('<table width="100%%" cellspacing="0" cellpadding="8" '
                'border="1" bordercolor="%s" bgcolor="%s">'
                '<tr><td>%s</td></tr></table>'
                % (BUBBLE_AI_EDGE, BUBBLE_AI_BG, inner))
    if role == "user" and not error:
        return ('<table align="right" width="72%%" cellspacing="0" '
                'cellpadding="8" border="1" bordercolor="%s" '
                'bgcolor="%s"><tr><td><span style="color:%s;">'
                '%s</span></td></tr></table>'
                % (BUBBLE_ME_EDGE, BUBBLE_ME_BG, color, inner))
    bg = BUBBLE_ERR_BG if error else SOFT_BG
    return '<span style="background-color:%s; color:%s;">%s</span>' % (
        bg, color, inner)
