"""支持 `python -m nailongpet.canvas`（默认打开数据查看器）。"""
import sys

from .viewer import main

if __name__ == "__main__":
    sys.exit(main())
