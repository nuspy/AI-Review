"""Analizzatori Go: `go vet` (incluso in Go), staticcheck e gosec (se installati). Lavorano per modulo (cartella con go.mod)."""
from __future__ import annotations

import json
import re

from ..models import Finding, Severity
from .base import Analyzer, run
from .projects import only_scope, rel, roots

_VET_MEDIUM = {"printf", "copylocks", "lostcancel", "nilfunc", "atomic", "bools", "loopclosure", "stdmethods", "unsafeptr",
               "unmarshal", "sigchanyzer", "tests", "errorsas", "httpresponse", "ifaceassert", "stringintconv", "directive",
               "asmdecl", "assign", "buildtag", "cgocall", "shift", "unreachable", "unusedresult"}
_POSN = re.compile(r"^(.*):(\d+):(\d+)$")
_BUILD_ERR = re.compile(r"^(?:vet(?:\.exe)?: )?(?!#)(.+?\.go):(\d+):(\d+): (.+)$")


def parse_vet(stdout: str, stderr: str, base, repo) -> list[Finding]:
    """`go vet -json`: oggetti JSON (anche piu' di uno) {pacchetto: {analizzatore: [{posn, message}]}}; gli errori di
    compilazione arrivano su stderr come `file:riga:col: testo`."""
    out: list[Finding] = []
    dec, i = json.JSONDecoder(), 0
    while True:
        j = stdout.find("{", i)
        if j < 0:
            break
        try:
            obj, i = dec.raw_decode(stdout, j)
        except ValueError:
            break
        for analyzers in obj.values():
            for name, diags in (analyzers or {}).items():
                if not isinstance(diags, list):
                    continue
                for d in diags:
                    m = _POSN.match(d.get("posn", ""))
                    f = rel(m.group(1), base, repo) if m else None
                    if not f:
                        continue
                    end = _POSN.match(d.get("end", ""))
                    out.append(Finding("govet", f"vet:{name}", "bug" if name in _VET_MEDIUM else "lint",
                                       Severity.MEDIUM if name in _VET_MEDIUM else Severity.LOW,
                                       d.get("message", ""), f, int(m.group(2)), int(end.group(2)) if end else int(m.group(2))))
    for line in stderr.splitlines():
        m = _BUILD_ERR.match(line.strip())
        if m and (f := rel(m.group(1), base, repo)):
            out.append(Finding("govet", "build-error", "bug", Severity.HIGH, f"errore di compilazione: {m.group(4)}", f,
                               int(m.group(2)), int(m.group(2))))
    return out


class GoVet(Analyzer):
    name = "govet"
    languages = {"go"}
    tool = "go"
    install_hint = "installa Go: https://go.dev/dl/"

    def run(self, cmd, scope):
        out: list[Finding] = []
        for base in roots(scope, (".go",), ("go.mod",)):
            r = run([*cmd, "vet", "-json", "./..."], base, timeout=int(self.options.get("timeout_s", 600)))
            out += parse_vet(r.stdout, r.stderr, base, scope.repo)
        return only_scope(out, scope)


def parse_staticcheck(stdout: str, base, repo) -> list[Finding]:
    """`staticcheck -f json`: una riga JSON per problema."""
    out: list[Finding] = []
    for line in stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        loc = d.get("location") or {}
        f = rel(loc.get("file", ""), base, repo)
        if not f:
            continue
        code = str(d.get("code", "staticcheck"))
        sev = Severity.MEDIUM if code.startswith("SA") and d.get("severity") != "ignored" else Severity.LOW
        out.append(Finding("staticcheck", code, "bug" if code.startswith("SA") else "lint", sev, d.get("message", ""), f,
                           int(loc.get("line", 0)), int((d.get("end") or {}).get("line", loc.get("line", 0)))))
    return out


class Staticcheck(Analyzer):
    name = "staticcheck"
    languages = {"go"}
    tool = "staticcheck"
    install_hint = "go install honnef.co/go/tools/cmd/staticcheck@latest"

    def run(self, cmd, scope):
        out: list[Finding] = []
        for base in roots(scope, (".go",), ("go.mod",)):
            r = run([*cmd, "-f", "json", "./..."], base, timeout=int(self.options.get("timeout_s", 600)))
            out += parse_staticcheck(r.stdout, base, scope.repo)
        return only_scope(out, scope)


_G_SEV = {"HIGH": Severity.HIGH, "MEDIUM": Severity.MEDIUM, "LOW": Severity.LOW}
_G_CONF = {"HIGH": 0.95, "MEDIUM": 0.7, "LOW": 0.4}


def parse_gosec(stdout: str, base, repo) -> list[Finding]:
    """`gosec -fmt json`: {"Issues": [{severity, confidence, cwe:{id}, rule_id, details, file, code, line}]}; `line` puo' essere «10-12»."""
    try:
        data = json.loads(stdout[stdout.index("{"):])
    except ValueError:
        return []
    out: list[Finding] = []
    for it in data.get("Issues") or []:
        f = rel(it.get("file", ""), base, repo)
        if not f:
            continue
        a, _, b = str(it.get("line", "0")).partition("-")
        cwe = (it.get("cwe") or {}).get("id")
        fd = Finding("gosec", it.get("rule_id", "gosec"), "security", _G_SEV.get(str(it.get("severity")).upper(), Severity.LOW),
                     it.get("details", "") + (f" (CWE-{cwe})" if cwe else ""), f, int(a or 0), int(b or a or 0),
                     confidence=_G_CONF.get(str(it.get("confidence")).upper(), 0.5), evidence=str(it.get("code", "")).strip()[:300])
        out.append(fd)
    return out


class Gosec(Analyzer):
    name = "gosec"
    languages = {"go"}
    tool = "gosec"
    install_hint = "go install github.com/securego/gosec/v2/cmd/gosec@latest"

    def run(self, cmd, scope):
        out: list[Finding] = []
        for base in roots(scope, (".go",), ("go.mod",)):
            r = run([*cmd, "-fmt=json", "-quiet", "-no-fail", "./..."], base, timeout=int(self.options.get("timeout_s", 600)))
            out += parse_gosec(r.stdout, base, scope.repo)
        return only_scope(out, scope)
