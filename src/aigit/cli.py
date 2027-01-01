"""Comando `aigit`: install/uninstall, review, gate, findings, mark, baseline, deps, push/commit, hook."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from .lang import print  # noqa: A004
from . import config as cfgmod
from . import lang
from . import gitutil, hooks, scope as scopemod
from .models import STATUS_DEFERRED, STATUS_FALSE_POSITIVE, STATUS_ACCEPTED, Severity
from .pipeline import STEPS, finding_rows, run_review, unfinished
from .sarif import to_sarif
from .store import Store

_ANSI = {4: "\033[1;31m", 3: "\033[31m", 2: "\033[33m", 1: "\033[36m", 0: "\033[90m"}
_MARKS = {"false_positive": "falso positivo", "accepted": "rischio accettato", "deferred": "rinviato/debito",
          "fixed": "corretto"}


def _repo(args) -> Path:
    return gitutil.repo_root(Path(args.repo).resolve() if getattr(args, "repo", None) else Path.cwd())


def _parse_scope(repo: Path, spec: str, cfg: dict):
    kind, _, arg = spec.partition(":")
    return scopemod.build(repo, kind, arg, cfg["paths"]["exclude"])


def _print_findings(rows: list[dict], out=sys.stderr, color: bool | None = None) -> None:
    color = out.isatty() if color is None else color
    for r in rows:
        sev = Severity(r["severity"])
        tag = f"{sev.label.upper():8}"
        if color:
            tag = f"{_ANSI[int(sev)]}{tag}\033[0m"
        grey = r["status"] != "open"
        where = f"{r['file']}:{r['line_start']}" if r["line_start"] else r["file"]
        flag = "BLOCCA " if r.get("blocking") else ""
        st = f" [{_MARKS.get(r['status'], r['status'])}]" if grey else ""
        pre = " (preesistente)" if not r["on_changed_line"] else ""
        print(f"  {flag}{tag} {where} [{r['source']}:{r['rule_id']}] {r['message']}{st}{pre}  #{r['fingerprint'][:8]}",
              file=out)


def _summarize(outcome, store: Store, out=sys.stderr) -> None:
    rows = finding_rows(store, outcome.review_id)
    for run in outcome.runs:
        if not run.available:
            print(f"  (analizzatore {run.name} saltato: {run.skipped_reason})", file=out)
        elif run.error:
            print(f"  (analizzatore {run.name} in errore: {run.error})", file=out)
    if outcome.llm:
        l = outcome.llm
        if l.get("enabled"):
            g = l.get("gateway", {})
            print(f"  LLM ({l['mode']}, {'locale' if l.get('local') else 'CLOUD'}, {l['provider']}): {l['units']} unità, "
                  f"{g.get('calls', 0)} chiamate ({g.get('cached', 0)} da cache), {l['findings']} finding, "
                  f"{l['triage_false_positive']} probabili falsi positivi", file=out)
        else:
            print(f"  (controllo LLM non eseguito: {l.get('skipped')})", file=out)
    if outcome.dep_summary:
        d = outcome.dep_summary
        print(f"  librerie: {d['total']} controllate, {d['vulnerable']} vulnerabili, "
              f"{d['unverified']} non verificabili, {d['from_cache']} dallo stato salvato", file=out)
    _print_findings(rows, out)
    tk = getattr(outcome, "tickets", None)
    if tk and tk.enabled:
        for n in tk.notes:
            print(f"  (ticket: {n})", file=out)
        if tk.keys:
            print(f"  ticket: {', '.join(tk.keys)}", file=out)
        if tk.planned:
            print(f"  {len(tk.planned)} azioni sui ticket aspettano la tua approvazione: `aigit ticket actions`", file=out)
    if outcome.report_path:
        print(f"  documento: {outcome.report_path}", file=out)
    elif outcome.report_error:
        print(f"  (documento non generato: {outcome.report_error})", file=out)
    print(f"review #{outcome.review_id} [{outcome.scope.label}]: {len(rows)} finding, "
          f"{len(outcome.blocking)} bloccanti -> {'BLOCCATO' if outcome.blocked else 'ok'}"
          f"{' - INCOMPLETA: ' + unfinished(outcome.llm) if outcome.llm and unfinished(outcome.llm) else ''}", file=out)


# ---------------------------------------------------------------------------- comandi
def cmd_install(args) -> int:
    repo = _repo(args)
    cfgmod.write_default(repo)
    Store(repo).close()
    p = hooks.install(repo, "pre-push")
    print(f"hook pre-push installato: {p}")
    from . import spec as specmod
    sp, created = specmod.init(repo, cfgmod.load(repo))
    print(f"specifiche di review: {sp} ({'creato col modello: scrivici le tue regole' if created else 'gia presente'})")
    if args.pre_commit:
        print(f"hook pre-commit installato: {hooks.install(repo, 'pre-commit')}")
    return 0


def cmd_uninstall(args) -> int:
    repo = _repo(args)
    names = ["pre-commit"] if args.pre_commit else ["pre-push", "pre-commit"]
    for n in names:
        print(f"{n}: {'rimosso' if hooks.uninstall(repo, n) else 'non installato da aigit'}")
    return 0


def cmd_review(args) -> int:
    repo = _repo(args)
    try:
        cfg = cfgmod.override(cfgmod.load(repo), args.set or [])
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    try:
        sc = _parse_scope(repo, args.scope, cfg)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    store = Store(repo)
    if args.llm:
        cfg["gate"]["llm_mode"] = args.llm
    if "tests" in (args.steps or "").split(","):            # chiesto per nome: vale anche se la misura e' spenta nelle impostazioni
        cfg["analyzers"]["coverage"]["enabled"] = True
    write, close = _writer(args.live)
    try:
        outcome = run_review(store, sc, cfg, recheck_deps=args.recheck_deps, with_deps=not args.no_deps,
                             dep_mode=args.deps_mode, on_event=write,
                             steps=args.steps.split(",") if args.steps else STEPS)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    finally:
        close()
    rows = finding_rows(store, outcome.review_id)
    if args.json:
        broken = {r.name: r.error for r in outcome.runs if r.error}
        if outcome.llm and (left := unfinished(outcome.llm)):
            broken["model"] = left
        for name, why in broken.items():
            print(f"{name} NON eseguito: {why}", file=sys.stderr)
        print(json.dumps({"review_id": outcome.review_id, "blocked": outcome.blocked, "not_run": broken, "findings": rows}, indent=2))
    else:
        _summarize(outcome, store, sys.stdout)
    if args.sarif:
        Path(args.sarif).write_text(json.dumps(to_sarif(rows), indent=2), encoding="utf-8")
    store.close()
    return 1 if outcome.blocked else 0


def cmd_report(args) -> int:
    from . import report
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    rv = store.db.execute("SELECT id FROM review WHERE id=?", (args.review,)).fetchone() if args.review         else store.latest_review()
    if not rv:
        print("nessuna review", file=sys.stderr)
        return 2
    p = report.generate(store, rv["id"], cfg)
    print(p)
    if args.open:
        import os
        os.startfile(p) if hasattr(os, "startfile") else subprocess.call(["xdg-open", str(p)])
    store.close()
    return 0


def cmd_export(args) -> int:
    from .report import export as exp
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    rv = store.db.execute("SELECT id FROM review WHERE id=?", (args.review,)).fetchone() if args.review         else store.latest_review()
    if not rv:
        print("nessuna review", file=sys.stderr)
        return 2
    try:
        files = exp.export(store, rv["id"], cfg, args.format, Path(args.out) if args.out else None)
    except exp.ExportError as e:
        print(f"export non riuscito: {e}", file=sys.stderr)
        return 1
    finally:
        store.close()
    for f in files:
        print(f)
    if args.open and files:
        import os
        main_file = next((f for f in files if f.suffix in (".html", ".pdf")), files[0])
        os.startfile(main_file) if hasattr(os, "startfile") else subprocess.call(["xdg-open", str(main_file)])
    return 0


def _gateway(args):
    from .llm import LlmGateway
    repo = _repo(args)
    return repo, LlmGateway(cfgmod.load(repo))


def cmd_llm(args) -> int:
    from .llm.gateway import ROLES, LlmUnavailable
    from .llm.lenses import load_lenses
    repo, gw = _gateway(args)
    if args.llm_cmd == "status":
        try:
            reg = gw.registry
        except LlmUnavailable as e:
            print(e)
            return 1
        print(f"registro: {reg.path}")
        from llmswitch.providers import TYPES
        from .llm.gateway import _is_local
        pub = reg.public()
        raw = {p.get('id'): p for p in reg.load().get('providers', [])}
        for p in pub["providers"]:
            loc = _is_local(raw.get(p['id'], {}), TYPES.get(p['type'], {}))
            print(f"  provider {p['id']:<14} {p['type']:<12} modello {p['model'] or '-':<30} "
                  f"{'locale' if loc else 'CLOUD'}")
        if not pub["providers"]:
            print("  nessun provider: aigit llm add <tipo> --model <modello>  (poi aigit llm use all <id>)")
        for role in ROLES:
            ok, why = gw.available(role)
            print(f"  ruolo {role:<8} -> {'OK ' + why if ok else 'non disponibile: ' + why}")
        print(f"  consenso cloud: {'SI' if gw.lcfg.get('cloud_consent') else 'no'}; "
              f"caricamento modelli in VRAM: {'si' if gw.lcfg.get('load_models') else 'mai'}")
        return 0
    if args.llm_cmd == "add":
        prov = {"type": args.type, "model": args.model or ""}
        for k, v in (("base_url", args.base_url), ("api_key", args.api_key), ("id", args.id)):
            if v:
                prov[k] = v
        print(gw.registry.add(prov).get("id", "ok"))
        return 0
    if args.llm_cmd == "use":
        roles = ROLES if args.role == "all" else (args.role,)
        for r in roles:
            gw.registry.assign(r, args.provider)
        print(f"assegnato {args.provider} a: {', '.join(roles)}")
        return 0
    if args.llm_cmd == "test":
        try:
            r = gw.complete(args.role, "You answer with a single word.", "Reply with the single word: ok",
                            use_cache=False, max_tokens=64)
        except LlmUnavailable as e:
            print(f"NON funziona: {e}")
            return 1
        print(f"risposta: {r.text!r}  modello: {r.model}  provider: {r.provider}  {r.seconds:.1f}s")
        return 0
    if args.llm_cmd == "lenses":
        enabled = set(gw.lcfg.get("lenses", []))
        for l in load_lenses(repo).values():
            print(f"  {'[x]' if l.id in enabled else '[ ]'} {l.id:<14} {l.name:<28} {l.category:<13} "
                  f"{'blocca' if l.blocking else 'consiglia':<9} ({l.source})")
        return 0
    return 2


def cmd_gate(args) -> int:
    repo = _repo(args)
    store = Store(repo)
    last = store.latest_review()
    if not last:
        print("nessuna review", file=sys.stderr)
        return 2
    blocking = [r for r in store.findings(last["id"]) if r["blocking"]]
    if args.json:
        print(json.dumps({"review_id": last["id"], "blocked": bool(blocking), "blocking": [
            {"fingerprint": r["fingerprint"], "file": r["file"], "line": r["line_start"], "severity": Severity(r["severity"]).label,
             "rule": f"{r['source']}:{r['rule_id']}", "message": r["message"]} for r in blocking]}, indent=2))
    else:
        print(f"review #{last['id']}: {len(blocking)} bloccanti")
    store.close()
    return 1 if blocking else 0


def cmd_findings(args) -> int:
    repo = _repo(args)
    store = Store(repo)
    last = store.latest_review()
    rows = finding_rows(store, last["id"]) if last else []
    if args.status:
        rows = [r for r in rows if r["status"] == args.status]
    if args.min_severity:
        rows = [r for r in rows if r["severity"] >= int(Severity.parse(args.min_severity))]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        _print_findings(rows, sys.stdout)
    store.close()
    return 0


def _resolve_fp(store: Store, prefix: str) -> str:
    rows = store.db.execute("SELECT DISTINCT fingerprint FROM finding WHERE fingerprint LIKE ?", (prefix + "%",)).fetchall()
    if len(rows) != 1:
        raise SystemExit(f"fingerprint '{prefix}': {'nessuno' if not rows else 'ambiguo'}")
    return rows[0][0]


def cmd_mark(args) -> int:
    repo = _repo(args)
    store = Store(repo)
    fp = _resolve_fp(store, args.fingerprint)
    status = {"false-positive": STATUS_FALSE_POSITIVE, "accepted": STATUS_ACCEPTED, "deferred": STATUS_DEFERRED}[args.status]
    store.mark(fp, status, args.note or "")
    print(json.dumps({"fingerprint": fp, "status": status, "note": args.note or ""}) if args.json else f"{fp}: {status}")
    store.close()
    return 0


def cmd_unmark(args) -> int:
    store = Store(_repo(args))
    fp = _resolve_fp(store, args.fingerprint)
    store.clear_mark(fp)
    if args.json:
        print(json.dumps({"fingerprint": fp, "status": "open"}))
    store.close()
    return 0


def _run_gui(repo: Path, page: str, port: int, browser: bool = True) -> int:
    try:
        from .gui.server import serve
    except ImportError:
        print("la GUI richiede fastapi e uvicorn: pip install \"aigit-review[gui]\"")
        return 1
    serve(repo, port=port, open_page=page, browser=browser)
    return 0


def cmd_gui(args) -> int:
    return _run_gui(_repo(args), args.open or "", args.port, not args.no_browser)


def _print_plan(pr, out=None) -> None:
    out = out or sys.stdout
    how = {"llm": "divise dal modello", "fallback": "divise per titoli (nessun modello)"}.get(pr.source, pr.source)
    print(f"{len(pr.steps)} sessioni di revisione separate, {how}:", file=out)
    for s in pr.steps:
        flags = ", ".join(x for x in (("BLOCCANTE" if s["blocking"] else ""), (f"solo {', '.join(s['files'])}" if s["files"] else ""),
                                      f"gravita max {s['severity_cap']}") if x)
        print(f"  - {s['id']}: {s['title']} ({flags})", file=out)
    for i in pr.ignored:
        print(f"  non verificabile leggendo il codice: {i['text'][:90]} -> {i['reason']}", file=out)
    if pr.note:
        print(f"  nota: {pr.note}", file=out)


def cmd_spec(args) -> int:
    from . import spec as specmod
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    p = specmod.spec_path(repo, cfg)
    if args.spec_cmd == "init":
        path, created = specmod.init(repo, cfg)
        print(f"{'creato' if created else 'esiste gia'}: {path}")
        return 0
    if args.spec_cmd == "path":
        print(p)
        return 0
    if args.spec_cmd == "show":
        if not p.is_file():
            print(f"{p} non esiste: `aigit spec init` lo crea")
            return 1
        print(p.read_text(encoding="utf-8"))
        return 0
    # open: crea il file se manca; di norma lo apre nella GUI (pagina «Regole»), con --editor nel programma del sistema
    specmod.init(repo, cfg)
    if args.editor:
        how = specmod.open_in_editor(p)
        print(f"aperto con {how}: {p}")
        print("Quando lo salvi, la divisione in sessioni si rifa da sola alla prossima review (o subito: aigit plan refresh).")
        return 0
    return _run_gui(repo, "spec", args.port)


def cmd_plan(args) -> int:
    from . import plan as planmod
    from . import spec as specmod
    from .llm import LlmGateway
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    try:
        if args.plan_cmd == "refresh":
            pr = planmod.ensure(store, LlmGateway(cfg, store), cfg, repo, force=True)
            if pr is None:
                print(f"{specmod.spec_path(repo, cfg)} manca o non contiene richieste: niente da dividere")
                return 1
            _print_plan(pr)
            return 0
        row = store.latest_plan()
        if row is None:
            print("nessun piano: si crea alla prima review con reviews.md compilato, o con `aigit plan refresh`")
            return 1
        pr = planmod._from_row(row)
        text, _ = specmod.read(repo, cfg)
        if args.json:
            print(json.dumps({"steps": pr.steps, "ignored": pr.ignored, "source": pr.source, "spec_hash": pr.spec_hash,
                              "stale": specmod.digest(text) != pr.spec_hash}, indent=2))
            return 0
        _print_plan(pr)
        if text and specmod.digest(text) != pr.spec_hash:
            print("  ATTENZIONE: reviews.md e' cambiato dopo questo piano: si rifa alla prossima review (o `aigit plan refresh`).")
        return 0
    finally:
        store.close()


def _print_fix(row) -> None:
    files = json.loads(row["files"])
    print(f"correzione #{row['id']} per {row['file']}:{row['line']} [{row['fingerprint'][:8]}]  "
          f"stato: {row['status']}  verifica: {row['verification']}  modello: {row['model']}")
    if row["explanation"]:
        print(f"  {row['explanation']}")
    print(f"  file toccati: {', '.join(files)}")
    for ck in json.loads(row["checks"]):
        mark = {True: "ok ", False: "NO ", None: "-- "}[ck["ok"]]
        print(f"  [{mark}] {ck['name']}: {ck['detail']}")


def _fix_dict(row, store: Store) -> dict:
    from . import changes
    return {**changes.view(store, row), "fingerprint": row["fingerprint"], "file": row["file"], "line": row["line"], "diff": row["diff"]}


def _writer(path: str | None):
    """(funzione che scrive un evento in `path`, chiusura); (None, niente) senza percorso."""
    if not path:
        return None, lambda: None
    live = open(path, "a", encoding="utf-8")

    def write(e: dict) -> None:
        live.write(json.dumps({"at": round(time.time(), 1), **e}, ensure_ascii=False) + "\n")
        live.flush()
    return write, live.close


def _print_structure(r: dict, topic: str) -> None:
    fx = f"  modifica #{r['fix']['id']} ({r['fix']['verification']})" if r["fix"] else ""
    print(f"  #{r['fingerprint'][:8]} {r['file']}:{r['line']}  {r['symbol']}  [{r.get('verdict') or r.get('title') or 'non ancora spiegata'}]{fx}")
    print(f"      {r['message']}")


def cmd_structure(args) -> int:
    """`aigit patterns` e `aigit orphans`: cerca (una review che guarda solo questo) o elenca quello che si sa."""
    from . import structure
    repo, topic = _repo(args), args.cmd
    store = Store(repo)
    try:
        if args.what == "find":
            try:
                cfg = cfgmod.override(cfgmod.load(repo), args.set or [])
                sc = _parse_scope(repo, args.scope, cfg)
            except ValueError as e:
                print(json.dumps({"error": str(e)}) if args.json else e, file=sys.stdout if args.json else sys.stderr)
                return 2
            write, close = _writer(args.live)
            try:
                out = run_review(store, sc, structure.only(cfg, topic, getattr(args, "deep", False)), on_event=write, with_llm=not args.no_model,
                                 progress=None if args.json or args.live else lambda m: print(m, file=sys.stderr), steps=("static",) if args.no_model else ("static", "model"))
            finally:
                close()
            if args.live:                                  # chi segue dal vivo vuole la risposta di una review
                print(json.dumps({"review_id": out.review_id, "blocked": out.blocked, "not_run": {r.name: r.error for r in out.runs if r.error}, "findings": finding_rows(store, out.review_id)}))
                return 0
            for x in out.llm.get(topic, {}).get("failed", []):
                print(f"il modello non ha spiegato {', '.join(x['symbols'])}: {x['why']}", file=sys.stderr)
        rows = structure.listing(store, repo, topic, args.file or "", args.all)
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        else:
            for r in rows:
                _print_structure(r, topic)
            print(f"{len(rows)} " + ("strutture ripetute" if topic == "patterns" else "funzioni che nessuno chiama") + ". La modifica che le sistema: `aigit fix propose ID --say \"come la vuoi\"`")
        return 0
    finally:
        store.close()


def _bulk_summary(d: dict) -> dict:
    on = [x for x in d["items"] if x["on"]]
    return {"found": len(d["items"]), "ticked": len(on), "proved": sum(x["kind"] == "proved" for x in d["items"]), "unticked": [{k: x[k] for k in ("id", "rule", "file", "line", "why")} for x in d["items"] if not x["on"]],
            "tried": {k: v for k, v in d["tried"].items() if k != "tests"}}


COMMIT_STATE = {"elsewhere": "in un altro ramo", "undone": "annullato", "gone": "non c'e' piu'"}


def cmd_commits(args) -> int:
    """`aigit commits`: quelli fatti da aigit, e come annullarne uno."""
    from . import changes, commits
    repo = _repo(args)
    store = Store(repo)
    try:
        if args.what == "undo":
            with changes.one_at_a_time(repo):
                r = commits.undo(repo, cfgmod.load(repo), store, args.commit)
            print(json.dumps({"ok": True, **r}) if args.json else f"annullato con il commit {r['commit']}; problemi di nuovo aperti: {r['problems_open_again']}")
            return 0
        rows = commits.listing(repo, store)
        if args.json:
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        else:
            for r in rows:
                print(f"{r['commit']}  {time.strftime('%d/%m/%Y %H:%M', time.localtime(r['at']))}  {r['branch']}  {r['title']}" + (f"  [{lang.tr(COMMIT_STATE[r['state']])}]" if r["state"] != "here" else ""))
            if not rows:
                print("aigit non ha ancora fatto commit")
        return 0
    except ValueError as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else str(e), file=sys.stdout if args.json else sys.stderr)
        return 1
    finally:
        store.close()


def cmd_bulk(args) -> int:
    """`aigit bulk`: le correzioni sicure, provate insieme, da applicare in un colpo."""
    from . import bulk
    repo = _repo(args)
    store = Store(repo)
    try:
        cfg = cfgmod.override(cfgmod.load(repo), getattr(args, "set", None) or [])
        if args.what == "find":
            sc = _parse_scope(repo, args.scope, cfg)
            write, close = _writer(args.live)

            def say(text: str) -> None:
                if write:
                    write({"event": "note", "text": text})
                elif not args.json:
                    print(text, file=sys.stderr, flush=True)
            try:
                d = bulk.find(repo, cfg, store, sc, say)
            finally:
                close()
        elif args.what in ("on", "off"):
            d = bulk.load(repo)
            ids = [x["id"] for x in d["items"] if x["id"] in args.id or x["rule"] in args.id or x["file"] in args.id]
            if not ids:
                raise ValueError("nessuna correzione con questi numeri, regole o file")
            d = bulk.choose(repo, ids, args.what == "on")
        elif args.what == "apply":
            r = bulk.apply(repo, cfg, store, rules=args.rule, force=args.force, commit=args.commit)
            redo = _redo(repo, cfg, store)
            print(json.dumps({"ok": True, **r, "committed": bool(r["commits"]), "redo": redo}, indent=2) if args.json else
                  f"{r['applied']} correzioni scritte in {len(r['files'])} file, " + (f"{len(r['commits'])} commit sul ramo {r['branch']}: `aigit commits list` li mostra, `aigit commits undo` ne annulla uno" if r["commits"] else "nessun commit: guarda `git diff`") + (f"\n{r['look_again']} altre negli stessi file: rilancia `aigit bulk find`" if r["look_again"] else ""))
            return 0
        else:
            d = bulk.load(repo)
        if args.json:
            print(json.dumps(_bulk_summary(d) if args.what != "list" else d, indent=2, ensure_ascii=False))
            return 0
        for x in d["items"]:
            print(f"  [{'x' if x['on'] else ' '}] {x['id']:>4} {x['rule'] or 'modello':<8} {x['file']}:{x['line']}  {x['message'][:110]}" + (f"\n           {x['why']}" if x["why"] and not x["on"] else ""))
        s = _bulk_summary(d)
        print(f"{s['found']} correzioni, {s['ticked']} con la spunta. Prova: {d['tried'].get('state', '-')} ({d['tried'].get('detail', '')}).\nPer toglierne: aigit bulk off NUMERO|REGOLA|FILE. Per applicarle tutte: aigit bulk apply")
        return 0
    except ValueError as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else str(e), file=sys.stdout if args.json else sys.stderr)
        return 1
    finally:
        store.close()


def cmd_lang(args) -> int:
    """`aigit lang [it|en]`: la lingua di comandi, pagina, documenti e testi del modello."""
    if args.language:
        lang.choose(args.language)
    print(json.dumps({"language": lang.current(), "available": lang.LANGS}, ensure_ascii=False) if args.json else f"{lang.LANGS[lang.current()]} ({lang.current()})")
    return 0


def cmd_reach(args) -> int:
    """`aigit reach FILE:RIGA`: fin dove arriva quel pezzo di codice nel progetto."""
    from . import reach
    from .graph import CodeGraph
    repo, cfg = _repo(args), cfgmod.load(_repo(args))
    file, _, rest = args.where.replace("\\", "/").rpartition(":")
    a, _, b = rest.partition("-")
    if not file or not a.isdigit() or b and not b.isdigit() or not (repo / file).is_file():
        print("serve FILE:RIGA o FILE:DA-A, con un file del progetto", file=sys.stderr)
        return 2
    graph = CodeGraph.build(repo, gitutil.tracked_files(repo), cfg["paths"]["exclude"])
    uses = reach.reach(repo, graph, file, int(a), int(b or a), most=args.top)
    if args.json:
        print(json.dumps({"uses": reach.rows(repo, uses), "more": uses.more}, indent=2, ensure_ascii=False))
        return 0
    for r in reach.rows(repo, uses):
        print(f"  {r['file']}:{r['line']}  {r['symbol'] or '(livello del file)'}  {r['how']} «{r['name']}»\n      {r['text']}")
    print(f"{len(uses)} punti" + (f", altri {uses.more} oltre il tetto (--top)" if uses.more else ""))
    return 0


def cmd_reread(args) -> int:
    """`aigit reread`: le segnalazioni gia' trovate e mai giudicate si rileggono; i falsi allarmi si mettono da parte."""
    from . import reread
    from .llm import LlmGateway
    from .llm.gateway import LlmUnavailable
    repo = _repo(args)
    store = Store(repo)
    write, close = _writer(args.live)
    try:
        cfg = cfgmod.override(cfgmod.load(repo), args.set or [])
        rows = reread.waiting(store, min_severity=args.min_severity, again=args.again, fingerprints=args.problem)
        rows = [r for r in rows if (args.file or "") in r["file"]][:args.limit or None]

        def say(e: dict) -> None:
            if write:
                write(e)
            elif not args.json and e["event"] == "reread":
                print(f"  {e['done']}/{e['total']} {e['file']} " + ", ".join(x["verdict"] for x in e["judged"]), flush=True)
        out = reread.reread(store, LlmGateway(cfg, store), cfg, repo, rows, on_event=say)
        print(json.dumps(out, indent=2, ensure_ascii=False) if args.json else
              f"{out['confirmed']} confermate, {out['refuted']} falsi allarmi messi da parte, {out['idle']} vere ma senza niente da guadagnare, {out['uncertain']} incerte, {out['gone']} il cui codice non c'e' piu'" + (f", {len(out['failed'])} pezzi senza risposta" if out["failed"] else ""))
        return 0
    except (LlmUnavailable, ValueError) as e:
        print(json.dumps({"error": str(e)}) if args.json else str(e), file=sys.stdout if args.json else sys.stderr)
        return 1
    finally:
        close()
        store.close()


def cmd_coverage(args) -> int:
    from . import coverage_gaps
    repo = _repo(args)
    if args.run:
        cfg = cfgmod.load(repo)
        cfg["analyzers"]["coverage"]["enabled"] = True
        store = Store(repo)
        write, close = _writer(args.live)
        try:
            out = run_review(store, _parse_scope(repo, "all", cfg), {**cfg, "search": "coverage"}, steps=("tests",), on_event=write)
            broken = {r.name: r.error or r.skipped_reason for r in out.runs if r.error or not r.available}
            failing = [f.message for f in out.findings if f.source == "coverage" and f.rule_id == "tests-failed"]
            if args.live:
                print(json.dumps({"review_id": out.review_id, "blocked": out.blocked, "not_run": broken, "findings": finding_rows(store, out.review_id)}))
                return 0
            for name, why in [*broken.items(), *(("test", m) for m in failing)]:
                print(f"{name}: {why}", file=sys.stderr)
        finally:
            close()
            store.close()
    o = coverage_gaps.overview(repo, args.top, args.file or "")
    if args.json:
        print(json.dumps(o, indent=2))
    elif not o:
        print("la copertura non e' mai stata misurata: aigit coverage --run")
    else:
        print(f"copertura {o['percent']}% (misurata il {time.strftime('%d/%m/%Y %H:%M', time.localtime(o['measured']))})")
        for r in o["folders"]:
            print(f"  {r['percent']:>5}%  {r['name']}  ({r['never_run']} righe mai eseguite)")
        print("funzioni piu' scoperte:")
        for f in o["functions"]:
            print(f"  {f['never_run']:>4} di {f['of']:<4} {f['symbol']}  {f['file']}:{f['start']}")
        if o["changed_since"]:
            print(f"{len(o['changed_since'])} file sono cambiati dopo la misura")
        print("Per far scrivere i test che mancano: aigit tests generate --scope all --uncovered")
    return 0 if o else 1


def _redo(repo: Path, cfg: dict, store: Store) -> dict | None:
    """Dopo una modifica scritta nel progetto: le proposte che ha superato si rifanno da sole, in un lavoro a parte."""
    from . import runs
    try:
        return runs.redo_stale(repo, cfg, store)
    except runs.RunError:
        return None


def cmd_fix(args) -> int:
    from . import changes, commits, fixes
    from .llm import LlmGateway
    from .llm.gateway import LlmUnavailable
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    js = getattr(args, "json", False)
    cfg = cfgmod.override(cfg, args.set or []) if getattr(args, "set", None) else cfg

    def fail(msg: str, code: int = 1) -> int:
        print(json.dumps({"ok": False, "error": msg}) if js else msg)
        return code

    try:
        if args.fix_cmd == "list":
            every = ("proposed", "partial", "stale", "applied", "discarded", "replaced", "obsolete")
            rows = changes.listing(store, repo, every if args.all else changes.OPEN, args.file or "", args.problem or "")
            if js:
                print(json.dumps(rows, indent=2))
                return 0
            for r in rows:
                print(f"  #{r['id']:<4} {changes.STATUS_IT[r['status']]:<14} {r['verification']:<10} {len(r['problems'])} problemi  {', '.join(r['files'])}"
                      + (f"  ({r['reason']})" if r["reason"] else "") + (f"  stesso codice di {', '.join('#%d' % n for n in r['same_code_as'])}" if r["same_code_as"] else ""))
            return 0
        if args.fix_cmd == "all":
            write, close = _writer(args.live)

            def on_event(e: dict) -> None:
                if write:
                    write(e)
                elif not js and e["event"] == "fix":
                    fx = e.get("fix")
                    print(f"  {e['done']}/{e['total']} " + (f"#{fx['id']} {fx['verification']} {', '.join(fx['files'])}" if fx else f"non fatta: {e['problem'].get('why', '') if isinstance(e['problem'], dict) else ''}"), flush=True)
            try:
                out = changes.solve(store, LlmGateway(cfg, store), cfg, repo, min_severity=args.min_severity, fingerprints=args.problem or None,
                                    again=args.again, redo=not args.no_redo, new=not args.only_redo, wide=args.wide, on_event=on_event)
            except LlmUnavailable as e:
                return fail(str(e))
            finally:
                close()
            print(json.dumps(out, indent=2) if js else f"{len(out['proposed'])} proposte nuove, {len(out['redone'])} rifatte, {len(out['checked'])} riprovate, {len(out['nothing_left'])} gia' a posto, {len(out['failed'])} non riuscite"
                  + "".join(f", {n} {say}" for n, say in ((out["left"]["wide"], "lavori larghi lasciati a te (--wide li prende)"), (out["left"]["unread"], "mai ricontrollate: prima `aigit reread`"), (out["left"]["uncertain"], "incerte lasciate a te"), (out["left"]["outside"], "che si basano su un fatto fuori dal progetto: controllale tu")) if n))
            return 0
        if args.fix_cmd == "revise":
            try:
                p = changes.revise(store, LlmGateway(cfg, store), cfg, repo, args.id, args.say or "", args.without)
            except (ValueError, LlmUnavailable) as e:
                return fail(f"non rifatta: {e}")
            row = store.get_fix(p.fix_id if p else args.id)
            if js:
                print(json.dumps(_fix_dict(row, store), indent=2))
                return 0
            _print_fix(row)
            print("\n" + row["diff"] if p else row["reason"])
            return 0
        if args.fix_cmd == "show":
            changes.sync(store, repo)
            row = store.get_fix(args.id)
            if row is None:
                return fail(f"correzione #{args.id} inesistente")
            if js:
                print(json.dumps(_fix_dict(row, store), indent=2))
                return 0
            _print_fix(row)
            print("\n" + row["diff"])
            return 0
        if args.fix_cmd == "apply":
            try:
                bname = fixes.branch_name(store, args.id, args.branch) if args.branch is not None else None
                files = fixes.apply_fix(store, repo, args.id, cfg, force=args.force, files=args.file or None, branch=bname, gw=LlmGateway(cfg, store), commit=args.commit, message=args.message or "")
            except ValueError as e:
                return fail(f"non applicata: {e}")
            if js:
                print(json.dumps({"ok": True, "id": args.id, "applied": files, "branch": bname, "committed": commits.wanted(cfg, args.commit), "redo": _redo(repo, cfg, store)}))
                return 0
            print(f"applicata nei file: {', '.join(files)}\n"
                  + (f"sul ramo nuovo «{bname}» (creato ora; il ramo di prima non e' stato toccato)\n" if bname else "")
                  + ("le proposte che questa ha superato si stanno rifacendo: `aigit fix list`\n" if _redo(repo, cfg, store) else "")
                  + ("committata: " + gitutil.git(repo, "log", "-1", "--format=%h %s").strip() + f" (ramo {gitutil.current_branch(repo)}; si annulla con `aigit commits undo`)" if commits.wanted(cfg, args.commit) else "(nessun commit fatto: guarda `git diff`, poi rilancia `aigit review` per confermare)"))
            return 0
        if args.fix_cmd == "discard":
            try:
                changes.reject(store, args.id, args.why or "")
            except ValueError as e:
                return fail(str(e))
            print(json.dumps({"ok": True, "id": args.id, "status": "discarded"}) if js else f"correzione #{args.id} scartata")
            return 0
        # propose
        last = store.latest_review() if args.review is None else None
        rid = args.review or (last["id"] if last else None)
        if rid is None:
            return fail("nessuna review: lancia prima `aigit review`")
        rows = []
        for fp in args.fingerprint:
            hit = [r for r in finding_rows(store, rid) if r["fingerprint"].startswith(fp)]
            if not hit and args.review is None:                # trovato da una review precedente, e ancora li'
                hit = [store.finding_by_fp(p["fingerprint"]) for p in store.problems() if p["fingerprint"].startswith(fp)]
            if len(hit) != 1:
                return fail(f"finding «{fp}» nella review #{rid}: {'nessuno' if not hit else 'ambiguo'}")
            rows += hit
        gw = LlmGateway(cfg, store)
        try:
            p = fixes.propose_fix(store, gw, cfg, repo, rows, verify=False if args.no_verify else None,
                                  mode=args.mode, depth=args.depth, review_id=rid, guidance=[args.say] if args.say else None)
        except (LlmUnavailable, fixes.NoProblem) as e:
            return fail(f"nessuna correzione: {e}")
        if js:
            print(json.dumps(_fix_dict(store.get_fix(p.fix_id), store), indent=2))
            return 0
        _print_fix(store.get_fix(p.fix_id))
        print("\n" + p.diff)
        print(f"Per applicarla: aigit fix apply {p.fix_id}   |   per scartarla: aigit fix discard {p.fix_id}")
        return 0
    finally:
        store.close()


def cmd_baseline(args) -> int:
    """Congela i problemi esistenti come «debito»: restano in lista ma non bloccano; bloccano solo i nuovi."""
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    outcome = run_review(store, _parse_scope(repo, "all", cfg), cfg, with_deps=True)
    n = 0
    for r in store.findings(outcome.review_id, "open"):
        store.mark(r["fingerprint"], STATUS_DEFERRED, "baseline")
        n += 1
    print(f"baseline: {n} problemi esistenti segnati come debito")
    store.close()
    return 0


def cmd_deps(args) -> int:
    from .deps import check_dependencies, inventory
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    if args.mode:
        cfg["deps"]["mode"] = args.mode
    store = Store(repo)
    inv = inventory(repo, exclude=tuple(cfg["paths"]["exclude"]))
    only = None
    if args.recheck and args.recheck != "all":
        name, _, ver = args.recheck.partition("@")
        only = {d.key for d in inv if d.name == name and (not ver or d.version == ver)}
    results = check_dependencies(store, inv, cfg, recheck=bool(args.recheck), only=only)
    if args.json:
        print(json.dumps([{"ecosystem": r.dep.ecosystem, "name": r.dep.name, "version": r.dep.version,
                           "file": r.dep.file, "status": r.status, "from_cache": r.from_cache,
                           "checked_at": r.checked_at, "kev": r.kev, "max_severity": r.max_severity,
                           "vulns": r.vulns, "note": r.note} for r in results], indent=2))
    else:
        import datetime as dt
        for r in results:
            when = dt.datetime.fromtimestamp(r.checked_at).strftime("%Y-%m-%d %H:%M") if r.checked_at else "-"
            src = "cache" if r.from_cache else "rete" if r.checked_at else "-"
            ids = ", ".join(v["id"] for v in r.vulns)
            print(f"{r.status:10} {r.dep.ecosystem:9} {r.dep.name}@{r.dep.version or '?'}  "
                  f"verificata {when} ({src}) {ids} {r.note}")
    store.close()
    return 0


def _run_git(args, cmd: str) -> int:
    return subprocess.call(["git", cmd, *args.git_args])


def cmd_push(args) -> int:
    repo = _repo(args)
    pushed = None
    if not hooks.status(repo)["pre-push"]:     # senza hook installato la review si fa qui
        cfg = cfgmod.load(repo)
        store = Store(repo)
        sc = _parse_scope(repo, "range:@{u}..HEAD", cfg)
        out = run_review(store, sc, cfg)
        _summarize(out, store)
        store.close()
        if out.blocked:
            return 1
        if cfg["tickets"].get("finalize", {}).get("enabled", True) and out.tickets is not None and out.tickets.enabled:
            pushed = (cfg, list(out.tickets.keys))
    rc = _run_git(args, "push")
    if rc == 0 and pushed is not None and pushed[1]:
        _finalize_now(repo, pushed[0], pushed[1])
    return rc


def _finalize_now(repo: Path, cfg: dict, keys: list[str]) -> None:
    """`aigit push` senza hook: il push e' appena finito, basta un controllo breve del remote (mai solleva)."""
    try:
        from .tickets import finalize
        sha = gitutil.git(repo, "rev-parse", "HEAD", check=False).strip()
        up = gitutil.git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False).strip()
        if not sha or "/" not in up:
            return
        remote, _, branch = up.partition("/")
        store = Store(repo)
        try:
            r = finalize.watch(repo, store, cfg, sha=sha, remote=remote, ref=f"refs/heads/{branch}", keys=keys, timeout=20, interval=2)
        finally:
            store.close()
        if r["planned"]:
            print(f"aigit: {len(r['planned'])} azioni sui ticket aspettano la tua approvazione (aigit ticket actions)")
    except Exception as e:  # noqa: BLE001
        print(f"aigit: controllo del remote non riuscito ({type(e).__name__}: {e})", file=sys.stderr)


def cmd_finalize(args) -> int:
    """Processo staccato lanciato dall'hook pre-push (o a mano): aspetta lo SHA sul remote e pianifica; non esegue nulla sui ticket."""
    from .tickets import finalize
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    try:
        r = finalize.watch(repo, store, cfg, sha=args.sha, remote=args.remote, ref=args.ref, keys=[k for k in args.keys.split(",") if k],
                           timeout=args.timeout, interval=args.interval)
    finally:
        store.close()
    print(json.dumps(r, ensure_ascii=False) if args.json else f"{r['status']}: {r['note'] or str(len(r['planned'])) + ' azioni pianificate'}")
    return 0 if r["status"] == "reached" else 1


def cmd_commit(args) -> int:
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    out = run_review(store, _parse_scope(repo, "staged", cfg), cfg, dep_mode="cache-only")
    _summarize(out, store)
    store.close()
    return 1 if out.blocked else _run_git(args, "commit")


def _skill_source() -> Path:
    return Path(__file__).resolve().parent / "skill" / "SKILL.md"


def default_skill_dir(agent: str = "claude") -> Path:
    """Cartella delle skill dell'agente: Claude Code legge `~/.claude/skills/<nome>/SKILL.md`."""
    return Path.home() / f".{agent}" / "skills" / "aigit-review"


def cmd_skill(args) -> int:
    src = _skill_source()
    if args.skill_cmd == "show":
        print(src.read_text(encoding="utf-8"))
        return 0
    if args.skill_cmd == "path":
        print(src)
        return 0
    dest = Path(args.dir).expanduser() if args.dir else default_skill_dir()
    target = dest / "SKILL.md"
    if target.exists() and target.read_bytes() != src.read_bytes() and not args.force:
        print(f"{target} esiste ed e' diverso: rilancia con --force per sovrascriverlo")
        return 1
    dest.mkdir(parents=True, exist_ok=True)
    target.write_bytes(src.read_bytes())
    print(f"skill installata: {target}")
    return 0


def cmd_mcp(args) -> int:
    try:
        from .mcp_server import serve
    except ImportError as e:
        print(f"manca il pacchetto «mcp» ({e}): pip install aigit-review[mcp]", file=sys.stderr)
        return 2
    serve()
    return 0


def cmd_hook(args) -> int:
    try:
        return _hook(args)
    except Exception as e:  # un difetto dello strumento non deve bloccare il lavoro dell'utente
        print(f"aigit: errore interno, controlli NON eseguiti ({type(e).__name__}: {e})", file=sys.stderr)
        return 0


def _hook(args) -> int:
    repo = gitutil.repo_root(Path.cwd())
    if hooks.skipped():
        print("aigit: AIGIT_SKIP=1, controlli saltati", file=sys.stderr)
        return 0
    cfg = cfgmod.load(repo)
    store = Store(repo)
    try:
        if args.name == "pre-commit":
            out = run_review(store, scopemod.build(repo, "staged", "", cfg["paths"]["exclude"]), cfg,
                             dep_mode="cache-only")
            _summarize(out, store)
            return 1 if out.blocked else 0
        remote = args.hook_args[0] if args.hook_args else "origin"
        blocked = False
        for line in sys.stdin.read().splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            _lref, lsha, _rref, rsha = parts[:4]
            rng = gitutil.push_range(repo, remote, lsha, rsha)
            if not rng:
                continue
            sc = scopemod.build(repo, "range", rng, cfg["paths"]["exclude"])
            out = run_review(store, sc, cfg)
            _summarize(out, store)
            if out.blocked:
                blocked = True
            elif (cfg["tickets"].get("finalize", {}).get("enabled", True) and out.tickets is not None and out.tickets.enabled and out.tickets.keys
                  and _rref.startswith("refs/heads/")):
                hooks.spawn_finalizer(repo, remote, lsha, _rref, out.tickets.keys)
        if blocked:
            print("\naigit: push BLOCCATO. Correggi, oppure segna un falso positivo "
                  "(`aigit mark <id> false-positive`), oppure salta con AIGIT_SKIP=1.", file=sys.stderr)
        return 1 if blocked else 0
    finally:
        store.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aigit", description="Gate di qualita' pre-push")
    p.add_argument("--repo", help="radice del repository (default: cartella corrente)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("install", help="installa l'hook pre-push")
    s.add_argument("--pre-commit", action="store_true", help="installa anche l'hook pre-commit (facoltativo)")
    s.set_defaults(fn=cmd_install)
    s = sub.add_parser("uninstall", help="rimuove gli hook")
    s.add_argument("--pre-commit", action="store_true", help="rimuove solo il pre-commit")
    s.set_defaults(fn=cmd_uninstall)

    s = sub.add_parser("review", help="esegue una review")
    s.add_argument("--scope", default="staged", help="staged | all | range:A..B | commit:SHA | dir:PATH[,PATH...] (with their subfolders) | module:PATH")
    s.add_argument("--json", action="store_true")
    s.add_argument("--sarif", help="scrive anche un file SARIF 2.1.0")
    s.add_argument("--set", action="append", metavar="VOCE=VALORE", help="cambia una voce della configurazione solo per questa review, es. llm.max_units=500")
    s.add_argument("--steps", metavar="PASSI", help="solo questi livelli, separati da virgola: static (strumenti e librerie), tests (i test e la copertura), model")
    s.add_argument("--live", metavar="FILE", help="scrive in FILE, una riga JSON alla volta, quello che il modello trova in ogni pezzo di codice appena lo ha rivisto")
    s.add_argument("--no-deps", action="store_true")
    s.add_argument("--recheck-deps", action="store_true", help="ignora lo stato salvato delle librerie")
    s.add_argument("--deps-mode", choices=["online", "cache-only", "offline"])
    s.add_argument("--llm", choices=["off", "advisory", "blocking"], help="modo del controllo LLM per questa review")
    s.set_defaults(fn=cmd_review)

    s = sub.add_parser("report", help="rigenera il documento Markdown con diagrammi Mermaid di una review")
    s.add_argument("--review", type=int, help="numero della review (default: l'ultima)")
    s.add_argument("--open", action="store_true", help="apre il documento")
    s.set_defaults(fn=cmd_report)
    s = sub.add_parser("export", help="esporta una review: md, md-img (diagrammi come immagini), html, pdf, sarif, json, bundle")
    s.add_argument("--review", type=int, help="numero della review (default: l'ultima)")
    s.add_argument("--format", "-f", default="md", choices=["md", "md-img", "html", "pdf", "sarif", "json", "bundle"])
    s.add_argument("--out", help="cartella (o file) di destinazione; default .aigit/exports/review-N/")
    s.add_argument("--open", action="store_true")
    s.set_defaults(fn=cmd_export)
    s = sub.add_parser("llm", help="provider LLM (via llmswitch) e lenti di revisione")
    ls = s.add_subparsers(dest="llm_cmd", required=True)
    ls.add_parser("status", help="provider, ruoli e consenso")
    a = ls.add_parser("add", help="aggiunge un provider al registro di aigit")
    a.add_argument("type", help="es. lmstudio, vllm, openai_compat, zai_coding, claude, codex_cli")
    a.add_argument("--model")
    a.add_argument("--base-url")
    a.add_argument("--api-key")
    a.add_argument("--id")
    a = ls.add_parser("use", help="assegna un provider a un ruolo (triage|review|judge|fix|study|all)")
    a.add_argument("role")
    a.add_argument("provider")
    a = ls.add_parser("test", help="prova il provider di un ruolo con una domanda banale")
    a.add_argument("role", nargs="?", default="review")
    ls.add_parser("lenses", help="elenco delle lenti di revisione")
    s.set_defaults(fn=cmd_llm)
    s = sub.add_parser("gate", help="esito dell'ultima review (exit code 1 se bloccata)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_gate)
    s = sub.add_parser("findings", help="finding dell'ultima review")
    s.add_argument("--status")
    s.add_argument("--min-severity")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_findings)
    s = sub.add_parser("mark", help="segna un finding")
    s.add_argument("fingerprint")
    s.add_argument("status", choices=["false-positive", "accepted", "deferred"])
    s.add_argument("--note")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_mark)
    s = sub.add_parser("unmark", help="toglie il segno da un finding")
    s.add_argument("fingerprint")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_unmark)
    s = sub.add_parser("gui", help="apre la GUI locale (solo 127.0.0.1)")
    s.add_argument("--open", metavar="PAGINA", help="pagina da aprire: spec | review/N | finding/N | fix/N")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true", help="non aprire il browser")
    s.set_defaults(fn=cmd_gui)
    s = sub.add_parser("spec", help="reviews.md: specifiche supplementari di review del progetto")
    ss = s.add_subparsers(dest="spec_cmd", required=True)
    ss.add_parser("init", help="crea reviews.md col modello (non sovrascrive)")
    ss.add_parser("show", help="stampa reviews.md")
    ss.add_parser("path", help="percorso di reviews.md")
    a = ss.add_parser("open", help="apre reviews.md nella GUI per vederlo e modificarlo")
    a.add_argument("--editor", action="store_true", help="invece della GUI, il programma predefinito del sistema")
    a.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_spec)
    s = sub.add_parser("plan", help="le sessioni di revisione ricavate da reviews.md")
    ps = s.add_subparsers(dest="plan_cmd", required=True)
    a = ps.add_parser("show", help="sessioni correnti")
    a.add_argument("--json", action="store_true")
    ps.add_parser("refresh", help="rifa la divisione in sessioni con il modello")
    s.set_defaults(fn=cmd_plan)
    s = sub.add_parser("fix", help="correzioni proposte dal modello (anche su piu' file), provate prima di applicarle")
    fs = s.add_subparsers(dest="fix_cmd", required=True)
    a = fs.add_parser("propose", help="genera e verifica la correzione di un finding, o di piu' finding insieme")
    a.add_argument("fingerprint", nargs="+", help="inizio del fingerprint mostrato come #xxxxxxxx; piu' d'uno: una modifica sola per tutti")
    a.add_argument("--review", type=int, help="numero della review (predefinito: l'ultima)")
    a.add_argument("--mode", choices=["auto", "depth"], help="contesto: per coesione o numero fisso di salti")
    a.add_argument("--depth", type=int, help="salti del grafo con --mode depth")
    a.add_argument("--no-verify", action="store_true", help="non provarla nella copia temporanea")
    a.add_argument("--say", help="come la vuoi (un'indicazione per il modello)")
    a = fs.add_parser("show", help="dettagli e diff di una correzione")
    a.add_argument("id", type=int)
    a = fs.add_parser("apply", help="scrive la correzione nel progetto (approvazione); e la committa sul ramo di aigit")
    a.add_argument("id", type=int)
    a.add_argument("--commit", action=argparse.BooleanOptionalAction, help="fa anche un commit con solo i file della correzione (di partenza: `fixes.commit`)")
    a.add_argument("-m", "--message", help="il titolo del commit; senza, quello scritto dal modello")
    a.add_argument("--file", action="append", help="solo questo file (ripetibile)")
    a.add_argument("--force", action="store_true", help="anche se la verifica e' fallita o non e' stata fatta")
    a.add_argument("--branch", nargs="?", const="auto", metavar="NOME",
                   help="crea questo ramo e applica li' (senza nome: CHIAVE-titolo per le implementazioni dei ticket)")
    a = fs.add_parser("discard", help="rifiuta una correzione")
    a.add_argument("id", type=int)
    a.add_argument("--why", help="il motivo, tenuto con la correzione")
    a = fs.add_parser("all", help="una modifica proposta per ogni problema aperto: insieme quelli che toccano lo stesso codice; rifa' quelle superate")
    a.add_argument("--min-severity", default="low", choices=["info", "low", "medium", "high", "critical"])
    a.add_argument("--problem", action="append", help="solo questo finding (inizio del fingerprint, ripetibile)")
    a.add_argument("--again", action="store_true", help="anche i problemi la cui correzione e' stata rifiutata")
    a.add_argument("--wide", action="store_true", help="anche i problemi che chiedono un lavoro largo (dividere una funzione, cambiare molti punti)")
    a.add_argument("--no-redo", action="store_true", help="non rifare quelle superate da un cambiamento del codice")
    a.add_argument("--only-redo", action="store_true", help="solo quelle superate e quelle da riprovare con i controlli nuovi")
    a.add_argument("--live", metavar="FILE", help="scrive qui ogni correzione appena pronta, una riga JSON per volta")
    a.add_argument("--set", action="append", metavar="CHIAVE=VALORE", help="una voce della configurazione solo per questa volta")
    a = fs.add_parser("revise", help="rifa' una correzione con le tue indicazioni, sul codice di adesso")
    a.add_argument("id", type=int)
    a.add_argument("--say", help="cosa cambiare (si aggiunge alle indicazioni gia' date)")
    a.add_argument("--without", action="append", metavar="FINGERPRINT", help="lascia fuori questo problema (ripetibile)")
    a = fs.add_parser("list", help="correzioni aperte, confrontate con il codice di adesso")
    a.add_argument("--all", action="store_true", help="anche applicate, rifiutate e sostituite")
    a.add_argument("--file", help="solo quelle che toccano un file con questo testo nel percorso")
    a.add_argument("--problem", help="solo quelle di questo problema (numero o inizio del fingerprint)")
    for a in fs.choices.values():
        a.add_argument("--json", action="store_true", help="risposta in JSON (per agenti)")
    s.set_defaults(fn=cmd_fix)
    from .ticket_cli import add_parser as _add_ticket
    _add_ticket(sub)
    from .tests_cli import add_parser as _add_tests
    _add_tests(sub)
    for name, text, where in (("patterns", "strutture ripetute e pattern che le riuniscono: trovale, guardale", "strutture"), ("orphans", "funzioni che nessuno chiama: chi fa gia' lo stesso, cosa si perde", "funzioni")):
        s = sub.add_parser(name, help=text)
        ws = s.add_subparsers(dest="what", required=True)
        a = ws.add_parser("find", help=f"cerca le {where} (legge tutto il progetto), poi il modello le giudica")
        a.add_argument("--scope", default="all", help="solo quelle che toccano questi file, come in `aigit review`")
        a.add_argument("--no-model", action="store_true", help="solo la ricerca, senza il giudizio del modello")
        if name == "patterns":
            a.add_argument("--deep", action="store_true", help="il modello legge anche ogni pezzo di codice con il catalogo dei pattern (lungo)")
        a.add_argument("--set", action="append", metavar="VOCE=VALORE")
        a.add_argument("--live", metavar="FILE", help="scrive qui i giudizi appena arrivano, una riga JSON per volta")
        ws.add_parser("list", help="quelle gia' trovate e ancora nel codice")
        for a in ws.choices.values():
            a.add_argument("--file", help="solo quelle con questo testo nel percorso")
            a.add_argument("--all", action="store_true", help="anche quelle che e' meglio lasciare come sono e quelle chiuse")
            a.add_argument("--json", action="store_true")
        s.set_defaults(fn=cmd_structure)
    s = sub.add_parser("lang", help="la lingua di comandi, pagina, documenti e testi del modello: mostra quella di adesso o la cambia")
    s.add_argument("language", nargs="?", choices=sorted(lang.LANGS))
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_lang)
    s = sub.add_parser("reach", help="fin dove arriva un pezzo di codice: chi lo usa, chi usa quelli, lo stato e i nomi che condivide con altri file")
    s.add_argument("where", metavar="FILE:RIGA", help="o FILE:DA-A")
    s.add_argument("--top", type=int, default=60)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_reach)
    s = sub.add_parser("reread", help="rilegge le segnalazioni gia' trovate e mai giudicate: conferma le vere, mette da parte i falsi allarmi con il motivo")
    s.add_argument("--min-severity", default="info", choices=["info", "low", "medium", "high", "critical"])
    s.add_argument("--problem", action="append", help="solo questa (inizio del fingerprint, ripetibile)")
    s.add_argument("--file", help="solo quelle con questo testo nel percorso")
    s.add_argument("--limit", type=int, default=0, help="quante al massimo")
    s.add_argument("--again", action="store_true", help="anche quelle gia' giudicate")
    s.add_argument("--set", action="append", metavar="VOCE=VALORE")
    s.add_argument("--live", metavar="FILE", help="scrive qui i giudizi appena arrivano, una riga JSON per volta")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_reread)
    s = sub.add_parser("commits", help="i commit fatti da aigit: quali sono, e come annullarne uno")
    ws = s.add_subparsers(dest="what", required=True)
    a = ws.add_parser("list", help="dal piu' recente, con il ramo e lo stato")
    a.add_argument("--json", action="store_true")
    a = ws.add_parser("undo", help="annulla un commit con un altro commit; i problemi che risolveva tornano aperti")
    a.add_argument("commit")
    a.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_commits)
    s = sub.add_parser("bulk", help="correzioni in blocco: quelle sicure, provate tutte insieme, con una spunta per ognuna")
    ws = s.add_subparsers(dest="what", required=True)
    a = ws.add_parser("find", help="le cerca e le prova in una copia del progetto; a quelle che rompono un test toglie la spunta")
    a.add_argument("--scope", default="all", help="come in `aigit review`")
    a.add_argument("--set", action="append", metavar="VOCE=VALORE")
    a.add_argument("--live", metavar="FILE", help="scrive qui a che punto e', una riga JSON per volta")
    ws.add_parser("list", help="quelle trovate, con prima e dopo (--json)")
    for name, text in (("on", "mette la spunta"), ("off", "toglie la spunta")):
        a = ws.add_parser(name, help=text)
        a.add_argument("id", nargs="+", help="numero, regola (es. F401) o file")
    a = ws.add_parser("apply", help="scrive nel progetto tutte quelle con la spunta e le committa sul ramo di aigit")
    a.add_argument("--commit", action=argparse.BooleanOptionalAction, help="un commit per ogni regola e uno per ogni modifica del modello (di partenza: `fixes.commit`)")
    a.add_argument("--rule", action="append", help="solo quelle di questa regola (ripetibile)")
    a.add_argument("--force", action="store_true", help="anche quelle che non hanno passato le prove")
    for a in ws.choices.values():
        a.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_bulk)
    s = sub.add_parser("coverage", help="cosa i test non eseguono: per cartella, per file, per funzione (Python)")
    s.add_argument("--run", action="store_true", help="esegue prima i test del progetto e rimisura")
    s.add_argument("--file", help="solo i file con questo testo nel percorso")
    s.add_argument("--top", type=int, default=30, help="quanti file e quante funzioni elencare")
    s.add_argument("--live", metavar="FILE", help=argparse.SUPPRESS)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_coverage)
    s = sub.add_parser("skill", help="skill per agenti (Claude Code e simili): installa, mostra, percorso")
    ks = s.add_subparsers(dest="skill_cmd", required=True)
    a = ks.add_parser("install", help="copia SKILL.md in ~/.claude/skills/aigit-review (o nella cartella data)")
    a.add_argument("--dir", help="cartella di destinazione (default ~/.claude/skills/aigit-review)")
    a.add_argument("--force", action="store_true", help="sovrascrive un SKILL.md diverso")
    ks.add_parser("show", help="stampa SKILL.md")
    ks.add_parser("path", help="percorso del SKILL.md incluso nel pacchetto")
    s.set_defaults(fn=cmd_skill)
    s = sub.add_parser("mcp", help="server MCP (stdio) per agenti: avvia review, segui i risultati dal vivo, finding, correzioni")
    s.set_defaults(fn=cmd_mcp)
    s = sub.add_parser("baseline", help="congela i problemi esistenti come debito")
    s.set_defaults(fn=cmd_baseline)

    s = sub.add_parser("deps", help="stato delle librerie (usa lo stato salvato)")
    s.add_argument("--recheck", nargs="?", const="all", metavar="pkg[@ver]|all", help="riverifica (tutte o una)")
    s.add_argument("--mode", choices=["online", "cache-only", "offline"])
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_deps)

    for name, fn in (("push", cmd_push), ("commit", cmd_commit)):
        s = sub.add_parser(name, help=f"git {name} con i controlli")
        s.add_argument("git_args", nargs=argparse.REMAINDER)
        s.set_defaults(fn=fn)

    s = sub.add_parser("finalize", help="dopo un push: aspetta che il remote raggiunga lo SHA e pianifica le azioni sui ticket (non esegue nulla)")
    s.add_argument("--sha", required=True)
    s.add_argument("--remote", default="origin")
    s.add_argument("--ref", required=True, help="es. refs/heads/main")
    s.add_argument("--keys", default="", help="chiavi dei ticket, separate da virgola")
    s.add_argument("--timeout", type=float)
    s.add_argument("--interval", type=float)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_finalize)

    s = sub.add_parser("hook", help=argparse.SUPPRESS)
    s.add_argument("name", choices=["pre-push", "pre-commit"])
    s.add_argument("hook_args", nargs="*")
    s.set_defaults(fn=cmd_hook)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = lang.parser(build_parser()).parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
