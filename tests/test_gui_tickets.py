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


# ---- comunicazioni (bozze), collegamenti a mano e novita': nulla parte senza il «si'» dell'utente su quella bozza
def _study_questions(repo, cfg):
    from aigit.llm import LlmGateway
    from aigit.tickets import study
    from test_tickets_study import StudyLlm, issue_cached
    store = Store(repo)
    issue = issue_cached(repo, repo.parent / "fake-jira.json", store)
    study.run(store, LlmGateway(cfg, store, transport=StudyLlm()), cfg, repo, issue)
    store.close()


def test_drafts_from_the_study_are_edited_and_sent_only_after_an_explicit_yes(gui, env, tmp_path, monkeypatch):
    from fakesmtp import FakeSmtp
    from aigit.tickets import messages
    c, repo, fake_path = gui
    cfg = env[1]
    _study_questions(repo, cfg)
    srv = FakeSmtp()
    monkeypatch.setenv("AIGIT_MAIL_FILE", str(tmp_path / "mail.json"))
    monkeypatch.setenv("SMTP_PW", "pw")
    messages.mail_save({"host": "127.0.0.1", "port": srv.port, "security": "none", "user": "bot", "password_env": "SMTP_PW", "from_addr": "aigit@example.org"})
    try:
        v = c.get("/api/tickets/PROJ-12/comms", headers=H).json()
        assert v["mail"]["configured"] and v["mail"]["from"] == "aigit@example.org" and v["drafts"] == [] and "password" not in str(v["mail"])
        v = c.post("/api/tickets/PROJ-12/drafts", headers=H, json={"channel": "email", "from_study": True}).json()
        d = v["drafts"][0]
        assert d["status"] == "draft" and "Dopo quanto scade il token?" in d["body"] and srv.messages == []
        assert c.post(f"/api/tickets/drafts/{d['id']}/send", headers=H, json={}).status_code == 409           # non approvata: non parte
        r = c.post(f"/api/tickets/drafts/{d['id']}/send", headers=H, json={"approve": True, "expect_body": d["body"], "expect_to": d["to_addr"]})
        assert r.status_code == 422 and srv.messages == []                                                      # manca il destinatario
        v = c.put(f"/api/tickets/drafts/{d['id']}", headers=H, json={"to": "ada@example.org", "body": d["body"] + "\nP.S. grazie"}).json()
        d2 = v["drafts"][0]
        r = c.post(f"/api/tickets/drafts/{d['id']}/send", headers=H, json={"approve": True, "expect_body": d["body"], "expect_to": "ada@example.org"})
        assert r.status_code == 409 and srv.messages == []                                                      # il testo e' cambiato dopo la lettura
        r = c.post(f"/api/tickets/drafts/{d['id']}/send", headers=H, json={"approve": True, "expect_body": d2["body"], "expect_to": d2["to_addr"]})
        assert r.status_code == 200 and r.json()["result"]["ok"] and len(srv.messages) == 1 and "P.S. grazie" in srv.messages[0]["body"]
        assert r.json()["drafts"][0]["status"] == "sent" and r.json()["log"][0]["ok"] == 1
        assert c.post(f"/api/tickets/drafts/{d['id']}/send", headers=H, json={"approve": True, "expect_body": d2["body"], "expect_to": d2["to_addr"]}).status_code == 422 and len(srv.messages) == 1          # una bozza inviata non riparte
    finally:
        srv.close()


def test_comment_drafts_reach_the_ticket_only_when_sent_and_discard_works(gui, env):
    c, repo, fake_path = gui
    _study_questions(repo, env[1])
    d = c.post("/api/tickets/PROJ-12/drafts", headers=H, json={"channel": "comment", "from_study": True}).json()["drafts"][0]
    assert issue_of(fake_path, "PROJ-12").comments == []
    r = c.post(f"/api/tickets/drafts/{d['id']}/send", headers=H, json={"approve": True, "expect_body": d["body"], "expect_to": ""})
    assert r.status_code == 200 and [x.body for x in issue_of(fake_path, "PROJ-12").comments] == [d["body"]]
    d2 = c.post("/api/tickets/PROJ-12/drafts", headers=H, json={"channel": "comment", "subject": "", "body": "bozza inutile"}).json()["drafts"][-1]
    assert c.post(f"/api/tickets/drafts/{d2['id']}/discard", headers=H).json()["drafts"][-1]["status"] == "discarded"
    assert c.post(f"/api/tickets/drafts/{d2['id']}/send", headers=H, json={}).status_code == 409
    assert c.post("/api/tickets/PROJ-12/drafts", headers=H, json={"channel": "fax", "body": "x"}).status_code == 422
    assert c.post("/api/tickets/PROJ-12/drafts", headers=H, json={"channel": "comment", "body": "  "}).status_code == 422


def test_manual_links_validate_the_path_and_events_come_from_sync(gui, env):
    from aigit.tickets.fake import FakeTicketProvider
    c, repo, fake_path = gui
    cfg = env[1]
    v = c.post("/api/tickets/PROJ-12/links", headers=H, json={"file": "app.py", "symbol": "login", "reason": "qui nasce il token"}).json()
    assert [(l["file"], l["symbol"]) for l in v["links"]] == [("app.py", "login")]
    assert c.post("/api/tickets/PROJ-12/links", headers=H, json={"file": "../fuori.txt"}).status_code == 422
    assert c.post("/api/tickets/PROJ-12/links", headers=H, json={"file": "inesistente.py"}).status_code == 422
    assert c.delete("/api/tickets/PROJ-12/links?file=app.py&symbol=login", headers=H).json()["links"] == []
    assert c.delete("/api/tickets/PROJ-12/links?file=app.py", headers=H).status_code == 404
    _study_questions(repo, cfg)
    assert c.post("/api/tickets/sync", headers=H, json={"keys": ["PROJ-12"]}).json()["news"] == {}
    FakeTicketProvider(path=fake_path).add_comment("PROJ-12", "Sono 30 minuti")
    s = c.post("/api/tickets/sync", headers=H, json={}).json()
    assert s["news"]["PROJ-12"][0]["kind"] == "comment"
    v = c.get("/api/tickets/PROJ-12/comms", headers=H).json()
    assert v["stale"] and "30 minuti" in v["events"][0]["detail"]
    v = c.post("/api/tickets/PROJ-12/events/seen", headers=H).json()
    assert v["events"] == [] and not v["stale"]
    assert c.post("/api/tickets/sync", headers=H, json={"keys": "PROJ-12"}).status_code == 422


def test_closed_ticket_is_only_proposed_in_the_page_and_applied_by_the_chosen_problem(gui):
    from aigit.models import Finding, Severity
    from aigit.tickets import reconcile
    from aigit.tickets.fake import FakeTicketProvider
    c, repo, fake_path = gui
    store = Store(repo)
    rid = store.start_review("all")
    store.add_finding(rid, Finding("ruff", "F401", "style", Severity.LOW, "import inutile", "app.py", 1, 1, fingerprint="aa11bb22cc33dd44ee55"), False)
    store.finish_review(rid, False, {})
    reconcile.link(store, "aa11bb22cc33dd44ee55", "PROJ-30")
    store.close()
    assert c.get("/api/tickets/reconcile", headers=H).json()["proposals"] == []
    p = FakeTicketProvider(path=fake_path)
    p.issues["PROJ-30"].status = "Done"
    p._save()
    assert c.post("/api/tickets/sync", headers=H, json={"keys": ["PROJ-30"]}).json()["checked"] == 1
    props = c.get("/api/tickets/reconcile", headers=H).json()["proposals"]
    assert [(x["kind"], x["to"]) for x in props] == [("fixed", "fixed")]
    assert Store(repo).finding_by_fp("aa11bb22cc33dd44ee55")["status"] == "open"        # guardare non cambia nulla
    assert c.post("/api/tickets/reconcile", headers=H, json={}).status_code == 422       # serve dire quali
    assert c.post("/api/tickets/reconcile", headers=H, json={"fingerprints": []}).status_code == 422
    assert c.post("/api/tickets/reconcile", json={"fingerprints": ["x"]}).status_code == 401
    assert c.post("/api/tickets/reconcile", headers=H, json={"fingerprints": ["aa11bb22cc33dd44ee55"]}).json()["proposals"] == []
    assert Store(repo).finding_by_fp("aa11bb22cc33dd44ee55")["status"] == "fixed"
