"""Bozze di messaggi dal pre-studio: un'email (SMTP tuo) o un commento sul ticket. Niente parte senza la tua approvazione.

Ciclo di una bozza: `draft` -> `approved` (lo decidi tu, per quella bozza) -> `sent`. Modificare una bozza gia' approvata la riporta a `draft`:
si approva quello che si e' letto. Ogni invio, riuscito o no, finisce nel registro `message_log`. Le credenziali SMTP stanno FUORI dal repository
(`%LOCALAPPDATA%/aigit/mail.json`, o `AIGIT_MAIL_FILE`), con la password in una variabile d'ambiente (`password_env`) o nel file, mai in `.aigit/`.
"""
from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

from . import db
from .base import Issue, TicketError

DRAFT, APPROVED, SENT, FAILED, DISCARDED = "draft", "approved", "sent", "failed", "discarded"
CHANNELS = ("email", "comment")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
MAX_RECIPIENTS = 10


# --- configurazione SMTP (fuori dal repository) -------------------------------------
def mail_path() -> Path:
    env = os.environ.get("AIGIT_MAIL_FILE")
    if env:
        return Path(env)
    from .connections import store_path
    return store_path().with_name("mail.json")


def mail_load() -> dict:
    p = mail_path()
    if not p.exists():
        return {}
    try:
        return dict(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError) as e:
        raise TicketError(f"{p}: configurazione della posta non leggibile ({e})") from e


def mail_save(conf: dict) -> None:
    host, sec = str(conf.get("host", "")).strip(), conf.get("security", "starttls")
    if not host or not conf.get("from_addr") or not EMAIL_RE.fullmatch(str(conf["from_addr"])):
        raise TicketError("servono «host» e «from_addr» (un indirizzo email valido)")
    if sec not in ("ssl", "starttls", "none"):
        raise TicketError("«security» deve essere ssl, starttls o none")
    conf = {**conf, "host": host, "port": int(conf.get("port") or (465 if sec == "ssl" else 587 if sec == "starttls" else 25))}
    p = mail_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(conf, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def mail_remove() -> bool:
    p = mail_path()
    if not p.exists():
        return False
    p.unlink()
    return True


def mail_public(conf: dict) -> dict:
    out = {k: v for k, v in conf.items() if k != "password"}
    if conf.get("password"):
        out["password"] = "***"
    return out


def _password(conf: dict) -> str:
    if conf.get("password_env"):
        v = os.environ.get(str(conf["password_env"]), "")
        if not v:
            raise TicketError(f"la variabile d'ambiente {conf['password_env']} e' vuota o assente")
        return v
    return str(conf.get("password") or "")


def _connect(conf: dict, timeout: float = 30.0):
    host, port, sec = conf["host"], int(conf["port"]), conf.get("security", "starttls")
    try:
        if sec == "ssl":
            s = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(host, port, timeout=timeout)
            s.ehlo()
            if sec == "starttls":
                s.starttls(context=ssl.create_default_context())
                s.ehlo()
        if conf.get("user"):
            s.login(str(conf["user"]), _password(conf))
        return s
    except smtplib.SMTPAuthenticationError as e:
        raise TicketError(f"posta: autenticazione rifiutata ({e.smtp_code})") from e
    except (smtplib.SMTPException, OSError) as e:
        raise TicketError(f"posta: server non raggiungibile o rifiuta la connessione ({type(e).__name__}: {e})") from e


def mail_test(conf: dict | None = None) -> str:
    """Si collega e si autentica; NON manda nessun messaggio."""
    conf = conf or mail_load()
    if not conf:
        raise TicketError("posta non configurata: `aigit ticket mail-connect`")
    s = _connect(conf)
    try:
        s.noop()
    finally:
        try:
            s.quit()
        except (smtplib.SMTPException, OSError):
            pass
    return f"{conf.get('user') or 'anonimo'}@{conf['host']}:{conf['port']} ({conf.get('security', 'starttls')})"


# --- bozze ------------------------------------------------------------------------
def parse_recipients(text: str) -> list[str]:
    out = []
    for part in re.split(r"[,;\s]+", text or ""):
        if part and part not in out:
            if not EMAIL_RE.fullmatch(part):
                raise ValueError(f"«{part}» non e' un indirizzo email")
            out.append(part)
    return out


def known_recipients(issue: Issue) -> list[str]:
    """Indirizzi presenti nel testo del ticket. Jira Cloud spesso nasconde quelli degli utenti: in quel caso resta il commento."""
    text = "\n".join([issue.description, *(c.body for c in issue.comments)])
    return sorted(set(EMAIL_RE.findall(text)))


def questions_text(issue: Issue, questions: list[str]) -> tuple[str, str]:
    subject = f"Domande sul ticket {issue.key}" + (f": {issue.summary}" if issue.summary else "")
    body = (f"Ciao,\n\nstudiando il ticket {issue.key} ({issue.summary}) mi sono venute queste domande:\n\n"
            + "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1)) + "\n\nGrazie")
    return subject[:200], body


def create(store, key: str, channel: str, subject: str, body: str, to: str = "") -> int:
    db.ensure(store)
    if channel not in CHANNELS:
        raise ValueError(f"canale «{channel}» sconosciuto (email | comment)")
    if not body.strip() or len(body) > 20000:
        raise ValueError("il testo e' vuoto o troppo lungo")
    if channel == "email":
        parse_recipients(to)
    cur = store.db.execute("INSERT INTO draft_message(key, channel, to_addr, subject, body, status, created) VALUES(?,?,?,?,?,?,?)",
                           (key, channel, to.strip(), subject.strip()[:200], body.strip(), DRAFT, time.time()))
    store.db.commit()
    return int(cur.lastrowid)


def listing(store, status: str | None = None, key: str | None = None) -> list[dict]:
    db.ensure(store)
    q, a = "SELECT * FROM draft_message WHERE 1=1", []
    if status:
        q, a = q + " AND status=?", a + [status]
    if key:
        q, a = q + " AND key=?", a + [key]
    return [dict(r) for r in store.db.execute(q + " ORDER BY id", a)]


def log(store, key: str | None = None) -> list[dict]:
    db.ensure(store)
    q, a = "SELECT * FROM message_log", ()
    if key:
        q, a = q + " WHERE key=?", (key,)
    return [dict(r) for r in store.db.execute(q + " ORDER BY id", a)]


def _row(store, draft_id: int) -> dict:
    r = store.db.execute("SELECT * FROM draft_message WHERE id=?", (draft_id,)).fetchone()
    if r is None:
        raise ValueError(f"bozza #{draft_id} inesistente")
    return dict(r)


def update(store, draft_id: int, *, to: str | None = None, subject: str | None = None, body: str | None = None) -> None:
    """Modifica una bozza non ancora inviata; se era approvata torna da approvare."""
    db.ensure(store)
    r = _row(store, draft_id)
    if r["status"] in (SENT, DISCARDED):
        raise ValueError(f"bozza #{draft_id}: e' gia' {r['status']}")
    to = r["to_addr"] if to is None else to.strip()
    if r["channel"] == "email":
        parse_recipients(to)
    body = r["body"] if body is None else body.strip()
    if not body or len(body) > 20000:
        raise ValueError("il testo e' vuoto o troppo lungo")
    store.db.execute("UPDATE draft_message SET to_addr=?, subject=?, body=?, status=?, approved=NULL, error='' WHERE id=?",
                     (to, (r["subject"] if subject is None else subject.strip()[:200]), body, DRAFT, draft_id))
    store.db.commit()


def approve(store, draft_id: int, yes: bool = True) -> None:
    db.ensure(store)
    r = _row(store, draft_id)
    if r["status"] in (SENT, DISCARDED):
        raise ValueError(f"bozza #{draft_id}: e' gia' {r['status']}")
    if yes and r["channel"] == "email" and not parse_recipients(r["to_addr"]):
        raise ValueError("manca il destinatario")
    store.db.execute("UPDATE draft_message SET status=?, approved=? WHERE id=?", (APPROVED if yes else DISCARDED, time.time() if yes else None, draft_id))
    store.db.commit()


def _record(store, r: dict, ok: bool, detail: str) -> None:
    store.db.execute("INSERT INTO message_log(draft_id, key, channel, to_addr, subject, ok, detail, at) VALUES(?,?,?,?,?,?,?,?)",
                     (r["id"], r["key"], r["channel"], r["to_addr"], r["subject"], int(ok), detail[:500], time.time()))
    store.db.execute("UPDATE draft_message SET status=?, sent=?, error=? WHERE id=?",
                     (SENT if ok else FAILED, time.time() if ok else None, "" if ok else detail[:500], r["id"]))
    store.db.commit()


def send(store, draft_id: int, provider=None) -> dict:
    """Invia UNA bozza approvata (una fallita resta approvata e si puo' ritentare). Mai altre: ogni altro stato e' rifiutato."""
    db.ensure(store)
    r = _row(store, draft_id)
    if r["status"] not in (APPROVED, FAILED) or not r["approved"]:
        raise PermissionError(f"bozza #{draft_id} in stato «{r['status']}»: serve l'approvazione dell'utente")
    try:
        if r["channel"] == "email":
            conf = mail_load()
            if not conf:
                raise TicketError("posta non configurata: `aigit ticket mail-connect`")
            to = parse_recipients(r["to_addr"])
            if not to or len(to) > MAX_RECIPIENTS:
                raise TicketError(f"i destinatari devono essere da 1 a {MAX_RECIPIENTS}")
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = conf["from_addr"], ", ".join(to), r["subject"] or f"Ticket {r['key']}"
            msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid(domain=conf["from_addr"].rsplit("@", 1)[-1])
            msg.set_content(r["body"])
            s = _connect(conf)
            try:
                refused = s.send_message(msg)
            except (smtplib.SMTPException, OSError) as e:
                raise TicketError(f"posta: invio non riuscito ({type(e).__name__}: {e})") from e
            finally:
                try:
                    s.quit()
                except (smtplib.SMTPException, OSError):
                    pass
            if refused:
                raise TicketError(f"posta: indirizzi rifiutati dal server: {', '.join(refused)}")
            detail = f"email inviata a {', '.join(to)}"
        else:
            if provider is None:
                raise TicketError("nessun collegamento ai ticket per pubblicare il commento")
            cid = provider.add_comment(r["key"], r["body"])
            detail = f"commento {cid} pubblicato su {r['key']}"
    except (TicketError, ValueError) as e:
        _record(store, r, False, str(e))
        return {"id": draft_id, "ok": False, "error": str(e)}
    _record(store, r, True, detail)
    return {"id": draft_id, "ok": True, "message": detail}
