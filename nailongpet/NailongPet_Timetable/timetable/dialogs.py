"""课表用的几个对话框：课程、课节、学期。

对话框只负责收集和校验输入，**不写数据库**：

* ``CourseDialog`` 返回一个课程 dict；
* ``SessionDialog`` 返回一个课节 dict，新建的课程放在 ``new_course`` 里带回去。

这样"取消"永远不会留下半截数据，面板拿到结果后再一次性落库。
"""
from __future__ import annotations

from datetime import date

from . import weeks as wk
from .model import Board, COLOR_PALETTE, DEFAULT_COLOR, Session, Term
from .qtcompat import (
    DIALOG_ACCEPTED,
    QCheckBox,
    QComboBox,
    QDate,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    Qt,
    QTextBrowser,
    QVBoxLayout,
    exec_dialog,
)

NEW_COURSE = "__new_course__"
TOTAL_WEEKS = 20


class CourseDialog(QDialog):
    """新增 / 编辑一门课。"""

    def __init__(self, course: dict | None = None, parent=None):
        super().__init__(parent)
        self._result: dict | None = None
        course = course or {}
        self.setWindowTitle("编辑课程" if course.get("name") else "新增课程")
        self.setModal(True)
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("课程信息")
        title.setObjectName("DialogTitle")
        hint = QLabel("名字必填；颜色只影响课表上的配色。")
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(9)

        self.name_edit = QLineEdit(str(course.get("name") or ""))
        self.name_edit.setPlaceholderText("例如：高等数学")
        self.name_edit.setMaxLength(40)

        self.code_edit = QLineEdit(str(course.get("code") or ""))
        self.code_edit.setPlaceholderText("例如：MATH101（可留空）")
        self.code_edit.setMaxLength(24)

        self.teacher_edit = QLineEdit(str(course.get("teacher") or ""))
        self.teacher_edit.setPlaceholderText("例如：王建国")
        self.teacher_edit.setMaxLength(30)

        self.color_combo = QComboBox()
        for name, accent, tint in COLOR_PALETTE:
            self.color_combo.addItem(name, name)
            index = self.color_combo.count() - 1
            self.color_combo.setItemData(index, accent, Qt.ToolTipRole)
        current_color = str(course.get("color") or DEFAULT_COLOR)
        position = self.color_combo.findData(current_color)
        if position >= 0:
            self.color_combo.setCurrentIndex(position)

        self.credit_spin = QDoubleSpinBox()
        self.credit_spin.setRange(0.0, 20.0)
        self.credit_spin.setSingleStep(0.5)
        self.credit_spin.setDecimals(1)
        try:
            self.credit_spin.setValue(float(course.get("credit") or 0.0))
        except (TypeError, ValueError):
            self.credit_spin.setValue(0.0)

        self.note_edit = QLineEdit(str(course.get("note") or ""))
        self.note_edit.setPlaceholderText("备注（可留空）")
        self.note_edit.setMaxLength(80)

        form.addRow("课程名称", self.name_edit)
        form.addRow("课程代码", self.code_edit)
        form.addRow("任课教师", self.teacher_edit)
        form.addRow("配色", self.color_combo)
        form.addRow("学分", self.credit_spin)
        form.addRow("备注", self.note_edit)
        root.addLayout(form)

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

        self.name_edit.returnPressed.connect(self._accept)
        self.name_edit.setFocus()

    def _accept(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            self.error_label.setText("课程名称不能为空。")
            self.error_label.setVisible(True)
            self.name_edit.setFocus()
            return
        self._result = {
            "name": name,
            "code": self.code_edit.text().strip(),
            "teacher": self.teacher_edit.text().strip(),
            "color": str(self.color_combo.currentData() or DEFAULT_COLOR),
            "credit": float(self.credit_spin.value()),
            "note": self.note_edit.text().strip(),
        }
        self.accept()

    def course(self) -> dict | None:
        return self._result


class SessionDialog(QDialog):
    """新增 / 编辑一节课。"""

    def __init__(self, board: Board, session: Session | None = None,
                 weekday: int = 1, period: int = 1, parent=None):
        super().__init__(parent)
        self.board = board
        self.session = session
        self._result: dict | None = None
        self._courses: list[dict] = [course.as_dict() for course in board.courses]
        self._pending: dict[int, dict] = {}     # 负 id → 还没落库的新课程
        self._last_course_index = 0
        self._new_course: dict | None = None

        editing = session is not None
        self.setWindowTitle("编辑课节" if editing else "新增课节")
        self.setModal(True)
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("课节信息")
        title.setObjectName("DialogTitle")
        hint = QLabel(
            "{0} · 第 {1} 周起，共 {2} 周。周次可以写成 1-16、1-8,10-16、1-16周(单)。".format(
                board.term.name or "当前学期",
                board.current_week(),
                board.total_weeks(),
            )
        )
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(9)

        self.course_combo = QComboBox()
        self._fill_courses(session.course_id if session else None)

        self.weekday_combo = QComboBox()
        for index, name in enumerate(wk.WEEKDAYS, start=1):
            self.weekday_combo.addItem(name, index)

        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, board.period_count())
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, board.period_count())

        self.weeks_edit = QLineEdit(session.weeks if session else "")
        self.weeks_edit.setPlaceholderText("留空 = 每周都上")
        quick = QHBoxLayout()
        quick.setSpacing(16)
        for label, value in (("1-16", "1-16"), ("单周", "1-16周(单)"), ("双周", "1-16周(双)"), ("全学期", "")):
            button = QPushButton(label)
            button.setObjectName("Chip")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, text=value: self.weeks_edit.setText(text))
            quick.addWidget(button)
        quick.addStretch(1)
        weeks_row = QHBoxLayout()
        weeks_row.setSpacing(6)
        weeks_row.addWidget(self.weeks_edit, 1)

        self.location_edit = QLineEdit(session.location if session else "")
        self.location_edit.setPlaceholderText("例如：A201 / 实验楼301")
        self.location_edit.setMaxLength(40)

        self.teacher_edit = QLineEdit(session.teacher if session else "")
        self.teacher_edit.setPlaceholderText("默认沿用课程教师")
        self.teacher_edit.setMaxLength(30)

        self.note_edit = QLineEdit(session.note if session else "")
        self.note_edit.setPlaceholderText("备注（可留空）")
        self.note_edit.setMaxLength(80)

        form.addRow("课程", self.course_combo)
        form.addRow("星期", self.weekday_combo)
        periods_row = QHBoxLayout()
        periods_row.setSpacing(6)
        periods_row.addWidget(QLabel("从"))
        periods_row.addWidget(self.start_spin)
        periods_row.addWidget(QLabel("到"))
        periods_row.addWidget(self.end_spin)
        periods_row.addStretch(1)
        form.addRow("节次", periods_row)
        form.addRow("周次", weeks_row)
        form.addRow("", quick)
        form.addRow("地点", self.location_edit)
        form.addRow("教师", self.teacher_edit)
        form.addRow("备注", self.note_edit)
        root.addLayout(form)

        self.preview = QLabel("")
        self.preview.setObjectName("Preview")
        self.preview.setWordWrap(True)
        root.addWidget(self.preview)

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

        # 预填
        if session is not None:
            self.weekday_combo.setCurrentIndex(max(0, min(6, session.weekday - 1)))
            self.start_spin.setValue(session.start_period)
            self.end_spin.setValue(session.end_period)
        else:
            self.weekday_combo.setCurrentIndex(max(0, min(6, weekday - 1)))
            self.start_spin.setValue(period)
            self.end_spin.setValue(period)

        for signal in (
            self.start_spin.valueChanged,
            self.end_spin.valueChanged,
            self.weekday_combo.currentIndexChanged,
        ):
            signal.connect(self._update_preview)
        self.weeks_edit.textChanged.connect(self._update_preview)
        self._update_preview()

    # ------------------------------------------------------------------
    def _fill_courses(self, current_id: int | None) -> None:
        self.course_combo.blockSignals(True)
        self.course_combo.clear()
        for course in self._courses:
            self.course_combo.addItem(course.get("name") or "未命名课程", course.get("id"))
        self.course_combo.addItem("＋ 新建课程…", NEW_COURSE)
        if current_id is not None:
            index = self.course_combo.findData(current_id)
            if index >= 0:
                self.course_combo.setCurrentIndex(index)
        self.course_combo.blockSignals(False)
        self.course_combo.currentIndexChanged.connect(self._on_course_changed)

    def _rebuild_courses(self, select_id) -> None:
        self.course_combo.blockSignals(True)
        self.course_combo.clear()
        for item in self._courses:
            self.course_combo.addItem(item.get("name") or "未命名课程", item.get("id"))
        self.course_combo.addItem("＋ 新建课程…", NEW_COURSE)
        index = self.course_combo.findData(select_id)
        self.course_combo.setCurrentIndex(index if index >= 0 else 0)
        self.course_combo.blockSignals(False)

    def _on_course_changed(self, _index: int) -> None:
        data = self.course_combo.currentData()
        if data == NEW_COURSE:
            previous = getattr(self, "_last_course_index", 0)
            dialog = CourseDialog(parent=self)
            dialog.setStyleSheet(self.styleSheet())
            if exec_dialog(dialog) != DIALOG_ACCEPTED or not dialog.course():
                self.course_combo.blockSignals(True)
                self.course_combo.setCurrentIndex(previous)
                self.course_combo.blockSignals(False)
                return
            course = dialog.course()
            assert course is not None
            fake_id = -(len(self._pending) + 1)
            self._pending[fake_id] = course
            self._courses.append({**course, "id": fake_id})
            self._rebuild_courses(fake_id)
            if course.get("teacher") and not self.teacher_edit.text().strip():
                self.teacher_edit.setText(str(course.get("teacher")))
            self._update_preview()
            return

        self._last_course_index = max(0, self.course_combo.currentIndex())
        for item in self._courses:
            if item.get("id") == data:
                if not self.teacher_edit.text().strip() and item.get("teacher"):
                    self.teacher_edit.setText(str(item.get("teacher")))
                break
        self._update_preview()

    def _current_course_id(self):
        data = self.course_combo.currentData()
        return None if data == NEW_COURSE else data

    def _update_preview(self, *_args) -> None:
        weekday = int(self.weekday_combo.currentData() or 1)
        start = int(self.start_spin.value())
        end = int(self.end_spin.value())
        if end < start:
            self.preview.setText("结束节次不能小于开始节次。")
            return
        text = "{0} 第 {1}".format(wk.weekday_name(weekday), start)
        if end != start:
            text += "-{0}".format(end)
        text += " 节 · {0}-{1}".format(self.board.period_start(start), self.board.period_end(end))
        raw_weeks = self.weeks_edit.text().strip()
        if raw_weeks:
            parsed = wk.parse_weeks(raw_weeks, self.board.total_weeks())
            if not parsed:
                self.preview.setText(text + " · 周次写法认不出来")
                return
            text += " · " + wk.format_weeks(parsed)
        else:
            text += " · 全学期"
        self.preview.setText(text)

    def _accept(self) -> None:
        course_id = self._current_course_id()
        self._new_course = None
        course_name = ""
        if isinstance(course_id, int) and course_id < 0:
            self._new_course = self._pending.get(course_id)
            course_name = str((self._new_course or {}).get("name") or "")
            course_id = None
        elif course_id is not None:
            for item in self._courses:
                if item.get("id") == course_id:
                    course_name = str(item.get("name") or "")
                    break
        else:
            self.error_label.setText("请先选择或新建一门课程。")
            self.error_label.setVisible(True)
            return
        if course_id is None and self._new_course is None:
            self.error_label.setText("请先选择或新建一门课程。")
            self.error_label.setVisible(True)
            return

        start = int(self.start_spin.value())
        end = int(self.end_spin.value())
        if end < start:
            self.error_label.setText("结束节次不能小于开始节次。")
            self.error_label.setVisible(True)
            return

        raw_weeks = self.weeks_edit.text().strip()
        if raw_weeks and not wk.parse_weeks(raw_weeks, self.board.total_weeks()):
            self.error_label.setText("周次写法认不出来，试试 1-16 / 1-8,10-16 / 1-16周(单)。")
            self.error_label.setVisible(True)
            return

        self._result = {
            "course_id": course_id,
            "new_course": self._new_course,
            "course_name": course_name,
            "weekday": int(self.weekday_combo.currentData() or 1),
            "start_period": start,
            "end_period": end,
            "weeks": raw_weeks,
            "location": self.location_edit.text().strip(),
            "teacher": self.teacher_edit.text().strip(),
            "note": self.note_edit.text().strip(),
        }
        self.accept()

    def payload(self) -> dict | None:
        return self._result


class TermDialog(QDialog):
    """学期设置：名称、开学日期、总周数。

    开学日期是"第几周"的唯一依据；勾了「还没有定开学日期」就只按周次显示，
    每列的日期留空（很多人的课表就是只知道周次）。
    """

    def __init__(self, term: Term, parent=None):
        super().__init__(parent)
        self._result: dict | None = None
        self.setWindowTitle("学期设置")
        self.setModal(True)
        self.setMinimumWidth(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("学期")
        title.setObjectName("DialogTitle")
        hint = QLabel("开学日期决定「第几周」和每列的日期；总周数决定课表能翻到第几周。")
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(9)

        self.name_edit = QLineEdit(term.name or "")
        self.name_edit.setPlaceholderText("例如：2026 秋季学期")
        form.addRow("名称", self.name_edit)

        start = term.start or wk.monday_of(date.today())
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setDate(QDate(start.year, start.month, start.day))
        form.addRow("开学日期", self.date_edit)

        self.no_date_check = QCheckBox("还没有定开学日期（只按周次显示）")
        self.no_date_check.setChecked(term.start is None)
        self.date_edit.setEnabled(term.start is not None)
        self.no_date_check.toggled.connect(self._on_toggle_date)
        form.addRow("", self.no_date_check)

        self.weeks_spin = QSpinBox()
        self.weeks_spin.setRange(1, 60)
        self.weeks_spin.setValue(int(term.weeks or 20))
        self.weeks_spin.setSuffix(" 周")
        form.addRow("总周数", self.weeks_spin)
        root.addLayout(form)

        preview = QLabel("")
        preview.setObjectName("Subtitle")
        preview.setWordWrap(True)
        root.addWidget(preview)
        self._preview_label = preview
        self.weeks_spin.valueChanged.connect(self._update_preview)
        self.date_edit.dateChanged.connect(self._update_preview)
        self.no_date_check.toggled.connect(self._update_preview)
        self._update_preview()

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.button(QDialogButtonBox.Ok).setDefault(True)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _on_toggle_date(self, checked: bool) -> None:
        self.date_edit.setEnabled(not checked)

    def _chosen_start(self) -> date | None:
        if self.no_date_check.isChecked():
            return None
        value = self.date_edit.date()
        try:
            return value.toPyDate()
        except AttributeError:      # PySide6 也提供 getDate()
            return date(*value.getDate())

    def _update_preview(self, *_args) -> None:
        start = self._chosen_start()
        weeks = int(self.weeks_spin.value())
        if start is None:
            self._preview_label.setText("第 1 周 = 未设日期；共 {0} 周".format(weeks))
            return
        current = wk.week_of(start, date.today())
        if current < 1:
            tail = "还没开学"
        elif current > weeks:
            tail = "已经放假了"
        else:
            tail = "今天是第 {0} 周".format(current)
        self._preview_label.setText(
            "第 1 周 {0} 起，共 {1} 周；{2}".format(start.isoformat(), weeks, tail)
        )

    def _accept(self) -> None:
        self._result = {
            "name": self.name_edit.text().strip(),
            "start": self._chosen_start(),
            "weeks": int(self.weeks_spin.value()),
        }
        self.accept()

    def payload(self) -> dict | None:
        return self._result
