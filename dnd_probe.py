"""拖放 A/B 探针：普通窗口 vs 无边框窗口（聊天窗同款），定位 macOS 拖放失效层。

用法：双击运行或 `python3 dnd_probe.py`。从 Finder 拖一个文件分别放到
两个窗口里，窗口会显示 ✅/❌ 结果并写入
~/Library/Application Support/NailongPet/dnd_probe.log
"""
import os
import sys
import time

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QLabel, QPlainTextEdit)

LOG = os.path.expanduser(
    "~/Library/Application Support/NailongPet/dnd_probe.log")


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class DropArea(QWidget):
    def __init__(self, tag, hint):
        super().__init__()
        self.tag = tag
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        self.lbl = QLabel(hint + "\n\n⬇️ 把文件拖到我身上松手")
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("font-size:14px; padding:20px;")
        lay.addWidget(self.lbl)
        self.box = QPlainTextEdit()
        self.box.setReadOnly(True)
        lay.addWidget(self.box)
        self.box.setAcceptDrops(False)
        self.box.viewport().setAcceptDrops(False)

    def dragEnterEvent(self, e):
        md = e.mimeData()
        log("%s dragEnter urls=%s formats=%s"
            % (self.tag, md.hasUrls(), md.formats()[:5]))
        if md.hasUrls():
            e.acceptProposedAction()
            self.lbl.setText("🫳 松手！")
        else:
            e.ignore()
            self.lbl.setText("❌ 没有识别到文件 URL")

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self.lbl.setText("拖走过了，再试一次")

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        ok = bool(paths)
        log("%s drop=%s" % (self.tag, paths))
        self.box.appendPlainText("✅ 收到 %d 个: %s"
                                 % (len(paths), paths[:2]) if ok else
                                 "❌ drop 但拿不到本地路径")
        self.lbl.setText("✅ 成功收到 %d 个文件" % len(paths) if ok
                         else "❌ drop 没有本地路径")


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    log("===== 探针启动 Qt%s / macOS %s ====="
        % (Qt.QT_VERSION_STR if hasattr(Qt, "QT_VERSION_STR") else "?",
           __import__("platform").mac_ver()[0]))

    # A：普通窗口
    wa = QMainWindow()
    wa.setWindowTitle("A 普通窗口")
    wa.setCentralWidget(DropArea("A/普通", "A：普通窗口"))
    wa.resize(320, 260)
    wa.show()
    wa.move(100, 200)

    # B：聊天窗同款（Dialog + FramelessWindowHint）
    wb = QWidget()
    wb.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
    wb.setWindowTitle("B 无边框")
    lay = QVBoxLayout(wb)
    lay.addWidget(QLabel("B：无边框窗口（与聊天窗同款）"))
    lay.addWidget(DropArea("B/无边框", "B：无边框窗口"))
    wb.resize(320, 260)
    wb.show()
    wb.move(460, 200)

    QTimer.singleShot(180000, app.quit)   # 3 分钟自动退出
    app.exec_()
    log("===== 探针退出 =====")


if __name__ == "__main__":
    main()
