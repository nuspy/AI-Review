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

from ..lang import print  # noqa: A004
from .. import config as cfgmod
from .. import gitutil, lang, plan as planmod, spec as specmod
from ..llm import LlmGateway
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
        now = lang.current()
        words = json.dumps({"now": now, "all": lang.LANGS, "words": lang.catalogue(now)}, ensure_ascii=False).replace("</", "<\\/")
        html = html.replace('<html lang="it">', f'<html lang="{now}">').replace("Caricamento…", lang.tr("Caricamento…")).replace("__AIGIT_REPO__", repo.name)
        return html.replace("__AIGIT_TOKEN__", token).replace("__AIGIT_LANG__", words)

    @app.post("/api/lang")
    async def language(request: Request):
        try:
            return {"language": lang.choose(str((await request.json()).get("language", "")))}
        except (ValueError, AttributeError) as e:
            fail(400, str(e))

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ------------------------------------------------------------------ revisioni e finding
    def _fix_brief(store: Store, fp: str) -> dict | None:
        fx = next(iter(store.fixes_of(fp)), None)
        return {"id": fx["id"], "verification": fx["verification"], "status": fx["status"]} if fx else None

    @app.get("/api/state")
    def state(c=Depends(ctx)):
        cfg, store = c
        reviews = []
        for r in store.db.execute("SELECT id, scope, started, finished, status, blocked, summary FROM review "
                                  "WHERE json_extract(summary, '$.search') IS NULL ORDER BY id DESC LIMIT 30"):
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
                   "reason": x["reason"], "files": json.loads(x["files"])} for x in store.fixes_of(f["fingerprint"])]
        ex = f["extra"]
        return {**{k: f[k] for k in ("id", "fingerprint", "source", "rule_id", "category", "file", "message", "evidence",
                                      "status", "confidence")},
                "line": f["line_start"], "severity": f["severity"], "severity_label": Severity(f["severity"]).label,
                "blocking": bool(f["blocking"]), "preexisting": not f["on_changed_line"], "code": code, "fixes": fixes_,
                "places": ex.get("places") or [], "orphan": ex.get("orphan"), "pattern": ex.get("pattern"), "suggestion": ex.get("suggestion", ""), "triage": ex.get("llm_triage"), "judge": ex.get("judge")}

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
