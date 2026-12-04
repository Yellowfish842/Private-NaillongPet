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
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import seed, weeks as wk
from .model import COLOR_PALETTE, Board, Course, Session, Term
from .settings import Settings
from .store import Store

BACKUP_KEEP = 12


@dataclass
class ImportResult:
    ok: bool = False
    source: str = ""
    message: str = ""
    courses: int = 0
    sessions: int = 0
    periods: int = 0               # 这次顺带换掉的作息有几节（0 = 没动作息）
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if not self.ok:
            return self.message or "导入失败"
        text = "导入 {0} 门课、{1} 节课".format(self.courses, self.sessions)
        if self.periods:
            text += "，课节时间换成 {0} 节".format(self.periods)
        if self.warnings:
            text += "（{0} 条提示）".format(len(self.warnings))
        return text




def _time_minutes(value) -> int | None:
    """``"08:00"`` → 480；认不出来返回 None。"""
    text = str(value or "").strip()
    try:
        hour, minute = text.split(":")[:2]
        hour, minute = int(hour), int(minute)
    except (ValueError, TypeError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute




class TimetableService:
    def __init__(
        self,
        data_dir: Path | str | None = None,
        db_path: Path | str | None = None,
        allow_demo: bool = True,
        package_dir: Path | str | None = None,
    ):
        self.package_dir = Path(package_dir) if package_dir else Path(__file__).resolve().parents[1]
        self.data_dir = Path(data_dir) if data_dir else self.package_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "backup").mkdir(exist_ok=True)

        self.db_path = Path(db_path) if db_path else self.data_dir / "timetable.db"
        self.settings_path = self.data_dir / "settings.json"
        self.allow_demo = bool(allow_demo)
        self.store = Store(self.db_path)

        self._settings = Settings.load(self.settings_path)
        self._settings_mtime = self._mtime(self.settings_path)
        self._board: Board | None = None
        self._board_revision = -1
        self._board_request = ""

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
    # 接口探测
    # ------------------------------------------------------------------


    # ------------------------------------------------------------------
    # 读：组装 Board
    # ------------------------------------------------------------------
    def board(self, prefer: str = "local", refresh: bool = False) -> Board:
        """组装只读快照。课表是手动维护的，所以这里只读本地库（可选铺演示数据）。"""
        request = (prefer or "local").strip().lower()
        revision = self.store.revision()
        if (
            not refresh
            and self._board is not None
            and self._board_revision == revision
            and self._board_request == request
        ):
            return self._board

        warnings: list[str] = []
        key = "local"
        if request == "demo" and self.allow_demo:
            key = "demo"
            self.seed_demo()
        elif self.allow_demo and self.store.is_empty():
            self.seed_demo()
            warnings.append("课表是空的，已铺一份演示数据（右键课程可以改，也可以全删了自己加）")

        board = self._local_board(key, warnings)
        self._board = board
        self._board_revision = self.store.revision()
        self._board_request = request
        return board

    def _local_board(self, key: str, warnings: list[str]) -> Board:
        settings = self.settings()
        courses = self.store.courses()
        sessions = self.store.sessions()
        warnings = list(warnings) + list(settings.warnings)

        actual = self.store.get_meta("source", "local") or "local"
        label = self.store.get_meta("source_label", "") or "手动维护"
        detail = self.store.get_meta("source_path", "")
        imported_at = self.store.get_meta("imported_at", "")
        if detail:
            detail = "{0} · 导入于 {1}".format(detail, imported_at) if imported_at else detail

        if not sessions:
            warnings.append("课表是空的：双击空白格加课节，或用工具栏「＋课程 / ＋课节」")

        return Board(
            term=Term(settings.term_name, settings.term_start, settings.total_weeks),
            courses=courses,
            sessions=sessions,
            periods=list(settings.periods),
            source=actual if key in ("local", "auto") else key,
            source_label=label,
            source_detail=detail,
            warnings=warnings,
            demo=actual == "demo",
        )

    def demo_board(self) -> Board:
        """不写库的演示课表（自检 / 预览用）。"""
        board = seed.demo_board()
        settings = self.settings()
        board.periods = list(settings.periods)
        return board

    # ------------------------------------------------------------------
    # 写：演示数据
    # ------------------------------------------------------------------
    def seed_demo(self, backup: bool = True, reset_term: bool | None = None) -> int:
        """把演示课表写进库。

        ``reset_term`` 三态：``None`` = 用户没设过学期才写演示学期（默认，
        这样手改过 ``settings.json`` 的人重新打开面板不会被覆盖）；
        ``True`` = 面板里点了"重置为演示课表"，学期也一起重置；``False`` 不动学期。
        """
        if backup:
            self._backup("seed")
        term = seed.demo_term()
        courses = seed.demo_courses()
        sessions = seed.demo_sessions(courses)
        self.store.replace_all(courses, sessions, "demo")
        settings = self.settings()
        if reset_term is True or (
            reset_term is None and not (settings.term_start or settings.term_name)
        ):
            self.set_term(term)
        self.store.set_meta("source", "demo")
        self.store.set_meta("source_label", "演示数据")
        self.store.set_meta("source_path", "内置示例课表")
        self.store.set_meta("imported_at", datetime.now().isoformat(timespec="seconds"))
        self.store.set_meta("seeded", "1")
        self._invalidate()
        return len(sessions)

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
        deleted = self.store.delete_session(session_id)
        self._invalidate()
        return deleted

    # ------------------------------------------------------------------
    # 导入 / 导出
    # ------------------------------------------------------------------









    # ------------------------------------------------------------------
    # 导出 / 备份
    # ------------------------------------------------------------------
    def payload(self) -> dict:
        board = self._local_board("local", [])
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

    def export_json(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.payload(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return target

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

    def week_overview(self, week: int | None = None) -> dict:
        board = self.board()
        week = week if week is not None else board.current_week()
        stats = board.stats(week)
        stats["week"] = week
        stats["label"] = board.week_label(week)
        return stats




