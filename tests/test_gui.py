"""Diff in stile GitHub e server della GUI: sicurezza del token, correzioni con modifica inline, applicazione per file."""
import json

import pytest
from fastapi.testclient import TestClient

from aigit import diffview, fixes
from aigit.gui.server import create_app
from aigit.report import export
from test_fixes import APP, CALC, GOOD, FixFake, _setup, proj  # noqa: F401  (proj e' una fixture)
from test_spec_plan import PLAN, SPEC, PlanFake

H = {"X-Aigit-Token": "tok"}


# ---------------------------------------------------------------------------- diff in stile GitHub
def test_diff_numbers_symbols_and_word_marks():
    d = diffview.unified("a.py", "x = 1\nfoo(a, b)\nz\n", "x = 1\nfoo(a, c)\nz\nw\n")
    fd = diffview.parse_unified(d)[0]
    assert (fd.path, fd.status, fd.added, fd.removed) == ("a.py", "modified", 2, 1)
    assert fd.hunks[0].header == "@@ -1,3 +1,4 @@"
    rows = [(l.kind, l.old_no, l.new_no) for l in fd.hunks[0].lines]
    assert rows == [("ctx", 1, 1), ("del", 2, None), ("add", None, 2), ("ctx", 3, 3), ("add", None, 4)]
    old, new = fd.hunks[0].lines[1], fd.hunks[0].lines[2]
    assert old.text[old.marks[0][0]:old.marks[0][1]] == "b" and new.text[new.marks[0][0]:new.marks[0][1]] == "c"


def test_new_file_deleted_line_that_looks_like_a_header_and_html_escaping():
    fd = diffview.parse_unified(diffview.unified("n.sql", None, "-- <b>commento</b>\nSELECT 1;\n"))[0]
    assert fd.status == "new" and fd.hunks[0].header == "@@ -0,0 +1,2 @@" and fd.added == 2
    sql = diffview.unified("q.sql", "-- vecchio\nSELECT 1;\n", "SELECT 1;\n")      # riga tolta «-- vecchio» => testo «--- vecchio»
    f2 = diffview.parse_unified(sql)
    assert len(f2) == 1 and f2[0].removed == 1 and f2[0].hunks[0].lines[0].text == "-- vecchio"
    out = diffview.render_html(fd)
    assert "&lt;b&gt;commento" in out and "<b>commento" not in out and 'class="aig-add"' in out and "nuovo file" in out


def test_unrelated_lines_get_no_word_marks_and_multi_file_diffs_parse():
    two = diffview.unified("a.py", "uno due\n", "tre quattro\n") + diffview.unified("b.py", "x\n", "y\n")
    files = diffview.parse_unified(two)
    assert [f.path for f in files] == ["a.py", "b.py"]
    assert files[0].hunks[0].lines[0].marks == []                                  # righe quasi del tutto diverse: nessuna parola


def test_html_export_draws_diff_blocks_with_github_colors(tmp_path):
    md = ("# Review\n\nCorrezione:\n\n```diff\n" + diffview.unified("calc.py", CALC, CALC.replace("    unused = 1\n", "")) +
          "```\n\nFine.\n")
    page = export.to_html(md, None, "t")
    assert 'class="aig-diff"' in page and 'class="aig-del"' in page and "#e6ffec" in page and "#ffebe9" in page
    assert "language-diff" not in page and "&minus;1" in page
    assert "prefers-color-scheme: dark" in page                                     # variante scura


def test_review_document_contains_the_fix_as_a_diff_block_with_commands(proj, tmp_path):
    cfg, store, f, gw, rid = _setup(proj, tmp_path, FixFake(GOOD))
    p = fixes.propose_fix(store, gw, cfg, proj, f, review_id=rid, verify=False)
    from aigit.report import document
    # il finding F841 e' di gravita' media: per vederlo nei dettagli lo rendiamo bloccante nel documento
    store.db.execute("UPDATE finding SET blocking=1 WHERE id=?", (f["id"],))
    store.db.commit()
    md = document.build(store, rid, cfg)
    assert "```diff" in md and "-    unused = 1" in md and f"aigit fix apply {p.fix_id}" in md and "--file" in md
    assert f"aigit gui --open fix/{p.fix_id}" in md


# ---------------------------------------------------------------------------- server: sicurezza
@pytest.fixture
def client(proj, tmp_path):
    return TestClient(create_app(proj, token="tok"))


def test_api_needs_the_token_and_a_local_host(client):
    assert client.get("/api/state").status_code == 401
    assert client.get("/api/state", headers={"X-Aigit-Token": "sbagliato"}).status_code == 401
    assert client.get("/api/state", headers={**H, "Host": "evil.example.com"}).status_code == 403   # DNS rebinding
    assert client.get("/api/state", headers=H).status_code == 200
    page = client.get("/")
    assert page.status_code == 200 and 'content="tok"' in page.text and "__AIGIT_TOKEN__" not in page.text
    assert page.headers["cache-control"] == "no-store"
    assert client.get("/static/app.js").status_code == 200 and client.get("/static/diff.css").status_code == 200


# ---------------------------------------------------------------------------- server: flusso completo di una correzione
def _config(proj, cfg):
    (proj / ".aigit").mkdir(exist_ok=True)
    (proj / ".aigit" / "config.yml").write_text(
        f"llm:\n  registry_path: {json.dumps(cfg['llm']['registry_path'])}\ndeps:\n  enabled: false\n"
        "fixes:\n  test_timeout_s: 120\n", encoding="utf-8")


def test_fix_flow_through_the_api_inline_edit_verify_and_apply_per_file(proj, tmp_path, monkeypatch):
    multi = {"explanation": "tolgo la variabile e annoto il chiamante",
             "edits": [{"file": "calc.py", "old": "    unused = 1\n", "new": ""},
                       {"file": "app.py", "old": "    return add(1, 2)\n", "new": "    return add(1, 2)  # somma\n"}]}
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(multi))
    _config(proj, cfg)
    monkeypatch.setattr("aigit.llm.gateway._http_transport", FixFake(multi))
    c = TestClient(create_app(proj, token="tok"))

    rv = c.get(f"/api/reviews/{rid}", headers=H).json()
    item = next(x for x in rv["findings"] if x["id"] == f["id"])
    assert item["rule_id"] == "F841" and item["severity_label"] == "medium" and item["fix"] is None
    det = c.get(f"/api/findings/{f['id']}", headers=H).json()
    assert det["code"]["lines"][1].strip() == "unused = 1" and det["code"]["highlight"] == [2, 2]

    view = c.post(f"/api/findings/{f['id']}/fix", headers=H, json={}).json()                   # il modello propone e verifica
    assert view["verification"] == "verified" and [x["path"] for x in view["files"]] == ["app.py", "calc.py"]
    calc = next(x for x in view["files"] if x["path"] == "calc.py")
    assert [l["kind"] for l in calc["diff"]["hunks"][0]["lines"]] == ["ctx", "del", "ctx"]
    fid = view["id"]

    # modifica inline di calc.py: ora restituisce a - b anche se la correzione e' diversa; la verifica diventa da rifare
    edited = "def add(a, b):\n    # modificato a mano\n    return a + b\n"
    r = c.put(f"/api/fixes/{fid}/files", headers=H, json={"path": "calc.py", "text": edited})
    assert r.status_code == 200
    v2 = r.json()
    assert v2["verification"] == "unverified" and v2["checks"][0]["name"] == "modifica a mano" and v2["saved"]["syntax_error"] is False
    calc2 = next(x for x in v2["files"] if x["path"] == "calc.py")
    assert calc2["edited"] is True and any(l["kind"] == "add" and "modificato a mano" in l["text"] for l in calc2["diff"]["hunks"][0]["lines"])
    assert (proj / "calc.py").read_text() == CALC                                                # il progetto non e' cambiato
    # applicare una correzione non verificata senza conferma esplicita e' rifiutato
    assert c.post(f"/api/fixes/{fid}/apply", headers=H, json={}).status_code == 409
    v3 = c.post(f"/api/fixes/{fid}/verify", headers=H).json()                                   # rifa la verifica sul testo modificato
    assert v3["verification"] in ("verified", "partial") and "modificato a mano" in json.dumps(v3["files"])
    # ripristino della proposta del modello e nuovo salvataggio identico: nessuna modifica a mano rimasta
    v4 = c.delete(f"/api/fixes/{fid}/files", headers=H, params={"path": "calc.py"}).json()
    assert next(x for x in v4["files"] if x["path"] == "calc.py")["edited"] is False

    # sintassi rotta: si salva (e' la volonta' dell'utente) ma lo segnala
    bad = c.put(f"/api/fixes/{fid}/files", headers=H, json={"path": "calc.py", "text": "def add(a, b)\n    pass\n"}).json()
    assert bad["saved"]["syntax_error"] is True
    c.delete(f"/api/fixes/{fid}/files", headers=H, params={"path": "calc.py"})
    assert c.post(f"/api/fixes/{fid}/verify", headers=H).json()["verification"] == "verified"

    # applicazione di UN solo file
    w = c.post(f"/api/fixes/{fid}/apply", headers=H, json={"files": ["app.py"]}).json()
    assert "written" in w, w
    assert w["written"] == ["app.py"] and w["status"] == "partial"
    assert "# somma" in (proj / "app.py").read_text() and (proj / "calc.py").read_text() == CALC
    w2 = c.post(f"/api/fixes/{fid}/apply", headers=H, json={}).json()                            # il resto
    assert w2["written"] == ["calc.py"] and w2["status"] == "applied"
    assert "unused" not in (proj / "calc.py").read_text()
    assert c.post(f"/api/fixes/{fid}/apply", headers=H, json={}).status_code == 409             # gia' applicata
    assert c.put(f"/api/fixes/{fid}/files", headers=H, json={"path": "calc.py", "text": "x"}).status_code == 422


def test_override_validation_and_discard(proj, tmp_path, monkeypatch):
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(GOOD))
    _config(proj, cfg)
    monkeypatch.setattr("aigit.llm.gateway._http_transport", FixFake(GOOD))
    c = TestClient(create_app(proj, token="tok"))
    fid = c.post(f"/api/findings/{f['id']}/fix", headers=H, json={"verify": False}).json()["id"]
    assert c.put(f"/api/fixes/{fid}/files", headers=H, json={"path": ".env", "text": "x"}).status_code == 422     # non fa parte
    assert c.put(f"/api/fixes/{fid}/files", headers=H, json={"path": "calc.py", "text": 5}).status_code == 422
    assert c.post(f"/api/fixes/{fid}/apply", headers=H, json={"files": ["altro.py"]}).status_code == 409
    assert c.post(f"/api/fixes/{fid}/discard", headers=H).status_code == 200
    assert c.get(f"/api/findings/{f['id']}", headers=H).json()["fixes"][0]["status"] == "discarded"
    assert c.post("/api/findings/99999/fix", headers=H, json={}).status_code == 404


def test_mark_finding_as_false_positive_via_api(proj, tmp_path):
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(GOOD))
    c = TestClient(create_app(proj, token="tok"))
    assert c.post(f"/api/findings/{f['id']}/mark", headers=H, json={"status": "false_positive"}).status_code == 200
    rv = c.get(f"/api/reviews/{rid}", headers=H).json()
    assert next(x for x in rv["findings"] if x["id"] == f["id"])["status"] == "false_positive"       # resta in lista, grigio
    assert c.post(f"/api/findings/{f['id']}/mark", headers=H, json={"status": "boh"}).status_code == 422
    c.post(f"/api/findings/{f['id']}/mark", headers=H, json={"status": "open"})
    assert next(x for x in c.get(f"/api/reviews/{rid}", headers=H).json()["findings"] if x["id"] == f["id"])["status"] == "open"


# ---------------------------------------------------------------------------- reviews.md dalla GUI
def test_spec_page_endpoints(proj, tmp_path, monkeypatch):
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(GOOD))
    _config(proj, cfg)
    c = TestClient(create_app(proj, token="tok"))
    g = c.get("/api/spec", headers=H).json()
    assert g["exists"] is False and "Specifiche di review" in g["text"] and g["plan"]["steps"] == []
    put = c.put("/api/spec", headers=H, json={"text": SPEC}).json()
    assert put["saved"] and (proj / "reviews.md").read_text(encoding="utf-8") == SPEC and put["plan"]["stale"] is True
    monkeypatch.setattr("aigit.llm.gateway._http_transport", PlanFake())
    r = c.post("/api/plan/refresh", headers=H).json()
    assert [s["id"] for s in r["plan"]["steps"]] == ["endpoint", "logging"] and r["plan"]["stale"] is False
    assert r["plan"]["ignored"][0]["text"].startswith("Le riunioni")
    assert c.put("/api/spec", headers=H, json={"text": SPEC + "- altro\n"}).json()["plan"]["stale"] is True   # file cambiato: da rifare
    assert c.put("/api/spec", headers=H, json={"text": 5}).status_code == 422
