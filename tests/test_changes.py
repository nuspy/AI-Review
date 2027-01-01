"""Modifiche unite, rifiutate, rifatte con indicazioni; proposte che restano giuste mentre il codice cambia."""
import json
import re
import subprocess
import sys

import pytest

from aigit import changes, fixes, index
from aigit import scope as scopemod
from aigit.llm import LlmGateway
from aigit.pipeline import run_review
from aigit.places import SAME, Finder
from aigit.store import Store
from test_llm import _sh, configure

ONE = "def one(a):\n    u1 = 1\n    u2 = 2\n    return a\n"
TWO = "def two(a):\n    u3 = 3\n    return a\n"
THREE = "def three(a):\n    u4 = 4\n    return a\n"


class Model:
    """Toglie le variabili inutili che vede nel codice da correggere; `script` risponde al suo posto, una volta per voce."""

    def __init__(self):
        self.prompts, self.script = [], []

    def __call__(self, url, headers, body, timeout):
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        if "fixing the reported problems" not in system:
            out = {"verdict": "resolved", "confidence": 0.9, "reason": "ok"}
        else:
            self.prompts.append(user)
            out = self.script.pop(0) if self.script else self.fix(user)
        return {"model": "finto", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {}}

    @staticmethod
    def fix(user):
        names = re.findall(r"Problem \d+: .*?\nDescription: .*?`(u\d)`", user)
        edits = []
        for file, code in re.findall(r"File: (\S+) \(unit.*?\n<code>\n(.*?)\n</code>", user, re.S):
            for line in code.split("\n"):
                text = line.split("| ", 1)[-1]
                if any(text.strip().startswith(n + " =") for n in names):
                    edits.append({"file": file, "old": text + "\n", "new": ""})
        return {"explanation": "tolgo " + ", ".join(names), "edits": edits}


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "w"
    w.mkdir()
    (w / "m.py").write_text(ONE + "\n\n" + TWO)
    (w / "n.py").write_text(THREE)
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    _sh(w, "config", "core.autocrlf", "false")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "one")
    cfg = configure(w, tmp_path)
    cfg["fixes"]["run_tests"] = "never"
    cfg["analyzers"]["orphans"]["enabled"] = False
    store, model = Store(w), Model()
    yield w, cfg, store, model, LlmGateway(cfg, store, transport=model)
    store.close()


def _review(w, cfg, store, model, steps=("static",)):
    return run_review(store, scopemod.build(w, "all"), cfg, with_deps=False, llm_transport=model, steps=steps)


def _names(view):
    return sorted(re.search(r"`(u\d)`", p["message"]).group(1) for p in view["problems"])


def test_problems_in_the_same_function_are_solved_by_one_change_and_every_problem_gets_one(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    events = []
    out = changes.solve(store, gw, cfg, w, on_event=events.append)
    rows = changes.listing(store, w)
    assert sorted(_names(v) for v in rows) == [["u1", "u2"], ["u3"], ["u4"]] and len(out["proposed"]) == 3 and not out["failed"]
    assert all(v["verification"] == "verified" or v["verification"] == "partial" for v in rows), rows
    assert [e["event"] for e in events] == ["fix_start", "fix", "fix", "fix"] and events[1]["fix"]["diff"]
    assert changes.solve(store, gw, cfg, w)["proposed"] == []                                       # già tutti con la loro proposta
    assert [v["files"] for v in changes.listing(store, w, problem=str(rows[0]["problems"][0]["problem"]))] == [rows[0]["files"]]


def test_the_cap_keeps_groups_apart_instead_of_growing(work):
    w, cfg, store, model, gw = work
    (w / "m.py").write_text("".join(f"def f{i}(a):\n    u{i} = {i}\n    return a\n" for i in range(9)))      # attaccate: una tira l'altra
    _review(w, cfg, store, model)
    rows = changes.pending(store, cfg)
    assert [len(g.members) for g in changes.group(store, w, [r for r in rows if r["file"] == "m.py"], cfg)] == [9]
    cfg["fixes"]["join_max_lines"] = 9
    got = changes.group(store, w, [r for r in rows if r["file"] == "m.py"], cfg)
    assert sum(len(g.members) for g in got) == 9 and max(g.lines for g in got) <= 9 and all(g.beside for g in got)


def test_after_one_change_the_others_follow_the_code_without_the_model(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    changes.solve(store, gw, cfg, w)
    first = next(v for v in changes.listing(store, w) if _names(v) == ["u1", "u2"])
    second = next(v for v in changes.listing(store, w) if _names(v) == ["u3"])
    asked = len(model.prompts)
    fixes.apply_fix(store, w, first["id"], cfg, gw=gw)
    now = {v["id"]: v for v in changes.listing(store, w)}
    assert first["id"] not in now and now[second["id"]]["status"] == "proposed" and now[second["id"]]["recheck"] and len(model.prompts) == asked
    fp = second["problems"][0]["fingerprint"]
    at = index.where(store, Finder(w), fp)
    assert (at.state, (w / "m.py").read_text().split("\n")[at.start - 1]) == (SAME, "    u3 = 3")       # due righe più su
    fixes.apply_fix(store, w, second["id"], cfg, gw=gw)
    assert (w / "m.py").read_text() == "def one(a):\n    return a\n\n\ndef two(a):\n    return a\n"
    _review(w, cfg, store, model)
    assert [p["rule_id"] for p in store.problems() if p["file"] == "m.py"] == []


def test_a_change_by_hand_on_the_same_code_makes_the_proposal_stale_and_it_is_redone(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    changes.solve(store, gw, cfg, w)
    two = next(v for v in changes.listing(store, w) if _names(v) == ["u3"])
    text = (w / "m.py").read_text()
    (w / "m.py").write_text(text.replace("    u3 = 3\n    return a", "    u3 = 3\n    print(a)\n    return a"))
    v = next(v for v in changes.listing(store, w) if v["id"] == two["id"])
    assert v["status"] == "stale" and "cambiato" in v["reason"]
    with pytest.raises(ValueError, match="non si puo' applicare"):
        fixes.apply_fix(store, w, two["id"], cfg, force=True, commit=False)
    (w / "m.py").write_text(text)
    assert next(v for v in changes.listing(store, w) if v["id"] == two["id"])["status"] == "proposed"      # la modifica a mano è stata tolta: vale di nuovo
    (w / "m.py").write_text(text.replace("    u3 = 3\n    return a", "    u3 = 3\n    print(a)\n    return a"))
    out = changes.solve(store, gw, cfg, w)
    assert len(out["redone"]) == 1 and "print(a)" in model.prompts[-1] and "earlier version" in model.prompts[-1]
    fixes.apply_fix(store, w, out["redone"][0], cfg, gw=gw, commit=False)
    assert "u3" not in (w / "m.py").read_text() and "print(a)" in (w / "m.py").read_text()
    assert store.get_fix(two["id"])["status"] == "replaced"


def test_the_person_gives_indications_leaves_a_problem_out_or_rejects(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    changes.solve(store, gw, cfg, w)
    one = next(v for v in changes.listing(store, w) if _names(v) == ["u1", "u2"])
    a = changes.revise(store, gw, cfg, w, one["id"], "lascia un commento al posto della riga")
    assert "1. lascia un commento" in model.prompts[-1] and a.replaces == one["id"] and a.guidance == ["lascia un commento al posto della riga"]
    left = next(p["fingerprint"] for p in one["problems"] if "`u2`" in p["message"])
    b = changes.revise(store, gw, cfg, w, a.fix_id, "corto", without=[left])
    assert "2. corto" in model.prompts[-1] and b.members == [p["fingerprint"] for p in one["problems"] if p["fingerprint"] != left]
    changes.reject(store, b.fix_id, "non mi piace")
    assert store.get_fix(b.fix_id)["reason"] == "non mi piace"
    out = changes.solve(store, gw, cfg, w)                                                            # u2 era rimasto senza proposta, u1 è stato rifiutato
    assert [json.loads(store.get_fix(i)["members"]) for i in out["proposed"]] == [[left]]
    assert changes.solve(store, gw, cfg, w, again=True)["proposed"]


def test_the_model_asks_for_code_it_was_not_shown_and_may_change_it(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    cfg["llm"]["context"]["enabled"] = True
    f = next(r for r in changes.pending(store, cfg) if r["file"] == "n.py")
    model.script = [{"need": ["m.py:two", "nessuno"]},
                    {"explanation": "sposto", "edits": [{"file": "n.py", "old": "    u4 = 4\n", "new": ""}, {"file": "m.py", "old": "def two(a):\n", "new": "def two(a):  # vista\n"}]}]
    p = fixes.propose_fix(store, gw, cfg, w, f)
    assert p.files == ["m.py", "n.py"] and "def two(a)" in model.prompts[-1] and "Not in the project: nessuno." in model.prompts[-1]


def test_a_problem_the_model_does_not_find_any_more_is_said_not_invented(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    model.script = [{"explanation": "", "edits": [], "not_solved": [{"problem": 1, "why": "già tolto"}]}]
    with pytest.raises(fixes.NoProblem, match="già tolto"):
        fixes.propose_fix(store, gw, cfg, w, next(r for r in changes.pending(store, cfg) if r["file"] == "n.py"))


def test_identity_follows_the_problem_and_two_equal_lines_are_two_problems(work):
    w, cfg, store, model, gw = work
    twin = "def a(x):\n    dead = 1\n    return x\n\n\ndef b(x):\n    dead = 1\n    return x\n"
    (w / "n.py").write_text(twin)
    _review(w, cfg, store, model)
    fps = {p["symbol"]: p["fingerprint"] for p in store.problems() if p["file"] == "n.py"}
    assert set(fps) == {"a", "b"} and len(set(fps.values())) == 2
    store.mark(fps["b"], "false_positive")
    (w / "n.py").write_text("import os\n\nprint(os)\n\n\n" + twin.replace("    dead = 1\n", "", 1))      # tolto il primo, il secondo è salito
    out = _review(w, cfg, store, model)
    left = [f for f in out.findings if f.file == "n.py"]
    assert [(f.fingerprint, f.status) for f in left] == [(fps["b"], "false_positive")]
    assert {p["symbol"]: p["alive"] for p in store.problems(alive=False) if p["file"] == "n.py"} == {"a": 0, "b": 1}


def test_a_problem_marked_fixed_that_is_still_there_comes_back(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    fp = next(p["fingerprint"] for p in store.problems() if p["file"] == "n.py")
    store.mark(fp, "fixed")
    f = next(f for f in _review(w, cfg, store, model).findings if f.fingerprint == fp)
    assert f.status == "open" and f.extra["returned"]


def test_the_fixes_level_runs_alone_on_the_problems_of_earlier_reviews(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    out = _review(w, cfg, store, model, steps=("fixes",))
    assert len(out.fixes["proposed"]) == 3 and not out.runs


def test_a_change_that_solves_only_some_problems_is_partial_and_the_others_stay_open(work, monkeypatch):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    changes.solve(store, gw, cfg, w)
    row = next(v for v in changes.listing(store, w) if _names(v) == ["u1", "u2"])
    first, second = (p["fingerprint"] for p in row["problems"])
    members = [{**store.finding_by_fp(fp), "source": "llm:simplicity"} for fp in (first, second)]

    def says(*verdicts):
        left = list(verdicts)

        def recheck(gw_, f, diff, units, checks):
            checks.append({"name": "problema risolto", "ok": left[0], "detail": "", "problems": [f["fingerprint"]]})
            return left.pop(0)
        monkeypatch.setattr(fixes, "_llm_recheck", recheck)
        return fixes.verify_fix(w, cfg, members, {"m.py": ONE}, {}, "", gw, [])
    assert says(False, False)[0] == "failed"
    status, checks = says(True, False)
    assert status == "partial"
    store.update_fix(row["id"], verification=status, checks=checks)
    assert [p["solved"] for p in next(v for v in changes.listing(store, w) if v["id"] == row["id"])["problems"]] == [True, False]
    fixes.apply_fix(store, w, row["id"], cfg, gw=gw)
    assert [store.finding_state(fp) is not None and store.finding_state(fp)["status"] for fp in (first, second)] == ["fixed", False]


def test_a_false_problem_gets_no_edit_not_even_a_comment(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    f = next(r for r in changes.pending(store, cfg) if r["file"] == "n.py")
    edit = {"file": "n.py", "old": "    u4 = 4\n", "new": "    u4 = 4  # va bene così\n"}
    model.script = [{"explanation": "chiarisco", "edits": [edit]},
                    {"check": [{"problem": 1, "why": "la riga serve", "exists": False}], "explanation": "", "edits": [edit]}]
    with pytest.raises(fixes.NoProblem, match="la riga serve"):
        fixes.propose_fix(store, gw, cfg, w, f)
    assert "change only comments" in model.prompts[-1]
    assert store.finding_by_fp(f["fingerprint"])["extra"]["judge"]["reason"] == "la riga serve"


def test_uncertain_and_wide_ones_are_left_to_the_person_and_several_are_written_together(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    cfg["fixes"]["workers"] = 4
    rows = changes.pending(store, cfg)
    store.judged(rows[0]["fingerprint"], {"verdict": "uncertain", "confidence": .5, "reason": "non si vede", "work": "spot"})
    store.judged(rows[1]["fingerprint"], {"verdict": "confirm", "severity": "low", "confidence": .9, "reason": "vera", "work": "wide"})
    out = changes.solve(store, gw, cfg, w)
    assert out["left"] == {"unread": 0, "uncertain": 1, "outside": 0, "wide": 1} and len({*out["proposed"]}) == len(out["proposed"]) and not out["failed"]
    assert {r["fingerprint"] for r in changes.pending(store, cfg)} == {r["fingerprint"] for r in rows[:2]}
    assert changes.solve(store, gw, cfg, w, wide=True)["left"]["wide"] == 0


def test_who_reads_the_registry_does_not_stop_who_writes_it_from_another_process(tmp_path):
    for n in ("a", "b"):
        (tmp_path / n).mkdir()
    one = Store(tmp_path / "a")
    for _ in range(3):
        one.start_review("all")
    half_read = one.db.execute("SELECT * FROM review")
    half_read.fetchone()
    one.keep_source("un testo scritto e basta")
    code = ("import sys; from pathlib import Path; from aigit.store import Store; s = Store(Path(sys.argv[1])); s.db.execute('PRAGMA busy_timeout=500'); "
            "print(s.start_review('all'))")
    got = subprocess.run([sys.executable, "-c", code, str(tmp_path / "a")], capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "4", got.stderr[-500:]
    half_read.close()
    one.close()


def test_many_can_open_a_new_registry_at_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    for i in range(6):
        repo = tmp_path / str(i)
        repo.mkdir()
        with ThreadPoolExecutor(8) as ex:
            for s in ex.map(lambda _, r=repo: Store(r), range(8)):
                s.close()


def test_what_nobody_read_again_is_read_before_it_is_corrected(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    for row in changes.pending(store, cfg):                                  # come se le avesse dette il modello
        store.db.execute("UPDATE finding SET source='llm:errors' WHERE fingerprint=?", (row["fingerprint"],))
        store.db.execute("UPDATE problem SET source='llm:errors' WHERE fingerprint=?", (row["fingerprint"],))
    rows = changes.pending(store, cfg)
    cfg["fixes"]["read_first"] = False
    out = changes.solve(store, gw, cfg, w)
    assert out["left"]["unread"] == len(rows) and not out["proposed"] and not model.prompts
    from aigit import reread
    seen, real = [], reread.reread

    def read(store_, gw_, cfg_, repo_, found, **kw):
        seen.extend(f["fingerprint"] for f in found)
        for i, f in enumerate(found):
            store_.judged(f["fingerprint"], {"verdict": "confirm" if i else "uncertain", "severity": "low", "confidence": .9, "reason": "r", "work": "spot", "checked": "one"})
    reread.reread = read
    try:
        cfg["fixes"]["read_first"] = True
        out = changes.solve(store, gw, cfg, w)
    finally:
        reread.reread = real
    assert sorted(seen) == sorted(f["fingerprint"] for f in rows) and out["left"]["uncertain"] == 1 and out["left"]["unread"] == 0 and out["proposed"]


def test_a_proposal_made_before_a_check_existed_is_tried_again_and_written_again_if_it_fails(work, monkeypatch):
    from aigit import fixes, worse
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    made = changes.solve(store, gw, cfg, w)["proposed"]
    for i in made:                                          # come se il modello avesse trovato il problema, prima del controllo nuovo
        store.update_fix(i, verification="partial", checks=[{"name": "problema risolto", "ok": True, "detail": "secondo parere del modello: resolved"}])
    monkeypatch.setattr(fixes, "reverify", lambda store, gw, repo, i, cfg, graph=None, missing=False: (
        store.update_fix(i, verification=(v := "failed" if i == made[0] else "verified"), checks=[{"name": worse.NAME, "ok": v != "failed", "detail": "perde un valore"}]), v)[1])
    model.prompts.clear()
    out = changes.solve(store, gw, cfg, w)
    assert out["checked"] == made[1:] and len(out["redone"]) == 1 and not out["proposed"]
    assert "perde un valore" in model.prompts[0]
    assert store.get_fix(made[0])["status"] == "replaced"
    assert not changes.solve(store, gw, cfg, w)["redone"]


def test_a_problem_recognised_as_false_takes_its_part_out_of_the_proposal(work):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    changes.solve(store, gw, cfg, w)
    both, alone = (next(v for v in changes.listing(store, w) if _names(v) == n) for n in (["u1", "u2"], ["u3"]))
    fp = {re.search(r"`(u\d)`", p["message"]).group(1): p["fingerprint"] for v in (both, alone) for p in v["problems"]}
    for name in ("u1", "u3"):
        store.mark(fp[name], "false_positive", "falso allarme: serve altrove")
    changes.sync(store, w)
    assert store.get_fix(alone["id"])["status"] == "obsolete" and "serve altrove" in store.get_fix(alone["id"])["reason"]
    assert store.get_fix(both["id"])["status"] == "stale" and "1 dei suoi 2" in store.get_fix(both["id"])["reason"]
    redone = changes.solve(store, gw, cfg, w)["redone"]
    assert len(redone) == 1 and json.loads(store.get_fix(redone[0])["members"]) == [fp["u2"]]


def test_one_unexpected_error_does_not_stop_the_others_and_three_in_a_row_do(work, monkeypatch):
    w, cfg, store, model, gw = work
    _review(w, cfg, store, model)
    real, left = fixes.propose_fix, ["once"]

    def propose(*a, **kw):
        if left:
            left.pop()
            raise RuntimeError("si rompe")
        return real(*a, **kw)
    monkeypatch.setattr(fixes, "propose_fix", propose)
    out = changes.solve(store, gw, cfg, w)
    assert [f["why"] for f in out["failed"]] == ["RuntimeError: si rompe"] and out["proposed"] and "stopped" not in out
    left.extend(["sempre"] * 9)
    _ = [store.judged(r["fingerprint"], {"verdict": "confirm", "severity": "low", "confidence": .9, "reason": "vera", "work": "spot"}) for r in changes.pending(store, cfg)]
    again = changes.solve(store, gw, cfg, w, again=True)
    assert all("si rompe" in f["why"] for f in again["failed"])


def test_proposed_tests_are_saved_by_many_at_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from aigit import testgen
    s = Store(tmp_path)
    with ThreadPoolExecutor(8) as ex:
        ids = list(ex.map(lambda n: (testgen.save_proof(s, n, "a.py", "f", "t.py", "x", "m", []), s.fixes(), testgen.listing(s))[0], range(200)))
    assert len(set(ids)) == 200 and len(testgen.listing(s)) == 200
    s.close()
