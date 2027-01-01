"""La pagina aperta in un browser vero: si premono i bottoni e si guarda cosa arriva al programma e cosa cambia nel progetto."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn
import yaml
from browser import Browser, found, free_port

from aigit import testgen
from aigit import scope as scopemod
from aigit.gitutil import git
from aigit.gui.server import create_app
from aigit.pipeline import run_review
from aigit.store import Store
from test_fixes import CALC, GOOD, proj  # noqa: F401  (proj e' una fixture)
from test_llm import configure
from test_testgen import GOOD as GOOD_TEST

pytestmark = pytest.mark.skipif(not found(), reason="nessun browser su questo computer")
SECTIONS = ["", "fixes", "bulk", "patterns", "orphans", "tests", "new", "libs", "tickets", "settings", "spec"]


class ModelServer:
    """Un modello finto dietro un indirizzo vero, perche' i lavori lunghi girano in un altro processo."""

    def __init__(self):
        self.prompts, self.edits, self.hold = [], GOOD, threading.Event()
        self.hold.set()
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                system = body["messages"][0]["content"]
                me.prompts.append(body["messages"][-1]["content"])
                me.hold.wait(60)
                said = me.edits if "fixing the reported problems" in system else {"verdict": "resolved", "confidence": 0.9, "reason": "ok"}
                out = json.dumps({"model": "finto", "choices": [{"message": {"content": json.dumps(said)}}], "usage": {}}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                except OSError:
                    pass                                                   # chi aspettava e' stato fermato
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture(scope="module")
def browser():
    b = Browser()
    yield b
    b.close()


@pytest.fixture
def gui(proj, tmp_path, browser):                                          # noqa: F811
    model = ModelServer()
    cfg = configure(proj, tmp_path, base=model.url)
    (proj / ".aigit").mkdir(exist_ok=True)
    (proj / ".aigit" / "config.yml").write_text(yaml.safe_dump({"llm": {"registry_path": cfg["llm"]["registry_path"]}, "deps": {"enabled": False}}), encoding="utf-8")
    store = Store(proj)
    out = run_review(store, scopemod.build(proj, "all"), cfg, with_deps=False, with_llm=False, steps=("static",))
    finding = next(r["id"] for r in store.finding_dicts(out.review_id) if r["rule_id"] == "F841")
    store.close()
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(proj, token="tok", port=port), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    browser.errors.clear()
    browser.size(1280, 900)
    yield browser, f"http://127.0.0.1:{port}/#/", proj, model, finding
    browser.send("Page.navigate", url="about:blank")
    model.hold.set()
    server.should_exit = True
    t.join(10)
    model.srv.shutdown()
    model.srv.server_close()
    assert not browser.errors, browser.errors


@pytest.mark.parametrize("width,height", [(360, 640), (390, 844), (1280, 800)])
def test_every_section_opens_and_nothing_goes_out_of_the_side(gui, width, height):
    b, url, *_ = gui
    b.size(width, height)
    for s in SECTIONS:
        b.open(url + s)
        time.sleep(0.5)
        assert b.js("return document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, s
        end = time.time() + 20
        while b.js("return document.querySelector('main').innerText.trim().length") <= 20:             # su un computer carico la sezione arriva dopo
            assert time.time() < end, s
            time.sleep(0.2)


def test_a_review_is_started_followed_and_its_problems_filtered(gui):
    b, url, *_ = gui
    b.open(url + "new")
    b.see("ogni riga conta come toccata")
    b.press("3. Modello")
    b.press("anche le librerie")
    b.press("Avvia la review")
    b.press("Apri i risultati")
    asked = b.calls("POST", "/api/runs")[0]
    assert (asked["kind"], asked["spec"], asked["steps"], asked["deps"]) == ("review", "all", ["static"], False)
    b.see("unused")
    b.write("#q", "-unused")
    time.sleep(0.3)
    assert "F841" not in b.js("return document.querySelector('ul.findings')?.innerText || ''")


def test_a_problem_is_marked_and_opened_again(gui):
    b, url, proj, _, finding = gui                                         # noqa: F811
    b.open(url + f"finding/{finding}")
    for button, status in (("Falso positivo", "false_positive"), ("Riapri", "open"), ("Rischio accettato", "accepted"), ("Riapri", "open"), ("Rinvia", "deferred")):
        b.press(button)
        b.see("Falso positivo" if status == "open" else "Riapri")
        assert b.calls("POST", "/mark")[-1] == {"status": status}


def test_a_change_is_proposed_done_again_as_the_person_says_and_written_without_a_commit(gui):
    b, url, proj, model, finding = gui                                     # noqa: F811
    head = git(proj, "rev-parse", "HEAD")
    b.open(url + f"finding/{finding}")
    b.press("Proponi una modifica")
    b.see("tolgo la variabile inutilizzata")
    assert (proj / "calc.py").read_text() == CALC
    model.edits = {"explanation": "ora con un nome chiaro", "edits": [{"file": "calc.py", "old": "    unused = 1\n    return a + b\n", "new": "    total = a + b\n    return total\n"}]}
    b.write("#say", "chiama il risultato total")
    b.press("Rifai così")
    b.see("ora con un nome chiaro")
    assert b.calls("POST", "/revise") == [{"indication": "chiama il risultato total"}] and any("chiama il risultato total" in p for p in model.prompts)
    b.press("✔ Accetta")
    b.press("No")
    b.press("✔ Accetta")
    b.press("e fai il commit, su un ramo di aigit")
    b.press("Sì")
    b.see("Già scritto nel progetto")
    assert (proj / "calc.py").read_text() == "def add(a, b):\n    total = a + b\n    return total\n"
    assert git(proj, "rev-parse", "HEAD") == head


def test_an_accepted_change_is_a_commit_on_its_own_branch_and_the_page_undoes_it(gui):
    b, url, proj, _, finding = gui                                         # noqa: F811
    git(proj, "config", "user.name", "t")
    git(proj, "config", "user.email", "t@t")
    main = git(proj, "rev-parse", "HEAD").strip()
    b.open(url + f"finding/{finding}")
    b.press("Proponi una modifica")
    b.see("tolgo la variabile inutilizzata")
    b.press("✔ Accetta")
    b.press("Sì")
    b.see("Già scritto nel progetto")
    assert git(proj, "branch", "--show-current").startswith("aigit/") and git(proj, "rev-parse", "HEAD~1").strip() == main
    b.open(url + "commits")
    b.see("Sei sul ramo aigit/")
    b.press("↶ Annulla")
    b.press("Sì, annulla")
    b.see("annullato")
    assert (proj / "calc.py").read_text() == CALC and len(git(proj, "rev-list", "HEAD").split()) == len(git(proj, "rev-list", main).split()) + 2


def test_a_change_is_edited_by_hand_put_back_and_refused(gui):
    b, url, proj, _, finding = gui                                         # noqa: F811
    b.open(url + f"finding/{finding}")
    b.press("Proponi una modifica")
    b.press("Modifica a mano")
    b.write("textarea.editor", "def add(a, b):\n    return b + a\n")
    b.press("Salva modifica")
    b.see("modificato a mano")
    b.press("Ripristina proposta")
    b.see("Ripristinata")
    b.press("✘ Rifiuta")
    b.write("input[aria-label='Perché la rifiuti']", "non serve")
    b.press("Rifiuta")
    b.see("Ancora nessuna proposta")
    assert b.calls("POST", "/discard") == [{"why": "non serve"}] and (proj / "calc.py").read_text() == CALC
    b.open(url + "fixes")
    b.see("Nessuna aspetta una tua decisione")
    b.press("mostra anche quelle già decise")
    b.see("rifiutata")


def test_a_long_job_is_stopped(gui):
    b, url, _, model, _ = gui
    model.hold.clear()
    b.open(url + "fixes")
    b.press("Proponi le modifiche che mancano")
    b.press("Ferma")
    b.see("Fermato.")
    assert len(b.calls("POST", "/stop")) == 1


def test_patterns_and_orphans_are_searched_from_their_page(gui):
    b, url, *_ = gui
    for page, kind in (("patterns", "patterns"), ("orphans", "orphans")):
        b.open(url + page)
        b.press("⌕")
        b.see("Finito")
        assert b.calls("POST", "/api/runs")[0]["kind"] == kind


def test_a_written_test_is_accepted_and_another_refused(gui):
    b, url, proj, *_ = gui                                                 # noqa: F811
    store = Store(proj)
    for name in ("uno", "due"):
        testgen._save(store, kind="unit", file="calc.py", symbol=name, path=f"tests/test_{name}_aigit.py", content=GOOD_TEST, covers=["x"], status="verified")
    store.close()
    b.open(url + "tests")
    b.press("✔ Accetta")
    b.see("Scritto tests/")
    b.press("✘ Rifiuta")
    b.see("Rifiutato")
    assert len(list((proj / "tests").glob("*_aigit.py"))) == 1


def test_a_setting_changed_on_the_page_is_kept(gui):
    b, url, proj, *_ = gui                                                 # noqa: F811
    b.open(url + "settings")
    b.see("label input[type=checkbox]", css=True)
    before = (proj / ".aigit" / "config.yml").read_text(encoding="utf-8")
    label = b.js("const e = [...document.querySelectorAll('label.check, label')].find((x) => x.querySelector('input[type=checkbox]') && !x.querySelector('input').disabled && x.offsetParent); return e.innerText.trim()")
    b.press(label)
    end = time.time() + 15
    while (proj / ".aigit" / "config.yml").read_text(encoding="utf-8") == before:
        assert time.time() < end, label
        time.sleep(0.1)
    assert b.calls("PUT", "/settings")


def test_the_block_of_corrections_is_looked_at_unticked_and_written_in_one_go(gui):
    b, url, proj, *_ = gui                                                 # noqa: F811
    (proj / "extra.py").write_text("import json\nimport re\n\n\ndef f(x):\n    return re.escape(x)\n")
    git(proj, "add", "extra.py")
    git(proj, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "extra")
    git(proj, "config", "user.name", "t")
    git(proj, "config", "user.email", "t@t")
    b.open(url + "bulk")
    b.press("Cerca e prova le correzioni")
    b.see("Applica le 1 con la spunta")
    before = (proj / "extra.py").read_text()
    b.js("document.querySelector('.bulk details summary').click()")
    b.js("document.querySelector('.bulk-item input').click()")
    b.see("Applica le 0 con la spunta")
    assert b.calls("POST", "/bulk/choose")[-1]["on"] is False and (proj / "extra.py").read_text() == before
    b.js("document.querySelector('.bulk-item input').click()")
    b.see("Applica le 1 con la spunta")
    b.press("Applica le 1 con la spunta")
    b.press("Sì, applicale")
    b.see("correzioni scritte in 1 file")
    assert b.calls("POST", "/bulk/apply")[-1]["force"] in (True, False) and "json" not in (proj / "extra.py").read_text()


ITALIAN = r"[àèìòù]|\b(il|lo|gli|della|delle|degli|che|non|sono|nessun\w*|ogni|nella|nel|una|questo|questa|senza|perché)\b"


def test_the_page_in_english_has_no_italian_left_and_goes_back(gui, monkeypatch, tmp_path):
    from aigit import lang
    b, url, *_ , finding = gui
    monkeypatch.delenv("AIGIT_LANG")
    monkeypatch.setenv("AIGIT_HOME", str(tmp_path / "home"))
    lang.choose("it")
    try:
        b.open(url)
        b.press("EN")
        b.see("Settings")
        assert lang.current() == "en"
        left = {}
        for s in [*SECTIONS, f"finding/{finding}"]:
            b.open(url + s)
            time.sleep(0.6)
            b.js("document.querySelectorAll('details').forEach((d) => { d.open = true; }); return 1")
            time.sleep(0.2)
            text = b.js("""return [...document.querySelectorAll('main *, nav *')].filter((e) => !e.closest('code, pre, textarea, .aig-code'))
              .flatMap((e) => [...[...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent), e.title, e.placeholder, e.getAttribute('aria-label')]).filter((x) => x && x.trim())""")
            bad = sorted({t.strip()[:160] for t in text if re.search(ITALIAN, t, re.I)})
            if bad:
                left[s] = bad
        assert not left, json.dumps(left, ensure_ascii=False, indent=1)
        b.press("IT")
        b.see("Impostazioni")
    finally:
        lang._now["lang"] = ""
