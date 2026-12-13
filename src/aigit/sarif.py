"""Export SARIF 2.1.0: formato standard dei risultati di analisi (IDE, GitHub code scanning)."""
from __future__ import annotations

from .models import Severity

_LEVEL = {Severity.INFO: "note", Severity.LOW: "note", Severity.MEDIUM: "warning",
          Severity.HIGH: "error", Severity.CRITICAL: "error"}


def to_sarif(findings: list[dict]) -> dict:
    """`findings`: righe della tabella finding (dict) o dict equivalenti."""
    rules: dict[str, dict] = {}
    results = []
    for f in findings:
        rid = f"{f['source']}/{f['rule_id']}"
        rules.setdefault(rid, {"id": rid, "shortDescription": {"text": f["rule_id"]},
                               "properties": {"category": f["category"]}})
        res = {
            "ruleId": rid,
            "level": _LEVEL[Severity(f["severity"])],
            "message": {"text": f["message"]},
            "partialFingerprints": {"aigit/v1": f["fingerprint"]},
            "properties": {"severity": Severity(f["severity"]).label, "status": f["status"],
                           "blocking": bool(f.get("blocking"))},
        }
        if f.get("file"):
            loc = {"artifactLocation": {"uri": f["file"]}}
            if f.get("line_start"):
                loc["region"] = {"startLine": f["line_start"], "endLine": f.get("line_end") or f["line_start"]}
            res["locations"] = [{"physicalLocation": loc}]
        if f["status"] != "open":  # falso positivo / accettato: SARIF lo chiama «suppression»
            res["suppressions"] = [{"kind": "external", "status": "accepted", "justification": f["status"]}]
        results.append(res)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "aigit-review", "version": "0.1.0", "rules": list(rules.values())}},
                  "results": results}],
    }
