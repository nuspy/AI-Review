"""Azioni verso il sistema di ticket: pianificate dopo la review, eseguite SOLO dopo l'approvazione dell'utente.

Non esiste una modalita' automatica: `execute` rifiuta ogni azione che non sia `approved`, e l'unico modo di arrivarci e'
`approve` (comando, GUI). Un'azione e' idempotente (stessa chiave = stessa azione, mai doppi commenti o ticket), e un
sistema irraggiungibile lascia l'azione in `failed` da ritentare: non blocca mai il push.
"""
from __future__ import annotations

import hashlib
import json
import time

from ..llm.redact import redact
from . import db
from .base import TicketError, TicketProvider

PLANNED, APPROVED, DONE, FAILED, REJECTED, SUPERSEDED = "planned", "approved", "done", "failed", "rejected", "superseded"
KINDS = ("comment", "question", "transition", "labels", "create_issue")


def _idem(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:24]


def _add(store, review_id: int, key: str, kind: str, params: dict, summary: str, idem: str, head: str = "", event: str = "") -> int | None:
    """Pianifica; se la stessa azione esiste gia': ancora `planned` ne aggiorna il contenuto, `failed` la rimette in coda,
    `done`/`approved`/`rejected` la lascia com'e' (ritorna None)."""
    db.ensure(store)
    row = store.db.execute("SELECT id, status FROM ticket_action WHERE idem=?", (idem,)).fetchone()
    if row is None:
        if kind in ("comment", "transition", "labels"):
            # un'azione non ancora approvata sullo stesso ticket e dello stesso tipo e' superata da quella piu' recente
            # (un solo commento per ticket, e «passato» e «bloccato» non possono valere insieme)
            store.db.execute("UPDATE ticket_action SET status=? WHERE status=? AND key=? AND kind=?", (SUPERSEDED, PLANNED, key, kind))
        cur = store.db.execute("INSERT INTO ticket_action(review_id, key, kind, params, summary, head, event, status, idem, created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (review_id, key, kind, json.dumps(params, ensure_ascii=False), summary, head, event, PLANNED, idem, time.time()))
        store.db.commit()
        return int(cur.lastrowid)
    if row["status"] in (PLANNED, FAILED):
        store.db.execute("UPDATE ticket_action SET review_id=?, params=?, summary=?, status=?, error='' WHERE id=?",
                         (review_id, json.dumps(params, ensure_ascii=False), summary, PLANNED, row["id"]))
        store.db.commit()
        return int(row["id"])
    return None


# --- testo del commento -----------------------------------------------------------
def build_comment(*, review_id: int, branch: str, head: str, blocked: bool, rows: list[dict], criteria: dict | None, base_url: str = "") -> str:
    from ..models import Severity
    counts: dict[str, int] = {}
    for r in rows:
        if r["status"] == "open":
            counts[Severity(r["severity"]).label] = counts.get(Severity(r["severity"]).label, 0) + 1
    order = ["critical", "high", "medium", "low", "info"]
    lines = [f"aigit-review · push {head[:7]} su {branch or '?'}: {'BLOCCATO' if blocked else 'PASSATO'} (review #{review_id})"]
    lines.append("Problemi aperti: " + (", ".join(f"{counts[s]} {s}" for s in order if s in counts) or "nessuno"))
    blocking = [r for r in rows if r.get("blocking")]
    if blocking:
        lines.append(f"Bloccanti ({len(blocking)}):")
        for r in blocking[:5]:
            where = f"{r['file']}:{r['line_start']}" if r.get("line_start") else r["file"] or "-"
            lines.append(f"- {where} [{r['source']}:{r['rule_id']}] {str(r['message'])[:140]}")
        if len(blocking) > 5:
            lines.append(f"- ... e altri {len(blocking) - 5}")
    if criteria and criteria.get("results"):
        res = criteria["results"]
        n = {s: sum(1 for r in res if r["status"] == s) for s in ("satisfied", "partial", "unsatisfied", "unverifiable")}
        lines.append(f"Criteri del ticket: {n['satisfied']}/{len(res)} soddisfatti, {n['partial']} in parte, "
                     f"{n['unsatisfied']} no, {n['unverifiable']} non verificabili")
    elif criteria and criteria.get("note"):
        lines.append(f"Criteri del ticket: {criteria['note']}")
    return redact("\n".join(lines))[0]       # niente codice: solo riassunti e riferimenti


# --- pianificazione ---------------------------------------------------------------
def plan(store, cfg: dict, *, review_id: int, keys: list[str], head: str, branch: str, blocked: bool, rows: list[dict],
         criteria_by_key: dict[str, dict] | None = None) -> list[int]:
    """Crea le azioni `planned` che la configurazione chiede per questo esito. Ritorna gli id nuovi o aggiornati."""
    t = cfg.get("tickets", {})
    event = "push_blocked" if blocked else "push_passed"
    rule = (t.get("on") or {}).get(event) or {}
    ids: list[int] = []
    for key in keys:
        if rule.get("comment"):
            text = build_comment(review_id=review_id, branch=branch, head=head, blocked=blocked, rows=rows,
                                 criteria=(criteria_by_key or {}).get(key))
            i = _add(store, review_id, key, "comment", {"text": text}, f"commento su {key}: {text.splitlines()[0]}",
                     _idem(head, event, key, "comment"), head, event)
            ids += [i] if i else []
        if rule.get("transition"):
            i = _add(store, review_id, key, "transition", {"to": rule["transition"]},
                     f"{key} → stato «{rule['transition']}»", _idem(head, event, key, "transition", rule["transition"]), head, event)
            ids += [i] if i else []
        if rule.get("labels"):
            labels = [str(x) for x in rule["labels"]]
            i = _add(store, review_id, key, "labels", {"labels": labels}, f"{key}: etichette {', '.join(labels)}",
                     _idem(head, event, key, "labels", *labels), head, event)
            ids += [i] if i else []
    cd = t.get("create_for_deferred") or {}
    if cd.get("project") and keys:
        for r in rows:
            if r["status"] == "deferred":
                params = {"project": cd["project"], "issue_type": cd.get("issue_type", "Task"), "link_to": keys[0],
                          "summary": f"[aigit] {r['rule_id']} in {r['file'] or 'progetto'}: {str(r['message'])[:120]}",
                          "description": redact(f"Problema rinviato dalla review #{review_id}.\n"
                                                f"Dove: {r['file']}:{r['line_start']}\nRegola: {r['source']}:{r['rule_id']}\n"
                                                f"Gravita': {r['severity']}\n\n{r['message']}")[0],
                          "labels": ["aigit"], "fingerprint": r["fingerprint"]}
                i = _add(store, review_id, keys[0], "create_issue", params, f"nuovo ticket per il problema rinviato: {params['summary']}",
                         _idem("deferred", r["fingerprint"]))      # una sola volta per problema, in ogni push
                ids += [i] if i else []
    return ids


# --- approvazione ------------------------------------------------------------------
def listing(store, status: str | None = None) -> list[dict]:
    db.ensure(store)
    q, a = "SELECT * FROM ticket_action", ()
    if status:
        q, a = q + " WHERE status=?", (status,)
    return [{**dict(r), "params": json.loads(r["params"])} for r in store.db.execute(q + " ORDER BY id", a)]


def decide(store, ids: list[int] | None, approve: bool) -> list[int]:
    """Approva (o rifiuta) le azioni `planned` indicate, o tutte se `ids` e' None. Ritorna quelle cambiate."""
    db.ensure(store)
    rows = [r for r in listing(store, PLANNED) if ids is None or r["id"] in ids]
    for r in rows:
        store.db.execute("UPDATE ticket_action SET status=?, decided=? WHERE id=?", (APPROVED if approve else REJECTED, time.time(), r["id"]))
    store.db.commit()
    return [r["id"] for r in rows]


def update_params(store, action_id: int, params: dict) -> None:
    """Modifica di un'azione ancora `planned` (es. il testo del commento) prima di approvarla."""
    db.ensure(store)
    r = store.db.execute("SELECT status FROM ticket_action WHERE id=?", (action_id,)).fetchone()
    if r is None or r["status"] != PLANNED:
        raise ValueError(f"azione #{action_id}: si puo' modificare solo prima dell'approvazione")
    store.db.execute("UPDATE ticket_action SET params=? WHERE id=?", (json.dumps(params, ensure_ascii=False), action_id))
    store.db.commit()


# --- esecuzione --------------------------------------------------------------------
def _transition(provider: TicketProvider, key: str, target: str) -> str:
    issue = provider.get_issue(key)
    if issue.status.lower() == target.lower():
        return f"{key} era gia' in «{issue.status}»"
    ts = provider.list_transitions(key)
    for t in ts:
        if t.to_status.lower() == target.lower() or t.name.lower() == target.lower():
            provider.transition(key, t.id)
            return f"{key}: «{issue.status}» → «{t.to_status}»"
    avail = ", ".join(f"{t.name} → {t.to_status}" for t in ts) or "nessuna"
    raise TicketError(f"{key} e' in «{issue.status}» e da li' non si arriva a «{target}» (transizioni possibili: {avail})")


def execute(store, provider: TicketProvider, action_id: int) -> dict:
    """Esegue UNA azione approvata. Mai altre: rifiuta ogni stato diverso da `approved`."""
    db.ensure(store)
    row = store.db.execute("SELECT * FROM ticket_action WHERE id=?", (action_id,)).fetchone()
    if row is None:
        raise ValueError(f"azione #{action_id} inesistente")
    if row["status"] != APPROVED:
        raise PermissionError(f"azione #{action_id} in stato «{row['status']}»: serve l'approvazione dell'utente")
    p, key = json.loads(row["params"]), row["key"]
    try:
        if row["kind"] == "comment":
            cid = db.comment_id(store, key)
            if cid:
                try:
                    provider.update_comment(key, cid, p["text"])
                    msg = f"commento {cid} aggiornato su {key}"
                except TicketError as e:
                    if e.status != 404:
                        raise
                    cid = provider.add_comment(key, p["text"])          # il commento era stato cancellato: se ne crea uno nuovo
                    db.set_comment_id(store, key, cid)
                    msg = f"commento {cid} creato su {key} (il precedente non c'era piu')"
            else:
                cid = provider.add_comment(key, p["text"])
                db.set_comment_id(store, key, cid)
                msg = f"commento {cid} creato su {key}"
        elif row["kind"] == "question":
            cid = provider.add_comment(key, p["text"])               # un commento nuovo: non tocca quello di riepilogo della review
            msg = f"domande pubblicate su {key} (commento {cid})"
        elif row["kind"] == "transition":
            msg = _transition(provider, key, p["to"])
        elif row["kind"] == "labels":
            provider.add_labels(key, p["labels"])
            msg = f"{key}: etichette {', '.join(p['labels'])}"
        elif row["kind"] == "create_issue":
            new = provider.create_issue(p["project"], p["summary"], p["description"], p.get("issue_type", "Task"), p.get("labels"))
            msg = f"creato {new}"
            if p.get("fingerprint"):
                from . import reconcile
                reconcile.link(store, p["fingerprint"], new, "action")
            if p.get("link_to"):
                try:
                    provider.link_issues(new, p["link_to"])
                    msg += f", collegato a {p['link_to']}"
                except TicketError as e:
                    msg += f" (collegamento a {p['link_to']} non riuscito: {e})"
        else:
            raise ValueError(f"tipo di azione «{row['kind']}» sconosciuto")
    except (TicketError, ValueError) as e:
        store.db.execute("UPDATE ticket_action SET status=?, executed=?, error=? WHERE id=?", (FAILED, time.time(), str(e)[:500], action_id))
        store.db.commit()
        return {"id": action_id, "ok": False, "error": str(e)}
    store.db.execute("UPDATE ticket_action SET status=?, executed=?, response=?, error='' WHERE id=?", (DONE, time.time(), msg, action_id))
    store.db.commit()
    return {"id": action_id, "ok": True, "message": msg}


def run_approved(store, provider: TicketProvider, retry_failed: bool = False) -> list[dict]:
    """Esegue le azioni approvate (e, con `retry_failed`, rimette prima in coda le fallite gia' approvate in precedenza)."""
    db.ensure(store)
    if retry_failed:
        store.db.execute("UPDATE ticket_action SET status=? WHERE status=? AND decided IS NOT NULL", (APPROVED, FAILED))
        store.db.commit()
    return [execute(store, provider, r["id"]) for r in listing(store, APPROVED)]
