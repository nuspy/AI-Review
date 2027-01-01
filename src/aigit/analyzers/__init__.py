"""Registro degli analizzatori deterministici disponibili."""
from __future__ import annotations

from ..detect import languages
from ..scope import Scope
from .base import Analyzer
from .coverage_tool import Coverage
from .dotnet_tools import Dotnet
from .go_tools import Gosec, GoVet, Staticcheck
from .java_tools import Pmd
from .js_tools import Eslint
from .orphans import Orphans
from .patterns import Patterns
from .python_tools import Bandit, Ruff
from .rust_tools import Clippy
from .secrets import Gitleaks
from .semgrep import Semgrep

REGISTRY: dict[str, type[Analyzer]] = {c.name: c for c in (
    Ruff, Bandit, Gitleaks, GoVet, Staticcheck, Gosec, Clippy, Dotnet, Eslint, Pmd, Semgrep, Orphans, Patterns, Coverage)}


DYNAMIC = {"coverage"}            # eseguono il progetto: vengono dopo quelli che lo leggono soltanto


def select(config: dict, scope: Scope) -> list[Analyzer]:
    langs = languages(scope.repo, scope.files)
    chosen = []
    for name, cls in REGISTRY.items():
        opts = config.get("analyzers", {}).get(name, {})
        if opts.get("enabled", True):
            a = cls({"exclude": config.get("paths", {}).get("exclude", []), **opts})
            if a.applies(langs):
                chosen.append(a)
    return chosen
