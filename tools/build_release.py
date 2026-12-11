"""打包课程成品 zip：只装运行所需的代码、素材和启动器。

用法：python tools/build_release.py [输出路径]
默认输出到仓库根目录的 NailongPet_课程成品.zip（不进 git）。
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "nailongpet"
DEFAULT_OUT = ROOT / "NailongPet_课程成品.zip"

TOP_FILES = ("使用说明.txt", "启动奶龙.bat", "启动奶龙.command")
TOP_DIRS = ("奶龙桌宠.app",)

SKIP_DIRS = {"__pycache__", "tests", "data", ".venv", "docs", "tools",
             ".ruff_cache", ".pytest_cache", ".git"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".db", ".log", ".pptx", ".zip"}
SKIP_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def _keep(path: Path) -> bool:
    if any(part in SKIP_DIRS for part in path.parts):
        return False
    if path.name in SKIP_NAMES:
        return False
    return path.suffix.lower() not in SKIP_SUFFIXES


def collect():
    items = []
    for name in TOP_FILES:
        p = ROOT / name
        if not p.is_file():
            raise SystemExit("缺少文件：%s" % p)
        items.append(p)
    for name in TOP_DIRS:
        p = ROOT / name
        if not p.exists():
            raise SystemExit("缺少目录：%s" % p)
        items.extend(x for x in p.rglob("*") if x.is_file() and _keep(x))
    if not PKG.is_dir():
        raise SystemExit("缺少包目录：%s" % PKG)
    items.extend(x for x in PKG.rglob("*") if x.is_file() and _keep(x))
    return sorted(set(items))


def main(argv):
    out = Path(argv[1]) if len(argv) > 1 else DEFAULT_OUT
    files = collect()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in files:
            arc = Path("NailongPet") / path.relative_to(ROOT)
            z.write(path, arc.as_posix())
    size = out.stat().st_size / 1048576
    print("打包 %d 个文件 → %s（%.1f MB）" % (len(files), out, size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
