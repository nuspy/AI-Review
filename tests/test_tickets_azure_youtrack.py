"""Adattatori Azure DevOps e YouTrack contro server finti su HTTP vero, e le azioni da approvare eseguite su di essi."""
import json
import os
import subprocess
import sys

import pytest

from aigit.store import Store
from aigit.tickets import actions
from aigit.tickets.azure import AzureProvider
from aigit.tickets.base import TicketError
from aigit.tickets.youtrack import YoutrackProvider
from fakeazure import FakeAzure
from fakeyoutrack import FakeYoutrack
from test_llm import _sh


@pytest.fixture
def az():
    srv = FakeAzure()
    srv.add(1, "Login con scadenza", "<div>Il login deve <b>scadere</b>.</div><ul><li>token</li></ul>", ac="<div>Il token scade dopo un'ora</div>", tags="feature; web")
    srv.add(2, "Bug carrello", "Totale sbagliato", state="New", typ="Bug")
    srv.comments[1].append({"id": 7, "text": "<div>Attenzione al <i>logout</i></div>", "createdBy": {"displayName": "Ada"}, "createdDate": "2026-12-01T09:00:00Z"})
    prov = AzureProvider({"base_url": srv.url, "project": "Shop", "token": "pat-tok"}, sleep=lambda s: None)
    yield srv, prov
    srv.close()


@pytest.fixture
def yt():
    srv = FakeYoutrack()
    srv.add("SHOP-1", "Login con scadenza", "Il login deve scadere.\n\n## Acceptance criteria\n- Il token scade dopo un'ora\n", tags=["feature"])
    srv.add("SHOP-3", "Bug carrello", "Totale sbagliato", state="Done")
    srv.issues["SHOP-1"]["comments"].append({"id": "4-1", "text": "Attenzione al logout", "created": 1766000000000, "author": {"login": "ada"}})
    prov = YoutrackProvider({"base_url": srv.url, "project": "SHOP", "token": "perm:tok"}, sleep=lambda s: None)
    yield srv, prov
    srv.close()


# --- Azure DevOps -------------------------------------------------------------------
def test_azure_connection_and_errors(az):
    srv, p = az
    assert p.test_connection() == "aigit-bot su Shop"
    with pytest.raises(TicketError) as e:
        AzureProvider({"base_url": srv.url, "project": "Shop", "token": "sbagliato"}, sleep=lambda s: None).test_connection()
    assert e.value.status == 401 and "autenticazione rifiutata" in str(e.value) and "sbagliato" not in str(e.value)
    with pytest.raises(TicketError) as e:
        AzureProvider({"base_url": srv.url, "project": "Altro", "token": "pat-tok"}).test_connection()
    assert e.value.status == 404
    with pytest.raises(TicketError, match="project"):
        AzureProvider({"base_url": srv.url, "token": "x"})
    with pytest.raises(TicketError, match="organization"):
        AzureProvider({"project": "Shop", "token": "x"})


def test_azure_get_issue_reads_html_as_text_and_maps_fields(az):
    srv, p = az
    i = p.get_issue("AZ-1")
    assert (i.key, i.status, i.issue_type, i.assignee, i.reporter, i.labels) == ("AZ-1", "To Do", "Task", "Ada", "Rep", ["feature", "web"])
    assert "scadere" in i.description and "<" not in i.description and "- token" in i.description
    assert i.criteria_text == "Il token scade dopo un'ora"
    assert [c.body for c in i.comments] == ["Attenzione al logout"]
    assert p.get_issue("#2").status == "New" and p.get_issue("2").key == "AZ-2"
    with pytest.raises(TicketError) as e:
        p.get_issue("AZ-99")
    assert e.value.status == 404
    with pytest.raises(TicketError, match="non valida"):
        p.get_issue("PROJ-1")
    assert [x.key for x in p.search("login")] == ["AZ-1"]
    assert [x.key for x in p.search("SELECT [System.Id] FROM WorkItems WHERE [System.Title] CONTAINS 'carrello'")] == ["AZ-2"]
    assert p.search("it's nothing") == []


def test_azure_transitions_comments_labels_create_and_links(az):
    srv, p = az
    assert [t.id for t in p.list_transitions("AZ-1")] == ["Doing", "Done"]
    p.transition("AZ-1", "Done")
    assert srv.items[1]["fields"]["System.State"] == "Done"
    with pytest.raises(TicketError, match="stato non valido"):
        p.transition("AZ-1", "Boh")
    cid = p.add_comment("AZ-1", "Riepilogo <script>\nseconda riga")
    assert srv.comments[1][-1]["text"] == "Riepilogo &lt;script&gt;<br>seconda riga"
    p.update_comment("AZ-1", cid, "Aggiornato")
    assert srv.comments[1][-1]["text"] == "Aggiornato"
    with pytest.raises(TicketError) as e:
        p.update_comment("AZ-1", "424242", "x")
    assert e.value.status == 404
    p.add_labels("AZ-1", ["aigit-ok", "web"])
    assert srv.items[1]["fields"]["System.Tags"] == "feature; web; aigit-ok"
    new = p.create_issue("Shop", "Funzione lunga", "Trovata da aigit", labels=["debito"])
    assert new == "AZ-3" and srv.items[3]["fields"]["System.Tags"] == "debito" and srv.items[3]["fields"]["System.WorkItemType"] == "Task"
    p.link_issues(new, "AZ-1")
    assert srv.items[3]["relations"][0]["rel"] == "System.LinkTypes.Related" and srv.items[3]["relations"][0]["url"].endswith("/workItems/1")
    with pytest.raises(TicketError, match="solo nel progetto"):
        p.create_issue("Altro", "x", "y")


def test_azure_rate_limit_is_waited_out(az):
    srv, p = az
    srv.throttle = 2
    waits = []
    assert AzureProvider({"base_url": srv.url, "project": "Shop", "token": "pat-tok"}, sleep=waits.append).get_issue("AZ-1").key == "AZ-1" and len(waits) == 2


def test_approved_actions_run_on_azure(az, tmp_path):
    srv, p = az
    w = tmp_path / "w"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    store = Store(w)
    a = actions._add(store, 1, "AZ-1", "comment", {"text": "PASSATO"}, "c", "i1")
    t = actions._add(store, 1, "AZ-1", "transition", {"to": "Done"}, "t", "i2")
    with pytest.raises(PermissionError):
        actions.execute(store, p, a)
    actions.decide(store, [a, t], True)
    assert all(r["ok"] for r in actions.run_approved(store, p)) and srv.items[1]["fields"]["System.State"] == "Done"
    a2 = actions._add(store, 2, "AZ-1", "comment", {"text": "BLOCCATO"}, "c", "i3")
    actions.decide(store, [a2], True)
    actions.run_approved(store, p)
    texts = [c["text"] for c in srv.comments[1]]
    assert texts.count("BLOCCATO") == 1 and "PASSATO" not in texts


# --- YouTrack -------------------------------------------------------------------------
def test_youtrack_connection_and_errors(yt):
    srv, p = yt
    assert p.test_connection() == "aigit-bot"
    with pytest.raises(TicketError) as e:
        YoutrackProvider({"base_url": srv.url, "token": "sbagliato"}, sleep=lambda s: None).test_connection()
    assert e.value.status == 401 and "sbagliato" not in str(e.value)
    with pytest.raises(TicketError, match="base_url"):
        YoutrackProvider({"token": "x"})


def test_youtrack_get_issue_reads_custom_fields(yt):
    srv, p = yt
    i = p.get_issue("shop-1")
    assert (i.key, i.status, i.issue_type, i.assignee, i.reporter, i.labels) == ("SHOP-1", "Open", "Task", "ada", "rep", ["feature"])
    assert [c.body for c in i.comments] == ["Attenzione al logout"] and i.url.endswith("/issue/SHOP-1")
    assert p.get_issue("SHOP-3").status == "Done"
    with pytest.raises(TicketError) as e:
        p.get_issue("SHOP-99")
    assert e.value.status == 404
    with pytest.raises(TicketError, match="non valida"):
        p.get_issue("123")
    assert [x.key for x in p.search("login")] == ["SHOP-1"]


def test_youtrack_transitions_comments_tags_create_and_links(yt):
    srv, p = yt
    assert [t.id for t in p.list_transitions("SHOP-1")] == ["In Progress", "Done"]
    p.transition("SHOP-1", "In Progress")
    assert srv.commands[-1] == ("SHOP-1", "State {In Progress}") and p.get_issue("SHOP-1").status == "In Progress"
    with pytest.raises(TicketError, match="valore sconosciuto"):
        p.transition("SHOP-1", "Boh")
    cid = p.add_comment("SHOP-1", "Riepilogo")
    p.update_comment("SHOP-1", cid, "Riepilogo aggiornato")
    assert srv.issues["SHOP-1"]["comments"][-1]["text"] == "Riepilogo aggiornato"
    with pytest.raises(TicketError) as e:
        p.update_comment("SHOP-1", "9-9", "x")
    assert e.value.status == 404
    p.add_labels("SHOP-1", ["aigit-ok", "due parole"])
    assert [t["name"] for t in srv.issues["SHOP-1"]["tags"]] == ["feature", "aigit-ok", "due parole"] and srv.commands[-1][1] == "tag {due parole}"
    new = p.create_issue("SHOP", "Funzione lunga", "Trovata da aigit", labels=["debito"])
    assert new == "SHOP-4" and [t["name"] for t in srv.issues[new]["tags"]] == ["debito"]
    p.link_issues(new, "SHOP-1")
    assert srv.issues[new]["links"][0]["issues"][0]["idReadable"] == "SHOP-1"
    with pytest.raises(TicketError, match="non trovato"):
        p.create_issue("NOPE", "x", "y")


def test_youtrack_rate_limit_is_waited_out(yt):
    srv, p = yt
    srv.throttle = 2
    waits = []
    assert YoutrackProvider({"base_url": srv.url, "token": "perm:tok"}, sleep=waits.append).get_issue("SHOP-1").key == "SHOP-1" and len(waits) == 2


def test_approved_actions_run_on_youtrack(yt, tmp_path):
    srv, p = yt
    w = tmp_path / "w"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    store = Store(w)
    a = actions._add(store, 1, "SHOP-1", "comment", {"text": "PASSATO"}, "c", "i1")
    t = actions._add(store, 1, "SHOP-1", "transition", {"to": "Done"}, "t", "i2")
    with pytest.raises(PermissionError):
        actions.execute(store, p, a)
    actions.decide(store, [a, t], True)
    assert all(r["ok"] for r in actions.run_approved(store, p)) and p.get_issue("SHOP-1").status == "Done"
    a2 = actions._add(store, 2, "SHOP-1", "comment", {"text": "BLOCCATO"}, "c", "i3")
    actions.decide(store, [a2], True)
    actions.run_approved(store, p)
    texts = [c["text"] for c in srv.issues["SHOP-1"]["comments"]]
    assert texts.count("BLOCCATO") == 1 and "PASSATO" not in texts


# --- riga di comando -------------------------------------------------------------------
def test_cli_connect_azure_and_youtrack_keep_tokens_out_of_the_files(tmp_path, az, yt):
    f = tmp_path / "t.json"
    env = {**os.environ, "AIGIT_TICKETS_FILE": str(f), "AZ_PAT": "pat-tok", "YT_TOK": "perm:tok",
           "PYTHONPATH": str(__import__("pathlib").Path(__import__("aigit").__file__).resolve().parents[1])}
    run = lambda *a: subprocess.run([sys.executable, "-m", "aigit.cli", "ticket", *a], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    r = run("connect", "az", "--type", "azure", "--project", "Shop", "--url", az[0].url, "--token-env", "AZ_PAT")
    assert r.returncode == 0, r.stdout + r.stderr
    r = run("connect", "yt", "--type", "youtrack", "--project", "SHOP", "--url", yt[0].url, "--token-env", "YT_TOK")
    assert r.returncode == 0, r.stdout + r.stderr
    raw = f.read_text(encoding="utf-8")
    assert "pat-tok" not in raw and "perm:tok" not in raw and json.loads(raw)["connections"]["az"]["project"] == "Shop"
    assert "aigit-bot su Shop" in run("test", "az").stdout and "aigit-bot" in run("test", "yt").stdout
    assert run("connect", "x", "--type", "azure", "--token-env", "AZ_PAT").returncode == 1
    assert run("connect", "y", "--type", "youtrack", "--token-env", "YT_TOK").returncode == 1
