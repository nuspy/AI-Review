"""GUI, seconda parte: nuova review in background, impostazioni, librerie, codice collegato, export, confronto."""
import json
import subprocess
import time

import pytest
import yaml
from fastapi.testclient import TestClient

from aigit import hooks
from aigit import scope as scopemod
from aigit.deps import sources
from aigit.gui.server import create_app
from aigit.pipeline import run_review
from test_fixes import CALC, GOOD, FixFake, _setup, proj  # noqa: F401  (proj e' una fixture)

H = {"X-Aigit-Token": "tok"}


@pytest.fixture
def c(proj):
    return TestClient(create_app(proj, token="tok"))


# ---------------------------------------------------------------------------- scelta dello scope
def test_git_refs_and_scope_preview(proj, c):
    r = c.get("/api/git/refs", headers=H).json()
    assert r["commits"][0]["subject"] == "one" and r["branch"] == "main" and "tests" in r["dirs"] and r["staged"] == 0
    p = c.get("/api/scope", params={"spec": "all"}, headers=H).json()
    assert p["files"] >= 3 and p["changed_lines"] is None and "calc.py" in p["sample"]
    assert c.get("/api/scope", params={"spec": "dir:tests"}, headers=H).json()["files"] == 1
    for bad in ("range:--output=x", "commit:", "dir:../fuori", "dir:calc.py", "boh", "range:a b"):
        assert c.get("/api/scope", params={"spec": bad}, headers=H).status_code == 422, bad


# ---------------------------------------------------------------------------- nuova review
def _wait(c, run, most=90):
    t0, after, got = time.time(), 0, []
    while time.time() - t0 < most:
        d = c.get(f"/api/runs/{run}", headers=H, params={"after": after}).json()
        after, got = d["next"], got + d["packets"]
        if d["state"] != "running" and not d["more"]:
            return d, got
        time.sleep(0.2)
    raise AssertionError(d)


def test_a_review_runs_on_its_own_one_at_a_time_and_is_followed(proj, c):
    j = c.post("/api/runs", headers=H, json={"kind": "review", "spec": "all", "llm": "off", "deps": False, "steps": ["static"]}).json()
    assert j["state"] == "running" and j["kind"] == "review"
    assert c.post("/api/runs", headers=H, json={"kind": "review", "spec": "all"}).status_code == 409           # una alla volta
    d, _ = _wait(c, j["run"])
    assert d["state"] == "done", d
    assert {t["name"] for t in d["tools"]} >= {"ruff", "orphans", "patterns"} and all(t["state"] in ("ok", "skipped") for t in d["tools"])
    assert c.get("/api/runs", headers=H).json()["runs"][0]["run"] == j["run"]
    assert c.get("/api/state", headers=H).json()["reviews"][0]["id"] == d["review_id"]
    rv = c.get(f"/api/reviews/{d['review_id']}", headers=H).json()
    assert any(f["rule_id"] == "F841" for f in rv["findings"])


def test_a_run_with_wrong_choices_never_starts(proj, c):
    for bad in ({"kind": "review", "spec": "boh"}, {"kind": "review", "spec": "all", "llm": "tutto"}, {"kind": "review", "spec": "all", "steps": ["inventato"]},
                {"kind": "review", "spec": "dir:tests,../fuori"}, {"kind": "review", "spec": "all", "settings": {"fixes.test_command": "x"}},
                {"kind": "review", "spec": "all", "settings": {"llm.workers": 0}}, {"kind": "boh"}, {"kind": "fixes", "fingerprints": ["a; b"]},
                {"kind": "tests", "spec": "range:x; rm -rf /"}, {"kind": "tests", "ticket": "no spaces"}, {"kind": "tests", "limit": 0}):
        assert c.post("/api/runs", headers=H, json=bad).status_code == 422, bad
    assert c.get("/api/runs/77", headers=H).status_code == 404 and c.get("/api/runs", headers=H).json() == {"runs": []}


def test_coverage_and_structure_are_read_from_the_last_measure(proj, c):
    assert c.get("/api/coverage", headers=H).json() == {}
    (proj / "sola.py").write_text("def mai(x):\n    y = x + 1\n    return y\n")                         # nessun test la importa: conta lo stesso
    subprocess.run(["git", "add", "sola.py"], cwd=proj, check=True)
    d, _ = _wait(c, c.post("/api/runs", headers=H, json={"kind": "coverage"}).json()["run"])
    assert d["state"] == "done", d
    cov = c.get("/api/coverage", headers=H).json()
    assert 0 < cov["percent"] < 100 and cov["functions"][0]["symbol"] == "mai"
    d, _ = _wait(c, c.post("/api/runs", headers=H, json={"kind": "orphans", "no_model": True}).json()["run"])
    got = c.get("/api/structure/orphans", headers=H).json()["items"]
    assert got and all(o["answer"] is None and o["candidates"] is not None for o in got)
    assert c.get("/api/structure/boh", headers=H).status_code == 404


# ---------------------------------------------------------------------------- impostazioni
def test_settings_read_write_validate_and_persist(proj, c):
    s = c.get("/api/settings", headers=H).json()
    assert s["values"]["gate.block_from"] == "high" and s["schema"]["gate.block_from"]["enum"][-1] == "critical"
    assert {l["id"] for l in s["lenses"]} >= {"simplicity", "security", "architecture"}
    assert [r["role"] for r in s["roles"]] == ["triage", "review", "judge", "fix", "study"]
    assert s["hooks"] == {"pre-push": False, "pre-commit": False}

    ok = c.put("/api/settings", headers=H, json={"changes": {
        "gate.block_from": "medium", "llm.min_confidence": 0.75, "llm.context.mode": "depth", "llm.context.depth": 2,
        "llm.lenses": ["security"], "analyzers.ruff.blocking_from": "low", "analyzers.bandit.enabled": False,
        "fixes.redo": False, "deps.ttl_days": 30}})
    assert ok.status_code == 200
    v = ok.json()["values"]
    assert v["gate.block_from"] == "medium" and v["llm.context.depth"] == 2 and v["fixes.redo"] is False
    saved = yaml.safe_load((proj / ".aigit" / "config.yml").read_text(encoding="utf-8"))
    assert saved["gate"]["block_from"] == "medium" and saved["llm"]["lenses"] == ["security"]
    assert saved["analyzers"]["bandit"]["enabled"] is False and saved["analyzers"]["ruff"]["blocking_from"] == "low"
    assert saved["llm"]["context"]["mode"] == "depth"
    from aigit import config as cfgmod
    assert cfgmod.load(proj)["llm"]["min_confidence"] == 0.75                                   # lo legge il motore


def test_settings_reject_bad_values_unknown_keys_and_dangerous_ones(proj, c):
    c.put("/api/settings", headers=H, json={"changes": {"gate.block_from": "medium"}})
    before = (proj / ".aigit" / "config.yml").read_text(encoding="utf-8")
    for changes in ({"gate.block_from": "enorme"}, {"llm.min_confidence": 7}, {"deps.ttl_days": True},
                    {"llm.lenses": ["inventata"]}, {"analyzers.nonesiste.enabled": True},
                    {"analyzers.ruff.comando": "x"}, {"fixes.test_command": "rm -rf /"},          # niente comandi dalla GUI
                    {"paths.exclude": []}, {"report.browser": "x.exe"}, {}):
        r = c.put("/api/settings", headers=H, json={"changes": changes})
        assert r.status_code == 422, changes
    assert (proj / ".aigit" / "config.yml").read_text(encoding="utf-8") == before               # nulla di scritto


def test_hooks_install_and_uninstall_through_the_api(proj, c):
    assert c.post("/api/hooks", headers=H, json={"name": "pre-push", "action": "install"}).json()["pre-push"] is True
    assert hooks.status(proj)["pre-push"] is True
    assert c.post("/api/hooks", headers=H, json={"name": "pre-commit", "action": "install"}).json()["pre-commit"] is True
    assert c.post("/api/hooks", headers=H, json={"name": "pre-commit", "action": "uninstall"}).json()["pre-commit"] is False
    assert c.post("/api/hooks", headers=H, json={"name": "post-merge", "action": "install"}).status_code == 422
    assert c.post("/api/hooks", headers=H, json={"name": "pre-push", "action": "boh"}).status_code == 422


def test_assign_provider_to_a_role(proj, tmp_path, c):
    from test_llm import configure
    cfg = configure(proj, tmp_path)
    (proj / ".aigit").mkdir(exist_ok=True)
    (proj / ".aigit" / "config.yml").write_text(f"llm:\n  registry_path: {json.dumps(cfg['llm']['registry_path'])}\n", encoding="utf-8")
    s = c.get("/api/settings", headers=H).json()
    pid = s["providers"][0]["id"]
    assert s["assigned"]["fix"] == pid and all(r["ok"] for r in s["roles"])
    assert s["providers"][0]["local"] is True                                   # 127.0.0.1: locale, non cloud
    assert c.post("/api/llm/assign", headers=H, json={"role": "fix", "provider": "inesistente"}).status_code == 422
    assert c.post("/api/llm/assign", headers=H, json={"role": "boh", "provider": pid}).status_code == 422
    assert c.post("/api/llm/assign", headers=H, json={"role": "fix", "provider": pid}).status_code == 200


# ---------------------------------------------------------------------------- librerie
def test_libraries_list_from_saved_state_and_recheck(proj, c, monkeypatch):
    (proj / "requirements.txt").write_text("requests==2.19.0\nflask==3.0.0\nflask==2.0.0\n")
    calls = []

    def fake(deps):
        calls.append(list(deps))
        vuln = {"id": "GHSA-x", "aliases": ["CVE-2018-18074"], "summary": "credenziali", "modified": "2026-01-01",
                "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}],
                "affected": [{"package": {"name": "requests", "ecosystem": "PyPI"},
                              "ranges": [{"events": [{"introduced": "0"}, {"fixed": "2.20.0"}]}]}]}
        return {d: ([vuln] if d == ("PyPI", "requests", "2.19.0") else []) for d in deps}
    monkeypatch.setattr(sources, "osv_query", fake)
    monkeypatch.setattr(sources, "epss_scores", lambda cves: {x: 0.01 for x in cves})
    monkeypatch.setattr(sources, "kev_set", lambda *a, **k: set())

    first = c.get("/api/deps", headers=H).json()                       # lettura: mai la rete
    assert calls == [] and {i["status"] for i in first["items"]} <= {"unverified", "error"}
    d = c.post("/api/deps/recheck", headers=H, json={}).json()
    assert len(calls) == 1
    by = {(i["name"], i["version"]): i for i in d["items"]}
    assert by[("requests", "2.19.0")]["status"] == "vulnerable" and by[("requests", "2.19.0")]["vulns"][0]["fixed"] == ["2.20.0"]
    assert by[("flask", "3.0.0")]["versions"] == 2 and by[("flask", "2.0.0")]["versions"] == 2     # stessa libreria in 2 versioni
    assert d["items"][0]["name"] == "requests"                                                     # le vulnerabili in cima
    again = c.get("/api/deps", headers=H).json()
    assert len(calls) == 1 and {i["name"]: i["from_cache"] for i in again["items"]}["requests"] is True   # dallo stato salvato
    one = c.post("/api/deps/recheck", headers=H, json={"name": "requests"}).json()
    assert len(calls) == 2 and calls[1] == [("PyPI", "requests", "2.19.0")] and one["items"]
    assert c.post("/api/deps/recheck", headers=H, json={"name": "inesistente"}).status_code == 404


# ---------------------------------------------------------------------------- codice collegato
def test_related_code_for_a_finding_with_mode_and_depth(proj, tmp_path, c):
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(GOOD))
    r = c.get(f"/api/findings/{f['id']}/related", params={"mode": "depth", "depth": 1}, headers=H).json()
    assert r["unit"]["symbol"] == "add"
    rel = {(i["relation"], i["symbol"]): i for i in r["items"]}
    assert ("usato da", "main") in rel and rel[("usato da", "main")]["file"] == "app.py"
    assert "add(1, 2)" in rel[("usato da", "main")]["text"]
    assert c.get(f"/api/findings/{f['id']}/related", params={"mode": "depth", "depth": 0}, headers=H).json()["items"] == []
    assert c.get(f"/api/findings/{f['id']}/related", params={"depth": 9}, headers=H).status_code == 422
    assert c.get(f"/api/findings/{f['id']}/related", params={"mode": "x"}, headers=H).status_code == 422
    assert c.get("/api/findings/99999/related", headers=H).status_code == 404


# ---------------------------------------------------------------------------- export e confronto
def test_export_downloads_and_rejects_bad_formats(proj, tmp_path, c):
    cfg, store, f, _, rid = _setup(proj, tmp_path, FixFake(GOOD))
    j = c.get(f"/api/reviews/{rid}/export", params={"format": "json"}, headers=H)
    assert j.status_code == 200 and "attachment" in j.headers["content-disposition"] and f"review-{rid}.json" in j.headers["content-disposition"]
    assert json.loads(j.content)["findings"]
    h = c.get(f"/api/reviews/{rid}/export", params={"format": "html"}, headers=H)
    assert h.status_code == 200 and b"Review #" in h.content
    s = c.get(f"/api/reviews/{rid}/export", params={"format": "sarif"}, headers=H)
    assert json.loads(s.content)["version"] == "2.1.0"
    assert c.get(f"/api/reviews/{rid}/export", params={"format": "exe"}, headers=H).status_code == 422
    assert c.get("/api/reviews/999/export", params={"format": "md"}, headers=H).status_code == 404


def test_compare_two_reviews_new_fixed_and_unchanged(proj, tmp_path, c):
    cfg, store, f, _, rid1 = _setup(proj, tmp_path, FixFake(GOOD))
    (proj / "calc.py").write_text("def add(a, b):\n    return a + b\n")                 # corretto F841
    (proj / "extra.py").write_text("import os\n")                                          # nuovo F401
    import subprocess
    subprocess.run(["git", "add", "extra.py"], cwd=proj, check=True)                         # lo scope «tutto» legge i file tracciati
    rid2 = run_review(store, scopemod.build(proj, "all"), cfg, with_deps=False, with_llm=False).review_id
    d = c.get(f"/api/reviews/{rid1}/compare/{rid2}", headers=H).json()
    assert [x["rule"] for x in d["fixed"]] == ["ruff:F841"]
    assert [x["rule"] for x in d["new"]] == ["ruff:F401"] and d["new"][0]["file"] == "extra.py"
    assert isinstance(d["same"], list)
