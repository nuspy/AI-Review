"""Sistema di ticket finto, in memoria: per i test e per provare i flussi senza un Jira vero."""
from __future__ import annotations

import json
from pathlib import Path

from .base import Comment, Issue, TicketError, TicketProvider, Transition


class FakeTicketProvider(TicketProvider):
    name = "fake"

    def __init__(self, issues: list[Issue] | None = None, workflow: dict[str, list[tuple[str, str]]] | None = None,
                 path: str | Path | None = None):
        """Con `path` lo stato vive in un file JSON, cosi' resiste tra un comando e l'altro (connessione di tipo «fake»)."""
        self.path = Path(path) if path else None
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                issues = [Issue.from_dict(d) for d in data.get("issues", [])]
                self._n = int(data.get("counter", 0))
            except (OSError, ValueError, TypeError) as e:
                raise TicketError(f"{self.path}: file dei ticket di prova non leggibile ({e})") from e
        else:
            self._n = 0
        self.issues = {i.key: i for i in (issues or [])}
        # stato corrente -> [(nome della transizione, stato di arrivo)]
        self.workflow = workflow or {"To Do": [("Start", "In Progress")], "In Progress": [("Review", "In Review"), ("Stop", "To Do")],
                                     "In Review": [("Back", "In Progress"), ("Done", "Done")], "Done": [("Reopen", "To Do")]}
        self.calls: list[tuple] = []
        self.down = False

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"counter": self._n, "issues": [i.as_dict() for i in self.issues.values()]},
                                            indent=2, ensure_ascii=False), encoding="utf-8")

    def _check(self, key: str | None = None) -> Issue | None:
        if self.down:
            raise TicketError("Jira non raggiungibile (finto)")
        if key is None:
            return None
        if key not in self.issues:
            raise TicketError(f"Jira: {key} non trovato", 404)
        return self.issues[key]

    def test_connection(self) -> str:
        self._check()
        return "utente finto"

    def get_issue(self, key: str) -> Issue:
        self.calls.append(("get", key))
        return Issue.from_dict(self._check(key).as_dict())

    def search(self, query: str, limit: int = 25) -> list[Issue]:
        self.calls.append(("search", query))
        self._check()
        q = query.lower()
        return [Issue.from_dict(i.as_dict()) for i in self.issues.values() if q in (i.key + i.summary + i.status).lower() or "=" in q][:limit]

    def list_transitions(self, key: str) -> list[Transition]:
        i = self._check(key)
        return [Transition(str(n + 1), name, to) for n, (name, to) in enumerate(self.workflow.get(i.status, []))]

    def transition(self, key: str, transition_id: str) -> None:
        i = self._check(key)
        ts = {t.id: t for t in self.list_transitions(key)}
        if transition_id not in ts:
            raise TicketError(f"Jira: transizione {transition_id} non disponibile da «{i.status}»", 400)
        self.calls.append(("transition", key, ts[transition_id].to_status))
        i.status = ts[transition_id].to_status
        self._save()

    def add_comment(self, key: str, text: str) -> str:
        i = self._check(key)
        self._n += 1
        cid = str(self._n)
        i.comments.append(Comment(cid, "aigit", "", text))
        self.calls.append(("comment", key, cid))
        self._save()
        return cid

    def update_comment(self, key: str, comment_id: str, text: str) -> None:
        i = self._check(key)
        for c in i.comments:
            if c.id == comment_id:
                c.body = text
                self.calls.append(("update_comment", key, comment_id))
                self._save()
                return
        raise TicketError("Jira: commento non trovato", 404)

    def add_labels(self, key: str, labels: list[str]) -> None:
        i = self._check(key)
        i.labels += [l for l in labels if l not in i.labels]
        self.calls.append(("labels", key, tuple(labels)))
        self._save()

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task",
                     labels: list[str] | None = None) -> str:
        self._check()
        self._n += 1
        key = f"{project}-{900 + self._n}"
        self.issues[key] = Issue(key, summary, description, "To Do", issue_type, labels=list(labels or []))
        self.calls.append(("create", key))
        self._save()
        return key

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        self._check(key)
        self.calls.append(("link", key, other))
