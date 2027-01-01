"""Interfaccia degli analizzatori deterministici e utilita' per lanciare strumenti esterni."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ..models import AnalyzerRun, Finding
from ..scope import Scope


def _extra_dirs() -> list[Path]:
    """Cartelle dove gli strumenti di Go e Rust si installano e che spesso non sono nel PATH."""
    home = Path.home()
    dirs = [home / "go" / "bin", home / ".cargo" / "bin"]
    for var, sub in (("GOBIN", ""), ("GOPATH", "bin"), ("CARGO_HOME", "bin")):
        if os.environ.get(var):
            dirs.append(Path(os.environ[var]) / sub)
    return dirs


def find_tool(name: str, repo: Path | None = None) -> list[str] | None:
    """Comando per lanciare lo strumento: eseguibile nel PATH o nelle cartelle di Go/Cargo, oppure modulo Python."""
    exe = shutil.which(name)
    if exe:
        return [exe]
    for d in _extra_dirs():
        hit = shutil.which(name, path=str(d))
        if hit:
            return [hit]
    from ..runtime import frozen, python_exe
    if frozen():                       # eseguibile congelato: gli strumenti si trovano solo nel PATH (o con analyzers.<nome>.path)
        py = python_exe()
        mod = {"ruff": "ruff", "bandit": "bandit", "coverage": "coverage", "semgrep": "semgrep"}.get(name)
        if py and mod:
            import subprocess
            if subprocess.run([py, "-c", f"import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('{mod}') else 1)"], capture_output=True).returncode == 0:
                return [py, "-m", mod]
        return None
    scripts = Path(sys.executable).parent / (name + (".exe" if sys.platform == "win32" else ""))
    if scripts.exists():
        return [str(scripts)]
    import importlib.util
    mod = {"ruff": "ruff", "bandit": "bandit", "coverage": "coverage", "semgrep": "semgrep"}.get(name)
    if mod and importlib.util.find_spec(mod):
        return [sys.executable, "-m", mod]
    return None


def run(cmd: list[str], cwd: Path, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


COMMAND_MAX = 24000          # caratteri: Windows rifiuta un comando oltre 32767


def batches(files: list[str], room: int = COMMAND_MAX) -> list[list[str]]:
    out: list[list[str]] = []
    used = room + 1
    for f in files:
        if used + len(f) + 3 > room:
            out.append([])
            used = 0
        out[-1].append(f)
        used += len(f) + 3
    return out


def run_on(cmd: list[str], files: list[str], cwd: Path, timeout: int = 900) -> list[subprocess.CompletedProcess]:
    """Lo stesso comando su tutti i file, a gruppi che stanno in una riga di comando, piu' gruppi insieme."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=max(1, min(8, (os.cpu_count() or 2) // 2))) as pool:
        return list(pool.map(lambda part: run([*cmd, *part], cwd, timeout), batches(files)))


def parsed(r: subprocess.CompletedProcess) -> object:
    """Il JSON stampato da uno strumento; se non c'e', l'errore che lo strumento ha detto."""
    import json
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise RuntimeError((r.stderr or r.stdout or "nessuna risposta").strip()[-400:] + f" (uscita {r.returncode})") from None


class Skipped(Exception):
    """L'analizzatore non si applica a questo progetto (es. nessuna configurazione): non e' un errore, si dice perche'."""


class Analyzer:
    name = ""
    languages: set[str] = set()      # vuoto = tutti
    tool = ""                        # eseguibile da cercare
    install_hint = ""

    def __init__(self, options: dict):
        self.options = options

    def applies(self, langs: set[str]) -> bool:
        return not self.languages or bool(self.languages & langs)

    def scoped_files(self, scope: Scope) -> list[str]:
        return list(scope.files)

    def locate(self, scope: Scope) -> list[str] | None:
        """Come si lancia lo strumento: percorso indicato in `analyzers.<nome>.path`, oppure PATH e cartelle di Go/Cargo."""
        explicit = str(self.options.get("path") or "")
        return [explicit] if explicit and Path(explicit).exists() else find_tool(self.tool, scope.repo)

    def analyze(self, scope: Scope) -> AnalyzerRun:
        t0 = time.time()
        cmd = self.locate(scope)
        if not cmd:
            return AnalyzerRun(self.name, False, skipped_reason=f"strumento assente: {self.tool}. {self.install_hint}")
        try:
            findings = self.run(cmd, scope)
        except Skipped as e:
            return AnalyzerRun(self.name, False, skipped_reason=str(e), duration_s=time.time() - t0)
        except subprocess.TimeoutExpired:
            return AnalyzerRun(self.name, True, error="timeout", duration_s=time.time() - t0)
        except Exception as e:  # un analizzatore rotto non deve fermare gli altri
            return AnalyzerRun(self.name, True, error=f"{type(e).__name__}: {e}", duration_s=time.time() - t0)
        for f in findings:
            f.on_changed_line = bool(f.extra.get("project_level")) or scope.is_changed(f.file, f.line_start)
        return AnalyzerRun(self.name, True, findings, duration_s=time.time() - t0)

    def run(self, cmd: list[str], scope: Scope) -> list[Finding]:  # pragma: no cover - interfaccia
        raise NotImplementedError
