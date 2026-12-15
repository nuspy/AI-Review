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
