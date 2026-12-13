"""Verifica che i blocchi ```mermaid di uno o piu' report Markdown si renderizzino davvero.

Usa la libreria mermaid installata in locale (node_modules) dentro Chrome/Edge senza interfaccia: nessuna rete.
Uso: python check.py report.md [altri.md ...]      exit code 1 se qualche diagramma non si disegna.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MERMAID = HERE / "node_modules" / "mermaid" / "dist" / "mermaid.min.js"
BROWSERS = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

PAGE = """<!doctype html><meta charset="utf-8"><body>
<script type="application/json" id="data">__DATA__</script>
<pre id="out">PENDING</pre>
<script src="__MERMAID__"></script>
<script>
(async () => {
  const blocks = JSON.parse(document.getElementById('data').textContent);
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' });
  const res = [];
  for (let i = 0; i < blocks.length; i++) {
    try { await mermaid.parse(blocks[i]); await mermaid.render('g' + i, blocks[i]); res.push({ i, ok: true }); }
    catch (e) { res.push({ i, ok: false, error: String((e && e.message) || e).slice(0, 400) }); }
  }
  document.getElementById('out').textContent = JSON.stringify(res);
})();
</script>"""


def blocks_of(md: str) -> list[str]:
    return re.findall(r"```mermaid\n(.*?)\n```", md, re.S)


def check(blocks: list[str]) -> list[dict]:
    browser = next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        raise SystemExit("nessun Chrome/Edge trovato")
    if not MERMAID.exists():
        raise SystemExit("mermaid non installato: npm install nella cartella tools/mermaid-check")
    data = json.dumps(blocks).replace("</", "<\\/")
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "check.html"
        page.write_text(PAGE.replace("__DATA__", data).replace("__MERMAID__", MERMAID.as_uri()), encoding="utf-8")
        r = subprocess.run([browser, "--headless=new", "--disable-gpu", "--allow-file-access-from-files",
                            f"--user-data-dir={tmp}/profile", "--virtual-time-budget=60000", "--dump-dom",
                            page.as_uri()], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=180)
    m = re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S)
    if not m or m.group(1).strip() == "PENDING":
        raise SystemExit("il browser non ha completato il rendering:\n" + r.stderr[-500:])
    import html
    return json.loads(html.unescape(m.group(1)))


def main(argv: list[str]) -> int:
    bad = 0
    for path in argv:
        blocks = blocks_of(Path(path).read_text(encoding="utf-8"))
        results = check(blocks) if blocks else []
        for r in results:
            if not r["ok"]:
                bad += 1
                print(f"{path}: diagramma #{r['i'] + 1} NON valido: {r['error']}")
                print("   " + blocks[r["i"]].splitlines()[0])
        print(f"{path}: {sum(r['ok'] for r in results)}/{len(blocks)} diagrammi si renderizzano")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
