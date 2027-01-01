"""Ogni linguaggio passa per gli stessi controlli: cambia solo come si legge e come si avvia una prova."""
import shutil
import subprocess
from pathlib import Path

import pytest

from aigit import bench, languages, lostnames, proof, reach, testgen
from aigit.config import load
from aigit.fixes import _only_comments
from aigit.graph import CodeGraph

# file, codice, lo stesso con un valore in piu' da passare a `size`, commento, file che lo chiama, la sua riga
CODE = {
    "go": ("core.go", "package core\n\nfunc Measure(a int) int {\n\treturn a\n}\n", ("a int)", "a, b int)"), "use.go", "package core\n\nfunc Use() int {\n\treturn Measure(1)\n}\n", "//"),
    "typescript": ("core.ts", "export function Measure(a: number): number {\n  return a;\n}\n", ("a: number)", "a: number, b: number)"), "use.ts", "import { Measure } from './core.ts';\nexport function use() {\n  return Measure(1);\n}\n", "//"),
    "java": ("Core.java", "class Core {\n  static int Measure(int a) {\n    return a;\n  }\n}\n", ("int a)", "int a, int b)"), "Use.java", "class Use {\n  int use() {\n    return Core.Measure(1);\n  }\n}\n", "//"),
    "kotlin": ("Core.kt", "fun Measure(a: Int): Int {\n  return a\n}\n", ("a: Int)", "a: Int, b: Int)"), "Use.kt", "fun use(): Int {\n  return Measure(1)\n}\n", "//"),
    "rust": ("core.rs", "pub fn size_of_it(a: i32) -> i32 {\n  return a;\n}\n", ("a: i32)", "a: i32, b: i32)"), "used.rs", "use crate::core::size_of_it;\nfn used() -> i32 {\n  return size_of_it(1);\n}\n", "//"),
    "csharp": ("Core.cs", "class Core {\n  static int Measure(int a) {\n    return a;\n  }\n}\n", ("int a)", "int a, int b)"), "Use.cs", "class Use {\n  int M() {\n    return Core.Measure(1);\n  }\n}\n", "//"),
    "php": ("core.php", "<?php\nfunction Measure($a) {\n  return $a;\n}\n", ("$a)", "$a, $b)"), "used.php", "<?php\nrequire 'core.php';\nfunction used() {\n  return Measure(1);\n}\n", "//"),
    "ruby": ("core.rb", "def measure_it(a)\n  return a\nend\n", ("(a)", "(a, b)"), "used.rb", "require_relative 'core'\ndef used\n  return measure_it(1)\nend\n", "#"),
    "c": ("core.c", "int Measure(int a) {\n  return a;\n}\n", ("int a)", "int a, int b)"), "used.c", "#include \"core.h\"\nint used(void) {\n  return Measure(1);\n}\n", "//"),
    "cpp": ("core.cu", "namespace n {\nint Measure(int a) {\n  return a;\n}\n}\n", ("int a)", "int a, int b)"), "used.cpp", "#include \"core.hpp\"\nint used() {\n  return n::Measure(1);\n}\n", "//"),
    "python": ("core.py", "def measure(a):\n    return a\n", ("(a)", "(a, b)"), "used.py", "from core import measure\n\n\ndef used():\n    return measure(1)\n", "#"),
}


@pytest.fixture(params=CODE)
def made(request, tmp_path):
    name = request.param
    file, code, (a, b), user, uses, mark = CODE[name]
    (tmp_path / file).write_text(code, encoding="utf-8")
    (tmp_path / user).write_text(uses, encoding="utf-8")
    subprocess.run("git init -q . && git add . && git -c user.name=t -c user.email=t@t commit -qm x", shell=True, cwd=tmp_path, check=True)
    return tmp_path, languages.of(file), file, code, code.replace(a, b), user, mark


def test_the_same_checks_answer_for_every_language(made):
    repo, lang, file, code, wider, user, mark = made
    ext = "." + file.rsplit(".", 1)[1]
    fn = next(iter(lang.functions(code, ext).values()))
    short = fn.name.split(".")[-1]
    assert (fn.least, fn.most) == (1, 1) and any("a" in r for r in fn.returns)
    # chi la chiama non va piu' d'accordo con i parametri nuovi
    graph = CodeGraph.build(repo, [file, user], [])
    broken = reach.broken_calls(repo, graph, {file: code}, {file: wider})
    assert len(broken) == 1 and broken[0].startswith(f"{user}:")
    assert any("parameters were" in x for x in reach.changes(file, code, wider))
    # un commento non cambia cio' che il codice fa; un parametro si'
    lines = code.split("\n")
    assert _only_comments(repo, {file: "\n".join([*lines[:-1], f"{mark} una nota", ""])})
    assert not _only_comments(repo, {file: wider})
    assert lang.broken(code, ext) is False and lang.broken(code + "\n(((", ext) is True
    assert short in lang.touched(code, code.replace("return", "return  "), ext)
    # il nome tolto che un altro file usa ancora
    gone = code.replace(short, "Altro_nome")
    assert any(user in x for x in lostnames.lost(repo, {file: code}, {file: gone}))


OWN = {
    "a.py": ("class A:\n    def __init__(self):\n        self.lock = 1\n\n    def f(self):\n        return %s\n", "self.lock", "self.gate", "self.gate = 2"),
    "a.js": ("class A {\n  constructor() { this.lock = 1; }\n  f() { return %s; }\n}\n", "this.lock", "this.gate", "this.gate = 2"),
    "A.java": ("class A {\n  int lock = 1;\n  int f() { return %s; }\n}\n", "this.lock", "this.gate", "this.gate = 2"),
    "a.php": ("<?php\nclass A {\n  public $lock = 1;\n  function f() { return %s; }\n}\n", "$this->lock", "$this->gate", "$this->gate = 2"),
    "a.rs": ("struct A { lock: i32 }\nimpl A {\n  fn f(&self) -> i32 { %s }\n}\n", "self.lock", "self.gate", "self.gate = 2"),
}


@pytest.mark.parametrize("file", OWN)
def test_a_name_of_its_own_that_nobody_makes_is_seen(tmp_path, file):
    code, was, now, made = OWN[file]
    subprocess.run("git init -q .", shell=True, cwd=tmp_path, check=True)
    look = lambda new: [x for _, x in lostnames.unmade(tmp_path, {file: code % was}, {file: new})]          # noqa: E731
    assert look(code % now)[0].startswith(f"gate ({file}, riga")
    assert look(code % made) == [] and look(code % was) == []
    # un altro file del progetto lo nomina: puo' venire da li'
    (tmp_path / ("b" + Path(file).suffix)).write_text("gate\n", encoding="utf-8")
    subprocess.run("git add .", shell=True, cwd=tmp_path, check=True)
    assert look(code % now) == []


@pytest.mark.parametrize(("file", "new"), [
    ("a.py", "class A(Base):\n    def f(self):\n        return self.gate\n"),
    ("a.py", "class A:\n    def __getattr__(self, n):\n        return 1\n\n    def f(self):\n        return self.gate\n"),
    ("a.py", "class A:\n    def g(self):\n        self.one, self.gate = 1, 2\n\n    def f(self):\n        return self.gate\n"),
    ("a.ts", "class A extends Base {\n  f() { return this.gate; }\n}\n"),
    ("a.cs", "class A : Base\n{\n  int F() { return this.gate; }\n}\n"),
])
def test_a_name_that_can_come_from_elsewhere_is_left_alone(tmp_path, file, new):
    subprocess.run("git init -q .", shell=True, cwd=tmp_path, check=True)
    assert lostnames.unmade(tmp_path, {file: ""}, {file: new}) == []


def test_what_differs_between_languages_is_only_in_the_table():
    js = languages.of("a.js")
    assert js.misfits("f", js.functions("function f(a) {}")["f"], js.functions("function f(a, b) {}")["f"], "f(1);", False) == []          # in JavaScript chiamare con meno valori e' normale
    assert languages.of("a.cu") is languages.of("a.hpp") is languages.of("a.cpp")
    assert ".ts" in languages.same_family("a.js") and ".py" not in languages.same_family("a.js")
    assert languages.of("a.sql") is None
    names = {x.name for x in languages.all_languages()}
    assert names == {x.name for x in testgen.langs().values()}                       # ogni linguaggio che si legge si puo' anche provare


@pytest.mark.parametrize(("file", "old", "new", "what"), [
    ("a.go", "package a\n\nimport \"os\"\n\nfunc F() { }\n", "package a\n\nimport \"os\"\n\nfunc F() { os.Chmod(\"x\", 1) }\n", "os.Chmod"),
    ("a.ts", "export function f() { }\n", "export function f() { return structuredClone({}); }\n", "structuredClone"),
    ("a.cpp", "#include <filesystem>\nvoid f() { }\n", "#include <filesystem>\nvoid f() { std::filesystem::remove_all(\"x\"); }\n", "std::filesystem::remove_all"),
    ("A.cs", "using System.IO;\nclass A { void F() { } }\n", "using System.IO;\nclass A { void F() { File.Delete(\"x\"); } }\n", "File.Delete"),
    ("a.rb", "def f\nend\n", "def f\n  File.read('x')\nend\n", "File.read"),
])
def test_a_function_from_outside_used_for_the_first_time_is_seen(tmp_path, file, old, new, what):
    from aigit import newcalls
    assert [x[1] for x in newcalls.fresh(tmp_path, {file: old}, {file: new})] == [what]


@pytest.mark.parametrize("file", ["a.go", "a.ts", "A.java", "a.kt", "a.cs", "a.php", "a.rb"])
def test_a_condition_written_fixed_is_untidy(file):
    lang, say = languages.of(file), {"a.rb": "def f\n  if %s\n    g(1)\n  end\nend\n", "a.go": "package a\nfunc f() { if %s { g(1) } }\n", "a.php": "<?php\nfunction f($x) { if (%s) { g(1); } }\n",
                                         "A.java": "class A { void f(boolean x) { if (%s) { g(1); } } }\n", "a.cs": "class A { void F(bool x) { if (%s) { G(1); } } }\n", "a.kt": "fun f(x: Boolean) { if (%s) { g(1) } }\n",
                                         "a.ts": "function f(x: boolean) { if (%s) { g(1); } }\n"}[file]
    x = "$x" if file == "a.php" else "x"
    assert "condizione" in lang.left(say % x, say % "true", "." + file.rsplit(".", 1)[1])[0]
    assert lang.left(say % x, say % f"!{x}", "." + file.rsplit(".", 1)[1]) == []


class Gateway:
    """Risponde alla domanda «scrivi la prova» con un testo pronto."""
    def __init__(self, content):
        self.content, self.asked = content, []

    def complete_json(self, role, system, user, valid, **kw):
        self.asked.append((system, user))
        return valid({"case": "x", "content": self.content}), None


PROOFS = {
    "go": ("half.go", "package half\n\nfunc Half(a int) int { return a * 2 }\n", "a / 2", {"go.mod": "module half\n\ngo 1.20\n"}, "go",
           "package half\n\nimport \"testing\"\n\nfunc TestHalf(t *testing.T) {\n\tif Half(4) != 2 {\n\t\tt.Fatalf(\"meta' sbagliata\")\n\t}\n}\n"),
    "module": ("half.mjs", "export function half(a) { return a * 2; }\n", "a / 2", {}, "node",
               "import { test } from 'node:test';\nimport assert from 'node:assert/strict';\nimport { half } from '../half.mjs';\ntest('meta', () => assert.equal(half(4), 2));\n"),
    "cpp": ("src/half.cpp", "static int half(int a) { return a * 2; }\n", "a / 2", {}, "clang++", "#undef NDEBUG\n#include <cassert>\n#include \"src/half.cpp\"\nint main() { assert(half(4) == 2); return 0; }\n"),
    "c": ("half.c", "static int half(int a) { return a * 2; }\n", "a / 2", {}, "clang", "#undef NDEBUG\n#include <assert.h>\n#include \"half.c\"\nint main(void) { assert(half(4) == 2); return 0; }\n"),
    "php": ("half.php", "<?php\nfunction half($a) { return $a * 2; }\n", "$a / 2", {}, "php", "<?php\nrequire __DIR__ . '/../half.php';\nassert(half(4) === 2, 'meta sbagliata');\n"),
    "ruby": ("half.rb", "def half(a)\n  a * 2\nend\n", "a / 2", {}, "ruby", "require \"minitest/autorun\"\nrequire_relative \"../half\"\nclass HalfTest < Minitest::Test\n  def test_half\n    assert_equal 2, half(4)\n  end\nend\n"),
}


@pytest.mark.parametrize("kind", PROOFS)
def test_a_problem_is_proved_with_the_tools_of_its_language(tmp_path, kind):
    file, code, right, more, tool, test = PROOFS[kind]
    if not shutil.which(tool):
        pytest.skip(f"{tool} non c'e' su questo computer")
    repo = tmp_path / "r"
    for rel, text in {file: code, **more}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    subprocess.run("git init -q . && git add . && git -c user.name=t -c user.email=t@t commit -qm x", shell=True, cwd=repo, check=True)
    wrong = "$a * 2" if kind == "php" else "a * 2"
    new, gw = {file: code.replace(wrong, right)}, Gateway(test)
    with bench.borrow(repo, load(repo)) as b:
        b.put(file, new[file])
        got = proof.prove(gw, load(repo), repo, b, [{"file": file, "line_start": 1, "message": "raddoppia invece di dimezzare"}], [], new, {}, "diff")
    assert got.ok is True, got
    assert "How a test is written here" in gw.asked[0][0] and "{craft}" not in gw.asked[0][0]


def test_the_tests_of_the_project_run_with_their_own_tool(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node non c'e'")
    files = {"half.mjs": "export function half(a) { return a / 2; }\n", "tests/half.test.mjs": PROOFS["module"][5], "tests/other.test.mjs": "import { test } from 'node:test';\ntest('x', () => {});\n"}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    subprocess.run("git init -q . && git add . && git -c user.name=t -c user.email=t@t commit -qm x", shell=True, cwd=tmp_path, check=True)
    assert bench.related_tests(tmp_path, ["half.mjs"], ["half"], 6) == ["tests/half.test.mjs"]
    for body, want in (("a / 2", True), ("a * 2", False)):
        new = {"half.mjs": f"export function half(a) {{ return {body}; }} // ora\n"}
        with bench.borrow(tmp_path, load(tmp_path)) as b:
            b.put("half.mjs", new["half.mjs"])
            assert bench.check_tests(b, load(tmp_path), new, {}, [])[0] is want
