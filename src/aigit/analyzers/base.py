"""Interfaccia degli analizzatori deterministici e utilita' per lanciare strumenti esterni."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from ..models import AnalyzerRun, Finding
from ..scope import Scope


def find_tool(name: str, repo: Path | None = None) -> list[str] | None:
    """Comando per lanciare lo strumento: eseguibile nel PATH, oppure modulo Python dell'interprete corrente."""
    exe = shutil.which(name)
    if exe:
        return [exe]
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

    def analyze(self, scope: Scope) -> AnalyzerRun:
        t0 = time.time()
        cmd = find_tool(self.tool, scope.repo)
        if not cmd:
            return AnalyzerRun(self.name, False, skipped_reason=f"strumento assente: {self.tool}. {self.install_hint}")
        try:
            findings = self.run(cmd, scope)
        except subprocess.TimeoutExpired:
            return AnalyzerRun(self.name, True, error="timeout", duration_s=time.time() - t0)
        except Exception as e:  # un analizzatore rotto non deve fermare gli altri
            return AnalyzerRun(self.name, True, error=f"{type(e).__name__}: {e}", duration_s=time.time() - t0)
        for f in findings:
            f.on_changed_line = scope.is_changed(f.file, f.line_start)
        return AnalyzerRun(self.name, True, findings, duration_s=time.time() - t0)

    def run(self, cmd: list[str], scope: Scope) -> list[Finding]:  # pragma: no cover - interfaccia
        raise NotImplementedError
