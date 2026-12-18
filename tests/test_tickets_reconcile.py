"""Sincronizzazione inversa: ticket creato per un problema rinviato e poi chiuso -> problema «corretto», solo se lo decidi tu."""
import json
import subprocess
import sys

import pytest

from aigit.models import Finding, Severity
from aigit.store import Store
from aigit.tickets import actions, db, events, reconcile
from aigit.tickets.connections import open_provider
from aigit.tickets.fake import FakeTicketProvider
from test_tickets_flow import do_review, env, repo  # noqa: F401


def _finding(store, fp="aa11bb22cc33dd44ee55", blocking=False, status="open") -> int:
    rid = store.start_review("all")
    f = Finding("ruff", "F401", "style", Severity.LOW, "import inutile", "app.py", 1, 1, fingerprint=fp, status=status)
    store.add_finding(rid, f, blocking)
    store.finish_review(rid, False, {})
    return rid


def _set_status(fake_path, key, status):
    p = FakeTicketProvider(path=fake_path)
    p.issues[key].status = status
    p._save()


def _status(store, fp):
    return store.finding_by_fp(fp)["status"]


def test_closed_ticket_proposes_fixed_and_nothing_changes_until_applied(env):
    repo, cfg, fake_path = env
    store = Store(repo)
    _finding(store)
    store.mark("aa11bb22cc33dd44ee55", "deferred", "dopo")
    reconcile.link(store, "aa11bb22cc33dd44ee55", "PROJ-30")
    provider = open_provider("test")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    assert reconcile.proposals(store, cfg) == []                                   # il ticket e' ancora «In Progress»
    _set_status(fake_path, "PROJ-30", "Done")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    props = reconcile.proposals(store, cfg)
    assert [(p["kind"], p["from"], p["to"], p["key"]) for p in props] == [("fixed", "deferred", "fixed", "PROJ-30")]
    assert _status(store, "aa11bb22cc33dd44ee55") == "deferred"                    # solo una proposta: nessun cambio
    done = reconcile.apply(store, cfg)
    assert len(done) == 1 and _status(store, "aa11bb22cc33dd44ee55") == "fixed"
    assert reconcile.proposals(store, cfg) == []                                   # idempotente


def test_reopened_ticket_puts_the_problem_back_as_it_was(env):
    repo, cfg, fake_path = env
    store = Store(repo)
    _finding(store, blocking=True)
    fp = "aa11bb22cc33dd44ee55"
    assert store.finding_by_fp(fp)["blocking"] == 1
    reconcile.link(store, fp, "PROJ-30")
    provider = open_provider("test")
    _set_status(fake_path, "PROJ-30", "Closed")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    reconcile.apply(store, cfg)
    row = store.finding_by_fp(fp)
    assert row["status"] == "fixed" and row["blocking"] == 0
    _set_status(fake_path, "PROJ-30", "In Progress")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    props = reconcile.proposals(store, cfg)
    assert [(p["kind"], p["to"]) for p in props] == [("reopen", "open")]
    reconcile.apply(store, cfg)
    row = store.finding_by_fp(fp)
    assert row["status"] == "open" and row["blocking"] == 1


def test_cancelled_ticket_is_not_a_fix_and_done_states_are_configurable(env):
    repo, cfg, fake_path = env
    store = Store(repo)
    _finding(store)
    reconcile.link(store, "aa11bb22cc33dd44ee55", "PROJ-30")
    provider = open_provider("test")
    _set_status(fake_path, "PROJ-30", "Won't Do")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    assert reconcile.proposals(store, cfg) == []
    cfg["tickets"]["done_states"] = ["won't do"]
    assert len(reconcile.proposals(store, cfg)) == 1


def test_apply_only_the_chosen_fingerprints(env):
    repo, cfg, fake_path = env
    store = Store(repo)
    _finding(store, "aa11bb22cc33dd44ee55")
    _finding(store, "bb22cc33dd44ee55ff66")
    reconcile.link(store, "aa11bb22cc33dd44ee55", "PROJ-30")
    reconcile.link(store, "bb22cc33dd44ee55ff66", "PROJ-30")
    _set_status(fake_path, "PROJ-30", "Done")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    assert len(reconcile.proposals(store, cfg)) == 2
    reconcile.apply(store, cfg, ["bb22cc33dd44ee55ff66"])
    assert _status(store, "aa11bb22cc33dd44ee55") == "open" and _status(store, "bb22cc33dd44ee55ff66") == "fixed"


def test_ticket_created_for_a_deferred_problem_is_linked_on_its_own(env):
    repo, cfg, fake_path = env
    cfg["tickets"]["create_for_deferred"] = {"project": "PROJ", "issue_type": "Task"}
    cfg["tickets"]["conformance"] = False
    cfg["analyzers"]["ruff"]["enabled"] = True
    (repo / "app.py").write_text("import os\n\n\ndef login(u):\n    return u\n")
    subprocess.run(["git", "commit", "-qam", "PROJ-12: import inutile"], cwd=repo, check=True)
    out, store = do_review(repo, cfg)
    ruff = [f for f in out.findings if f.source == "ruff"]
    if not ruff:
        pytest.skip("ruff non installato")
    fp = ruff[0].fingerprint
    store.mark(fp, "deferred", "dopo")
    do_review(repo, cfg, store=store)
    create = [a for a in actions.listing(store) if a["kind"] == "create_issue"][0]
    assert create["params"]["fingerprint"] == fp
    actions.decide(store, [create["id"]], True)
    assert actions.run_approved(store, open_provider("test"))[0]["ok"]
    ln = reconcile.links(store)
    assert len(ln) == 1 and ln[0]["fingerprint"] == fp and ln[0]["source"] == "action" and ln[0]["key"].startswith("PROJ-9")
    assert db.cache_get(store, ln[0]["key"]) is None                          # il ticket nuovo non e' mai stato letto
    _set_status(fake_path, ln[0]["key"], "Done")
    res = events.sync(store, open_provider("test"))                           # senza chiavi: legge anche i ticket collegati ai problemi
    assert ln[0]["key"] in db.cached_keys(store) and res["errors"] == {}
    reconcile.apply(store, cfg)
    assert _status(store, fp) == "fixed"


def test_command_line_shows_then_applies(env, tmp_path):
    repo, cfg, fake_path = env
    store = Store(repo)
    _finding(store)
    fp = "aa11bb22cc33dd44ee55"
    store.close()

    def aigit(*a):
        return subprocess.run([sys.executable, "-m", "aigit", "--repo", str(repo), *a], capture_output=True, text=True, cwd=repo,
                              env={**__import__("os").environ, "AIGIT_TICKETS_FILE": str(tmp_path / "tickets.json")})

    r = aigit("ticket", "finding-link", fp[:8], "PROJ-30")
    assert r.returncode == 0, r.stderr
    store = Store(repo)
    _set_status(fake_path, "PROJ-30", "Done")
    events.sync(store, open_provider("test"), ["PROJ-30"])
    store.close()
    shown = json.loads(aigit("ticket", "reconcile", "--json").stdout)
    assert [p["fingerprint"] for p in shown["proposals"]] == [fp] and shown["applied"] is False
    assert _status(Store(repo), fp) == "open"
    applied = json.loads(aigit("ticket", "reconcile", "--apply", "--json").stdout)
    assert len(applied["applied"]) == 1 and _status(Store(repo), fp) == "fixed"
