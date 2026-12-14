"""Il passo «ticket» della review: quali ticket riguarda il push, cosa chiedono, se il diff li soddisfa; poi le azioni da approvare.

Regola ferrea: un problema del sistema di ticket (irraggiungibile, token scaduto, ticket inesistente) non blocca mai il push
e non cambia mai l'esito dei controlli sul codice: diventa una nota nel riepilogo della review.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .. import gitutil
from ..models import Finding, Severity
from . import actions, criteria as crit, db, keys as keymod
from .base import Issue, TicketError
from .connections import provider_for_project


@dataclass
class TicketResult:
    enabled: bool = False
    keys: list[str] = field(default_factory=list)
    issues: dict[str, dict] = field(default_factory=dict)          # key -> {summary,status,url,source: rete|cache|assente}
    criteria: dict[str, dict] = field(default_factory=dict)        # key -> {items, origin, note, results, out_of_scope}
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    planned: list[int] = field(default_factory=list)

    def summary(self) -> dict:
        return {"enabled": self.enabled, "keys": self.keys, "issues": self.issues, "notes": self.notes,
                "criteria": {k: {kk: v[kk] for kk in ("items", "origin", "note", "results", "out_of_scope") if kk in v}
                             for k, v in self.criteria.items()},
                "planned_actions": self.planned}


def fetch(store, provider, key: str) -> tuple[Issue | None, str, str]:
    """(ticket, da dove, nota). Rete, poi cache; mai solleva."""
    try:
        if provider is None:
            raise TicketError("sistema di ticket non raggiungibile")
        issue = provider.get_issue(key)
        db.cache_put(store, key, issue.updated, issue.as_dict())
        return issue, "rete", ""
    except TicketError as e:
        cached = db.cache_get(store, key)
        if cached and e.status != 404:
            return Issue.from_dict(cached["data"]), "cache", f"{key}: {e}; uso la copia salvata il {_when(cached['fetched'])}"
        return None, "assente", f"{key}: {e}"
    except Exception as e:  # noqa: BLE001
        return None, "assente", f"{key}: errore inatteso nel sistema di ticket ({type(e).__name__}: {e})"


def _when(ts: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")


def run(store, cfg: dict, scope, review_id: int, gw=None) -> TicketResult:
    """Mai solleva: qualunque difetto del passo diventa una nota."""
    t = cfg.get("tickets", {})
    res = TicketResult(enabled=bool(t.get("enabled")))
    if not res.enabled:
        return res
    try:
        res.keys = keymod.for_scope(scope.repo, scope.ref_range, t.get("key_regex") or keymod.DEFAULT_REGEX) if scope.kind != "all" else []
        policy = t.get("missing_ticket", "ignore")
        if not res.keys:
            if policy in ("warn", "block") and scope.kind in ("range", "commit", "staged"):
                res.findings.append(Finding("ticket", "ticket-missing", "ticket-conformita",
                                            Severity.HIGH if policy == "block" else Severity.LOW,
                                            "nessun ticket nel nome del branch o nei messaggi dei commit di questo push"))
            return res
        provider = None
        try:
            provider = provider_for_project(cfg)
            if provider is None:
                res.notes.append("tickets.connection non impostata: uso solo i ticket gia' salvati")
        except TicketError as e:
            res.notes.append(f"collegamento ai ticket non utilizzabile ({e}): uso solo i ticket gia' salvati")
        for key in res.keys:
            issue, src, note = fetch(store, provider, key)
            if note:
                res.notes.append(note)
            if issue is None:
                res.issues[key] = {"source": src}
                continue
            res.issues[key] = {"summary": issue.summary, "status": issue.status, "url": issue.url, "source": src}
            c = crit.get_criteria(store, gw, issue)
            if c["note"]:
                res.notes.append(f"{key}: {c['note']}")
            entry = {"items": c["items"], "origin": c["origin"], "note": c["note"]}
            if t.get("conformance") and gw is not None and c["items"]:
                chk = crit.check_conformance(store, gw, cfg, scope, issue, c["items"], review_id)
                entry.update(results=chk["results"], out_of_scope=chk["out_of_scope"])
                if chk["note"]:
                    entry["note"] = chk["note"]
                    res.notes.append(f"{key}: {chk['note']}")
                res.findings += chk["findings"]
            res.criteria[key] = entry
    except Exception as e:  # noqa: BLE001  (il passo dei ticket non deve mai fermare la review)
        res.notes.append(f"passo ticket interrotto: {type(e).__name__}: {e}")
    return res


def plan_actions(store, cfg: dict, scope, review_id: int, res: TicketResult, blocked: bool, rows: list[dict]) -> list[int]:
    """Pianifica (mai esegue) le azioni dopo la review. Solo per scope che sono push o commit, non per «tutto il progetto»."""
    if not res.enabled or not res.keys or scope.kind not in ("range", "commit"):
        return []
    try:
        head = gitutil.git(scope.repo, "rev-parse", "HEAD", check=False).strip()
        ids = actions.plan(store, cfg, review_id=review_id, keys=res.keys, head=head, branch=gitutil.current_branch(scope.repo),
                           blocked=blocked, rows=rows, criteria_by_key=res.criteria)
        res.planned = ids
        return ids
    except Exception as e:  # noqa: BLE001
        res.notes.append(f"azioni sui ticket non pianificate: {type(e).__name__}: {e}")
        return []
