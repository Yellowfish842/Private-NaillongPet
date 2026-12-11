"""code_health.py 的注入样例测试：证明六类问题真的会被抓到。

    python tools/code_health_selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import textwrap
from pathlib import Path

TOOL = Path(__file__).with_name("code_health.py")
spec = importlib.util.spec_from_file_location("code_health_under_test", TOOL)
ch = importlib.util.module_from_spec(spec)
sys.modules["code_health_under_test"] = ch
spec.loader.exec_module(ch)

FILES = {
    "pkg/__init__.py": """
        from .mod_dead import Holder
        from . import mod_cycle_a
    """,
    "pkg/entry.py": """
        from .mod_dead import Holder
        from .mod_transitive import top


        def main():
            Holder()
            top()
    """,
    "pkg/mod_dead.py": """
        class Holder:
            def __init__(self):
                self.value = 1

            def unused_method(self):
                return 2
    """,
    "pkg/mod_shadow.py": """
        def refresh():
            return 1
    """,
    "pkg/mod_shadow_user.py": """
        def local_user():
            refresh = 3
            return refresh
    """,
    "pkg/mod_dup.py": """
        def fmt():
            return "a"


        def fmt():
            return "b"


        def caller():
            return fmt()
    """,
    "pkg/mod_transitive.py": """
        def leaf():
            return 1


        def orphan_leaf():
            return 2


        def orphan_mid():
            return orphan_leaf()


        def orphan_top():
            return orphan_mid()


        def mid():
            return leaf()


        def top():
            return mid()
    """,
    "pkg/mod_cycle_a.py": """
        from . import mod_cycle_b


        def a():
            return 1
    """,
    "pkg/mod_cycle_b.py": """
        from . import mod_cycle_a


        def b():
            return 2
    """,
    "pkg/mod_hooks.py": """
        class Widget:
            def paintEvent(self, event):
                return None

            def eventFilter(self, obj, event):
                return False
    """,
    "pkg/mod_types.py": """
        from typing import List


        def norm(x):
            # type: (List[int]) -> int
            return len(x)
    """,
}

ok = 0
fail = []


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
    else:
        fail.append("%s %s" % (name, detail))


def build(tmp):
    root = Path(tmp)
    for rel, body in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return root


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = build(tmp)
        ch.ROOT = root
        ch.PKG = root / "pkg"
        ch.ROOT_MODULES = {"pkg.entry"}
        scans = ch.load_scans()

        unused = ch.check_unused_imports(scans)
        names = {(str(p.relative_to(root)), n) for p, _l, n in unused}
        check("__init__ 未使用 import 被抓到",
              ("pkg/__init__.py", "Holder") in names, names)
        check("typing 注释里用到的 import 不误报",
              ("pkg/mod_types.py", "List") not in names, names)

        dups = ch.check_redefinitions(scans)
        check("同名重复定义被抓到",
              any(q == "fmt" for _m, q, _f, _s in dups), dups)

        dead = ch.check_dead(scans)
        dead_names = {q for _m, q, _l, _k in dead}
        check("方法级死代码被抓到", "Holder.unused_method" in dead_names, dead_names)
        check("同名局部变量遮蔽不掩护死函数", "refresh" in dead_names, dead_names)
        check("传递性死代码全链条报出",
              {"orphan_top", "orphan_mid", "orphan_leaf"} <= dead_names, dead_names)
        check("仍在使用的调用链不误报", "top" not in dead_names and "mid" not in dead_names,
              dead_names)
        check("Qt 事件方法不误报",
              "Widget.paintEvent" not in dead_names
              and "Widget.eventFilter" not in dead_names, dead_names)

        cycles = ch.check_cycles(scans)
        flat = [" → ".join(c) for c in cycles]
        check("from . import 形成的真循环被抓到",
              any("mod_cycle_a" in c and "mod_cycle_b" in c for c in flat), flat)
        check("包 __init__ 与子模块的父子边不误报",
              not any("pkg" in c.split(" → ") for c in flat), flat)

    print("PASS %d / FAIL %d" % (ok, len(fail)))
    for item in fail:
        print("  FAIL", item)
    return 0 if not fail else 1


if __name__ == "__main__":
    raise SystemExit(main())
