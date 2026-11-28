"""支持 `python -m nailongpet.dialogue`（直接打开聊天窗口）。"""
import os
import sys

# QtWebEngine 在部分 macOS 沙盒环境中无法启动 Chromium 沙盒。
# 桌面应用使用 Qt 官方提供的禁用沙盒模式运行，避免聊天窗口白屏。
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtWidgets import QApplication

from . import petlog
from .chat_window import ChatWindow


def main():
    # 证据管道：聊天窗单独调试时，异常同样自动落 logs/nailongpet.log
    petlog.setup_logging()

    app = QApplication(sys.argv)
    win = ChatWindow()
    win.show_chat()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
