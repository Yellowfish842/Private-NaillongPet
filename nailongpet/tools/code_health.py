"""代码体检：查多轮 AI 修改最容易留下的垃圾与逻辑错乱。

    python tools/code_health.py [--strict]
    python tools/code_health_selftest.py     # 用注入样例验证本工具本身

硬检查（--strict 命中即失败）
  1. 未使用 import（含 __init__.py，`__all__` 与子模块再导出豁免）
  2. 同一作用域重名定义（后一个静默覆盖前一个）
  3. 完全相同的函数体（复制粘贴）
  4. 死代码：方法级 + 传递性（只被死代码引用的也算死）
  5. 模块级循环 import（含 `from . import x` 这类边）
  6. PALETTE 色值在 colors.py 之外被重抄

只报告：长且分支多的函数、参数过多、`except ...: pass` 热点。
"""
from __future__ import annotations

import ast
import collections
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"__pycache__", ".venv", ".ruff_cache", ".pytest_cache"}
ROOT_MODULES = {"nailongpet.app", "nailongpet.launch", "nailongpet.petlog"}

# Qt 事件/框架回调：没有显式调用也不能当死代码。
QT_OVERRIDES = {
    "paintEvent", "resizeEvent", "showEvent", "hideEvent", "closeEvent",
    "mousePressEvent", "mouseReleaseEvent", "mouseMoveEvent",
    "mouseDoubleClickEvent", "contextMenuEvent", "wheelEvent", "enterEvent",
    "leaveEvent", "keyPressEvent", "keyReleaseEvent", "dragEnterEvent",
    "dragMoveEvent", "dragLeaveEvent", "dropEvent", "changeEvent",
    "focusInEvent", "dragEnterEvent", "resizeEvent",
    "focusOutEvent", "inputMethodEvent", "eventFilter", "event", "sizeHint",
    "minimumSizeHint", "heightForWidth", "paintGL", "initializeGL",
    "exec_", "onClose", "data", "paint", "drawContents", "styleHint",
    # 文件/流协议方法，由 logging 等调用
    "isatty", "fileno", "write", "flush", "read", "close", "writable",
}
SILENT_PLATFORM = {  # 平台/可选依赖守卫，静默失败是刻意的
    "dialogue/dnd_bridge.py", "petlog.py", "dialogue/ui_kit.py",
    "NailongPet_Timetable/timetable/qtcompat.py",
}


@dataclass
class Symbol:
    module: str
    qual: str
    kind: str
    lineno: int
    owner: str | None = None


class ModuleScan(ast.NodeVisitor):
    """单模块作用域分析：区分全局引用与局部变量，收集定义/引用。"""

    def __init__(self, module, path, tree):
        self.module = module
        self.path = path
        self.tree = tree
        self.symbols = {}          # qual -> Symbol
        self.methods = []          # Symbol(kind="method")
        self.duplicates = []       # (qual, first_lineno, second_lineno)
        self.refs = []             # (owner_qual | None, name)
        self.uses = set()          # 代码里真实使用的名字（不含 import 本身）
        self.local_scopes = []
        self.owner = None
        self.kinds = ["module"]
        self._names = [{}]         # 每层作用域的"名字 -> 行号"，查重名定义
        self._exports = set()

    def scan(self):
        self._exports = _exports(self.tree)
        for node in self.tree.body:
            self._define(node)
        self.visit(self.tree)
        return self

    # ---- 定义 ----
    def _define(self, node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            self._record(Symbol(self.module, node.name, kind, node.lineno))
            if kind == "class":
                self._class_body(node)

    def _class_body(self, node):
        self._names.append({})
        for sub in node.body:
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if _is_property_accessor(sub):
                    continue
                qual = node.name + "." + sub.name
                sym = Symbol(self.module, qual, "method", sub.lineno, node.name)
                self.methods.append(sym)
                name = sub.name
                if name in self._names[-1] and not name.startswith("__"):
                    self.duplicates.append(
                        (qual, self._names[-1][name], sub.lineno))
                self._names[-1][name] = sub.lineno
                self.symbols[qual] = sym
            elif isinstance(sub, ast.ClassDef):
                self._define(sub)
        self._names.pop()

    def _record(self, sym):
        name = sym.qual
        if name in self._names[-1] and not name.startswith("__"):
            self.duplicates.append((name, self._names[-1][name], sym.lineno))
        self._names[-1][name] = sym.lineno
        self.symbols[name] = sym

    # ---- 引用 ----
    def _ref(self, name):
        if any(name in scope for scope in self.local_scopes):
            return
        self.refs.append((self.owner, name))

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self._ref(node.id)
            self.uses.add(node.id)

    def visit_Attribute(self, node):
        self.refs.append((self.owner, node.attr))
        self.uses.add(node.attr)
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            self.refs.append((self.owner, alias.asname or alias.name.split(".")[0]))

    def visit_ImportFrom(self, node):
        for alias in node.names:
            if alias.name != "*":
                self.refs.append((self.owner, alias.asname or alias.name))

    def visit_FunctionDef(self, node):
        self._enter_function(node)

    def visit_AsyncFunctionDef(self, node):
        self._enter_function(node)

    def _enter_function(self, node):
        prev = self.owner
        for deco in node.decorator_list:      # 装饰器/默认值/注解也是引用
            self.visit(deco)
        for default in list(node.args.defaults) + list(node.args.kw_defaults):
            if default is not None:
                self.visit(default)
        for arg in (list(node.args.args) + list(node.args.kwonlyargs)
                    + list(node.args.posonlyargs)):
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if node.returns is not None:
            self.visit(node.returns)
        kind = self.kinds[-1]
        if kind == "module":
            self.owner = node.name
        elif kind == "class":
            self.owner = prev + "." + node.name
        # 函数里的嵌套函数：引用仍归到外层符号，便于可达性传播
        self.kinds.append("function")
        self.local_scopes.append(_bindings(node))
        for child in node.body:
            self.visit(child)
        self.local_scopes.pop()
        self.kinds.pop()
        self.owner = prev

    def visit_ClassDef(self, node):
        prev = self.owner
        for base in node.bases:          # 基类/元类也是引用
            self.visit(base)
        for kw in node.keywords:
            self.visit(kw)
        for deco in node.decorator_list:
            self.visit(deco)
        self.owner = (prev + "." + node.name) if prev else node.name
        self.kinds.append("class")
        self.local_scopes.append(set())
        for child in node.body:
            self.visit(child)
        self.local_scopes.pop()
        self.kinds.pop()
        self.owner = prev


def _is_property_accessor(node):
    for deco in node.decorator_list:
        if isinstance(deco, ast.Attribute) and deco.attr in (
                "setter", "deleter", "getter"):
            return True
    return False


def _bindings(func):
    names = {a.arg for a in func.args.args}
    names |= {a.arg for a in func.args.kwonlyargs}
    if func.args.vararg:
        names.add(func.args.vararg.arg)
    if func.args.kwarg:
        names.add(func.args.kwarg.arg)

    def walk(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                names.add(child.id)
            elif isinstance(child, ast.arg):
                names.add(child.arg)
            walk(child)

    walk(func)
    return names


def _exports(tree):
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "__all__"
                and isinstance(node.value, (ast.List, ast.Tuple))):
            return {e.value for e in node.value.elts if isinstance(e, ast.Constant)}
    return set()


def py_files():
    for dirpath, dirnames, filenames in os.walk(PKG):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith(".py"):
                yield Path(dirpath) / name


def mod_name(path):
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def is_test(path):
    return "tests" in path.relative_to(PKG).parts


def load_scans():
    scans = {}
    for path in py_files():
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            raise SystemExit("语法错误 %s: %s" % (path, exc))
        scans[mod_name(path)] = (path, src, ModuleScan(mod_name(path), path,
                                                      tree).scan())
    return scans


def check_unused_imports(scans):
    bad = []
    for module, (path, src, scan) in scans.items():
        used = set(scan.uses)
        used |= scan._exports
        used |= _comment_words(src)
        lines = src.splitlines()
        for node in ast.walk(scan.tree):
            if getattr(node, "lineno", 0) and "noqa" in lines[node.lineno - 1]:
                continue
            if isinstance(node, ast.Import):
                for alias in node.names:
                    local = alias.asname or alias.name.split(".")[0]
                    if local not in used:
                        bad.append((path, node.lineno, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name == "*" or local in used:
                        continue
                    if path.name == "__init__.py" and module + "." + local in scans:
                        continue
                    bad.append((path, node.lineno, alias.name))
    return bad


def _comment_words(src):
    words = set()
    for line in src.splitlines():
        pos = line.find("#")
        if pos >= 0:
            words.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", line[pos:]))
    return words


def check_duplicates(scans):
    seen = collections.defaultdict(list)
    for _module, (path, _src, scan) in scans.items():
        if is_test(path):
            continue
        for node in ast.walk(scan.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if len(node.body) < 3:
                continue
            body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
            seen[hashlib.md5(body.encode()).hexdigest()].append(
                (path, node.name, node.lineno))
    return [v for v in seen.values() if len(v) > 1]


def check_redefinitions(scans):
    out = []
    for module, (_p, _src, scan) in scans.items():
        for qual, first, second in scan.duplicates:
            out.append((module, qual, first, second))
    return out


def check_cycles(scans):
    known = set(scans)
    deps = {module: _with_parents(
        _import_edges(module, scan, top_level_only=True), known)
        for module, (_p, _src, scan) in scans.items()}
    return _tarjan(deps)


def _with_parents(edges, known):
    out = set(edges)
    for target in list(edges):
        parts = target.split(".")
        for i in range(1, len(parts)):
            prefix = ".".join(parts[:i])
            if prefix in known:
                out.add(prefix)
    return out


def _import_edges(module, scan, top_level_only=False):
    """模块依赖边。top_level_only=True 只看模块级 import（真循环）。"""
    edges = set()
    parts = module.split(".")
    is_pkg = scan.path.name == "__init__.py"

    def add(node):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                up = node.level - (1 if is_pkg else 0)
                base = parts[:len(parts) - up] if up else parts[:]
                if node.module:
                    base = base + node.module.split(".")
                target = ".".join(base)
                edges.add(target)
                for alias in node.names:
                    edges.add(target + "." + alias.name)
            elif node.module:
                edges.add(node.module)
        elif isinstance(node, ast.Import):
            edges.update(a.name for a in node.names)

    if not top_level_only:
        for node in ast.walk(scan.tree):
            add(node)
        return edges

    stack = list(scan.tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            continue
        add(node)
        for attr in ("body", "orelse", "finalbody"):
            stack.extend(getattr(node, attr, []) or [])
        for handler in getattr(node, "handlers", []) or []:
            stack.extend(handler.body)
    return edges


def _tarjan(deps):
    # 父包 ↔ 子模块是 Python 的正常关系（包 __init__ 会导入子模块），不算循环。
    pruned = {}
    for src, targets in deps.items():
        pruned[src] = {t for t in targets
                       if not (t.startswith(src + ".") or src.startswith(t + "."))}
    deps = pruned
    known = set(deps)
    index, low, stack, on_stack, result = {}, {}, [], set(), []
    counter = [0]

    def strongconnect(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in deps.get(v, ()):
            if w not in known:
                continue
            if w not in index:
                strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                result.append(sorted(comp))

    for node in sorted(known):
        if node not in index:
            strongconnect(node)
    return result


def check_dead(scans):
    """方法级 + 传递性死代码：只被死代码引用的符号不会因为被引用而复活。"""
    strings = set()
    dynamic = set()
    name_to_syms = collections.defaultdict(list)
    all_syms = []
    for module, (_p, _src, scan) in scans.items():
        for sym in list(scan.symbols.values()):
            all_syms.append(sym)
            name_to_syms[sym.qual.rsplit(".", 1)[-1]].append(sym)
        for node in ast.walk(scan.tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value.strip()
                # 只认"整串就是一个名字"的情况；文档/句子不算动态派发
                if text and len(text) < 60 and not any(c.isspace() for c in text):
                    strings.add(text)
            elif (isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Name)
                  and node.func.id in ("getattr", "setattr", "hasattr", "delattr")
                  and len(node.args) >= 2
                  and isinstance(node.args[1], ast.Constant)
                  and isinstance(node.args[1].value, str)):
                dynamic.add(node.args[1].value)

    live_modules = _live_modules(scans)
    alive = set()

    def mark(qual, module):
        key = module + ":" + qual
        if key in alive or module not in scans:
            return
        alive.add(key)
        scan = scans[module][2]
        ctor = scan.symbols.get(qual + ".__init__")
        if ctor is not None:
            mark(ctor.qual, module)
        for name in QT_OVERRIDES:       # 框架会调用的事件方法当作入口
            ev = scan.symbols.get(qual + "." + name)
            if ev is not None:
                mark(ev.qual, module)
        for owner, name in scan.refs:
            if owner != qual:
                continue
            for target in name_to_syms.get(name, ()):
                mark(target.qual, target.module)

    for module, (_p, _src, scan) in scans.items():
        in_test = is_test(scan.path)
        if module in ROOT_MODULES:
            for sym in scan.symbols.values():
                if sym.kind != "method":
                    mark(sym.qual, module)
        has_live_code = in_test or module in live_modules
        if has_live_code:
            for owner, name in scan.refs:
                if owner is None:
                    for target in name_to_syms.get(name, ()):
                        mark(target.qual, target.module)
        for exported in scan._exports:
            for target in name_to_syms.get(exported, ()):
                if target.module == module:
                    mark(target.qual, module)

    dead, exempt = [], []
    for sym in all_syms:
        if ".tools." in sym.module or sym.module.endswith(".tools"):
            continue
        if is_test(scans[sym.module][0]):
            continue
        base = sym.qual.rsplit(".", 1)[-1]
        if base.startswith("__") or base in QT_OVERRIDES:
            continue
        if sym.qual in scans[sym.module][2]._exports:
            continue
        if base in dynamic:
            exempt.append((sym.module, sym.qual, sym.lineno, sym.kind, "getattr 派发"))
            continue
        # 短名/常用词（icon、clear…）出现在字符串里多半是 dict key，不算派发
        distinctive = len(base) >= 8 or "_" in base
        if base in strings and distinctive and sym.kind != "method":
            why = ("公开导出" if sym.qual in scans[sym.module][2]._exports
                   else "字符串派发")
            exempt.append((sym.module, sym.qual, sym.lineno, sym.kind, why))
            continue
        if sym.module + ":" + sym.qual not in alive:
            dead.append((sym.module, sym.qual, sym.lineno, sym.kind))
    return dead, exempt


def _live_modules(scans):
    known = set(scans)
    graph = {module: _with_parents(_import_edges(module, scan), known)
             for module, (_p, _src, scan) in scans.items()}
    queue = [m for m in scans if m in ROOT_MODULES or is_test(scans[m][0])]
    live = set()
    while queue:
        cur = queue.pop()
        if cur in live:
            continue
        live.add(cur)
        for nxt in graph.get(cur, ()):
            if nxt in scans and nxt not in live:
                queue.append(nxt)
    return live


def check_palette_leaks(scans):
    """PALETTE 的色值不该在别的文件里再抄一遍（唯一来源 colors.py）。"""
    import importlib.util
    colors_path = Path(__file__).resolve().parents[1] / "colors.py"
    spec = importlib.util.spec_from_file_location("_np_colors", colors_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    PALETTE = module.PALETTE
    values = {v.lower(): k for k, v in PALETTE.items()}
    allowed = {"colors.py", "ui_kit.py"}
    hits = []
    for _module, (path, src, _scan) in scans.items():
        if is_test(path) or path.name in allowed or "tools" in path.parts:
            continue
        for lineno, line in enumerate(src.splitlines(), 1):
            low = line.lower()
            for value, key in values.items():
                if value in low:
                    hits.append((path, lineno, key, value))
    return hits


def report_long(scans):
    rows = []
    for _module, (path, _src, scan) in scans.items():
        if is_test(path):
            continue
        for node in ast.walk(scan.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                size = node.end_lineno - node.lineno + 1
                branches = sum(isinstance(n, (ast.If, ast.For, ast.While,
                                              ast.Try, ast.BoolOp, ast.IfExp))
                               for n in ast.walk(node))
                args = len(node.args.args) + len(node.args.kwonlyargs)
                rows.append((size, branches, args, path, node.name))
    return rows


def report_silent(scans):
    counter = collections.Counter()
    for _module, (path, src, scan) in scans.items():
        if is_test(path):
            continue
        lines = src.splitlines()
        rel = str(path.relative_to(PKG))
        for node in ast.walk(scan.tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if len(node.body) != 1 or not isinstance(node.body[0], ast.Pass):
                continue
            line = lines[node.lineno - 1] if node.lineno else ""
            nxt = lines[node.lineno] if node.lineno < len(lines) else ""
            if "# why:" in line or "# why:" in nxt:
                continue
            counter[rel] += 1
    return counter


def main(argv):
    strict = "--strict" in argv
    scans = load_scans()
    unused = check_unused_imports(scans)
    dups = check_duplicates(scans)
    redefs = check_redefinitions(scans)
    dead, exempt = check_dead(scans)
    cycles = check_cycles(scans)
    longs = report_long(scans)
    silent = report_silent(scans)
    leaks = check_palette_leaks(scans)

    print("扫描 %d 个模块" % len(scans))
    print("未使用 import: %d" % len(unused))
    for path, line, name in unused[:20]:
        print("  %s:%d %s" % (path.relative_to(ROOT), line, name))
    print("重复定义（后者覆盖前者）: %d" % len(redefs))
    for module, qual, first, second in redefs[:10]:
        print("  %s %s 第 %d 行被第 %d 行覆盖" % (module, qual, first, second))
    print("完全重复的函数体: %d 组" % len(dups))
    for group in dups[:5]:
        print("  " + " | ".join("%s:%s@%d" % (p.relative_to(ROOT), n, l)
                                for p, n, l in group))
    print("死代码（含传递性）: %d" % len(dead))
    for module, qual, line, kind in dead[:20]:
        print("  %s %s（%s，第 %d 行）" % (module, qual, kind, line))
    if "--show-exempt" in argv:
        by_why = collections.Counter(e[4] for e in exempt)
        print("豁免: %d（%s），逐条如下：" % (
            len(exempt), "，".join("%s %d" % (k, v) for k, v in by_why.items())))
        for module, qual, line, _kind, why in exempt[:40]:
            print("  %s %s（第 %d 行，%s）" % (module, qual, line, why))
    print("循环 import: %d 组" % len(cycles))
    print("PALETTE 色值外泄: %d" % len(leaks))
    for path, line, key, value in leaks[:10]:
        print("  %s:%d %s=%s（应从 colors.PALETTE 取）"
              % (path.relative_to(ROOT), line, key, value))
    for cycle in cycles[:5]:
        print("  " + " ↔ ".join(cycle))

    print("\n报告项（不拦截）")
    heavy = [r for r in longs if r[0] > 80 and r[1] > 15]
    print("长且分支多（>80 行且 >15 分支）: %d" % len(heavy))
    for size, branches, args, path, name in heavy[:5]:
        print("  %4d 行/%2d 分支/%d 参数 %s:%s"
              % (size, branches, args, path.relative_to(ROOT), name))
    fat = sorted(longs, key=lambda r: -r[2])[:5]
    print("参数最多的函数:")
    for _size, _branches, args, path, name in fat:
        print("  %2d 参数 %s:%s" % (args, path.relative_to(ROOT), name))
    print("except ...: pass 合计 %d，热点:" % sum(silent.values()))
    for path, count in silent.most_common(6):
        tag = ""
        if path not in SILENT_PLATFORM and count > 3:
            tag = "  ← 业务路径，建议补日志"
        print("  %3d %s%s" % (count, path, tag))

    problems = (len(unused) + len(dups) + len(redefs) + len(dead)
                + len(cycles) + len(leaks))
    if problems:
        print("\n发现 %d 处问题%s" % (problems, "，--strict 判定失败" if strict else ""))
        return 1 if strict else 0
    print("\n体检通过：无未用 import、无重名覆盖、无重复函数、无死代码、"
          "无循环 import、无色值外泄")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
