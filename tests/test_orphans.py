"""Funzioni che nessuno chiama: trovate senza falsi allarmi, confrontate con chi fa lo stesso lavoro, spiegate dal modello."""
import json
import re

import pytest

from aigit import scope as scopemod
from aigit.analyzers.orphans import Orphans
from aigit.pipeline import run_review
from aigit.store import Store
from test_llm import _sh, configure

MAIN = '''"""Programma."""
import store
from registry import route


@route("/x")
def page():
    return store.save_note("a", "b")


class Shell:
    def run(self, name):
        return getattr(self, "_do_" + name)()

    def _do_list(self):
        return 1

    def sweep(self):
        """Toglie le copie vecchie."""
        return 2


class Plug(Base):
    def on_event(self):
        return 3


if __name__ == "__main__":
    print(Shell().run("list"), TABLE["beta"])
'''
STORE = '''TABLE = {"beta": "beta_handler"}


def save_note(path, text):
    """Save a note on the disk."""
    with open(path, "w") as out:
        out.write(text.strip())
    return path


def beta_handler():
    return 1


def write_note(path, text):
    """Save a note on the disk, adding the date."""
    with open(path, "w") as out:
        out.write(today() + text)
    return path


def today():
    return "oggi"


def recurse(n):
    return recurse(n - 1) if n else 0
'''


@pytest.fixture
def work(tmp_path):
    w = tmp_path / "w"
    (w / "tests").mkdir(parents=True)
    (w / "registry.py").write_text("def route(p):\n    return lambda f: f\n")
    (w / "store.py").write_text(STORE)
    (w / "main.py").write_text(MAIN + "    store.write_note('a', 'b')\n")
    (w / "tests" / "test_store.py").write_text("from store import write_note\n\ndef test_it():\n    assert write_note('x', 'y')\n")
    _sh(w, "init", "-q", "-b", "main")
    _sh(w, "config", "user.email", "t@t")
    _sh(w, "config", "user.name", "t")
    _sh(w, "config", "core.autocrlf", "false")
    _sh(w, "add", "-A")
    _sh(w, "commit", "-qm", "inizio")
    (w / "main.py").write_text(MAIN)
    _sh(w, "commit", "-qam", "pagina piu veloce")
    return w


def _found(w, **kw):
    run = Orphans({"exclude": [], **kw}).analyze(scopemod.build(w, "all"))
    assert not run.error, run.error
    return {f.extra["orphan"]["symbol"]: f for f in run.findings}


def test_only_what_nobody_calls_is_found(work):
    assert set(_found(work)) == {"Shell.sweep", "write_note", "recurse"}        # non: la rotta, _do_list, la tabella, il metodo di una classe di libreria


def test_a_function_that_calls_one_with_its_own_name_is_a_caller(work):
    (work / "service.py").write_text("class Service:\n    def status(self):\n        return 1\n\n    def alone(self):\n        return self.alone()\n")
    (work / "api.py").write_text("from registry import route\nfrom service import Service\n\n\n@route('/status')\ndef status():\n    return Service().status()\n")
    _sh(work, "add", "service.py", "api.py")
    assert "Service.status" not in _found(work) and "Service.alone" in _found(work)


def test_the_one_that_does_the_same_job_and_the_day_it_was_disconnected(work):
    o = _found(work)["write_note"].extra["orphan"]
    assert o["candidates"][0]["symbol"] == "save_note" and o["tests"] == 1
    assert o["history"]["subject"] == "pagina piu veloce" and o["history"]["file"] == "main.py" and "write_note" in o["history"]["line"]
    assert _found(work)["recurse"].extra["orphan"]["history"] == {}


def test_code_outside_git_calls_too_but_a_copy_of_the_project_does_not(work):
    (work / "copy").mkdir()
    (work / "copy" / "main.py").write_text("import store\nstore.write_note(1, 2)\n")
    (work / "addon").mkdir()
    (work / "addon" / "extra.py").write_text("import store\nstore.recurse(2)\n")
    assert set(_found(work)) == {"Shell.sweep", "write_note"}


class Model:
    def __init__(self):
        self.prompts = []

    def __call__(self, url, headers, body, timeout):
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        if "called by nobody" not in system:
            out = []
        else:
            self.prompts.append(user)
            out = []
            for n, name in re.findall(r"Function (\d+): (\S+) in", user):
                twin = name == "write_note"
                out.append({"n": int(n), "what": f"fa {name}", "same_as": 1 if twin else 0, "difference": "questa aggiunge la data" if twin else "",
                            "verdict": "lost" if twin else "leftover", "why": "portare la data in save_note"})
        return {"model": "finto", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {}}


def test_the_model_explains_them_once_and_the_answer_stays_until_the_code_changes(work, tmp_path):
    cfg = configure(work, tmp_path)
    store, model = Store(work), Model()

    def review(steps):
        out = run_review(store, scopemod.build(work, "all"), cfg, with_deps=False, llm_transport=model, steps=steps)
        return {f.extra["orphan"]["symbol"]: f for f in out.findings if f.source == "orphans"}, out
    got, _ = review(("static",))
    assert "answer" not in got["write_note"].extra["orphan"] and not model.prompts
    got, out = review(("model",))                                                         # il livello del modello da solo spiega quelle trovate prima
    assert out.llm["orphans"]["explained"] == 3 and len(model.prompts) == 1
    a = got["write_note"]
    assert a.extra["orphan"]["answer"]["same_as"]["symbol"] == "save_note" and a.severity.label == "medium"
    assert "fa write_note" in a.message and "questa aggiunge la data" in a.message and "pagina piu veloce" in a.message
    assert "def save_note" in model.prompts[0] and "pagina piu veloce" in model.prompts[0]
    got, _ = review(("static", "model"))
    assert got["write_note"].extra["orphan"]["answer"]["verdict"] == "lost" and len(model.prompts) == 1
    (work / "store.py").write_text(STORE.replace("today() + text", "today() + ' ' + text"))
    got, _ = review(("static",))
    assert "answer" not in got["write_note"].extra["orphan"] and "answer" in got["recurse"].extra["orphan"]
    store.close()


def test_a_function_imported_under_another_name_or_continuing_one_of_a_library_is_called(tmp_path):
    from aigit.analyzers.orphans import around, find
    from aigit.graph import CodeGraph
    (tmp_path / "memory.py").write_text("def tune():\n    return 1\n\n\ndef spare():\n    return 2\n\n\ndef used():\n    return 3\n", encoding="utf-8")
    (tmp_path / "start.py").write_text("from memory import tune as _tune\nfrom memory import spare as _spare\nfrom memory import used\n_tune()\nused()\n", encoding="utf-8")
    (tmp_path / "mixin.py").write_text("class Reading:\n    def parse_request(self):\n        return super().parse_request()\n\n    def lonely(self):\n        return 1\n", encoding="utf-8")
    (tmp_path / "a.js").write_text('import {draw as paint} from "./b.js";\npaint();\n', encoding="utf-8")
    (tmp_path / "b.js").write_text("export function draw() {\n  return 1;\n}\n", encoding="utf-8")
    _sh(tmp_path, "init", "-q")
    _sh(tmp_path, "add", ".")
    files = ["memory.py", "start.py", "mixin.py", "a.js", "b.js"]
    graph = CodeGraph.build(tmp_path, files, [])
    found = [s for s, _ in find(graph, tmp_path, files, [])]
    assert sorted(s.name for s in found) == ["lonely", "spare"]
    assert around(graph, next(s for s in found if s.name == "spare")) == ["start.py: tune, used"]
