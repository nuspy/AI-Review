"""Server locale della GUI: FastAPI su 127.0.0.1, con un token per lancio contro CSRF e DNS rebinding.

Ogni richiesta apre il proprio Store (SQLite non e' condivisibile tra thread) e lo chiude a fine richiesta.
Tutte le azioni che toccano il progetto (applicare una correzione, salvare reviews.md) sono richieste esplicite dell'utente.
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import config as cfgmod
from .. import fixes, gitutil, plan as planmod, spec as specmod
from ..llm import LlmGateway
from ..llm.gateway import LlmUnavailable
from ..models import Severity
from ..store import Store

STATIC = Path(__file__).resolve().parent / "static"
_STATUSES = ("open", "false_positive", "accepted", "deferred")


def create_app(repo: Path, token: str | None = None, host: str = "127.0.0.1", port: int = 0) -> FastAPI:
    token = token or secrets.token_urlsafe(24)
    app = FastAPI(title="aigit", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.token, app.state.repo = token, repo

    @app.middleware("http")
    async def guard(request: Request, call_next):
        h = (request.headers.get("host") or "").split(":")[0].lower()
        if h not in ("127.0.0.1", "localhost", "[::1]", "testserver"):         # DNS rebinding
            return JSONResponse({"error": "host non ammesso"}, status_code=403)
        if request.url.path.startswith("/api") and request.headers.get("x-aigit-token") != token:
            return JSONResponse({"error": "token mancante o errato"}, status_code=401)
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    def ctx():
        cfg = cfgmod.load(repo)
        store = Store(repo)
        try:
            yield cfg, store
        finally:
            store.close()

    def fail(status: int, msg: str):
        raise HTTPException(status, msg)

    # ------------------------------------------------------------------ pagina e statici
    @app.get("/", response_class=HTMLResponse)
    def index():
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return html.replace("__AIGIT_TOKEN__", token).replace("__AIGIT_REPO__", repo.name)

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ------------------------------------------------------------------ revisioni e finding
    def _fix_brief(store: Store, fp: str) -> dict | None:
        fx = store.latest_fix(fp)
        return {"id": fx["id"], "verification": fx["verification"], "status": fx["status"]} if fx else None

    @app.get("/api/state")
    def state(c=Depends(ctx)):
        cfg, store = c
        reviews = []
        for r in store.db.execute("SELECT id, scope, started, finished, status, blocked, summary FROM review "
                                  "ORDER BY id DESC LIMIT 30"):
            s = json.loads(r["summary"] or "{}")
            reviews.append({"id": r["id"], "scope": r["scope"], "started": r["started"], "status": r["status"],
                            "blocked": bool(r["blocked"]), "findings": s.get("findings", 0), "blocking": s.get("blocking", 0)})
        return {"repo": repo.name, "branch": gitutil.current_branch(repo), "reviews": reviews,
                "spec": {"path": str(cfg["spec"]["path"]), "exists": specmod.spec_path(repo, cfg).is_file()}}

    @app.get("/api/reviews/{review_id}")
    def review(review_id: int, c=Depends(ctx)):
        cfg, store = c
        rv = store.db.execute("SELECT * FROM review WHERE id=?", (review_id,)).fetchone()
        if rv is None:
            fail(404, "review inesistente")
        rows = store.finding_dicts(review_id)
        summary = json.loads(rv["summary"] or "{}")
        out = [{"id": r["id"], "fingerprint": r["fingerprint"], "severity": r["severity"],
                "severity_label": Severity(r["severity"]).label, "source": r["source"], "rule_id": r["rule_id"],
                "category": r["category"], "file": r["file"], "line": r["line_start"], "message": r["message"],
                "status": r["status"], "blocking": bool(r["blocking"]), "confidence": r["confidence"],
                "preexisting": not r["on_changed_line"], "fix": _fix_brief(store, r["fingerprint"])} for r in rows]
        return {"id": rv["id"], "scope": rv["scope"], "blocked": bool(rv["blocked"]), "status": rv["status"],
                "branch": summary.get("branch", ""), "findings": out,
                "llm": {k: summary.get("llm", {}).get(k) for k in ("enabled", "provider", "mode", "plan")}}

    @app.get("/api/findings/{finding_id}")
    def finding(finding_id: int, c=Depends(ctx)):
        cfg, store = c
        f = store.get_finding(finding_id)
        if f is None:
            fail(404, "finding inesistente")
        code = None
        p = repo / f["file"] if f["file"] else None
        if p is not None and p.is_file() and f["line_start"]:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            a, b = max(1, f["line_start"] - 6), min(len(lines), (f["line_end"] or f["line_start"]) + 6)
            code = {"start": a, "highlight": [f["line_start"], f["line_end"] or f["line_start"]],
                    "lines": lines[a - 1:b]}
        fixes_ = [{"id": x["id"], "verification": x["verification"], "status": x["status"], "created": x["created"],
                   "files": json.loads(x["files"])} for x in store.fixes(f["fingerprint"])]
        ex = f["extra"]
        return {**{k: f[k] for k in ("id", "fingerprint", "source", "rule_id", "category", "file", "message", "evidence",
                                      "status", "confidence")},
                "line": f["line_start"], "severity": f["severity"], "severity_label": Severity(f["severity"]).label,
                "blocking": bool(f["blocking"]), "preexisting": not f["on_changed_line"], "code": code, "fixes": fixes_,
                "suggestion": ex.get("suggestion", ""), "triage": ex.get("llm_triage"), "judge": ex.get("judge")}

    @app.post("/api/findings/{finding_id}/mark")
    def mark(finding_id: int, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        f = store.get_finding(finding_id)
        if f is None:
            fail(404, "finding inesistente")
        status = body.get("status")
        if status not in _STATUSES:
            fail(422, f"stato non valido: {status}")
        (store.clear_mark(f["fingerprint"]) if status == "open" else
         store.mark(f["fingerprint"], status, str(body.get("note", ""))[:500]))
        return {"ok": True, "status": status}

    # ------------------------------------------------------------------ correzioni
    def _view(store: Store, cfg: dict, fix_id: int) -> dict:
        row = store.get_fix(fix_id)
        if row is None:
            fail(404, "correzione inesistente")
        try:
            files = fixes.file_views(repo, row, cfg)
        except ValueError as e:
            fail(409, f"la correzione non e' piu' ricostruibile: {e}")
        return {"id": row["id"], "fingerprint": row["fingerprint"], "file": row["file"], "line": row["line"],
                "model": row["model"], "status": row["status"], "verification": row["verification"],
                "explanation": row["explanation"], "checks": json.loads(row["checks"]), "files": files}

    @app.post("/api/findings/{finding_id}/fix")
    def propose(finding_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        f = store.get_finding(finding_id)
        if f is None:
            fail(404, "finding inesistente")
        try:
            p = fixes.propose_fix(store, LlmGateway(cfg, store), cfg, repo, f, verify=bool(body.get("verify", True)),
                                  review_id=f["review_id"])
        except LlmUnavailable as e:
            fail(422, str(e))
        return _view(store, cfg, p.fix_id)

    @app.get("/api/fixes/{fix_id}")
    def fix_view(fix_id: int, c=Depends(ctx)):
        return _view(c[1], c[0], fix_id)

    @app.put("/api/fixes/{fix_id}/files")
    def fix_save(fix_id: int, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        try:
            info = fixes.save_override(store, repo, fix_id, str(body.get("path", "")), body.get("text"), cfg)
        except ValueError as e:
            fail(422, str(e))
        return {**_view(store, cfg, fix_id), "saved": info}

    @app.delete("/api/fixes/{fix_id}/files")
    def fix_revert(fix_id: int, path: str, c=Depends(ctx)):
        cfg, store = c
        row = store.get_fix(fix_id)
        if row is None:
            fail(404, "correzione inesistente")
        base, _, _ = fixes.materialize(repo, {**dict(row), "overrides": "{}"}, cfg)
        try:
            fixes.save_override(store, repo, fix_id, path, base.get(path, ""), cfg)
        except ValueError as e:
            fail(422, str(e))
        return _view(store, cfg, fix_id)

    @app.post("/api/fixes/{fix_id}/verify")
    def fix_verify(fix_id: int, c=Depends(ctx)):
        cfg, store = c
        try:
            fixes.reverify(store, LlmGateway(cfg, store), repo, fix_id, cfg)
        except ValueError as e:
            fail(422, str(e))
        return _view(store, cfg, fix_id)

    @app.post("/api/fixes/{fix_id}/apply")
    def fix_apply(fix_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        files = body.get("files") or None
        if files is not None and not (isinstance(files, list) and all(isinstance(x, str) for x in files)):
            fail(422, "«files» deve essere una lista di percorsi")
        want_branch = body.get("branch")
        if want_branch is not None and not isinstance(want_branch, str):
            fail(422, "«branch» deve essere un nome (o «auto»)")
        bname = None
        try:
            bname = fixes.branch_name(store, fix_id, want_branch) if want_branch is not None else None
            written = fixes.apply_fix(store, repo, fix_id, cfg, force=bool(body.get("force", False)), files=files, branch=bname)
        except ValueError as e:
            fail(409, str(e))
        return {**_view(store, cfg, fix_id), "written": written, "branch": bname}

    @app.post("/api/fixes/{fix_id}/discard")
    def fix_discard(fix_id: int, c=Depends(ctx)):
        cfg, store = c
        if store.get_fix(fix_id) is None:
            fail(404, "correzione inesistente")
        store.set_fix_status(fix_id, "discarded")
        return {"ok": True}

    # ------------------------------------------------------------------ reviews.md e sessioni
    def _plan_info(store: Store, cfg: dict) -> dict:
        text, truncated = specmod.read(repo, cfg)
        row = store.latest_plan()
        if row is None:
            return {"exists": False, "stale": bool(text), "steps": [], "ignored": []}
        pr = planmod._from_row(row)
        return {"exists": True, "stale": specmod.digest(text) != pr.spec_hash if text else False, "source": pr.source,
                "steps": pr.steps, "ignored": pr.ignored, "truncated": truncated}

    @app.get("/api/spec")
    def spec_get(c=Depends(ctx)):
        cfg, store = c
        p = specmod.spec_path(repo, cfg)
        return {"path": str(cfg["spec"]["path"]), "exists": p.is_file(),
                "text": p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") if p.is_file()
                else specmod.TEMPLATE, "plan": _plan_info(store, cfg)}

    @app.put("/api/spec")
    def spec_put(body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 200_000:
            fail(422, "testo non valido o troppo grande")
        p = specmod.spec_path(repo, cfg)
        p.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
        return {"saved": True, "plan": _plan_info(store, cfg)}

    @app.post("/api/plan/refresh")
    def plan_refresh(c=Depends(ctx)):
        cfg, store = c
        pr = planmod.ensure(store, LlmGateway(cfg, store), cfg, repo, force=True)
        if pr is None:
            fail(422, "reviews.md manca o non contiene richieste: niente da dividere")
        return {"plan": _plan_info(store, cfg), "note": pr.note}

    from . import more, tests_api, tickets_api
    more.register(app, repo, ctx, fail)
    tickets_api.register(app, repo, ctx, fail)
    tests_api.register(app, repo, ctx, fail)
    return app


def serve(repo: Path, host: str = "127.0.0.1", port: int = 8765, open_page: str = "", browser: bool = True) -> None:
    import threading
    import webbrowser

    import uvicorn
    token = secrets.token_urlsafe(24)
    app = create_app(repo, token, host, port)
    url = f"http://{host}:{port}/"
    if browser:
        # il token e' gia' dentro la pagina servita: l'indirizzo con # non lo contiene
        threading.Timer(1.0, lambda: webbrowser.open(url + (f"#/{open_page.lstrip('/#')}" if open_page else ""))).start()
    print(f"aigit GUI su {url}  (solo questo PC; Ctrl+C per fermarla)")
    uvicorn.run(app, host=host, port=port, log_level="warning")
