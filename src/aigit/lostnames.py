"""I nomi che una modifica toglie e che qualcuno usa ancora: nello stesso file, o negli altri che li prendono da li'. Non serve il modello: si legge il codice."""
from __future__ import annotations

import functools
import re
from pathlib import Path

from . import gitutil, languages

BIG = 1_000_000              # oltre, e' un file generato


@functools.lru_cache(maxsize=2048)
def _names(rel: str, text: str) -> tuple[set[str], set[str], set[str]] | None:
    """(dichiarati, dichiarati al livello del file, usati). None se per quel file non c'e' una grammatica."""
    lang = languages.of(rel)
    return lang.names(text, Path(rel).suffix.lower()) if lang else None


def _takes(rel: str, text: str, module: str, name: str) -> bool:
    """Vero se `text` prende `name` dal file che si chiama `module`."""
    lang = languages.of(rel)
    return bool(lang and len(text) <= BIG and lang.takes(text, module, name, Path(rel).suffix.lower()))


def lost(repo: Path, old: dict[str, str | None], new: dict[str, str]) -> list[str]:
    """Per ogni nome tolto e ancora usato, «nome (dove)»."""
    return [text for _, text in lost_from(repo, old, new)]


def lost_from(repo: Path, old: dict[str, str | None], new: dict[str, str]) -> list[tuple[str, str]]:
    """Come `lost`, con davanti il file da cui il nome e' sparito."""
    out = []
    for rel, text in new.items():
        was, now = _names(rel, old.get(rel) or ""), _names(rel, text)
        if was is None or now is None:
            continue
        here = sorted((was[0] - now[0]) & now[2])
        out += [(rel, f"{n} ({rel}, {'righe' if len(at := _lines(text, n)) > 1 else 'riga'} {', '.join(map(str, at[:10]))})") for n in here]
        p = Path(rel)
        module = p.parent.name if p.stem in ("__init__", "index", "mod") else p.stem
        for n in sorted(was[1] - now[1] - set(here)):
            if len(n) < 3:
                continue
            files = [f for f in gitutil.git(repo, "grep", "-l", "-w", "-F", "-e", n, "--", *(f"*{e}" for e in languages.same_family(rel)), check=False).split("\n") if f and f != rel]
            users = [f for f in files if (repo / f).is_file() or f in new]
            texts = {f: new[f] if f in new else (repo / f).read_text(encoding="utf-8", errors="replace") for f in users}
            open_house = languages.of(rel).open_house and not any((x := _names(f, t)) and n in x[1] for f, t in texts.items() if len(t) <= BIG)      # se un altro file lo dichiara, parlano di quello
            users = [f for f in users if _takes(f, texts[f], "" if open_house and Path(f).parent == p.parent else module, n)]
            if users:
                out.append((rel, f"{n} ({', '.join(users[:3])})"))
    return out


def _lines(text: str, name: str) -> list[int]:
    word = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    return [i for i, line in enumerate(text.split("\n"), 1) if word.search(line)]

