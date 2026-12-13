"""Analizzatore JavaScript/TypeScript: ESLint del PROGETTO (installato in node_modules, con la sua configurazione).

Non scarica nulla (niente `npx` che scarica codice dalla rete dentro un hook) e non impone regole proprie: se il progetto non ha
ESLint o una configurazione, l'analizzatore dice perche' e si salta.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from ..models import Finding, Severity
from .base import Analyzer, Skipped, run
from .projects import only_scope, rel, roots

EXTS = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
_CONFIGS = ("eslint.config.js", "eslint.config.mjs", "eslint.config.cjs", "eslint.config.ts", "eslint.config.mts",
            "eslint.config.cts", ".eslintrc", ".eslintrc.js", ".eslintrc.cjs", ".eslintrc.json", ".eslintrc.yml", ".eslintrc.yaml")
_RISKY = {"no-eval", "no-implied-eval", "no-new-func", "no-script-url", "react/no-danger", "react/no-danger-with-children"}
_RISKY_PREFIX = ("security/", "no-unsanitized/", "security-node/", "@microsoft/sdl/")


def _up(base: Path, repo: Path):
    d = base.resolve()
    top = repo.resolve()
    while True:
        yield d
        if d == top or top not in d.parents:
            return
        d = d.parent


def _local_bin(base: Path, repo: Path) -> str | None:
    names = ("eslint.cmd", "eslint") if os.name == "nt" else ("eslint",)
    for d in _up(base, repo):
        for n in names:
            p = d / "node_modules" / ".bin" / n
            if p.exists():
                return str(p)
    return shutil.which("eslint")


def _has_config(base: Path, repo: Path) -> bool:
    for d in _up(base, repo):
        if any((d / c).exists() for c in _CONFIGS):
            return True
        pkg = d / "package.json"
        if pkg.exists() and '"eslintConfig"' in pkg.read_text(encoding="utf-8", errors="ignore"):
            return True
    return False


def parse_eslint(stdout: str, base, repo) -> list[Finding]:
    """`eslint -f json`: [{filePath, messages: [{ruleId, severity 1|2, message, line, endLine, fatal}]}]."""
    try:
        data = json.loads(stdout[stdout.index("["):])
    except ValueError:
        return []
    out: list[Finding] = []
    for fr in data:
        f = rel(fr.get("filePath", ""), base, repo)
        if not f:
            continue
        for m in fr.get("messages", []):
            rule = m.get("ruleId")
            if rule is None and not m.get("fatal"):
                continue                                   # «File ignored because of a matching ignore pattern» e simili
            if m.get("fatal"):
                sev, cat, rule = Severity.MEDIUM, "bug", rule or "parse-error"
            elif rule in _RISKY or str(rule).startswith(_RISKY_PREFIX):
                sev, cat = Severity.HIGH, "security"
            else:
                sev, cat = (Severity.MEDIUM if m.get("severity") == 2 else Severity.LOW), "lint"
            ln = int(m.get("line") or 0)
            out.append(Finding("eslint", str(rule), cat, sev, m.get("message", ""), f, ln, int(m.get("endLine") or ln)))
    return out


class Eslint(Analyzer):
    name = "eslint"
    languages = {"javascript", "typescript"}
    tool = "eslint"
    install_hint = "npm install --save-dev eslint (e una configurazione ESLint nel progetto)"

    def locate(self, scope):
        return ["eslint"]                                   # il vero eseguibile si cerca per progetto, in run()

    def run(self, cmd, scope):
        out: list[Finding] = []
        why: list[str] = []
        ran = False
        for base, files in roots(scope, EXTS, ("package.json",)).items():
            exe = _local_bin(base, scope.repo)
            if not exe:
                why.append(f"{base.name}: ESLint non installato (npm install)")
                continue
            if not _has_config(base, scope.repo):
                why.append(f"{base.name}: nessuna configurazione ESLint")
                continue
            ran = True
            rels = [os.path.relpath(scope.repo / f, base) for f in files]
            r = run([exe, "-f", "json", "--", *rels], base, timeout=int(self.options.get("timeout_s", 300)))
            if r.returncode not in (0, 1) and not r.stdout.strip():
                raise RuntimeError((r.stderr.strip().splitlines() or ["ESLint ha fallito"])[0][:200])
            out += parse_eslint(r.stdout, base, scope.repo)
        if not ran:
            raise Skipped("; ".join(why) or "nessun progetto npm con file JavaScript/TypeScript")
        return only_scope(out, scope)
