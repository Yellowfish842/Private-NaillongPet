"""真 ChatWindow + 原生桥端到端验证（接收端）。"""
import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
sys.path.insert(0, "/Users/wangjiazhiqiye/Desktop/Private-NaillongPet")

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

LOG = os.path.expanduser(
    "~/Library/Application Support/NailongPet/dnd_chatwin.log")


def log(msg):
    line = "[%s][chatwin] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)

from nailongpet.dialogue import chat_window as cw
from nailongpet.dialogue import ai_config
from pathlib import Path
import tempfile

tmp = Path(tempfile.mkdtemp())
cw._HISTORY_PATH = tmp / "h.json"
cw._SESSIONS_PATH = tmp / "s.json"
cw._SESSIONS_DIR = tmp / "arch"
ai_config.load_config = lambda: {"remember": True, "persona_prompt": "",
                                 "history_limit": 20, "api_key": "sk-t"}

win = cw.ChatWindow()
win.move(600, 340)
win.show()

added = []
orig_add = win._add_attachments


def add(paths):
    log("附件收到: %s" % paths)
    added.extend(paths)


win._add_attachments = add
log("ChatWindow 就绪 @ (600,340)（showEvent 已装原生桥）")
QTimer.singleShot(30000, app.quit)
app.exec_()
