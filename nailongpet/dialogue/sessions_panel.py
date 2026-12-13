from __future__ import annotations

import time

from PyQt5.QtCore import QEvent, QSize, Qt, QTimer
from PyQt5.QtGui import QCursor, QIcon
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from ..colors import PALETTE
from . import ai_config
from . import avatar as avatar_mod
from . import icons

# 两套皮肤只在颜色/图标/密度上不同，控件树共用一份。
_SKINS = {
    "classic": {
        "icon_buttons": True,
        "item_avatar": True,
        "hover_bg": True,
        "button_size": (20, 20),
        "button_ink": PALETTE["hint"],
        "title_color": PALETTE["link"],
        "title_color_idle": "#33415e",
        "sub_color": "#b09a70",
        "label_style": (
            "color:#d97a2b; font-size:9px; background:#fdf1e2;"
            "border:1px solid #f3d9b6; border-radius:6px; padding:0 4px;"),
        "title_style": "font-weight:600; font-size:12px; border:none; color:%s;",
        "sub_style": "color:%s; font-size:10px; border:none; background:transparent;",
        "edit_style": (
            "font-size:12px; border:1px solid #e0a92f; border-radius:4px;"
            "padding:1px 3px; background:white;"),
        "delete_confirm_style": (
            "QToolButton{color:#a2402c; font-size:9px;"
            "background:#f6e2dc; border:1px solid #e0b9ae;"
            "border-radius:6px; padding:0 2px;}"),
    },
    "minimal": {
        "icon_buttons": False,
        "item_avatar": False,
        "hover_bg": False,
        "button_size": (36, 20),
        "button_ink": "",
        "title_color": "",
        "title_color_idle": "",
        "sub_color": "",
        "label_style": "",
        "title_style": "",
        "sub_style": "",
        "edit_style": "",
        "delete_confirm_style": "",
    },
}


def _skin(theme=None):
    name = theme if theme in _SKINS else ai_config.chat_theme()
    return name, _SKINS[name]


def _fmt_time(ts):
    try:
        lt = time.localtime(ts or 0)
        now = time.localtime()
        if lt[:3] == now[:3]:
            return "今天 %02d:%02d" % (lt[3], lt[4])
        return "%d月%d日 %02d:%02d" % (lt[1], lt[2], lt[3], lt[4])
    except Exception:
        return ""


def _short(title, limit=14):
    t = (title or "").strip()
    return (t if len(t) <= limit else t[:limit] + "…") or "未命名对话"


class _ClickableLabel(QLabel):

    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self._on_click = on_click
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._on_click:
            self._on_click()
        super().mouseReleaseEvent(e)


class _SessionItem(QWidget):

    def __init__(self, title, sub, active, on_rename, on_delete, label="",
                 desc="", on_export=None, skin=None):
        super().__init__()
        self._skin = skin or _SKINS["minimal"]
        self._title_raw = (title or "").strip()
        self._on_rename = on_rename
        self._on_delete = on_delete
        self._on_export = on_export
        self._active = bool(active)
        self._delete_armed = False
        self._sub_time = sub
        self._sub_desc = (desc or "").strip() or "人设简介生成中…"
        self.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 3, 2, 3)
        lay.setSpacing(1)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(5)
        if self._skin["item_avatar"]:
            icon = QLabel()
            icon.setPixmap(avatar_mod.rounded_pixmap(26))
            icon.setFixedSize(26, 26)
            icon.setStyleSheet("border:none; background:transparent;")
            row1.addWidget(icon)
            row1.addSpacing(1)
        self._lbl_title = QLabel(("● " if active else "") + _short(title))
        if self._skin["title_style"]:
            self._lbl_title.setStyleSheet(
                self._skin["title_style"]
                % (self._skin["title_color"] if active
                   else self._skin["title_color_idle"]))
        row1.addWidget(self._lbl_title, 1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(3 if self._skin["icon_buttons"] else 6)
        if (label or "").strip():
            lbl = QLabel(_short(label, 10))
            if self._skin["label_style"]:
                lbl.setStyleSheet(self._skin["label_style"])
            row2.addWidget(lbl)
        self._lbl_sub = QLabel(sub)
        if self._skin["sub_style"]:
            self._lbl_sub.setStyleSheet(
                self._skin["sub_style"] % self._skin["sub_color"])
        row2.addWidget(self._lbl_sub, 1)
        self._btn_rename = self._tool_button("改名", "pencil")
        self._btn_rename.setToolTip("重命名这个对话（回车确认，Esc 取消）")
        self._btn_rename.clicked.connect(self.start_edit)
        row2.addWidget(self._btn_rename)
        self._btn_delete = self._tool_button("删除", "trash")
        self._btn_delete.setToolTip("删除这个对话（点一次后 3 秒内再点确认）")
        self._btn_delete.clicked.connect(self._on_delete_clicked)
        row2.addWidget(self._btn_delete)
        self._btn_export = self._tool_button("导出", "download")
        self._btn_export.setToolTip("把这个对话导出成 Markdown 文件（下载目录）")
        self._btn_export.setVisible(False)
        self._btn_export.clicked.connect(self._on_export_clicked)
        row2.addWidget(self._btn_export)
        lay.addLayout(row2)

        self._edit = QLineEdit(self._title_raw)
        if self._skin["edit_style"]:
            self._edit.setStyleSheet(self._skin["edit_style"])
        self._edit.setMaxLength(30)
        self._edit.hide()
        self._edit.returnPressed.connect(self._commit)
        self._edit.installEventFilter(self)
        lay.addWidget(self._edit)
        self.editing = False
        self._set_hover(False)

    def _tool_button(self, text, icon_name):
        btn = QToolButton()
        btn.setAutoRaise(True)
        if self._skin["icon_buttons"]:
            ink = self._skin["button_ink"]
            btn.setIcon(icons.icon(icon_name, ink, 13))
            btn.setIconSize(QSize(13, 13))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(btn.toolTip() or text)
        else:
            btn.setText(text)
        w, h = self._skin["button_size"]
        btn.setFixedSize(w, h)
        return btn

    def _restore_delete_button(self):
        if self._skin["icon_buttons"]:
            self._btn_delete.setText("")
            self._btn_delete.setIcon(
                icons.icon("trash", self._skin["button_ink"], 13))
        else:
            self._btn_delete.setText("删除")
        self._btn_delete.setFixedWidth(self._skin["button_size"][0])
        self._btn_delete.setStyleSheet("")

    def enterEvent(self, event):
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        self._set_hover(False)
        super().leaveEvent(event)

    def _set_hover(self, on):
        if self._skin["hover_bg"]:
            if on:
                bg = "#ffedb3" if self._active else "#fff4d6"
                self.setStyleSheet(
                    "background:%s; border-radius:8px;" % bg)
            else:
                self.setStyleSheet("background:transparent;")
        if not self.editing:
            self._lbl_sub.setText(
                self._sub_desc if on else self._sub_time)
            self._btn_rename.setVisible(on)
            self._btn_delete.setVisible(on)
            if self._on_export is not None:
                self._btn_export.setVisible(on)

    def _on_export_clicked(self):
        if self._on_export is not None:
            self._on_export()

    def _on_delete_clicked(self):
        if not self._delete_armed:
            self._delete_armed = True
            self._btn_delete.setIcon(QIcon())
            self._btn_delete.setText("确认?")
            self._btn_delete.setFixedWidth(38)
            if self._skin["delete_confirm_style"]:
                self._btn_delete.setStyleSheet(
                    self._skin["delete_confirm_style"])
            QTimer.singleShot(3000, self._reset_delete_arm)
            return
        self._delete_armed = False
        QTimer.singleShot(0, self._on_delete)

    def _reset_delete_arm(self):
        try:
            if not self._delete_armed:
                return
            self._delete_armed = False
            self._restore_delete_button()
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        if obj is self._edit and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self._cancel()
                return True
        return super().eventFilter(obj, event)

    def start_edit(self):
        if self.editing:
            return
        self.editing = True
        self._lbl_title.hide()
        self._btn_rename.hide()
        self._btn_delete.hide()
        self._edit.setText(self._title_raw)
        self._edit.show()
        self._edit.selectAll()
        self._edit.setFocus()

    def _cancel(self):
        self.editing = False
        self._edit.hide()
        self._lbl_title.show()
        self._btn_rename.show()
        self._btn_delete.show()

    def _commit(self):
        text = self._edit.text().strip()[:30]
        if text and text != self._title_raw:
            self._on_rename(text)
            return
        self._cancel()


class SessionsSidebar(QStackedWidget):
    WIDTH_COLLAPSED = 44
    WIDTH_EXPANDED = 212

    def __init__(self, parent, chat, theme=None):
        super().__init__(parent)
        self._chat = chat
        self._theme, self._skin = _skin(theme)
        self._active_id = None
        self._build_collapsed()
        self._build_expanded()
        self.setCurrentIndex(0)

    def _build_collapsed(self):
        classic = self._skin["icon_buttons"]
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4 if classic else 2, 8 if classic else 6,
                               4 if classic else 2, 8 if classic else 6)
        lay.setSpacing(6)
        self._btn_user_mini = QToolButton()
        self._btn_user_mini.setToolTip("我 · 点击换个头像")
        self._btn_user_mini.setFixedSize(36, 36)
        if classic:
            self._btn_user_mini.setCursor(Qt.PointingHandCursor)
            self._btn_user_mini.setStyleSheet(
                ("QToolButton{background:%s; border:1px solid %s;"
                 "border-radius:18px; padding:1px;}")
                % (PALETTE["paper"], PALETTE["border"]))
        self._btn_user_mini.clicked.connect(self._change_avatar)
        lay.addWidget(self._btn_user_mini, 0, Qt.AlignHCenter)
        self._refresh_user_mini()
        btn = self._rail_button("历史", "clock", "展开对话历史",
                                self.set_expanded_on, classic)
        lay.addWidget(btn)
        lay.addStretch(1)
        btn_set = self._rail_button(
            "设置", "gear",
            "设置：接口账号（API Key）接入与账号库管理（所有奶龙共用）"
            if not classic else
            "设置：API 接入与账号库管理（所有奶龙共用）",
            lambda: self._chat.open_settings(), classic)
        lay.addWidget(btn_set)
        self.addWidget(page)

    def _rail_button(self, text, icon_name, tip, slot, classic):
        btn = QToolButton()
        btn.setText(text)
        if classic:
            btn.setIcon(icons.icon(icon_name, PALETTE["icon"], 18))
            btn.setIconSize(QSize(18, 18))
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setProperty("role", "ghost")
            btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setFixedSize(36, 64 if classic else 32)
        btn.clicked.connect(slot)
        return btn

    def _build_expanded(self):
        classic = self._skin["icon_buttons"]
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 6, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(5)
        if classic:
            ic = QLabel()
            ic.setPixmap(icons.pixmap("clock", PALETTE["icon"], 14))
            ic.setFixedSize(14, 14)
            ic.setStyleSheet("border:none; background:transparent;")
            head.addWidget(ic)
        title = QLabel("对话历史")
        if classic:
            title.setStyleSheet(
                "font-weight:700; font-size:13px; border:none; color:%s;"
                % PALETTE["title"])
        head.addWidget(title, 1)
        btn_fold = QToolButton()
        btn_fold.setText("⟨")
        btn_fold.setAutoRaise(True)
        btn_fold.setFixedSize(20, 20)
        btn_fold.setToolTip("收起侧栏")
        if classic:
            btn_fold.setCursor(Qt.PointingHandCursor)
            btn_fold.setProperty("role", "bare")
        btn_fold.clicked.connect(self.set_expanded_off)
        head.addWidget(btn_fold)
        lay.addLayout(head)

        btn_new = QPushButton("＋ 新建对话")
        btn_new.setToolTip("创建一个新对话（先选人设）")
        if classic:
            btn_new.setCursor(Qt.PointingHandCursor)
        btn_new.clicked.connect(lambda: self._chat._sidebar_new())
        lay.addWidget(btn_new)

        self._list = QListWidget()
        if classic:
            self._list.setStyleSheet(
                "QListWidget{background:transparent; border:none;}"
                "QListWidget::item{padding:2px; border-radius:8px;}"
                "QListWidget::item:selected{background:#ffedb3;}")
        self._list.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self._list, 1)

        user_card = QFrame()
        user_card.setObjectName("userCard")
        if classic:
            user_card.setStyleSheet(
                ("QFrame#userCard{background:%s;"
                 "border:1px solid %s; border-radius:10px;}")
                % (PALETTE["paper"], PALETTE["bubble_ai_edge"]))
        else:
            user_card.setFrameShape(QFrame.StyledPanel)
        u = QHBoxLayout(user_card)
        u.setContentsMargins(8, 6, 8, 6)
        u.setSpacing(8)
        self._btn_user = _ClickableLabel(self._change_avatar)
        self._btn_user.setToolTip("点击换个头像")
        self._refresh_user_card()
        self._btn_user.setObjectName("userAvatar")
        u.addWidget(self._btn_user)
        col = QVBoxLayout()
        col.setSpacing(0)
        lab_me = QLabel("我")
        lab_tip = QLabel("点头像换一换")
        if classic:
            lab_me.setStyleSheet(
                "font-weight:700; font-size:12px; border:none; color:#6b4a00;"
                "background:transparent;")
            lab_tip.setStyleSheet(
                "font-size:9px; border:none; color:%s;"
                "background:transparent;" % PALETTE["hint"])
        col.addWidget(lab_me)
        col.addWidget(lab_tip)
        u.addLayout(col, 1)
        lay.addWidget(user_card)
        self._user_card = user_card

        btn_set2 = QToolButton()
        btn_set2.setText("设置" if classic else "⚙ 设置")
        btn_set2.setAutoRaise(True)
        if classic:
            btn_set2.setIcon(icons.icon("gear", PALETTE["icon"], 15))
            btn_set2.setIconSize(QSize(15, 15))
            btn_set2.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            btn_set2.setProperty("role", "ghost")
            btn_set2.setCursor(Qt.PointingHandCursor)
        btn_set2.setToolTip(
            "设置：API 接入与账号库管理（所有奶龙共用）" if classic else
            "设置：接口账号（API Key）接入与账号库管理（所有奶龙共用）")
        btn_set2.clicked.connect(lambda: self._chat.open_settings())
        lay.addWidget(btn_set2, 0, Qt.AlignLeft)
        self.addWidget(page)

    def _change_avatar(self):
        from .user_profile_dialog import AvatarPickerDialog
        dlg = AvatarPickerDialog(self, first_time=False)
        if dlg.exec_() and dlg.chosen_path:
            self._refresh_user_card()
            self._refresh_user_mini()
            if hasattr(self._chat, "_on_user_avatar_changed"):
                self._chat._on_user_avatar_changed()

    def _refresh_user_card(self):
        if getattr(self, "_btn_user", None) is None:
            return
        pm = avatar_mod.user_rounded_pixmap(30)
        if not pm.isNull():
            self._btn_user.setPixmap(pm)
            self._btn_user.setFixedSize(30, 30)
            self._btn_user.setStyleSheet(
                ("border:1px solid #e0a92f; border-radius:15px;"
                 "background:%s;" % PALETTE["card"])
                if self._skin["icon_buttons"] else "")

    def _refresh_user_mini(self):
        if getattr(self, "_btn_user_mini", None) is None:
            return
        pm = avatar_mod.user_rounded_pixmap(28)
        if not pm.isNull():
            self._btn_user_mini.setIcon(QIcon(pm))
            self._btn_user_mini.setIconSize(QSize(26, 26))

    def refresh_user(self):
        self._refresh_user_card()
        self._refresh_user_mini()

    def is_expanded(self):
        return self.currentIndex() == 1

    def set_expanded_on(self):
        self.setCurrentIndex(1)
        self._chat._sidebar_resized()

    def set_expanded_off(self):
        self.setCurrentIndex(0)
        self._chat._sidebar_resized()

    def _on_item_clicked(self, item):
        widget = self._list.itemWidget(item)
        if isinstance(widget, _SessionItem) and widget.editing:
            widget._commit()
            return
        sid = item.data(Qt.UserRole)
        if sid and sid != self._active_id:
            self._chat._sidebar_switch(sid)

    def refresh(self, sessions, active_id):
        self._active_id = active_id
        self._list.clear()
        for s in sessions:
            title = (s.get("title") or "").strip()
            n = len(s.get("messages") or [])
            sub = "%d 条消息 · %s" % (n, _fmt_time(s.get("updated")))
            item = QListWidgetItem()
            item.setData(Qt.UserRole, s.get("id"))
            item.setSizeHint(QSize(190, 52))
            self._list.addItem(item)
            widget = _SessionItem(
                title, sub, s.get("id") == active_id,
                on_rename=lambda text, sid=s.get("id"):
                    self._chat._sidebar_rename(sid, text),
                on_delete=lambda sid=s.get("id"):
                    self._chat._sidebar_delete(sid),
                label=s.get("persona_label") or "",
                desc=s.get("persona_desc") or "",
                on_export=(lambda sid=s.get("id"):
                           self._chat._sidebar_export(sid))
                if hasattr(self._chat, "_sidebar_export") else None,
                skin=self._skin)
            self._list.setItemWidget(item, widget)
        if sessions:
            for i in range(self._list.count()):
                if self._list.item(i).data(Qt.UserRole) == active_id:
                    self._list.setCurrentRow(i)
                    break
