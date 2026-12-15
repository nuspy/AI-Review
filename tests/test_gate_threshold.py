"""La soglia generale `gate.block_from` vale per gli analizzatori che non hanno la propria (difetto trovato dalla prova di accettazione)."""
from pathlib import Path

from aigit import config as cfgmod
from aigit.gate import is_blocking, threshold_for
from aigit.models import Finding, Severity


def _f(source, sev):
    f = Finding(source, "R1", "sicurezza", sev, "x", "a.py", 1, 1)
    f.on_changed_line = True
    return f


def test_the_general_threshold_applies_to_analyzers_without_their_own(tmp_path):
    cfg = cfgmod.load(tmp_path)
    assert threshold_for(_f("bandit", Severity.MEDIUM), cfg) == Severity.HIGH             # predefinito: invariato
    assert not is_blocking(_f("bandit", Severity.MEDIUM), cfg) and is_blocking(_f("bandit", Severity.HIGH), cfg)
    cfg["gate"]["block_from"] = "medium"
    assert is_blocking(_f("bandit", Severity.MEDIUM), cfg) and is_blocking(_f("ruff", Severity.MEDIUM), cfg)
    assert not is_blocking(_f("bandit", Severity.LOW), cfg)


def test_an_analyzer_threshold_still_wins_and_secrets_keep_their_lower_default(tmp_path):
    cfg = cfgmod.load(tmp_path)
    assert is_blocking(_f("gitleaks", Severity.MEDIUM), cfg)                                # i segreti bloccano gia' da «media»
    cfg["analyzers"]["ruff"]["blocking_from"] = "low"
    assert is_blocking(_f("ruff", Severity.LOW), cfg) and not is_blocking(_f("bandit", Severity.LOW), cfg)
