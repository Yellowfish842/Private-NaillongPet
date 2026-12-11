from __future__ import annotations

import threading
from pathlib import Path

from .service import MaterialsService

_LOCK = threading.Lock()
_SERVICE: MaterialsService | None = None
_DB_PATH: Path | None = None


def default_db_path() -> Path:
    from ... import appdirs
    legacy = Path(__file__).resolve().parents[1] / "data"
    return appdirs.adopt_legacy(legacy, "materials") / "nailongpet.db"


def get_service(db_path: str | Path | None = None) -> MaterialsService:
    global _SERVICE, _DB_PATH
    path = Path(db_path) if db_path else default_db_path()
    with _LOCK:
        if _SERVICE is None or path != _DB_PATH:
            _SERVICE = MaterialsService(path)
            _DB_PATH = path
        return _SERVICE
