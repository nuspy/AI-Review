"""YouTrack (Cloud e Server), API REST `/api`.

Le differenze da Jira, tutte assorbite qui:
- le chiavi sono quelle native (`PROJ-12`), come in Jira; l'autenticazione e' un permanent token in `Authorization: Bearer`;
- lo stato, il tipo e l'assegnatario sono «campi personalizzati» del progetto (State, Type, Assignee): si leggono per nome;
- le transizioni non sono un elenco di passaggi ma i valori dello stato del progetto; si applicano con un comando
  (`State In Progress`) e se il flusso del progetto non le consente e' il server a rifiutarle;
- le etichette sono i tag (comando `tag nome`); i collegamenti sono comandi (`relates to PROJ-3`);
- i commenti si aggiornano con POST sullo stesso indirizzo; non c'e' un campo dei criteri: vale la sezione della descrizione o il modello.

Scritto dalla documentazione ufficiale e provato su un server finto: non e' ancora stato provato contro un YouTrack vero.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import quote

import requests

from .base import Comment, Issue, TicketError, TicketProvider, Transition

FIELDS = ("idReadable,summary,description,updated,resolved,reporter(login,fullName),project(shortName),tags(name),"
          "customFields(name,value(name,login,fullName,isResolved)),comments(id,text,created,author(login,fullName)),"
          "links(direction,linkType(name,sourceToTarget,targetToSource),issues(idReadable,summary))")


def _who(o) -> str:
    return str(o.get("login") or o.get("fullName") or "") if isinstance(o, dict) else ""


class YoutrackProvider(TicketProvider):
    name = "youtrack"

    def __init__(self, conn: dict, session=None, sleep=time.sleep):
        self.conn = conn
        self.base = str(conn.get("base_url") or "").rstrip("/")
        if not self.base.startswith(("http://", "https://")):
            raise TicketError("base_url obbligatorio, con http(s):// (es. https://azienda.youtrack.cloud)")
        self.project = str(conn.get("project", "")).strip()            # sigla del progetto, es. PROJ (serve solo per creare)
        self.timeout = float(conn.get("timeout_s", 30))
        self.session = session or requests.Session()
        self.session.verify = bool(conn.get("verify_tls", True))
        self._sleep = sleep
        self._headers = {"Accept": "application/json", "Authorization": f"Bearer {self._secret()}"}

    def _secret(self) -> str:
        c = self.conn
        if c.get("token_env"):
            v = os.environ.get(str(c["token_env"]), "")
            if not v:
                raise TicketError(f"la variabile d'ambiente {c['token_env']} e' vuota o assente")
            return v
        s = str(c.get("token") or "")
        if not s:
            raise TicketError("nessun token configurato per questa connessione")
        return s

    def _req(self, method: str, path: str, *, params=None, body=None):
        url = self.base + path
        waited = 0.0
        for attempt in range(4):
            try:
                r = self.session.request(method, url, headers=self._headers, params=params, json=body, timeout=self.timeout)
            except requests.RequestException as e:
                raise TicketError(f"YouTrack non raggiungibile ({type(e).__name__})") from e
            if r.status_code in (429, 503) and attempt < 3:
                try:
                    wait = float(r.headers.get("Retry-After", 2 ** attempt))
                except ValueError:
                    wait = 2.0
                wait = min(wait, 20.0)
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
            raise TicketError("YouTrack ha risposto senza JSON: indirizzo o token sbagliati") from e

    @staticmethod
    def _explain(r) -> str:
        try:
            j = r.json()
            detail = str(j.get("error_description") or j.get("error") or "")[:300]
        except (ValueError, AttributeError):
            detail = ""
        base = {401: "autenticazione rifiutata (token errato o scaduto)", 403: "permesso negato", 404: "non trovato (ticket o permessi del token)",
                400: "dati rifiutati"}.get(r.status_code, f"errore HTTP {r.status_code}")
        return f"YouTrack: {base}" + (f" - {detail}" if detail else "")

    @staticmethod
    def _check(key: str) -> str:
        k = str(key).strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*-\d+", k):
            raise TicketError(f"chiave «{key}» non valida per YouTrack (forma PROJ-12)", 404)
        return k

    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "update_comment", "transition", "labels", "create", "link"}

    def test_connection(self) -> str:
        me = self._req("GET", "/api/users/me", params={"fields": "login,fullName"})
        return _who(me) or "utente sconosciuto"

    def _issue(self, d: dict) -> Issue:
        cf = {str(f.get("name")): f.get("value") for f in d.get("customFields") or []}
        state = cf.get("State")
        key = str(d.get("idReadable") or "")
        links = []
        for l in d.get("links") or []:
            lt = l.get("linkType") or {}
            name = lt.get("targetToSource" if l.get("direction") == "INWARD" else "sourceToTarget") or lt.get("name") or "Relates"
            links += [{"type": str(name), "key": str(i.get("idReadable", "")), "summary": str(i.get("summary", ""))} for i in l.get("issues") or []]
        return Issue(
            key=key, summary=str(d.get("summary") or ""), description=str(d.get("description") or ""),
            status=str(state.get("name", "")) if isinstance(state, dict) else "", issue_type=str((cf.get("Type") or {}).get("name", "")) if isinstance(cf.get("Type"), dict) else "",
            assignee=_who(cf.get("Assignee")), reporter=_who(d.get("reporter")), labels=[str(t.get("name", "")) for t in d.get("tags") or []],
            links=links, comments=[Comment(id=str(c.get("id", "")), author=_who(c.get("author")), created=str(c.get("created", "")), body=str(c.get("text") or ""))
                                   for c in d.get("comments") or []],
            updated=str(d.get("updated") or ""), url=f"{self.base}/issue/{key}")

    def get_issue(self, key: str) -> Issue:
        return self._issue(self._req("GET", f"/api/issues/{quote(self._check(key))}", params={"fields": FIELDS}))

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        got = self._req("GET", "/api/issues", params={"query": query, "fields": FIELDS, "$top": min(max(limit, 1), 100)})
        return [self._issue(d) for d in (got if isinstance(got, list) else [])][:limit]

    def _states(self, key: str) -> list[dict]:
        proj = self._check(key).rsplit("-", 1)[0]
        got = self._req("GET", f"/api/admin/projects/{quote(proj)}/customFields", params={"fields": "field(name),bundle(values(name,isResolved))", "$top": 100})
        for f in got if isinstance(got, list) else []:
            if (f.get("field") or {}).get("name") == "State":
                return list((f.get("bundle") or {}).get("values") or [])
        return []

    def list_transitions(self, key: str) -> list[Transition]:
        cur = self.get_issue(key).status
        return [Transition(str(s["name"]), f"-> {s['name']}", str(s["name"])) for s in self._states(key) if s.get("name") != cur]

    def _command(self, key: str, query: str) -> None:
        self._req("POST", "/api/commands", body={"query": query, "issues": [{"idReadable": self._check(key)}]})

    @staticmethod
    def _word(s: str) -> str:
        return "{" + s + "}" if re.search(r"\s", s) else s

    def transition(self, key: str, transition_id: str) -> None:
        self._command(key, f"State {self._word(transition_id)}")

    def add_comment(self, key: str, text: str) -> str:
        d = self._req("POST", f"/api/issues/{quote(self._check(key))}/comments", params={"fields": "id"}, body={"text": text})
        return str(d.get("id", ""))

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        self._req("POST", f"/api/issues/{quote(self._check(key))}/comments/{quote(str(comment_id))}", params={"fields": "id"}, body={"text": text})

    def add_labels(self, key: str, labels: list[str]) -> None:
        for l in labels:
            self._command(key, f"tag {self._word(l)}")

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task", labels: list[str] | None = None) -> str:
        short = (project or self.project).strip()
        if not short:
            raise TicketError("YouTrack: serve la sigla del progetto (project) per creare un ticket")
        projects = self._req("GET", "/api/admin/projects", params={"fields": "id,shortName,name", "query": short, "$top": 50})
        pid = next((p["id"] for p in projects if short.lower() in (str(p.get("shortName", "")).lower(), str(p.get("name", "")).lower())), None) if isinstance(projects, list) else None
        if pid is None:
            raise TicketError(f"YouTrack: progetto «{short}» non trovato", 404)
        d = self._req("POST", "/api/issues", params={"fields": "idReadable"}, body={"summary": summary[:250], "description": description, "project": {"id": pid}})
        key = str(d.get("idReadable", ""))
        for l in labels or []:
            try:
                self._command(key, f"tag {self._word(l)}")
            except TicketError:
                pass                                                   # un tag rifiutato non annulla il ticket gia' creato
        return key

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        self._command(key, f"relates to {self._check(other)}")
