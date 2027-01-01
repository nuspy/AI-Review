"""Il banco di prova: una copia del progetto, tenuta pronta e riallineata a ogni prova, dove si eseguono i test di una correzione.

I test girano con il Python del progetto (il suo ambiente virtuale, se c'e') e con cartelle dell'utente proprie, dentro la copia: cio' che un programma
tiene nei dati dell'utente non si tocca."""
from __future__ import annotations

import ast
import atexit
import contextlib
import difflib
import functools
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

from . import gitutil
from .runtime import python_exe

_FREE: dict[str, list[Bench]] = {}
_LOCK = threading.Lock()


def _rmtree(path: Path) -> None:
    def onerror(func, p, _exc):
        with contextlib.suppress(OSError):
            os.chmod(p, stat.S_IWRITE)
            func(p)
    shutil.rmtree(path, onerror=onerror)


class Bench:
    def __init__(self, repo: Path):
        self.repo = repo
        self.root = Path(tempfile.mkdtemp(prefix="aigit-banco-")).resolve()
        self.tmp, self.home = self.root / "p", self.root / "home"
        self.home.mkdir()
        self.have: dict[str, tuple[int, int]] = {}
        self.dirty: set[str] = set()

    def align(self, files: list[str]) -> None:
        """La copia torna uguale al progetto di adesso: si riscrive solo cio' che e' cambiato."""
        now = {}
        for rel in files:
            st = (self.repo / rel).stat()
            now[rel] = (st.st_mtime_ns, st.st_size)
        for rel in (set(self.have) | self.dirty) - set(now):
            (self.tmp / rel).unlink(missing_ok=True)
        for rel, mark in now.items():
            if self.have.get(rel) != mark or rel in self.dirty:
                dst = self.tmp / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.repo / rel, dst)
        self.have, self.dirty = now, set()

    def put(self, rel: str, text: str | None, crlf: bool = False) -> None:
        """Scrive (o con None toglie) un file della copia; al prossimo `align` torna come nel progetto."""
        self.dirty.add(rel)
        path = self.tmp / rel
        if text is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))

    def env(self) -> dict:
        h = str(self.home)
        env = {**os.environ, "HOME": h, "USERPROFILE": h, "APPDATA": str(self.home / "roaming"), "LOCALAPPDATA": str(self.home / "local"),
               "XDG_CONFIG_HOME": str(self.home / "config"), "XDG_DATA_HOME": str(self.home / "data"), "XDG_CACHE_HOME": str(self.home / "cache"), "PYTHONUTF8": "1"}
        for k in ("APPDATA", "LOCALAPPDATA"):
            Path(env[k]).mkdir(exist_ok=True)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(self.tmp / "src"), str(self.tmp), env.get("PYTHONPATH", "")) if p)
        return env


@contextlib.contextmanager
def borrow(repo: Path, cfg: dict):
    """Un banco gia' riallineato, o None se il progetto e' oltre `fixes.copy_limit_mb`. Chi lavora in parallelo ne ha uno ciascuno."""
    files = [f for f in gitutil.tracked_files(repo) if (repo / f).is_file()]
    if sum((repo / f).stat().st_size for f in files) > int(cfg.get("fixes", {}).get("copy_limit_mb", 300)) * 1_000_000:
        yield None
        return
    with _LOCK:
        free = _FREE.setdefault(str(repo), [])
        b = free.pop() if free else None
    b = b or Bench(repo)
    try:
        b.align(files)
        yield b
    finally:
        with _LOCK:
            _FREE[str(repo)].append(b)


@atexit.register
def clear() -> None:
    with _LOCK:
        benches = [b for bs in _FREE.values() for b in bs]
        _FREE.clear()
    for b in benches:
        _rmtree(b.root)


# --- il Python del progetto e i suoi test -------------------------------------------
@functools.lru_cache(maxsize=32)
def _has_pytest(py: str) -> bool:
    try:
        return subprocess.run([py, "-c", "import pytest"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def own_pythons(repo: Path) -> list[str]:
    """I Python degli ambienti virtuali dentro il progetto."""
    return [str(p) for d in (".venv", "venv", "env") for x in ("Scripts/python.exe", "bin/python") if (p := repo / d / x).is_file()]


def interpreter(repo: Path, cfg: dict) -> str | None:
    """Il Python con cui si provano i test: quello detto in `fixes.python`, l'ambiente virtuale del progetto, o quello di aigit. None se nessuno ha pytest."""
    said = str(cfg.get("fixes", {}).get("python") or "")
    for py in [said] if said else [*own_pythons(repo), python_exe() or ""]:
        if py and _has_pytest(py):
            return py
    return None


def _is_py_test(rel: str) -> bool:
    n = rel.rsplit("/", 1)[-1]
    return n.endswith(".py") and (n.startswith("test_") or n.endswith("_test.py"))


def touched(old: str, new: str) -> list[str]:
    """I nomi che una modifica Python tocca: le funzioni delle righe cambiate e, per un valore del modulo, le funzioni dello stesso file che lo leggono (i test nominano quelle)."""
    names: dict[str, None] = {}
    ops = [o for o in difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False).get_opcodes() if o[0] != "equal"]
    for text, a, b in ((old, 1, 2), (new, 3, 4)):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            continue
        lines = {n for o in ops for n in range(o[a] + 1, o[b] + 1)}
        defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        names.update(dict.fromkeys(d.name for d in defs if any(d.lineno <= n <= d.end_lineno for n in lines)))
        for stmt in tree.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and any(stmt.lineno <= n <= stmt.end_lineno for n in lines):
                held = {t.id for t in ast.walk(stmt) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)}
                names.update(dict.fromkeys(held))
                names.update(dict.fromkeys(d.name for d in defs if any(isinstance(x, ast.Name) and x.id in held for x in ast.walk(d))))
    return list(names)


def related_tests(repo: Path, files: list[str], symbols: list[str], most: int) -> list[str]:
    """I file di test Python che riguardano questi file: prima quelli che nominano i pezzi cambiati, poi quelli che importano il modulo."""
    score: dict[str, int] = {}

    def add(pattern: str, points: int) -> None:
        for f in gitutil.git(repo, "grep", "-l", "-E", "-e", pattern, "--", "*.py", check=False).split("\n"):
            if _is_py_test(f):
                score[f] = score.get(f, 0) + points
    for rel in files:
        p = Path(rel)
        if p.suffix != ".py":
            add(re.escape(p.name), 2)                       # le prove di una pagina o di uno script nominano il file
            continue
        parts = [x for x in p.with_suffix("").parts if x not in ("src", "lib", "__init__")]
        if not parts:
            continue
        add(rf"(from|import) +{re.escape('.'.join(parts))}\b", 3)
        if len(parts) > 1:
            add(rf"from +{re.escape('.'.join(parts[:-1]))} +import .*\b{re.escape(parts[-1])}\b", 3)
        for f in list(score):
            score[f] += 4 * (Path(f).stem.removeprefix("test_") == parts[-1])
    near = dict(score)
    for s in {s.split(".")[-1] for s in symbols if s}:
        if len(s) > 4 and not s.startswith("__"):
            for f in gitutil.git(repo, "grep", "-l", "-w", "-e", s, "--", "*.py", check=False).split("\n"):
                if f in near:
                    score[f] += 5
    return [f for f, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))[:most]]


_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)


def pytest(b: Bench, py: str, rels: list[str], timeout: int, args: list[str] = ()) -> tuple[bool | None, set[str], str]:
    """(passano, quali falliscono, fine dell'uscita); None se non sono finiti in tempo o non c'era niente da eseguire."""
    try:
        r = subprocess.run([py, "-m", "pytest", "-q", "-rfE", "--tb=short", "-p", "no:cacheprovider", *args, *rels], cwd=b.tmp, env=b.env(), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, set(), f"timeout dopo {timeout}s"
    except OSError as e:
        return None, set(), f"{type(e).__name__}: {e}"
    out = (r.stdout + r.stderr).strip()
    return (None if r.returncode == 5 else r.returncode == 0), set(_FAILED.findall(out)), out[-2500:]


def check_tests(b: Bench, cfg: dict, new: dict[str, str], crlf: dict[str, bool], symbols: list[str]) -> tuple[bool | None, str]:
    """I test che riguardano i file di una correzione, sulla copia dove e' gia' scritta. Cio' che falliva gia' prima non e' colpa sua."""
    fcfg = cfg.get("fixes", {})
    was = {rel: (b.repo / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") for rel in new if rel.endswith(".py") and (b.repo / rel).is_file()}
    symbols = [*symbols, *(n for rel, text in was.items() for n in touched(text, new[rel]))]
    rels = related_tests(b.repo, sorted(new), symbols, int(fcfg.get("related_tests", 6)))
    if not rels:
        return None, "nessun test nomina questi file"
    py = interpreter(b.repo, cfg)
    if py is None:
        return None, "pytest non c'e' ne' nell'ambiente del progetto ne' in quello di aigit"
    timeout = int(fcfg.get("test_timeout_s", 300))
    ok, bad, out = pytest(b, py, rels, timeout)
    names = ", ".join(rels)
    if ok is None:
        return None, f"{names}: {out.splitlines()[-1] if out else 'niente da eseguire'}"
    if ok:
        return True, f"passano: {names}"
    if bad:                                                 # da soli, una seconda volta: un test che a volte fallisce non accusa la correzione
        again, bad_again, out_again = pytest(b, py, sorted(bad), timeout)
        if again:
            return True, f"passano: {names} (al secondo tentativo: {', '.join(sorted(bad)[:5])})"
        if bad_again:
            bad, out = bad_again, out_again
    after = {rel: (b.tmp / rel).read_bytes() for rel in new if (b.tmp / rel).is_file()}
    for rel in new:                                         # gli stessi test sul codice di prima
        text = (b.repo / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") if (b.repo / rel).is_file() else None
        b.put(rel, text, crlf.get(rel, False))
    was_ok, was_bad, _ = pytest(b, py, sorted(bad) or rels, timeout)
    for rel, data in after.items():
        (b.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (b.tmp / rel).write_bytes(data)
    broken = sorted(bad - was_bad)
    if broken or was_ok:
        return False, f"la correzione rompe {', '.join(broken[:5]) or names}: {out[-1200:]}"
    return None, f"questi test fallivano gia' prima della correzione, allo stesso modo: {', '.join(sorted(bad)[:5])}"
