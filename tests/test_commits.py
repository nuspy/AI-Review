"""I commit di aigit: su un ramo a parte, uno per cambiamento, e annullabili uno per uno."""
from __future__ import annotations

import json
import subprocess
import time

import pytest

from aigit import bulk, commits
from aigit.cli import main
from aigit.config import load
from aigit.fixes import FixProposal, apply_fix
from aigit.store import Store

A = "def f():\n    return 1\n"


def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "p"
    (repo / "x").mkdir(parents=True)
    for rel in ("a.py", "b.py", "x/c.py"):
        (repo / rel).write_bytes(A.encode())
    (repo / ".gitignore").write_text(".aigit/\n")
    for a in (["init", "-q", "-b", "main"], ["config", "core.autocrlf", "false"], ["config", "user.name", "t"], ["config", "user.email", "t@t"], ["add", "."], ["commit", "-qm", "x"]):
        git(repo, *a)
    store = Store(repo)
    yield repo, load(repo), store
    store.close()


def propose(store, rel, new, old=A, line="f: return another number"):
    return store.add_fix(None, "fp-" + rel, rel, 1, FixProposal(explanation="Un altro numero, perche' il primo era sbagliato.", files=[rel], base={rel: store.keep_source(old)},
                                                               result={rel: store.keep_source(new)}, members=["fp-" + rel], verification="verified", commit_line=line))


def test_changes_go_on_a_branch_of_their_own_one_commit_each(project):
    repo, cfg, store = project
    main_head, day = git(repo, "rev-parse", "HEAD"), time.strftime("%Y-%m-%d")
    for rel, n in (("a.py", "2"), ("b.py", "3")):
        apply_fix(store, repo, propose(store, rel, A.replace("1", n)), cfg)
    assert git(repo, "branch", "--show-current") == f"aigit/{day}" and git(repo, "rev-parse", "main") == main_head
    assert git(repo, "rev-list", "--count", "main..HEAD") == "2"
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["b.py"]
    assert "perche' il primo era sbagliato" in git(repo, "log", "-1", "--format=%b")                    # il commit dice anche il perche'
    rows = commits.listing(repo, store)
    assert [(r["files"], r["state"], r["branch"]) for r in rows] == [(["b.py"], "here", f"aigit/{day}"), (["a.py"], "here", f"aigit/{day}")]
    git(repo, "switch", "-q", "main")
    assert {r["state"] for r in commits.listing(repo, store)} == {"elsewhere"}
    assert commits.go_to_branch(repo, cfg) == f"aigit/{day}"                                             # main e' fermo: si continua sul ramo di prima
    git(repo, "switch", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "altro lavoro")
    assert commits.go_to_branch(repo, cfg) == f"aigit/{day}-2"                                           # main e' andato avanti: un ramo che parte da li'
    cfg["fixes"]["commit_branch"] = ""
    git(repo, "switch", "-q", "main")
    assert commits.go_to_branch(repo, cfg) == "main"


def test_one_commit_is_undone_alone_and_its_problem_is_open_again(project, capsys):
    repo, cfg, store = project
    one, two = propose(store, "a.py", A.replace("1", "2")), propose(store, "b.py", A.replace("1", "3"))
    apply_fix(store, repo, one, cfg)
    apply_fix(store, repo, two, cfg)
    store.mark("fp-a.py", "fixed", "correzione")
    first = commits.listing(repo, store)[1]["commit"]
    (repo / "mio.txt").write_text("mio\n")
    git(repo, "add", "mio.txt")
    with pytest.raises(ValueError, match="in lista"):
        commits.undo(repo, cfg, store, first)
    git(repo, "commit", "-qm", "mio")
    assert main(["--repo", str(repo), "commits", "undo", first, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["undone"] == first and out["problems_open_again"] == 1
    assert (repo / "a.py").read_text() == A and "3" in (repo / "b.py").read_text()                        # solo quello
    assert store.finding_state("fp-a.py") is None and store.get_fix(one)["status"] == "discarded" and store.get_fix(two)["status"] == "applied"
    assert [r["state"] for r in commits.listing(repo, store)] == ["here", "undone"]
    with pytest.raises(ValueError, match="gia'"):
        commits.undo(repo, cfg, store, first)


def test_when_later_commits_changed_the_same_lines_it_says_which_and_changes_nothing(project):
    repo, cfg, store = project
    new = A.replace("1", "2")
    apply_fix(store, repo, propose(store, "a.py", new), cfg)
    apply_fix(store, repo, propose(store, "a.py", A.replace("1", "9"), old=new, line="f: nine"), cfg)
    last, first = commits.listing(repo, store)
    with pytest.raises(ValueError, match=last["commit"]):
        commits.undo(repo, cfg, store, first["commit"])
    assert "9" in (repo / "a.py").read_text() and git(repo, "status", "--porcelain") == ""


def test_a_rule_that_touches_many_files_is_divided_by_folder():
    item = lambda f: bulk.Item(id=f, kind="formal", tool="ruff", rule="F401", file=f, line=1, message="")            # noqa: E731
    items = [item(f"{d}/{i}.py") for d in ("one", "two") for i in range(3)]
    assert len(bulk._groups(items, 20)) == 1 and [len(g) for g in bulk._groups(items, 4)] == [3, 3]
