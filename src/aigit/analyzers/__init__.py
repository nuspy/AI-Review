"""Registro degli analizzatori deterministici disponibili."""
from __future__ import annotations

from ..detect import languages
from ..scope import Scope
from .base import Analyzer
from .python_tools import Bandit, Ruff
from .secrets import Gitleaks

REGISTRY: dict[str, type[Analyzer]] = {c.name: c for c in (Ruff, Bandit, Gitleaks)}


def select(config: dict, scope: Scope) -> list[Analyzer]:
    langs = languages(scope.repo, scope.files)
    chosen = []
    for name, cls in REGISTRY.items():
        opts = config.get("analyzers", {}).get(name, {})
        if opts.get("enabled", True):
            a = cls(opts)
            if a.applies(langs):
                chosen.append(a)
    return chosen
