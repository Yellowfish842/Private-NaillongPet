"""两个编辑对话框：课程、课节。

对话框只负责收集和校验输入，**不写数据库**：

* ``CourseDialog`` 返回一个课程 dict；
* ``SessionDialog`` 返回一个课节 dict，新建的课程放在 ``new_course`` 里带回去。

这样"取消"永远不会留下半截数据，面板拿到结果后再一次性落库。
"""
from __future__ import annotations

from datetime import date

from . import campus, campus_web
from . import weeks as wk
from .model import Board, COLOR_PALETTE, DEFAULT_COLOR, Session, Term
from .qtcompat import (
    DIALOG_ACCEPTED,
    QCheckBox,
    QComboBox,
    QDate,
    QDateEdit,
    QDesktopServices,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTimer,
    Qt,
    QTextBrowser,
    QThread,
    QUrl,
    QVBoxLayout,
    Signal,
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
        quick.setSpacing(6)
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


class AIConfigDialog(QDialog):
    """填 API 配置（没登录过对话模块时用）。保存到本包 data/ai_config.json。"""

    def __init__(self, config=None, parent=None):
        super().__init__(parent)
        from .aiimport import DEFAULT_BASE, DEFAULT_MODEL, local_config_path

        self._saved_path = None
        self.setWindowTitle("配置 AI 识别")
        self.setModal(True)
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("填一个 OpenAI 兼容的接口")
        title.setObjectName("DialogTitle")
        hint = QLabel(
            "跟「奶龙的智能大脑」用的是同一套配置。填完会存到 {0}，"
            "下次自动读取；不想存这里也可以去对话窗口登录。".format(local_config_path())
        )
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)
        self.base_edit = QLineEdit(getattr(config, "base", "") or DEFAULT_BASE)
        self.base_edit.setPlaceholderText("https://api.deepseek.com")
        self.key_edit = QLineEdit(getattr(config, "key", "") or "")
        self.key_edit.setPlaceholderText("sk-...")
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.model_edit = QLineEdit(getattr(config, "model", "") or DEFAULT_MODEL)
        self.model_edit.setPlaceholderText("deepseek-chat")
        form.addRow("接口地址", self.base_edit)
        form.addRow("API Key", self.key_edit)
        form.addRow("模型", self.model_edit)
        root.addLayout(form)

        self.result_label = QLabel("")
        self.result_label.setObjectName("Subtitle")
        self.result_label.setWordWrap(True)
        root.addWidget(self.result_label)

        row = QHBoxLayout()
        self.test_btn = QPushButton("测试一下")
        self.test_btn.clicked.connect(self._test)
        row.addWidget(self.test_btn)
        row.addStretch(1)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        row.addWidget(self.cancel_btn)
        self.save_btn = QPushButton("保存")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self._save)
        row.addWidget(self.save_btn)
        root.addLayout(row)

    # ------------------------------------------------------------------

    def config(self):
        from .aiimport import DEFAULT_MODEL, AIConfig

        return AIConfig(
            base=self.base_edit.text().strip(),
            key=self.key_edit.text().strip(),
            model=self.model_edit.text().strip() or DEFAULT_MODEL,
            origin="本包 ai_config.json",
        )

    def _test(self) -> None:
        from . import aiimport

        config = self.config()
        if not config.usable:
            self.result_label.setText("Key 和地址都得填")
            return
        try:
            aiimport.normalize_endpoint(config.base)
        except aiimport.AIError as exc:
            self.result_label.setText(str(exc))
            return
        self.result_label.setText(
            "地址会拼成 {0}；点「保存」后再导入才会真的发请求。".format(config.endpoint)
        )

    def _save(self) -> None:
        from . import aiimport

        config = self.config()
        if not config.usable:
            self.result_label.setText("Key 和地址都得填")
            return
        try:
            self._saved_path = aiimport.save_local_config(config)
        except OSError as exc:
            self.result_label.setText("写不进去：{0}".format(exc))
            return
        self.accept()

    @property
    def saved_path(self):
        return self._saved_path


class TextDialog(QDialog):
    """只读地显示一段长文字（AI 从文件里抽出来的原文）。"""

    def __init__(self, title: str, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(760, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        hint = QLabel("{0} 字（只读）。模型看到的就是这份文字，认错了多半是这里就没抽对。".format(len(text)))
        hint.setObjectName("Subtitle")
        hint.setWordWrap(True)
        root.addWidget(hint)

        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(text)
        view.setLineWrapMode(QPlainTextEdit.NoWrap)
        root.addWidget(view, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(lambda _b: self.accept())
        root.addWidget(buttons)


class AIPreviewDialog(QDialog):
    """AI 识别结果的预览：看清楚再决定要不要覆盖现有课表。"""

    def __init__(self, recognized, parent=None, current_periods=None):
        super().__init__(parent)
        from .aiimport import periods_summary, preview as preview_payload

        self._recognized = recognized
        self._accepted = False
        self.setWindowTitle("AI 识别结果")
        self.setModal(True)
        self.resize(680, 590)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("AI 认出这些课")
        title.setObjectName("DialogTitle")
        root.addWidget(title)

        subtitle = QLabel(self._subtitle())
        subtitle.setObjectName("Subtitle")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        self._summary = preview_payload(recognized.payload)
        self.periods = [tuple(pair) for pair in (self._summary.get("periods") or [])]
        self.current_periods = [tuple(pair) for pair in (current_periods or [])]
        self.summary_view = QTextBrowser()
        self.summary_view.setOpenExternalLinks(False)
        self.summary_view.setHtml(self._html())
        root.addWidget(self.summary_view, 1)

        # 作息：默认勾上（真不一样才勾），让用户一眼看见"课节时间要变了"
        self.periods_check = None
        if self.periods:
            differs = not self.current_periods or self.periods != self.current_periods
            box = QCheckBox()
            box.setObjectName("PeriodsCheck")
            if differs:
                box.setText("一并换掉课节时间：{0}".format(periods_summary(self.periods)))
                box.setChecked(True)
            else:
                box.setText("作息和文件里一致（{0}），不用改".format(periods_summary(self.periods)))
                box.setChecked(False)
                box.setEnabled(False)
            self.periods_check = box
            root.addWidget(box)
            detail = QLabel(self._periods_line())
            detail.setObjectName("Subtitle")
            detail.setWordWrap(True)
            root.addWidget(detail)

        row = QHBoxLayout()
        self.text_btn = QPushButton("看看抽出来的文字")
        self.text_btn.clicked.connect(self._show_text)
        row.addWidget(self.text_btn)
        row.addStretch(1)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        row.addWidget(self.cancel_btn)

        self.apply_btn = QPushButton("应用到课表")
        self.apply_btn.setObjectName("Primary")
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._apply)
        row.addWidget(self.apply_btn)
        root.addLayout(row)

    # ------------------------------------------------------------------

    def _subtitle(self) -> str:
        data = self._recognized
        bits = [data.file_name or "文件"]
        if data.model:
            bits.append(data.model)
        if data.seconds:
            bits.append("用时 {0:.1f} 秒".format(data.seconds))
        if data.extract is not None:
            bits.append(data.extract.summary())
        return " · ".join(bits)

    def _periods_line(self) -> str:
        """勾选框下面那行小字：把「现在是什么」和「会变成什么」并排说清楚。"""
        from .aiimport import periods_summary

        if not self.periods:
            return "文件里没看到作息时间，课节时间沿用你现在的设置。"
        now = periods_summary(self.current_periods) if self.current_periods else "还没设置"
        change = ""
        if self.periods != self.current_periods:
            change = "　换成 → {0}".format(
                " / ".join("{0}-{1}".format(start, end) for start, end in self.periods[:4])
                + (" …" if len(self.periods) > 4 else ""))
        return "现在是 {0}。{1}".format(now, change)

    def _html(self) -> str:
        from html import escape

        summary = self._summary
        parts = ["<div style='font-family:Microsoft YaHei;font-size:14px;color:#3f3427'>"]
        term = []
        if summary["term_name"]:
            term.append("学期：" + escape(summary["term_name"]))
        if summary["term_start"]:
            term.append("开学：" + escape(summary["term_start"]))
        if summary["weeks"]:
            term.append("共 {0} 周".format(summary["weeks"]))
        if term:
            parts.append("<p>" + " · ".join(term) + "</p>")

        parts.append(
            "<p><b>{0} 门课 / {1} 节课</b>（{2} 个不同的星期有课）"
            "　<span style='color:#8a7a5c'>导入会整套替换现在的课表，替换前自动备份。</span></p>".format(
                summary["course_count"], summary["session_count"], summary["weekday_count"])
        )
        if summary.get("periods"):
            parts.append(
                "<p><b>作息</b>：{0}　<span style='color:#8a7a5c'>{1}</span></p>".format(
                    escape(summary["periods_summary"]),
                    escape(" / ".join("{0}-{1}".format(s, e) for s, e in summary["periods"][:4])
                           + (" …" if len(summary["periods"]) > 4 else "")))
            )
        else:
            parts.append(
                "<p><b>作息</b>：<span style='color:#8a7a5c'>没识别到作息表（文件里没写每节课几点上），"
                "课节时间沿用你现在的设置</span></p>")
        if summary["courses"]:
            parts.append(
                "<table width='100%' cellspacing='0' cellpadding='4' "
                "style='border:1px solid #eadfbf'>"
                "<tr style='background:#fff4cf'><th align='left'>课程</th>"
                "<th align='left'>教师</th><th align='left'>代码</th>"
                "<th align='right'>课节</th></tr>"
            )
            for index, row in enumerate(summary["courses"]):
                shade = "#fffdf5" if index % 2 == 0 else "#fdf8ec"
                parts.append(
                    "<tr style='background:{0}'><td>{1}</td><td>{2}</td><td>{3}</td>"
                    "<td align='right'>{4}</td></tr>".format(
                        shade, escape(row["name"]), escape(row["teacher"]),
                        escape(row["code"]), row["sessions"])
                )
            parts.append("</table>")

        warnings = list(self._recognized.warnings)
        if warnings:
            parts.append("<p style='color:#8a6a1a'><b>提示（{0} 条）</b></p><ul>".format(len(warnings)))
            for item in warnings[:8]:
                parts.append("<li>" + escape(item) + "</li>")
            if len(warnings) > 8:
                parts.append("<li>…还有 {0} 条</li>".format(len(warnings) - 8))
            parts.append("</ul>")
        if not summary["courses"]:
            parts.append("<p style='color:#a94435'>没认出课程名，只有课节；建议点「取消」换个文件。</p>")
        parts.append("</div>")
        return "".join(parts)

    def _show_text(self) -> None:
        text = self._recognized.source_text or "（没有抽到文字）"
        dialog = TextDialog("从 {0} 抽出来的文字".format(self._recognized.file_name), text, self)
        exec_dialog(dialog)

    def _apply(self) -> None:
        self._accepted = True
        self.accept()

    # ------------------------------------------------------------------

    @property
    def accepted(self) -> bool:
        return self._accepted

    @property
    def apply_periods(self) -> bool:
        """这次导入要不要连作息一起换。"""
        if self.periods_check is None:
            return bool(self._recognized.payload.get("periods"))
        return self.periods_check.isChecked()

    def payload(self) -> dict:
        data = dict(self._recognized.payload)
        if data.get("periods") and not self.apply_periods:
            data.pop("periods", None)
        return data


# ======================================================================
# 从 i西湖 / 教务系统抓课表
# ======================================================================
CAMPUS_SOURCES = (
    ("auto", "自动（先看有没有 westlake 命令）"),
    ("survival", "本机 westlake 命令（推荐，登录交给它）"),
    ("ics", "ICS 地址 / 文件"),
    ("web", "网页登录（统一身份认证）"),
    ("html", "网页文件（浏览器另存后解析）"),
)


class CampusFetchWorker(QThread):
    """抓取放到工作线程：登录 + 等页面可能要十几秒，别冻住面板。"""

    done = Signal(object)          # CampusResult，失败时是 CampusError

    def __init__(self, profile, dump=None, parent=None):
        super().__init__(parent)
        self._profile = profile
        self._dump = dump

    def run(self):
        try:
            result = campus.fetch(self._profile, dump=self._dump)
        except Exception as exc:    # noqa: BLE001 - 任何失败都要回到界面上
            self.done.emit(exc)
            return
        self.done.emit(result)


class CampusDialog(QDialog):
    """填参数 → 抓取 → 看预览 → 决定要不要导入。

    只负责"抓和看一眼"：真正落库由面板调 ``service.apply_campus``。
    """

    def __init__(self, profile: campus.CampusProfile | None = None, parent=None,
                 data_dir=None):
        super().__init__(parent)
        self.fetched: campus.CampusResult | None = None
        self._worker: CampusFetchWorker | None = None
        self._profile = profile or campus.load_profile(data_dir)
        self._data_dir = data_dir

        self.setWindowTitle("从 i西湖抓取课表")
        self.setModal(True)
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("从 i西湖 / 教务系统抓课表")
        title.setProperty("role", "title")
        root.addWidget(title)

        hint = QLabel(
            "三种取法：装了 westlake-survival 就直接调它的命令（登录、凭据都由它处理，推荐）；"
            "也可以给一个 ICS 地址；或者用统一身份认证网页登录。\n"
            "SIS / AMS 只在校园网或学校 VPN 内可达；密码不落盘，只存在这次抓取里。"
        )
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")
        root.addWidget(hint)

        self.source_combo = QComboBox()
        for key, label in CAMPUS_SOURCES:
            self.source_combo.addItem(label, key)
        index = self.source_combo.findData(self._profile.source or "auto")
        self.source_combo.setCurrentIndex(max(0, index))
        root.addWidget(self.source_combo)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setSpacing(8)
        self._form = form

        self.command_edit = QLineEdit(self._profile.command)
        self.command_edit.setPlaceholderText("留空自动找：westlake / westlake.exe，或设环境变量 WESTLAKE_BIN")
        form.addRow("westlake 命令", self.command_edit)

        self.ics_edit = QLineEdit(self._profile.ics_url)
        self.ics_edit.setPlaceholderText("https://…/timetable.ics（也可以点下面的「选择 .ics 文件」）")
        form.addRow("ICS 地址", self.ics_edit)

        ics_row = QHBoxLayout()
        self.ics_file_edit = QLineEdit(self._profile.ics_file)
        self.ics_file_edit.setPlaceholderText("本地 .ics 文件")
        ics_row.addWidget(self.ics_file_edit, 1)
        ics_pick = QPushButton("选择 .ics 文件")
        ics_pick.clicked.connect(self._pick_ics)
        ics_row.addWidget(ics_pick)
        form.addRow("ICS 文件", ics_row)

        self.login_edit = QLineEdit(self._profile.login_url)
        self.login_edit.setPlaceholderText("统一身份认证登录页，例如 " + campus.DEFAULT_LOGIN_URL)
        form.addRow("登录页", self.login_edit)

        self.schedule_edit = QLineEdit(self._profile.schedule_url)
        self.schedule_edit.setPlaceholderText("课表页地址（留空就在登录后的页面里找「课表」链接）")
        form.addRow("课表页", self.schedule_edit)

        self.user_edit = QLineEdit(self._profile.username)
        self.user_edit.setPlaceholderText("学号 / 账号")
        form.addRow("账号", self.user_edit)

        self.pass_edit = QLineEdit()
        self.pass_edit.setEchoMode(QLineEdit.Password)
        self.pass_edit.setPlaceholderText("密码（只在内存里，不写文件）")
        form.addRow("密码", self.pass_edit)

        self.cookie_edit = QLineEdit(self._profile.cookie)
        self.cookie_edit.setPlaceholderText("可选：从浏览器复制的 Cookie（取 ICS / 抓页面时带上）")
        form.addRow("Cookie", self.cookie_edit)

        html_row = QHBoxLayout()
        self.html_edit = QLineEdit(self._profile.html_file)
        self.html_edit.setPlaceholderText("在浏览器里打开课表页 → 另存为 .html，然后选它")
        html_row.addWidget(self.html_edit, 1)
        html_pick = QPushButton("选择网页")
        html_pick.clicked.connect(self._pick_html)
        html_row.addWidget(html_pick)
        form.addRow("网页文件", html_row)

        root.addLayout(form)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setProperty("role", "hint")
        root.addWidget(self.status)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setMinimumHeight(170)
        self.preview.setPlaceholderText("抓取结果会显示在这里：几门课、几条课节、有没有警告")
        root.addWidget(self.preview, 1)

        buttons = QHBoxLayout()
        self.fetch_btn = QPushButton("开始抓取")
        self.fetch_btn.clicked.connect(self.start_fetch)
        buttons.addWidget(self.fetch_btn)
        buttons.addStretch(1)
        self.box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.box.button(QDialogButtonBox.Ok).setText("导入到课表")
        self.box.button(QDialogButtonBox.Ok).setEnabled(False)
        self.box.accepted.connect(self._on_accept)
        self.box.rejected.connect(self.reject)
        buttons.addWidget(self.box)
        root.addLayout(buttons)

        self.source_combo.currentIndexChanged.connect(self._sync_visibility)
        self._sync_visibility()

    # ------------------------------------------------------------------
    def _sync_visibility(self) -> None:
        source = self.source_combo.currentData()
        wanted = {
            "survival": {"command"},
            "ics": {"ics", "icsfile", "cookie"},
            "web": {"login", "schedule", "user", "pass", "cookie"},
            "html": {"html"},
            "auto": {"command", "ics", "icsfile", "login", "schedule", "user", "pass",
                     "cookie", "html"},
        }.get(source, set())
        # 表单是 QFormLayout：连着标签一起隐藏，能 setRowVisible 就用，老 Qt 退到隐藏标签
        form = self._form
        rows = {
            "command": self.command_edit,
            "ics": self.ics_edit,
            "icsfile": self.ics_file_edit,
            "login": self.login_edit,
            "schedule": self.schedule_edit,
            "user": self.user_edit,
            "pass": self.pass_edit,
            "cookie": self.cookie_edit,
            "html": self.html_edit,
        }
        for key, widget in rows.items():
            visible = key in wanted
            widget.setVisible(visible)
            try:
                form.setRowVisible(widget, visible)
            except (AttributeError, TypeError):     # Qt5 老版本没有 setRowVisible
                label = form.labelForField(widget)
                if label is not None:
                    label.setVisible(visible)

    def _pick_ics(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择 ICS 文件", "", "iCalendar (*.ics *.ical);;所有文件 (*)")
        if path:
            self.ics_file_edit.setText(path)

    def _pick_html(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择另存的课表网页", "", "网页 (*.html *.htm);;所有文件 (*)")
        if path:
            self.html_edit.setText(path)

    # ------------------------------------------------------------------
    def profile(self) -> campus.CampusProfile:
        profile = campus.CampusProfile(
            source=self.source_combo.currentData(),
            command=self.command_edit.text().strip(),
            ics_url=self.ics_edit.text().strip(),
            ics_file=self.ics_file_edit.text().strip(),
            login_url=self.login_edit.text().strip(),
            schedule_url=self.schedule_edit.text().strip(),
            username=self.user_edit.text().strip(),
            password=self.pass_edit.text(),
            cookie=self.cookie_edit.text().strip(),
            html_file=self.html_edit.text().strip(),
        )
        return profile

    def start_fetch(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        profile = self.profile()
        self.fetched = None
        self.box.button(QDialogButtonBox.Ok).setEnabled(False)
        self.preview.clear()
        self.status.setText("正在抓取…")
        self.fetch_btn.setEnabled(False)

        dump = None
        if self._data_dir is not None:
            dump = self._data_dir / "imports" / "campus_page.html"
        self._worker = CampusFetchWorker(profile, dump=dump, parent=self)
        self._worker.done.connect(self._on_done)
        self._worker.finished.connect(lambda: self.fetch_btn.setEnabled(True))
        self._worker.start()

    def _on_done(self, outcome) -> None:
        self.fetch_btn.setEnabled(True)
        if isinstance(outcome, Exception):
            self.status.setText("抓取失败：" + str(outcome).splitlines()[0])
            self.preview.setPlainText(str(outcome))
            return
        self.fetched = outcome
        lines = outcome.describe()
        payload = outcome.payload or {}
        if payload:
            for session in payload.get("sessions") or []:
                where = session.get("start_period", session.get("start", "?"))
                end = session.get("end_period", session.get("end", "?"))
                lines.append("· 周{0} 第{1}-{2}节 {3} {4} {5}".format(
                    session.get("weekday"), where, end, session.get("course", ""),
                    session.get("location", ""), session.get("weeks", "")))
        else:
            for event in outcome.events()[:40]:
                lines.append("· {0} {1}".format(
                    event.start.strftime("%m-%d %H:%M") if event.start else "?", event.summary))
        self.preview.setPlainText("\n".join(str(line) for line in lines))
        if outcome.ok:
            self.status.setText(outcome.summary() + "，确认没问题就点「导入到课表」")
            self.box.button(QDialogButtonBox.Ok).setEnabled(True)
            try:
                campus.save_profile(self.profile(), self._data_dir)
            except OSError:
                pass
        else:
            self.status.setText("抓到了，但里面没有能导入的课节")

    def _on_accept(self) -> None:
        if self.fetched is None or not self.fetched.ok:
            self.status.setText("还没有可导入的结果，先点「开始抓取」")
            return
        self.accept()


class CampusSyncDialog(QDialog):
    """「同步 i 西湖课程」按下后等用户在那个网页里填账号。

    对话框本身不收密码：它只负责打开浏览器、告诉你地址、等结果。
    网页一提交，这里 400ms 轮询到结果就自动关掉。
    """

    def __init__(self, server, parent=None, opened: bool = True):
        super().__init__(parent)
        self.server = server
        self.fetched = None
        self.setWindowTitle("同步 i 西湖课程")
        self.setModal(True)
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        title = QLabel("网页登录")
        title.setProperty("role", "title")
        root.addWidget(title)

        if opened:
            head = "浏览器已经打开了登录页，去那里填学号 + 密码。"
        else:
            head = "没能自动打开浏览器，把下面的地址粘到浏览器里。"
        hint = QLabel(head + "\n填完后这个窗口会自己关掉，课表会立刻刷新。")
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")
        root.addWidget(hint)

        self.url_edit = QLineEdit(self.server.url)
        self.url_edit.setReadOnly(True)
        root.addWidget(self.url_edit)

        row = QHBoxLayout()
        open_btn = QPushButton("再打开一次")
        open_btn.clicked.connect(self._open_again)
        row.addWidget(open_btn)
        copy_btn = QPushButton("复制地址")
        copy_btn.clicked.connect(self._copy)
        row.addWidget(copy_btn)
        row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(cancel_btn)
        root.addLayout(row)

        self.status = QLabel("等待网页提交…")
        self.status.setProperty("role", "hint")
        root.addWidget(self.status)

        note = QLabel("密码只在浏览器 → 本机回环 → westlake_survival 的内存里，"
                      "本项目不写盘、不记日志。")
        note.setWordWrap(True)
        note.setProperty("role", "hint")
        root.addWidget(note)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(400)

        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._on_timeout)
        self._timeout.start(5 * 60 * 1000)      # 5 分钟没动静就放弃

    # ------------------------------------------------------------------
    def _open_again(self) -> None:
        QDesktopServices.openUrl(QUrl(self.server.url))

    def _copy(self) -> None:
        self.url_edit.selectAll()
        self.url_edit.copy()
        self.status.setText("地址已复制（选中的那串）")

    def _poll(self) -> None:
        if self.server.result is None:
            return
        self._timer.stop()
        self._timeout.stop()
        self.fetched = self.server.result
        self.accept()

    def _on_timeout(self) -> None:
        self._timer.stop()
        self.status.setText("等太久了，先关掉；需要的话再点一次按钮")
        self.reject()

    def done(self, code: int) -> None:            # noqa: D401 - Qt 的钩子
        self._timer.stop()
        self._timeout.stop()
        super().done(code)

    def stop_server(self) -> None:
        try:
            self.server.stop()
        except Exception:                        # noqa: BLE001
            pass
