"""Prova di accettazione sul programma REALE avviato: un solo script, un caso dopo l'altro, e a fine giro una pagina HTML di revisione.

Cosa fa davvero (niente chiamate dirette alle funzioni interne):
  - un repository con un remoto vero (bare) e l'hook pre-push installato: `git push` normale bloccato e poi lasciato passare;
  - i comandi `aigit` come processi, con output JSON letto e controllato;
  - la GUI avviata (`aigit gui`) e fotografata con Chrome/Edge senza interfaccia a 1280, 390 e 360 px di larghezza;
  - ticket con un Jira finto su file: pianificazione, approvazione, esecuzione;
  - test generati con un modello finto su HTTP locale;
  - il wheel costruito e importato da solo.
I casi che si possono verificare da soli lo sono; per gli altri (layout, aspetto) la pagina mostra gli screenshot e UNA casella di note per caso:
casella vuota = superato, «Pubblica» salva un .md con i soli casi segnalati.

Uso:  python tools/acceptance.py [--no-open] [--only PAROLA]
Limiti dichiarati: il modello e il Jira sono finti (provano il percorso, non la qualita' del modello ne' il prodotto Jira); la GUI e' fotografata, non
cliccata (i click veri si provano a mano o dal browser dell'agente).
"""
from __future__ import annotations

import argparse
import base64
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

PY = sys.executable
ENV_BASE = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
GO_TEST = ('package calc\n\nimport "testing"\n\nfunc TestClamp(t *testing.T) {\n\tif got, err := Clamp(5, 0, 10); err != nil || got != 5 {\n\t\tt.Errorf("got %d, %v", got, err)\n\t}\n'
           '\tif got, _ := Clamp(99, 0, 10); got != 10 {\n\t\tt.Errorf("got %d", got)\n\t}\n}\n')
JS_TEST = ("const test = require('node:test');\nconst assert = require('node:assert/strict');\nconst { clamp } = require('../calc.js');\n\n"
           "test('limiti', () => {\n  assert.equal(clamp(5, 0, 10), 5);\n  assert.equal(clamp(99, 0, 10), 10);\n});\n")
TS_TEST = ("import test from 'node:test';\nimport assert from 'node:assert/strict';\nimport { clamp } from '../src/calc.ts';\n\n"
           "test('limiti', () => {\n  assert.equal(clamp(5, 0, 10), 5);\n  assert.equal(clamp(99, 0, 10), 10);\n});\n")
RS_TEST = ("use calc_lib::calc::clamp;\n\n#[test]\nfn limiti() {\n    assert_eq!(clamp(5, 0, 10), Ok(5));\n    assert_eq!(clamp(99, 0, 10), Ok(10));\n}\n")
GOOD_TEST = "from calc import clamp\n\n\ndef test_clamp():\n    assert clamp(5, 0, 10) == 5\n    assert clamp(-1, 0, 10) == 0\n    assert clamp(99, 0, 10) == 10\n"


# ------------------------------------------------------------------------------ strumenti
def run(cmd, cwd=None, env=None, timeout=300):
    return subprocess.run(cmd, cwd=cwd, env={**ENV_BASE, **(env or {})}, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def git(cwd, *a):
    r = run(["git", *a], cwd=cwd)
    return r


class Ctx:
    """Tutto cio' che i casi si passano: cartelle, repository, porte, processi."""

    def __init__(self, out: Path):
        self.out = out
        self.proj = out / "progetto"
        self.remote = out / "origin.git"
        self.env = {"AIGIT_TICKETS_FILE": str(out / "tickets.json")}
        self.gui_proc: subprocess.Popen | None = None
        self.llm_srv = None
        self.llm_port = 0
        self.images: dict[str, list[tuple[str, Path]]] = {}
        self.bad_sha = ""
        self.proxy = None

    def aigit(self, *args, check=False):
        r = run([PY, "-m", "aigit.cli", "--repo", str(self.proj), *args], env=self.env)
        if check and r.returncode:
            raise RuntimeError(f"aigit {' '.join(args)} -> {r.returncode}\n{r.stdout}\n{r.stderr}")
        return r

    def remote_head(self) -> str:
        return run(["git", "--git-dir", str(self.remote), "rev-parse", "main"]).stdout.strip()

    def local_head(self) -> str:
        return git(self.proj, "rev-parse", "HEAD").stdout.strip()


def fake_llm(ctx: Ctx) -> None:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            system = body["messages"][0]["content"]
            if "ONE pytest test module for one Python unit" in system:
                out = {"content": GOOD_TEST, "covers": ["limiti"]}
            elif "Go test file for one Go function" in system:
                out = {"content": GO_TEST, "covers": ["limiti"]}
            elif "JavaScript test module for one exported" in system:
                out = {"content": JS_TEST, "covers": ["limiti"]}
            elif "TypeScript test module for one exported" in system:
                out = {"content": TS_TEST, "covers": ["limiti"]}
            elif "Rust integration test file" in system:
                out = {"content": RS_TEST, "covers": ["limiti"]}
            elif "checklist of ACCEPTANCE CRITERIA" in system:
                out = {"criteria": [{"text": "clamp limita il valore", "source": "criteria_field"}]}
            elif "BEFORE any code is written" in system:
                out = {"summary": "Serve limitare i valori.", "ambiguities": [], "missing": ["l'intervallo esatto"], "assumptions": [], "risks": [],
                       "questions": ["Quali sono i limiti minimo e massimo?", "Cosa succede se il minimo supera il massimo?"]}
            elif "locate where in a codebase" in system:
                out = {"files": [{"file": "calc.py", "why": "contiene clamp()", "confidence": 0.9}]}
            elif "implementing ONE ticket" in system:
                out = {"explanation": "Chiarisco la docstring di clamp.", "edits": [{"file": "calc.py", "old": "Limita x nell'intervallo lo..hi.", "new": "Limita x nell'intervallo chiuso lo..hi."}]}
            elif "implementation plan" in system:
                out = {"steps": [{"title": "Documentare clamp", "files": ["calc.py"], "detail": "aggiornare la docstring"}], "patterns": [], "impacts": [],
                       "tests": [], "behavior": [], "risk": {"level": "low", "why": "una riga"}, "complexity": {"level": "low", "why": "una riga"}}
            else:
                out = {"findings": []}
            data = json.dumps({"model": "fake-model", "choices": [{"message": {"content": json.dumps(out)}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    ctx.llm_srv = HTTPServer(("127.0.0.1", 0), H)
    ctx.llm_port = ctx.llm_srv.server_address[1]
    threading.Thread(target=ctx.llm_srv.serve_forever, daemon=True).start()


def setup_project(ctx: Ctx) -> None:
    import yaml
    from llmswitch import Registry
    from aigit.llm.gateway import FALLBACK, ROLES
    ctx.proj.mkdir(parents=True)
    git(ctx.proj, "init", "-q", "-b", "main")
    git(ctx.proj, "config", "user.email", "acc@test")
    git(ctx.proj, "config", "user.name", "acceptance")
    (ctx.proj / "calc.py").write_text('def clamp(x, lo, hi):\n    """Limita x tra lo e hi."""\n    if lo > hi:\n        raise ValueError("lo > hi")\n    return max(lo, min(x, hi))\n')
    (ctx.proj / "tests").mkdir()
    (ctx.proj / "tests" / "test_altro.py").write_text("def test_altro():\n    assert 1 + 1 == 2\n")
    git(ctx.proj, "add", "-A")
    git(ctx.proj, "commit", "-qm", "base")
    run(["git", "init", "-q", "--bare", "-b", "main", str(ctx.remote)])
    git(ctx.proj, "remote", "add", "origin", str(ctx.remote))
    assert git(ctx.proj, "push", "-q", "origin", "main").returncode == 0, "il push iniziale (prima dell'hook) e' fallito"
    reg_path = ctx.out / "registro-llm.json"
    reg = Registry(path=reg_path, consumers=(*ROLES, *FALLBACK, "copilot", "embed"))
    prov = reg.add({"type": "openai_compat", "base_url": f"http://127.0.0.1:{ctx.llm_port}/v1", "model": "fake-model", "api_key": "k"})
    for r in ROLES:
        reg.assign(r, prov["id"])
    (ctx.proj / ".aigit").mkdir()
    (ctx.proj / ".aigit" / "config.yml").write_text(yaml.safe_dump({
        "gate": {"block_from": "medium", "llm_mode": "off"}, "deps": {"enabled": False}, "llm": {"registry_path": str(reg_path)},
        "tickets": {"enabled": True, "connection": "acc", "on": {"push_passed": {"comment": True, "transition": "In Review", "labels": ["aigit-ok"]}}}}))



def start_proxy(gui_port: int, pages: dict[str, str] | None = None) -> tuple[HTTPServer, int]:
    """Serve la pagina-cornice `/__frame` e inoltra tutto il resto alla GUI: cornice e GUI hanno la stessa origine, quindi si puo' misurare."""
    from urllib.parse import parse_qs, urlparse

    class P(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            u = urlparse(self.path)
            if pages and u.path in pages:
                data = pages[u.path].encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/__frame":
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                data = (WRAP % {"url": "/" + q.get("route", ""), "w": int(q["w"]), "h": int(q["h"])}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else None
            rq = urllib.request.Request(f"http://127.0.0.1:{gui_port}{self.path}", data=body, method=self.command,
                                        headers={k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length")})
            try:
                r = urllib.request.urlopen(rq, timeout=60)
                code, hdrs, data = r.status, r.headers, r.read()
            except urllib.error.HTTPError as e:
                code, hdrs, data = e.code, e.headers, e.read()
            self.send_response(code)
            for k, v in hdrs.items():
                if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = _do

    srv = ThreadingHTTPServer(("127.0.0.1", 0), P)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]

# ------------------------------------------------------------------------------ casi
CASES: list[dict] = []


def case(title: str, what: str, verify: str, human: bool = False):
    def deco(fn):
        CASES.append({"title": title, "what": what, "verify": verify, "fn": fn, "human": human})
        return fn
    return deco


@case("Hook: un push con un problema serio viene bloccato",
      "`aigit install`, poi `git push origin main` con un `eval()` su input esterno (Bandit, gravita' media, soglia del progetto: media).",
      "Il push esce con errore, il messaggio dice che e' bloccato e il remoto NON ha il commit nuovo.")
def t_block(ctx):
    r = ctx.aigit("install")
    if r.returncode:
        return False, r.stdout + r.stderr
    (ctx.proj / "bad.py").write_text("def run(x):\n    return eval(x)\n")
    git(ctx.proj, "add", "-A")
    git(ctx.proj, "commit", "-qm", "aggiunge bad.py")
    ctx.bad_sha = ctx.local_head()
    before = ctx.remote_head()
    p = git(ctx.proj, "push", "origin", "main")
    out = p.stdout + p.stderr
    ok = p.returncode != 0 and ctx.remote_head() == before and ("BLOCC" in out.upper())
    return ok, f"exit={p.returncode}\nremoto invariato: {ctx.remote_head() == before}\n\n{out[-1500:]}"


@case("Falso positivo: segnato dall'utente, il push passa",
      "`aigit findings --json`, `aigit mark <fingerprint> false-positive --note ...` per ogni bloccante, poi di nuovo `git push`.",
      "Il push riesce e il remoto arriva allo stesso commit del locale; il problema resta in elenco ma non blocca.")
def t_mark(ctx):
    f = ctx.aigit("findings", "--json", "--status", "open")
    rows = [x for x in json.loads(f.stdout or "[]") if x.get("blocking")]
    if not rows:
        return False, "nessun problema bloccante trovato: " + f.stdout[-500:] + f.stderr[-500:]
    for x in rows:
        m = ctx.aigit("mark", x["fingerprint"], "false-positive", "--note", "prova di accettazione", "--json")
        if m.returncode:
            return False, m.stdout + m.stderr
    p = git(ctx.proj, "push", "origin", "main")
    still = [x["status"] for x in json.loads(ctx.aigit("findings", "--json").stdout or "[]") if x["rule_id"] == rows[0]["rule_id"]]
    ok = p.returncode == 0 and ctx.remote_head() == ctx.local_head() and "false_positive" in still
    return ok, f"push exit={p.returncode}; remoto==locale: {ctx.remote_head() == ctx.local_head()}; stato del problema: {still}\n{(p.stdout + p.stderr)[-800:]}"


@case("Review in JSON e export SARIF",
      "`aigit review --scope commit:HEAD --json`, poi `aigit export --format sarif`.",
      "JSON con review_id e findings; SARIF 2.1.0 con almeno un risultato.")
def t_review_sarif(ctx):
    r = ctx.aigit("review", "--scope", f"commit:{ctx.bad_sha}", "--no-deps", "--llm", "off", "--json")
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return False, r.stdout[-800:] + r.stderr[-800:]
    e = ctx.aigit("export", "--format", "sarif", "--review", str(d["review_id"]))
    files = sorted((ctx.proj / ".aigit" / "exports").rglob("*.sarif"))
    if not files:
        return False, e.stdout + e.stderr
    s = json.loads(files[-1].read_text(encoding="utf-8"))
    n = sum(len(run_["results"]) for run_ in s["runs"])
    return s.get("version") == "2.1.0" and n >= 1 and "findings" in d, f"review #{d['review_id']}: {len(d['findings'])} problemi; SARIF {s.get('version')} con {n} risultati"


@case("Documento di review con diagrammi disegnati",
      "`aigit export --format html` con Chrome/Edge senza interfaccia.",
      "Il file HTML contiene SVG veri (non solo il sorgente Mermaid) e nessuna scritta «non disegnabile».")
def t_html(ctx):
    from aigit.report.export import find_browser
    if not find_browser(""):
        return None, "nessun Chrome/Edge: caso saltato"
    r = ctx.aigit("export", "--format", "html")
    files = sorted((ctx.proj / ".aigit" / "exports").rglob("*.html"))
    if not files:
        return False, r.stdout + r.stderr
    h = files[-1].read_text(encoding="utf-8")
    return h.count("<svg") >= 1 and "non disegnabile" not in h, f"{files[-1].name}: {h.count('<svg')} SVG, {len(h) // 1024} KB"


@case("Ticket: pianificare, approvare, eseguire (Jira finto su file)",
      "Un commit «PROJ-1: ...», `aigit review --scope range:HEAD~1..HEAD`, `aigit ticket actions`, `approve --all`, `run`.",
      "Prima dell'approvazione il ticket e' intatto; dopo `run` ha un commento, l'etichetta e lo stato «In Review».")
def t_tickets(ctx):
    from aigit.tickets.base import Issue
    from aigit.tickets.connections import save
    from aigit.tickets.fake import FakeTicketProvider
    os.environ["AIGIT_TICKETS_FILE"] = ctx.env["AIGIT_TICKETS_FILE"]
    fake = ctx.out / "jira-finto.json"
    FakeTicketProvider([Issue("PROJ-1", "Limitare i valori", "x", "In Progress", criteria_text="clamp limita il valore")], path=fake)._save()
    save("acc", {"type": "fake", "path": str(fake)})
    (ctx.proj / "note.txt").write_text("nota\n")
    git(ctx.proj, "add", "-A")
    git(ctx.proj, "commit", "-qm", "PROJ-1: aggiunge una nota")
    rv = ctx.aigit("review", "--scope", "range:HEAD~1..HEAD", "--no-deps", "--llm", "off", "--json")
    planned = json.loads(ctx.aigit("ticket", "actions", "--status", "planned", "--json").stdout or "[]")
    before = json.loads(fake.read_text(encoding="utf-8"))["issues"][0]
    untouched = before["status"] == "In Progress" and not before["comments"] and not before["labels"]
    ctx.aigit("ticket", "approve", "--all", "--json")
    done = json.loads(ctx.aigit("ticket", "run", "--json").stdout or "[]")
    after = json.loads(fake.read_text(encoding="utf-8"))["issues"][0]
    ok = (rv.returncode in (0, 1) and len(planned) >= 3 and untouched and all(x["ok"] for x in done) and after["status"] == "In Review"
          and len(after["comments"]) == 1 and "aigit-ok" in after["labels"])
    return ok, f"azioni pianificate: {[(a['kind'], a['status']) for a in planned]}\nintatto prima dell'approvazione: {untouched}\neseguite: {done}\ndopo: stato={after['status']} commenti={len(after['comments'])} etichette={after['labels']}"


@case("Test generati: proposti, provati con mutazione, accettati senza commit",
      "`aigit tests generate --scope commit:HEAD~3 --all-units --json` con un modello finto su HTTP, poi `aigit tests accept`.",
      "Stato «verified» (passa e fallisce se la funzione e' svuotata); dopo `accept` il file esiste non tracciato e HEAD non cambia.")
def t_tests(ctx):
    src = (ctx.proj / "calc.py").read_text().replace("Limita x tra lo e hi.", "Limita x nell'intervallo lo..hi.")
    (ctx.proj / "calc.py").write_text(src)
    git(ctx.proj, "commit", "-qam", "ritocca clamp")
    head = ctx.local_head()
    g = ctx.aigit("tests", "generate", "--scope", "commit:HEAD", "--all-units", "--fresh", "--json")
    try:
        res = json.loads(g.stdout)
    except ValueError:
        return False, g.stdout[-800:] + g.stderr[-800:]
    ver = [p for p in res["proposals"] if p["status"] == "verified"]
    if not ver:
        return False, json.dumps(res, indent=2, ensure_ascii=False)[:1500]
    a = ctx.aigit("tests", "accept", str(ver[0]["id"]), "--json")
    st = git(ctx.proj, "status", "--short").stdout
    ok = a.returncode == 0 and ctx.local_head() == head and ver[0]["path"].split("/")[-1].replace("_aigit", "") and (ctx.proj / json.loads(a.stdout)["path"]).is_file() and "?? tests/" in st
    return ok, f"{[(p.get('symbol'), p['status']) for p in res['proposals']]}\naccept: {a.stdout.strip()}\ngit status: {st.strip()}"


@case("Dopo il push: il finalizzatore aspetta il remoto e pianifica (non esegue)",
      "Regola `tickets.on.merge_to.main` (transizione «Done»), commit «PROJ-1: ...», `git push` vero con l'hook: l'hook avvia `aigit finalize` staccato; poi `aigit ticket pushes` e `aigit ticket actions`.",
      "Il push passa subito; entro pochi secondi il push risulta «reached» e c'e' un'azione pianificata «Done» (evento merge_to:main) che NON e' stata eseguita: il ticket resta com'era.")
def t_finalize(ctx):
    import yaml
    cfgp = ctx.proj / ".aigit" / "config.yml"
    cfg = yaml.safe_load(cfgp.read_text(encoding="utf-8"))
    cfg["tickets"]["on"]["merge_to"] = {"main": {"transition": "Done", "only_if_criteria_satisfied": False}}
    cfg["tickets"]["finalize"] = {"timeout_s": 60, "interval_s": 1}
    cfgp.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    fake = ctx.out / "jira-finto.json"
    before = json.loads(fake.read_text(encoding="utf-8"))["issues"][0]["status"]
    (ctx.proj / "extra.txt").write_text("altro\n")
    git(ctx.proj, "add", "-A")
    git(ctx.proj, "commit", "-qm", "PROJ-1: un altro piccolo cambio")
    t0 = time.time()
    p = git(ctx.proj, "push", "origin", "main")
    took = time.time() - t0
    if p.returncode != 0:
        return False, (p.stdout + p.stderr)[-1500:]
    watch = []
    for _ in range(40):
        watch = json.loads(ctx.aigit("ticket", "pushes", "--json").stdout or "[]")
        if watch and watch[0]["status"] != "waiting":
            break
        time.sleep(1)
    merge = [a for a in json.loads(ctx.aigit("ticket", "actions", "--status", "planned", "--json").stdout or "[]") if a["event"] == "merge_to:main"]
    after = json.loads(fake.read_text(encoding="utf-8"))["issues"][0]["status"]
    log = (ctx.proj / ".aigit" / "finalize.log")
    ok = (bool(watch) and watch[0]["status"] == "reached" and watch[0]["sha"] == ctx.local_head() and len(merge) == 1 and merge[0]["params"] == {"to": "Done"}
          and after == before and ctx.remote_head() == ctx.local_head())
    return ok, (f"push durato {took:.1f}s (l'hook non aspetta il finalizzatore)\npush seguiti: {[(w['sha'][:7], w['status']) for w in watch]}\n"
                f"azioni merge_to:main pianificate: {[(a['kind'], a['params'], a['status']) for a in merge]}\nstato del ticket prima/dopo: {before} / {after}\n"
                f"finalize.log: {log.read_text(encoding='utf-8')[-300:] if log.exists() else '(assente)'}")


@case("Pre-studio con domande, bozze, posta e registro degli invii (SMTP finto)",
      "`aigit ticket mail-connect` (server SMTP finto su socket), `ticket study PROJ-1`, `ticket ask --to`, `ticket send` senza e con `--approve`, `ticket drafts`.",
      "Prima di approvare non arriva nessuna email; `send` senza `--approve` esce con errore; con `--approve` arriva UNA email con le domande, e la bozza passa a «sent». "
      "Un secondo `send` non reinvia.")
def t_comms(ctx):
    sys.path.insert(0, str(ROOT / "tests"))
    from fakesmtp import FakeSmtp
    srv = FakeSmtp()
    try:
        ctx.env["ACC_SMTP_PW"] = "pw"
        r = ctx.aigit("ticket", "mail-connect", "--host", "127.0.0.1", "--port", str(srv.port), "--security", "none", "--user", "bot", "--password-env", "ACC_SMTP_PW",
                      "--from", "aigit@acc.test")
        if r.returncode:
            return False, r.stdout + r.stderr
        mt = ctx.aigit("ticket", "mail-test")
        no_msg = not srv.messages
        st = ctx.aigit("ticket", "study", "PROJ-1", "--json")
        if st.returncode:
            return False, st.stdout + st.stderr
        ask = ctx.aigit("ticket", "ask", "PROJ-1", "--to", "ada@acc.test", "--json")
        drafts = json.loads(ctx.aigit("ticket", "drafts", "--json").stdout or "[]")
        d = next((x for x in drafts if x["channel"] == "email"), None)
        if ask.returncode or d is None:
            return False, ask.stdout + ask.stderr + str(drafts)
        nothing_yet = not srv.messages
        refused = ctx.aigit("ticket", "send", str(d["id"]))
        sent = ctx.aigit("ticket", "send", str(d["id"]), "--approve")
        again = ctx.aigit("ticket", "send", str(d["id"]), "--approve")
        final = next(x for x in json.loads(ctx.aigit("ticket", "drafts", "--json").stdout) if x["id"] == d["id"])
        m = srv.messages[0] if srv.messages else {}
        ok = (mt.returncode == 0 and no_msg and nothing_yet and refused.returncode == 1 and sent.returncode == 0 and len(srv.messages) == 1 and again.returncode == 1
              and m.get("to") == ["ada@acc.test"] and "Quali sono i limiti" in m.get("body", "") and final["status"] == "sent")
        return ok, (f"mail-test: {mt.stdout.strip()} (nessun messaggio: {no_msg})\nbozza #{d['id']} creata, posta ancora vuota: {nothing_yet}\n"
                    f"send senza --approve: exit {refused.returncode} {refused.stdout.strip()[:120]}\nsend --approve: exit {sent.returncode} {sent.stdout.strip()}\n"
                    f"secondo send: exit {again.returncode} {again.stdout.strip()[:120]}\nmessaggi ricevuti dal server: {len(srv.messages)}; a {m.get('to')}\n"
                    f"{m.get('headers', '')[:300]}\n---\n{m.get('body', '')[:300]}\nstato finale: {final['status']}")
    finally:
        srv.close()


@case("Collegamento ticket -> codice fatto a mano",
      "`aigit ticket link PROJ-1 --file extra.txt --reason ...`, poi `aigit ticket study PROJ-1 --json`; poi un file fuori dal progetto.",
      "Il file collegato compare per primo nel codice coinvolto del pre-studio con la dicitura «collegato a mano»; un file fuori dal progetto e' rifiutato.")
def t_link(ctx):
    r = ctx.aigit("ticket", "link", "PROJ-1", "--file", "extra.txt", "--reason", "lo so io che c'entra")
    outside = ctx.aigit("ticket", "link", "PROJ-1", "--file", "../fuori.txt")
    st = ctx.aigit("ticket", "study", "PROJ-1", "--json")
    try:
        data = json.loads(st.stdout)["data"]
    except (ValueError, KeyError):
        return False, st.stdout[-800:] + st.stderr[-800:]
    first = data["code"][0] if data["code"] else {}
    links = ctx.aigit("ticket", "links", "PROJ-1").stdout
    ok = r.returncode == 0 and outside.returncode == 1 and first.get("file") == "extra.txt" and "collegato a mano" in " ".join(first.get("reasons", [])) and "extra.txt" in links
    return ok, f"link: {r.stdout.strip()}\nfuori progetto: exit {outside.returncode} {outside.stdout.strip()}\nprimo file del pre-studio: {first}\n{links}"


@case("Novita' sui ticket: sync e ricevitore dei webhook (solo lettura)",
      "Un commento nuovo scritto sul Jira finto; `aigit ticket sync`; poi `aigit ticket webhook` come processo e tre POST: senza segreto, con segreto sbagliato, con segreto giusto.",
      "`sync` e il webhook con segreto giusto registrano la novita' (`ticket events`); senza segreto o con segreto sbagliato: 401 e nessuna novita'; il ticket non viene modificato da aigit.")
def t_events(ctx):
    fake = ctx.out / "jira-finto.json"
    data = json.loads(fake.read_text(encoding="utf-8"))
    data["issues"][0]["comments"].append({"id": "900", "author": "ada", "created": "2026-12-15T10:00:00Z", "body": "Il minimo e' 0, il massimo 100."})
    fake.write_text(json.dumps(data), encoding="utf-8")
    ctx.aigit("ticket", "show", "PROJ-1", "--refresh")                      # la copia salvata e' aggiornata: la novita' si vede col prossimo comment
    data["issues"][0]["comments"].append({"id": "901", "author": "bob", "created": "2026-12-15T11:00:00Z", "body": "Ok anche per i decimali."})
    fake.write_text(json.dumps(data), encoding="utf-8")
    sync = ctx.aigit("ticket", "sync", "--json")
    news = json.loads(sync.stdout).get("news", {}) if sync.returncode == 0 else {}
    sec = ctx.aigit("ticket", "webhook-secret", "acc")
    secret = next((l.strip() for l in sec.stdout.splitlines() if l.startswith("  ")), "")
    port = 8791
    proc = subprocess.Popen([PY, "-m", "aigit.cli", "--repo", str(ctx.proj), "ticket", "webhook", "--port", str(port)], env={**ENV_BASE, **ctx.env},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            try:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/", method="GET"), timeout=1)
            except urllib.error.HTTPError:
                break
            except OSError:
                time.sleep(0.5)
        data["issues"][0]["comments"].append({"id": "902", "author": "carl", "created": "2026-12-15T12:00:00Z", "body": "Arrivato dal webhook."})
        fake.write_text(json.dumps(data), encoding="utf-8")
        n_before = len(data["issues"][0]["comments"])

        def post(headers):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/hook/acc", data=json.dumps({"key": "PROJ-1"}).encode(), headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read() or b"{}")
        c1, _ = post({})
        c2, _ = post({"X-Aigit-Secret": "sbagliato"})
        mid = json.loads(ctx.aigit("ticket", "events", "--all", "--json").stdout or "[]")
        c3, body3 = post({"X-Aigit-Secret": secret})
        ev = json.loads(ctx.aigit("ticket", "events", "--all", "--json").stdout or "[]")
    finally:
        proc.terminate()
    after = json.loads(fake.read_text(encoding="utf-8"))["issues"][0]
    ok = (sync.returncode == 0 and len(news.get("PROJ-1", [])) == 1 and (c1, c2) == (401, 401) and not any("webhook" in e["source"] for e in mid)
          and c3 == 200 and any("Arrivato dal webhook" in e["detail"] for e in ev) and len(after["comments"]) == n_before and bool(secret))
    return ok, f"sync: {news}\nPOST senza segreto: {c1}; con segreto sbagliato: {c2}; novita' arrivate dal webhook prima del segreto giusto: {[e['source'] for e in mid if 'webhook' in e['source']]}\n" \
               f"POST con segreto giusto: {c3} {body3}\nnovita' registrate: {[(e['source'], e['detail'][:40]) for e in ev]}\ncommenti sul ticket (invariati da aigit): {len(after['comments'])}"


@case("Azure DevOps e YouTrack: collegamento, prova, lettura (server finti su HTTP)",
      "`aigit ticket connect --type azure|youtrack` contro server finti, `ticket test` e `ticket show`; il token passa da variabile d'ambiente.",
      "Il token non compare in nessun file; la prova di connessione riconosce l'utente; il ticket e' letto con titolo, stato e criteri.")
def t_providers(ctx):
    sys.path.insert(0, str(ROOT / "tests"))
    from fakeazure import FakeAzure
    from fakeyoutrack import FakeYoutrack
    az, yt = FakeAzure(), FakeYoutrack()
    az.add(5, "Login con scadenza", "<div>Il login deve scadere.</div>", ac="<div>Il token scade dopo un'ora</div>")
    yt.add("SHOP-2", "Bug carrello", "Totale sbagliato")
    try:
        ctx.env.update(ACC_AZ_PAT="pat-tok", ACC_YT_TOK="perm:tok")
        a = ctx.aigit("ticket", "connect", "az", "--type", "azure", "--project", "Shop", "--url", az.url, "--token-env", "ACC_AZ_PAT")
        y = ctx.aigit("ticket", "connect", "yt", "--type", "youtrack", "--url", yt.url, "--project", "SHOP", "--token-env", "ACC_YT_TOK")
        ta, ty = ctx.aigit("ticket", "test", "az"), ctx.aigit("ticket", "test", "yt")
        sa = ctx.aigit("ticket", "--connection", "az", "show", "AZ-5", "--json")
        sy = ctx.aigit("ticket", "--connection", "yt", "show", "SHOP-2", "--json")
        raw = Path(ctx.env["AIGIT_TICKETS_FILE"]).read_text(encoding="utf-8")
        ia = json.loads(sa.stdout) if sa.returncode == 0 else {}
        iy = json.loads(sy.stdout) if sy.returncode == 0 else {}
        ok = (a.returncode == y.returncode == ta.returncode == ty.returncode == 0 and "pat-tok" not in raw and "perm:tok" not in raw and "aigit-bot" in ta.stdout
              and ia.get("summary") == "Login con scadenza" and ia.get("criteria_text") == "Il token scade dopo un'ora" and iy.get("status") == "Open")
        return ok, f"azure: {ta.stdout.strip()} -> {ia.get('key')} [{ia.get('status')}] criteri: {ia.get('criteria_text')}\nyoutrack: {ty.stdout.strip()} -> {iy.get('key')} [{iy.get('status')}]\ntoken nei file: {'SI' if 'pat-tok' in raw or 'perm:tok' in raw else 'no'}\n{sa.stdout[-200:] if sa.returncode else ''}{sy.stdout[-200:] if sy.returncode else ''}"
    finally:
        az.close()
        yt.close()


@case("Implementazione proposta su un ramo nuovo (senza commit)",
      "`aigit ticket implement PROJ-1 --no-verify`, poi `aigit fix apply N --force --branch` (nome automatico CHIAVE-titolo).",
      "Il ramo nuovo esiste ed e' quello corrente, il file e' cambiato, HEAD e' lo stesso commit di prima (nessun commit) e `main` non contiene la modifica.")
def t_branch(ctx):
    head = ctx.local_head()
    im = ctx.aigit("ticket", "implement", "PROJ-1", "--no-verify", "--json")
    try:
        fid = json.loads(im.stdout)["fix_id"]
    except (ValueError, KeyError):
        return False, im.stdout[-1000:] + im.stderr[-600:]
    ap = ctx.aigit("fix", "apply", str(fid), "--force", "--branch", "--json")
    try:
        res = json.loads(ap.stdout)
    except ValueError:
        return False, ap.stdout[-800:] + ap.stderr[-800:]
    cur = git(ctx.proj, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    on_main = git(ctx.proj, "show", "main:calc.py").stdout
    changed = "intervallo chiuso" in (ctx.proj / "calc.py").read_text(encoding="utf-8")
    ok = (ap.returncode == 0 and res["branch"] == cur and cur.startswith("PROJ-1-") and changed and ctx.local_head() == head and "intervallo chiuso" not in on_main
          and res["committed"] is False)
    out = f"ramo corrente: {cur} (atteso PROJ-1-...)\nHEAD invariato: {ctx.local_head() == head}\nmodifica nel file: {changed}; su main: {'intervallo chiuso' in on_main}\n{ap.stdout.strip()}"
    git(ctx.proj, "checkout", "-q", "--", ".")                        # ripulisce: il resto della prova riparte da main
    git(ctx.proj, "switch", "-q", "main")
    return ok, out


@case("Sincronizzazione inversa: ticket chiuso -> problema «corretto» (solo se lo decidi tu)",
      "Un problema segnato «rinviato»; con `tickets.create_for_deferred` la review pianifica un ticket nuovo, lo approvi e lo esegui; poi il ticket viene chiuso sul Jira finto, "
      "`aigit ticket sync` lo rilegge, `aigit ticket reconcile` lo propone e `--apply` lo fa; infine il ticket si riapre.",
      "Prima di `--apply` il problema resta «rinviato»; dopo e' «corretto» e non blocca; un ticket «annullato» non conta; riaperto il ticket, la proposta riporta il problema a «rinviato». "
      "Il Jira finto non riceve nulla da `reconcile`.")
def t_reconcile(ctx):
    import yaml
    cfg_path = ctx.proj / ".aigit" / "config.yml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    cfg["tickets"]["create_for_deferred"] = {"project": "PROJ", "issue_type": "Task"}
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    fake = ctx.out / "jira-finto.json"
    ctx.aigit("review", "--scope", f"range:{ctx.bad_sha}~1..HEAD", "--no-deps", "--llm", "off", "--json")
    rows = [x for x in json.loads(ctx.aigit("findings", "--json").stdout or "[]") if x["rule_id"] and x.get("file") == "bad.py"]
    if not rows:
        return False, "nessun problema di bad.py nell'elenco"
    fp = rows[0]["fingerprint"]
    ctx.aigit("mark", fp, "deferred", "--note", "prova di accettazione")
    ctx.aigit("review", "--scope", f"range:{ctx.bad_sha}~1..HEAD", "--no-deps", "--llm", "off", "--json")
    acts = json.loads(ctx.aigit("ticket", "actions", "--status", "planned", "--json").stdout or "[]")
    creates = [a for a in acts if a["kind"] == "create_issue"]
    if not creates:
        return False, f"nessun ticket pianificato per il problema rinviato: {[(a['kind'], a['status']) for a in acts]}"
    ctx.aigit("ticket", "approve", str(creates[0]["id"]), "--json")
    done = json.loads(ctx.aigit("ticket", "run", "--json").stdout or "[]")
    issues = json.loads(fake.read_text(encoding="utf-8"))["issues"]
    new = [i for i in issues if i["key"] != "PROJ-1" and "[aigit]" in i["summary"]]
    if not new or not all(x["ok"] for x in done):
        return False, f"ticket non creato: {done}"
    key = new[0]["key"]

    def status_of(f):
        return next((x["status"] for x in json.loads(ctx.aigit("findings", "--json").stdout or "[]") if x["fingerprint"] == f), "?")

    def set_status(s):
        d = json.loads(fake.read_text(encoding="utf-8"))
        next(i for i in d["issues"] if i["key"] == key)["status"] = s
        fake.write_text(json.dumps(d), encoding="utf-8")

    def proposals():
        return json.loads(ctx.aigit("ticket", "reconcile", "--json").stdout or "{}").get("proposals", [])
    lines = [f"ticket creato: {key}; problema {fp[:8]} stato: {status_of(fp)}"]
    set_status("Won't Do")
    ctx.aigit("ticket", "sync")
    cancelled = proposals()
    set_status("Done")
    ctx.aigit("ticket", "sync")
    prop = proposals()
    untouched = status_of(fp) == "deferred"
    before_issue = json.loads(fake.read_text(encoding="utf-8"))["issues"]
    ap = ctx.aigit("ticket", "reconcile", "--apply", "--json")
    fixed_now = status_of(fp)
    same_issue = json.loads(fake.read_text(encoding="utf-8"))["issues"] == before_issue
    blocks_after = [x for x in json.loads(ctx.aigit("findings", "--json").stdout or "[]") if x["fingerprint"] == fp and x.get("blocking")]
    set_status("In Progress")
    ctx.aigit("ticket", "sync")
    back = proposals()
    ctx.aigit("ticket", "reconcile", "--apply", "--json")
    ok = (not cancelled and [p["to"] for p in prop] == ["fixed"] and untouched and ap.returncode == 0 and fixed_now == "fixed" and same_issue and not blocks_after
          and [p["kind"] for p in back] == ["reopen"] and status_of(fp) == "deferred")
    lines += [f"ticket «annullato»: proposte {len(cancelled)} (atteso 0)", f"ticket «Done»: proposta {[(p['from'], p['to']) for p in prop]}; problema ancora {('rinviato' if untouched else '?')} prima di --apply",
              f"dopo --apply: {fixed_now}; Jira finto invariato da reconcile: {same_issue}; bloccante: {bool(blocks_after)}",
              f"ticket riaperto: proposta {[(p['kind'], p['to']) for p in back]}; dopo --apply: {status_of(fp)}"]
    return ok, "\n".join(lines)


@case("Test generati per Go, JavaScript, TypeScript e Rust: provati con mutazione",
      "Piccoli progetti (Go con go.mod, JavaScript CommonJS, TypeScript ES modules, Rust con Cargo.toml), `aigit tests generate --scope commit:HEAD --all-units --json` con il modello finto; "
      "`go test`, `node --test` e `cargo test` veri.",
      "Per ognuno lo stato e' «verified»: il test passa e fallisce quando il corpo della funzione e' svuotato; niente nel progetto finche' non si accetta.")
def t_langs(ctx):
    import yaml
    from aigit import testlangs_more as tm
    if not (shutil.which("go") or shutil.which("node") or shutil.which("cargo")):
        return None, "servono go, node o cargo nel PATH: caso saltato"
    out_lines, ok = [], True
    base = yaml.safe_load((ctx.proj / ".aigit" / "config.yml").read_text(encoding="utf-8"))
    TS_OLD = "export function clamp(x: number, lo: number, hi: number): number {\n  return x;\n}\n"
    TS_NEW = "export function clamp(x: number, lo: number, hi: number): number {\n  if (lo > hi) throw new RangeError('lo > hi');\n  return Math.max(lo, Math.min(x, hi));\n}\n"
    RS_OLD = "pub fn clamp(x: i32, lo: i32, hi: i32) -> Result<i32, String> {\n    Ok(x)\n}\n"
    RS_NEW = "pub fn clamp(x: i32, lo: i32, hi: i32) -> Result<i32, String> {\n    if lo > hi {\n        return Err(\"lo > hi\".to_string());\n    }\n    Ok(x.max(lo).min(hi))\n}\n"
    todo = (
        ("go", shutil.which("go"), {"go.mod": "module example.com/calc\n\ngo 1.21\n", "calc/calc.go": "package calc\n\nfunc Clamp(x, lo, hi int) (int, error) {\n\treturn x, nil\n}\n"},
         {"calc/calc.go": "package calc\n\nimport \"errors\"\n\nfunc Clamp(x, lo, hi int) (int, error) {\n\tif lo > hi {\n\t\treturn 0, errors.New(\"lo > hi\")\n\t}\n"
          "\tif x < lo {\n\t\treturn lo, nil\n\t}\n\tif x > hi {\n\t\treturn hi, nil\n\t}\n\treturn x, nil\n}\n"}, "_test.go"),
        ("js", shutil.which("node"), {"package.json": '{"name":"c","version":"1.0.0"}', "calc.js": "function clamp(x, lo, hi) {\n  return x;\n}\nmodule.exports = { clamp };\n"},
         {"calc.js": "function clamp(x, lo, hi) {\n  if (lo > hi) throw new RangeError('lo > hi');\n  return Math.max(lo, Math.min(x, hi));\n}\nmodule.exports = { clamp };\n"}, ".test.js"),
        ("ts", shutil.which("node") and tm.ts_available() is None, {"package.json": '{"name":"c","type":"module"}', "src/calc.ts": TS_OLD}, {"src/calc.ts": TS_NEW}, ".test.ts"),
        ("rust", shutil.which("cargo"), {"Cargo.toml": '[package]\nname = "calc-lib"\nversion = "0.1.0"\nedition = "2021"\n', "src/lib.rs": "pub mod calc;\n", "src/calc.rs": RS_OLD},
         {"src/calc.rs": RS_NEW}, ".rs"))
    for name, have, files_old, files_new, expect_ext in todo:
        if not have:
            out_lines.append(f"{name}: strumento non disponibile, saltato")
            continue
        d = ctx.out / f"progetto-{name}"
        d.mkdir()
        git(d, "init", "-q", "-b", "main")
        git(d, "config", "user.email", "acc@test")
        git(d, "config", "user.name", "acceptance")
        for n, txt in files_old.items():
            (d / n).parent.mkdir(parents=True, exist_ok=True)
            (d / n).write_text(txt)
        git(d, "add", "-A")
        git(d, "commit", "-qm", "base")
        for n, txt in files_new.items():
            (d / n).write_text(txt)
        git(d, "commit", "-qam", "cambio")
        (d / ".aigit").mkdir()
        (d / ".aigit" / "config.yml").write_text(yaml.safe_dump({"deps": {"enabled": False}, "llm": base["llm"]}))
        r = run([PY, "-m", "aigit.cli", "--repo", str(d), "tests", "generate", "--scope", "commit:HEAD", "--all-units", "--fresh", "--json"], env=ctx.env, timeout=600)
        try:
            res = json.loads(r.stdout)
        except ValueError:
            return False, r.stdout[-800:] + r.stderr[-800:]
        p = res["proposals"][0] if res["proposals"] else {}
        clean = not any(d.rglob("*_aigit*"))                       # nessun file di test scritto nel progetto
        good = p.get("status") == "verified" and str(p.get("path", "")).endswith(expect_ext) and clean
        ok = ok and good
        out_lines.append(f"{name}: {p.get('status')} -> {p.get('path')} · {p.get('notes')} · progetto intatto: {clean}")
    return ok, "\n".join(out_lines)


@case("Pacchetto: wheel costruito e importato da solo",
      "`pip wheel . --no-deps --no-build-isolation`, estrazione e `import aigit` con solo il wheel nel percorso.",
      "Dentro ci sono GUI, lenti, skill e Mermaid, e l'importazione trova i file statici.")
def t_wheel(ctx):
    wd = ctx.out / "wheel"
    wd.mkdir()
    r = run([PY, "-m", "pip", "wheel", str(ROOT), "--no-deps", "--no-build-isolation", "-w", str(wd), "-q"], timeout=600)
    whl = next(iter(wd.glob("*.whl")), None)
    if not whl:
        return False, r.stdout[-800:] + r.stderr[-800:]
    ex = wd / "x"
    zipfile.ZipFile(whl).extractall(ex)
    code = ("import aigit,pathlib; from aigit.gui.server import STATIC; from aigit.report import export; "
            "print(pathlib.Path(aigit.__file__).parent, (STATIC/'app.js').is_file(), export.VENDOR.is_file(), (pathlib.Path(aigit.__file__).parent/'skill'/'SKILL.md').is_file())")
    p = subprocess.run([PY, "-c", code], cwd=wd, env={**os.environ, "PYTHONPATH": str(ex)}, capture_output=True, text=True, encoding="utf-8")
    return p.returncode == 0 and p.stdout.split()[-3:] == ["True", "True", "True"] and str(ex) in p.stdout, f"{whl.name} ({whl.stat().st_size // 1024} KB)\n{p.stdout}{p.stderr}"


WRAP = """<!doctype html><meta charset=utf-8><body style="margin:0;background:#8b949e"><iframe id=f src="%(url)s" style="width:%(w)spx;height:%(h)spx;border:0;display:block;background:#fff"></iframe>
<pre id=m style="display:none"></pre><script>
setTimeout(function(){try{var f=document.getElementById('f'),d=f.contentDocument,w=f.contentWindow;
var small=[].slice.call(d.querySelectorAll('button,select,input,textarea,summary,nav a')).filter(function(e){var r=e.getBoundingClientRect();if(e.type==='checkbox'||e.type==='radio'){var l=e.closest('label');if(l&&l.getBoundingClientRect().height>=44)return false}return r.width>0&&r.height>0&&r.height<44}).map(function(e){return (e.tagName+':'+(e.textContent||e.id||'').trim().slice(0,18)+':'+Math.round(e.getBoundingClientRect().height))});
document.getElementById('m').textContent=JSON.stringify({w:w.innerWidth,sw:d.documentElement.scrollWidth,overflow:d.documentElement.scrollWidth>w.innerWidth+1,nav:d.querySelectorAll('nav.tabs a').length,small:small})}catch(e){document.getElementById('m').textContent='ERR '+e}},9000);
</script>"""

VIEWPORTS = [("desktop", 1280, 900), ("iphone", 390, 844), ("android", 360, 640)]
PAGES = [("review", "#/", "Review #"), ("nuova", "#/new", "Nuova"), ("librerie", "#/libs", "Librerie"), ("ticket", "#/tickets", "Ticket"),
         ("test", "#/tests", "Test proposti"), ("impostazioni", "#/settings", "Impostazioni")]


def _measure(dom: str):
    import re
    m = re.search(r'<pre id="m"[^>]*>(\{.*?\})</pre>', dom, re.S)
    if not m:
        return None
    try:
        return json.loads(html.unescape(m.group(1)))
    except ValueError:
        return None


def _chrome(browser, args, timeout=120):
    tmp = tempfile.mkdtemp(prefix="acc-chrome-")
    try:
        return subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}", *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@case("GUI: ogni pagina si disegna a 1280, 390 e 360 px",
      "`aigit gui` avviata come processo; Chrome/Edge senza interfaccia apre ogni pagina e la fotografa a tre larghezze.",
      "Automatico: il testo atteso compare nella pagina; a ogni larghezza non c'e' scorrimento orizzontale e la barra ha 5 voci (i bersagli sotto i 44 px sono elencati, non bloccano). Da guardare: niente testo tagliato o sovrapposto, aspetto generale.",
      human=True)
def t_gui(ctx):
    from aigit.report.export import find_browser
    browser = find_browser("")
    if not browser:
        return None, "nessun Chrome/Edge: caso saltato"
    port = 8799
    ctx.gui_proc = subprocess.Popen([PY, "-m", "aigit.cli", "--repo", str(ctx.proj), "gui", "--port", str(port), "--no-browser"], env={**ENV_BASE, **ctx.env},
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    else:
        return False, "la GUI non risponde"
    proxy_srv, pport = start_proxy(port)
    ctx.proxy = proxy_srv
    imgs, lines, ok = [], [], True
    shots = ctx.out / "screenshot"
    shots.mkdir()
    for page, route, expect in PAGES:
        d = _chrome(browser, ["--window-size=1280,900", "--virtual-time-budget=8000", "--dump-dom", f"http://127.0.0.1:{port}/{route}"])
        found = expect.lower() in d.stdout.lower() and "Caricamento…" not in d.stdout.split("<main")[-1][:400]
        ok = ok and found
        lines.append(f"{page:<13} testo «{expect}» nel DOM: {'si' if found else 'NO'}")
        for vname, w, h in VIEWPORTS:
            # Chrome senza interfaccia non scende sotto ~500 px di finestra: la pagina va messa in un riquadro della larghezza vera.
            out = shots / f"{page}-{vname}.png"
            url = f"http://127.0.0.1:{pport}/__frame?route={urllib.parse.quote(route)}&w={w}&h={h}"
            m = _chrome(browser, ["--window-size=640,1000", "--virtual-time-budget=14000", "--dump-dom", url])
            meas = _measure(m.stdout)
            _chrome(browser, ["--window-size=640,1000", "--virtual-time-budget=14000", f"--screenshot={out}", url])
            if out.is_file() and out.stat().st_size > 3000:
                imgs.append((f"{page} · {vname} {w}×{h}", out))
            else:
                ok = False
                lines.append(f"  screenshot mancante: {out.name}")
            if meas is None:
                ok = False
                lines.append(f"  {page} {vname}: misura non riuscita")
                continue
            bad = meas["overflow"] or meas["nav"] != 5
            ok = ok and not bad
            lines.append(f"  {vname:<8} {w}px: scorrimento orizzontale {'SI' if meas['overflow'] else 'no'} (contenuto {meas['sw']} su {meas['w']}), voci barra {meas['nav']}, "
                         f"bersagli bassi (<44px): {len(meas['small'])}" + (f" {meas['small'][:4]}" if meas["small"] else ""))
    ctx.images["GUI: ogni pagina si disegna a 1280, 390 e 360 px"] = imgs
    return ok, "\n".join(lines)


# ------------------------------------------------------------------------------ pagina di revisione
CSS = """:root{--bg:#f6f8fa;--panel:#fff;--fg:#1f2328;--muted:#57606a;--line:#d0d7de;--ok:#1a7f37;--bad:#cf222e;--warn:#9a6700;--acc:#0969da}
@media(prefers-color-scheme:dark){:root{--bg:#0d1117;--panel:#161b22;--fg:#e6edf3;--muted:#9da7b3;--line:#30363d;--ok:#3fb950;--bad:#f85149;--warn:#d29922;--acc:#58a6ff}}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif;padding:12px 12px 90px}main{max-width:980px;margin:0 auto}
.case{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:12px 0}h1{font-size:22px}h2{font-size:18px;margin:0 0 6px}
.badge{display:inline-block;padding:1px 10px;border:1px solid;border-radius:999px;font-size:13px;font-weight:700}.pass{color:var(--ok)}.fail{color:var(--bad)}.skip{color:var(--warn)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px;font-size:13px;max-height:280px;overflow:auto}
.muted{color:var(--muted)}textarea{width:100%;box-sizing:border-box;min-height:64px;font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px}
.shots{display:flex;flex-wrap:wrap;gap:8px}.shots figure{margin:0;flex:1 1 220px}.shots img{width:100%;height:auto;border:1px solid var(--line);border-radius:6px}
.bar{position:fixed;left:0;right:0;bottom:0;background:var(--panel);border-top:1px solid var(--line);padding:10px 12px calc(10px + env(safe-area-inset-bottom));display:flex;gap:10px;align-items:center;justify-content:center}
button{min-height:48px;padding:0 18px;border-radius:8px;border:1px solid var(--acc);background:var(--acc);color:#fff;font:inherit;cursor:pointer}"""

JS = """const T=%s;
function publish(){const out=[`# Note sulla prova di accettazione (${new Date().toLocaleString('it-IT')})`,''];let n=0;
T.forEach((t,i)=>{const note=document.getElementById('n'+i).value.trim();if(note||t.status==='fail'){n++;out.push(`## ${t.title}`,`- esito automatico: ${t.label}`,`- cosa verificare: ${t.verify}`,`- note: ${note||'(nessuna)'}`,'');}});
if(!n)out.push('Nessun caso segnalato: tutto superato.');
const b=new Blob([out.join('\\n')],{type:'text/markdown'});const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='acceptance-notes.md';a.click();
document.getElementById('msg').textContent=n?n+' casi segnalati nel file scaricato':'Nessun caso segnalato';}"""


def page(results: list[dict], out_dir: Path) -> Path:
    cards = []
    meta = []
    for i, r in enumerate(results):
        label = {"pass": "✔ automatico: superato", "fail": "✘ automatico: FALLITO", "skip": "– saltato"}[r["status"]]
        imgs = ""
        if r["images"]:
            figs = "".join(f"<figure><img loading=lazy alt='{html.escape(cap)}' src='data:image/png;base64,{base64.b64encode(p.read_bytes()).decode()}'><figcaption class=muted>{html.escape(cap)}</figcaption></figure>" for cap, p in r["images"])
            imgs = f"<div class=shots>{figs}</div>"
        cards.append(f"<section class=case><h2>{i + 1}. {html.escape(r['title'])} <span class='badge {r['status']}'>{label}</span></h2>"
                     f"<p><b>Cosa è stato fatto.</b> {html.escape(r['what'])}</p><p><b>Cosa verificare.</b> {html.escape(r['verify'])}"
                     f"{' <b>(giudizio tuo: guarda le immagini)</b>' if r['human'] else ''}</p><details {'open' if r['status'] != 'pass' or r['human'] else ''}><summary>Risultato e prove</summary><pre>{html.escape(r['evidence'])}</pre>{imgs}</details>"
                     f"<label class=muted for=n{i}>Note (vuota = superato)</label><textarea id=n{i}></textarea></section>")
        meta.append({"title": r["title"], "verify": r["verify"], "label": label, "status": r["status"]})
    nfail = sum(r["status"] == "fail" for r in results)
    body = (f"<main><h1>Prova di accettazione di aigit</h1><p class=muted>{time.strftime('%d/%m/%Y %H:%M')} · {len(results)} casi, "
            f"{sum(r['status'] == 'pass' for r in results)} superati da soli, {nfail} falliti, {sum(r['status'] == 'skip' for r in results)} saltati. "
            f"Modello e Jira sono finti: la prova riguarda il percorso, non la qualità del modello.</p>{''.join(cards)}</main>"
            f"<div class=bar><button onclick='publish()'>Pubblica</button><span id=msg class=muted></span></div>")
    path = out_dir / "revisione.html"
    path.write_text(f"<!doctype html><html lang=it><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Prova di accettazione aigit</title>"
                    f"<style>{CSS}</style><body>{body}<script>{JS % json.dumps(meta, ensure_ascii=False)}</script></body></html>", encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--only", help="esegue solo i casi il cui titolo contiene questa parola")
    args = ap.parse_args()
    out = ROOT / ".acceptance" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    ctx = Ctx(out)
    fake_llm(ctx)
    setup_project(ctx)
    results = []
    try:
        for c in CASES:
            if args.only and args.only.lower() not in c["title"].lower():
                continue
            print(f"- {c['title']} ...", flush=True)
            try:
                ok, ev = c["fn"](ctx)
            except Exception as e:  # noqa: BLE001
                ok, ev = False, f"{type(e).__name__}: {e}"
            status = "skip" if ok is None else "pass" if ok else "fail"
            print(f"  {status}", flush=True)
            if status == "fail":
                print("    " + ev[:3500].replace(chr(10), chr(10) + "    "), flush=True)
            results.append({**{k: c[k] for k in ("title", "what", "verify", "human")}, "status": status, "evidence": ev, "images": ctx.images.get(c["title"], [])})
    finally:
        if ctx.gui_proc:
            ctx.gui_proc.terminate()
        if ctx.llm_srv:
            ctx.llm_srv.shutdown()
        if ctx.proxy:
            ctx.proxy.shutdown()
    p = page(results, out)
    print(f"\nPagina di revisione: {p}")
    if not args.no_open:
        webbrowser.open(p.as_uri())
    return 1 if any(r["status"] == "fail" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
