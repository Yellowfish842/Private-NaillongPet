import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


def suites():
    return sorted(p.stem for p in HERE.glob("test_*.py"))


def main():
    names = suites()
    failed = []
    for name in names:
        proc = subprocess.run(
            [sys.executable, "-m", "nailongpet.tests.%s" % name],
            cwd=str(ROOT), capture_output=True, text=True)
        out = (proc.stdout or "") + (proc.stderr or "")
        tail = [ln for ln in out.strip().splitlines() if ln.strip()
                and "warnings.warn" not in ln
                and "does not support" not in ln
                and "NotOpenSSL" not in ln]
        print("%-30s %s  %s" % (name,
                                "PASS" if proc.returncode == 0 else "FAIL",
                                tail[-1][:70] if tail else ""))
        if proc.returncode:
            failed.append(name)
    print("\n%d/%d 通过" % (len(names) - len(failed), len(names)))
    if failed:
        print("失败：" + "、".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
