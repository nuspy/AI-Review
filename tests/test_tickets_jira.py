"""Adattatore Jira (Cloud e Data Center) contro un Jira finto su HTTP vero, e conversione ADF."""
import base64

import pytest

from aigit.tickets import adf
from aigit.tickets.base import TicketError
from aigit.tickets.jira import JiraProvider
from fakejira import FakeJira

BASIC = "Basic " + base64.b64encode(b"ada@x.org:tok").decode()


@pytest.fixture(params=["cloud", "datacenter"])
def env(request):
    v = request.param
    auth = BASIC if v == "cloud" else "Bearer pat123"
    srv = FakeJira(v, auth)
    srv.add("PROJ-1", "Login con Google", "Come utente voglio entrare con Google.", "To Do",
            customfield_10042="Il bottone e' visibile\nIl token scade dopo 1 ora")
    srv.add("PROJ-2", "Altro", "", "In Review")
    conn = ({"variant": "cloud", "base_url": srv.url, "user": "ada@x.org", "token": "tok", "criteria_field": "customfield_10042"}
            if v == "cloud" else
            {"variant": "datacenter", "base_url": srv.url, "auth": "bearer", "token": "pat123", "criteria_field": "customfield_10042"})
    yield v, srv, JiraProvider(conn, sleep=lambda s: None)
    srv.close()


def test_connection_and_auth_header_for_each_variant(env):
    v, srv, jp = env
    assert jp.test_connection() == "aigit bot"
    bad = JiraProvider({**jp.conn, "token": "sbagliato"}, sleep=lambda s: None)
    with pytest.raises(TicketError) as e:
        bad.test_connection()
    assert e.value.status == 401 and "autenticazione rifiutata" in str(e.value) and "sbagliato" not in str(e.value)


def test_get_issue_reads_text_criteria_subtasks_comments_and_attachments(env):
    v, srv, jp = env
    srv.issues["PROJ-1"]["comments"].append({"id": "7", "body": "Attenzione al logout"})
    i = jp.get_issue("PROJ-1")
    assert (i.key, i.summary, i.status, i.assignee, i.reporter) == ("PROJ-1", "Login con Google", "To Do", "Ada", "Bob")
    assert "entrare con Google" in i.description
    assert i.criteria_text.splitlines() == ["Il bottone e' visibile", "Il token scade dopo 1 ora"]
    assert i.subtasks == [{"key": "PROJ-1-s", "summary": "sotto-task", "status": "To Do"}]
    assert [c.body for c in i.comments] == ["Attenzione al logout"] and i.comments[0].author == "Carl"
    assert i.attachments == [{"filename": "a.png", "mime": "image/png", "size": 10}]
    assert i.url.endswith("/browse/PROJ-1")
    with pytest.raises(TicketError) as e:
        jp.get_issue("PROJ-404")
    assert e.value.status == 404 and "non trovato" in str(e.value)


def test_comment_body_format_follows_the_variant(env):
    v, srv, jp = env
    cid = jp.add_comment("PROJ-1", "Prima riga\nseconda riga\n\nNuovo paragrafo")
    sent = [b for m, p, b in srv.requests if m == "POST" and p.endswith("/comment")][0]["body"]
    assert (isinstance(sent, dict) and sent["type"] == "doc") if v == "cloud" else isinstance(sent, str)
    jp.update_comment("PROJ-1", cid, "Aggiornato")
    assert jp.get_issue("PROJ-1").comments[-1].body == "Aggiornato"
    assert sum(1 for c in jp.get_issue("PROJ-1").comments) == 1               # aggiornato, non duplicato


def test_search_paginates_with_the_variants_own_mechanism(env):
    v, srv, jp = env
    for n in range(3, 9):
        srv.add(f"PROJ-{n}", f"Ticket {n}")
    got = jp.search("project = PROJ", limit=7)
    assert [i.key for i in got] == [f"PROJ-{n}" for n in range(1, 8)]
    posts = [p for m, p, b in srv.requests if m == "POST" and "search" in p]
    assert all(p.endswith("/search/jql" if v == "cloud" else "/search") for p in posts)
    assert len(jp.search("project = PROJ", limit=3)) == 3


def test_transitions_and_labels(env):
    v, srv, jp = env
    ts = jp.list_transitions("PROJ-2")
    assert [(t.name, t.to_status) for t in ts] == [("Approve", "Done"), ("Reject", "In Progress")]
    jp.transition("PROJ-2", ts[0].id)
    assert srv.issues["PROJ-2"]["status"] == "Done"
    with pytest.raises(TicketError) as e:
        jp.transition("PROJ-2", "999")
    assert e.value.status == 400
    jp.add_labels("PROJ-1", ["aigit-ok", "x"])
    assert srv.issues["PROJ-1"]["labels"] == ["aigit-ok", "x"]


def test_create_and_link_issue(env):
    v, srv, jp = env
    key = jp.create_issue("PROJ", "Debito: input non validato", "Dettagli\nsu due righe", "Task", ["aigit"])
    assert key.startswith("PROJ-") and srv.issues[key]["labels"] == ["aigit"]
    jp.link_issues(key, "PROJ-1")
    assert any(p.endswith("/issueLink") for m, p, b in srv.requests)


def test_rate_limit_is_retried_then_succeeds_and_gives_up_if_persistent(env):
    v, srv, jp = env
    srv.throttle = 2
    assert jp.get_issue("PROJ-1").key == "PROJ-1"
    srv.throttle = 99
    with pytest.raises(TicketError) as e:
        jp.get_issue("PROJ-1")
    assert e.value.status == 429


def test_unreachable_server_is_a_ticket_error_not_a_crash():
    jp = JiraProvider({"variant": "cloud", "base_url": "http://127.0.0.1:9", "user": "a", "token": "t", "timeout_s": 2},
                      sleep=lambda s: None)
    with pytest.raises(TicketError) as e:
        jp.test_connection()
    assert "non raggiungibile" in str(e.value)


def test_configuration_errors_are_explained():
    with pytest.raises(TicketError, match="base_url"):
        JiraProvider({"variant": "cloud", "base_url": "jira.x.org", "user": "a", "token": "t"})
    with pytest.raises(TicketError, match="nessun token"):
        JiraProvider({"variant": "cloud", "base_url": "https://x.atlassian.net", "user": "a"})
    with pytest.raises(TicketError, match="manca «user»"):
        JiraProvider({"variant": "cloud", "base_url": "https://x.atlassian.net", "token": "t"})
    with pytest.raises(TicketError, match="sconosciuta"):
        JiraProvider({"variant": "server", "base_url": "https://x", "token": "t"})
    with pytest.raises(TicketError, match="JIRA_TEST_TOKEN"):
        JiraProvider({"variant": "datacenter", "base_url": "https://x", "token_env": "JIRA_TEST_TOKEN"})


def test_token_can_come_from_an_environment_variable(monkeypatch):
    monkeypatch.setenv("JIRA_TEST_TOKEN", "pat999")
    jp = JiraProvider({"variant": "datacenter", "base_url": "https://jira.corp.local", "token_env": "JIRA_TEST_TOKEN"})
    assert jp._headers["Authorization"] == "Bearer pat999"
    jp2 = JiraProvider({"variant": "datacenter", "base_url": "https://jira.corp.local", "auth": "basic", "user": "me",
                        "token_env": "JIRA_TEST_TOKEN"})
    assert jp2._headers["Authorization"] == "Basic " + base64.b64encode(b"me:pat999").decode()


def test_adf_to_text_covers_the_common_nodes_and_round_trips_plain_text():
    doc = {"type": "doc", "version": 1, "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Criteri"}]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "uno"}]}]},
            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "due"}]},
                                              {"type": "bulletList", "content": [{"type": "listItem", "content": [
                                                  {"type": "paragraph", "content": [{"type": "text", "text": "annidato"}]}]}]}]}]},
        {"type": "paragraph", "content": [{"type": "mention", "attrs": {"id": "1", "text": "@Ada"}}, {"type": "text", "text": " guarda"},
                                          {"type": "hardBreak"}, {"type": "text", "text": "qui"}]},
        {"type": "codeBlock", "content": [{"type": "text", "text": "x = 1"}]},
        {"type": "table", "content": [{"type": "tableRow", "content": [
            {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]}]},
            {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "b"}]}]}]}]},
        {"type": "unknownFutureNode", "content": [{"type": "text", "text": "visibile lo stesso"}]}]}
    t = adf.to_text(doc)
    for piece in ("## Criteri", "- uno", "- due", "  - annidato", "@Ada guarda\nqui", "```\nx = 1\n```", "| a | b |", "visibile lo stesso"):
        assert piece in t
    assert adf.to_text(None) == "" and adf.to_text("gia' testo") == "gia' testo" and adf.to_text({"type": "doc"}) == ""
    assert adf.to_text(adf.from_text("uno\ndue\n\ntre")) == "uno\ndue\n\ntre"
