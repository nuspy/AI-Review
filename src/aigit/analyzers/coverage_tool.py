"""Copertura dei test: esegue `pytest` sotto `coverage`, con una sonda nei node che i test avviano per sapere quale JavaScript gira (anche nelle pagine), e confronta con due soglie.

Spento di default perche' esegue i test del progetto (puo' essere lento). Soglie in `.aigit/config.yml`:
`min_total` (% sul totale, 0 = non controllare) e `min_changed` (% sulle righe eseguibili toccate dal push).
Un test che fallisce e' un finding a se'. Il file `.coverage` va in una cartella temporanea, mai nel progetto.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from .. import coverage_gaps, gitutil, web_coverage
from ..models import Finding, Severity
from .base import Analyzer

_OMIT = "*/tests/*,*/test_*.py,*/*_test.py,*/conftest.py,*/.venv/*,*/venv/*,*/node_modules/*,*/site-packages/*"


def _ranges(lines: list[int]) -> str:
    out, start, prev = [], None, None
    for n in sorted(lines):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = n
    if start is not None:
        out.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ", ".join(out)


def evaluate(data: dict, scope, min_total: float, min_changed: float) -> list[Finding]:
    """Dal JSON di `coverage json` ai finding. Funzione pura: provata senza eseguire nulla."""
    out: list[Finding] = []
    total = float((data.get("totals") or {}).get("percent_covered", 100.0))
    if min_total and total < min_total:
        f = Finding("coverage", "total-low", "tests", Severity.MEDIUM,
                    f"copertura dei test {total:.1f}% sotto la soglia del {min_total:g}%", "", 0, 0,
                    extra={"project_level": True, "percent": round(total, 1)})
        out.append(f)
    if min_changed and scope.lines is not None:
        files = {k.replace("\\", "/"): v for k, v in (data.get("files") or {}).items()}
        per_file, executable, missing_all = [], 0, 0
        for rel, changed in sorted(scope.lines.items()):
            fd = files.get(rel)
            if not fd:
                continue
            execd, miss = set(fd.get("executed_lines", [])), set(fd.get("missing_lines", []))
            touched = (execd | miss) & set(changed)
            missing = miss & set(changed)
            executable += len(touched)
            missing_all += len(missing)
            if missing:
                per_file.append((rel, sorted(missing), len(touched)))
        pct = 100.0 if not executable else 100.0 * (1 - missing_all / executable)
        if executable and pct < min_changed:
            for rel, missing, n in per_file:
                out.append(Finding("coverage", "uncovered-changed-lines", "tests", Severity.MEDIUM,
                                   f"{len(missing)} righe nuove o modificate non sono eseguite da nessun test (riga {_ranges(missing)}); "
                                   f"sul push la copertura e' {pct:.1f}% contro la soglia del {min_changed:g}%",
                                   rel, missing[0], missing[-1], extra={"uncovered": missing, "percent_changed": round(pct, 1)}))
    return out


def uncovered_lines(data: dict) -> dict[str, set[int]]:
    return {k.replace("\\", "/"): set(v.get("missing_lines") or []) for k, v in (data.get("files") or {}).items() if v.get("missing_lines")}


def _rules(repo: Path, tmp: Path, exclude: list[str]) -> list[str]:
    """Le opzioni di `coverage run`: quelle del progetto se le ha, altrimenti tutti i suoi file Python, anche quelli che nessun test importa."""
    own = [f for f in (".coveragerc", "setup.cfg", "tox.ini", "pyproject.toml") if (repo / f).is_file() and
           re.search(r"^\[(tool\.)?(coverage:|coverage\.)?(run|report)\]", (repo / f).read_text(encoding="utf-8", errors="replace"), re.M)]
    if own:
        return [f"--rcfile={own[0]}", f"--omit={_OMIT}"]
    rc = tmp / "coveragerc"
    omit = [*_OMIT.split(","), *(f"*/{x}/*" for x in exclude)]
    rc.write_text("[run]\nsource = .\nomit =\n    " + "\n    ".join(omit) + "\n[report]\ninclude_namespace_packages = true\n", encoding="utf-8")
    return [f"--rcfile={rc}"]


def add_pages(data: dict, folder: Path, repo: Path, exclude: list[str]) -> None:
    """Il JavaScript eseguito dai test, accanto ai file Python; se nessun test ne esegue, non si dice nulla."""
    if any(folder.glob("*.json")):
        files = [f for f in gitutil.tracked_files(repo) if not set(Path(f).parts) & {*exclude, "node_modules", "vendor"}]
        pages = web_coverage.read(folder, repo, files)
        data.setdefault("files", {}).update(pages if any(v["executed_lines"] for v in pages.values()) else {})


class Coverage(Analyzer):
    name = "coverage"
    languages = {"python"}
    tool = "coverage"
    install_hint = "pip install coverage pytest"

    def run(self, cmd, scope):
        min_total, min_changed = float(self.options.get("min_total", 0) or 0), float(self.options.get("min_changed", 0) or 0)
        ready = str(self.options.get("report") or "")
        if ready:
            data = json.loads((scope.repo / ready).read_text(encoding="utf-8"))
            coverage_gaps.save(scope.repo, data)
            scope.uncovered = uncovered_lines(data)
            return evaluate(data, scope, min_total, min_changed)
        timeout = int(self.options.get("timeout_s", 1200))
        out: list[Finding] = []
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            env = {**os.environ, "COVERAGE_FILE": str(Path(tmp) / ".coverage"), **web_coverage.environment(web, dict(os.environ))}
            r = subprocess.run([*cmd, "run", *_rules(scope.repo, Path(tmp), self.options.get("exclude", [])), "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                *self.options.get("pytest_args", [])], cwd=scope.repo, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout)
            if r.returncode not in (0, 5):                      # 5 = nessun test raccolto
                tail = [l for l in (r.stdout + r.stderr).strip().splitlines() if l.strip()][-1:] or ["pytest ha fallito"]
                out.append(Finding("coverage", "tests-failed", "tests", Severity.HIGH, f"i test falliscono: {tail[0][:200]}", "", 0, 0,
                                   extra={"project_level": True}))
            report = Path(tmp) / "cov.json"
            subprocess.run([*cmd, "json", *_rules(scope.repo, Path(tmp), self.options.get("exclude", []))[:1], "-o", str(report), "-q"], cwd=scope.repo, env=env, capture_output=True, timeout=120)
            if not report.exists():
                return out
            data = json.loads(report.read_text(encoding="utf-8"))
            add_pages(data, web, scope.repo, self.options.get("exclude", []))
            coverage_gaps.save(scope.repo, data)
            scope.uncovered = uncovered_lines(data)
            out += evaluate(data, scope, min_total, min_changed)
        return out
