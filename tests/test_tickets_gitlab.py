"""Adattatore GitLab contro un GitLab finto su HTTP vero, e le azioni da approvare eseguite su di esso."""
import json
import os
import subprocess
import sys

import pytest

from aigit.store import Store
from aigit.tickets import actions
from aigit.tickets.base import TicketError
from aigit.tickets.gitlab import GitlabProvider
from fakegitlab import FakeGitlab
from test_llm import _sh


@pytest.fixture
def gl():
    srv = FakeGitlab()
    srv.add(1, "Login con scadenza", "Il login deve scadere.\n\n## Acceptance criteria\n- Il token scade dopo un'ora\n", labels=["feature"])
    srv.add(3, "Bug carrello", "Totale sbagliato", state="closed")
    srv.notes[1] += [{"id": 5, "body": "Attenzione al logout", "author": {"username": "ada"}, "created_at": "2026-12-01T09:00:00Z", "system": False},
                     {"id": 6, "body": "added ~feature label", "author": {"username": "bot"}, "created_at": "2026-12-01T09:01:00Z", "system": True}]
    prov = GitlabProvider({"base_url": srv.url, "project": "acme/shop", "token": "glpat-tok"}, sleep=lambda s: None)
    yield srv, prov
    srv.close()


def test_connection_by_path_or_numeric_id_and_bad_token(gl):
    srv, p = gl
    assert p.test_connection() == "aigit-bot su acme/shop"
    assert GitlabProvider({"base_url": srv.url, "project": "77", "token": "glpat-tok"}).test_connection() == "aigit-bot su acme/shop"
    with pytest.raises(TicketError) as e:
        GitlabProvider({"base_url": srv.url, "project": "acme/shop", "token": "sbagliato"}, sleep=lambda s: None).test_connection()
    assert e.value.status == 401 and "autenticazione rifiutata" in str(e.value) and "sbagliato" not in str(e.value)
    with pytest.raises(TicketError) as e:
        GitlabProvider({"base_url": srv.url, "project": "altro/progetto", "token": "glpat-tok"}).test_connection()
    assert e.value.status == 404
    with pytest.raises(TicketError, match="percorso"):
        GitlabProvider({"project": "senzaslash", "token": "x"})


def test_get_issue_ignores_system_notes_and_maps_state_and_key(gl):
    srv, p = gl
    i = p.get_issue("GL-1")
    assert (i.key, i.status, i.reporter, i.labels) == ("GL-1", "Open", "reporter", ["feature"])
    assert [c.body for c in i.comments] == ["Attenzione al logout"]                        # la nota di sistema non e' un commento
    assert p.get_issue("#3").status == "Closed" and p.get_issue("3").key == "GL-3"
    with pytest.raises(TicketError) as e:
        p.get_issue("GL-99")
    assert e.value.status == 404
    with pytest.raises(TicketError, match="non valida"):
        p.get_issue("PROJ-1")
    assert [i.key for i in p.search("login")] == ["GL-1"]


def test_transitions_comments_labels_create_and_real_links(gl):
    srv, p = gl
    assert [(t.id, t.to_status) for t in p.list_transitions("GL-1")] == [("close", "Closed")]
    p.transition("GL-1", "close")
    assert srv.issues[1]["state"] == "closed" and p.list_transitions("GL-1")[0].id == "reopen"
    p.transition("GL-1", "reopen")
    assert srv.issues[1]["state"] == "opened"
    with pytest.raises(TicketError, match="sconosciuta"):
        p.transition("GL-1", "boh")
    cid = p.add_comment("GL-1", "Riepilogo")
    p.update_comment("GL-1", cid, "Riepilogo aggiornato")
    assert [n["body"] for n in srv.notes[1]][-1] == "Riepilogo aggiornato"
    with pytest.raises(TicketError) as e:
        p.update_comment("GL-1", "424242", "x")
    assert e.value.status == 404
    p.add_labels("GL-1", ["aigit-ok", "feature"])
    assert srv.issues[1]["labels"] == ["feature", "aigit-ok"]
    new = p.create_issue("acme/shop", "Funzione lunga", "Trovata da aigit", labels=["debito"])
    assert new == "GL-4" and srv.issues[4]["labels"] == ["debito"]
    p.link_issues(new, "GL-1")
    assert srv.links == [(4, 1)] and not srv.notes[4]                                      # collegamento vero, nessun commento
    srv.no_links = True
    p.link_issues(new, "GL-3")                                                             # il server rifiuta: ripiego su un commento
    assert srv.notes[4][-1]["body"] == "Collegato a GL-3"
    with pytest.raises(TicketError, match="solo nel progetto"):
        p.create_issue("altri/repo", "x", "y")


def test_rate_limit_is_waited_out(gl):
    srv, p = gl
    srv.throttle = 2
    waits = []
    p2 = GitlabProvider({"base_url": srv.url, "project": "acme/shop", "token": "glpat-tok"}, sleep=waits.append)
    assert p2.get_issue("GL-1").key == "GL-1" and len(waits) == 2


def test_approved_actions_run_on_gitlab(gl, tmp_path):
    srv, p = gl
    w = tmp_path / "w"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    store = Store(w)
    a = actions._add(store, 1, "GL-1", "comment", {"text": "PASSATO"}, "c", "i1")
    t = actions._add(store, 1, "GL-1", "transition", {"to": "Closed"}, "t", "i2")
    with pytest.raises(PermissionError):
        actions.execute(store, p, a)
    actions.decide(store, [a, t], True)
    assert all(r["ok"] for r in actions.run_approved(store, p)) and srv.issues[1]["state"] == "closed"
    a2 = actions._add(store, 2, "GL-1", "comment", {"text": "BLOCCATO"}, "c", "i3")
    actions.decide(store, [a2], True)
    actions.run_approved(store, p)
    bodies = [n["body"] for n in srv.notes[1] if not n["system"]]
    assert bodies.count("BLOCCATO") == 1 and "PASSATO" not in bodies


def test_cli_connect_gitlab_keeps_the_token_out_of_the_files(tmp_path, gl):
    srv, p = gl
    f = tmp_path / "t.json"
    env = {**os.environ, "AIGIT_TICKETS_FILE": str(f), "GL_TOK": "glpat-tok", "PYTHONPATH": str(__import__("pathlib").Path(__import__("aigit").__file__).resolve().parents[1])}
    run = lambda *a: subprocess.run([sys.executable, "-m", "aigit.cli", "ticket", *a], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    r = run("connect", "gl", "--type", "gitlab", "--project", "acme/shop", "--url", srv.url, "--token-env", "GL_TOK")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "glpat-tok" not in f.read_text(encoding="utf-8") and json.loads(f.read_text(encoding="utf-8"))["connections"]["gl"]["project"] == "acme/shop"
    r = run("test", "gl")
    assert r.returncode == 0 and "aigit-bot su acme/shop" in r.stdout
    assert run("connect", "x", "--type", "gitlab", "--token-env", "GL_TOK").returncode == 1
