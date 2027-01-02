"""Il banco di prova: una copia del progetto, tenuta pronta e riallineata a ogni prova, dove si eseguono i test di una correzione.

I test girano con il Python del progetto (il suo ambiente virtuale, se c'e') e con cartelle dell'utente proprie, dentro la copia: cio' che un programma
tiene nei dati dell'utente non si tocca."""
from __future__ import annotations

import atexit
import contextlib
import functools
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from pathlib import Path

from . import gitutil, languages
from .runtime import python_exe

_FREE: dict[str, list[Bench]] = {}
_LOCK = threading.Lock()


def _rmtree(path: Path) -> None:
    def onerror(func, p, _exc):
        with contextlib.suppress(OSError):
            os.chmod(p, stat.S_IWRITE)
            func(p)
    shutil.rmtree(path, onerror=onerror)


VERSION = 3        # cambia quando la copia di prova cambia: i test che «fallivano gia' prima» con quella di ieri si riprovano


def _own_path(repo: Path) -> re.Pattern:
    """Il percorso assoluto del progetto com'e' scritto nei suoi file: con qualunque barra e, su Windows, maiuscole o minuscole."""
    parts = [re.escape(p) for p in re.split(r"[\\/]+", str(repo)) if p]
    lead = "" if os.name == "nt" else "/"
    return re.compile((lead + r"([\\/]+)".join(parts[:2]) + "".join(r"[\\/]+" + p for p in parts[2:]) + r"(?![\w.-])").encode(), re.I if os.name == "nt" else 0)


class Bench:
    def __init__(self, repo: Path):
        self.repo = repo
        self.own = _own_path(repo)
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
                data = (self.repo / rel).read_bytes()
                here = self.here(data)
                if here == data:
                    shutil.copy2(self.repo / rel, dst)
                else:
                    dst.write_bytes(here)
        self.have, self.dirty = now, set()

    def here(self, data: bytes) -> bytes:
        """Il testo con il percorso del progetto cambiato in quello della copia: uno script che lo ha scritto dentro non tocca il progetto vero."""
        if b"\0" in data[:8192]:
            return data
        return self.own.sub(lambda m: self.tmp.as_posix().replace("/", m[1].decode()).encode(), data)

    def put(self, rel: str, text: str | None, crlf: bool = False) -> None:
        """Scrive (o con None toglie) un file della copia; al prossimo `align` torna come nel progetto."""
        self.dirty.add(rel)
        path = self.tmp / rel
        if text is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.here((text.replace("\n", "\r\n") if crlf else text).encode("utf-8")))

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
    files = [f for f in gitutil.present_files(repo) if (repo / f).is_file()]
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


def _ext(rel: str) -> str:
    return Path(rel).suffix.lower()


def is_test(rel: str) -> bool:
    return bool((lang := languages.of(rel)) and lang.is_test(rel))


def related_tests(repo: Path, files: list[str], symbols: list[str], most: int) -> list[str]:
    """I file di test che riguardano questi file, in qualunque linguaggio: prima quelli che nominano i pezzi cambiati, poi quelli che prendono il file."""
    score: dict[str, int] = {}

    def add(pattern: str, points: int, where: tuple[str, ...]) -> None:
        for f in gitutil.git(repo, "grep", "-l", "-E", "-e", pattern, "--", *(f"*{e}" for e in where), check=False).split("\n"):
            if is_test(f):
                score[f] = score.get(f, 0) + points
    for rel in files:
        p, lang = Path(rel), languages.of(rel)
        mine = languages.same_family(rel)
        others = tuple(e for x in languages.all_languages() for e in x.exts if e not in mine)
        add(re.escape(p.name), 2, others)                   # le prove di una pagina o di uno script lo nominano, anche da un altro linguaggio
        for pattern, points in lang.named_by_tests(rel) if lang else ():
            add(pattern, points, mine)
        for f in list(score):
            score[f] += 4 * (re.sub(r"^test_|[._-]?(test|tests|spec)$", "", re.sub(r"\.\w+$", "", f.rsplit("/", 1)[-1]), flags=re.I) == p.stem)
    near = dict(score)
    for s in {s.split(".")[-1] for s in symbols if s}:
        if len(s) > 4 and not s.startswith("__") and near:
            for f in gitutil.git(repo, "grep", "-l", "-w", "-e", s, check=False).split("\n"):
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


def run_tests(b: Bench, cfg: dict, rels: list[str], timeout: int) -> tuple[bool | None, set[str], str]:
    """Come `pytest`, per file di test di qualunque linguaggio: ognuno con il suo strumento."""
    from . import testgen
    mine, rest = [r for r in rels if _ext(r.split("::")[0]) == ".py"], [r for r in rels if _ext(r.split("::")[0]) != ".py"]
    ok, bad, said = None, set(), []
    if mine:
        py = interpreter(b.repo, cfg)
        if py is None:
            said.append("pytest non c'e' ne' nell'ambiente del progetto ne' in quello di aigit")
        else:
            ok, bad, out = pytest(b, py, mine, timeout)
            said.append(out)
    for rel in rest:
        lang = testgen.lang_of(rel)
        why = "nessuno strumento per eseguirlo" if lang is None else lang.available(b.repo)
        good, out = (None, why) if why else lang.run(b.tmp, rel, timeout)
        if good is False and lang.infra(out) and re.search(r"tests 0|No test", out):
            good = None                                     # il file non contiene prove che questo strumento sappia avviare
        said.append(f"{rel}: {out}")
        if good is False:
            bad.add(rel)
        ok = False if good is False or ok is False else True if good or ok else None
    return ok, bad, "\n".join(said)[-2500:]


def check_tests(b: Bench, cfg: dict, new: dict[str, str], crlf: dict[str, bool], symbols: list[str]) -> tuple[bool | None, str]:
    """I test che riguardano i file di una correzione, sulla copia dove e' gia' scritta. Cio' che falliva gia' prima non e' colpa sua."""
    fcfg = cfg.get("fixes", {})
    was = {rel: (b.repo / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") for rel in new if (b.repo / rel).is_file()}
    symbols = [*symbols, *(n for rel, text in was.items() if (lang := languages.of(rel)) for n in lang.touched(text, new[rel], _ext(rel)))]
    rels = related_tests(b.repo, sorted(new), symbols, int(fcfg.get("related_tests", 6)))
    if not rels:
        return None, "nessun test nomina questi file"
    timeout = int(fcfg.get("test_timeout_s", 300))
    ok, bad, out = run_tests(b, cfg, rels, timeout)
    names = ", ".join(rels)
    if ok is None:
        return None, f"{names}: {out.splitlines()[-1] if out else 'niente da eseguire'}"
    if ok:
        return True, f"passano: {names}"
    if bad:                                                 # da soli, una seconda volta: un test che a volte fallisce non accusa la correzione
        again, bad_again, out_again = run_tests(b, cfg, sorted(bad), timeout)
        if again:
            return True, f"passano: {names} (al secondo tentativo: {', '.join(sorted(bad)[:5])})"
        if bad_again:
            bad, out = bad_again, out_again
    after = {rel: (b.tmp / rel).read_bytes() for rel in new if (b.tmp / rel).is_file()}
    for rel in new:                                         # gli stessi test sul codice di prima
        text = (b.repo / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") if (b.repo / rel).is_file() else None
        b.put(rel, text, crlf.get(rel, False))
    was_ok, was_bad, _ = run_tests(b, cfg, sorted(bad) or rels, timeout)
    for rel, data in after.items():
        (b.tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (b.tmp / rel).write_bytes(data)
    broken = sorted(bad - was_bad)
    if broken or was_ok:
        return False, f"la correzione rompe {', '.join(broken[:5]) or names}: {out[-1200:]}"
    return None, f"questi test fallivano gia' prima della correzione, allo stesso modo: {', '.join(sorted(bad)[:5])}"
