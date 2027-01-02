"""Una correzione si prova: il problema dimostrato con un test, i test che la riguardano, i nomi che toglie, il rimedio da sola."""
import subprocess

import pytest

from aigit import fixes, languages, lostnames, testgen, bench
from aigit.config import load
from aigit.graph import CodeGraph
from aigit.store import Store

CALC = "def half(n):\n    return n // 2\n\n\ndef use(n):\n    return half(n) + 1\n"
GOOD = "    return n / 2\n"
PROOF = "from calc import half\n\n\ndef test_half():\n    assert half(3) == 1.5\n"


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "p"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text(CALC)
    (repo / "tests" / "test_calc.py").write_text("from calc import use\n\n\ndef test_use():\n    assert use(4) == 3\n")
    (repo / "tests" / "test_other.py").write_text("def test_other():\n    assert False\n")
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *a], cwd=repo, check=True)
    yield repo
    bench.clear()


class Model:
    """Risponde alla correzione, alla prova e al secondo parere con le risposte date, in ordine."""
    def __init__(self, fixes_, proofs):
        self.fixes, self.proofs, self.asked, self.blind = list(fixes_), list(proofs), [], []

    def available(self, role):
        return True, ""

    def complete_json(self, role, system, user, validate, *, lens="", **kw):
        self.asked.append((lens, user))
        if lens == "explain":                                  # chi spiega le righe vecchie, poi il confronto
            said = {"points": self.blind.pop(0), "verdict": "bad"} if "<patch>" in user and self.blind else {"points": [], "verdict": "good"}
            return validate({"lines": [], **said}), self
        if lens == "worse":
            return validate({"kinds": []}), self
        if lens == "fixcheck":
            return validate({"verdict": "resolved", "reason": "ok"}), self
        return validate((self.proofs if lens == "proof" else self.fixes).pop(0)), self

    model = "finto"


def edit(new, old="    return n // 2\n"):
    return {"check": [{"problem": 1, "exists": True}], "explanation": "x", "edits": [{"file": "calc.py", "old": old, "new": new}]}


def run(repo, fixes_, proofs, blind=()):
    from aigit.models import Finding, Severity
    store, cfg, gw = Store(repo), load(repo), Model(fixes_, proofs)
    gw.blind = list(blind)
    cfg["analyzers"] = {}
    f = Finding("llm:errors", "half", "bug", Severity.MEDIUM, "half arrotonda", "calc.py", 2, 2, extra={"lens": "errors"})
    f.fingerprint = "f1"
    rid = store.start_review("x")
    store.add_finding(rid, f, False)
    try:
        return fixes.propose_fix(store, gw, cfg, repo, store.finding_by_fp("f1"), graph=CodeGraph(repo)), gw, store
    finally:
        store.db.commit()


def checks(p):
    return {c["name"]: c["ok"] for c in p.checks}


def test_a_problem_shown_by_a_test_makes_the_fix_verified(project):
    p, _, store = run(project, [edit(GOOD)], [{"content": PROOF}])
    assert p.verification == "verified" and checks(p)["problema dimostrato"] is True and checks(p)["test"] is True
    assert (project / "calc.py").read_text() == CALC                              # il progetto non e' stato toccato
    [t] = testgen.listing(store)
    with pytest.raises(ValueError, match="prima applica"):
        testgen.accept(store, project, t["id"])
    fixes.apply_fix(store, project, p.fix_id, load(project))
    assert (project / testgen.accept(store, project, t["id"])).read_text() == PROOF


def test_a_fix_that_breaks_the_projects_tests_is_written_again_by_itself(project):
    p, gw, _ = run(project, [edit("    return n * 9\n"), edit(GOOD)], [{"content": PROOF}])
    assert p.verification == "verified" and "NOT good" in [u for lens, u in gw.asked if lens == "fix"][1] and "test_use" in [u for lens, u in gw.asked if lens == "fix"][1]


def test_a_test_that_passes_on_the_old_code_shows_nothing_and_the_model_may_say_there_is_no_problem(project):
    weak = {"content": "from calc import half\n\n\ndef test_half():\n    assert half(4) == 2\n"}
    with pytest.raises(fixes.NoProblem, match="intera"):
        run(project, [edit(GOOD)], [weak, {"not_a_problem": "la divisione intera e' voluta"}])
    store = Store(project)
    assert store.finding_by_fp("f1")["extra"]["judge"]["verdict"] == "refute"


def test_a_fix_that_takes_away_a_name_still_used_fails(project):
    (project / "page.js").write_text("const show = (e) => e;\nfunction a() { show(1); }\nfunction b() { other(2); }\n")
    was = {"page.js": (project / "page.js").read_text()}
    assert lostnames.lost(project, was, {"page.js": "function a() { show(1); }\nfunction b() { other(2); }\n"}) == ["show (page.js, riga 1)"]
    assert lostnames.lost(project, was, {"page.js": "const show = (e) => e;\nfunction b() { show(2); }\n"}) == []
    gone = CALC.replace("def use(n):\n    return half(n) + 1\n", "")
    assert lostnames.lost(project, {"calc.py": CALC}, {"calc.py": gone}) == ["use (tests/test_calc.py)"]


def test_the_bench_holds_the_new_files_git_does_not_know_yet_and_not_the_ignored_ones(project):
    (project / "fresh.py").write_text("z = 1\n")
    (project / ".gitignore").write_text("*.log\n")
    (project / "x.log").write_text("x")
    with bench.borrow(project, load(project)) as b:
        assert (b.tmp / "fresh.py").is_file() and not (b.tmp / "x.log").exists()


def test_a_change_whose_tests_failed_on_the_old_bench_is_tried_again(project):
    row = {"checks": '[{"name": "test", "ok": null, "detail": "questi test fallivano gia\' prima della correzione"}]'}
    assert fixes._bench_is_old(row) and not fixes._bench_is_old({"checks": row["checks"].replace('"ok"', '"v": %d, "ok"' % bench.VERSION)})


def test_the_bench_goes_back_to_the_project_and_keeps_the_persons_folders_out(project):
    cfg = load(project)
    with bench.borrow(project, cfg) as b:
        b.put("calc.py", "x = 1\n")
        b.put("new.py", "y = 1\n")
        home = b.env()["APPDATA"]
        assert home.startswith(str(b.root))
    (project / "calc.py").write_text(CALC + "\n")
    with bench.borrow(project, cfg) as again:
        assert again is b and (b.tmp / "calc.py").read_text() == CALC + "\n" and not (b.tmp / "new.py").exists()


def test_the_tests_about_a_file_are_found_by_who_imports_it(project):
    assert bench.related_tests(project, ["calc.py"], ["use"], 5) == ["tests/test_calc.py"]




def test_a_change_that_takes_away_what_the_old_line_was_for_is_written_again(project):
    lost = [{"line": 1, "purpose_kept": False, "who_is_right": "old", "why": "chi legge si aspetta un intero", "breaks": "riceve 1.5"}]
    p, gw, store = run(project, [edit("    return (n / 2) + 0\n"), edit(GOOD)], [{"content": PROOF}], blind=[lost])
    redo = [user for lens, user in gw.asked if lens == "fix"][1]
    assert "riceve 1.5" in redo and "+ 0" not in p.diff and p.verification == "verified"


def test_a_changed_value_brings_the_tests_of_the_functions_that_read_it():
    old = "KINDS = ('a',)\n\n\ndef kinds():\n    return KINDS\n\n\ndef other():\n    return 1\n"
    assert set(languages.of("x.py").touched(old, old.replace("('a',)", "('a', 'b')"))) == {"KINDS", "kinds"}
    assert languages.of("x.py").touched(old, old.replace("return 1", "return 2")) == ["other"]


def test_a_script_that_names_the_project_by_its_full_path_writes_in_the_copy(project):
    """Un percorso fisso dentro uno script non porta la prova a scrivere nel progetto vero, con qualunque barra; una cartella dal nome simile resta com'e'."""
    full = str(project)
    (project / "out.txt").write_text("vero")
    (project / "dump.py").write_text(f"def dump():\n    open({(full + '/out.txt').replace(chr(92), '/')!r}, 'w').write('finto')\n\n\nNEAR = {full + '-copia'!r}\nBACK = {full!r}\n")
    for a in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "y"]):
        subprocess.run(["git", *a], cwd=project, check=True)
    cfg = load(project)
    with bench.borrow(project, cfg) as b:
        b.put("tests/test_dump.py", f"import dump\n\n\ndef test_dump():\n    dump.dump()\n    assert dump.NEAR == {full + '-copia'!r}\n    assert open(dump.BACK + '/out.txt').read() == 'finto'\n")
        ok, _, out = bench.run_tests(b, cfg, ["tests/test_dump.py"], 60)
        assert ok, out
        assert (b.tmp / "out.txt").read_text() == "finto"
    assert (project / "out.txt").read_text() == "vero"
