"""GitLab Issues (gitlab.com e GitLab self-managed, API v4).

Come per GitHub, le differenze stanno tutte qui:
- chiavi di aigit `GL-123` (prefisso configurabile) = il numero interno `iid` dell'issue nel progetto del collegamento;
- il progetto si indica col percorso (`gruppo/sottogruppo/nome`) o con l'id numerico; l'autenticazione e' l'intestazione `PRIVATE-TOKEN`;
- niente campo dei criteri di accettazione: valgono la sezione «Acceptance criteria» della descrizione o il modello;
- lo stato e' aperto/chiuso: le transizioni sono `close` (-> Closed) e `reopen` (-> Open);
- i commenti sono «note»; quelle di sistema (cambi di etichetta, assegnazioni) si ignorano;
- i collegamenti tra issue esistono davvero (`/links`): `link_issues` li crea, e se il server li rifiuta lascia un commento.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import quote

import requests

from .base import Comment, Issue, TicketError, TicketProvider, Transition


def _user(obj) -> str:
    return str(obj.get("username", "")) if isinstance(obj, dict) else ""


class GitlabProvider(TicketProvider):
    name = "gitlab"

    def __init__(self, conn: dict, session=None, sleep=time.sleep):
        self.conn = conn
        self.base = str(conn.get("base_url") or "https://gitlab.com/api/v4").rstrip("/")
        if not self.base.startswith(("http://", "https://")):
            raise TicketError("base_url senza http(s)://")
        proj = str(conn.get("project", "")).strip().strip("/")
        if not (re.fullmatch(r"\d+", proj) or re.fullmatch(r"[\w.-]+(/[\w.-]+)+", proj)):
            raise TicketError("«project» deve essere il percorso (gruppo/nome) o l'id numerico del progetto")
        self.project = proj
        self._pid = quote(proj, safe="")
        self.prefix = str(conn.get("key_prefix") or "GL").upper()
        self.timeout = float(conn.get("timeout_s", 30))
        self.session = session or requests.Session()
        self.session.verify = bool(conn.get("verify_tls", True))
        self._sleep = sleep
        self._headers = {"Accept": "application/json", "PRIVATE-TOKEN": self._secret()}
        self._numeric_id: int | None = int(proj) if proj.isdigit() else None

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

    def _iid(self, key: str) -> int:
        m = re.fullmatch(rf"(?:{re.escape(self.prefix)}-|#)?(\d+)", str(key).strip(), re.I)
        if not m:
            raise TicketError(f"chiave «{key}» non valida per GitLab (forma {self.prefix}-123)", 404)
        return int(m.group(1))

    def _key(self, iid: int) -> str:
        return f"{self.prefix}-{iid}"

    # --- HTTP -------------------------------------------------------------------
    def _req(self, method: str, path: str, *, params=None, body=None):
        url = self.base + path
        waited = 0.0
        for attempt in range(4):
            try:
                r = self.session.request(method, url, headers=self._headers, params=params, json=body, timeout=self.timeout)
            except requests.RequestException as e:
                raise TicketError(f"GitLab non raggiungibile ({type(e).__name__})") from e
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
            raise TicketError(f"risposta di GitLab non valida (HTTP {r.status_code})") from e

    @staticmethod
    def _explain(r) -> str:
        try:
            d = r.json()
            detail = str(d.get("message") or d.get("error") or "")[:300]
        except (ValueError, AttributeError):
            detail = ""
        base = {401: "autenticazione rifiutata (token errato o scaduto)", 403: "permesso negato", 404: "non trovato (progetto, numero o permessi del token)",
                409: "conflitto", 422: "dati rifiutati", 429: "troppe richieste: limite di GitLab raggiunto"}.get(r.status_code, f"errore HTTP {r.status_code}")
        return f"GitLab: {base}" + (f" - {detail}" if detail else "")

    # --- interfaccia ------------------------------------------------------------
    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "update_comment", "transition", "labels", "create", "link"}

    def _proj(self) -> dict:
        d = self._req("GET", f"/projects/{self._pid}")
        self._numeric_id = int(d.get("id", 0)) or self._numeric_id
        return d

    def test_connection(self) -> str:
        me = self._req("GET", "/user")
        proj = self._proj()
        return f"{_user(me) or 'utente sconosciuto'} su {proj.get('path_with_namespace', self.project)}"

    def _issue(self, d: dict, notes: list[dict] | None = None) -> Issue:
        return Issue(
            key=self._key(int(d["iid"])), summary=str(d.get("title") or ""), description=str(d.get("description") or ""),
            status="Closed" if d.get("state") == "closed" else "Open", issue_type=str(d.get("issue_type") or "issue").title(),
            assignee=_user(d.get("assignee")), reporter=_user(d.get("author")),
            labels=[str(l) for l in d.get("labels") or []],
            comments=[Comment(id=str(n.get("id", "")), author=_user(n.get("author")), created=str(n.get("created_at", "")), body=str(n.get("body") or ""))
                      for n in (notes or []) if not n.get("system")],
            updated=str(d.get("updated_at") or ""), url=str(d.get("web_url") or ""))

    def get_issue(self, key: str) -> Issue:
        iid = self._iid(key)
        d = self._req("GET", f"/projects/{self._pid}/issues/{iid}")
        notes = self._req("GET", f"/projects/{self._pid}/issues/{iid}/notes", params={"per_page": 100, "sort": "asc"}) if d.get("user_notes_count") else []
        return self._issue(d, notes if isinstance(notes, list) else [])

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        d = self._req("GET", f"/projects/{self._pid}/issues", params={"search": query, "per_page": min(max(limit, 1), 100), "order_by": "updated_at"})
        return [self._issue(i) for i in (d if isinstance(d, list) else [])][:limit]

    def list_transitions(self, key: str) -> list[Transition]:
        d = self._req("GET", f"/projects/{self._pid}/issues/{self._iid(key)}")
        return [Transition("reopen", "Reopen", "Open")] if d.get("state") == "closed" else [Transition("close", "Close", "Closed")]

    def transition(self, key: str, transition_id: str) -> None:
        event = {"close": "close", "reopen": "reopen"}.get(transition_id)
        if event is None:
            raise TicketError(f"transizione «{transition_id}» sconosciuta (close | reopen)")
        self._req("PUT", f"/projects/{self._pid}/issues/{self._iid(key)}", body={"state_event": event})

    def add_comment(self, key: str, text: str) -> str:
        d = self._req("POST", f"/projects/{self._pid}/issues/{self._iid(key)}/notes", body={"body": text})
        return str(d.get("id", ""))

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        self._req("PUT", f"/projects/{self._pid}/issues/{self._iid(key)}/notes/{int(comment_id)}", body={"body": text})

    def add_labels(self, key: str, labels: list[str]) -> None:
        self._req("PUT", f"/projects/{self._pid}/issues/{self._iid(key)}", body={"add_labels": ",".join(labels)})

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task", labels: list[str] | None = None) -> str:
        if project and project not in (self.project, str(self._numeric_id or "")) and not re.fullmatch(r"[A-Z][A-Z0-9]*", project):
            raise TicketError(f"GitLab: si crea solo nel progetto del collegamento ({self.project}), non in {project}")
        body = {"title": summary[:250], "description": description}
        if labels:
            body["labels"] = ",".join(labels)
        d = self._req("POST", f"/projects/{self._pid}/issues", body=body)
        return self._key(int(d["iid"]))

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        try:
            pid = self._numeric_id or int(self._proj()["id"])
            self._req("POST", f"/projects/{self._pid}/issues/{self._iid(key)}/links",
                      body={"target_project_id": pid, "target_issue_iid": self._iid(other)})
        except TicketError:
            self.add_comment(key, f"Collegato a {other}")
