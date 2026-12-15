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
    return parse_text(path.read_text(encoding="utf-8"), path.name, source)


def parse_text(text: str, name: str = "lente", source: str = "progetto") -> Lens:
    """La lente scritta in `text`; ValueError con il motivo se l'intestazione o il corpo non vanno."""
    if not text.startswith("---") or text.count("---") < 2:
        raise ValueError(f"{name}: manca l'intestazione --- ... ---")
    _, head, body = text.split("---", 2)
    try:
        meta = yaml.safe_load(head) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"{name}: intestazione non valida ({e})") from e
    if not isinstance(meta, dict):
        raise ValueError(f"{name}: l'intestazione deve essere un elenco chiave: valore")
    for k in ("id", "name", "category"):
        if k not in meta:
            raise ValueError(f"{name}: manca «{k}» nell'intestazione")
    if not body.strip():
        raise ValueError(f"{name}: il testo della lente e' vuoto")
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
