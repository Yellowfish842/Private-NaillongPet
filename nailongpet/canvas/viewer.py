import argparse
import json
import os
import sys
import time
from datetime import datetime

try:
    from PyQt5.QtCore import Qt, QThread, QUrl, pyqtSignal
    from PyQt5.QtGui import QBrush, QColor, QDesktopServices, QFont
    from PyQt5.QtWidgets import (QAction, QApplication, QCheckBox, QFrame,
                                 QHBoxLayout, QHeaderView, QLabel, QMenu,
                                 QPlainTextEdit, QPushButton, QTableWidget,
                                 QTableWidgetItem, QTabWidget, QTreeWidget,
                                 QTreeWidgetItem, QVBoxLayout, QWidget)
except ImportError:
    print("PyQt5 is missing. Install it first: pip install PyQt5")
    sys.exit(1)

from . import api
from . import token_store
from .api import group_assignments, group_materials

# 全局样式：暖色卡片 + 药丸标签 + 无边框列表。
# 只改外观，不影响任何控件名和数据填充逻辑。
STYLE = """
QWidget#root { background: #f5f2ea; }
QFrame#head { background: #fffdf7; border: 1px solid #e7dfcd; border-radius: 14px; }
QLabel#title { font-size: 15pt; font-weight: 600; color: #3c321e; }
QLabel#sub, QLabel#hint, QLabel#status { color: #8c8371; font-size: 9pt; }
QLabel#err { color: #a33a2a; background: #fdeeea; border: 1px solid #f3cfc6; border-radius: 8px; padding: 6px 10px; font-size: 9pt; }
QPushButton { background: #ffe08a; color: #3c321e; border: none; border-radius: 9px; padding: 7px 18px; font-weight: 600; font-size: 9pt; }
QPushButton:hover { background: #ffd45e; }
QPushButton:pressed { background: #f3c440; }
QCheckBox { color: #6f6655; font-size: 9pt; spacing: 7px; }
QCheckBox::indicator { width: 15px; height: 15px; border-radius: 4px; border: 1px solid #d6cbb2; background: #fffdf7; }
QCheckBox::indicator:checked { background: #ffc94a; border-color: #e0ad2b; }
QTabBar::tab { background: transparent; color: #7a7160; padding: 8px 15px; margin-right: 4px; border-radius: 10px; font-size: 9pt; }
QTabBar::tab:hover { background: #efe9db; color: #3c321e; }
QTabBar::tab:selected { background: #fffdf7; color: #3c321e; font-weight: 600; border: 1px solid #e7dfcd; }
QTabWidget::pane { background: #fffdf7; border: 1px solid #e7dfcd; border-radius: 12px; top: -1px; }
QTreeView, QTableWidget, QPlainTextEdit#raw { background: #fffdf7; border: none; alternate-background-color: #fbf8f1; selection-background-color: #ffe9a8; selection-color: #3c321e; font-size: 9pt; }
QTreeView::item { padding: 4px 2px; border: none; }
QTreeView::item:hover { background: #f7efdc; }
QTreeView::item:selected { background: #ffe9a8; color: #3c321e; }
QHeaderView::section { background: transparent; border: none; border-bottom: 1px solid #e7dfcd; padding: 7px 8px; color: #857c69; font-weight: 600; font-size: 9pt; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #ded5c2; border-radius: 5px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""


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


class Viewer(QWidget):
    def __init__(self, offline=False, focus=None):
        QWidget.__init__(self)
        self.setWindowTitle("NailongPet · Canvas")
        self.resize(1000, 620)
        self.setMinimumSize(760, 480)
        self.setObjectName("root")
        self.setStyleSheet(STYLE)
        self._loader = None
        self._data = None
        self._focus = focus        # text to select on the Assignments tab
        self._focus_done = False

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
        for text, name in (("Canvas data", "title"),
                           ("Assignments, schedule and files - double-click a row to open it", "sub")):
            lbl = QLabel(text)
            lbl.setObjectName(name)
            titles.addWidget(lbl)
        head_box.addLayout(titles, 1)

        self.btn = QPushButton("Refresh")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self.reload)
        head_box.addWidget(self.btn)

        self.chk_offline = QCheckBox("Offline (cache only)")
        self.chk_offline.setChecked(offline)
        self.chk_offline.stateChanged.connect(self._on_offline_changed)
        head_box.addWidget(self.chk_offline)
        root.addWidget(head)


        self.tabs = QTabWidget()
        self.t_courses = self._make_table(["ID", "Code", "Course name"])
        self.tree_assign = self._make_tree(["Assignments", "Due", "Points"])
        self.t_upcoming = self._make_table(["Type", "Title", "When"])
        self.tree_materials = self._make_tree(["File / Folder", "Updated", "Size (KB)"])

        self.tabs.addTab(self.t_courses, "Courses")
        self.tabs.addTab(self.tree_assign, "Assignments")
        self.tabs.addTab(self.t_upcoming, "Upcoming")
        self.tabs.addTab(self.tree_materials, "Files")

        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setObjectName("raw")
        self.raw.setFont(QFont("Consolas", 9))
        self.tabs.addTab(self.raw, "Raw JSON")

        self._wire_links()
        root.addWidget(self.tabs, 1)


        self.lbl_err = QLabel("")
        self.lbl_err.setObjectName("err")
        self.lbl_err.setWordWrap(True)
        self.lbl_err.hide()
        root.addWidget(self.lbl_err)

        # 底部：左边操作提示，右边数据来源与时间
        foot = QHBoxLayout()
        self.lbl_status = QLabel("Ready.")
        self.lbl_status.setObjectName("status")
        foot.addWidget(self.lbl_status, 1)
        root.addLayout(foot)

        self.reload()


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
            self.lbl_status.setText("Opened in the browser: " + url)
        else:
            QApplication.clipboard().setText(url)
            self.lbl_status.setText("Could not open a browser; link copied: " + url)

    def _on_item_double_clicked(self, item, column):
        url = self._url_of(item)
        if url:
            self._open(url)
        else:
            item.setExpanded(not item.isExpanded())

    def _on_cell_double_clicked(self, row, column):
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
        act_open = QAction("Open in browser", menu)
        act_copy = QAction("Copy link", menu)
        act_open.setEnabled(bool(url))
        act_copy.setEnabled(bool(url))
        menu.addAction(act_open)
        menu.addAction(act_copy)

        chosen = menu.exec_(view.viewport().mapToGlobal(pos))
        if chosen is act_open:
            self._open(url)
        elif chosen is act_copy and url:
            QApplication.clipboard().setText(url)
            self.lbl_status.setText("Link copied: " + url)


    def reload(self):
        if not token_store.get_token():
            self.lbl_status.setText("No token configured")
            self.lbl_err.setText(
                "No Canvas token. Run python setup_token.py, then press Refresh.")
            self.lbl_err.show()
            return

        self.btn.setEnabled(False)
        self.lbl_status.setText("Loading...")
        self.lbl_err.hide()


        self._loader = Loader(self.chk_offline.isChecked())
        self._loader.done.connect(self._on_data)
        self._loader.start()

    def _on_data(self, data):
        self._data = data
        self.btn.setEnabled(True)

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

        text = json.dumps(data, ensure_ascii=False, indent=2)
        self.raw.setPlainText(text)


        if data.get("offline"):
            src = "offline cache"
        else:
            src = "network"

        errs = data.get("errors") or []

        parts = ["{0} to hand in".format(stats["unsubmitted"]),
                 "{0} handed in".format(stats["submitted"])]
        if stats["no_submit"]:
            parts.append("{0} no submission needed".format(stats["no_submit"]))

        if stats["overdue"]:
            overdue_part = ", overdue {0}".format(stats["overdue"])
        else:
            overdue_part = ""

        status = "{0} · {1} · {2} courses / {3} (total {4}){5} / {6} upcoming / {7} files ({8} folders)".format(
            src, data.get("generated_at", ""), len(courses),
            ", ".join(parts), stats["total"], overdue_part,
            len(upcoming), mat_stats["total"], mat_stats["folders"])

        if errs:
            status = status + " · {0} errors".format(len(errs))
        self.lbl_status.setText(status)

        if errs:
            self.lbl_err.setText("; ".join(errs[:4]))
            self.lbl_err.show()
        else:
            self.lbl_err.hide()

        self.tabs.setTabText(1, "Assignments ({0})".format(stats["total"]))
        self.tabs.setTabText(2, "Upcoming ({0})".format(self.t_upcoming.rowCount()))
        self.tabs.setTabText(3, "Files ({0})".format(mat_stats["total"]))

        # Data is in place: jump to the requested assignment, if any.
        self._focus_done = False
        if self._focus:
            self._focus_done = self._select_assignment(self._focus)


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
        name_of = {}
        for c in courses or []:
            name_of[c.get("code")] = c.get("name", "")

        groups, stats = group_assignments(items)
        counts = {
            "To hand in": stats["unsubmitted"],
            "Handed in": stats["submitted"],
            "No submission needed": stats["no_submit"],
        }

        tree = self.tree_assign
        tree.clear()

        for section, courses_list in groups:
            if not courses_list and section == "No submission needed":
                continue


            title = "{0} ({1})".format(section, counts[section])
            sec_item = QTreeWidgetItem([title, "", ""])
            font = sec_item.font(0)
            font.setBold(True)
            sec_item.setFont(0, font)
            if section == "No submission needed":
                sec_item.setForeground(0, QBrush(QColor("#888")))
            tree.addTopLevelItem(sec_item)

            for course_code, rows in courses_list:
                full = name_of.get(course_code, "")
                if full:
                    label = course_code + "  " + full
                else:
                    label = course_code


                text = "{0} ({1})".format(label, len(rows))
                c_item = QTreeWidgetItem([text, "", ""])
                if full:
                    c_item.setToolTip(0, full)
                else:
                    c_item.setToolTip(0, course_code)
                sec_item.addChild(c_item)

                for a in rows:
                    overdue = a.get("_overdue", False)
                    need = a.get("need_submit", True)
                    name = a.get("title", "")

                    if not need:
                        kind = a.get("submit_kind") or "No submission needed"
                        name = name + "  (" + kind + ")"

                    points = a.get("points")
                    if points is None:
                        points_text = ""
                    else:
                        points_text = str(points)

                    leaf = QTreeWidgetItem([name, a.get("due", ""), points_text])
                    url = a.get("url") or ""
                    leaf.setData(0, Qt.UserRole, url)

                    if overdue:
                        leaf.setForeground(0, QBrush(QColor("#c00")))
                        leaf.setForeground(1, QBrush(QColor("#c00")))
                        leaf.setText(1, (a.get("due") or "") + "  (overdue)")
                        font2 = leaf.font(0)
                        font2.setBold(True)
                        leaf.setFont(0, font2)
                    elif not need:
                        leaf.setForeground(0, QBrush(QColor("#888")))
                        leaf.setForeground(1, QBrush(QColor("#888")))

                    tip = "{0}  [{1} · {2}]\nDouble-click to open it in the browser\n{3}".format(
                        a.get("title", ""), a.get("state", ""),
                        a.get("submit_kind", ""), url)
                    leaf.setToolTip(0, tip)
                    c_item.addChild(leaf)


            if section == "To hand in":
                sec_item.setExpanded(True)
                for i in range(sec_item.childCount()):
                    sec_item.child(i).setExpanded(True)
            else:
                sec_item.setExpanded(False)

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
                    item.setToolTip("Double-click to open it in the browser\n" + urls[r])

                table.setItem(i, c, item)


    def _fill_material_tree(self, items, courses):
        name_of = {}
        for c in courses or []:
            name_of[c.get("code")] = c.get("name", "")

        groups, stats = group_materials(items)

        tree = self.tree_materials
        tree.clear()

        for code, folders in groups:
            full = name_of.get(code, "")
            if full:
                label = code + "  " + full
            else:
                label = code

            total = 0
            for path, rows in folders:
                total = total + len(rows)

            text = "{0} ({1})".format(label, total)
            c_item = QTreeWidgetItem([text, "", ""])
            if full:
                c_item.setToolTip(0, full)
            else:
                c_item.setToolTip(0, code)
            font = c_item.font(0)
            font.setBold(True)
            c_item.setFont(0, font)
            tree.addTopLevelItem(c_item)


            counts = {}
            for path, rows in folders:
                depth = 1
                while depth <= len(path):
                    key = path[:depth]
                    if key not in counts:
                        counts[key] = 0
                    counts[key] = counts[key] + len(rows)
                    depth = depth + 1

            nodes = {}
            nodes[()] = c_item

            for path, rows in folders:
                depth = 1
                while depth <= len(path):
                    key = path[:depth]
                    if key not in nodes:
                        count = counts.get(key, 0)
                        child = QTreeWidgetItem(
                            ["{0}/  ({1})".format(key[-1], count), "", ""])
                        child.setToolTip(0, "/".join(key))
                        child.setForeground(0, QBrush(QColor("#444")))
                        nodes[key[:-1]].addChild(child)
                        nodes[key] = child
                    depth = depth + 1

                for m in rows:
                    size = m.get("size_kb")
                    if size is None:
                        size_text = ""
                    else:
                        size_text = "{0:,.0f}".format(size)

                    updated = m.get("updated", "") or "—"
                    leaf = QTreeWidgetItem([m.get("name", ""), updated, size_text])
                    url = m.get("url") or ""
                    leaf.setData(0, Qt.UserRole, url)
                    leaf.setToolTip(0, "{0}\nDouble-click to open it in the browser\n{1}".format(
                        m.get("name", ""), url))
                    nodes[path].addChild(leaf)


            c_item.setExpanded(True)
            for i in range(c_item.childCount()):
                c_item.child(i).setExpanded(True)

        return stats


def run_shot(outdir, offline, focus=None):
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 9))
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

    names = ["courses", "assignments", "upcoming", "materials", "raw"]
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
                    help="open on the Assignments tab and select the first title containing TEXT")
    args = ap.parse_args()

    if args.shot:
        return run_shot(args.shot, args.offline, args.focus)

    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    w = Viewer(offline=args.offline, focus=args.focus)
    w.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
