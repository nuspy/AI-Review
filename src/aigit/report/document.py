"""Documento di review in Markdown con diagrammi Mermaid: trovato, fatto, cambiato, NON cambiato."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from .. import gitutil, lang
from . import imports, mermaid
from .mermaid import SEV_NAMES

STATUS_WHY = {
    "false_positive": "segnato come falso positivo",
    "accepted": "rischio accettato",
    "deferred": "rinviato (debito)",
    "fixed": "corretto",
}


def _fence(code: str) -> str:
    return f"```mermaid\n{code}\n```\n" if code else ""


def _when(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else "-"


def _table(head: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return ""
    esc = lambda c: str(c).replace("|", "\\|").replace("\n", " ")
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] +
                     ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows]) + "\n"


def _reason(f: dict, note: str) -> str:
    base = _reason_base(f, note)
    tri = (f.get("extra") or {}).get("llm_triage")
    if tri and tri.get("verdict") == "false_positive":
        base += f"; il triage LLM lo ritiene un probabile falso positivo: {tri.get('reason', '')[:120]}"
    return base


def _rule(r: dict) -> str:
    conf = f" (conf. {r['confidence']:.2f})" if r["source"].startswith("llm:") else ""
    return f"{r['source']}:{r['rule_id']}{conf}"


def _state(r: dict) -> str:
    tri = (r.get("extra") or {}).get("llm_triage")
    return r["status"] + (" · LLM: probabile falso positivo" if tri and tri.get("verdict") == "false_positive" else "")


def _reason_base(f: dict, note: str) -> str:
    if f["status"] != "open":
        base = STATUS_WHY.get(f["status"], f["status"])
        return f"{base}: {note}" if note else base
    if f["blocking"]:
        return "da correggere prima del push (blocca)"
    if not f["on_changed_line"]:
        return "preesistente: non introdotto da questo push"
    return "sotto la soglia di blocco (passabile)"


def _snippet(repo: Path, f: dict, ctx: int) -> str:
    if not f["file"] or not f["line_start"]:
        return ""
    try:
        lines = (repo / f["file"]).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    a, b = max(1, f["line_start"] - ctx), min(len(lines), (f["line_end"] or f["line_start"]) + ctx)
    body = "\n".join(f"{n:>4}{'>' if f['line_start'] <= n <= (f['line_end'] or f['line_start']) else ' '} {lines[n - 1]}"
                     for n in range(a, b + 1))
    return f"```\n{body}\n```\n"


_VERIF = {"verified": "verificata", "partial": "verificata in parte", "unverified": "non verificata", "failed": "FALLITA"}
_MARK = {True: "ok", False: "NO", None: "--"}


def _fix_block(w, fx) -> None:
    """La correzione proposta come diff in stile GitHub (GitHub colora da solo i blocchi ```diff), con i comandi per usarla."""
    import json
    files = json.loads(fx["files"])
    w(f"**Correzione proposta** #{fx['id']}: {_VERIF.get(fx['verification'], fx['verification'])}, "
      f"stato {fx['status']}, {len(files)} file ({', '.join(f'`{f}`' for f in files)}). {fx['explanation']}\n")
    for ck in json.loads(fx["checks"]):
        w(f"- [{_MARK[ck['ok']]}] {ck['name']}: {ck['detail']}")
    diff = (fx["diff"] or "").rstrip()
    if diff:
        fence = "````" if "```" in diff else "```"
        w(f"\n{fence}diff\n{diff}\n{fence}\n")
    w(f"Comandi: `aigit fix show {fx['id']}` (rivedere) · `aigit fix apply {fx['id']}` (sostituire nel progetto, nessun commit) · "
      f"`aigit fix apply {fx['id']} --file <percorso>` (solo un file) · `aigit fix discard {fx['id']}` (scartare) · "
      f"nella GUI, per modificarla a mano riga per riga: `aigit gui --open fix/{fx['id']}`.\n")


def build(store, review_id: int, cfg: dict) -> str:
    repo = store.repo
    rcfg = cfg.get("report", {})
    rv = store.db.execute("SELECT * FROM review WHERE id=?", (review_id,)).fetchone()
    s = json.loads(rv["summary"] or "{}")
    rows = store.finding_dicts(review_id)
    scope = s.get("scope", {})
    changed = set(scope.get("files", []))
    notes = {r["fingerprint"]: (store.db.execute("SELECT note FROM finding_state WHERE fingerprint=?",
                                                  (r["fingerprint"],)).fetchone() or {"note": ""})["note"]
             for r in rows if r["status"] != "open"}
    blocked = bool(rv["blocked"])
    opened = [r for r in rows if r["status"] == "open"]
    blocking = [r for r in rows if r["blocking"]]
    out: list[str] = []
    w = out.append

    # --- testata e sintesi
    w(f"# Review #{review_id} — {scope.get('label', rv['scope'])}\n")
    w(_table(["Dato", "Valore"], [
        ["Esito", "**BLOCCATO**: ci sono problemi da correggere" if blocked else "**OK**: nessun problema bloccante"],
        ["Data", f"{_when(rv['started'])} (durata {max(0, int((rv['finished'] or rv['started']) - rv['started']))} s)"],
        ["Ramo / commit", f"{s.get('branch', '-')} / {str(s.get('head', '-'))[:10]}"],
        ["Intervallo", f"`{rv['ref_range']}`" if rv["ref_range"] else "-"],
        ["File nello scope", len(changed)],
        ["Linguaggi", ", ".join(s.get("languages", [])) or "-"],
    ]))
    sev_rows = [[SEV_NAMES[v], sum(1 for r in opened if r["severity"] == v),
                 sum(1 for r in blocking if r["severity"] == v)] for v in (4, 3, 2, 1, 0)]
    w("## In sintesi\n")
    w(f"- Problemi aperti: **{len(opened)}**, di cui **{len(blocking)} bloccanti**.")
    w(f"- Problemi non aperti (falsi positivi, rischi accettati, rinviati): {len(rows) - len(opened)}.")
    w("- aigit **non ha modificato nessun file** del tuo codice: le correzioni sono solo proposte e si applicano con la tua approvazione.\n")
    w(_table(["Gravità", "Aperti", "Bloccanti"], [[a, b, c] for a, b, c in sev_rows if b or c]))
    w(_fence(mermaid.severity_pie(rows)))

    # --- cosa è stato fatto
    w("## Cosa è stato fatto\n")
    steps = [{"label": f"Scope: {scope.get('label', rv['scope'])}", "state": "ok", "detail": f"{len(changed)} file"},
             {"label": "Rilevamento linguaggi", "state": "ok", "detail": ", ".join(s.get("languages", [])) or "nessuno"}]
    arows = []
    for name, a in s.get("analyzers", {}).items():
        st = a["state"] if isinstance(a, dict) else a
        st = {"assente": "skipped", "errore": "error"}.get(st, st)
        n = a.get("findings", 0) if isinstance(a, dict) else 0
        reason = a.get("reason", "") if isinstance(a, dict) else ""
        label = {"ok": "eseguito", "skipped": "saltato", "error": "in errore"}[st]
        arows.append([name, label, n, reason])
        steps.append({"label": f"Analizzatore {name}", "state": st,
                      "detail": f"{n} finding" if st == "ok" else (reason[:60] or label)})
    d = s.get("deps") or {}
    if d:
        steps.append({"label": "Librerie", "state": "ok",
                      "detail": f"{d.get('total', 0)} controllate, {d.get('vulnerable', 0)} vulnerabili, "
                                f"{d.get('from_cache', 0)} da stato salvato"})
    lm = s.get("llm") or {}
    if lm.get("enabled"):
        g = lm.get("gateway", {})
        if lm.get("triaged") or lm.get("triage_false_positive"):
            steps.append({"label": "Triage LLM dei risultati statici", "state": "ok",
                          "detail": f"{lm['triaged']} giudicati, {lm['triage_false_positive']} probabili falsi positivi"})
        steps.append({"label": "Lenti LLM: " + ", ".join(lm.get("lenses", [])), "state": "ok",
                      "detail": f"{lm['units']} unità, {g.get('calls', 0)} chiamate ({g.get('cached', 0)} da cache), "
                                f"{lm['findings']} finding"})
        if lm.get("judged"):
            steps.append({"label": "Giudice (seconda passata)", "state": "ok",
                          "detail": f"{lm['judged']} verificati, {lm['refuted']} smentiti"})
    elif lm.get("skipped"):
        steps.append({"label": "Controllo LLM", "state": "skipped", "detail": str(lm["skipped"])[:70]})
    marked = sum(1 for r in rows if r["status"] != "open")
    steps.append({"label": "Stato per fingerprint", "state": "ok", "detail": f"{marked} già segnati dall'utente"})
    steps.append({"label": "Gate", "state": "blocked" if blocked else "ok",
                  "detail": f"{len(blocking)} bloccanti → {'BLOCCATO' if blocked else 'ok'}"})
    w(_table(["Analizzatore", "Esito", "Finding", "Nota"], arows))
    if d:
        w(f"\nLibrerie: {d.get('total', 0)} controllate; {d.get('from_cache', 0)} con stato già salvato "
          f"(non riverificate), {d.get('total', 0) - d.get('from_cache', 0)} verificate ora online; "
          f"{d.get('unverified', 0)} non verificabili.\n")
    if lm.get("enabled"):
        g = lm.get("gateway", {})
        where = "in locale" if lm.get("local") else "NEL CLOUD (consenso dato in configurazione)"
        w(f"\nControllo LLM {where}: modello `{lm.get('provider')}`, modalità **{lm.get('mode')}** "
          f"({'i finding LLM possono bloccare' if lm.get('mode') == 'blocking' else 'i finding LLM sono solo consigli e non bloccano'}). "
          f"{lm['units']} unità di codice ({lm.get('units_dropped', 0)} escluse per il limite), "
          f"{g.get('calls', 0)} chiamate di cui {g.get('cached', 0)} dalla cache, "
          f"{g.get('prompt_tokens', 0)} token in ingresso e {g.get('completion_tokens', 0)} in uscita. "
          f"Segreti rimossi prima dell'invio: {lm.get('redactions', 0)}; file sensibili non inviati: {lm.get('skipped_files', 0)}.\n")
        pl = lm.get("plan")
        if pl:
            how = "rifatta ora" if pl.get("replanned") else "dal piano salvato, `reviews.md` non e' cambiato"
            w(f"Specifiche del team (`reviews.md`): {len(pl['steps'])} sessioni di revisione separate ({how}"
              f"{', senza modello: divisione per titoli' if pl.get('source') == 'fallback' else ''}): "
              + "; ".join(pl["steps"]) + "."
              + (f" Richieste non verificabili leggendo il codice: {pl['ignored']}." if pl.get("ignored") else "")
              + (f" {pl['note']}." if pl.get("note") else "")
              + (" **Il file e' stato troncato** (`spec.max_chars`)." if pl.get("truncated") else "") + "\n")
        if lm.get("budget_exhausted"):
            w("**Attenzione:** raggiunto il limite di chiamate (`llm.max_calls`): parte del codice non è stata riesaminata.\n")
        if lm.get("unreachable"):
            w(f"**Attenzione:** il modello è diventato irraggiungibile ({str(lm['unreachable'])[:120]}): controllo LLM interrotto.\n")
        if lm.get("units_failed"):
            w(f"**Attenzione:** {lm['units_failed']} pezzi di codice non letti per un errore: {'; '.join(lm.get('errors') or [])[:400]}\n")
    elif lm.get("skipped"):
        w(f"\nControllo LLM non eseguito: {lm['skipped']}\n")
    w(_fence(mermaid.process_flow(steps)))

    # --- cosa è stato trovato
    w("## Cosa è stato trovato\n")
    if not rows:
        w("Nessun problema trovato.\n")
    cats: dict[str, int] = {}
    for r in opened:
        cats[r["category"]] = cats.get(r["category"], 0) + 1
    if cats:
        w(_table(["Categoria", "Aperti"], sorted(([k, v] for k, v in cats.items()), key=lambda x: -x[1])))
    w(_table(["Gravità", "Dove", "Regola", "Cosa", "Stato"],
             [[SEV_NAMES[r["severity"]] + (" ⛔" if r["blocking"] else ""),
               f"{r['file']}:{r['line_start']}" if r["line_start"] else r["file"],
               _rule(r), r["message"][:140], _state(r)] for r in rows[:100]]))
    if len(rows) > 100:
        w(f"\n(mostrati i primi 100 di {len(rows)}; l'elenco completo è nella GUI e con `aigit findings`)\n")

    # --- ticket
    tk = s.get("tickets") or {}
    if tk.get("enabled") and (tk.get("keys") or tk.get("notes")):
        w("## Ticket\n")
        if tk.get("keys"):
            w(_table(["Ticket", "Stato", "Titolo", "Letto da"],
                     [[k, v.get("status", "-"), v.get("summary", "-"), v.get("source", "-")] for k, v in tk.get("issues", {}).items()]
                     or [[k, "-", "-", "-"] for k in tk["keys"]]))
        stat = {"satisfied": "soddisfatto", "partial": "in parte", "unsatisfied": "NON soddisfatto", "unverifiable": "non verificabile"}
        for k, c in tk.get("criteria", {}).items():
            results = {r["id"]: r for r in c.get("results", [])}
            w(f"### Criteri di {k} ({c.get('origin', '-')})\n")
            w(_table(["Criterio", "Testo", "Esito", "Dove"],
                     [[i["id"], i["text"], stat.get(results.get(i["id"], {}).get("status", ""), "non giudicato"),
                       ", ".join(f"{e['file']}:{e['line']}" for e in results.get(i["id"], {}).get("evidence", []))]
                      for i in c.get("items", [])]))
            if c.get("out_of_scope"):
                w("Modifiche che nessun criterio spiega: " + "; ".join(f"`{o['file']}` ({o['why']})" for o in c["out_of_scope"]) + "\n")
        for n in tk.get("notes", []):
            w(f"- {n}")
        if tk.get("planned_actions"):
            w(f"\n{len(tk['planned_actions'])} azioni sui ticket aspettano la tua approvazione: `aigit ticket actions`, poi `aigit ticket approve <id>` "
              f"e `aigit ticket run`. Finche' non approvi, aigit non scrive nulla sul sistema di ticket.\n")

    # --- cosa è stato cambiato
    w("## Cosa è stato cambiato\n")
    w("**Nel codice del push** (differenze analizzate):\n")
    rng = rv["ref_range"]
    try:
        if scope.get("kind") == "staged":
            stat = gitutil.git(repo, "diff", "--cached", "--numstat")
            commits = ""
        elif rng:
            stat = gitutil.git(repo, "diff", "--numstat", *gitutil._revs(rng))
            commits = gitutil.commits(repo, rng)
        else:
            stat, commits = "", ""
    except RuntimeError:
        stat, commits = "", ""
    if commits:
        w("Commit inclusi:\n")
        w("\n".join(f"- `{c}`" for c in commits.splitlines()[:30]) + "\n")
    srows = []
    for line in stat.splitlines():
        a, b, f = (line.split("\t") + ["", "", ""])[:3]
        srows.append([f, f"+{a}", f"−{b}"])
    w(_table(["File", "Righe aggiunte", "Righe tolte"], srows[:80]) or "Questa review non analizza una differenza (scope «tutto/cartella/modulo»).\n")
    w("\n**Correzioni applicate da aigit:** nessuna. aigit non scrive nel tuo codice senza approvazione.\n")

    # --- cosa NON è stato cambiato
    w("## Cosa NON è stato cambiato\n")
    left = [r for r in rows if r["severity"] >= 0]
    w(_table(["Gravità", "Dove", "Cosa", "Perché è rimasto"],
             [[SEV_NAMES[r["severity"]], f"{r['file']}:{r['line_start']}" if r["line_start"] else r["file"],
               r["message"][:100], _reason(r, notes.get(r["fingerprint"], ""))] for r in left[:100]])
      or "Niente: non ci sono problemi in lista.\n")
    skipped = [(n, a) for n, a in s.get("analyzers", {}).items() if isinstance(a, dict) and a["state"] != "ok"]
    if skipped:
        w("\n**Controlli non eseguiti** (quindi ciò che avrebbero verificato non è coperto):\n")
        w("\n".join(f"- {n}: {a.get('reason') or a['state']}" for n, a in skipped) + "\n")
    unv = [i for i in s.get("deps", {}).get("items", []) if i["status"] in ("unverified", "error")]
    if unv:
        w("\n**Librerie non verificabili:**\n")
        w("\n".join(f"- {i['name']}@{i['version'] or '?'} ({i['file']})" for i in unv[:30]) + "\n")

    # --- diagrammi
    w("## Diagrammi\n")
    graph = rev = None
    try:
        tracked = gitutil.tracked_files(repo)
        graph = imports.build_graph(repo, tracked, cfg["paths"]["exclude"])
        rev = imports.importers(graph)
    except Exception as e:  # il report non deve mai rompere la review
        w(f"_Grafo del codice non disponibile: {type(e).__name__}._\n")
    if graph is not None:
        code, note = mermaid.dependency_graph(changed, graph, rev, rows, int(rcfg.get("depth", 1)),
                                              int(rcfg.get("max_nodes", 30)))
        w("### Architettura e dipendenze del codice\n")
        w(f"{note}. Il grafo è letto dall'albero di lavoro, non dal commit esatto. Le etichette riportano "
          f"la gravità: il colore da solo non basta.\n")
        w(_fence(code) or "_Nessun diagramma: " + note + "._\n")
        near = mermaid.neighborhood(changed, graph, rev, int(rcfg.get("depth", 1)))
        classes = [c for f in sorted(near) for c in (imports.py_classes(repo, f) if f.endswith(".py") else imports.ts_classes(repo, f))]
        cd = mermaid.class_diagram(classes)
        if cd:
            w("### Classi e relazioni (file cambiati e loro vicini)\n")
            w(_fence(cd))
        pats = [r for r in rows if r["extra"].get("pattern")]
        for r in pats:
            p = r["extra"]["pattern"]
            w(f"### Pattern: {p.get('nome', r['rule_id'])} — {r['file']}\n")
            w(p.get("spiegazione", "") + "\n")
            for which, title in (("prima", "Prima"), ("dopo", "Dopo (proposta)")):
                pd = mermaid.pattern_diagram(p, which)
                if pd:
                    w(f"**{title}**\n")
                    w(_fence(pd))
    lib = mermaid.libraries_graph(s.get("deps", {}).get("items", []))
    if lib:
        w("### Librerie e vulnerabilità\n")
        w(_fence(lib))

    # --- dettaglio dei bloccanti
    if blocking:
        w("## Dettaglio dei problemi bloccanti\n")
        for r in blocking[:10]:
            w(f"### {r['rule_id']} — {r['file']}{(':' + str(r['line_start'])) if r['line_start'] else ''}\n")
            w(f"**Gravità:** {SEV_NAMES[r['severity']]} · **Fonte:** {r['source']} · **Id:** `{r['fingerprint'][:8]}`\n")
            w(r["message"] + "\n")
            w(_snippet(repo, r, int(rcfg.get("snippet_lines", 3))))
            if graph is not None:
                nb = mermaid.finding_neighborhood(r["file"], graph, rev, r["rule_id"], r["severity"])
                if nb:
                    w("Collegamenti del file (chi lo usa / cosa usa):\n")
                    w(_fence(nb))
            sugg = r["extra"].get("suggestion") or ""
            tri, jud = r["extra"].get("llm_triage"), r["extra"].get("judge")
            if r["source"].startswith("llm:"):
                w(f"_Rilevato dalla lente «{r['extra'].get('lens')}» con confidenza {r['confidence']:.2f}"
                  + (f"; giudice: {jud['verdict']} — {jud['reason']}" if jud else "") + "._\n")
            if tri:
                w(f"_Triage LLM: {tri['verdict']} (confidenza {tri['confidence']:.2f}) — {tri['reason']}_\n")
            fx = store.latest_fix(r["fingerprint"])
            if fx:
                _fix_block(w, fx)
            else:
                fix = r["extra"].get("fix") or ({"spiegazione": sugg} if sugg else None)
                w("**Correzione proposta:** " + (fix.get("spiegazione", "vedi diff nella GUI") if fix else
                  "non ancora generata.") + f" Per generarne una con il modello: `aigit fix propose {r['fingerprint'][:8]}`.\n")
        if len(blocking) > 10:
            w(f"_(altri {len(blocking) - 10} bloccanti nella GUI)_\n")

    tips = [r for r in opened if r["extra"].get("suggestion") and not r["blocking"]]
    if tips:
        w("## Suggerimenti di miglioramento (non bloccanti)\n")
        for r in tips[:20]:
            where = f"{r['file']}:{r['line_start']}" if r["line_start"] else r["file"]
            w(f"- **{where}** ({SEV_NAMES[r['severity']]}, {r['source']}): {r['message'][:160]}  \n  → {r['extra']['suggestion'][:300]}")
        w("")
    w("## Come ricontrollare\n")
    w("```\n"
      "aigit findings --status open            # elenco dei problemi aperti\n"
      "aigit mark <id> false-positive --note \"motivo\"   # segna un falso positivo (resta in lista, non blocca)\n"
      "aigit deps --recheck all                # riverifica le librerie (altrimenti si usa lo stato salvato)\n"
      f"aigit review --scope {scope.get('spec', 'staged')}   # rifai questa review\n"
      "```\n")
    return "\n".join(out)


def generate(store, review_id: int, cfg: dict) -> Path:
    rdir = store.repo / cfg.get("report", {}).get("dir", ".aigit/reports")
    rdir.mkdir(parents=True, exist_ok=True)
    text = lang.document(build(store, review_id, cfg))
    p = rdir / f"review-{review_id}.md"
    p.write_text(text, encoding="utf-8")
    (rdir / "latest.md").write_text(text, encoding="utf-8")
    return p
