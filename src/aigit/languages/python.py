"""Python si legge con `ast`, che ne sa piu' della grammatica."""
from __future__ import annotations

import ast
import builtins
import difflib
import re
from pathlib import Path

from .base import Call, Fn, Language

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
FNS = (ast.FunctionDef, ast.AsyncFunctionDef)
LOOPS = (ast.For, ast.AsyncFor, ast.While)


def _parse(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


class Python(Language):
    def __init__(self) -> None:
        super().__init__("python", (".py", ".pyi"), ("tree_sitter_python", "language"), {"function_definition", "class_definition"}, {"function_definition"}, runner="python",
                         own_words=frozenset(n for t in (str, list, dict, set, bytes) for n in dir(t) if n[0] != "_"), test_file=r"(^|/)(test_[^/]*|[^/]*_test)\.py$")

    def broken(self, text: str, ext: str = "") -> bool | None:
        try:
            compile(text, "x.py", "exec")
        except (SyntaxError, ValueError):
            return True
        return False

    def bare(self, text: str, ext: str = "") -> object | None:
        tree = _parse(text)
        return None if tree is None else ast.dump(tree)

    def functions(self, text: str, ext: str = "") -> dict[str, Fn]:
        return {name: self._fn(name, n) for name, n in self.nodes(text).items()}

    @staticmethod
    def nodes(text: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
        out: dict = {}

        def visit(node, parent: str) -> None:
            for c in ast.iter_child_nodes(node):
                if isinstance(c, FNS):
                    out[parent + c.name] = c
                    visit(c, f"{parent}{c.name}.")
                elif isinstance(c, ast.ClassDef):
                    visit(c, f"{parent}{c.name}.")
                else:
                    visit(c, parent)
        if (tree := _parse(text)) is not None:
            visit(tree, "")
        return out

    @staticmethod
    def _fn(name: str, fn) -> Fn:
        own = list(ast.walk(fn))
        a = fn.args
        return Fn(name, min([fn.lineno, *(d.lineno for d in fn.decorator_list)]), fn.end_lineno, ast.unparse(a), sorted({ast.unparse(n.value) if n.value else "None" for n in own if isinstance(n, ast.Return)}),
                  sorted({ast.unparse(n) for n in own if isinstance(n, (ast.Yield, ast.YieldFrom))}), sorted({ast.unparse(n.exc)[:80] for n in own if isinstance(n, ast.Raise) and n.exc}),
                  len(a.posonlyargs) + len(a.args) - len(a.defaults), None if a.vararg else len(a.posonlyargs) + len(a.args), fn)

    def calls(self, text: str, ext: str = "") -> list[Call]:
        tree, out = _parse(text), []
        for n in ast.walk(tree) if tree else ():
            if isinstance(n, ast.Call):
                chain = ast.unparse(n.func)
                if re.fullmatch(r"[\w.]+", chain):
                    out.append(Call(n.lineno, chain, len(n.args) + len(n.keywords), any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords)))
        return sorted(out, key=lambda c: c.line)

    def outside(self, repo: Path, text: str, ext: str = "") -> dict[str, int]:
        from .. import installed
        tree = _parse(text)
        found = dict(installed._called(tree, 1, 10 ** 9)) if tree else {}
        return {name: line for name, line in found.items() if "." in name and not (repo / (top := name.split(".")[0])).is_dir() and not (repo / f"{top}.py").is_file() and top != "__future__"}

    def names(self, text: str, ext: str = "") -> tuple[set[str], set[str], set[str]] | None:
        tree = _parse(text)
        if tree is None:
            return None

        def made(node) -> set[str]:
            if isinstance(node, DEFS):
                return {node.name}
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                return {(a.asname or a.name.split(".")[0]) for a in node.names}
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                return {node.id}
            if isinstance(node, ast.arg):
                return {node.arg}
            return {node.name} if isinstance(node, ast.ExceptHandler) and node.name else set()
        declared, top, used = set(), set(), set()
        for node in ast.walk(tree):
            declared |= made(node)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                used.add(node.id)
        level = list(tree.body)
        while level:                                            # cio' che si puo' importare dal file: anche dentro un if o un try
            node = level.pop()
            if isinstance(node, DEFS):
                top.add(node.name)
                continue
            top |= made(node)
            level += ast.iter_child_nodes(node)
        return declared, top, used - set(dir(builtins))

    def own_reads(self, text: str, ext: str = "") -> set[str]:
        """Solo nelle classi che non ne estendono altre e che non rispondono a ogni nome."""
        out: set[str] = set()
        for c in (n for n in ast.walk(_parse(text) or ast.Module([], [])) if isinstance(n, ast.ClassDef)):
            free = not c.keywords and not c.decorator_list and all(isinstance(b, ast.Name) and b.id == "object" for b in c.bases)
            if free and not any(isinstance(f, FNS) and f.name in ("__getattr__", "__getattribute__") for f in c.body):
                out |= {n.attr for n in ast.walk(c) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and isinstance(n.value, ast.Name)
                        and n.value.id in ("self", "cls") and not (n.attr.startswith("__") or hasattr(object, n.attr))}
        return out

    def takes(self, text: str, module: str, name: str, ext: str = "") -> bool:
        tree = _parse(text)
        if tree is None:
            return False
        alias = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[-1] == module and any(a.name == name for a in node.names):
                    return True
                alias |= {a.asname or a.name for a in node.names if a.name == module}
            elif isinstance(node, ast.Import):
                alias |= {a.asname or a.name for a in node.names if a.name.split(".")[-1] == module}
        if re.search(rf"[\"'][\w.]*\b{re.escape(module)}\.{re.escape(name)}\b", text):          # monkeypatch e simili lo nominano in una stringa
            return True
        return any(isinstance(n, ast.Attribute) and n.attr == name and ast.unparse(n.value) in alias for n in ast.walk(tree)) or any(
            isinstance(n, ast.Call) and len(n.args) > 1 and isinstance(n.args[1], ast.Constant) and n.args[1].value == name and ast.unparse(n.args[0]) in alias for n in ast.walk(tree))

    def touched(self, old: str, new: str, ext: str = "") -> list[str]:
        names: dict[str, None] = {}
        ops = [o for o in difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False).get_opcodes() if o[0] != "equal"]
        for text, a, b in ((old, 1, 2), (new, 3, 4)):
            tree = _parse(text)
            if tree is None:
                continue
            lines = {n for o in ops for n in range(o[a] + 1, o[b] + 1)}
            defs = [n for n in ast.walk(tree) if isinstance(n, FNS)]
            names.update(dict.fromkeys(d.name for d in defs if any(d.lineno <= n <= d.end_lineno for n in lines)))
            for stmt in tree.body:
                if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and any(stmt.lineno <= n <= stmt.end_lineno for n in lines):
                    held = {t.id for t in ast.walk(stmt) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
                    names.update(dict.fromkeys(held))
                    names.update(dict.fromkeys(d.name for d in defs if any(isinstance(x, ast.Name) and x.id in held for x in ast.walk(d))))
        return list(names)

    def untidy(self, text: str, ext: str = "") -> list[tuple[str, int]]:
        tree = _parse(text)
        if tree is None:
            return []
        out = []
        for n in ast.walk(tree):
            if isinstance(n, (ast.If, ast.IfExp)) and isinstance(n.test, ast.Constant):
                out.append(("una condizione scritta fissa, che sceglie sempre lo stesso ramo", n.lineno))
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "globals":
                out.append(("un valore del modulo tenuto con globals() invece che con il suo nome", n.lineno))
            elif isinstance(n, LOOPS):
                out += [("un import dentro un ciclo", x.lineno) for b in n.body for x in ast.walk(b) if isinstance(x, (ast.Import, ast.ImportFrom))]
        first = next((n.lineno for n in tree.body if isinstance(n, DEFS)), None)
        plain = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        if plain:
            top = plain[0].lineno
            for a in tree.body:                                    # il primo blocco di import finisce dove comincia altro codice
                if a.lineno >= top and not isinstance(a, (ast.Import, ast.ImportFrom, ast.Try, ast.If)):
                    first = min(first or a.lineno, a.lineno)
                    break
        return out + [("un import in mezzo al file invece che in cima", n.lineno) for n in plain if first and n.lineno > first]

    def misfits(self, name: str, was: Fn, now: Fn, text: str, several: bool, ext: str = "") -> list[tuple[int, str]]:
        """Con i nomi dei valori, e non solo il loro numero."""
        tree = _parse(text)
        if tree is None or was.parameters == now.parameters or name.count(".") > 1:
            return []
        old, new, out = was.node, now.node, []
        short, method = name.split(".")[-1], "." in name
        decorated = {ast.unparse(d) for d in new.decorator_list}
        bound = method and "staticmethod" not in decorated
        for c in ast.walk(tree):
            if not isinstance(c, ast.Call):
                continue
            target = c.func.attr if isinstance(c.func, ast.Attribute) else c.func.id if isinstance(c.func, ast.Name) else ""
            if target != short or method and not isinstance(c.func, ast.Attribute) or method and several and not ast.unparse(c.func).startswith(("self.", "cls.")):
                continue
            on_class = isinstance(c.func, ast.Attribute) and ast.unparse(c.func.value) == name.split(".")[0] and "classmethod" not in decorated
            why = _fits(c, new, bound and not on_class)
            if why and not _fits(c, old, bound and not on_class):           # una che non andava gia' prima non e' colpa sua
                out.append((c.lineno, why))
        return out

    def named_by_tests(self, rel: str) -> list[tuple[str, int]]:
        parts = [x for x in Path(rel).with_suffix("").parts if x not in ("src", "lib", "__init__")]
        if not parts:
            return []
        whole = [(rf"(from|import) +{re.escape('.'.join(parts))}\b", 3)]
        return whole + ([(rf"from +{re.escape('.'.join(parts[:-1]))} +import .*\b{re.escape(parts[-1])}\b", 3)] if len(parts) > 1 else [])

    def library_code(self, repo: Path, cfg: dict, file: str, start: int, end: int, *, most: int = 3, lines: int = 70) -> str:
        from .. import installed
        return installed.source(repo, cfg, file, start, end, most=most, lines=lines)


def _fits(call: ast.Call, fn, method: bool) -> str:
    """Perche' una chiamata non va d'accordo con i parametri di oggi; vuoto se va bene o non si puo' dire."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return ""
    a = fn.args
    names = [x.arg for x in [*a.posonlyargs, *a.args]]
    if method and names:
        names = names[1:]
    need = names[:len(names) - len(a.defaults)] if len(a.defaults) <= len(names) else []
    given = {k.arg for k in call.keywords}
    if len(call.args) > len(names) and a.vararg is None:
        return f"passa {len(call.args)} valori, ne accetta {len(names)}"
    odd = given - set(names) - {x.arg for x in a.kwonlyargs}
    if odd and a.kwarg is None:
        return f"passa {', '.join(sorted(odd))}, che non c'e'"
    missing = [n for n in need[len(call.args):] if n not in given] + [x.arg for x, d in zip(a.kwonlyargs, a.kw_defaults, strict=True) if d is None and x.arg not in given]
    return f"non passa {', '.join(missing)}" if missing else ""
