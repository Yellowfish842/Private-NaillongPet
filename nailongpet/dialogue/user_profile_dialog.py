"""用户头像对话框：新用户初始化 + 点击头像换头像。

两个形态（同一个对话框）：
- 初始化（first_time=True）：新建用户首次使用时弹出，选一张初始头像
  （吴彦祖 / 刘亦菲），点「确定」后写入配置——此后不再自动更改。
- 更换（first_time=False）：点击侧栏头像弹出，可换内置预设或从本机
  选一张图片。

对外：
    if ensure_user_profile(parent):        # 新用户初始化（幂等）
        ...
    dlg = AvatarPickerDialog(parent)       # 换头像
    if dlg.exec_() and dlg.chosen_path:
        ...
"""
import shutil
from pathlib import Path

from PyQt5.QtCore import Qt, QSize
from PyQt5.QtGui import QPixmap, QImage
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
    QFrame, QStackedWidget, QScrollArea,
)

try:
    from . import avatar as avatar_mod
    from .ui_kit import apply_chat_style, TitleBar
except ImportError:  # 被当成普通脚本运行
    import avatar as avatar_mod
    from ui_kit import apply_chat_style, TitleBar

# 选中卡片的高亮（金褐描边 + 淡金底），未选中为奶白底
_CARD_SS = (
    "QFrame#avatarCard{{background:{}; border:{} solid {}; border-radius:12px;}}"
).format


class _AvatarCard(QFrame):
    """一张可选头像卡：圆角照片 + 名字，点选高亮。"""

    def __init__(self, name, photo_path, on_pick, parent=None):
        super().__init__(parent)
        self.setObjectName("avatarCard")
        self._name = name
        self._photo = str(photo_path)
        self._on_pick = on_pick
        self._selected = False
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 8)
        lay.setSpacing(6)
        pic = QLabel()
        pm = QPixmap(self._photo)
        if not pm.isNull():
            pm = pm.scaled(96, 96, Qt.KeepAspectRatioByExpanding,
                           Qt.SmoothTransformation)
            pm = pm.copy((pm.width() - 96) // 2, (pm.height() - 96) // 2,
                         96, 96)
        pic.setPixmap(pm)
        pic.setFixedSize(96, 96)
        pic.setAlignment(Qt.AlignCenter)
        pic.setStyleSheet(
            "border:1px solid #f0e2b6; border-radius:14px;"
            "background:#ffffff;")
        lay.addWidget(pic, 0, Qt.AlignCenter)
        lab = QLabel(name)
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet(
            "font-size:12px; font-weight:600; color:#8a5a12;"
            "border:none; background:transparent;")
        lay.addWidget(lab, 0, Qt.AlignCenter)
        self._apply_style()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._on_pick(self)
        super().mouseReleaseEvent(e)

    @property
    def name(self):
        return self._name

    @property
    def photo_path(self):
        return self._photo

    def set_selected(self, on):
        self._selected = bool(on)
        self._apply_style()

    def _apply_style(self):
        if self._selected:
            self.setStyleSheet(_CARD_SS("#fff3cf", "2px", "#e0a92f"))
        else:
            self.setStyleSheet(_CARD_SS("#fffdf5", "1px", "#e8dcb8"))


class AvatarPickerDialog(QDialog):
    """选头像：预设照片卡（吴彦祖/刘亦菲）+（更换模式下）本机图片。"""

    def __init__(self, parent=None, first_time=False):
        super().__init__(parent)
        apply_chat_style(self)
        self._first_time = bool(first_time)
        self.chosen_path = None        # 对外：确定后生效的头像文件路径
        self._cards = []
        self._picked = None            # 当前选中的 _AvatarCard

        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setMinimumWidth(380)

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        bar = TitleBar("挑一张初始头像" if self._first_time else "换个头像")
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setToolTip("关闭窗口")
        btn_close.clicked.connect(self.close)
        bar.add_button(btn_close)
        root.addWidget(bar)

        body = QFrame()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 8, 18, 6)
        lay.setSpacing(10)
        root.addWidget(body, 1)

        hint = QLabel(
            "选一张做你的头像，点「确定」后就是它啦（以后点侧栏头像随时能换）"
            if self._first_time else
            "点一张换上，或从本机选一张喜欢的图片。")
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        # 预设照片卡行
        row = QHBoxLayout()
        row.setSpacing(14)
        for name, photo in avatar_mod.PRESET_AVATARS:
            card = _AvatarCard(name, photo, self._on_card_picked)
            self._cards.append(card)
            row.addWidget(card)
        row.addStretch(1)
        lay.addLayout(row)

        # 更换模式：本机图片入口（初始化只给两张预设，保持「二选一」语义）
        if not self._first_time:
            btn_local = QPushButton("从本机选一张图片…")
            btn_local.setProperty("role", "ghost")
            btn_local.setIcon(_icon_from_theme("image"))
            btn_local.setCursor(Qt.PointingHandCursor)
            btn_local.setToolTip("选择本机图片作为头像（自动居中裁成方形）")
            btn_local.clicked.connect(self._pick_local)
            lay.addWidget(btn_local)

        # 状态行（本地图片预览 / 提示）
        self._lbl_preview = QLabel("")
        self._lbl_preview.setProperty("role", "hint")
        self._lbl_preview.setWordWrap(True)
        lay.addWidget(self._lbl_preview)

        lay.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self._btn_ok = QPushButton("确定")
        self._btn_ok.setDefault(True)
        self._btn_ok.setToolTip(
            "确认这张头像（新用户初始化后不再自动更改）")
        self._btn_ok.clicked.connect(self._confirm)
        btns.addWidget(self._btn_ok)
        lay.addLayout(btns)

        # 初始化模式预选第一张（吴彦祖），避免空选卡死
        if self._cards:
            self._on_card_picked(self._cards[0])

    # ---------- 交互 ----------
    def _on_card_picked(self, card):
        self._picked = card
        for c in self._cards:
            c.set_selected(c is card)
        self._lbl_preview.setText("已选：%s" % card.name)
        self.chosen_path = card.photo_path

    def _pick_local(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择头像图片", str(Path.home()),
            "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*)")
        if not path:
            return
        # 先读图校验，再拷贝进配置目录（防原图移动后头像失效）
        img = QImage(path)
        if img.isNull():
            self._lbl_preview.setText("这张图读不出来，换一张试试？")
            return
        dst_dir = avatar_mod.user_avatars_store_dir()
        dst = dst_dir / ("user_avatar" + Path(path).suffix.lower())
        try:
            shutil.copyfile(path, dst)
        except OSError:
            dst = Path(path)   # 拷贝失败直接引用原文件
        for c in self._cards:
            c.set_selected(False)
        self._picked = None
        self.chosen_path = str(dst)
        self._lbl_preview.setText("已选：本机图片 %s" % Path(path).name)

    def _confirm(self):
        if self.chosen_path and avatar_mod.set_user_avatar(self.chosen_path):
            self.accept()
        else:
            self._lbl_preview.setText("头像没设置成功，再试一次？")


def ensure_user_profile(parent=None):
    """新用户初始化（幂等）：未确认过头像时弹一次初始化对话框。

    返回 True = 头像已确认（原本就绪或本次确定）；False = 用户关掉了
    （本次运行内不再打扰，聊天气泡先回落默认头像）。
    """
    if avatar_mod.user_profile_ready():
        return True
    dlg = AvatarPickerDialog(parent, first_time=True)
    return bool(dlg.exec_() == QDialog.Accepted)


def _icon_from_theme(name):
    """icons 模块的懒加载包装（避免循环依赖时的兜底）。"""
    try:
        from . import icons
        return icons.icon(name, "#c8860d", 14)
    except ImportError:
        import icons
        return icons.icon(name, "#c8860d", 14)
    except Exception:
        from PyQt5.QtGui import QIcon
        return QIcon()
