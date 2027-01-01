"""Orchestrazione di una review: analizzatori deterministici + librerie -> archivio -> gate."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import analyzers as az
from . import changes, gate, gitutil, index, report
from .detect import languages
from .llm import LlmGateway
from .llm.gateway import LlmUnavailable
from .llm import explained, orphans as orphansmod, patterns as patternsmod
from .llm.stage import live_row, run_stage
from .deps import check_dependencies, inventory
from .deps.checker import to_findings
from .models import AnalyzerRun, Finding
from .scope import Scope
from .store import Store

STEPS = ("static", "tests", "model")                 # quelli di una review senza `steps`
ALL_STEPS = (*STEPS, "fixes")                       # fixes: una modifica proposta per ogni problema aperto, anche di review precedenti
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
    fixes: dict = field(default_factory=dict)
    tickets: object = None            # TicketResult quando i ticket sono attivi

    @property
    def blocked(self) -> bool:
        return bool(self.blocking)


def unfinished(llm: dict) -> str:
    """Perche' il modello non ha letto tutto, oppure "". Un limite, un errore o un server sparito non sono un esito buono."""
    if str(llm.get("skipped", "")).startswith("errore interno"):
        return f"il modello non ha controllato il codice ({llm['skipped']})"
    if llm.get("unreachable"):
        return "il modello ha smesso di rispondere: parte del codice non è stata letta"
    if llm.get("budget_exhausted"):
        return "raggiunto il limite di chiamate (llm.max_calls): parte del codice non è stata letta"
    if llm.get("units_failed"):
        return f"{llm['units_failed']} pezzi di codice non letti per un errore: {(llm.get('errors') or [''])[0]}"
    return ""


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
    `steps`: quali livelli eseguire, sempre in quest'ordine: gli strumenti statici e le librerie, i test, il modello, le modifiche proposte. Senza gli statici il
    modello riceve quelli dell'ultima review che li ha eseguiti.
    `on_event(dict)`: i risultati del modello appena arrivano (llm/stage.py)."""
    bad = set(steps) - set(ALL_STEPS)
    if bad or not steps:
        raise ValueError(f"passi sconosciuti: {', '.join(sorted(bad)) or 'nessuno'} (sono: {', '.join(ALL_STEPS)})")

    def tell(event: dict) -> None:
        if on_event:
            try:
                on_event(event)
            except Exception:  # noqa: BLE001
                pass

    def note(msg: str) -> None:
        tell({"event": "note", "text": msg})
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
        tell({"event": "tool", "name": a.name, "state": _state(run), "findings": len(run.findings), "seconds": round(run.duration_s, 1),
              "reason": run.skipped_reason or run.error or ""})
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
        if unfinished(out.llm):
            note("ATTENZIONE: " + unfinished(out.llm))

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
    index.track(store, scope.repo, out.findings, rid, {r.name for r in out.runs if r.available and not r.error}, scope.files)
    before = store.last_static(scope.files) if "static" not in steps and with_llm and llm_mode != "off" else []
    asked = (out.llm.get("gateway") or {}).get("calls", 0)
    for source, topic, doing in (("orphans", orphansmod.TOPIC, "funzioni che nessuno chiama: cosa fanno e chi fa già lo stesso"),
                                 ("patterns", patternsmod.TOPIC, "strutture ripetute: quale pattern le riunisce")):
        mine = [f for f in out.findings if f.source == source]
        explained.recall(store, scope.repo, topic, mine)
        if with_llm and llm_mode != "off":
            again = [f for f in before if f.source == source and not f.extra[topic.key].get("answer")]      # il modello da solo giudica ciò che la review statica ha trovato
            out.findings += again
            gw = LlmGateway(cfg, store, transport=llm_transport)
            if mine + again and gw.available("review")[0]:
                note(doing)
                out.llm[source] = explained.explain(gw, cfg, scope.repo, topic, mine + again, rid, on_event=on_event, live=live_row,
                                                        calls=int(cfg["llm"].get("max_calls", 80)) - asked)
                asked += gw.stats["calls"]
    for f in out.findings:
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
    store.finish_review(rid, out.blocked, {
        "findings": len(out.findings), "blocking": len(out.blocking), "deps": out.dep_summary, "llm": out.llm,
        "analyzers": {r.name: {"state": _state(r), "findings": len(r.findings),
                               "reason": r.skipped_reason or r.error, "seconds": round(r.duration_s, 2)}
                      for r in out.runs},
        "steps": [s for s in ALL_STEPS if s in steps],
        **({"search": cfg["search"]} if cfg.get("search") else {}),
        "scope": {"kind": scope.kind, "label": scope.label, "spec": scope.spec, "files": scope.files},
        "languages": sorted(languages(scope.repo, scope.files)),
        "branch": gitutil.current_branch(scope.repo),
        "head": gitutil.git(scope.repo, "rev-parse", "HEAD", check=False).strip(),
        "tickets": out.tickets.summary() if out.tickets else {}})
    if "fixes" in steps and llm_mode != "off":
        note("modifiche proposte")
        try:
            out.fixes = changes.solve(store, LlmGateway(cfg, store, transport=llm_transport), cfg, scope.repo, review_id=rid, progress=progress,
                                      on_event=on_event, min_severity=cfg["fixes"].get("min_severity", "low"))
        except LlmUnavailable as e:
            out.fixes = {"skipped": str(e)}
        store.update_summary(rid, fixes=out.fixes)
    else:
        changes.sync(store, scope.repo)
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


def _state(r: AnalyzerRun) -> str:
    return "skipped" if not r.available else "error" if r.error else "ok"


def finding_rows(store: Store, review_id: int) -> list[dict]:
    return [dict(r) | {"extra": json.loads(r["extra"] or "{}")} for r in store.findings(review_id)]
