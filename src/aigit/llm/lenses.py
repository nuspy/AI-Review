"""Lenti di revisione: file Markdown con intestazione YAML. Quelle del progetto (`.aigit/lenses/`) sostituiscono le predefinite."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

BUILTIN = Path(__file__).resolve().parent.parent / "lenses"


@dataclass
class Lens:
    id: str
    name: str
    category: str
    body: str
    version: str = "1"
    max_severity: str = "high"
    blocking: bool = True
    languages: list[str] = field(default_factory=list)   # vuoto = tutti
    files: list[str] = field(default_factory=list)       # glob dei file a cui si applica; vuoto = tutti
    source: str = "predefinita"


def _parse(path: Path, source: str) -> Lens:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError(f"{path.name}: manca l'intestazione --- ... ---")
    _, head, body = text.split("---", 2)
    meta = yaml.safe_load(head) or {}
    for k in ("id", "name", "category"):
        if k not in meta:
            raise ValueError(f"{path.name}: manca «{k}» nell'intestazione")
    return Lens(str(meta["id"]), str(meta["name"]), str(meta["category"]), body.strip(), str(meta.get("version", "1")),
                str(meta.get("max_severity", "high")), bool(meta.get("blocking", True)),
                list(meta.get("languages") or []), files=list(meta.get("files") or []), source=source)


def load_lenses(repo: Path | None = None) -> dict[str, Lens]:
    out: dict[str, Lens] = {}
    for p in sorted(BUILTIN.glob("*.md")):
        lens = _parse(p, "predefinita")
        out[lens.id] = lens
    if repo and (repo / ".aigit" / "lenses").is_dir():
        for p in sorted((repo / ".aigit" / "lenses").glob("*.md")):
            lens = _parse(p, "progetto")
            out[lens.id] = lens
    return out
