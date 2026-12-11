"""课表服务层：面板、桌宠接入器都只跟这一层打交道。

职责：

* 把 ``settings.json`` + SQLite 组装成一只只读的 ``Board``；
* 增删改课程 / 课节（写库、备份、bump 版本号）；
* 给桌宠准备一句人话（``briefing``）。

课表**纯手动维护**：不接 Canvas、不识别文件、不抓教务系统，
导入通道全部去掉之后，唯一的数据来源就是面板上的「＋课程 / ＋课节」。

两条硬规则：

1. 读路径不抛异常：坏文件、坏库、坏配置都变成 ``Board.warnings`` 里的一行字；
2. 写路径先备份到 ``data/backup/``，再改库、bump 版本号。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import weeks as wk
from .model import DEFAULT_PERIODS, Board, Term
from .settings import Settings
from .store import Store

BACKUP_KEEP = 12


def _ensure_dir(path: Path) -> None:
    """mkdir -p，并容忍沙箱代理环境下 mkdir(exist_ok=True) 仍抛 FileExistsError 的误报。"""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        if not path.is_dir():
            raise


class TimetableService:
    def __init__(
        self,
        data_dir: Path | str | None = None,
        db_path: Path | str | None = None,
        package_dir: Path | str | None = None,
    ):
        self.package_dir = Path(package_dir) if package_dir else Path(__file__).resolve().parents[1]
        self.data_dir = Path(data_dir) if data_dir else self.package_dir / "data"
        _ensure_dir(self.data_dir)
        _ensure_dir(self.data_dir / "backup")

        self.db_path = Path(db_path) if db_path else self.data_dir / "timetable.db"
        self.settings_path = self.data_dir / "settings.json"
        self.store = Store(self.db_path)

        self._settings = Settings.load(self.settings_path)
        self._settings_mtime = self._mtime(self.settings_path)
        self._board: Board | None = None
        self._board_revision = -1

    # ------------------------------------------------------------------
    # 基础
    # ------------------------------------------------------------------
    @staticmethod
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    def settings(self) -> Settings:
        """每次读都看一眼文件有没有被手改过。"""
        mtime = self._mtime(self.settings_path)
        if mtime != self._settings_mtime:
            self._settings = Settings.load(self.settings_path)
            self._settings_mtime = mtime
        return self._settings

    def save_settings(self, **fields) -> Settings:
        settings = self.settings()
        for key, value in fields.items():
            if hasattr(settings, key):
                setattr(settings, key, value)
        settings.save(self.settings_path)
        self._settings_mtime = self._mtime(self.settings_path)
        self._invalidate()
        return settings

    def set_term(self, term: Term) -> None:
        self.save_settings(
            term_name=term.name,
            term_start=term.start,
            total_weeks=int(term.weeks or 20),
        )

    def revision(self) -> int:
        return self.store.revision()

    def _invalidate(self) -> None:
        self._board = None
        self._board_revision = -1

    # ------------------------------------------------------------------
    # 读：组装 Board
    # ------------------------------------------------------------------
    def board(self, refresh: bool = False) -> Board:
        """组装只读快照。课表是手动维护的，这里只读本地库。"""
        revision = self.store.revision()
        if (
            not refresh
            and self._board is not None
            and self._board_revision == revision
        ):
            return self._board

        board = self._local_board([])
        self._board = board
        self._board_revision = self.store.revision()
        return board

    def _local_board(self, warnings: list[str]) -> Board:
        settings = self.settings()
        courses = self.store.courses()
        sessions = self.store.sessions()
        warnings = list(warnings) + list(settings.warnings)

        if not sessions:
            warnings.append("课表是空的：双击空白格加课节，或用工具栏「＋课程 / ＋课节」")

        return Board(
            term=Term(settings.term_name, settings.term_start, settings.total_weeks),
            courses=courses,
            sessions=sessions,
            periods=list(DEFAULT_PERIODS),
            warnings=warnings,
        )

    def empty_board(self) -> Board:
        """不读库的空白课表，供面板完成首轮 UI 装配。"""
        settings = self.settings()
        return Board(
            term=Term(settings.term_name, settings.term_start, settings.total_weeks),
            periods=list(DEFAULT_PERIODS),
            warnings=list(settings.warnings),
        )

    # ------------------------------------------------------------------
    # 写：课程 / 课节
    # ------------------------------------------------------------------
    def add_course(self, **fields) -> int:
        course_id = self.store.add_course(fields)
        self._invalidate()
        return course_id

    def update_course(self, course_id: int, **fields) -> None:
        self.store.update_course(course_id, fields)
        self._invalidate()

    def delete_course(self, course_id: int) -> int:
        self._backup("before-delete-course")
        removed = self.store.delete_course(course_id)
        self._invalidate()
        return removed

    def add_session(self, **fields) -> int:
        session_id = self.store.add_session(fields)
        self._invalidate()
        return session_id

    def update_session(self, session_id: int, **fields) -> None:
        self.store.update_session(session_id, fields)
        self._invalidate()

    def delete_session(self, session_id: int) -> bool:
        self._backup("before-delete-session")
        deleted = self.store.delete_session(session_id)
        self._invalidate()
        return deleted

    # ------------------------------------------------------------------
    # 备份
    # ------------------------------------------------------------------
    def payload(self) -> dict:
        board = self._local_board([])
        courses = {course.id: course for course in board.courses}
        term = board.term
        return {
            "version": 1,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "term": term.as_dict(),
            "periods": [list(p) for p in board.periods],
            "courses": [
                {
                    "name": course.name,
                    "code": course.code,
                    "teacher": course.teacher,
                    "color": course.color,
                    "credit": float(course.credit or 0.0),
                    "note": course.note,
                }
                for course in board.courses
            ],
            "sessions": [
                {
                    "course": (courses.get(session.course_id).name if courses.get(session.course_id) else ""),
                    "weekday": int(session.weekday),
                    "start_period": int(session.start_period),
                    "end_period": int(session.end_period),
                    "weeks": session.weeks,
                    "location": session.location,
                    "teacher": session.teacher,
                    "note": session.note,
                }
                for session in board.sessions
            ],
        }

    def _backup(self, reason: str) -> Path | None:
        if self.store.is_empty():
            return None
        folder = self.data_dir / "backup"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "backup-{0}-{1}.json".format(wk.backup_stamp(), reason)
        try:
            target.write_text(
                json.dumps(self.payload(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError:
            return None
        files = sorted(folder.glob("backup-*.json"), key=self._mtime, reverse=True)
        for stale in files[BACKUP_KEEP:]:
            try:
                stale.unlink()
            except OSError:
                pass
        return target

    # ------------------------------------------------------------------
    # 给桌宠 / 别处用的一句话
    # ------------------------------------------------------------------
    def briefing(self, now: datetime | None = None) -> str:
        now = now or datetime.now()
        board = self.board()
        today = board.sessions_of_day(now.date())
        if not today:
            return "今天没有课，可以摸鱼～"
        first = today[0]
        text = "今天 {0} 节课，第一节 {1} {2}".format(
            len(today), board.period_start(first.start_period), board.course_name(first)
        )
        upcoming = board.next_class(now)
        if upcoming is not None:
            session, moment = upcoming
            text += "；下一节 {0} {1}".format(moment.strftime("%H:%M"), board.course_name(session))
        else:
            text += "；今天的课都上完了"
        return text

