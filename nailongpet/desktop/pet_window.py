"""PetWindow —— 桌面宠物主窗口（骨架 v0）。

你负责的 desktop base 的核心。其他三个模块只通过
    - 六个信号 (sig_open_schedule / ... / sig_bubble_link )
    - show_bubble(text)
来跟它打交道，不许直接 import 它。

v0 已具备：无边框 / 透明背景 / 置顶 / 可拖动 / 呼吸浮动 / 气泡 / 右键菜单；
菜单动作可被外部模块接管（menu_handler）。
v1 要做的：把占位圆形换成奶龙的帧动画（QMovie 或自绘帧表）。
"""
import math
import json
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QPoint, QRectF, pyqtSignal
from PyQt5.QtCore import QRect
from PyQt5.QtGui import QPainter, QColor, QBrush, QPen, QRadialGradient, QPixmap
from PyQt5.QtWidgets import QWidget, QMenu, QAction, QApplication

try:
    from .bubble import BubbleWindow
except ImportError:  # 被当成普通脚本/单独拷出来运行时
    from bubble import BubbleWindow

PET_SIZE = 180          # 窗口边长（像素，逻辑像素）
FPS = 30                # 自绘动画帧率
ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "nailong"


class PetWindow(QWidget):
    # ---- 对外的四个接口（菜单点击后会发出，别人 connect 这个就行）----
    sig_open_schedule = pyqtSignal()
    sig_open_assignments = pyqtSignal()
    sig_open_materials = pyqtSignal()
    sig_open_chat = pyqtSignal()
    sig_open_details = pyqtSignal()   # 查看完整详情（CanvasBridge 接）
    sig_bubble_link = pyqtSignal(object)   # 气泡里某一行（作业名）被点中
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
        self._t = 0.0               # 动画时间（秒）
        self._blink_left = 0        # 剩余眨眼帧数
        self._sheets = {}
        self._state = "idle"
        self._state_t = 0.0
        self._state_oneshot = False
        self._state_end = 0.0
        self._walk_left = 0.0
        self._walk_dir = 1

        # 加载 idle / walk / greet；缺素材时自动回退到矢量占位绘制。
        for name in ("idle", "walk", "greet", "eat", "cheer"):
            try:
                meta = json.loads(
                    (ASSET_DIR / f"{name}_sheet.json").read_text(encoding="utf-8")
                )
                sheet = QPixmap(str(ASSET_DIR / f"{name}_sheet.png"))
                if not sheet.isNull() and int(meta.get("frames", 0)) > 0:
                    self._sheets[name] = (sheet, meta)
            except Exception:  # noqa: BLE001 - one broken state must not block the rest
                pass
        if "idle" not in self._sheets and self._sheets:
            self._sheets["idle"] = next(iter(self._sheets.values()))

        self.bubble = BubbleWindow()

        # v1 扩展点：其他模块（如 CanvasBridge）可以接管菜单动作。
        # 设成 callable(text) -> bool；返回 True 表示"这个动作我处理了"。
        self.menu_handler = None

        # 气泡里可点的行（作业名）被点中时，转发成信号给外部
        self.bubble.line_clicked.connect(self.sig_bubble_link)

        # 帧循环：QTimer 定时刷新重绘，这就是"动画"
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(int(1000 / FPS))

        # 开局打个招呼
        QTimer.singleShot(400, lambda: self.show_bubble("我是奶龙，点我试试～"))

    # ================= 对外接口 =================
    def show_bubble(self, text, msec=3000):
        """在奶龙头顶显示一句话。其他模块的唯一"说话"入口。"""
        self.bubble.show_text(text, msec)
        self.bubble.follow(self.frameGeometry())

    def show_bubble_lines(self, header, items, msec=12000):
        """带可点行的气泡。items 是 [(文字, 数据), ...]，数据为 None 的行不可点。"""
        self.bubble.show_lines(header, items, msec)
        self.bubble.follow(self.frameGeometry())

    def open_menu(self):
        """弹出功能菜单（右键 / 双击都能调）。"""
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#fffdf5;border:1px solid #e8c96a;border-radius:8px;padding:4px;}"
            "QMenu::item{padding:6px 22px;border-radius:4px;}"
            "QMenu::item:selected{background:#ffe9a8;}"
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
        menu.addSeparator()
        act = QAction("✖  退出", menu)
        act.triggered.connect(self.quit_app)
        menu.addAction(act)
        menu.exec_(self.mapToGlobal(QPoint(PET_SIZE // 2, 0)))

    def quit_app(self):
        self.sig_quit.emit()
        self.bubble.close()
        self.close()

    def move_by(self, dx, dy):
        self.move(self.x() + dx, self.y() + dy)

    def set_state(self, name, one_shot=False, seconds=None):
        """切换动画状态；缺这个状态时回到 idle。"""
        if name not in self._sheets:
            name = "idle" if "idle" in self._sheets else None
        if name is None:
            return
        self._state = name
        self._state_t = 0.0
        self._state_oneshot = one_shot
        if name != "walk":
            self._walk_left = 0.0
        meta = self._sheets[name][1]
        if seconds is None:
            seconds = float(meta.get("frames", 1)) / float(meta.get("fps", 10) or 10)
        self._state_end = float(seconds)

    def greet(self):
        """单击奶龙或菜单里触发挥手。"""
        if "greet" not in self._sheets:
            self.show_bubble("你好呀～", 1500)
            return
        self.set_state("greet", one_shot=True, seconds=4.2)
        self.show_bubble("你好呀～", 1400)

    def eat(self):
        """播放吃东西的一次性动画。"""
        if "eat" not in self._sheets:
            self.show_bubble("还没准备好零食…", 1500)
            return
        self.set_state("eat", one_shot=True, seconds=3.2)
        self.show_bubble("好吃！", 1400)

    def cheer(self):
        """播放欢呼跳跃的一次性动画。"""
        if "cheer" not in self._sheets:
            self.show_bubble("耶！", 1000)
            return
        self.set_state("cheer", one_shot=True, seconds=3.0)
        self.show_bubble("耶！", 1200)

    def walk(self, seconds=4.0):
        """播放走路动画并让窗口横向移动一小段。"""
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
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self._walk_dir = 1 if self.x() < area.center().x() else -1
        self.show_bubble("走两步～", 1200)

    # ================= 内部 =================
    def _on_menu(self, text, sig):
        # 先发信号（外部 connect 这个就行），再看有没有模块接管这个动作
        sig.emit()
        handler = self.menu_handler
        if handler is not None and handler(text):
            return
        # 没人接管才冒占位提示
        self.show_bubble("（待接入）" + text.strip("📅📝📚💬 "), 1800)

    def _tick(self):
        dt = 1.0 / FPS
        self._t += dt
        self._state_t += dt
        if self._state_oneshot and self._state_t >= self._state_end:
            self.set_state("idle")

        if self._state == "walk" and self._walk_left > 0.0:
            self._walk_left -= dt
            screen = self.screen() or QApplication.primaryScreen()
            area = screen.availableGeometry()
            nx = self.x() + self._walk_dir * 1.8
            if nx <= area.left():
                nx = area.left()
                self._walk_dir = 1
            elif nx + self.width() >= area.right():
                nx = area.right() - self.width()
                self._walk_dir = -1
            self.move(round(nx), self.y())
            if self._walk_left <= 0.0:
                self.set_state("idle")
        elif self._state == "walk":
            # 菜单/外部调用若没给出有效时长，避免卡在走路状态。
            self.set_state("idle")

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
            if self._state_oneshot:
                frame = min(frame, frames - 1)
            else:
                frame %= frames
            src = QRect((frame % cols) * fw, (frame // cols) * fh, fw, fh)
            if state == "walk" and self._walk_dir < 0:
                p.save()
                p.translate(self.width(), 0)
                p.scale(-1, 1)
                p.drawPixmap(QRect(0, 0, self.width(), self.height()), sheet, src)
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
            self._drag_offset = e.globalPos() - self.frameGeometry().topLeft()
            self._press_pos = e.globalPos()
            self._drag_moved = False
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            if self._press_pos is not None and (e.globalPos() - self._press_pos).manhattanLength() > 4:
                self._drag_moved = True
            self.move(e.globalPos() - self._drag_offset)
            if self.bubble.isVisible():
                self.bubble.follow(self.frameGeometry())
            e.accept()

    def mouseReleaseEvent(self, e):
        was_click = self._drag_offset is not None and not self._drag_moved
        self._drag_offset = None
        self._press_pos = None
        if was_click:
            self.greet()

    def mouseDoubleClickEvent(self, e):
        self.open_menu()

    def contextMenuEvent(self, e):
        self.open_menu()
