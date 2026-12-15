"""Azure DevOps Boards (dev.azure.com e Azure DevOps Server), API REST 7.1.

Le differenze da Jira, tutte assorbite qui:
- i work item hanno solo un numero: le chiavi di aigit sono `AZ-123` (prefisso configurabile con `key_prefix`), nel progetto del collegamento;
- l'autenticazione e' un Personal Access Token in Basic con nome utente vuoto;
- descrizione e commenti sono HTML: in lettura si riducono a testo, in scrittura il testo viene reso HTML (con a capo);
- i criteri di accettazione sono un campo (`Microsoft.VSTS.Common.AcceptanceCriteria`, cambiabile con `criteria_field`);
- non esiste un elenco di transizioni: i «passaggi» possibili sono gli stati del tipo di work item, e se il processo del progetto
  non permette il salto e' il server a rifiutarlo (l'errore arriva com'e');
- le etichette sono il campo `System.Tags` («a; b»); la ricerca e' WIQL (se il testo non comincia con SELECT diventa una ricerca nel titolo);
- i collegamenti sono relazioni vere (`System.LinkTypes.Related`).

Scritto dalla documentazione ufficiale e provato su un server finto: non e' ancora stato provato contro un'organizzazione Azure DevOps vera.
"""
from __future__ import annotations

import base64
import html
import os
import re
import time
from urllib.parse import quote

import requests

from .base import Comment, Issue, TicketError, TicketProvider, Transition

API = "7.1"
COMMENTS_API = "7.1-preview.4"
F_AC = "Microsoft.VSTS.Common.AcceptanceCriteria"


def html_to_text(s: str) -> str:
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", s or "")
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(s)).strip()


def text_to_html(s: str) -> str:
    return "<br>".join(html.escape(line) for line in str(s).split("\n"))


def _name(obj) -> str:
    if isinstance(obj, dict):
        return str(obj.get("displayName") or obj.get("uniqueName") or "")
    return str(obj or "")


class AzureProvider(TicketProvider):
    name = "azure"

    def __init__(self, conn: dict, session=None, sleep=time.sleep):
        self.conn = conn
        base = str(conn.get("base_url") or "").rstrip("/")
        org = str(conn.get("organization") or "").strip()
        if not base and org:
            base = f"https://dev.azure.com/{quote(org, safe='')}"
        if not base.startswith(("http://", "https://")):
            raise TicketError("serve «organization» (es. miaorg) oppure base_url con http(s):// (Azure DevOps Server: https://server/tfs/Collezione)")
        self.base = base
        self.project = str(conn.get("project", "")).strip()
        if not self.project:
            raise TicketError("«project» obbligatorio (nome del progetto Azure DevOps)")
        self._p = quote(self.project, safe="")
        self.prefix = str(conn.get("key_prefix") or "AZ").upper()
        self.ac_field = str(conn.get("criteria_field") or F_AC)
        self.timeout = float(conn.get("timeout_s", 30))
        self.session = session or requests.Session()
        self.session.verify = bool(conn.get("verify_tls", True))
        self._sleep = sleep
        raw = base64.b64encode(f":{self._secret()}".encode("utf-8")).decode("ascii")
        self._headers = {"Accept": "application/json", "Authorization": f"Basic {raw}"}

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

    def _num(self, key: str) -> int:
        m = re.fullmatch(rf"(?:{re.escape(self.prefix)}-|#)?(\d+)", str(key).strip(), re.I)
        if not m:
            raise TicketError(f"chiave «{key}» non valida per Azure DevOps (forma {self.prefix}-123)", 404)
        return int(m.group(1))

    def _key(self, n: int) -> str:
        return f"{self.prefix}-{n}"

    def _req(self, method: str, path: str, *, params=None, body=None, patch=False):
        url = self.base + path
        params = {**(params or {})}
        params.setdefault("api-version", API)
        headers = dict(self._headers)
        if body is not None:
            headers["Content-Type"] = "application/json-patch+json" if patch else "application/json"
        waited = 0.0
        for attempt in range(4):
            try:
                r = self.session.request(method, url, headers=headers, params=params, json=body, timeout=self.timeout)
            except requests.RequestException as e:
                raise TicketError(f"Azure DevOps non raggiungibile ({type(e).__name__})") from e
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
            raise TicketError("Azure DevOps ha risposto senza JSON: token scaduto o indirizzo sbagliato (la pagina di accesso non e' un'API)") from e

    @staticmethod
    def _explain(r) -> str:
        try:
            detail = str(r.json().get("message", ""))[:300]
        except (ValueError, AttributeError):
            detail = ""
        base = {401: "autenticazione rifiutata (token errato o scaduto)", 403: "permesso negato", 404: "non trovato (progetto, numero o permessi del token)",
                400: "dati rifiutati", 409: "conflitto di versione", 412: "il work item e' cambiato nel frattempo"}.get(r.status_code, f"errore HTTP {r.status_code}")
        return f"Azure DevOps: {base}" + (f" - {detail}" if detail else "")

    # --- interfaccia ------------------------------------------------------------
    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "update_comment", "transition", "labels", "create", "link"}

    def test_connection(self) -> str:
        me = self._req("GET", "/_apis/connectionData", params={"api-version": f"{API}-preview"})
        self._req("GET", f"/_apis/projects/{self._p}")                   # il progetto esiste ed e' visibile al token
        who = _name((me.get("authenticatedUser") or {}).get("providerDisplayName")) or "utente sconosciuto"
        return f"{who} su {self.project}"

    def _issue(self, d: dict, comments: list[dict] | None = None) -> Issue:
        f = d.get("fields") or {}
        subs = [{"key": self._key(int(str(r["url"]).rsplit("/", 1)[-1])), "summary": "", "status": ""}
                for r in d.get("relations") or [] if r.get("rel") == "System.LinkTypes.Hierarchy-Forward"]
        links = [{"type": "Related", "key": self._key(int(str(r["url"]).rsplit("/", 1)[-1])), "summary": ""}
                 for r in d.get("relations") or [] if r.get("rel") == "System.LinkTypes.Related"]
        tags = [t.strip() for t in str(f.get("System.Tags") or "").split(";") if t.strip()]
        n = int(d["id"])
        return Issue(
            key=self._key(n), summary=str(f.get("System.Title") or ""), description=html_to_text(str(f.get("System.Description") or "")),
            status=str(f.get("System.State") or ""), issue_type=str(f.get("System.WorkItemType") or ""),
            assignee=_name(f.get("System.AssignedTo")), reporter=_name(f.get("System.CreatedBy")), labels=tags, subtasks=subs, links=links,
            comments=[Comment(id=str(c.get("id", "")), author=_name(c.get("createdBy")), created=str(c.get("createdDate", "")),
                              body=html_to_text(str(c.get("text") or ""))) for c in (comments or [])],
            criteria_text=html_to_text(str(f.get(self.ac_field) or "")), updated=str(f.get("System.ChangedDate") or ""),
            url=str(((d.get("_links") or {}).get("html") or {}).get("href") or f"{self.base}/{self._p}/_workitems/edit/{n}"))

    def get_issue(self, key: str) -> Issue:
        n = self._num(key)
        d = self._req("GET", f"/{self._p}/_apis/wit/workitems/{n}", params={"$expand": "relations"})
        got = self._req("GET", f"/{self._p}/_apis/wit/workItems/{n}/comments", params={"api-version": COMMENTS_API})
        return self._issue(d, got.get("comments") if isinstance(got, dict) else [])

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        q = query.strip()
        if not q.upper().startswith("SELECT"):
            q = ("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND [System.Title] CONTAINS '"
                 + q.replace("'", "''") + "' ORDER BY [System.ChangedDate] DESC")
        res = self._req("POST", f"/{self._p}/_apis/wit/wiql", params={"$top": min(max(limit, 1), 200)}, body={"query": q})
        ids = [int(w["id"]) for w in (res.get("workItems") or [])][:limit]
        if not ids:
            return []
        got = self._req("POST", "/_apis/wit/workitemsbatch", body={"ids": ids})
        return [self._issue(d) for d in (got.get("value") or [])][:limit]

    def list_transitions(self, key: str) -> list[Transition]:
        d = self._req("GET", f"/{self._p}/_apis/wit/workitems/{self._num(key)}", params={"fields": "System.State,System.WorkItemType"})
        f = d.get("fields") or {}
        cur, typ = str(f.get("System.State", "")), str(f.get("System.WorkItemType", ""))
        got = self._req("GET", f"/{self._p}/_apis/wit/workitemtypes/{quote(typ, safe='')}/states")
        return [Transition(str(s["name"]), f"-> {s['name']}", str(s["name"])) for s in got.get("value") or [] if s.get("name") != cur]

    def _patch(self, n: int, ops: list[dict]) -> dict:
        return self._req("PATCH", f"/{self._p}/_apis/wit/workitems/{n}", body=ops, patch=True)

    def transition(self, key: str, transition_id: str) -> None:
        self._patch(self._num(key), [{"op": "add", "path": "/fields/System.State", "value": transition_id}])

    def add_comment(self, key: str, text: str) -> str:
        d = self._req("POST", f"/{self._p}/_apis/wit/workItems/{self._num(key)}/comments", params={"api-version": COMMENTS_API}, body={"text": text_to_html(text)})
        return str(d.get("id", ""))

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        self._req("PATCH", f"/{self._p}/_apis/wit/workItems/{self._num(key)}/comments/{int(comment_id)}", params={"api-version": COMMENTS_API},
                  body={"text": text_to_html(text)})

    def add_labels(self, key: str, labels: list[str]) -> None:
        n = self._num(key)
        d = self._req("GET", f"/{self._p}/_apis/wit/workitems/{n}", params={"fields": "System.Tags"})
        have = [t.strip() for t in str((d.get("fields") or {}).get("System.Tags") or "").split(";") if t.strip()]
        merged = have + [l for l in labels if l not in have]
        self._patch(n, [{"op": "add", "path": "/fields/System.Tags", "value": "; ".join(merged)}])

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task", labels: list[str] | None = None) -> str:
        if project and project != self.project:
            raise TicketError(f"Azure DevOps: si crea solo nel progetto del collegamento ({self.project}), non in {project}")
        ops = [{"op": "add", "path": "/fields/System.Title", "value": summary[:250]},
               {"op": "add", "path": "/fields/System.Description", "value": text_to_html(description)}]
        if labels:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(labels)})
        d = self._req("POST", f"/{self._p}/_apis/wit/workitems/${quote(issue_type or 'Task', safe='')}", body=ops, patch=True)
        return self._key(int(d["id"]))

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        n, m = self._num(key), self._num(other)
        self._patch(n, [{"op": "add", "path": "/relations/-",
                         "value": {"rel": "System.LinkTypes.Related", "url": f"{self.base}/_apis/wit/workItems/{m}"}}])
