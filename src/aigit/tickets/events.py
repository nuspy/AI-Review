"""Novita' sui ticket: nuovi commenti, cambio di stato, testo modificato. Si vedono con `aigit ticket sync` (rilegge i ticket salvati)
o arrivano da un webhook (`aigit ticket webhook`). In entrambi i casi aigit SOLO LEGGE dal sistema di ticket e scrive in locale:
una risposta arrivata non rifa nulla da sola, avvisa che il pre-studio e' vecchio e lascia a te la scelta di rigenerarlo."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

from . import db, stage
from .base import Issue, TicketError

MAX_BODY = 1_000_000


def diff(old: Issue | None, new: Issue) -> list[tuple[str, str]]:
    """[(tipo, dettaglio)] tra la copia salvata e quella appena letta. Il primo arrivo di un ticket non e' una novita'."""
    if old is None:
        return []
    out: list[tuple[str, str]] = []
    seen = {c.id for c in old.comments}
    for c in new.comments:
        if c.id not in seen:
            out.append(("comment", f"{c.author or 'qualcuno'}: {c.body.strip()[:200]}"))
    if old.status != new.status:
        out.append(("status", f"{old.status or '?'} → {new.status or '?'}"))
    if (old.summary, old.description) != (new.summary, new.description):
        out.append(("text", "titolo o descrizione modificati"))
    return out


def record(store, key: str, kind: str, detail: str, source: str) -> None:
    db.ensure(store)
    store.db.execute("INSERT INTO ticket_event(key, kind, detail, source, created) VALUES(?,?,?,?,?)", (key, kind, detail[:500], source, time.time()))
    store.db.commit()


def pending(store, key: str | None = None, include_seen: bool = False) -> list[dict]:
    db.ensure(store)
    q, a = "SELECT * FROM ticket_event WHERE 1=1", []
    if not include_seen:
        q += " AND seen=0"
    if key:
        q, a = q + " AND key=?", a + [key]
    return [dict(r) for r in store.db.execute(q + " ORDER BY id", a)]


def mark_seen(store, key: str | None = None) -> int:
    db.ensure(store)
    cur = store.db.execute("UPDATE ticket_event SET seen=1 WHERE seen=0" + (" AND key=?" if key else ""), (key,) if key else ())
    store.db.commit()
    return cur.rowcount


def refresh(store, provider, key: str, source: str) -> list[tuple[str, str]]:
    """Rilegge un ticket (solo lettura), ne registra le novita' e aggiorna la copia salvata. Solleva TicketError se non lo legge."""
    c = db.cache_get(store, key)
    old = Issue.from_dict(c["data"]) if c else None
    issue, src, note = stage.fetch(store, provider, key)
    if issue is None or src != "rete":
        raise TicketError(note or f"{key}: non letto dalla rete")
    news = diff(old, issue)
    for kind, detail in news:
        record(store, key, kind, detail, source)
    return news


def sync(store, provider, keys: list[str] | None = None) -> dict:
    """Rilegge i ticket salvati (o quelli indicati) e quelli collegati a un problema (creati da aigit per un problema rinviato: cosi' si vede quando
    vengono chiusi). Un ticket che non si legge non ferma gli altri."""
    from . import reconcile
    result: dict = {"checked": 0, "news": {}, "errors": {}}
    for key in keys or sorted(set(db.cached_keys(store)) | {l["key"] for l in reconcile.links(store)}):
        try:
            news = refresh(store, provider, key, "sync")
        except TicketError as e:
            result["errors"][key] = str(e)
            continue
        result["checked"] += 1
        if news:
            result["news"][key] = [{"kind": k, "detail": d} for k, d in news]
    return result


def stale_study(store, key: str) -> bool:
    """Il pre-studio e' piu' vecchio dell'ultima novita' non vista su quel ticket?"""
    from . import study
    s = study.get_saved(store, key)
    if s is None:
        return False
    return any(e["created"] > s["created"] for e in pending(store, key))


# --- webhook ---------------------------------------------------------------------------
def secret_of(conn: dict) -> str:
    if conn.get("webhook_secret_env"):
        return os.environ.get(str(conn["webhook_secret_env"]), "")
    return str(conn.get("webhook_secret") or "")


def verify(kind: str, secret: str, headers: dict[str, str], body: bytes, query: dict[str, str]) -> bool:
    """Controlla la firma o il segreto secondo l'uso del sistema. Senza segreto configurato il webhook e' spento: sempre falso."""
    if not secret:
        return False
    h = {k.lower(): v for k, v in headers.items()}

    def hm(prefix: str = "") -> str:
        return prefix + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

    def same(a: str, b: str) -> bool:
        return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))

    if kind == "github":
        return same(h.get("x-hub-signature-256", ""), hm("sha256="))
    if kind == "gitlab":
        return same(h.get("x-gitlab-token", ""), secret)
    if kind == "linear":
        return same(h.get("linear-signature", ""), hm())
    if kind == "azure":
        auth = h.get("authorization", "")
        try:
            pw = base64.b64decode(auth.split(" ", 1)[1]).decode("utf-8").split(":", 1)[1] if auth.lower().startswith("basic ") else ""
        except (ValueError, IndexError, UnicodeDecodeError):
            pw = ""
        return same(pw, secret)
    if kind == "jira" and h.get("x-hub-signature"):
        return same(h["x-hub-signature"], hm("sha256="))
    return same(h.get("x-aigit-secret", query.get("secret", "")), secret)


def key_from_payload(kind: str, payload: dict, conn: dict) -> str:
    """La chiave del ticket nominata dalla notifica, nella forma di aigit; stringa vuota se la notifica non riguarda un ticket."""
    def num(prefix_default: str, n) -> str:
        return f"{str(conn.get('key_prefix') or prefix_default).upper()}-{int(n)}" if str(n).isdigit() else ""
    if kind == "jira":
        return str((payload.get("issue") or {}).get("key", ""))
    if kind == "github":
        i = payload.get("issue") or {}
        return "" if "pull_request" in i else num("GH", i.get("number", ""))
    if kind == "gitlab":
        return num("GL", (payload.get("object_attributes") or {}).get("iid", "") if payload.get("object_kind") == "issue" else (payload.get("issue") or {}).get("iid", ""))
    if kind == "linear":
        d = payload.get("data") or {}
        return str(d.get("identifier") or (d.get("issue") or {}).get("identifier") or "")
    if kind == "azure":
        r = payload.get("resource") or {}
        return num("AZ", r.get("workItemId") or (r.get("revision") or {}).get("id") or r.get("id") or "")
    return str(payload.get("key") or payload.get("idReadable") or (payload.get("issue") if isinstance(payload.get("issue"), str) else "") or "")


def handle(store, conn: dict, provider, headers: dict[str, str], body: bytes, query: dict[str, str]) -> tuple[int, dict]:
    """(codice HTTP, risposta). Firma sbagliata = 401 senza guardare il contenuto; il contenuto non e' mai un comando: serve solo a sapere QUALE ticket rileggere."""
    kind = conn.get("type", "")
    if len(body) > MAX_BODY:
        return 413, {"error": "corpo troppo grande"}
    if not verify(kind, secret_of(conn), headers, body, query):
        return 401, {"error": "firma o segreto non validi (o webhook non attivato per questo collegamento)"}
    try:
        payload = json.loads(body.decode("utf-8") or "{}")
        if not isinstance(payload, dict):
            raise ValueError("non e' un oggetto")
    except ValueError as e:
        return 400, {"error": f"JSON non valido ({e})"}
    key = key_from_payload(kind, payload, conn)
    if not key:
        return 200, {"ok": True, "ignored": "la notifica non riguarda un ticket"}
    try:
        news = refresh(store, provider, key, "webhook")
    except TicketError as e:
        return 502, {"ok": False, "key": key, "error": str(e)}
    return 200, {"ok": True, "key": key, "news": [{"kind": k, "detail": d} for k, d in news]}
