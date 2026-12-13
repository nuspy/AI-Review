"""Aiuti per gli analizzatori che lavorano su un progetto intero (modulo Go, crate Rust, .csproj, pacchetto npm)."""
from __future__ import annotations

from pathlib import Path

from ..models import Finding
from ..scope import Scope


def roots(scope: Scope, exts: tuple[str, ...], markers: tuple[str, ...]) -> dict[Path, list[str]]:
    """Radice del progetto (la cartella piu' vicina con uno dei `markers`, anche con * come *.csproj) -> file dello scope."""
    repo = scope.repo.resolve()
    out: dict[Path, list[str]] = {}
    for f in scope.files:
        if not f.lower().endswith(exts):
            continue
        d = (repo / f).parent
        while True:
            if any(next(d.glob(m), None) is not None for m in markers):
                out.setdefault(d, []).append(f)
                break
            if d == repo or repo not in d.parents:
                break
            d = d.parent
    return out


def rel(path: str, base: Path, repo: Path) -> str | None:
    """Percorso stampato da uno strumento (relativo a `base` oppure assoluto) -> percorso relativo al repository, o None se e' fuori."""
    p = Path(path)
    if not p.is_absolute():
        p = base / p
    try:
        return p.resolve().relative_to(repo.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def only_scope(findings: list[Finding], scope: Scope) -> list[Finding]:
    """Gli strumenti di progetto vedono tutto: si tengono i finding dei file dello scope, senza doppioni."""
    wanted, seen, out = set(scope.files), set(), []
    for f in findings:
        key = (f.source, f.rule_id, f.file, f.line_start, f.message)
        if f.file in wanted and key not in seen:
            seen.add(key)
            out.append(f)
    return out
