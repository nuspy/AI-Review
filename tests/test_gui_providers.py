"""Provider LLM dalla GUI: si aggiungono e si tolgono, la chiave non torna mai indietro, i provider cloud restano inutilizzati senza consenso."""
import json

import pytest
import yaml
from fastapi.testclient import TestClient

from aigit.gui.server import create_app
from test_fixes import proj  # noqa: F401  (fixture)

H = {"X-Aigit-Token": "tok"}
SECRET = "sk-segretissima-123456"


@pytest.fixture
def gui(proj, tmp_path):
    (proj / ".aigit").mkdir(exist_ok=True)
    reg = tmp_path / "registro.json"
    (proj / ".aigit" / "config.yml").write_text(yaml.safe_dump({"llm": {"registry_path": str(reg)}, "deps": {"enabled": False}}), encoding="utf-8")
    return TestClient(create_app(proj, token="tok")), reg


def test_types_list_hides_commands_and_secrets(gui):
    c, _ = gui
    d = c.get("/api/llm/types", headers=H).json()["types"]
    by = {t["type"]: t for t in d}
    assert by["lmstudio"]["local"] and by["openai"]["key_env"] == "OPENAI_API_KEY" and not by["openai"]["local"]
    assert all("command" not in t for t in d)                                           # i comandi dei CLI non si vedono ne' si impostano


def test_add_assign_and_remove_a_local_provider(gui):
    c, reg = gui
    r = c.post("/api/llm/providers", headers=H, json={"type": "openai_compat", "base_url": "http://127.0.0.1:9/v1", "model": "m", "id": "mio",
                                                       "roles": ["review", "study"]})
    assert r.status_code == 200 and r.json()["id"] == "mio"
    s = c.get("/api/settings", headers=H).json()
    assert [p["id"] for p in s["providers"]] == ["mio"] and s["assigned"]["review"] == "mio" and s["assigned"]["triage"] == ""
    assert c.delete("/api/llm/providers/mio", headers=H).status_code == 200
    assert c.get("/api/settings", headers=H).json()["providers"] == []
    assert c.delete("/api/llm/providers/mio", headers=H).status_code == 404


def test_the_api_key_is_stored_but_never_returned(gui):
    c, reg = gui
    r = c.post("/api/llm/providers", headers=H, json={"type": "openai_compat", "base_url": "https://llm.example.com/v1", "model": "m", "api_key": SECRET})
    assert r.status_code == 200 and SECRET not in r.text
    for path in ("/api/settings", "/api/llm/types"):
        assert SECRET not in c.get(path, headers=H).text
    assert SECRET in reg.read_text(encoding="utf-8")                                    # sta nel registro locale, fuori dal repository
    assert r.json()["cloud"] is True and r.json()["consent"] is False


def test_validation_and_cloud_without_consent_is_refused_at_use(gui):
    c, _ = gui
    bad = [{"type": "boh"}, {"type": "openai_compat", "model": "m"}, {"type": "openai_compat", "base_url": "ftp://x", "model": "m"},
           {"type": "openai_compat", "base_url": "http://a/v1", "id": "../x"}, {"type": "openai", "api_key": "con spazi"},
           {"type": "openai_compat", "base_url": "http://a/v1", "roles": ["inventato"]}]
    for b in bad:
        assert c.post("/api/llm/providers", headers=H, json=b).status_code == 422, b
    c.post("/api/llm/providers", headers=H, json={"type": "openai", "api_key": SECRET, "model": "gpt-x", "id": "nuvola", "roles": ["review"]})
    t = c.post("/api/llm/test", headers=H, json={"role": "review"}).json()
    assert t["ok"] is False and "cloud" in t["error"].lower() and SECRET not in json.dumps(t)         # senza consenso il codice non esce
    assert c.post("/api/llm/test", headers=H, json={"role": "boh"}).status_code == 422
    assert c.post("/api/llm/providers", json={"type": "lmstudio"}).status_code == 401


def test_a_loopback_address_counts_as_local_like_the_gateway_says(gui):
    c, _ = gui
    types = {t["type"]: t for t in c.get("/api/llm/types", headers=H).json()["types"]}
    assert types["lmstudio"]["local"] and types["llamacpp"]["local"] and not types["openai"]["local"] and not types["claude_cli"]["local"]
    local = c.post("/api/llm/providers", headers=H, json={"type": "openai_compat", "base_url": "http://localhost:8080/v1", "model": "m", "id": "loc"}).json()
    far = c.post("/api/llm/providers", headers=H, json={"type": "openai_compat", "base_url": "https://llm.example.com/v1", "model": "m", "id": "far"}).json()
    assert local["cloud"] is False and far["cloud"] is True
