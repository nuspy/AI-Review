"""Unita' di revisione: la funzione/classe che contiene le righe da guardare (tree-sitter), non l'intero file.

Una chiamata LLM = una lente x una unita': contesto piccolo, controlli non diluiti.
"""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass, field
from pathlib import Path

# estensione -> (modulo grammatica, nome della funzione che restituisce il linguaggio, tipi di nodo «definizione»)
_LANGS = {
    ".py": ("tree_sitter_python", "language", {"function_definition", "class_definition"}),
    ".java": ("tree_sitter_java", "language", {"class_declaration", "interface_declaration", "enum_declaration",
                                               "record_declaration", "method_declaration", "constructor_declaration"}),
    ".js": ("tree_sitter_javascript", "language", {"function_declaration", "class_declaration", "method_definition"}),
    ".jsx": ("tree_sitter_javascript", "language", {"function_declaration", "class_declaration", "method_definition"}),
    ".mjs": ("tree_sitter_javascript", "language", {"function_declaration", "class_declaration", "method_definition"}),
    ".ts": ("tree_sitter_typescript", "language_typescript",
            {"function_declaration", "class_declaration", "method_definition", "interface_declaration"}),
    ".tsx": ("tree_sitter_typescript", "language_tsx",
             {"function_declaration", "class_declaration", "method_definition", "interface_declaration"}),
    ".rs": ("tree_sitter_rust", "language", {"function_item", "impl_item", "struct_item", "trait_item", "enum_item"}),
    ".cs": ("tree_sitter_c_sharp", "language", {"class_declaration", "interface_declaration", "struct_declaration",
                                                "method_declaration", "constructor_declaration"}),
    ".go": ("tree_sitter_go", "language", {"function_declaration", "method_declaration", "type_declaration"}),
}
# dati: una modifica si guarda (un valore sbagliato e' un difetto), un file intero no
_DATA = {".json", ".jsonl", ".txt", ".csv", ".tsv", ".xml", ".svg", ".map", ".lock", ".po", ".srt"}
_PARSERS: dict[str, object] = {}
_HEADER_MAX = 40
MODULE = "livello modulo"


@dataclass
class Unit:
    file: str
    start: int                       # prima riga (1-based, inclusa)
    end: int
    symbol: str
    kind: str
    lines: list[str] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    changed: set[int] = field(default_factory=set)
    hints: list[dict] = field(default_factory=list)    # finding statici dentro l'unita'
    uncovered: list[int] = field(default_factory=list)     # righe che nessun test esegue
    outline: str = ""                # le altre definizioni dello stesso file

    @property
    def language(self) -> str:
        return {".py": "python", ".java": "java", ".rs": "rust", ".cs": "csharp", ".go": "go"}.get(
            Path(self.file).suffix, "typescript" if Path(self.file).suffix in (".ts", ".tsx") else "javascript"
            if Path(self.file).suffix in (".js", ".jsx", ".mjs") else "")

    def numbered(self) -> str:
        return "\n".join(f"{self.start + i:>5}| {l}" for i, l in enumerate(self.lines))


def _parser(ext: str):
    if ext not in _LANGS:
        return None
    if ext not in _PARSERS:
        mod, fn, _ = _LANGS[ext]
        try:
            from tree_sitter import Language, Parser
            _PARSERS[ext] = Parser(Language(getattr(importlib.import_module(mod), fn)()))
        except Exception:  # grammatica mancante: si ripiega sulle finestre di righe
            _PARSERS[ext] = None
    return _PARSERS[ext]


def _name(node, src: bytes) -> str:
    n = node.child_by_field_name("name")
    return src[n.start_byte:n.end_byte].decode("utf-8", "replace") if n is not None else node.type


def _chunks(start: int, end: int, size: int) -> list[tuple[int, int]]:
    return [(a, min(a + size - 1, end)) for a in range(start, end + 1, size)]


def _file_units(path: str, text: str, focus: set[int] | None, max_lines: int) -> list[Unit]:
    ext = Path(path).suffix.lower()
    lines = text.splitlines()
    if not lines:
        return []
    header = lines[:_HEADER_MAX]
    parser = _parser(ext)
    ranges: list[tuple[int, int, str, str]] = []          # (start, end, symbol, kind)
    covered: set[int] = set()

    def overlaps(a: int, b: int) -> bool:
        return focus is None or any(a <= l <= b for l in focus)

    if parser is not None:
        src = text.encode("utf-8")
        defs = _LANGS[ext][2]

        def collect(node) -> int:
            found = 0
            for c in node.named_children:
                a, b = c.start_point[0] + 1, c.end_point[0] + 1
                if c.type in defs and node.type == "decorated_definition":
                    a = node.start_point[0] + 1                            # i decoratori dicono che cosa e' davvero: stanno con la definizione
                if c.type in defs:
                    if not overlaps(a, b):
                        continue
                    if b - a + 1 <= max_lines:
                        ranges.append((a, b, _name(c, src), c.type))
                        covered.update(range(a, b + 1))
                        found += 1
                    else:
                        inner = collect(c)
                        if not inner:
                            for ca, cb in _chunks(a, b, max_lines):
                                if overlaps(ca, cb):
                                    ranges.append((ca, cb, f"{_name(c, src)} (parte)", c.type))
                                    covered.update(range(ca, cb + 1))
                                    found += 1
                        else:
                            found += inner
                elif c.child_count:
                    found += collect(c)
            return found
        collect(parser.parse(src).root_node)

    # righe da guardare fuori da ogni definizione (o file senza grammatica): finestre attorno alle righe
    rest = sorted(l for l in (focus if focus is not None else range(1, len(lines) + 1))
                  if l not in covered and 1 <= l <= len(lines))
    if rest and (parser is None or focus is not None):
        groups: list[list[int]] = [[rest[0]]]
        for l in rest[1:]:
            (groups[-1].append(l) if l - groups[-1][-1] <= 6 else groups.append([l]))
        for g in groups:
            a, b = max(1, g[0] - 3), min(len(lines), g[-1] + 3)
            for ca, cb in _chunks(a, b, max_lines):
                ranges.append((ca, cb, MODULE, "module"))
    elif rest and parser is not None and focus is None:
        pass   # scope «tutto»: il codice fuori dalle definizioni non e' una unita' per se'

    units = []
    for a, b, sym, kind in sorted(ranges):
        u = Unit(path, a, b, sym, kind, lines[a - 1:b], header if a > _HEADER_MAX else [])
        u.changed = {l for l in (focus or set()) if a <= l <= b}
        units.append(u)
    return units


_DEFINES = re.compile(r"^(?: {0,4}|\t)(?:(?:export|default|public|private|protected|internal|static|async|pub|final|override|virtual)\s+)*"
                      r"(?:def|class|function|fn|func|struct|enum|interface|trait|const|[A-Za-z_][\w<>\[\], ]*(?=\s+\w+\())\s+(\w+)")
_KEYWORDS = {"return", "await", "yield", "raise", "throw", "new", "else", "in", "not", "and", "or", "if", "for", "while", "with", "assert", "del", "except"}


def outline(lines: list[str], start: int, end: int, most: int = 150) -> str:
    """Le altre definizioni dello stesso file, con la riga: chi guarda un pezzo sa che cosa esiste intorno."""
    found = []
    for i, l in enumerate(lines, 1):
        if start <= i <= end:
            continue
        m = _DEFINES.match(l)
        if m and l.split(None, 1)[0] not in _KEYWORDS:
            found.append(f"{i}| {l.strip()[:110]}")
    return "\n".join(found[:most])


def _packets(units: list[Unit], lines: list[str], size: int) -> list[Unit]:
    """Le unita' vicine dello stesso file unite finche' stanno in `size` righe: il modello vede insieme cio' che sta insieme."""
    out: list[Unit] = []
    for u in sorted(units, key=lambda u: (u.start, u.end)):
        last = out[-1] if out else None
        if last is None or max(last.end, u.end) - last.start + 1 > size:
            out.append(u)
            continue
        end = max(last.end, u.end)
        names = [n for n in (*last.symbol.split(", "), u.symbol) if n != MODULE] or [MODULE]
        joined = Unit(u.file, last.start, end, ", ".join(dict.fromkeys(names)), "group" if last.kind != u.kind or last.kind != "module" else "module",
                      lines[last.start - 1:end], last.header, last.changed | u.changed)
        out[-1] = joined
    return out


def build_units(repo: Path, files: list[str], focus: dict[str, set[int]] | None, hints: list | None = None,
                max_lines: int = 150, max_units: int = 30, skip=lambda p: False, packet_lines: int = 0) -> tuple[list[Unit], int]:
    """(unita' ordinate per priorita', numero di unita' scartate per il limite).

    `focus`: file -> righe da guardare (diff e righe dei finding statici); None = tutto il file.
    Priorita': finding statici dentro l'unita', poi quante righe cambiate contiene."""
    hints = hints or []
    units: list[Unit] = []
    for f in files:
        if skip(f):
            continue
        try:
            raw = (repo / f).read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:8192] or (focus is None and Path(f).suffix.lower() in _DATA):      # immagini, caratteri, archivi: nulla da leggere
            continue
        text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
        fo = None if focus is None else focus.get(f)
        if focus is not None and not fo:
            continue
        mine = _file_units(f, text, fo, max_lines)
        ready = _packets(mine, text.splitlines(), packet_lines) if packet_lines > 0 else mine
        for u in ready:
            u.outline = outline(text.splitlines(), u.start, u.end)
        units += ready
    for u in units:
        u.hints = [h for h in hints if h.get("file") == u.file and u.start <= (h.get("line") or 0) <= u.end]
    units.sort(key=lambda u: (-len(u.hints), -len(u.changed), u.end - u.start))
    dropped = max(0, len(units) - max_units)
    return units[:max_units], dropped
