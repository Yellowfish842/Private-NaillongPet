"""对话历史侧栏：豆包式左侧栏，可收起为窄条（奶龙黄主题）。

- 展开页：「＋新建对话」按钮 + 对话列表（当前对话高亮）+ 底部用户卡
  （头像 + 我，点击头像可换头像）；
- 每项行内操作：✏️ 行内编辑标题（替代会崩溃的弹窗输入框）、🗑 删除；
- 收起页：窄条按钮（顶部用户头像 + 历史），点击展开。
- 本组件只负责展示与行内编辑，切换/新建/删除的实际操作回调宿主
  （ChatWindow）执行，便于统一流式守卫与刷盘。
"""
from PyQt5.QtCore import Qt, QSize, QTimer
from PyQt5.QtGui import QCursor, QIcon
from PyQt5.QtWidgets import (
    QStackedWidget, QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QPushButton, QLabel, QLineEdit, QToolButton, QFrame)

import time

try:
    from . import avatar as avatar_mod
    from . import icons
except ImportError:  # 被当成普通脚本运行
    import avatar as avatar_mod
    import icons

# 悬停小按钮的统一图标色（浅棕，hover 时靠背景衬托）
_BTN_INK = "#b08d4f"
# 主题色（与 ui_kit 奶龙黄主题同源）
_INK_ACTIVE = "#a16207"     # 选中标题·琥珀
_INK_TITLE = "#33415e"      # 普通标题·蓝灰深（浅底上可读性优先）
_INK_SUB = "#b09a70"        # 副文本·浅棕
_HOVER_BG = "#fff4d6"       # 悬停底·淡奶黄
_ACTIVE_BG = "#ffedb3"      # 选中底·奶油黄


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
    """可点击的 QLabel（用户头像用）：点击触发回调。"""

    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self._on_click = on_click
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._on_click:
            self._on_click()
        super().mouseReleaseEvent(e)


class _SessionItem(QWidget):
    """对话卡：奶龙头像 + 标题 / 人设标签 + 副文本。

    悬停交互（用户需求）：鼠标进入时整卡背景加深、副文本从
    「N 条消息 · 时间」换成 AI 生成的 6 字左右人设简介、✏️ 重命名
    与 🗑 删除按钮浮现；移开恢复时间、藏起按钮。副文本是**换文案**
    而非隐藏——隐藏会让布局跳动（卡片被拉长，用户反馈）。
    删除按钮两段式确认（本项目真机弹窗不可靠）：第一次点击变
    「确认?」，3 秒内再点才真正删除。
    """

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
        self.setAttribute(Qt.WA_StyledBackground, True)  # 让 hover 背景生效
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 3, 2, 3)
        lay.setSpacing(1)

        # 第一行：圆角头像 + 标题
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(5)
        icon = QLabel()
        icon.setPixmap(avatar_mod.rounded_pixmap(26))
        icon.setFixedSize(26, 26)
        icon.setStyleSheet("border:none; background:transparent;")
        row1.addWidget(icon)
        row1.addSpacing(1)
        self._lbl_title = QLabel(("● " if active else "") + _short(title))
        self._lbl_title.setStyleSheet(
            "font-weight:600; font-size:12px; border:none; color:%s;"
            % (_INK_ACTIVE if active else _INK_TITLE))
        row1.addWidget(self._lbl_title, 1)
        lay.addLayout(row1)

        # 第二行：人设标签胶囊 + 副文本 + 行内按钮
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(3)
        if (label or "").strip():
            lbl = QLabel(_short(label, 10))
            # 人设标签：橙色点缀（奶龙黄主题的橙色眉标/胶囊同源）
            lbl.setStyleSheet(
                "color:#d97a2b; font-size:9px; background:#fdf1e2;"
                "border:1px solid #f3d9b6; border-radius:6px; padding:0 4px;")
            row2.addWidget(lbl)
        self._lbl_sub = QLabel(sub)
        self._lbl_sub.setStyleSheet(
            "color:%s; font-size:10px; border:none;"
            "background:transparent;" % _INK_SUB)
        row2.addWidget(self._lbl_sub, 1)
        self._btn_rename = QToolButton()
        self._btn_rename.setIcon(icons.icon("pencil", _BTN_INK, 13))
        self._btn_rename.setIconSize(QSize(13, 13))
        self._btn_rename.setAutoRaise(True)
        self._btn_rename.setCursor(Qt.PointingHandCursor)
        self._btn_rename.setFixedSize(20, 20)
        self._btn_rename.setToolTip("重命名这个对话（回车确认，Esc 取消）")
        self._btn_rename.clicked.connect(self.start_edit)
        row2.addWidget(self._btn_rename)
        self._btn_delete = QToolButton()
        self._btn_delete.setIcon(icons.icon("trash", _BTN_INK, 13))
        self._btn_delete.setIconSize(QSize(13, 13))
        self._btn_delete.setAutoRaise(True)
        self._btn_delete.setCursor(Qt.PointingHandCursor)
        self._btn_delete.setFixedSize(20, 20)
        self._btn_delete.setToolTip("删除这个对话（点一次后 3 秒内再点确认）")
        self._btn_delete.clicked.connect(self._on_delete_clicked)
        row2.addWidget(self._btn_delete)
        # 方案九 9.4：导出该对话为 Markdown 文件（hover 浮现，同上两个）
        self._btn_export = QToolButton()
        self._btn_export.setIcon(icons.icon("download", _BTN_INK, 13))
        self._btn_export.setIconSize(QSize(13, 13))
        self._btn_export.setAutoRaise(True)
        self._btn_export.setCursor(Qt.PointingHandCursor)
        self._btn_export.setFixedSize(20, 20)
        self._btn_export.setToolTip("把这个对话导出成 Markdown 文件（下载目录）")
        self._btn_export.setVisible(False)
        self._btn_export.clicked.connect(self._on_export_clicked)
        row2.addWidget(self._btn_export)
        lay.addLayout(row2)

        # 行内编辑框：默认隐藏
        self._edit = QLineEdit(self._title_raw)
        self._edit.setStyleSheet(
            "font-size:12px; border:1px solid #e0a92f; border-radius:4px;"
            "padding:1px 3px; background:white;")
        self._edit.setMaxLength(30)
        self._edit.hide()
        self._edit.returnPressed.connect(self._commit)
        self._edit.installEventFilter(self)
        lay.addWidget(self._edit)
        self.editing = False
        self._set_hover(False)              # 初始：显示时间、藏起按钮

    # ---------- 悬停：背景加深 + 副文本换文案（简介↔时间）+ 按钮切换 ----------
    def enterEvent(self, event):
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        # 鼠标移到卡片内的子控件（重命名/删除按钮、标签）上时，Qt 也会给
        # 父卡片报 Leave——立刻藏按钮 → 布局重排 → 鼠标下方又变回空白
        # → 触发 Enter → 按钮又出现……抖动循环，表现为「图标浮现很慢」。
        # 光标仍在整卡矩形内时（即在子控件上）保持 hover 不取消。
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        self._set_hover(False)
        super().leaveEvent(event)

    def _set_hover(self, on):
        if on:
            self.setStyleSheet(
                "background:%s; border-radius:8px;" % _ACTIVE_BG
                if self._active else
                "background:%s; border-radius:8px;" % _HOVER_BG)
        else:
            self.setStyleSheet("background:transparent;")
        # 编辑中不翻转文案/按钮可见性，避免打断行内编辑。
        # 副文本只换文案不隐藏：隐藏会让第二行塌掉、卡片高度跳动。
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

    # ---------- 删除：两段式确认（无弹窗） ----------
    def _on_delete_clicked(self):
        if not self._delete_armed:
            self._delete_armed = True
            self._btn_delete.setIcon(QIcon())   # 两段确认：图标让位给文字
            self._btn_delete.setText("确认?")
            self._btn_delete.setFixedWidth(38)
            self._btn_delete.setStyleSheet(
                "QToolButton{color:#a2402c; font-size:9px;"
                "background:#f6e2dc; border:1px solid #e0b9ae;"
                "border-radius:6px; padding:0 2px;}")
            QTimer.singleShot(3000, self._reset_delete_arm)
            return
        self._delete_armed = False
        # 宿主删除会话后刷新整个列表（本卡片与发送 clicked 信号的按钮
        # 一并销毁）。绝不能在 clicked 槽内同步执行——Qt 在信号槽中
        # 销毁发送者会 use-after-free 直接把程序带崩（真机实证）。
        # 用 0ms 定时器把删除推迟出当前信号调用栈。
        QTimer.singleShot(0, self._on_delete)

    def _reset_delete_arm(self):
        # 定时器触发时卡片可能已被删除（会话删除成功后列表刷新），
        # 访问 C++ 对象会抛 RuntimeError——静默放弃即可。
        try:
            if not self._delete_armed:
                return
            self._delete_armed = False
            self._btn_delete.setText("")
            self._btn_delete.setIcon(icons.icon("trash", _BTN_INK, 13))
            self._btn_delete.setFixedWidth(20)
            self._btn_delete.setStyleSheet("")
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
        if obj is self._edit and event.type() == QEvent.KeyPress:
            from PyQt5.QtGui import QKeyEvent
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
            self._on_rename(text)          # 宿主刷列表，本控件随之销毁
            return
        self._cancel()


class SessionsSidebar(QStackedWidget):
    """收起(窄条) / 展开(列表) 两页；refresh(sessions, active_id) 刷列表。"""

    WIDTH_COLLAPSED = 44
    WIDTH_EXPANDED = 212

    def __init__(self, parent, chat):
        super().__init__(parent)
        self._chat = chat
        self._active_id = None
        self._build_collapsed()
        self._build_expanded()
        self.setCurrentIndex(0)            # 默认收起

    # ---------- 窄条页 ----------
    def _build_collapsed(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 8, 4, 8)
        lay.setSpacing(6)
        # 用户头像（点击换头像）：窄条顶部
        self._btn_user_mini = QToolButton()
        self._btn_user_mini.setToolTip("我 · 点击换个头像")
        self._btn_user_mini.setCursor(Qt.PointingHandCursor)
        self._btn_user_mini.setFixedSize(36, 36)
        self._btn_user_mini.setStyleSheet(
            "QToolButton{background:#fffdf5; border:1px solid #e8c96a;"
            "border-radius:18px; padding:1px;}")
        self._btn_user_mini.clicked.connect(self._change_avatar)
        lay.addWidget(self._btn_user_mini, 0, Qt.AlignHCenter)
        self._refresh_user_mini()
        btn = QToolButton()
        btn.setText("历史")
        btn.setIcon(icons.icon("clock", "#c8860d", 18))
        btn.setIconSize(QSize(18, 18))
        btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn.setProperty("role", "ghost")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("展开对话历史")
        btn.setFixedSize(36, 64)
        btn.clicked.connect(self.set_expanded_on)
        lay.addWidget(btn)
        lay.addStretch(1)
        # 左下角「设置」入口（仿 DeepSeek 侧栏底部）：API 接入管理
        btn_set = QToolButton()
        btn_set.setText("设置")
        btn_set.setIcon(icons.icon("gear", "#c8860d", 18))
        btn_set.setIconSize(QSize(18, 18))
        btn_set.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        btn_set.setProperty("role", "ghost")
        btn_set.setCursor(Qt.PointingHandCursor)
        btn_set.setToolTip("设置：API 接入与账号库管理（所有奶龙共用）")
        btn_set.setFixedSize(36, 64)
        btn_set.clicked.connect(lambda: self._chat.open_settings())
        lay.addWidget(btn_set)
        self.addWidget(page)

    # ---------- 列表页 ----------
    def _build_expanded(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 8, 6, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(5)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("clock", "#c8860d", 14))
        ic.setFixedSize(14, 14)
        ic.setStyleSheet("border:none; background:transparent;")
        head.addWidget(ic)
        title = QLabel("对话历史")
        title.setStyleSheet("font-weight:700; font-size:13px; border:none;"
                            "color:#8a5a12;")
        head.addWidget(title, 1)
        btn_fold = QToolButton()
        btn_fold.setText("⟨")
        btn_fold.setAutoRaise(True)
        btn_fold.setCursor(Qt.PointingHandCursor)
        btn_fold.setFixedSize(20, 20)
        btn_fold.setToolTip("收起侧栏")
        btn_fold.clicked.connect(self.set_expanded_off)
        head.addWidget(btn_fold)
        lay.addLayout(head)

        btn_new = QPushButton("＋ 新建对话")
        btn_new.setCursor(Qt.PointingHandCursor)
        btn_new.setToolTip("创建一个新对话（先选人设）")
        btn_new.clicked.connect(lambda: self._chat._sidebar_new())
        lay.addWidget(btn_new)

        self._list = QListWidget()
        self._list.setStyleSheet(
            "QListWidget{background:transparent; border:none;}"
            "QListWidget::item{padding:2px; border-radius:8px;}"
            "QListWidget::item:selected{background:#ffedb3;}")
        self._list.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self._list, 1)

        # 用户卡：头像 + 「我」+ 换头像提示（点击头像弹出更换对话框）
        user_card = QFrame()
        user_card.setObjectName("userCard")
        user_card.setStyleSheet(
            "QFrame#userCard{background:#fffdf5;"
            "border:1px solid #f0e2b6; border-radius:10px;}")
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
        lab_me.setStyleSheet(
            "font-weight:700; font-size:12px; border:none; color:#6b4a00;"
            "background:transparent;")
        lab_tip = QLabel("点头像换一换")
        lab_tip.setStyleSheet(
            "font-size:9px; border:none; color:#b08d4f;"
            "background:transparent;")
        col.addWidget(lab_me)
        col.addWidget(lab_tip)
        u.addLayout(col, 1)
        lay.addWidget(user_card)
        self._user_card = user_card

        # 左下角「设置」入口（仿 DeepSeek 侧栏底部）：API 接入管理
        btn_set2 = QToolButton()
        btn_set2.setText("设置")
        btn_set2.setIcon(icons.icon("gear", "#c8860d", 15))
        btn_set2.setIconSize(QSize(15, 15))
        btn_set2.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        btn_set2.setAutoRaise(True)
        btn_set2.setProperty("role", "ghost")
        btn_set2.setCursor(Qt.PointingHandCursor)
        btn_set2.setToolTip("设置：API 接入与账号库管理（所有奶龙共用）")
        btn_set2.clicked.connect(lambda: self._chat.open_settings())
        lay.addWidget(btn_set2, 0, Qt.AlignLeft)
        self.addWidget(page)

    # ---------- 用户头像 ----------
    def _change_avatar(self):
        """点击头像 → 弹出更换对话框 → 成功后刷新侧栏与聊天气泡。"""
        from .user_profile_dialog import AvatarPickerDialog
        dlg = AvatarPickerDialog(self, first_time=False)
        if dlg.exec_() and dlg.chosen_path:
            self._refresh_user_card()
            self._refresh_user_mini()
            if hasattr(self._chat, "_on_user_avatar_changed"):
                self._chat._on_user_avatar_changed()

    def _refresh_user_card(self):
        """展开页用户卡头像（换头像后调用）。"""
        if getattr(self, "_btn_user", None) is None:
            return
        pm = avatar_mod.user_rounded_pixmap(30)
        if not pm.isNull():
            self._btn_user.setPixmap(pm)
            self._btn_user.setFixedSize(30, 30)
            self._btn_user.setStyleSheet(
                "border:1px solid #e0a92f; border-radius:15px;"
                "background:#ffffff;")

    def _refresh_user_mini(self):
        """收起条小头像。"""
        if getattr(self, "_btn_user_mini", None) is None:
            return
        pm = avatar_mod.user_rounded_pixmap(28)
        if not pm.isNull():
            self._btn_user_mini.setIcon(QIcon(pm))
            self._btn_user_mini.setIconSize(QSize(26, 26))

    def refresh_user(self):
        """对外：换头像后刷新两处头像显示。"""
        self._refresh_user_card()
        self._refresh_user_mini()

    # ---------- 状态 ----------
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
            widget._commit()               # 编辑中点击别处：先结束编辑
            return
        sid = item.data(Qt.UserRole)
        if sid and sid != self._active_id:
            self._chat._sidebar_switch(sid)

    # ---------- 列表刷新 ----------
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
