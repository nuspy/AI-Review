"""Il codice delle librerie chiamate da un pezzo di codice, preso da quelle installate nel Python del progetto: si legge, non si importa e non si esegue.
Cosa torna una funzione di libreria si vede, invece di ricordarlo."""
from __future__ import annotations

import ast
import functools
from pathlib import Path

from . import bench
from .runtime import python_exe

NEAR = 12                                                      # righe attorno a quelle in discussione
HOPS = 5                                                       # quante volte si segue un nome riesportato


@functools.lru_cache(maxsize=32)
def roots(exe: str) -> tuple[list[Path], list[Path]]:
    """Le cartelle delle librerie installate per questo Python, e quella della sua libreria standard."""
    at = Path(exe).parent
    top = at.parent if at.name.lower() in ("scripts", "bin") else at
    homes = [top]
    cfg = top / "pyvenv.cfg"
    if cfg.is_file():
        home = next((line.split("=", 1)[1].strip() for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines() if line.split("=")[0].strip() == "home"), "")
        if home:
            homes.append(Path(home).parent if Path(home).name.lower() in ("scripts", "bin") else Path(home))
    libs = [x for x in (top / "Lib", *sorted((top / "lib").glob("python3*"))) if x.is_dir()]
    standard = [x for h in homes for x in (h / "Lib", *sorted((h / "lib").glob("python3*"))) if (x / "ast.py").is_file()]
    return [x / "site-packages" for x in libs if (x / "site-packages").is_dir()], standard[:1]


@functools.lru_cache(maxsize=256)
def _tree(path: Path) -> tuple[ast.Module, list[str]] | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return (ast.parse(text), text.splitlines()) if len(text) < 2_000_000 else None
    except (OSError, SyntaxError, ValueError, RecursionError):
        return None


def _names(tree: ast.Module, package: str = "") -> dict[str, str]:
    """Nome locale -> nome intero di quello che il file importa. `package` serve agli import relativi."""
    out: dict[str, str] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                if not package:
                    continue
                up = package.split(".")
                base = ".".join([*up[:len(up) - n.level + 1], *([base] if base else [])])
            for a in n.names:
                out[a.asname or a.name] = f"{base}.{a.name}"
    return out


def _module(root: Path, parts: list[str]) -> tuple[Path, int, bool] | None:
    """Il file del modulo piu' profondo che questo nome raggiunge, quante parti ne ha usate, e se e' un pacchetto."""
    best, here = None, root
    for i, p in enumerate(parts, 1):
        if (here / p / "__init__.py").is_file():
            here = here / p
            best = (here / "__init__.py", i, True)
        elif (here / f"{p}.py").is_file():
            return here / f"{p}.py", i, False
        else:
            break
    return best


def _find(root: Path, dotted: str, hops: int = HOPS) -> tuple[Path, ast.AST, list[str]] | None:
    parts = dotted.split(".")
    got = _module(root, parts)
    if got is None or got[1] == len(parts) or (parsed := _tree(got[0])) is None:
        return None
    path, used, package = got
    tree, lines = parsed
    body: list[ast.stmt] = tree.body
    node = None
    for p in parts[used:]:
        node = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == p), None)
        if node is None:
            break
        body = node.body
    if node is not None:
        return path, node, lines
    inside = ".".join(parts[:used if package else used - 1])
    again = _names(tree, inside).get(parts[used])
    if again and hops and again != dotted:
        return _find(root, ".".join([again, *parts[used + 1:]]), hops - 1)
    return None


def _called(tree: ast.Module, start: int, end: int) -> list[tuple[str, int]]:
    """Le chiamate scritte fra queste righe, con il nome intero: le piu' vicine al centro per prime."""
    known, out = _names(tree), {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and start <= n.lineno <= end:
            at, tail = n.func, []
            while isinstance(at, ast.Attribute):
                tail.append(at.attr)
                at = at.value
            if isinstance(at, ast.Name) and at.id in known:
                out.setdefault(".".join([known[at.id], *reversed(tail)]), n.lineno)
    middle = (start + end) / 2
    return sorted(out.items(), key=lambda x: abs(x[1] - middle))


def source(repo: Path, cfg: dict, file: str, start: int, end: int, *, most: int = 3, lines: int = 70) -> str:
    """Il codice installato delle funzioni di libreria chiamate vicino a queste righe, pronto per la domanda; vuoto se non ce n'e'."""
    if not file.endswith(".py") or (parsed := _tree(repo / file)) is None:
        return ""
    said = [*cfg.get("llm", {}).get("libraries_of", []), str(cfg.get("fixes", {}).get("python") or "")]
    pythons = [p for p in dict.fromkeys([*said, *bench.own_pythons(repo)]) if p] or [python_exe() or ""]
    places = [roots(p) for p in pythons if p]
    third, standard = [x for p in places for x in p[0]], [x for p in places for x in p[1]]
    out = []
    for where in (third, standard):
        for dotted, _ in _called(parsed[0], start - NEAR, end + NEAR):
            top = dotted.split(".")[0]
            if len(out) >= most:
                break
            if (repo / top).is_dir() or (repo / f"{top}.py").is_file():
                continue
            got = next((x for r in where if (x := _find(r, dotted))), None)
            if got is None:
                continue
            path, node, text = got
            first, last = node.lineno, min(node.end_lineno or node.lineno, node.lineno + lines - 1)
            code = "\n".join(text[first - 1:last]) + ("\n…" if last < (node.end_lineno or 0) else "")
            out.append(f"{dotted} ({path.parent.name}/{path.name})\n<related>\n{code}\n</related>")
    return "Code of the library functions called there, as they are installed for this project. Read here what they return and how they count, do not go by memory:\n" + "\n".join(out) if out else ""
