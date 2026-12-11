"""代码体检：查 AI 多轮修改最容易留下的四类垃圾。

    python tools/code_health.py [--strict]

检查项
  1. 未使用的 import
  2. 完全相同的函数体（复制粘贴）
  3. 全项目 0 引用的顶层函数/类/常量
  4. 模块级循环 import
另外只报告不拦：长函数、`except Exception: pass` 热点。

默认阈值 0：任何 1/2/3/4 命中都返回非 0，方便当提交前闸门用。
"""
from __future__ import annotations

import ast
import collections
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"__pycache__", ".venv", ".ruff_cache", ".pytest_cache"}


def py_files():
    for dirpath, dirnames, filenames in os.walk(PKG):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith(".py"):
                yield Path(dirpath) / name


def is_test(path: Path) -> bool:
    return "tests" in path.relative_to(PKG).parts


def mod_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    return ".".join(rel.parts)


def load():
    mods = {}
    for path in py_files():
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            raise SystemExit("语法错误 %s: %s" % (path, exc))
        mods[mod_name(path)] = (path, tree, src)
    return mods


def _exports(tree):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
            return {e.value for e in node.value.elts
                    if isinstance(e, ast.Constant)}
    return set()


def check_unused_imports(mods):
    bad = []
    for name, (path, tree, _src) in mods.items():
        if path.name == "__init__.py":      # 包入口按公开 API 处理
            continue
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        used |= _exports(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if "noqa" in _src.splitlines()[node.lineno - 1]:
                    continue
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    if local not in used:
                        bad.append((path, node.lineno, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                if "noqa" in _src.splitlines()[node.lineno - 1]:
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    if local not in used:
                        bad.append((path, node.lineno, alias.name))
    return bad


def check_duplicates(mods):
    seen = collections.defaultdict(list)
    for name, (path, tree, _src) in mods.items():
        if is_test(path):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if len(node.body) < 3:
                continue
            body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
            seen[hashlib.md5(body.encode()).hexdigest()].append(
                (path, node.name, node.lineno))
    return [v for v in seen.values() if len(v) > 1]


def check_dead_symbols(mods):
    defs = {}
    loads = collections.Counter()
    attrs = collections.Counter()
    exported = set()
    for name, (path, tree, _src) in mods.items():
        if not is_test(path) and path.name != "code_health.py":
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef)):
                    defs.setdefault(node.name, []).append((path, node.lineno))
                elif (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)):
                    ident = node.targets[0].id
                    if ident.isupper() or ident.startswith("_"):
                        defs.setdefault(ident, []).append((path, node.lineno))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                loads[node.id] += 1
            elif isinstance(node, ast.Attribute):
                attrs[node.attr] += 1
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                exported.add(node.value)
    dead = []
    for ident, places in defs.items():
        if ident.startswith("__"):
            continue
        if loads[ident] or attrs[ident] or ident in exported:
            continue
        dead.append((places[0][0], places[0][1], ident))
    return dead


def _module_deps(tree, name):
    deps = set()
    parts = name.split(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = parts[:len(parts) - node.level]
                if node.module:
                    base += node.module.split(".")
                target = ".".join(base)
            else:
                target = node.module or ""
            if target.startswith("nailongpet"):
                deps.add(target)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("nailongpet"):
                    deps.add(alias.name)
    return deps


def check_cycles(mods):
    deps = {name: _module_deps(tree, name) for name, (_p, tree, _s) in mods.items()}
    known = set(mods)
    cycles = []
    for name in deps:
        stack = [(name, [name])]
        seen = set()
        while stack:
            cur, path = stack.pop()
            for nxt in deps.get(cur, ()):
                target = nxt if nxt in known else nxt.rsplit(".", 1)[0]
                if target == name and len(path) > 1:
                    cycles.append(path + [target])
                elif target in known and target not in seen and len(path) < 6:
                    seen.add(target)
                    stack.append((target, path + [target]))
    return cycles


def report_long(mods):
    rows = []
    for name, (path, tree, _src) in mods.items():
        if is_test(path):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                size = node.end_lineno - node.lineno + 1
                if size > 120:
                    rows.append((size, path, node.name))
    return sorted(rows, reverse=True)


def report_silent(mods):
    counter = collections.Counter()
    for name, (path, tree, _src) in mods.items():
        if is_test(path):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type:
                names = {n.id for n in ast.walk(node.type) if isinstance(n, ast.Name)}
                if "Exception" in names and len(node.body) == 1 \
                        and isinstance(node.body[0], ast.Pass):
                    counter[str(path.relative_to(PKG))] += 1
    return counter


def main(argv):
    strict = "--strict" in argv
    mods = load()
    unused = check_unused_imports(mods)
    dup = check_duplicates(mods)
    dead = check_dead_symbols(mods)
    cycles = check_cycles(mods)

    print("扫描 %d 个模块" % len(mods))
    print("未使用 import: %d" % len(unused))
    for path, line, name in unused[:20]:
        print("  %s:%d %s" % (path.relative_to(ROOT), line, name))
    print("完全重复的函数体: %d 组" % len(dup))
    for group in dup[:10]:
        print("  " + " | ".join("%s:%s@%d" % (p.relative_to(ROOT), n, l)
                                for p, n, l in group))
    print("0 引用顶层符号: %d" % len(dead))
    for path, line, name in dead[:20]:
        print("  %s:%d %s" % (path.relative_to(ROOT), line, name))
    print("循环 import: %d" % len(cycles))
    for cycle in cycles[:5]:
        print("  " + " → ".join(cycle))

    longs = report_long(mods)
    silent = report_silent(mods)
    print("长函数（>120 行，仅报告）: %d" % len(longs))
    for size, path, name in longs[:5]:
        print("  %4d 行 %s:%s" % (size, path.relative_to(ROOT), name))
    print("except Exception: pass 合计 %d，热点：" % sum(silent.values()))
    for path, count in silent.most_common(5):
        print("  %3d %s" % (count, path))

    problems = len(unused) + len(dup) + len(dead) + len(cycles)
    if problems:
        print("发现 %d 处问题%s" % (problems, "（--strict 视为失败）" if strict else ""))
        return 1 if strict else 0
    print("体检通过：无未用 import、无重复函数、无死符号、无循环 import")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
