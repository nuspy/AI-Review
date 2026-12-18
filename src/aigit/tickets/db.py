"""Tabelle dei ticket nello stesso database della review (`.aigit/aigit.db`), create alla prima richiesta."""
from __future__ import annotations

import json
import time

SCHEMA = """
-- Copia locale dei ticket scaricati (si lavora anche offline); `updated` dice se il ticket e' cambiato.
CREATE TABLE IF NOT EXISTS ticket_cache(
  key TEXT PRIMARY KEY, fetched REAL, updated TEXT, data TEXT
);
-- Criteri di accettazione estratti dal modello o corretti dall'utente; `source_hash` lega i criteri al testo da cui vengono.
CREATE TABLE IF NOT EXISTS ticket_criteria(
  key TEXT PRIMARY KEY, source_hash TEXT, created REAL, model TEXT, edited INTEGER DEFAULT 0, items TEXT
);
-- Esito per criterio in una review (conformita' del codice al ticket).
CREATE TABLE IF NOT EXISTS ticket_check(
  id INTEGER PRIMARY KEY AUTOINCREMENT, review_id INTEGER, key TEXT, created REAL, model TEXT, results TEXT, out_of_scope TEXT
);
-- Un solo commento di aigit per ticket, aggiornato a ogni push.
CREATE TABLE IF NOT EXISTS ticket_state(
  key TEXT PRIMARY KEY, comment_id TEXT, updated REAL
);
-- Pre-studi dei ticket: una riga per versione; `data` e' tutto il risultato, il documento Markdown sta in `doc_path`.
CREATE TABLE IF NOT EXISTS ticket_study(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, version INTEGER, created REAL, model TEXT, doc_path TEXT, data TEXT
);
-- Azioni verso il sistema di ticket: nascono `planned` e partono solo dopo `approved` dall'utente.
CREATE TABLE IF NOT EXISTS ticket_action(
  id INTEGER PRIMARY KEY AUTOINCREMENT, review_id INTEGER, key TEXT, kind TEXT, params TEXT, summary TEXT, head TEXT, event TEXT,
  status TEXT DEFAULT 'planned', idem TEXT UNIQUE, created REAL, decided REAL, executed REAL, response TEXT, error TEXT
);
-- Collegamenti a mano ticket -> codice (file, o file + simbolo): restano sempre nel pre-studio e nei report.
CREATE TABLE IF NOT EXISTS ticket_code_link(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, file TEXT, symbol TEXT DEFAULT '', reason TEXT DEFAULT '', created REAL,
  UNIQUE(key, file, symbol)
);
-- Bozze di messaggi (email o commento sul ticket): nascono `draft` e partono solo dopo `approved` dall'utente.
CREATE TABLE IF NOT EXISTS draft_message(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, channel TEXT, to_addr TEXT DEFAULT '', subject TEXT DEFAULT '', body TEXT,
  status TEXT DEFAULT 'draft', created REAL, approved REAL, sent REAL, error TEXT DEFAULT ''
);
-- Registro di tutto cio' che e' stato davvero inviato (o tentato).
CREATE TABLE IF NOT EXISTS message_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id INTEGER, key TEXT, channel TEXT, to_addr TEXT, subject TEXT, ok INTEGER, detail TEXT, at REAL
);
-- Novita' sui ticket (nuovi commenti, cambio di stato) viste da `aigit ticket sync` o da un webhook.
CREATE TABLE IF NOT EXISTS ticket_event(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, kind TEXT, detail TEXT, source TEXT, created REAL, seen INTEGER DEFAULT 0
);
-- Problema (per fingerprint) <-> ticket creato o indicato per lui: serve alla sincronizzazione inversa.
-- `prev_*` ricordano com'era il problema prima di essere segnato «corretto», per rimetterlo se il ticket si riapre.
CREATE TABLE IF NOT EXISTS finding_ticket(
  id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT, key TEXT, source TEXT, created REAL,
  prev_status TEXT DEFAULT '', prev_blocking INTEGER DEFAULT 0, UNIQUE(fingerprint, key)
);
-- Un push che aspetta di arrivare sul remote (finalizzatore).
CREATE TABLE IF NOT EXISTS push_watch(
  id INTEGER PRIMARY KEY AUTOINCREMENT, sha TEXT, remote TEXT, ref TEXT, branch TEXT, keys TEXT, status TEXT, started REAL, finished REAL, note TEXT DEFAULT ''
);
"""


def ensure(store) -> None:
    store.db.executescript(SCHEMA)
    store.db.commit()


# --- cache -------------------------------------------------------------------
def cache_put(store, key: str, updated: str, data: dict) -> None:
    ensure(store)
    store.db.execute("INSERT INTO ticket_cache(key, fetched, updated, data) VALUES(?,?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET fetched=excluded.fetched, updated=excluded.updated, data=excluded.data",
                     (key, time.time(), updated, json.dumps(data, ensure_ascii=False)))
    store.db.commit()


def cache_get(store, key: str) -> dict | None:
    ensure(store)
    r = store.db.execute("SELECT * FROM ticket_cache WHERE key=?", (key,)).fetchone()
    return None if r is None else {"fetched": r["fetched"], "updated": r["updated"], "data": json.loads(r["data"])}


def cached_keys(store) -> list[str]:
    ensure(store)
    return [r["key"] for r in store.db.execute("SELECT key FROM ticket_cache ORDER BY key")]


# --- criteri -------------------------------------------------------------------
def criteria_put(store, key: str, source_hash: str, model: str, items: list[dict], edited: bool = False) -> None:
    ensure(store)
    store.db.execute("INSERT INTO ticket_criteria(key, source_hash, created, model, edited, items) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET source_hash=excluded.source_hash, created=excluded.created, "
                     "model=excluded.model, edited=excluded.edited, items=excluded.items",
                     (key, source_hash, time.time(), model, int(edited), json.dumps(items, ensure_ascii=False)))
    store.db.commit()


def criteria_get(store, key: str) -> dict | None:
    ensure(store)
    r = store.db.execute("SELECT * FROM ticket_criteria WHERE key=?", (key,)).fetchone()
    return None if r is None else {"source_hash": r["source_hash"], "model": r["model"], "edited": bool(r["edited"]),
                                   "items": json.loads(r["items"])}


# --- esiti ---------------------------------------------------------------------
def check_put(store, review_id: int, key: str, model: str, results: list[dict], out_of_scope: list[dict]) -> None:
    ensure(store)
    store.db.execute("INSERT INTO ticket_check(review_id, key, created, model, results, out_of_scope) VALUES(?,?,?,?,?,?)",
                     (review_id, key, time.time(), model, json.dumps(results, ensure_ascii=False),
                      json.dumps(out_of_scope, ensure_ascii=False)))
    store.db.commit()


def check_get(store, review_id: int, key: str) -> dict | None:
    ensure(store)
    r = store.db.execute("SELECT * FROM ticket_check WHERE review_id=? AND key=? ORDER BY id DESC LIMIT 1",
                         (review_id, key)).fetchone()
    return None if r is None else {"model": r["model"], "results": json.loads(r["results"]),
                                   "out_of_scope": json.loads(r["out_of_scope"] or "[]")}


# --- commento unico -------------------------------------------------------------
def comment_id(store, key: str) -> str | None:
    ensure(store)
    r = store.db.execute("SELECT comment_id FROM ticket_state WHERE key=?", (key,)).fetchone()
    return r["comment_id"] if r else None


def set_comment_id(store, key: str, cid: str) -> None:
    ensure(store)
    store.db.execute("INSERT INTO ticket_state(key, comment_id, updated) VALUES(?,?,?) "
                     "ON CONFLICT(key) DO UPDATE SET comment_id=excluded.comment_id, updated=excluded.updated",
                     (key, cid, time.time()))
    store.db.commit()


# --- collegamenti a mano ticket -> codice --------------------------------------------
def link_put(store, key: str, file: str, symbol: str = "", reason: str = "") -> None:
    ensure(store)
    store.db.execute("INSERT INTO ticket_code_link(key, file, symbol, reason, created) VALUES(?,?,?,?,?) "
                     "ON CONFLICT(key, file, symbol) DO UPDATE SET reason=excluded.reason", (key, file, symbol, reason, time.time()))
    store.db.commit()


def link_del(store, key: str, file: str, symbol: str = "") -> bool:
    ensure(store)
    cur = store.db.execute("DELETE FROM ticket_code_link WHERE key=? AND file=? AND symbol=?", (key, file, symbol))
    store.db.commit()
    return cur.rowcount > 0


def links_get(store, key: str | None = None) -> list[dict]:
    ensure(store)
    q, a = "SELECT key, file, symbol, reason, created FROM ticket_code_link", ()
    if key:
        q, a = q + " WHERE key=?", (key,)
    return [dict(r) for r in store.db.execute(q + " ORDER BY key, file, symbol", a)]
