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
    "briefing",
    "open_panel",
    "weeks",
]


def default_service(**kwargs) -> TimetableService:
    return TimetableService(**kwargs)


def briefing(now=None, service: TimetableService | None = None) -> str:
    return (service or default_service()).briefing(now)


def open_panel(service: TimetableService | None = None, **kwargs):
    from .panel import TimetablePanel

    return TimetablePanel(service or default_service(), **kwargs)
