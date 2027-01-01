"""Adattatore GitHub Issues contro un GitHub finto su HTTP vero, e le azioni da approvare eseguite su di esso."""
import json

import pytest

from aigit.store import Store
from aigit.store import _Shared
from aigit.tickets import actions, criteria as crit
from aigit.tickets.base import TicketError
from aigit.tickets.connections import open_provider, save
from aigit.tickets.github import GithubProvider
from fakegithub import FakeGithub
from test_llm import _sh


@pytest.fixture
def gh():
    srv = FakeGithub()
    srv.add(1, "Login con scadenza", "Il login deve scadere.\n\n## Acceptance criteria\n- Il token scade dopo un'ora\n- Il logout cancella la sessione\n", labels=["feature"])
    srv.add(2, "Una pull request", "x", pull_request=True)
    srv.add(3, "Bug nel carrello", "Il totale e' sbagliato", state="closed", labels=["bug"])
    srv.comments[1].append({"id": 7, "user": {"login": "ada"}, "created_at": "2026-12-01T09:00:00Z", "body": "Attenzione al logout"})
    prov = GithubProvider({"base_url": srv.url, "repo": "acme/shop", "token": "ghp_tok"}, sleep=lambda s: None)
    yield srv, prov
    srv.close()


def test_connection_checks_token_and_repository_and_never_leaks_the_token(gh):
    srv, p = gh
    assert p.test_connection() == "aigit-bot su acme/shop"
    with pytest.raises(TicketError) as e:
        GithubProvider({"base_url": srv.url, "repo": "acme/shop", "token": "ghp_sbagliato"}, sleep=lambda s: None).test_connection()
    assert e.value.status == 401 and "autenticazione rifiutata" in str(e.value) and "ghp_sbagliato" not in str(e.value)
    with pytest.raises(TicketError) as e:
        GithubProvider({"base_url": srv.url, "repo": "acme/altro", "token": "ghp_tok"}, sleep=lambda s: None).test_connection()
    assert e.value.status == 404
    with pytest.raises(TicketError, match="proprietario/nome"):
        GithubProvider({"repo": "senza-slash", "token": "x"})
    with pytest.raises(TicketError, match="nessun token"):
        GithubProvider({"repo": "a/b"})


def test_get_issue_maps_fields_comments_and_the_key_prefix(gh):
    srv, p = gh
    i = p.get_issue("GH-1")
    assert (i.key, i.summary, i.status, i.reporter, i.labels) == ("GH-1", "Login con scadenza", "Open", "reporter", ["feature"])
    assert i.comments[0].author == "ada" and i.comments[0].body == "Attenzione al logout" and i.url.endswith("/issues/1")
    assert p.get_issue("#1").key == "GH-1" and p.get_issue("1").key == "GH-1"
    assert p.get_issue("GH-3").status == "Closed"
    with pytest.raises(TicketError, match="pull request"):
        p.get_issue("GH-2")
    with pytest.raises(TicketError) as e:
        p.get_issue("GH-99")
    assert e.value.status == 404
    with pytest.raises(TicketError, match="non valida"):
        p.get_issue("PROJ-1")
    assert GithubProvider({"base_url": srv.url, "repo": "acme/shop", "token": "ghp_tok", "key_prefix": "shop"}).get_issue("SHOP-1").key == "SHOP-1"


def test_acceptance_criteria_come_from_the_description_section(gh):
    srv, p = gh
    items = crit.get_criteria(_FakeStore(), None, p.get_issue("GH-1"))["items"]
    assert [i["text"] for i in items] == ["Il token scade dopo un'ora", "Il logout cancella la sessione"]


class _FakeStore:
    """Basta un database in memoria per la tabella dei criteri."""

    def __init__(self):
        import sqlite3
        self.db = sqlite3.connect(":memory:", factory=_Shared)
        self.db.row_factory = sqlite3.Row


def test_search_uses_github_syntax_in_the_connection_repository_and_skips_pull_requests(gh):
    srv, p = gh
    assert [i.key for i in p.search("login")] == ["GH-1"]
    assert [i.key for i in p.search("")] == ["GH-1", "GH-3"]                         # la pull request non e' un ticket


def test_close_and_reopen_are_the_only_transitions_and_follow_the_state(gh):
    srv, p = gh
    assert [(t.id, t.to_status) for t in p.list_transitions("GH-1")] == [("close", "Closed")]
    p.transition("GH-1", "close")
    assert srv.issues[1]["state"] == "closed" and [(t.id, t.to_status) for t in p.list_transitions("GH-1")] == [("reopen", "Open")]
    p.transition("GH-1", "reopen")
    assert srv.issues[1]["state"] == "open"
    with pytest.raises(TicketError, match="sconosciuta"):
        p.transition("GH-1", "boh")


def test_comments_labels_create_and_link(gh):
    srv, p = gh
    cid = p.add_comment("GH-1", "Riepilogo di aigit")
    assert srv.comments[1][-1]["body"] == "Riepilogo di aigit" and cid == str(srv.comments[1][-1]["id"])
    p.update_comment("GH-1", cid, "Riepilogo aggiornato")
    assert srv.comments[1][-1]["body"] == "Riepilogo aggiornato"
    with pytest.raises(TicketError) as e:
        p.update_comment("GH-1", "99999", "x")
    assert e.value.status == 404
    p.add_labels("GH-1", ["aigit-ok", "feature"])
    assert [l["name"] for l in srv.issues[1]["labels"]] == ["feature", "aigit-ok"]       # nessun doppione
    new = p.create_issue("acme/shop", "Funzione troppo lunga", "Trovata da aigit", labels=["debito"])
    assert new == "GH-4" and srv.issues[4]["labels"] == [{"name": "debito"}]
    p.link_issues(new, "GH-1")
    assert srv.comments[4][-1]["body"] == "Collegato a GH-1"
    with pytest.raises(TicketError, match="solo nel repository"):
        p.create_issue("altri/repo", "x", "y")
    with pytest.raises(TicketError):
        p.create_issue("acme/shop", "  ", "y")


def test_rate_limit_is_waited_out_and_then_the_call_succeeds(gh):
    srv, p = gh
    srv.throttle = 2
    waits = []
    p2 = GithubProvider({"base_url": srv.url, "repo": "acme/shop", "token": "ghp_tok"}, sleep=waits.append)
    assert p2.get_issue("GH-1").key == "GH-1" and len(waits) == 2
    srv.throttle = 10
    with pytest.raises(TicketError) as e:
        p2.get_issue("GH-1")
    assert e.value.status == 403 and "limite" in str(e.value)


def test_approved_actions_run_on_github_with_one_updated_comment(gh, tmp_path):
    srv, p = gh
    w = tmp_path / "w"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    store = Store(w)
    a = actions._add(store, 1, "GH-1", "comment", {"text": "PASSATO"}, "commento", "i1")
    t = actions._add(store, 1, "GH-1", "transition", {"to": "Closed"}, "chiudi", "i2")
    with pytest.raises(PermissionError):
        actions.execute(store, p, a)
    actions.decide(store, [a, t], True)
    out = actions.run_approved(store, p)
    assert all(r["ok"] for r in out) and srv.issues[1]["state"] == "closed" and [c["body"] for c in srv.comments[1]][-1] == "PASSATO"
    a2 = actions._add(store, 2, "GH-1", "comment", {"text": "BLOCCATO"}, "commento", "i3")
    actions.decide(store, [a2], True)
    assert actions.run_approved(store, p)[0]["ok"]
    assert [c["body"] for c in srv.comments[1]].count("BLOCCATO") == 1 and "PASSATO" not in [c["body"] for c in srv.comments[1]]     # lo stesso commento, aggiornato
    bad = actions._add(store, 3, "GH-1", "transition", {"to": "In Review"}, "x", "i4")
    actions.decide(store, [bad], True)
    r = actions.run_approved(store, p)[0]
    assert not r["ok"] and "Open" in r["error"]                                                            # «In Review» non esiste: dice cosa e' possibile


def test_cli_connect_github_keeps_the_token_out_of_the_files(tmp_path, gh, monkeypatch):
    import os
    import subprocess
    import sys
    srv, p = gh
    f = tmp_path / "t.json"
    env = {**os.environ, "AIGIT_TICKETS_FILE": str(f), "GH_TOK": "ghp_tok", "PYTHONPATH": str(__import__("pathlib").Path(__import__("aigit").__file__).resolve().parents[1])}
    run = lambda *a: subprocess.run([sys.executable, "-m", "aigit.cli", "ticket", *a], capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    r = run("connect", "gh", "--type", "github", "--repo", "acme/shop", "--url", srv.url, "--token-env", "GH_TOK")
    assert r.returncode == 0, r.stdout + r.stderr
    saved = json.loads(f.read_text(encoding="utf-8"))["connections"]["gh"]
    assert saved["repo"] == "acme/shop" and saved["token_env"] == "GH_TOK" and "ghp_tok" not in f.read_text(encoding="utf-8")
    r = run("test", "gh")
    assert r.returncode == 0 and "aigit-bot su acme/shop" in r.stdout
    assert run("connect", "x", "--type", "github", "--token-env", "GH_TOK").returncode == 1                  # manca --repo
