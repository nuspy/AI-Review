"""Le funzioni chiamate si trovano anche dietro un altro nome, e solo quando si sa di chi sono."""
from __future__ import annotations

import subprocess

from aigit import called, gitutil
from aigit.graph import CodeGraph

UI = "const UI = {\n  /* it never throws */\n  async request(method, path) {\n    try { return await fetch(path); } catch (e) { return { ok: false }; }\n  },\n};\n"
PAGE = "const call = UI.request;\nasync function refresh(box) {\n  const r = await call('GET', 'api/x');\n  box.append(r);\n  show(r);\n}\nfunction show(r) {\n  return r;\n}\n"
APP = "function append(x) {\n  return x;\n}\n"
MORE = "const Other = {\n  request(a) {\n    return a;\n  },\n};\n"
WORDS = "class Words:\n    def strip(self):\n        return 1\n\n    def clean(self):\n        return 2\n"
USE = "def go(raw):\n    raw.strip()\n    raw.clean()\n"


def _project(tmp_path, **files):
    for name, text in files.items():
        (tmp_path / name.replace("_", ".")).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    return CodeGraph.build(tmp_path, gitutil.tracked_files(tmp_path), [])


def test_a_call_under_another_name_shows_the_function_that_answers(tmp_path):
    graph = _project(tmp_path, ui_js=UI, page_js=PAGE, app_js=APP, more_js=MORE)
    found = [(s.file, s.name) for s in called.find(graph, tmp_path, PAGE, {"page.js": PAGE})]
    assert ("ui.js", "request") in found and ("page.js", "show") in found
    assert ("more.js", "request") not in found, "un altro oggetto con la stessa funzione"
    assert ("app.js", "append") not in found, "e' quella del browser"


def test_the_code_called_near_a_line_comes_with_its_comment(tmp_path):
    graph = _project(tmp_path, ui_js=UI, page_js=PAGE)
    text = called.around(tmp_path, graph, "page.js", 3, 3)
    assert "it never throws" in text and "catch (e)" in text
    assert called.around(tmp_path, None, "page.js", 3, 3) == ""


def test_a_name_of_the_language_is_not_taken_for_one_of_the_project(tmp_path):
    graph = _project(tmp_path, words_py=WORDS, use_py=USE)
    assert [s.name for s in called.find(graph, tmp_path, USE, {"use.py": USE})] == ["clean"]


TAB = "(() => {\n  const api = UI.request;\n  const svc = (method, path) => api('POST', path);\n  const ctx = { svc, api };\n  window.Card.mount(ctx);\n})();\n"
CARD = "(() => {\n  let ctx = null;\n  async function update() {\n    const r = await ctx.svc('GET', '/state');\n    return r;\n  }\n  function mount(c) {\n    ctx = c;\n  }\n  window.Card = { mount, update };\n})();\n"


def test_a_function_handed_by_another_page_is_followed_to_the_one_that_answers(tmp_path):
    graph = _project(tmp_path, ui_js=UI, tab_js=TAB, card_js=CARD)
    assert [(s.file, s.name) for s in called.find(graph, tmp_path, "await ctx.svc('GET')", {"card.js": CARD})] == [("ui.js", "request"), ("tab.js", "svc")]
    assert "it never throws" in called.named(graph, tmp_path, ["ctx.svc"], "card.js")["ctx.svc"]
    assert called.named(graph, tmp_path, ["ctx.nothing"], "card.js") == {}
