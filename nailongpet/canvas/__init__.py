"""Canvas 接口层（桌宠的数据来源）。

只对外暴露 api 里的函数；界面层不要直接 import canvas_client：

    from nailongpet.canvas import snapshot
    data = snapshot()

命令行工具（在仓库根目录跑）：

    python -m nailongpet.canvas.setup_token     配置 Canvas 地址和 token
    python -m nailongpet.canvas.check_canvas    连接诊断
    python -m nailongpet.canvas.peek            命令行看数据
    python -m nailongpet.canvas.demo_canvas     不需要账号，跑本地假服务器
    python -m nailongpet.canvas.viewer          图形界面的数据查看器（PyQt5）
    python -m nailongpet.canvas                 等同 viewer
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
