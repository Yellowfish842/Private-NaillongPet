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
        from .mod_prop import Box
        from .mod_attr_live import use_dict
        from .mod_chain_user import go


        def main():
            Holder()
            top()
            box = Box()
            box.width = 2
            use_dict({})
            go()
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
    "pkg/mod_exempt.py": """
        TOOL_NAMES = ("unused_save",)


        def unused_save():
            return 1
    """,
    "pkg/mod_color.py": """
        # 注释里提到 #e8c96a 不该算泄漏
        COLOR = "#e8c96a"


        def doc():
            "docstring 里写 #e8c96a 也不算泄漏"
            return COLOR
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
    "pkg/mod_prop.py": """
        class Box:
            def __init__(self):
                self._w = 1

            @property
            def width(self):
                return self._w

            @width.setter
            def width(self, value):
                self._w = value
    """,
    "pkg/mod_hooks.py": """
        class Widget:
            def paintEvent(self, event):
                return None

            def eventFilter(self, obj, event):
                return False
    """,
    "pkg/mod_chain.py": """
        class Live:
            def run_task(self):
                return 1


        class Holder:
            def __init__(self):
                self.live = Live()
    """,
    "pkg/mod_unresolved.py": """
        class Orphan:
            def run_task(self):
                return 2
    """,
    "pkg/mod_chain_user.py": """
        from .mod_chain import Holder
        from .mod_unresolved import Orphan


        def go():
            h = Holder()
            h.live.run_task()


        def poke(thing):
            thing.run_task()
            return Orphan
    """,
    "pkg/probe/__init__.py": "",
    "pkg/probe/p2/__init__.py": "",
    "pkg/probe/p2/m.py": """
        from ..p3 import m


        def two():
            return m.three()
    """,
    "pkg/probe/p3/__init__.py": "",
    "pkg/probe/p3/m.py": """
        from ..p2 import m


        def three():
            return m.two()
    """,
    "pkg/mod_attr_dead.py": """
        def clear():
            return 1
    """,
    "pkg/mod_attr_live.py": """
        def use_dict(d):
            d.clear()
            return len(d)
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

        dead, exempt, suspect = ch.check_dead(scans)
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
        leaks = ch.check_palette_leaks(scans)
        check("PALETTE 色值外泄被抓到",
              any(str(p).endswith("mod_color.py") for p, _l, _k, _v in leaks), leaks)
        check("property setter 不报重名", not any(q.endswith(".width") for _m, q, _f, _s in dups), dups)
        check("局部变量构造推断后实例链算活着",
              "Holder.live" not in dead_names and "Live.run_task" not in dead_names,
              dead_names)
        check("解析不到的方法进 suspect 而不是 dead",
              any(q == "Orphan.run_task" for _m, q, _l, _w in suspect)
              and "Orphan.run_task" not in dead_names,
              (dead_names, suspect))
        check("别处的属性调用不复活同名顶层函数",
              "clear" in dead_names, dead_names)
        check("注释里的色值不算外泄",
              len([h for h in leaks if str(h[0]).endswith("mod_color.py")]) == 1,
              [h for h in leaks if str(h[0]).endswith("mod_color.py")])
        check("property 存取器不报死方法",
              not any(q.endswith(".width") for _m, q, _l, _k in dead), dead_names)
        check("from ..pkg import 子模块的循环边被抓到",
              any("pkg.probe.p2.m" in c and "pkg.probe.p3.m" in c for c in flat), flat)
        check("--show-exempt 能列出字符串豁免",
              any(q == "unused_save" for _m, q, _l, _k, _w in exempt), exempt)

    print("PASS %d / FAIL %d" % (ok, len(fail)))
    for item in fail:
        print("  FAIL", item)
    return 0 if not fail else 1


if __name__ == "__main__":
    raise SystemExit(main())
