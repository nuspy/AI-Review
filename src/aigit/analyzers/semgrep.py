"""Analizzatore Semgrep (tutti i linguaggi, regole di sicurezza). Spento di default: scarica le regole dal registro.

Non gira su Windows (Semgrep non lo supporta ufficialmente): li' si salta con l'avviso di strumento assente.
Formato letto: `semgrep --json`; provato su un'uscita di esempio, non con Semgrep vero.
"""
from __future__ import annotations

import json

from ..models import Finding, Severity
from .base import Analyzer, run
from .projects import only_scope

_SEV = {"ERROR": Severity.HIGH, "WARNING": Severity.MEDIUM, "INFO": Severity.LOW}
_CONF = {"HIGH": 0.9, "MEDIUM": 0.65, "LOW": 0.4}


def parse_semgrep(stdout: str) -> list[Finding]:
    """{"results": [{check_id, path, start:{line}, end:{line}, extra:{message, severity, lines, metadata:{category, confidence}}}]}."""
    try:
        data = json.loads(stdout[stdout.index("{"):])
    except ValueError:
        return []
    out: list[Finding] = []
    for it in data.get("results", []):
        ex, meta = it.get("extra") or {}, (it.get("extra") or {}).get("metadata") or {}
        sec = str(meta.get("category", "")).lower() == "security" or "security" in str(it.get("check_id", "")).lower()
        out.append(Finding("semgrep", str(it.get("check_id", "semgrep")).split(".")[-1], "security" if sec else "lint",
                           _SEV.get(str(ex.get("severity")).upper(), Severity.LOW), str(ex.get("message", "")).strip(),
                           str(it.get("path", "")).replace("\\", "/"), int((it.get("start") or {}).get("line", 0)),
                           int((it.get("end") or {}).get("line", 0)), confidence=_CONF.get(str(meta.get("confidence")).upper(), 0.6),
                           evidence=str(ex.get("lines", "")).strip()[:300]))
    return out


class Semgrep(Analyzer):
    name = "semgrep"
    tool = "semgrep"
    install_hint = "pip install semgrep (Linux o macOS)"

    def run(self, cmd, scope):
        if not scope.files:
            return []
        r = run([*cmd, "--json", "--quiet", "--metrics=off", "--config", str(self.options.get("config", "p/default")),
                 *scope.files], scope.repo, timeout=int(self.options.get("timeout_s", 600)))
        if r.returncode not in (0, 1) and not r.stdout.strip():
            raise RuntimeError((r.stderr.strip().splitlines() or ["Semgrep ha fallito"])[0][:200])
        return only_scope(parse_semgrep(r.stdout), scope)
