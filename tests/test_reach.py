"""Fin dove arriva un pezzo di codice, e cosa succede a chi lo usa quando cambia."""
import subprocess

import pytest

from aigit import bench, fixes, index, reach, reread, worth
from aigit.config import load
from aigit.graph import CodeGraph
from aigit.models import Finding, Severity
from aigit.store import Store

FILES = {
    "core.py": "def size(path):\n    return {'free_bytes': len(path)}\n\n\ndef list(x):\n    return x\n\n\nclass Box:\n    def __init__(self):\n        self.rows = []\n\n    def put(self, x):\n        self.rows.append(x)\n\n    def count(self):\n        return len(self.rows)\n",
    "api.py": "import core\n\n\ndef answer(p):\n    return core.size(p)\n",
    "main.py": "from api import answer\n\n\ndef start():\n    print(answer('a'), list((1, 2)))\n",
    "page.js": "function draw(d) { show(d.free_bytes); }\n",
}


@pytest.fixture
def repo(tmp_path):
    p = tmp_path / "p"
    p.mkdir()
    for name, text in FILES.items():
        (p / name).write_text(text)
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *a], cwd=p, check=True)
    yield p
    bench.clear()


def graph(repo):
    return CodeGraph.build(repo, sorted(FILES), [])


class Model:
    def __init__(self, **by_lens):
        self.by, self.asked = {k: list(v) for k, v in by_lens.items()}, []

    def available(self, role):
        return True, ""

    def complete_json(self, role, system, user, validate, *, lens="", **kw):
        if lens == "worse":
            return validate({"kinds": []}), self
        self.asked.append((lens, user))
        return validate(self.by[lens].pop(0)), self

    model = "finto"


def test_who_uses_it_who_uses_those_and_the_page_that_reads_the_same_field(repo):
    got = {(u.file, u.line, u.how) for u in reach.reach(repo, graph(repo), "core.py", 1, 2)}
    assert got == {("api.py", 5, "usa"), ("main.py", 5, "usa chi lo usa"), ("page.js", 1, "stesso nome in una stringa")}


def test_a_builtin_with_the_same_name_is_not_a_use_and_the_state_of_a_class_is(repo):
    g = graph(repo)
    assert not reach.reach(repo, g, "core.py", 5, 6)
    assert {(u.line, u.how) for u in reach.reach(repo, g, "core.py", 13, 14)} >= {(17, "condivide lo stato")}


def test_a_call_that_no_longer_fits_is_found_without_the_model(repo):
    new = FILES["core.py"].replace("def size(path)", "def size(path, unit)")
    assert reach.broken_calls(repo, graph(repo), {"core.py": FILES["core.py"]}, {"core.py": new}) == ["api.py:5 chiama size e non passa unit"]
    assert not reach.broken_calls(repo, graph(repo), {"core.py": FILES["core.py"]}, {"core.py": new.replace("unit)", "unit=1)")})


def test_the_places_that_depend_on_a_change_are_asked_one_by_one(repo):
    new = FILES["core.py"].replace("free_bytes", "free")
    gw = Model(impact=[{"places": [{"n": 1, "why": "ok", "breaks": False}, {"n": 2, "why": "legge free_bytes, che non c'e' piu'", "breaks": True}]}])
    ok, why, where = reach.impact(gw, load(repo), repo, graph(repo), {"core.py": FILES["core.py"]}, {"core.py": new}, "-a\n+b", [("core.py", 2, 2)], lambda t: t)
    assert ok is False and "free_bytes" in why and [u.file for u in where] == ["page.js"]
    assert 'the name "free_bytes" is no longer written' in gw.asked[0][1]


def _problem(repo, message="il nome e' lungo"):
    store = Store(repo)
    f = Finding("llm:errors", "size", "bug", Severity.LOW, message, "core.py", 2, 2, extra={"lens": "errors"})
    f.fingerprint = "f1"
    rid = store.start_review("x")
    index.track(store, repo, [f], rid)
    store.add_finding(rid, f, False)
    store.db.commit()
    return store


def _edit(*edits):
    return {"check": [{"problem": 1, "exists": True}], "explanation": "x", "edits": [{"file": f, "old": a, "new": b} for f, a, b in edits]}


def test_a_fix_that_breaks_who_uses_it_is_redone_with_that_place_in_it(repo):
    core = ("core.py", "def size(path):\n", "def size(path, unit):\n")
    store = _problem(repo)
    cfg = load(repo)
    cfg["analyzers"], cfg["fixes"]["proof"], cfg["fixes"]["blind"], cfg["fixes"]["run_tests"] = {}, False, False, "never"
    gw = Model(fix=[_edit(core), _edit(core, ("api.py", "core.size(p)", "core.size(p, 1)"))], fixcheck=[{"verdict": "resolved", "reason": "ok"}],
               impact=[{"places": [{"n": n, "why": "ok", "breaks": False} for n in range(1, 11)]}])
    p = fixes.propose_fix(store, gw, cfg, repo, store.finding_by_fp("f1"), graph=graph(repo))
    asked = [u for lens, u in gw.asked if lens == "fix"]
    assert "How far this code reaches" in asked[0] and "api.py:5 chiama size e non passa unit" in asked[1]
    assert {c["name"]: c["ok"] for c in p.checks}["chi lo usa"] is True and "core.size(p, 1)" in p.diff


def test_findings_nobody_judged_are_read_again_and_the_false_ones_set_aside(repo):
    store = _problem(repo)
    seen = []
    gw = Model(focus=[{"purpose": "dire quanto spazio c'e'", "case": "passo passo", "verdict": "refute", "severity": "low", "confidence": .9, "reason": "non accade"}])
    rows = reread.waiting(store)
    out = reread.reread(store, gw, load(repo), repo, rows, on_event=seen.append)
    f = store.finding_by_fp("f1")
    assert len(rows) == 1 and out["refuted"] == 1 and f["status"] == "false_positive" and f["extra"]["judge"]["reason"] == "non accade"
    assert [e["event"] for e in seen] == ["reread_start", "reread"] and "How far this code reaches" in gw.asked[0][1]
    assert not reread.waiting(store)


def test_the_map_of_an_unchanged_project_is_read_from_where_it_was_kept(repo):
    (repo / ".aigit").mkdir(exist_ok=True)
    a = graph(repo)
    b = graph(repo)
    assert (repo / ".aigit" / "graph.json").is_file() and a.info == b.info
    (repo / "api.py").write_text("x = 1\n")
    assert not graph(repo).symbols("api.py")


def test_many_answers_write_in_the_registry_at_the_same_time(repo):
    from concurrent.futures import ThreadPoolExecutor
    store = _problem(repo)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: store.mark(f"x{n}", "false_positive", "y"), range(400)))
    assert store.db.execute("SELECT count(*) FROM finding_state").fetchone()[0] == 400


def test_a_change_made_to_simplify_that_makes_the_code_longer_fails(repo):
    cfg, f = load(repo), {"source": "llm:simplicity", "fingerprint": "f1", "message": "m", "file": "core.py", "line_start": 1}
    new = FILES["core.py"] + "".join(f"\n\ndef helper{i}():\n    return {i}\n" for i in range(8))
    how, checks = fixes.verify_fix(repo, cfg, [f], {"core.py": new}, {"core.py": False}, "", None, [])
    assert how == "failed" and checks[-1]["name"] == "più semplice"


def _orphan(**answer):
    return {"source": "orphans", "fingerprint": "f1", "message": "m", "file": "core.py", "line_start": 1, "extra": {"orphan": {"symbol": "list", "answer": {"same_as": None, **answer}}}}


def test_a_function_nobody_calls_is_not_taken_away_unless_another_does_its_work(repo):
    cfg, new = load(repo), FILES["core.py"].replace("def list(x):\n    return x\n", "")
    was = {"core.py": FILES["core.py"]}
    assert "nessun'altra funzione" in worth.unfit(cfg, [_orphan()], was, {"core.py": new})
    assert not worth.unfit(cfg, [_orphan(same_as={"symbol": "x", "file": "y.py"})], was, {"core.py": new})
    assert not worth.unfit(cfg, [_orphan()], was, {"core.py": FILES["core.py"] + "\nlist(1)\n"})


def test_a_simplification_that_asks_for_many_values_or_tidies_a_file_of_others_is_not_written(repo):
    cfg, tidy = load(repo), {"source": "llm:simplicity", "fingerprint": "f1", "message": "m", "file": "core.py", "line_start": 1}
    was = {"core.py": FILES["core.py"]}
    wide = {"core.py": FILES["core.py"] + "\n\ndef both(a, b, c, d, e, f, g, h):\n    return a\n"}
    assert "8 valori" in worth.unfit(cfg, [tidy], was, wide) and not worth.unfit(cfg, [{**tidy, "source": "llm:logic"}], was, wide)
    script = {"page.js": FILES["page.js"] + "function both(a, b, c, d, e, f, g, h) { return a; }\n"}
    assert "8 valori" in worth.unfit(cfg, [{**tidy, "file": "page.js"}], {"page.js": FILES["page.js"]}, script)
    cfg["paths"]["others"] = ["co*.py"]
    small = {"core.py": FILES["core.py"] + "\nX = 1\n"}
    assert "scritti da altri" in worth.unfit(cfg, [tidy], was, small) and not worth.unfit(cfg, [{**tidy, "source": "llm:errors"}], was, small)
