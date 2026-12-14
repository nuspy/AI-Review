"""Interfaccia dei sistemi di ticket. Jira e' il primo adattatore; altri si aggiungono senza toccare il resto."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field


class TicketError(RuntimeError):
    """Errore di un sistema di ticket (rete, autenticazione, ticket inesistente, azione non permessa)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


@dataclass
class Comment:
    id: str
    author: str
    created: str
    body: str


@dataclass
class Transition:
    id: str
    name: str
    to_status: str


@dataclass
class Issue:
    key: str
    summary: str = ""
    description: str = ""
    status: str = ""
    issue_type: str = ""
    assignee: str = ""
    reporter: str = ""
    labels: list[str] = field(default_factory=list)
    subtasks: list[dict] = field(default_factory=list)        # {key, summary, status}
    links: list[dict] = field(default_factory=list)           # {type, key, summary}
    comments: list[Comment] = field(default_factory=list)
    attachments: list[dict] = field(default_factory=list)     # solo metadati: {filename, mime, size}
    criteria_text: str = ""                                   # campo dei criteri di accettazione, se configurato
    updated: str = ""
    url: str = ""

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Issue":
        d = dict(d)
        d["comments"] = [Comment(**c) for c in d.get("comments", [])]
        return cls(**d)


class TicketProvider(ABC):
    """Un sistema di ticket. `capabilities()` dice cosa sa fare, cosi' la GUI e il pianificatore non chiedono l'impossibile."""

    name = "base"

    def capabilities(self) -> set[str]:
        return {"get", "search", "comment", "transition"}

    @abstractmethod
    def test_connection(self) -> str:
        """Nome dell'utente collegato; solleva TicketError se non funziona."""

    @abstractmethod
    def get_issue(self, key: str) -> Issue: ...

    @abstractmethod
    def search(self, query: str, limit: int = 25) -> list[Issue]: ...

    @abstractmethod
    def list_transitions(self, key: str) -> list[Transition]: ...

    @abstractmethod
    def transition(self, key: str, transition_id: str) -> None: ...

    @abstractmethod
    def add_comment(self, key: str, text: str) -> str:
        """Id del commento creato."""

    @abstractmethod
    def update_comment(self, key: str, comment_id: str, text: str) -> None: ...

    @abstractmethod
    def add_labels(self, key: str, labels: list[str]) -> None: ...

    def create_issue(self, project: str, summary: str, description: str, issue_type: str = "Task",
                     labels: list[str] | None = None) -> str:
        raise TicketError(f"{self.name}: la creazione di ticket non e' supportata")

    def link_issues(self, key: str, other: str, link_type: str = "Relates") -> None:
        raise TicketError(f"{self.name}: i collegamenti tra ticket non sono supportati")
