"""AI 对话模块（奶龙的智能大脑 + 聊天窗口）。

desktop 层只通过本包的两个入口使用：

    from nailongpet.dialogue import BrainDialog, ChatWindow

其他内部模块（ai_config / ai_client / ui_kit）不要直接 import。
"""
from .login_dialog import BrainDialog
from .chat_window import ChatWindow

__all__ = ["BrainDialog", "ChatWindow"]
