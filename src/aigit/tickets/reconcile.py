"""Sincronizzazione inversa: un ticket creato per un problema rinviato viene chiuso -> il problema si segna «corretto».

Parte da cio' che e' gia' salvato (la copia locale del ticket, aggiornata da `aigit ticket sync` o da un webhook), quindi non
scrive nulla nel sistema di ticket. Segnare un problema e' una decisione tua: `proposals` mostra cosa cambierebbe, `apply` lo fa
solo se glielo chiedi. «Corretto» vale fino alla prossima review: se il problema e' ancora nel codice, ricompare com'era.
"""
from __future__ import annotations

import time

from . import db
from .base import Issue

# stati che vogliono dire «fatto»; si cambiano con `tickets.done_states`. «Annullato / non si fa» NON e' tra questi:
# un ticket chiuso senza lavoro non vuol dire che il problema sia stato corretto.
DEFAULT_DONE = ("done", "closed", "resolved", "complete", "completed", "fixed", "verified", "released",
                "chiuso", "risolto", "completato", "concluso", "fatto")
FIXED = "fixed"


def done_states(cfg: dict) -> set[str]:
    return {str(s).strip().lower() for s in (cfg.get("tickets", {}).get("done_states") or DEFAULT_DONE)}


# --- collegamenti problema <-> ticket ----------------------------------------------------
def link(store, fingerprint: str, key: str, source: str = "manual") -> None:
    db.ensure(store)
    store.db.execute("INSERT INTO finding_ticket(fingerprint, key, source, created) VALUES(?,?,?,?) "
                     "ON CONFLICT(fingerprint, key) DO NOTHING", (fingerprint, key, source, time.time()))
    store.db.commit()


def unlink(store, fingerprint: str, key: str) -> bool:
    db.ensure(store)
    cur = store.db.execute("DELETE FROM finding_ticket WHERE fingerprint=? AND key=?", (fingerprint, key))
    store.db.commit()
    return cur.rowcount > 0


def links(store, key: str | None = None) -> list[dict]:
    db.ensure(store)
    q, a = "SELECT * FROM finding_ticket", ()
    if key:
        q, a = q + " WHERE key=?", (key,)
    return [dict(r) for r in store.db.execute(q + " ORDER BY id", a)]


# --- proposte ---------------------------------------------------------------------------
def proposals(store, cfg: dict) -> list[dict]:
    """Cosa cambierebbe adesso. `to` e' lo stato che il problema prenderebbe; il ticket si legge dalla copia locale."""
    done = done_states(cfg)
    out: list[dict] = []
    for ln in links(store):
        c = db.cache_get(store, ln["key"])
        row = store.finding_by_fp(ln["fingerprint"])
        if c is None or row is None:
            continue
        issue = Issue.from_dict(c["data"])
        closed = issue.status.strip().lower() in done
        base = {"fingerprint": ln["fingerprint"], "key": ln["key"], "ticket_status": issue.status, "file": row["file"],
                "line": row["line_start"], "rule": f"{row['source']}:{row['rule_id']}", "message": str(row["message"])[:140],
                "finding_id": row["id"]}
        if closed and row["status"] != FIXED:
            out.append({**base, "kind": "fixed", "from": row["status"], "to": FIXED,
                        "why": f"il ticket {ln['key']} e' in «{issue.status}»"})
        elif not closed and row["status"] == FIXED and ln["prev_status"]:
            out.append({**base, "kind": "reopen", "from": FIXED, "to": ln["prev_status"],
                        "why": f"il ticket {ln['key']} e' tornato in «{issue.status}»: serve una nuova review per controllare"})
    return out


def apply(store, cfg: dict, fingerprints: list[str] | None = None) -> list[dict]:
    """Applica le proposte indicate (o tutte). Cambia solo lo stato locale del problema; ritorna quelle applicate."""
    done: list[dict] = []
    for p in proposals(store, cfg):
        if fingerprints is not None and p["fingerprint"] not in fingerprints:
            continue
        if p["kind"] == "fixed":
            row = store.db.execute("SELECT blocking FROM finding WHERE id=?", (p["finding_id"],)).fetchone()
            store.db.execute("UPDATE finding_ticket SET prev_status=?, prev_blocking=? WHERE fingerprint=? AND key=?",
                             (p["from"], int(row["blocking"]), p["fingerprint"], p["key"]))
            store.db.execute("UPDATE finding SET status=?, blocking=0 WHERE id=?", (FIXED, p["finding_id"]))
        else:
            prev = store.db.execute("SELECT prev_blocking FROM finding_ticket WHERE fingerprint=? AND key=?",
                                    (p["fingerprint"], p["key"])).fetchone()
            store.db.execute("UPDATE finding SET status=?, blocking=? WHERE id=?", (p["to"], int(prev["prev_blocking"] or 0), p["finding_id"]))
            store.db.execute("UPDATE finding_ticket SET prev_status='', prev_blocking=0 WHERE fingerprint=? AND key=?", (p["fingerprint"], p["key"]))
        done.append(p)
    store.db.commit()
    return done
