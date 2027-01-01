"""Correzioni in blocco: provate insieme, la colpevole perde la spunta da sola, niente si scrive finche' non lo dice la persona."""
import json
import subprocess

import pytest

from aigit import bench, bulk
from aigit import scope as scopemod
from aigit.cli import main
from aigit.config import load
from aigit.fixes import FixProposal
from aigit.store import Store

A = "import json\nfrom os import path, sep\nimport re\n\n\ndef f(x):\n    return f'ciao'\n\n\ndef g(x):\n    return re.sub('a', 'b', x)\n"
B = "import json\n\n\ndef h():\n    return 1\n"
TEST_A = "import a\n\n\ndef test_f():\n    assert a.f(1) == 'ciao'\n"
# il test legge il file: la riga tolta lo rompe anche se per lo strumento e' sicura
TEST_B = "import b\n\n\ndef test_h():\n    assert b.h() == 1 and 'import json' in open(b.__file__).read()\n"


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "p"
    (repo / "tests").mkdir(parents=True)
    for name, text in {"a.py": A, "b.py": B, "tests/test_a.py": TEST_A, "tests/test_b.py": TEST_B, "tests/test_gia_rotto.py": "import a\n\n\ndef test_no():\n    assert a is None\n"}.items():
        (repo / name).write_bytes((text.replace("\n", "\r\n") if name == "a.py" else text).encode())
    (repo / ".gitignore").write_text(".aigit/\n")
    for a in (["init", "-q"], ["config", "core.autocrlf", "false"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *a], cwd=repo, check=True)
    yield repo
    bench.clear()


def found(repo, **kw):
    cfg = load(repo)
    cfg["bulk"].update(kw)
    store = Store(repo)
    return cfg, store, bulk.find(repo, cfg, store, scopemod.build(repo, "all"))


def test_the_one_that_breaks_a_test_loses_its_tick_and_the_others_are_written_together(project):
    cfg, store, d = found(project)
    off = [x for x in d["items"] if not x["on"]]
    assert [(x["file"], x["rule"]) for x in off] == [("b.py", "F401")] and "test_h" in off[0]["why"]
    assert {x["message"].split(" ")[0] for x in d["items"] if x["file"] == "a.py"} == {"`json`", "`os.path`", "Import", "f-string"}
    assert d["tried"]["state"] == "passed" and any("test_no" in t for t in d["tried"]["already_failing"])
    assert (project / "a.py").read_bytes() == A.replace("\n", "\r\n").encode()                       # finora niente di scritto
    r = bulk.apply(project, cfg, store)
    assert r["applied"] == 4 and r["files"] == ["a.py"]
    assert (project / "a.py").read_bytes().decode() == "import re\r\n\r\n\r\ndef f(x):\r\n    return 'ciao'\r\n\r\n\r\ndef g(x):\r\n    return re.sub('a', 'b', x)\r\n"
    assert (project / "b.py").read_text() == B
    again = bulk.find(project, cfg, store, scopemod.build(project, "all"))
    assert [(x["file"], x["on"]) for x in again["items"]] == [("b.py", False)] and "test_h" in again["items"][0]["why"]      # ricordata


def test_an_unticked_one_stays_out_and_a_changed_file_stops_everything(project):
    cfg, store, d = found(project)
    one = next(x["id"] for x in d["items"] if "`os.path`" in x["message"])
    assert "`os.path`" in next(x["message"] for x in d["items"] if x["id"] == one) and "`os.sep`" in next(x["message"] for x in d["items"] if x["id"] == one)
    bulk.choose(project, [one], False)
    (project / "a.py").write_text(A + "# cambiato\n")
    with pytest.raises(ValueError, match="a.py"):
        bulk.apply(project, cfg, store)
    (project / "a.py").write_bytes(A.replace("\n", "\r\n").encode())
    bulk.apply(project, cfg, store)
    assert (project / "a.py").read_bytes().decode().startswith("import re\r\nfrom os import path, sep\r\n\r\n\r\ndef f")


def test_one_without_proof_needs_to_be_wanted(project):
    cfg, store, d = found(project)
    bulk.choose(project, [next(x["id"] for x in d["items"] if x["file"] == "b.py")], True)
    with pytest.raises(ValueError, match="test_h"):
        bulk.apply(project, cfg, store)
    assert bulk.apply(project, cfg, store, force=True)["applied"] == 5


def test_a_name_another_file_takes_is_not_taken_away(project):
    (project / "c.py").write_text("from a import json\n\nprint(json)\n")
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    _, _, d = found(project, tests="never")
    off = [x for x in d["items"] if not x["on"]]
    assert [x["message"].split(" ")[0] for x in off] == ["`json`"] and "c.py" in off[0]["why"]


def test_a_verified_change_of_the_model_goes_in_with_the_formal_ones(project):
    store = Store(project)
    new = A.replace("    return re.sub('a', 'b', x)", "    return x.replace('a', 'b')")
    fid = store.add_fix(None, "fp", "a.py", 11, FixProposal(explanation="senza re", files=["a.py"], base={"a.py": store.keep_source(A)}, result={"a.py": store.keep_source(new)},
                                                          members=["fp"], verification="verified"))
    cfg, store, d = found(project)
    assert [x["fix"] for x in d["items"] if x["kind"] == "proved"] == [fid]
    assert bulk.apply(project, cfg, store)["applied"] == 5
    text = (project / "a.py").read_text()
    assert "x.replace" in text and "json" not in text and store.get_fix(fid)["status"] == "applied"


def test_the_commands(project, capsys):
    run = lambda *a: (main(["--repo", str(project), "bulk", *a, "--json"]), json.loads(capsys.readouterr().out))            # noqa: E731
    code, d = run("find")
    assert code == 0 and d["found"] == 5 and d["ticked"] == 4 and len(d["unticked"]) == 1
    assert run("off", "F401")[1]["ticked"] == 2
    code, r = run("apply", "--no-commit")
    assert code == 0 and r["applied"] == 2 and r["committed"] is False
    assert run("apply")[0] == 1


def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def test_each_rule_gets_its_own_commit_and_what_was_staged_stays_staged(project):
    git(project, "config", "user.name", "t")
    git(project, "config", "user.email", "t@t")
    cfg, store, d = found(project)
    cfg["fixes"]["commit_footer"] = "Signed: me"
    (project / "other.txt").write_text("mio\n")
    git(project, "add", "other.txt")
    r = bulk.apply(project, cfg, store, commit=True)
    subjects = git(project, "log", "--format=%s", "-n", str(len(r["commits"]))).splitlines()
    assert len(r["commits"]) == 2 and any("unused-import (F401), 2 corrections" in x for x in subjects), subjects
    assert subjects and any("F541" in x for x in subjects)
    assert "Signed: me" in git(project, "log", "-1", "--format=%B") and git(project, "show", "--name-only", "--format=", "HEAD").split() == ["a.py"]
    assert git(project, "status", "--porcelain").split() == ["A", "other.txt"]
    assert "json" not in (project / "a.py").read_text() and "return 'ciao'" in (project / "a.py").read_text()


def test_a_file_with_changes_of_the_person_is_never_committed_with_a_correction(project):
    (project / "a.py").write_text(A + "# mio\n")
    cfg, store, d = found(project)
    with pytest.raises(ValueError, match="a.py"):
        bulk.apply(project, cfg, store, commit=True)
    assert (project / "a.py").read_text() == A + "# mio\n"


def test_a_rule_that_only_seems_safe_never_enters_the_set(project):
    grows = "def f():\n    xs = [1, 2]\n    for x in list(xs):\n        add(xs, x)\n"
    (project / "a.py").write_text(grows)
    _, _, d = found(project, ruff_rules="PERF101")
    assert not [x for x in d["items"] if x["rule"] == "PERF101"]
    _, _, d = found(project, ruff_rules="PERF101", skip_rules="")
    assert [x for x in d["items"] if x["rule"] == "PERF101"]
