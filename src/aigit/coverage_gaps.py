"""Cosa i test non eseguono, tenuto da parte dopo ogni misura (`.aigit/coverage.json`): per cartella, per file e per funzione."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .places import digest, read

FILE = Path(".aigit") / "coverage.json"


def save(repo: Path, data: dict) -> None:
    """`data`: il JSON di `coverage json`."""
    files = {}
    for name, v in (data.get("files") or {}).items():
        rel = name.replace("\\", "/")
        files[rel] = {"covered": len(v.get("executed_lines") or []), "missing": sorted(v.get("missing_lines") or []), "sha": digest(read(repo, rel) or "")}
    (repo / FILE).parent.mkdir(parents=True, exist_ok=True)
    (repo / FILE).write_text(json.dumps({"at": time.time(), "files": files}), encoding="utf-8")


def load(repo: Path) -> dict | None:
    try:
        return json.loads((repo / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def missing_in(repo: Path, rel: str, start: int, end: int, data: dict | None = None) -> list[int]:
    """Le righe non eseguite tra `start` e `end`; [] se il file e' cambiato dopo la misura."""
    f = ((data or load(repo) or {}).get("files") or {}).get(rel)
    if not f or digest(read(repo, rel) or "") != f["sha"]:
        return []
    return [n for n in f["missing"] if start <= n <= end]


def _percent(covered: int, missing: int) -> float:
    return round(100 * covered / (covered + missing), 1) if covered + missing else 100.0


def overview(repo: Path, top: int = 30, file: str = "") -> dict:
    """Totale, cartelle, file e le funzioni con piu' righe mai eseguite. {} se la copertura non e' mai stata misurata."""
    from .graph import _scan
    data = load(repo)
    if data is None:
        return {}
    files = {k: v for k, v in data["files"].items() if file in k}
    folders: dict[str, list[int]] = {}
    for rel, v in files.items():
        slot = folders.setdefault(rel.rpartition("/")[0] or ".", [0, 0])
        slot[0] += v["covered"]
        slot[1] += len(v["missing"])
    changed = sorted(rel for rel, v in files.items() if digest(read(repo, rel) or "") != v["sha"])
    functions = []
    for rel, v in files.items():
        if rel in changed or not v["missing"]:
            continue
        last = 0
        for s in _scan(rel, read(repo, rel) or "").symbols:
            if s.kind not in ("function", "method") or s.end <= last:              # una funzione dentro un'altra conta con quella
                continue
            last = s.end
            lines = [n for n in v["missing"] if s.start <= n <= s.end]
            if lines:
                functions.append({"file": rel, "symbol": s.qualified, "start": s.start, "end": s.end, "never_run": len(lines), "of": s.end - s.start + 1})
    functions.sort(key=lambda x: (-x["never_run"], x["file"], x["start"]))
    row = lambda name, a, b: {"name": name, "percent": _percent(a, b), "covered": a, "never_run": b}                       # noqa: E731
    return {"measured": data["at"], "percent": _percent(sum(v["covered"] for v in files.values()), sum(len(v["missing"]) for v in files.values())),
            "folders": sorted((row(k, *v) for k, v in folders.items()), key=lambda r: -r["never_run"]),
            "files": sorted((row(k, v["covered"], len(v["missing"])) for k, v in files.items()), key=lambda r: -r["never_run"])[:top],
            "functions": functions[:top], "functions_total": len(functions), "changed_since": changed}
