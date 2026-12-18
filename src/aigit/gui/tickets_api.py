"""API della scheda «Ticket» della GUI.

Leggere e correggere i criteri e' locale. Verso il sistema di ticket parte qualcosa solo da `/actions/run`, cioe' dal tasto
«Esegui le approvate» premuto dall'utente, e solo per le azioni che lui ha prima approvato una per una (o tutte insieme con un tasto).
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import Body, Depends, FastAPI
from fastapi.responses import HTMLResponse

from ..llm import LlmGateway
from ..llm.gateway import LlmUnavailable
from ..tickets import actions, criteria as crit, db, events, messages, reconcile, stage as tstage, study
from ..tickets.base import Issue, TicketError
from ..tickets.connections import load_all, provider_for_project, public


def _latest_with_tickets(store, review_id: int | None) -> tuple[int | None, dict]:
    q = "SELECT id, summary FROM review ORDER BY id DESC LIMIT 60"
    for r in store.db.execute(q):
        if review_id is not None and r["id"] != review_id:
            continue
        s = json.loads(r["summary"] or "{}").get("tickets") or {}
        if s.get("keys") or review_id is not None:
            return r["id"], s
    return None, {}


def register(app: FastAPI, repo: Path, ctx, fail) -> None:
    def _issue(store, key: str) -> Issue:
        c = db.cache_get(store, key)
        if c is None:
            fail(404, f"{key}: ticket non salvato; usa «Aggiorna da Jira»")
        return Issue.from_dict(c["data"])

    def _provider(cfg):
        try:
            return provider_for_project(cfg)
        except TicketError as e:
            fail(422, str(e))

    def _criteria_view(store, key: str, judged: dict | None = None) -> dict:
        """Criteri attuali; il giudizio della review si attacca solo se il testo e' ancora quello giudicato."""
        saved = db.criteria_get(store, key) or {"items": [], "edited": False, "model": ""}
        judged = judged or {}
        by_id = {r["id"]: r for r in judged.get("results", [])}
        was = {i["id"]: i["text"] for i in judged.get("items", [])}
        return {"items": [{**i, "check": by_id.get(i["id"]) if was.get(i["id"]) == i["text"] else None} for i in saved["items"]],
                "edited": bool(saved["edited"]), "origin": "corretti a mano" if saved["edited"] else (saved.get("model") or "")}

    @app.get("/api/tickets")
    def tickets(review: int | None = None, c=Depends(ctx)):
        cfg, store = c
        db.ensure(store)
        t = cfg.get("tickets", {})
        conns = load_all()
        name = t.get("connection", "")
        rid, s = _latest_with_tickets(store, review)
        out = []
        for key in s.get("keys", []):
            info = s.get("issues", {}).get(key, {})
            crit_s = s.get("criteria", {}).get(key, {})
            out.append({"key": key, **{k: info.get(k, "") for k in ("summary", "status", "url", "source")},
                        "criteria": _criteria_view(store, key, crit_s),
                        "note": crit_s.get("note", ""), "out_of_scope": crit_s.get("out_of_scope", []),
                        "judged": bool(crit_s.get("results"))})
        return {"enabled": bool(t.get("enabled")), "connection": name, "connection_public": public(conns[name]) if name in conns else None,
                "connections": sorted(conns), "review_id": rid, "tickets": out, "notes": s.get("notes", []),
                "actions": actions.listing(store), "conformance": bool(t.get("conformance")),
                "studies": study.list_saved(store)}

    @app.post("/api/tickets/{key}/refresh")
    def refresh(key: str, c=Depends(ctx)):
        """Rilegge il ticket dal sistema (solo lettura)."""
        cfg, store = c
        issue, src, note = tstage.fetch(store, _provider(cfg), key)
        if issue is None:
            fail(422, note)
        return {"key": key, "summary": issue.summary, "status": issue.status, "source": src, "note": note}

    @app.put("/api/tickets/{key}/criteria")
    def criteria_put(key: str, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        texts = body.get("texts")
        if not isinstance(texts, list) or not all(isinstance(x, str) for x in texts) or len(texts) > 40:
            fail(422, "«texts» deve essere una lista di frasi")
        issue = _issue(store, key)
        crit.set_criteria(store, issue, [t.lstrip("-* ").strip() for t in texts])
        return _criteria_view(store, key)

    @app.post("/api/tickets/{key}/criteria/refresh")
    def criteria_refresh(key: str, c=Depends(ctx)):
        """Rifa i criteri dal testo del ticket (butta quelli corretti a mano: lo chiede l'utente)."""
        cfg, store = c
        issue = _issue(store, key)
        res = crit.get_criteria(store, LlmGateway(cfg, store), issue, refresh=True)
        return {**_criteria_view(store, key), "note": res["note"]}

    # ------------------------------------------------------------------ pre-studio
    def _study_view(store, key: str):
        s = study.get_saved(store, key)
        if s is None:
            return {"exists": False, "key": key}
        d = s["data"]
        return {"exists": True, "key": key, "version": s["version"], "created": s["created"], "model": s["model"], "notes": d.get("notes", []),
                "understand": d.get("understand"), "code": d.get("code", []), "plan": d.get("plan"), "criteria": d.get("criteria", []),
                "path": s["doc_path"]}

    @app.get("/api/tickets/{key}/study")
    def study_get(key: str, c=Depends(ctx)):
        return _study_view(c[1], key)

    @app.post("/api/tickets/{key}/study")
    def study_run(key: str, c=Depends(ctx)):
        """Fa (o rifa) il pre-studio. Scrive solo in locale; le domande diventano un'azione DA APPROVARE."""
        cfg, store = c
        res = study.run(store, LlmGateway(cfg, store), cfg, repo, _issue(store, key))
        return {**_study_view(store, key), "actions": actions.listing(store), "questions_action": res["questions_action"]}

    @app.post("/api/tickets/{key}/implement")
    def implement_post(key: str, c=Depends(ctx)):
        """Propone un'implementazione dal pre-studio: una correzione come le altre, che non tocca il progetto finche' non la applichi."""
        from ..tickets import implement
        cfg, store = c
        try:
            p = implement.propose(store, LlmGateway(cfg, store), cfg, repo, key)
        except LlmUnavailable as e:
            fail(422, str(e))
        return {"fix_id": p.fix_id, "verification": p.verification, "files": p.files, "explanation": p.explanation}

    @app.get("/api/tickets/{key}/study/html", response_class=HTMLResponse)
    def study_html(key: str, c=Depends(ctx)):
        cfg, store = c
        s = study.get_saved(store, key)
        if s is None or not Path(s["doc_path"]).is_file():
            fail(404, "pre-studio non ancora fatto")
        return study.to_html(Path(s["doc_path"]).read_text(encoding="utf-8"), f"Pre-studio {key}", cfg)

    # ------------------------------------------------------------------ comunicazioni, collegamenti, novita'
    def _comms_view(store, key: str) -> dict:
        c = db.cache_get(store, key)
        issue = Issue.from_dict(c["data"]) if c else Issue(key, "")
        try:
            mail = messages.mail_public(messages.mail_load())
        except TicketError:
            mail = {}
        return {"key": key, "drafts": messages.listing(store, key=key), "log": messages.log(store, key), "links": db.links_get(store, key),
                "events": events.pending(store, key), "stale": events.stale_study(store, key),
                "mail": {"configured": bool(mail), "from": mail.get("from_addr", ""), "host": mail.get("host", "")},
                "recipients": messages.known_recipients(issue)}

    @app.get("/api/tickets/{key}/comms")
    def comms_get(key: str, c=Depends(ctx)):
        return _comms_view(c[1], key)

    @app.post("/api/tickets/{key}/drafts")
    def draft_create(key: str, body: dict = Body(...), c=Depends(ctx)):
        """Crea una BOZZA (non invia nulla): dalle domande del pre-studio (`from_study`) o col testo dato."""
        cfg, store = c
        channel = body.get("channel")
        try:
            if body.get("from_study"):
                saved = study.get_saved(store, key)
                qs = ((saved or {}).get("data", {}).get("understand") or {}).get("questions", [])
                if not qs:
                    fail(422, f"{key}: il pre-studio non ha domande")
                issue = _issue(store, key)
                subject, text = messages.questions_text(issue, qs)
                to = ", ".join(messages.known_recipients(issue)) if channel == "email" else ""
                messages.create(store, key, channel, subject, text, to)
            else:
                if not all(isinstance(body.get(k, ""), str) for k in ("subject", "body", "to")):
                    fail(422, "«subject», «body» e «to» devono essere testo")
                messages.create(store, key, channel, body.get("subject", ""), body.get("body", ""), body.get("to", ""))
        except ValueError as e:
            fail(422, str(e))
        return _comms_view(store, key)

    @app.put("/api/tickets/drafts/{draft_id}")
    def draft_edit(draft_id: int, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        row = next((d for d in messages.listing(store) if d["id"] == draft_id), None)
        if row is None:
            fail(404, "bozza inesistente")
        if not all(body.get(k) is None or isinstance(body.get(k), str) for k in ("to", "subject", "body")):
            fail(422, "«to», «subject» e «body» devono essere testo")
        try:
            messages.update(store, draft_id, to=body.get("to"), subject=body.get("subject"), body=body.get("body"))
        except ValueError as e:
            fail(409, str(e))
        return _comms_view(store, row["key"])

    @app.post("/api/tickets/drafts/{draft_id}/discard")
    def draft_discard(draft_id: int, c=Depends(ctx)):
        cfg, store = c
        row = next((d for d in messages.listing(store) if d["id"] == draft_id), None)
        if row is None:
            fail(404, "bozza inesistente")
        try:
            messages.approve(store, draft_id, False)
        except ValueError as e:
            fail(409, str(e))
        return _comms_view(store, row["key"])

    @app.post("/api/tickets/drafts/{draft_id}/send")
    def draft_send(draft_id: int, body: dict = Body(default={}), c=Depends(ctx)):
        """Invia UNA bozza. `approve: true` e' il «Si', invia» dell'utente su QUESTA bozza, riletta com'e' ora; senza, parte solo se era gia' approvata."""
        cfg, store = c
        row = next((d for d in messages.listing(store) if d["id"] == draft_id), None)
        if row is None:
            fail(404, "bozza inesistente")
        if body.get("approve") is True:
            if body.get("expect_body") != row["body"] or body.get("expect_to", "") != row["to_addr"]:
                fail(409, "la bozza e' cambiata dopo che l'hai letta: ricaricala e rileggila prima di inviare")
            try:
                messages.approve(store, draft_id, True)
            except ValueError as e:
                fail(422, str(e))
        elif row["status"] not in (messages.APPROVED, messages.FAILED):
            fail(409, "la bozza non e' approvata")
        provider = _provider(cfg) if row["channel"] == "comment" else None
        if row["channel"] == "comment" and provider is None:
            fail(422, "nessun collegamento ai ticket: imposta tickets.connection in .aigit/config.yml")
        res = messages.send(store, draft_id, provider)
        return {**_comms_view(store, row["key"]), "result": res}

    @app.post("/api/tickets/{key}/links")
    def link_add(key: str, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        f, sym, why = body.get("file"), body.get("symbol", ""), body.get("reason", "")
        if not (isinstance(f, str) and isinstance(sym, str) and isinstance(why, str)) or not f.strip():
            fail(422, "«file» obbligatorio; «symbol» e «reason» sono testo")
        rel = f.strip().replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        full = (repo / rel).resolve()
        if repo.resolve() not in full.parents or not full.is_file():
            fail(422, f"{f}: non e' un file del progetto")
        db.link_put(store, key, rel, sym.strip(), why.strip()[:300])
        return _comms_view(store, key)

    @app.delete("/api/tickets/{key}/links")
    def link_del(key: str, file: str, symbol: str = "", c=Depends(ctx)):
        cfg, store = c
        if not db.link_del(store, key, file, symbol):
            fail(404, "collegamento inesistente")
        return _comms_view(store, key)

    @app.post("/api/tickets/sync")
    def sync(body: dict = Body(default={}), c=Depends(ctx)):
        """Rilegge i ticket salvati (solo lettura) e registra le novita'."""
        cfg, store = c
        provider = _provider(cfg)
        if provider is None:
            fail(422, "nessun collegamento ai ticket: imposta tickets.connection in .aigit/config.yml")
        keys = body.get("keys")
        if keys is not None and not (isinstance(keys, list) and all(isinstance(k, str) for k in keys)):
            fail(422, "«keys» deve essere una lista di chiavi")
        return events.sync(store, provider, keys)

    @app.get("/api/tickets/reconcile")
    def reconcile_view(c=Depends(ctx)):
        """Problemi che cambierebbero stato perche' il loro ticket e' stato chiuso o riaperto. Non cambia nulla."""
        cfg, store = c
        return {"proposals": reconcile.proposals(store, cfg)}

    @app.post("/api/tickets/reconcile")
    def reconcile_apply(body: dict = Body(...), c=Depends(ctx)):
        """Applica le proposte indicate (solo stato locale del problema; nulla va al sistema di ticket)."""
        cfg, store = c
        fps = body.get("fingerprints")
        if not (isinstance(fps, list) and fps and all(isinstance(f, str) for f in fps)):
            fail(422, "«fingerprints» deve essere una lista di problemi: si applica solo a quelli indicati")
        reconcile.apply(store, cfg, fps)
        return {"proposals": reconcile.proposals(store, cfg)}

    @app.post("/api/tickets/{key}/events/seen")
    def events_seen(key: str, c=Depends(ctx)):
        cfg, store = c
        events.mark_seen(store, key)
        return _comms_view(store, key)

    @app.post("/api/tickets/actions/decide")
    def decide(body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        ids = body.get("ids")
        if not (isinstance(ids, list) and ids and all(isinstance(i, int) and not isinstance(i, bool) for i in ids)):
            fail(422, "«ids» deve essere una lista di numeri: l'approvazione e' sempre per azioni indicate")
        if not isinstance(body.get("approve"), bool):
            fail(422, "«approve» deve essere vero o falso")
        return {"changed": actions.decide(store, ids, body["approve"]), "actions": actions.listing(store)}

    @app.put("/api/tickets/actions/{action_id}")
    def action_edit(action_id: int, body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        row = next((r for r in actions.listing(store) if r["id"] == action_id), None)
        text = body.get("text")
        if row is None or row["kind"] not in ("comment", "question") or not isinstance(text, str) or not text.strip() or len(text) > 20000:
            fail(422, "si modifica solo il testo (non vuoto) di un commento pianificato")
        try:
            actions.update_params(store, action_id, {**row["params"], "text": text.strip()})
        except ValueError as e:
            fail(409, str(e))
        return {"actions": actions.listing(store)}

    @app.post("/api/tickets/actions/run")
    def run(body: dict = Body(default={}), c=Depends(ctx)):
        """Esegue le azioni GIA' approvate dall'utente. Se non ce ne sono non fa nulla."""
        cfg, store = c
        if not actions.listing(store, actions.APPROVED):
            return {"results": [], "actions": actions.listing(store)}
        provider = _provider(cfg)
        if provider is None:
            fail(422, "nessun collegamento ai ticket: imposta tickets.connection in .aigit/config.yml")
        results = actions.run_approved(store, provider, retry_failed=bool(body.get("retry")))
        return {"results": results, "actions": actions.listing(store)}
