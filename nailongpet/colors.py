"""聊天窗口和头像绘制共用的配色。"""
from __future__ import annotations

PALETTE = {
    "ink": "#4a3b22",
    "title": "#8a5a12",
    "hint": "#b08d4f",
    "gold": "#f7c948",
    "icon": "#c8860d",
    "accent": "#e8862e",
    "link": "#a16207",
    "chip_bg": "#fdf6e3",
    "bubble_ai_bg": "#ffffff",
    "bubble_ai_edge": "#f0e2b6",
    "bubble_me_bg": "#fff3c9",
    "bubble_me_edge": "#f2d78f",
    "bubble_err_bg": "#fdecec",
    "soft_bg": "#fff7e0",
    "muted": "#8a97b0",
}

# 常用别名：老代码按名字取色时用这些，值仍以 PALETTE 为准。
TITLE = PALETTE["title"]
LINK = PALETTE["link"]
WHITE = "#ffffff"
BUBBLE_AI_EDGE = PALETTE["bubble_ai_edge"]
MUTED = PALETTE["muted"]
