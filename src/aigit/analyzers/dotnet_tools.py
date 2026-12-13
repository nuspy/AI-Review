"""Analizzatore C#: `dotnet build` con gli analizzatori di .NET (CAxxxx) e gli avvisi del compilatore (CSxxxx)."""
from __future__ import annotations

import re

from ..models import Finding, Severity
from .base import Analyzer, run
from .projects import only_scope, rel, roots

_MSB = re.compile(r"^(?P<file>.+?)\((?P<l>\d+)(?:,(?P<c>\d+))?(?:,\d+,\d+)?\): (?P<lvl>warning|error) (?P<code>[A-Za-z]+\d+): (?P<msg>.*?)(?: \[[^\]]+\.\w*proj\])?$")
# regole CA di sicurezza (iniezioni, crittografia, deserializzazione, XML, ...)
_SECURITY = re.compile(r"^CA(2100|2109|2119|2153|23\d\d|3\d\d\d|5\d\d\d)$")
_CS_MEDIUM = {"CS8602", "CS8600", "CS8603", "CS8604", "CS8618", "CS0162", "CS0169", "CS0649", "CS0472", "CS1998"}


def parse_msbuild(text: str, base, repo) -> list[Finding]:
    """Le righe `File.cs(12,5): warning CS0168: testo [progetto.csproj]` (compaiono due volte: si tolgono i doppioni dopo)."""
    out: list[Finding] = []
    for line in text.splitlines():
        m = _MSB.match(line.strip())
        if not m:
            continue
        f = rel(m["file"], base, repo)
        if not f:
            continue
        code, lvl = m["code"], m["lvl"]
        if lvl == "error":
            sev, cat = Severity.HIGH, "bug"
        elif _SECURITY.match(code):
            sev, cat = (Severity.HIGH if code == "CA2100" or code.startswith(("CA23", "CA3", "CA5")) else Severity.MEDIUM), "security"
        elif code in _CS_MEDIUM:
            sev, cat = Severity.MEDIUM, "bug"
        else:
            sev, cat = Severity.LOW, "lint"
        msg = re.sub(r" \(https?://[^)]*\)$", "", m["msg"])
        out.append(Finding("dotnet", code, cat, sev, msg, f, int(m["l"]), int(m["l"])))
    return out


class Dotnet(Analyzer):
    name = "dotnet"
    languages = {"csharp"}
    tool = "dotnet"
    install_hint = "installa il .NET SDK: https://dotnet.microsoft.com/download"

    def run(self, cmd, scope):
        out: list[Finding] = []
        for base in roots(scope, (".cs",), ("*.csproj",)):
            for proj in sorted(base.glob("*.csproj")):
                # --no-incremental: senza, una seconda build non riemette gli avvisi e il risultato sarebbe vuoto
                r = run([*cmd, "build", str(proj), "--no-incremental", "-nologo", "-v:q", "-p:EnableNETAnalyzers=true",
                         f"-p:AnalysisMode={self.options.get('analysis_mode', 'Recommended')}", "-p:TreatWarningsAsErrors=false"],
                        base, timeout=int(self.options.get("timeout_s", 900)))
                out += parse_msbuild(r.stdout + "\n" + r.stderr, base, scope.repo)
        return only_scope(out, scope)
