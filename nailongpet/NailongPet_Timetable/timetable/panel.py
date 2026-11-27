"""独立课表面板（PyQt5）。

三种运行方式，**都能用**：

.. code-block:: bash

    python -m timetable                    # 独立面板（不启动桌宠）
    python -m timetable.panel --selftest   # 无头自检：截图到 data/panel_selftest.png
    python -m timetable.integrate          # 桌宠 + 面板（接入运行）

面板只依赖 ``TimetableService`` 和一个可选的 ``notify`` 回调（通常是
``pet.show_bubble``），**从不 import 桌宠**，这样它既能单独跑，也能被别的宿主塞进去。
"""
from __future__ import annotations

import sys
from datetime import datetime, time
from pathlib import Path

from . import aiimport
from . import campus, campus_web
from . import weeks as wk
from .dialogs import (AIConfigDialog, AIPreviewDialog, CampusDialog, CampusSyncDialog,
                     CourseDialog, SessionDialog, TermDialog)
from .grid import WeekGrid
from .model import Board, Session, Term, parse_hhmm
from .qtcompat import (
    DIALOG_ACCEPTED,
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColor,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QKeySequence,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QDesktopServices,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QShortcut,
    QThread,
    QTimer,
    QVBoxLayout,
    QWidget,
    Qt,
    Signal,
    exec_app,
    apply_ui_font,
    enable_high_dpi,
    exec_dialog,
    exec_menu,
)
from .service import ImportResult, TimetableService

IMPORT_FILTER = "课表文件 (*.ics *.json *.ical);;iCalendar (*.ics *.ical);;JSON (*.json);;所有文件 (*)"
AI_IMPORT_FILTER = (
    "课表文件 (*.pdf *.docx *.xlsx *.csv *.tsv *.txt *.md);;"
    "PDF (*.pdf);;Word (*.docx);;Excel (*.xlsx);;表格文本 (*.csv *.tsv);;所有文件 (*)"
)
SOURCE_ITEMS = [
    ("自动识别", "auto"),
    ("本地数据库", "local"),
    ("JSON 课表", "json"),
    ("iCalendar 文件", "ics"),
    ("Canvas LMS", "canvas"),
    ("演示数据", "demo"),
]


class SyncWorker(QThread):
    """Canvas 同步要联网，放到后台线程，别卡住面板。"""

    done = Signal(object)

    def __init__(self, service: TimetableService, parent=None):
        super().__init__(parent)
        self.service = service

    def run(self) -> None:  # noqa: D401 - Qt 入口
        try:
            result = self.service.sync_canvas()
        except Exception as exc:  # noqa: BLE001 - 线程里绝不能抛
            result = ImportResult(source="canvas", message=str(exc))
        self.done.emit(result)


class AIRecognizeWorker(QThread):
    """调大模型识别课表也要联网，同样放后台线程。"""

    done = Signal(object)

    def __init__(self, path: Path, periods: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self.path = path
        self.periods = periods

    def run(self) -> None:  # noqa: D401 - Qt 入口
        try:
            result = aiimport.recognize(self.path, periods=self.periods)
        except Exception as exc:  # noqa: BLE001 - 兜底，线程里不抛
            result = aiimport.Recognized(file_name=self.path.name,
                                         message="识别时出错：{0}".format(exc))
        self.done.emit(result)


class TimetablePanel(QWidget):
    closed = Signal()

    def __init__(self, service: TimetableService, notify=None, parent=None,
                 host_note: str = "", initial_source: str | None = None):
        super().__init__(parent)
        self.service = service
        self._notify_callback = notify
        self._host_note = host_note
        self._board: Board = self.service.demo_board()
        self._revision = -1
        self._week = 1
        self._request = initial_source or self.service.settings().preferred_source or "auto"
        self._selected: Session | None = None
        self._warnings: list[str] = []
        self._import_warnings: list[str] = []   # 上一次导入/同步带回来的提示
        self._worker: SyncWorker | None = None
        self._closing = False
        self._pending_close = False

        self.setObjectName("TimetablePanel")
        self.setWindowTitle("奶龙课表")
        self.resize(1180, 780)
        self.setMinimumSize(920, 620)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        self._build_ui()
        self._apply_style()
        self._load(prefer=self._request, reset_week=True)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        QShortcut(QKeySequence("Ctrl+Left"), self, activated=self._prev_week)
        QShortcut(QKeySequence("Ctrl+Right"), self, activated=self._next_week)
        QShortcut(QKeySequence("Ctrl+T"), self, activated=self._go_today)
        QShortcut(QKeySequence("Ctrl+N"), self, activated=lambda: self._new_session())

    # ==================================================================
    # UI
    # ==================================================================
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(10)

        # ---------- 标题 ----------
        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("📅  课表")
        title.setObjectName("Title")
        subtitle = QLabel("周视图 · 支持周次/单双周 · 双击格子直接改")
        self.subtitle_label = subtitle
        subtitle.setObjectName("Subtitle")
        self.source_badge = QLabel("数据源")
        self.source_badge.setObjectName("Badge")
        if self._host_note:
            self.source_badge.setToolTip("接入方式：" + self._host_note)
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch(1)
        header.addWidget(self.source_badge)
        root.addLayout(header)

        # ---------- 工具栏 ----------
        toolbar = QFrame()
        toolbar.setObjectName("Toolbar")
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(10, 8, 10, 8)
        tools.setSpacing(6)

        self.prev_btn = QPushButton("◀")
        self.prev_btn.setObjectName("Nav")
        self.prev_btn.setFixedWidth(34)
        self.prev_btn.setToolTip("上一周（Ctrl+←）")
        self.prev_btn.clicked.connect(self._prev_week)

        self.week_label = QLabel("第 1 周")
        self.week_label.setObjectName("WeekLabel")
        self.week_label.setAlignment(Qt.AlignCenter)
        self.week_label.setMinimumWidth(150)

        self.next_btn = QPushButton("▶")
        self.next_btn.setObjectName("Nav")
        self.next_btn.setFixedWidth(34)
        self.next_btn.setToolTip("下一周（Ctrl+→）")
        self.next_btn.clicked.connect(self._next_week)

        self.today_btn = QPushButton("本周")
        self.today_btn.setObjectName("Chip")
        self.today_btn.setToolTip("回到当前周（Ctrl+T）")
        self.today_btn.clicked.connect(self._go_today)

        self.week_combo = QComboBox()
        self.week_combo.setMinimumWidth(96)
        self.week_combo.setToolTip("直接跳到某一周")
        self.week_combo.currentIndexChanged.connect(self._on_week_combo)

        self.weekend_check = QCheckBox("显示周末")
        self.weekend_check.setChecked(True)
        self.weekend_check.stateChanged.connect(self._on_weekend_changed)

        tools.addWidget(self.prev_btn)
        tools.addWidget(self.week_label)
        tools.addWidget(self.next_btn)
        tools.addWidget(self.today_btn)
        tools.addWidget(self.week_combo)
        tools.addSpacing(6)
        tools.addWidget(self.weekend_check)
        tools.addStretch(1)

        self.new_session_btn = QPushButton("＋ 课节")
        self.new_session_btn.setObjectName("Primary")
        self.new_session_btn.setToolTip("新增一节课（Ctrl+N）")
        self.new_session_btn.clicked.connect(lambda: self._new_session())

        self.new_course_btn = QPushButton("＋ 课程")
        self.new_course_btn.clicked.connect(lambda: self._new_course())

        self.campus_btn = QPushButton("同步 i 西湖课程")
        self.campus_btn.setToolTip(
            "打开一个本地网页填学号和密码，从 SIS 把课表同步过来（导入前自动备份）")

        self.import_btn = QPushButton("导入")
        self.import_btn.setToolTip("从 ICS / JSON 导入，或同步 Canvas")
        self.import_btn.clicked.connect(self._show_import_menu)
        self.campus_btn.clicked.connect(self._sync_campus_web)

        self.term_btn = QPushButton("学期")
        self.term_btn.setToolTip("设置学期名称、开学日期和总周数")
        self.term_btn.clicked.connect(self._edit_term)

        self.export_btn = QPushButton("导出")
        self.export_btn.setToolTip("导出成 JSON，可以再导回来")
        self.export_btn.clicked.connect(self._export)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setToolTip("重新读取本地数据")
        self.refresh_btn.clicked.connect(lambda: self._load(prefer=self._request, refresh=True))

        tools.addWidget(self.new_session_btn)
        tools.addWidget(self.new_course_btn)
        tools.addWidget(self.campus_btn)
        tools.addWidget(self.import_btn)
        tools.addWidget(self.term_btn)
        tools.addWidget(self.export_btn)
        tools.addWidget(self.refresh_btn)
        root.addWidget(toolbar)

        # ---------- 主体：左边周视图，右边信息栏 ----------
        content = QHBoxLayout()
        content.setSpacing(10)

        self.grid_area = QScrollArea()
        self.grid_area.setObjectName("GridArea")
        self.grid_area.setWidgetResizable(True)
        self.grid_area.setFrameShape(QFrame.NoFrame)

        self.grid = WeekGrid()
        self.grid.sessionClicked.connect(self._on_session_clicked)
        self.grid.sessionActivated.connect(self._edit_session)
        self.grid.slotActivated.connect(self._on_slot_activated)
        self.grid.contextMenuRequested.connect(self._on_grid_menu)
        self.grid_area.setWidget(self.grid)
        content.addWidget(self.grid_area, 1)

        # 侧栏放进滚动区：窗口拉矮时是滚动，而不是把"编辑/删除"按钮切掉
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("SidebarArea")
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setFrameShape(QFrame.NoFrame)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sidebar_scroll.setFixedWidth(300)
        self.sidebar_scroll.setWidget(self._build_sidebar())
        content.addWidget(self.sidebar_scroll)
        root.addLayout(content, 1)

        # ---------- 底栏 ----------
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.status_label = QLabel("准备就绪")
        self.status_label.setObjectName("Status")
        self.warn_btn = QPushButton("")
        self.warn_btn.setObjectName("Warn")
        self.warn_btn.setVisible(False)
        self.warn_btn.clicked.connect(self._show_warnings)
        self.count_label = QLabel("")
        self.count_label.setObjectName("Status")
        footer.addWidget(self.status_label, 1)
        footer.addWidget(self.warn_btn)
        footer.addWidget(self.count_label)
        root.addLayout(footer)

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(286)
        outer = QVBoxLayout(sidebar)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # 本周概况
        card, body = self._card("本周")
        self.week_stat_label = QLabel("—")
        self.week_stat_label.setObjectName("Stat")
        self.week_stat_label.setWordWrap(True)
        self.week_range_label = QLabel("")
        self.week_range_label.setObjectName("Subtitle")
        body.addWidget(self.week_range_label)
        body.addWidget(self.week_stat_label)
        outer.addWidget(card)

        # 今天
        card, body = self._card("今天")
        self.today_label = QLabel("")
        self.today_label.setObjectName("Subtitle")
        body.addWidget(self.today_label)
        self.today_list = QListWidget()
        self.today_list.setObjectName("TodayList")
        self.today_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.today_list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.today_list.setMaximumHeight(104)
        self.today_list.itemDoubleClicked.connect(self._on_today_activated)
        body.addWidget(self.today_list)
        outer.addWidget(card)

        # 下一节
        card, body = self._card("下一节课")
        self.next_name_label = QLabel("—")
        self.next_name_label.setObjectName("NextName")
        self.next_name_label.setWordWrap(True)
        self.next_meta_label = QLabel("")
        self.next_meta_label.setObjectName("Subtitle")
        self.next_meta_label.setWordWrap(True)
        self.next_count_label = QLabel("")
        self.next_count_label.setObjectName("Countdown")
        body.addWidget(self.next_name_label)
        body.addWidget(self.next_meta_label)
        body.addWidget(self.next_count_label)
        outer.addWidget(card)

        # 数据源
        card, body = self._card("数据源")
        self.source_combo = QComboBox()
        for label, key in SOURCE_ITEMS:
            self.source_combo.addItem(label, key)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.source_detail_label = QLabel("")
        self.source_detail_label.setObjectName("Subtitle")
        self.source_detail_label.setWordWrap(True)
        self.interface_label = QLabel("")
        self.interface_label.setObjectName("Interfaces")
        self.interface_label.setWordWrap(True)
        # 六行探测结果都要看得见：按字高算，别写死像素（换字体 / 缩放会变）
        self.interface_label.setMaximumHeight(self.fontMetrics().height() * 8 + 16)
        body.addWidget(self.source_combo)
        body.addWidget(self.source_detail_label)
        body.addWidget(self.interface_label)
        outer.addWidget(card)

        # 选中的课
        card, body = self._card("选中的课")
        self.detail_label = QLabel("点一节课看详情，双击可以直接改。")
        self.detail_label.setObjectName("Detail")
        self.detail_label.setWordWrap(True)
        body.addWidget(self.detail_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.edit_btn = QPushButton("编辑")
        self.edit_btn.setObjectName("Chip")
        self.edit_btn.clicked.connect(self._edit_selected)
        self.course_btn = QPushButton("课程")
        self.course_btn.setObjectName("Chip")
        self.course_btn.setToolTip("编辑这门课的名称、教师、配色")
        self.course_btn.clicked.connect(self._edit_selected_course)
        self.delete_btn = QPushButton("删除")
        self.delete_btn.setObjectName("Danger")
        self.delete_btn.clicked.connect(self._delete_selected)
        buttons.addWidget(self.edit_btn)
        buttons.addWidget(self.course_btn)
        buttons.addWidget(self.delete_btn)
        body.addLayout(buttons)
        outer.addWidget(card)
        outer.addStretch(1)
        return sidebar

    @staticmethod
    def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 11)
        layout.setSpacing(5)
        label = QLabel(title)
        label.setObjectName("CardTitle")
        layout.addWidget(label)
        return card, layout

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QWidget#TimetablePanel {
                background: #fffdf5;
                color: #3f3427;
                font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", sans-serif;
                font-size: 14px;
            }
            QLabel { color: #3f3427; background: transparent; }
            QLabel#Title { font-size: 21px; font-weight: 700; }
            QLabel#Subtitle { color: #8a7a5c; }
            QLabel#Status { color: #8a7a5c; }
            QLabel#Badge {
                background: #fff1bf;
                color: #6b5a3a;
                border: 1px solid #e8c96a;
                border-radius: 10px;
                padding: 3px 10px;
                font-size: 12px;
            }
            QLabel#WeekLabel { font-size: 13px; font-weight: 700; color: #3f3427; }
            QLabel#Stat { font-size: 15px; font-weight: 700; }
            QLabel#NextName { font-size: 12px; font-weight: 700; }
            QLabel#Countdown { color: #b4801c; font-weight: 600; }
            QLabel#Detail { color: #4a3f2f; line-height: 150%; }
            QLabel#Interfaces { color: #8a7a5c; font-size: 11px; }
            QLabel#Preview { color: #6b5a3a; background: #fff8e0; border-radius: 6px; padding: 6px 8px; }
            QLabel#DialogTitle { font-size: 15px; font-weight: 700; }
            QLabel#Error { color: #a94435; }
            QDialog { background: #fffdf5; }
            QFrame#Toolbar {
                background: #fff7dd;
                border: 1px solid #f0dfae;
                border-radius: 12px;
            }
            QFrame#Sidebar { background: transparent; }
            QFrame#Card {
                background: #ffffff;
                border: 1px solid #eadfbf;
                border-radius: 12px;
            }
            QLabel#CardTitle {
                color: #8a7a5c;
                font-size: 12px;
                font-weight: 600;
            }
            QComboBox, QLineEdit {
                background: #ffffff;
                color: #3f3427;
                border: 1px solid #e8c96a;
                border-radius: 8px;
                padding: 5px 9px;
                min-height: 20px;
                selection-background-color: #ffe9a8;
                selection-color: #3f3427;
            }
            QComboBox::drop-down { border: none; width: 20px; }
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
                padding: 5px 12px;
                min-height: 20px;
            }
            QPushButton:hover { background: #fff1bf; }
            QPushButton:pressed { background: #ffe08a; }
            QPushButton:disabled { color: #b9ad95; border-color: #eadfc8; background: #faf6e9; }
            QPushButton#Primary { background: #ffd86b; border: 1px solid #dfb84a; font-weight: 600; }
            QPushButton#Primary:hover { background: #ffca45; }
            QPushButton#Chip { padding: 4px 10px; font-size: 13px; background: #fffaf0; }
            QPushButton#Nav { padding: 4px 0; font-size: 15px; }
            QPushButton#Danger {
                background: #fff8f4; color: #a94435; border: 1px solid #e3b2a8;
                padding: 4px 10px; font-size: 13px;
            }
            QPushButton#Danger:hover { background: #ffe3dc; }
            QPushButton#Danger:disabled { color: #c9b5ad; border-color: #eadfd9; background: #fbf6f2; }
            QPushButton#Warn {
                background: #fff4d6; color: #8a6a1a; border: 1px solid #e8c96a;
                padding: 2px 10px; font-size: 12px;
            }
            QListWidget#TodayList {
                background: #fffdf5;
                border: 1px solid #f2e8cc;
                border-radius: 8px;
                padding: 2px;
            }
            QListWidget#TodayList::item {
                padding: 5px 6px;
                border-radius: 5px;
                color: #4a3f2f;
            }
            QListWidget#TodayList::item:selected { background: #ffe9a8; color: #3f3427; }
            QScrollArea#GridArea { background: #fffdf5; border: none; }
            QScrollArea#SidebarArea { background: transparent; border: none; }
            QCheckBox { color: #6b5a3a; }
            QScrollBar:vertical { background: #fffdf5; width: 10px; margin: 4px 2px; }
            QScrollBar::handle:vertical { background: #e8d7a8; min-height: 28px; border-radius: 5px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar:horizontal { background: #fffdf5; height: 10px; margin: 2px 4px; }
            QScrollBar::handle:horizontal { background: #e8d7a8; min-width: 28px; border-radius: 5px; }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
            """
        )

    # ==================================================================
    # 数据装载
    # ==================================================================
    def _load(self, prefer: str | None = None, refresh: bool = True,
              reset_week: bool = False, select: int | None = None) -> None:
        if self._closing:
            return
        if prefer:
            self._request = prefer
        try:
            board = self.service.board(prefer=self._request, refresh=refresh)
        except Exception as exc:  # noqa: BLE001 - 读路径不该炸，但万一呢
            self._set_status("读取课表失败：{0}".format(exc))
            return
        self._board = board
        self._revision = self.service.revision()

        total = board.total_weeks()
        if reset_week or not (1 <= self._week <= total):
            self._week = board.current_week()
        self._week = max(1, min(total, self._week))
        self._apply_board(select=select)

    def _apply_board(self, select: int | None = None) -> None:
        board = self._board
        total = board.total_weeks()
        # 数据源自己的 warning + 上一次导入/同步带回来的 warning（两者都别丢）
        self._warnings = list(board.warnings) + [
            item for item in self._import_warnings if item not in board.warnings
        ]

        self.grid.set_board(board, week=self._week)
        self.grid.set_show_weekend(self.weekend_check.isChecked())
        self.week_label.setText("第 {0} 周".format(self._week))
        range_text = "第 {0} 周 · {1}".format(self._week, board.week_label(self._week))
        if board.term.start is None:
            range_text += "（日期按本周推算）"
        self.week_range_label.setText(range_text)
        self.subtitle_label.setText(
            "{0} · 双击格子加课，双击色块改课".format(board.term.name or "我的课表")
        )

        self.week_combo.blockSignals(True)
        self.week_combo.clear()
        for week in range(1, total + 1):
            self.week_combo.addItem("第 {0} 周".format(week), week)
        index = self.week_combo.findData(self._week)
        self.week_combo.setCurrentIndex(index if index >= 0 else 0)
        self.week_combo.blockSignals(False)

        self.prev_btn.setEnabled(self._week > 1)
        self.next_btn.setEnabled(self._week < total)
        self.today_btn.setEnabled(self._week != board.current_week())

        stats = board.stats(self._week)
        self.week_stat_label.setText(
            "{0} 节课 · {1} 门课 · {2} 学时".format(
                stats["sessions"], stats["courses"], stats["hours"]
            )
        )

        self.source_badge.setText(board.source_label or "数据源")
        self.source_detail_label.setText(board.source_detail or board.source_label)
        self._update_source_combo()
        self._update_interfaces()
        self._update_today()
        self._update_next()
        self._update_warnings()

        if select is not None:
            found = next((s for s in board.sessions if s.id == select), None)
            self._select(found)
        elif self._selected is not None:
            found = next((s for s in board.sessions if s.id == self._selected.id), None)
            self._select(found)
            if found is None:
                self.grid.set_selected(None)

        self.count_label.setText("共 {0} 门课 / {1} 节课".format(
            len(board.courses), len(board.sessions)))

    def _update_source_combo(self) -> None:
        self.source_combo.blockSignals(True)
        index = self.source_combo.findData(self._request)
        self.source_combo.setCurrentIndex(index if index >= 0 else 0)
        self.source_combo.blockSignals(False)

    def _update_interfaces(self) -> None:
        lines: list[str] = []
        try:
            statuses = self.service.detect()
        except Exception:  # noqa: BLE001
            statuses = []
        for status in statuses:
            mark = "✓" if status.available else "·"
            detail = status.detail.strip()
            if len(detail) > 30:
                detail = detail[:29] + "…"
            lines.append("{0} {1}：{2}".format(mark, status.label, detail or "可用"))
        try:
            ai_ok, ai_detail = aiimport.status()
        except Exception:      # noqa: BLE001
            ai_ok, ai_detail = False, "不可用"
        lines.append("{0} AI 识别：{1}".format("✓" if ai_ok else "·", ai_detail))
        self.interface_label.setText("\n".join(lines))

    def _update_today(self) -> None:
        board = self._board
        today = datetime.now().date()
        items = board.sessions_of_day(today)
        self.today_label.setText(
            "{0} · 第 {1} 周".format(wk.day_label(today), board.current_week(today))
        )
        self.today_list.clear()
        if not items:
            placeholder = QListWidgetItem("今天没有课，休息一下～")
            placeholder.setFlags(Qt.NoItemFlags)
            self.today_list.addItem(placeholder)
            return
        now = datetime.now().time()
        for session in items:
            start = board.period_start(session.start_period)
            text = "{0}  {1}".format(start, board.course_name(session))
            row = QListWidgetItem(text)
            row.setData(Qt.UserRole, session.id)
            row.setToolTip("{0}{1}\n{2}".format(
                session.location or "未填地点", "",
                "{0} {1}".format(board.period_label(session), board.period_text(session))))
            if parse_hhmm(board.period_end(session.end_period), time(9, 40)) < now:
                row.setForeground(QColor("#b9ad95"))
            self.today_list.addItem(row)

    def _update_next(self) -> None:
        board = self._board
        upcoming = board.next_class(datetime.now())
        if upcoming is None:
            self.next_name_label.setText("今天没有课了")
            self.next_meta_label.setText("好好休息，或者提前看看明天的课")
            self.next_count_label.setText("")
            return
        session, moment = upcoming
        self.next_name_label.setText(board.course_name(session))
        room = " · " + session.location if session.location else ""
        self.next_meta_label.setText("{0} 第 {1}-{2} 节{3}".format(
            wk.day_label(moment.date()), session.start_period, session.end_period, room))
        remaining = moment - datetime.now()
        minutes = max(0, int(remaining.total_seconds() // 60))
        if minutes >= 60:
            self.next_count_label.setText(
                "还有 {0} 小时 {1} 分".format(minutes // 60, minutes % 60))
        else:
            self.next_count_label.setText("还有 {0} 分钟".format(minutes))

    def _update_warnings(self) -> None:
        if self._warnings:
            self.warn_btn.setText("⚠ {0} 条提示".format(len(self._warnings)))
            self.warn_btn.setVisible(True)
        else:
            self.warn_btn.setText("")
            self.warn_btn.setVisible(False)

    def _show_warnings(self) -> None:
        if not self._warnings:
            return
        QMessageBox.information(
            self, "课表提示",
            "这些数据源在读取时有点问题，课表仍然可用：\n\n· " + "\n· ".join(self._warnings),
        )

    # ==================================================================
    # 周切换
    # ==================================================================
    def set_week(self, week: int) -> None:
        total = self._board.total_weeks()
        week = max(1, min(total, int(week)))
        if week == self._week:
            return
        self._week = week
        self._apply_board()

    def _prev_week(self) -> None:
        self.set_week(self._week - 1)

    def _next_week(self) -> None:
        self.set_week(self._week + 1)

    def _go_today(self) -> None:
        self.set_week(self._board.current_week())

    def _on_week_combo(self, _index: int) -> None:
        week = self.week_combo.currentData()
        if week is not None:
            self.set_week(int(week))

    def _on_weekend_changed(self, _state: int) -> None:
        self.grid.set_show_weekend(self.weekend_check.isChecked())

    def _on_source_changed(self, _index: int) -> None:
        key = str(self.source_combo.currentData() or "auto")
        self._import_warnings = []      # 换了数据源，之前导入的提示就不作数了
        self._set_status("正在切换数据源…")
        self._load(prefer=key, refresh=True, reset_week=True)
        self._set_status("{0}：第 {1} 周 · {2}".format(
            self._board.source_label, self._week, self._board.week_label(self._week)))

    # ==================================================================
    # 选中 / 详情
    # ==================================================================
    def _on_session_clicked(self, session: object) -> None:
        if isinstance(session, Session):
            self._select(session)

    def _select(self, session: Session | None) -> None:
        self._selected = session
        self.grid.set_selected(session.id if session else None)
        has = session is not None
        self.edit_btn.setEnabled(has)
        self.course_btn.setEnabled(has)
        self.delete_btn.setEnabled(has)
        if not has:
            self.detail_label.setText("点一节课看详情，双击可以直接改。")
            return
        board = self._board
        course = board.course_of(session)
        lines = [
            "<b>{0}</b>".format(board.course_name(session)),
            "{0} · {1} · {2}".format(
                wk.weekday_name(session.weekday),
                board.period_label(session),
                board.period_text(session),
            ),
        ]
        if session.location:
            lines.append("地点：" + session.location)
        teacher = session.teacher or (course.teacher if course else "")
        if teacher:
            lines.append("教师：" + teacher)
        lines.append("周次：" + board.weeks_text(session))
        if course and course.code:
            lines.append("课程代码：" + course.code)
        if session.note:
            lines.append("备注：" + session.note)
        self.detail_label.setText("<br>".join(lines))
        # 窗口矮的时候侧栏要滚动，选中后把详情和「编辑/删除」滚进视野。
        # 详情文字变长会让侧栏变高，所以等布局算两轮再滚。
        QTimer.singleShot(0, self._reveal_detail)
        QTimer.singleShot(60, self._reveal_detail)

    def _reveal_detail(self) -> None:
        # 「选中的课」是侧栏最后一张卡，滚到底就等于把它露出来；
        # 侧栏本来就放得下（max == 0）时什么都不做。
        try:
            bar = self.sidebar_scroll.verticalScrollBar()
            if bar.maximum() > 0:
                bar.setValue(bar.maximum())
        except Exception:  # noqa: BLE001 - 滚动失败不影响选中
            pass

    @property
    def selected(self) -> Session | None:
        return self._selected

    def _on_today_activated(self, item: QListWidgetItem) -> None:
        session_id = item.data(Qt.UserRole)
        if session_id is None:
            return
        session = next((s for s in self._board.sessions if s.id == session_id), None)
        if session is not None:
            self.set_week(self._board.current_week())
            self._select(session)
            self._edit_session(session)

    def _edit_selected(self) -> None:
        if self._selected is not None:
            self._edit_session(self._selected)

    def _edit_selected_course(self) -> None:
        if self._selected is None:
            return
        course = self._board.course_of(self._selected)
        if course is None:
            QMessageBox.information(self, "找不到课程", "这节课没有关联的课程记录。")
            return
        dialog = CourseDialog(course.as_dict(), parent=self)
        dialog.setStyleSheet(self.styleSheet())
        if exec_dialog(dialog) != DIALOG_ACCEPTED or not dialog.course():
            return
        data = dialog.course()
        assert data is not None
        self.service.update_course(course.id, **data)
        self._bubble("课程已更新")
        self._load(refresh=True, select=self._selected.id if self._selected else None)
        self._set_status("已更新课程「{0}」".format(data["name"]))

    def _delete_selected(self) -> None:
        if self._selected is None:
            return
        session = self._selected
        board = self._board
        answer = QMessageBox.question(
            self,
            "删除课节",
            "确定删除「{0} · {1} · {2}」吗？\n\n只删这一条课节，课程本身还在。".format(
                board.course_name(session), wk.weekday_name(session.weekday),
                board.period_label(session)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.service.delete_session(int(session.id))
        self._selected = None
        self.grid.set_selected(None)
        self._load(refresh=True)
        self._bubble("课节已删除")
        self._set_status("已删除一条课节")

    # ==================================================================
    # 新增 / 编辑
    # ==================================================================
    def _on_slot_activated(self, weekday: int, period: int) -> None:
        self._new_session(weekday=weekday, period=period)

    def _new_session(self, weekday: int | None = None, period: int | None = None) -> None:
        if weekday is None:
            weekday = datetime.now().isoweekday()
        if period is None:
            period = 1
        dialog = SessionDialog(self._board, weekday=weekday, period=period, parent=self)
        dialog.setStyleSheet(self.styleSheet())
        if exec_dialog(dialog) != DIALOG_ACCEPTED:
            return
        payload = dialog.payload()
        if not payload:
            return
        course_id = payload["course_id"]
        if payload.get("new_course"):
            course_id = self.service.add_course(**payload["new_course"])
        if course_id is None:
            QMessageBox.warning(self, "保存失败", "没有选择课程，课节没有保存。")
            return
        session_id = self.service.add_session(
            course_id=course_id,
            weekday=payload["weekday"],
            start_period=payload["start_period"],
            end_period=payload["end_period"],
            weeks=payload["weeks"],
            location=payload["location"],
            teacher=payload["teacher"],
            note=payload["note"],
        )
        self._load(refresh=True, select=session_id)
        self._bubble("课节已添加")
        self._set_status("已添加「{0}」".format(payload.get("course_name") or "课节"))

    def _edit_session(self, session: object) -> None:
        if not isinstance(session, Session):
            return
        dialog = SessionDialog(self._board, session=session, parent=self)
        dialog.setStyleSheet(self.styleSheet())
        if exec_dialog(dialog) != DIALOG_ACCEPTED:
            return
        payload = dialog.payload()
        if not payload:
            return
        course_id = payload["course_id"]
        if payload.get("new_course"):
            course_id = self.service.add_course(**payload["new_course"])
        if course_id is None:
            QMessageBox.warning(self, "保存失败", "没有选择课程，修改没有保存。")
            return
        self.service.update_session(
            int(session.id),
            course_id=course_id,
            weekday=payload["weekday"],
            start_period=payload["start_period"],
            end_period=payload["end_period"],
            weeks=payload["weeks"],
            location=payload["location"],
            teacher=payload["teacher"],
            note=payload["note"],
        )
        self._load(refresh=True, select=int(session.id))
        self._bubble("课节已更新")
        self._set_status("已更新课节")

    def _new_course(self) -> None:
        dialog = CourseDialog(parent=self)
        dialog.setStyleSheet(self.styleSheet())
        if exec_dialog(dialog) != DIALOG_ACCEPTED or not dialog.course():
            return
        data = dialog.course()
        assert data is not None
        self.service.add_course(**data)
        self._load(refresh=True)
        self._set_status("已添加课程「{0}」，接着加课节吧".format(data["name"]))
        self._bubble("课程已添加")

    def _edit_term(self) -> None:
        dialog = TermDialog(self._board.term, parent=self)
        dialog.setStyleSheet(self.styleSheet())
        if exec_dialog(dialog) != DIALOG_ACCEPTED or not dialog.payload():
            return
        data = dialog.payload()
        assert data is not None
        self.service.set_term(Term(data["name"], data["start"], int(data["weeks"])))
        self._load(refresh=True, reset_week=True)
        self._set_status("学期已更新：{0} · 共 {1} 周".format(
            data["name"] or "我的课表", data["weeks"]))
        self._bubble("学期已更新")

    # ==================================================================
    # 右键菜单
    # ==================================================================
    def _on_grid_menu(self, session: object, global_pos: object) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(self.styleSheet())
        if isinstance(session, Session):
            self._select(session)
            menu.addAction("编辑这节课", lambda: self._edit_session(session))
            menu.addAction("删除这节课", self._delete_selected)
            menu.addSeparator()
        menu.addAction("新增课节", lambda: self._new_session())
        menu.addAction("新增课程", self._new_course)
        menu.addSeparator()
        menu.addAction("学期设置…", self._edit_term)
        menu.addAction("导入…", self._show_import_menu)
        menu.addAction("刷新", lambda: self._load(refresh=True))
        exec_menu(menu, global_pos)

    # ==================================================================
    # 导入 / 导出 / 同步
    # ==================================================================
    # ---------------- 同步 i 西湖 ----------------

    def _sync_campus_web(self) -> None:
        """按钮 → 本机登录网页 → 浏览器填账号 → 抓课表 → 入库。

        密码不经手：网页把表单直接交给 westlake_survival 的内存凭据，
        这个函数只负责起服务、开浏览器、等结果。
        """
        if self.is_busy():
            self._set_status("上一个任务还在跑，等它结束…")
            return
        if not campus._survival_available():
            QMessageBox.information(
                self, "还差一个包",
                "这个按钮要用 westlake-survival 登录 SIS，先装上：\n\n"
                "    pip install westlake-survival\n\n"
                "装好后重启面板就能用了。（不想装，可以用「导入」里的"
                "「从 i西湖抓取课表…」，走 ICS 或网页另存那两条路。）")
            return

        profile = campus.load_profile(self.service.data_dir)
        has_saved = False
        try:
            from westlake_survival import sso

            has_saved = bool(sso.read_credentials_keyring())
        except Exception:                      # noqa: BLE001 - 没有钥匙串就当没保存
            has_saved = False

        server = campus_web.CampusLoginServer(prefill=profile.username,
                                              has_saved=has_saved)
        server.start()
        opened = False
        try:
            opened = bool(QDesktopServices.openUrl(QUrl(server.url)))
        except Exception:                      # noqa: BLE001 - 没浏览器就手动粘地址
            opened = False

        dialog = CampusSyncDialog(server, self, opened=opened)
        try:
            exec_dialog(dialog)
        finally:
            dialog.stop_server()

        outcome = dialog.fetched
        if outcome is None:
            self._set_status("已取消，课表没变")
            return
        if isinstance(outcome, Exception):
            self._set_status("同步失败")
            QMessageBox.warning(self, "同步失败", str(outcome))
            return

        self._set_status("正在把 {0} 写进课表…".format(outcome.source or "i西湖"))
        try:
            applied = campus.apply(
                self.service, outcome,
                origin=self.service.data_dir / "imports" / "campus")
        except Exception as exc:               # noqa: BLE001 - 抓到了但入库失败
            QMessageBox.warning(self, "导入失败", str(exc))
            self._set_status("导入失败")
            return
        if applied.ok:
            self._bubble("课表已换成 i西湖 的啦～")
        self._finish_import(applied, extra_warnings=outcome.warnings)

    def _show_import_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(self.styleSheet())
        menu.addAction("从 i西湖抓取课表…", self._campus_import)
        menu.addAction("用 AI 识别课表（PDF / Word / Excel）…", self._ai_import)
        menu.addAction("从文件导入（ICS / JSON）…", self._import_file)
        detected = self.service.pending_files()
        if detected:
            for path in detected[:4]:
                menu.addAction("导入 " + path.name, lambda p=path: self._import_path(p))
        menu.addSeparator()
        statuses = {s.key: s for s in self.service.detect()}
        canvas = statuses.get("canvas")
        if canvas is not None and canvas.available:
            menu.addAction("同步 Canvas 日历", self._sync_canvas)
        else:
            action = menu.addAction("同步 Canvas（未配置）")
            action.setEnabled(False)
        menu.addSeparator()
        menu.addAction("重新铺演示数据", self._reset_demo)
        button = self.import_btn
        exec_menu(menu, button.mapToGlobal(button.rect().bottomLeft()))

    def _campus_import(self) -> None:
        """从 i西湖 / 教务系统抓课表：对话框里抓，抓完预览，确认了才落库。"""
        if self.is_busy():
            self._set_status("上一个任务还在跑，等它结束…")
            return
        dialog = CampusDialog(profile=None, parent=self, data_dir=self.service.data_dir)
        if exec_dialog(dialog) != DIALOG_ACCEPTED or dialog.fetched is None:
            self._set_status("已取消，课表没变")
            return
        result = dialog.fetched
        self._set_status("正在把 {0} 写进课表…".format(result.source or "抓取结果"))
        try:
            applied = campus.apply(self.service, result,
                                   origin=self.service.data_dir / "imports" / "campus")
        except Exception as exc:            # noqa: BLE001 - 抓到了但入库失败也要说清楚
            QMessageBox.warning(self, "导入失败", str(exc))
            self._set_status("导入失败")
            return
        self._finish_import(applied, extra_warnings=result.warnings)

    def _import_file(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择课表文件", str(self.service.data_dir / "imports"), IMPORT_FILTER
        )
        if path:
            self._import_path(Path(path))

    # ---------------- AI 识别 ----------------

    def _ai_import(self) -> None:
        if self.is_busy():
            self._set_status("上一个任务还在跑，等它结束…")
            return
        config, why = aiimport.find_config()
        if config is None:
            answer = QMessageBox.question(
                self, "AI 识别还没配好",
                "还没找到能用的 API Key。现在填一个吗？\n\n" + why,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            )
            if answer != QMessageBox.Yes:
                self._set_status("AI 识别需要 API Key，先不导入")
                return
            dialog = AIConfigDialog(None, self)
            exec_dialog(dialog)
            if not dialog.saved_path:
                self._set_status("没保存配置，AI 识别仍不可用")
                return
            self._set_status("配置已保存到 {0}".format(dialog.saved_path))
            config, why = aiimport.find_config()
            if config is None:
                QMessageBox.warning(self, "还是没读到配置", why)
                return
        path, _filter = QFileDialog.getOpenFileName(
            self, "选择课表文件（PDF / Word / Excel）",
            str(self.service.data_dir / "imports"), AI_IMPORT_FILTER
        )
        if not path:
            self._set_status("准备就绪")
            return
        target = Path(path)
        self._set_status("正在读 {0}，让 {1} 识别…".format(target.name, config.model))
        self._bubble("让我看看这份课表…")
        worker = AIRecognizeWorker(target, list(self.service.settings().periods), self)
        worker.done.connect(lambda result, p=target: self._on_ai_done(result, p))
        worker.finished.connect(self._on_sync_finished)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_ai_done(self, result, path: Path) -> None:
        if self._closing:
            return
        if not getattr(result, "ok", False):
            message = getattr(result, "message", "") or "未知原因"
            self._set_status("AI 识别失败")
            self._bubble("这份课表我没看懂…")
            QMessageBox.warning(
                self, "AI 识别失败",
                "{0}\n\n文件：{1}\n\n"
                "可以试试：换成 .docx / .xlsx（比 PDF 好认）、"
                "或者「从文件导入」直接喂 JSON。".format(message, path.name),
            )
            return
        current_periods = list(self.service.settings().periods)
        dialog = AIPreviewDialog(result, self, current_periods=current_periods)
        exec_dialog(dialog)
        if not dialog.accepted:
            self._set_status("已取消，课表没变")
            return
        payload = dialog.payload()
        applied = self.service.apply_recognized(payload, origin=path)
        if applied.ok and applied.periods:
            self._bubble("课节时间也跟着换了 {0} 节…".format(applied.periods))
        self._finish_import(applied, extra_warnings=result.warnings)

    def _import_path(self, path: Path) -> None:
        suffix = path.suffix.lower()
        self._set_status("正在导入 {0}…".format(path.name))
        if suffix in (".ics", ".ical"):
            result = self.service.import_ics(path)
        else:
            result = self.service.import_json(path)
        self._finish_import(result)

    def _sync_canvas(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._set_status("Canvas 同步还在进行…")
            return
        self._set_status("正在问 Canvas 要日历…")
        self._bubble("正在同步 Canvas…")
        worker = SyncWorker(self.service, self)
        worker.done.connect(self._on_sync_done)
        worker.finished.connect(self._on_sync_finished)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_sync_done(self, result: object) -> None:
        if self._closing:
            return
        if isinstance(result, ImportResult):
            self._finish_import(result)
        else:
            self._set_status("Canvas 同步返回了意外的结果")

    def _on_sync_finished(self) -> None:
        self._worker = None
        if self._pending_close:
            self._pending_close = False
            self._closing = False       # 关窗流程还没走完，这里补上
            self.close()

    def _finish_import(self, result: ImportResult, extra_warnings=()) -> None:
        if result.ok:
            merged = list(result.warnings)
            for item in extra_warnings:
                if item not in merged:
                    merged.append(item)
            self._import_warnings = merged
            self._load(refresh=True, reset_week=True)
            message = result.summary()
            self._set_status(message)
            self._bubble(message)
        else:
            self._import_warnings = []
            self._set_status("导入失败：" + (result.message or "未知原因"))
            self._bubble("导入失败")
            QMessageBox.warning(
                self, "导入失败",
                (result.message or "未知原因")
                + ("\n\n" + "\n".join(result.warnings) if result.warnings else ""),
            )

    def _export(self) -> None:
        default = self.service.data_dir / "timetable-export.json"
        path, _filter = QFileDialog.getSaveFileName(
            self, "导出课表", str(default), "JSON (*.json)"
        )
        if not path:
            return
        try:
            target = self.service.export_json(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self._set_status("已导出到 {0}".format(target))
        self._bubble("课表已导出")

    def _reset_demo(self) -> None:
        answer = QMessageBox.question(
            self,
            "重新铺演示数据",
            "会用演示课表替换当前课表。\n（替换前会自动备份到 data/backup/）\n\n继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        count = self.service.seed_demo(reset_term=True)
        self._load(prefer="local", refresh=True, reset_week=True)
        self._set_status("已重新生成演示数据（{0} 节课）".format(count))

    # ==================================================================
    # 计时器 / 生命周期
    # ==================================================================
    def _tick(self) -> None:
        if self._closing or not self.isVisible():
            return
        try:
            revision = self.service.revision()
        except Exception:  # noqa: BLE001
            revision = self._revision
        if revision != self._revision:
            self._load(refresh=True, select=self._selected.id if self._selected else None)
            return
        self._update_next()
        if self._week == self._board.current_week():
            self.grid.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._load(refresh=True, select=self._selected.id if self._selected else None)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        self._timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._pending_close = True
            self._set_status("Canvas 同步还没完成，请稍候…")
            event.ignore()
            return
        self.closed.emit()
        super().closeEvent(event)

    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def wait_for_worker(self, timeout_ms: int = 5000) -> None:
        if self.is_busy() and self._worker is not None:
            self._worker.wait(timeout_ms)

    # ==================================================================
    # 小工具
    # ==================================================================
    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _bubble(self, text: str) -> None:
        if not self._notify_callback:
            return
        try:
            self._notify_callback(text)
        except Exception:  # noqa: BLE001 - 气泡炸了也不能影响面板
            pass

    def center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(
            area.center().x() - self.width() // 2,
            area.center().y() - self.height() // 2,
        )


def default_data_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data"


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="奶龙课表（独立面板）")
    parser.add_argument("--data", default=None, help="数据目录，默认本包 data/")
    parser.add_argument("--db", default=None, help="SQLite 路径，默认 <data>/timetable.db")
    parser.add_argument("--source", default=None,
                        help="数据源：auto / local / demo / json / ics / canvas")
    parser.add_argument("--week", type=int, default=None, help="打开时显示的周次")
    parser.add_argument("--no-demo", action="store_true", help="不自动铺演示数据")
    parser.add_argument("--selftest", action="store_true",
                        help="自动截图到 data/panel_selftest.png 后退出")
    args = parser.parse_args(argv)

    # 必须早于 QApplication：Windows 125% / 150% 时按真实比例渲染，
    # 而不是按 100% 画完再被系统拉伸（那样整屏字都糊）。
    enable_high_dpi()
    app = QApplication([sys.argv[0], *(argv or [])])
    apply_ui_font(app)
    app.setApplicationName("NailongPet Timetable")

    service = TimetableService(
        data_dir=Path(args.data) if args.data else default_data_dir(),
        db_path=Path(args.db) if args.db else None,
        allow_demo=not args.no_demo,
    )
    panel = TimetablePanel(service, initial_source=args.source)
    panel.center_on_screen()
    if args.week:
        panel.set_week(args.week)
    app.aboutToQuit.connect(panel.wait_for_worker)

    if args.selftest:
        target = service.data_dir / "panel_selftest.png"

        def _shot() -> None:
            panel.grab().save(str(target))
            print("panel screenshot:", target)

        QTimer.singleShot(900, _shot)
        QTimer.singleShot(1500, app.quit)

    panel.show()
    return exec_app(app)


if __name__ == "__main__":
    sys.exit(main())
