"""Linear (API GraphQL, https://api.linear.app/graphql).

Scritto dalla documentazione pubblica e provato SOLO su uno stand-in: non e' mai stato eseguito contro Linear. Le query sono controllate come
GraphQL valido da un test, ma i nomi dei campi vanno confermati alla prima connessione vera.
- le chiavi sono quelle di Linear (`ENG-123`), cosi' la regola predefinita delle chiavi le riconosce senza configurazione;
- autenticazione: la chiave personale va nell'intestazione `Authorization` cosi' com'e' (senza «Bearer»); un token OAuth con `auth: bearer`;
- lo stato e' quello del flusso di lavoro del team: le transizioni sono tutti gli altri stati del team (per nome), come i flussi di Jira;
- niente campo dei criteri di accettazione: sezione «Acceptance criteria» della descrizione o modello.
"""
from __future__ import annotations

import os
import re
import time

import requests

from .base import Comment, Issue, TicketError, TicketProvider, Transition

Q_VIEWER = "query Viewer { viewer { name email } }"
_ISSUE_FIELDS = """id identifier title description url updatedAt priorityLabel
  state { id name type } team { id key } assignee { name } creator { name } labels { nodes { name } }
  children { nodes { identifier title state { name } } }
  comments(first: 50) { nodes { id body createdAt user { name } } }"""
Q_ISSUE = "query IssueByKey($id: String!) { issue(id: $id) { " + _ISSUE_FIELDS + " } }"
Q_SEARCH = "query Search($term: String!, $first: Int!) { searchIssues(term: $term, first: $first) { nodes { " + _ISSUE_FIELDS + " } } }"
Q_STATES = "query States($team: String!) { team(id: $team) { states { nodes { id name type } } } }"
Q_LABELS = "query Labels($names: [String!]) { issueLabels(filter: { name: { in: $names } }) { nodes { id name } } }"
Q_TEAM = "query Team($key: String!) { teams(filter: { key: { eq: $key } }) { nodes { id key } } }"
M_COMMENT = "mutation AddComment($issue: String!, $body: String!) { commentCreate(input: { issueId: $issue, body: $body }) { success comment { id } } }"
M_COMMENT_UPDATE = "mutation EditComment($id: String!, $body: String!) { commentUpdate(id: $id, input: { body: $body }) { success } }"
M_STATE = "mutation SetState($id: String!, $state: String!) { issueUpdate(id: $id, input: { stateId: $state }) { success } }"
M_ADD_LABEL = "mutation AddLabel($id: String!, $label: String!) { issueAddLabel(id: $id, labelId: $label) { success } }"
M_CREATE = "mutation Create($team: String!, $title: String!, $desc: String!, $labels: [String!]) { issueCreate(input: { teamId: $team, title: $title, description: $desc, labelIds: $labels }) { success issue { identifier } } }"
M_RELATE = "mutation Relate($issue: String!, $other: String!) { issueRelationCreate(input: { issueId: $issue, relatedIssueId: $other, type: related }) { success } }"
ALL_QUERIES = [Q_VIEWER, Q_ISSUE, Q_SEARCH, Q_STATES, Q_LABELS, Q_TEAM, M_COMMENT, M_COMMENT_UPDATE, M_STATE, M_ADD_LABEL, M_CREATE, M_RELATE]


class LinearProvider(TicketProvider):
    name = "linear"

    def __init__(self, conn: dict, session=None, sleep=time.sleep):
        self.conn = conn
        self.url = str(conn.get("base_url") or "https://api.linear.app/graphql")
        if not self.url.startswith(("http://", "https://")):
            raise TicketError("base_url senza http(s)://")
        self.team = str(conn.get("team", "")).strip().upper()          # chiave del team (ENG) per creare ticket
        self.timeout = float(conn.get("timeout_s", 30))
        self.session = session or requests.Session()
        self.session.verify = bool(conn.get("verify_tls", True))
        self._sleep = sleep
        secret = self._secret()
        self._headers = {"Content-Type": "application/json", "Authorization": f"Bearer {secret}" if conn.get("auth") == "bearer" else secret}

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

    def _gql(self, query: str, variables: dict | None = None) -> dict:
        waited = 0.0
        for attempt in range(4):
            try:
                r = self.session.post(self.url, headers=self._headers, json={"query": query, "variables": variables or {}}, timeout=self.timeout)
            except requests.RequestException as e:
                raise TicketError(f"Linear non raggiungibile ({type(e).__name__})") from e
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
        try:
            body = r.json()
        except ValueError:
            body = {}
        errors = body.get("errors") or []
        if r.status_code in (401, 403) or any("authenticat" in str(e).lower() for e in errors):
            raise TicketError("Linear: autenticazione rifiutata (chiave errata o scaduta)", r.status_code or 401)
        if r.status_code >= 400 or errors:
            msg = "; ".join(str(e.get("message", e))[:150] for e in errors)[:300] or f"errore HTTP {r.status_code}"
            missing = r.status_code == 404 or any("not found" in msg.lower() or "entity not found" in msg.lower() for _ in [0])
            raise TicketError(f"Linear: {msg}", 404 if missing else (r.status_code if r.status_code >= 400 else 400))
        return body.get("data") or {}

    # --- interfaccia ------------------------------------------------------------
    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "update_comment", "transition", "labels", "create", "link"}

    def test_connection(self) -> str:
        return str(self._gql(Q_VIEWER).get("viewer", {}).get("name") or "utente sconosciuto")

    @staticmethod
    def _name(o) -> str:
        return str(o.get("name", "")) if isinstance(o, dict) else ""

    def _issue(self, d: dict) -> Issue:
        return Issue(
            key=str(d.get("identifier", "")), summary=str(d.get("title") or ""), description=str(d.get("description") or ""),
            status=self._name(d.get("state")), issue_type=str((d.get("state") or {}).get("type", "")), assignee=self._name(d.get("assignee")),
            reporter=self._name(d.get("creator")), labels=[str(l.get("name", "")) for l in (d.get("labels") or {}).get("nodes", [])],
            subtasks=[{"key": c.get("identifier", ""), "summary": c.get("title", ""), "status": self._name(c.get("state"))} for c in (d.get("children") or {}).get("nodes", [])],
            comments=[Comment(id=str(c.get("id", "")), author=self._name(c.get("user")), created=str(c.get("createdAt", "")), body=str(c.get("body") or ""))
                      for c in (d.get("comments") or {}).get("nodes", [])],
            updated=str(d.get("updatedAt") or ""), url=str(d.get("url") or ""))

    def _raw(self, key: str) -> dict:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*-\d+", str(key).strip()):
            raise TicketError(f"chiave «{key}» non valida per Linear (forma ENG-123)", 404)
        d = self._gql(Q_ISSUE, {"id": str(key).strip().upper()}).get("issue")
        if not d:
            raise TicketError(f"Linear: {key} non trovato (chiave o permessi)", 404)
        return d

    def get_issue(self, key: str) -> Issue:
        return self._issue(self._raw(key))

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        nodes = (self._gql(Q_SEARCH, {"term": query, "first": min(max(limit, 1), 100)}).get("searchIssues") or {}).get("nodes", [])
        return [self._issue(n) for n in nodes][:limit]

    def list_transitions(self, key: str) -> list[Transition]:
        d = self._raw(key)
        states = (self._gql(Q_STATES, {"team": d["team"]["id"]}).get("team") or {}).get("states", {}).get("nodes", [])
        return [Transition(s["id"], s["name"], s["name"]) for s in states if s["id"] != (d.get("state") or {}).get("id")]

    def transition(self, key: str, transition_id: str) -> None:
        d = self._raw(key)
        self._gql(M_STATE, {"id": d["id"], "state": transition_id})

    def add_comment(self, key: str, text: str) -> str:
        d = self._raw(key)
        r = self._gql(M_COMMENT, {"issue": d["id"], "body": text}).get("commentCreate") or {}
        if not r.get("success"):
            raise TicketError("Linear: commento rifiutato")
        return str((r.get("comment") or {}).get("id", ""))

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        r = self._gql(M_COMMENT_UPDATE, {"id": comment_id, "body": text}).get("commentUpdate") or {}
        if not r.get("success"):
            raise TicketError("Linear: commento non trovato o non modificabile", 404)

    def _label_ids(self, names: list[str]) -> list[str]:
        found = {n["name"]: n["id"] for n in (self._gql(Q_LABELS, {"names": names}).get("issueLabels") or {}).get("nodes", [])}
        missing = [n for n in names if n not in found]
        if missing:
            raise TicketError(f"Linear: etichette inesistenti nel workspace: {', '.join(missing)} (si creano in Linear, non da aigit)")
        return [found[n] for n in names]

    def add_labels(self, key: str, labels: list[str]) -> None:
        d = self._raw(key)
        for lid in self._label_ids(list(labels)):
            self._gql(M_ADD_LABEL, {"id": d["id"], "label": lid})

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task", labels: list[str] | None = None) -> str:
        key = (project or self.team).upper()
        if not key:
            raise TicketError("Linear: manca la chiave del team (collegamento `team` o tickets.create_for_deferred.project)")
        teams = (self._gql(Q_TEAM, {"key": key}).get("teams") or {}).get("nodes", [])
        if not teams:
            raise TicketError(f"Linear: team «{key}» non trovato")
        r = self._gql(M_CREATE, {"team": teams[0]["id"], "title": summary[:250], "desc": description,
                                 "labels": self._label_ids(list(labels)) if labels else None}).get("issueCreate") or {}
        if not r.get("success"):
            raise TicketError("Linear: creazione rifiutata")
        return str((r.get("issue") or {}).get("identifier", ""))

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        a, b = self._raw(key), self._raw(other)
        self._gql(M_RELATE, {"issue": a["id"], "other": b["id"]})
