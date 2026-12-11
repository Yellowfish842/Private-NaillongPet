from __future__ import annotations

__version__ = "1.1.0"

from . import weeks   # noqa: E402,F401
from .model import (                                 # noqa: E402,F401
    COLOR_PALETTE,
    DEFAULT_PERIODS,
    Board,
    Course,
    Session,
    Term,
)
from .service import TimetableService  # noqa: E402,F401
from .settings import Settings                       # noqa: E402,F401

__all__ = [
    "Board",
    "COLOR_PALETTE",
    "Course",
    "DEFAULT_PERIODS",
    "Session",
    "Settings",
    "Term",
    "TimetableService",
    "__version__",
    "weeks",
]
