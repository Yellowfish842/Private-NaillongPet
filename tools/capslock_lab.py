"""CapsLock 观察实验室：纯只读测量「你的机器上系统切换到底怎么了」。

不做任何输入源写入（默认零干预），只测量：
  · 每次 CapsLock 按下/松开的时长（held）
  · 按下瞬间的输入源 vs 松开后 300ms/900ms 的输入源
  · 大定位有没有被这次按键拨动
按完直接看结论表（绿=系统自己切了，红=没切）。数据同时落盘：
  ~/Library/Application Support/NailongPet/capslock_lab.jsonl

用法（双击 CapsLock实验室.command）：
  默认            纯观察（测系统 gate 裸行为）
  --with-nailong  同时装奶龙调和内核（第二阶段对照用）
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MODULE = os.path.join(ROOT, "nailongpet", "dialogue", "capslock_fallback.py")
DATA = os.path.expanduser(
    "~/Library/Application Support/NailongPet/capslock_lab.jsonl")

WITH_NAILONG = "--with-nailong" in sys.argv


def load_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("capslock_mod", MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    cf = load_module()
    from PyQt5.QtCore import Qt, QTimer, QEvent, QObject
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QLabel,
                                 QLineEdit, QPlainTextEdit, QHBoxLayout,
                                 QPushButton)

    app = QApplication(sys.argv)
    if WITH_NAILONG:
        cf.install_fallback(app)

    win = QWidget()
    win.setWindowTitle("CapsLock 实验室——纯观察（零干预）" if not WITH_NAILONG
                       else "CapsLock 实验室——含奶龙内核")
    win.resize(640, 560)
    lay = QVBoxLayout(win)
    lay.setSpacing(10)

    tip = QLabel("① 点一下下面的输入框\n"
                 "② 按平时打字节奏按 CapsLock 10 次（大约每秒 1 次）\n"
                 "③ 看明细：绿=这次系统自己完成了切换，红=没切换")
    tip.setStyleSheet("font-size:14px; color:#555;")
    lay.addWidget(tip)

    src_label = QLabel("…")
    f1 = QFont()
    f1.setPointSize(26)
    f1.setBold(True)
    src_label.setFont(f1)
    src_label.setAlignment(Qt.AlignCenter)
    lay.addWidget(src_label)

    caps_label = QLabel("")
    caps_label.setAlignment(Qt.AlignCenter)
    lay.addWidget(caps_label)

    edit = QLineEdit()
    edit.setPlaceholderText("点这里，然后开始按 CapsLock……")
    edit.setStyleSheet("font-size:18px; padding:8px;")
    lay.addWidget(edit)

    row = QHBoxLayout()
    btn = QPushButton("重新开始一轮")
    tally = QLabel("按下 0 次")
    tally.setStyleSheet("font-size:14px;")
    row.addWidget(btn)
    row.addWidget(tally)
    row.addStretch()
    lay.addLayout(row)

    table = QPlainTextEdit()
    table.setReadOnly(True)
    table.setStyleSheet("font-family:Menlo; font-size:12px;")
    lay.addWidget(table)

    S = {"rows": [], "slots": [], "last_press_evt": 0.0,
         "last_rel_evt": 0.0, "seq": 0}

    def src_name(sid):
        if sid == cf._PINYIN_ID:
            return "拼音"
        if sid == cf._ABC_ID:
            return "ABC"
        return sid or "?"

    def refresh_tally():
        ok = len([r for r in S["rows"] if "切换✓" in r])
        miss = len(S["rows"]) - ok
        avg = lambda xs: (sum(xs) / len(xs)) if xs else 0
        ok_h = [r["held"] for r in S["rows"] if r["switched"]]
        miss_h = [r["held"] for r in S["rows"] if not r["switched"]]
        tally.setText(
            "按下 %d 次｜系统切换 %d｜未切换 %d\n"
            "切换的按键平均 %.0fms｜未切换的按键平均 %.0fms"
            % (len(S["rows"]), ok, miss, avg(ok_h), avg(miss_h)))

    def finish(slot, switched, delay_ms):
        if slot["done"]:
            return
        slot["done"] = True
        idx = len(S["rows"]) + 1
        held = slot["held"] * 1000
        if switched:
            line = ("#%d 切换✓  held %.0fms  %s→%s  caps %s→%s"
                    % (idx, held, src_name(slot["src"]),
                       src_name(slot["src_after"]),
                       slot["caps"], slot["caps_after"]))
            color = "#1e8449"
        else:
            line = ("#%d 未切换✗ held %.0fms  保持%s  caps %s→%s"
                    % (idx, held, src_name(slot["src"]),
                       slot["caps"], slot["caps_after"]))
            color = "#c0392b"
        table.appendHtml('<span style="color:%s;">%s</span>' % (color, line))
        S["rows"].append({"held": held, "switched": switched})
        refresh_tally()
        try:
            with open(DATA, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "ts": time.strftime("%m-%d %H:%M:%S"),
                    "mode": "nailong" if WITH_NAILONG else "bare",
                    "held_ms": round(held),
                    "verdict_delay_ms": delay_ms,
                    "src_before": slot["src"],
                    "src_after": slot["src_after"],
                    "caps_before": slot["caps"],
                    "caps_after": slot["caps_after"],
                    "switched": switched}, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def check_slot(slot, delay_ms):
        if slot["done"]:
            return
        slot["src_after"] = cf.current_source_id()
        slot["caps_after"] = cf._caps_is_on()
        if slot["src_after"] != slot["src"]:
            finish(slot, True, delay_ms)      # 系统切了（可能晚到）
        elif delay_ms >= 900:
            finish(slot, False, delay_ms)     # 900ms 还没切 = 未切换

    class Spy(QObject):
        def eventFilter(self, obj, event):
            if event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and \
                    event.key() == Qt.Key_CapsLock:
                now = time.monotonic()
                if event.isAutoRepeat():
                    return False
                if event.type() == QEvent.KeyPress:
                    if now - S["last_press_evt"] < 0.12:
                        return False
                    S["last_press_evt"] = now
                    slot = {"press_at": now, "rel_at": None,
                            "src": cf.current_source_id(),
                            "caps": cf._caps_is_on(),
                            "src_after": None, "caps_after": None,
                            "held": 0.0, "done": False}
                    S["slots"].append(slot)
                    S["slots"] = S["slots"][-4:]
                else:
                    if now - S["last_rel_evt"] < 0.12:
                        return False
                    S["last_rel_evt"] = now
                    open_slots = [s for s in S["slots"] if s["rel_at"] is None]
                    if not open_slots:
                        return False
                    slot = open_slots[0]
                    slot["rel_at"] = now
                    slot["held"] = now - slot["press_at"]
                    QTimer.singleShot(300, lambda: check_slot(slot, 300))
                    QTimer.singleShot(900, lambda: check_slot(slot, 900))
            return False

    spy = Spy(app)
    app.installEventFilter(spy)
    app._lab_spy = spy

    def refresh():
        name = src_name(cf.current_source_id())
        src_label.setText("当前输入源：" + name)
        src_label.setStyleSheet(
            "color:%s;" % ("#c0392b" if name == "ABC" else "#1e8449"))
        on = cf._caps_is_on()
        caps_label.setText("大写锁定：" + ("开 ⚠️" if on else "关"))
        caps_label.setStyleSheet(
            "color:%s;" % ("#c0392b" if on else "#777"))

    timer = QTimer(win)
    timer.timeout.connect(refresh)
    timer.start(120)
    refresh()

    def reset():
        S.update(rows=[], slots=[], last_press_evt=0.0, last_rel_evt=0.0)
        table.clear()
        tally.setText("按下 0 次")

    btn.clicked.connect(reset)

    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
