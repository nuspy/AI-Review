"""Analizzatore Java: PMD (analizza i sorgenti, senza compilare: va bene anche per Spring/Maven senza dipendenze risolte).

Formato letto: `pmd check -f json` (PMD 7). Il formato e' quello documentato da PMD; qui e' provato su un'uscita di esempio,
non ancora con PMD vero (non installato su questo PC).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ..models import Finding, Severity
from .base import Analyzer, run
from .projects import only_scope, rel

_PRIORITY = {1: Severity.HIGH, 2: Severity.HIGH, 3: Severity.MEDIUM, 4: Severity.LOW, 5: Severity.INFO}


def parse_pmd(stdout: str, repo) -> list[Finding]:
    """`pmd check -f json`: {"files": [{filename, violations: [{beginline, endline, description, rule, ruleset, priority}]}]}."""
    try:
        data = json.loads(stdout[stdout.index("{"):])
    except ValueError:
        return []
    out: list[Finding] = []
    for fr in data.get("files", []):
        f = rel(fr.get("filename", ""), repo, repo)
        if not f:
            continue
        for v in fr.get("violations", []):
            ruleset = str(v.get("ruleset", ""))
            cat = "security" if "security" in ruleset.lower() else "bug" if "error prone" in ruleset.lower() else "lint"
            out.append(Finding("pmd", str(v.get("rule", "pmd")), cat, _PRIORITY.get(int(v.get("priority", 4)), Severity.LOW),
                               str(v.get("description", "")), f, int(v.get("beginline", 0)), int(v.get("endline", v.get("beginline", 0)))))
    return out


class Pmd(Analyzer):
    name = "pmd"
    languages = {"java"}
    tool = "pmd"
    install_hint = "scarica PMD (https://pmd.github.io) e mettilo nel PATH, oppure indica analyzers.pmd.path"

    def run(self, cmd, scope):
        files = [f for f in scope.files if f.endswith(".java")]
        if not files:
            return []
        with tempfile.TemporaryDirectory() as tmp:
            lst = Path(tmp) / "files.txt"
            lst.write_text("\n".join(str((scope.repo / f).resolve()) for f in files), encoding="utf-8")
            # codice di uscita 4 = trovate violazioni: non e' un errore
            r = run([*cmd, "check", "--file-list", str(lst), "-R", self.options.get("ruleset", "rulesets/java/quickstart.xml"),
                     "-f", "json", "--no-cache", "--no-progress"], scope.repo, timeout=int(self.options.get("timeout_s", 600)))
        if r.returncode not in (0, 4) and not r.stdout.strip():
            raise RuntimeError((r.stderr.strip().splitlines() or ["PMD ha fallito"])[0][:200])
        return only_scope(parse_pmd(r.stdout, scope.repo), scope)
