"""Analizzatori Python: Ruff (lint/stile/bug comuni) e Bandit (sicurezza)."""
from __future__ import annotations

from ..models import Finding, Severity
from ..scope import Scope
from .base import Analyzer, parsed, run_on
from .orphans import is_test


def _rel(path: str, scope: Scope) -> str:
    from pathlib import Path
    p = Path(path)
    try:
        return p.resolve().relative_to(scope.repo.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


class Ruff(Analyzer):
    name = "ruff"
    languages = {"python"}
    tool = "ruff"
    install_hint = "pip install ruff"

    def run(self, cmd, scope):
        files = [f for f in scope.files if f.endswith(".py")]
        if not files:
            return []
        args = [str(a) for a in self.options.get("args") or []]
        done = run_on([*cmd, "check", "--output-format", "json", "--no-cache", "--exit-zero", *args], files, scope.repo)
        texts: dict[str, list[str]] = {}
        out: list[Finding] = []
        for it in (it for r in done for it in parsed(r)):
            code = it.get("code") or "ruff"
            sev = Severity.HIGH if code.startswith(("E9", "F63", "F7", "F82")) else \
                Severity.MEDIUM if code.startswith(("F", "B", "S")) else Severity.LOW
            loc, end = it.get("location", {}), it.get("end_location", {})
            f = Finding("ruff", code, "security" if code.startswith("S") else "lint", sev, it.get("message", ""),
                        _rel(it.get("filename", ""), scope), loc.get("row", 0), end.get("row", loc.get("row", 0)))
            if f.file and f.file not in texts:
                texts[f.file] = scope.repo.joinpath(f.file).read_text(encoding="utf-8", errors="replace").splitlines()
            lines = texts.get(f.file, [])
            f.compute_fingerprint(lines[f.line_start - 1] if 0 < f.line_start <= len(lines) else "")
            out.append(f)
        return out


class Bandit(Analyzer):
    name = "bandit"
    languages = {"python"}
    tool = "bandit"
    install_hint = "pip install bandit"
    _SEV = {"LOW": Severity.LOW, "MEDIUM": Severity.MEDIUM, "HIGH": Severity.HIGH}
    _CONF = {"LOW": 0.4, "MEDIUM": 0.7, "HIGH": 0.95}

    def run(self, cmd, scope):
        files = [f for f in scope.files if f.endswith(".py")]
        if not files:
            return []
        done = run_on([*cmd, "-f", "json", "-q", *[str(a) for a in self.options.get("args") or []]], files, scope.repo)
        out: list[Finding] = []
        for it in (it for r in done for it in parsed(r).get("results", [])):
            if it["test_id"] == "B101" and is_test(_rel(it["filename"], scope)):      # in un test `assert` è il modo giusto di verificare
                continue
            f = Finding("bandit", it["test_id"], "security", self._SEV.get(it["issue_severity"], Severity.LOW),
                        it["issue_text"], _rel(it["filename"], scope), it["line_number"], it["line_number"],
                        confidence=self._CONF.get(it["issue_confidence"], 0.5), evidence=it.get("code", "").strip())
            f.compute_fingerprint(it.get("code", "").splitlines()[0] if it.get("code") else "")
            out.append(f)
        return out
