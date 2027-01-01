"""Un centro solo per tutti i linguaggi.

Che cosa si controlla, in che ordine, come si tratta un falso allarme e che cosa si chiede al modello sta fuori da qui, e non nomina mai un linguaggio.
Qui c'e' solo il mestiere che cambia: come si leggono funzioni, chiamate e import, come si chiama un file di prova, dove stanno le librerie installate.
Un linguaggio nuovo e' una voce di `table.py`; chi ha un lettore migliore della grammatica (Python, con `ast`) lo mette in una classe sua."""
from __future__ import annotations

import functools
from pathlib import Path

from .base import Call, Fn, Language

__all__ = ["Call", "Fn", "Language", "all_languages", "grammars", "library_code", "of", "same_family"]


@functools.lru_cache(maxsize=1)
def all_languages() -> tuple[Language, ...]:
    from .python import Python
    from .table import LANGUAGES
    return (Python(), *LANGUAGES)


@functools.lru_cache(maxsize=1)
def _by_ext() -> dict[str, Language]:
    return {e: x for x in all_languages() for e in x.exts}


def of(rel: str | Path) -> Language | None:
    """Il linguaggio di un file; None se aigit non ha un adattatore per lui."""
    return _by_ext().get(Path(rel).suffix.lower())


def same_family(rel: str) -> tuple[str, ...]:
    """Le estensioni fra cui una funzione si chiama davvero: un .ts chiama un .js, un .cu chiama un .hpp, nessuno dei due chiama un .py."""
    mine = of(rel)
    return tuple(e for x in all_languages() if x is mine or mine and mine.family and x.family == mine.family for e in x.exts) if mine else (Path(rel).suffix.lower(),)


def library_code(repo: Path, cfg: dict, file: str, start: int, end: int) -> str:
    """Il codice installato delle funzioni di libreria chiamate vicino a queste righe; vuoto se non ce n'e'."""
    lang = of(file)
    return lang.library_code(repo, cfg, file, start, end) if lang else ""


def grammars() -> dict[str, tuple[str, str, set[str]]]:
    """estensione -> (modulo della grammatica, funzione che la da', nodi che definiscono qualcosa)."""
    return {e: (x.grammar[0], x.grammar_of.get(e, x.grammar[1]), x.defs) for x in all_languages() for e in x.exts}
