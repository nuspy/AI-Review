"""Grafo degli import tra file del repository: Python (ast); JS/TS, Java, Rust, C# e Go (regex sulle dichiarazioni)."""
from __future__ import annotations

import ast
import re
from pathlib import Path

PY, JS, JAVA, RS, CS, GO = ".py", (".js", ".jsx", ".ts", ".tsx", ".mjs"), ".java", ".rs", ".cs", ".go"
SUPPORTED = (PY, *JS, JAVA, RS, CS, GO)
MAX_FILES = 5000


def supported(path: str) -> bool:
    return path.endswith(SUPPORTED)


def _read(repo: Path, rel: str) -> str:
    try:
        return (repo / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _py_candidates(mod: str, files: set[str]) -> str | None:
    base = mod.replace(".", "/")
    for root in ("", "src/"):
        for cand in (f"{root}{base}.py", f"{root}{base}/__init__.py"):
            if cand in files:
                return cand
    return None


def _py_imports(repo: Path, rel: str, files: set[str]) -> set[str]:
    try:
        tree = ast.parse(_read(repo, rel))
    except SyntaxError:
        return set()
    out: set[str] = set()
    pkg = rel.rsplit("/", 1)[0].replace("/", ".") if "/" in rel else ""
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:  # import relativo: risale di `level-1` pacchetti
                parts = pkg.split(".") if pkg else []
                parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                base = ".".join([*parts, base] if base else parts)
            subs = [f"{base}.{a.name}" if base else a.name for a in node.names if a.name != "*"]
            resolved = [s for s in subs if _py_candidates(s, files)]
            names = resolved or [base]
        for n in names:
            hit = _py_candidates(n, files)
            if hit and hit != rel:
                out.add(hit)
    return out


_JS_IMP = re.compile(r"""(?:from\s+|import\s+|require\(\s*)['"](\.{1,2}/[^'"]*)['"]""")


def _js_imports(repo: Path, rel: str, files: set[str]) -> set[str]:
    out: set[str] = set()
    base = Path(rel).parent
    for m in _JS_IMP.finditer(_read(repo, rel)):
        target = (base / m.group(1)).as_posix()
        parts: list[str] = []
        for p in target.split("/"):          # normalizza ./ e ../
            if p == "..":
                if parts:
                    parts.pop()
            elif p not in (".", ""):
                parts.append(p)
        norm = "/".join(parts)
        for cand in (norm, *(norm + e for e in (".ts", ".tsx", ".js", ".jsx", ".mjs")),
                     *(f"{norm}/index{e}" for e in (".ts", ".tsx", ".js", ".jsx"))):
            if cand in files and cand != rel:
                out.add(cand)
                break
    return out


_JAVA_IMP = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+?)(?:\.\*)?\s*;", re.M)


def _java_imports(repo: Path, rel: str, files: set[str], by_suffix: dict[str, str]) -> set[str]:
    out: set[str] = set()
    for m in _JAVA_IMP.finditer(_read(repo, rel)):
        fq = m.group(1)
        # com.acme.Foo.BAR (static) -> prova con i prefissi finche' trova un file
        parts = fq.split(".")
        for n in range(len(parts), 0, -1):
            hit = by_suffix.get("/".join(parts[:n]) + ".java")
            if hit:
                if hit != rel:
                    out.add(hit)
                break
    return out

# --- Rust: `mod x;` e `use crate::a::b` ------------------------------------------------------
_RS_MOD = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+(\w+)\s*;", re.M)
_RS_USE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+((?:crate|self|super)(?:::\w+)*)", re.M)


def _rs_module_dir(rel: str) -> str:
    """Cartella in cui vivono i sotto-moduli di un file: lib.rs/main.rs/mod.rs -> la sua cartella, a.rs -> a/."""
    p = Path(rel)
    return p.parent.as_posix() if p.name in ("lib.rs", "main.rs", "mod.rs") else (p.parent / p.stem).as_posix()


def _rs_resolve(base: str, parts: list[str], files: set[str]) -> str | None:
    """Il file del modulo piu' profondo che esiste lungo `parts` a partire dalla cartella `base`."""
    hit = None
    cur = base
    for part in parts:
        cands = (f"{cur}/{part}.rs", f"{cur}/{part}/mod.rs") if cur else (f"{part}.rs", f"{part}/mod.rs")
        found = next((c for c in cands if c in files), None)
        if not found:
            break
        hit, cur = found, _rs_module_dir(found)
    return hit


def _rs_imports(repo: Path, rel: str, files: set[str], roots: list[str]) -> set[str]:
    out: set[str] = set()
    text = _read(repo, rel)
    own = _rs_module_dir(rel)
    for m in _RS_MOD.finditer(text):
        h = _rs_resolve(own, [m.group(1)], files)
        if h and h != rel:
            out.add(h)
    dirs = [r.rsplit("/", 1)[0] if "/" in r else "" for r in roots]       # cartella di ogni lib.rs/main.rs
    root_dir = max((d for d in dirs if not d or rel.startswith(d + "/")), key=len, default="")
    for m in _RS_USE.finditer(text):
        parts = m.group(1).split("::")
        head, rest = parts[0], parts[1:]
        if head == "crate":
            base = root_dir
        elif head == "self":
            base = own
        else:                                           # super: il modulo che contiene questo
            base = _rs_module_dir(rel).rsplit("/", 1)[0] if "/" in _rs_module_dir(rel) else ""
            while rest and rest[0] == "super":
                base, rest = (base.rsplit("/", 1)[0] if "/" in base else ""), rest[1:]
        h = _rs_resolve(base, rest, files)
        if h and h != rel:
            out.add(h)
    return out


# --- C#: `using A.B;` -> i file che dichiarano `namespace A.B` ----------------------------------
_CS_NS = re.compile(r"^\s*namespace\s+([\w.]+)", re.M)
_CS_USING = re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?(?:\w+\s*=\s*)?([\w.]+)\s*;", re.M)


def _cs_namespaces(repo: Path, files: list[str]) -> dict[str, list[str]]:
    by_ns: dict[str, list[str]] = {}
    for f in files:
        for ns in set(_CS_NS.findall(_read(repo, f))):
            by_ns.setdefault(ns, []).append(f)
    return by_ns


def _cs_imports(repo: Path, rel: str, by_ns: dict[str, list[str]]) -> set[str]:
    out: set[str] = set()
    for m in _CS_USING.finditer(_read(repo, rel)):
        ns = m.group(1)
        while ns:                                       # `using static A.B.Classe` -> prova con i prefissi
            if ns in by_ns:
                out.update(f for f in by_ns[ns][:30] if f != rel)
                break
            ns = ns.rsplit(".", 1)[0] if "." in ns else ""
    return out


# --- Go: `import "modulo/percorso/pacchetto"` -> i .go della cartella ------------------------------
_GO_IMPORT_BLOCK = re.compile(r"^\s*import\s*\(([^)]*)\)", re.M | re.S)
_GO_IMPORT_ONE = re.compile(r"^\s*import\s+(?:\w+\s+)?\"([^\"]+)\"", re.M)
_GO_STR = re.compile(r"\"([^\"]+)\"")


def _go_modules(repo: Path, tracked: list[str]) -> dict[str, str]:
    """cartella del go.mod -> nome del modulo."""
    mods = {}
    for f in tracked:
        if f == "go.mod" or f.endswith("/go.mod"):
            m = re.search(r"^\s*module\s+(\S+)", _read(repo, f), re.M)
            if m:
                mods[f.rsplit("/", 1)[0] if "/" in f else ""] = m.group(1).strip('"')
    return mods


def _go_imports(repo: Path, rel: str, files: set[str], mods: dict[str, str], by_dir: dict[str, list[str]]) -> set[str]:
    text = _read(repo, rel)
    paths = [m.group(1) for m in _GO_IMPORT_ONE.finditer(text)]
    for blk in _GO_IMPORT_BLOCK.finditer(text):
        paths += _GO_STR.findall(blk.group(1))
    out: set[str] = set()
    for imp in paths:
        for mdir, mname in mods.items():
            if imp == mname or imp.startswith(mname + "/"):
                sub = imp[len(mname):].strip("/")
                d = "/".join(x for x in (mdir, sub) if x)
                out.update(f for f in by_dir.get(d, []) if f != rel and not f.endswith("_test.go"))
                break
    return out


def build_graph(repo: Path, tracked: list[str], exclude: list[str]) -> dict[str, set[str]]:
    """file -> file importati (solo file del repo). Vuoto per i linguaggi non ancora supportati."""
    excl = set(exclude)
    files = [f for f in tracked if supported(f) and not (set(Path(f).parts) & excl)][:MAX_FILES]
    fset = set(files)
    by_suffix: dict[str, str] = {}
    for f in files:
        if f.endswith(JAVA):
            parts = f.split("/")
            for i in range(len(parts)):
                by_suffix.setdefault("/".join(parts[i:]), f)
    roots = sorted(f for f in files if f.endswith(RS) and f.rsplit("/", 1)[-1] in ("lib.rs", "main.rs"))
    by_ns = _cs_namespaces(repo, [f for f in files if f.endswith(CS)])
    mods = _go_modules(repo, tracked) if any(f.endswith(GO) for f in files) else {}
    by_dir: dict[str, list[str]] = {}
    for f in files:
        if f.endswith(GO):
            by_dir.setdefault(f.rsplit("/", 1)[0] if "/" in f else "", []).append(f)
    graph: dict[str, set[str]] = {}
    for f in files:
        if f.endswith(PY):
            graph[f] = _py_imports(repo, f, fset)
        elif f.endswith(JS):
            graph[f] = _js_imports(repo, f, fset)
        elif f.endswith(RS):
            graph[f] = _rs_imports(repo, f, fset, roots)
        elif f.endswith(CS):
            graph[f] = _cs_imports(repo, f, by_ns)
        elif f.endswith(GO):
            graph[f] = _go_imports(repo, f, fset, mods, by_dir)
        else:
            graph[f] = _java_imports(repo, f, fset, by_suffix)
    return graph


def importers(graph: dict[str, set[str]]) -> dict[str, set[str]]:
    rev: dict[str, set[str]] = {f: set() for f in graph}
    for src, dsts in graph.items():
        for d in dsts:
            rev.setdefault(d, set()).add(src)
    return rev


# --- classi Python (per il diagramma delle classi) ----------------------------------------
def py_classes(repo: Path, rel: str) -> list[dict]:
    try:
        tree = ast.parse(_read(repo, rel))
    except SyntaxError:
        return []
    out = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = [ast.unparse(b) for b in node.bases]
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            out.append({"name": node.name, "bases": bases, "methods": methods, "file": rel, "line": node.lineno,
                        "abstract": any("ABC" in b or "Protocol" in b for b in bases)})
    return out
