"""Cosa peggiora con una correzione: chi risponde vede le funzioni chiamate e chi legge i valori, e una seconda domanda distingue il danno dalla riparazione."""
from __future__ import annotations

import difflib
import subprocess

import pytest

from aigit import gitutil, worse
from aigit.graph import CodeGraph

STORE = "class Store:\n    def load(self):\n        return {}\n\n    def update(self, key, changes):\n        for k in ('name', 'url'):\n            if k in changes:\n                self.data[key][k] = changes[k]\n"
OTHER = "class Other:\n    def update(self, key, changes):\n        return None\n"
OLD = "def save(store, key, body):\n    store.load()\n    changes = {'name': body['name']}\n    store.update(key, changes)\n    keep(key, body['device'])\n\n\ndef keep(key, device):\n    return key, device\n"
NEW = OLD.replace("body['name']}\n", "body['name']}\n    changes['device'] = body['device']\n").replace("    keep(key, body['device'])\n", "")


class Model:
    def __init__(self, **weighed):
        self.weighed, self.asked = weighed, []

    def complete_json(self, role, system, prompt, valid, **_):
        self.asked.append(prompt)
        if "<said>" in prompt:
            return valid({"said": [{"n": 1, "meant": "", "who": "", "why": "", **self.weighed}]}), None
        return valid({"kinds": [{"kind": "lost", "case": "salvo device", "before": "resta", "after": "sparisce", "happens": bool(self.weighed), "sure": True}]}), None


@pytest.fixture
def project(tmp_path):
    for name, text in (("store.py", STORE), ("other.py", OTHER), ("app.py", OLD)):
        (tmp_path / name).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return tmp_path


def _look(project, model):
    diff = "".join(difflib.unified_diff(OLD.splitlines(True), NEW.splitlines(True), "a/app.py", "b/app.py"))
    graph = CodeGraph.build(project, gitutil.tracked_files(project), [])
    return worse.look(model, {}, graph, project, {"app.py": OLD}, {"app.py": NEW}, diff, ["due scritture"], lambda t: t)


def test_the_function_that_receives_the_new_value_is_shown_even_if_its_call_did_not_change(project):
    m = Model()
    assert _look(project, m)[0] is True and len(m.asked) == 1
    assert "store.py:Store.update" in m.asked[0] and "other.py" not in m.asked[0]


def test_a_harm_stops_the_change_a_repair_does_not_and_what_was_meant_is_for_a_person(project):
    ok, said = _look(project, Model(**{"is": "harm"}))
    assert ok is False and "sparisce" in said
    assert _look(project, Model(**{"is": "repair"}))[0] is True
    ok, said = _look(project, Model(**{"is": "repair", "meant": "un commento"}))
    assert ok is None and "da guardare" in said
