"""Dove si trova adesso un pezzo di codice visto in un'altra versione del file.

Il numero di riga non identifica nulla: cambia appena qualcuno aggiunge una riga piu' su. Un posto si ricorda quindi con la versione del file in cui e'
stato visto (il testo intero, indicizzato per contenuto) e con le righe in QUELLA versione. Le righe di oggi si calcolano confrontando le due versioni:
cio' che non e' stato toccato si ritrova esatto, anche se spostato; cio' che e' stato tolto da li' si cerca altrove (funzione spostata, file rinominato).
"""
from __future__ import annotations

import difflib
import hashlib
import os
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SAME = "same"              # le stesse righe, nello stesso posto o spostate
TOUCHED = "touched"        # il posto c'e' ancora ma il suo codice e' cambiato
GONE = "gone"              # non si trova piu' da nessuna parte
MIN_MOVED = 3              # righe non vuote sotto cui un testo uguale altrove non prova niente


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read(repo: Path, rel: str) -> str | None:
    """Il testo del file con fine riga \\n, o None se non c'e'."""
    try:
        return (repo / rel).read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return None


def numbered(repo: Path, rel: str, start: int, end: int) -> str:
    return "\n".join(f"{start + i:>5}| {x}" for i, x in enumerate((read(repo, rel) or "").split("\n")[start - 1:end]))


@dataclass(frozen=True)
class Place:
    file: str
    start: int
    end: int
    state: str = SAME
    moved: bool = False        # non e' piu' alle stesse righe o nello stesso file

    def near(self, other: "Place", gap: int = 0) -> bool:
        return self.file == other.file and self.start <= other.end + gap + 1 and other.start <= self.end + gap + 1


@lru_cache(maxsize=256)
def _blocks(old: str, new: str) -> tuple[tuple[int, int, int], ...]:
    """I tratti di righe uguali (inizio nel vecchio, inizio nel nuovo, quante), da zero."""
    a, b = old.split("\n"), new.split("\n")
    head = 0
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    mid = difflib.SequenceMatcher(None, a[head:len(a) - tail], b[head:len(b) - tail], autojunk=False).get_matching_blocks()
    out = [(0, 0, head), *((m.a + head, m.b + head, m.size) for m in mid), (len(a) - tail, len(b) - tail, tail)]
    return tuple(x for x in out if x[2])


def follow(old: str, new: str, start: int, end: int) -> tuple[int, int, str]:
    """Le righe [start, end] della versione `old` nella versione `new`: (inizio, fine, stato). Inizio 0 = nessuna e' rimasta."""
    if old == new:
        return start, end, SAME
    kept: list[int] = []
    for a, b, n in _blocks(old, new):
        lo, hi = max(a + 1, start), min(a + n, end)
        if lo <= hi:
            kept += range(b + lo - a, b + hi - a + 1)
    if not kept:
        return _rewritten(old, new, start, end)
    whole = len(kept) == end - start + 1 and kept[-1] - kept[0] == end - start
    if whole:
        return kept[0], kept[-1], SAME
    lines = new.split("\n")
    if not any(lines[i - 1].strip() for i in kept):
        return _rewritten(old, new, start, end)                    # sono rimaste solo righe vuote: non dicono dov'era
    return kept[0], kept[-1], TOUCHED


def _rewritten(old: str, new: str, start: int, end: int) -> tuple[int, int, str]:
    """Nessuna delle righe e' rimasta uguale: se al loro posto ce ne sono altre, sono quelle riscritte (la piu' simile alla prima, se ce n'e' una)."""
    a, b = old.split("\n"), new.split("\n")
    last_a = last_b = 0
    for x, y, n in (*_blocks(old, new), (len(a), len(b), 0)):
        if last_a < start and end <= x and y > last_b:
            scores = [(difflib.SequenceMatcher(None, a[start - 1].strip(), b[i].strip()).ratio(), -i) for i in range(last_b, min(y, last_b + 400))]
            best, at = max(scores)
            if best >= 0.6:
                return 1 - at, min(y, 1 - at + end - start), TOUCHED
            if y - last_b <= 3 * (x - last_a) + 5:
                return last_b + 1, y, TOUCHED
        last_a, last_b = x + n, y + n
    return 0, 0, GONE


def _find(needle: list[str], text: str) -> list[int]:
    """Le righe (da 1) dove comincia la stessa sequenza, senza guardare il rientro."""
    lines = [x.strip() for x in text.split("\n")]
    return [i + 1 for i in range(len(lines) - len(needle) + 1) if lines[i] == needle[0] and lines[i:i + len(needle)] == needle]


class Finder:
    """I file di oggi, letti una volta sola, e dove sono finiti i posti visti in versioni precedenti."""

    def __init__(self, repo: Path, files: list[str] | None = None):
        self.repo = repo
        self._files = files
        self._texts: dict[str, str | None] = {}

    @property
    def files(self) -> list[str]:
        if self._files is None:
            from .gitutil import tracked_files
            self._files = tracked_files(self.repo)
        return self._files

    def read(self, rel: str) -> str | None:
        if rel not in self._texts:
            self._texts[rel] = read(self.repo, rel)
        return self._texts[rel]

    def locate(self, file: str, old: str, start: int, end: int) -> Place:
        """Dove sono oggi le righe [start, end] che `file` aveva quando il suo testo era `old`. Un testo uguale altrove vale piu' di un resto cambiato
        al vecchio posto: e' la funzione spostata."""
        now, here = self.read(file), None
        if now is not None:
            a, b, state = follow(old, now, start, end)
            here = Place(file, a, b, state, moved=(a, b) != (start, end))
            if state == SAME:
                return here
        needle = [x.strip() for x in old.split("\n")[start - 1:end]]
        while needle and not needle[-1]:
            needle.pop()
        while needle and not needle[0]:
            needle.pop(0)
        if sum(1 for x in needle if x) >= MIN_MOVED:
            ext = Path(file).suffix
            hits: list[tuple[str, int]] = []
            for rel in dict.fromkeys([file, *(f for f in self.files if f.endswith(ext))]):
                text = self.read(rel)
                if text is not None and needle[0] in text:
                    hits += [(rel, n) for n in _find(needle, text)]
                if len(hits) > 1:
                    break
            if len(hits) == 1:                                         # in due posti uguali non si indovina quale sia
                return Place(hits[0][0], hits[0][1], hits[0][1] + len(needle) - 1, SAME, moved=True)
        return here or Place(file, 0, 0, GONE)


def merge(base: str, mine: str, now: str) -> str | None:
    """Il testo di oggi con dentro la modifica `base` -> `mine`; None se le due cose toccano le stesse righe."""
    if now == base:
        return mine
    if mine in (base, now):
        return now
    d = tempfile.mkdtemp(prefix="aigit-merge-")
    paths = [os.path.join(d, n) for n in ("now", "base", "mine")]
    try:
        for p, text in zip(paths, (now, base, mine)):
            Path(p).write_bytes(text.encode("utf-8"))
        r = subprocess.run(["git", "merge-file", "-p", *paths], capture_output=True)
        return r.stdout.decode("utf-8") if r.returncode == 0 else None
    finally:
        for p in paths:
            os.unlink(p)
        os.rmdir(d)


def changed_spans(old: str, new: str) -> list[tuple[int, int]]:
    """Le righe di `old` che la modifica tocca; un'aggiunta conta come le due righe tra cui entra."""
    out, last_a, last_b = [], 0, 0
    total = len(old.split("\n"))
    for a, b, n in (*_blocks(old, new), (total, len(new.split("\n")), 0)):
        if a > last_a or b > last_b:
            out.append((last_a + 1, a) if a > last_a else (max(1, last_a), min(total, last_a + 1)))
        last_a, last_b = a + n, b + n
    return out
