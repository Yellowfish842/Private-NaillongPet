"""Convenience module-level API.

Host code should normally create one ``MaterialsService`` and inject it into
the panel / chat module.  These helpers exist for quick scripts and for the
literal ``search_docs(q)`` contract:

    from materials import search_docs
    search_docs("极限")
"""
from __future__ import annotations

import threading
from pathlib import Path

from .service import MaterialsService

_LOCK = threading.Lock()
_SERVICE: MaterialsService | None = None
_DB_PATH: Path | None = None


def default_db_path() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "nailongpet.db"


def get_service(db_path: str | Path | None = None) -> MaterialsService:
    global _SERVICE, _DB_PATH
    path = Path(db_path) if db_path else default_db_path()
    with _LOCK:
        if _SERVICE is None or _DB_PATH != path:
            _SERVICE = MaterialsService(path)
            _DB_PATH = path
        return _SERVICE


def search_docs(q: str) -> list[dict]:
    return get_service().search_docs(q)
