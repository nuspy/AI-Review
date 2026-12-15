"""Pagina «Test» della GUI: elenco, generazione senza modello, accetta e scarta (senza commit)."""
import subprocess

import pytest
import yaml
from fastapi.testclient import TestClient

from aigit import testgen
from aigit.gui.server import create_app
from test_testgen import GOOD, WEAK, env  # noqa: F401  (env e' una fixture)

H = {"X-Aigit-Token": "tok"}


@pytest.fixture
def gui(env, tmp_path):
    w, cfg, store, scope = env
    (w / ".aigit").mkdir(exist_ok=True)
    (w / ".aigit" / "config.yml").write_text(yaml.safe_dump({"llm": {"registry_path": str(tmp_path / "nessun-provider.json")}, "deps": {"enabled": False}}),
                                             encoding="utf-8")
    ok = testgen._save(store, kind="unit", file="calc.py", symbol="clamp", path="tests/test_calc_clamp_aigit.py", content=GOOD, covers=["x"], status="verified")
    weak = testgen._save(store, kind="unit", file="calc.py", symbol="clamp", path="tests/test_calc_clamp_aigit.py", content=WEAK, covers=["x"], status="weak")
    bad = testgen._save(store, kind="unit", file="calc.py", symbol="clamp", path="tests/test_calc_clamp_aigit.py", content="x", status="unsafe", notes="import vietato")
    store.close()
    return TestClient(create_app(w, token="tok")), w, ok, weak, bad


def test_list_needs_the_token_and_shows_proposals(gui):
    c, w, ok, weak, bad = gui
    assert c.get("/api/tests").status_code == 401
    items = c.get("/api/tests", headers=H).json()["items"]
    assert [i["status"] for i in items] == ["unsafe", "weak", "verified"] and items[2]["content"] == GOOD


def test_accept_writes_the_file_without_a_commit_and_refuses_weak_and_unsafe_without_force(gui):
    c, w, ok, weak, bad = gui
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w, text=True)
    assert c.post(f"/api/tests/{bad}/accept", headers=H, json={"force": True}).status_code == 409           # rifiutato: nemmeno con force
    assert c.post(f"/api/tests/{weak}/accept", headers=H, json={}).status_code == 409
    r = c.post(f"/api/tests/{ok}/accept", headers=H, json={})
    assert r.status_code == 200 and r.json()["written"] == "tests/test_calc_clamp_aigit.py" and r.json()["committed"] is False
    assert (w / "tests/test_calc_clamp_aigit.py").read_text(encoding="utf-8") == GOOD
    forced = c.post(f"/api/tests/{weak}/accept", headers=H, json={"force": True})
    assert forced.status_code == 200 and forced.json()["written"] == "tests/test_calc_clamp_aigit2.py"      # non sovrascrive
    assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=w, text=True) == head


def test_discard_and_unknown_ids(gui):
    c, w, ok, weak, bad = gui
    r = c.post(f"/api/tests/{weak}/discard", headers=H)
    assert r.status_code == 200 and next(i for i in r.json()["items"] if i["id"] == weak)["status"] == "discarded"
    assert c.post("/api/tests/999/discard", headers=H).status_code == 404
    assert c.post("/api/tests/999/accept", headers=H, json={}).status_code == 409


def test_generate_validates_input_and_without_a_model_makes_nothing(gui):
    c, w, ok, weak, bad = gui
    assert c.post("/api/tests/generate", headers=H, json={"scope": "range:x; rm -rf /"}).status_code == 422
    assert c.post("/api/tests/generate", headers=H, json={"ticket": "no spaces"}).status_code == 422
    r = c.post("/api/tests/generate", headers=H, json={"scope": "range:HEAD~1..HEAD"})
    assert r.status_code == 200 and r.json()["made"] == []
    assert len(r.json()["items"]) == 3                                                                    # nulla di nuovo nell'archivio
