"""Le modifiche proposte come insieme: quali problemi vanno risolti insieme, quali proposte valgono ancora, quali vanno rifatte.

Due problemi che toccano lo stesso codice non si correggono uno alla volta: la prima correzione toglierebbe di mezzo il codice che la seconda vuole cambiare.
Perciò i problemi con posti che si toccano (la stessa funzione, righe attaccate) diventano UNA modifica. Perché i gruppi non si allarghino senza fine c'è un
tetto di righe e di problemi: oltre, il gruppo resta diviso e le parti si trattano una dopo l'altra.
Per tutto il resto c'è `sync`: guarda com'è il codice adesso, chiunque l'abbia cambiato, e per ogni proposta aperta decide se vale ancora com'è, se si può
riportare sul codice nuovo senza modello (il suo pezzo si è solo spostato), o se va rifatta.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import fixes, index
from .llm.gateway import LlmBadResponse, LlmGateway, LlmUnavailable
from .models import STATUS_FALSE_POSITIVE, STATUS_OPEN, Severity
from .places import GONE, SAME, Finder, Place, changed_spans, digest, follow, merge

STATUS_IT = {"proposed": "proposta", "partial": "in parte", "stale": "da rifare", "applied": "applicata", "discarded": "rifiutata", "replaced": "sostituita", "obsolete": "non serve piu'"}
OPEN = ("proposed", "partial", "stale")


@contextmanager
def one_at_a_time(repo: Path):
    """Una sola scrittura per volta nel progetto, anche tra processi (GUI, riga di comando, agente). Il blocco cade da solo se il processo muore."""
    db = sqlite3.connect(repo / ".aigit" / "write.lock", isolation_level=None, timeout=900)
    try:
        db.execute("BEGIN EXCLUSIVE")
        yield
    finally:
        db.close()


# ---------------------------------------------------------------------------- il sensore
def _check(store, finder: Finder, row) -> dict:
    """Le colonne da cambiare nella riga della correzione perché dica il vero sul codice di oggi; {} se va bene così."""
    base, result, overrides = json.loads(row["base"]), json.loads(row["result"]), json.loads(row["overrides"])
    done = set(json.loads(row["applied_files"]))
    members = json.loads(row["members"])
    if not base:
        return {"status": "stale", "reason": "proposta senza la versione del codice su cui si basa"}

    def closed(fp: str) -> bool:
        p, state = store.problem(fp), store.finding_state(fp)
        return bool(p is not None and not p["alive"] or state and state["status"] != STATUS_OPEN)

    if members and not done and all(closed(fp) for fp in members):
        return {"status": "obsolete", "reason": "i suoi problemi sono già chiusi"}
    stale = lambda why: {"status": "stale", "reason": why}                                                    # noqa: E731
    seen, moved_seen, context_changed = json.loads(row["seen"]), [], False
    for file, sha, start, end, mine in seen:
        now = finder.read(file)
        if file in done:
            moved_seen.append([file, sha, start, end, mine])
            continue
        old = store.source(sha)
        a, b, state = follow(old, now, start, end) if now is not None else (0, 0, GONE)
        if state != SAME:
            if mine:
                return stale(f"il codice da correggere in {file} è {'sparito' if state == GONE else 'cambiato'}")
            context_changed = True
            if state == GONE:
                continue
        moved_seen.append([file, store.keep_source(now), a, b, mine])
    new_base, new_result, new_over, touched, all_there = {}, {}, {}, False, True
    for rel, sha in base.items():
        if rel in done:
            new_base[rel], new_result[rel] = sha, result[rel]
            continue
        now = finder.read(rel)
        mine = overrides.get(rel) if rel in overrides else store.source(result[rel])
        if sha is None:
            if now is not None and now != mine:
                return stale(f"{rel}, che la correzione vuole creare, ora esiste già")
            all_there &= now == mine
            new_base[rel], new_result[rel] = None, result[rel]
            continue
        if now is None:
            return stale(f"{rel} non c'è più")
        joined = merge(store.source(sha), mine, now)
        if joined is None:
            return stale(f"{rel} è cambiato nelle stesse righe")
        all_there &= joined == now
        touched |= digest(now) != sha
        new_base[rel], new_result[rel] = store.keep_source(now), result[rel]
        if rel in overrides:
            new_over[rel] = joined
        if digest(now) != sha:
            new_result[rel] = store.keep_source(joined)
    if all_there and not done:
        return {"status": "obsolete", "reason": "il codice è già così"}
    back = {"status": "partial" if done else "proposed", "reason": ""} if row["status"] == "stale" else {}
    if not touched and not context_changed:
        return back
    return {**back, "base": new_base, "result": new_result, "overrides": new_over, "seen": moved_seen, "recheck": 1}


def _false_alarms(store, row) -> dict | None:
    """Una proposta per un problema poi riconosciuto falso non serve piu'; se ne resta qualcuno vero, si riscrive per quelli. Una scritta dalla persona resta."""
    if row["status"] == "partial" or row["overrides"] != "{}":
        return None
    fps = json.loads(row["members"]) or [row["fingerprint"]]
    false = [s["note"] for fp in fps if (s := store.finding_state(fp)) and s["status"] == STATUS_FALSE_POSITIVE]
    if not false:
        return None
    return {"status": "obsolete", "reason": false[0][:300]} if len(false) == len(fps) else {"status": "stale", "reason": f"{len(false)} dei suoi {len(fps)} problemi sono falsi allarmi"}


def sync(store, repo: Path) -> dict[int, str]:
    """Confronta le proposte aperte con il codice di oggi. Torna ciò che è cambiato: id -> nuovo stato («moved» = riportata sul codice nuovo).
    Nessun modello: costa la lettura dei file."""
    finder, out = Finder(repo), {}
    for row in store.db.execute(f"SELECT * FROM fix WHERE status IN ({','.join('?' * len(OPEN))})", OPEN).fetchall():
        try:
            cols = _check(store, finder, row)
        except ValueError as e:
            cols = {"status": "stale", "reason": str(e)}
        cols = _false_alarms(store, row) or cols
        if not cols or all(k in row.keys() and row[k] == v for k, v in cols.items()):
            continue
        store.update_fix(row["id"], **cols)
        if "base" in cols:
            fixes.refresh_diff(store, repo, row["id"])
        out[row["id"]] = cols.get("status") or "moved"
    return out


# ---------------------------------------------------------------------------- quali problemi insieme
@dataclass
class Group:
    members: list[dict]                       # righe di finding
    places: list[Place] = field(default_factory=list)
    beside: bool = False                      # tocca un gruppo a cui non si e' unito per il tetto

    @property
    def lines(self) -> int:
        return sum(len(s) for s in _rows(self.places).values())

    @property
    def severity(self) -> int:
        return max(m["severity"] for m in self.members)


def _rows(places: list[Place]) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for p in places:
        out.setdefault(p.file, set()).update(range(p.start, p.end + 1))
    return out


def areas(store, finder: Finder, symbols: dict, f: dict, largest: int) -> list[Place]:
    """Il codice che una correzione di `f` toccherà: le funzioni che contengono i suoi posti, o le righe se la funzione è enorme. [] = non è codice."""
    at = index.where(store, finder, f["fingerprint"])
    if at is None or at.state == GONE:
        return []
    spots = [at]
    for p in (f.get("extra") or {}).get("places") or []:
        if p.get("file") and p.get("start") and finder.read(p["file"]) is not None:
            spots.append(Place(p["file"], int(p["start"]), int(p.get("end") or p["start"])))
    out = []
    for s in spots:
        box = index.enclosing(index.symbols_of(finder, symbols, s.file), s.start, s.end, largest)
        out.append(Place(s.file, box.start, box.end) if box else s)
    return out


def group(store, repo: Path, rows: list[dict], cfg: dict) -> list[Group]:
    """I problemi divisi in modifiche: insieme quelli che toccano lo stesso codice, fino al tetto. Prima i più vicini, così il taglio cade dove il legame è più debole."""
    fcfg = cfg.get("fixes", {})
    gap, most_lines, most = int(fcfg.get("join_gap", 0)), int(fcfg.get("join_max_lines", 400)), int(fcfg.get("join_max_problems", 12))
    finder, symbols = Finder(repo), {}
    groups: list[Group] = []
    for f in rows:
        at = areas(store, finder, symbols, f, int(cfg["llm"].get("max_unit_lines", 150)))
        if at:
            groups.append(Group([f], at))
    home = list(range(len(groups)))

    def root(i: int) -> int:
        while home[i] != i:
            home[i] = home[home[i]]
            i = home[i]
        return i

    spans = sorted((p.file, p.start, p.end, i) for i, g in enumerate(groups) for p in g.places)
    links = []
    for n, (file, _start, end, i) in enumerate(spans):
        for file2, start2, end2, k in spans[n + 1:]:
            if file2 != file or start2 > end + gap + 1:
                break
            if k != i:
                links.append((start2 - min(end, end2), i, k))               # negativo = si sovrappongono, tanto di piu' quanto piu' negativo
    for _, i, k in sorted(links):
        a, b = root(i), root(k)
        if a == b:
            continue
        joined = Group(groups[a].members + groups[b].members, groups[a].places + groups[b].places, groups[a].beside or groups[b].beside)
        if len(joined.members) > most or joined.lines > most_lines:
            groups[a].beside = groups[b].beside = True
            continue
        groups[a], home[b] = joined, a
    out = [groups[i] for i in range(len(groups)) if root(i) == i]
    return sorted(out, key=lambda g: (-g.severity, g.places[0].file, g.places[0].start))


def pending(store, cfg: dict, *, min_severity: str = "low", fingerprints: list[str] | None = None, again: bool = False) -> list[dict]:
    """I problemi aperti senza una proposta in vigore. Uno la cui proposta è stata rifiutata non torna da solo, solo con `again` o se è nominato."""
    floor, out = int(Severity.parse(min_severity)), []
    for p in store.problems():
        f = store.finding_by_fp(p["fingerprint"])
        if f is None or f["status"] != STATUS_OPEN or f["severity"] < floor and not fingerprints:
            continue
        if fingerprints and not any(p["fingerprint"].startswith(x) for x in fingerprints):
            continue
        if any(r["status"] in OPEN or r["status"] == "discarded" and not (again or fingerprints) for r in store.fixes_of(p["fingerprint"])):
            continue
        out.append(f)
    return out


def split(rows: list[dict], wide: bool = False, judged: bool = False) -> tuple[list[dict], dict[str, int]]:
    """Quelli che il modello corregge da solo, e quanti ne restano alla persona: gli incerti, quelli che si basano su un fatto fuori dal progetto, e i lavori larghi se non li vuole;
    con `judged` anche quelli del modello che nessuno ha ricontrollato."""
    from .reread import unread
    keep, left = [], {"unread": 0, "uncertain": 0, "outside": 0, "wide": 0}
    for f in rows:
        judge = f["extra"].get("judge") or {}
        why = "unread" if judged and f["source"].startswith("llm:") and unread(f) else "uncertain" if judge.get("verdict") == "uncertain" else "outside" if judge.get("outside") else "wide" if judge.get("work") == "wide" and not wide else ""
        if why:
            left[why] += 1
        else:
            keep.append(f)
    return keep, left


# ---------------------------------------------------------------------------- proporre, rifare, cambiare
def view(store, row, neighbours: list[int] | None = None) -> dict:
    """Una correzione come la leggono un agente e la GUI."""
    j = {k: json.loads(row[k]) for k in ("files", "applied_files", "checks", "members", "guidance")}
    problems, solved = [], {fp: c["ok"] for c in j["checks"] for fp in c.get("problems", ())}
    for fp in j["members"]:
        f, p = store.finding_by_fp(fp), store.problem(fp)
        problems.append({"problem": p["id"] if p else None, "fingerprint": fp, "message": f["message"] if f else "", "file": f["file"] if f else "",
                         "symbol": p["symbol"] if p else "", "severity": Severity(f["severity"]).label if f else "", "source": f["source"] if f else "", "solved": solved.get(fp)})
    return {"id": row["id"], "status": row["status"], "reason": row["reason"], "verification": row["verification"], "recheck": bool(row["recheck"]),
            "explanation": row["explanation"], "problems": problems, "files": j["files"], "applied_files": j["applied_files"], "checks": j["checks"],
            "indications": j["guidance"], "replaces": row["replaces"] or None, "model": row["model"], "same_code_as": neighbours or []}


def neighbours(store, rows: list) -> dict[int, list[int]]:
    """Le proposte aperte che toccano righe attaccate: applicarne una farà rifare o riadattare l'altra."""
    spots: dict[int, list[Place]] = {}
    for r in rows:
        if r["status"] not in ("proposed", "partial"):
            continue
        base, result, over = json.loads(r["base"]), json.loads(r["result"]), json.loads(r["overrides"])
        spots[r["id"]] = [Place(rel, a, b) for rel, sha in base.items() if sha
                          for a, b in changed_spans(store.source(sha), over.get(rel) or store.source(result[rel]))]
    flat = sorted((p.file, p.start, p.end, i) for i, ps in spots.items() for p in ps)
    out: dict[int, set[int]] = {}
    for n, (file, _start, end, i) in enumerate(flat):
        for file2, start2, _end2, k in flat[n + 1:]:
            if file2 != file or start2 > end + 1:
                break
            if k != i:
                out.setdefault(i, set()).add(k)
                out.setdefault(k, set()).add(i)
    return {i: sorted(ks) for i, ks in out.items()}


def listing(store, repo: Path, statuses: tuple[str, ...] = OPEN, file: str = "", problem: str = "") -> list[dict]:
    """Le correzioni con questi stati, confrontate con il codice di oggi."""
    sync(store, repo)
    rows = [r for r in store.fixes() if r["status"] in statuses]
    near = neighbours(store, rows)
    out = [view(store, r, near.get(r["id"])) for r in rows]
    return [v for v in out if (not file or any(file in x for x in v["files"]))
            and (not problem or any(x["fingerprint"].startswith(problem) or str(x["problem"]) == problem for x in v["problems"]))]


def revise(store, gw: LlmGateway, cfg: dict, repo: Path, fix_id: int, indication: str = "", without: list[str] | None = None, graph=None,
           verify: bool | None = None):
    """Rifa una correzione: con l'indicazione della persona (si somma alle precedenti), lasciando fuori dei problemi, o solo sul codice di oggi.
    Torna la nuova proposta, o None se non c'è più niente da correggere."""
    row = store.get_fix(fix_id)
    if row is None:
        raise ValueError(f"correzione #{fix_id} inesistente")
    if row["status"] in ("applied", "partial", "replaced"):
        raise ValueError(f"la correzione #{fix_id} è già stata {'applicata' if row['status'] != 'replaced' else 'sostituita: ' + row['reason']}")
    fps = json.loads(row["members"]) or [row["fingerprint"]]
    out = [fp for fp in fps if any(fp.startswith(x) for x in without or [])]
    if without and not out:
        raise ValueError("nessuno di questi problemi fa parte della correzione")
    members = []
    for m in fixes.members_of(store, {**dict(row), "members": json.dumps([fp for fp in fps if fp not in out])}):
        state = store.finding_state(m["fingerprint"])
        p = store.problem(m["fingerprint"])
        if not (state and state["status"] != STATUS_OPEN) and not (p is not None and not p["alive"]):
            members.append(m)
    if not members:
        store.update_fix(fix_id, status="obsolete", reason="i suoi problemi sono già chiusi")
        return None
    guidance = [*json.loads(row["guidance"]), *([indication.strip()] if indication.strip() else [])]
    try:
        return fixes.propose_fix(store, gw, cfg, repo, members, guidance=guidance, previous=row, graph=graph, review_id=row["review_id"], verify=verify)
    except fixes.NoProblem as e:
        store.update_fix(fix_id, status="obsolete", reason=f"secondo il modello non c'è più niente da correggere: {e}")
        return None


def reject(store, fix_id: int, why: str = "") -> None:
    row = store.get_fix(fix_id)
    if row is None:
        raise ValueError(f"correzione #{fix_id} inesistente")
    if row["status"] == "applied":
        raise ValueError(f"la correzione #{fix_id} è già stata applicata")
    store.update_fix(fix_id, status="discarded", reason=why.strip())


def solve(store, gw: LlmGateway, cfg: dict, repo: Path, *, min_severity: str = "low", fingerprints: list[str] | None = None, again: bool = False,
          redo: bool = True, new: bool = True, wide: bool = False, progress=None, on_event=None, review_id: int | None = None) -> dict:
    """Rifà le proposte superate e riprova quelle fatte prima di un controllo nuovo, riscrivendo quelle che non passano (`redo`), e ne fa una per ogni gruppo di problemi che non ne ha (`new`). Un gruppo che non riesce non ferma gli altri.
    Restano fuori, contati in `left`, quelli incerti, quelli che si basano su un fatto fuori dal progetto e quelli che chiedono un lavoro largo (`wide` li prende): si fanno nominandoli."""
    def tell(event: dict) -> None:
        if on_event:
            on_event(event)

    out = {"proposed": [], "redone": [], "checked": [], "nothing_left": [], "failed": []}
    ok, why = gw.available("fix")
    if not ok:
        raise LlmUnavailable(why)
    sync(store, repo)
    stale = [r["id"] for r in store.fixes() if r["status"] == "stale"] if redo else []
    old = {r["id"] for r in store.fixes() if fixes.outdated(r, cfg, repo)} if redo and gw.available("judge")[0] else set()
    rows = pending(store, cfg, min_severity=min_severity, fingerprints=fingerprints, again=again) if new else []
    checks = bool(cfg["llm"].get("focus", True)) and gw.available("judge")[0]
    if checks and not fingerprints and cfg["fixes"].get("read_first", True):
        from . import reread
        blind = [f for f in split(rows, wide)[0] if f["source"].startswith("llm:") and reread.unread(f)]
        if blind:                                              # correggere un falso allarme costa piu' che riconoscerlo
            reread.reread(store, gw, cfg, repo, blind, on_event=on_event)
            rows = pending(store, cfg, min_severity=min_severity, again=again)
    rows, left = (rows, split([])[1]) if fingerprints else split(rows, wide, judged=checks)
    out["left"] = left
    todo = group(store, repo, rows, cfg)
    graph, head, lock = None, None, threading.Lock()
    total, silent, done = len(stale) + len(old) + len(todo), 0, 0
    tell({"event": "fix_start", "changes": total, "problems": sum(len(g.members) for g in todo), **({"left": left} if any(left.values()) else {})})

    def map_of_today():
        """La mappa del codice, rifatta quando il codice e' cambiato mentre si lavorava."""
        nonlocal graph, head
        from .gitutil import tracked_files
        from .graph import CodeGraph
        with lock:
            stamp = [(rel, (repo / rel).stat().st_mtime_ns) for rel in (graph.info if graph else ()) if (repo / rel).is_file()]
            if graph is None or stamp != head:
                graph = CodeGraph.build(repo, tracked_files(repo), cfg["paths"]["exclude"])
                head = [(rel, (repo / rel).stat().st_mtime_ns) for rel in graph.info]
            return graph

    def still_good(fix_id: int) -> bool:
        """La proposta passa anche i controlli di oggi, o l'ha scritta la persona: resta com'e'."""
        return fixes.reverify(store, gw, repo, fix_id, cfg, graph=map_of_today(), missing=True) != "failed" or store.get_fix(fix_id)["overrides"] != "{}"

    def one(job) -> None:
        nonlocal silent, done
        if silent >= 3:                                            # il modello non risponde: inutile provare con gli altri
            return
        t0, row, lost, quiet = time.time(), None, None, False
        name = {"fix": job} if isinstance(job, int) else {"problems": [m["fingerprint"] for m in job.members], "file": job.places[0].file}
        try:
            if isinstance(job, int) and job in old and still_good(job):
                row, where, what = store.get_fix(job), "checked", job
            else:
                p = (revise(store, gw, cfg, repo, job, graph=map_of_today()) if isinstance(job, int)
                     else fixes.propose_fix(store, gw, cfg, repo, job.members, graph=map_of_today(), review_id=review_id))
                row = store.get_fix(p.fix_id) if p else None
                where, what = ("redone" if isinstance(job, int) else "proposed") if p else "nothing_left", p.fix_id if p else job
        except fixes.NoProblem as e:
            where = "nothing_left"
            what = lost = {"problems": name.get("problems", []), "why": str(e)}
        except (LlmUnavailable, ValueError) as e:
            where, quiet = "failed", isinstance(e, LlmUnavailable) and not isinstance(e, LlmBadResponse)
            what = lost = {**name, "why": str(e)}
        except Exception as e:                                     # un intoppo nostro su un problema non ferma gli altri; tre di fila si'
            where, quiet, what = "failed", True, {**name, "why": f"{type(e).__name__}: {e}"}
            lost = what
        with lock:
            out[where].append(what)
            silent = silent + 1 if quiet else 0
            done += 1
            if progress:
                progress(f"correzione {done} di {total}")
            tell({"event": "fix", "done": done, "total": total, "seconds": round(time.time() - t0, 1),
                  **({"fix": {**view(store, row), "diff": row["diff"]}} if row else {"problem": lost or ""})})

    jobs, workers = [*stale, *sorted(old), *todo], max(1, int(cfg["fixes"].get("workers") or cfg["llm"].get("workers", 1)))
    if workers == 1:
        for job in jobs:
            one(job)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(one, jobs))
    if silent >= 3:
        out["stopped"] = out["failed"][-1]["why"]
    return out
