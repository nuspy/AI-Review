/* aigit GUI: lavori dal vivo, modifiche proposte, pattern, funzioni scollegate, test e copertura. Usa le parti comuni di core.js. */
(function () {
  const { html, api, useLoad, Sev, DiffTable, SEV_IT, VERD_IT, TEST_ST } = window.Aigit;
  const { useState, useEffect, useRef } = React;
  const spin = html`<span className="spin" aria-hidden="true"></span>`;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const ID = (x) => x.fingerprint.slice(0, 8);

  // ---------------------------------------------------------------- sezioni del lavoro
  const SECTIONS = [["review", "#/", "Problemi"], ["fixes", "#/fixes", "Modifiche proposte"], ["bulk", "#/bulk", "Correzioni in blocco"], ["commits", "#/commits", "Commit"], ["patterns", "#/patterns", "Pattern"], ["orphans", "#/orphans", "Funzioni scollegate"], ["tests", "#/tests", "Test e copertura"]];
  function SubNav({ page }) {
    const box = useRef(null);
    useEffect(() => { const on = box.current && box.current.querySelector("[aria-current]"); if (on && on.scrollIntoView) on.scrollIntoView({ block: "nearest", inline: "center" }); }, [page]);
    return html`<nav className="sub" aria-label="Cosa guardare" ref=${box}>${SECTIONS.map(([k, href, label]) => html`<a key=${k} href=${href} aria-current=${page === k ? "page" : undefined}>${label}</a>`)}</nav>`;
  }

  // ---------------------------------------------------------------- un lavoro lungo, seguito dal vivo
  const KIND_IT = { review: "Review", fixes: "Modifiche proposte", tests: "Test da scrivere", bulk: "Correzioni in blocco", reread: "Seconda lettura" };
  const TOOL_IT = { ok: ["✔", "ok"], skipped: ["–", "warn"], error: ["✘", "block"] };
  function useRun(run, onEnd) {
    const [s, setS] = useState(null);
    const [packets, setPackets] = useState([]);
    useEffect(() => {
      if (!run) { setS(null); setPackets([]); return; }
      let on = true, after = 0, timer = null;
      setPackets([]);
      const step = () => api("GET", `/runs/${run}?after=${after}`).then((d) => {
        if (!on) return;
        after = d.next;
        if (d.packets.length) setPackets((p) => [...d.packets.slice().reverse(), ...p].slice(0, 200));
        setS(d);
        if (d.more) timer = setTimeout(step, 0);
        else if (d.state === "running") timer = setTimeout(step, 1200);
        else if (onEnd) onEnd(d);
      }).catch(() => { if (on) timer = setTimeout(step, 3000); });
      step();
      return () => { on = false; clearTimeout(timer); };
    }, [run]);
    return [s, packets, setS];
  }

  const brief = (m) => (m.length > 240 ? m.slice(0, m.lastIndexOf(" ", 230)) + "…" : m);        // le spiegazioni lunghe si leggono intere nella pagina del problema

  function Packet({ p }) {
    if (p.fix) return html`<li className="packet"><div className="row"><span className=${"verd " + p.fix.verification}>${VERD_IT[p.fix.verification]}</span><a href=${"#/fix/" + p.fix.id}><b>Modifica #${p.fix.id}</b></a> <span className="muted">${plural(p.fix.problems.length, "problema", "problemi")} · ${p.fix.files.join(", ")}</span></div><p>${p.fix.explanation}</p></li>`;
    if (p.test) { const st = TEST_ST[p.test.status] || ["?", p.test.status, ""]; return html`<li className="packet"><div className="row"><span className=${"chip " + st[2]}>${st[0]} ${st[1]}</span><b>${p.test.symbol || p.test.criterion}</b> <span className="muted">${p.test.file}</span></div></li>`; }
    if (p.judged) return html`<li className="packet"><div className="where">${p.file}${p.symbol ? " · " + p.symbol : ""}</div>${p.why && html`<p>${p.why}</p>`}${p.judged.map((j) => html`<div key=${j.fingerprint} className="row top"><span className=${"chip " + ({ confirm: "warn", refute: "ok" }[j.verdict] || "")}>${{ confirm: "vero", refute: "falso allarme" }[j.verdict] || "incerto"}</span><span className="grow">${j.message}<br /><span className="muted">${j.effect ? j.effect + " " : ""}${j.reason}</span></span></div>`)}</li>`;
    if (p.not_fixed !== undefined) return html`<li className="packet"><span className="chip warn">non fatta</span> ${p.not_fixed.why || String(p.not_fixed)}</li>`;
    if (p.not_explained) return html`<li className="packet"><span className="chip warn">non spiegate</span> ${p.not_explained.symbols.join(", ")}: ${p.not_explained.why}</li>`;
    return html`<li className="packet">${p.file && html`<div className="where">${p.file}${p.symbol ? " · " + p.symbol : ""}${p.untested_lines ? ` · ${p.untested_lines} righe mai provate` : ""}</div>`}
      ${p.findings.map((f, i) => html`<div key=${i} className="row top"><${Sev} label=${f.severity} /><span className="grow">${!p.file && f.file ? html`<code>${f.file}</code> ` : ""}${f.message}</span></div>`)}</li>`;
  }

  function RunCard({ run, toast, onEnd }) {
    const [s, packets, setS] = useRun(run, onEnd);
    const [tick, setTick] = useState(0);
    const going = s && s.state === "running";
    useEffect(() => { if (!going) return; const t = setInterval(() => setTick((x) => x + 1), 1000); return () => clearInterval(t); }, [going]);
    if (!s) return html`<p className="muted">${spin} Apro il lavoro…</p>`;
    const search = s.kind === "review" && /^(pattern|funzioni scollegate|copertura)/.test(s.scope);        // una ricerca, non un giudizio sul push
    const title = search ? "Ricerca" : KIND_IT[s.kind], scope = s.scope.replace(/\ball$/, "tutto il progetto");
    const secs = Math.max(0, Math.round((going ? Date.now() / 1000 : s.finished || s.started) - s.started));
    const long = secs < 90 ? `${secs} s` : `${Math.round(secs / 60)} min`;
    const bar = s.units || s.changes || s.tests_written || s.reread;
    const what = s.units ? "pezzi di codice letti dal modello" : s.changes ? "modifiche" : s.reread ? "segnalazioni" : "test";
    return html`<section className="card run" aria-label=${title}>
      <div className="row"><b className="grow">${title} <span className="muted">${scope}</span></b>
        ${going ? html`<button onClick=${() => api("POST", `/runs/${s.run}/stop`).then((x) => { setS(x); toast("Fermato. Quello che il modello ha già detto resta."); if (onEnd) onEnd(x); }).catch((e) => toast(e.message, true))}>■ Ferma</button>` : ""}</div>
      <p role="status" aria-live="polite">${going ? html`${spin} ${s.doing || "avvio"} · ${long}` : s.state === "done" ? html`<b>Finito</b> in ${long}.` : s.state === "stopped" ? "Fermato." : html`<span className="chip block">non riuscito</span> ${s.error}`}</p>
      ${bar && bar.total > 0 && html`<div><div className="meter" role="progressbar" aria-valuemin="0" aria-valuemax=${bar.total} aria-valuenow=${bar.done}><span style=${{ width: Math.round(bar.done / bar.total * 100) + "%" }}></span></div>
        <p className="muted small">${bar.done} di ${bar.total} ${what}${bar.minutes_left !== undefined ? ` · ancora ${bar.minutes_left < 1 ? "meno di un minuto" : "circa " + Math.round(bar.minutes_left) + " min"}` : ""}${bar.left_out ? ` · ${bar.left_out} lasciati fuori dal tetto` : ""}</p></div>`}
      ${s.tools && html`<ul className="tools">${s.tools.map((t) => html`<li key=${t.name} title=${t.reason} className=${"chip " + TOOL_IT[t.state][1]}>${TOOL_IT[t.state][0]} ${t.name}${t.state === "ok" ? ` ${t.findings}` : ""}</li>`)}</ul>
        ${s.tools.filter((t) => t.state !== "ok" && t.reason).map((t) => html`<p key=${t.name} className="muted small"><b>${t.name}</b> non ha girato: ${t.reason}</p>`)}`}
      ${!going && s.state === "done" && !search && s.review_id && html`<p className="row"><b>${s.blocked ? "Push bloccato" : "Push consentito"}</b> <span>${plural(s.findings_total, "problema", "problemi")}</span> <a className="btn primary" href=${"#/review/" + s.review_id}>Apri i risultati</a></p>`}
      ${!going && s.kind === "fixes" && s.state === "done" && html`<p>${plural(s.proposed.length, "modifica nuova", "modifiche nuove")}${s.redone.length ? `, ${s.redone.length} rifatte` : ""}${s.failed.length ? `, ${s.failed.length} non riuscite` : ""}${s.nothing_left ? `, ${s.nothing_left} già a posto` : ""}.</p>`}
      ${!going && s.kind === "reread" && s.state === "done" && html`<p>${s.confirmed} confermate, <b>${plural(s.refuted, "falso allarme messo da parte", "falsi allarmi messi da parte")}</b>, ${s.uncertain} incerte.</p>`}
      ${!going && s.kind === "bulk" && s.state === "done" && html`<p>${plural(s.found, "correzione", "correzioni")}, ${s.ticked} con la spunta${s.unticked ? `, ${s.unticked} senza` : ""}.</p>`}
      ${!going && s.kind === "tests" && (s.notes || []).map((n, i) => html`<p key=${i} className="muted">${n}</p>`)}
      ${packets.length > 0 && html`<details open=${going || undefined}><summary>Appena arrivati (${packets.length})</summary><ul className="packets">${packets.map((p, i) => html`<${Packet} key=${packets.length - i} p=${p} />`)}</ul></details>`}
    </section>`;
  }

  /** L'ultimo lavoro del tipo voluto, e come avviarne uno: `start(body)`. */
  function useJob(toast, mine, onEnd) {
    const [run, setRun] = useState(null);
    useEffect(() => { api("GET", "/runs").then((d) => { const r = d.runs[0]; if (r && r.state === "running" && mine(r)) setRun(r.run); }).catch(() => {}); }, []);
    const start = (body) => api("POST", "/runs", body).then((r) => setRun(r.run)).catch((e) => toast(e.message, true));
    return [run ? html`<${RunCard} key=${run} run=${run} toast=${toast} onEnd=${onEnd} />` : null, start];
  }

  function RunningElsewhere({ page }) {
    const [r, setR] = useState(null);
    useEffect(() => { const go = () => api("GET", "/runs").then((d) => setR(d.runs[0] && d.runs[0].state === "running" ? d.runs[0] : null)).catch(() => {}); go(); const t = setInterval(go, 5000); return () => clearInterval(t); }, []);
    if (!r || ["run", "new", "review", "fixes", "bulk", "patterns", "orphans", "tests"].includes(page)) return null;
    return html`<a className="running" href=${"#/run/" + r.run}>${spin} ${KIND_IT[r.kind]} in corso: <b>${r.scope}</b> — segui</a>`;
  }

  // ---------------------------------------------------------------- una modifica proposta
  const FST = { proposed: ["proposta", ""], partial: ["applicata in parte", "warn"], stale: ["da rifare", "warn"], applied: ["applicata", "ok"], discarded: ["rifiutata", ""], replaced: ["sostituita", ""], obsolete: ["non serve più", ""] };
  function FixView({ fixId, toast, onChange, onNew }) {
    const [s, , setData] = useLoad(() => api("GET", `/fixes/${fixId}`), [fixId]);
    const [busy, setBusy] = useState("");
    const [editing, setEditing] = useState({});     // path -> testo in modifica
    const [confirm, setConfirm] = useState("");     // "" | "all" | "no" | path
    const [onBranch, setOnBranch] = useState(false);   // applica su un ramo nuovo (git switch -c)
    const [branchName, setBranchName] = useState("");
    const [commit, setCommit] = useState(null);        // null = come dicono le impostazioni
    const [title, setTitle] = useState(null);
    const [say, setSay] = useState("");
    const [why, setWhy] = useState("");
    const fix = s.data;
    const isTicket = !!fix && String(fix.fingerprint || "").startsWith("ticket-implement:");

    async function act(name, fn, ok) {
      setBusy(name);
      try { const d = await fn(); if (d && d.id === fixId) setData(d); toast(ok(d)); if (onChange) onChange(); return d || true; }
      catch (e) { toast(e.message, true); return false; }
      finally { setBusy(""); setConfirm(""); }
    }
    if (s.loading && !fix) return html`<p className="muted">${spin} Carico la modifica…</p>`;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    const revise = (body, ok) => act("revise", () => api("POST", `/fixes/${fix.id}/revise`, body), (d) => d.id === fix.id ? d.reason || "Non c'è più niente da correggere" : ok).then((d) => { if (d && d.id && d.id !== fix.id) { setSay(""); if (onNew) onNew(d.id); else location.hash = "#/fix/" + d.id; } });
    const open = ["proposed", "partial", "stale"].includes(fix.status);
    const pending = fix.files.filter((f) => !f.applied);
    const risky = ["failed", "unverified"].includes(fix.verification);
    const dirty = fix.files.some((f) => f.edited);
    const st = FST[fix.status] || [fix.status, ""];
    return html`<section aria-label="Modifica proposta">
      <div className="row">
        <h2 style=${{ margin: 0 }}>Modifica proposta #${fix.id}</h2>
        <span className=${"verd " + fix.verification}>${VERD_IT[fix.verification] || fix.verification}</span>
        <span className=${"chip " + st[1]}>${st[0]}</span><span className="chip">modello ${fix.model || "-"}</span>
      </div>
      ${fix.reason && html`<p className="banner">${fix.status === "stale" ? "Da rifare: " : ""}${fix.reason}</p>`}
      ${fix.explanation && html`<p>${fix.explanation}</p>`}
      ${fix.problems.length > 1 && html`<div className="card flat"><b>${fix.problems.some((p) => p.solved === false) ? `Risolve ${fix.problems.filter((p) => p.solved !== false).length} problemi su ${fix.problems.length}` : `Risolve insieme ${fix.problems.length} problemi`}</b> <span className="muted">perché toccano lo stesso codice</span>
        <ul className="plain">${fix.problems.map((p) => html`<li key=${p.fingerprint} className="row top"><${Sev} label=${p.severity || "info"} /><span className="grow">${p.finding ? html`<a href=${"#/finding/" + p.finding}>${brief(p.message)}</a>` : p.message}${p.solved === false ? html` <span className="chip warn">✘ resta da risolvere</span>` : p.solved ? html` <span className="chip ok">✔ risolto</span>` : ""}</span>
          ${open && fix.status !== "partial" && html`<button disabled=${!!busy} onClick=${() => revise({ without: [p.fingerprint] }, "Rifatta senza quel problema")}>Lascia fuori</button>`}</li>`)}</ul></div>`}
      ${(fix.same_code_as || []).length > 0 && html`<p className="muted">Tocca righe vicine a ${fix.same_code_as.map((n, i) => html`<span key=${n}>${i ? ", " : ""}<a href=${"#/fix/" + n}>#${n}</a></span>`)}: se ne applichi una, l'altra viene adattata o rifatta.</p>`}
      ${fix.indications.length > 0 && html`<p className="muted">Le tue indicazioni: ${fix.indications.map((g, i) => html`<span key=${i}>${i ? " · " : ""}«${g}»</span>`)}</p>`}
      <ul className="checks">${fix.checks.filter((c) => !(c.problems && fix.problems.length > 1 && c.ok)).map((c, i) => html`<li key=${i}>${c.ok === true ? "✔ " : c.ok === false ? "✘ " : "– "}<b>${c.name}</b>: ${c.detail}</li>`)}</ul>
      ${dirty && html`<p className="banner">Hai modificato a mano questa proposta: la verifica non vale più, rifalla prima di applicare.</p>`}

      ${open && fix.status !== "partial" && !isTicket && html`<div className="card flat">
        <label htmlFor="say"><b>La vuoi diversa?</b> <span className="muted">Scrivi come: il modello la rifà sul codice di adesso.</span></label>
        <textarea id="say" rows="3" style=${{ width: "100%", marginTop: 6 }} value=${say} disabled=${!!busy} placeholder="es. tieni il nome della funzione, metti la parte comune in utils.py" onChange=${(e) => setSay(e.target.value)}></textarea>
        <div className="row" style=${{ marginTop: 6 }}><button disabled=${!!busy || (!say.trim() && fix.status !== "stale")} onClick=${() => revise({ indication: say }, "Ecco la nuova versione")}>${busy === "revise" ? html`${spin} Il modello la sta rifacendo…` : say.trim() ? "↻ Rifai così" : "↻ Rifai sul codice di adesso"}</button></div></div>`}

      ${fix.files.map((f) => {
        const draft = editing[f.path];
        const isEditing = draft !== undefined;
        return html`<div key=${f.path} className="aig-file">
          <div className="aig-file-head"><span className="aig-path">${f.path}</span>
            ${f.diff.status === "new" && html`<span className="aig-tag">nuovo file</span>`}
            ${f.edited && html`<span className="aig-tag">modificato a mano</span>`}
            ${f.applied && html`<span className="aig-tag">applicato</span>`}
            <span className="aig-stat"><b className="aig-plus">+${f.diff.added}</b> <b className="aig-minus">−${f.diff.removed}</b></span></div>
          ${isEditing
            ? html`<div style=${{ padding: 12 }}>
                <label className="muted" htmlFor=${"ed-" + f.path}>Testo del file dopo la modifica (si salva senza toccare il progetto)</label>
                <textarea id=${"ed-" + f.path} className="mono editor" spellCheck=${false} wrap="off" value=${draft}
                  onChange=${(e) => setEditing({ ...editing, [f.path]: e.target.value })}
                  onKeyDown=${(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); document.getElementById("save-" + f.path).click(); } }}></textarea>
                <div className="file-actions">
                  <button id=${"save-" + f.path} className="primary" disabled=${!!busy}
                    onClick=${() => act("save", () => api("PUT", `/fixes/${fix.id}/files`, { path: f.path, text: draft }),
                      (d) => d.saved.syntax_error ? "Salvato, ma il file ha errori di sintassi" : "Modifica salvata")
                      .then((ok) => ok && setEditing((o) => { const n = { ...o }; delete n[f.path]; return n; }))}>Salva modifica</button>
                  <button disabled=${!!busy} onClick=${() => setEditing((o) => { const n = { ...o }; delete n[f.path]; return n; })}>Annulla</button>
                </div></div>`
            : f.applied ? html`<p className="muted" style=${{ padding: "8px 12px" }}>Già scritto nel progetto.</p>` : html`<${DiffTable} diff=${f.diff} />`}
          ${!isEditing && !f.applied && open && fix.status !== "stale" && html`<div className="file-actions" style=${{ padding: "8px 12px" }}>
            <button disabled=${!!busy} onClick=${() => setEditing({ ...editing, [f.path]: f.new_text })}>✎ Modifica a mano</button>
            ${f.edited && html`<button disabled=${!!busy} onClick=${() => act("revert", () => api("DELETE", `/fixes/${fix.id}/files?path=${encodeURIComponent(f.path)}`), () => "Ripristinata la proposta del modello")}>↺ Ripristina proposta</button>`}
            ${fix.files.length > 1 && (confirm === f.path
              ? html`<span className="row"><span>Scrivo solo <code>${f.path}</code> nel progetto, senza commit.</span>
                  <button className="primary" disabled=${!!busy} onClick=${() => act("apply", () => api("POST", `/fixes/${fix.id}/apply`, { files: [f.path], force: risky, commit: false }), (d) => `Scritto: ${d.written.join(", ")}`)}>Sì, scrivi</button>
                  <button onClick=${() => setConfirm("")}>No</button></span>`
              : html`<button disabled=${!!busy} onClick=${() => setConfirm(f.path)}>Solo questo file</button>`)}
          </div>`}
        </div>`;
      })}

      ${open && fix.status !== "stale" && html`<div className="fix-actions">
        ${confirm === "all"
          ? html`<span className="row grow"><span>${risky ? "La verifica non è riuscita: applico lo stesso? " : ""}Scrivo ${pending.length} file nel progetto.</span>
              <label className="check"><input type="checkbox" checked=${commit ?? fix.commit} onChange=${(e) => setCommit(e.target.checked)} /> e fai il commit, su un ramo di aigit</label>
              ${(commit ?? fix.commit) && html`<input type="text" className="grow" aria-label="Titolo del commit" placeholder="titolo del commit" value=${title ?? fix.commit_line} onChange=${(e) => setTitle(e.target.value)} />`}
              <label className="check"><input type="checkbox" checked=${onBranch} onChange=${(e) => setOnBranch(e.target.checked)} /> su un ramo nuovo</label>
              ${onBranch && html`<input type="text" aria-label="Nome del ramo" style=${{ width: 220 }} value=${branchName} placeholder=${isTicket ? "automatico: CHIAVE-titolo" : "nome del ramo"} onChange=${(e) => setBranchName(e.target.value)} />`}
              <button className="primary" disabled=${!!busy || (onBranch && !isTicket && !branchName.trim())} onClick=${() => act("apply", () => api("POST", `/fixes/${fix.id}/apply`, { force: risky, commit: commit ?? fix.commit, message: title ?? fix.commit_line, ...(onBranch ? { branch: branchName.trim() || "auto" } : {}) }), (d) => `Scritto: ${d.written.join(", ")}` + (d.branch ? ` sul ramo nuovo ${d.branch}` : "") + (d.redo ? ". Rifaccio le proposte che ha superato" : ""))}>Sì, scrivi tutto</button>
              <button onClick=${() => setConfirm("")}>No</button></span>`
          : confirm === "no"
          ? html`<span className="row grow"><input type="text" className="grow" aria-label="Perché la rifiuti" placeholder="perché? (facoltativo)" value=${why} onChange=${(e) => setWhy(e.target.value)} />
              <button className="danger" disabled=${!!busy} onClick=${() => act("discard", () => api("POST", `/fixes/${fix.id}/discard`, { why }), () => "Rifiutata: il problema resta aperto")}>Rifiuta</button><button onClick=${() => setConfirm("")}>Annulla</button></span>`
          : html`<button className="primary" disabled=${!!busy || !pending.length} onClick=${() => setConfirm("all")}>✔ ${risky ? "Accetta comunque" : "Accetta"}</button>
              <button className="danger" disabled=${!!busy} onClick=${() => setConfirm("no")}>✘ Rifiuta</button>
              <button disabled=${!!busy} onClick=${() => act("verify", () => api("POST", `/fixes/${fix.id}/verify`), (d) => "Verifica: " + (VERD_IT[d.verification] || d.verification))}>${busy === "verify" ? spin : "✓"} Verifica di nuovo</button>`}
      </div>`}
      <details className="cmds"><summary>Gli stessi comandi da terminale</summary>
        <div><code>aigit fix show ${fix.id}</code> rivederla</div>
        <div><code>aigit fix apply ${fix.id}${isTicket ? " --branch" : ""}</code> scriverla nel progetto, con un commit sul ramo di aigit (<code>--no-commit</code>: senza)</div>
        <div><code>aigit fix revise ${fix.id} --say "…"</code> farla rifare</div>
        <div><code>aigit fix discard ${fix.id} --why "…"</code> rifiutarla</div>
      </details>
    </section>`;
  }

  // ---------------------------------------------------------------- tutte le modifiche proposte
  function FixesPage({ toast }) {
    const [every, setEvery] = useState(false);
    const [floor, setFloor] = useState("low");
    const [wide, setWide] = useState(false);
    const [s, reload] = useLoad(() => api("GET", `/fixes${every ? "?every=true" : ""}`), [every]);
    const [job, start] = useJob(toast, (r) => r.kind === "fixes", reload);
    const d = s.data;
    return html`<div><h1>Modifiche proposte</h1>
      <p className="muted">Per ogni problema il modello scrive una modifica e la prova in una copia del progetto. Problemi che toccano lo stesso codice ne hanno una sola. Niente cambia finché non la accetti; se intanto il codice cambia, le proposte superate se ne accorgono da sole.</p>
      <section className="card"><div className="row">
        <label htmlFor="floor">Problemi di gravità almeno</label><select id="floor" value=${floor} onChange=${(e) => setFloor(e.target.value)}>${["low", "medium", "high", "critical"].map((k) => html`<option key=${k} value=${k}>${SEV_IT[k]}</option>`)}</select>
        <button className="primary" onClick=${() => start({ kind: "fixes", min_severity: floor, wide })}>✨ Proponi le modifiche che mancano</button>
        ${d && d.stale > 0 && html`<button onClick=${() => start({ kind: "fixes", only_redo: true })}>↻ Rifai le superate (${d.stale})</button>`}</div>
        ${d && html`<p className="muted small" style=${{ margin: "6px 0 0" }}>${plural(d.without, "problema aperto non ha", "problemi aperti non hanno")} ancora una proposta.</p>`}
        ${d && d.left.uncertain > 0 && html`<p className="muted small" style=${{ margin: "6px 0 0" }}>${plural(d.left.uncertain, "è incerto", "sono incerti")}: si corregge aprendolo, se decidi che è vero.</p>`}
        ${d && d.left.outside > 0 && html`<p className="muted small" style=${{ margin: "6px 0 0" }}>${plural(d.left.outside, "si basa", "si basano")} su un fatto fuori dal progetto: aprilo, controlla il fatto, poi chiedi la modifica.</p>`}
        ${d && d.left.wide > 0 && html`<label className="check"><input type="checkbox" checked=${wide} onChange=${(e) => setWide(e.target.checked)} /> anche i lavori larghi (${d.left.wide}): dividere una funzione, cambiare molti punti insieme</label>`}</section>
      ${job}
      ${s.error && html`<p className="banner">${s.error}</p>`}
      <label className="check"><input type="checkbox" checked=${every} onChange=${(e) => setEvery(e.target.checked)} /> mostra anche quelle già decise</label>
      ${!d && !s.error && html`<p className="muted">${spin} Le confronto con il codice di adesso…</p>`}
      ${d && !d.items.length && html`<p className="muted">${every ? "Ancora nessuna." : "Nessuna aspetta una tua decisione."}</p>`}
      <ul className="findings">${d && d.items.map((f) => { const st = FST[f.status] || [f.status, ""]; const worst = f.problems.reduce((a, p) => Math.max(a, ["info", "low", "medium", "high", "critical"].indexOf(p.severity)), 0);
        return html`<li key=${f.id} className=${"finding s" + worst + (["proposed", "partial", "stale"].includes(f.status) ? "" : " grey")}><a className="item" href=${"#/fix/" + f.id}>
          <div className="row"><b>#${f.id}</b><span className=${"verd " + f.verification}>${VERD_IT[f.verification]}</span><span className=${"chip " + st[1]}>${st[0]}</span>${f.problems.length > 1 && html`<span className="chip">${f.problems.length} problemi insieme</span>`}${(f.same_code_as || []).length > 0 && html`<span className="chip">vicina a ${f.same_code_as.map((n) => "#" + n).join(", ")}</span>`}</div>
          <div className="where">${f.files.join(", ")}</div><p className="msg">${f.explanation || (f.problems[0] && f.problems[0].message)}</p>${f.reason && html`<p className="muted small" style=${{ margin: 0 }}>${f.reason}</p>`}</a></li>`; })}</ul></div>`;
  }

  // ---------------------------------------------------------------- seconda lettura delle segnalazioni mai giudicate
  function RereadCard({ toast, onEnd }) {
    const [s, reload] = useLoad(() => api("GET", "/reread"), []);
    const [job, start] = useJob(toast, (r) => r.kind === "reread", () => { reload(); if (onEnd) onEnd(); });
    const n = s.data ? s.data.waiting : 0;
    if (!n && !job) return null;
    return html`<div>${n > 0 && html`<section className="card"><div className="row"><span className="grow"><b>${plural(n, "segnalazione non è mai stata ricontrollata", "segnalazioni non sono mai state ricontrollate")}.</b> <span className="muted">Il modello segue ognuna nel codice e mette da parte i falsi allarmi, con il motivo.</span></span>
      <button onClick=${() => start({ kind: "reread" })}>Ricontrollale</button></div></section>`}${job}</div>`;
  }

  // ---------------------------------------------------------------- correzioni in blocco
  function Tick({ items, label, onPick, busy }) {
    const box = useRef(null);
    const n = items.filter((x) => x.on).length;
    useEffect(() => { if (box.current) box.current.indeterminate = n > 0 && n < items.length; }, [n, items.length]);
    return html`<label className="check"><input ref=${box} type="checkbox" checked=${n === items.length} disabled=${busy} onChange=${() => onPick(items, n < items.length)} /> ${label}</label>`;
  }
  function BulkGroup({ title, what, items, onPick, busy }) {
    const [shown, setShown] = useState(20);
    const on = items.filter((x) => x.on).length;
    return html`<section className="card bulk"><div className="row"><${Tick} items=${items} busy=${busy} onPick=${onPick} label=${html`<b>${title}</b>`} /><span className="muted grow">${what}</span><span className="chip">${on} di ${items.length}</span></div>
      <details><summary>Guardale una per una</summary><ul className="plain">${items.slice(0, shown).map((x) => html`<li key=${x.id} className=${"bulk-item" + (x.on ? "" : " grey")}>
        <label className="check"><input type="checkbox" checked=${x.on} disabled=${busy} onChange=${() => onPick([x], !x.on)} /> <span className="where">${x.file}:${x.line}</span></label>
        ${x.kind === "proved" ? html`<p>${x.message} <a href=${"#/fix/" + x.fix}>Guarda la modifica #${x.fix}</a></p>` : html`<p className="muted small">${x.message}</p><pre className="code minus">${x.before || " "}</pre><pre className="code plus">${x.after || "(tolta)"}</pre>`}
        ${x.why && !x.on && html`<p><span className="chip warn">senza spunta</span> ${x.why}</p>`}</li>`)}</ul>
      ${items.length > shown && html`<button onClick=${() => setShown(shown + 50)}>Mostra altre (${items.length - shown})</button>`}</details></section>`;
  }
  function BulkPage({ toast }) {
    const [s, reload, setData] = useLoad(() => api("GET", "/bulk"), []);
    const [job, start] = useJob(toast, (r) => r.kind === "bulk", reload);
    const [busy, setBusy] = useState(false);
    const [sure, setSure] = useState(false);
    const [commit, setCommit] = useState(null);        // null = come dicono le impostazioni
    const d = s.data, items = (d && d.items) || [];
    const on = items.filter((x) => x.on), risky = on.filter((x) => !x.passed), off = items.filter((x) => !x.on && x.why);
    const act = (fn, ok) => { setBusy(true); return fn().then((x) => { setData(x); if (ok) toast(ok(x)); }).catch((e) => toast(e.message, true)).finally(() => { setBusy(false); setSure(false); }); };
    const pick = (xs, v) => act(() => api("POST", "/bulk/choose", { ids: xs.map((x) => x.id), on: v }));
    const groups = {};
    items.filter((x) => x.kind === "formal").forEach((x) => { (groups[x.tool + " " + x.rule] = groups[x.tool + " " + x.rule] || []).push(x); });
    const proved = items.filter((x) => x.kind === "proved");
    return html`<div><h1>Correzioni in blocco</h1>
      <p className="muted">Quelle che si possono applicare tutte in un colpo: le formali, calcolate dagli strumenti e che non cambiano cosa fa il programma, e le modifiche del modello che hanno passato ogni prova. Il blocco intero si prova in una copia del progetto: a chi rompe un test si toglie la spunta.</p>
      <section className="card"><div className="row"><button className=${items.length ? "" : "primary"} onClick=${() => start({ kind: "bulk" })}>⌕ ${items.length ? "Cerca di nuovo" : "Cerca e prova le correzioni"}</button>
        ${items.length > 0 && html`<span className="muted">${d.tried.state === "passed" ? `Provate insieme: ${d.tried.detail}, nessuno rotto.` : `Non provate con i test: ${d.tried.detail}.`}</span>`}</div></section>
      ${job}
      ${s.error && html`<p className="banner">${s.error}</p>`}
      ${d && !items.length && html`<p className="muted">${d.made ? "Niente da applicare." : "Non le hai ancora cercate."}</p>`}
      ${items.length > 0 && html`<div className="fix-actions bulk-bar" role="status">${sure
        ? html`<span className="row grow"><span>${risky.length ? `${risky.length} non hanno passato le prove. Applico lo stesso? ` : ""}Scrivo ${on.length} correzioni in ${new Set(on.flatMap((x) => x.files)).size} file.</span>
            <label className="check"><input type="checkbox" checked=${commit ?? d.commit} onChange=${(e) => setCommit(e.target.checked)} /> un commit per ogni regola e per ogni modifica del modello, su un ramo di aigit</label>
            <button className="primary" disabled=${busy} onClick=${() => act(() => api("POST", "/bulk/apply", { force: risky.length > 0, commit: commit ?? d.commit }), (x) => `${x.done.applied} correzioni scritte in ${x.done.files.length} file` + (x.done.commits.length ? `, ${x.done.commits.length} commit` : ""))}>${busy ? spin : ""} Sì, applicale</button><button onClick=${() => setSure(false)}>No</button></span>`
        : html`<button className="primary" disabled=${busy || !on.length} onClick=${() => setSure(true)}>✔ Applica le ${on.length} con la spunta</button><span className="muted">su ${items.length}</span>`}</div>`}
      ${off.length > 0 && html`<p className="banner">${plural(off.length, "correzione è rimasta", "correzioni sono rimaste")} senza spunta: il motivo è accanto a ognuna.</p>`}
      ${proved.length > 0 && html`<${BulkGroup} title="Modifiche del modello verificate" what="ognuna ha passato tutte le prove" items=${proved} onPick=${pick} busy=${busy} />`}
      ${Object.keys(groups).sort((a, b) => groups[b].length - groups[a].length).map((k) => html`<${BulkGroup} key=${k} title=${k} what=${groups[k][0].message} items=${groups[k]} onPick=${pick} busy=${busy} />`)}</div>`;
  }

  // ---------------------------------------------------------------- i commit di aigit
  const COMMIT_IT = { here: ["", ""], elsewhere: ["in un altro ramo", "warn"], undone: ["annullato", ""], gone: ["non c'è più", ""] };
  function CommitsPage({ toast }) {
    const [s, reload] = useLoad(() => api("GET", "/commits"), []);
    const [sure, setSure] = useState("");
    const [busy, setBusy] = useState(false);
    const d = s.data;
    const undo = (x) => { setBusy(true); api("POST", `/commits/${x.commit}/undo`).then((r) => { toast(`Annullato con il commit ${r.commit}`); reload(); }).catch((e) => toast(e.message, true)).finally(() => { setBusy(false); setSure(""); }); };
    return html`<div><h1>Commit di aigit</h1>
      <p className="muted">Ogni correzione applicata è un commit a parte, su un ramo di aigit. Annullarne uno fa un altro commit che riporta il codice com'era; i problemi che risolveva tornano aperti.</p>
      ${s.error && html`<p className="banner">${s.error}</p>`}
      ${!d && !s.error && html`<p className="muted">${spin}</p>`}
      ${d && html`<p>Sei sul ramo <code>${d.branch}</code></p>`}
      ${d && !d.items.length && html`<p className="muted">Ancora nessuno.</p>`}
      <ul className="findings">${d && d.items.map((x) => html`<li key=${x.commit} className=${"finding" + (x.state === "here" ? "" : " grey")}>
        <div className="row"><code>${x.commit}</code><span className="chip">${x.branch}</span>${x.state !== "here" && html`<span className=${"chip " + COMMIT_IT[x.state][1]}>${COMMIT_IT[x.state][0]}</span>`}<span className="muted grow">${new Date(x.at * 1000).toLocaleString()}</span>
          ${x.state === "here" && (sure === x.commit
            ? html`<button className="danger" disabled=${busy} onClick=${() => undo(x)}>Sì, annulla</button><button onClick=${() => setSure("")}>No</button>`
            : html`<button aria-label=${`Annulla il commit ${x.commit}`} onClick=${() => setSure(x.commit)}>↶ Annulla</button>`)}</div>
        <p className="msg">${x.title}</p>
        <details><summary>${plural(x.files.length, "file", "file")}</summary><ul className="plain">${x.files.map((f) => html`<li key=${f} className="where">${f}</li>`)}</ul></details>
        ${x.fixes.map((n) => html`<a key=${n} href=${"#/fix/" + n}>Guarda la modifica #${n}</a> `)}</li>`)}</ul></div>`;
  }

  // ---------------------------------------------------------------- pattern e funzioni scollegate
  const VERDICT_IT = { lost: ["scollegata per sbaglio", "block", "Da ricollegare"], never_connected: ["mai collegata", "warn", "Da collegare"], replaced: ["sostituita", "", "Da cancellare"], leftover: ["avanzo", "", "Da cancellare"], called: ["chiamata in altro modo", "ok", "Da lasciare"] };
  const KIND = { similar: "⧉", dispatch: "⇶", family: "☷", clump: "⛓", read: "◇" };
  const Place = ({ p }) => html`<li><code>${p.symbol}</code> <span className="muted">${p.file}:${p.start}${p.end ? `–${p.end}` : ""}</span></li>`;

  function PatternBody({ p }) {
    const a = p.answer;
    return html`${a ? html`${a.worth === false ? html`<p><span className="chip ok">meglio lasciarlo così</span> ${a.why}</p>`
        : html`${a.pattern && html`<p className="lead">${a.pattern}</p>`}<dl className="facts">${a.what && html`<dt>Cosa si ripete</dt><dd>${a.what}</dd>`}${a.plan && html`<dt>Come si riunisce</dt><dd>${a.plan}</dd>`}${a.why && html`<dt>Cosa si guadagna</dt><dd>${a.why}</dd>`}</dl>`}`
        : html`<p className="muted">Il modello non l'ha ancora giudicato.</p>`}
      ${p.places.length > 1 && html`<details><summary>${p.places.length} posti, ${p.lines || p.places.reduce((n, x) => n + x.end - x.start + 1, 0)} righe</summary><ul className="places">${p.places.map((x, i) => html`<${Place} key=${i} p=${x} />`)}</ul></details>`}`;
  }

  function OrphanBody({ o }) {
    const a = o.answer, v = a && VERDICT_IT[a.verdict];
    return html`${a ? html`<div><p className="lead">${v[2]}</p><div className=${a.same_as ? "versus" : ""}>
        <div><b>${o.symbol || "Questa"}</b> <span className="chip">nessuno la chiama</span><p>${a.what}</p></div>
        ${a.same_as && html`<div><b>${a.same_as.symbol}</b> <span className="chip ok">collegata</span><p className="muted small">${a.same_as.file}:${a.same_as.start}</p></div>`}</div>
        <dl className="facts">${a.difference && html`<dt>In cosa differiscono</dt><dd>${a.difference}</dd>`}<dt>Cosa conviene</dt><dd>${a.why}</dd></dl></div>`
        : html`<p className="muted">Il modello non l'ha ancora spiegata.${o.candidates.length ? " Le somigliano: " + o.candidates.map((c) => c.symbol).join(", ") + "." : ""}</p>`}
      ${o.history && o.history.date && html`<p className="muted small">L'ultima chiamata è sparita il ${o.history.date} con «${o.history.subject}», in ${o.history.file}.</p>`}
      ${o.tests > 0 && html`<p className="muted small">La nominano solo i test (${o.tests}).</p>`}`;
  }

  const TEXT = {
    patterns: { title: "Pattern", button: "Cerca le strutture ripetute", none: "Nessuna struttura ripetuta trovata finora.", fix: "✨ Proponi come riunirle",
      intro: "Lo stesso lavoro scritto più volte: funzioni quasi uguali, lunghe catene di confronti, classi gemelle senza una base, parametri che viaggiano sempre insieme. Il modello legge ogni posto, dice quale pattern li riunisce e quando invece conviene lasciarli così." },
    orphans: { title: "Funzioni scollegate", button: "Cerca le funzioni che nessuno chiama", none: "Nessuna funzione scollegata trovata finora.", fix: "✨ Proponi cosa farne",
      intro: "Codice scritto e mai chiamato. Per ognuna: cosa fa, se un'altra funzione collegata fa già lo stesso, in cosa differiscono e quando è stata staccata. Così una funzione importante persa per strada non si butta via per errore." },
  };
  function StructurePage({ topic, toast }) {
    const T = TEXT[topic];
    const [every, setEvery] = useState(false);
    const [deep, setDeep] = useState(false);
    const [shown, setShown] = useState(20);
    const [s, reload] = useLoad(() => api("GET", `/structure/${topic}${every ? "?every=true" : ""}`), [topic, every]);
    const [job, start] = useJob(toast, (r) => r.scope.startsWith(topic === "patterns" ? "pattern" : "funzioni scollegate") || r.kind === "fixes", reload);
    const items = (s.data && s.data.items) || [];
    return html`<div><h1>${T.title}</h1><p className="muted">${T.intro}</p>
      <section className="card"><div className="row"><button className="primary" onClick=${() => start({ kind: topic, deep })}>⌕ ${T.button}</button>
        ${topic === "patterns" && html`<label className="check"><input type="checkbox" checked=${deep} onChange=${(e) => setDeep(e.target.checked)} /> leggi anche ogni pezzo di codice con il catalogo dei pattern (lungo)</label>`}</div></section>
      ${job}
      <label className="check"><input type="checkbox" checked=${every} onChange=${(e) => setEvery(e.target.checked)} /> mostra anche quelle da lasciare così e quelle chiuse</label>
      ${s.error && html`<p className="banner">${s.error}</p>`}
      ${!s.data && !s.error && html`<p className="muted">${spin} Carico…</p>`}
      ${s.data && !items.length && html`<p className="muted">${T.none}</p>`}
      ${items.length > 0 && html`<p className="muted" aria-live="polite">${plural(items.length, "trovata", "trovate")}${topic === "patterns" ? `, ${items.reduce((n, x) => n + x.lines, 0)} righe in tutto` : ""}</p>`}
      <ul className="plain">${items.slice(0, shown).map((x) => { const v = topic === "orphans" && x.answer && VERDICT_IT[x.answer.verdict];
        return html`<li key=${x.fingerprint} className=${"card" + (x.status !== "open" ? " grey" : "")}>
          <div className="row"><span aria-hidden="true" className="glyph">${topic === "patterns" ? KIND[x.kind] : "⌀"}</span><b className="grow">${topic === "patterns" ? html`<span className="cap">${x.title}</span>` : html`<code>${x.symbol}</code>`}</b>
            ${v && html`<span className=${"chip " + v[1]}>${v[0]}</span>`}<${Sev} label=${x.severity} /></div>
          <div className="where">${x.file}:${x.line}${topic === "patterns" && x.about ? "" : ` · ${x.lines} righe`}</div>
          ${x.about && html`<p style=${{ margin: "4px 0" }} className="cap">${x.about}</p>`}
          ${topic === "patterns" ? html`<${PatternBody} p=${x} />` : html`<${OrphanBody} o=${x} />`}
          <div className="row" style=${{ marginTop: 8 }}>${x.fix && ["proposed", "partial", "stale"].includes(x.fix.status) ? html`<a className="btn primary" href=${"#/fix/" + x.fix.id}>Guarda la modifica #${x.fix.id}</a>`
            : x.fix && x.fix.status === "applied" ? html`<span className="chip ok">modifica applicata</span>` : html`<button onClick=${() => start({ kind: "fixes", fingerprints: [x.fingerprint] })}>${T.fix}</button>`}
            <a className="btn" href=${"#/finding/" + x.finding}>Dettagli</a></div></li>`; })}</ul>
      ${items.length > shown && html`<button onClick=${() => setShown(shown + 30)}>Mostra altre (${items.length - shown})</button>`}</div>`;
  }

  // ---------------------------------------------------------------- copertura e test proposti
  function Meter({ value }) { return html`<div className="meter" role="img" aria-label=${value + "% coperto"}><span className=${value < 50 ? "low" : value < 80 ? "mid" : ""} style=${{ width: value + "%" }}></span></div>`; }
  function CoverageCard({ toast, start, tick }) {
    const [s] = useLoad(() => api("GET", "/coverage?top=12"), [tick]);
    const [n, setN] = useState(5);
    const d = s.data;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted">${spin} Carico la copertura…</p>`;
    const measure = html`<button className=${d.functions ? "" : "primary"} onClick=${() => start({ kind: "coverage" })}>▷ ${d.functions ? "Misura di nuovo" : "Misura la copertura"}</button>`;
    if (!d.functions) return html`<section className="card"><h2 style=${{ marginTop: 0 }}>Copertura</h2><p className="muted">Esegue i test del progetto (Python) e dice quali righe non prova nessuno. Poi il modello scrive i test che mancano, cominciando dalle funzioni più scoperte.</p>${measure}</section>`;
    return html`<section className="card"><div className="row"><h2 className="grow" style=${{ margin: 0 }}>Copertura <b className="big">${d.percent}%</b></h2>${measure}</div>
      <${Meter} value=${d.percent} />
      <p className="muted small">Misurata il ${new Date(d.measured * 1000).toLocaleString("it-IT", { dateStyle: "short", timeStyle: "short" })}${d.changed_since.length ? ` · ${plural(d.changed_since.length, "file è cambiato", "file sono cambiati")} dopo` : ""}</p>
      <details><summary>Per cartella</summary><ul className="plain">${d.folders.slice(0, 20).map((f) => html`<li key=${f.name} style=${{ margin: "8px 0" }}><div className="bar-label"><span>${f.name}</span><span>${f.percent}% · ${f.never_run} righe mai provate</span></div><${Meter} value=${f.percent} /></li>`)}</ul></details>
      ${d.functions.length > 0 && html`<h3>Le funzioni più scoperte</h3><ul className="places">${d.functions.map((f) => html`<li key=${f.file + f.start}><code>${f.symbol}</code> <span className="muted">${f.file}:${f.start} · ${f.never_run} righe mai provate su ${f.of}</span></li>`)}</ul>
        <div className="row"><label htmlFor="howmany">Quante per volta</label><input id="howmany" type="number" min="1" max="200" style=${{ width: 90 }} value=${n} onChange=${(e) => setN(Math.max(1, Math.min(200, parseInt(e.target.value || "1", 10))))} />
          <button className="primary" onClick=${() => start({ kind: "tests", spec: "all", uncovered: true, limit: n })}>✨ Scrivi i test che mancano</button></div>`}</section>`;
  }

  function TestsPage({ toast }) {
    const [s, reload, setData] = useLoad(() => api("GET", "/tests"), []);
    const [tick, setTick] = useState(0);
    const [job, start] = useJob(toast, (r) => r.kind === "tests" || r.scope === "copertura dei test", () => { reload(); setTick((x) => x + 1); });
    const [busy, setBusy] = useState("");
    const [scope, setScope] = useState("staged");
    const [ticket, setTicket] = useState("");
    const [done, setDone] = useState(false);
    const d = s.data;
    const act = (name, fn, ok) => { setBusy(name); fn().then((x) => { setData(x); toast(typeof ok === "function" ? ok(x) : ok); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    const waiting = (t) => !t.accepted && t.status !== "discarded";
    const items = d ? d.items.filter((t) => done || waiting(t)) : [];
    return html`<div><h1>Test e copertura</h1>
      <${CoverageCard} toast=${toast} start=${start} tick=${tick} />
      <details className="card acc"><summary><b>Test per quello che stai cambiando</b> <span className="muted">o per i criteri di un ticket</span></summary><div className="row" style=${{ marginTop: 8 }}>
        <select aria-label="Cosa" value=${scope} disabled=${!!ticket.trim()} onChange=${(e) => setScope(e.target.value)}><option value="staged">file in staging</option><option value="range:@{u}..HEAD">il push in corso</option><option value="commit:HEAD">l'ultimo commit</option></select>
        <label htmlFor="tk" className="muted">oppure ticket</label><input id="tk" type="text" style=${{ width: 130 }} placeholder="PROJ-123" value=${ticket} onChange=${(e) => setTicket(e.target.value)} />
        <button onClick=${() => start(ticket.trim() ? { kind: "tests", ticket: ticket.trim().toUpperCase() } : { kind: "tests", spec: scope })}>Scrivi i test</button></div></details>
      ${job}
      <h2>Test proposti</h2>
      <p className="muted">Ogni test è stato eseguito in una copia del progetto, e deve <b>fallire quando la funzione viene svuotata</b>: se passa comunque, non prova niente e te lo dice. Li accetti uno per uno.</p>
      <label className="check"><input type="checkbox" checked=${done} onChange=${(e) => setDone(e.target.checked)} /> mostra anche quelli già decisi</label>
      ${s.error && html`<p className="banner">${s.error}</p>`}
      ${d && !items.length && html`<p className="muted">Nessun test aspetta una tua decisione.</p>`}
      <ul className="plain">${items.map((t) => { const st = TEST_ST[t.status] || ["?", t.status, ""];
        return html`<li key=${t.id} className="card">
          <div className="row"><span className=${"chip " + st[2]}><span aria-hidden="true">${st[0]}</span> ${st[1]}</span><b>${t.symbol || (t.ticket + " " + t.criterion)}</b>${t.accepted ? html`<span className="chip ok">accettato</span>` : null}</div>
          <div className="muted" style=${{ overflowWrap: "anywhere" }}>${t.file}${t.path ? " → " : ""}<code>${t.path}</code></div>
          ${(t.covers || []).length > 0 && html`<ul className="places">${t.covers.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul>`}
          ${t.notes && html`<p className="muted small">${t.notes}</p>`}
          ${t.content && html`<details><summary>Vedi il test</summary><pre className="code" style=${{ padding: 10, whiteSpace: "pre" }}>${t.content}</pre>${t.output && html`<pre className="code" style=${{ padding: 10 }}>${t.output}</pre>`}</details>`}
          ${waiting(t) && !["unsafe", "skipped", "error"].includes(t.status) && t.content && html`<div className="row" style=${{ marginTop: 6 }}>
            ${["weak", "failing", "unverified"].includes(t.status)
              ? html`<button disabled=${!!busy} onClick=${() => act("a" + t.id, () => api("POST", `/tests/${t.id}/accept`, { force: true }), (x) => `Scritto ${x.written}`)}>Accetta lo stesso</button>`
              : html`<button className="primary" disabled=${!!busy} onClick=${() => act("a" + t.id, () => api("POST", `/tests/${t.id}/accept`, {}), (x) => `Scritto ${x.written}`)}>✔ Accetta</button>`}
            <button className="danger" disabled=${!!busy} onClick=${() => act("d" + t.id, () => api("POST", `/tests/${t.id}/discard`), "Rifiutato")}>✘ Rifiuta</button></div>`}
        </li>`; })}</ul></div>`;
  }

  // ---------------------------------------------------------------- nuova review
  const STEPS = [["static", "Strumenti", "regole del codice, sicurezza, segreti, librerie, funzioni scollegate, strutture ripetute"], ["tests", "Test", "esegue i test e misura cosa non provano"], ["model", "Modello", "legge il codice e cerca i difetti che gli strumenti non vedono"], ["fixes", "Modifiche", "propone come risolvere ogni problema aperto"]];
  function NewReviewPage({ toast }) {
    const [refs] = useLoad(() => api("GET", "/git/refs"), []);
    const [conf] = useLoad(() => api("GET", "/settings"), []);
    const [kind, setKind] = useState("all");
    const [commit, setCommit] = useState("");
    const [base, setBase] = useState("");
    const [dirs, setDirs] = useState([]);
    const [other, setOther] = useState("");
    const [steps, setSteps] = useState(["static", "model"]);
    const [llm, setLlm] = useState("default");
    const [deps, setDeps] = useState(true);
    const [recheck, setRecheck] = useState(false);
    const [lenses, setLenses] = useState(null);
    const [sets, setSets] = useState({});
    const [prev, setPrev] = useState(null);
    const [job, start] = useJob(toast, () => true);
    const r = refs.data, c = conf.data;
    useEffect(() => { if (r) { setCommit((x) => x || (r.commits[0] && r.commits[0].sha) || ""); setBase((x) => x || (r.commits[1] && r.commits[1].sha) || ""); if (r.staged) setKind("staged"); } }, [r]);
    useEffect(() => { if (c && lenses === null) setLenses(c.lenses.filter((l) => l.enabled).map((l) => l.id)); }, [c]);
    const folders = [...dirs, ...other.split(",").map((x) => x.trim()).filter(Boolean)];
    const spec = kind === "all" ? "all" : kind === "staged" ? "staged" : kind === "commit" ? `commit:${commit}` : kind === "range" ? `range:${base}..HEAD` : `dir:${folders.join(",")}`;
    useEffect(() => {
      let live = true; setPrev(null);
      if (!r) return;
      const t = setTimeout(() => api("GET", `/scope?spec=${encodeURIComponent(spec)}`).then((d) => live && setPrev(d)).catch((e) => live && setPrev({ error: e.message })), 250);
      return () => { live = false; clearTimeout(t); };
    }, [spec, !!r]);
    if (refs.error || conf.error) return html`<p className="banner">${refs.error || conf.error}</p>`;
    if (!r || !c || lenses === null) return html`<p className="muted">${spin} Carico…</p>`;
    const toggle = (list, x, on) => (on ? [...list, x] : list.filter((y) => y !== x));
    const opt = (v, label, extra) => html`<div><label className="check"><input type="radio" name="kind" checked=${kind === v} onChange=${() => setKind(v)} /> ${label}</label>${kind === v && extra ? html`<div className="indent">${extra}</div>` : ""}</div>`;
    const commits = (label, value, set) => html`<select aria-label=${label} value=${value} onChange=${(e) => set(e.target.value)}>${r.commits.map((x) => html`<option key=${x.sha} value=${x.sha}>${x.sha} · ${x.subject.slice(0, 60)}</option>`)}</select>`;
    const model = steps.includes("model");
    const num = (k) => html`<div className="row"><label className="grow" htmlFor=${"n-" + k}>${c.schema[k].label}</label><input id=${"n-" + k} type="number" style=${{ width: 110 }} min=${c.schema[k].min} max=${c.schema[k].max} value=${sets[k] !== undefined ? sets[k] : c.values[k]} onChange=${(e) => setSets({ ...sets, [k]: parseInt(e.target.value || "0", 10) })} /></div>`;
    const go = () => start({ kind: "review", spec, steps, llm, deps, recheck_deps: recheck, settings: { ...(model ? { "llm.lenses": lenses } : {}), ...sets } });
    return html`<div><h1>Nuova review</h1>
      <section className="card" role="radiogroup" aria-label="Cosa rivedere"><b>Cosa rivedere</b>
        ${opt("staged", `Le modifiche in staging (${r.staged} file)`)}
        ${opt("commit", "Un commit", commits("Commit", commit, setCommit))}
        ${opt("range", "Da un commit fino a oggi", commits("Da", base, setBase))}
        ${opt("dir", "Una o più cartelle, con tutto quello che contengono", html`<div className="row">${r.dirs.map((x) => html`<label key=${x} className="check"><input type="checkbox" checked=${dirs.includes(x)} onChange=${(e) => setDirs(toggle(dirs, x, e.target.checked))} /> ${x}</label>`)}</div>
          <input type="text" aria-label="Altre cartelle" style=${{ width: "100%" }} placeholder="altre, separate da virgola: src/api, tools/windows" value=${other} onChange=${(e) => setOther(e.target.value)} />`)}
        ${opt("all", "Tutto il progetto")}
        <p className="muted" aria-live="polite">${!prev ? "…" : prev.error ? prev.error : `${prev.files} file${prev.changed_lines !== null ? `, ${prev.changed_lines} righe cambiate` : ", ogni riga conta come toccata"}.`}</p></section>
      <section className="card"><b>Livelli</b> <span className="muted">uno solo o più insieme, sempre in quest'ordine</span>
        ${STEPS.map(([k, name, what], i) => html`<div key=${k}><label className="check"><input type="checkbox" checked=${steps.includes(k)} onChange=${(e) => setSteps(toggle(steps, k, e.target.checked))} /> <span><b>${i + 1}. ${name}</b> <span className="muted">${what}</span></span></label>
          ${k === "static" && steps.includes("static") && html`<div className="indent"><label className="check"><input type="checkbox" checked=${deps} onChange=${(e) => setDeps(e.target.checked)} /> anche le librerie</label>${deps && html`<label className="check"><input type="checkbox" checked=${recheck} onChange=${(e) => setRecheck(e.target.checked)} /> richiedi di nuovo agli archivi pubblici</label>`}</div>`}</div>`)}</section>
      ${model && html`<section className="card"><b>Cosa cerca il modello</b><div className="row">${c.lenses.map((l) => html`<label key=${l.id} className="check"><input type="checkbox" checked=${lenses.includes(l.id)} onChange=${(e) => setLenses(toggle(lenses, l.id, e.target.checked))} /> ${l.name}</label>`)}</div>
        <div className="row"><label htmlFor="llm">Quello che trova</label><select id="llm" value=${llm} onChange=${(e) => setLlm(e.target.value)}><option value="default">come da impostazioni</option><option value="advisory">è solo un consiglio</option><option value="blocking">può bloccare il push</option></select></div>
        <details><summary>Come fare le domande</summary>${["llm.lenses_per_call", "llm.packet_lines", "llm.workers", "llm.max_units", "llm.max_calls"].map((k) => html`<${React.Fragment} key=${k}>${num(k)}<//>`)}</details></section>`}
      <button className="primary" disabled=${!prev || !!prev.error || !prev.files || !steps.length || (model && !lenses.length)} onClick=${go}>▶ Avvia la review</button>
      ${job}</div>`;
  }

  function RunPage({ id, toast }) { return html`<div><h1>Lavoro #${id}</h1><${RunCard} key=${id} run=${id} toast=${toast} /></div>`; }

  Object.assign(window.Aigit, { plural, SubNav, RunningElsewhere, RunPage, FixView, FixesPage, BulkPage, CommitsPage, RereadCard, StructurePage, TestsPage, NewReviewPage, PatternBody, OrphanBody, FST });
})();
