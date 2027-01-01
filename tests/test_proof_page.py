"""La prova di una correzione a una pagina: un test che gira su una pagina finta, fallisce prima e passa dopo."""
import shutil
import subprocess

import pytest

from aigit import bench, proof
from aigit.config import load
from aigit.graph import CodeGraph

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="serve node")
PAGE = ('(() => {\n  const host = document.getElementById("host");\n  function add() {\n    const b = document.createElement("button");\n    b.textContent = "Crea"; b.onclick = () => send();\n'
        '    host.append(b);\n    b.addEventListener("click", () => send());\n  }\n  async function send() {\n    const r = await fetch("api/make", { method: "POST", body: JSON.stringify({ n: 1 }) });\n'
        '    setTimeout(() => { host.dataset.done = String(r.ok); }, 500);\n  }\n  add();\n})();\n')
OLD = '    b.addEventListener("click", () => send());\n'
TEST = ('test("un clic, una richiesta", async () => {\n  const p = page({ files: ["page.js"], html: \'<div id="host"></div>\', answers: { "POST api/make": { id: 1 } } });\n'
        '  p.find("#host button").click();\n  await p.tick(600);\n  assert.strictEqual(p.calls.length, 1);\n  assert.deepStrictEqual(p.calls[0].body, { n: 1 });\n'
        '  assert.strictEqual(p.find("#host").dataset.done, "true");\n});\n')


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "p"
    repo.mkdir()
    (repo / "page.js").write_text(PAGE)
    for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
        subprocess.run(["git", *a], cwd=repo, check=True)
    yield repo
    bench.clear()


class Model:
    model = "finto"

    def __init__(self, *proofs):
        self.proofs, self.asked, self.systems = list(proofs), [], []

    def complete_json(self, role, system, user, validate, **kw):
        self.systems.append(system)
        self.asked.append((system, user))
        return validate(self.proofs.pop(0)), self


def _prove(repo, *proofs, new=PAGE.replace(OLD, "")):
    from types import SimpleNamespace
    cfg, gw = load(repo), Model(*proofs)
    unit = SimpleNamespace(file="page.js", start=3, end=8, symbol="add", header=[], numbered=lambda: PAGE)
    graph = CodeGraph.build(repo, ["page.js"], [])
    with bench.borrow(repo, cfg) as b:
        b.put("page.js", new)
        got = proof.prove(gw, cfg, repo, b, [{"file": "page.js", "line_start": 7, "message": "due richieste per un clic"}], [unit], {"page.js": new}, {}, "-" + OLD, graph)
        assert (b.tmp / "page.js").read_text() == new and not (b.tmp / "aigit_prova.cjs").exists()
    return got, gw


def test_a_change_to_a_page_is_shown_by_a_test_that_fails_before_and_passes_after(project):
    got, gw = _prove(project, {"case": "x", "content": TEST})
    assert got.ok is True and "ERR_ASSERTION" in got.output and got.path == "", got
    assert "api/make" in gw.asked[0][1] and "getElementById" in gw.asked[0][1]


def test_a_test_that_does_not_stand_or_shows_nothing_is_written_again(project):
    got, gw = _prove(project, {"case": "x", "content": "test('a', async () => { const fs = require('fs'); });"}, {"case": "x", "content": "test('a', async () => { nothing.at.all(); });"}, {"case": "x", "content": TEST})
    assert got.ok is True and len(gw.asked) == 3
    assert "already there" in gw.asked[1][1] and "could not run" in gw.asked[2][1]


def test_a_correction_that_does_not_solve_it_is_told(project):
    got, _ = _prove(project, {"case": "x", "content": TEST}, {"fix_wrong": "resta il secondo ascolto"}, new=PAGE.replace("Crea", "Fai"))
    assert got.ok is False and "secondo ascolto" in got.why


def test_scripts_written_as_modules_are_proved_with_the_runner_of_node(project):
    got, gw = _prove(project, {"skip": "non serve"}, new="export const a = 1;\n")
    assert got.ok is None and "non serve" in got.why and "node:test" in gw.systems[0]


def test_who_writes_the_test_is_told_which_script_defines_a_name(tmp_path):
    from aigit.graph import CodeGraph
    (tmp_path / "ui.js").write_text("const $ = s => document.querySelector(s);\nwindow.UI = { request() {} };\nfunction unused() {}\n", encoding="utf-8")
    (tmp_path / "a.js").write_text("function open() { UI.request($('#x')); }\n", encoding="utf-8")
    said = proof._elsewhere(CodeGraph.build(tmp_path, ["ui.js", "a.js"], []), tmp_path, {"a.js": (tmp_path / "a.js").read_text(encoding="utf-8")})
    assert said == "ui.js: $, UI"


def test_a_whole_page_of_the_project_is_opened_with_all_its_scripts(project):
    (project / "web").mkdir()
    (project / "web" / "index.html").write_text('<html lang="it"><body><div id="host"></div><script src="assets/base.js?v=1"></script><script src="assets/bad.js"></script><script src="page.js"></script></body></html>')
    (project / "assets").mkdir()
    (project / "assets" / "base.js").write_text("const word = () => 'Crea';\n")
    (project / "assets" / "bad.js").write_text("nothing.at.all;\n")
    (project / "page.js").write_text(PAGE.replace('"Crea"', "word()"))
    from types import SimpleNamespace
    asked = ('test("intera", async () => {\n  const p = page({ whole: "web/index.html", answers: {} });\n  assert.strictEqual(p.find("#host button").textContent, "Crea");\n'
             '  assert.strictEqual(p.document.documentElement.getAttribute("lang"), "it");\n  assert.ok(p.broken.length === 1 && p.broken[0].startsWith("assets/bad.js"));\n});\n')
    here = SimpleNamespace(tmp=project, env=lambda: None, put=lambda rel, t: (project / rel).write_text(t) if t is not None else (project / rel).unlink())
    assert proof.run_page(here, "prova.cjs", asked, 60)[0] is True
    subprocess.run(["git", "add", "-N", "."], cwd=project, check=True)
    assert proof._pages_of(project, ["page.js"]) == ["web/index.html"]
    assert 'id="host"' in proof._inside(project, "web/index.html", {"page.js": PAGE})


def test_an_error_is_told_without_the_inner_lines_of_node(project):
    from types import SimpleNamespace
    here = SimpleNamespace(tmp=project, env=lambda: None, put=lambda rel, t: (project / rel).write_text(t) if t is not None else (project / rel).unlink())
    good, said, _ = proof.run_page(here, "prova.cjs", 'page({ files: ["page.js"] });', 60)
    assert good is False and "TypeError" in said and "page.js:6" in said and "node:" not in said


def test_a_failed_test_says_what_the_page_showed_and_what_had_no_answer(project):
    from types import SimpleNamespace
    here = SimpleNamespace(tmp=project, env=lambda: None, put=lambda rel, t: (project / rel).write_text(t) if t is not None else (project / rel).unlink())
    asked = 'test("a", async () => { const p = page({ files: ["page.js"], html: \'<div id="host"></div>\' }); p.find("button").click(); await p.settle(); assert.ok(false, "no"); });'
    good, said, _ = proof.run_page(here, "prova.cjs", asked, 60)
    assert good is False and "POST api/make" in said and 'button "Crea"' in said


def test_the_recorded_answers_of_the_server_fill_a_whole_page(project):
    import gzip
    import json
    from types import SimpleNamespace
    kept = project / "answers.json.gz"
    kept.write_bytes(gzip.compress(json.dumps({"answers": {"at": 5, "answers": {"api/a?all=1": {"status": 200, "type": "application/json", "body": {"n": 7}}}}}).encode()))
    (project / "index.html").write_text('<body><p id="n"></p><script>fetch("api/a?all=1").then(r => r.json()).then(d => { document.getElementById("n").textContent = d.n + "/" + Date.now(); });</script></body>')
    here = SimpleNamespace(tmp=project, env=lambda: None, put=lambda rel, t: (project / rel).write_text(t) if t is not None else (project / rel).unlink())
    asked = 'test("a", async () => { const p = page({ whole: "index.html" }); await p.settle(); assert.strictEqual(p.find("#n").textContent, "7/5"); });'
    assert proof.run_page(here, "prova.cjs", asked, 60, kept)[0] is True
    assert proof._answers(kept, {"a.js": 'get("api/a?all=1")'}).startswith("GET api/a?all=1: {") and proof._answers(kept, {"a.js": "api/b"}) == ""
