"""
一次跑完所有自检。

用法：python tests/run_all.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE.parent

STEPS = [
    ("解释器差分测试（对照真实 Python）", [sys.executable, "tests/run_diff.py"]),
    ("练习自检（可解 + 初始代码不解）", ["node", "tests/check_exercises.mjs"]),
    ("练习判题标准复核（真实 Python）", [sys.executable, "tests/verify_exercises.py"]),
    ("课程内容自检（可运行示例 + 引用）", ["node", "tests/check_content.mjs"]),
    ("站点渲染自检（路由 + 判题链路）", ["node", "tests/check_site.mjs"]),
    ("打包（含包内自检）", ["node", "tests/package.mjs"]),
]


def main() -> int:
    results = []
    for title, cmd in STEPS:
        print("=" * 66)
        print(f"▸ {title}")
        print("=" * 66)
        proc = subprocess.run(cmd, cwd=str(SITE))
        results.append((title, proc.returncode == 0))
        print()

    print("=" * 66)
    print("汇总")
    print("=" * 66)
    for title, ok in results:
        print(f"  {'[通过]' if ok else '[失败]'}  {title}")

    failed = [t for t, ok in results if not ok]
    if failed:
        print(f"\n{len(failed)} 项未通过")
        return 1
    print("\n全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
