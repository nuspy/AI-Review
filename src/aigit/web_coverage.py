"""Quali righe di JavaScript eseguono i test del progetto: nel browser che pilotano, o direttamente in node. Chi lancia i test non cambia: si aggiunge una sonda a ogni node."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import languages

PROBE = Path(__file__).parent / "web_probe.js"
EXTS = (".js", ".mjs", ".cjs", ".jsx")


def environment(folder: Path, env: dict) -> dict:
    """Le variabili con cui lanciare i test perche' lascino in `folder` cio' che hanno eseguito."""
    folder.mkdir(parents=True, exist_ok=True)
    return {"AIGIT_WEB_COVERAGE": str(folder), "NODE_V8_COVERAGE": str(folder), "NODE_OPTIONS": f'{env.get("NODE_OPTIONS", "")} --require "{PROBE.as_posix()}"'.strip()}


def _file_of(url: str, repo: Path, by_name: dict[str, list[str]], size: int, sizes: dict[str, int]) -> str | None:
    """Il file del progetto servito a questo indirizzo: stesso nome e stessa lunghezza; fra piu' d'uno, quello con il percorso piu' simile."""
    path = unquote(urlparse(url).path if "://" in url else url).replace("\\", "/")
    found = [f for f in by_name.get(path.rsplit("/", 1)[-1], []) if sizes[f] == size]

    def alike(f: str) -> int:
        return next((i for i, (a, b) in enumerate(zip(reversed(f.split("/")), reversed(path.split("/")))) if a != b), len(f.split("/")))
    return max(found, key=alike) if found else None


def _units(text: str) -> list[int] | None:
    """Posizione in unita' UTF-16 (quelle del browser) di ogni carattere; None se coincidono."""
    if max(text, default=" ") <= "\uffff":
        return None
    out, at = [], 0
    for c in text:
        out.append(at)
        at += 2 if c > "\uffff" else 1
    return [*out, at]


def read(folder: Path, repo: Path, files: list[str]) -> dict[str, dict]:
    """file -> {executed_lines, missing_lines}, anche per quelli che nessun test apre. Conta le righe che stanno in una funzione o al livello del file, senza vuote e commenti."""
    texts, runs = {}, {}
    for f in files:
        lang = languages.of(f)
        if f.endswith(EXTS) and ".min." not in f and not (lang and lang.is_test(f)) and (repo / f).is_file():
            texts[f] = (repo / f).read_bytes().decode("utf-8", errors="replace")
    sizes = {f: len(t.encode("utf-16-le")) // 2 for f, t in texts.items()}
    by_name: dict[str, list[str]] = {}
    for f in texts:
        by_name.setdefault(f.rsplit("/", 1)[-1], []).append(f)
    for p in sorted(folder.glob("*.json")):
        try:
            scripts = json.loads(p.read_text(encoding="utf-8"))["result"]
        except (OSError, ValueError, KeyError):
            continue
        for s in scripts:
            size = max((r["endOffset"] for fn in s["functions"] for r in fn["ranges"]), default=0)
            f = _file_of(s["url"], repo, by_name, size, sizes)
            if f is None:
                continue
            ran = bytearray(size)
            for fn in sorted(s["functions"], key=lambda x: x["ranges"][0]["startOffset"] - x["ranges"][0]["endOffset"]):          # da quella che contiene le altre alla piu' piccola
                for r in fn["ranges"]:
                    ran[r["startOffset"]:r["endOffset"]] = (b"\1" if r["count"] else b"\0") * (r["endOffset"] - r["startOffset"])
            old = runs.get(f)
            runs[f] = ran if old is None else bytearray((int.from_bytes(old, "big") | int.from_bytes(ran, "big")).to_bytes(size, "big"))
    out = {}
    for f, text in texts.items():
        at, ran, done, left, here = _units(text), runs.get(f), [], [], 0
        skip = _comments(text, f)
        for n, row in enumerate(text.split("\n"), 1):
            first = here + len(row) - len(row.lstrip())
            here += len(row) + 1
            if not row.strip() or n in skip or re.fullmatch(r"[\s{}()\[\];,]*", row):
                continue
            (done if ran is not None and any(ran[(at[first] if at else first):(at[first + len(row.strip())] if at else first + len(row.strip()))]) else left).append(n)
        out[f] = {"executed_lines": done, "missing_lines": left}
    return out


def _comments(text: str, rel: str) -> set[int]:
    lang, out = languages.of(rel), set()
    root = lang.tree(text, Path(rel).suffix.lower()) if lang else None
    stack = [root] if root is not None else []
    rows = text.split("\n")
    while stack:
        n = stack.pop()
        if "comment" in n.type:
            a, b = n.start_point[0], n.end_point[0]
            out |= {i + 1 for i in range(a, b + 1) if i > a or not rows[a].encode("utf-8")[:n.start_point[1]].strip()}
        else:
            stack.extend(n.children)
    return out
