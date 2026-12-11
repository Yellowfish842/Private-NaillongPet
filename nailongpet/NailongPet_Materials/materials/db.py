from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from collections.abc import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS material (
    id          TEXT PRIMARY KEY,
    course      TEXT,
    title       TEXT NOT NULL,
    path        TEXT,
    kind        TEXT,
    mtime       TEXT,
    indexed_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_material_course
    ON material(course);
CREATE INDEX IF NOT EXISTS idx_material_indexed_at
    ON material(indexed_at);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=3.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=3000")
    except sqlite3.DatabaseError:
        pass
    return conn


@contextmanager
def open_db(db_path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        if write:
            conn.commit()
    finally:
        conn.close()


def init_db(db_path: Path) -> None:
    with open_db(db_path, write=True) as conn:
        conn.executescript(SCHEMA)


def revision(db_path: Path) -> tuple[str, int]:
    with open_db(db_path) as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(indexed_at), ''), COUNT(*) FROM material"
        ).fetchone()
    return (str(row[0] or ""), int(row[1] or 0))
