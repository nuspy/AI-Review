"""Generazione di test: bersagli, controlli di sicurezza, prova in copia con mutazione, accettazione senza commit."""
import json
import subprocess

import pytest

from aigit import scope as scopemod
from aigit import testgen
from aigit.llm import LlmGateway
from aigit.store import Store
from test_llm import _sh, configure

CALC = '''def clamp(x, lo, hi):
    """Limita x tra lo e hi."""
    if lo > hi:
        raise ValueError("lo > hi")
    return max(lo, min(x, hi))


def _hidden():
    return 1
'''
GOOD = '''import pytest
from calc import clamp


def test_dentro_i_limiti():
    assert clamp(5, 0, 10) == 5


def test_sotto_e_sopra():
    assert clamp(-3, 0, 10) == 0
    assert clamp(99, 0, 10) == 10


def test_limiti_invertiti():
    with pytest.raises(ValueError):
        clamp(1, 5, 2)
'''
WEAK = "from calc import clamp\n\n\ndef test_esiste():\n    assert callable(clamp) or True\n"
WRONG = "from calc import clamp\n\n\ndef test_sbagliato():\n    assert clamp(5, 0, 10) == 6\n"
UNSAFE = "import subprocess\nfrom calc import clamp\n\n\ndef test_x():\n    subprocess.run(['echo', 'x'])\n    assert clamp(1, 0, 2) == 1\n"
BROKEN_IMPORT = "from calcolatrice import clamp\n\n\ndef test_x():\n    assert clamp(1, 0, 2) == 1\n"


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.users: list[str] = []

    def __call__(self, url, headers, body, timeout):
        self.users.append(body["messages"][1]["content"])
        a = self.answers.pop(0)
        out = {"skip": a[5:]} if a.startswith("skip:") else {"content": a, "covers": ["un caso"]}
        return {"model": "fake-model", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


@pytest.fixture
def env(tmp_path):
    w = tmp_path / "w"
    (w / "tests").mkdir(parents=True)
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    (w / "calc.py").write_text(CALC.replace("max(lo, min(x, hi))", "min(max(x, lo), hi)"))
    (w / "tests" / "test_altro.py").write_text("def test_altro():\n    assert 1 + 1 == 2\n")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "base")
    (w / "calc.py").write_text(CALC)
    _sh(w, "commit", "-qam", "clamp piu' leggibile")
    cfg = configure(w, tmp_path, lenses=[], triage=False)
    store = Store(w)
    scope = scopemod.build(w, "range", "HEAD~1..HEAD", cfg["paths"]["exclude"])
    return w, cfg, store, scope


def run(env, *answers, **kw):
    w, cfg, store, scope = env
    fake = Fake(*answers)
    return testgen.generate_for_scope(store, LlmGateway(cfg, store, transport=fake), cfg, w, scope, fresh=True, **kw), fake


def test_a_good_test_is_verified_by_breaking_the_function(env):
    res, fake = run(env, GOOD)
    p = res["proposals"][0]
    assert p["status"] == "verified" and "svuotato" in p["notes"] and p["path"] == "tests/test_calc_clamp_aigit.py"
    assert "def clamp" in fake.users[0] and "import_as: from calc import clamp" in fake.users[0] and "def test_altro" in fake.users[0]   # stile del progetto
    assert not (env[0] / p["path"]).exists()                                          # niente nel progetto finche' non lo accetti


def test_a_test_that_proves_nothing_is_weak_and_a_wrong_one_is_failing(env):
    assert run(env, WEAK)[0]["proposals"][0]["status"] == "weak"
    r = run(env, WRONG)[0]["proposals"][0]
    assert r["status"] == "failing"
    t = testgen.get(env[2], r["id"])
    assert "assert" in t["output"]


def test_unsafe_tests_are_rejected_and_never_run(env):
    w = env[0]
    res, _ = run(env, UNSAFE)
    p = res["proposals"][0]
    assert p["status"] == "unsafe" and "subprocess" in p["notes"] and not (w / p["path"]).exists()
    assert testgen.unsafe_reasons("def test_a():\n    pass\n") == ["nessuna asserzione: non verificherebbe nulla"]
    assert "chiamata vietata: eval()" in testgen.unsafe_reasons("def test_a():\n    assert eval('1')\n")
    assert testgen.unsafe_reasons("def test_a(:\n") and "sintassi" in testgen.unsafe_reasons("def test_a(:\n")[0]
    assert testgen.unsafe_reasons("import pytest\n\ndef test_a():\n    with pytest.raises(ValueError):\n        int('x')\n") == []


def test_an_import_error_is_repaired_once_with_the_error_shown_to_the_model(env):
    res, fake = run(env, BROKEN_IMPORT, GOOD)
    p = res["proposals"][0]
    assert p["status"] == "verified" and "riparato" in p["notes"]
    assert "<error>" in fake.users[1] and "calcolatrice" in fake.users[1]


def test_the_model_can_say_a_unit_is_not_testable(env):
    res, _ = run(env, "skip: serve un database")
    assert res["proposals"][0]["status"] == "skipped" and testgen.listing(env[2], "skipped")


def test_targets_skip_private_and_already_tested_functions(env):
    w, cfg, store, scope = env
    units, notes = testgen.pick_units(w, scope, cfg)
    assert [u.symbol for u in units] == ["clamp"]                                      # _hidden e' privata
    (w / "tests" / "test_altro.py").write_text("from calc import clamp\n\n\ndef test_altro():\n    assert clamp(1, 0, 2) == 1\n")
    _sh(w, "add", "-A")
    assert testgen.pick_units(w, scope, cfg)[0] == []                                  # un test la nomina gia'
    assert [u.symbol for u in testgen.pick_units(w, scope, cfg, include_tested=True)[0]] == ["clamp"]
    res, _ = run(env)                                                                  # nessuna chiamata al modello
    assert res["proposals"] == [] and res["notes"]


def test_other_languages_are_said_not_supported(tmp_path):
    w = tmp_path / "j"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    (w / "A.java").write_text("class A { int f() { return 1; } }\n")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "a")
    (w / "A.java").write_text("class A { int f() { return 2; } }\n")
    _sh(w, "commit", "-qam", "b")
    cfg = configure(w, tmp_path)
    units, notes = testgen.pick_units(w, scopemod.build(w, "range", "HEAD~1..HEAD"), cfg)
    assert units == [] and "solo per Python" in notes[0]


def test_accept_writes_the_file_without_committing_and_guards_weak_and_duplicates(env):
    w, cfg, store, scope = env
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w, text=True)
    good = run(env, GOOD)[0]["proposals"][0]
    weak = run(env, WEAK)[0]["proposals"][0]
    with pytest.raises(ValueError, match="non prova nulla"):
        testgen.accept(store, w, weak["id"])
    assert testgen.accept(store, w, weak["id"], allow_unverified=True) == "tests/test_calc_clamp_aigit.py"
    assert testgen.accept(store, w, good["id"]) == "tests/test_calc_clamp_aigit2.py"          # stesso nome proposto: prende quello libero
    assert (w / "tests/test_calc_clamp_aigit2.py").read_text(encoding="utf-8") == testgen.get(store, good["id"])["content"]
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w, text=True) == head                 # nessun commit
    assert "?? tests/test_calc_clamp_aigit2.py" in subprocess.check_output(["git", "status", "--short"], cwd=w, text=True)
    with pytest.raises(ValueError, match="gia' accettata"):
        testgen.accept(store, w, good["id"])
    again = run(env, GOOD, include_tested=True)[0]["proposals"][0]
    assert again["path"] == "tests/test_calc_clamp_aigit3.py"                                              # non sovrascrive mai
    testgen.discard(store, again["id"])
    with pytest.raises(ValueError, match="discarded"):
        testgen.accept(store, w, again["id"])
    assert subprocess.run(["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_calc_clamp_aigit2.py"], cwd=w, capture_output=True,
                          env={**__import__("os").environ, "PYTHONPATH": str(w)}).returncode == 0


def test_ticket_criteria_become_functional_tests_on_the_files_found(env):
    w, cfg, store, scope = env
    from aigit.tickets import criteria as crit
    from aigit.tickets.base import Issue
    from aigit.tickets import db as tdb
    issue = Issue("PROJ-7", "Limitare i valori", "Una funzione che limita un valore.")
    tdb.cache_put(store, "PROJ-7", "", issue.as_dict())
    crit.set_criteria(store, issue, ["clamp limita il valore sopra il massimo", "clamp rifiuta limiti invertiti"])
    ticket_tests = ("from calc import clamp\nimport pytest\n\n\ndef test_c1():\n    assert clamp(50, 0, 10) == 10\n")
    fake = Fake(ticket_tests, "skip: serve una interfaccia")
    res = testgen.generate_for_ticket(store, LlmGateway(cfg, store, transport=fake), cfg, w, "PROJ-7", fresh=True)
    assert [p["status"] for p in res["proposals"]] == ["passed", "skipped"]
    assert res["proposals"][0]["criterion"] == "C1" and res["proposals"][0]["path"].startswith("tests/test_PROJ_7_C1")
    assert "calc.py" in fake.users[0] and "import as: calc" in fake.users[0] and "<ticket key=\"PROJ-7\">" in fake.users[0]
    nothing = testgen.generate_for_ticket(store, LlmGateway(cfg, store, transport=Fake()), cfg, w, "PROJ-99")
    assert nothing["proposals"] == [] and "nessun criterio" in nothing["notes"][0]


def test_cli_generate_list_show_accept(env, tmp_path):
    import yaml
    from test_tickets_flow import aigit
    w, cfg, store, scope = env
    p = run(env, GOOD)[0]["proposals"][0]
    store.close()
    code, out, err = aigit(w, "tests", "list", "--json")
    assert code == 0 and json.loads(out)[0]["id"] == p["id"]
    code, out, _ = aigit(w, "tests", "show", str(p["id"]))
    assert code == 0 and "verificato" in out and "def test_dentro_i_limiti" in out
    code, out, _ = aigit(w, "tests", "accept", str(p["id"]), "--json")
    assert code == 0 and json.loads(out) == {"ok": True, "path": p["path"], "committed": False}
    code, out, _ = aigit(w, "tests", "accept", str(p["id"]), "--json")
    assert code == 1 and "gia' accettata" in json.loads(out)["error"]
    code, out, _ = aigit(w, "tests", "show", "999", "--json")
    assert code == 1


def test_module_level_changes_are_not_a_unit_to_test(env):
    w, cfg, store, scope = env
    (w / "calc.py").write_text(CALC + "\n\nLIMITE = 10\n")
    _sh(w, "commit", "-qam", "costante")
    sc = scopemod.build(w, "range", "HEAD~1..HEAD", cfg["paths"]["exclude"])
    units, _ = testgen.pick_units(w, sc, cfg, include_tested=True)
    assert [u.symbol for u in units] == []                                              # solo «livello modulo»: niente da generare


def test_verified_test_reports_the_coverage_it_gives_to_the_function(env):
    pytest.importorskip("coverage")
    res, _ = run(env, GOOD)
    p = res["proposals"][0]
    assert p["status"] == "verified" and "copre 4 righe su 4 della funzione" in p["notes"], p["notes"]
    half = ("import pytest\nfrom calc import clamp\n\n\ndef test_solo_dentro():\n    assert clamp(5, 0, 10) == 5\n")
    res2, _ = run(env, half, include_tested=True)
    n = res2["proposals"][0]["notes"]
    m = __import__("re").search(r"copre (\d+) righe su (\d+)", n)
    assert m and int(m.group(1)) < int(m.group(2)) == 4, n                                  # il ramo che solleva ValueError non e' coperto
