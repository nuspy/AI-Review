"""Grafo del codice con tree-sitter: simboli (funzioni, classi, metodi...), import tra file e riferimenti tra simboli.

I riferimenti sono per NOME (un identificatore che coincide con un simbolo definito nel repo), pesati dalla vicinanza:
stesso file o file importato = forte, stessa cartella = media, nome univoco nel repo = debole, nome ambiguo = scartato.
Non e' un type-checker: e' una mappa abbastanza buona da decidere quale codice vicino mostrare al modello.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import languages
from .llm.units import _LANGS, _parser
from .report import imports as imp

MAX_FILES = 3000
MAX_BYTES = 1_500_000
MIN_NAME = 3

# nomi cosi' generici che un riferimento per nome non dice nulla (valgono solo se il file importa chi li definisce)
_STOP = {
    "self", "this", "super", "main", "init", "new", "get", "set", "put", "add", "run", "name", "value", "data", "type",
    "len", "str", "int", "float", "bool", "list", "dict", "set", "map", "print", "none", "true", "false", "null",
    "string", "object", "integer", "long", "double", "void", "args", "kwargs", "result", "item", "items", "key",
    "keys", "values", "index", "count", "size", "length", "text", "path", "file", "error", "err", "ok", "id",
    "test", "tests", "setup", "teardown", "toString", "equals", "hashCode", "close", "open", "read", "write",
    "default", "String", "Object", "Option", "Some", "Result", "Vec", "Box", "Ok", "Err", "Self", "fmt", "log",
}
_STOP = {s.lower() for s in _STOP}

_KIND = (("namespace", "namespace"), ("module", "namespace"), ("interface", "interface"), ("trait", "trait"), ("enum", "enum"), ("struct", "struct"), ("record", "class"),
         ("class", "class"), ("impl", "impl"), ("method", "method"), ("constructor", "method"),
         ("function", "function"), ("type", "type"))

_IMPORT_NODES = {"use_declaration", "using_directive", "preproc_include"}      # i riferimenti dentro un import non sono usi
_JS_FN_VALUES = {"arrow_function", "function_expression", "function"}


@dataclass(frozen=True)
class Symbol:
    file: str
    name: str
    kind: str
    start: int
    end: int
    parent: str = ""

    @property
    def qualified(self) -> str:
        return f"{self.parent}.{self.name}" if self.parent else self.name


@dataclass
class Edge:
    symbol: Symbol
    weight: float
    line: int = 0          # per i riferimenti in ingresso: prima riga dove il chiamante nomina il simbolo


@dataclass
class _FileInfo:
    symbols: list[Symbol] = field(default_factory=list)
    refs: list[tuple[int, str]] = field(default_factory=list)       # (riga, nome)
    strings: set[str] = field(default_factory=set)                  # testi fatti di un solo nome: una funzione si chiama anche cosi' (tabelle, getattr)
    prefixes: set[str] = field(default_factory=set)                 # inizi di nomi completati al momento: getattr(self, "_do_" + x)
    decorated: set[int] = field(default_factory=set)                # righe di definizioni con un decoratore
    parsed: bool = False


def _kind(node_type: str) -> str:
    for key, kind in _KIND:
        if key in node_type:
            return kind
    return "symbol"


def _text(node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", "replace")


_WORD = re.compile(r"[A-Za-z_]\w*")
_QUOTES = re.compile(r"""^[rbfuRBFU]{0,2}["'`]+""")
_CALLED = re.compile(r"([A-Za-z_]\w*)\s*\(")
_BUILT = re.compile(r"""(?:getattr|globals|vars|window|self|this|handlers?)\b[^\n]{0,60}?f?["'`]([A-Za-z_]\w*_|_)(?:["']\s*\+|\$?\{)""")


def _def_name(node, src: bytes) -> str:
    n = node.child_by_field_name("name")
    if n is None and node.type == "impl_item":                       # Rust: impl Tipo / impl Trait for Tipo
        n = node.child_by_field_name("type")
    if n is None and node.type == "type_declaration":                # Go: type X struct{...}
        spec = next((c for c in node.named_children if c.type == "type_spec"), None)
        n = spec.child_by_field_name("name") if spec is not None else None
    if n is None and node.child_by_field_name("declarator") is not None:          # C e C++: il nome sta dentro i dichiaratori
        return languages.of("x.cpp")._title(node).split(".")[-1]
    return _text(n, src) if n is not None else ""


def _scan(path: str, text: str) -> _FileInfo:
    ext = Path(path).suffix.lower()
    parser = _parser(ext)
    info = _FileInfo()
    if parser is None:
        return info
    src = text.encode("utf-8")
    defs = _LANGS[ext][2]
    js_like = ext in (".js", ".jsx", ".mjs", ".ts", ".tsx")
    tree = parser.parse(src)
    info.parsed = True
    info.prefixes = set(_BUILT.findall(text))
    renamed: list[tuple[str, str]] = []                              # (nome vero, nome dato all'import): chi usa il secondo usa il primo
    stack = [(tree.root_node, "", False)]
    while stack:                                                     # visita iterativa: niente limite di ricorsione
        node, parent, in_import = stack.pop()
        symbol_name = ""
        if node.type in defs:
            symbol_name = _def_name(node, src)
            if symbol_name:
                info.symbols.append(Symbol(path, symbol_name, _kind(node.type), node.start_point[0] + 1,
                                           node.end_point[0] + 1, parent))
        elif js_like and node.type == "variable_declarator":         # const f = () => {...}
            v = node.child_by_field_name("value")
            nm = node.child_by_field_name("name")
            if v is not None and nm is not None and v.type in _JS_FN_VALUES and nm.type == "identifier":
                symbol_name = _text(nm, src)
                info.symbols.append(Symbol(path, symbol_name, "function", node.start_point[0] + 1,
                                           node.end_point[0] + 1, parent))
        if node.type == "decorated_definition":
            info.decorated.update(c.start_point[0] + 1 for c in node.children if c.type in defs)
        elif node.type in ("string", "string_literal", "template_string", "interpreted_string_literal"):
            raw = _QUOTES.sub("", _text(node, src)).rstrip("\"'`")
            if len(raw) < 200:
                names = _WORD.findall(raw)
                if names and (len(names) == 1 and len(raw) == len(names[0]) or js_like or not any(c.isspace() for c in raw)):
                    info.strings.update(names)
            elif js_like:
                info.strings.update(_CALLED.findall(raw))
        if node.type in ("aliased_import", "import_specifier", "use_as_clause"):
            alias, whole = node.child_by_field_name("alias"), node.child_by_field_name("name") or node.child_by_field_name("path")
            if alias is not None and whole is not None:
                renamed.append((re.split(r"\W+", _text(whole, src))[-1], _text(alias, src)))
        in_import = in_import or "import" in node.type or node.type in _IMPORT_NODES
        if node.child_count == 0:
            if (node.type.endswith("identifier") or node.type in ("name", "constant")) and len(node.text or b"") >= MIN_NAME and not in_import:
                info.refs.append((node.start_point[0] + 1, _text(node, src)))
            continue
        child_parent = symbol_name or parent
        for c in reversed(node.children):
            stack.append((c, child_parent, in_import))
    for name, alias in renamed:
        info.refs += [(line, name) for line, used in info.refs if used == alias != name]
    info.refs.sort()
    info.symbols.sort(key=lambda s: (s.start, -s.end))
    return info


# --- la lettura di ogni file si tiene: un progetto grande si rilegge solo dove e' cambiato
SCAN_VERSION = 2


def _pack(i: _FileInfo) -> list:
    return [[[s.name, s.kind, s.start, s.end, s.parent] for s in i.symbols], i.refs, sorted(i.strings), sorted(i.prefixes), sorted(i.decorated), i.parsed]


def _unpack(f: str, x: list) -> _FileInfo:
    return _FileInfo([Symbol(f, n, k, a, b, p) for n, k, a, b, p in x[0]], [(a, b) for a, b in x[1]], set(x[2]), set(x[3]), set(x[4]), x[5])


def _load_scans(repo: Path) -> dict:
    try:
        d = json.loads((repo / ".aigit" / "graph.json").read_text(encoding="utf-8"))
        return d["files"] if d.get("version") == SCAN_VERSION else {}
    except (OSError, ValueError, KeyError):
        return {}


def _save_scans(repo: Path, kept: dict) -> None:
    folder = repo / ".aigit"
    if not folder.is_dir():
        return
    tmp = folder / f"graph.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tmp.write_text(json.dumps({"version": SCAN_VERSION, "files": {f: x for f, x in kept.items() if (repo / f).is_file()}}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(folder / "graph.json")
    except OSError:                                       # un altro lavoro lo sta leggendo: la prossima volta
        tmp.unlink(missing_ok=True)


class CodeGraph:
    def __init__(self, repo: Path):
        self.repo = repo
        self.info: dict[str, _FileInfo] = {}
        self.imports: dict[str, set[str]] = {}
        self.importers: dict[str, set[str]] = {}
        self.by_name: dict[str, list[Symbol]] = {}
        self.refs_by_name: dict[str, list[tuple[str, int]]] = {}
        self.skipped = 0
        self._resolved: dict[tuple[str, str], dict[Symbol, float]] = {}

    # --- costruzione ----------------------------------------------------------------------
    @classmethod
    def build(cls, repo: Path, tracked: list[str], exclude: list[str], max_files: int = MAX_FILES) -> CodeGraph:
        g = cls(repo)
        skip = set(exclude)
        files = [f for f in tracked if Path(f).suffix.lower() in _LANGS and not (set(Path(f).parts) & skip)]
        g.skipped = max(0, len(files) - max_files)
        kept, fresh = _load_scans(repo), False
        for f in files[:max_files]:
            p = repo / f
            try:
                st = p.stat()
                if st.st_size > MAX_BYTES:
                    g.skipped += 1
                    continue
                mark = [st.st_mtime_ns, st.st_size]
                if f in kept and kept[f][0] == mark:
                    g.info[f] = _unpack(f, kept[f][1])
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            g.info[f] = _scan(f, text)
            kept[f], fresh = [mark, _pack(g.info[f])], True
        if fresh:
            _save_scans(repo, kept)
        g.imports = imp.build_graph(repo, tracked, list(exclude))
        g.imports = {f: {d for d in ds if d in g.info} for f, ds in g.imports.items() if f in g.info}
        g.importers = imp.importers(g.imports)
        for f, fi in g.info.items():
            for s in fi.symbols:
                g.by_name.setdefault(s.name, []).append(s)
            for line, name in fi.refs:
                g.refs_by_name.setdefault(name, []).append((f, line))
        return g

    # --- interrogazioni -------------------------------------------------------------------
    def symbols(self, file: str) -> list[Symbol]:
        fi = self.info.get(file)
        return fi.symbols if fi else []

    def symbol_at(self, file: str, line: int) -> Symbol | None:
        """Il simbolo piu' interno che contiene la riga."""
        best = None
        for s in self.symbols(file):
            if s.start <= line <= s.end and (best is None or (s.end - s.start) <= (best.end - best.start)):
                best = s
        return best

    def _weight(self, ref_file: str, target: Symbol, n_candidates: int) -> float:
        if target.file == ref_file or target.file in self.imports.get(ref_file, ()):
            return 1.0
        if target.file.endswith(".go") and ref_file.endswith(".go") and Path(target.file).parent == Path(ref_file).parent:
            return 1.0                                                 # stesso pacchetto Go: nessun import
        if Path(target.file).parent == Path(ref_file).parent:
            return 0.6 / n_candidates
        if n_candidates == 1 and len(target.name) >= 6:
            return 0.4                                                 # nome univoco nel repo: probabile ma non certo
        return 0.0

    def _resolve(self, ref_file: str, name: str) -> dict[Symbol, float]:
        """A quali simboli del repo si riferisce `name` scritto in `ref_file`. Un collegamento forte (stesso file o file
        importato) esclude gli omonimi lontani: l'import dice quale dei due e'."""
        key = (ref_file, name)
        hit = self._resolved.get(key)
        if hit is None:
            cands = self.by_name.get(name, [])
            ws = {c: self._weight(ref_file, c, len(cands)) for c in cands}
            ws = {c: w for c, w in ws.items() if w > 0}
            if name.lower() in _STOP:                                  # nome generico: conta solo se il file lo importa
                ws = {c: w for c, w in ws.items() if c.file != ref_file and c.file in self.imports.get(ref_file, ())}
            if any(w >= 1.0 for w in ws.values()):
                ws = {c: w for c, w in ws.items() if w >= 1.0}
            hit = self._resolved[key] = ws
        return hit

    def _usable(self, name: str) -> bool:
        return len(name) >= MIN_NAME and not (name.startswith("__") and name.endswith("__"))

    def outgoing(self, file: str, start: int, end: int) -> list[Edge]:
        """Simboli del repo usati dalle righe [start, end] di `file` (esclusi quelli definiti dentro lo stesso intervallo)."""
        fi = self.info.get(file)
        if not fi:
            return []
        best: dict[Symbol, float] = {}
        for line, name in fi.refs:
            if line < start:
                continue
            if line > end:
                break
            if not self._usable(name) or name not in self.by_name:
                continue
            for t, w in self._resolve(file, name).items():
                if t.file == file and start <= t.start and t.end <= end:
                    continue
                if w > best.get(t, 0.0):
                    best[t] = w
        return sorted((Edge(s, w) for s, w in best.items()), key=lambda e: (-e.weight, e.symbol.file, e.symbol.start))

    def incoming(self, sym: Symbol) -> list[Edge]:
        """Simboli (o righe a livello modulo) che nominano `sym`, ciascuno col suo peso."""
        if not self._usable(sym.name):
            return []
        best: dict[Symbol, float] = {}
        first: dict[Symbol, int] = {}
        for ref_file, line in self.refs_by_name.get(sym.name, ()):
            if ref_file == sym.file and sym.start <= line <= sym.end:
                continue                                               # la definizione stessa e il suo corpo
            w = self._resolve(ref_file, sym.name).get(sym, 0.0)
            if w <= 0:
                continue
            owner = self.symbol_at(ref_file, line) or Symbol(ref_file, "(livello modulo)", "module", line, line)
            if owner == sym:
                continue
            if w > best.get(owner, 0.0):
                best[owner] = w
            first[owner] = min(line, first.get(owner, line))
        return sorted((Edge(s, w, first.get(s, 0)) for s, w in best.items()),
                      key=lambda e: (-e.weight, e.symbol.file, e.symbol.start))

    def stats(self) -> dict:
        return {"files": len(self.info), "symbols": sum(len(f.symbols) for f in self.info.values()),
                "import_edges": sum(len(v) for v in self.imports.values()), "skipped": self.skipped}


def build(repo: Path, tracked: list[str], exclude: list[str]) -> CodeGraph:
    return CodeGraph.build(repo, tracked, exclude)


__all__ = ["CodeGraph", "Symbol", "Edge", "build"]
