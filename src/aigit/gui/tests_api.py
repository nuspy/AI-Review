"""API della pagina «Test»: le proposte del modello. Niente entra nel progetto senza il tasto «Accetta» dell'utente (e mai un commit)."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import Body, Depends, FastAPI

from .. import scope as scopemod
from .. import testgen
from ..llm import LlmGateway

_SCOPE = re.compile(r"^(staged|all|range:[\w./^~@{}-]+(\.\.\.?[\w./^~@{}-]+)?|commit:[0-9a-zA-Z]{4,40})$")
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d+")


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

    @app.post("/api/tests/generate")
    def tests_generate(body: dict = Body(default={}), c=Depends(ctx)):
        """Genera proposte (lungo: una chiamata al modello per funzione). Scrive solo nell'archivio locale di aigit."""
        cfg, store = c
        spec, ticket = str(body.get("scope") or "staged"), body.get("ticket")
        gw = LlmGateway(cfg, store)
        if ticket:
            if not isinstance(ticket, str) or not _KEY.fullmatch(ticket):
                fail(422, "chiave di ticket non valida")
            res = testgen.generate_for_ticket(store, gw, cfg, repo, ticket, fresh=bool(body.get("fresh")))
        else:
            if not _SCOPE.match(spec):
                fail(422, "scope non valido (staged, all, range:A..B, commit:SHA)")
            kind, _, arg = spec.partition(":")
            res = testgen.generate_for_scope(store, gw, cfg, repo, scopemod.build(repo, kind, arg, cfg["paths"]["exclude"]),
                                             include_tested=bool(body.get("all_units")), fresh=bool(body.get("fresh")))
        return {**view(store), "notes": res["notes"], "made": [p["id"] for p in res["proposals"] if p.get("id")]}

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
