"""Funzioni che nessuno chiama, e chi nel progetto fa già lo stesso lavoro.

Trovare un nome mai usato non basta: quella funzione può essere l'avanzo di una sostituita, oppure lavoro utile che nessuno ha mai collegato o che una
modifica ha scollegato per sbaglio. Per ognuna si cercano perciò le funzioni COLLEGATE che le somigliano (nome, codice che usano, descrizione) e nella storia
di git il giorno in cui la sua chiamata è sparita. Il modello poi legge le due versioni e dice cosa fa, in cosa differiscono e cosa conviene (llm/orphans.py).
"""
from __future__ import annotations

import math
import re
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path

from ..graph import _JS_FN_VALUES, CodeGraph, Symbol, _def_name
from ..gitutil import git, tracked_files
from ..llm.units import _LANGS
from ..models import AnalyzerRun, Finding, Severity
from ..places import read
from ..scope import Scope
from .base import Analyzer

_TEXT = {".html", ".htm", ".json", ".toml", ".yml", ".yaml", ".cfg", ".ini", ".xml", ".xaml", ".vue", ".svelte", ".sh", ".ps1", ".bat", ".cmake", ".dart", ".kt", ".swift", ".rb", ".php"}
_TEST = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)(test_[^/]*|conftest\.py|[^/]*_test\.\w+|[^/]*\.(test|spec)\.\w+)$")
_WORD = re.compile(r"[A-Za-z_]\w*")
_PIECE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_PLAIN = re.compile(r"^\s*@(staticmethod|classmethod|property|contextmanager|contextlib\.contextmanager|functools\.\w+|lru_cache|cache|wraps|override)\b")
_ENTRY = {"main", "setup", "teardown", "configure", "constructor", "render", "handle"}
MIN_SCORE = 0.22


def is_test(file: str) -> bool:
    return bool(_TEST.search(file))


def _pieces(name: str) -> list[str]:
    return [w.lower() for w in _PIECE.findall(name) if len(w) > 2]


def _definition_name(node, src: bytes, defs: set) -> str:
    """Il nome della funzione o classe che il nodo definisce (anche `const f = () => …`); "" se non definisce niente."""
    if node.type in defs:
        return _def_name(node, src)
    if node.type == "variable_declarator":
        v, n = node.child_by_field_name("value"), node.child_by_field_name("name")
        if v is not None and n is not None and v.type in _JS_FN_VALUES and n.type == "identifier":
            return src[n.start_byte:n.end_byte].decode("utf-8", "replace")
    return ""


def describe(lines: list[str], start: int, end: int) -> str:
    """La descrizione scritta nel codice: la docstring, o il commento subito sopra."""
    body = "\n".join(lines[start - 1:min(end, start + 25)])
    m = re.search(r'"""(.+?)(?:"""|$)|\'\'\'(.+?)(?:\'\'\'|$)', body, re.S)
    if m and not body[:m.start()].count("\n") > 8:
        return " ".join((m.group(1) or m.group(2)).split())[:400]
    above = []
    for x in reversed(lines[max(0, start - 9):start - 1]):
        s = x.strip()
        if not s.startswith(("//", "#", "*", "/*", "///")):
            break
        above.insert(0, s.strip("/*# "))
    return " ".join(above)[:400]


class Orphans(Analyzer):
    name = "orphans"

    def applies(self, langs: set[str]) -> bool:
        return True

    def analyze(self, scope: Scope) -> AnalyzerRun:
        t0 = time.time()
        try:
            found = self.run([], scope)
        except Exception as e:  # noqa: BLE001  (un analizzatore rotto non ferma gli altri)
            return AnalyzerRun(self.name, True, error=f"{type(e).__name__}: {e}", duration_s=time.time() - t0)
        for f in found:
            f.on_changed_line = scope.is_changed(f.file, f.line_start)
        return AnalyzerRun(self.name, True, found, duration_s=time.time() - t0)

    def run(self, cmd: list[str], scope: Scope) -> list[Finding]:
        exclude = [*self.options.get("exclude", []), ".git", ".venv", "venv", "node_modules", "target", "build", "dist", "__pycache__", ".aigit"]
        tracked = [f for f in tracked_files(scope.repo) if not set(Path(f).parts) & set(exclude)]
        want = {f for f in scope.files if Path(f).suffix.lower() in _LANGS and not is_test(f)}
        if not want:
            return []
        graph = CodeGraph.build(scope.repo, tracked, exclude, max_files=10 ** 6)
        orphans = [s for s in find(graph, scope.repo, tracked, exclude) if s[0].file in want]
        if not orphans:
            return []
        twins = Twins(graph, scope.repo, {id(s) for s, _ in orphans} | {id(s) for s in _unused_names(orphans, graph)})
        past = history(scope.repo, [s.name for s, _ in orphans], float(self.options.get("history_timeout_s", 300))) if self.options.get("history", True) else {}
        out = []
        for s, tested in orphans:
            near = twins.of(s, int(self.options.get("candidates", 4)))
            lines = twins.lines(s.file)
            info = {"symbol": s.qualified, "what": describe(lines, s.start, s.end), "lines": s.end - s.start + 1, "tests": tested, "candidates": near, "history": past.get(s.name), "around": around(graph, s)}
            out.append(Finding(self.name, "orphan", "orphan", Severity.LOW, message(info), s.file, s.start, s.start, confidence=0.6 if s.parent else 0.8,
                               evidence=lines[s.start - 1].strip(), extra={"orphan": info, "symbol": s.qualified,
                                                                            "end": s.end}))
        return out


def around(graph: CodeGraph, s: Symbol) -> list[str]:
    """Chi usa le altre funzioni dello stesso file o della stessa classe: dice dove quel lavoro serve nel programma."""
    family = {x.name for x in graph.info[s.file].symbols if x.kind in ("function", "method") and x.parent == s.parent and x.name != s.name and not x.name.startswith("_")}
    seen = {}
    for file, fi in graph.info.items():
        if file != s.file and not is_test(file):
            names = sorted({n for _, n in fi.refs if n in family and len(graph.by_name.get(n, ())) == 1})
            if names:
                seen[file] = names
    return [f"{f}: {', '.join(names[:5])}" for f, names in sorted(seen.items(), key=lambda x: -len(x[1]))[:5]]


def message(info: dict) -> str:
    """Il problema detto in parole, con quello che si sa finora (dopo il modello anche cosa fa e la differenza)."""
    parts = [f"Nessuno chiama «{info['symbol']}»" + (f" (solo i test: {info['tests']})" if info["tests"] else "") + "."]
    a = info.get("answer")
    if a:
        parts.append(f"Cosa fa: {a['what']}")
        if a.get("same_as"):
            parts.append(f"Lo stesso lavoro lo fa già «{a['same_as']['symbol']}» ({a['same_as']['file']}). Differenza: {a['difference']}")
        else:
            parts.append("Nessun'altra funzione fa lo stesso lavoro.")
        parts.append(a["why"])
    else:
        if info["what"]:
            parts.append(f"Descrizione: {info['what'][:200]}")
        if info["candidates"]:
            parts.append("Le somigliano: " + ", ".join(f"«{c['symbol']}» ({c['file']})" for c in info["candidates"][:3]) + ".")
    h = info.get("history")
    if h:
        parts.append(f"L'ultima chiamata è stata tolta il {h['date']} ({h['commit']}: {h['subject']})." if h.get("commit") else "Nella storia del progetto non risulta mai chiamata.")
    return " ".join(p for p in parts if p)


# ---------------------------------------------------------------------------- chi non è chiamato
def find(graph: CodeGraph, repo: Path, tracked: list[str], exclude: list[str]) -> list[tuple[Symbol, int]]:
    """(funzione, quante volte la nominano i test) per ogni funzione che il codice del progetto non nomina mai fuori da sé stessa."""
    uses: dict[str, list[tuple[str, int]]] = defaultdict(list)
    prefixes: set[str] = set()
    for file, fi in graph.info.items():
        for line, name in fi.refs:
            uses[name].append((file, line))
        for name in fi.strings:
            uses[name].append((file, 0))
        prefixes |= fi.prefixes
    for file in tracked:
        if Path(file).suffix.lower() in _TEXT:
            for name in set(_WORD.findall(read(repo, file) or "")) & graph.by_name.keys():
                uses[name].append((file, 0))
    for file in _untracked(repo, exclude, tracked):
        for name in set(_WORD.findall(read(repo, file) or "")) & graph.by_name.keys():
            uses[name].append((file, 0))
    defs = {(s.file, s.start, s.name) for ss in graph.by_name.values() for s in ss}
    classes = {s.name for ss in graph.by_name.values() for s in ss if s.kind == "class"}
    out = []
    for name, symbols in graph.by_name.items():
        mine = [s for s in symbols if s.kind in ("function", "method") and not is_test(s.file)]
        if not mine or len(name) < 3 or name.startswith("__") or name.lower() in _ENTRY or any(name.startswith(p) and len(name) > len(p) and p != "_" for p in prefixes):
            continue
        spans = [(s.file, s.start, s.end) for s in symbols]
        outside = [(f, n) for f, n in uses.get(name, ()) if (f, n, name) not in defs and not any(f == a and n and b <= n <= c for a, b, c in spans)]
        real = [x for x in outside if not is_test(x[0])]
        if real:
            continue
        inside = [(f, n) for f, n in uses.get(name, ()) if n and (f, n, name) not in defs and not is_test(f) and (f, n) not in outside]
        for s in mine:
            if any(not (f == s.file and s.start <= n <= s.end) and _on_another(read(repo, f) or "", n, name) for f, n in inside):
                continue                                                     # la chiama una funzione che si chiama come lei: la rotta «stato» che chiede servizio.stato()
            if name.startswith("_") and "_" in graph.info[s.file].prefixes:
                continue                                                     # getattr(self, "_" + nome)
            lines = (read(repo, s.file) or "").split("\n")
            if s.start in graph.info[s.file].decorated and not all(_PLAIN.match(x) for x in _decorators(lines, s.start)):
                continue                                                     # registrata da chi la decora: una rotta, un comando, un evento
            if s.parent and (_inherits(lines, graph, s, classes) or re.search(r"\bsuper\s*(\([^)]*\))?\s*\.\s*" + re.escape(name) + r"\b", "\n".join(lines[s.start - 1:s.end]))):
                continue                                                     # puo' essere la libreria a chiamarla per nome: la classe la eredita, o il metodo continua quello di una classe che non e' nel progetto
            out.append((s, len(outside)))
    return sorted(out, key=lambda x: (x[0].file, x[0].start))


def _on_another(text: str, line: int, name: str) -> bool:
    """Quella riga chiama `name` su un altro oggetto, non su sé stessa."""
    return re.search(r"(?<!\bself)(?<!\bthis)\.\s*" + re.escape(name) + r"\b", (text.split("\n") + [""] * line)[line - 1]) is not None


def _untracked(repo: Path, exclude: list[str], tracked: list[str]) -> list[str]:
    """I file che git non segue ma che stanno nel progetto (una parte tenuta fuori dal repository): possono chiamare il codice come gli altri.
    Le copie di un file seguito (una build, una cartella di prova) no: sono il codice stesso in un'altra cartella."""
    known = set(tracked)
    out = []
    for line in git(repo, "ls-files", "--others", "--directory", "--no-empty-directory", check=False).splitlines():
        p = repo / line
        if set(Path(line).parts) & set(exclude) or line.startswith("."):
            continue
        found = [p] if p.is_file() else [x for x in p.rglob("*") if not set(x.relative_to(repo).parts) & set(exclude)] if p.is_dir() else []
        out += [x.relative_to(repo).as_posix() for x in found if x.suffix.lower() in _LANGS and x.is_file() and x.stat().st_size < 1_500_000]
    return [f for f in out if not any("/".join(f.split("/")[i:]) in known for i in range(1, f.count("/") + 1))][:5000]


def _decorators(lines: list[str], start: int) -> list[str]:
    out, i = [], start - 2
    while i >= 0 and (lines[i].strip().startswith("@") or out and not lines[i].strip() == "" and not re.match(r"\s*(def|class|async)\b", lines[i]) and lines[i].startswith((" ", ")"))):
        if lines[i].strip().startswith("@"):
            out.append(lines[i])
        i -= 1
    return out or [""]


def _inherits(lines: list[str], graph: CodeGraph, s: Symbol, classes: set[str]) -> bool:
    """La classe del metodo estende qualcosa che non è nel progetto, o una del progetto che ha lo stesso metodo."""
    home = next((c for c in graph.info[s.file].symbols if c.name == s.parent and c.start <= s.start <= c.end and c.kind in ("class", "struct", "impl", "interface")), None)
    if home is None:
        return False
    python = s.file.endswith((".py", ".pyi"))
    text = "\n".join(lines[home.start - 1:home.start + 6])
    head = re.escape(s.parent) + r"\s*(?:<[^>{]*>)?\s*"
    m = re.search(r"class\s+" + head + r"\(([^)]*)\)", text) if python else re.search(head + r"(?:\(|extends|:|implements)([^{]*)\{", text)
    bases = [b for b in _WORD.findall(m.group(1)) if b not in ("object", "metaclass", "Generic", "Protocol", "ABC", "public", "extends", "implements", "def", "pass", "self")] if m else []
    return any(b not in classes for b in bases)


def _unused_names(orphans, graph: CodeGraph) -> list[Symbol]:
    return [s for o, _ in orphans for s in graph.by_name.get(o.name, [])]


# ---------------------------------------------------------------------------- chi fa lo stesso lavoro
class Twins:
    """Somiglianza tra funzioni: le parole del nome, della descrizione e i nomi usati dal codice, pesati per quanto sono rari nel progetto."""

    def __init__(self, graph: CodeGraph, repo: Path, skip: set[int]):
        self.graph, self.repo, self._lines = graph, repo, {}
        self.bags: dict[int, tuple[Symbol, Counter]] = {}
        self.index: dict[str, list[int]] = defaultdict(list)
        for file, fi in graph.info.items():
            if is_test(file):
                continue
            for s in fi.symbols:
                if s.kind in ("function", "method"):
                    bag = self._bag(s)
                    self.bags[id(s)] = (s, bag)
                    if id(s) not in skip:
                        for w in bag:
                            self.index[w].append(id(s))
        n = max(1, len(self.bags))
        self.idf = {w: math.log(1 + n / len(ids)) for w, ids in self.index.items()}
        self.norms = {i: self._norm(b) for i, (_, b) in self.bags.items()}

    def lines(self, file: str) -> list[str]:
        if file not in self._lines:
            self._lines[file] = (read(self.repo, file) or "").split("\n")
        return self._lines[file]

    def _bag(self, s: Symbol) -> Counter:
        import bisect
        refs = self.graph.info[s.file].refs
        a, b = bisect.bisect_left(refs, (s.start, "")), bisect.bisect_left(refs, (s.end + 1, ""))
        bag = Counter()
        for _, name in refs[a:b]:
            if name != s.name and name not in ("self", "this", "None", "True", "False"):
                bag["." + name] += 1
        for w in _pieces(s.name):
            bag[w] += 3
        for w in _WORD.findall(describe(self.lines(s.file), s.start, s.end)):
            for p in _pieces(w):
                if len(p) > 3:
                    bag[p] += 1
        return Counter({w: 1 + math.log(n) for w, n in bag.items()})

    def _norm(self, bag: Counter) -> float:
        return math.sqrt(sum((v * self.idf.get(w, 1.0)) ** 2 for w, v in bag.items())) or 1.0

    def of(self, s: Symbol, most: int) -> list[dict]:
        bag, score = self.bags[id(s)][1], defaultdict(float)
        for w, v in bag.items():
            ids = self.index.get(w, ())
            if len(ids) > max(50, len(self.bags) // 20):                   # parole che usano tutti
                continue
            for i in ids:
                score[i] += v * self.bags[i][1][w] * self.idf[w] ** 2
        best = sorted(((v / self.norms[id(s)] / self.norms[i], i) for i, v in score.items() if i != id(s)), reverse=True)
        out = []
        for v, i in best[:most]:
            if v < MIN_SCORE:
                break
            t = self.bags[i][0]
            out.append({"file": t.file, "symbol": t.qualified, "start": t.start, "end": t.end, "what": describe(self.lines(t.file), t.start, t.end)[:300], "score": round(v, 2)})
        return out


# ---------------------------------------------------------------------------- quando è sparita la chiamata
def history(repo: Path, names: list[str], timeout: float) -> dict[str, dict]:
    """Per ogni nome l'ultimo commit che ha tolto una riga in cui era usato, non definito; {} = mai usato nella storia. Una lettura sola di tutta la storia."""
    names = sorted(set(names))
    if not names:
        return {}
    exts = ["*" + e for e in _LANGS] + ["*.html"]
    rx = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")
    defined = re.compile(r"^\s*(?:export\s+|public\s+|private\s+|static\s+|async\s+|pub\s+)*(?:def|class|function|fn|func|import|from|use)\b|^\s*(?:#|//|\*)")
    proc = subprocess.Popen(["git", "log", "-p", "-U0", "--no-color", "--no-renames", "--date=format:%d/%m/%Y", "--format=%x01%h%x02%ad%x02%s",
                             "-G", r"(" + "|".join(names) + ")" if len(names) <= 300 else ".", "-E", "--", *exts],
                            cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    import threading
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    out: dict[str, dict] = {}
    commit, file, gone, new = ("", "", ""), "", {}, set()

    def close() -> None:
        for n, line in gone.items():
            if n not in new and n not in out:                                # una riga solo riscritta o spostata non conta
                out[n] = {"commit": commit[0], "date": commit[1], "subject": commit[2][:160], "file": line[0], "line": line[1]}

    try:
        for raw in proc.stdout:
            if raw.startswith("\x01"):
                close()
                commit, gone, new = tuple(raw[1:].rstrip("\n").split("\x02", 2)), {}, set()
            elif raw.startswith("--- a/"):
                file = raw[6:].strip()
            elif raw[:1] in "+-" and not raw.startswith(("+++", "---")) and len(raw) < 4000 and not defined.match(raw[1:]) and not is_test(file):
                for n in rx.findall(raw):
                    if raw[0] == "+":
                        new.add(n)
                    else:
                        gone.setdefault(n, (file, raw[1:].strip()[:200]))
        close()
    finally:
        timer.cancel()
        proc.stdout.close()
        killed = proc.wait() != 0
    return {n: out.get(n) or ({} if not killed else None) for n in names}
