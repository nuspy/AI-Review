"""I nomi che una modifica toglie e che qualcuno usa ancora: nello stesso file, o negli altri che li prendono da li'. Non serve il modello: si legge il codice."""
from __future__ import annotations

import ast
import builtins
import functools
import re
from pathlib import Path

from . import gitutil
from .llm.units import _parser

BIG = 1_000_000              # oltre, e' un file generato
_DECLARES = re.compile(r"declar|definition|_item$")
_IDS = ("identifier", "type_identifier", "shorthand_property_identifier")


def _python(text: str) -> tuple[set[str], set[str], set[str]] | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None

    def made(node) -> set[str]:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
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
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top.add(node.name)
            continue
        top |= made(node)
        level += ast.iter_child_nodes(node)
    return declared, top, used - set(dir(builtins))


@functools.lru_cache(maxsize=2048)
def _names(rel: str, text: str) -> tuple[set[str], set[str], set[str]] | None:
    """(dichiarati, dichiarati al livello del file, usati). None se per quel file non c'e' una grammatica."""
    if rel.endswith((".py", ".pyi")):
        return _python(text)
    parser = _parser(Path(rel).suffix.lower())
    if parser is None:
        return None
    declared, top, used = set(), set(), set()
    stack = [(parser.parse(text.encode("utf-8")).root_node, 0)]
    while stack:
        node, depth = stack.pop()
        named = node.child_by_field_name("name") if _DECLARES.search(node.type) else None
        if named is not None and named.type in _IDS:
            name = named.text.decode("utf-8", errors="replace")
            declared.add(name)
            if depth <= 2:
                top.add(name)
        for c in node.children:
            if c.type in _IDS and (named is None or c.start_byte != named.start_byte):
                used.add(c.text.decode("utf-8", errors="replace"))
            stack.append((c, depth + 1))
    return declared, top, used


def _takes(rel: str, text: str, module: str, name: str) -> bool:
    """Vero se `text` prende `name` dal file che si chiama `module`."""
    if not rel.endswith((".py", ".pyi")):
        if len(text) > BIG or not re.search(rf"\b{re.escape(module)}\b", text):
            return False
        there = _names(rel, text)
        return bool(there and name in there[2] and name not in there[0])
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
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


def lost(repo: Path, old: dict[str, str | None], new: dict[str, str]) -> list[str]:
    """Per ogni nome tolto e ancora usato, «nome (dove)»."""
    return [text for _, text in lost_from(repo, old, new)]


def lost_from(repo: Path, old: dict[str, str | None], new: dict[str, str]) -> list[tuple[str, str]]:
    """Come `lost`, con davanti il file da cui il nome e' sparito."""
    out = []
    for rel, text in new.items():
        was, now = _names(rel, old.get(rel) or ""), _names(rel, text)
        if was is None or now is None:
            continue
        here = sorted((was[0] - now[0]) & now[2])
        out += [(rel, f"{n} ({rel}, {'righe' if len(at := _lines(text, n)) > 1 else 'riga'} {', '.join(map(str, at[:10]))})") for n in here]
        p = Path(rel)
        module = p.parent.name if p.stem in ("__init__", "index", "mod") else p.stem
        for n in sorted(was[1] - now[1] - set(here)):
            if len(n) < 3:
                continue
            files = [f for f in gitutil.git(repo, "grep", "-l", "-w", "-F", "-e", n, "--", f"*{p.suffix}", check=False).split("\n") if f and f != rel]
            users = [f for f in files if (repo / f).is_file() or f in new]
            users = [f for f in users if _takes(f, new[f] if f in new else (repo / f).read_text(encoding="utf-8", errors="replace"), module, n)]
            if users:
                out.append((rel, f"{n} ({', '.join(users[:3])})"))
    return out


def _lines(text: str, name: str) -> list[int]:
    word = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    return [i for i, line in enumerate(text.split("\n"), 1) if word.search(line)]

