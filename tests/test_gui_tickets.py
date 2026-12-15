"""Scheda «Ticket» della GUI: lettura, correzione dei criteri, e soprattutto l'approvazione: niente parte verso il sistema di
ticket se non l'ha approvata l'utente, azione per azione."""
import pytest
import yaml
from fastapi.testclient import TestClient

from aigit.gui.server import create_app
from aigit.store import Store
from aigit.tickets import actions
from test_tickets_flow import TicketLlm, do_review, env, issue_of, repo  # noqa: F401  (env e repo sono fixture)

H = {"X-Aigit-Token": "tok"}


@pytest.fixture
def gui(env, tmp_path):
    repo, cfg, fake_path = env
    out, store = do_review(repo, cfg)
    store.close()
    d = repo / ".aigit"
    d.mkdir(exist_ok=True)
    (d / "config.yml").write_text(yaml.safe_dump({
        "tickets": {"enabled": True, "connection": "test", "conformance": True,
                    "on": cfg["tickets"]["on"]},
        "llm": {"registry_path": str(tmp_path / "nessun-provider.json")}, "deps": {"enabled": False}}), encoding="utf-8")
    return TestClient(create_app(repo, token="tok")), repo, fake_path


def test_the_page_data_lists_tickets_criteria_with_judgment_and_planned_actions(gui):
    c, repo, _ = gui
    d = c.get("/api/tickets", headers=H).json()
    assert d["enabled"] and d["connection"] == "test" and d["connection_public"]["type"] == "fake"
    assert [t["key"] for t in d["tickets"]] == ["PROJ-12", "PROJ-30"]
    t = d["tickets"][0]
    assert t["source"] == "rete" and t["summary"] == "Login con scadenza" and t["judged"]
    st = {i["id"]: i["check"]["status"] for i in t["criteria"]["items"]}
    assert st == {"C1": "satisfied", "C2": "unsatisfied"}
    assert t["out_of_scope"][0]["file"] == "extra.py"
    assert {a["status"] for a in d["actions"]} == {"planned"} and len(d["actions"]) == 6
    assert c.get("/api/tickets").status_code == 401                                   # senza token


def test_disabled_integration_says_so_and_lists_connections(env, tmp_path):
    repo, cfg, _ = env
    (repo / ".aigit").mkdir(exist_ok=True)
    (repo / ".aigit" / "config.yml").write_text("tickets:\n  enabled: false\n", encoding="utf-8")
    d = TestClient(create_app(repo, token="tok")).get("/api/tickets", headers=H).json()
    assert d["enabled"] is False and d["tickets"] == [] and d["connections"] == ["test"]


def test_hand_edited_criteria_drop_the_old_judgment_of_changed_text(gui):
    c, repo, _ = gui
    r = c.put("/api/tickets/PROJ-12/criteria", headers=H, json={"texts": ["- Il token scade dopo un'ora", "Una cosa del tutto nuova", "  "]})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["text"] for i in items] == ["Il token scade dopo un'ora", "Una cosa del tutto nuova"] and r.json()["edited"]
    t = c.get("/api/tickets", headers=H).json()["tickets"][0]["criteria"]
    by = {i["id"]: i for i in t["items"]}
    assert by["C1"]["check"]["status"] == "satisfied"            # testo uguale a quello giudicato: il giudizio resta
    assert by["C2"]["check"] is None                             # testo cambiato: nessun giudizio attribuito a un'altra frase
    assert t["origin"] == "corretti a mano"
    assert c.put("/api/tickets/PROJ-12/criteria", headers=H, json={"texts": "no"}).status_code == 422
    assert c.put("/api/tickets/NOPE-1/criteria", headers=H, json={"texts": ["x"]}).status_code == 404


def test_refresh_of_criteria_redoes_them_from_the_ticket_without_a_model(gui):
    c, *_ = gui
    c.put("/api/tickets/PROJ-12/criteria", headers=H, json={"texts": ["solo mio"]})
    r = c.post("/api/tickets/PROJ-12/criteria/refresh", headers=H).json()
    assert [i["text"] for i in r["items"]] == ["Il token scade dopo un'ora", "Il logout cancella la sessione"] and not r["edited"]
    assert "modello non disponibile" in r["note"]


def test_running_without_approval_writes_nothing_and_needs_explicit_ids(gui):
    c, repo, fake_path = gui
    r = c.post("/api/tickets/actions/run", headers=H, json={})
    assert r.status_code == 200 and r.json()["results"] == []
    j = issue_of(fake_path, "PROJ-12")
    assert j.status == "In Progress" and j.comments == [] and j.labels == []
    assert c.post("/api/tickets/actions/decide", headers=H, json={"ids": [], "approve": True}).status_code == 422
    assert c.post("/api/tickets/actions/decide", headers=H, json={"approve": True}).status_code == 422
    assert c.post("/api/tickets/actions/decide", headers=H, json={"ids": [1], "approve": "si"}).status_code == 422
    assert c.post("/api/tickets/actions/decide", headers=H, json={"ids": [True], "approve": True}).status_code == 422


def test_approve_edit_then_run_writes_only_the_approved_actions(gui):
    c, repo, fake_path = gui
    acts = c.get("/api/tickets", headers=H).json()["actions"]
    comment = next(a for a in acts if a["key"] == "PROJ-12" and a["kind"] == "comment")
    label = next(a for a in acts if a["key"] == "PROJ-12" and a["kind"] == "labels")
    e = c.put(f"/api/tickets/actions/{comment['id']}", headers=H, json={"text": "Testo scritto da me"})
    assert e.status_code == 200
    assert next(a for a in e.json()["actions"] if a["id"] == comment["id"])["params"]["text"] == "Testo scritto da me"
    assert c.put(f"/api/tickets/actions/{label['id']}", headers=H, json={"text": "x"}).status_code == 422       # solo i commenti
    d = c.post("/api/tickets/actions/decide", headers=H, json={"ids": [comment["id"], label["id"]], "approve": True}).json()
    assert sorted(d["changed"]) == sorted([comment["id"], label["id"]])
    assert c.put(f"/api/tickets/actions/{comment['id']}", headers=H, json={"text": "tardi"}).status_code == 409   # gia' approvata
    run = c.post("/api/tickets/actions/run", headers=H, json={}).json()
    assert [r["ok"] for r in run["results"]] == [True, True]
    j = issue_of(fake_path, "PROJ-12")
    assert j.comments[0].body == "Testo scritto da me" and j.labels == ["aigit-ok"]
    assert j.status == "In Progress"                                                  # la transizione non era stata approvata
    assert issue_of(fake_path, "PROJ-30").comments == []
    left = {a["status"] for a in run["actions"]}
    assert left == {"planned", "done"}


def test_rejected_actions_never_run(gui):
    c, repo, fake_path = gui
    ids = [a["id"] for a in c.get("/api/tickets", headers=H).json()["actions"]]
    c.post("/api/tickets/actions/decide", headers=H, json={"ids": ids, "approve": False})
    assert c.post("/api/tickets/actions/run", headers=H, json={}).json()["results"] == []
    assert issue_of(fake_path, "PROJ-12").comments == []


def test_a_failed_run_is_reported_and_the_connection_problem_does_not_crash(gui, monkeypatch, tmp_path):
    c, repo, fake_path = gui
    acts = c.get("/api/tickets", headers=H).json()["actions"]
    tr = next(a for a in acts if a["key"] == "PROJ-12" and a["kind"] == "transition")
    c.post("/api/tickets/actions/decide", headers=H, json={"ids": [tr["id"]], "approve": True})
    # collegamento che non esiste piu': errore chiaro, azione ancora «approved», niente scritto
    monkeypatch.setenv("AIGIT_TICKETS_FILE", str(tmp_path / "vuoto.json"))
    r = c.post("/api/tickets/actions/run", headers=H, json={})
    assert r.status_code == 422 and r.json()["detail"]
    assert next(a for a in c.get("/api/tickets", headers=H).json()["actions"] if a["id"] == tr["id"])["status"] == "approved"


def test_refresh_reads_the_ticket_and_says_when_it_cannot(gui, monkeypatch, tmp_path):
    c, repo, fake_path = gui
    r = c.post("/api/tickets/PROJ-12/refresh", headers=H)
    assert r.status_code == 200 and r.json()["source"] == "rete" and r.json()["status"] == "In Progress"
    assert c.post("/api/tickets/ZZ-9/refresh", headers=H).status_code == 422


def test_study_from_the_gui_without_a_model_writes_locally_and_only_lists_what_it_found(gui):
    c, repo, fake_path = gui
    assert c.get("/api/tickets/PROJ-12/study", headers=H).json() == {"exists": False, "key": "PROJ-12"}
    assert c.get("/api/tickets/PROJ-12/study/html", headers=H).status_code == 404
    r = c.post("/api/tickets/PROJ-12/study", headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["exists"] and d["version"] == 1 and d["understand"] is None and d["code"][0]["file"] == "app.py"
    assert any("modello" in n for n in d["notes"])
    assert (repo / ".aigit" / "studies" / "PROJ-12.md").is_file()
    page = c.get("/api/tickets/PROJ-12/study/html", headers=H)
    assert page.status_code == 200 and "Pre-studio PROJ-12" in page.text
    assert [s["key"] for s in c.get("/api/tickets", headers=H).json()["studies"]] == ["PROJ-12"]
    assert c.post("/api/tickets/NOPE-1/study", headers=H).status_code == 404
    j = issue_of(fake_path, "PROJ-12")
    assert j.comments == [] and j.labels == []                                     # il pre-studio non scrive sul ticket


def test_implement_endpoint_refuses_without_a_plan_and_never_touches_files(gui):
    c, repo, fake_path = gui
    before = (repo / "app.py").read_text(encoding="utf-8")
    r = c.post("/api/tickets/PROJ-12/implement", headers=H)
    assert r.status_code == 422 and "pre-studio" in r.json()["detail"]
    c.post("/api/tickets/PROJ-12/study", headers=H)                                    # senza modello: nessun piano
    r = c.post("/api/tickets/PROJ-12/implement", headers=H)
    assert r.status_code == 422 and "piano" in r.json()["detail"]
    assert (repo / "app.py").read_text(encoding="utf-8") == before
    assert c.post("/api/tickets/PROJ-12/implement").status_code == 401
