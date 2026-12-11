"""离屏界面检查：给主要窗口截图，并列出会被裁切的文字控件。

用法（无显示器也能跑）：
    QT_QPA_PLATFORM=offscreen python tools/ui_check.py [输出目录]

默认输出到系统临时目录，不往仓库里塞图片。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PyQt5.QtWidgets import (  # noqa: E402
    QApplication, QLabel, QPushButton, QComboBox, QScrollArea, QWidget,
)

from nailongpet import app as appmod  # noqa: E402
from nailongpet.dialogue import ai_config  # noqa: E402
from nailongpet.dialogue.chat_window import ChatWindow  # noqa: E402
from nailongpet.dialogue.login_dialog import BrainDialog  # noqa: E402
from nailongpet.dialogue.settings_dialog import SettingsDialog  # noqa: E402
from nailongpet.NailongPet_Materials.materials.panel import MaterialsPanel  # noqa: E402
from nailongpet.NailongPet_Materials.materials.service import MaterialsService  # noqa: E402
from nailongpet.NailongPet_Timetable.timetable.panel import TimetablePanel  # noqa: E402
from nailongpet.NailongPet_Timetable.timetable.service import TimetableService  # noqa: E402

app = QApplication([])
appmod._apply_readable_theme(app)


def clipped(w: QWidget) -> str:
    """文字宽度超过可用宽度时返回文字，否则返回空串。"""
    if isinstance(w, QComboBox):
        text = w.currentText()
    elif isinstance(w, (QLabel, QPushButton)):
        text = w.text()
    else:
        return ""
    if not text or getattr(w, "wordWrap", lambda: False)():
        return ""
    show = w.contentsRect()
    if w.fontMetrics().horizontalAdvance(text) <= show.width():
        return ""
    return text[:24]


def audit(root: QWidget, name: str, out: Path) -> int:
    root.show()
    app.processEvents()
    root.grab().save(str(out / (name + ".png")))
    bad = 0
    for area in root.findChildren(QScrollArea):
        if not area.isVisible():
            continue
        over = area.horizontalScrollBar().maximum()
        if over > 0:
            print("  [横向溢出] %-12s %d px" % (name, over))
            bad += 1
    for w in root.findChildren(QWidget):
        if not w.isVisible() or w.width() <= 0:
            continue
        text = clipped(w)
        if text:
            print("  [裁切] %-12s %-10s %r" % (name, type(w).__name__, text))
            bad += 1
    print("%-12s %dx%d 截图已存，裁切 %d 处" % (name, root.width(), root.height(), bad))
    root.hide()
    return bad


def main(argv):
    out = Path(argv[1]) if len(argv) > 1 else Path(tempfile.gettempdir()) / "nailongpet-ui"
    out.mkdir(parents=True, exist_ok=True)
    total = 0

    cfg = ai_config.load_config()
    for theme in ("minimal", "classic"):
        ai_config.save_config({**cfg, "chat_theme": theme})
        win = ChatWindow()
        win.resize(1100, 760)
        total += audit(win, "chat_" + theme, out)
        win.close()
        for cls, tag in ((BrainDialog, "brain"), (SettingsDialog, "settings")):
            dlg = cls()
            total += audit(dlg, "%s_%s" % (tag, theme), out)
            dlg.close()
    ai_config.save_config({**cfg, "chat_theme": cfg.get("chat_theme", "classic")})

    materials = MaterialsPanel(MaterialsService(out / "materials.db"))
    materials.resize(980, 680)
    total += audit(materials, "materials", out)
    materials.close()

    timetable = TimetablePanel(TimetableService(data_dir=out / "timetable"))
    timetable.resize(980, 640)
    total += audit(timetable, "timetable", out)
    timetable.close()
    print("合计裁切 %d 处；截图目录：%s" % (total, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
