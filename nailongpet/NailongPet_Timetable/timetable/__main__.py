"""``python -m timetable`` → 打开独立面板。"""
from __future__ import annotations

import sys

from .panel import main

if __name__ == "__main__":
    sys.exit(main())
