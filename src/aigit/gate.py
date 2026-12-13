"""Regole di blocco: quali finding fermano il push. Soglie uguali per tutti i branch."""
from __future__ import annotations

from .models import Finding, Severity, STATUS_OPEN


def threshold_for(f: Finding, cfg: dict) -> Severity:
    if f.source == "deps":
        return Severity.parse(cfg["deps"].get("block_from", "high"))
    a = cfg.get("analyzers", {}).get(f.source, {})
    return Severity.parse(a.get("blocking_from", cfg["gate"]["block_from"]))


def is_blocking(f: Finding, cfg: dict) -> bool:
    if f.status != STATUS_OPEN:           # falso positivo, rischio accettato, rinviato, debito: mai bloccano
        return False
    if not f.on_changed_line and not cfg["gate"].get("block_preexisting", False):
        return False
    if f.source.startswith("llm:"):
        # i finding LLM bloccano solo se l'utente ha scelto llm_mode: blocking, con confidenza e lente che lo consentono
        if cfg["gate"].get("llm_mode", "advisory") != "blocking":
            return False
        lc = cfg["llm"]
        return (f.extra.get("lens_blocking", True) and f.confidence >= lc["min_confidence"]
                and f.severity >= Severity.parse(lc["block_from"]))
    tri = f.extra.get("llm_triage")
    if tri and cfg["llm"].get("triage_can_unblock") and tri.get("verdict") == "false_positive" \
            and tri.get("confidence", 0) >= 0.8:
        return False
    if f.source == "deps" and f.extra.get("kev") and cfg["deps"].get("block_if_kev", True):
        return True
    return f.severity >= threshold_for(f, cfg) and f.confidence >= cfg["gate"].get("min_confidence", 0.0)
