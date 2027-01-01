"""Export dei documenti di review: md, md-img, html, pdf, sarif, json, bundle.

I diagrammi Mermaid si disegnano in locale (mermaid incluso nel pacchetto + Chrome/Edge senza interfaccia):
nessun dato esce dal PC.
"""
from __future__ import annotations

import html as htmllib
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import markdown as mdlib

from .. import diffview, lang

from ..sarif import to_sarif

VENDOR = Path(__file__).resolve().parent / "vendor" / "mermaid.min.js"
BROWSERS = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
FORMATS = ("md", "md-img", "html", "pdf", "sarif", "json", "bundle")
_BLOCK = re.compile(r"```mermaid\n(.*?)\n```", re.S)


class ExportError(RuntimeError):
    pass


def find_browser(configured: str = "") -> str | None:
    if configured and Path(configured).exists():
        return configured
    for b in BROWSERS:
        if Path(b).exists():
            return b
    return shutil.which("chrome") or shutil.which("msedge") or shutil.which("chromium")


def blocks_of(md: str) -> list[str]:
    return _BLOCK.findall(md)


# ----------------------------------------------------------------------------- disegno dei diagrammi
_PAGE = """<!doctype html><meta charset="utf-8"><body>
<script type="application/json" id="data">__DATA__</script>
<pre id="out">PENDING</pre>
<script src="__MERMAID__"></script>
<script>
(async () => {
  const blocks = JSON.parse(document.getElementById('data').textContent);
  // htmlLabels:false = testo SVG nativo (niente foreignObject): l'immagine si apre in qualunque programma
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'default', htmlLabels: false,
                       flowchart: { htmlLabels: false, useMaxWidth: true }, class: { htmlLabels: false } });
  const res = [];
  for (let i = 0; i < blocks.length; i++) {
    try { const r = await mermaid.render('aigit' + i, blocks[i]); res.push({ ok: true, svg: r.svg }); }
    catch (e) { res.push({ ok: false, error: String((e && e.message) || e).slice(0, 400) }); }
  }
  document.getElementById('out').textContent = JSON.stringify(res);
})();
</script>"""


def render_svgs(blocks: list[str], browser: str | None = None) -> list[dict]:
    """[{ok, svg|error}] per ogni blocco; solleva ExportError se non c'e' un browser."""
    if not blocks:
        return []
    browser = browser or find_browser()
    if not browser:
        raise ExportError("nessun Chrome/Edge trovato per disegnare i diagrammi")
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "r.html"
        page.write_text(_PAGE.replace("__DATA__", json.dumps(blocks).replace("</", "<\\/"))
                        .replace("__MERMAID__", VENDOR.as_uri()), encoding="utf-8")
        r = subprocess.run([browser, "--headless=new", "--disable-gpu", "--allow-file-access-from-files",
                            f"--user-data-dir={tmp}/p", "--virtual-time-budget=60000", "--dump-dom", page.as_uri()],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    m = re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S)
    if not m or m.group(1).strip() == "PENDING":
        raise ExportError("il browser non ha completato il disegno dei diagrammi")
    return json.loads(htmllib.unescape(m.group(1)))


def _accessible(svg: str, label: str) -> str:
    return svg.replace("<svg", f'<svg role="img" aria-label="{htmllib.escape(label, quote=True)}"', 1)


# ----------------------------------------------------------------------------- Markdown con immagini
def to_md_img(md: str, svgs: list[dict], assets: Path, assets_rel: str) -> str:
    assets.mkdir(parents=True, exist_ok=True)
    it = iter(range(len(svgs)))

    def sub(m: re.Match) -> str:
        i = next(it)
        src = m.group(1)
        details = f"\n<details><summary>Sorgente Mermaid del diagramma {i + 1}</summary>\n\n```text\n{src}\n```\n\n</details>\n"
        if svgs[i]["ok"]:
            (assets / f"diagram-{i + 1}.svg").write_text(svgs[i]["svg"], encoding="utf-8")
            return f"![Diagramma {i + 1}]({assets_rel}/diagram-{i + 1}.svg)\n{details}"
        return f"> Diagramma {i + 1} non disegnabile ({svgs[i]['error']}); sorgente qui sotto.\n{details}"
    return _BLOCK.sub(sub, md)


# ----------------------------------------------------------------------------- HTML
_CSS = """
:root{color-scheme:light;--fg:#111827;--muted:#4b5563;--line:#d1d5db;--bg:#ffffff;--accent:#1d4ed8}
*{box-sizing:border-box}
h1,h2,h3,td,th,li,p,figcaption{overflow-wrap:anywhere}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  padding:max(16px,env(safe-area-inset-top)) max(16px,env(safe-area-inset-right)) 48px max(16px,env(safe-area-inset-left))}
main{max-width:980px;margin:0 auto}
h1{font-size:1.7rem;line-height:1.25}h2{margin-top:2.2rem;padding-bottom:.3rem;border-bottom:1px solid var(--line)}
h3{margin-top:1.6rem}
a{color:var(--accent)}
code,pre{font-family:ui-monospace,Consolas,monospace;font-size:.9em}
pre{background:#f3f4f6;border:1px solid var(--line);border-radius:6px;padding:12px;overflow-x:auto}
code{background:#f3f4f6;padding:.1em .3em;border-radius:4px}pre code{background:none;padding:0}
.table-wrap{overflow-x:auto;margin:1rem 0}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{border:1px solid var(--line);padding:6px 10px;text-align:left;vertical-align:top}
th{background:#f3f4f6}
figure.diagram{margin:1.2rem 0;padding:12px;border:1px solid var(--line);border-radius:8px;overflow-x:auto;background:#fff}
figure.diagram svg{max-width:100%;height:auto;display:block;margin:0 auto}
figcaption{color:var(--muted);font-size:.85rem;margin-top:6px}
details{margin-top:8px}summary{cursor:pointer;min-height:44px;display:flex;align-items:center;color:var(--accent)}
summary:focus-visible,a:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
@media print{body{padding:0;font-size:11pt}main{max-width:none}figure.diagram,table,pre{break-inside:avoid}
  h2,h3{break-after:avoid}details{display:none}}
"""


_DIFF = re.compile(r"(`{3,4})diff\n(.*?)\n\1\s*$", re.S | re.M)


def to_html(md: str, svgs: list[dict] | None, title: str, fallback_js: bool = False) -> str:
    blocks_of(md)
    tokens: list[str] = []
    diffs: list[str] = []

    def sub(m: re.Match) -> str:
        tokens.append(m.group(1))
        return f"\n\nAIGITDIAGRAM{len(tokens) - 1}X\n\n"
    def sub_diff(m: re.Match) -> str:
        diffs.append(m.group(2))
        return f"\n\nAIGITDIFF{len(diffs) - 1}X\n\n"
    body = mdlib.markdown(_DIFF.sub(sub_diff, _BLOCK.sub(sub, md)), extensions=["tables", "fenced_code", "sane_lists"])
    for i, src in enumerate(diffs):
        body = body.replace(f"<p>AIGITDIFF{i}X</p>", diffview.render_block(src))
    body = re.sub(r"<table>", '<div class="table-wrap"><table>', body)
    body = body.replace("</table>", "</table></div>")
    for i, src in enumerate(tokens):
        cap = f"Diagramma {i + 1}"
        if svgs and svgs[i]["ok"]:
            fig = f'<figure class="diagram">{_accessible(svgs[i]["svg"], cap)}<figcaption>{cap}</figcaption>'
        elif fallback_js:
            fig = f'<figure class="diagram"><pre class="mermaid">{htmllib.escape(src)}</pre><figcaption>{cap}</figcaption>'
        else:
            err = svgs[i]["error"] if svgs else "non disegnato"
            fig = f'<figure class="diagram"><p><strong>{cap} non disegnabile</strong> ({htmllib.escape(err)})</p>'
        fig += (f'<details><summary>Sorgente Mermaid</summary><pre><code>{htmllib.escape(src)}</code></pre>'
                f'</details></figure>')
        body = body.replace(f"<p>AIGITDIAGRAM{i}X</p>", fig)
    script = ""
    if fallback_js:
        script = (f"<script>{VENDOR.read_text(encoding='utf-8')}</script>"
                  "<script>mermaid.initialize({startOnLoad:true,securityLevel:'strict'});</script>")
    return (f'<!doctype html><html lang="it"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{htmllib.escape(title)}</title><style>{_CSS}{diffview.css()}</style><body><main>{body}</main>{script}</body></html>")


def html_to_pdf(html_path: Path, pdf_path: Path, browser: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([browser, "--headless=new", "--disable-gpu", f"--user-data-dir={tmp}/p",
                        "--no-pdf-header-footer", f"--print-to-pdf={pdf_path}", html_path.as_uri()],
                       capture_output=True, timeout=240)
    if not pdf_path.exists() or pdf_path.stat().st_size < 1000:
        raise ExportError("il browser non ha prodotto il PDF")


# ----------------------------------------------------------------------------- punto d'ingresso
def export(store, review_id: int, cfg: dict, fmt: str, out: Path | None = None) -> list[Path]:
    """Esporta una review; restituisce i file scritti. Il Markdown sorgente e' quello gia' generato."""
    from . import document
    if fmt not in FORMATS:
        raise ExportError(f"formato sconosciuto: {fmt} (validi: {', '.join(FORMATS)})")
    out_dir = Path(out) if out else store.repo / ".aigit" / "exports" / f"review-{review_id}"
    if out_dir.suffix:                       # percorso di file: si usa la sua cartella e il suo nome
        stem, out_dir = out_dir.stem, out_dir.parent
    else:
        stem = f"review-{review_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    md = lang.document(document.build(store, review_id, cfg))
    title = md.splitlines()[0].lstrip("# ").strip()
    browser = find_browser(cfg.get("report", {}).get("browser", ""))
    rows = store.finding_dicts(review_id)
    written: list[Path] = []

    def svgs_for() -> list[dict]:
        return render_svgs(blocks_of(md), browser)

    if fmt in ("md", "bundle"):
        p = out_dir / f"{stem}.md"
        p.write_text(md, encoding="utf-8")
        written.append(p)
    if fmt in ("md-img", "bundle"):
        svgs = svgs_for()
        p = out_dir / f"{stem}.img.md"           # nome distinto: non sovrascrive l'export `md`
        p.write_text(to_md_img(md, svgs, out_dir / f"{stem}_assets", f"{stem}_assets"), encoding="utf-8")
        written.append(p)
    if fmt in ("html", "pdf", "bundle"):
        try:
            svgs, fb = svgs_for(), False
        except ExportError:
            svgs, fb = None, True            # niente browser: l'HTML disegna da solo aprendolo
        html = to_html(md, svgs, title, fallback_js=fb)
        # per il solo PDF l'HTML e' un file di lavoro: non si lascia in giro e non tocca un HTML gia' esportato
        work = tempfile.TemporaryDirectory() if fmt == "pdf" else None
        hp = Path(work.name if work else out_dir) / f"{stem}.html"
        hp.write_text(html, encoding="utf-8")
        if fmt in ("html", "bundle"):
            written.append(hp)
        if fmt in ("pdf", "bundle"):
            if not browser:
                if fmt == "pdf":
                    raise ExportError("per il PDF serve Chrome o Edge")
            else:
                pp = out_dir / f"{stem}.pdf"
                html_to_pdf(hp, pp, browser)
                written.append(pp)
        if work:
            work.cleanup()
    if fmt in ("sarif", "bundle"):
        p = out_dir / f"{stem}.sarif"
        p.write_text(json.dumps(to_sarif(rows), indent=2), encoding="utf-8")
        written.append(p)
    if fmt in ("json", "bundle"):
        rv = store.db.execute("SELECT * FROM review WHERE id=?", (review_id,)).fetchone()
        p = out_dir / f"{stem}.json"
        p.write_text(json.dumps({"review": {k: rv[k] for k in rv.keys() if k != "summary"},
                                 "summary": json.loads(rv["summary"] or "{}"), "findings": rows},
                                indent=2, ensure_ascii=False), encoding="utf-8")
        written.append(p)
    if fmt == "bundle":
        z = out_dir / f"{stem}.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in written:
                zf.write(f, f.name)
            assets = out_dir / f"{stem}_assets"
            if assets.exists():
                for f in assets.iterdir():
                    zf.write(f, f"{assets.name}/{f.name}")
        written.append(z)
    return written
