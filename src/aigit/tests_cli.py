"""Comandi `aigit tests ...`: genera, guarda, accetta o scarta test proposti dal modello."""
from __future__ import annotations

import json
import sys
import time

from .lang import print  # noqa: A004
from . import config as cfgmod
from . import testgen
from .llm import LlmGateway
from .store import Store

STATUS_IT = {"verified": "verificato (fallisce se la funzione e' svuotata)", "passed": "passa", "weak": "DEBOLE: passa anche con la funzione svuotata",
             "failing": "FALLISCE sul codice attuale", "error": "errore", "unsafe": "rifiutato (non eseguito)", "skipped": "non testabile",
             "unverified": "non provato", "discarded": "scartato"}


def _line(p: dict) -> str:
    where = p.get("symbol") or p.get("criterion") or ""
    return f"#{p['id']}  {STATUS_IT.get(p['status'], p['status']):<48} {p.get('path') or '-':<44} {where}" if p.get("id") else f"  non generato: {p.get('notes', '')}"


def cmd_tests(args) -> int:
    from .cli import _parse_scope, _repo
    repo = _repo(args)
    cfg = cfgmod.load(repo)
    store = Store(repo)
    js = getattr(args, "json", False)
    live = open(args.live, "a", encoding="utf-8") if getattr(args, "live", None) else None

    def on_event(e: dict) -> None:
        if live:
            live.write(json.dumps({"at": round(time.time(), 1), **e}, ensure_ascii=False) + "\n")
            live.flush()
    try:
        sub = args.tests_cmd
        if sub == "generate":
            gw = LlmGateway(cfg, store)
            if args.ticket:
                res = testgen.generate_for_ticket(store, gw, cfg, repo, args.ticket, fresh=args.fresh, on_event=on_event)
            else:
                res = testgen.generate_for_scope(store, gw, cfg, repo, _parse_scope(repo, args.scope, cfg), include_tested=args.all_units, fresh=args.fresh,
                                                 uncovered=args.uncovered, limit=args.limit, on_event=on_event)
            if js:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                for p in res["proposals"]:
                    print(_line(p))
                for n in res["notes"]:
                    print(f"nota: {n}")
                if res["proposals"]:
                    print("Niente e' stato aggiunto al progetto. Guarda con `aigit tests show N`, accetta con `aigit tests accept N`.")
            return 0
        if sub == "list":
            rows = testgen.listing(store, args.status)
            print(json.dumps(rows, indent=2, ensure_ascii=False) if js else "\n".join(_line(r) for r in rows) or "nessuna proposta")
            return 0
        t = testgen.get(store, args.id)
        if t is None:
            print(json.dumps({"ok": False, "error": "proposta inesistente"}) if js else f"errore: proposta #{args.id} inesistente")
            return 1
        if sub == "show":
            print(json.dumps(t, indent=2, ensure_ascii=False) if js else
                  f"#{t['id']} {STATUS_IT.get(t['status'], t['status'])}\n{t['notes']}\n\n{t['path']}\n{'-' * 60}\n{t['content']}\n{t['output'] if t['status'] in ('failing', 'error') else ''}")
            return 0
        try:
            if sub == "accept":
                path = testgen.accept(store, repo, args.id, allow_unverified=args.force)
                print(json.dumps({"ok": True, "path": path, "committed": False}) if js else f"scritto {path} (niente commit: lo decidi tu)")
            else:
                testgen.discard(store, args.id)
                print(json.dumps({"ok": True}) if js else f"proposta #{args.id} scartata")
        except ValueError as e:
            print(json.dumps({"ok": False, "error": str(e)}) if js else f"errore: {e}", file=sys.stdout)
            return 1
        return 0
    finally:
        store.close()
        if live:
            live.close()


def add_parser(sub) -> None:
    s = sub.add_parser("tests", help="test proposti dal modello (Python, Go, JavaScript, TypeScript, Rust, Java, C#): genera, guarda, accetta, scarta")
    ts = s.add_subparsers(dest="tests_cmd", required=True)
    a = ts.add_parser("generate", help="genera test per le funzioni cambiate (o per i criteri di un ticket); non tocca il progetto")
    a.add_argument("--scope", default="range:@{u}..HEAD", help="come in `aigit review`, es. all o dir:src,tools")
    a.add_argument("--ticket", metavar="KEY", help="un test funzionale per ogni criterio del ticket")
    a.add_argument("--all-units", action="store_true", help="anche le funzioni che un test gia' nomina")
    a.add_argument("--uncovered", action="store_true", help="le funzioni che l'ultima misura della copertura dice mai eseguite, le piu' scoperte prima (aigit coverage --run)")
    a.add_argument("--limit", type=int, metavar="N", help="quanti test al massimo (predefinito: testgen.max_units)")
    a.add_argument("--live", metavar="FILE", help="scrive qui ogni test appena pronto, una riga JSON per volta")
    a.add_argument("--fresh", action="store_true", help="non riusare le risposte salvate del modello (rigenera)")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("list", help="proposte generate")
    a.add_argument("--status", choices=list(STATUS_IT))
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("show")
    a.add_argument("id", type=int)
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("accept", help="scrive il file di test nel progetto (mai commit)")
    a.add_argument("id", type=int)
    a.add_argument("--force", action="store_true", help="anche se debole, fallisce o non e' stato provato")
    a.add_argument("--json", action="store_true")
    a = ts.add_parser("discard")
    a.add_argument("id", type=int)
    a.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_tests)
