"""Le funzioni che nessuno chiama e le strutture ripetute, come elenco: con la spiegazione del modello, dove sono oggi e la modifica proposta.

Valgono finche' una review di quei file non le trova piu': non dipendono dall'ultima review, che puo' aver guardato altro.
"""
from __future__ import annotations

from pathlib import Path

from . import changes
from .llm.orphans import VERDICTS
from .analyzers.patterns import TITLES
from .models import Severity
from .places import GONE, Finder

TOPICS = {"orphans": ("orphans",), "patterns": ("patterns", "llm:patterns")}


def _row(store, finder: Finder, p, f: dict) -> dict:
    from . import index
    at = index.where(store, finder, p["fingerprint"])
    ex = f["extra"]
    o, g = ex.get("orphan"), ex.get("pattern")
    fx = store.fixes_of(p["fingerprint"])
    out = {"problem": p["id"], "finding": f["id"], "fingerprint": p["fingerprint"], "source": p["source"], "severity": Severity(f["severity"]).label, "status": f["status"],
           "file": at.file if at else p["file"], "line": at.start if at else p["line_start"], "symbol": ex.get("symbol") or p["symbol"], "message": f["message"],
           "gone": bool(at and at.state == GONE), "fix": {"id": fx[0]["id"], "status": fx[0]["status"], "verification": fx[0]["verification"]} if fx else None}
    if o:
        out |= {"lines": o["lines"], "tests": o["tests"], "history": o.get("history"), "candidates": o["candidates"], "answer": o.get("answer"),
                "verdict": VERDICTS[o["answer"]["verdict"]] if o.get("answer") else ""}
    elif g and "kind" in g:
        out |= {"kind": g["kind"], "title": TITLES[g["kind"]], "about": g["about"], "places": g["places"], "answer": g.get("answer"),
                "lines": sum(x["end"] - x["start"] + 1 for x in g["places"])}
    else:                                          # un pattern che manca, visto dal modello leggendo il codice (lente «patterns»)
        out |= {"kind": "read", "title": "pattern consigliato leggendo il codice", "about": "", "places": [], "lines": (f["line_end"] or 0) - (f["line_start"] or 0) + 1,
                "answer": {"worth": True, "pattern": str((g or {}).get("nome") or ""), "what": f["message"], "plan": ex.get("suggestion", ""), "why": f.get("evidence") or ""}}
    return out


def listing(store, repo: Path, topic: str, file: str = "", every: bool = False) -> list[dict]:
    """Le piu' utili prima. Senza `every` mancano quelle che il modello ha detto di lasciare come sono e quelle chiuse dalla persona."""
    changes.sync(store, repo)
    finder, out = Finder(repo), []
    for p in store.problems():
        if p["source"] not in TOPICS[topic]:
            continue
        f = store.finding_by_fp(p["fingerprint"])
        if f is None:
            continue
        r = _row(store, finder, p, f)
        keep = r["status"] == "open" and not (r["answer"] and (r["answer"].get("worth") is False or r["answer"].get("verdict") == "called"))
        if (every or keep) and (not file or file in r["file"] or any(file in x["file"] for x in r.get("places") or [])):
            out.append(r)
    rank = {"lost": 0, "never_connected": 1, "replaced": 2, "leftover": 3, "called": 4}
    return sorted(out, key=lambda r: (rank.get((r["answer"] or {}).get("verdict", ""), 2) if topic == "orphans" else -Severity.parse(r["severity"]), -r["lines"], r["file"]))


def only(cfg: dict, topic: str, deep: bool = False) -> dict:
    """La configurazione di una review che cerca solo questo. `deep`: il modello legge anche ogni pezzo di codice con la lente dei pattern."""
    return {**cfg, "search": topic, "deps": {**cfg["deps"], "enabled": False}, "spec": {**cfg["spec"], "enabled": False}, "tickets": {**cfg.get("tickets", {}), "enabled": False},
            "analyzers": {n: {**a, "enabled": n == topic} for n, a in cfg["analyzers"].items()}, "report": {**cfg.get("report", {}), "enabled": False},
            "llm": {**cfg["llm"], "triage": False, "lenses": ["patterns"] if deep and topic == "patterns" else []}}
