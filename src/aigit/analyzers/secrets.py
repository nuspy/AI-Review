"""Segreti nel codice: Gitleaks (se presente), mai salvando il valore del segreto."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ..models import Finding, Severity
from .base import Analyzer, run


class Gitleaks(Analyzer):
    name = "gitleaks"
    tool = "gitleaks"
    install_hint = "winget install gitleaks.gitleaks (oppure scoop install gitleaks)"

    def run(self, cmd, scope):
        if not scope.files:
            return []
        out: list[Finding] = []
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "r.json"
            run([*cmd, "detect", "--no-git", "--no-banner", "--redact", "-s", str(scope.repo),
                 "--report-format", "json", "--report-path", str(report), "--exit-code", "0"], scope.repo)
            items = json.loads(report.read_text(encoding="utf-8") or "[]") if report.exists() else []
        wanted = set(scope.files)
        for it in items:
            rel = Path(it.get("File", "")).as_posix()
            try:
                rel = Path(it["File"]).resolve().relative_to(scope.repo.resolve()).as_posix()
            except (ValueError, KeyError):
                pass
            if rel not in wanted:
                continue
            f = Finding("gitleaks", it.get("RuleID", "secret"), "secrets", Severity.CRITICAL,
                        it.get("Description", "possibile segreto nel codice"), rel,
                        it.get("StartLine", 0), it.get("EndLine", 0))
            f.compute_fingerprint(it.get("Fingerprint", ""))
            out.append(f)
        return out
