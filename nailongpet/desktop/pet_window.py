import json
import time
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QPoint, QRect, pyqtSignal
from PyQt5.QtGui import QPainter, QPixmap
from PyQt5.QtWidgets import QWidget, QMenu, QAction, QApplication

from .bubble import BubbleWindow
from ..dialogue import BrainDialog, ai_config

PET_SIZE = 180
FPS = 30
AUTO_SLEEP_SECONDS = 90.0
ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "nailong"
APPEARANCE_DIRS = {
    "classic": ASSET_DIR,
    "loli": ASSET_DIR.parent / "nailong_loli",
}
SHEET_NAMES = ("idle", "walk", "greet", "eat", "cheer", "dance",
               "sleep", "sleep_loop", "wake", "shy")

ACTION_LABELS = {
    "classic": {
        "greet": "打招呼", "eat": "吃东西", "cheer": "欢呼",
        "walk": "走两步", "dance": "摇摆", "sleep": "睡觉",
        "shy": "害羞",
    },
    "loli": {
        "greet": "哼，看你一眼", "eat": "才不是馋了", "cheer": "勉强高兴一下",
        "walk": "散、散步而已", "dance": "别、别盯着看", "sleep": "才不困呢",
        "shy": "哼，不许笑",
    },
}

ACTION_BUBBLES = {
    "classic": {
        "greet": ("你好呀～", 1400),
        "eat": ("好吃！", 1400),
        "cheer": ("耶！", 1200),
        "walk": ("走两步～", 1200),
        "dance": ("跟着节拍摇一摇～", 1400),
        "sleep": ("呼…呼…", 2200),
        "wake": ("醒啦醒啦～", 1400),
        "shy": ("嘿嘿…别一直看啦", 1800),
        "switch": ("经典奶龙来啦～", 1600),
        "hello": ("嗨！右键我 →「对话」设置奶龙大脑就能聊天啦", 4000),
        "chat": ("奶龙竖起了耳朵，说吧说吧～", 1800),
        "no_login": ("还没接入智能助手，打开设置…", 1500),
        "no_login_loli": ("还没接入智能助手，打开设置…", 1500),
    },
    "loli": {
        "greet": ("哼，你好…才、才不是特意等你呢", 1600),
        "eat": ("才、才不是馋了！只是刚好想吃…", 1600),
        "cheer": ("勉、勉强高兴一下啦！", 1400),
        "walk": ("散、散步而已，别跟过来…", 1400),
        "dance": ("别、别盯着看啦！", 1500),
        "sleep": ("才不困呢…呼…", 2200),
        "wake": ("醒、醒了啦…别催", 1500),
        "shy": ("哼，不许笑！", 1800),
        "switch": ("哼，换、换了个蝴蝶结而已…", 1800),
        "hello": ("哼，右键我…才、才不是想让你来设置呢", 4000),
        "chat": ("有、有话快说啦…", 1800),
        "no_login": ("还没接入智能助手…笨蛋，打开设置啦", 1600),
        "no_login_loli": ("还没接入智能助手…笨蛋，打开设置啦", 1600),
    },
}


def _persona_text(persona_id, key, default=""):
    table = ACTION_BUBBLES.get(persona_id) or ACTION_BUBBLES["classic"]
    return table.get(key, ACTION_BUBBLES["classic"].get(key, default))


class PetWindow(QWidget):
    sig_open_schedule = pyqtSignal()
    sig_open_assignments = pyqtSignal()
    sig_open_materials = pyqtSignal()
    sig_open_chat = pyqtSignal()
    sig_open_details = pyqtSignal()
    sig_bubble_link = pyqtSignal(object)
    sig_quit = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(PET_SIZE, PET_SIZE)

        self._drag_offset = None
        self._press_pos = None
        self._drag_moved = False
        self._last_active = time.monotonic()
        self._sheets = {}
        self._persona_id = ai_config.DEFAULT_PERSONA_ID
        self._state = "idle"
        self._state_t = 0.0
        self._state_oneshot = False
        self._state_end = 0.0
        self._state_next = "idle"
        self._walk_left = 0.0
        self._walk_dir = 1
        self._load_sheets(self._persona_id)

        self.bubble = BubbleWindow()
        self.bubble.line_clicked.connect(self.sig_bubble_link)
        self.menu_handler = None
        self._chat_window = None

        self.apply_persona(self._startup_persona_id(), announce=False)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(int(1000 / FPS))

        text, msec = _persona_text(self._persona_id, "hello")
        QTimer.singleShot(400, lambda: self.show_bubble(text, msec))

    def _startup_persona_id(self):
        cfg = ai_config.load_config()
        pid = ai_config.persona_id_for(
            cfg.get("persona_id"), cfg.get("persona_prompt"))
        try:
            from ..dialogue.chat_parts.common import _sessions_load
            data = _sessions_load()
            sessions = data.get("sessions") or []
            active = next((s for s in sessions
                           if s.get("id") == data.get("active_id")), None)
            if active is None and sessions:
                active = max(sessions, key=lambda s: s.get("updated") or 0)
            if active:
                brain = active.get("brain") or {}
                pid = ai_config.persona_id_for(
                    brain.get("persona_id") or pid,
                    brain.get("persona_prompt") or cfg.get("persona_prompt"))
        except Exception:
            pass
        return pid

    def _load_sheets(self, persona_id):
        pid = ai_config.persona_id_for(persona_id)
        folder = APPEARANCE_DIRS.get(pid, ASSET_DIR)
        sheets = {}
        for name in SHEET_NAMES:
            for base in (folder, ASSET_DIR):
                try:
                    meta = json.loads(
                        (base / f"{name}_sheet.json").read_text(encoding="utf-8"))
                    sheet = QPixmap(str(base / f"{name}_sheet.png"))
                    if not sheet.isNull() and int(meta.get("frames", 0)) > 0:
                        sheets[name] = (sheet, meta)
                        break
                except (OSError, ValueError, TypeError):
                    continue
        if sheets:
            self._sheets = sheets
            self._persona_id = pid
        return bool(sheets)

    def apply_persona(self, persona_id, announce=False):
        pid = ai_config.persona_id_for(persona_id)
        if pid == self._persona_id:
            return
        if not self._load_sheets(pid):
            return
        self._state = "idle"
        self._state_t = 0.0
        self._state_oneshot = False
        self._state_next = "idle"
        self._mark_active()
        if announce:
            if pid == "loli":
                self.set_state("shy", one_shot=True)
            else:
                self.set_state("greet", one_shot=True)
            text, msec = _persona_text(pid, "switch")
            self.show_bubble(text, msec)
        self.update()

    def _mark_active(self):
        self._last_active = time.monotonic()

    def show_bubble(self, text, msec=3000):
        self._mark_active()
        self.bubble.show_text(text, msec)
        self.bubble.follow(self.frameGeometry())

    def show_bubble_lines(self, header, items, msec=12000):
        self._mark_active()
        self.bubble.show_lines(header, items, msec)
        self.bubble.follow(self.frameGeometry())

    def open_menu(self):
        self._mark_active()
        menu = QMenu(self)
        acts = [
            ("课表", self.sig_open_schedule),
            ("作业", self.sig_open_assignments),
            ("资料", self.sig_open_materials),
            ("对话", self.sig_open_chat),
            ("查看详情", self.sig_open_details),
        ]
        for text, sig in acts:
            act = QAction(text, menu)
            act.triggered.connect(lambda _c=False, s=sig, t=text: self._on_menu(t, s))
            menu.addAction(act)
        menu.addSeparator()
        labels = ACTION_LABELS.get(self._persona_id, ACTION_LABELS["classic"])
        animate = [
            (labels["greet"], self.greet),
            (labels["eat"], self.eat),
            (labels["cheer"], self.cheer),
            (labels["walk"], self.walk),
            (labels["dance"], self.dance),
            (labels["sleep"], self.sleep),
            (labels["shy"], self.shy)
        ]
        for text, func in animate:
            act = QAction(text, menu)
            act.triggered.connect(lambda _c=False, f=func: f())
            menu.addAction(act)
        menu.addSeparator()
        act = QAction("退出", menu)
        act.triggered.connect(self.quit_app)
        menu.addAction(act)
        menu.exec_(self.mapToGlobal(QPoint(PET_SIZE // 2, 0)))

    def quit_app(self):
        self.sig_quit.emit()
        if self._chat_window is not None:
            self._chat_window.close()
        self.bubble.close()
        self.close()

    def _screen_bounds(self):
        screen = QApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QApplication.primaryScreen()
        return screen.availableGeometry() if screen else None

    def _move_clamped(self, x, y):
        bounds = self._screen_bounds()
        if bounds is None:
            self.move(x, y)
            return
        max_x = bounds.right() - self.width() + 1
        max_y = bounds.bottom() - self.height() + 1
        self.move(
            max(bounds.left(), min(int(x), max_x)),
            max(bounds.top(), min(int(y), max_y)),
        )

    def set_state(self, name, one_shot=False, seconds=None, next_state="idle"):
        if name not in self._sheets:
            name = "idle"
        if name not in self._sheets:
            return
        self._state = name
        self._state_t = 0.0
        self._state_oneshot = one_shot
        self._state_next = next_state if next_state in self._sheets else "idle"
        meta = self._sheets[name][1]
        if seconds is None:
            seconds = float(meta["frames"])/ float(meta["fps"])
        self._state_end = float(seconds)

    def _say(self, key):
        text, msec = _persona_text(self._persona_id, key)
        self.show_bubble(text, msec)

    def greet(self):
        self.set_state("greet", one_shot=True, seconds=4.2)
        self._say("greet")

    def eat(self):
        self.set_state("eat", one_shot=True, seconds=3.2)
        self._say("eat")

    def cheer(self):
        self.set_state("cheer", one_shot=True, seconds=3.0)
        self._say("cheer")

    def walk(self, seconds=4.0):
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            seconds = 4.0
        if seconds <= 0:
            seconds = 4.0
        self.set_state("walk")
        self._walk_left = seconds
        area = self._screen_bounds()
        self._walk_dir = 1 if area is None or self.x() < area.center().x() else -1
        self._say("walk")

    def dance(self):
        self.set_state("dance", one_shot=True)
        self._say("dance")

    def _begin_sleep(self):
        self.set_state("sleep", one_shot=True, next_state="sleep_loop")

    def sleep(self):
        self._begin_sleep()
        self._say("sleep")

    def wake(self):
        self.set_state("wake", one_shot=True)
        self._say("wake")

    def shy(self):
        self.set_state("shy", one_shot=True)
        self._say("shy")

    def open_chat(self):
        cfg = ai_config.load_config()
        if self._state in ("sleep", "sleep_loop"):
            if "wake" in self._sheets:
                self.set_state("wake", one_shot=True)
        else:
            self.set_state("idle")

        if not ai_config.is_logged_in(cfg):
            self._say("no_login")
            self._open_brain(first_time=True)
            return
        self._ensure_chat().show_chat()
        self._say("chat")

    def _open_brain(self, first_time):
        dlg = BrainDialog(self)
        if first_time:
            dlg.setWindowTitle("奶龙的智能大脑 · 接口接入")
        dlg.exec_()
        if not dlg.config_changed:
            return
        chat = self._ensure_chat()
        chat.refresh_config()
        # 全局人设换了就立刻换桌宠形象（apply_persona 对人设未变会自行跳过）
        cfg = ai_config.load_config()
        self.apply_persona(
            ai_config.persona_id_for(cfg.get("persona_id"),
                                     cfg.get("persona_prompt")),
            announce=True)
        if ai_config.is_logged_in():
            chat.show_chat()

    def _ensure_chat(self):
        if self._chat_window is None:
            from ..dialogue import ChatWindow
            self._chat_window = ChatWindow()
            try:
                self._chat_window.sig_persona_changed.connect(
                    lambda pid: self.apply_persona(pid, announce=True))
            except Exception:
                pass
            try:
                self.apply_persona(self._chat_window._persona_id(),
                                   announce=False)
            except Exception:
                pass
        return self._chat_window

    def _on_menu(self, text, sig):
        sig.emit()
        is_chat = getattr(sig, "signal", "") == self.sig_open_chat.signal
        handler = self.menu_handler
        if handler is not None and handler(text):
            return
        if is_chat:
            self.open_chat()
            return
        self.show_bubble("（待接入）" + text.strip(), 1800)

    def _tick(self):
        dt = 1.0 / FPS
        self._state_t += dt
        if self._state_oneshot and self._state_t >= self._state_end:
            self.set_state(self._state_next)
        if self._state == "walk" and self._walk_left > 0.0:
            self._walk_left -= dt
            bounds = self._screen_bounds()
            if bounds is not None:
                nx = self.x() + self._walk_dir * 1.8
                if nx <= bounds.left():
                    nx, self._walk_dir = bounds.left(), 1
                elif nx + self.width() > bounds.right() + 1:
                    nx, self._walk_dir = bounds.right() - self.width() + 1, -1
                self._move_clamped(round(nx), self.y())
            if self._walk_left <= 0.0:
                self.set_state("idle")
        elif self._state == "walk":
            self.set_state("idle")
        if (self._state == "idle" and not self._state_oneshot
                and time.monotonic() - self._last_active >= AUTO_SLEEP_SECONDS):
            self._begin_sleep()
        if self.bubble.isVisible():
            self.bubble.follow(self.frameGeometry())
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        if not self._sheets:
            return

        state = self._state if self._state in self._sheets else "idle"
        sheet, meta = self._sheets[state]
        frames = max(1, int(meta.get("frames", 1)))
        fps = float(meta.get("fps", 15))
        cols = max(1, int(meta.get("cols", 1)))
        fw = int(meta.get("frame_w", 256))
        fh = int(meta.get("frame_h", 256))
        frame = int(self._state_t * fps)
        frame = min(frame, frames - 1) if self._state_oneshot else frame % frames
        src = QRect((frame % cols) * fw, (frame // cols) * fh, fw, fh)
        if state == "walk" and self._walk_dir < 0:
            p.save()
            p.translate(self.width(), 0)
            p.scale(-1, 1)
            p.drawPixmap(self.rect(), sheet, src)
            p.restore()
        else:
            p.drawPixmap(self.rect(), sheet, src)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._mark_active()
            self._drag_offset = e.globalPos() - self.frameGeometry().topLeft()
            self._press_pos = e.globalPos()
            self._drag_moved = False
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            self._mark_active()
            if self._press_pos is not None and (e.globalPos() - self._press_pos).manhattanLength() > 4:
                self._drag_moved = True
            target = e.globalPos() - self._drag_offset
            self._move_clamped(target.x(), target.y())
            if self.bubble.isVisible():
                self.bubble.follow(self.frameGeometry())
            e.accept()

    def mouseReleaseEvent(self, e):
        was_click = self._drag_offset is not None and not self._drag_moved
        self._drag_offset = None
        self._press_pos = None
        if was_click:
            if self._state in ("sleep", "sleep_loop"):
                self.wake()
            else:
                self.greet()

    def mouseDoubleClickEvent(self, e):
        self.open_menu()

    def contextMenuEvent(self, e):
        self.open_menu()
