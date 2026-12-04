"""NailongPet 课表模块（timetable）。

对外入口，Qt 相关的东西一律延迟导入，保证数据层能在无界面环境里测试：

.. code-block:: python

    from timetable import TimetableService, briefing

    service = TimetableService()          # 默认用本包 data/ 目录
    board = service.board()               # 只读快照：term / courses / sessions / periods
    print(service.briefing())             # "今天 3 节课，第一节 08:00 高等数学…"

命令行：``python -m timetable`` 打开独立面板；统一桌宠由
``nailongpet/app.py`` 装配。
"""
from __future__ import annotations

__version__ = "1.1.0"

from . import seed, weeks   # noqa: E402,F401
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
    "seed",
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
