"""I lavori lunghi (review, modifiche proposte, test da scrivere) in un processo loro, staccato: continuano se chi li ha avviati si chiude.

Li avviano e li seguono il server MCP e la GUI, dallo stesso posto: quello che ha avviato un agente si vede nella pagina e viceversa.
Stato in `.aigit/runs/<numero>/`: run.json, live.jsonl (i risultati appena pronti), out.json (la risposta del comando), err.txt, done.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .models import Severity

KINDS = {"review": "review", "fixes": "modifiche proposte", "tests": "test da scrivere", "bulk": "correzioni in blocco", "reread": "seconda lettura"}
_PROCS: dict[int, subprocess.Popen] = {}          # i figli di questo processo: senza poll() uno finito sembra vivo
NEW_GROUP = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}


class RunError(RuntimeError):
    """Detto com'e' a chi ha chiesto."""


def argv(repo: Path, *args: str) -> list[str]:
    return [sys.executable, "-X", "utf8", "-m", "aigit.cli", "--repo", str(repo), *args]


def _folder(repo: Path) -> Path:
    return repo / ".aigit" / "runs"


def folders(repo: Path) -> list[Path]:
    """Dal piu' vecchio."""
    top = _folder(repo)
    return sorted((d for d in top.glob("*") if d.name.isdigit() and (d / "run.json").is_file()), key=lambda d: int(d.name)) if top.is_dir() else []


def find(repo: Path, run: int | None = None) -> Path:
    if run is None:
        every = folders(repo)
        if not every:
            raise RunError("nessun lavoro avviato da qui")
        return every[-1]
    d = _folder(repo) / str(int(run))
    if not (d / "run.json").is_file():
        raise RunError(f"il lavoro {run} non esiste")
    return d


def _alive(pid: int) -> bool:
    if pid in _PROCS:
        return _PROCS[pid].poll() is None
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
        return f'"{pid}"' in out and "python" in out.lower()
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def running(repo: Path) -> Path | None:
    for d in reversed(folders(repo)):
        if not (d / "done").exists() and _alive(json.loads((d / "run.json").read_text(encoding="utf-8"))["pid"]):
            return d
    return None


def start(repo: Path, kind: str, scope: str, args: list[str], settings: dict | None = None) -> dict:
    """Avvia `aigit ARGS`, che deve accettare --json e --live."""
    busy = running(repo)
    if busy:
        meta = json.loads((busy / "run.json").read_text(encoding="utf-8"))
        raise RunError(f"il lavoro {busy.name} ({KINDS[meta.get('kind', 'review')]}, {meta['scope']}) e' ancora in corso: seguilo o fermalo")
    _folder(repo).mkdir(parents=True, exist_ok=True)
    n = 1 + max((int(d.name) for d in _folder(repo).glob("*") if d.name.isdigit()), default=0)
    d = _folder(repo) / str(n)
    d.mkdir()
    with open(d / "out.json", "wb") as out, open(d / "err.txt", "wb") as err:
        proc = subprocess.Popen(argv(repo, *args, "--json", "--live", str(d / "live.jsonl")), stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=repo, **NEW_GROUP)
    _PROCS[proc.pid] = proc
    (d / "run.json").write_text(json.dumps({"pid": proc.pid, "kind": kind, "scope": scope, "started": time.time(), "settings": settings or {}}), encoding="utf-8")
    return {"run": n, "kind": kind, "scope": scope, "state": "running"}


def _outcome(kind: str, res: dict) -> dict:
    if kind == "review":
        return {"review_id": res["review_id"], "blocked": res["blocked"], "findings_total": len(res["findings"]), "not_run": res["not_run"]}
    if kind == "fixes":
        return {"proposed": res["proposed"], "redone": res["redone"], "nothing_left": len(res["nothing_left"]), "failed": res["failed"], **({"stopped": res["stopped"]} if res.get("stopped") else {})}
    if kind == "reread":
        return {k: v for k, v in res.items() if k != "seconds"}
    if kind == "bulk":
        return {"found": res["found"], "ticked": res["ticked"], "unticked": len(res["unticked"]), "tried": res["tried"]}
    return {"tests": [p["id"] for p in res["proposals"] if p.get("id")], "notes": res["notes"]}


def state(d: Path) -> dict:
    meta = json.loads((d / "run.json").read_text(encoding="utf-8"))
    kind = meta.get("kind", "review")
    if not (d / "done").exists() and not _alive(meta["pid"]):
        try:
            res = json.loads((d / "out.json").read_text(encoding="utf-8"))
            end = {"state": "failed", "error": res["error"]} if "error" in res else {"state": "done", **_outcome(kind, res)}
        except (OSError, ValueError, KeyError):
            end = {"state": "failed", "error": (d / "err.txt").read_text(encoding="utf-8", errors="replace").strip()[-1500:] or "interrotto"}
        (d / "done").write_text(json.dumps({**end, "finished": time.time()}), encoding="utf-8")
    end = json.loads((d / "done").read_text(encoding="utf-8")) if (d / "done").exists() else {"state": "running"}
    return {"run": int(d.name), "kind": kind, "scope": meta["scope"], "started": meta["started"], **end}


def events(d: Path) -> list[dict]:
    try:
        raw = (d / "live.jsonl").read_bytes()
    except OSError:
        return []
    return [json.loads(line) for line in raw[:raw.rfind(b"\n") + 1].splitlines() if line.strip()]      # la riga ancora in scrittura si legge dopo


def stop(d: Path) -> dict:
    now = state(d)
    if now["state"] != "running":
        return now
    pid = json.loads((d / "run.json").read_text(encoding="utf-8"))["pid"]
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, stdin=subprocess.DEVNULL)
    else:
        os.killpg(pid, signal.SIGTERM)
    (d / "done").write_text(json.dumps({"state": "stopped", "finished": time.time()}), encoding="utf-8")
    return state(d)


# ---------------------------------------------------------------------------- i risultati, a pacchetti
def packet(e: dict, floor: int = 0) -> dict | None:
    """Un evento come lo riceve chi segue il lavoro; None se non porta niente da leggere."""
    what = e["event"]
    if what == "fix":
        return {"fix": e["fix"]} if e.get("fix") else {"not_fixed": e["problem"]} if e.get("problem") else None
    if what == "reread":
        return {"about": what, "file": e["file"], "symbol": e["symbol"], "judged": e["judged"], **({"why": e["why"]} if e.get("why") else {})}
    if what == "test":
        return {"test": e["test"]}
    if e.get("not_explained"):
        return {"about": what, "not_explained": e["not_explained"]}
    if what in ("unit", "orphan", "pattern"):
        got = [f for f in e.get("findings", []) if int(Severity.parse(f["severity"])) >= floor]
        if got:
            return {**({} if what == "unit" else {"about": what}), **{k: v for k, v in {**e, "findings": got}.items() if k not in ("event", "at", "done", "total") and v not in (None, "", [], 0)}}
    return None


def progress(d: Path, after: int = 0, wait_s: float = 0, floor: int = 0, limit: int = 10) -> dict:
    """I pacchetti da `after` in poi, a che punto e' e quanto manca. Aspetta fino a `wait_s` che ci sia qualcosa di nuovo."""
    until = time.monotonic() + max(0.0, wait_s)
    while True:
        now = state(d)                                          # prima lo stato, poi gli eventi: cosi' gli ultimi non si perdono
        every = events(d)
        new: list[dict] = []
        at = max(0, int(after))
        while at < len(every) and len(new) < max(1, int(limit)):
            p = packet(every[at], floor)
            at += 1
            if p:
                new.append(p)
        if new or now["state"] != "running" or time.monotonic() >= until:
            break
        time.sleep(0.5)
    out: dict[str, Any] = {**now, "next": at, "more": at < len(every), "packets": new}
    notes = [e["text"] for e in every if e["event"] == "note"]
    if notes and now["state"] == "running":
        out["doing"] = notes[-1]
    tools = [{k: v for k, v in e.items() if k not in ("event", "at")} for e in every if e["event"] == "tool"]
    if tools:
        out["tools"] = tools
    for name, first, step, total in (("units", "start", "unit", "units"), ("changes", "fix_start", "fix", "changes"), ("tests_written", "test_start", "test", "tests")):
        begin = next((e for e in every if e["event"] == first), None)
        if begin is None:
            continue
        done = [e for e in every if e["event"] == step]
        out[name] = {"done": len(done), "total": begin[total], **({"left_out": begin["dropped"]} if "dropped" in begin else {})}
        if done and len(done) < begin[total] and now["state"] == "running":
            pace = (done[-1]["at"] - begin["at"]) / len(done)
            out[name]["minutes_left"] = round(pace * (begin[total] - len(done)) / 60, 1)
    begin, last = next((e for e in every if e["event"] == "reread_start"), None), next((e for e in reversed(every) if e["event"] == "reread"), None)
    if begin:
        out["reread"] = {"done": last["done"] if last else 0, "total": begin["findings"]}
        if last and last["done"] < begin["findings"] and now["state"] == "running":
            out["reread"]["minutes_left"] = round((last["at"] - begin["at"]) / last["done"] * (begin["findings"] - last["done"]) / 60, 1)
    return out


def redo_stale(repo: Path, cfg: dict, store) -> dict | None:
    """Rifa' in un lavoro a parte le proposte superate dal codice di oggi (fixes.redo); None se non ce ne sono o il modello non c'e'."""
    from .llm import LlmGateway
    if not cfg.get("fixes", {}).get("redo", True) or not any(r["status"] == "stale" for r in store.fixes()) or not LlmGateway(cfg, store).available("fix")[0]:
        return None
    return start(repo, "fixes", "proposte superate", ["fix", "all", "--only-redo"])
