"""Il codice delle funzioni del progetto che un pezzo chiama, anche quando lo fa con un altro nome (`const call = UI.request`): dice che cosa torna davvero, e se puo' fallire."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_CALL = re.compile(r"(\.?)((?:\w+\.)*\w+)\s*\(")
_BUILTIN = {n for t in (str, list, dict, set, bytes) for n in dir(t) if n[0] != "_"} | set(
    "append appendChild before after catch click close closest every filter find finally flat focus forEach includes map match matches push reduce remove replace replaceAll replaceChildren slice some splice test then toString trim".split())
_ALIAS = re.compile(r"^\s*(?:(?:const|let|var)\s+)?(\w+)\s*=\s*((?:\w+\.)*[A-Za-z_]\w*)\s*(?:;.*|#.*)?$", re.M)
SAME = ({".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"},)


def _suffixes(files) -> set[str]:
    mine = {Path(f).suffix for f in files}
    return mine.union(*(s for s in SAME if s & mine))


def names(text: str, whole: str) -> list[tuple[str, str]]:
    """(oggetto, funzione) di ogni chiamata, con gli altri nomi gia' sciolti, nell'ordine."""
    other = dict(_ALIAS.findall(whole))
    out = {}
    for dot, chain in _CALL.findall(re.sub(r"(?m)(^|\s)(#|//) .*$", "", text)):
        owner, _, name = (("?." + chain) if dot else other.get(chain, chain)).rpartition(".")      # «?»: il risultato di un'altra chiamata, non si sa di chi sia
        if len(name) > 2:
            out[(other.get(owner, owner), name)] = None
    return list(out)


@lru_cache(maxsize=4000)
def _text(path: str, mtime: float) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _read(repo: Path, rel: str) -> str:
    try:
        return _text(str(repo / rel), (repo / rel).stat().st_mtime)
    except OSError:
        return ""


def _handed(graph, repo: Path, name: str, files: dict[str, str]) -> list:
    """Una pagina riceve le funzioni da quella che la apre (`Card.mount(ctx)`): si risale a chi la usa, e al nome che la funzione ha la'."""
    pages, seen, here = sorted({s.file for v in graph.by_name.values() for s in v if Path(s.file).suffix in SAME[0]}), set(files), dict(files)
    for _ in range(2):
        shown = {n for t in here.values() for n in re.findall(r"(?:window|globalThis)\.(\w+)\s*=(?!=)", t)}
        if not shown:
            break
        uses = re.compile(r"\b(?:" + "|".join(map(re.escape, shown)) + r")\.\w+\s*\(")
        here = {f: t for f in pages if f not in seen and uses.search(t := _read(repo, f))}
        seen |= set(here)
        got = []
        for f, t in here.items():
            other = dict(_ALIAS.findall(t))
            owner, _, real = other.get(name, name).rpartition(".")
            got += [s for s in graph.by_name.get(real, []) if s.kind not in ("module", "class") and s not in got and (_makes(repo, s.file, owner) if owner else s.file == f)]
        if got:
            return got
    return []


def _makes(repo: Path, rel: str, owner: str) -> bool:
    """Il file e' quello che crea `owner`: un oggetto, una classe o il modulo stesso."""
    name = owner.rpartition(".")[2]
    if Path(rel).stem == name:
        return True
    return re.search(rf"(?m)^(?:export\s+)?(?:const|let|var|class)\s+{re.escape(name)}\b", _read(repo, rel)) is not None


def find(graph, repo: Path, text: str, files: dict[str, str], deep: int = 2) -> list:
    """Le funzioni del progetto chiamate in `text`. `files`: i file in cui sta, con il loro contenuto. Un nome di cui non si sa di chi sia si lascia fuori."""
    whole, kinds, out = "\n".join(files.values()), _suffixes(files), []
    for owner, name in names(text, whole):
        found = [s for s in graph.by_name.get(name, []) if s.kind not in ("module", "class") and Path(s.file).suffix in kinds]
        if owner in ("", "self", "this", "cls"):
            found = [s for s in found if s.file in files] or ([s for s in found if owner or s.kind != "method"] if len(found) == 1 else [])
        elif found:
            made = [s for s in found if _makes(repo, s.file, owner)]
            if not made and name not in _BUILTIN:                                       # quale dei tanti «update»? Quello del file che ha anche le altre funzioni chiamate sullo stesso oggetto
                others = set(re.findall(rf"(?<![\w.]){re.escape(owner)}\.(\w+)\s*\(", whole)) - {name}
                rank = {f: sum(any(s.file == f for s in graph.by_name.get(o, [])) for o in others) for f in {s.file for s in found}}
                best = max(rank.values())
                made = [s for s in found if best and rank[s.file] == best]
            found = made
        if kinds & SAME[0] and not (0 < len(found) <= 2) and name not in _BUILTIN:
            found = _handed(graph, repo, name, files)
        for s in found if len(found) <= 2 else ():
            for x in [*(_inside(graph, repo, s, deep) if deep and s.end == s.start else ()), s]:
                if x not in out:
                    out.append(x)
    return out


def _inside(graph, repo: Path, s, deep: int) -> list:
    """Una funzione di una riga sola passa la mano a un'altra: e' quella che risponde."""
    text = _read(repo, s.file)
    return find(graph, repo, "\n".join(text.splitlines()[s.start - 1:s.end]), {s.file: text}, deep - 1)


def named(graph, repo: Path, asked: list[str], file: str) -> dict[str, str]:
    """I nomi chiesti che esistono solo per chi legge `file` (`ctx.svc`, `call`), con il codice della funzione vera."""
    if graph is None or not file:
        return {}
    text, out = _read(repo, file), {}
    for name in asked:
        plain = str(name).rpartition(":")[2].strip().rstrip("()")
        if re.fullmatch(r"(?:\w+\.)*\w+", plain) and (found := find(graph, repo, plain + "(", {file: text})):
            out[name] = f"{plain}, as called in {file}:\n" + show(repo, found[:4])
    return out


def show(repo: Path, symbols: list, lines: int = 70) -> str:
    out = []
    for s in symbols:
        rows = _read(repo, s.file).splitlines()
        if not rows:
            continue
        a = s.start
        while a > 1 and s.start - a < 4 and re.match(r"\s*(#|//|/?\*|@)", rows[a - 2]):       # il commento sopra dice spesso cio' che il codice promette
            a -= 1
        out.append(f"{s.file}:{s.qualified}\n" + "\n".join(f"{n}| {rows[n - 1]}" for n in range(a, min(s.end, s.start + lines, len(rows)) + 1)))
    return "\n\n".join(out)


def around(repo: Path, graph, file: str, start: int, end: int, most: int = 7) -> str:
    """Le funzioni chiamate nelle righe di un errore e li' accanto, gia' fuori da quelle righe."""
    if graph is None:
        return ""
    text = _read(repo, file)
    rows = text.splitlines()
    got = [s for s in find(graph, repo, "\n".join(rows[start - 1:end] + rows[max(0, start - 9):start - 1] + rows[end:end + 8]), {file: text}) if not (s.file == file and s.start <= end + 8 and s.end >= start - 8)][:most]
    return f"The functions called there, as they are written (what they return, whether they can fail at all):\n<related>\n{show(repo, got, 45)}\n</related>" if got else ""
