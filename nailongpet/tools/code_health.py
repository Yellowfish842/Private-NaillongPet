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
# 鸭子类型常见方法名：unknown base 时不能按名字复活，否则 dict.clear 会救活死方法。
DUCK_NAMES = {
    "clear", "connect", "disconnect", "get", "set", "items", "keys", "values",
    "update", "copy", "close", "read", "write", "append", "extend", "pop",
    "add", "remove", "insert", "sort", "join", "split", "strip", "format",
    "start", "run", "show", "hide", "move", "resize", "raise_",
    "setStyleSheet", "setText", "text", "setEnabled", "setVisible", "emit",
    "exec_", "wait", "is_running", "call", "data", "emit_changed",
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
    """单模块作用域分析：名字引用与属性引用分开收集，属性要能解析到真实符号。"""

    def __init__(self, module, path, tree):
        self.module = module
        self.path = path
        self.tree = tree
        self.symbols = {}          # qual -> Symbol
        self.methods = []          # Symbol(kind="method")
        self.duplicates = []       # (qual, first_lineno, second_lineno)
        self.name_refs = []        # (owner_qual | None, name)
        self.attr_refs = []        # (owner_qual | None, base_name | None, attr)
        self.import_refs = []      # (owner, level, module, name)
        self.self_types = {}       # 类 -> {属性: 类名}
        self.class_bases = {}      # 类 -> [基类简单名]
        self.method_returns = {}   # 类.方法 -> 返回类型名
        self.local_types = {}      # 函数 -> {变量: 类名}
        self.aliases = {}          # 本地名 -> 绝对模块名（import x / import x as y）
        self.from_imports = {}     # 本地名 -> (level, module | None, 原名)
        self.uses = set()
        self.local_scopes = []
        self.global_scopes = []
        self.owner = None
        self.kinds = ["module"]
        self._names = [{}]
        self._exports = set()

    def scan(self):
        self._exports = _exports(self.tree)
        for node in self.tree.body:
            self._define(node)
        self.visit(self.tree)
        return self

    # ---- 定义 ----
    def _define(self, node):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isidentifier():
                    self._record(Symbol(self.module, target.id, "var", node.lineno))
            return
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            self._record(Symbol(self.module, node.target.id, "var", node.lineno))
            return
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
                ret = sub.returns
                if isinstance(ret, ast.Name):
                    self.method_returns[qual] = ret.id
                elif (isinstance(ret, ast.Constant)
                      and isinstance(ret.value, str)):
                    self.method_returns[qual] = ret.value.split("|")[0].strip()
            elif isinstance(sub, ast.ClassDef):
                self._define(sub)
            elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                ann = sub.annotation
                if isinstance(ann, ast.Name):
                    self.self_types.setdefault(node.name, {})[sub.target.id] = ann.id
                elif (isinstance(ann, ast.Constant)
                      and isinstance(ann.value, str)):
                    self.self_types.setdefault(node.name, {})[
                        sub.target.id] = ann.value.split("|")[0].strip()
        self._names.pop()

    def _record(self, sym):
        name = sym.qual
        if name in self._names[-1] and not name.startswith("__"):
            self.duplicates.append((name, self._names[-1][name], sym.lineno))
        self._names[-1][name] = sym.lineno
        self.symbols[name] = sym

    # ---- 引用 ----
    def _ref(self, name):
        if any(name in scope for scope in self.global_scopes):
            self.name_refs.append((self.owner, name))
            return
        if any(name in scope for scope in self.local_scopes):
            return
        self.name_refs.append((self.owner, name))

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self._ref(node.id)
            self.uses.add(node.id)

    def visit_Attribute(self, node):
        chain = []
        cur = node.value
        while isinstance(cur, ast.Attribute):
            chain.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            chain.append(cur.id)
            chain.reverse()
            self.attr_refs.append((self.owner, tuple(chain), node.attr))
        else:
            self.attr_refs.append((self.owner, None, node.attr))
        self.uses.add(node.attr)
        self.generic_visit(node)

    def visit_Assign(self, node):
        call = node.value
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
            base = call.func.value
            if (isinstance(base, ast.Name) and base.id == "self"
                    and self.owner and "." in self.owner):
                klass = self.owner.rsplit(".", 1)[0]
                ret = self.method_returns.get(klass + "." + call.func.attr)
                if not ret and isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
                    if base.value.id == "self":
                        holder = self.self_types.get(klass, {}).get(base.attr)
                        if holder:
                            ret = self.method_returns.get(
                                holder + "." + call.func.attr)
                if ret:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            self.local_types.setdefault(
                                self.owner, {})[target.id] = ret
        cls = _called_class(node.value)
        if cls and isinstance(node.value, ast.Call):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    types = self.local_types.setdefault(self.owner, {})
                    types.setdefault(target.id, cls)
                elif (isinstance(target, ast.Attribute)
                      and isinstance(target.value, ast.Name)
                      and target.value.id == "self"):
                    klass = (self.owner.rsplit(".", 1)[0]
                             if self.owner and "." in self.owner else None)
                    if klass:
                        self.self_types.setdefault(klass, {})[target.attr] = cls
        if isinstance(node.value, ast.Attribute):
            chain = []
            cur = node.value
            while isinstance(cur, ast.Attribute):
                chain.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name):
                chain.append(cur.id)
                chain.reverse()
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.local_types.setdefault(self.owner, {})[target.id] = (
                            "chain", tuple(chain))
        if (isinstance(node.value, ast.Name)
                and node.value.id in self.local_types.get(self.owner, {})):
            known = self.local_types[self.owner][node.value.id]
            for target in node.targets:
                if (isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"):
                    klass = (self.owner.rsplit(".", 1)[0]
                             if self.owner and "." in self.owner else None)
                    if klass:
                        self.self_types.setdefault(klass, {})[target.attr] = known
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            local = alias.asname or alias.name.split(".")[0]
            self.aliases[local] = alias.name if alias.asname else local

    def visit_ImportFrom(self, node):
        for alias in node.names:
            if alias.name == "*":
                continue
            local = alias.asname or alias.name
            self.from_imports[local] = (node.level, node.module, alias.name)
            self.import_refs.append((self.owner, node.level,
                                     node.module, alias.name))

    def visit_FunctionDef(self, node):
        self._enter_function(node)

    def visit_AsyncFunctionDef(self, node):
        self._enter_function(node)

    def _enter_function(self, node):
        prev = self.owner
        for deco in node.decorator_list:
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
        ann = {}
        for arg in (list(node.args.args) + list(node.args.kwonlyargs)
                    + list(node.args.posonlyargs)):
            ann_node = arg.annotation
            if isinstance(ann_node, ast.Name):
                ann[arg.arg] = ann_node.id
            elif (isinstance(ann_node, ast.Constant)
                  and isinstance(ann_node.value, str)):
                ann[arg.arg] = ann_node.value.split("|")[0].strip()
        if ann:
            self.local_types.setdefault(self.owner, {}).update(ann)
        self.kinds.append("function")
        self.local_scopes.append(_bindings(node))
        declared = set()
        for child in ast.walk(node):
            if isinstance(child, (ast.Global, ast.Nonlocal)):
                declared.update(child.names)
        self.global_scopes.append(declared)
        for child in node.body:
            self.visit(child)
        self.local_scopes.pop()
        self.global_scopes.pop()
        self.kinds.pop()
        self.owner = prev

    def visit_ClassDef(self, node):
        prev = self.owner
        names = []
        for base in node.bases:
            if isinstance(base, ast.Name):
                names.append(base.id)
            elif isinstance(base, ast.Attribute):
                names.append(base.attr)
        self.class_bases[node.name] = names
        for base in node.bases:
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


def _called_class(node):
    """`X()` / `pkg.X()` 里的 X 名字；不是构造调用就返回 None。"""
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr if func.attr[:1].isupper() else None
    return None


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
        if is_test(scan.path):
            continue        # 测试里同名局部赋值是常态，不算覆盖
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


def _abs_module(module, scan, level, name):
    if not level:
        return name or ""
    parts = module.split(".")
    up = level - (1 if scan.path.name == "__init__.py" else 0)
    base = parts[:len(parts) - up] if up > 0 else parts[:]
    if name:
        base += name.split(".")
    return ".".join(base)


def _resolve_import(scan, module, level, name):
    """返回被 import 的 (模块, 顶层符号) 或 (子模块, None)。"""
    target = _abs_module(module, scan, level, name)
    return target


def _build_edges(scans):
    """把引用解析成符号边；解析不到的属性一律不算（防短名函数被复活）。"""
    top = {}          # (module, 顶层名) -> qual
    classes = {}      # 简单类名 -> [(module, qual)]
    for module, (_p, _src, scan) in scans.items():
        for qual, sym in scan.symbols.items():
            if "." not in qual:
                top[(module, qual)] = qual
            if sym.kind == "class":
                classes.setdefault(qual, []).append((module, qual))

    edges = collections.defaultdict(set)   # (module, owner|None) -> {(m, qual)}
    unresolved = set()                     # 解析不到 owner 类型的属性名 -> suspect
    module_methods = collections.defaultdict(lambda: collections.defaultdict(list))
    global_methods = collections.defaultdict(list)
    for module, (_p, _src, scan) in scans.items():
        for sym in scan.methods:
            simple = sym.qual.rsplit(".", 1)[-1]
            module_methods[module][simple].append((module, sym.qual))
            global_methods[simple].append((module, sym.qual))

    def link(module, owner, targets):
        for target in targets:
            edges[(module, owner)].add(target)

    def symbol_in(module, name):
        if (module, name) in top:
            return [(module, name)]
        return []

    def class_of(name, module=None):
        hit = classes.get(name)

        if not hit:
            return None
        if module:
            for cand in hit:
                if cand[0] == module:
                    return cand
        return hit[0]

    def class_methods(module, class_qual, attr, seen=None):
        """沿基类链找方法（mixin 架构下 ChatWindow 的方法常在基类里）。"""
        seen = seen or set()
        if (module, class_qual) in seen:
            return []
        seen.add((module, class_qual))
        scan = scans[module][2]
        qual = class_qual + "." + attr
        if qual in scan.symbols:
            return [(module, qual)]
        for base in scan.class_bases.get(class_qual, ()):
            nxt = class_of(base, module)
            if nxt is not None:
                hit = class_methods(nxt[0], nxt[1], attr, seen)
                if hit:
                    return hit
        return []

    for module, (_p, _src, scan) in scans.items():
        for owner, level, mod, name in scan.import_refs:
            if owner is None and scan.path.name == "__init__.py":
                continue        # 包入口的再导出不算引用，__all__ 也不能当护身符
            target = _resolve_import(scan, module, level, mod)
            if f"{target}.{name}" in scans:     # from . import 子模块
                continue
            link(module, owner, symbol_in(target, name))

        for owner, name in scan.name_refs:
            hits = symbol_in(module, name)
            if not hits and name in scan.from_imports:
                level, mod, orig = scan.from_imports[name]
                target = _resolve_import(scan, module, level, mod)
                hits = symbol_in(target, orig)
                if not hits:
                    sub = target + "." + orig if target else orig
                    if sub in scans:
                        hits = symbol_in(sub, name)
            link(module, owner, hits)

        for owner, chain, attr in scan.attr_refs:
            klass = owner.rsplit(".", 1)[0] if owner and "." in owner else None

            target = None
            if chain and chain[0] in ("self", "cls"):
                if klass:
                    target = (module, klass)
                    for part in chain[1:]:
                        types = scans[target[0]][2].self_types.get(target[1], {})
                        nxt = class_of(types.get(part, ""), target[0])
                        if nxt is None:
                            target = None
                            break
                        target = nxt
                if target is not None:
                    hits = class_methods(*target, attr)
                    if hits:
                        link(module, owner, hits)
                        continue
            elif chain and chain[0] in scan.local_types.get(owner, {}):
                self_cls = class_of(klass, module) if klass else None

                def resolve_type(name, mod=module, seen=()):
                    if name in seen:
                        return None
                    if name in ("self", "cls"):
                        return self_cls
                    t = scan.local_types.get(owner, {}).get(name)
                    if isinstance(t, str):
                        return class_of(t, mod)
                    if isinstance(t, tuple) and t[0] == "chain":
                        parts = t[1]
                        cur = resolve_type(parts[0], mod, seen + (name,))
                        for part in parts[1:]:
                            if cur is None:
                                return None
                            holder = scans[cur[0]][2].self_types.get(
                                cur[1], {}).get(part, "")
                            cur = class_of(holder, cur[0])
                        return cur
                    return None

                cur = resolve_type(chain[0])
                for part in chain[1:]:
                    if cur is None:
                        break
                    holder = scans[cur[0]][2].self_types.get(cur[1], {}).get(part, "")
                    cur = class_of(holder, cur[0])
                if cur is not None:
                    link(module, owner, class_methods(cur[0], cur[1], attr))
                    continue
            elif chain and chain[0] in scan.aliases:
                mod = scan.aliases[chain[0]]
                if len(chain) == 1:
                    link(module, owner, symbol_in(mod, attr))
                    continue
                nxt = class_of(chain[1], mod)
                if nxt is not None:
                    link(module, owner, class_methods(nxt[0], nxt[1], attr))
                    continue
            elif chain and chain[0] in scan.from_imports:
                level, modname, orig = scan.from_imports[chain[0]]
                target_mod = _resolve_import(scan, module, level, modname)
                sub = f"{target_mod}.{orig}" if target_mod else orig
                if len(chain) == 1:
                    if sub in scans:            # from . import weeks as wk
                        link(module, owner, symbol_in(sub, attr))
                        continue
                    link(module, owner, symbol_in(target_mod, orig))
                    nxt = class_of(orig, target_mod)
                    if nxt is not None:
                        link(module, owner, class_methods(nxt[0], nxt[1], attr))
                    continue
                nxt = class_of(chain[1], target_mod)
                if nxt is not None:
                    link(module, owner, class_methods(nxt[0], nxt[1], attr))
                    continue
            elif chain:
                nxt = class_of(chain[0], module)
                if nxt is not None and len(chain) == 1:
                    link(module, owner, class_methods(nxt[0], nxt[1], attr))
                    continue

            # 解析不到就记 suspect：不猜、不复活、也不判死
            if attr not in DUCK_NAMES:
                unresolved.add(attr)

    return edges, unresolved


def check_dead(scans):
    """死代码：方法级 + 传递性；属性只按已知模块/类解析，不再按名字全局复活。"""
    dynamic, strings = set(), set()
    for _module, (_p, _src, scan) in scans.items():
        for node in ast.walk(scan.tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value.strip()
                if text and len(text) < 60 and not any(c.isspace() for c in text):
                    strings.add(text)
            elif (isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Name)
                  and node.func.id in ("getattr", "setattr", "hasattr", "delattr")
                  and len(node.args) >= 2
                  and isinstance(node.args[1], ast.Constant)
                  and isinstance(node.args[1].value, str)):
                dynamic.add(node.args[1].value)

    edges, unresolved = _build_edges(scans)
    reachable = set()

    def key(module, qual):
        return module + ":" + qual

    def visit(module, qual):
        k = key(module, qual)
        if k in reachable:
            return
        reachable.add(k)
        sym = scans[module][2].symbols.get(qual)
        if sym is not None and sym.kind == "class":
            for name in ("__init__",):
                child = qual + "." + name
                if child in scans[module][2].symbols:
                    visit(module, child)
            for name in QT_OVERRIDES:
                child = qual + "." + name
                if child in scans[module][2].symbols:
                    visit(module, child)
        for target in edges.get((module, qual), ()):
            visit(*target)

    def seed(module, owner):
        for target in edges.get((module, owner), ()):
            visit(*target)

    live_modules = _live_modules(scans)
    all_named = collections.defaultdict(list)
    for module, (_p, _src, scan) in scans.items():
        for qual in scan.symbols:
            all_named[qual.rsplit(".", 1)[-1]].append((module, qual))

    for module, (_p, _src, scan) in scans.items():
        if is_test(scan.path):
            names = {n for _o, n in scan.name_refs}
            names |= {a for _o, _b, a in scan.attr_refs}
            for name in names:
                for target in all_named.get(name, ()):
                    visit(*target)
            seed(module, None)
        elif module in live_modules:
            seed(module, None)
    for module in ROOT_MODULES:
        if module not in scans:
            continue
        for qual in scans[module][2].symbols:
            if "." not in qual:
                visit(module, qual)

    # 两遍：先定 suspect（调用点解析不到，绝不判死），再让它的调用链保持存活
    suspect, kept = [], []
    for module, (_p, _src, scan) in scans.items():
        if is_test(scan.path) or "tools" in scan.path.parts:
            continue
        for qual, sym in scan.symbols.items():
            base = qual.rsplit(".", 1)[-1]
            if base.startswith("__") or base in QT_OVERRIDES:
                continue
            if key(module, qual) in reachable:
                continue
            if sym.kind == "method" and base in unresolved:
                suspect.append((module, qual, sym.lineno, "占位调用点无法解析"))
                reachable.add(key(module, qual))
                kept.append((module, qual))
    for module, qual in kept:
        for target in edges.get((module, qual), ()):
            visit(*target)

    mentioned = set()
    for _m, (_p, _s, scan) in scans.items():
        mentioned.update(n for _o, n in scan.name_refs)
        mentioned.update(a for _o, _c, a in scan.attr_refs)

    dead, exempt = [], []
    for module, (_p, _src, scan) in scans.items():
        if is_test(scan.path) or "tools" in scan.path.parts:
            continue
        for qual, sym in scan.symbols.items():
            base = qual.rsplit(".", 1)[-1]
            if base.startswith("__") or base in QT_OVERRIDES:
                continue
            if key(module, qual) in reachable:
                continue
            if sym.kind == "var" and base in mentioned:
                continue        # 名字在别处被读过（多半是全局状态/Qt 回调），不判死
            if base in dynamic:
                exempt.append((module, qual, sym.lineno, sym.kind, "getattr 派发"))
                continue
            distinctive = len(base) >= 8 or "_" in base
            if base in strings and distinctive and sym.kind != "method":
                exempt.append((module, qual, sym.lineno, sym.kind, "字符串派发"))
                continue
            dead.append((module, qual, sym.lineno, sym.kind))
    return dead, exempt, suspect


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


def _strip_comments(source):
    """去掉注释再查色值：注释里提到 #f7c948 不算泄漏（tokenize 保留字符串）。"""
    import io
    import tokenize
    doc_pos = set()
    try:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                doc_pos.add((node.value.lineno, node.value.col_offset))
    except SyntaxError:
        doc_pos = set()
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                continue
            if tok.type == tokenize.STRING and tok.start in doc_pos:
                continue
            out.append(tok.string)
    except (tokenize.TokenError, IndentationError):
        return source
    return " ".join(out)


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
        code = _strip_comments(src)
        for lineno, line in enumerate(code.splitlines(), 1):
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
    dead, exempt, suspect = check_dead(scans)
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
    if suspect:
        print("待人工确认（解析不到调用点，不算死代码）: %d" % len(suspect))
        if "--show-suspects" in argv:
            for module, qual, line, why in suspect:
                path = scans[module][2].path.relative_to(ROOT)
                print("  %s:%d %s（%s）" % (path, line, qual, why))
        else:
            for module, qual, line, why in suspect[:10]:
                print("  %s %s（第 %d 行，%s）" % (module, qual, line, why))
            print("  …（用 --show-suspects 看全部 %d 条，含 file:line）" % len(suspect))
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
