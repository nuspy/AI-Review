"""Strutture ripetute: le quattro forme, il giudizio del modello, la modifica che le riunisce."""
import json
import re
from dataclasses import replace

import pytest

from aigit import changes
from aigit import scope as scopemod
from aigit.analyzers.patterns import Patterns
from aigit.llm import LlmGateway
from aigit.pipeline import run_review
from aigit.store import Store
from test_llm import _sh, configure

LOADER = '''def load_{n}(path):
    """Legge {n}."""
    found = []
    with open(path, encoding="utf-8") as src:
        for line in src:
            line = line.strip()
            if line and not line.startswith("#"):
                name, _, value = line.partition("=")
                found.append((name.strip(), value.strip()))
    return sorted(found)
'''
CHAIN = "def route(path):\n    if path == '/a0':\n        return 0\n" + "".join(f"    elif path == '/a{i}':\n        return {i}\n" for i in range(1, 9)) + "    return None\n"
FAMILY = "".join(f"class {n}:\n    def start(self):\n        return '{n}'\n\n    def stop(self):\n        return 1\n\n    def status(self):\n        return 2\n\n\n" for n in ("Mail", "Phone"))
CLUMP = "".join(f"def draw_{i}(left, top, width, height, color):\n    return left + {i}\n\n\n" for i in range(5))


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "w"
    w.mkdir()
    (w / "one.py").write_text(LOADER.format(n="hosts"))
    (w / "two.py").write_text("import os\n\n\n" + LOADER.format(n="users").replace("found", "rows").replace('"#"', '";"'))
    (w / "web.py").write_text(CHAIN)
    (w / "workers.py").write_text(FAMILY)
    (w / "draw.py").write_text(CLUMP)
    (w / "other.py").write_text("def total(rows):\n    out = 0\n    for r in rows:\n        if r.ok and r.price > 0:\n            out += r.price * r.count\n        elif r.refund:\n            out -= r.refund\n        else:\n            raise ValueError(r)\n    return round(out, 2)\n")
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    _sh(w, "config", "core.autocrlf", "false")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "inizio")
    return w


def _found(w, scope=None):
    run = Patterns({"exclude": []}).analyze(scope or scopemod.build(w, "all"))
    assert not run.error, run.error
    return {f.rule_id: f for f in run.findings}


def test_the_four_forms_are_found_whatever_the_names(work):
    got = _found(work)
    assert set(got) == {"similar", "dispatch", "family", "clump"}
    places = {k: [p["symbol"] for p in f.extra["pattern"]["places"]] for k, f in got.items()}
    assert places["similar"] == ["load_hosts", "load_users"] and places["family"] == ["Mail", "Phone"] and len(places["clump"]) == 5
    assert "9 rami che confrontano «path»" in got["dispatch"].message


def test_a_review_of_one_file_still_compares_it_with_the_whole_project(work):
    got = _found(work, replace(scopemod.build(work, "all"), files=["two.py"]))
    assert set(got) == {"similar"} and got["similar"].file == "two.py" and got["similar"].extra["places"][0]["file"] == "one.py"


class Model:
    def __init__(self):
        self.asked, self.fix = [], ""

    def __call__(self, url, headers, body, timeout):
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        out = []
        if "software architect" in system:
            self.asked.append(user)
            out = [{"n": int(n), "worth": k == "similar", "pattern": "funzione comune", "what": "leggono righe nome=valore; cambia il segno del commento",
                    "plan": "load_pairs(path, mark) in one.py", "why": "un posto solo da correggere"} for n, k in re.findall(r"Group (\d+) \((\w+)\)", user)]
        elif "senior engineer fixing" in system:
            self.fix = user
            one, two = LOADER.format(n="hosts"), LOADER.format(n="users").replace("found", "rows").replace('"#"', '";"')
            out = {"explanation": "una sola", "edits": [
                {"file": "one.py", "old": one, "new": one.replace("load_hosts(path)", "load_pairs(path, mark='#')").replace('"#"', "mark") + "\n\ndef load_hosts(path):\n    return load_pairs(path)\n"},
                {"file": "two.py", "old": "import os\n\n\n" + two, "new": "from one import load_pairs\n\n\ndef load_users(path):\n    return load_pairs(path, ';')\n"}]}
        elif "verify whether a patch" in system:
            out = {"verdict": "resolved", "confidence": 1, "reason": "unite"}
        return {"model": "finto", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {}}


def test_the_model_judges_them_and_one_change_joins_all_the_places(work, tmp_path):
    cfg = configure(work, tmp_path)
    cfg["fixes"]["run_tests"] = "never"
    store, model = Store(work), Model()
    out = run_review(store, scopemod.build(work, "all"), cfg, with_deps=False, llm_transport=model, steps=("static", "model"))
    got = {f.rule_id: f for f in out.findings if f.source == "patterns"}
    assert out.llm["patterns"]["explained"] == 4 and len(model.asked) == 1
    assert "Pattern: funzione comune" in got["similar"].message and "Meglio lasciarlo così" in got["clump"].message and got["clump"].severity.label == "info"
    res = changes.solve(store, LlmGateway(cfg, store, transport=model), cfg, work, review_id=out.review_id, fingerprints=[got["similar"].fingerprint])
    assert "Apply the pattern to ALL the places" in model.fix and "def load_users" in model.fix and "def load_hosts" in model.fix
    row = store.latest_fix(got["similar"].fingerprint)
    assert res and sorted(json.loads(row["files"])) == ["one.py", "two.py"]
    store.close()


def test_a_group_the_model_does_not_explain_is_told(work, tmp_path, monkeypatch):
    from aigit import runs
    model, heard = Model(), []

    def only_the_first(url, headers, body, timeout):
        said = model(url, headers, body, timeout)
        got = json.loads(said["choices"][0]["message"]["content"])
        if isinstance(got, list) and len(got) > 1:
            said["choices"][0]["message"]["content"] = json.dumps(got[0])
        return said
    store = Store(work)
    out = run_review(store, scopemod.build(work, "all"), configure(work, tmp_path), with_deps=False, llm_transport=only_the_first, steps=("static", "model"), on_event=heard.append)
    store.close()
    failed = out.llm["patterns"]["failed"]
    assert failed and "manca la risposta" in failed[0]["why"]
    told = [runs.packet(e) for e in heard if e.get("not_explained") and e["event"] == "pattern"]
    assert told and told[0]["not_explained"]["symbols"] == failed[0]["symbols"]


def test_a_search_is_not_the_last_review(work, tmp_path):
    from aigit import structure
    cfg, store = configure(work, tmp_path), Store(work)
    full = run_review(store, scopemod.build(work, "all"), cfg, with_deps=False, with_llm=False, steps=("static",))
    run_review(store, scopemod.build(work, "all"), structure.only(cfg, "patterns"), with_llm=False, steps=("static",))
    assert store.latest_review()["id"] == full.review_id
    store.close()


def test_the_list_also_holds_a_pattern_the_model_advised_reading_the_code(work, tmp_path):
    from aigit import index, structure
    from aigit.models import Finding, Severity
    store = Store(work)
    out = run_review(store, scopemod.build(work, "all"), configure(work, tmp_path), with_deps=False, with_llm=False, steps=("static",))
    f = Finding("llm:patterns", "patterns", "pattern", Severity.LOW, "due classi con gli stessi passi", "workers.py", 1, 1, evidence="class Mail:",
                                                extra={"symbol": "Mail", "suggestion": "una base comune", "pattern": {"nome": "Template Method", "ruoli": []}})
    index.track(store, work, [f], out.review_id, set(), [])
    store.add_finding(out.review_id, f, False)
    got = [r for r in structure.listing(store, work, "patterns", every=True) if r["source"] == "llm:patterns"]
    store.close()
    assert [(r["kind"], r["answer"]["pattern"], r["answer"]["plan"]) for r in got] == [("read", "Template Method", "una base comune")]
