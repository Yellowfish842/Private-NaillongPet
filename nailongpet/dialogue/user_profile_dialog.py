import shutil
from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPixmap, QImage
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
    QFrame,
)

from ..colors import PALETTE
from . import avatar as avatar_mod
from .ui_kit import TitleBar, apply_chat_style

_CARD_SS = (
    "QFrame#avatarCard{{background:{}; border:{} solid {}; border-radius:12px;}}"
).format


class _AvatarCard(QFrame):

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
            ("border:1px solid %s; border-radius:14px;"
             "background:%s;")
            % (PALETTE["bubble_ai_edge"], PALETTE["card"]))
        lay.addWidget(pic, 0, Qt.AlignCenter)
        lab = QLabel(name)
        lab.setAlignment(Qt.AlignCenter)
        lab.setStyleSheet(
            ("font-size:12px; font-weight:600; color:%s;"
             "border:none; background:transparent;") % PALETTE["title"])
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
            self.setStyleSheet(_CARD_SS(PALETTE["paper2"], "2px", "#e0a92f"))
        else:
            self.setStyleSheet(_CARD_SS("#fffdf5", "1px", "#e8dcb8"))


class AvatarPickerDialog(QDialog):

    def __init__(self, parent=None, first_time=False):
        super().__init__(parent)
        apply_chat_style(self)
        self._first_time = bool(first_time)
        self.chosen_path = None
        self._cards = []

        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setMinimumWidth(380)

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 10)
        root.setSpacing(0)

        bar = TitleBar("挑一张初始头像" if self._first_time else "换个头像")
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

        row = QHBoxLayout()
        row.setSpacing(14)
        for name, photo in avatar_mod.PRESET_AVATARS:
            card = _AvatarCard(name, photo, self._on_card_picked)
            self._cards.append(card)
            row.addWidget(card)
        row.addStretch(1)
        lay.addLayout(row)

        default_card = None
        if not self._first_time:
            btn_local = QPushButton("从本机选一张图片…")
            btn_local.setProperty("role", "ghost")
            btn_local.setIcon(_icon_from_theme("image"))
            btn_local.setCursor(Qt.PointingHandCursor)
            btn_local.setToolTip("选择本机图片作为头像（自动居中裁成方形）")
            btn_local.clicked.connect(self._pick_local)
            lay.addWidget(btn_local)

            current = avatar_mod.user_avatar_path()
            if current is not None:
                presets = {Path(p).resolve() for _, p in avatar_mod.PRESET_AVATARS}
                if current.resolve() not in presets:
                    card = _AvatarCard("我的照片", current,
                                       self._on_card_picked)
                    self._cards.append(card)
                    row.insertWidget(0, card)
                    default_card = card
                else:
                    for c in self._cards:
                        if Path(c.photo_path).resolve() == current.resolve():
                            default_card = c
                            break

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

        if default_card is not None:
            self._on_card_picked(default_card)
            self._lbl_preview.setText("当前头像：%s" % default_card.name)
        elif self._cards and self._first_time:
            self._on_card_picked(self._cards[0])

    def _on_card_picked(self, card):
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
        img = QImage(path)
        if img.isNull():
            self._lbl_preview.setText("这张图读不出来，换一张试试？")
            return
        dst_dir = avatar_mod.user_avatars_store_dir()
        dst = dst_dir / ("user_avatar" + Path(path).suffix.lower())
        try:
            shutil.copyfile(path, dst)
        except OSError:
            dst = Path(path)
        for c in self._cards:
            c.set_selected(False)
        self.chosen_path = str(dst)
        self._lbl_preview.setText("已选：本机图片 %s" % Path(path).name)

    def _confirm(self):
        if self.chosen_path and avatar_mod.set_user_avatar(self.chosen_path):
            self.accept()
        else:
            self._lbl_preview.setText("头像没设置成功，再试一次？")


def ensure_user_profile(parent=None):
    if avatar_mod.user_profile_ready():
        return True
    dlg = AvatarPickerDialog(parent, first_time=True)
    return bool(dlg.exec_() == QDialog.Accepted)


def _icon_from_theme(name):
    try:
        from . import icons
        return icons.icon(name, PALETTE["icon"], 14)
    except Exception:
        from PyQt5.QtGui import QIcon
        return QIcon()
