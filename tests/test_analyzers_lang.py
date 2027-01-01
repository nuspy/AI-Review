"""Analizzatori per Go, Rust, C#, JS/TS, Java e Semgrep: parser su uscite VERE registrate, esecuzione reale dove lo strumento c'e'."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from aigit import analyzers as az
from aigit import gate
from aigit.analyzers import base, dotnet_tools, go_tools, java_tools, js_tools, projects, rust_tools
from aigit.analyzers import semgrep as semgrep_mod
from aigit.config import DEFAULTS
from aigit.models import Finding, Severity
from aigit.scope import Scope

FX = Path(__file__).parent / "fixtures"


def fx(name: str, root: Path) -> str:
    """Uscita registrata da uno strumento vero; @ROOT@ e' la cartella del progetto su cui girava."""
    text = (FX / name).read_text(encoding="utf-8")
    text = re.sub(r"@ROOT@(\\\\|\\)", "@ROOT@/", text)                 # separatore Windows -> «/»
    return text.replace("@ROOT@", root.as_posix())


def scope_of(root: Path, files: list[str]) -> Scope:
    return Scope("all", root, "t", files, None, "", "all")


def key(fs: list[Finding]):
    return sorted((f.rule_id, f.file, f.line_start, f.severity.label) for f in fs)


# ---------------------------------------------------------------------------- parser su uscite vere
def test_go_vet_real_output(tmp_path):
    out = go_tools.parse_vet(fx("govet.json", tmp_path), "", tmp_path, tmp_path)
    assert key(out) == [("vet:printf", "main.go", 9, "medium")]
    assert "wrong type string" in out[0].message and out[0].source == "govet"


def test_go_vet_build_errors_come_from_stderr_and_noise_is_skipped(tmp_path):
    err = "# example.com/demo\nmain.go:5:2: undefined: nope\nvet: something odd\n"
    out = go_tools.parse_vet("not json at all", err, tmp_path, tmp_path)
    assert key(out) == [("build-error", "main.go", 5, "high")]
    two = '{"a":{"printf":[{"posn":"%s/x.go:1:1","message":"m1"}]}}\n{"b":{"copylocks":[{"posn":"%s/y.go:2:3","message":"m2"}]}}' % (
        tmp_path.as_posix(), tmp_path.as_posix())
    assert {f.file for f in go_tools.parse_vet(two, "", tmp_path, tmp_path)} == {"x.go", "y.go"}          # piu' oggetti di fila


def test_clippy_real_output(tmp_path):
    out = rust_tools.parse_clippy(fx("clippy.jsonl", tmp_path), tmp_path, tmp_path)
    assert key(out) == [("clippy::needless_range_loop", "src/main.rs", 3, "low"), ("clippy::ptr_arg", "src/main.rs", 1, "low"),
                        ("unused_variables", "src/main.rs", 10, "low")]


def test_clippy_errors_are_high_and_correctness_lints_are_medium(tmp_path):
    def msg(level, code, line):
        return json.dumps({"reason": "compiler-message", "message": {
            "level": level, "message": "m", "code": {"code": code} if code else None, "rendered": "r",
            "spans": [{"is_primary": True, "file_name": "src/lib.rs", "line_start": line, "line_end": line}]}})
    text = "\n".join([msg("error", None, 1), msg("warning", "clippy::eq_op", 2), msg("note", "x", 3), '{"reason":"build-finished"}', "garbage"])
    assert key(rust_tools.parse_clippy(text, tmp_path, tmp_path)) == [("clippy::eq_op", "src/lib.rs", 2, "medium"),
                                                                      ("rustc-error", "src/lib.rs", 1, "high")]


def test_msbuild_real_output_has_no_duplicates_after_only_scope(tmp_path):
    raw = dotnet_tools.parse_msbuild(fx("msbuild.txt", tmp_path), tmp_path, tmp_path)
    assert len(raw) == 6                                                              # l'uscita riporta ogni avviso due volte
    out = projects.only_scope(raw, scope_of(tmp_path, ["Program.cs"]))
    assert key(out) == [("CA1852", "Program.cs", 4, "low"), ("CS0219", "Program.cs", 8, "low"), ("CS8602", "Program.cs", 12, "medium")]


def test_msbuild_security_rules_and_errors(tmp_path):
    text = textwrap.dedent(f"""\
        {tmp_path.as_posix()}/A.cs(3,9): warning CA2100: Review SQL queries for security vulnerabilities (https://x) [{tmp_path.as_posix()}/a.csproj]
        {tmp_path.as_posix()}/A.cs(4,1): warning CA3075: Insecure DTD processing [{tmp_path.as_posix()}/a.csproj]
        {tmp_path.as_posix()}/A.cs(5,1): error CS1002: ; expected [{tmp_path.as_posix()}/a.csproj]
        {tmp_path.as_posix()}/A.cs(6,1): warning CA1822: Mark members as static [{tmp_path.as_posix()}/a.csproj]
        """)
    got = {f.rule_id: (f.severity.label, f.category) for f in dotnet_tools.parse_msbuild(text, tmp_path, tmp_path)}
    assert got == {"CA2100": ("high", "security"), "CA3075": ("high", "security"), "CS1002": ("high", "bug"), "CA1822": ("low", "lint")}
    assert "(https" not in dotnet_tools.parse_msbuild(text, tmp_path, tmp_path)[0].message                    # il link della documentazione si toglie


def test_eslint_real_output(tmp_path):
    out = js_tools.parse_eslint(fx("eslint.json", tmp_path), tmp_path, tmp_path)
    got = {(f.rule_id, f.line_start): (f.severity.label, f.category) for f in out if f.file == "app.js"}
    assert got[("no-eval", 3)] == ("high", "security") and got[("eqeqeq", 3)] == ("medium", "lint") and got[("no-undef", 4)] == ("medium", "lint")


def test_eslint_fatal_and_ignored_messages(tmp_path):
    data = [{"filePath": str(tmp_path / "a.js"), "messages": [
        {"ruleId": None, "fatal": True, "severity": 2, "message": "Parsing error: x", "line": 2},
        {"ruleId": None, "severity": 1, "message": "File ignored because of a matching ignore pattern."},
        {"ruleId": "security/detect-eval-with-expression", "severity": 1, "message": "eval", "line": 4}]}]
    out = js_tools.parse_eslint(json.dumps(data), tmp_path, tmp_path)
    assert key(out) == [("parse-error", "a.js", 2, "medium"), ("security/detect-eval-with-expression", "a.js", 4, "high")]


# ---------------------------------------------------------------------------- formati documentati (strumenti non installati qui)
def test_staticcheck_gosec_pmd_semgrep_documented_formats(tmp_path):
    p = tmp_path.as_posix()
    sc = ('{"code":"SA4006","severity":"error","location":{"file":"%s/a.go","line":7,"column":2},"end":{"file":"%s/a.go","line":7,"column":9},"message":"never used"}\n'
          '{"code":"S1000","severity":"error","location":{"file":"%s/a.go","line":9,"column":1},"end":{},"message":"use plain channel send"}\n') % (p, p, p)
    assert key(go_tools.parse_staticcheck(sc, tmp_path, tmp_path)) == [("S1000", "a.go", 9, "low"), ("SA4006", "a.go", 7, "medium")]
    gs = json.dumps({"Issues": [{"severity": "HIGH", "confidence": "MEDIUM", "cwe": {"id": "78"}, "rule_id": "G204",
                                 "details": "Subprocess launched with variable", "file": f"{p}/m.go", "code": "exec.Command(x)", "line": "10-12"}],
                     "Golang errors": {}})
    g = go_tools.parse_gosec("log line\n" + gs, tmp_path, tmp_path)[0]
    assert (g.rule_id, g.severity, g.line_start, g.line_end, g.confidence, g.category) == ("G204", Severity.HIGH, 10, 12, 0.7, "security")
    assert "CWE-78" in g.message
    pmd = json.dumps({"files": [{"filename": f"{p}/src/A.java", "violations": [
        {"beginline": 3, "endline": 4, "description": "Avoid empty catch blocks", "rule": "EmptyCatchBlock", "ruleset": "Error Prone", "priority": 3},
        {"beginline": 8, "endline": 8, "description": "Use a secure random", "rule": "InsecureCryptoIv", "ruleset": "Security", "priority": 1}]}]})
    assert key(java_tools.parse_pmd(pmd, tmp_path)) == [("EmptyCatchBlock", "src/A.java", 3, "medium"), ("InsecureCryptoIv", "src/A.java", 8, "high")]
    assert {f.rule_id: f.category for f in java_tools.parse_pmd(pmd, tmp_path)} == {"EmptyCatchBlock": "bug", "InsecureCryptoIv": "security"}
    sg = json.dumps({"results": [{"check_id": "python.lang.security.audit.eval-detected.eval-detected", "path": "src\\a.py",
                                  "start": {"line": 5}, "end": {"line": 5}, "extra": {"message": "eval is dangerous", "severity": "ERROR",
                                  "lines": "eval(x)", "metadata": {"category": "security", "confidence": "HIGH"}}}]})
    s = semgrep_mod.parse_semgrep(sg)[0]
    assert (s.rule_id, s.file, s.severity, s.confidence, s.category) == ("eval-detected", "src/a.py", Severity.HIGH, 0.9, "security")
    for bad in ("", "nope", "{}"):
        assert go_tools.parse_gosec(bad, tmp_path, tmp_path) == [] and java_tools.parse_pmd(bad, tmp_path) == []
        assert semgrep_mod.parse_semgrep(bad) == [] and js_tools.parse_eslint(bad, tmp_path, tmp_path) == []


# ---------------------------------------------------------------------------- scelta degli analizzatori, strumenti e gate
def test_select_picks_analyzers_by_language_and_defaults_exist(tmp_path):
    cfg = {"analyzers": {k: dict(v) for k, v in DEFAULTS["analyzers"].items()}}
    names = lambda files: {a.name for a in az.select(cfg, scope_of(tmp_path, files))}                      # noqa: E731
    (tmp_path / "x.go").write_text("package x\n")
    assert names(["x.go"]) >= {"govet", "staticcheck", "gosec", "gitleaks"} and not names(["x.go"]) & {"ruff", "clippy", "eslint"}
    assert {"clippy"} <= names(["a.rs"]) and {"dotnet"} <= names(["a.cs"]) and {"eslint"} <= names(["a.tsx"]) and {"pmd"} <= names(["A.java"])
    cfg["analyzers"]["govet"]["enabled"] = False
    assert "govet" not in names(["x.go"])
    assert "semgrep" not in names(["a.py"])                                                                 # spento di default


def test_find_tool_looks_in_go_and_cargo_dirs_and_honours_explicit_path(tmp_path, monkeypatch):
    exe = tmp_path / ("fancytool.cmd" if os.name == "nt" else "fancytool")
    exe.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    assert base.find_tool("fancytool") is None
    monkeypatch.setattr(base, "_extra_dirs", lambda: [tmp_path])
    assert [p.lower() for p in base.find_tool("fancytool")] == [str(exe).lower()]          # su Windows PATHEXT puo' maiuscolizzare l'estensione
    a = az.go_tools.Staticcheck({"path": str(exe)})
    assert a.locate(scope_of(tmp_path, [])) == [str(exe)]


def test_gate_blocks_only_from_the_configured_severity(tmp_path):
    cfg = {"gate": {"block_from": "high", "block_preexisting": False, "llm_mode": "advisory"},
           "analyzers": DEFAULTS["analyzers"], "deps": DEFAULTS["deps"], "llm": DEFAULTS["llm"]}
    hi = Finding("eslint", "no-eval", "security", Severity.HIGH, "eval", "a.js", 3, 3)
    lo = Finding("clippy", "clippy::ptr_arg", "lint", Severity.LOW, "x", "a.rs", 1, 1)
    for f in (hi, lo):
        f.on_changed_line = True
    assert gate.is_blocking(hi, cfg) is True and gate.is_blocking(lo, cfg) is False


# ---------------------------------------------------------------------------- ESLint: ricerca del programma e della configurazione per progetto
def _fake_eslint(root: Path, payload) -> Path:
    """Un finto `node_modules/.bin/eslint` che stampa JSON e registra gli argomenti: prova la logica di aigit senza Node."""
    bindir = root / "node_modules" / ".bin"
    bindir.mkdir(parents=True)
    script = root / "fake_eslint.py"
    script.write_text(textwrap.dedent(f"""\
        import json, sys, os
        open(os.path.join(os.path.dirname(__file__), "args.txt"), "w").write(json.dumps(sys.argv[1:]))
        files = sys.argv[sys.argv.index("--") + 1:]
        print(json.dumps([{{"filePath": os.path.abspath(f), "messages": {json.dumps(payload)}}} for f in files]))
        """), encoding="utf-8")
    if os.name == "nt":
        exe = bindir / "eslint.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = bindir / "eslint"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(0o755)
    return script


def test_eslint_runs_the_project_binary_with_relative_files_and_only_scope_files(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text("{}")
    (tmp_path / "web" / "eslint.config.js").write_text("module.exports = []")
    (tmp_path / "web" / "a.js").write_text("x")
    _fake_eslint(tmp_path / "web", [{"ruleId": "no-eval", "severity": 2, "message": "eval", "line": 2}])
    r = az.js_tools.Eslint({}).analyze(scope_of(tmp_path, ["web/a.js"]))
    assert r.available and not r.error and key(r.findings) == [("no-eval", "web/a.js", 2, "high")]
    args = json.loads((tmp_path / "web" / "args.txt").read_text())
    assert args[:2] == ["-f", "json"] and args[-2:] == ["--", "a.js"]


def test_eslint_is_skipped_with_a_reason_when_not_installed_or_not_configured(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "a.js").write_text("x")
    if shutil.which("eslint"):
        pytest.skip("ESLint globale presente: il caso «non installato» non si puo' provare")
    r = az.js_tools.Eslint({}).analyze(scope_of(tmp_path, ["a.js"]))
    assert not r.available and "ESLint non installato" in r.skipped_reason
    _fake_eslint(tmp_path, [])
    r = az.js_tools.Eslint({}).analyze(scope_of(tmp_path, ["a.js"]))
    assert not r.available and "nessuna configurazione ESLint" in r.skipped_reason
    (tmp_path / "package.json").write_text('{"eslintConfig": {}}')                                           # configurazione nel package.json
    assert az.js_tools.Eslint({}).analyze(scope_of(tmp_path, ["a.js"])).available


# ---------------------------------------------------------------------------- strumenti veri (se ci sono su questa macchina)
needs_go = pytest.mark.skipif(not shutil.which("go"), reason="Go non installato")
needs_dotnet = pytest.mark.skipif(not shutil.which("dotnet"), reason=".NET SDK non installato")
needs_cargo = pytest.mark.skipif(not (shutil.which("cargo") and subprocess.run(["cargo", "clippy", "--version"], capture_output=True).returncode == 0),
                                 reason="cargo clippy non installato")


@needs_go
def test_go_vet_for_real_only_reports_files_in_scope(tmp_path):
    (tmp_path / "go.mod").write_text("module example.com/demo\n\ngo 1.21\n")
    (tmp_path / "main.go").write_text('package main\n\nimport "fmt"\n\nfunc main() {\n\tfmt.Printf("%d\\n", "x")\n}\n')
    (tmp_path / "other.go").write_text('package main\n\nimport "fmt"\n\nfunc other() {\n\tfmt.Printf("%d\\n", "y")\n}\n')
    r = az.go_tools.GoVet({}).analyze(scope_of(tmp_path, ["main.go"]))
    assert r.available and not r.error and key(r.findings) == [("vet:printf", "main.go", 6, "medium")]
    assert key(az.go_tools.GoVet({}).analyze(scope_of(tmp_path, ["other.go"])).findings) == [("vet:printf", "other.go", 6, "medium")]
    (tmp_path / "main.go").write_text("package main\nfunc main() { nope() }\n")
    broken = az.go_tools.GoVet({}).analyze(scope_of(tmp_path, ["main.go"]))
    assert any(f.rule_id == "build-error" and f.severity == Severity.HIGH for f in broken.findings)


@needs_dotnet
def test_dotnet_build_for_real(tmp_path):
    (tmp_path / "demo.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
                                          "<TargetFramework>net8.0</TargetFramework><Nullable>enable</Nullable></PropertyGroup></Project>")
    (tmp_path / "Program.cs").write_text("using System;\nclass P { static void Main() { int unused = 1; string? s = null; Console.WriteLine(s.Length); } }\n")
    sdks = subprocess.run(["dotnet", "--list-sdks"], capture_output=True, text=True).stdout
    if not sdks.strip():
        pytest.skip("nessun SDK .NET")
    r = az.dotnet_tools.Dotnet({}).analyze(scope_of(tmp_path, ["Program.cs"]))
    if r.error:
        pytest.skip(f"la build non e' riuscita su questa macchina (framework/pacchetti): {r.error}")
    assert {"CS8602", "CS0219"} <= {f.rule_id for f in r.findings}


@needs_cargo
def test_clippy_for_real(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n')
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.rs").write_text("fn total(v: &Vec<i32>) -> i32 {\n    let mut s = 0;\n    for i in 0..v.len() {\n        s += v[i];\n    }\n    s\n}\n"
                                              "fn main() {\n    let unused = 5;\n    println!(\"{}\", total(&vec![1]));\n}\n")
    r = az.rust_tools.Clippy({"timeout_s": 600}).analyze(scope_of(tmp_path, ["src/main.rs"]))
    assert r.available and not r.error
    assert {"clippy::needless_range_loop", "clippy::ptr_arg", "unused_variables"} <= {f.rule_id for f in r.findings}


# ---------------------------------------------------------------------------- copertura dei test (Python)
from aigit.analyzers import coverage_tool  # noqa: E402

COV = {"totals": {"percent_covered": 60.0}, "files": {
    "calc.py": {"executed_lines": [1, 2, 5], "missing_lines": [6, 7, 9]},
    "tests\test_calc.py": {"executed_lines": [1], "missing_lines": []}}}


def test_coverage_thresholds_total_and_changed_lines(tmp_path):
    sc = Scope("range", tmp_path, "t", ["calc.py"], {"calc.py": {5, 6, 7, 20}}, "", "range:x")
    out = coverage_tool.evaluate(COV, sc, 80, 90)
    by = {f.rule_id: f for f in out}
    assert "copertura dei test 60.0% sotto la soglia del 80%" in by["total-low"].message and by["total-low"].extra["project_level"]
    u = by["uncovered-changed-lines"]
    assert (u.file, u.line_start, u.line_end) == ("calc.py", 6, 7) and "riga 6-7" in u.message and "33.3%" in u.message   # 3 eseguibili toccate (5,6,7): 1 coperta, 2 no
    assert coverage_tool.evaluate(COV, sc, 50, 30) == []                                 # soglie rispettate
    assert coverage_tool.evaluate(COV, sc, 0, 0) == []                                   # 0 = non controllare
    assert coverage_tool.evaluate(COV, scope_of(tmp_path, ["calc.py"]), 0, 90) == []     # scope senza righe (progetto intero): niente controllo sulle righe nuove
    only_other = Scope("range", tmp_path, "t", ["calc.py"], {"calc.py": {20}}, "", "r")
    assert coverage_tool.evaluate(COV, only_other, 0, 90) == []                          # la riga 20 non e' eseguibile: niente da coprire
    assert coverage_tool._ranges([1, 2, 3, 7, 9, 10]) == "1-3, 7, 9-10"


def _cov_project(root: Path, passing: bool = True):
    (root / "tests").mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n")
    (root / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == %d\n" % (3 if passing else 4))


@pytest.mark.skipif(not (base.find_tool("coverage") and __import__("importlib").util.find_spec("pytest")), reason="coverage o pytest mancanti")
def test_coverage_for_real_flags_untested_new_lines_and_leaves_no_files(tmp_path):
    _cov_project(tmp_path)
    sc = Scope("range", tmp_path, "t", ["calc.py"], {"calc.py": {1, 2, 5, 6}}, "", "r")
    r = az.coverage_tool.Coverage({"min_total": 90, "min_changed": 100, "timeout_s": 300}).analyze(sc)
    assert r.available and not r.error, r.error
    got = {f.rule_id: f for f in r.findings}
    assert set(got) == {"total-low", "uncovered-changed-lines"} and got["total-low"].on_changed_line is True       # il totale e' del progetto: conta sempre
    assert (got["uncovered-changed-lines"].file, got["uncovered-changed-lines"].line_start) == ("calc.py", 6)
    assert not (tmp_path / ".coverage").exists()                                                               # nessun file lasciato nel progetto


@pytest.mark.skipif(not (base.find_tool("coverage") and __import__("importlib").util.find_spec("pytest")), reason="coverage o pytest mancanti")
def test_coverage_reports_failing_tests(tmp_path):
    _cov_project(tmp_path, passing=False)
    r = az.coverage_tool.Coverage({"timeout_s": 300}).analyze(scope_of(tmp_path, ["calc.py"]))
    assert [(f.rule_id, f.severity) for f in r.findings] == [("tests-failed", Severity.HIGH)]


# ---- uscite VERE registrate (staticcheck, gosec, PMD 7.30, Semgrep 1.189 su Windows): i parser restano agganciati al formato reale
import pathlib as _pl
import sys as _sys

import pytest as _pytest

REAL = _pl.Path(__file__).parent / "fixtures" / "real"


def test_semgrep_real_output_has_no_fake_evidence():
    out = semgrep_mod.parse_semgrep((REAL / "semgrep.json").read_text(encoding="utf-8"))
    assert [(f.rule_id, f.line_start, f.category) for f in out] == [("print-debug", 2, "lint"), ("eval-use", 3, "security")]
    assert all(f.evidence == "" for f in out)                                  # «requires login» e' un segnaposto, non codice


@_pytest.mark.skipif(_sys.platform != "win32", reason="le uscite registrate hanno percorsi Windows")
def test_staticcheck_gosec_pmd_real_output():
    from aigit.analyzers import go_tools, java_tools
    base = _pl.Path(r"C:\TEMP\gomod")
    sc = go_tools.parse_staticcheck((REAL / "staticcheck.jsonl").read_text(encoding="utf-8"), base, base)
    assert sorted((f.rule_id, f.line_start) for f in sc) == [("S1008", 17), ("SA4000", 17), ("SA4017", 27)] and all(f.file == "main.go" for f in sc)
    gs = go_tools.parse_gosec((REAL / "gosec.json").read_text(encoding="utf-8"), base, base)
    assert sorted((f.rule_id, f.line_start) for f in gs) == [("G204", 12), ("G401", 24), ("G501", 4)] and all("CWE" in f.message for f in gs)
    jb = _pl.Path(r"C:\TEMP\javademo")
    pm = java_tools.parse_pmd((REAL / "pmd.json").read_text(encoding="utf-8"), jb)
    assert len(pm) == 7 and {f.file for f in pm} == {"src/App.java"} and "EmptyCatchBlock" in {f.rule_id for f in pm}


def test_a_thousand_files_do_not_overflow_the_command_line(tmp_path):
    from aigit.analyzers.base import COMMAND_MAX, batches
    from aigit.analyzers.python_tools import Bandit, Ruff
    from aigit.scope import Scope
    names = [f"una_cartella_dal_nome_piuttosto_lungo/modulo_numero_{i:04d}_con_un_nome_lungo.py" for i in range(700)]
    (tmp_path / "una_cartella_dal_nome_piuttosto_lungo").mkdir()
    for n in names:
        (tmp_path / n).write_text("import os\n")
    (tmp_path / names[-1]).write_text("import os\nexec('1')\n")
    assert sum(len(n) + 3 for n in names) > 32767 and [f for b in batches(names) for f in b] == names
    assert all(sum(len(f) + 3 for f in b) <= COMMAND_MAX for b in batches(names)) and batches([]) == []
    scope = Scope("all", tmp_path, "tutto", names)
    ruff = Ruff({"args": ["--isolated", "--select", "F401"]}).analyze(scope)
    assert not ruff.error and len(ruff.findings) == 700 and {f.rule_id for f in ruff.findings} == {"F401"}
    bandit = Bandit({}).analyze(scope)
    assert not bandit.error and [f.file for f in bandit.findings] == [names[-1]]


def test_a_tool_that_answers_no_json_is_an_error_not_zero_problems(tmp_path):
    from aigit.analyzers.python_tools import Ruff
    from aigit.scope import Scope
    (tmp_path / "a.py").write_text("import os\n")
    r = Ruff({"args": ["--opzione-che-non-esiste"]}).analyze(Scope("all", tmp_path, "tutto", ["a.py"]))
    assert r.error and "opzione-che-non-esiste" in r.error


def test_a_scope_of_several_folders_takes_everything_below_them(tmp_path):
    import subprocess

    import pytest

    from aigit import scope
    for n in ("a/x.py", "a/sub/deep/y.py", "ab/no.py", "c/z.py", "c/.venv/lib.py", "top.py"):
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text("x = 1\n")
    (tmp_path / ".gitignore").write_text(".venv/\n")
    for c in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *c], cwd=tmp_path, check=True)
    assert sorted(scope.build(tmp_path, "dir", "a, c").files) == ["a/sub/deep/y.py", "a/x.py", "c/z.py"]
    assert len(scope.build(tmp_path, "dir", ".").files) == 6 - 1 + 1
    for bad in ("", "nothere", "../x"):
        with pytest.raises(ValueError):
            scope.build(tmp_path, "dir", bad)
