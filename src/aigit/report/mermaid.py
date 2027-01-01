"""Generatori di diagrammi Mermaid. Regole: id sicuri (mai parole riservate), etichette sempre tra virgolette,
la gravita' e' sempre anche scritta nell'etichetta (il colore da solo non basta), numero di nodi limitato."""
from __future__ import annotations

import json
import re
from collections import defaultdict

# colori delle fette (testo bianco sopra): stessa scala delle classDef dei diagrammi
SEV_PIE = {4: "#7f1d1d", 3: "#dc2626", 2: "#b45309", 1: "#0369a1", 0: "#4b5563"}
SEV_NAMES = {0: "info", 1: "bassa", 2: "media", 3: "alta", 4: "critica"}
# classDef: colore + (nel testo del nodo) etichetta con la gravita'
CLASSDEFS = """  classDef sev4 fill:#7f1d1d,color:#ffffff,stroke:#450a0a
  classDef sev3 fill:#dc2626,color:#ffffff,stroke:#7f1d1d
  classDef sev2 fill:#f59e0b,color:#111827,stroke:#92400e
  classDef sev1 fill:#7dd3fc,color:#0c4a6e,stroke:#0369a1
  classDef ok fill:#f3f4f6,color:#111827,stroke:#9ca3af
  classDef skipped fill:#e5e7eb,color:#4b5563,stroke:#9ca3af,stroke-dasharray:4 3
  classDef changed stroke-width:4px"""


def esc(text: object, limit: int = 60) -> str:
    """Testo sicuro per un'etichetta tra virgolette."""
    s = re.sub(r"\s+", " ", str(text)).strip()
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    return s.replace('"', "'").replace("[", "(").replace("]", ")").replace("{", "(").replace("}", ")") \
            .replace("<", "‹").replace(">", "›").replace("|", "/").replace("`", "'")


class Ids:
    """id progressivi (n0, n1...) per chiave: niente collisioni ne' parole riservate come `end`."""
    def __init__(self, prefix: str = "n"):
        self.prefix, self.map = prefix, {}

    def __call__(self, key: str) -> str:
        if key not in self.map:
            self.map[key] = f"{self.prefix}{len(self.map)}"
        return self.map[key]


def sev_class(sev: int | None) -> str:
    return "ok" if sev is None else f"sev{max(1, sev)}" if sev >= 1 else "ok"


def sev_tag(count: int, sev: int | None) -> str:
    return "" if not count else f" ⚠ {count} ({SEV_NAMES[sev or 0]})"


def _summary(findings: list[dict]) -> dict[str, tuple[int, int]]:
    """file -> (numero di finding aperti, gravita' massima)."""
    out: dict[str, tuple[int, int]] = {}
    for f in findings:
        if f["status"] != "open" or not f["file"]:
            continue
        n, m = out.get(f["file"], (0, 0))
        out[f["file"]] = (n + 1, max(m, f["severity"]))
    return out


# ------------------------------------------------------------------ architettura / dipendenze
def neighborhood(changed: set[str], graph: dict[str, set[str]], rev: dict[str, set[str]], depth: int = 1) -> set[str]:
    """File cambiati (presenti nel grafo) + vicini diretti a `depth` salti."""
    keep = {c for c in changed if c in graph}
    frontier = set(keep)
    for _ in range(depth):
        nxt: set[str] = set()
        for f in frontier:
            nxt |= graph.get(f, set()) | rev.get(f, set())
        frontier = nxt - keep
        keep |= nxt
    return keep


def dependency_graph(changed: set[str], graph: dict[str, set[str]], rev: dict[str, set[str]],
                     findings: list[dict], depth: int = 1, max_nodes: int = 30) -> tuple[str, str]:
    """(codice mermaid, nota). File cambiati + vicini a `depth`; oltre `max_nodes` collassa per cartella."""
    keep = neighborhood(changed, graph, rev, depth)
    if not keep:
        return "", "nessun file cambiato con linguaggio supportato dal grafo (Python, JS/TS, Java per ora)"
    summ = _summary(findings)
    note = ""
    if len(keep) > max_nodes:
        return _folder_graph(keep, changed, graph, summ), \
            f"{len(keep)} file coinvolti: vista raggruppata per cartella (limite {max_nodes} nodi)"
    ids = Ids("f")
    by_dir: dict[str, list[str]] = defaultdict(list)
    for f in sorted(keep):
        by_dir[f.rsplit("/", 1)[0] if "/" in f else "."].append(f)
    lines = ["flowchart LR"]
    for i, (d, fs) in enumerate(sorted(by_dir.items())):
        lines.append(f'  subgraph d{i}["{esc(d)}"]')
        for f in fs:
            n, sev = summ.get(f, (0, None))
            name = f.rsplit("/", 1)[-1]
            lines.append(f'    {ids(f)}["{esc(name)}{sev_tag(n, sev)}"]')
        lines.append("  end")
    for f in sorted(keep):
        for t in sorted(graph.get(f, set()) & keep):
            lines.append(f"  {ids(f)} --> {ids(t)}")
    lines.append(CLASSDEFS)
    for f in sorted(keep):
        n, sev = summ.get(f, (0, None))
        cls = sev_class(sev if n else None)
        lines.append(f"  class {ids(f)} {cls}")
        if f in changed:
            lines.append(f"  class {ids(f)} changed")
    return "\n".join(lines), note or "bordo spesso = file cambiato in questa review; freccia = «importa»"


def _folder_graph(keep: set[str], changed: set[str], graph: dict[str, set[str]], summ: dict) -> str:
    ids = Ids("d")
    folder = lambda f: f.rsplit("/", 1)[0] if "/" in f else "."
    agg: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])      # cartella -> [file, finding, gravita' max]
    edges: dict[tuple[str, str], int] = defaultdict(int)
    chg: set[str] = set()
    for f in keep:
        a = agg[folder(f)]
        a[0] += 1
        n, sev = summ.get(f, (0, 0))
        a[1] += n
        a[2] = max(a[2], sev)
        if f in changed:
            chg.add(folder(f))
        for t in graph.get(f, set()) & keep:
            if folder(t) != folder(f):
                edges[(folder(f), folder(t))] += 1
    lines = ["flowchart LR"]
    for d, (nf, nfind, sev) in sorted(agg.items()):
        lines.append(f'  {ids(d)}["{esc(d)} · {nf} file{sev_tag(nfind, sev)}"]')
    for (a, b), w in sorted(edges.items()):
        lines.append(f'  {ids(a)} -->|{w}| {ids(b)}')
    lines.append(CLASSDEFS)
    for d, (_, nfind, sev) in agg.items():
        lines.append(f"  class {ids(d)} {sev_class(sev if nfind else None)}")
        if d in chg:
            lines.append(f"  class {ids(d)} changed")
    return "\n".join(lines)


# ------------------------------------------------------------------ classi e pattern
def class_diagram(classes: list[dict], max_classes: int = 25) -> str:
    if not classes:
        return ""
    classes = classes[:max_classes]
    names = {c["name"] for c in classes}
    lines = ["classDiagram"]
    for c in classes:
        lines.append(f"  class {c['name']} {{")
        if c["abstract"]:
            lines.append("    <<abstract>>")
        for m in c["methods"][:8]:
            lines.append(f"    +{re.sub(r'[^A-Za-z0-9_]', '_', m)}()")
        if len(c["methods"]) > 8:
            lines.append(f"    +… altri {len(c['methods']) - 8}")
        lines.append("  }")
    for c in classes:
        for b in c["bases"]:
            base = b.split("[")[0].split(".")[-1]
            if base in names:
                lines.append(f"  {base} <|-- {c['name']}")
    return "\n".join(lines)


def pattern_diagram(pattern: dict, which: str) -> str:
    """Disegna `prima` o `dopo` di un pattern riconosciuto dalla lente LLM.
    Contratto: pattern[which] = {"classes": [{"name","stereotype","methods":[..]}], "relations": [["A","<|--","B"]]}"""
    spec = pattern.get(which)
    spec = spec if isinstance(spec, dict) else {}
    classes = [c for c in spec.get("classes") or [] if isinstance(c, dict) and isinstance(c.get("name"), str)]
    if not classes:
        return ""
    lines = ["classDiagram"]
    for c in classes:
        n = re.sub(r"[^A-Za-z0-9_]", "_", c["name"])
        lines.append(f"  class {n} {{")
        if c.get("stereotype"):
            lines.append(f"    <<{re.sub(r'[^A-Za-z0-9_ ]', '', str(c['stereotype']))}>>")
        for m in (c.get("methods") or [])[:8]:
            lines.append(f"    +{re.sub(r'[^A-Za-z0-9_]', '_', str(m))}()")
        lines.append("  }")
    for r in spec.get("relations") or []:                    # written by the model: one with a piece too many or too few is left out
        if not isinstance(r, (list, tuple)) or len(r) < 3 or not all(isinstance(x, str) for x in r[:3]):
            continue
        a, rel, b = r[:3]
        if rel in ("<|--", "--|>", "*--", "o--", "-->", "..>", "..|>", "--"):
            lines.append(f"  {re.sub(r'[^A-Za-z0-9_]', '_', a)} {rel} {re.sub(r'[^A-Za-z0-9_]', '_', b)}")
    return "\n".join(lines)


# ------------------------------------------------------------------ librerie
def libraries_graph(dep_items: list[dict], max_clean: int = 12) -> str:
    if not dep_items:
        return ""
    ids = Ids("l")
    lines = ["flowchart LR"]
    bad = [d for d in dep_items if d["status"] == "vulnerable"]
    unk = [d for d in dep_items if d["status"] in ("unverified", "error")]
    ok = [d for d in dep_items if d["status"] == "clean"]
    manifests = sorted({d["file"] for d in bad + unk + ok})
    for m in manifests:
        lines.append(f'  {ids("M" + m)}[["{esc(m)}"]]')
    cls: dict[str, str] = {}
    for d in bad:
        k = f"{d['ecosystem']}|{d['name']}|{d['version']}"
        sev = max((v.get("effective", v["severity"]) for v in d["vulns"]), default=0)
        flag = " · KEV: sfruttata" if any(v.get("kev") for v in d["vulns"]) else ""
        lines.append(f'  {ids(k)}["{esc(d["name"] + "@" + d["version"], 50)} ⚠ {len(d["vulns"])} advisory '
                     f'({SEV_NAMES[sev]}){flag}"]')
        lines.append(f'  {ids("M" + d["file"])} --> {ids(k)}')
        cls[ids(k)] = sev_class(sev)
    for d in unk:
        k = f"{d['ecosystem']}|{d['name']}|{d['version']}|u"
        lines.append(f'  {ids(k)}["{esc(d["name"] + "@" + (d["version"] or "?"), 50)} · non verificabile"]')
        lines.append(f'  {ids("M" + d["file"])} --> {ids(k)}')
        cls[ids(k)] = "skipped"
    if ok:
        per: dict[str, int] = defaultdict(int)
        for d in ok:
            per[d["file"]] += 1
        for f, n in sorted(per.items()):
            k = f"ok|{f}"
            lines.append(f'  {ids(k)}["{n} librerie senza problemi noti"]')
            lines.append(f'  {ids("M" + f)} --> {ids(k)}')
            cls[ids(k)] = "ok"
    lines.append(CLASSDEFS)
    for n, c in cls.items():
        lines.append(f"  class {n} {c}")
    return "\n".join(lines)


# ------------------------------------------------------------------ flusso della review e torta
def process_flow(steps: list[dict]) -> str:
    """steps: [{label, state: ok|skipped|error|blocked, detail}] in sequenza."""
    lines = ["flowchart TD"]
    prev = None
    cls = []
    for i, s in enumerate(steps):
        nid = f"s{i}"
        detail = f"<br/>{esc(s['detail'], 70)}" if s.get("detail") else ""
        lines.append(f'  {nid}["{esc(s["label"], 50)}{detail}"]')
        if prev:
            lines.append(f"  {prev} --> {nid}")
        prev = nid
        cls.append((nid, {"ok": "ok", "skipped": "skipped", "error": "sev3", "blocked": "sev4"}.get(s["state"], "ok")))
    lines.append(CLASSDEFS)
    lines += [f"  class {n} {c}" for n, c in cls]
    return "\n".join(lines)


def severity_pie(findings: list[dict]) -> str:
    counts = defaultdict(int)
    for f in findings:
        if f["status"] == "open":
            counts[f["severity"]] += 1
    if not counts:
        return ""
    # mermaid ordina le fette per valore decrescente: i colori pieN vanno dati in quello stesso ordine
    order = sorted(counts, key=lambda s: (-counts[s], -s))
    theme = {f"pie{i + 1}": SEV_PIE[s] for i, s in enumerate(order)}
    theme.update({"pieSectionTextColor": "#ffffff", "pieStrokeColor": "#ffffff", "pieOuterStrokeWidth": "1px", "pieOpacity": "1"})
    init = json.dumps({"theme": "base", "themeVariables": theme})
    lines = [f"%%{{init: {init}}}%%", "pie showData", "  title Problemi aperti per gravità"]
    for sev in order:
        lines.append(f'  "{SEV_NAMES[sev]}" : {counts[sev]}')
    return "\n".join(lines)


# ------------------------------------------------------------------ vicinato di un problema
def finding_neighborhood(file: str, graph: dict[str, set[str]], rev: dict[str, set[str]],
                         label: str, sev: int, cap: int = 8) -> str:
    if file not in graph:
        return ""
    ids = Ids("x")
    uses = sorted(graph.get(file, set()))[:cap]
    used_by = sorted(rev.get(file, set()))[:cap]
    lines = ["flowchart LR", f'  {ids(file)}["{esc(file.rsplit("/", 1)[-1])} ⚠ {esc(label, 40)} ({SEV_NAMES[sev]})"]']
    for u in used_by:
        lines.append(f'  {ids(u)}["{esc(u.rsplit("/", 1)[-1])}"] --> {ids(file)}')
    for u in uses:
        lines.append(f'  {ids(file)} --> {ids(u)}["{esc(u.rsplit("/", 1)[-1])}"]')
    extra = (len(graph.get(file, set())) - len(uses)) + (len(rev.get(file, set())) - len(used_by))
    if extra > 0:
        lines.append(f'  {ids("…")}["… altri {extra} collegamenti"] -.-> {ids(file)}')
    lines.append(CLASSDEFS)
    lines.append(f"  class {ids(file)} {sev_class(sev)}")
    lines.append(f"  class {ids(file)} changed")
    return "\n".join(lines)
