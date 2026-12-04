import argparse
import os
import sys
import time
from datetime import datetime
from urllib.parse import urlparse

try:
    from PyQt5.QtCore import Qt, QThread, QTimer, QUrl, pyqtSignal
    from PyQt5.QtGui import QBrush, QColor, QDesktopServices, QFont
    from PyQt5.QtWidgets import (QAction, QApplication, QCheckBox, QDialog,
                                 QFormLayout, QFrame, QHBoxLayout, QHeaderView,
                                 QLabel, QLineEdit, QMenu, QPushButton,
                                 QTableWidget, QTableWidgetItem, QTabWidget,
                                 QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                                 QWidget)
except ImportError:
    print("PyQt5 is missing. Install it first: pip install PyQt5")
    sys.exit(1)

from . import api
from . import token_store
from .canvas_client import CanvasClient, CanvasError
from .api import group_assignments, group_materials

# 全局样式：暖色卡片 + 药丸标签 + 无边框列表。
# 只改外观，不影响任何控件名和数据填充逻辑。
STYLE = """
QWidget#root { background: #f5f2ea; }
QFrame#head { background: #fffdf7; border: 1px solid #e7dfcd; border-radius: 14px; }
QFrame#guide { background: #fff8df; border: 1px solid #e8cf80; border-radius: 10px; }
QLabel#title { font-size: 15pt; font-weight: 600; color: #3c321e; }
QLabel#sub, QLabel#hint, QLabel#status { color: #8c8371; font-size: 9pt; }
QLabel#guideTitle { color: #3c321e; font-size: 11pt; font-weight: 600; }
QLabel#guideBody { color: #6f634c; font-size: 9pt; }
QLabel#err { color: #a33a2a; background: #fdeeea; border: 1px solid #f3cfc6; border-radius: 8px; padding: 6px 10px; font-size: 9pt; }
QPushButton { background: #ffe08a; color: #3c321e; border: none; border-radius: 9px; padding: 7px 18px; font-weight: 600; font-size: 9pt; }
QPushButton:hover { background: #ffd45e; }
QPushButton:pressed { background: #f3c440; }
QPushButton#secondary { background: #fffdf7; border: 1px solid #d6cbb2; color: #5f543f; }
QPushButton#secondary:hover { background: #f5eedf; }
QPushButton:disabled { background: #eee9dd; color: #aaa18f; }
QCheckBox { color: #6f6655; font-size: 9pt; spacing: 7px; }
QCheckBox::indicator { width: 15px; height: 15px; border-radius: 4px; border: 1px solid #d6cbb2; background: #fffdf7; }
QCheckBox::indicator:checked { background: #ffc94a; border-color: #e0ad2b; }
QTabBar::tab { background: transparent; color: #7a7160; padding: 8px 15px; margin-right: 4px; border-radius: 10px; font-size: 9pt; }
QTabBar::tab:hover { background: #efe9db; color: #3c321e; }
QTabBar::tab:selected { background: #fffdf7; color: #3c321e; font-weight: 600; border: 1px solid #e7dfcd; }
QTabWidget::pane { background: #fffdf7; border: 1px solid #e7dfcd; border-radius: 12px; top: -1px; }
QTreeView, QTableWidget { background: #fffdf7; border: none; alternate-background-color: #fbf8f1; selection-background-color: #ffe9a8; selection-color: #3c321e; font-size: 9pt; }
QTreeView::item { padding: 4px 2px; border: none; }
QTreeView::item:hover { background: #f7efdc; }
QTreeView::item:selected { background: #ffe9a8; color: #3c321e; }
QHeaderView::section { background: transparent; border: none; border-bottom: 1px solid #e7dfcd; padding: 7px 8px; color: #857c69; font-weight: 600; font-size: 9pt; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #ded5c2; border-radius: 5px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QDialog { background: #f5f2ea; }
QLineEdit { background: #fffdf7; border: 1px solid #d7cdb8; border-radius: 8px; padding: 6px 8px; font-size: 9pt; }
QLineEdit:focus { border-color: #e0ad2b; }
"""

# 使用系统默认 Qt 控件外观。
STYLE = ""


def current_canvas_base():
    """Canvas URL from the environment, saved config, or the school default."""
    return (os.environ.get("CANVAS_BASE_URL", "").strip()
            or token_store.get_base(token_store.DEFAULT_BASE_URL)).rstrip("/")


def current_canvas_token():
    return (os.environ.get("CANVAS_TOKEN", "").strip()
            or token_store.get_token())


def normalise_canvas_base(base):
    text = (base or "").strip()
    if not text:
        return ""
    candidate = text if "://" in text else "https://" + text
    parsed = urlparse(candidate)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or any(ch.isspace() for ch in parsed.netloc)
    ):
        return ""
    return candidate.rstrip("/")


def canvas_base_with_default(base):
    """Blank input means the school default; malformed input stays invalid."""
    text = (base or "").strip()
    return normalise_canvas_base(text) if text else token_store.DEFAULT_BASE_URL


def canvas_settings_url(base):
    base = normalise_canvas_base(base)
    return base + "/profile/settings" if base else ""


class Loader(QThread):
    done = pyqtSignal(object)

    def __init__(self, offline):
        QThread.__init__(self)
        self.offline = offline

    def run(self):
        try:
            data = api.snapshot(offline=self.offline)
        except Exception as e:
            text = "{0}: {1}".format(type(e).__name__, e)
            data = {
                "courses": [],
                "assignments": [],
                "upcoming": [],
                "materials": [],
                "errors": [text],
                "offline": self.offline,
                "window": "",
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            }
        self.done.emit(data)


class SettingsDialog(QDialog):
    """填写 Canvas 地址和访问令牌；可以先测试再保存。"""

    def __init__(self, parent):
        QDialog.__init__(self, parent)
        self.setWindowTitle("Canvas 设置")
        self.setMinimumWidth(600)
        self.viewer = parent
        box = QVBoxLayout(self)

        guide = QLabel(
            "在 Canvas 中创建访问令牌：\n"
            "1. 登录学校的 Canvas 网站。\n"
            "2. 打开「账户 > 设置 > 已批准的集成」。\n"
            "3. 选择「新建访问令牌」，填写名称并生成。\n"
            "4. 立即复制令牌，粘贴到下方，然后测试并保存。"
        )
        guide.setObjectName("guideBody")
        guide.setWordWrap(True)
        box.addWidget(guide)

        form = QFormLayout()
        self.ed_base = QLineEdit(current_canvas_base())
        self.ed_base.setPlaceholderText(token_store.DEFAULT_BASE_URL)
        self.ed_token = QLineEdit(token_store.get_token())
        self.ed_token.setEchoMode(QLineEdit.Password)
        self.ed_token.setPlaceholderText("粘贴 Canvas 访问令牌")
        form.addRow("基础地址", self.ed_base)
        form.addRow("访问令牌", self.ed_token)
        box.addLayout(form)

        link_row = QHBoxLayout()
        self.open_canvas_btn = QPushButton("打开 Canvas 设置")
        self.open_canvas_btn.setObjectName("secondary")
        self.open_canvas_btn.setCursor(Qt.PointingHandCursor)
        self.open_canvas_btn.clicked.connect(self._open_canvas_settings)
        link_row.addWidget(self.open_canvas_btn)
        self.open_canvas_btn.setToolTip("打开 Canvas 账户设置页以创建访问令牌")
        link_row.addStretch(1)
        box.addLayout(link_row)
        self.ed_base.textChanged.connect(self._refresh_open_button)

        self.msg = QLabel("访问令牌只保存在本机，可随时在 Canvas 中撤销。")
        self.msg.setObjectName("hint")
        self.msg.setWordWrap(True)
        box.addWidget(self.msg)
        row = QHBoxLayout()
        for text, slot in (("测试", self._on_test), ("取消", self.reject), ("保存", self._on_save)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            row.addWidget(btn)
        box.addLayout(row)
        self._refresh_open_button()

    def _refresh_open_button(self):
        self.open_canvas_btn.setEnabled(bool(canvas_settings_url(self.ed_base.text())))

    def _open_canvas_settings(self):
        url = canvas_settings_url(self.ed_base.text())
        if not url:
            self.msg.setText("请先填写 Canvas 基础地址，例如 https://your-school.instructure.com")
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            QApplication.clipboard().setText(url)
            self.msg.setText("无法打开浏览器，Canvas 设置链接已复制。")

    def _on_test(self):
        self.msg.setText(self.viewer.test_settings(self.ed_base.text(), self.ed_token.text())[1])

    def _on_save(self):
        ok, msg = self.viewer.save_settings(self.ed_base.text(), self.ed_token.text())
        self.msg.setText(msg)
        if ok:
            self.accept()


class Viewer(QWidget):
    def __init__(self, offline=False, focus=None, settings=False):
        QWidget.__init__(self)
        self.setWindowTitle("奶龙学习资料 · Canvas")
        self.resize(1000, 620)
        self.setMinimumSize(760, 480)
        self.setObjectName("root")
        self.setStyleSheet(STYLE)
        self._loader = None
        self._pending_reload = False
        self._data = None
        self._focus = focus        # text to select on the Assignments tab
        self._settings_pending = settings   # 打开后自动弹出设置框

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        # 顶部卡片：左边标题，右边刷新 + 离线开关
        head = QFrame()
        head.setObjectName("head")
        head_box = QHBoxLayout(head)
        head_box.setContentsMargins(16, 12, 16, 12)

        titles = QVBoxLayout()
        titles.setSpacing(2)
        for text, name in (("Canvas 数据", "title"),
                           ("作业、日程和文件", "sub")):
            lbl = QLabel(text)
            lbl.setObjectName(name)
            titles.addWidget(lbl)
        head_box.addLayout(titles, 1)

        self.btn = QPushButton("刷新")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self.reload)
        head_box.addWidget(self.btn)

        self.btn_settings = QPushButton("设置")
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.open_settings)
        head_box.addWidget(self.btn_settings)

        root.addWidget(head)

        self.token_guide = self._make_token_guide()
        self.connect_page = QWidget()
        connect_box = QVBoxLayout(self.connect_page)
        connect_box.setContentsMargins(24, 24, 24, 24)
        connect_box.addStretch(1)
        guide_row = QHBoxLayout()
        guide_row.addStretch(1)
        guide_row.addWidget(self.token_guide)
        guide_row.addStretch(1)
        connect_box.addLayout(guide_row)
        connect_box.addStretch(2)
        root.addWidget(self.connect_page, 1)

        self.tabs = QTabWidget()
        self.t_courses = self._make_table(["编号", "课程代码", "课程名称"])
        self.tree_assign = self._make_tree(["作业", "截止时间", "分数"])
        self.t_upcoming = self._make_table(["类型", "标题", "时间"])
        self.tree_materials = self._make_tree(["文件或文件夹", "更新时间", "大小（KB）"])

        self.tabs.addTab(self.t_courses, "课程")
        self.tabs.addTab(self.tree_assign, "作业")
        self.tabs.addTab(self.t_upcoming, "近期")
        self.tabs.addTab(self.tree_materials, "文件")

        self._wire_links()
        root.addWidget(self.tabs, 1)


        self.lbl_err = QLabel("")
        self.lbl_err.setObjectName("err")
        self.lbl_err.setWordWrap(True)
        self.lbl_err.hide()
        root.addWidget(self.lbl_err)

        # 底部只保留简短状态和低频的离线缓存选项。
        self.footer_widget = QWidget()
        foot = QHBoxLayout(self.footer_widget)
        foot.setContentsMargins(0, 0, 0, 0)
        self.lbl_status = QLabel("准备就绪")
        self.lbl_status.setObjectName("status")
        foot.addWidget(self.lbl_status, 1)
        self.chk_offline = QCheckBox("使用离线缓存")
        self.chk_offline.setChecked(offline)
        self.chk_offline.setToolTip("不联网，只读取上一次缓存的 Canvas 数据")
        self.chk_offline.stateChanged.connect(self._on_offline_changed)
        foot.addWidget(self.chk_offline)
        root.addWidget(self.footer_widget)

        self.reload()
        if self._settings_pending:
            self._settings_pending = False
            QTimer.singleShot(0, self.open_settings)


    def _make_table(self, headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.setAlternatingRowColors(True)
        t.setSelectionBehavior(QTableWidget.SelectRows)
        t.setShowGrid(False)
        t.verticalHeader().setDefaultSectionSize(30)

        h = t.horizontalHeader()
        h.setHighlightSections(False)
        h.setMinimumHeight(34)
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setStretchLastSection(True)
        return t

    def _make_tree(self, headers):
        t = QTreeWidget()
        t.setHeaderLabels(headers)
        t.setAlternatingRowColors(True)
        t.setUniformRowHeights(True)
        t.setEditTriggers(QTreeWidget.NoEditTriggers)
        t.setIndentation(14)

        h = t.header()
        h.setHighlightSections(False)
        h.setMinimumHeight(34)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        return t


    def open_settings(self):
        """弹窗填写 Canvas 地址和访问令牌。"""
        SettingsDialog(self).exec_()

    def _make_token_guide(self):
        frame = QFrame()
        frame.setObjectName("guide")
        frame.setMinimumWidth(460)
        frame.setMaximumWidth(560)
        box = QVBoxLayout(frame)
        box.setContentsMargins(24, 22, 24, 22)
        box.setSpacing(10)
        box.setAlignment(Qt.AlignCenter)

        self.guide_title = QLabel("连接 Canvas")
        self.guide_title.setObjectName("guideTitle")
        self.guide_title.setAlignment(Qt.AlignCenter)
        title_font = self.guide_title.font()
        title_font.setBold(True)
        title_font.setPointSize(title_font.pointSize() + 2)
        self.guide_title.setFont(title_font)
        box.addWidget(self.guide_title)

        self.guide_body = QLabel("")
        self.guide_body.setObjectName("guideBody")
        self.guide_body.setWordWrap(True)
        self.guide_body.setAlignment(Qt.AlignCenter)
        box.addWidget(self.guide_body)

        row = QHBoxLayout()
        self.btn_guide_add = QPushButton("连接 Canvas")
        self.btn_guide_add.setCursor(Qt.PointingHandCursor)
        self.btn_guide_add.setMinimumWidth(140)
        self.btn_guide_add.clicked.connect(self.open_settings)
        row.addStretch(1)
        row.addWidget(self.btn_guide_add)
        row.addStretch(1)
        box.addLayout(row)
        frame.hide()
        return frame

    def _show_token_guide(self, state):
        if state == "invalid":
            title = "重新连接 Canvas"
            action = "更新访问令牌"
            body = "访问令牌无效或已过期。更新令牌后即可继续同步。"
        elif state == "missing_base":
            title = "完成 Canvas 设置"
            action = "完成设置"
            body = "已找到访问令牌，但还缺少 Canvas 网站地址。"
        else:
            title = "连接 Canvas"
            action = "连接 Canvas"
            body = "填写 Canvas 网站地址和访问令牌，即可查看课程、作业和文件。"
        self.guide_title.setText(title)
        self.guide_body.setText(body)
        self.btn_guide_add.setText(action)
        self.token_guide.show()
        self.connect_page.show()
        self.tabs.hide()
        self.btn.hide()
        self.btn_settings.hide()
        self.footer_widget.hide()
        self.lbl_err.hide()

    def _hide_token_guide(self):
        self.connect_page.hide()
        self.tabs.show()
        self.btn.show()
        self.btn_settings.show()
        self.footer_widget.show()

    def test_settings(self, base, token):
        """试连一次：能读到课程列表就算 token 有效。"""
        try:
            base = canvas_base_with_default(base)
            if not base:
                return False, "Canvas 基础地址格式不正确"
            client = CanvasClient(base, (token or "").strip(),
                                  cache_path=None, timeout=8.0)
            courses, _meta = client.courses()
            client.close()
            return True, "连接成功，可读取 {0} 门课程".format(len(courses))
        except CanvasError as e:
            return False, str(e)[:120]

    def save_settings(self, base, token):
        """写进 config.json（保留 ignore 等其它键），然后重新拉一次数据。"""
        token = (token or "").strip()
        base = canvas_base_with_default(base)
        if not token:
            return False, "访问令牌为空"
        if not base:
            return False, "Canvas 基础地址为空或格式不正确"
        token_store.save(base_url=base, token=token)
        self.reload()
        return True, "已保存到 " + str(token_store.config_path())

    def _course_names(self, courses):
        """课程码 -> 课程全名，两个树共用。"""
        names = {}
        for c in courses or []:
            names[c.get("code")] = c.get("name", "")
        return names

    def _style_item(self, item, color=None, bold=False, columns=2):
        """给树节点上色/加粗；两个填充函数里原本各写三行，这里合成一处。"""
        for col in range(columns):
            if color:
                item.setForeground(col, QBrush(QColor(color)))
            if bold:
                font = item.font(col)
                font.setBold(True)
                item.setFont(col, font)
        return item

    def _on_offline_changed(self, state):
        self.reload()

    def _menu_handler(self, view):
        def handler(pos):
            self._show_link_menu(view, pos)
        return handler

    def _wire_links(self):
        self.tree_assign.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree_materials.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.t_upcoming.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.t_courses.cellDoubleClicked.connect(self._on_cell_double_clicked)

        views = (self.tree_assign, self.tree_materials,
                 self.t_upcoming, self.t_courses)
        for v in views:
            v.setContextMenuPolicy(Qt.CustomContextMenu)
            v.customContextMenuRequested.connect(self._menu_handler(v))

    def _url_of(self, item):
        if item is None:
            return ""

        if isinstance(item, QTreeWidgetItem):
            url = item.data(0, Qt.UserRole)
        else:
            url = item.data(Qt.UserRole)

        if not url:
            return ""
        return url

    def _open(self, url):
        if not url:
            return

        if QDesktopServices.openUrl(QUrl(url)):
            self.lbl_status.setText("已在浏览器中打开：" + url)
        else:
            QApplication.clipboard().setText(url)
            self.lbl_status.setText("无法打开浏览器，链接已复制：" + url)

    def _on_item_double_clicked(self, item, _column):
        url = self._url_of(item)
        if url:
            self._open(url)
        else:
            item.setExpanded(not item.isExpanded())

    def _on_cell_double_clicked(self, row, _column):
        table = self.sender()
        if table is None:
            return
        url = self._url_of(table.item(row, 0))
        if url:
            self._open(url)

    def _show_link_menu(self, view, pos):
        item = view.itemAt(pos)
        url = self._url_of(item)

        menu = QMenu(view)
        act_open = QAction("在浏览器中打开", menu)
        act_copy = QAction("复制链接", menu)
        act_open.setEnabled(bool(url))
        act_copy.setEnabled(bool(url))
        menu.addAction(act_open)
        menu.addAction(act_copy)

        chosen = menu.exec_(view.viewport().mapToGlobal(pos))
        if chosen is act_open:
            self._open(url)
        elif chosen is act_copy and url:
            QApplication.clipboard().setText(url)
            self.lbl_status.setText("链接已复制：" + url)


    def reload(self):
        if self._loader is not None:
            self._pending_reload = True
            return
        if not current_canvas_token():
            self._show_token_guide("missing")
            return
        if not current_canvas_base():
            self._show_token_guide("missing_base")
            return

        self._hide_token_guide()
        self.btn.setEnabled(False)
        self.lbl_status.setText("正在加载…")
        self.lbl_err.hide()


        self._loader = Loader(self.chk_offline.isChecked())
        self._loader.done.connect(self._on_data)
        self._loader.finished.connect(self._loader_finished)
        self._loader.start()

    def _loader_finished(self):
        loader = self.sender()
        if self._loader is loader:
            self._loader = None
        loader.deleteLater()
        if self._pending_reload:
            self._pending_reload = False
            self.reload()
        else:
            self.btn.setEnabled(True)

    def closeEvent(self, event):
        self._pending_reload = False
        if self._loader is not None:
            self._loader.wait()
        super().closeEvent(event)

    def _on_data(self, data):
        self._data = data

        base = (data.get("base_url") or "").rstrip("/")
        courses = data.get("courses") or []

        rows = []
        urls = []
        for c in courses:
            rows.append([str(c.get("id")), c.get("code", ""), c.get("name", "")])
            if base:
                urls.append(base + "/courses/" + str(c.get("id")))
            else:
                urls.append("")
        self._fill(self.t_courses, rows, urls)

        stats = self._fill_assign_tree(data.get("assignments") or [], courses)

        upcoming = data.get("upcoming") or []
        rows = []
        urls = []
        for u in upcoming:
            rows.append([u.get("type", ""), u.get("title", ""), u.get("when", "")])
            urls.append(u.get("url") or "")
        self._fill(self.t_upcoming, rows, urls)

        mat_stats = self._fill_material_tree(data.get("materials") or [], courses)

        if data.get("offline"):
            src = "离线"
        else:
            src = "已更新"

        errs = data.get("errors") or []

        status = "{0} · {1} 门课程 · {2} 项待提交 · {3} 项近期 · {4} 个文件".format(
            src, len(courses), stats["unsubmitted"], len(upcoming), mat_stats["total"])
        if stats["overdue"]:
            status += " · {0} 项逾期".format(stats["overdue"])

        if errs:
            status = status + " · {0} 个错误".format(len(errs))
        self.lbl_status.setText(status)

        if errs:
            self.lbl_err.setText("; ".join(errs[:4]))
            self.lbl_err.show()
            if any("401" in str(err) or "revoked" in str(err).lower() for err in errs):
                self._show_token_guide("invalid")
        else:
            self.lbl_err.hide()
            self._hide_token_guide()

        self.tabs.setTabText(0, "课程（{0}）".format(len(courses)))
        self.tabs.setTabText(1, "作业（{0}）".format(stats["total"]))
        self.tabs.setTabText(2, "近期（{0}）".format(self.t_upcoming.rowCount()))
        self.tabs.setTabText(3, "文件（{0}）".format(mat_stats["total"]))

        # Data is in place: jump to the requested assignment, if any.
        if self._focus:
            self._select_assignment(self._focus)

    def _select_assignment(self, needle):
        """Open the Assignments tab and select the first title containing needle.

        Returns True when a row was found. The tree layout is
        section -> course -> assignment, so we walk it depth-first and
        expand the ancestors of the match before selecting the leaf.
        """
        want = (needle or "").strip().lower()
        if not want:
            return False

        tree = self.tree_assign
        for i in range(tree.topLevelItemCount()):
            section = tree.topLevelItem(i)
            for j in range(section.childCount()):
                course = section.child(j)
                for k in range(course.childCount()):
                    leaf = course.child(k)
                    title = (leaf.text(0) or "").lower()
                    if want in title:
                        section.setExpanded(True)
                        course.setExpanded(True)
                        tree.setCurrentItem(leaf)
                        leaf.setSelected(True)
                        tree.scrollToItem(leaf)
                        self.tabs.setCurrentIndex(1)
                        return True
        return False


    def _fill_assign_tree(self, items, courses):
        name_of = self._course_names(courses)

        groups, stats = group_assignments(items)
        counts = {
            "待提交": stats["unsubmitted"],
            "已提交": stats["submitted"],
            "无需提交": stats["no_submit"],
        }

        tree = self.tree_assign
        tree.clear()

        for section, courses_list in groups:
            if not courses_list and section == "无需提交":
                continue


            title = "{0}（{1}）".format(section, counts[section])
            sec_item = QTreeWidgetItem([title, "", ""])
            grey = "#888" if section == "无需提交" else None
            tree.addTopLevelItem(self._style_item(sec_item, grey, True, 1))

            for course_code, rows in courses_list:
                full = name_of.get(course_code, "")
                label = course_code + "  " + full if full else course_code
                c_item = QTreeWidgetItem(["{0}（{1}）".format(label, len(rows)), "", ""])
                c_item.setToolTip(0, full or course_code)
                sec_item.addChild(c_item)

                for a in rows:
                    overdue = a.get("_overdue", False)
                    need = a.get("need_submit", True)
                    name = a.get("title", "")

                    if not need:
                        kind = a.get("submit_kind") or "无需提交"
                        name = name + "（" + kind + "）"

                    points = a.get("points")
                    points_text = "" if points is None else str(points)

                    leaf = QTreeWidgetItem([name, a.get("due", ""), points_text])
                    url = a.get("url") or ""
                    leaf.setData(0, Qt.UserRole, url)

                    if overdue:
                        self._style_item(leaf, "#c00", True)
                        leaf.setText(1, (a.get("due") or "") + "（已逾期）")
                    elif not need:
                        self._style_item(leaf, "#888")

                    tip = "{0}  [{1} · {2}]\n双击在浏览器中打开\n{3}".format(
                        a.get("title", ""), a.get("state", ""),
                        a.get("submit_kind", ""), url)
                    leaf.setToolTip(0, tip)
                    c_item.addChild(leaf)


            open_it = section == "待提交"
            sec_item.setExpanded(open_it)
            for i in range(sec_item.childCount()):
                sec_item.child(i).setExpanded(open_it)

        return stats

    def _fill(self, table, rows, urls=None):
        table.setRowCount(0)

        for r in range(len(rows)):
            vals = rows[r]
            i = table.rowCount()
            table.insertRow(i)

            for c in range(len(vals)):
                val = vals[c]
                item = QTableWidgetItem(str(val))

                if c == 0 and urls and r < len(urls) and urls[r]:
                    item.setData(Qt.UserRole, urls[r])
                    item.setToolTip("双击在浏览器中打开\n" + urls[r])

                table.setItem(i, c, item)


    def _fill_material_tree(self, items, courses):
        name_of = self._course_names(courses)

        groups, stats = group_materials(items)

        tree = self.tree_materials
        tree.clear()

        for code, folders in groups:
            full = name_of.get(code, "")
            label = code + "  " + full if full else code
            total = 0
            for path, rows in folders:
                total = total + len(rows)

            c_item = QTreeWidgetItem(["{0}（{1}）".format(label, total), "", ""])
            c_item.setToolTip(0, full or code)
            tree.addTopLevelItem(self._style_item(c_item, None, True, 1))


            counts = {}
            for path, rows in folders:
                depth = 1
                while depth <= len(path):
                    key = path[:depth]
                    counts[key] = counts.get(key, 0) + len(rows)
                    depth = depth + 1

            nodes = {}
            nodes[()] = c_item

            for path, rows in folders:
                depth = 1
                while depth <= len(path):
                    key = path[:depth]
                    if key not in nodes:
                        count = counts.get(key, 0)
                        child = QTreeWidgetItem(["{0}/  （{1}）".format(key[-1], count), "", ""])
                        child.setToolTip(0, "/".join(key))
                        self._style_item(child, "#444", False, 1)
                        nodes[key[:-1]].addChild(child)
                        nodes[key] = child
                    depth = depth + 1

                for m in rows:
                    size = m.get("size_kb")
                    size_text = "" if size is None else "{0:,.0f}".format(size)

                    updated = m.get("updated", "") or "—"
                    leaf = QTreeWidgetItem([m.get("name", ""), updated, size_text])
                    url = m.get("url") or ""
                    leaf.setData(0, Qt.UserRole, url)
                    leaf.setToolTip(0, "{0}\n双击在浏览器中打开\n{1}".format(
                        m.get("name", ""), url))
                    nodes[path].addChild(leaf)


            c_item.setExpanded(True)
            for i in range(c_item.childCount()):
                c_item.child(i).setExpanded(True)

        return stats


def run_shot(outdir, offline, focus=None):
    app = QApplication(sys.argv)
    _cjk = "PingFang SC" if sys.platform == "darwin" else (
        "Microsoft YaHei UI" if sys.platform == "win32" else "Noto Sans CJK SC")
    app.setFont(QFont(_cjk, 9))
    w = Viewer(offline=offline, focus=focus)
    w.show()


    end = time.time() + 15
    while time.time() < end:
        app.processEvents()
        if w._data is not None:
            break
        time.sleep(0.05)

    if not os.path.exists(outdir):
        os.makedirs(outdir)

    names = ["courses", "assignments", "upcoming", "materials"]
    for i in range(len(names)):
        w.tabs.setCurrentIndex(i)
        app.processEvents()
        pm = w.grab()
        path = os.path.join(outdir, "viewer_{0}_{1}.png".format(i, names[i]))
        pm.save(path)
        print("  screenshot -> {0} ({1}x{2})".format(path, pm.width(), pm.height()))

    print("  status line:", w.lbl_status.text())
    if w.lbl_err.isVisible():
        shown = "shown"
    else:
        shown = "hidden"
    print("  error bar:", shown, "|", w.lbl_err.text()[:60])
    w.close()
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="start in offline mode (cache only)")
    ap.add_argument("--shot", metavar="DIR", help="save a screenshot of every tab into DIR and then exit")
    ap.add_argument("--focus", metavar="TEXT",
                    help="打开作业页并选中标题包含指定文字的作业")
    ap.add_argument("--settings", action="store_true",
                    help="open the Canvas settings dialog as soon as the window is up")
    args = ap.parse_args()

    if args.shot:
        return run_shot(args.shot, args.offline, args.focus)

    app = QApplication(sys.argv)
    _cjk = "PingFang SC" if sys.platform == "darwin" else (
        "Microsoft YaHei UI" if sys.platform == "win32" else "Noto Sans CJK SC")
    app.setFont(QFont(_cjk, 9))
    w = Viewer(offline=args.offline, focus=args.focus, settings=args.settings)
    w.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
