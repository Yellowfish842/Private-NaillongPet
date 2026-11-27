"""A/B：半透明+frameless 窗口 vs 仅 frameless 窗口，谁收不到拖放？"""
import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

import objc
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QPainter, QLinearGradient, QColor, QPen, QBrush
from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QLabel)

LOG = os.path.expanduser(
    "~/Library/Application Support/NailongPet/dnd_ab2.log")


def log(msg):
    line = "[%s]%s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


class Zone(QWidget):
    def __init__(self, tag, translucent):
        super().__init__()
        self.tag = tag
        self.setAcceptDrops(True)
        if translucent:
            self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setObjectName("nailongRoot")
        else:
            self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        lay = QVBoxLayout(self)
        self.lbl = QLabel("%s%s" % (tag, "（半透明）" if translucent else "（不透明）"))
        self.lbl.setStyleSheet("border:2px dashed #b8860b; font-size:15px;"
                               "padding:30px;")
        self.lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lbl)

    def paintEvent(self, e):
        if "半透明" in self.lbl.text():
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            g = QLinearGradient(0, 0, 0, self.height())
            g.setColorAt(0.0, QColor("#fffef8"))
            g.setColorAt(1.0, QColor("#fff3cf"))
            p.setPen(QPen(QColor("#e8c96a"), 1))
            p.setBrush(QBrush(g))
            p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 12, 12)

    def dragEnterEvent(self, e):
        log("[%s] dragEnter urls=%s" % (self.tag, e.mimeData().hasUrls()))
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        log("[%s] drop! %s" % (self.tag, paths))
        self.lbl.setText("✅ %s 收到" % self.tag)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    from nailongpet.dialogue import dnd_bridge
    dnd_bridge.set_logger(log)

    wc = Zone("C/半透明", True)
    wc.resize(280, 170)
    wc.move(600, 340)        # 中心 ≈ (740, 455)
    wc.show()
    wd = Zone("D/不透明", False)
    wd.resize(280, 170)
    wd.move(940, 340)        # 中心 ≈ (1080, 455)
    wd.show()

    def after():
        for tag, w in (("C", wc), ("D", wd)):
            try:
                v = objc.objc_object(c_void_p=int(w.winId()))
                n = v.window()
                log("[%s] translucent=%s ignoresMouseEvents=%s types=%d"
                    % (tag, w.testAttribute(Qt.WA_TranslucentBackground),
                       bool(n.ignoresMouseEvents()),
                       len(v.registeredDraggedTypes())))
            except Exception as exc:
                log("[%s] 检查失败 %s" % (tag, exc))

    QTimer.singleShot(600, after)
    QTimer.singleShot(25000, app.quit)
    app.exec_()


if __name__ == "__main__":
    main()
