"""Comunicazioni dal pre-studio (bozze, email SMTP, commenti), collegamenti ticket->codice, novita' dei ticket (sync e webhook),
finalizzatore dopo il push. Tutto su server veri in locale (SMTP finto, remote git vero, ricevitore HTTP vero)."""
import hashlib
import hmac
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

import pytest

from aigit.llm import LlmGateway
from aigit.store import Store
from aigit.tickets import actions, db, events, finalize, messages, study
from aigit.tickets.base import Comment, Issue, TicketError
from aigit.tickets.connections import load_all, open_provider, save
from aigit.tickets.fake import FakeTicketProvider
from fakesmtp import FakeSmtp
from test_llm import _sh
from test_tickets_flow import env, issue_of, repo  # noqa: F401
from test_tickets_study import QUESTIONS, StudyLlm, issue_cached


@pytest.fixture
def smtp(tmp_path, monkeypatch):
    srv = FakeSmtp()
    monkeypatch.setenv("AIGIT_MAIL_FILE", str(tmp_path / "mail.json"))
    monkeypatch.setenv("SMTP_PW", "pw")
    messages.mail_save({"host": "127.0.0.1", "port": srv.port, "security": "none", "user": "bot", "password_env": "SMTP_PW", "from_addr": "aigit@example.org"})
    yield srv
    srv.close()


def studied(env):
    repo, cfg, fake_path = env
    store = Store(repo)
    issue = issue_cached(repo, fake_path, store)
    study.run(store, LlmGateway(cfg, store, transport=StudyLlm()), cfg, repo, issue)
    return repo, cfg, fake_path, store, issue


# --------------------------------------------------------------------------------- posta e bozze
def test_nothing_is_sent_until_the_draft_is_approved_and_every_send_is_logged(env, smtp):
    repo, cfg, fake_path, store, issue = studied(env)
    subject, body = messages.questions_text(issue, QUESTIONS)
    d = messages.create(store, "PROJ-12", "email", subject, body, "ada@example.org, bob@example.org")
    assert smtp.messages == [] and smtp.connections == 0                                   # una bozza non apre nemmeno la connessione
    with pytest.raises(PermissionError):
        messages.send(store, d)
    with pytest.raises(ValueError, match="manca il destinatario"):
        messages.approve(store, messages.create(store, "PROJ-12", "email", "s", "b", ""))
    messages.approve(store, d)
    res = messages.send(store, d)
    assert res["ok"] and len(smtp.messages) == 1
    m = smtp.messages[0]
    assert m["to"] == ["ada@example.org", "bob@example.org"] and m["from"] == "aigit@example.org"
    assert "Subject: Domande sul ticket PROJ-12" in m["headers"] and "Dopo quanto scade il token?" in m["body"]
    assert messages.listing(store, key="PROJ-12")[0]["status"] == "sent" and [l["ok"] for l in messages.log(store, "PROJ-12")] == [1]
    with pytest.raises(PermissionError):
        messages.send(store, d)                                                            # mai due volte
    assert len(smtp.messages) == 1


def test_editing_an_approved_draft_asks_for_a_new_approval(env, smtp):
    repo, cfg, fake_path, store, issue = studied(env)
    d = messages.create(store, "PROJ-12", "email", "Oggetto", "Testo", "ada@example.org")
    messages.approve(store, d)
    messages.update(store, d, body="Testo cambiato")
    assert messages.listing(store)[0]["status"] == "draft"
    with pytest.raises(PermissionError):
        messages.send(store, d)
    assert smtp.messages == []
    with pytest.raises(ValueError, match="non e' un indirizzo"):
        messages.update(store, d, to="non-un-indirizzo")


def test_header_injection_wrong_password_and_refused_recipient_fail_without_sending(env, smtp, monkeypatch):
    repo, cfg, fake_path, store, issue = studied(env)
    with pytest.raises(ValueError):
        messages.create(store, "PROJ-12", "email", "s", "b", "ada@example.org\r\nBcc: x@y.org")
    d = messages.create(store, "PROJ-12", "email", "Oggetto\r\nBcc: spia@example.org", "Testo", "ada@example.org")
    messages.approve(store, d)
    res = messages.send(store, d)                                                           # un a-capo nell'oggetto non passa mai come intestazione
    assert not res["ok"] and smtp.messages == [] and messages.listing(store)[0]["status"] == "failed"
    messages.update(store, d, subject="Oggetto pulito")
    monkeypatch.setenv("SMTP_PW", "sbagliata")
    messages.approve(store, d)
    res = messages.send(store, d)
    assert not res["ok"] and "autenticazione rifiutata" in res["error"] and smtp.messages == []
    monkeypatch.setenv("SMTP_PW", "pw")
    smtp.reject = ("ada@example.org",)
    res = messages.send(store, d)                                                           # una fallita approvata si ritenta senza riapprovare
    assert not res["ok"] and "utente sconosciuto" in res["error"]
    smtp.reject = ()
    assert messages.send(store, d)["ok"] and len(smtp.messages) == 1
    assert [l["ok"] for l in messages.log(store)] == [0, 0, 0, 1]


def test_comment_drafts_go_through_the_ticket_provider_only_after_approval(env):
    repo, cfg, fake_path, store, issue = studied(env)
    prov = open_provider("test")
    d = messages.create(store, "PROJ-12", "comment", "", "Domande per voi")
    with pytest.raises(PermissionError):
        messages.send(store, d, prov)
    assert issue_of(fake_path, "PROJ-12").comments == []
    messages.approve(store, d)
    assert not messages.send(store, d, None)["ok"]                                          # senza collegamento non pubblica
    assert messages.send(store, d, prov)["ok"] and [c.body for c in issue_of(fake_path, "PROJ-12").comments] == ["Domande per voi"]


def test_mail_config_stays_out_of_the_repo_and_test_sends_nothing(env, smtp, tmp_path):
    repo, cfg, fake_path = env
    raw = (tmp_path / "mail.json").read_text(encoding="utf-8")
    assert "pw" not in raw.replace("password_env", "").replace("SMTP_PW", "")
    assert messages.mail_test().startswith("bot@127.0.0.1") and smtp.messages == []
    assert messages.mail_public({"password": "x", "host": "h"}) == {"password": "***", "host": "h"}
    with pytest.raises(TicketError, match="from_addr"):
        messages.mail_save({"host": "h", "from_addr": "senza-chiocciola"})
    assert messages.known_recipients(Issue("K-1", "s", "scrivere a ada@example.org o bob@x.it", comments=[Comment("1", "a", "", "cc carl@z.com")])) \
        == ["ada@example.org", "bob@x.it", "carl@z.com"]


def test_cli_ask_edit_send_flow(env, smtp, tmp_path):
    repo, cfg, fake_path, store, issue = studied(env)
    store.close()
    e = {**os.environ, "PYTHONPATH": str(__import__("pathlib").Path(__import__("aigit").__file__).resolve().parents[1])}
    run = lambda *a, inp=None: subprocess.run([sys.executable, "-m", "aigit.cli", "--repo", str(repo), "ticket", *a], capture_output=True, text=True,
                                              encoding="utf-8", env=e, input=inp, timeout=120)
    (repo / ".aigit").mkdir(exist_ok=True)
    r = run("ask", "PROJ-12", "--to", "ada@example.org")
    assert r.returncode == 0 and "non e' partito nulla" in r.stdout, r.stdout + r.stderr
    assert smtp.messages == []
    r = run("send", "1")
    assert r.returncode == 1 and "non approvata" in r.stdout and smtp.messages == []
    assert "ada@example.org" in run("drafts").stdout
    assert run("draft-edit", "1", "--subject", "Domande veloci").returncode == 0
    r = run("send", "1", "--approve")
    assert r.returncode == 0 and len(smtp.messages) == 1 and "Subject: Domande veloci" in smtp.messages[0]["headers"], r.stdout + r.stderr


# --------------------------------------------------------------------------------- collegamenti a mano
def test_manual_links_stay_in_the_study_even_when_nothing_else_finds_them(env):
    repo, cfg, fake_path = env
    (repo / "billing.py").write_text("def invoice():\n    return 1\n")
    _sh(repo, "add", "-A")
    _sh(repo, "commit", "-qm", "billing")
    store = Store(repo)
    issue = issue_cached(repo, fake_path, store)
    db.link_put(store, "PROJ-12", "billing.py", "invoice", "la scadenza tocca la fatturazione")
    db.link_put(store, "PROJ-12", "billing.py", "invoice", "motivo aggiornato")           # stesso collegamento: si aggiorna, non si duplica
    assert [(l["file"], l["reason"]) for l in db.links_get(store, "PROJ-12")] == [("billing.py", "motivo aggiornato")]
    res = study.run(store, None, cfg, repo, issue)                                         # senza modello
    first = res["data"]["code"][0]
    assert first["file"] == "billing.py" and "collegato a mano" in first["reasons"][0] and "collegato a mano" in res["document"]
    res = study.run(store, LlmGateway(cfg, store, transport=StudyLlm()), cfg, repo, issue)   # il modello sceglie solo app.py: il collegamento resta
    assert [c["file"] for c in res["data"]["code"]][:2] == ["billing.py", "app.py"]
    assert db.link_del(store, "PROJ-12", "billing.py", "invoice") and not db.link_del(store, "PROJ-12", "billing.py", "invoice")


def test_cli_link_refuses_files_outside_the_project(env, tmp_path):
    repo, cfg, fake_path = env
    out = tmp_path / "fuori.txt"
    out.write_text("x")
    e = {**os.environ, "PYTHONPATH": str(__import__("pathlib").Path(__import__("aigit").__file__).resolve().parents[1])}
    run = lambda *a: subprocess.run([sys.executable, "-m", "aigit.cli", "--repo", str(repo), "ticket", *a], capture_output=True, text=True, encoding="utf-8", env=e, timeout=120)
    assert run("link", "PROJ-12", "--file", "app.py", "--reason", "login").returncode == 0
    assert run("link", "PROJ-12", "--file", str(out)).returncode == 1
    assert run("link", "PROJ-12", "--file", "../fuori.txt").returncode == 1
    assert "app.py" in run("links", "PROJ-12").stdout
    assert run("unlink", "PROJ-12", "--file", "app.py").returncode == 0 and "nessun collegamento" in run("links").stdout


# --------------------------------------------------------------------------------- novita' dei ticket
def test_sync_records_new_comments_and_status_changes_and_flags_a_stale_study(env):
    repo, cfg, fake_path, store, issue = studied(env)
    prov = open_provider("test")
    assert events.sync(store, prov, ["PROJ-12"]) == {"checked": 1, "news": {}, "errors": {}}
    assert not events.stale_study(store, "PROJ-12")
    prov.add_comment("PROJ-12", "La scadenza e' di 30 minuti.")
    prov.transition("PROJ-12", prov.list_transitions("PROJ-12")[0].id)
    res = events.sync(store, prov)
    kinds = sorted(x["kind"] for x in res["news"]["PROJ-12"])
    assert kinds == ["comment", "status"] and "30 minuti" in str(res["news"])
    assert events.stale_study(store, "PROJ-12")                                             # c'e' una risposta piu' nuova del pre-studio
    assert len(events.pending(store, "PROJ-12")) == 2 and events.mark_seen(store, "PROJ-12") == 2 and events.pending(store) == []
    assert events.sync(store, prov, ["PROJ-12"])["news"] == {}                              # non si segnala due volte
    assert "PROJ-99" in events.sync(store, prov, ["PROJ-99"])["errors"]


def _post(url, body: bytes, headers=None):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_webhook_checks_the_signature_then_rereads_the_named_ticket_read_only(env, tmp_path):
    from aigit.tickets import webhook
    repo, cfg, fake_path, store, issue = studied(env)
    store.close()
    conns = load_all()
    conns["test"] = {**conns["test"], "type": "github", "webhook_secret": "s3gr3to"}
    # il tipo e' github solo per la firma: il lettore dei ticket resta il finto
    srv = webhook.start_background(repo, connections=conns)
    import aigit.tickets.webhook as wh
    real_open = wh.open_provider
    wh.open_provider = lambda name, c=None: FakeTicketProvider(path=fake_path)
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/hook/test"
        prov = FakeTicketProvider(path=fake_path)
        prov.add_comment("PROJ-12", "Risposta arrivata")
        body = json.dumps({"issue": {"number": 12}}).encode()
        sig = "sha256=" + hmac.new(b"s3gr3to", body, hashlib.sha256).hexdigest()
        conns["test"]["key_prefix"] = "PROJ"
        assert _post(url, body)[0] == 401                                                   # senza firma
        assert _post(url, body, {"X-Hub-Signature-256": "sha256=" + "0" * 64})[0] == 401   # firma sbagliata
        assert Store(repo).db.execute("SELECT COUNT(*) FROM ticket_event").fetchone()[0] == 0
        code, out = _post(url, body, {"X-Hub-Signature-256": sig})
        assert code == 200 and out["key"] == "PROJ-12" and [n["kind"] for n in out["news"]] == ["comment"], out
        assert _post(f"http://127.0.0.1:{srv.server_address[1]}/hook/inesistente", body)[0] == 404
        pr = json.dumps({"issue": {"number": 5, "pull_request": {}}}).encode()
        code, out = _post(url, pr, {"X-Hub-Signature-256": "sha256=" + hmac.new(b"s3gr3to", pr, hashlib.sha256).hexdigest()})
        assert code == 200 and "ignored" in out                                             # una pull request non e' un ticket
        s2 = Store(repo)
        assert [e["detail"] for e in events.pending(s2)] == ["qualcuno: Risposta arrivata"] or "Risposta arrivata" in events.pending(s2)[0]["detail"]
        assert issue_of(fake_path, "PROJ-12").status == "In Progress"                       # solo lettura
    finally:
        wh.open_provider = real_open
        srv.shutdown()
        srv.server_close()


def test_webhook_is_off_without_a_secret_and_each_system_has_its_own_check():
    assert not events.verify("github", "", {}, b"x", {})
    body = b'{"a":1}'
    assert events.verify("gitlab", "t", {"X-Gitlab-Token": "t"}, body, {}) and not events.verify("gitlab", "t", {"X-Gitlab-Token": "u"}, body, {})
    assert events.verify("linear", "t", {"Linear-Signature": hmac.new(b"t", body, hashlib.sha256).hexdigest()}, body, {})
    import base64
    assert events.verify("azure", "t", {"Authorization": "Basic " + base64.b64encode(b"u:t").decode()}, body, {})
    assert events.verify("youtrack", "t", {}, body, {"secret": "t"}) and not events.verify("youtrack", "t", {}, body, {})
    assert events.key_from_payload("jira", {"issue": {"key": "A-1"}}, {}) == "A-1"
    assert events.key_from_payload("gitlab", {"object_kind": "issue", "object_attributes": {"iid": 4}}, {}) == "GL-4"
    assert events.key_from_payload("azure", {"resource": {"workItemId": 9}}, {}) == "AZ-9"
    assert events.key_from_payload("linear", {"data": {"identifier": "ENG-3"}}, {}) == "ENG-3"


# --------------------------------------------------------------------------------- finalizzatore
@pytest.fixture
def pushed_repo(env, tmp_path):
    repo, cfg, fake_path = env
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _sh(repo, "remote", "add", "origin", str(bare))
    return repo, cfg, fake_path, bare


def head(repo):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()


def test_finalizer_waits_for_the_remote_and_plans_the_merge_actions_for_approval(pushed_repo):
    repo, cfg, fake_path, bare = pushed_repo
    cfg["tickets"]["on"]["merge_to"] = {"feature/PROJ-12-login": {"transition": "Done", "comment": True, "only_if_criteria_satisfied": False}}
    store = Store(repo)
    sha = head(repo)
    seen = {"n": 0}

    def sleep(_):                                   # il push "arriva" durante l'attesa
        seen["n"] += 1
        if seen["n"] == 2:
            _sh(repo, "push", "-q", "origin", "feature/PROJ-12-login")

    r = finalize.watch(repo, store, cfg, sha=sha, remote="origin", ref="refs/heads/feature/PROJ-12-login", keys=["PROJ-12"], timeout=60, interval=0, sleep=sleep)
    assert r["status"] == "reached" and seen["n"] == 2 and len(r["planned"]) == 2
    rows = actions.listing(store, "planned")
    assert sorted(a["kind"] for a in rows) == ["comment", "transition"] and all(a["event"].startswith("merge_to:") for a in rows)
    assert issue_of(fake_path, "PROJ-12").status == "In Progress"                           # pianificato, non eseguito
    again = finalize.watch(repo, store, cfg, sha=sha, remote="origin", ref="refs/heads/feature/PROJ-12-login", keys=["PROJ-12"], timeout=5, interval=0)
    assert again["status"] == "reached" and again["planned"] == r["planned"] and len(actions.listing(store, "planned")) == 2    # stesse azioni, niente doppioni
    assert [h["status"] for h in finalize.history(store)] == ["reached", "reached"]


def test_merge_rule_waits_for_all_criteria_by_default(pushed_repo):
    repo, cfg, fake_path, bare = pushed_repo
    cfg["tickets"]["on"]["merge_to"] = {"feature/PROJ-12-login": {"transition": "Done"}}
    store = Store(repo)
    _sh(repo, "push", "-q", "origin", "feature/PROJ-12-login")
    r = finalize.watch(repo, store, cfg, sha=head(repo), remote="origin", ref="refs/heads/feature/PROJ-12-login", keys=["PROJ-12"], timeout=5, interval=0)
    assert r["status"] == "reached" and r["planned"] == []                                  # nessuna verifica dei criteri: niente «Done»
    store.db.execute("INSERT INTO ticket_check(review_id, key, created, model, results, out_of_scope) VALUES(1,'PROJ-12',0,'m',?,'[]')",
                     (json.dumps([{"id": "C1", "status": "satisfied"}, {"id": "C2", "status": "satisfied"}]),))
    store.db.commit()
    r = finalize.watch(repo, store, cfg, sha=head(repo), remote="origin", ref="refs/heads/feature/PROJ-12-login", keys=["PROJ-12"], timeout=5, interval=0)
    assert len(r["planned"]) == 1 and actions.listing(store, "planned")[0]["params"] == {"to": "Done"}


def test_a_push_that_never_arrives_sets_aside_its_passed_comment(pushed_repo):
    repo, cfg, fake_path, bare = pushed_repo
    store = Store(repo)
    sha = head(repo)
    i = actions._add(store, 1, "PROJ-12", "comment", {"text": "PASSATO"}, "c", "x1", sha, "push_passed")
    other = actions._add(store, 1, "PROJ-30", "comment", {"text": "altro push"}, "c", "x2", "f" * 40, "push_passed")
    ticks = iter(range(0, 1000, 100))
    r = finalize.watch(repo, store, cfg, sha=sha, remote="origin", ref="refs/heads/feature/PROJ-12-login", keys=["PROJ-12"], timeout=250, interval=0,
                       sleep=lambda s: None, clock=lambda: next(ticks))
    assert r["status"] == "timeout" and "non e' comparso" in r["note"]
    by = {a["id"]: a for a in actions.listing(store)}
    assert by[i]["status"] == "superseded" and "non e' arrivato" in by[i]["error"] and by[other]["status"] == "planned"


def test_hook_starts_the_detached_finalizer_only_for_a_passing_push_with_tickets(pushed_repo, monkeypatch):
    from aigit import hooks
    repo, cfg, fake_path, bare = pushed_repo
    started = []
    monkeypatch.setattr(hooks.subprocess if hasattr(hooks, "subprocess") else __import__("subprocess"), "Popen", lambda cmd, **kw: started.append((cmd, kw)))
    assert hooks.spawn_finalizer(repo, "origin", "a" * 40, "refs/heads/main", ["PROJ-12", "PROJ-30"])
    cmd, kw = started[0]
    assert cmd[-8:] == ["finalize", "--remote", "origin", "--sha", "a" * 40, "--ref", "refs/heads/main", "--keys", "PROJ-12,PROJ-30"][-8:] or "finalize" in cmd
    assert kw["stdin"] == subprocess.DEVNULL and kw["cwd"] == repo and (kw.get("start_new_session") or kw.get("creationflags"))
    assert (repo / ".aigit" / "finalize.log").exists()
