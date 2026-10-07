"""
差分测试驱动（Python 主进程）。

背景：当前沙箱禁止 Node 用管道捕获子进程 stdout，所以方向反过来——
Python 当主进程调用 Node 执行 petpy.js，自己负责拿到真实 Python 的输出并比对。

用法：python tests/run_diff.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SITE = HERE.parent

# 注意：当前沙箱不允许写系统临时目录，临时文件必须落在工作区内
TMPDIR = SITE / ".tmp" / "diff"
DRIVER = HERE / "petpy_driver.mjs"


def load_cases() -> dict[str, str]:
    """从 diff_cases.py 里取出 CASES 字典，避免重复维护一份测试代码。"""
    ns: dict = {}
    source = (HERE / "diff_cases.py").read_text(encoding="utf-8")
    exec(compile(source, str(HERE / "diff_cases.py"), "exec"), ns)
    return ns["CASES"]


def real_python_output(code: str, tmpdir: Path) -> tuple[str, str | None]:
    """用本机真实 Python 跑一遍，返回 (stdout, stderr)。"""
    script = tmpdir / "case.py"
    script.write_text(code, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True, text=True, encoding="utf-8",
    )
    return proc.stdout, proc.stderr


def petpy_outputs(cases: dict[str, str]) -> dict:
    """批量交给 Node 执行 petpy，返回 {name: {output, error}}。"""
    TMPDIR.mkdir(parents=True, exist_ok=True)
    cases_file = TMPDIR / "cases.json"
    cases_file.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")

    proc = subprocess.run(
        ["node", str(DRIVER), str(cases_file)],
        capture_output=True, text=True, encoding="utf-8",
        cwd=str(SITE),
    )
    if proc.returncode != 0:
        print("Node 驱动执行失败：", file=sys.stderr)
        print(proc.stderr, file=sys.stderr)
        sys.exit(2)
    return {r["name"]: r for r in json.loads(proc.stdout)}


def normalize(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip()


def main() -> int:
    cases = load_cases()
    got = petpy_outputs(cases)
    tmpdir = TMPDIR / "py"
    tmpdir.mkdir(parents=True, exist_ok=True)

    passed = 0
    failures = []

    for name, code in cases.items():
        expected, py_err = real_python_output(code, tmpdir)
        result = got.get(name, {})
        actual = result.get("output", "")
        error = result.get("error")

        if py_err and py_err.strip():
            print(f"  ! {name}: 真实 Python 报错，请修测试用例\n{py_err}")
            failures.append((name, "测试用例本身有问题", py_err, actual))
            continue

        if normalize(expected) == normalize(actual):
            passed += 1
            print(f"  [OK] {name}")
        else:
            print(f"  [XX] {name}")
            failures.append((name, expected, None, actual, error))

    total = len(cases)
    print(f"\n{passed}/{total} 个用例通过")

    if failures:
        print("\n" + "=" * 70)
        print("失败详情")
        print("=" * 70)
        for item in failures:
            name = item[0]
            if item[1] == "测试用例本身有问题":
                print(f"\n### {name}\n真实 Python 报错:\n{item[2]}")
                continue
            _, expected, _, actual, error = item
            if error:
                print(f"\n### {name}\npetpy 抛出 {error['kind']}: {error['message']}"
                      f" (行 {error.get('line')})")
            exp_lines = normalize(expected).split("\n")
            act_lines = normalize(actual).split("\n")
            print(f"\n### {name}")
            print(f"{'行':>3} | {'真实 Python':<28} | petpy")
            print("-" * 70)
            for i in range(max(len(exp_lines), len(act_lines))):
                e = exp_lines[i] if i < len(exp_lines) else "<缺>"
                a = act_lines[i] if i < len(act_lines) else "<缺>"
                if e != a:
                    print(f"{i + 1:>3} | {e!r:<28} | {a!r}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
