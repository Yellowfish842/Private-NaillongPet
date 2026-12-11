from PyQt5.QtCore import Qt, QSize, QTimer
from PyQt5.QtGui import QCursor, QIcon
from PyQt5.QtWidgets import (
    QStackedWidget, QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QPushButton, QLabel, QLineEdit, QToolButton, QFrame)

import time

from . import avatar as avatar_mod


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
                 desc="", on_export=None):
        super().__init__()
        self._title_raw = (title or "").strip()
        self._on_rename = on_rename
        self._on_delete = on_delete
        self._on_export = on_export
        self._active = bool(active)
        self._delete_armed = False
        self._sub_time = sub
        self._sub_desc = (desc or "").strip() or "人设简介生成中…"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 3, 2, 3)
        lay.setSpacing(1)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(5)
        self._lbl_title = QLabel(("● " if active else "") + _short(title))
        row1.addWidget(self._lbl_title, 1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)
        if (label or "").strip():
            lbl = QLabel(_short(label, 10))
            row2.addWidget(lbl)
        self._lbl_sub = QLabel(sub)
        row2.addWidget(self._lbl_sub, 1)
        self._btn_rename = QToolButton()
        self._btn_rename.setText("改名")
        self._btn_rename.setAutoRaise(True)
        self._btn_rename.setFixedSize(36, 20)
        self._btn_rename.setToolTip("重命名这个对话（回车确认，Esc 取消）")
        self._btn_rename.clicked.connect(self.start_edit)
        row2.addWidget(self._btn_rename)
        self._btn_delete = QToolButton()
        self._btn_delete.setText("删除")
        self._btn_delete.setAutoRaise(True)
        self._btn_delete.setFixedSize(36, 20)
        self._btn_delete.setToolTip("删除这个对话（点一次后 3 秒内再点确认）")
        self._btn_delete.clicked.connect(self._on_delete_clicked)
        row2.addWidget(self._btn_delete)
        self._btn_export = QToolButton()
        self._btn_export.setText("导出")
        self._btn_export.setAutoRaise(True)
        self._btn_export.setFixedSize(36, 20)
        self._btn_export.setToolTip("把这个对话导出成 Markdown 文件（下载目录）")
        self._btn_export.setVisible(False)
        self._btn_export.clicked.connect(self._on_export_clicked)
        row2.addWidget(self._btn_export)
        lay.addLayout(row2)

        self._edit = QLineEdit(self._title_raw)
        self._edit.setMaxLength(30)
        self._edit.hide()
        self._edit.returnPressed.connect(self._commit)
        self._edit.installEventFilter(self)
        lay.addWidget(self._edit)
        self.editing = False
        self._set_hover(False)

    def enterEvent(self, event):
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        self._set_hover(False)
        super().leaveEvent(event)

    def _set_hover(self, on):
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
            self._btn_delete.setText("确认?")
            self._btn_delete.setFixedWidth(38)
            self._btn_delete.setStyleSheet("")
            QTimer.singleShot(3000, self._reset_delete_arm)
            return
        self._delete_armed = False
        QTimer.singleShot(0, self._on_delete)

    def _reset_delete_arm(self):
        try:
            if not self._delete_armed:
                return
            self._delete_armed = False
            self._btn_delete.setText("删除")
            self._btn_delete.setFixedWidth(36)
            self._btn_delete.setStyleSheet("")
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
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

    def __init__(self, parent, chat):
        super().__init__(parent)
        self._chat = chat
        self._active_id = None
        self._build_collapsed()
        self._build_expanded()
        self.setCurrentIndex(0)

    def _build_collapsed(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(2, 6, 2, 6)
        lay.setSpacing(6)
        self._btn_user_mini = QToolButton()
        self._btn_user_mini.setToolTip("我 · 点击换个头像")
        self._btn_user_mini.setFixedSize(36, 36)
        self._btn_user_mini.clicked.connect(self._change_avatar)
        lay.addWidget(self._btn_user_mini, 0, Qt.AlignHCenter)
        self._refresh_user_mini()
        btn = QToolButton()
        btn.setText("历史")
        btn.setToolTip("展开对话历史")
        btn.setFixedSize(36, 32)
        btn.clicked.connect(self.set_expanded_on)
        lay.addWidget(btn)
        lay.addStretch(1)
        btn_set = QToolButton()
        btn_set.setText("设置")
        btn_set.setToolTip("设置：接口账号（API Key）接入与账号库管理（所有奶龙共用）")
        btn_set.setFixedSize(36, 32)
        btn_set.clicked.connect(lambda: self._chat.open_settings())
        lay.addWidget(btn_set)
        self.addWidget(page)

    def _build_expanded(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 6, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(5)
        title = QLabel("对话历史")
        head.addWidget(title, 1)
        btn_fold = QToolButton()
        btn_fold.setText("⟨")
        btn_fold.setAutoRaise(True)
        btn_fold.setFixedSize(20, 20)
        btn_fold.setToolTip("收起侧栏")
        btn_fold.clicked.connect(self.set_expanded_off)
        head.addWidget(btn_fold)
        lay.addLayout(head)

        btn_new = QPushButton("＋ 新建对话")
        btn_new.setToolTip("创建一个新对话（先选人设）")
        btn_new.clicked.connect(lambda: self._chat._sidebar_new())
        lay.addWidget(btn_new)

        self._list = QListWidget()
        self._list.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self._list, 1)

        user_card = QFrame()
        user_card.setObjectName("userCard")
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
        col.addWidget(lab_me)
        col.addWidget(lab_tip)
        u.addLayout(col, 1)
        lay.addWidget(user_card)

        btn_set2 = QToolButton()
        btn_set2.setText("⚙ 设置")
        btn_set2.setAutoRaise(True)
        btn_set2.setToolTip("设置：接口账号（API Key）接入与账号库管理（所有奶龙共用）")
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
            self._btn_user.setStyleSheet("")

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
            item.setSizeHint(QSize_hint())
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
                if hasattr(self._chat, "_sidebar_export") else None)
            self._list.setItemWidget(item, widget)
        if sessions:
            for i in range(self._list.count()):
                if self._list.item(i).data(Qt.UserRole) == active_id:
                    self._list.setCurrentRow(i)
                    break


def QSize_hint():
    from PyQt5.QtCore import QSize
    return QSize(190, 52)
