"""支持 `python -m nailongpet.desktop`（不用写 .main）。"""
from .main import main

if __name__ == "__main__":
    raise SystemExit(main())
