"""
用真实 Python 复核练习题的判题标准。

check_exercises.mjs 会把「参考答案 + 判题代码」导出到 .tmp/exercise_harness.json，
这里逐段用本机 Python 跑一遍，确认每一项都真的判 PASS。

用法：python tests/verify_exercises.py
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE.parent
DUMP = SITE / ".tmp" / "exercise_harness.json"
TMP = SITE / ".tmp" / "pyex"


def main() -> int:
    if not DUMP.exists():
        print(f"找不到 {DUMP}，请先运行：node tests/check_exercises.mjs")
        return 2

    data = json.loads(DUMP.read_text(encoding="utf-8"))
    TMP.mkdir(parents=True, exist_ok=True)

    total = 0
    failures = []

    for ex in data:
        for prog in ex["programs"]:
            total += 1
            script = TMP / "run.py"
            script.write_text(prog["code"], encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script)],
                capture_output=True, text=True, encoding="utf-8",
            )
            out = proc.stdout
            ok = "RESULT PASS" in out
            if not ok:
                failures.append((ex["id"], prog["name"], out.strip(), proc.stderr.strip()))

    print(f"真实 Python 复核：{total - len(failures)}/{total} 项判 PASS")

    if failures:
        print("\n以下项目在真实 Python 里没有判 PASS：")
        for ex_id, name, out, err in failures:
            print(f"\n  [{ex_id}] {name}")
            if out:
                print("    stdout:", out.replace("\n", " | "))
            if err:
                print("    stderr:", err.strip().splitlines()[-1] if err.strip() else "")
        return 1

    print("判题标准与真实 Python 行为一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
