"""Rileggere le segnalazioni gia' trovate: il modello segue il caso di ognuna nel codice di oggi, conferma quelle vere e mette da parte i falsi allarmi con il motivo.

Serve per quelle che nessuno ha ancora giudicato, comprese le piccole: cosi' ogni segnalazione finisce corretta o scartata, e non torna alla prossima analisi."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import focus, gitutil, index
from .graph import CodeGraph
from .llm import stage
from .llm.gateway import LlmBadResponse, LlmUnavailable
from .llm.redact import is_sensitive_file, redact
from .llm.units import build_units
from .models import STATUS_ACCEPTED, STATUS_FALSE_POSITIVE, STATUS_FIXED, STATUS_OPEN, Severity
from .places import GONE, Finder


def unread(f: dict) -> bool:
    judge = f["extra"].get("judge") or {}
    return judge.get("checked") != "one" or not judge.get("work")


def waiting(store, *, min_severity: str = "info", again: bool = False, fingerprints: list[str] | None = None) -> list[dict]:
    """Le segnalazioni aperte del modello che nessuno ha ancora guardato da sole (con `again` tutte)."""
    floor, out = int(Severity.parse(min_severity)), []
    for p in store.problems():
        if not p["source"].startswith("llm:"):
            continue
        f = store.finding_by_fp(p["fingerprint"])
        if f is None or f["status"] != STATUS_OPEN or f["severity"] < floor or not (again or fingerprints) and not unread(f):
            continue
        if fingerprints and not any(p["fingerprint"].startswith(x) for x in fingerprints):
            continue
        out.append(f)
    return out


def reread(store, gw, cfg: dict, repo: Path, rows: list[dict], on_event=None, stop=lambda: False) -> dict:
    """Una domanda per segnalazione (senza `llm.focus` una per pezzo di codice). Torna quante confermate, scartate, incerte, sparite."""
    ok, why = gw.available("judge")
    if not ok:
        raise LlmUnavailable(why)
    tell = on_event or (lambda _e: None)
    lcfg, lock = cfg["llm"], threading.Lock()
    graph = CodeGraph.build(repo, gitutil.tracked_files(repo), cfg["paths"]["exclude"])
    about, finder = focus.about(cfg, repo), Finder(repo)
    out = {"confirmed": 0, "refuted": 0, "uncertain": 0, "gone": 0, "idle": 0, "failed": []}
    by_file: dict[str, list[tuple[dict, int, int]]] = {}
    for f in rows:
        place = index.where(store, finder, f["fingerprint"])
        if place is None or place.state == GONE or is_sensitive_file(place.file):
            out["gone"] += 1
            store.mark(f["fingerprint"], STATUS_FIXED, "il codice di cui parlava non c'e' piu'")
            continue
        by_file.setdefault(place.file, []).append((f, place.start, place.end))
    jobs = []
    for file, xs in sorted(by_file.items()):
        units, _ = build_units(repo, [file], {file: {a for _, a, _ in xs}}, max_lines=int(lcfg.get("max_unit_lines", 150)), max_units=10 ** 6)
        left, pieces = sorted(xs, key=lambda x: x[1]), []
        for u in sorted(units, key=lambda u: u.end - u.start):
            mine = [x for x in left if u.start <= x[1] <= u.end]
            left = [x for x in left if x not in mine]
            pieces += [(u, mine[i:i + 8]) for i in range(0, len(mine), 8)]
        if about is None:
            jobs += [[p] for p in pieces]
            continue
        size, seen = len((repo / file).read_text(encoding="utf-8", errors="replace").splitlines()), {}
        for u, mine in pieces:                     # gli errori che hanno davanti la stessa parte del file, uno dopo l'altro
            for x in mine:
                seen.setdefault(focus.window(x[1], x[2], size, int(lcfg.get("focus_lines", 400))), []).append((u, [x]))
        jobs += seen.values()
    jobs.sort(key=lambda job: -max(x[0]["severity"] for _, xs in job for x in xs))          # le piu' gravi per prime
    total = sum(len(xs) for job in jobs for _, xs in job)
    tell({"event": "reread_start", "findings": total})
    done = [0]
    silent = [0]
    around: dict[tuple, str] = {}                                                                  # il codice intorno a un pezzo, lo stesso per tutti i suoi errori

    def row(job) -> None:
        for piece in job:
            one(piece)

    def one(piece) -> None:
        u, xs = piece
        if stop() or silent[0] >= 3:
            return
        key = (u.file, u.start, u.end)
        if key not in around:
            around[key] = stage.related_code(graph, repo, cfg, u)
        related = around[key]
        claims = [{"topic": f["extra"].get("lens", ""), "start": a, "end": b, "severity": Severity(f["severity"]).label, "message": f["message"], "evidence": f.get("evidence") or ""} for f, a, b in xs]
        got, said = [], ""
        try:
            got = stage.verdicts(gw, cfg, repo, graph, about, u, claims, related, lambda t: redact(t)[0])
            silent[0] = 0
        except LlmUnavailable as e:
            said = str(e)
            silent[0] = 0 if isinstance(e, LlmBadResponse) else silent[0] + 1
        except Exception as e:                                     # un intoppo nostro su un pezzo non ferma gli altri; tre di fila si'
            said, silent[0] = f"{type(e).__name__}: {e}", silent[0] + 1
        with lock:
            rows_ = []
            for (f, a, _), j in zip(xs, got, strict=False):
                out[{"confirm": "confirmed", "refute": "refuted", "uncertain": "uncertain"}[j["verdict"]]] += 1
                store.judged(f["fingerprint"], j)
                if j["verdict"] == "refute":
                    store.mark(f["fingerprint"], STATUS_FALSE_POSITIVE, "falso allarme: " + j["reason"])
                elif focus.idle(j):
                    store.mark(f["fingerprint"], STATUS_ACCEPTED, "vera, ma correggerla non porta niente: " + (j.get("gain") or j["reason"]))
                    out["idle"] += 1
                rows_.append({"fingerprint": f["fingerprint"], "line": a, "message": f["message"][:300], "severity": j.get("severity") or Severity(f["severity"]).label, "verdict": j["verdict"], "reason": j["reason"], **{k: j[k] for k in ("effect", "restated", "gain", "work") if j.get(k)}})
            if said:
                out["failed"].append({"file": u.file, "line": u.start, "why": said})
            done[0] += len(xs)
            tell({"event": "reread", "done": done[0], "total": total, "file": u.file, "symbol": u.symbol, "judged": rows_, **({"why": said} if said else {})})
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, int(lcfg.get("workers", 1)))) as pool:
        list(pool.map(row, jobs))
    if silent[0] >= 3:
        out["stopped"] = out["failed"][-1]["why"]
    return {**out, "seconds": round(time.time() - t0)}
