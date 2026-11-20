"""PetWindow —— 桌面宠物主窗口（骨架 v0）。

你负责的 desktop base 的核心。其他三个模块只通过
    - 四个信号 (sig_open_schedule / ... )
    - show_bubble(text)
来跟它打交道，不许直接 import 它。

v0 已具备：无边框 / 透明背景 / 置顶 / 可拖动 / 呼吸浮动 / 气泡 / 右键菜单。
v1 要做的：把占位圆形换成奶龙的帧动画（QMovie 或自绘帧表）。
"""
import math

from PyQt5.QtCore import Qt, QTimer, QPoint, QRectF, pyqtSignal
from PyQt5.QtGui import QPainter, QColor, QBrush, QPen, QRadialGradient
from PyQt5.QtWidgets import QWidget, QMenu, QAction

from .bubble import BubbleWindow

PET_SIZE = 180          # 窗口边长（像素，逻辑像素）
FPS = 30                # 自绘动画帧率


class PetWindow(QWidget):
    # ---- 对外的四个接口（菜单点击后会发出，别人 connect 这个就行）----
    sig_open_schedule = pyqtSignal()
    sig_open_assignments = pyqtSignal()
    sig_open_materials = pyqtSignal()
    sig_open_chat = pyqtSignal()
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
        self._t = 0.0               # 动画时间（秒）
        self._blink_left = 0        # 剩余眨眼帧数

        self.bubble = BubbleWindow()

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

    def open_menu(self):
        """弹出四个入口菜单（右键 / 双击都能调）。"""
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
        ]
        for text, sig in acts:
            act = QAction(text, menu)
            act.triggered.connect(lambda _c=False, s=sig, t=text: self._on_menu(t, s))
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

    # ================= 内部 =================
    def _on_menu(self, text, sig):
        # AI 对话已接入（在仓库根的 nailongpet.dialogue 包里）：
        # 未接 API 时弹「奶龙的智能大脑」，接了直接开聊天窗口。
        if "对话" in text or sig is self.sig_open_chat:
            if self._open_chat_via_main_pkg():
                return
        # v0：只发信号 + 冒泡提示；等别人的页面做好后，在这里连上去
        sig.emit()
        self.show_bubble("（待接入）" + text.strip("📅📝📚💬 "), 1800)

    def _open_chat_via_main_pkg(self):
        """尝试把对话转发给仓库根的正式实现；找不到（独立拷贝运行）则 False。

        主包 PetWindow 的对话是一组协作方法（open_chat/_open_brain/
        _ensure_chat），整体借到本实例上，行为与主包完全一致。
        """
        import sys
        from pathlib import Path
        root = Path(__file__).resolve().parents[4]   # .../Private-NaillongPet
        main_pkg = root / "nailongpet" / "dialogue"
        if not main_pkg.is_dir():
            return False
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        try:
            from nailongpet.desktop.pet_window import PetWindow as Real
        except Exception:
            return False
        # 副本实例没有主包 __init__ 设置的实例属性，先补齐再借方法
        if not hasattr(self, "_chat_window"):
            self._chat_window = None
        for name in ("open_chat", "open_brain", "_open_brain",
                     "_ensure_chat"):
            setattr(self, name, getattr(Real, name).__get__(self))
        try:
            self.open_chat()
            return True
        except Exception:
            return False

    def _tick(self):
        self._t += 1.0 / FPS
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
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPos() - self._drag_offset)
            if self.bubble.isVisible():
                self.bubble.follow(self.frameGeometry())
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag_offset = None

    def mouseDoubleClickEvent(self, e):
        self.open_menu()

    def contextMenuEvent(self, e):
        self.open_menu()
