"""与界面无关的小工具：粗略令牌估算。"""


def estimate_tokens(text):
    """按中日韩字符 0.6、其他字符 0.25 粗估 token 数。"""
    text = text or ""
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - zh
    return max(1, int(zh * 0.6 + other * 0.25))
