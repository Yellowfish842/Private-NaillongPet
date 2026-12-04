"""PetWindow —— 桌面宠物主窗口（骨架 v0）。

你负责的 desktop base 的核心。其他三个模块只通过
    - 六个信号 (sig_open_schedule / ... / sig_bubble_link )
    - show_bubble(text)
来跟它打交道，不许直接 import 它。

v0 已具备：无边框 / 透明背景 / 置顶 / 可拖动 / 呼吸浮动 / 气泡 / 右键菜单；
菜单动作可被外部模块接管（menu_handler）。
v1 要做的：把占位圆形换成奶龙的帧动画（QMovie 或自绘帧表）。
"""
import json
import math
import time
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QPoint, QRect, QRectF, pyqtSignal
from PyQt5.QtGui import QPainter, QColor, QBrush, QPen, QRadialGradient, QPixmap
from PyQt5.QtWidgets import QWidget, QMenu, QAction, QApplication

try:
    from .bubble import BubbleWindow
    from .head_explain import HeadExplainService
    from ..dialogue import ai_config
except ImportError:  # 被当成普通脚本/单独拷出来运行时
    from bubble import BubbleWindow
    from head_explain import HeadExplainService
    try:
        from nailongpet.dialogue import ai_config
    except ImportError:
        from dialogue import ai_config

PET_SIZE = 180          # 窗口边长（像素，逻辑像素）
FPS = 30                # 自绘动画帧率
AUTO_SLEEP_SECONDS = 90.0
ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "nailong"


class PetWindow(QWidget):
    # ---- 对外的四个接口（菜单点击后会发出，别人 connect 这个就行）----
    sig_open_schedule = pyqtSignal()
    sig_open_assignments = pyqtSignal()
    sig_open_materials = pyqtSignal()
    sig_open_chat = pyqtSignal()
    sig_open_details = pyqtSignal()
    sig_bubble_link = pyqtSignal(object)
    sig_quit = pyqtSignal()

    def __init__(self):
        super().__init__()
        # 注意：不要加 Qt.Tool。macOS 上 Tool 是 NSPanel，App 一旦失活窗口就自动
        # 隐藏 —— 后台启动或用户点了别的 App，奶龙就"消失"了。打包时用
        # Info.plist 的 LSUIElement 去掉 Dock 图标才是正确做法。
        self.setWindowFlags(
            Qt.FramelessWindowHint       # 去掉标题栏
            | Qt.WindowStaysOnTopHint    # 永远在最前面
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)   # 背景透明
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)   # 启动时不抢焦点
        self.setFixedSize(PET_SIZE, PET_SIZE)

        self._drag_offset = None    # 拖动起点
        self._press_pos = None
        self._drag_moved = False
        self._last_active = time.monotonic()
        self._t = 0.0               # 动画时间（秒）
        self._blink_left = 0        # 剩余眨眼帧数
        self._sheets = {}
        self._state = "idle"
        self._state_t = 0.0
        self._state_oneshot = False
        self._state_end = 0.0
        self._state_next = "idle"
        self._walk_left = 0.0
        self._walk_dir = 1
        for name in ("idle", "walk", "greet", "eat", "cheer", "dance",
                     "sleep", "sleep_loop", "wake", "shy"):
            try:
                meta = json.loads((ASSET_DIR / f"{name}_sheet.json").read_text(encoding="utf-8"))
                sheet = QPixmap(str(ASSET_DIR / f"{name}_sheet.png"))
                if not sheet.isNull() and int(meta.get("frames", 0)) > 0:
                    self._sheets[name] = (sheet, meta)
            except (OSError, ValueError, TypeError):
                pass
        if "idle" not in self._sheets and self._sheets:
            self._sheets["idle"] = next(iter(self._sheets.values()))

        self.bubble = BubbleWindow()
        self.bubble.line_clicked.connect(self.sig_bubble_link)
        self.menu_handler = None
        self._chat_window = None    # 懒加载的聊天窗口
        # 头顶悬浮「讲解按钮」：有选区→头顶透明气泡讲解；无选区→摸头
        self.head_explain = HeadExplainService(self)

        # 帧循环：QTimer 定时刷新重绘，这就是"动画"
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(int(1000 / FPS))

        # 开局打个招呼（按当前人设自我介绍；没登录 AI 时提示怎么登录）
        if ai_config.is_logged_in():
            hello = self._persona_hello()
        else:
            hello = "嗨！右键我 →「对话」登录 AI 就能聊天啦"
        QTimer.singleShot(400, lambda: self.show_bubble(hello, 4000))

    def _persona_hello(self):
        """从人设里提取名字做开场白；提不出来就用通用问候。"""
        import re
        prompt = (ai_config.load_config().get("persona_prompt") or "").strip()
        # 常见句式："你是XXX" / "你是XXX，" / "你的名字是XXX"
        m = re.search(r"你是([\u4e00-\u9fa5A-Za-z0-9]{1,12})", prompt)
        name = m.group(1) if m else ""
        if name and not any(w in name for w in ("一个", "一名", "只")):
            return "嗨，我是%s！点我聊天～" % name
        if name:
            name = name.split("一个")[0].split("一名")[0]
            if name:
                return "嗨，我是%s！点我聊天～" % name
        return "嗨！点我聊天，右键有更多功能～"

    # ================= 对外接口 =================
    def _mark_active(self):
        self._last_active = time.monotonic()

    def show_bubble(self, text, msec=3000):
        """在奶龙头顶显示一句话。其他模块的唯一"说话"入口。"""
        self._mark_active()
        self.bubble.show_text(text, msec)
        self.bubble.follow(self.frameGeometry())

    def show_bubble_lines(self, header, items, msec=12000):
        """显示带可点击行的气泡，行数据为 None 时不可点击。"""
        self._mark_active()
        self.bubble.show_lines(header, items, msec)
        self.bubble.follow(self.frameGeometry())

    def open_menu(self):
        """弹出功能菜单（右键 / 双击都能调）。"""
        self._mark_active()
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#fffdf5;border:1px solid #e3c878;border-radius:12px;padding:6px;}"
            "QMenu::item{padding:7px 26px 7px 12px;border-radius:8px;font-size:13px;"
            "  color:#4a3212;}"
            "QMenu::item:selected{background:#ffe9a8;}"
            "QMenu::item:pressed{background:#f7c948;}"
            "QMenu::separator{height:1px;background:#f0e2b6;margin:5px 10px;}"
            "QMenu::icon{padding-left:8px;}"
        )
        acts = [
            ("📅  课表", self.sig_open_schedule),
            ("📝  作业", self.sig_open_assignments),
            ("📚  资料", self.sig_open_materials),
            ("💬  对话", self.sig_open_chat),
            ("🔍  查看详情", self.sig_open_details),
        ]
        for text, sig in acts:
            act = QAction(text, menu)
            act.triggered.connect(lambda _c=False, s=sig, t=text: self._on_menu(t, s))
            menu.addAction(act)
        if getattr(self, "attach_materials_to_chat", None) is not None:
            act = QAction("附加资料到聊天（仅本次）", menu)
            act.triggered.connect(self.attach_materials_to_chat)
            menu.addAction(act)
        menu.addSeparator()
        act = QAction("👋  打招呼", menu)
        act.triggered.connect(lambda _checked=False: self.greet())
        menu.addAction(act)
        act = QAction("🍪  吃东西", menu)
        act.triggered.connect(lambda _checked=False: self.eat())
        menu.addAction(act)
        act = QAction("🎉  欢呼", menu)
        act.triggered.connect(lambda _checked=False: self.cheer())
        menu.addAction(act)
        act = QAction("🐾  走两步", menu)
        act.triggered.connect(lambda _checked=False: self.walk())
        menu.addAction(act)
        act = QAction("🎵  摇摆", menu)
        act.triggered.connect(lambda _checked=False: self.dance())
        menu.addAction(act)
        act = QAction("😴  睡觉", menu)
        act.triggered.connect(lambda _checked=False: self.sleep())
        menu.addAction(act)
        act = QAction("😊  害羞", menu)
        act.triggered.connect(lambda _checked=False: self.shy())
        menu.addAction(act)
        menu.addSeparator()
        act = QAction("✖  退出", menu)
        act.triggered.connect(self.quit_app)
        menu.addAction(act)
        menu.exec_(self.mapToGlobal(QPoint(PET_SIZE // 2, 0)))

    def quit_app(self):
        self.sig_quit.emit()
        if self._chat_window is not None:
            self._chat_window.close()
        self.head_explain.shutdown()
        self.bubble.close()
        self.close()

    def closeEvent(self, e):
        # 兜底：不走 quit_app 的直接 close() 也把采样线程收干净
        self.head_explain.shutdown()
        return super().closeEvent(e)

    def _screen_bounds(self):
        """返回当前宠物所在屏幕的可用边界。"""
        screen = QApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QApplication.primaryScreen()
        return screen.availableGeometry() if screen else None

    def _move_clamped(self, x, y):
        """移动到屏幕边界内，边界处继续拖动不再产生位移。"""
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

    def move_by(self, dx, dy):
        self._move_clamped(self.x() + dx, self.y() + dy)

    def set_state(self, name, one_shot=False, seconds=None, next_state="idle"):
        """切换动画状态；缺少素材时使用已有的待机状态。"""
        if name not in self._sheets:
            name = "idle" if "idle" in self._sheets else None
        if name is None:
            return
        self._state = name
        self._state_t = 0.0
        self._state_oneshot = one_shot
        self._state_next = next_state if next_state in self._sheets else "idle"
        if name != "walk":
            self._walk_left = 0.0
        meta = self._sheets[name][1]
        if seconds is None:
            seconds = float(meta.get("frames", 1)) / float(meta.get("fps", 10) or 10)
        self._state_end = float(seconds)

    def greet(self):
        if "greet" not in self._sheets:
            self.show_bubble("你好呀～", 1500)
            return
        self.set_state("greet", one_shot=True, seconds=4.2)
        self.show_bubble("你好呀～", 1400)

    def eat(self):
        if "eat" not in self._sheets:
            self.show_bubble("还没准备好零食…", 1500)
            return
        self.set_state("eat", one_shot=True, seconds=3.2)
        self.show_bubble("好吃！", 1400)

    def cheer(self):
        if "cheer" not in self._sheets:
            self.show_bubble("耶！", 1000)
            return
        self.set_state("cheer", one_shot=True, seconds=3.0)
        self.show_bubble("耶！", 1200)

    def walk(self, seconds=4.0):
        if "walk" not in self._sheets:
            self.show_bubble("我还没学会走路…", 1500)
            return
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
        self.show_bubble("走两步～", 1200)

    def dance(self):
        if "dance" not in self._sheets:
            self.show_bubble("节奏呢？我先摇两下～", 1500)
            return
        self.set_state("dance", one_shot=True)
        self.show_bubble("跟着节拍摇一摇～", 1400)

    def _begin_sleep(self):
        if "sleep" not in self._sheets:
            return False
        if "sleep_loop" in self._sheets:
            self.set_state("sleep", one_shot=True, next_state="sleep_loop")
        else:
            self.set_state("sleep")
        return True

    def sleep(self):
        if not self._begin_sleep():
            self.show_bubble("还不太困…", 1500)
            return
        self.show_bubble("呼…呼…", 2200)

    def wake(self):
        if "wake" not in self._sheets:
            self.set_state("idle")
            self.show_bubble("醒啦醒啦～", 1200)
            return
        self.set_state("wake", one_shot=True)
        self.show_bubble("醒啦醒啦～", 1400)

    def shy(self):
        if "shy" not in self._sheets:
            self.show_bubble("嘿嘿…", 1500)
            return
        self.set_state("shy", one_shot=True)
        self.show_bubble("嘿嘿…别一直看啦", 1800)

    # ================= AI 对话 =================
    def open_chat(self):
        """对话入口：未接入 API 时先弹「奶龙的智能大脑」API 接入界面。"""
        cfg = ai_config.load_config()
        if not ai_config.is_logged_in(cfg):
            self.show_bubble("还没接入 API，打开设置…", 1500)
            self._open_brain(first_time=True)
            return
        self._ensure_chat().show_chat()
        self.show_bubble("奶龙竖起了耳朵，说吧说吧～", 1800)

    def open_brain(self):
        """打开「奶龙的智能大脑」设置界面（聊天窗口的设置按钮也会用）。"""
        self._open_brain(first_time=False)

    def _open_brain(self, first_time):
        from ..dialogue import BrainDialog
        dlg = BrainDialog(self)
        if first_time:
            dlg.setWindowTitle("奶龙的智能大脑 · API 接入")
        dlg.exec_()
        if not dlg.config_changed:
            return
        # 配置改过（登录/改人设/调参数）：让聊天窗口立即读到新配置。
        # 不能只在"登录成功"时刷新——聊天窗口已开着时，从设置界面
        # 改人设/参数，旧快照会让后续对话仍用旧人设。
        chat = self._ensure_chat()
        chat.refresh_config()
        if ai_config.is_logged_in():
            chat.show_chat()

    def _ensure_chat(self):
        if self._chat_window is None:
            from ..dialogue import ChatWindow
            self._chat_window = ChatWindow()
        return self._chat_window

    # ================= 内部 =================
    def _on_menu(self, text, sig):
        # 诊断日志：记录每次菜单点击的 text/信号/分支（排查"待接入"问题）
        try:
            from tempfile import gettempdir
            with open(str(Path(gettempdir()) / "pet_menu_log.txt"), "a",
                      encoding="utf-8") as f:
                f.write("click text=%r sig=%s is_chat=%s\n" % (
                    text, getattr(sig, "signal", "?"),
                    getattr(sig, "signal", "") == self.sig_open_chat.signal))
        except Exception:
            pass
        # 公开入口信号是菜单点击的稳定契约：每次点击恰好发出一次。
        # 具体页面由 app.py 的旧式 menu_handler 或集成层负责打开。
        sig.emit()
        is_chat = getattr(sig, "signal", "") == self.sig_open_chat.signal
        handler = self.menu_handler
        if handler is not None and handler(text):
            return
        if is_chat:
            self.open_chat()
            return
        self.show_bubble("（待接入）" + text.strip("📅📝📚💬🔍 "), 1800)

    def _tick(self):
        dt = 1.0 / FPS
        self._t += dt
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
        if self._blink_left > 0:
            self._blink_left -= 1
        elif int(self._t * FPS) % 90 == 0:   # 大约每 3 秒眨一次
            self._blink_left = 4
        if self.bubble.isVisible():
            self.bubble.follow(self.frameGeometry())
        self.update()

    # ---- 绘制：v0 用矢量画的占位奶龙，换成素材时只改这个函数 ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        if self._sheets:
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
            return

        bob = math.sin(self._t * 2.4) * 3.0      # 上下浮动 3px
        cx, cy = PET_SIZE / 2, PET_SIZE / 2 + 8 + bob
        r = 62

        # 影子
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 45))
        p.drawEllipse(QRectF(cx - 46, cy + r - 8, 92, 16))

        # 身体（黄色渐变球）
        g = QRadialGradient(cx - 18, cy - 24, r * 1.5)
        g.setColorAt(0.0, QColor(255, 240, 150))
        g.setColorAt(0.55, QColor(255, 214, 92))
        g.setColorAt(1.0, QColor(240, 170, 40))
        p.setBrush(QBrush(g))
        p.drawEllipse(QRectF(cx - r, cy - r * 0.92, r * 2, r * 1.84))

        # 腮红
        p.setBrush(QColor(255, 130, 130, 110))
        p.drawEllipse(QRectF(cx - 46, cy + 6, 24, 14))
        p.drawEllipse(QRectF(cx + 22, cy + 6, 24, 14))

        # 眼睛（眨眼时压成一条线）
        p.setBrush(QColor(60, 45, 30))
        eye_w, eye_h = 13, (2 if self._blink_left else 17)
        for dx in (-24, 24):
            p.drawEllipse(QRectF(cx + dx - eye_w / 2, cy - 22 - eye_h / 2, eye_w, eye_h))
        if not self._blink_left:  # 高光
            p.setBrush(QColor(255, 255, 255))
            for dx in (-24, 24):
                p.drawEllipse(QRectF(cx + dx + 1, cy - 27, 5, 5))

        # 嘴
        p.setPen(QPen(QColor(70, 50, 30), 3, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(cx - 14, cy - 6, 28, 20), 200 * 16, 140 * 16)

    # ---- 鼠标：拖动 + 右键菜单 ----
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
