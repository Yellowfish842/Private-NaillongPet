"""NailongPet 课表模块（timetable）。

对外只有四个入口，Qt 相关的东西一律延迟导入，保证数据层能在无界面环境里测试：

.. code-block:: python

    from timetable import TimetableService, briefing, attach

    service = TimetableService()          # 默认用本包 data/ 目录
    board = service.board()               # 只读快照：term / courses / sessions / periods
    print(service.briefing())             # "今天 3 节课，第一节 08:00 高等数学…"

    attach(pet)                           # 接进已有的 PetWindow（自动探测接口）

命令行：``python -m timetable`` 打开独立面板，``python -m timetable.integrate``
把面板接到桌宠上跑。
"""
from __future__ import annotations

__version__ = "1.1.0"

from . import aiimport, ics, seed, sources, textract, weeks   # noqa: E402,F401
from .model import (                                 # noqa: E402,F401
    COLOR_PALETTE,
    DEFAULT_PERIODS,
    Board,
    Course,
    Session,
    Term,
)
from .service import ImportResult, TimetableService  # noqa: E402,F401
from .settings import Settings                       # noqa: E402,F401

__all__ = [
    "Board",
    "COLOR_PALETTE",
    "Course",
    "DEFAULT_PERIODS",
    "ImportResult",
    "Session",
    "Settings",
    "Term",
    "TimetableService",
    "__version__",
    "aiimport",
    "attach",
    "briefing",
    "ics",
    "open_panel",
    "seed",
    "sources",
    "textract",
    "weeks",
]


def default_service(**kwargs) -> TimetableService:
    """按默认位置（本包 ``data/``）建一个 service。"""
    return TimetableService(**kwargs)


def briefing(now=None, service: TimetableService | None = None) -> str:
    """给桌宠气泡用的一句话。"""
    return (service or default_service()).briefing(now)


def open_panel(service: TimetableService | None = None, **kwargs):
    """创建（不显示）独立面板；需要 Qt，所以延迟导入。"""
    from .panel import TimetablePanel

    return TimetablePanel(service or default_service(), **kwargs)


def attach(pet, service: TimetableService | None = None, **kwargs):
    """把课表接进一个已有的桌宠窗口，返回接入器对象（要留引用）。"""
    from .integrate import attach as _attach

    return _attach(pet, service, **kwargs)
