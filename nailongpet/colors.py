"""全项目唯一的暖色色表。

UI 皮肤、面板 QSS、气泡 HTML 都从这里取色；不要在别的文件里重抄十六进制。
"""
from __future__ import annotations

PALETTE = {
    "paper": "#fffef8",
    "paper2": "#fff3cf",
    "border": "#e8c96a",
    "ink": "#4a3b22",
    "title": "#8a5a12",
    "hint": "#b08d4f",
    "gold": "#f7c948",
    "gold_hi": "#ffe08a",
    "gold_deep": "#e0b53f",
    "gold_fill": "#ffe9a8",
    "icon": "#c8860d",
    "card": "#ffffff",
    "accent": "#e8862e",
    "link": "#a16207",
    "chip_bg": "#fdf6e3",
    "bubble_ai_bg": "#ffffff",
    "bubble_ai_edge": "#f0e2b6",
    "bubble_me_bg": "#fff3c9",
    "bubble_me_edge": "#f2d78f",
    "bubble_err_bg": "#fdecec",
    "soft_bg": "#fff7e0",
    "muted": "#a8946a",
    "muted_minimal": "#8a97b0",
}

# 常用别名：老代码按名字取色时用这些，值仍以 PALETTE 为准。
INK = PALETTE["ink"]
TITLE = PALETTE["title"]
HINT = PALETTE["hint"]
BORDER = PALETTE["border"]
PAPER = PALETTE["paper"]
PAPER_2 = PALETTE["paper2"]
GOLD = PALETTE["gold"]
GOLD_HI = PALETTE["gold_hi"]
GOLD_DEEP = PALETTE["gold_deep"]
GOLD_FILL = PALETTE["gold_fill"]
ICON = PALETTE["icon"]
ACCENT = PALETTE["accent"]
LINK = PALETTE["link"]
WHITE = PALETTE["card"]
CHIP_LINK = PALETTE["title"]
CHIP_BG = PALETTE["chip_bg"]
BUBBLE_AI_BG = PALETTE["bubble_ai_bg"]
BUBBLE_AI_EDGE = PALETTE["bubble_ai_edge"]
BUBBLE_ME_BG = PALETTE["bubble_me_bg"]
BUBBLE_ME_EDGE = PALETTE["bubble_me_edge"]
BUBBLE_ERR_BG = PALETTE["bubble_err_bg"]
SOFT_BG = PALETTE["soft_bg"]
MUTED_CLASSIC = PALETTE["muted"]
MUTED_MINIMAL = PALETTE["muted_minimal"]
