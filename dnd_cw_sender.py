"""单次合成拖拽 → 真 ChatWindow（900,470）。已验证模式。"""
import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

import Quartz
from PyQt5.QtCore import Qt, QMimeData, QUrl, QTimer
from PyQt5.QtGui import QDrag
from PyQt5.QtWidgets import QApplication, QWidget, QVBoxLayout, QPushButton

LOG = os.path.expanduser(
    "~/Library/Application Support/NailongPet/dnd_chatwin.log")


def log(msg):
    line = "[%s][sender] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


class Sender(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addWidget(QPushButton("发起"))
        self._fired = False

    def mousePressEvent(self, e):
        if self._fired:
            return
        self._fired = True
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile("/tmp/real_file_test.txt")])
        d = QDrag(self)
        d.setMimeData(md)
        log("QDrag 启动 → (900,470)")
        r = d.exec(Qt.CopyAction)
        log("QDrag.exec 返回 %s" % r)


def synth(fx, fy, tx, ty):
    def post(etype, x, y):
        ev = Quartz.CGEventCreateMouseEvent(
            None, etype, Quartz.CGPointMake(x, y),
            Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    post(Quartz.kCGEventLeftMouseDown, fx, fy)
    time.sleep(0.35)
    for i in range(1, 21):
        post(Quartz.kCGEventLeftMouseDragged,
             fx + (tx - fx) * i / 20, fy + (ty - fy) * i / 20)
        time.sleep(0.03)
    time.sleep(0.35)
    post(Quartz.kCGEventLeftMouseUp, tx, ty)


app = QApplication(sys.argv)
w = Sender()
w.resize(240, 120)
w.move(320, 400)
w.show()


def go():
    time.sleep(1.0)
    synth(440, 470, 440, 470)
    time.sleep(1.0)
    log("正式拖拽")
    import threading
    threading.Thread(
        target=lambda: (post(Quartz.kCGEventLeftMouseDown, 440, 470),
                        time.sleep(2.5)), daemon=True).start()
    QTimer.singleShot(300, lambda: w.mousePressEvent(None))
    QTimer.singleShot(700, lambda: threading.Thread(
        target=synth, args=(440, 470, 900, 470), daemon=True).start())


QTimer.singleShot(300, go)
QTimer.singleShot(10000, app.quit)
app.exec_()
