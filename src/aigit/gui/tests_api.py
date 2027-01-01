"""API della pagina «Test»: le proposte del modello. Niente entra nel progetto senza il tasto «Accetta» dell'utente (e mai un commit)."""
from __future__ import annotations

from pathlib import Path

from fastapi import Body, Depends, FastAPI

from .. import testgen


def register(app: FastAPI, repo: Path, ctx, fail) -> None:
    def view(store) -> dict:
        items = []
        for t in testgen.listing(store):
            t["output"] = t["output"][-800:] if t["status"] in ("failing", "error") else ""
            items.append(t)
        return {"items": items}

    @app.get("/api/tests")
    def tests_list(c=Depends(ctx)):
        return view(c[1])

    @app.post("/api/tests/{tid}/accept")
    def tests_accept(tid: int, body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        try:
            path = testgen.accept(store, repo, tid, allow_unverified=bool(body.get("force")))
        except ValueError as e:
            fail(409, str(e))
        return {**view(store), "written": path, "committed": False}

    @app.post("/api/tests/{tid}/discard")
    def tests_discard(tid: int, c=Depends(ctx)):
        cfg, store = c
        try:
            testgen.discard(store, tid)
        except ValueError as e:
            fail(404, str(e))
        return view(store)
