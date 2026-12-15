"""Generazione di test per Go (`go test`) e JavaScript (`node --test`): prova in copia con prova di mutazione, filtri di sicurezza,
riparazione degli errori di compilazione, prova «non conclusiva». Servono `go` e `node` nel PATH (altrimenti i test si saltano)."""
import json
import shutil

import pytest

from aigit import scope as scopemod
from aigit import testgen
from aigit.llm import LlmGateway
from aigit.store import Store
from test_llm import _sh, configure

needs_go = pytest.mark.skipif(not shutil.which("go"), reason="go non installato")
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node non installato")

GO_MOD = "module example.com/calc\n\ngo 1.21\n"
GO_OLD = "package calc\n\nfunc Clamp(x, lo, hi int) int {\n\treturn x\n}\n"
GO_NEW = '''package calc

import "errors"

// Clamp limita x tra lo e hi.
func Clamp(x, lo, hi int) (int, error) {
	if lo > hi {
		return 0, errors.New("lo > hi")
	}
	if x < lo {
		return lo, nil
	}
	if x > hi {
		return hi, nil
	}
	return x, nil
}
'''
GO_GOOD = '''package calc

import "testing"

func TestClampLimiti(t *testing.T) {
	cases := []struct{ x, lo, hi, want int }{{5, 0, 10, 5}, {-3, 0, 10, 0}, {99, 0, 10, 10}}
	for _, c := range cases {
		got, err := Clamp(c.x, c.lo, c.hi)
		if err != nil || got != c.want {
			t.Errorf("Clamp(%d,%d,%d) = %d, %v; voglio %d", c.x, c.lo, c.hi, got, err, c.want)
		}
	}
}

func TestClampInvertiti(t *testing.T) {
	if _, err := Clamp(1, 5, 2); err == nil {
		t.Fatal("mi aspettavo un errore")
	}
}
'''
GO_WEAK = 'package calc\n\nimport "testing"\n\nfunc TestNulla(t *testing.T) {\n\tif 1+1 != 2 {\n\t\tt.Errorf("la matematica")\n\t}\n}\n'
GO_WRONG = 'package calc\n\nimport "testing"\n\nfunc TestSbagliato(t *testing.T) {\n\tif got, _ := Clamp(5, 0, 10); got != 6 {\n\t\tt.Errorf("got %d", got)\n\t}\n}\n'
GO_BROKEN = 'package calc\n\nimport "testing"\n\nfunc TestRotto(t *testing.T) {\n\tif got, _ := Limita(5, 0, 10); got != 5 {\n\t\tt.Errorf("got %d", got)\n\t}\n}\n'
GO_UNSAFE = 'package calc\n\nimport (\n\t"os/exec"\n\t"testing"\n)\n\nfunc TestX(t *testing.T) {\n\t_ = exec.Command("echo")\n\tif got, _ := Clamp(1, 0, 2); got != 1 {\n\t\tt.Error("x")\n\t}\n}\n'

GO_STR_OLD = 'package txt\n\nfunc Up(s string) string {\n\treturn s\n}\n'
GO_STR_NEW = 'package txt\n\nimport "strings"\n\nfunc Up(s string) string {\n\treturn strings.ToUpper(s)\n}\n'
GO_STR_TEST = 'package txt\n\nimport "testing"\n\nfunc TestUp(t *testing.T) {\n\tif got := Up("ab"); got != "AB" {\n\t\tt.Errorf("got %s", got)\n\t}\n}\n'

JS_OLD = "function clamp(x, lo, hi) {\n  return x;\n}\nmodule.exports = { clamp };\n"
JS_NEW = '''function clamp(x, lo, hi) {
  if (lo > hi) throw new RangeError('lo > hi');
  return Math.max(lo, Math.min(x, hi));
}
function nascosta() { return 1; }
module.exports = { clamp };
'''
JS_GOOD = '''const test = require('node:test');
const assert = require('node:assert/strict');
const { clamp } = require('../calc.js');

test('dentro i limiti', () => assert.equal(clamp(5, 0, 10), 5));
test('sotto e sopra', () => {
  assert.equal(clamp(-3, 0, 10), 0);
  assert.equal(clamp(99, 0, 10), 10);
});
test('limiti invertiti', () => assert.throws(() => clamp(1, 5, 2), RangeError));
'''
JS_WEAK = "const test = require('node:test');\nconst assert = require('node:assert/strict');\nconst { clamp } = require('../calc.js');\n\ntest('esiste', () => assert.equal(typeof clamp, 'function'));\n"
JS_WRONG = JS_GOOD.replace("assert.equal(clamp(5, 0, 10), 5)", "assert.equal(clamp(5, 0, 10), 6)")
JS_UNSAFE = "const test = require('node:test');\nconst assert = require('node:assert/strict');\nconst cp = require('node:child_process');\ntest('x', () => assert.ok(cp));\n"
JS_BROKEN = JS_GOOD.replace("require('../calc.js')", "require('../calcolatrice.js')")

ESM_OLD = "export function dbl(x) {\n  return x;\n}\n"
ESM_NEW = "export function dbl(x) {\n  return x * 2;\n}\nfunction privata() { return 1; }\n"
ESM_TEST = "import test from 'node:test';\nimport assert from 'node:assert/strict';\nimport { dbl } from '../dbl.js';\n\ntest('raddoppia', () => assert.equal(dbl(4), 8));\n"


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.users: list[str] = []
        self.systems: list[str] = []

    def __call__(self, url, headers, body, timeout):
        self.systems.append(body["messages"][0]["content"])
        self.users.append(body["messages"][1]["content"])
        a = self.answers.pop(0)
        out = {"skip": a[5:]} if a.startswith("skip:") else {"content": a, "covers": ["un caso"]}
        return {"model": "fake-model", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def project(tmp_path, files_old: dict, files_new: dict):
    w = tmp_path / "w"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    for n, t in files_old.items():
        (w / n).parent.mkdir(parents=True, exist_ok=True)
        (w / n).write_text(t)
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "base")
    for n, t in files_new.items():
        (w / n).write_text(t)
    _sh(w, "commit", "-qam", "cambio")
    cfg = configure(w, tmp_path, lenses=[], triage=False)
    store = Store(w)
    return w, cfg, store, scopemod.build(w, "range", "HEAD~1..HEAD", cfg["paths"]["exclude"])


def gen(env, *answers, **kw):
    w, cfg, store, scope = env
    fake = Fake(*answers)
    return testgen.generate_for_scope(store, LlmGateway(cfg, store, transport=fake), cfg, w, scope, fresh=True, **kw), fake


@pytest.fixture
def go_env(tmp_path):
    return project(tmp_path, {"go.mod": GO_MOD, "calc/calc.go": GO_OLD.replace("func Clamp(x, lo, hi int) int {\n\treturn x", "func Clamp(x, lo, hi int) (int, error) {\n\treturn x, nil")},
                   {"calc/calc.go": GO_NEW})


@pytest.fixture
def js_env(tmp_path):
    return project(tmp_path, {"package.json": '{"name":"c","version":"1.0.0"}', "calc.js": JS_OLD, "tests/altro.test.js": "const test = require('node:test');\ntest('a', () => {});\n"},
                   {"calc.js": JS_NEW})


# --------------------------------------------------------------------------------- Go
@needs_go
def test_go_good_test_is_verified_by_panicking_the_function_and_reports_coverage(go_env):
    res, fake = gen(go_env, GO_GOOD)
    p = res["proposals"][0]
    assert p["status"] == "verified", p
    assert p["path"] == "calc/Clamp_aigit_test.go".replace("Clamp", "calc_Clamp") and "svuotato" in p["notes"] and "istruzioni su" in p["notes"], p
    assert "package: calc" in fake.users[0] and "func Clamp" in fake.users[0] and "Go test file" in fake.systems[0]
    assert not (go_env[0] / p["path"]).exists()                                           # niente nel progetto finche' non lo accetti


@needs_go
def test_go_weak_wrong_unsafe_and_broken_tests(go_env):
    assert gen(go_env, GO_WEAK)[0]["proposals"][0]["status"] == "weak"
    r = gen(go_env, GO_WRONG)[0]["proposals"][0]
    assert r["status"] == "failing" and "got 5" in testgen.get(go_env[2], r["id"])["output"]
    u = gen(go_env, GO_UNSAFE)[0]["proposals"][0]
    assert u["status"] == "unsafe" and "os/exec" in u["notes"] and "exec.Command" in u["notes"]
    r = gen(go_env, GO_BROKEN, GO_GOOD)[0]["proposals"][0]                                # errore di compilazione: una riparazione
    assert r["status"] == "verified" and "riparato dopo un errore" in r["notes"], r


@needs_go
def test_go_function_whose_import_is_used_only_in_its_body_is_still_verified(tmp_path):
    env = project(tmp_path, {"go.mod": "module example.com/txt\n\ngo 1.21\n", "txt/txt.go": GO_STR_OLD}, {"txt/txt.go": GO_STR_NEW})
    p = gen(env, GO_STR_TEST)[0]["proposals"][0]
    assert p["status"] == "verified", p                    # il panic va messo PRIMA del corpo: svuotarlo lascerebbe «strings» senza uso e non compilerebbe


def test_go_build_failure_of_the_emptied_function_would_be_inconclusive():
    from aigit import testlangs as tl
    assert tl.go_inconclusive("FAIL example.com/x [build failed]") and tl.go_inconclusive('"os" imported and not used')
    assert not tl.go_inconclusive("--- FAIL: TestX (0.00s)\npanic: aigit: funzione svuotata")
    out = tl.go_stub(GO_STR_NEW, "Up", 5)
    assert out and 'panic("aigit' in out.split("{", 1)[1] and "strings.ToUpper(s)" in out


@needs_go
def test_go_accept_takes_a_free_name_and_never_commits(go_env):
    w, cfg, store, scope = go_env
    p = gen(go_env, GO_GOOD)[0]["proposals"][0]
    (w / "calc").mkdir(exist_ok=True)
    (w / p["path"]).write_text("package calc\n")                                          # il nome proposto e' gia' occupato
    got = testgen.accept(store, w, p["id"])
    assert got.endswith("_aigit2_test.go") and (w / got).read_text(encoding="utf-8").count("func TestClamp") == 2


def test_go_filters_and_languages_switch(go_env, monkeypatch):
    assert testgen.langs()["go"].unsafe("package a\n") and "manca" not in " ".join(testgen.langs()["go"].unsafe(GO_GOOD))
    assert testgen.langs()["go"].unsafe(GO_GOOD) == []
    assert testgen.langs()["go"].unsafe("package a\nfunc Test(") and "sintassi" in testgen.langs()["go"].unsafe("package a\nfunc Test(")[0]
    w, cfg, store, scope = go_env
    cfg["testgen"]["languages"] = ["python"]
    units, notes = testgen.pick_units(w, scope, cfg)
    assert units == [] and any("spento in testgen.languages" in n for n in notes)
    cfg["testgen"]["languages"] = ["go"]
    monkeypatch.setattr(testgen.tl, "tool_missing", lambda name: f"«{name}» non e' nel PATH")
    units, notes = testgen.pick_units(w, scope, cfg)
    assert units == [] and any("go non e' nel PATH" in n for n in notes)


# --------------------------------------------------------------------------------- JavaScript
@needs_node
def test_js_good_test_is_verified_and_only_exported_functions_are_picked(js_env):
    res, fake = gen(js_env, JS_GOOD)
    assert [p["status"] for p in res["proposals"]] == ["verified"] and len(res["proposals"]) == 1       # `nascosta` non e' esportata
    p = res["proposals"][0]
    assert p["path"] == "tests/calc_clamp_aigit.test.js" and "svuotato" in p["notes"]
    assert "import_as: const { clamp } = require('../calc.js')" in fake.users[0] and "CommonJS" in fake.users[0] and "node:test" in fake.systems[0]
    assert any("non esportate" in n for n in res["notes"])
    assert not (js_env[0] / p["path"]).exists()


@needs_node
def test_js_weak_wrong_unsafe_and_broken_tests(js_env):
    assert gen(js_env, JS_WEAK)[0]["proposals"][0]["status"] == "weak"
    r = gen(js_env, JS_WRONG)[0]["proposals"][0]
    assert r["status"] == "failing"
    u = gen(js_env, JS_UNSAFE)[0]["proposals"][0]
    assert u["status"] == "unsafe" and "child_process" in u["notes"]
    r = gen(js_env, JS_BROKEN, JS_GOOD)[0]["proposals"][0]
    assert r["status"] == "verified" and "riparato dopo un errore" in r["notes"], r


@needs_node
def test_js_es_modules_use_import_and_the_right_file_extension(tmp_path):
    env = project(tmp_path, {"package.json": '{"name":"c","type":"module"}', "dbl.js": ESM_OLD}, {"dbl.js": ESM_NEW})
    res, fake = gen(env, ESM_TEST)
    p = res["proposals"][0]
    assert p["status"] == "verified" and p["path"] == "tests/dbl_dbl_aigit.test.js", p
    assert "import_as: import { dbl } from '../dbl.js'" in fake.users[0] and "ES modules" in fake.users[0]
    (tmp_path / "b").mkdir()
    env2 = project(tmp_path / "b", {"package.json": '{"name":"c"}', "dbl.mjs": ESM_OLD}, {"dbl.mjs": ESM_NEW})
    assert gen(env2, ESM_TEST.replace("../dbl.js", "../dbl.mjs"))[0]["proposals"][0]["path"].endswith(".test.mjs")


def test_js_filters(js_env):
    L = testgen.langs()["javascript"]
    assert L.unsafe(JS_GOOD) == [] and "modulo vietato: child_process" in L.unsafe(JS_UNSAFE)
    assert "chiamata vietata: eval" in L.unsafe("const test=require('node:test');const assert=require('node:assert');test('a',()=>assert.ok(eval('1')))")
    assert "nessuna asserzione: non verificherebbe nulla" in L.unsafe("const test=require('node:test');test('a',()=>{})")
    assert L.unsafe("test('a', () => {") and "sintassi" in L.unsafe("test('a', () => {")[0]
    assert testgen._is_test_file("src/a.test.js") and testgen._is_test_file("pkg/x_test.go") and not testgen._is_test_file("src/a.js")


@needs_node
def test_ticket_criteria_tests_follow_the_language_of_the_linked_code(tmp_path):
    from aigit.tickets import criteria as crit, db as tdb
    env = project(tmp_path, {"package.json": '{"name":"c"}', "calc.js": JS_OLD}, {"calc.js": JS_NEW})
    w, cfg, store, scope = env
    tdb.ensure(store)
    tdb.criteria_put(store, "PROJ-9", "h", "m", [{"id": "C1", "text": "il valore resta nei limiti", "source": "x"}])
    from aigit.tickets.base import Issue
    tdb.cache_put(store, "PROJ-9", "", Issue("PROJ-9", "clamp dei limiti", "calc clamp limiti").as_dict())
    tdb.link_put(store, "PROJ-9", "calc.js", "clamp", "")
    fake = Fake(JS_GOOD.replace("tests/", ""))
    res = testgen.generate_for_ticket(store, LlmGateway(cfg, store, transport=fake), cfg, w, "PROJ-9", fresh=True)
    p = res["proposals"][0]
    assert p["status"] == "passed" and p["path"].endswith("_aigit.test.js") and "JavaScript test module" in fake.systems[0]
    assert "const mod = require('../calc.js')" in fake.users[0]
