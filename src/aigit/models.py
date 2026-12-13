"""Modelli condivisi: gravita', finding, esito dell'analizzatore."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import IntEnum


class Severity(IntEnum):
    INFO = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4

    @classmethod
    def parse(cls, value: str | int | "Severity") -> "Severity":
        if isinstance(value, Severity):
            return value
        if isinstance(value, int):
            return cls(value)
        return cls[str(value).strip().upper()]

    @property
    def label(self) -> str:
        return self.name.lower()


# Stati di un finding nella lista dell'utente.
STATUS_OPEN = "open"
STATUS_FALSE_POSITIVE = "false_positive"
STATUS_ACCEPTED = "accepted"
STATUS_DEFERRED = "deferred"
STATUS_FIXED = "fixed"


@dataclass
class Finding:
    source: str                 # nome dell'analizzatore o della lente
    rule_id: str
    category: str               # es. security, style, secrets, dependency, coverage
    severity: Severity
    message: str
    file: str = ""
    line_start: int = 0
    line_end: int = 0
    confidence: float = 1.0
    evidence: str = ""
    # True se la riga e' tra quelle toccate dallo scope (diff); i preesistenti non bloccano di default.
    on_changed_line: bool = True
    status: str = STATUS_OPEN
    fingerprint: str = ""
    extra: dict = field(default_factory=dict)

    def compute_fingerprint(self, line_text: str = "") -> str:
        """Stabile tra review: regola + file + testo della riga normalizzato (non il numero di riga)."""
        norm = " ".join(line_text.split())
        base = f"{self.source}|{self.rule_id}|{self.file}|{norm or self.message}"
        self.fingerprint = hashlib.sha1(base.encode("utf-8")).hexdigest()[:20]
        return self.fingerprint


@dataclass
class AnalyzerRun:
    """Esito di un analizzatore su uno scope."""
    name: str
    available: bool
    findings: list[Finding] = field(default_factory=list)
    skipped_reason: str = ""
    error: str = ""
    duration_s: float = 0.0
