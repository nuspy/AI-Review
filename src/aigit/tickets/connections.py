"""Collegamenti ai sistemi di ticket. Le credenziali stanno FUORI dal repository, in `%LOCALAPPDATA%/aigit/tickets.json`
(o `~/.config/aigit/tickets.json`), mai in `.aigit/config.yml`; il progetto indica solo il NOME del collegamento."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .base import TicketError, TicketProvider

SECRET_KEYS = ("token", "password")


def store_path() -> Path:
    env = os.environ.get("AIGIT_TICKETS_FILE")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".config"
    return root / "aigit" / "tickets.json"


def load_all() -> dict[str, dict]:
    p = store_path()
    if not p.exists():
        return {}
    try:
        return dict(json.loads(p.read_text(encoding="utf-8")).get("connections", {}))
    except (OSError, ValueError) as e:
        raise TicketError(f"{p}: file dei collegamenti non leggibile ({e})") from e


def _write(conns: dict[str, dict]) -> None:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"connections": conns}, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def save(name: str, conn: dict) -> None:
    conns = load_all()
    conns[name] = conn
    _write(conns)


def remove(name: str) -> bool:
    conns = load_all()
    if name not in conns:
        return False
    del conns[name]
    _write(conns)
    return True


def public(conn: dict) -> dict:
    """Il collegamento senza segreti, per stamparlo o mostrarlo nella GUI."""
    out = {k: v for k, v in conn.items() if k not in SECRET_KEYS}
    for k in SECRET_KEYS:
        if conn.get(k):
            out[k] = "***"
    return out


def open_provider(name: str, conns: dict[str, dict] | None = None) -> TicketProvider:
    conns = load_all() if conns is None else conns
    if name not in conns:
        known = ", ".join(sorted(conns)) or "nessuno"
        raise TicketError(f"collegamento «{name}» sconosciuto (collegamenti: {known}); crealo con `aigit ticket connect`")
    conn = conns[name]
    kind = conn.get("type", "jira")
    if kind == "jira":
        from .jira import JiraProvider
        return JiraProvider(conn)
    if kind == "github":
        from .github import GithubProvider
        return GithubProvider(conn)
    if kind == "gitlab":
        from .gitlab import GitlabProvider
        return GitlabProvider(conn)
    if kind == "linear":
        from .linear import LinearProvider
        return LinearProvider(conn)
    if kind == "azure":
        from .azure import AzureProvider
        return AzureProvider(conn)
    if kind == "youtrack":
        from .youtrack import YoutrackProvider
        return YoutrackProvider(conn)
    if kind == "fake":
        from .fake import FakeTicketProvider
        return FakeTicketProvider(path=conn.get("path") or None)
    raise TicketError(f"tipo di sistema «{kind}» non supportato (jira | github | gitlab | linear | azure | youtrack | fake)")


def provider_for_project(cfg: dict) -> TicketProvider | None:
    """Il sistema di ticket del progetto, o None se non e' configurato."""
    t = cfg.get("tickets", {})
    if not t.get("enabled") or not t.get("connection"):
        return None
    return open_provider(t["connection"])
