"""Orchestrazione di una review: analizzatori deterministici + librerie -> archivio -> gate."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import analyzers as az
from . import gate, gitutil, report
from .detect import languages
from .llm import LlmGateway
from .llm.stage import run_stage
from .deps import check_dependencies, inventory
from .deps.checker import to_findings
from .models import AnalyzerRun, Finding
from .scope import Scope
from .store import Store

STEPS = ("static", "tests", "model")
_MANIFEST_NAMES = ("requirements", "poetry.lock", "uv.lock", "Cargo.lock", "package-lock.json", "pom.xml",
                   "packages.lock.json", ".csproj", "go.mod")


@dataclass
class Outcome:
    review_id: int
    scope: Scope
    findings: list[Finding] = field(default_factory=list)
    blocking: list[Finding] = field(default_factory=list)
    runs: list[AnalyzerRun] = field(default_factory=list)
    dep_summary: dict = field(default_factory=dict)
    report_path: Path | None = None
    report_error: str = ""
    llm: dict = field(default_factory=dict)
    tickets: object = None            # TicketResult quando i ticket sono attivi

    @property
    def blocked(self) -> bool:
        return bool(self.blocking)


def _line_text(repo: Path, f: Finding, cache: dict[str, list[str]]) -> str:
    if not f.file or not f.line_start:
        return ""
    if f.file not in cache:
        try:
            cache[f.file] = (repo / f.file).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            cache[f.file] = []
    ls = cache[f.file]
    return ls[f.line_start - 1] if 0 < f.line_start <= len(ls) else ""


def run_review(store: Store, scope: Scope, cfg: dict, recheck_deps: bool = False,
               with_deps: bool = True, dep_mode: str | None = None, with_llm: bool = True,
               llm_transport=None, progress=None, on_event=None, steps=STEPS) -> Outcome:
    """`progress(testo)`: chiamata a ogni fase (per la GUI); un suo errore non ferma la review.
    `steps`: quali dei tre livelli eseguire, sempre in quest'ordine: gli strumenti statici e le librerie, i test, il modello. Senza gli statici il
    modello riceve quelli dell'ultima review che li ha eseguiti.
    `on_event(dict)`: i risultati del modello appena arrivano (llm/stage.py)."""
    bad = set(steps) - set(STEPS)
    if bad or not steps:
        raise ValueError(f"passi sconosciuti: {', '.join(sorted(bad)) or 'nessuno'} (sono: {', '.join(STEPS)})")

    def note(msg: str) -> None:
        if progress:
            try:
                progress(msg)
            except Exception:  # noqa: BLE001
                pass

    if dep_mode:
        cfg = {**cfg, "deps": {**cfg["deps"], "mode": dep_mode}}
    rid = store.start_review(scope.label, scope.ref_range)
    out = Outcome(rid, scope)

    for a in az.select(cfg, scope):
        if ("tests" if a.name in az.DYNAMIC else "static") not in steps:
            continue
        note(f"analizzatore {a.name}")
        run = a.analyze(scope)
        out.runs.append(run)
        out.findings += run.findings

    if with_deps and "static" in steps and cfg["deps"].get("enabled", True):
        note("librerie")
        inv = inventory(scope.repo, exclude=tuple(cfg["paths"]["exclude"]))
        if inv:
            results = check_dependencies(store, inv, cfg, recheck=recheck_deps)
            changed = {f for f in scope.files if any(m in f for m in _MANIFEST_NAMES)} if scope.lines is not None else None
            out.findings += to_findings(results, changed)
            out.dep_summary = {
                "items": [{"ecosystem": r.dep.ecosystem, "name": r.dep.name, "version": r.dep.version,
                           "file": r.dep.file, "status": r.status, "from_cache": r.from_cache,
                           "checked_at": r.checked_at,
                           "vulns": [{"id": v["id"], "severity": v["severity"],
                                      "effective": v.get("effective", v["severity"]), "kev": v.get("kev", False)}
                                     for v in r.vulns]} for r in results],
                "total": len(results),
                "vulnerable": sum(1 for r in results if r.status == "vulnerable"),
                "unverified": sum(1 for r in results if r.status in ("unverified", "error")),
                "from_cache": sum(1 for r in results if r.from_cache),
            }

    llm_mode = cfg["gate"].get("llm_mode", "advisory")
    unreachable_block = None
    if "model" not in steps:
        with_llm = False
    if with_llm and llm_mode != "off":
        note("controllo con il modello")
        known = out.findings if "static" in steps else out.findings + store.last_static(scope.files)
        try:
            gw = LlmGateway(cfg, store, transport=llm_transport)
            stage = run_stage(store, gw, cfg, scope, known, rid, on_event=on_event)
            out.findings += stage.findings
            out.llm = {**stage.summary, "mode": llm_mode, "gateway": gw.summary()}
            if stage.unreachable:
                out.llm["unreachable"] = stage.unreachable
                if cfg["gate"].get("llm_unreachable") == "closed":
                    unreachable_block = Finding("aigit", "llm-unreachable", "tooling", gate.Severity.HIGH,
                                                f"modello non raggiungibile: {stage.unreachable[:200]}")
        except Exception as e:  # un difetto dello stadio LLM non deve fermare ne' cambiare il gate deterministico
            out.llm = {"enabled": False, "mode": llm_mode, "skipped": f"errore interno: {type(e).__name__}: {e}"}

    out.tickets = None
    if cfg.get("tickets", {}).get("enabled"):
        note("ticket")
        from .tickets import stage as ticketstage
        tgw = None
        if with_llm and llm_mode != "off":
            try:
                tgw = LlmGateway(cfg, store, transport=llm_transport)
            except Exception:  # noqa: BLE001
                tgw = None
        out.tickets = ticketstage.run(store, cfg, scope, rid, tgw)
        out.findings += out.tickets.findings

    note("stato dei finding e gate")
    cache: dict[str, list[str]] = {}
    for f in out.findings:
        if not f.fingerprint:
            f.compute_fingerprint(_line_text(scope.repo, f, cache))
        # stato per fingerprint (falso positivo, rinvio, debito) PRIMA di decidere se blocca
        st = store.finding_state(f.fingerprint)
        if st:
            f.status = st["status"]
        blocking = gate.is_blocking(f, cfg)
        store.add_finding(rid, f, blocking)
        if blocking:
            out.blocking.append(f)
    if unreachable_block:
        out.blocking.append(unreachable_block)
    if cfg["gate"].get("fail_on_tool_missing"):
        missing = [r.name for r in out.runs if not r.available]
        if missing:
            out.blocking.append(Finding("aigit", "tool-missing", "tooling", gate.Severity.HIGH,
                                        f"strumenti mancanti: {', '.join(missing)}"))
    def _state(r: AnalyzerRun) -> str:
        return "skipped" if not r.available else "error" if r.error else "ok"

    store.finish_review(rid, out.blocked, {
        "findings": len(out.findings), "blocking": len(out.blocking), "deps": out.dep_summary, "llm": out.llm,
        "analyzers": {r.name: {"state": _state(r), "findings": len(r.findings),
                               "reason": r.skipped_reason or r.error, "seconds": round(r.duration_s, 2)}
                      for r in out.runs},
        "steps": [s for s in STEPS if s in steps],
        "scope": {"kind": scope.kind, "label": scope.label, "spec": scope.spec, "files": scope.files},
        "languages": sorted(languages(scope.repo, scope.files)),
        "branch": gitutil.current_branch(scope.repo),
        "head": gitutil.git(scope.repo, "rev-parse", "HEAD", check=False).strip(),
        "tickets": out.tickets.summary() if out.tickets else {}})
    if out.tickets and out.tickets.enabled:
        from .tickets import stage as ticketstage
        ticketstage.plan_actions(store, cfg, scope, rid, out.tickets, out.blocked, finding_rows(store, rid))
        store.update_summary(rid, tickets=out.tickets.summary())
    if cfg.get("report", {}).get("enabled", True):
        note("documento")
        try:                                   # un errore del documento non deve mai cambiare l'esito del gate
            out.report_path = report.generate(store, rid, cfg)
            store.update_summary(rid, report=str(out.report_path))
            for fmt in cfg.get("report", {}).get("auto_export", []):
                from .report import export as exp
                exp.export(store, rid, cfg, fmt)
        except Exception as e:
            out.report_error = f"{type(e).__name__}: {e}"
    return out


def finding_rows(store: Store, review_id: int) -> list[dict]:
    return [dict(r) | {"extra": json.loads(r["extra"] or "{}")} for r in store.findings(review_id)]
