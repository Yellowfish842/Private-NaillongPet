"""Canvas 接口层（桌宠的数据来源）。

只对外暴露 api 里的函数；界面层不要直接 import canvas_client：

    from nailongpet.canvas import snapshot
    data = snapshot()

桌宠主程序通过 ``nailongpet.desktop.canvas_bridge`` 打开详情窗口。
"""
from .api import (assignments, group_assignments, group_materials, materials,
                  snapshot, upcoming)

__all__ = [
    "snapshot",
    "assignments",
    "upcoming",
    "materials",
    "group_assignments",
    "group_materials",
]
