"""Quali ticket riguarda un push: chiavi cercate nel nome del branch e nei messaggi dei commit dello scope."""
from __future__ import annotations

import re
from pathlib import Path

from .. import gitutil

DEFAULT_REGEX = r"\b[A-Z][A-Z0-9]+-\d+\b"


def extract(texts: list[str], regex: str = DEFAULT_REGEX) -> list[str]:
    """Chiavi uniche nell'ordine in cui compaiono."""
    rx = re.compile(regex or DEFAULT_REGEX)
    seen: list[str] = []
    for t in texts:
        for m in rx.finditer(t or ""):
            k = m.group(0)
            if k not in seen:
                seen.append(k)
    return seen


def for_scope(repo: Path, ref_range: str, regex: str = DEFAULT_REGEX) -> list[str]:
    """Il nome del branch conta per primo (di solito dice il ticket principale), poi i messaggi dei commit dello scope."""
    texts = [gitutil.current_branch(repo)]
    if ref_range:
        a, sep, b = ref_range.partition("..")
        target = b if (sep and a == gitutil.EMPTY_TREE) else ref_range         # primo push: tutta la storia fino a b
        try:
            texts.append(gitutil.git(repo, "log", "--format=%s%n%b", target, "--max-count=100", check=False))
        except Exception:  # noqa: BLE001  (intervallo non valido: restano le chiavi del branch)
            pass
    return extract(texts, regex)
