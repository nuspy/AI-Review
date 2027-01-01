"""Cosa analizzare: commit, intervallo, area di staging, cartella, modulo, tutto il progetto."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import gitutil

_SKIP_DIRS_DEFAULT = {".git", ".venv", "venv", "node_modules", "target", "build", "dist", "__pycache__", ".aigit"}


@dataclass
class Scope:
    kind: str                       # staged | range | commit | dir | module | all
    repo: Path
    label: str
    files: list[str] = field(default_factory=list)
    # None = nessun filtro per riga (scope "tutto"/"cartella": ogni riga conta come toccata)
    lines: dict[str, set[int]] | None = None
    ref_range: str = ""
    spec: str = ""            # come rilanciare lo stesso scope: `kind` o `kind:arg`
    uncovered: dict[str, set[int]] = field(default_factory=dict)      # righe che nessun test esegue (analizzatore coverage)

    def is_changed(self, file: str, line: int) -> bool:
        if self.lines is None:
            return True
        if file not in self.lines:
            return False
        return line == 0 or line in self.lines[file]


def _excluded(rel: str, exclude: list[str]) -> bool:
    parts = set(Path(rel).parts)
    return any(e in parts for e in exclude)


def build(repo: Path, kind: str, arg: str = "", exclude: list[str] | None = None) -> Scope:
    exclude = exclude or sorted(_SKIP_DIRS_DEFAULT)
    if kind == "staged":
        files, lines, rng, label = gitutil.changed_files(repo, staged=True), gitutil.changed_lines(repo, staged=True), "", "staged"
    elif kind == "range":
        files, lines, rng, label = gitutil.changed_files(repo, arg), gitutil.changed_lines(repo, arg), arg, f"range {arg}"
    elif kind == "commit":
        rng = f"{arg}^..{arg}"
        files, lines, label = gitutil.changed_files(repo, rng), gitutil.changed_lines(repo, rng), f"commit {arg[:10]}"
    elif kind in ("dir", "module"):
        root = repo.resolve()
        bases = []
        for name in filter(None, (a.strip() for a in arg.split(","))):
            base = (root / name).resolve()
            if not base.is_dir() or not base.is_relative_to(root):
                raise ValueError(f"cartella non trovata nel progetto: {name}")
            bases.append("" if base == root else base.relative_to(root).as_posix() + "/")
        if not bases:
            raise ValueError("indica almeno una cartella, es. dir:src,tools")
        files = [f for f in gitutil.tracked_files(repo) if f.startswith(tuple(bases))]
        lines, rng, label = None, "", f"{kind} {arg}"
    elif kind == "all":
        files, lines, rng, label = gitutil.tracked_files(repo), None, "", "tutto il progetto"
    else:
        raise ValueError(f"scope sconosciuto: {kind}")
    files = [f for f in files if not _excluded(f, exclude) and (repo / f).is_file()]
    if lines is not None:
        lines = {f: l for f, l in lines.items() if f in set(files)}
    return Scope(kind, repo, label, files, lines, rng, f"{kind}:{arg}" if arg else kind)
