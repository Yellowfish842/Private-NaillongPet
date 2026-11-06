"""SQLite access for the Materials library.

The table definition intentionally matches ``interfaces.md`` v1:

    material(id, course, title, path, kind, mtime, indexed_at)

Extracted text is kept in sidecar files under ``data/materials_text/`` so the
shared database schema does not need an extra column.  This keeps the contract
frozen while still letting ``search_docs(q)`` search document bodies.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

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
    """Open one connection.

    Every thread gets its own connection.  WAL lets the UI keep reading while
    an add/index worker writes, and the busy timeout avoids immediate
    ``database is locked`` errors during a short write.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=3.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=3000")
    except sqlite3.DatabaseError:
        # A read-only or temporarily locked database should still be usable.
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
    """Create the materials table if the desktop base has not created it."""
    with open_db(db_path, write=True) as conn:
        conn.executescript(SCHEMA)


def revision(db_path: Path) -> tuple[str, int]:
    """Return a cheap value that changes when the materials table changes."""
    with open_db(db_path) as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(indexed_at), ''), COUNT(*) FROM material"
        ).fetchone()
    return (str(row[0] or ""), int(row[1] or 0))
