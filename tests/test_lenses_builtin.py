"""Le lenti predefinite: tutte leggibili, coerenti con il nome del file, con gravita' valide e con il contratto dei pattern."""
from pathlib import Path

import pytest

from aigit import config as cfgmod
from aigit.llm import lenses as lensmod
from aigit.models import Severity

ALL = {"simplicity", "security", "architecture", "logic", "patterns", "deployment", "libraries", "tests", "performance", "errors", "api"}


def test_all_builtin_lenses_load_and_match_their_file_names():
    cat = lensmod.load_lenses()
    assert set(cat) == ALL
    for p in lensmod.BUILTIN.glob("*.md"):
        assert p.stem == next(l.id for l in cat.values() if l.source == "predefinita" and (lensmod.BUILTIN / f"{l.id}.md") == p)


@pytest.mark.parametrize("lid", sorted(ALL))
def test_each_lens_is_well_formed(lid):
    l = lensmod.load_lenses()[lid]
    assert l.body.startswith("Focus:") and len(l.body) > 500
    assert l.max_severity in {s.label for s in Severity}
    assert Severity.parse(l.max_severity) >= Severity.MEDIUM
    assert "suggestion" in l.body                                                      # ogni lente chiede come correggere


def test_default_lenses_exist_and_only_security_blocks():
    cfg = cfgmod.load(Path("."))
    cat = lensmod.load_lenses()
    assert set(cfg["llm"]["lenses"]) <= set(cat)
    assert {l.id for l in cat.values() if l.blocking} == {"security"}


def test_patterns_lens_documents_the_pattern_contract_and_a_catalogue():
    body = lensmod.load_lenses()["patterns"].body
    for key in ('"nome"', '"ruoli"', '"prima"', '"dopo"'):
        assert key in body
    for pat in ("Strategy", "Factory", "Builder", "Observer", "Decorator", "Adapter", "Facade", "Template Method", "State",
                "Command", "Repository", "Dependency Injection"):
        assert pat in body


def test_a_project_lens_overrides_a_builtin_one(tmp_path):
    (tmp_path / ".aigit" / "lenses").mkdir(parents=True)
    (tmp_path / ".aigit" / "lenses" / "errors.md").write_text(
        "---\nid: errors\nname: Mia\ncategory: bug\nmax_severity: low\nblocking: false\n---\nFocus: la mia.\n", encoding="utf-8")
    l = lensmod.load_lenses(tmp_path)["errors"]
    assert l.name == "Mia" and l.source == "progetto" and l.max_severity == "low"


def test_enabling_every_lens_makes_one_call_per_lens_per_unit(tmp_path):
    from test_llm import FakeLlm, configure, review
    import subprocess
    w = tmp_path / "w"
    w.mkdir()
    (w / "app.py").write_text("def run(cmd):\n    return cmd\n")
    for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "one"]):
        subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)
    (w / "app.py").write_text("def run(cmd):\n    x = cmd\n    return x\n")
    subprocess.run(["git", "commit", "-qam", "two"], cwd=w, check=True, capture_output=True)
    cfg = configure(w, tmp_path, lenses=sorted(ALL), triage=False)
    fake = FakeLlm()
    out, _ = review(w, cfg, fake)
    calls = [c["system"] for c in fake.calls if "senior code reviewer" in c["system"]]
    assert out.llm["units"] == 1 and len(calls) == len(ALL) == len(ALL)
    focus = {s.split("Focus: ")[1].split(" ")[0] for s in calls}
    assert len(focus) >= 8                                                              # ogni lente porta le sue istruzioni, non tutte insieme
    assert all(s.count("Focus:") == 1 for s in calls)
