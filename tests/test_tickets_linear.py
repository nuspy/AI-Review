"""Adattatore Linear (GraphQL) contro uno stand-in su HTTP vero. Le query sono controllate come GraphQL valido; lo schema reale di Linear NO."""
import pytest

from aigit.store import Store
from aigit.tickets import actions, linear
from aigit.tickets.base import TicketError
from aigit.tickets.linear import LinearProvider
from fakelinear import FakeLinear
from test_llm import _sh


@pytest.fixture
def ln():
    srv = FakeLinear()
    srv.add("ENG-1", "Login con scadenza", "Il login deve scadere.\n\n## Acceptance criteria\n- Il token scade dopo un'ora\n", labels=["feature"])
    srv.issues["ENG-1"]["comments"]["nodes"].append({"id": "c-0", "body": "Attenzione al logout", "createdAt": "2026-12-01T09:00:00Z", "user": {"name": "Ada"}})
    srv.issues["ENG-1"]["children"]["nodes"].append({"identifier": "ENG-9", "title": "sotto", "state": {"name": "Todo"}})
    prov = LinearProvider({"base_url": srv.url, "token": "lin_api_tok", "team": "eng"}, sleep=lambda s: None)
    yield srv, prov
    srv.close()


def test_every_query_is_valid_graphql():
    graphql = pytest.importorskip("graphql")
    for q in linear.ALL_QUERIES:
        graphql.parse(q)                                                                   # solleva GraphQLSyntaxError se la sintassi e' sbagliata


def test_personal_key_goes_in_authorization_as_is_and_a_bad_one_is_rejected(ln):
    srv, p = ln
    assert p.test_connection() == "aigit bot" and srv.auth_seen[-1] == "lin_api_tok"
    LinearProvider({"base_url": srv.url, "token": "oauth-tok", "auth": "bearer"})._headers["Authorization"] == "Bearer oauth-tok"
    with pytest.raises(TicketError) as e:
        LinearProvider({"base_url": srv.url, "token": "sbagliata"}).test_connection()
    assert e.value.status in (400, 401) and "autenticazione rifiutata" in str(e.value) and "sbagliata" not in str(e.value)
    with pytest.raises(TicketError, match="nessun token"):
        LinearProvider({})


def test_get_issue_maps_state_labels_comments_children_and_native_keys(ln):
    srv, p = ln
    i = p.get_issue("eng-1")
    assert (i.key, i.status, i.reporter, i.labels) == ("ENG-1", "Todo", "Ada", ["feature"])
    assert [c.body for c in i.comments] == ["Attenzione al logout"] and i.subtasks == [{"key": "ENG-9", "summary": "sotto", "status": "Todo"}]
    with pytest.raises(TicketError) as e:
        p.get_issue("ENG-99")
    assert e.value.status == 404
    with pytest.raises(TicketError, match="non valida"):
        p.get_issue("123")
    assert [x.key for x in p.search("login")] == ["ENG-1"]


def test_transitions_are_the_other_states_of_the_team(ln):
    srv, p = ln
    assert [t.name for t in p.list_transitions("ENG-1")] == ["In Progress", "In Review", "Done"]
    p.transition("ENG-1", "s-rev")
    assert srv.issues["ENG-1"]["state"]["name"] == "In Review" and "In Review" not in [t.name for t in p.list_transitions("ENG-1")]


def test_comments_labels_create_and_relations(ln):
    srv, p = ln
    cid = p.add_comment("ENG-1", "Riepilogo")
    p.update_comment("ENG-1", cid, "Riepilogo aggiornato")
    assert srv.issues["ENG-1"]["comments"]["nodes"][-1]["body"] == "Riepilogo aggiornato"
    with pytest.raises(TicketError) as e:
        p.update_comment("ENG-1", "nope", "x")
    assert e.value.status == 404
    p.add_labels("ENG-1", ["aigit-ok"])
    assert [l["name"] for l in srv.issues["ENG-1"]["labels"]["nodes"]] == ["feature", "aigit-ok"]
    with pytest.raises(TicketError, match="etichette inesistenti"):
        p.add_labels("ENG-1", ["inventata"])
    new = p.create_issue("ENG", "Funzione lunga", "Trovata da aigit", labels=["debito"])
    assert new == "ENG-2" and srv.issues["ENG-2"]["labels"]["nodes"] == [{"name": "debito"}]
    assert p.create_issue("", "Senza chiave del team", "x") == "ENG-3"                      # usa il `team` del collegamento
    p.link_issues(new, "ENG-1")
    assert srv.relations == [("ENG-2", "ENG-1")]
    with pytest.raises(TicketError, match="team"):
        p.create_issue("ZZZ", "x", "y")


def test_rate_limit_is_waited_out(ln):
    srv, p = ln
    srv.throttle = 2
    waits = []
    assert LinearProvider({"base_url": srv.url, "token": "lin_api_tok"}, sleep=waits.append).get_issue("ENG-1").key == "ENG-1" and len(waits) == 2


def test_approved_actions_run_on_linear(ln, tmp_path):
    srv, p = ln
    w = tmp_path / "w"
    w.mkdir()
    _sh(w, "init", "-q", "-b", "main")
    store = Store(w)
    a = actions._add(store, 1, "ENG-1", "comment", {"text": "PASSATO"}, "c", "i1")
    t = actions._add(store, 1, "ENG-1", "transition", {"to": "In Review"}, "t", "i2")
    actions.decide(store, [a, t], True)
    assert all(r["ok"] for r in actions.run_approved(store, p)) and srv.issues["ENG-1"]["state"]["name"] == "In Review"
    a2 = actions._add(store, 2, "ENG-1", "comment", {"text": "BLOCCATO"}, "c", "i3")
    actions.decide(store, [a2], True)
    actions.run_approved(store, p)
    bodies = [c["body"] for c in srv.issues["ENG-1"]["comments"]["nodes"]]
    assert bodies.count("BLOCCATO") == 1 and "PASSATO" not in bodies
