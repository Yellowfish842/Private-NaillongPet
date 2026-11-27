"""跨进程拖拽自测：进程 A 合成拖拽 → 投到进程 B 的接收窗口。

完全复刻 Finder→应用 场景：发起方与接收方是两个独立进程，
mime 走真实系统 pasteboard。
"""
import os
import sys
import threading
import time

os.environ.pop("QT_QPA_PLATFORM", None)
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

mode = sys.argv[1] if len(sys.argv) > 1 else "receiver"

from PyQt5.QtCore import Qt, QMimeData, QUrl, QTimer
from PyQt5.QtGui import QDrag
from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QLabel,
                             QPushButton)

LOG = os.path.expanduser(
    "~/Library/Application Support/NailongPet/dnd_cross.log")


def log(msg):
    line = "[%s][%s] %s" % (time.strftime("%H:%M:%S"), mode, msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class Receiver(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("接收窗 (进程B)")
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        self.lbl = QLabel("接收区（跨进程拖文件到这里）")
        self.lbl.setStyleSheet("border:2px dashed #e0b53f; font-size:14px;")
        self.lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lbl)

    def dragEnterEvent(self, e):
        md = e.mimeData()
        log("dragEnter urls=%s formats=%s"
            % (md.hasUrls(), md.formats()[:6]))
        if md.hasUrls():
            e.acceptProposedAction()
            self.lbl.setText("🫳 松手！")
        else:
            e.ignore()
            self.lbl.setText("❌ enter 但无 urls:\n%s" % md.formats()[:6])

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        log("drop! paths=%s" % paths)
        self.lbl.setText("✅ 收到 %d 个" % len(paths))


class Sender(QWidget):
    """拖出发起窗（进程A）。自动启动：2s 后合成鼠标按下→拖到 (820, 420)。"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("发起窗 (进程A)")
        lay = QVBoxLayout(self)
        self.btn = QPushButton("文件拖出（自动）")
        lay.addWidget(self.btn)

    def mousePressEvent(self, e):
        log("press → QDrag 启动")
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile("/tmp/cross_test.txt")])
        drag = QDrag(self)
        drag.setMimeData(md)
        r = drag.exec(Qt.CopyAction)
        log("QDrag.exec 返回 %s（DropAction 0=未投放）" % r)


def synth_drag(fx, fy, tx, ty):
    def post(etype, x, y):
        ev = Quartz.CGEventCreateMouseEvent(
            None, etype, Quartz.CGPointMake(x, y),
            Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    time.sleep(2.0)
    log("MouseDown @(%d,%d)" % (fx, fy))
    post(Quartz.kCGEventLeftMouseDown, fx, fy)
    time.sleep(0.4)
    for i in range(1, 21):
        post(Quartz.kCGEventLeftMouseDragged,
             fx + (tx - fx) * i / 20, fy + (ty - fy) * i / 20)
        time.sleep(0.04)
    time.sleep(0.4)
    log("MouseUp @(%d,%d)" % (tx, ty))
    post(Quartz.kCGEventLeftMouseUp, tx, ty)


if mode == "receiver":
    import Quartz  # noqa: F401
    app = QApplication(sys.argv)
    w = Receiver()
    w.resize(320, 200)
    w.move(660, 320)          # 固定位置：接收区中心≈(820, 420)
    w.show()
    QTimer.singleShot(25000, app.quit)
    app.exec_()
else:
    import Quartz
    app = QApplication(sys.argv)
    w = Sender()
    w.resize(260, 140)
    w.move(320, 360)          # 发起按钮中心≈(450, 430)
    w.show()

    def go():
        threading.Thread(
            target=synth_drag, args=(450, 430, 820, 420),
            daemon=True).start()

    QTimer.singleShot(300, go)
    QTimer.singleShot(12000, app.quit)
    app.exec_()
