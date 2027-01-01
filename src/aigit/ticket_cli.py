"""Comandi `aigit ticket ...`: collegamenti, lettura dei ticket, criteri, azioni da approvare."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .lang import print  # noqa: A004
from . import config as cfgmod
from .store import Store
from .tickets import actions, criteria as crit, db, events, keys as keymod, messages, reconcile, stage as tstage, study
from .tickets.base import Issue, TicketError
from .tickets.connections import load_all, open_provider, public, remove, save


def _out(args, obj, text: str) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False) if getattr(args, "json", False) else text)


def _provider(args, cfg):
    name = args.connection or cfg.get("tickets", {}).get("connection", "")
    if not name:
        raise TicketError("nessun collegamento: imposta tickets.connection in .aigit/config.yml oppure usa --connection NOME")
    return open_provider(name)


def _issue_text(i: Issue) -> str:
    lines = [f"{i.key}  {i.summary}", f"  stato: {i.status}  tipo: {i.issue_type}  assegnato a: {i.assignee or '-'}  segnalato da: {i.reporter or '-'}",
             f"  {i.url}"]
    if i.labels:
        lines.append(f"  etichette: {', '.join(i.labels)}")
    if i.criteria_text:
        lines += ["", "Criteri di accettazione (campo del ticket):", *(f"  {l}" for l in i.criteria_text.splitlines())]
    if i.description:
        lines += ["", "Descrizione:", *(f"  {l}" for l in i.description.splitlines())]
    for s in i.subtasks:
        lines.append(f"  sotto-task {s['key']} [{s['status']}] {s['summary']}")
    for c in i.comments[-5:]:
        lines.append(f"  commento di {c.author}: {c.body[:200]}")
    return "\n".join(lines)


def cmd_ticket(args) -> int:
    from .cli import _repo
    sub = args.ticket_cmd
    try:
        if sub == "connect":
            conn: dict = {"type": args.type}
            if args.type == "jira":
                if not args.url:
                    raise TicketError("--url obbligatorio (es. https://tuaazienda.atlassian.net)")
                conn.update(variant=args.variant, base_url=args.url.rstrip("/"))
                if args.user:
                    conn["user"] = args.user
                if args.auth:
                    conn["auth"] = args.auth
                if args.criteria_field:
                    conn["criteria_field"] = args.criteria_field
                if args.no_verify_tls:
                    conn["verify_tls"] = False
                if args.token_env:
                    conn["token_env"] = args.token_env
                elif args.token:
                    conn["token"] = args.token
                else:
                    raise TicketError("serve --token-env NOME_VARIABILE (consigliato) oppure --token")
                open_provider(args.name, {args.name: conn})                       # controlla subito che sia coerente
            elif args.type == "github":
                if not args.repo:
                    raise TicketError("--repo obbligatorio (proprietario/nome, es. nuspy/AI-Review)")
                conn.update(repo=args.repo)
                if args.url:
                    conn["base_url"] = args.url.rstrip("/")            # GitHub Enterprise: https://ghe.azienda.it/api/v3
                if args.key_prefix:
                    conn["key_prefix"] = args.key_prefix
                if args.no_verify_tls:
                    conn["verify_tls"] = False
                if args.token_env:
                    conn["token_env"] = args.token_env
                elif args.token:
                    conn["token"] = args.token
                else:
                    raise TicketError("serve --token-env NOME_VARIABILE (consigliato) oppure --token")
                open_provider(args.name, {args.name: conn})
            elif args.type == "gitlab":
                if not args.project:
                    raise TicketError("--project obbligatorio (gruppo/nome o id numerico del progetto)")
                conn.update(project=args.project)
                if args.url:
                    conn["base_url"] = args.url.rstrip("/")            # self-managed: https://gitlab.azienda.it/api/v4
                if args.key_prefix:
                    conn["key_prefix"] = args.key_prefix
                if args.no_verify_tls:
                    conn["verify_tls"] = False
                if args.token_env:
                    conn["token_env"] = args.token_env
                elif args.token:
                    conn["token"] = args.token
                else:
                    raise TicketError("serve --token-env NOME_VARIABILE (consigliato) oppure --token")
                open_provider(args.name, {args.name: conn})
            elif args.type == "linear":
                if args.team:
                    conn["team"] = args.team
                if args.url:
                    conn["base_url"] = args.url
                if args.auth:
                    conn["auth"] = args.auth
                if args.token_env:
                    conn["token_env"] = args.token_env
                elif args.token:
                    conn["token"] = args.token
                else:
                    raise TicketError("serve --token-env NOME_VARIABILE (consigliato) oppure --token")
                open_provider(args.name, {args.name: conn})
            elif args.type == "azure":
                if not (args.project and (args.org or args.url)):
                    raise TicketError("--org (organizzazione) e --project obbligatori; per Azure DevOps Server --url https://server/tfs/Collezione")
                conn.update(project=args.project)
                if args.org:
                    conn["organization"] = args.org
                if args.url:
                    conn["base_url"] = args.url.rstrip("/")
                if args.key_prefix:
                    conn["key_prefix"] = args.key_prefix
                if args.criteria_field:
                    conn["criteria_field"] = args.criteria_field
                if args.no_verify_tls:
                    conn["verify_tls"] = False
                if args.token_env:
                    conn["token_env"] = args.token_env
                elif args.token:
                    conn["token"] = args.token
                else:
                    raise TicketError("serve --token-env NOME_VARIABILE (consigliato) oppure --token")
                open_provider(args.name, {args.name: conn})
            elif args.type == "youtrack":
                if not args.url:
                    raise TicketError("--url obbligatorio (es. https://azienda.youtrack.cloud)")
                conn["base_url"] = args.url.rstrip("/")
                if args.project:
                    conn["project"] = args.project                    # sigla del progetto in cui creare i ticket
                if args.no_verify_tls:
                    conn["verify_tls"] = False
                if args.token_env:
                    conn["token_env"] = args.token_env
                elif args.token:
                    conn["token"] = args.token
                else:
                    raise TicketError("serve --token-env NOME_VARIABILE (consigliato) oppure --token")
                open_provider(args.name, {args.name: conn})
            elif args.type == "fake":
                conn["path"] = str(Path(args.path or f"{args.name}.json").resolve())
            save(args.name, conn)
            print(f"collegamento «{args.name}» salvato fuori dal repository. Prova: aigit ticket test {args.name}")
            return 0
        if sub == "connections":
            conns = load_all()
            _out(args, {n: public(c) for n, c in conns.items()},
                 "\n".join(f"{n}: {json.dumps(public(c), ensure_ascii=False)}" for n, c in conns.items()) or "nessun collegamento")
            return 0
        if sub == "disconnect":
            print("rimosso" if remove(args.name) else "collegamento inesistente")
            return 0
        if sub == "test":
            who = open_provider(args.name).test_connection()
            print(f"ok: collegato come {who}")
            return 0
        if sub == "mail-connect":
            conf = {"host": args.host, "security": args.security, "from_addr": args.sender}
            if args.port:
                conf["port"] = args.port
            if args.user:
                conf["user"] = args.user
                if args.password_env:
                    conf["password_env"] = args.password_env
                elif args.password:
                    conf["password"] = args.password
                else:
                    raise TicketError("con --user serve --password-env NOME_VARIABILE (consigliato) oppure --password")
            messages.mail_save(conf)
            print(f"posta salvata fuori dal repository ({messages.mail_path()}). Prova (non manda nulla): aigit ticket mail-test")
            return 0
        if sub == "mail-show":
            c = messages.mail_load()
            print(json.dumps(messages.mail_public(c), indent=2, ensure_ascii=False) if c else "posta non configurata")
            return 0
        if sub == "mail-test":
            print(f"ok: collegato a {messages.mail_test()} (nessun messaggio inviato)")
            return 0
        if sub == "mail-disconnect":
            print("rimossa" if messages.mail_remove() else "posta non configurata")
            return 0
        if sub == "webhook-secret":
            import secrets as _secrets
            conns = load_all()
            if args.name not in conns:
                raise TicketError(f"collegamento «{args.name}» sconosciuto")
            sec = _secrets.token_urlsafe(24)
            conns[args.name]["webhook_secret"] = sec
            save(args.name, conns[args.name])
            print(f"segreto del webhook per «{args.name}» (lo vedi solo ora, e' salvato fuori dal repository):\n  {sec}\n"
                  f"Mettilo come segreto del webhook nel sistema di ticket e indirizza le notifiche a  http://<tuo-indirizzo>:<porta>/hook/{args.name}\n"
                  "poi avvia il ricevitore con `aigit ticket webhook`. Aigit non apre nulla su Internet da solo.")
            return 0
        if sub == "webhook":
            from .tickets import webhook
            webhook.serve(_repo(args), args.bind, args.port)
            return 0

        repo = _repo(args)
        cfg = cfgmod.load(repo)
        store = Store(repo)
        try:
            return _with_store(args, sub, repo, cfg, store)
        finally:
            store.close()
    except TicketError as e:
        print(json.dumps({"ok": False, "error": str(e)}) if getattr(args, "json", False) else f"errore: {e}", file=sys.stdout)
        return 1


def _with_store(args, sub, repo, cfg, store) -> int:
    if sub == "show":
        issue = None
        if not args.refresh:
            c = db.cache_get(store, args.key)
            issue = Issue.from_dict(c["data"]) if c else None
        if issue is None:
            issue, src, note = tstage.fetch(store, _provider(args, cfg), args.key)
            if issue is None:
                raise TicketError(note)
        _out(args, issue.as_dict(), _issue_text(issue))
        return 0
    if sub == "search":
        found = _provider(args, cfg).search(args.jql, args.limit)
        for i in found:
            db.cache_put(store, i.key, i.updated, i.as_dict())
        _out(args, [{"key": i.key, "summary": i.summary, "status": i.status, "url": i.url} for i in found],
             "\n".join(f"{i.key:<12} [{i.status}] {i.summary}" for i in found) or "nessun risultato")
        return 0
    if sub == "keys":
        from .cli import _parse_scope
        sc = _parse_scope(repo, args.scope, cfg)
        ks = keymod.for_scope(repo, sc.ref_range, cfg["tickets"]["key_regex"])
        _out(args, ks, ", ".join(ks) or "nessun ticket trovato nel branch o nei commit")
        return 0
    if sub == "criteria":
        c = db.cache_get(store, args.key)
        issue = Issue.from_dict(c["data"]) if c and not args.refresh else tstage.fetch(store, _provider(args, cfg), args.key)[0]
        if issue is None:
            raise TicketError(f"{args.key}: ticket non disponibile")
        if args.set:
            texts = (sys.stdin.read() if args.set == "-" else Path(args.set).read_text(encoding="utf-8")).splitlines()
            items = crit.set_criteria(store, issue, [t.lstrip("-* ").strip() for t in texts])
            res = {"items": items, "origin": "corretti a mano", "edited": True, "note": ""}
        else:
            from .llm import LlmGateway
            gw = LlmGateway(cfg, store)
            res = crit.get_criteria(store, gw, issue, refresh=args.refresh)
        _out(args, res, f"criteri di {args.key} ({res['origin']})" + (f" - {res['note']}" if res["note"] else "") + "\n"
             + "\n".join(f"  {i['id']}: {i['text']}" for i in res["items"]))
        return 0
    if sub == "check":
        from .cli import _parse_scope
        from .llm import LlmGateway
        c = db.cache_get(store, args.key)
        issue = Issue.from_dict(c["data"]) if c and not args.refresh else tstage.fetch(store, _provider(args, cfg), args.key)[0]
        if issue is None:
            raise TicketError(f"{args.key}: ticket non disponibile")
        gw = LlmGateway(cfg, store)
        items = crit.get_criteria(store, gw, issue)["items"]
        chk = crit.check_conformance(store, gw, cfg, _parse_scope(repo, args.scope, cfg), issue, items, 0)
        _out(args, {k: v for k, v in chk.items() if k != "findings"},
             (chk["note"] + "\n" if chk["note"] else "") + "\n".join(
                 f"  {r['id']} {r['status']:<12} ({r['confidence']:.2f}) {r['note']}" for r in chk["results"]))
        return 0
    if sub == "study":
        from .llm import LlmGateway
        c = db.cache_get(store, args.key)
        issue = Issue.from_dict(c["data"]) if c and not args.refresh else tstage.fetch(store, _provider(args, cfg), args.key)[0]
        if issue is None:
            raise TicketError(f"{args.key}: ticket non disponibile")
        res = study.run(store, LlmGateway(cfg, store), cfg, repo, issue)
        if args.html:
            hp = Path(res["path"]).with_suffix(".html")
            hp.write_text(study.to_html(res["document"], f"Pre-studio {issue.key}", cfg), encoding="utf-8")
            res["html"] = str(hp)
        d = res["data"]
        lines = [f"pre-studio di {args.key} (versione {res['version']}): {res['path']}"]
        if args.html:
            lines.append(f"  html: {res['html']}")
        lines.append(f"  criteri: {len(d['criteria'])}  file candidati: {len(d['code'])}  domande: {len((d['understand'] or {}).get('questions', []))}")
        lines += [f"  nota: {n}" for n in d["notes"]]
        if res["questions_action"]:
            lines.append("  un commento con le domande aspetta la tua approvazione (aigit ticket actions)")
        _out(args, {k: v for k, v in res.items() if k != "document"}, chr(10).join(lines))
        return 0
    if sub == "implement":
        from .llm import LlmGateway
        from .llm.gateway import LlmUnavailable
        from .tickets import implement
        try:
            p = implement.propose(store, LlmGateway(cfg, store), cfg, repo, args.key, verify=not args.no_verify)
        except LlmUnavailable as e:
            raise TicketError(str(e)) from e
        out = {"fix_id": p.fix_id, "verification": p.verification, "files": p.files, "explanation": p.explanation, "checks": p.checks, "committed": False}
        _out(args, out, f"proposta #{p.fix_id} per {args.key}: verifica «{p.verification}», file: {', '.join(p.files)}\n  {p.explanation}\n"
                       f"  guardala con `aigit fix show {p.fix_id}`, applicala con `aigit fix apply {p.fix_id}` (non fa commit)")
        return 0
    if sub in ("link", "unlink", "links"):
        if sub == "links":
            rows = db.links_get(store, args.key)
            _out(args, rows, "\n".join(f"{r['key']:<12} {r['file']}" + (f" ({r['symbol']})" if r["symbol"] else "") + (f"  - {r['reason']}" if r["reason"] else "")
                                       for r in rows) or "nessun collegamento")
            return 0
        rel = args.file.replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        full = (repo / rel).resolve()
        if repo.resolve() not in full.parents or not full.is_file():
            raise TicketError(f"{args.file}: non e' un file del progetto")
        if sub == "unlink":
            print("collegamento tolto" if db.link_del(store, args.key, rel, args.symbol or "") else "collegamento inesistente")
            return 0
        db.link_put(store, args.key, rel, args.symbol or "", args.reason or "")
        print(f"{args.key} collegato a {rel}" + (f" ({args.symbol})" if args.symbol else "") + ": comparira' nel pre-studio e nei report")
        return 0
    if sub == "sync":
        res = events.sync(store, _provider(args, cfg), args.keys or None)
        lines = [f"letti {res['checked']} ticket"] + [f"  {k}: {x['kind']} - {x['detail']}" for k, v in res["news"].items() for x in v] \
            + [f"  ERRORE {k}: {m}" for k, m in res["errors"].items()]
        _out(args, res, "\n".join(lines))
        return 1 if res["errors"] else 0
    if sub == "finding-link":
        from .cli import _resolve_fp
        fp = _resolve_fp(store, args.fingerprint)
        if args.remove:
            print("collegamento tolto" if reconcile.unlink(store, fp, args.key) else "collegamento inesistente")
            return 0
        reconcile.link(store, fp, args.key, "manual")
        print(f"problema {fp[:8]} collegato a {args.key}: quando il ticket sara' chiuso `aigit ticket reconcile` proporra' di segnarlo corretto")
        return 0
    if sub == "reconcile":
        from .cli import _resolve_fp
        fps = [_resolve_fp(store, f) for f in args.fingerprints] or None
        props = reconcile.proposals(store, cfg)
        if fps is not None:
            props = [p for p in props if p["fingerprint"] in fps]
        if args.apply:
            done = reconcile.apply(store, cfg, [p["fingerprint"] for p in props])
            _out(args, {"applied": done}, "\n".join(f"#{p['fingerprint'][:8]} {p['from']} → {p['to']}  ({p['why']})" for p in done)
                 or "niente da cambiare")
            return 0
        _out(args, {"proposals": props, "applied": False},
             "\n".join(f"#{p['fingerprint'][:8]} {p['from']} → {p['to']}  {p['file']}  ({p['why']})" for p in props)
             + ("\nnon e' cambiato nulla: per applicare `aigit ticket reconcile --apply`" if props else "niente da cambiare"))
        return 0
    if sub == "events":
        rows = events.pending(store, args.key, include_seen=args.all)
        n = events.mark_seen(store, args.key) if args.mark_seen else 0
        _out(args, rows, "\n".join(f"{r['key']:<12} {r['kind']:<8} {r['detail']}  ({r['source']})" for r in rows) or "nessuna novita'")
        if n:
            print(f"{n} novita' segnate come viste")
        return 0
    if sub == "ask":
        saved = study.get_saved(store, args.key)
        qs = ((saved or {}).get("data", {}).get("understand") or {}).get("questions", [])
        if not qs:
            raise TicketError(f"{args.key}: nessuna domanda nel pre-studio (aigit ticket study {args.key})")
        c = db.cache_get(store, args.key)
        issue = Issue.from_dict(c["data"]) if c else Issue(args.key, "")
        subject, body = messages.questions_text(issue, qs)
        made = []
        if args.channel in ("email", "both"):
            to = args.to or ", ".join(messages.known_recipients(issue))
            made.append(messages.create(store, args.key, "email", subject, body, to))
        if args.channel in ("comment", "both"):
            made.append(messages.create(store, args.key, "comment", "", body, ""))
        _out(args, {"drafts": made}, f"bozze {made} create per {args.key}: non e' partito nulla. Controlla con `aigit ticket drafts`, "
                                     "correggi con `draft-edit`, poi `aigit ticket send ID --approve`")
        return 0
    if sub == "drafts":
        rows = messages.listing(store, args.status, args.key)
        _out(args, rows, "\n".join(f"#{r['id']:<4} {r['status']:<9} {r['channel']:<8} {r['key']:<10} a: {r['to_addr'] or '-'}  {r['subject']}" for r in rows) or "nessuna bozza")
        return 0
    if sub == "draft-edit":
        body = None
        if args.body_file:
            body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text(encoding="utf-8")
        try:
            messages.update(store, args.id, to=args.to, subject=args.subject, body=body)
        except ValueError as e:
            raise TicketError(str(e)) from e
        print(f"bozza #{args.id} modificata (da approvare di nuovo)")
        return 0
    if sub in ("draft-approve", "draft-discard"):
        try:
            messages.approve(store, args.id, sub == "draft-approve")
        except ValueError as e:
            raise TicketError(str(e)) from e
        print(f"bozza #{args.id} " + ("approvata: ora si puo' inviare" if sub == "draft-approve" else "scartata"))
        return 0
    if sub == "send":
        row = next((r for r in messages.listing(store) if r["id"] == args.id), None)
        if row is None:
            raise TicketError(f"bozza #{args.id} inesistente")
        if args.approve:
            try:
                messages.approve(store, args.id, True)
            except ValueError as e:
                raise TicketError(str(e)) from e
        elif row["status"] not in (messages.APPROVED, messages.FAILED):
            raise TicketError(f"bozza #{args.id} non approvata: rileggila e rilancia con --approve (o `aigit ticket draft-approve {args.id}`)")
        provider = _provider(args, cfg) if row["channel"] == "comment" else None
        res = messages.send(store, args.id, provider)
        _out(args, res, res.get("message") or f"NON inviata: {res['error']}")
        return 0 if res["ok"] else 1
    if sub == "pushes":
        from .tickets import finalize
        rows = finalize.history(store, args.limit)
        _out(args, rows, chr(10).join(f"{r['sha'][:7]} {r['remote']} {r['ref']:<28} {r['status']:<8} {', '.join(r['keys'])}  {r['note']}" for r in rows) or "nessun push seguito")
        return 0
    if sub == "actions":
        rows = actions.listing(store, args.status)
        _out(args, rows, "\n".join(f"#{r['id']:<4} {r['status']:<9} {r['kind']:<12} {r['summary']}" + (f"  ERRORE: {r['error']}" if r["error"] else "")
                                   for r in rows) or "nessuna azione")
        return 0
    if sub in ("approve", "reject"):
        if not args.ids and not args.all:
            raise TicketError(f"indica gli id da {'approvare' if sub == 'approve' else 'rifiutare'} oppure --all")
        done = actions.decide(store, None if args.all else args.ids, sub == "approve")
        _out(args, {"changed": done}, f"{len(done)} azioni {'approvate' if sub == 'approve' else 'rifiutate'}: {done}")
        return 0
    if sub == "edit":
        row = next((r for r in actions.listing(store) if r["id"] == args.id), None)
        if row is None or row["kind"] not in ("comment", "question"):
            raise TicketError("si modifica solo il testo di un commento pianificato")
        text = sys.stdin.read() if args.text_file == "-" else Path(args.text_file).read_text(encoding="utf-8")
        try:
            actions.update_params(store, args.id, {"text": text.strip()})
        except ValueError as e:
            raise TicketError(str(e)) from e
        print(f"azione #{args.id} modificata (ancora da approvare)")
        return 0
    if sub == "run":
        pending = actions.listing(store, actions.APPROVED)
        if not pending and not args.retry:
            _out(args, [], "nessuna azione approvata da eseguire (vedi `aigit ticket actions`, poi `aigit ticket approve`)")
            return 0
        results = actions.run_approved(store, _provider(args, cfg), retry_failed=args.retry)
        _out(args, results, "\n".join((f"  ok  #{r['id']} {r['message']}" if r["ok"] else f"  NO  #{r['id']} {r['error']}") for r in results))
        return 0 if all(r["ok"] for r in results) else 1
    raise TicketError(f"sottocomando «{sub}» sconosciuto")


def add_parser(sub) -> None:
    s = sub.add_parser("ticket", help="ticket (Jira Cloud / Data Center): collegamenti, criteri, azioni da approvare")
    s.add_argument("--connection", help="nome del collegamento (default: tickets.connection del progetto)")
    ts = s.add_subparsers(dest="ticket_cmd", required=True)

    a = ts.add_parser("connect", help="salva un collegamento (le credenziali stanno fuori dal repository)")
    a.add_argument("name")
    a.add_argument("--type", default="jira", choices=["jira", "github", "gitlab", "linear", "azure", "youtrack", "fake"])
    a.add_argument("--variant", default="cloud", choices=["cloud", "datacenter"], help="Jira Cloud (REST v3) o Data Center/Server (REST v2)")
    a.add_argument("--url", help="indirizzo base, es. https://azienda.atlassian.net")
    a.add_argument("--user", help="Cloud: email dell'account; Data Center con --auth basic: nome utente")
    a.add_argument("--auth", choices=["basic", "bearer"], help="default: basic su Cloud, bearer (Personal Access Token) su Data Center")
    a.add_argument("--token-env", help="nome della variabile d'ambiente che contiene il token (consigliato: non resta in nessun file)")
    a.add_argument("--token", help="il token; resta in tickets.json fuori dal repository (e nella cronologia della shell)")
    a.add_argument("--criteria-field", help="id del campo personalizzato dei criteri di accettazione, es. customfield_10042")
    a.add_argument("--no-verify-tls", action="store_true", help="accetta certificati non validi (solo per un Data Center interno)")
    a.add_argument("--repo", help="solo GitHub: proprietario/nome del repository delle issue")
    a.add_argument("--key-prefix", help="solo GitHub/GitLab: prefisso delle chiavi di aigit (default GH o GL, cioe' GH-123 / GL-123)")
    a.add_argument("--team", help="solo Linear: chiave del team (es. ENG) in cui creare i ticket")
    a.add_argument("--project", help="GitLab: percorso (gruppo/nome) o id numerico; Azure DevOps: nome del progetto; YouTrack: sigla del progetto in cui creare")
    a.add_argument("--org", help="solo Azure DevOps: organizzazione (dev.azure.com/ORG)")
    a.add_argument("--path", help="solo per il tipo fake: file JSON dove vivono i ticket di prova")
    a = ts.add_parser("connections", help="collegamenti salvati (senza segreti)")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("disconnect", help="toglie un collegamento")
    a.add_argument("name")
    a = ts.add_parser("test", help="prova un collegamento")
    a.add_argument("name")

    a = ts.add_parser("show", help="un ticket (dalla copia locale; --refresh lo rilegge)")
    a.add_argument("key")
    a.add_argument("--refresh", action="store_true")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("search", help="cerca con JQL")
    a.add_argument("jql")
    a.add_argument("--limit", type=int, default=25)
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("keys", help="i ticket citati dal branch e dai commit di uno scope")
    a.add_argument("--scope", default="range:@{u}..HEAD")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("criteria", help="criteri di accettazione (dal modello o dal testo); --set li scrive a mano")
    a.add_argument("key")
    a.add_argument("--refresh", action="store_true", help="rifa i criteri dal ticket, anche se corretti a mano")
    a.add_argument("--set", metavar="FILE|-", help="un criterio per riga, da file o da stdin")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("check", help="il modello confronta il diff con i criteri del ticket (senza cambiare nulla)")
    a.add_argument("key")
    a.add_argument("--scope", default="range:@{u}..HEAD")
    a.add_argument("--refresh", action="store_true")
    a.add_argument("--json", action="store_true")

    a = ts.add_parser("study", help="pre-studio di un ticket: cosa chiede, quale codice tocca, piano e domande (con diagrammi Mermaid)")
    a.add_argument("key")
    a.add_argument("--refresh", action="store_true", help="rilegge prima il ticket dal sistema")
    a.add_argument("--html", action="store_true", help="scrive anche la pagina HTML con i diagrammi disegnati")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("implement", help="proponi un'implementazione del ticket dal suo pre-studio (si applica solo con `aigit fix apply`, mai un commit)")
    a.add_argument("key")
    a.add_argument("--no-verify", action="store_true", help="non provarla nella copia temporanea")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("pushes", help="i push seguiti dal finalizzatore (arrivati sul remote o scaduti)")
    a.add_argument("--limit", type=int, default=20)
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("link", help="collega a mano un ticket a un file (e simbolo) del progetto: resta nel pre-studio")
    a.add_argument("key")
    a.add_argument("--file", required=True)
    a.add_argument("--symbol", help="funzione o classe nel file")
    a.add_argument("--reason", help="perche' c'entra")
    a = ts.add_parser("unlink", help="toglie un collegamento ticket -> codice")
    a.add_argument("key")
    a.add_argument("--file", required=True)
    a.add_argument("--symbol")
    a = ts.add_parser("links", help="collegamenti ticket -> codice")
    a.add_argument("key", nargs="?")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("sync", help="rilegge i ticket salvati (solo lettura) e registra le novita': nuovi commenti, stato cambiato")
    a.add_argument("keys", nargs="*")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("finding-link", help="collega un problema a un ticket gia' esistente (quelli creati da aigit si collegano da soli)")
    a.add_argument("fingerprint")
    a.add_argument("key")
    a.add_argument("--remove", action="store_true")
    a = ts.add_parser("reconcile", help="ticket chiuso -> problema collegato «corretto»: mostra cosa cambierebbe, con --apply lo fa")
    a.add_argument("fingerprints", nargs="*")
    a.add_argument("--apply", action="store_true")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("events", help="novita' sui ticket non ancora viste")
    a.add_argument("key", nargs="?")
    a.add_argument("--all", action="store_true", help="anche quelle gia' viste")
    a.add_argument("--mark-seen", action="store_true")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("webhook-secret", help="crea il segreto con cui un sistema di ticket firma i suoi webhook (salvato fuori dal repository)")
    a.add_argument("name")
    a = ts.add_parser("webhook", help="avvia il ricevitore dei webhook (POST /hook/<collegamento>); solo lettura dei ticket, in ascolto su 127.0.0.1")
    a.add_argument("--bind", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8790)
    a = ts.add_parser("mail-connect", help="configura il server SMTP per le email (fuori dal repository)")
    a.add_argument("--host", required=True)
    a.add_argument("--port", type=int)
    a.add_argument("--security", default="starttls", choices=["ssl", "starttls", "none"])
    a.add_argument("--user")
    a.add_argument("--password-env", help="variabile d'ambiente con la password (consigliato)")
    a.add_argument("--password")
    a.add_argument("--from", dest="sender", required=True, help="indirizzo del mittente")
    ts.add_parser("mail-show", help="la configurazione della posta, senza password")
    ts.add_parser("mail-test", help="si collega e si autentica al server SMTP (non manda nessun messaggio)")
    ts.add_parser("mail-disconnect", help="toglie la configurazione della posta")
    a = ts.add_parser("ask", help="prepara BOZZE con le domande del pre-studio (email e/o commento): non invia nulla")
    a.add_argument("key")
    a.add_argument("--channel", default="email", choices=["email", "comment", "both"])
    a.add_argument("--to", help="destinatari email separati da virgola (default: gli indirizzi trovati nel ticket)")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("drafts", help="bozze di messaggi e il loro stato")
    a.add_argument("key", nargs="?")
    a.add_argument("--status", choices=["draft", "approved", "sent", "failed", "discarded"])
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("draft-edit", help="modifica una bozza (torna da approvare)")
    a.add_argument("id", type=int)
    a.add_argument("--to")
    a.add_argument("--subject")
    a.add_argument("--body-file", metavar="FILE|-")
    a = ts.add_parser("draft-approve", help="approva una bozza dopo averla letta")
    a.add_argument("id", type=int)
    a = ts.add_parser("draft-discard", help="scarta una bozza")
    a.add_argument("id", type=int)
    a = ts.add_parser("send", help="invia UNA bozza; senza --approve parte solo se l'hai gia' approvata")
    a.add_argument("id", type=int)
    a.add_argument("--approve", action="store_true", help="la approvi ora (dopo averla letta) e la invii")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("actions", help="azioni pianificate verso il sistema di ticket e il loro stato")
    a.add_argument("--status", choices=["planned", "approved", "done", "failed", "rejected", "superseded"])
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("approve", help="approva azioni pianificate (nessuna parte senza questo)")
    a.add_argument("ids", nargs="*", type=int)
    a.add_argument("--all", action="store_true")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("reject", help="rifiuta azioni pianificate")
    a.add_argument("ids", nargs="*", type=int)
    a.add_argument("--all", action="store_true")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("edit", help="cambia il testo di un commento pianificato prima di approvarlo")
    a.add_argument("id", type=int)
    a.add_argument("--text-file", required=True, metavar="FILE|-")
    a = ts.add_parser("run", help="esegue le azioni approvate")
    a.add_argument("--retry", action="store_true", help="ritenta anche quelle approvate che erano fallite")
    a.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_ticket)
