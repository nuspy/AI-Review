"""GitHub Issues (github.com e GitHub Enterprise Server): il secondo sistema di ticket, per verificare che l'interfaccia regga.

Differenze da Jira, tutte assorbite qui:
- le chiavi di aigit sono `GH-123` (prefisso configurabile con `key_prefix`): «#123» non si puo' usare in un URL della GUI;
- non ci sono criteri di accettazione in un campo: restano la sezione «Acceptance criteria» / «Criteri» della descrizione e l'estrazione col modello;
- lo «stato» e' solo aperto/chiuso: le transizioni sono `Close` (-> Closed) e `Reopen` (-> Open); chi vuole altro usa le etichette;
- la ricerca usa la sintassi di ricerca di GitHub, non JQL (`is:open label:bug`); il repository e' sempre quello del collegamento;
- una pull request non e' un ticket: GitHub la serve dallo stesso indirizzo e qui viene rifiutata con un messaggio chiaro;
- non esistono collegamenti tra issue: `link_issues` lascia un commento «Collegato a GH-n».
"""
from __future__ import annotations

import os
import re
import time

import requests

from .base import Comment, Issue, TicketError, TicketProvider, Transition


def _login(obj) -> str:
    return str(obj.get("login", "")) if isinstance(obj, dict) else ""


class GithubProvider(TicketProvider):
    name = "github"

    def __init__(self, conn: dict, session=None, sleep=time.sleep):
        self.conn = conn
        self.base = str(conn.get("base_url") or "https://api.github.com").rstrip("/")
        if not self.base.startswith(("http://", "https://")):
            raise TicketError("base_url senza http(s)://")
        self.repo = str(conn.get("repo", "")).strip().strip("/")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", self.repo):
            raise TicketError("«repo» deve essere nella forma proprietario/nome (es. nuspy/AI-Review)")
        self.prefix = str(conn.get("key_prefix") or "GH").upper()
        self.timeout = float(conn.get("timeout_s", 30))
        self.session = session or requests.Session()
        self.session.verify = bool(conn.get("verify_tls", True))
        self._sleep = sleep
        self._headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "Authorization": f"Bearer {self._secret()}"}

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

    # --- chiavi ----------------------------------------------------------------
    def _num(self, key: str) -> int:
        m = re.fullmatch(rf"(?:{re.escape(self.prefix)}-|#)?(\d+)", str(key).strip(), re.I)
        if not m:
            raise TicketError(f"chiave «{key}» non valida per GitHub (forma {self.prefix}-123)", 404)
        return int(m.group(1))

    def _key(self, n: int) -> str:
        return f"{self.prefix}-{n}"

    # --- HTTP -------------------------------------------------------------------
    def _req(self, method: str, path: str, *, params=None, body=None):
        url = self.base + path
        waited = 0.0
        for attempt in range(4):
            try:
                r = self.session.request(method, url, headers=self._headers, params=params, json=body, timeout=self.timeout)
            except requests.RequestException as e:
                raise TicketError(f"GitHub non raggiungibile ({type(e).__name__})") from e
            limited = r.status_code == 429 or (r.status_code == 403 and (r.headers.get("Retry-After") or r.headers.get("X-RateLimit-Remaining") == "0"))
            if (limited or r.status_code == 503) and attempt < 3:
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
            raise TicketError(f"risposta di GitHub non valida (HTTP {r.status_code})") from e

    @staticmethod
    def _explain(r) -> str:
        try:
            detail = str(r.json().get("message", ""))[:300]
        except (ValueError, AttributeError):
            detail = ""
        base = {401: "autenticazione rifiutata (token errato o scaduto)", 403: "permesso negato o limite di richieste raggiunto",
                404: "non trovato (repository, numero o permessi del token)", 410: "issue disabilitate o cancellate",
                422: "dati rifiutati"}.get(r.status_code, f"errore HTTP {r.status_code}")
        return f"GitHub: {base}" + (f" - {detail}" if detail else "")

    # --- interfaccia ------------------------------------------------------------
    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "update_comment", "transition", "labels", "create", "link"}

    def test_connection(self) -> str:
        me = self._req("GET", "/user")
        self._req("GET", f"/repos/{self.repo}")                       # il repository esiste ed e' visibile al token
        return f"{_login(me) or 'utente sconosciuto'} su {self.repo}"

    def _issue(self, d: dict, comments: list[dict] | None = None) -> Issue:
        n = int(d["number"])
        return Issue(
            key=self._key(n), summary=str(d.get("title") or ""), description=str(d.get("body") or ""),
            status="Closed" if d.get("state") == "closed" else "Open", issue_type=str((d.get("type") or {}).get("name", "")) if isinstance(d.get("type"), dict) else "Issue",
            assignee=_login(d.get("assignee")), reporter=_login(d.get("user")),
            labels=[str(l.get("name", "")) if isinstance(l, dict) else str(l) for l in d.get("labels") or []],
            comments=[Comment(id=str(c.get("id", "")), author=_login(c.get("user")), created=str(c.get("created_at", "")), body=str(c.get("body") or ""))
                      for c in (comments or [])],
            updated=str(d.get("updated_at") or ""), url=str(d.get("html_url") or ""))

    def get_issue(self, key: str) -> Issue:
        n = self._num(key)
        d = self._req("GET", f"/repos/{self.repo}/issues/{n}")
        if d.get("pull_request"):
            raise TicketError(f"{self._key(n)} e' una pull request, non una issue", 404)
        comments = self._req("GET", f"/repos/{self.repo}/issues/{n}/comments", params={"per_page": 100}) if d.get("comments") else []
        return self._issue(d, comments if isinstance(comments, list) else [])

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        d = self._req("GET", "/search/issues", params={"q": f"repo:{self.repo} is:issue {query}".strip(), "per_page": min(max(limit, 1), 100)})
        return [self._issue(i) for i in (d.get("items") or [])][:limit]

    def list_transitions(self, key: str) -> list[Transition]:
        d = self._req("GET", f"/repos/{self.repo}/issues/{self._num(key)}")
        return [Transition("reopen", "Reopen", "Open")] if d.get("state") == "closed" else [Transition("close", "Close", "Closed")]

    def transition(self, key: str, transition_id: str) -> None:
        body = {"state": "closed", "state_reason": "completed"} if transition_id == "close" else {"state": "open"} if transition_id == "reopen" else None
        if body is None:
            raise TicketError(f"transizione «{transition_id}» sconosciuta (close | reopen)")
        self._req("PATCH", f"/repos/{self.repo}/issues/{self._num(key)}", body=body)

    def add_comment(self, key: str, text: str) -> str:
        d = self._req("POST", f"/repos/{self.repo}/issues/{self._num(key)}/comments", body={"body": text})
        return str(d.get("id", ""))

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        self._req("PATCH", f"/repos/{self.repo}/issues/comments/{int(comment_id)}", body={"body": text})

    def add_labels(self, key: str, labels: list[str]) -> None:
        self._req("POST", f"/repos/{self.repo}/issues/{self._num(key)}/labels", body={"labels": list(labels)})

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task", labels: list[str] | None = None) -> str:
        repo = project if re.fullmatch(r"[\w.-]+/[\w.-]+", project or "") else self.repo
        if repo != self.repo:
            raise TicketError(f"GitHub: si crea solo nel repository del collegamento ({self.repo}), non in {repo}")
        body = {"title": summary[:250], "body": description}
        if labels:
            body["labels"] = list(labels)
        d = self._req("POST", f"/repos/{self.repo}/issues", body=body)
        return self._key(int(d["number"]))

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        self.add_comment(key, f"Collegato a {other}")
