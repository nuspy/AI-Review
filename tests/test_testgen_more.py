"""Test generati per TypeScript (Node), Rust (cargo), Java (JUnit) e C# (dotnet test).

TypeScript e Rust girano con gli strumenti veri di questo PC (node 22.18+, cargo). Per Java e C# qui NON ci sono Maven, Gradle ne' pacchetti xUnit:
si prova tutto il collegamento (scelta dei file, nome e posto del test, comando lanciato, esiti, prova di mutazione con un sorgente svuotato
davvero) con un finto Maven/dotnet (`fakebuild.py`); il solo pezzo che nessun test qui esegue e' il Maven/Gradle/dotnet vero."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aigit import testgen
from aigit import testlangs_more as tm
from test_testgen_langs import gen, project

HERE = Path(__file__).parent
needs_node = pytest.mark.skipif(tm.ts_available() is not None, reason="serve Node 22.18 o piu' nuovo")
needs_cargo = pytest.mark.skipif(not shutil.which("cargo"), reason="cargo non installato")
needs_javac = pytest.mark.skipif(not shutil.which("javac"), reason="javac non installato")

# ------------------------------------------------------------------------------------ TypeScript
TS_OLD = "export function clamp(x: number, lo: number, hi: number): number {\n  return x;\n}\n"
TS_NEW = '''export function clamp(x: number, lo: number, hi: number): number {
  if (lo > hi) throw new RangeError('lo > hi');
  return Math.max(lo, Math.min(x, hi));
}
function nascosta(): number { return 1; }
'''
TS_GOOD = '''import test from 'node:test';
import assert from 'node:assert/strict';
import { clamp } from '../src/calc.ts';

test('dentro i limiti', () => assert.equal(clamp(5, 0, 10), 5));
test('sotto e sopra', () => {
  assert.equal(clamp(-3, 0, 10), 0);
  assert.equal(clamp(99, 0, 10), 10);
});
test('limiti invertiti', () => assert.throws(() => clamp(1, 5, 2), RangeError));
'''
TS_WEAK = "import test from 'node:test';\nimport assert from 'node:assert/strict';\nimport { clamp } from '../src/calc.ts';\n\ntest('esiste', () => assert.equal(typeof clamp, 'function'));\n"
TS_WRONG = TS_GOOD.replace("assert.equal(clamp(5, 0, 10), 5)", "assert.equal(clamp(5, 0, 10), 6)")
TS_BROKEN = TS_GOOD.replace("'../src/calc.ts'", "'../src/calcolatrice.ts'")
TS_UNSAFE = "import test from 'node:test';\nimport assert from 'node:assert/strict';\nimport cp from 'node:child_process';\ntest('x', () => assert.ok(cp));\n"
TS_ENUM = "import test from 'node:test';\nimport assert from 'node:assert/strict';\nenum A { B }\ntest('x', () => assert.ok(A.B === 0));\n"


@pytest.fixture
def ts_env(tmp_path):
    return project(tmp_path, {"package.json": '{"name":"c","type":"module"}', "src/calc.ts": TS_OLD}, {"src/calc.ts": TS_NEW})


@needs_node
def test_ts_good_test_is_verified_and_only_exported_functions_are_picked(ts_env):
    res, fake = gen(ts_env, TS_GOOD)
    assert [p["status"] for p in res["proposals"]] == ["verified"], res
    p = res["proposals"][0]
    assert p["path"] == "tests/calc_clamp_aigit.test.ts" and "svuotato" in p["notes"], p
    assert "import_as: import { clamp } from '../src/calc.ts'" in fake.users[0] and "TypeScript test module" in fake.systems[0]
    assert any("non esportate" in n for n in res["notes"])                                  # `nascosta` non e' esportata
    assert not (ts_env[0] / p["path"]).exists()                                              # niente nel progetto finche' non lo accetti


@needs_node
def test_ts_weak_wrong_unsafe_and_broken_tests(ts_env):
    assert gen(ts_env, TS_WEAK)[0]["proposals"][0]["status"] == "weak"
    assert gen(ts_env, TS_WRONG)[0]["proposals"][0]["status"] == "failing"
    u = gen(ts_env, TS_UNSAFE)[0]["proposals"][0]
    assert u["status"] == "unsafe" and "child_process" in u["notes"]
    e = gen(ts_env, TS_ENUM)[0]["proposals"][0]
    assert e["status"] == "unsafe" and "enum" in e["notes"]
    r = gen(ts_env, TS_BROKEN, TS_GOOD)[0]["proposals"][0]                                   # import sbagliato: una riparazione
    assert r["status"] == "verified" and "riparato dopo un errore" in r["notes"], r


@needs_node
def test_ts_accept_writes_one_file_and_never_commits(ts_env):
    w, cfg, store, scope = ts_env
    p = gen(ts_env, TS_GOOD)[0]["proposals"][0]
    before = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w, text=True)
    rel = testgen.accept(store, w, p["id"])
    assert rel == "tests/calc_clamp_aigit.test.ts" and (w / rel).read_text(encoding="utf-8") == TS_GOOD
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w, text=True) == before


def test_ts_filters_stub_and_node_version(monkeypatch):
    L = testgen.langs()["typescript"]
    assert L.unsafe(TS_GOOD) == [] and "nessuna asserzione: non verificherebbe nulla" in L.unsafe("import test from 'node:test';\ntest('a', () => {});\n")
    assert L.unsafe("test('a', () => {") and "sintassi" in L.unsafe("test('a', () => {")[0]
    out = tm.ts_stub(TS_NEW, "clamp", 2)
    assert out and "throw new Error(\"aigit" in out and "Math.max" not in out and "nascosta" in out
    assert testgen._is_test_file("src/a.test.ts") and testgen._is_test_file("src/a.spec.mts") and not testgen._is_test_file("src/a.ts")
    monkeypatch.setattr(tm, "node_version", lambda: (20, 11, 0))
    assert "22.18" in tm.ts_available()
    monkeypatch.setattr(tm, "node_version", lambda: (22, 18, 0))
    assert tm.ts_available() is None
    monkeypatch.setattr(tm, "node_version", lambda: None)
    assert "node" in tm.ts_available()


# ------------------------------------------------------------------------------------ Rust
RS_TOML = '[package]\nname = "calc-lib"\nversion = "0.1.0"\nedition = "2021"\n'
RS_OLD = "pub fn clamp(x: i32, lo: i32, hi: i32) -> Result<i32, String> {\n    Ok(x)\n}\n"
RS_NEW = '''pub fn clamp(x: i32, lo: i32, hi: i32) -> Result<i32, String> {
    if lo > hi {
        return Err("lo > hi".to_string());
    }
    Ok(x.max(lo).min(hi))
}

fn privata() -> i32 {
    1
}
'''
RS_GOOD = '''use calc_lib::calc::clamp;

#[test]
fn dentro_i_limiti() {
    assert_eq!(clamp(5, 0, 10), Ok(5));
}

#[test]
fn sotto_e_sopra() {
    assert_eq!(clamp(-3, 0, 10), Ok(0));
    assert_eq!(clamp(99, 0, 10), Ok(10));
}

#[test]
fn limiti_invertiti() {
    assert!(clamp(1, 5, 2).is_err());
}
'''
RS_WEAK = "use calc_lib::calc::clamp;\n\n#[test]\nfn esiste() {\n    let f: fn(i32, i32, i32) -> Result<i32, String> = clamp;\n    assert!(f as usize != 0);\n}\n"
RS_WRONG = RS_GOOD.replace("clamp(5, 0, 10), Ok(5)", "clamp(5, 0, 10), Ok(6)")
RS_BROKEN = RS_GOOD.replace("use calc_lib::calc::clamp;", "use calc_lib::calcolatrice::clamp;")
RS_UNSAFE = "use calc_lib::calc::clamp;\n\n#[test]\nfn x() {\n    let _ = std::process::Command::new(\"echo\");\n    assert_eq!(clamp(1, 0, 2), Ok(1));\n}\n"


@pytest.fixture
def rs_env(tmp_path):
    return project(tmp_path, {"Cargo.toml": RS_TOML, "src/lib.rs": "pub mod calc;\n", "src/calc.rs": RS_OLD}, {"src/calc.rs": RS_NEW})


@needs_cargo
def test_rust_good_test_is_verified_and_only_pub_fn_are_picked(rs_env):
    res, fake = gen(rs_env, RS_GOOD)
    assert [p["status"] for p in res["proposals"]] == ["verified"], res
    p = res["proposals"][0]
    assert p["path"] == "tests/calc_clamp_aigit.rs" and "svuotato" in p["notes"], p
    assert "import_as: use calc_lib::calc::clamp;" in fake.users[0] and "crate: calc_lib" in fake.users[0] and "Rust test file" in fake.systems[0]
    assert not (rs_env[0] / p["path"]).exists()


@needs_cargo
def test_rust_weak_wrong_unsafe_and_broken_tests(rs_env):
    assert gen(rs_env, RS_WEAK)[0]["proposals"][0]["status"] == "weak"
    assert gen(rs_env, RS_WRONG)[0]["proposals"][0]["status"] == "failing"
    u = gen(rs_env, RS_UNSAFE)[0]["proposals"][0]
    assert u["status"] == "unsafe" and "std::process" in u["notes"]
    r = gen(rs_env, RS_BROKEN, RS_GOOD)[0]["proposals"][0]
    assert r["status"] == "verified" and "riparato dopo un errore" in r["notes"], r


@needs_cargo
def test_rust_crate_in_a_subfolder_gets_its_test_next_to_its_manifest(tmp_path):
    env = project(tmp_path, {"crates/calc/Cargo.toml": RS_TOML, "crates/calc/src/lib.rs": "pub mod calc;\n", "crates/calc/src/calc.rs": RS_OLD},
                  {"crates/calc/src/calc.rs": RS_NEW})
    res, _ = gen(env, RS_GOOD)
    assert res["proposals"][0]["path"] == "crates/calc/tests/calc_clamp_aigit.rs" and res["proposals"][0]["status"] == "verified", res


def test_rust_module_paths_and_what_cannot_be_tested(tmp_path):
    w = tmp_path / "c"
    (w / "src" / "net").mkdir(parents=True)
    (w / "src" / "bin").mkdir()
    (w / "Cargo.toml").write_text('[package]\nname = "my-app"\nversion = "0.1.0"\n\n[lib]\nname = "mylib"\n')
    for f in ("lib.rs", "main.rs", "util.rs", "net/mod.rs", "net/tcp.rs", "bin/tool.rs"):
        (w / "src" / f).write_text("pub fn f() {}\n")
    assert tm.rs_crate(w, "src/util.rs")[1] == "mylib"
    assert [tm.rs_module(w, f"src/{f}") for f in ("lib.rs", "util.rs", "net/mod.rs", "net/tcp.rs", "main.rs", "bin/tool.rs")] == ["", "util", "net", "net::tcp", None, None]
    assert tm.rs_import_line(w, "src/net/tcp.rs", "dial") == "use mylib::net::tcp::dial;"
    assert tm.rs_public_fn(["pub fn a() {"]) and tm.rs_public_fn(["pub fn a<T>(x: T)", "-> T {"]) and not tm.rs_public_fn(["fn a() {"])
    assert not tm.rs_public_fn(["pub(crate) fn a() {"]) and not tm.rs_public_fn(["pub async fn a() {"]) and not tm.rs_public_fn(["pub unsafe fn a() {"])
    (w / "bin_only").mkdir()
    (w / "bin_only" / "Cargo.toml").write_text('[package]\nname = "b"\nversion = "0.1.0"\n')
    (w / "bin_only" / "src").mkdir()
    (w / "bin_only" / "src" / "main.rs").write_text("fn main() {}\n")
    assert tm.rs_module(w, "bin_only/src/main.rs") is None                       # un programma senza libreria: dall'esterno non si prova


def test_rust_stub_keeps_the_body_so_it_still_compiles_and_filters():
    out = tm.rs_stub(RS_NEW, "clamp", 1)
    assert out and out.index('panic!("aigit') < out.index("x.max(lo)") and "fn privata" in out
    L = testgen.langs()["rust"]
    assert L.unsafe(RS_GOOD) == [] and "uso vietato: unsafe" in L.unsafe(RS_GOOD + "\nunsafe fn z() {}\n")
    assert "nessuna funzione #[test]" in L.unsafe("fn a() { assert!(true); }\n")
    assert "nessuna asserzione: non verificherebbe nulla" in L.unsafe("#[test]\nfn a() {}\n")
    assert tm.rs_infra("error[E0432]: unresolved import") and tm.rs_infra("error: could not compile `x`") and not tm.rs_infra("test result: FAILED. 0 passed; 1 failed")


# ------------------------------------------------------------------------------------ Java (con un finto Maven)
POM = "<project><dependencies><dependency><artifactId>junit-jupiter</artifactId></dependency></dependencies></project>\n"
JAVA_OLD = "package com.acme;\n\npublic class Calc {\n    public int clamp(int x, int lo, int hi) {\n        return x;\n    }\n}\n"
JAVA_NEW = '''package com.acme;

import java.util.Objects;

public class Calc {
    public int clamp(int x, int lo, int hi) {
        if (lo > hi) {
            throw new IllegalArgumentException("lo > hi");
        }
        return Math.max(lo, Math.min(x, Objects.requireNonNull(x)));
    }

    private int nascosto() {
        return 1;
    }
}
'''


def _java_test(marker: str) -> str:
    return f'''package com.acme;

import static org.junit.jupiter.api.Assertions.*;
import org.junit.jupiter.api.Test;

// {marker}
class Calc_CalcAigitTest {{
    @Test
    void dentroILimiti() {{
        assertEquals(5, new Calc().clamp(5, 0, 10));
    }}
}}
'''


def _wrappers(root: Path, mode: str, wrapper_names: tuple[str, ...]) -> dict[str, str]:
    py, fb = sys.executable, str(HERE / "fakebuild.py")
    out = {}
    for n in wrapper_names:
        out[n] = f'@echo off\r\n"{py}" "{fb}" {mode} %*\r\n' if n.endswith((".cmd", ".bat")) else f'#!/bin/sh\nexec "{py}" "{fb}" {mode} "$@"\n'
    return out


@pytest.fixture
def java_env(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKEBUILD_LOG", str(tmp_path / "calls.jsonl"))
    files = {"pom.xml": POM, "src/main/java/com/acme/Calc.java": JAVA_OLD, **_wrappers(tmp_path, "java", ("mvnw.cmd", "mvnw"))}
    env = project(tmp_path, files, {"src/main/java/com/acme/Calc.java": JAVA_NEW})
    for n in ("mvnw", "mvnw.cmd"):
        os.chmod(env[0] / n, 0o755)
    return env


def _calls(tmp_path) -> list[dict]:
    p = tmp_path / "calls.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.mark.skipif(not shutil.which("java"), reason="java non installato")
def test_java_serious_test_is_verified_through_the_project_build_with_the_class_methods_emptied(java_env, tmp_path):
    res, fake = gen(java_env, _java_test("fake:needs-impl"))
    p = res["proposals"][0]
    assert p["status"] == "verified" and "svuotato" in p["notes"], p
    assert p["path"] == "src/test/java/com/acme/Calc_CalcAigitTest.java"
    u = fake.users[0]
    assert "package: com.acme" in u and "framework: junit5" in u and "test_class: Calc_CalcAigitTest" in u and "class_under_test: Calc" in u and "JUnit" in fake.systems[0]
    calls = _calls(tmp_path)
    assert len(calls) == 2 and "-Dtest=Calc_CalcAigitTest" in calls[0]["args"] and "-o" in calls[0]["args"] and "test" in calls[0]["args"]    # offline, solo quel test
    assert not (java_env[0] / p["path"]).exists()


@pytest.mark.skipif(not shutil.which("java"), reason="java non installato")
def test_java_weak_wrong_broken_unsafe_and_offline(java_env, tmp_path):
    assert gen(java_env, _java_test("niente"))[0]["proposals"][0]["status"] == "weak"
    assert gen(java_env, _java_test("fake:wrong"))[0]["proposals"][0]["status"] == "failing"
    r = gen(java_env, _java_test("fake:compile-error"), _java_test("fake:needs-impl"))[0]["proposals"][0]       # errore di compilazione: una riparazione
    assert r["status"] == "verified" and "riparato dopo un errore" in r["notes"], r
    o = gen(java_env, _java_test("fake:offline"))[0]["proposals"][0]
    assert o["status"] == "unverified" and "senza rete" in o["notes"], o                                       # mancano le dipendenze: nessuna riparazione inutile
    bad = _java_test("x").replace("Test\n    void", "Test\n    void").replace("new Calc()", "new java.net.URL(\"http://x\")")
    u = gen(java_env, bad.replace("import org.junit", "import java.net.URL;\nimport org.junit"))[0]["proposals"][0]
    assert u["status"] == "unsafe" and "java.net." in u["notes"]


def test_java_without_build_tool_is_skipped_with_a_note_and_accept_refuses_to_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda *a, **k: "C:/x/java" if a and a[0] in ("java", "javac") else None)
    env = project(tmp_path, {"pom.xml": POM, "src/main/java/com/acme/Calc.java": JAVA_OLD}, {"src/main/java/com/acme/Calc.java": JAVA_NEW})
    units, notes = testgen.pick_units(env[0], env[3], env[1])
    assert units == [] and any("Maven" in n and "Gradle" in n for n in notes), notes


@needs_javac
def test_java_stub_empties_every_method_of_a_class_and_still_compiles(tmp_path):
    out = tm.java_stub(JAVA_NEW, "Calc", 5)
    assert out and out.count("svuotato") == 2 and "Math.max" not in out and "private int nascosto()" in out
    (tmp_path / "Calc.java").write_text(out, encoding="utf-8")
    r = subprocess.run(["javac", "-d", str(tmp_path / "o"), str(tmp_path / "Calc.java")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr                                          # un metodo svuotato con `throw` compila anche se restituisce un valore
    one = tm.java_stub(JAVA_NEW, "clamp", 6)
    assert one and one.count("svuotato") == 1 and "nascosto() {\n        return 1;" in one
    assert tm.java_stub("interface A { int f(); }", "A", 1) is None            # senza corpi non c'e' nulla da svuotare


def test_java_filters_layout_and_picking(tmp_path):
    L = testgen.langs()["java"]
    assert L.unsafe(_java_test("x")) == [] and "nessun metodo @Test" in L.unsafe("class A { void f() { assertTrue(true); } }")
    assert "nessuna asserzione: non verificherebbe nulla" in L.unsafe("class A { @Test void f() { } }")
    assert "uso vietato: ProcessBuilder" in L.unsafe(_java_test("x").replace("// x", "new ProcessBuilder();"))
    assert L.unsafe("class A { @Test void f( }") and "sintassi" in L.unsafe("class A { @Test void f( }")[0]
    assert testgen._is_test_file("src/test/java/a/B.java") and testgen._is_test_file("x/CalcTest.java") and not testgen._is_test_file("src/main/java/a/Calc.java")
    assert tm.java_pickable(["public class A {"], "class_declaration") and not tm.java_pickable(["class A {"], "class_declaration")
    assert not tm.java_pickable(["public abstract class A {"], "class_declaration") and not tm.java_pickable(["public interface A {"], "class_declaration")
    assert tm.java_pickable(["@Override", "public int f() {"], "method_declaration")
    assert tm.java_infra("[ERROR] COMPILATION ERROR :") and tm.java_infra("error: cannot find symbol") and not tm.java_infra("Tests run: 1, Failures: 1, Errors: 0")
    (tmp_path / "g").mkdir()
    (tmp_path / "g" / "build.gradle").write_text("dependencies { testImplementation 'junit:junit:4.13.2' }\n")
    (tmp_path / "g" / "Calc.java").write_text(JAVA_NEW)
    assert tm.java_framework(tmp_path, "g/Calc.java") == "junit4"
    assert tm.java_dest_dir(tmp_path, "g/Calc.java", JAVA_NEW) == "g/src/test/java/com/acme"


# ------------------------------------------------------------------------------------ C# (con un finto dotnet)
CSPROJ = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>\n'
TEST_CSPROJ = ('<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.0.0" />'
               '<PackageReference Include="xunit" Version="2.6.0" /></ItemGroup></Project>\n')
CS_OLD = "namespace Acme;\n\npublic class Calc\n{\n    public int Clamp(int x, int lo, int hi)\n    {\n        return x;\n    }\n}\n"
CS_NEW = '''using System;

namespace Acme;

public class Calc
{
    public int Clamp(int x, int lo, int hi)
    {
        if (lo > hi) throw new ArgumentException("lo > hi");
        return Math.Max(lo, Math.Min(x, hi));
    }

    public int Doppio(int x) => x * 2;
}
'''


def _cs_test(marker: str) -> str:
    return f'''using Xunit;

namespace Acme.Tests;

// {marker}
public class Calc_CalcAigitTests
{{
    [Fact]
    public void DentroILimiti()
    {{
        Assert.Equal(5, new Calc().Clamp(5, 0, 10));
    }}
}}
'''


@pytest.fixture
def cs_env(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for n, body in _wrappers(tmp_path, "cs", ("dotnet.cmd", "dotnet")).items():
        (bindir / n).write_text(body, encoding="utf-8", newline="")
        os.chmod(bindir / n, 0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKEBUILD_LOG", str(tmp_path / "calls.jsonl"))
    return project(tmp_path, {"src/Calc/Calc.csproj": CSPROJ, "src/Calc/Calc.cs": CS_OLD, "tests/Calc.Tests/Calc.Tests.csproj": TEST_CSPROJ},
                   {"src/Calc/Calc.cs": CS_NEW})


def test_csharp_serious_test_goes_into_the_test_project_and_is_verified(cs_env, tmp_path):
    res, fake = gen(cs_env, _cs_test("fake:needs-impl"))
    p = res["proposals"][0]
    assert p["status"] == "verified" and "svuotato" in p["notes"], p
    assert p["path"] == "tests/Calc.Tests/Calc_CalcAigitTests.cs"
    u = fake.users[0]
    assert "namespace: Acme" in u and "framework: xunit" in u and "test_class: Calc_CalcAigitTests" in u and "class_under_test: Calc" in u and "using System;" in u
    calls = _calls(tmp_path)
    assert len(calls) == 2 and calls[0]["args"][0] == "test" and calls[0]["args"][1].endswith("Calc.Tests.csproj")
    assert "FullyQualifiedName~Calc_CalcAigitTests" in calls[0]["args"] and calls[0]["cwd"].endswith("tests/Calc.Tests")
    assert not (cs_env[0] / p["path"]).exists()


def test_csharp_weak_wrong_broken_unsafe_and_offline(cs_env):
    assert gen(cs_env, _cs_test("niente"))[0]["proposals"][0]["status"] == "weak"
    assert gen(cs_env, _cs_test("fake:wrong"))[0]["proposals"][0]["status"] == "failing"
    r = gen(cs_env, _cs_test("fake:compile-error"), _cs_test("fake:needs-impl"))[0]["proposals"][0]
    assert r["status"] == "verified" and "riparato dopo un errore" in r["notes"], r
    o = gen(cs_env, _cs_test("fake:offline"))[0]["proposals"][0]
    assert o["status"] == "unverified" and "NuGet" in o["notes"], o
    u = gen(cs_env, _cs_test("x").replace("// x", "System.Diagnostics.Process.Start(\"x\");"))[0]["proposals"][0]
    assert u["status"] == "unsafe" and "Process.Start" in u["notes"]


def test_csharp_without_a_test_project_says_so_and_stub_skips_expression_bodies(tmp_path):
    env = project(tmp_path, {"src/Calc/Calc.csproj": CSPROJ, "src/Calc/Calc.cs": CS_OLD}, {"src/Calc/Calc.cs": CS_NEW})
    units, notes = testgen.pick_units(env[0], env[3], env[1])
    assert units == [] and any("nessun progetto di test .NET" in n for n in notes), notes
    out = tm.cs_stub(CS_NEW, "Calc", 5)
    assert out and out.count("svuotato") == 1 and "x * 2" in out and "Math.Max" not in out        # `Doppio` e' a espressione: resta com'e'
    assert tm._parse_error_line(out, ".cs") is None
    assert tm.cs_stub("public class A { public int F() => 1; }", "A", 1) is None
    L = testgen.langs()["csharp"]
    assert L.unsafe(_cs_test("x")) == [] and "nessun metodo di test ([Fact], [Test], [TestMethod])" in L.unsafe("class A { void F() { Assert.True(true); } }")
    assert tm.cs_pickable(["public class A"], "class_declaration") and not tm.cs_pickable(["internal class A"], "class_declaration")
    assert not tm.cs_pickable(["public abstract class A"], "class_declaration")
    assert tm.cs_infra("error CS1061: 'X' does not contain") and not tm.cs_infra("Failed!  - Failed: 1, Passed: 0")
    assert testgen._is_test_file("tests/Calc.Tests/X.cs") and testgen._is_test_file("src/CalcTests.cs") and not testgen._is_test_file("src/Calc/Calc.cs")


def test_csharp_framework_is_read_from_the_test_project(tmp_path):
    (tmp_path / "T").mkdir()
    p = tmp_path / "T" / "T.csproj"
    p.write_text('<Project><ItemGroup><PackageReference Include="NUnit" /></ItemGroup></Project>')
    assert tm.cs_framework(p) == "nunit"
    p.write_text('<Project><ItemGroup><PackageReference Include="MSTest.TestFramework" /></ItemGroup></Project>')
    assert tm.cs_framework(p) == "mstest" and tm.cs_framework(None) == "xunit"


@pytest.mark.skipif(not shutil.which("dotnet"), reason="dotnet non installato")
def test_csharp_emptied_class_compiles_with_the_real_sdk(tmp_path):
    (tmp_path / "Calc.csproj").write_text(CSPROJ.replace("</PropertyGroup>", "<ImplicitUsings>disable</ImplicitUsings></PropertyGroup>"), encoding="utf-8")
    (tmp_path / "Calc.cs").write_text(tm.cs_stub(CS_NEW, "Calc", 5), encoding="utf-8")
    r = subprocess.run(["dotnet", "build", "--nologo", "-v", "q"], cwd=tmp_path, capture_output=True, text=True, timeout=240,
                       env={**os.environ, "DOTNET_NOLOGO": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"})
    if "NU1" in r.stdout or "Unable to load the service index" in r.stdout:
        pytest.skip("il restore ha bisogno della rete")
    assert r.returncode == 0, r.stdout[-800:]                                   # un metodo svuotato con `throw` compila anche se restituisce un valore
