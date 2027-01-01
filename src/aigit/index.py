"""L'indice dei problemi: ognuno una volta sola, con un numero, e sempre ritrovabile anche se il codice intorno cambia.

Due review che trovano lo stesso problema gli danno la stessa identita' perche' sta nello STESSO POSTO (places.py), non perche' ha lo stesso numero di riga o
lo stesso testo: cosi' un segno («falso positivo») o una correzione lo seguono quando la funzione si sposta, e due righe uguali non si confondono.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .models import STATUS_FIXED, Finding
from .places import GONE, Finder, Place

NO_CODE = ("deps", "aigit", "gitleaks")


def symbols_of(finder: Finder, cache: dict, file: str) -> list:
    if file not in cache:
        from .graph import _scan
        text = finder.read(file)
        try:
            cache[file] = _scan(file, text).symbols if text is not None else []
        except Exception:  # noqa: BLE001  (grammatica mancante o testo illeggibile: il posto resta la riga)
            cache[file] = []
    return cache[file]


def enclosing(symbols: list, start: int, end: int, largest: int = 0):
    """La definizione piu' interna che contiene le righe; con `largest`, None se supera quel numero di righe."""
    best = min((s for s in symbols if s.start <= start and end <= s.end), key=lambda s: s.end - s.start, default=None)
    return None if best is None or (largest and best.end - best.start + 1 > largest) else best



def track(store, repo: Path, findings: list[Finding], review_id: int, complete: set[str] | None = None, files: list[str] | None = None) -> None:
    """Da' a ogni finding l'identita' del problema gia' noto che sta nello stesso posto, registra i nuovi e chiude quelli spariti.
    `complete`: le fonti che in questa review hanno guardato per intero i `files`: un loro problema non ritrovato li' non c'e' piu'."""
    finder, symbols = Finder(repo), {}
    mine = [f for f in findings if f.file and f.source not in NO_CODE]
    by_kind: dict[tuple[str, str], list[Finding]] = {}
    for f in mine:
        by_kind.setdefault((f.source, "" if f.source.startswith("llm:") else f.rule_id), []).append(f)
    looked, known, found = set(files or ()), store.problems(alive=False), set()
    used: set[str] = set()
    texts: dict[str, str] = {}
    for p in known:
        cand = by_kind.get((p["source"], "" if p["source"].startswith("llm:") else p["rule_id"]), [])
        if not cand and p["source"] not in (complete or ()):
            continue
        if p["line_start"]:
            if p["sha"] not in texts:
                texts[p["sha"]] = store.source(p["sha"])
            at = finder.locate(p["file"], texts[p["sha"]], p["line_start"], p["line_end"])
        else:
            at = Place(p["file"], 0, 0)
        hit = next((f for f in cand if id(f) not in found and _is(f, p, at)), None)
        if hit is not None:
            hit.fingerprint = p["fingerprint"]
            found.add(id(hit))
            used.add(p["fingerprint"])
        elif p["alive"] and p["source"] in (complete or ()) and (at.state == GONE or at.file in looked):
            store.db.execute("UPDATE problem SET alive=0 WHERE id=?", (p["id"],))
    taken = set(used)
    seen_names: dict[tuple[str, str], int] = {}
    for f in mine:
        s = enclosing(symbols_of(finder, symbols, f.file), f.line_start, max(f.line_start, f.line_end)) if f.line_start else None
        name = s.qualified if s else ""
        if id(f) not in found:
            if f.fingerprint in taken:                              # stesso testo in un altro posto: un altro problema
                base = f.fingerprint
                while f.fingerprint in taken:
                    n = seen_names[base, name] = seen_names.get((base, name), 0) + 1
                    f.fingerprint = hashlib.sha1(f"{base}|{name}|{n}".encode()).hexdigest()[:20]
            taken.add(f.fingerprint)
        text = finder.read(f.file)
        sha = store.keep_source(text) if text is not None and f.line_start else ""
        store.db.execute(
            "INSERT INTO problem(fingerprint,source,rule_id,file,sha,line_start,line_end,symbol,evidence,first_review,last_review) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(fingerprint) DO UPDATE SET rule_id=excluded.rule_id, file=excluded.file, sha=excluded.sha, line_start=excluded.line_start, "
            "line_end=excluded.line_end, symbol=excluded.symbol, evidence=excluded.evidence, last_review=excluded.last_review, alive=1",
            (f.fingerprint, f.source, f.rule_id, f.file, sha, f.line_start if sha else 0, max(f.line_start, f.line_end) if sha else 0, name, f.evidence, review_id, review_id))
        state = store.finding_state(f.fingerprint)
        if state and state["status"] == STATUS_FIXED:               # era segnato corretto e invece c'e' ancora
            store.clear_mark(f.fingerprint)
            f.extra["returned"] = True
    store.db.commit()


def _is(f: Finding, p, at: Place) -> bool:
    if at.state == GONE or f.file != at.file:
        return False
    if not f.source.startswith("llm:"):
        return f.line_start == at.start or (not f.line_start and not p["line_start"])
    if not (f.line_start <= at.end and at.start <= max(f.line_start, f.line_end)):
        return False                                               # il modello da' allo stesso problema un titolo un po' diverso: conta il codice che cita
    return f.rule_id == p["rule_id"] or bool(f.evidence.strip()) and " ".join(f.evidence.split()) == " ".join((p["evidence"] or "").split())


def where(store, finder: Finder, fingerprint: str) -> Place | None:
    """Dove sta oggi un problema; None se non riguarda un punto del codice."""
    p = store.problem(fingerprint)
    if p is None or not p["line_start"]:
        return None
    return finder.locate(p["file"], store.source(p["sha"]), p["line_start"], p["line_end"])
