"""Materials library panel (PyQt5).

Two ways to run:

    python -m materials.panel          # standalone window, demo data
    python -m materials.integrate      # desktop pet + panel via signals

The panel only knows ``MaterialsService`` and an optional ``notify`` callback.
It never imports the pet or the AI module, so it can be embedded in the
desktop base without creating a cycle.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFileDialog,
        QFrame,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPushButton,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:  # pragma: no cover - depends on the user's env
    raise SystemExit(
        "需要 PyQt5：pip install PyQt5==5.15.11\n"
        "（契约写的是 5.15.14，但当前 Python 3.12 的 PyPI 可用版本是 5.15.11）"
    ) from exc

try:
    from .extract import DIALOG_FILTER
    from .service import MaterialsService
except ImportError:  # allows: python materials/panel.py
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from materials.extract import DIALOG_FILTER
    from materials.service import MaterialsService


STATUS_TEXT = {
    "ok": "✓ 已索引",
    "error": "⚠ 解析失败",
    "empty": "· 仅标题",
    "link": "↗ 链接",
}


class AddWorker(QThread):
    """Copy + extract + insert in a worker thread.

    The contract says the main thread only reads; this is where the write
    happens.  The worker uses the service, which opens its own SQLite
    connection per call, so no connection is shared across threads.
    """

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, service: MaterialsService, path: str, course: str, parent=None):
        super().__init__(parent)
        self.service = service
        self.path = path
        self.course = course

    def run(self) -> None:  # noqa: D401 - Qt entry point
        try:
            row = self.service.add(self.path, self.course)
        except Exception as exc:  # noqa: BLE001 - show a message, never crash
            self.failed.emit(str(exc))
        else:
            self.done.emit(row)


class DeleteWorker(QThread):
    """Delete one material off the UI thread."""

    done = pyqtSignal(bool)
    failed = pyqtSignal(str)

    def __init__(self, service: MaterialsService, material_id: str, parent=None):
        super().__init__(parent)
        self.service = service
        self.material_id = material_id

    def run(self) -> None:  # noqa: D401 - Qt entry point
        try:
            deleted = self.service.delete(self.material_id)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        else:
            self.done.emit(deleted)


class CourseDialog(QDialog):
    """One dialog: choose an existing course or create a new one.

    The combo contains existing courses plus two special entries:
    ``未分类`` and ``＋ 新建类别…``.  Selecting the latter reveals the name
    editor, so importing never needs a second dialog.
    """

    NEW_COURSE = "__new_course__"

    def __init__(self, courses: list[str], current: str | None = None, parent=None):
        super().__init__(parent)
        self._course = ""
        self.setWindowTitle("选择资料类别")
        self.setModal(True)
        self.setMinimumWidth(430)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("这份资料放到哪个类别？")
        title.setObjectName("DialogTitle")
        hint = QLabel("可以选择已有类别，也可以选“＋ 新建类别…”直接创建。")
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(hint)

        self.combo = QComboBox()
        for course in courses:
            if course and course not in {"全部科目", "全部"}:
                self.combo.addItem(course, course)
        if self.combo.findData("未分类") < 0:
            self.combo.addItem("未分类", "未分类")
        self.combo.addItem("＋ 新建类别…", self.NEW_COURSE)
        if current and self.combo.findData(current) >= 0:
            self.combo.setCurrentIndex(self.combo.findData(current))
        else:
            index = self.combo.findData("未分类")
            self.combo.setCurrentIndex(index if index >= 0 else 0)
        root.addWidget(self.combo)

        self.new_row = QWidget()
        new_layout = QHBoxLayout(self.new_row)
        new_layout.setContentsMargins(0, 0, 0, 0)
        new_layout.setSpacing(8)
        new_label = QLabel("新类别名称")
        new_label.setObjectName("FieldLabel")
        self.new_edit = QLineEdit()
        self.new_edit.setPlaceholderText("例如：大学物理")
        self.new_edit.setMaxLength(60)
        new_layout.addWidget(new_label)
        new_layout.addWidget(self.new_edit, 1)
        root.addWidget(self.new_row)

        self.error_label = QLabel("")
        self.error_label.setObjectName("Error")
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.button(QDialogButtonBox.Ok).setDefault(True)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.combo.currentIndexChanged.connect(self._sync_new_row)
        self.new_edit.returnPressed.connect(self._accept)
        self._sync_new_row()

    def _sync_new_row(self) -> None:
        is_new = self.combo.currentData() == self.NEW_COURSE
        self.new_row.setVisible(is_new)
        self.error_label.setVisible(False)
        if is_new:
            self.new_edit.setFocus()
        self.adjustSize()

    def _accept(self) -> None:
        course = self._selected_course()
        if not course:
            self.error_label.setText("请输入新类别名称，或改选一个已有类别。")
            self.error_label.setVisible(True)
            self.new_edit.setFocus()
            return
        if course in {"全部科目", "全部"}:
            self.error_label.setText("这个名称会与“全部科目”筛选冲突，请换一个。")
            self.error_label.setVisible(True)
            return
        self._course = course
        self.accept()

    def _selected_course(self) -> str:
        data = self.combo.currentData()
        if data == self.NEW_COURSE:
            return self.new_edit.text().strip()
        return str(data or "").strip()

    def course(self) -> str:
        """The accepted course name; empty until the dialog is accepted."""
        return self._course


class MaterialsPanel(QWidget):
    """A standalone-or-embedded materials browser.

    Parameters
    ----------
    service:
        A ``MaterialsService`` created by the host.  Reusing one service means
        the search cache is shared and the panel itself stays stateless.
    notify:
        Optional ``callable(str)``, normally ``pet.show_bubble``.  Keeping it
        as a callback avoids importing the desktop base.
    """

    closed = pyqtSignal()

    def __init__(self, service: MaterialsService, notify=None, parent=None):
        super().__init__(parent)
        self.service = service
        self._notify_callback = notify
        self._worker: QThread | None = None
        self._rows: list[dict] = []
        self._last_revision = service.revision()
        self._closing = False
        self._close_pending = False
        self._busy = False

        self.setObjectName("MaterialsPanel")
        self.setWindowTitle("奶龙资料库")
        self.resize(980, 640)
        self.setMinimumSize(760, 480)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        self._build_ui()
        self._apply_style()
        self._refresh_courses()
        self._refresh()
        self._update_open_button()

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("📚  资料库")
        title.setObjectName("Title")
        subtitle = QLabel("按科目整理  ·  搜到资料后可以直接问奶龙，不用再上传")
        subtitle.setObjectName("Subtitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch(1)
        root.addLayout(header)

        toolbar = QFrame()
        toolbar.setObjectName("Toolbar")
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(12, 9, 12, 9)
        tools.setSpacing(8)

        course_label = QLabel("科目")
        course_label.setObjectName("FieldLabel")
        self.course_combo = QComboBox()
        self.course_combo.setMinimumWidth(130)
        self.course_combo.currentIndexChanged.connect(self._on_course_changed)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题或正文，例如：极限、Python 列表")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self._on_search)

        self.search_btn = QPushButton("搜索")
        self.search_btn.setObjectName("Primary")
        self.search_btn.clicked.connect(self._on_search)

        self.add_btn = QPushButton("＋ 添加资料")
        self.add_btn.clicked.connect(self._on_add)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self._refresh)

        tools.addWidget(course_label)
        tools.addWidget(self.course_combo)
        tools.addSpacing(4)
        tools.addWidget(self.search_edit, 1)
        tools.addWidget(self.search_btn)
        tools.addWidget(self.add_btn)
        tools.addWidget(self.refresh_btn)
        root.addWidget(toolbar)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["标题", "科目", "片段 / 状态"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setColumnWidth(0, 250)
        self.table.setColumnWidth(1, 120)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.Interactive)
        header_view.setSectionResizeMode(1, QHeaderView.Interactive)
        header_view.setSectionResizeMode(2, QHeaderView.Stretch)
        header_view.setHighlightSections(False)
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        self.table.itemSelectionChanged.connect(self._update_open_button)
        root.addWidget(self.table, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.status_label = QLabel("准备就绪")
        self.status_label.setObjectName("Status")
        self.count_label = QLabel("")
        self.count_label.setObjectName("Status")
        self.folder_btn = QPushButton("资料文件夹")
        self.folder_btn.clicked.connect(self._on_open_folder)
        self.delete_btn = QPushButton("删除资料")
        self.delete_btn.setObjectName("Danger")
        self.delete_btn.clicked.connect(self._on_delete)
        self.open_btn = QPushButton("打开选中资料")
        self.open_btn.setObjectName("Primary")
        self.open_btn.clicked.connect(self._on_open)
        footer.addWidget(self.status_label, 1)
        footer.addWidget(self.count_label)
        footer.addWidget(self.folder_btn)
        footer.addWidget(self.delete_btn)
        footer.addWidget(self.open_btn)
        root.addLayout(footer)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QWidget#MaterialsPanel {
                background: #fffdf5;
                color: #3f3427;
                font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
                font-size: 10.5pt;
            }
            QLabel#Title {
                font-size: 21px;
                font-weight: 700;
                color: #3f3427;
            }
            QLabel#Subtitle, QLabel#Status, QLabel#FieldLabel {
                color: #8a7a5c;
            }
            QDialog {
                background: #fffdf5;
            }
            QLabel {
                color: #3f3427;
            }
            QLabel#DialogTitle {
                font-size: 15px;
                font-weight: 700;
                color: #3f3427;
            }
            QLabel#Error {
                color: #a94435;
            }
            QFrame#Toolbar {
                background: #fff7dd;
                border: 1px solid #f0dfae;
                border-radius: 12px;
            }
            QComboBox, QLineEdit {
                background: #ffffff;
                color: #3f3427;
                border: 1px solid #e8c96a;
                border-radius: 8px;
                padding: 6px 10px;
                min-height: 20px;
                selection-background-color: #ffe9a8;
                selection-color: #3f3427;
            }
            QComboBox::drop-down {
                border: none;
                width: 22px;
            }
            QComboBox QAbstractItemView {
                background: #fffdf5;
                color: #3f3427;
                border: 1px solid #e8c96a;
                selection-background-color: #ffe9a8;
                selection-color: #3f3427;
            }
            QPushButton {
                background: #fffdf5;
                color: #3f3427;
                border: 1px solid #e8c96a;
                border-radius: 8px;
                padding: 6px 14px;
                min-height: 20px;
            }
            QPushButton:hover {
                background: #fff1bf;
            }
            QPushButton:pressed {
                background: #ffe08a;
            }
            QPushButton:disabled {
                color: #b9ad95;
                border-color: #eadfc8;
                background: #faf6e9;
            }
            QPushButton#Primary {
                background: #ffd86b;
                border: 1px solid #dfb84a;
                font-weight: 600;
            }
            QPushButton#Primary:hover {
                background: #ffca45;
            }
            QPushButton#Danger {
                background: #fff8f4;
                color: #a94435;
                border: 1px solid #e3b2a8;
            }
            QPushButton#Danger:hover {
                background: #ffe3dc;
            }
            QPushButton#Danger:disabled {
                color: #c9b5ad;
                border-color: #eadfd9;
                background: #fbf6f2;
            }
            QTableWidget {
                background: #ffffff;
                color: #3f3427;
                border: 1px solid #eadfbf;
                border-radius: 10px;
                gridline-color: #f2e8cc;
                alternate-background-color: #fffaf0;
                selection-background-color: #ffe9a8;
                selection-color: #3f3427;
            }
            QTableWidget::item {
                color: #3f3427;
                padding: 6px 10px;
                border-bottom: 1px solid #f6eed8;
            }
            QHeaderView::section {
                background: #fff4cf;
                color: #6b5a3a;
                border: none;
                border-bottom: 1px solid #eadfbf;
                padding: 8px 10px;
                font-weight: 600;
            }
            QScrollBar:vertical {
                background: #fffdf5;
                width: 10px;
                margin: 4px 2px;
            }
            QScrollBar::handle:vertical {
                background: #e8d7a8;
                min-height: 28px;
                border-radius: 5px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0;
            }
            """
        )

    # ------------------------------------------------------------------
    # data display
    # ------------------------------------------------------------------
    def _current_course(self) -> str | None:
        text = self.course_combo.currentText().strip()
        return None if text in {"", "全部科目"} else text

    def _refresh_courses(self) -> None:
        current = self.course_combo.currentText()
        try:
            courses = self.service.courses()
        except Exception:  # noqa: BLE001 - a broken DB must not break the UI
            courses = []
        self.course_combo.blockSignals(True)
        self.course_combo.clear()
        self.course_combo.addItem("全部科目")
        self.course_combo.addItems(courses)
        index = self.course_combo.findText(current)
        self.course_combo.setCurrentIndex(index if index >= 0 else 0)
        self.course_combo.blockSignals(False)

    def _refresh(self) -> None:
        if self._closing:
            return
        if self.search_edit.text().strip():
            self._run_search(notify=False)
        else:
            self._show_all()

    def _show_all(self) -> None:
        course = self._current_course()
        error = ""
        try:
            rows = self.service.list(course)
        except Exception as exc:  # noqa: BLE001 - show a status, not a traceback
            rows = []
            error = str(exc)
        self._rows = rows
        self._fill_table(rows, search_mode=False)
        scope = f"科目「{course}」" if course else "全部科目"
        if error:
            self._set_status(f"读取资料失败：{error}")
        else:
            self._set_status(f"{scope}：{len(rows)} 份资料")
        self._update_count()
        self._update_open_button()

    def _run_search(self, notify: bool = True) -> None:
        if self._closing:
            return
        q = self.search_edit.text().strip()
        if not q:
            self._show_all()
            return
        course = self._current_course()
        hits = self.service.search_hits(q, course=course, limit=20)
        self._rows = hits
        self._fill_table(hits, search_mode=True)
        if hits:
            self._set_status(f"搜索「{q}」：找到 {len(hits)} 份资料")
            if notify:
                self._bubble(f"找到 {len(hits)} 份资料")
        else:
            self._set_status(f"搜索「{q}」：没有找到相关资料，换个关键词试试")
            if notify:
                self._bubble("没找到相关资料")
        self._update_count()
        self._update_open_button()

    def _fill_table(self, rows: list[dict], *, search_mode: bool) -> None:
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            title_item = QTableWidgetItem(str(row.get("title", "")))
            title_item.setData(Qt.UserRole, row.get("id"))
            title_item.setToolTip(str(row.get("path", "")))
            title_font = QFont(self.font())
            title_font.setBold(True)
            title_item.setFont(title_font)

            course_item = QTableWidgetItem(str(row.get("course") or "未分类"))
            course_item.setTextAlignment(Qt.AlignCenter)

            if search_mode:
                snippet = str(row.get("snippet") or "").strip()
                if not snippet:
                    snippet = STATUS_TEXT.get(row.get("status", ""), "")
            else:
                status = STATUS_TEXT.get(row.get("status", ""), "· 仅标题")
                if row.get("status") == "ok":
                    snippet = f"{status}  ·  正文可搜索"
                elif row.get("status") == "error":
                    snippet = f"{status}  ·  {row.get('error') or '正文未提取'}"
                elif row.get("kind") == "link":
                    snippet = f"{status}  ·  在浏览器打开"
                else:
                    snippet = f"{status}  ·  只能按标题搜索"
            snippet_item = QTableWidgetItem(snippet)
            snippet_item.setToolTip(
                str(row.get("snippet") or row.get("error") or row.get("path") or "")
            )

            self.table.setItem(index, 0, title_item)
            self.table.setItem(index, 1, course_item)
            self.table.setItem(index, 2, snippet_item)
        self.table.clearSelection()

    def _update_count(self) -> None:
        try:
            total = self.service.stats()
        except Exception:  # noqa: BLE001
            total = 0
        shown = len(self._rows)
        self.count_label.setText(f"显示 {shown} / 共 {total} 份")

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _update_open_button(self) -> None:
        has_row = 0 <= self.table.currentRow() < len(self._rows)
        enabled = has_row and not self._busy
        self.open_btn.setEnabled(enabled)
        self.delete_btn.setEnabled(enabled)

    def _bubble(self, text: str) -> None:
        if not self._notify_callback:
            return
        try:
            self._notify_callback(text)
        except Exception:  # noqa: BLE001 - a bubble must never break the panel
            pass

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def _on_course_changed(self, _index: int) -> None:
        self._refresh()

    def _on_search(self) -> None:
        self._run_search(notify=True)

    def _on_delete(self) -> None:
        if self._worker is not None:
            return
        row = self._selected_row()
        if not row:
            QMessageBox.information(self, "还没有选中资料", "请先在列表里选中一份资料。")
            return
        material_id = str(row.get("id") or "")
        if not material_id:
            QMessageBox.warning(self, "无法删除", "这条资料缺少 id，列表可能需要刷新。")
            return

        title = str(row.get("title") or "这份资料")
        if row.get("kind") == "link":
            detail = "只会删除资料库中的链接记录，不会影响网页。"
        else:
            detail = (
                "会删除资料库里的副本和正文缓存，"
                "但不会删除你最初添加时的原文件。"
            )
        answer = QMessageBox.question(
            self,
            "删除资料",
            f"确定要删除「{title}」吗？\n\n{detail}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        self._set_busy(True)
        self._set_status(f"正在删除「{title}」…")
        self._bubble("正在删除资料…")

        worker = DeleteWorker(self.service, material_id, self)
        worker.done.connect(self._on_delete_done)
        worker.failed.connect(self._on_delete_failed)
        worker.finished.connect(self._on_worker_finished)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_delete_done(self, deleted: bool) -> None:
        if self._closing:
            return
        self._refresh_courses()
        self._refresh()
        if deleted:
            self._set_status("资料已删除")
            self._bubble("资料已删除")
        else:
            self._set_status("资料不存在，列表已刷新")
            self._bubble("资料不存在")

    def _on_delete_failed(self, message: str) -> None:
        if self._closing:
            return
        self._set_status("删除失败")
        self._bubble("删除失败")
        QMessageBox.critical(self, "删除失败", message or "未知错误")

    def _on_add(self) -> None:
        if self._worker is not None:
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要添加的资料",
            str(Path.home()),
            DIALOG_FILTER,
        )
        if not path:
            return

        try:
            courses = self.service.courses()
        except Exception:  # noqa: BLE001
            courses = []
        dialog = CourseDialog(courses, current=self._current_course(), parent=self)
        dialog.setStyleSheet(self.styleSheet())
        if dialog.exec_() != QDialog.Accepted:
            return
        course = dialog.course() or "未分类"

        self._set_busy(True)
        self._set_status(f"正在复制并提取「{Path(path).name}」…")
        self._bubble("正在添加资料…")

        worker = AddWorker(self.service, path, course, self)
        worker.done.connect(self._on_add_done)
        worker.failed.connect(self._on_add_failed)
        worker.finished.connect(self._on_worker_finished)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_add_done(self, row: object) -> None:
        if self._closing:
            return
        data = row if isinstance(row, dict) else {}
        self._refresh_courses()
        self._refresh()
        self._set_status(f"已添加「{data.get('title', '资料')}」")
        self._bubble("资料已添加")
        error = str(data.get("error") or "").strip()
        if error:
            QMessageBox.warning(
                self,
                "正文未完整提取",
                f"资料已经加入，但正文提取出现问题：\n\n{error}\n\n"
                "你仍然可以打开原文件；搜索时只能按标题找到它。",
            )

    def _on_add_failed(self, message: str) -> None:
        if self._closing:
            return
        self._set_status("添加失败")
        self._bubble("添加失败")
        QMessageBox.critical(self, "添加失败", message or "未知错误")

    def _on_worker_finished(self) -> None:
        self._worker = None
        if self._closing:
            if self._close_pending:
                self.close()
            return
        self._set_busy(False)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        enabled = not busy
        for widget in (
            self.add_btn,
            self.search_btn,
            self.refresh_btn,
            self.course_combo,
            self.search_edit,
            self.folder_btn,
            self.delete_btn,
            self.open_btn,
        ):
            widget.setEnabled(enabled)
        if not busy:
            self._update_open_button()

    def _selected_row(self) -> dict | None:
        index = self.table.currentRow()
        if 0 <= index < len(self._rows):
            return self._rows[index]
        return None

    def _on_open(self) -> None:
        row = self._selected_row()
        if not row:
            QMessageBox.information(self, "还没有选中资料", "请先在列表里选中一份资料。")
            return
        try:
            self.service.open_path(str(row.get("path") or ""), row.get("kind"))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打不开资料", str(exc))

    def _on_double_click(self, _item: QTableWidgetItem) -> None:
        self._on_open()

    def _on_open_folder(self) -> None:
        try:
            self.service.open_path(str(self.service.materials_dir), "note")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打不开文件夹", str(exc))

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._last_revision = self.service.revision()
        self._refresh_courses()
        self._refresh()

    def _tick(self) -> None:
        if self._closing or not self.isVisible():
            return
        try:
            current = self.service.revision()
        except Exception:  # noqa: BLE001
            return
        if current != self._last_revision:
            self._last_revision = current
            self._refresh_courses()
            self._refresh()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        self._closing = True
        self._timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._close_pending = True
            self._set_status("正在完成操作，请稍候…")
            event.ignore()
            return
        self.closed.emit()
        super().closeEvent(event)

    def center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(
            area.center().x() - self.width() // 2,
            area.center().y() - self.height() // 2,
        )

    def is_busy(self) -> bool:
        """True while an add/delete worker is still running."""
        return self._worker is not None and self._worker.isRunning()

    def wait_for_worker(self, timeout_ms: int = 5000) -> None:
        """Give a running operation worker a chance to finish during app quit."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(timeout_ms)


def default_db_path() -> Path:
    root = Path(__file__).resolve().parents[1]
    return root / "data" / "nailongpet.db"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="奶龙资料库（独立运行）")
    parser.add_argument("--db", default=None, help="SQLite 路径，默认 data/nailongpet.db")
    parser.add_argument("--no-seed", action="store_true", help="不自动生成演示资料")
    args = parser.parse_args(argv)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication([sys.argv[0], *(argv or [])])
    app.setApplicationName("NailongPet Materials")

    service = MaterialsService(Path(args.db) if args.db else default_db_path())
    if not args.no_seed:
        service.seed_demo()

    panel = MaterialsPanel(service)
    panel.center_on_screen()
    app.aboutToQuit.connect(panel.wait_for_worker)
    panel.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
