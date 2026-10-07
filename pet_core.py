"""
桌宠骨架 —— 核心实现（约 800 行含注释）

技术栈: Python 3.10+ / PySide6
目标档位: "像样可用"——透明窗口 + 帧动画状态机 + 屏幕内随机走动 + 拖动 + 托盘

分层:
    PetWindow      透明无边框窗口，负责渲染与鼠标交互（表现层）
    Animator       帧动画播放器，负责帧序列推进（动画层）
    Brain          行为状态机，决定"接下来做什么"（决策层）
    SpriteSheet    图片资源切帧与加载（资源层）
    Config         配置读写（数据层）

刻意不做的事（留给"完整版"）:
    - 物理重力 / 抛物线抛出
    - 点击穿透、贴边下滑
    - 多只桌宠共存
这些每项都会再引入 100~300 行，且多是平台相关填坑代码。
"""

from __future__ import annotations

import json
import random
import sys
from dataclasses import dataclass, field, asdict
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import (
    QPoint, QRect, QTimer, Qt, Signal, QObject,
)
from PySide6.QtGui import (
    QAction, QIcon, QPainter, QPixmap, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QMenu, QSystemTrayIcon, QWidget,
)


# ============================================================================
# 资源层：SpriteSheet
# ============================================================================

class SpriteSheet:
    """把一张大图切成等宽等高的帧。

    资源目录约定（详见 README.md）:

        assets/
          idle.png      # 4 帧横排，每帧 128x128
          walk.png      # 6 帧横排
          drag.png      # 2 帧横排
          fall.png      # 2 帧横排

    真机上这些图应当换成本人美术；骨架阶段用程序生成的占位图也能跑。
    """

    def __init__(self, image_path: Path, frame_w: int, frame_h: int) -> None:
        self.frame_w = frame_w
        self.frame_h = frame_h
        self._pixmap = QPixmap(str(image_path))

        if self._pixmap.isNull():
            # 缺图不崩：生成一张占位图，方便先把逻辑跑通
            self._pixmap = self._make_placeholder(frame_w * 4, frame_h)

        self.count = max(1, self._pixmap.width() // frame_w)

    @staticmethod
    def _make_placeholder(w: int, h: int) -> QPixmap:
        """生成一个带边框的洋红色方块，一眼就能看出"这里缺图"。"""
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setBrush(Qt.magenta)
        p.setPen(Qt.darkMagenta)
        p.drawRect(0, 0, w - 1, h - 1)
        p.end()
        return pm

    def frame(self, index: int) -> QPixmap:
        """取第 index 帧；越界自动取模，调用方不必自己防越界。"""
        i = index % self.count
        return self._pixmap.copy(
            i * self.frame_w, 0, self.frame_w, self.frame_h
        )


# ============================================================================
# 动画层：Animator
# ============================================================================

class LoopMode(Enum):
    LOOP = auto()      # 循环播放（待机、走路）
    ONCE = auto()      # 播完停在最后一帧（落地）
    PINGPONG = auto()  # 来回播放（呼吸感）


@dataclass
class Clip:
    """一段动画的静态数据。"""
    name: str
    sheet: SpriteSheet
    fps: float = 8.0
    loop: LoopMode = LoopMode.LOOP
    next_clip: str | None = None   # ONCE 播完后自动切到哪段，None 表示停留


class Animator(QObject):
    """帧动画播放器。

    职责边界：只管"当前是第几帧"，不关心窗口在哪、行为是什么。
    通过 finished 信号把"这段播完了"广播给决策层。
    """

    finished = Signal(str)   # 参数是刚播完的 clip 名

    def __init__(self, clips: dict[str, Clip], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._clips = clips
        self._current: Clip | None = None
        self._frame_index = 0
        self._elapsed = 0.0
        self._direction = 1          # PINGPONG 用

        # 用定时器驱动，比在 paintEvent 里累加时间更稳
        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60fps 的 tick 频率
        self._timer.timeout.connect(self._tick)

    # -- 公开接口 ---------------------------------------------------------

    @property
    def current_clip(self) -> str | None:
        return self._current.name if self._current else None

    def play(self, name: str, restart: bool = False) -> None:
        """切换到指定动画。同一段正在播且未要求重启时，不做任何事。"""
        clip = self._clips.get(name)
        if clip is None:
            return
        if self._current is clip and not restart:
            return
        self._current = clip
        self._frame_index = 0
        self._elapsed = 0.0
        self._direction = 1
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def pixmap(self) -> QPixmap | None:
        if self._current is None:
            return None
        return self._current.sheet.frame(self._frame_index)

    # -- 内部推进 ---------------------------------------------------------

    def _tick(self) -> None:
        clip = self._current
        if clip is None:
            return

        self._elapsed += self._timer.interval() / 1000.0
        frame_duration = 1.0 / clip.fps if clip.fps > 0 else 0.125

        while self._elapsed >= frame_duration:
            self._elapsed -= frame_duration
            self._advance(clip)

    def _advance(self, clip: Clip) -> None:
        last = clip.sheet.count - 1

        if clip.loop is LoopMode.LOOP:
            self._frame_index = (self._frame_index + 1) % clip.sheet.count

        elif clip.loop is LoopMode.PINGPONG:
            if self._frame_index >= last:
                self._direction = -1
            elif self._frame_index <= 0:
                self._direction = 1
            self._frame_index = max(0, min(last, self._frame_index + self._direction))

        elif clip.loop is LoopMode.ONCE:
            if self._frame_index >= last:
                self._timer.stop()
                if clip.next_clip:
                    self.play(clip.next_clip, restart=True)
                self.finished.emit(clip.name)
            else:
                self._frame_index += 1


# ============================================================================
# 决策层：Brain
# ============================================================================

class State(Enum):
    IDLE = auto()
    WALK = auto()
    DRAGGED = auto()
    FALL = auto()


@dataclass
class PetConfig:
    """可调参数集中放这里——调参是桌宠开发的主要时间开销。"""
    walk_speed: float = 2.4          # 像素 / tick
    walk_min_ms: int = 1500
    walk_max_ms: int = 4500
    idle_min_ms: int = 2000
    idle_max_ms: int = 6000
    tick_ms: int = 16
    frame_w: int = 128
    frame_h: int = 128
    wander_margin: int = 40          # 离屏幕边缘留白的像素

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "PetConfig":
        if not path.exists():
            cfg = cls()
            cfg.save(path)
            return cfg
        try:
            return cls(**json.loads(path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, TypeError):
            # 配置坏了就用默认值，不能让桌宠起不来
            return cls()


class Brain(QObject):
    """行为状态机。

    它不碰任何像素，只输出意图:
        move_by(dx)       —— 请往右/左移动
        play(name)        —— 请播放某段动画
        clamp_to_screen() —— 请把自己拉回屏幕内
    这样表现层换实现（PySide6 → 别的 GUI）时，决策逻辑可以整块复用。
    """

    move_by = Signal(int)
    play = Signal(str)
    clamp_requested = Signal()

    def __init__(self, cfg: PetConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.state = State.IDLE
        self._facing = 1                 # 1 朝右，-1 朝左

        self._timer = QTimer(self)
        self._timer.setInterval(cfg.tick_ms)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._switch_to_idle()

    # -- 对外只读状态（表现层与托盘通过它们感知决策层，不要直接摸 _ 前缀字段）--

    @property
    def facing(self) -> int:
        """朝向：1 朝右，-1 朝左。绘制时据此决定是否镜像。"""
        return self._facing

    @property
    def running(self) -> bool:
        """决策定时器是否在跑。托盘/菜单的"暂停"开关读这个状态。"""
        return self._timer.isActive()

    def set_running(self, on: bool) -> None:
        if on and not self._timer.isActive():
            self._timer.start(self.cfg.tick_ms)
        elif not on and self._timer.isActive():
            self._timer.stop()

    # -- 外部事件 ---------------------------------------------------------

    def on_drag_start(self) -> None:
        self._timer.stop()
        self.state = State.DRAGGED
        self.play.emit("drag")

    def on_drag_end(self) -> None:
        self.state = State.FALL
        self.play.emit("fall")
        self._timer.start()

    def on_walk_blocked(self) -> None:
        """撞到屏幕边界：掉头并重新挑一个走路时长。"""
        self._facing *= -1
        self.clamp_requested.emit()
        self._switch_to_idle()

    # -- 状态迁移 ---------------------------------------------------------

    def _switch_to_idle(self) -> None:
        self.state = State.IDLE
        self.play.emit("idle")
        self._timer.start(self._rand(self.cfg.idle_min_ms, self.cfg.idle_max_ms))

    def _switch_to_walk(self) -> None:
        self.state = State.WALK
        # 有一半概率换个方向，避免一直朝同一边走
        if random.random() < 0.5:
            self._facing *= -1
        self.play.emit("walk")
        self._timer.start(self._rand(self.cfg.walk_min_ms, self.cfg.walk_max_ms))

    def _tick(self) -> None:
        if self.state is State.WALK:
            self.move_by.emit(int(self.cfg.walk_speed * self._facing))
        elif self.state is State.FALL:
            # 骨架阶段让"下落"简化成落地即待机；完整版在这里接重力积分
            self.move_by.emit(0)
            self._switch_to_idle()

    # -- 工具 -------------------------------------------------------------

    @staticmethod
    def _rand(lo: int, hi: int) -> int:
        return random.randint(lo, max(lo, hi))


# ============================================================================
# 表现层：PetWindow
# ============================================================================

class PetWindow(QWidget):
    """透明无边框窗口。

    这里集中了透明桌宠最容易踩的坑，逐条说明:
      1. FramelessWindowHint 之后没有标题栏，拖动必须自己实现（见 mouseMoveEvent）
      2. WA_TranslucentBackground 必须配合 paintEvent 里不填背景色
      3. 拖动时用 globalPosition 而不是 position，否则窗口会跟着鼠标一起漂
      4. 移动窗口要用 move()，不要 setGeometry，后者在部分 DPI 缩放下会闪烁
    """

    def __init__(self, cfg: PetConfig, assets_dir: Path) -> None:
        super().__init__()
        self.cfg = cfg
        self._drag_offset: QPoint | None = None

        # --- 窗口标志 ---
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool                     # Tool 让它不出现在任务栏/Alt+Tab
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(cfg.frame_w, cfg.frame_h)

        # --- 动画 ---
        clips = self._build_clips(assets_dir)
        self.animator = Animator(clips, self)

        # --- 行为 ---
        self.brain = Brain(cfg, self)
        self.brain.move_by.connect(self._on_move)
        self.brain.play.connect(self.animator.play)
        self.brain.clamp_requested.connect(self._clamp_to_screen)

        # --- 渲染驱动 ---
        self._render_timer = QTimer(self)
        self._render_timer.setInterval(16)
        self._render_timer.timeout.connect(self.update)
        self._render_timer.start()

        self.animator.play("idle")
        self._spawn_at_random_bottom()

    # -- 资源装配 ---------------------------------------------------------

    def _build_clips(self, assets_dir: Path) -> dict[str, Clip]:
        w, h = self.cfg.frame_w, self.cfg.frame_h

        def sheet(name: str) -> SpriteSheet:
            return SpriteSheet(assets_dir / f"{name}.png", w, h)

        return {
            "idle":  Clip("idle",  sheet("idle"),  fps=6.0,  loop=LoopMode.PINGPONG),
            "walk":  Clip("walk",  sheet("walk"),  fps=10.0, loop=LoopMode.LOOP),
            "drag":  Clip("drag",  sheet("drag"),  fps=6.0,  loop=LoopMode.LOOP),
            "fall":  Clip("fall",  sheet("fall"),  fps=8.0,  loop=LoopMode.ONCE,
                          next_clip="idle"),
        }

    def _spawn_at_random_bottom(self) -> None:
        """开局随机站在屏幕底部附近，像"从下面爬上来"。"""
        area = self._screen_rect()
        x = random.randint(area.left(), max(area.left(), area.right() - self.width()))
        y = area.bottom() - self.height()
        self.move(x, y)

    # -- 屏幕几何 ---------------------------------------------------------

    def _screen_rect(self) -> QRect:
        """当前所在屏幕的可用区域（已排除任务栏）。"""
        screen = self.screen() or QApplication.primaryScreen()
        return screen.availableGeometry()

    def _clamp_to_screen(self) -> None:
        area = self._screen_rect()
        x = max(area.left(), min(self.x(), area.right() - self.width()))
        y = max(area.top(), min(self.y(), area.bottom() - self.height()))
        self.move(x, y)

    def recenter(self) -> None:
        """把自己摆到当前屏幕中央。供托盘菜单调用。"""
        area = self._screen_rect()
        self.move(area.center().x() - self.width() // 2,
                  area.center().y() - self.height() // 2)

    # -- 接收决策层意图 ---------------------------------------------------

    def _on_move(self, dx: int) -> None:
        if dx == 0:
            return
        area = self._screen_rect()
        margin = self.cfg.wander_margin
        new_x = self.x() + dx

        # 撞墙判定：留出 margin 的呼吸空间，而不是紧贴边缘才掉头
        if new_x < area.left() + margin or new_x > area.right() - self.width() - margin:
            self.brain.on_walk_blocked()
            return

        self.move(new_x, self.y())

    # -- 绘制 -------------------------------------------------------------

    def paintEvent(self, event) -> None:      # noqa: N802  (Qt 命名约定)
        pm = self.animator.pixmap()
        if pm is None or pm.isNull():
            return

        # 朝左时水平镜像。用 Transform 而不是准备两套图，省一半美术资源。
        if self.brain.facing < 0:
            pm = pm.transformed(QTransform().scale(-1, 1))

        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, pm)
        painter.end()

    # -- 鼠标交互 ---------------------------------------------------------

    def mousePressEvent(self, event) -> None:      # noqa: N802
        if event.button() == Qt.LeftButton:
            # 关键：存的是鼠标全局坐标与窗口左上角的差值
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self.brain.on_drag_start()
            event.accept()

    def mouseMoveEvent(self, event) -> None:       # noqa: N802
        if self._drag_offset is None:
            return
        self.move(event.globalPosition().toPoint() - self._drag_offset)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:    # noqa: N802
        if self._drag_offset is not None:
            self._drag_offset = None
            self._clamp_to_screen()
            self.brain.on_drag_end()
            event.accept()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        """双击是一个"交互动作"的占位。完整版在这里接摸头/跳跃等分支。"""
        if event.button() == Qt.LeftButton:
            self.animator.play("fall", restart=True)
            event.accept()

    # -- 右键菜单 + 托盘 ---------------------------------------------------

    def contextMenuEvent(self, event) -> None:     # noqa: N802
        menu = QMenu(self)
        act_pause = QAction("暂停走动", self)
        act_pause.triggered.connect(self._toggle_pause)
        menu.addAction(act_pause)
        menu.addSeparator()
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(QApplication.quit)
        menu.addAction(act_quit)
        menu.exec(event.globalPos())

    def _toggle_pause(self) -> None:
        if self.brain.running:
            self.brain.set_running(False)
            self.animator.stop()
        else:
            self.brain.set_running(True)
            self.animator.play("idle", restart=True)


class TrayController(QObject):
    """托盘图标：桌宠被拖到看不见的地方时，仍然有办法操作它。"""

    def __init__(self, app: QApplication, pet: PetWindow) -> None:
        super().__init__()
        self.pet = pet
        icon = pet.animator.pixmap() or QPixmap(32, 32)

        self.tray = QSystemTrayIcon(QIcon(icon), self)
        menu = QMenu()
        menu.addAction("显示 / 隐藏").triggered.connect(self._toggle_visible)
        menu.addAction("回到屏幕中央").triggered.connect(self._recenter)
        menu.addSeparator()
        menu.addAction("退出").triggered.connect(app.quit)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("桌宠骨架")
        self.tray.show()

    def _toggle_visible(self) -> None:
        self.pet.setVisible(not self.pet.isVisible())

    def _recenter(self) -> None:
        self.pet.recenter()
        self.pet.show()


# ============================================================================
# 入口
# ============================================================================

def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)   # 有托盘时不能靠关窗退出

    root = Path(__file__).parent
    cfg = PetConfig.load(root / "pet_config.json")

    pet = PetWindow(cfg, root / "assets")
    pet.show()

    tray = TrayController(app, pet)        # noqa: F841  保持引用，否则会被回收
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
