"""Jira: Cloud (REST v3, testo in ADF, email + API token) e Data Center/Server (REST v2, testo semplice, PAT o Basic).

Le differenze sono tutte qui: percorso dell'API, formato di descrizioni e commenti, ricerca (paginazione per token su Cloud,
per indice su Data Center) e intestazione di autenticazione. Il resto del programma non le vede.
"""
from __future__ import annotations

import base64
import os
import time
from urllib.parse import quote

import requests

from . import adf
from .base import Comment, Issue, TicketError, TicketProvider, Transition

_FIELDS = ["summary", "description", "status", "issuetype", "assignee", "reporter", "labels", "subtasks", "issuelinks",
           "comment", "attachment", "updated"]


def _name(obj) -> str:
    if not isinstance(obj, dict):
        return ""
    return str(obj.get("displayName") or obj.get("name") or obj.get("emailAddress") or "")


class JiraProvider(TicketProvider):
    name = "jira"

    def __init__(self, conn: dict, session=None, sleep=time.sleep):
        self.conn = conn
        self.variant = conn.get("variant", "cloud")
        if self.variant not in ("cloud", "datacenter"):
            raise TicketError(f"variante Jira «{self.variant}» sconosciuta (cloud | datacenter)")
        self.base = str(conn.get("base_url", "")).rstrip("/")
        if not self.base.startswith(("http://", "https://")):
            raise TicketError("base_url mancante o senza http(s)://")
        self.api = "/rest/api/3" if self.variant == "cloud" else "/rest/api/2"
        self.criteria_field = str(conn.get("criteria_field", "") or "")
        self.timeout = float(conn.get("timeout_s", 30))
        self.session = session or requests.Session()
        self.session.verify = bool(conn.get("verify_tls", True))
        self._sleep = sleep
        self._headers = {"Accept": "application/json", "Content-Type": "application/json", **self._auth_header()}

    # --- autenticazione --------------------------------------------------------
    def _secret(self) -> str:
        c = self.conn
        if c.get("token_env"):
            v = os.environ.get(str(c["token_env"]), "")
            if not v:
                raise TicketError(f"la variabile d'ambiente {c['token_env']} e' vuota o assente")
            return v
        return str(c.get("token") or c.get("password") or "")

    def _auth_header(self) -> dict:
        secret = self._secret()
        if not secret:
            raise TicketError("nessun token configurato per questa connessione")
        mode = self.conn.get("auth") or ("basic" if self.variant == "cloud" else "bearer")
        if mode == "bearer":
            return {"Authorization": f"Bearer {secret}"}
        user = self.conn.get("user") or self.conn.get("email") or ""
        if not user:
            raise TicketError("autenticazione basic: manca «user» (su Cloud l'email dell'account)")
        return {"Authorization": "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()}

    # --- HTTP -------------------------------------------------------------------
    def _req(self, method: str, path: str, *, params=None, body=None):
        url = self.base + path
        waited = 0.0
        for attempt in range(4):
            try:
                r = self.session.request(method, url, headers=self._headers, params=params, json=body, timeout=self.timeout)
            except requests.RequestException as e:
                raise TicketError(f"Jira non raggiungibile ({type(e).__name__})") from e
            if r.status_code in (429, 503) and attempt < 3:
                try:
                    wait = min(float(r.headers.get("Retry-After", 2 ** attempt)), 20.0)
                except ValueError:
                    wait = 2.0
                if waited + wait > 40:
                    break
                waited += wait
                self._sleep(wait)
                continue
            break
        if r.status_code >= 400:
            raise TicketError(self._explain(r), r.status_code)
        if r.status_code == 204 or not r.content:
            return {}
        try:
            return r.json()
        except ValueError as e:
            raise TicketError(f"risposta di Jira non valida (HTTP {r.status_code})") from e

    @staticmethod
    def _explain(r) -> str:
        try:
            d = r.json()
            msgs = list(d.get("errorMessages") or []) + [f"{k}: {v}" for k, v in (d.get("errors") or {}).items()]
        except ValueError:
            msgs = []
        detail = "; ".join(msgs)[:300]
        base = {401: "autenticazione rifiutata (token o utente errati)", 403: "permesso negato",
                404: "non trovato (chiave, URL o permessi)", 429: "troppe richieste: limite di Jira raggiunto"}.get(
            r.status_code, f"errore HTTP {r.status_code}")
        return f"Jira: {base}" + (f" - {detail}" if detail else "")

    # --- testo ------------------------------------------------------------------
    def _text(self, value) -> str:
        return adf.to_text(value) if self.variant == "cloud" else ("" if value is None else str(value))

    def _body(self, text: str):
        return adf.from_text(text) if self.variant == "cloud" else text

    # --- interfaccia ------------------------------------------------------------
    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "update_comment", "transition", "labels", "create", "link"}

    def test_connection(self) -> str:
        me = self._req("GET", f"{self.api}/myself")
        return _name(me) or "utente sconosciuto"

    def _fields(self) -> list[str]:
        return _FIELDS + ([self.criteria_field] if self.criteria_field else [])

    def _issue(self, d: dict) -> Issue:
        f = d.get("fields") or {}
        crit = self._text(f.get(self.criteria_field)) if self.criteria_field else ""
        return Issue(
            key=d.get("key", ""), summary=str(f.get("summary") or ""), description=self._text(f.get("description")),
            status=_name(f.get("status")), issue_type=_name(f.get("issuetype")), assignee=_name(f.get("assignee")),
            reporter=_name(f.get("reporter")), labels=[str(x) for x in f.get("labels") or []],
            subtasks=[{"key": s.get("key", ""), "summary": (s.get("fields") or {}).get("summary", ""),
                       "status": _name((s.get("fields") or {}).get("status"))} for s in f.get("subtasks") or []],
            links=[{"type": (l.get("type") or {}).get("name", ""), "key": (l.get("outwardIssue") or l.get("inwardIssue") or {}).get("key", ""),
                    "summary": ((l.get("outwardIssue") or l.get("inwardIssue") or {}).get("fields") or {}).get("summary", "")}
                   for l in f.get("issuelinks") or []],
            comments=[Comment(str(c.get("id", "")), _name(c.get("author")), str(c.get("created", "")), self._text(c.get("body")))
                      for c in (f.get("comment") or {}).get("comments") or []],
            attachments=[{"filename": a.get("filename", ""), "mime": a.get("mimeType", ""), "size": a.get("size", 0)}
                         for a in f.get("attachment") or []],
            criteria_text=crit, updated=str(f.get("updated") or ""), url=f"{self.base}/browse/{d.get('key', '')}")

    def get_issue(self, key: str) -> Issue:
        d = self._req("GET", f"{self.api}/issue/{quote(key, safe='')}", params={"fields": ",".join(self._fields())})
        return self._issue(d)

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        out: list[Issue] = []
        token, start = None, 0
        while len(out) < limit:
            size = min(50, limit - len(out))
            if self.variant == "cloud":
                body = {"jql": query, "maxResults": size, "fields": self._fields()}
                if token:
                    body["nextPageToken"] = token
                d = self._req("POST", f"{self.api}/search/jql", body=body)
                token = d.get("nextPageToken")
            else:
                d = self._req("POST", f"{self.api}/search",
                              body={"jql": query, "startAt": start, "maxResults": size, "fields": self._fields()})
                start += len(d.get("issues") or [])
            batch = [self._issue(i) for i in d.get("issues") or []]
            out += batch
            more = bool(token) if self.variant == "cloud" else start < int(d.get("total", 0))
            if not batch or not more:
                break
        return out[:limit]

    def list_transitions(self, key: str) -> list[Transition]:
        d = self._req("GET", f"{self.api}/issue/{quote(key, safe='')}/transitions")
        return [Transition(str(t.get("id", "")), str(t.get("name", "")), _name(t.get("to")))
                for t in d.get("transitions") or []]

    def transition(self, key: str, transition_id: str) -> None:
        self._req("POST", f"{self.api}/issue/{quote(key, safe='')}/transitions", body={"transition": {"id": str(transition_id)}})

    def add_comment(self, key: str, text: str) -> str:
        d = self._req("POST", f"{self.api}/issue/{quote(key, safe='')}/comment", body={"body": self._body(text)})
        return str(d.get("id", ""))

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        self._req("PUT", f"{self.api}/issue/{quote(key, safe='')}/comment/{quote(str(comment_id), safe='')}",
                  body={"body": self._body(text)})

    def add_labels(self, key: str, labels: list[str]) -> None:
        self._req("PUT", f"{self.api}/issue/{quote(key, safe='')}", body={"update": {"labels": [{"add": l} for l in labels]}})

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task",
                     labels: list[str] | None = None) -> str:
        fields = {"project": {"key": project}, "summary": summary[:250], "description": self._body(description),
                  "issuetype": {"name": issue_type}}
        if labels:
            fields["labels"] = labels
        return str(self._req("POST", f"{self.api}/issue", body={"fields": fields}).get("key", ""))

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        self._req("POST", f"{self.api}/issueLink", body={"type": {"name": link_type}, "inwardIssue": {"key": key},
                                                          "outwardIssue": {"key": other}})
