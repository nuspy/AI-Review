"""Testo delle lenti dalla GUI: lettura, salvataggio nel progetto, ripristino; niente percorsi, niente id cambiati."""
from fastapi.testclient import TestClient

from aigit.gui.server import create_app
from aigit.llm.lenses import load_lenses, parse_text
from test_fixes import proj  # noqa: F401  (fixture)

H = {"X-Aigit-Token": "tok"}


def test_read_edit_and_reset_a_builtin_lens(proj):
    c = TestClient(create_app(proj, token="tok"))
    g = c.get("/api/lenses/simplicity", headers=H).json()
    assert g["override"] is False and g["has_default"] and g["text"].startswith("---") and "SIMPLICITY" in g["text"]
    edited = g["text"].replace("SIMPLICITY and READABILITY", "SIMPLICITY e basta")
    assert c.put("/api/lenses/simplicity", headers=H, json={"text": edited}).status_code == 200
    f = proj / ".aigit" / "lenses" / "simplicity.md"
    assert f.is_file() and "SIMPLICITY e basta" in f.read_text(encoding="utf-8")
    assert "SIMPLICITY e basta" in load_lenses(proj)["simplicity"].body and load_lenses(proj)["simplicity"].source == "progetto"
    assert c.get("/api/lenses/simplicity", headers=H).json()["override"] is True
    assert c.delete("/api/lenses/simplicity", headers=H).status_code == 200 and not f.exists()
    assert "SIMPLICITY e basta" not in load_lenses(proj)["simplicity"].body


def test_invalid_edits_are_refused_and_nothing_is_written(proj):
    c = TestClient(create_app(proj, token="tok"))
    base = c.get("/api/lenses/security", headers=H).json()["text"]
    d = proj / ".aigit" / "lenses"
    for bad, why in [("niente intestazione", "intestazione"), (base.replace("id: security", "id: altro"), "deve restare"),
                     ("---\nid: security\nname: x\ncategory: sicurezza\n---\n   \n", "vuoto"), ("---\n: : :\n---\ncorpo", "intestazione"),
                     ("x" * 40_000, "troppo grande")]:
        r = c.put("/api/lenses/security", headers=H, json={"text": bad})
        assert r.status_code == 422 and why in r.json()["detail"], (why, r.text)
    assert c.put("/api/lenses/security", headers=H, json={}).status_code == 422
    assert not (d / "security.md").exists()


def test_ids_cannot_escape_the_lens_folder_or_invent_lenses(proj):
    c = TestClient(create_app(proj, token="tok"))
    ok = "---\nid: nuova\nname: n\ncategory: c\n---\ncorpo\n"
    for lid in ("nuova", "..%2Fconfig", "security.md", "a" * 60):
        assert c.put(f"/api/lenses/{lid}", headers=H, json={"text": ok}).status_code in (404, 405, 422)
        assert c.get(f"/api/lenses/{lid}", headers=H).status_code in (404, 405, 422)
    assert not (proj / ".aigit" / "lenses" / "nuova.md").exists()
    assert c.get("/api/lenses/security").status_code == 401


def test_a_project_only_lens_cannot_be_reset_and_parse_text_reports_reasons(proj):
    d = proj / ".aigit" / "lenses"
    d.mkdir(parents=True)
    (d / "mia.md").write_text("---\nid: mia\nname: Mia\ncategory: custom\n---\nControlla X.\n", encoding="utf-8")
    c = TestClient(create_app(proj, token="tok"))
    assert c.delete("/api/lenses/mia", headers=H).status_code == 409 and (d / "mia.md").exists()
    assert c.get("/api/lenses/mia", headers=H).json()["has_default"] is False
    assert parse_text("---\nid: a\nname: b\ncategory: c\nblocking: false\n---\ncorpo").blocking is False
