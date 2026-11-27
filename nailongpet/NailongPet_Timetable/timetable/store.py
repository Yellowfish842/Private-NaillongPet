"""SQLite 持久化：课程、课节、元数据。

约定（和面板的线程模型有关）：

* **每次调用都开一条新连接**，用完就关。这样面板主线程、导入线程、
  桌宠的气泡查询可以各用各的，不需要锁，也不会共享连接。
* 任何写操作都会把 ``meta.revision`` 加一，面板靠它判断"别处改了数据"，
  和资料库面板用的是同一套办法。
* 数据库文件可以随便删：删了就是空课表，下次启动会重新铺演示数据。
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from .model import Course, Session

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS course (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT    NOT NULL DEFAULT '',
    code    TEXT    NOT NULL DEFAULT '',
    teacher TEXT    NOT NULL DEFAULT '',
    color   TEXT    NOT NULL DEFAULT '',
    credit  REAL    NOT NULL DEFAULT 0,
    note    TEXT    NOT NULL DEFAULT '',
    source  TEXT    NOT NULL DEFAULT 'local'
);
CREATE TABLE IF NOT EXISTS session (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id    INTEGER,
    weekday      INTEGER NOT NULL DEFAULT 1,
    start_period INTEGER NOT NULL DEFAULT 1,
    end_period   INTEGER NOT NULL DEFAULT 1,
    weeks        TEXT    NOT NULL DEFAULT '',
    location     TEXT    NOT NULL DEFAULT '',
    teacher      TEXT    NOT NULL DEFAULT '',
    note         TEXT    NOT NULL DEFAULT '',
    source       TEXT    NOT NULL DEFAULT 'local'
);
CREATE INDEX IF NOT EXISTS idx_session_course ON session(course_id);
"""

_COURSE_FIELDS = ("name", "code", "teacher", "color", "credit", "note", "source")
_SESSION_FIELDS = (
    "course_id", "weekday", "start_period", "end_period",
    "weeks", "location", "teacher", "note", "source",
)


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.ensure()

    # ------------------------------------------------------------------
    # 连接与建表
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass  # 某些网络盘不支持 WAL，退回默认日志模式即可
        return conn

    def ensure(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('revision', '1')"
            )
            conn.commit()

    # ------------------------------------------------------------------
    # 元数据
    # ------------------------------------------------------------------
    def _get_meta(self, conn: sqlite3.Connection, key: str, default: str = "") -> str:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def get_meta(self, key: str, default: str = "") -> str:
        with closing(self._connect()) as conn:
            return self._get_meta(conn, key, default)

    def set_meta(self, key: str, value: str) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                (key, str(value)),
            )
            self._bump(conn)
            conn.commit()

    def _bump(self, conn: sqlite3.Connection) -> int:
        try:
            current = int(self._get_meta(conn, "revision", "1"))
        except ValueError:
            current = 1
        revision = current + 1
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('revision', ?)",
            (str(revision),),
        )
        return revision

    def touch(self) -> int:
        with closing(self._connect()) as conn:
            revision = self._bump(conn)
            conn.commit()
            return revision

    def revision(self) -> int:
        try:
            return int(self.get_meta("revision", "1"))
        except ValueError:
            return 1

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------
    def courses(self) -> list[Course]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM course ORDER BY name COLLATE NOCASE"
            ).fetchall()
        return [Course.from_row(row) for row in rows]

    def sessions(self) -> list[Session]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM session ORDER BY weekday, start_period, end_period"
            ).fetchall()
        return [Session.from_row(row) for row in rows]

    def counts(self) -> tuple[int, int]:
        with closing(self._connect()) as conn:
            courses = conn.execute("SELECT COUNT(*) AS n FROM course").fetchone()["n"]
            sessions = conn.execute("SELECT COUNT(*) AS n FROM session").fetchone()["n"]
        return int(courses), int(sessions)

    def is_empty(self) -> bool:
        _courses, sessions = self.counts()
        return sessions == 0

    # ------------------------------------------------------------------
    # 课程
    # ------------------------------------------------------------------
    @staticmethod
    def _course_values(data: dict) -> dict:
        return {
            "name": str(data.get("name") or ""),
            "code": str(data.get("code") or ""),
            "teacher": str(data.get("teacher") or ""),
            "color": str(data.get("color") or ""),
            "credit": float(data.get("credit") or 0.0),
            "note": str(data.get("note") or ""),
            "source": str(data.get("source") or "local"),
        }

    def add_course(self, data: dict) -> int:
        values = self._course_values(data)
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "INSERT INTO course({0}) VALUES({1})".format(
                    ", ".join(_COURSE_FIELDS),
                    ", ".join("?" for _ in _COURSE_FIELDS),
                ),
                [values[key] for key in _COURSE_FIELDS],
            )
            self._bump(conn)
            conn.commit()
            return int(cursor.lastrowid)

    def update_course(self, course_id: int, data: dict) -> None:
        values = self._course_values(data)
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE course SET {0} WHERE id = ?".format(
                    ", ".join("{0} = ?".format(key) for key in _COURSE_FIELDS)
                ),
                [values[key] for key in _COURSE_FIELDS] + [int(course_id)],
            )
            self._bump(conn)
            conn.commit()

    def delete_course(self, course_id: int) -> int:
        """删课程，连带删掉它的课节；返回被删掉的课节数。"""
        with closing(self._connect()) as conn:
            removed = conn.execute(
                "SELECT COUNT(*) AS n FROM session WHERE course_id = ?", (int(course_id),)
            ).fetchone()["n"]
            conn.execute("DELETE FROM session WHERE course_id = ?", (int(course_id),))
            conn.execute("DELETE FROM course WHERE id = ?", (int(course_id),))
            self._bump(conn)
            conn.commit()
        return int(removed)

    # ------------------------------------------------------------------
    # 课节
    # ------------------------------------------------------------------
    @staticmethod
    def _session_values(data: dict) -> dict:
        start = int(data.get("start_period") or 1)
        end = int(data.get("end_period") or start)
        if end < start:
            start, end = end, start
        weekday = int(data.get("weekday") or 1)
        weekday = min(7, max(1, weekday))
        return {
            "course_id": int(data["course_id"]) if data.get("course_id") else None,
            "weekday": weekday,
            "start_period": max(1, start),
            "end_period": max(1, end),
            "weeks": str(data.get("weeks") or ""),
            "location": str(data.get("location") or ""),
            "teacher": str(data.get("teacher") or ""),
            "note": str(data.get("note") or ""),
            "source": str(data.get("source") or "local"),
        }

    def add_session(self, data: dict) -> int:
        values = self._session_values(data)
        with closing(self._connect()) as conn:
            cursor = conn.execute(
                "INSERT INTO session({0}) VALUES({1})".format(
                    ", ".join(_SESSION_FIELDS),
                    ", ".join("?" for _ in _SESSION_FIELDS),
                ),
                [values[key] for key in _SESSION_FIELDS],
            )
            self._bump(conn)
            conn.commit()
            return int(cursor.lastrowid)

    def update_session(self, session_id: int, data: dict) -> None:
        values = self._session_values(data)
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE session SET {0} WHERE id = ?".format(
                    ", ".join("{0} = ?".format(key) for key in _SESSION_FIELDS)
                ),
                [values[key] for key in _SESSION_FIELDS] + [int(session_id)],
            )
            self._bump(conn)
            conn.commit()

    def delete_session(self, session_id: int) -> bool:
        with closing(self._connect()) as conn:
            cursor = conn.execute("DELETE FROM session WHERE id = ?", (int(session_id),))
            self._bump(conn)
            conn.commit()
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # 整体替换（导入用）
    # ------------------------------------------------------------------
    def replace_all(self, courses: list[Course], sessions: list[Session], source: str) -> tuple[int, int]:
        """清空后写入一批课程 + 课节；返回 (课程数, 课节数)。

        导入是"整套换成新表"，所以先清空。清空前 service 会备份到
        ``data/backup/``，用户不会因此丢数据。
        """
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM session")
            conn.execute("DELETE FROM course")

            id_map: dict[str, int] = {}
            for course in courses:
                cursor = conn.execute(
                    "INSERT INTO course(name, code, teacher, color, credit, note, source)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        course.name, course.code, course.teacher, course.color,
                        float(course.credit or 0.0), course.note, source,
                    ),
                )
                new_id = int(cursor.lastrowid)
                if course.id is not None:
                    id_map[str(course.id)] = new_id
                id_map["name:" + course.name] = new_id

            written = 0
            for session in sessions:
                course_id = None
                if session.course_id is not None:
                    course_id = id_map.get(str(session.course_id))
                values = self._session_values({
                    "course_id": course_id,
                    "weekday": session.weekday,
                    "start_period": session.start_period,
                    "end_period": session.end_period,
                    "weeks": session.weeks,
                    "location": session.location,
                    "teacher": session.teacher,
                    "note": session.note,
                    "source": source,
                })
                conn.execute(
                    "INSERT INTO session({0}) VALUES({1})".format(
                        ", ".join(_SESSION_FIELDS),
                        ", ".join("?" for _ in _SESSION_FIELDS),
                    ),
                    [values[key] for key in _SESSION_FIELDS],
                )
                written += 1

            self._bump(conn)
            conn.commit()
            return len(courses), written

    def clear(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM session")
            conn.execute("DELETE FROM course")
            self._bump(conn)
            conn.commit()

    def dump(self) -> dict:
        """当前库的纯 JSON 形式，用于备份/导出。"""
        return {
            "courses": [c.as_dict() for c in self.courses()],
            "sessions": [s.as_dict() for s in self.sessions()],
            "revision": self.revision(),
        }
