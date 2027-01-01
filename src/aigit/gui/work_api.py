"""API dei lavori lunghi (review, ricerche, modifiche, test), delle modifiche proposte, della struttura del codice e della copertura.

I lavori sono quelli di runs.py, gli stessi del server MCP: la pagina segue anche quelli avviati da un agente o da un'altra finestra.
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import Body, Depends, FastAPI

from .. import bulk, changes, commits, coverage_gaps, fixes, runs, structure
from .. import config as cfgmod
from .. import gitutil
from ..llm import LlmGateway
from ..llm.gateway import LlmUnavailable
from ..llm.lenses import load_lenses
from ..models import Severity
from ..pipeline import ALL_STEPS

FOR_ONE_RUN = ("llm.workers", "llm.packet_lines", "llm.lenses_per_call", "llm.max_units", "llm.max_calls")     # cio' che si puo' cambiare solo per questo lavoro


def register(app: FastAPI, repo: Path, ctx, fail, build_scope, check) -> None:
    def started(fn, *a):
        try:
            return fn(*a)
        except runs.RunError as e:
            fail(409, str(e))

    def scope_of(body: dict, cfg: dict) -> str:
        spec = str(body.get("spec") or "")
        try:
            build_scope(spec, cfg)
        except ValueError as e:
            fail(422, str(e))
        return spec

    # ------------------------------------------------------------------ lavori
    @app.post("/api/runs")
    def run_start(body: dict = Body(...), c=Depends(ctx)):
        """`kind`: review, patterns, orphans, coverage, fixes, tests, bulk, reread."""
        cfg, _ = c
        kind = body.get("kind")
        if kind == "review":
            spec, llm, steps = scope_of(body, cfg), body.get("llm", "default"), body.get("steps") or ["static", "tests", "model"]
            if llm not in ("default", "off", "advisory", "blocking"):
                fail(422, "modalità del modello non valida")
            if not isinstance(steps, list) or set(steps) - set(ALL_STEPS):
                fail(422, f"livelli ammessi: {', '.join(ALL_STEPS)}")
            sets = {}
            for k, v in (body.get("settings") or {}).items():
                if k not in FOR_ONE_RUN and k != "llm.lenses":
                    fail(422, f"{k}: non si cambia per una sola review")
                try:
                    sets[k] = check(k, v)
                except ValueError as e:
                    fail(422, f"{k}: {e}")
            args = ["review", "--scope", spec, "--steps", ",".join(s for s in ALL_STEPS if s in steps), *(["--llm", llm] if llm != "default" else []),
                    *([] if body.get("deps", True) else ["--no-deps"]), *(["--recheck-deps"] if body.get("recheck_deps") else []),
                    *[x for k, v in sets.items() for x in ("--set", f"{k}={json.dumps(v)}")]]
            return started(runs.start, repo, "review", spec, args, sets)
        if kind in structure.TOPICS:
            spec = scope_of({"spec": body.get("spec") or "all"}, cfg)
            return started(runs.start, repo, "review", {"patterns": "pattern", "orphans": "funzioni scollegate"}[kind] + f" in {spec}",
                           [kind, "find", "--scope", spec, *(["--no-model"] if body.get("no_model") else []), *(["--deep"] if body.get("deep") and kind == "patterns" else [])])
        if kind == "coverage":
            return started(runs.start, repo, "review", "copertura dei test", ["coverage", "--run"])
        if kind == "reread":
            return started(runs.start, repo, "reread", "quelle mai giudicate", ["reread"])
        if kind == "bulk":
            spec = scope_of({"spec": body.get("spec") or "all"}, cfg)
            return started(runs.start, repo, "bulk", spec, ["bulk", "find", "--scope", spec])
        if kind == "fixes":
            floor, chosen = body.get("min_severity", "low"), body.get("fingerprints") or []
            if floor not in [s.label for s in Severity] or not isinstance(chosen, list) or not all(isinstance(x, str) and x.isalnum() for x in chosen):
                fail(422, "gravità o problemi non validi")
            return started(runs.start, repo, "fixes", f"{len(chosen)} problemi scelti" if chosen else "tutti i problemi aperti",
                           ["fix", "all", "--min-severity", floor, *[x for fp in chosen for x in ("--problem", fp)],
                            *(["--again"] if body.get("again") else []), *(["--only-redo"] if body.get("only_redo") else []), *(["--wide"] if body.get("wide") else [])])
        if kind == "tests":
            spec, limit = scope_of({"spec": body.get("spec") or "all"}, cfg), body.get("limit", 5)
            if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
                fail(422, "quanti test: da 1 a 200")
            ticket = str(body.get("ticket") or "")
            if ticket and not all(ch.isalnum() or ch == "-" for ch in ticket):
                fail(422, "chiave di ticket non valida")
            return started(runs.start, repo, "tests", ticket or spec, ["tests", "generate", *(["--ticket", ticket] if ticket else ["--scope", spec]), "--limit", str(limit),
                                                                      *(["--uncovered"] if body.get("uncovered") else []), *(["--all-units"] if body.get("all_units") else [])])
        fail(422, "lavoro sconosciuto")

    def find(run):
        try:
            return runs.find(repo, run)
        except runs.RunError as e:
            fail(404, str(e))

    @app.get("/api/runs")
    def run_list():
        """Gli ultimi, il piu' recente per primo."""
        return {"runs": [runs.state(d) for d in reversed(runs.folders(repo)[-8:])]}

    @app.get("/api/runs/{run}")
    def run_progress(run: int, after: int = 0, limit: int = 40):
        return runs.progress(find(run), after, 0, 0, min(max(1, limit), 200))

    @app.post("/api/runs/{run}/stop")
    def run_stop(run: int):
        return runs.stop(find(run))

    @app.get("/api/reread")
    def reread_waiting(c=Depends(ctx)):
        from .. import reread
        return {"waiting": len(reread.waiting(c[1]))}

    # ------------------------------------------------------------------ modifiche proposte
    def view(store, cfg: dict, fix_id: int) -> dict:
        changes.sync(store, repo)
        row = store.get_fix(fix_id)
        if row is None:
            fail(404, "correzione inesistente")
        near = changes.neighbours(store, [r for r in store.fixes() if r["status"] in changes.OPEN])
        v = changes.view(store, row, near.get(fix_id))
        for p in v["problems"]:
            f = store.finding_by_fp(p["fingerprint"])
            p["finding"] = f["id"] if f else None
        try:
            v["files"] = fixes.file_views(store, repo, row)
        except ValueError as e:
            v["files"], v["reason"] = [], v["reason"] or str(e)
        return {**v, "fingerprint": row["fingerprint"], "line": row["line"], "diff": row["diff"], "commit": commits.wanted(cfg, None), "commit_line": row["commit_line"], "status_it": changes.STATUS_IT[row["status"]]}

    @app.get("/api/fixes")
    def fix_list(every: bool = False, c=Depends(ctx)):
        cfg, store = c
        rows = changes.listing(store, repo, tuple(changes.STATUS_IT) if every else changes.OPEN)
        waiting, left = changes.split(changes.pending(store, cfg, min_severity=cfg["fixes"].get("min_severity", "low")))
        return {"items": [{**r, "status_it": changes.STATUS_IT[r["status"]]} for r in rows], "without": len(waiting), "left": left, "stale": sum(r["status"] == "stale" for r in rows)}

    @app.post("/api/findings/{finding_id}/fix")
    def propose(finding_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        f = store.get_finding(finding_id)
        if f is None:
            fail(404, "finding inesistente")
        say = str(body.get("indication") or "").strip()
        try:
            p = fixes.propose_fix(store, LlmGateway(cfg, store), cfg, repo, f, verify=bool(body.get("verify", True)), review_id=f["review_id"], guidance=[say] if say else None)
        except fixes.NoProblem as e:
            fail(422, f"secondo il modello non c'è niente da correggere: {e}")
        except LlmUnavailable as e:
            fail(422, str(e))
        return view(store, cfg, p.fix_id)

    @app.get("/api/fixes/{fix_id}")
    def fix_view(fix_id: int, c=Depends(ctx)):
        return view(c[1], c[0], fix_id)

    @app.post("/api/fixes/{fix_id}/revise")
    def fix_revise(fix_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        """Rifatta sul codice di oggi con l'indicazione della persona, o senza alcuni problemi. Torna la nuova."""
        cfg, store = c
        try:
            p = changes.revise(store, LlmGateway(cfg, store), cfg, repo, fix_id, str(body.get("indication") or "")[:4000], body.get("without") or None)
        except (ValueError, LlmUnavailable) as e:
            fail(422, str(e))
        return view(store, cfg, p.fix_id if p else fix_id)

    @app.put("/api/fixes/{fix_id}/files")
    def fix_save(fix_id: int, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        try:
            info = fixes.save_override(store, repo, fix_id, str(body.get("path", "")), body.get("text"))
        except ValueError as e:
            fail(422, str(e))
        return {**view(store, cfg, fix_id), "saved": info}

    @app.delete("/api/fixes/{fix_id}/files")
    def fix_revert(fix_id: int, path: str, c=Depends(ctx)):
        """Torna al testo proposto dal modello."""
        cfg, store = c
        row = store.get_fix(fix_id)
        if row is None:
            fail(404, "correzione inesistente")
        try:
            fixes.save_override(store, repo, fix_id, path, store.source(json.loads(row["result"]).get(path, "")) or "")
        except ValueError as e:
            fail(422, str(e))
        return view(store, cfg, fix_id)

    @app.post("/api/fixes/{fix_id}/verify")
    def fix_verify(fix_id: int, c=Depends(ctx)):
        cfg, store = c
        try:
            fixes.reverify(store, LlmGateway(cfg, store), repo, fix_id, cfg)
        except ValueError as e:
            fail(422, str(e))
        return view(store, cfg, fix_id)

    @app.post("/api/fixes/{fix_id}/apply")
    def fix_apply(fix_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        files, want = body.get("files") or None, body.get("branch")
        if files is not None and not (isinstance(files, list) and all(isinstance(x, str) for x in files)):
            fail(422, "«files» deve essere una lista di percorsi")
        if want is not None and not isinstance(want, str):
            fail(422, "«branch» deve essere un nome (o «auto»)")
        try:
            branch = fixes.branch_name(store, fix_id, want) if want is not None else None
            written = fixes.apply_fix(store, repo, fix_id, cfg, force=bool(body.get("force", False)), files=files, branch=branch, gw=LlmGateway(cfg, store), commit=body.get("commit"), message=str(body.get("message") or ""))
        except ValueError as e:
            fail(409, str(e))
        try:
            redo = runs.redo_stale(repo, cfg, store)
        except runs.RunError:
            redo = None
        return {**view(store, cfg, fix_id), "written": written, "branch": branch, "redo": redo}

    @app.post("/api/fixes/{fix_id}/discard")
    def fix_discard(fix_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        try:
            changes.reject(c[1], fix_id, str(body.get("why") or "")[:1000])
        except ValueError as e:
            fail(404 if c[1].get_fix(fix_id) is None else 409, str(e))
        return view(c[1], c[0], fix_id)

    # ------------------------------------------------------------------ correzioni in blocco
    def block(d: dict) -> dict:
        return {"commit": commits.wanted(cfgmod.load(repo), None), "made": d["made"], "scope": d["scope"], "tried": {**d["tried"], "tests": len(d["tried"].get("tests", []))},
                "items": [{k: x[k] for k in ("id", "kind", "tool", "rule", "file", "line", "message", "before", "after", "fix", "files", "on", "why", "passed")} for x in d["items"]]}

    # ------------------------------------------------------------------ i commit di aigit
    @app.get("/api/commits")
    def commits_list(c=Depends(ctx)):
        rows = commits.listing(repo, c[1])
        return {"items": rows, "branch": gitutil.current_branch(repo)}

    @app.post("/api/commits/{sha}/undo")
    def commits_undo(sha: str, c=Depends(ctx)):
        try:
            with changes.one_at_a_time(repo):
                return commits.undo(repo, c[0], c[1], sha)
        except ValueError as e:
            fail(409, str(e))

    @app.get("/api/bulk")
    def bulk_list():
        return block(bulk.load(repo))

    @app.post("/api/bulk/choose")
    def bulk_choose(body: dict = Body(...)):
        ids = body.get("ids")
        if not isinstance(ids, list) or not isinstance(body.get("on"), bool):
            fail(422, "servono «ids» e «on»")
        try:
            return block(bulk.choose(repo, [str(x) for x in ids], body["on"]))
        except ValueError as e:
            fail(409, str(e))

    @app.post("/api/bulk/apply")
    def bulk_apply(body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        try:
            done = bulk.apply(repo, cfg, store, force=bool(body.get("force", False)), commit=body.get("commit"))
        except ValueError as e:
            fail(409, str(e))
        try:
            runs.redo_stale(repo, cfg, store)
        except runs.RunError:
            pass
        return {**block(bulk.load(repo)), "done": done}

    # ------------------------------------------------------------------ struttura e copertura
    @app.get("/api/structure/{topic}")
    def structure_list(topic: str, every: bool = False, c=Depends(ctx)):
        if topic not in structure.TOPICS:
            fail(404, "elenco sconosciuto")
        return {"items": structure.listing(c[1], repo, topic, every=every)}

    @app.get("/api/coverage")
    def coverage(file: str = "", top: int = 30, c=Depends(ctx)):
        return coverage_gaps.overview(repo, min(max(1, top), 500), file)

    @app.get("/api/lenses-brief")
    def lenses(c=Depends(ctx)):
        on = cfgmod.load(repo)["llm"]["lenses"]
        return {"lenses": [{"id": x.id, "name": x.name, "on": x.id in on} for x in load_lenses(repo).values()]}
