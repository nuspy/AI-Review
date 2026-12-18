/* aigit GUI: React (UMD) + htm, nessun passaggio di build. Routing a hash: #/  #/review/N  #/finding/N  #/fix/N  #/spec  #/tickets */
(function () {
  const { useState, useEffect, useMemo, useRef, useCallback } = React;
  const html = htm.bind(React.createElement);
  const TOKEN = document.querySelector('meta[name="aigit-token"]').content;
  const SEV_IT = { critical: "critica", high: "alta", medium: "media", low: "bassa", info: "info" };
  const SEV_N = { critical: 4, high: 3, medium: 2, low: 1, info: 0 };
  const STATUS_IT = { open: "aperto", false_positive: "falso positivo", accepted: "rischio accettato", deferred: "rinviato", fixed: "corretto" };
  const VERD_IT = { verified: "verificata", partial: "verificata in parte", unverified: "non verificata", failed: "fallita" };

  async function api(method, path, body) {
    const res = await fetch("/api" + path, {
      method, headers: { "X-Aigit-Token": TOKEN, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* risposta vuota */ }
    if (!res.ok) throw new Error((data && (data.detail || data.error)) || `errore ${res.status}`);
    return data;
  }

  function useRoute() {
    const parse = () => { const p = (location.hash || "#/").slice(1).split("/").filter(Boolean); return { page: p[0] || "review", id: p[1] ? Number(p[1]) || p[1] : null }; };
    const [r, setR] = useState(parse);
    useEffect(() => { const f = () => setR(parse()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
    return r;
  }

  function useLoad(fn, deps) {
    const [s, setS] = useState({ loading: true, data: null, error: "" });
    const reload = useCallback(() => {
      setS((o) => ({ ...o, loading: true }));
      return fn().then((data) => setS({ loading: false, data, error: "" })).catch((e) => setS({ loading: false, data: null, error: e.message }));
    }, deps);
    useEffect(() => { reload(); }, [reload]);
    return [s, reload, (d) => setS({ loading: false, data: d, error: "" })];
  }

  function Sev({ label }) {
    return html`<span className=${"sev s" + SEV_N[label]}>${SEV_IT[label] || label}</span>`;
  }

  // ---------------------------------------------------------------- diff in stile GitHub
  function Marked({ text, marks }) {
    if (!marks || !marks.length) return text || " ";
    const out = []; let pos = 0;
    marks.slice().sort((a, b) => a[0] - b[0]).forEach(([a, b], i) => {
      out.push(text.slice(pos, a)); out.push(html`<mark key=${i}>${text.slice(a, b)}</mark>`); pos = b;
    });
    out.push(text.slice(pos));
    return out;
  }
  const SIGN = { add: "+", del: "-", ctx: " " };
  const SIGN_WORD = { add: "riga aggiunta", del: "riga tolta", ctx: "riga invariata" };
  function DiffTable({ diff }) {
    if (!diff.hunks.length) return html`<p className="muted" style=${{ padding: "8px 12px" }}>Nessuna differenza.</p>`;
    return html`<div className="aig-scroll"><table className="aig-diff"><tbody>
      ${diff.hunks.map((h, i) => html`<${React.Fragment} key=${i}>
        <tr className="aig-hunk"><td className="aig-no"></td><td className="aig-no"></td><td className="aig-sign"></td><td className="aig-code">${h.header}</td></tr>
        ${h.lines.map((l, j) => html`<tr key=${j} className=${"aig-" + l.kind}>
          <td className="aig-no">${l.old ?? ""}</td><td className="aig-no">${l.new ?? ""}</td>
          <td className="aig-sign" aria-label=${SIGN_WORD[l.kind]}>${SIGN[l.kind]}</td>
          <td className="aig-code"><${Marked} text=${l.text} marks=${l.marks} /></td></tr>`)}
      <//>`)}
    </tbody></table></div>`;
  }

  // ---------------------------------------------------------------- correzione: diff, modifica inline, applicazione
  function FixView({ fixId, toast, onChange }) {
    const [s, reload, setData] = useLoad(() => api("GET", `/fixes/${fixId}`), [fixId]);
    const [busy, setBusy] = useState("");
    const [editing, setEditing] = useState({});     // path -> testo in modifica
    const [confirm, setConfirm] = useState("");     // "" | "all" | path
    const [onBranch, setOnBranch] = useState(false);   // applica su un ramo nuovo (git switch -c), mai un commit
    const [branchName, setBranchName] = useState("");
    const fix = s.data;
    const isTicket = !!fix && String(fix.fingerprint || "").startsWith("ticket-implement:");

    async function act(name, fn, ok) {
      setBusy(name);
      try { const d = await fn(); if (d && d.files) setData(d); toast(ok(d)); if (onChange) onChange(); return true; }
      catch (e) { toast(e.message, true); return false; }
      finally { setBusy(""); setConfirm(""); }
    }
    if (s.loading && !fix) return html`<p className="muted"><span className="spin"></span> Carico la correzione…</p>`;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    const pending = fix.files.filter((f) => !f.applied);
    const risky = fix.verification === "failed" || fix.verification === "unverified";
    const dirty = fix.files.some((f) => f.edited);
    return html`<section aria-label="Correzione proposta">
      <div className="row">
        <h2 style=${{ margin: 0 }}>Correzione proposta #${fix.id}</h2>
        <span className=${"verd " + fix.verification}>${VERD_IT[fix.verification] || fix.verification}</span>
        <span className="chip">${fix.status === "applied" ? "applicata" : fix.status === "partial" ? "applicata in parte" : fix.status === "discarded" ? "scartata" : "proposta"}</span>
        <span className="chip">modello ${fix.model || "-"}</span>
      </div>
      ${fix.explanation && html`<p>${fix.explanation}</p>`}
      <ul className="checks">${fix.checks.map((c, i) => html`<li key=${i}>${c.ok === true ? "✔ " : c.ok === false ? "✘ " : "– "}<b>${c.name}</b>: ${c.detail}</li>`)}</ul>
      ${dirty && html`<p className="banner">Hai modificato a mano questa correzione: la verifica non vale più, rifalla prima di applicare.</p>`}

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
                <label className="muted" htmlFor=${"ed-" + f.path}>Testo del file dopo la correzione (si salva senza toccare il progetto)</label>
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
            : html`<${DiffTable} diff=${f.diff} />`}
          ${!isEditing && !f.applied && fix.status !== "discarded" && html`<div className="file-actions" style=${{ padding: "8px 12px" }}>
            <button disabled=${!!busy} onClick=${() => setEditing({ ...editing, [f.path]: f.new_text })}>✎ Modifica</button>
            ${f.edited && html`<button disabled=${!!busy} onClick=${() => act("revert", () => api("DELETE", `/fixes/${fix.id}/files?path=${encodeURIComponent(f.path)}`), () => "Ripristinata la proposta del modello")}>↺ Ripristina proposta</button>`}
            ${confirm === f.path
              ? html`<span className="row"><span>Scrivo solo <code>${f.path}</code> nel progetto, senza commit.</span>
                  <button className="primary" disabled=${!!busy} onClick=${() => act("apply", () => api("POST", `/fixes/${fix.id}/apply`, { files: [f.path], force: risky }), (d) => `Scritto: ${d.written.join(", ")}`)}>Sì, sostituisci</button>
                  <button onClick=${() => setConfirm("")}>No</button></span>`
              : html`<button disabled=${!!busy} onClick=${() => setConfirm(f.path)}>⇄ Sostituisci solo questo file</button>`}
          </div>`}
        </div>`;
      })}

      ${fix.status !== "discarded" && fix.status !== "applied" && html`<div className="fix-actions">
        ${confirm === "all"
          ? html`<span className="row grow"><span>${risky ? "La verifica non è riuscita: applico lo stesso? " : ""}Scrivo ${pending.length} file nel progetto, senza commit.</span>
              <label className="check"><input type="checkbox" checked=${onBranch} onChange=${(e) => setOnBranch(e.target.checked)} /> su un ramo nuovo</label>
              ${onBranch && html`<input type="text" aria-label="Nome del ramo" style=${{ width: 220 }} value=${branchName} placeholder=${isTicket ? "automatico: CHIAVE-titolo" : "nome del ramo"} onChange=${(e) => setBranchName(e.target.value)} />`}
              <button className="primary" disabled=${!!busy || (onBranch && !isTicket && !branchName.trim())} onClick=${() => act("apply", () => api("POST", `/fixes/${fix.id}/apply`, { force: risky, ...(onBranch ? { branch: branchName.trim() || "auto" } : {}) }), (d) => `Scritto: ${d.written.join(", ")}` + (d.branch ? ` sul ramo nuovo ${d.branch}` : ""))}>Sì, sostituisci tutto</button>
              <button onClick=${() => setConfirm("")}>No</button></span>`
          : html`<button className="primary" disabled=${!!busy || !pending.length} onClick=${() => setConfirm("all")}>⇄ ${risky ? "Applica comunque" : "Sostituisci tutto"}</button>`}
        <button disabled=${!!busy} onClick=${() => act("verify", () => api("POST", `/fixes/${fix.id}/verify`), (d) => "Verifica: " + (VERD_IT[d.verification] || d.verification))}>${busy === "verify" ? html`<span className="spin"></span>` : "✓"} Verifica di nuovo</button>
        <button className="danger" disabled=${!!busy} onClick=${() => act("discard", () => api("POST", `/fixes/${fix.id}/discard`).then(() => ({ ...fix, status: "discarded", files: fix.files })), () => "Correzione scartata")}>Scarta</button>
      </div>`}
      <details className="cmds"><summary>Gli stessi comandi da terminale</summary>
        <div><code>aigit fix show ${fix.id}</code> rivedere</div>
        <div><code>aigit fix apply ${fix.id}</code> sostituire tutto nel progetto (nessun commit)</div>
        <div><code>aigit fix apply ${fix.id} --branch${isTicket ? "" : " NOME"}</code> farlo su un ramo nuovo</div>
        <div><code>aigit fix apply ${fix.id} --file ${fix.files[0] ? fix.files[0].path : "<percorso>"}</code> sostituire un solo file</div>
        <div><code>aigit fix discard ${fix.id}</code> scartare</div>
      </details>
    </section>`;
  }

  // ---------------------------------------------------------------- finding
  function FindingPage({ id, toast }) {
    const [s, reload] = useLoad(() => api("GET", `/findings/${id}`), [id]);
    const [busy, setBusy] = useState(false);
    const f = s.data;
    if (s.loading && !f) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    const live = f.fixes.filter((x) => x.status !== "discarded");
    const mark = (status) => api("POST", `/findings/${f.id}/mark`, { status }).then(() => { toast("Segnato: " + STATUS_IT[status]); reload(); }).catch((e) => toast(e.message, true));
    return html`<div>
      <p><a href="#/">← Tutti i problemi</a></p>
      <div className="row"><${Sev} label=${f.severity_label} />
        ${f.blocking && html`<span className="chip block">BLOCCA IL PUSH</span>`}
        ${f.status !== "open" && html`<span className="chip warn">${STATUS_IT[f.status] || f.status} · non blocca</span>`}
        ${f.preexisting && html`<span className="chip">preesistente</span>`}</div>
      <h1>${f.message}</h1>
      <p className="muted"><code>${f.file}${f.line ? ":" + f.line : ""}</code> · <code>${f.source}:${f.rule_id}</code> · confidenza ${Math.round((f.confidence || 0) * 100)}% · id <code>${f.fingerprint.slice(0, 8)}</code></p>
      ${f.code && html`<pre className="code" aria-label="Codice">${f.code.lines.map((l, i) => {
        const n = f.code.start + i; const hl = n >= f.code.highlight[0] && n <= f.code.highlight[1];
        return html`<span key=${n} className=${"ln" + (hl ? " hl" : "")}><span className="no">${n}</span>${l || " "}</span>`;
      })}</pre>`}
      ${f.suggestion && html`<div className="card"><b>Suggerimento</b><p style=${{ margin: "4px 0 0" }}>${f.suggestion}</p></div>`}
      ${f.triage && html`<p className="muted">Triage del modello: <b>${f.triage.verdict}</b> — ${f.triage.reason}</p>`}
      ${f.judge && html`<p className="muted">Giudice: <b>${f.judge.verdict}</b> — ${f.judge.reason}</p>`}
      <div className="row" style=${{ margin: "12px 0" }}>
        ${f.status === "open"
          ? html`<button onClick=${() => mark("false_positive")}>Falso positivo</button><button onClick=${() => mark("accepted")}>Rischio accettato</button><button onClick=${() => mark("deferred")}>Rinvia</button>`
          : html`<button onClick=${() => mark("open")}>Riapri</button>`}
        <button className="primary" disabled=${busy} onClick=${() => { setBusy(true); api("POST", `/findings/${f.id}/fix`, {}).then(() => { toast("Correzione generata"); reload(); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); }}>
          ${busy ? html`<span className="spin"></span>` : "✨"} ${live.length ? "Genera un'altra correzione" : "Genera correzione"}</button>
      </div>
      ${busy && html`<p className="muted">Il modello sta scrivendo e verificando la correzione: può volerci un po'.</p>`}
      <${Related} id=${f.id} />
      ${live.length ? html`<${FixView} key=${live[0].id} fixId=${live[0].id} toast=${toast} onChange=${reload} />`
        : html`<p className="muted">Nessuna correzione ancora. Con «Genera correzione» il modello la scrive, la prova in una copia temporanea del progetto e te la mostra come diff: il progetto non cambia finché non scegli di sostituire.</p>`}
    </div>`;
  }

  // ---------------------------------------------------------------- elenco problemi con filtro E / O / NON (+ maiuscole, parola intera, regex)
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  function makeMatcher(query, o) {
    const terms = query.split(/\s+/).filter(Boolean).map((t) => { const neg = t.startsWith("-") && t.length > 1; return { neg, alts: (neg ? t.slice(1) : t).split("|").filter(Boolean) }; });
    let bad = false;
    const test = (hay, p) => {
      if (o.re) { try { return new RegExp(p, o.cs ? "" : "i").test(hay); } catch (e) { bad = true; return false; } }
      const h = o.cs ? hay : hay.toLowerCase(), q = o.cs ? p : p.toLowerCase();
      if (o.word) return new RegExp("(^|[^\\p{L}\\p{N}_])" + esc(q) + "($|[^\\p{L}\\p{N}_])", "u").test(h);
      return h.includes(q);
    };
    const fn = (item) => {
      const hay = `${item.file} ${item.rule_id} ${item.source} ${item.message} ${item.category} ${item.severity_label} ${SEV_IT[item.severity_label]} ${STATUS_IT[item.status] || ""}`;
      return terms.every((t) => { const hit = t.alts.some((p) => test(hay, p)); return t.neg ? !hit : hit; });
    };
    fn.invalid = () => bad;
    return fn;
  }

  function Compare({ current, reviews, toast }) {
    const [other, setOther] = useState("");
    const [d, setD] = useState(null);
    const older = reviews.filter((r) => r.id < current);
    useEffect(() => { setD(null); if (other) api("GET", `/reviews/${other}/compare/${current}`).then(setD).catch((e) => toast(e.message, true)); }, [other, current]);
    if (!older.length) return null;
    const list = (title, items, cls) => html`<div><b>${title} (${items.length})</b>${items.map((f) => html`<div key=${f.id} className="row" style=${{ margin: "4px 0" }}><${Sev} label=${f.severity_label} /> <a href=${"#/finding/" + f.id}><code>${f.file}${f.line ? ":" + f.line : ""}</code></a> <span className="muted">${f.rule}</span></div>`)}</div>`;
    return html`<details className="card acc"><summary><b>Confronta con una review precedente</b></summary>
      <div className="row" style=${{ margin: "8px 0" }}><label htmlFor="cmp" className="muted">Rispetto a</label>
        <select id="cmp" value=${other} onChange=${(e) => setOther(e.target.value)}><option value="">scegli…</option>${older.map((r) => html`<option key=${r.id} value=${r.id}>#${r.id} · ${r.scope}</option>`)}</select></div>
      ${d && html`<div>${list("Nuovi", d.new)}${list("Corretti", d.fixed)}<p className="muted">${d.same.length} invariati.</p></div>`}
    </details>`;
  }

  function ReviewPage({ id, reviews, toast }) {
    const rid = id || (reviews[0] && reviews[0].id);
    const [s] = useLoad(() => (rid ? api("GET", `/reviews/${rid}`) : Promise.resolve(null)), [rid]);
    const [q, setQ] = useState("");
    const [grey, setGrey] = useState(true);
    const [sort, setSort] = useState("sev");
    const [o, setO] = useState({ cs: false, word: false, re: false });
    const [fmt, setFmt] = useState("html");
    const [exporting, setExporting] = useState(false);
    const rv = s.data;
    const matcher = useMemo(() => makeMatcher(q, o), [q, o]);
    const list = useMemo(() => {
      if (!rv) return [];
      const l = rv.findings.filter((f) => matcher(f) && (grey || f.status === "open"));
      const key = { sev: (a, b) => b.severity - a.severity || a.file.localeCompare(b.file), file: (a, b) => a.file.localeCompare(b.file) || (a.line || 0) - (b.line || 0), rule: (a, b) => a.rule_id.localeCompare(b.rule_id) }[sort];
      return l.sort(key);
    }, [rv, matcher, grey, sort]);
    if (!rid) return html`<div className="card"><h1>Nessuna review ancora</h1><p>Lancia una review dalla scheda <a href="#/new">Nuova</a>, oppure <code>aigit review</code>, oppure fai un <code>git push</code> con l'hook installato.</p></div>`;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!rv) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const counts = {}; rv.findings.filter((f) => f.status === "open").forEach((f) => { counts[f.severity_label] = (counts[f.severity_label] || 0) + 1; });
    const flag = (k, label, title) => html`<label className="check" title=${title}><input type="checkbox" checked=${o[k]} onChange=${(e) => setO({ ...o, [k]: e.target.checked })} /> ${label}</label>`;
    return html`<div>
      <div className="row"><h1 className="grow" style=${{ margin: 0, overflowWrap: "anywhere", minWidth: 0 }}>Review #${rv.id} <span className="muted" style=${{ fontWeight: 400 }}>${rv.scope}</span></h1>
        <span className=${"chip " + (rv.blocked ? "block" : "ok")}>${rv.blocked ? "PUSH BLOCCATO" : "push consentito"}</span></div>
      <p className="row">${["critical", "high", "medium", "low", "info"].filter((k) => counts[k]).map((k) => html`<span key=${k}><${Sev} label=${k} /> ${counts[k]}</span>`)}
        ${!Object.keys(counts).length && html`<span className="muted">nessun problema aperto</span>`}</p>
      ${rv.llm && rv.llm.plan && html`<p className="muted">Sessioni da <code>reviews.md</code>: ${rv.llm.plan.steps.join(" · ")}</p>`}
      <div className="row card">
        <div className="grow"><label className="muted" htmlFor="q">Filtra: spazio = E · <code>a|b</code> = O · <code>-parola</code> = NON</label>
          <input id="q" type="search" style=${{ width: "100%" }} value=${q} placeholder="es. bandit -test alta|media" onChange=${(e) => setQ(e.target.value)} /></div>
        <div><label className="muted" htmlFor="sort">Ordina</label><br/><select id="sort" value=${sort} onChange=${(e) => setSort(e.target.value)}>
          <option value="sev">gravità</option><option value="file">file</option><option value="rule">regola</option></select></div>
        <div className="row" style=${{ flexBasis: "100%" }}>${flag("cs", "Maiuscole/minuscole", "distingue A da a")}${flag("word", "Parola intera", "«log» non trova «login»")}${flag("re", "Espressione regolare", "ogni termine è una regex")}
          <label className="check"><input type="checkbox" checked=${grey} onChange=${(e) => setGrey(e.target.checked)} /> mostra anche i grigi</label>
          ${o.re && matcher.invalid() && html`<span className="chip block">espressione non valida</span>`}</div>
      </div>
      <div className="row" style=${{ margin: "6px 0" }}>
        <span className="muted grow" aria-live="polite">${list.length} di ${rv.findings.length} problemi</span>
        <label className="muted" htmlFor="fmt">Esporta</label>
        <select id="fmt" value=${fmt} onChange=${(e) => setFmt(e.target.value)}><option value="html">HTML</option><option value="md">Markdown</option><option value="pdf">PDF</option><option value="sarif">SARIF</option><option value="json">JSON</option><option value="bundle">Tutto (zip)</option></select>
        <button disabled=${exporting} onClick=${() => { setExporting(true); download(`/reviews/${rv.id}/export?format=${fmt}`, `review-${rv.id}.${fmt}`).then((n) => toast("Scaricato " + n)).catch((e) => toast(e.message, true)).finally(() => setExporting(false)); }}>${exporting ? html`<span className="spin"></span>` : "⭳"} Scarica</button>
      </div>
      <${Charts} findings=${rv.findings} onPick=${setQ} />
      <${Compare} current=${rv.id} reviews=${reviews} toast=${toast} />
      <ul className="findings">${list.map((f) => html`<li key=${f.id} className=${`finding s${SEV_N[f.severity_label]}` + (f.status !== "open" ? " grey" : "")}>
        <a className="item" href=${"#/finding/" + f.id}>
          <div className="row"><${Sev} label=${f.severity_label} />
            ${f.blocking && html`<span className="chip block">BLOCCA</span>`}
            ${f.status !== "open" && html`<span className="chip">${STATUS_IT[f.status] || f.status}</span>`}
            ${f.preexisting && html`<span className="chip">preesistente</span>`}
            ${f.fix && html`<span className=${"chip " + (f.fix.verification === "verified" ? "ok" : "warn")}>correzione ${VERD_IT[f.fix.verification] || ""}</span>`}</div>
          <div className="where">${f.file}${f.line ? ":" + f.line : ""} · ${f.source}:${f.rule_id}</div>
          <p className="msg">${f.message}</p></a></li>`)}</ul>
    </div>`;
  }

  // ---------------------------------------------------------------- grafici (barre in HTML: leggibili, scalabili, senza scroll orizzontale)
  const SEV_ORDER = ["critical", "high", "medium", "low", "info"];
  function Charts({ findings, onPick }) {
    const open = findings.filter((f) => f.status === "open");
    if (!open.length) return null;
    const cats = {}, dirs = {};
    open.forEach((f) => {
      (cats[f.category || "altro"] = cats[f.category || "altro"] || { total: 0 })[f.severity_label] = ((cats[f.category || "altro"][f.severity_label]) || 0) + 1;
      cats[f.category || "altro"].total += 1;
      const d = f.file && f.file.includes("/") ? f.file.split("/")[0] : f.file ? "(radice)" : "(senza file)";
      const o = dirs[d] = dirs[d] || { total: 0, worst: 0 };
      o.total += 1; o.worst = Math.max(o.worst, SEV_N[f.severity_label]);
    });
    const catRows = Object.entries(cats).sort((a, b) => b[1].total - a[1].total).slice(0, 10);
    const maxCat = Math.max(...catRows.map(([, v]) => v.total));
    const dirRows = Object.entries(dirs).sort((a, b) => b[1].worst - a[1].worst || b[1].total - a[1].total).slice(0, 8);
    const maxDir = Math.max(...dirRows.map(([, v]) => v.total));
    const worstName = (n) => SEV_ORDER.find((k) => SEV_N[k] === n);
    return html`<details className="card acc"><summary><b>Grafici</b> <span className="muted">gravità per categoria · problemi per cartella</span></summary>
      <h3 style=${{ margin: "10px 0 4px" }}>Gravità per categoria</h3>
      <div className="row muted" aria-hidden="true">${SEV_ORDER.map((k) => html`<span key=${k}><span className=${"sev s" + SEV_N[k]}>${SEV_IT[k]}</span></span>`)}</div>
      <ul className="bars" aria-label="Problemi aperti per categoria e gravità">${catRows.map(([name, v]) => html`<li key=${name}>
        <div className="bar-label"><span>${name}</span> <b>${v.total}</b></div>
        <div className="bar" style=${{ width: Math.max(8, Math.round(v.total / maxCat * 100)) + "%" }}>${SEV_ORDER.filter((k) => v[k]).map((k) => html`<span key=${k} className=${"seg s" + SEV_N[k]} style=${{ flexGrow: v[k] }} title=${SEV_IT[k] + ": " + v[k]}>${v[k]}<span className="seg-name"> ${SEV_IT[k]}</span></span>`)}</div>
        <div className="muted" style=${{ fontSize: 13 }}>${SEV_ORDER.filter((k) => v[k]).map((k) => SEV_IT[k] + " " + v[k]).join(" · ")}</div></li>`)}</ul>
      <h3 style=${{ margin: "14px 0 4px" }}>Problemi per cartella</h3>
      <p className="muted" style=${{ margin: "0 0 4px" }}>Tocca una riga per filtrare l'elenco.</p>
      <ul className="bars" aria-label="Problemi aperti per cartella">${dirRows.map(([name, v]) => html`<li key=${name}>
        <button className="bar-btn" onClick=${() => onPick(name === "(radice)" || name === "(senza file)" ? "" : name + "/")}>
          <span className="bar-label"><span>${name}</span> <span>${v.total} · peggiore: ${SEV_IT[worstName(v.worst)]}</span></span>
          <span className=${"bar seg s" + v.worst} style=${{ display: "block", width: Math.max(8, Math.round(v.total / maxDir * 100)) + "%", minHeight: 14 }}></span></button></li>`)}</ul>
    </details>`;
  }

  // ---------------------------------------------------------------- reviews.md e sessioni
  function SpecPage({ toast }) {
    const [s, reload] = useLoad(() => api("GET", "/spec"), []);
    const [text, setText] = useState(null);
    const [busy, setBusy] = useState("");
    useEffect(() => { if (s.data && text === null) setText(s.data.text); }, [s.data]);
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!s.data || text === null) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const sp = s.data, plan = sp.plan, dirty = text !== sp.text;
    const save = () => { setBusy("save"); return api("PUT", "/spec", { text }).then(() => { toast("reviews.md salvato"); return reload().then(() => setText(null)); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    const refresh = () => { setBusy("plan"); api("POST", "/plan/refresh").then((d) => { toast("Sessioni rifatte" + (d.note ? ": " + d.note : "")); return reload(); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    return html`<div>
      <h1><code>${sp.path}</code> — regole di review del progetto</h1>
      <p className="muted">Scrivi in linguaggio normale cosa vuoi controllare in più. Il modello divide le richieste in sessioni separate, così nessun controllo si diluisce tra gli altri.</p>
      <label className="muted" htmlFor="spec">Contenuto (Markdown)</label>
      <textarea id="spec" className="mono editor" spellCheck=${false} value=${text} onChange=${(e) => setText(e.target.value)}
        onKeyDown=${(e) => { if ((e.ctrlKey || e.metaKey) && e.key === "s") { e.preventDefault(); save(); } }}></textarea>
      <div className="row" style=${{ margin: "10px 0" }}>
        <button className="primary" disabled=${!dirty || !!busy} onClick=${save}>${busy === "save" ? html`<span className="spin"></span>` : "💾"} Salva</button>
        <button disabled=${dirty || !!busy} title=${dirty ? "Salva prima" : ""} onClick=${refresh}>${busy === "plan" ? html`<span className="spin"></span>` : "↻"} Rifai le sessioni</button>
        ${dirty && html`<span className="chip warn">modifiche non salvate</span>`}
      </div>
      <div className="card"><h2 style=${{ margin: "0 0 6px" }}>Sessioni di revisione</h2>
        ${plan.stale && html`<p className="banner">${plan.exists ? "reviews.md è cambiato dopo l'ultima divisione: si rifà da sola alla prossima review, o subito con «Rifai le sessioni»." : "Nessuna divisione ancora: si crea alla prima review, o subito con «Rifai le sessioni»."}</p>`}
        ${plan.steps.length ? html`<ol>${plan.steps.map((st) => html`<li key=${st.id}><b>${st.title}</b>
            ${st.blocking && html` <span className="chip block">bloccante</span>`} <span className="chip">gravità max ${SEV_IT[st.severity_cap] || st.severity_cap}</span>
            ${st.files.length ? html` <span className="chip">solo ${st.files.join(", ")}</span>` : ""}
            <div className="muted">${st.instructions}</div></li>`)}</ol>` : html`<p className="muted">Nessuna sessione.</p>`}
        ${plan.ignored.length ? html`<p className="muted">Non verificabili leggendo il codice: ${plan.ignored.map((i) => i.text).join(" · ")}</p>` : ""}
        <p className="muted">Da terminale: <code>aigit plan refresh</code> · <code>aigit plan show</code></p>
      </div>
    </div>`;
  }

  // ---------------------------------------------------------------- download con il token (un link semplice non lo porterebbe)
  async function download(path, fallbackName) {
    const res = await fetch("/api" + path, { headers: { "X-Aigit-Token": TOKEN } });
    if (!res.ok) { let d = null; try { d = await res.json(); } catch (e) { /* niente */ } throw new Error((d && d.detail) || `errore ${res.status}`); }
    const m = /filename="?([^";]+)"?/.exec(res.headers.get("content-disposition") || "");
    const blob = await res.blob(); const url = URL.createObjectURL(blob);
    const a = document.createElement("a"); a.href = url; a.download = m ? m[1] : fallbackName; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
    return a.download;
  }
  const ago = (t) => { if (!t) return "mai"; const s = Math.max(0, Date.now() / 1000 - t); return s < 3600 ? `${Math.round(s / 60)} min fa` : s < 172800 ? `${Math.round(s / 3600)} ore fa` : `${Math.round(s / 86400)} giorni fa`; };

  // ---------------------------------------------------------------- nuova review
  function NewReviewPage({ toast }) {
    const [refs] = useLoad(() => api("GET", "/git/refs"), []);
    const [kind, setKind] = useState("all");
    const [commit, setCommit] = useState("");
    const [base, setBase] = useState("");
    const [dir, setDir] = useState("");
    const [llm, setLlm] = useState("default");
    const [deps, setDeps] = useState(true);
    const [recheck, setRecheck] = useState(false);
    const [prev, setPrev] = useState(null);
    const [job, setJob] = useState(null);
    const r = refs.data;
    useEffect(() => { if (r) { setCommit((c) => c || (r.commits[0] && r.commits[0].sha) || ""); setBase((c) => c || (r.commits[1] && r.commits[1].sha) || ""); setDir((c) => c || r.dirs[0] || ""); if (r.staged) setKind("staged"); } }, [r]);
    const spec = kind === "all" ? "all" : kind === "staged" ? "staged" : kind === "commit" ? `commit:${commit}` : kind === "range" ? `range:${base}..HEAD` : `dir:${dir}`;
    useEffect(() => {
      let live = true; setPrev(null);
      if (!r) return;
      api("GET", `/scope?spec=${encodeURIComponent(spec)}`).then((d) => live && setPrev(d)).catch((e) => live && setPrev({ error: e.message }));
      return () => { live = false; };
    }, [spec, !!r]);
    useEffect(() => {
      if (!job || job.state !== "running") return;
      const t = setInterval(() => api("GET", `/jobs/${job.id}`).then(setJob).catch(() => {}), 1000);
      return () => clearInterval(t);
    }, [job && job.id, job && job.state]);
    const start = () => api("POST", "/reviews", { spec, llm, deps, recheck_deps: recheck }).then(setJob).catch((e) => toast(e.message, true));
    if (refs.error) return html`<p className="banner">${refs.error}</p>`;
    if (!r) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const running = job && job.state === "running";
    const opt = (v, label, extra) => html`<label className="check"><input type="radio" name="kind" checked=${kind === v} onChange=${() => setKind(v)} /> ${label} ${extra || ""}</label>`;
    return html`<div>
      <h1>Nuova review</h1>
      <div className="card" role="radiogroup" aria-label="Cosa rivedere">
        <b>Cosa rivedere</b>
        <div>${opt("staged", `Modifiche in staging (${r.staged} file)`)}</div>
        <div>${opt("commit", "Un commit", html`<select aria-label="Commit" value=${commit} disabled=${kind !== "commit"} onChange=${(e) => setCommit(e.target.value)}>${r.commits.map((c) => html`<option key=${c.sha} value=${c.sha}>${c.sha} · ${c.subject.slice(0, 50)}</option>`)}</select>`)}</div>
        <div>${opt("range", "Da un commit fino a oggi", html`<select aria-label="Da" value=${base} disabled=${kind !== "range"} onChange=${(e) => setBase(e.target.value)}>${r.commits.map((c) => html`<option key=${c.sha} value=${c.sha}>${c.sha} · ${c.subject.slice(0, 50)}</option>`)}</select>`)}</div>
        <div>${opt("dir", "Una cartella o un modulo", html`<select aria-label="Cartella" value=${dir} disabled=${kind !== "dir"} onChange=${(e) => setDir(e.target.value)}>${r.dirs.map((d) => html`<option key=${d} value=${d}>${d}</option>`)}</select>`)}</div>
        <div>${opt("all", "Tutto il progetto")}</div>
        <p className="muted" aria-live="polite">${!prev ? "…" : prev.error ? prev.error : `${prev.files} file${prev.changed_lines !== null ? `, ${prev.changed_lines} righe cambiate` : ", ogni riga conta come toccata"}.`}${prev && prev.sample && prev.sample.length ? " Es.: " + prev.sample.slice(0, 4).join(", ") : ""}</p>
      </div>
      <div className="card">
        <b>Controlli</b>
        <div className="row"><label htmlFor="llm">Modello</label>
          <select id="llm" value=${llm} onChange=${(e) => setLlm(e.target.value)}>
            <option value="default">come da impostazioni</option><option value="off">spento</option><option value="advisory">solo consigli</option><option value="blocking">può bloccare</option></select></div>
        <div><label className="check"><input type="checkbox" checked=${deps} onChange=${(e) => setDeps(e.target.checked)} /> controlla le librerie</label></div>
        <div><label className="check"><input type="checkbox" checked=${recheck} disabled=${!deps} onChange=${(e) => setRecheck(e.target.checked)} /> riverifica le librerie anche se lo stato salvato è valido</label></div>
      </div>
      <button className="primary" disabled=${running || !prev || !!prev.error || !prev.files} onClick=${start}>${running ? html`<span className="spin"></span>` : "▶"} Avvia la review</button>
      ${job && html`<div className="card" role="status" aria-live="polite">
        ${job.state === "running" && html`<p><span className="spin"></span> In corso: <b>${job.message}</b> · ${job.seconds || 0} s</p>`}
        ${job.state === "done" && html`<p><b>Finita</b> in ${job.seconds} s: ${job.findings} problemi, ${job.blocking} bloccanti → <b>${job.blocked ? "push bloccato" : "push consentito"}</b>.</p><a className="btn primary" href=${"#/review/" + job.review_id}>Apri i risultati</a>`}
        ${job.state === "error" && html`<p className="banner">${job.message}</p>`}
      </div>`}
    </div>`;
  }

  // ---------------------------------------------------------------- impostazioni
  const GROUPS = [
    ["Cosa blocca il push", ["gate.block_from", "gate.block_preexisting", "gate.fail_on_tool_missing"]],
    ["Controllo con il modello", ["gate.llm_mode", "gate.llm_unreachable", "llm.triage", "llm.triage_min_severity", "llm.triage_can_unblock", "llm.judge_from", "llm.block_from", "llm.min_confidence", "llm.max_calls", "llm.max_units", "llm.cloud_consent"]],
    ["Codice collegato mostrato al modello", ["llm.context.enabled", "llm.context.mode", "llm.context.depth", "llm.context.max_depth", "llm.context.min_score"]],
    ["Librerie", ["deps.enabled", "deps.mode", "deps.ttl_days", "deps.block_from", "deps.block_if_kev"]],
    ["Correzioni", ["fixes.auto", "fixes.verify", "fixes.run_tests"]],
    ["reviews.md", ["spec.enabled", "spec.max_steps"]],
  ];
  const ENUM_IT = { off: "spento", advisory: "solo consigli", blocking: "può bloccare", open: "non bloccare", closed: "bloccare", online: "rete", "cache-only": "solo stato salvato", offline: "offline", never: "mai", info: "info", low: "bassa", medium: "media", high: "alta", critical: "critica" };
  const ENUM_KEY = { "llm.context.mode": { auto: "per coesione", depth: "numero fisso di salti" }, "fixes.run_tests": { auto: "automatico", never: "mai" } };
  const enumLabel = (k, o) => (ENUM_KEY[k] && ENUM_KEY[k][o]) || ENUM_IT[o] || o;

  function Field({ k, sc, value, save, busy }) {
    const [draft, setDraft] = useState(null);
    const id = "f-" + k;
    if (sc.type === "bool") return html`<div><label className="check"><input id=${id} type="checkbox" checked=${!!value} disabled=${busy} onChange=${(e) => save(k, e.target.checked)} /> ${sc.label}</label></div>`;
    if (sc.enum) return html`<div className="row"><label htmlFor=${id} className="grow">${sc.label}</label><select id=${id} value=${value} disabled=${busy} onChange=${(e) => save(k, e.target.value)}>${sc.enum.map((o) => html`<option key=${o} value=${o}>${enumLabel(k, o)}</option>`)}</select></div>`;
    const commit = () => { if (draft !== null && Number(draft) !== value) save(k, sc.type === "int" ? parseInt(draft, 10) : parseFloat(draft)); setDraft(null); };
    return html`<div className="row"><label htmlFor=${id} className="grow">${sc.label}</label>
      <input id=${id} type="number" min=${sc.min} max=${sc.max} step=${sc.type === "int" ? 1 : 0.05} style=${{ width: 110 }} value=${draft !== null ? draft : value} disabled=${busy}
        onChange=${(e) => setDraft(e.target.value)} onBlur=${commit} onKeyDown=${(e) => { if (e.key === "Enter") commit(); }} /></div>`;
  }

  function LensText({ id, toast, onChange }) {
    const [open, setOpen] = useState(false);
    const [s, , setData] = useLoad(() => (open ? api("GET", `/lenses/${id}`) : Promise.resolve(null)), [open, id]);
    const [text, setText] = useState(null);
    const [busy, setBusy] = useState("");
    useEffect(() => { if (s.data) setText(s.data.text); }, [s.data]);
    const d = s.data;
    const save = () => { setBusy("save"); api("PUT", `/lenses/${id}`, { text }).then(() => { toast("Lente salvata in .aigit/lenses/"); setData({ ...d, text, override: true }); onChange(); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    const reset = () => { setBusy("reset"); api("DELETE", `/lenses/${id}`).then(() => { toast("Ripristinata la lente predefinita"); setOpen(false); setTimeout(() => setOpen(true), 0); onChange(); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    return html`<details onToggle=${(e) => setOpen(e.target.open)} style=${{ marginLeft: 28 }}><summary className="muted">Testo della lente</summary>
      ${open && s.error && html`<p className="banner">${s.error}</p>`}
      ${open && d && text !== null && html`<div><label className="muted" htmlFor=${"lt-" + id}>Intestazione YAML (id, name, category, blocking, max_severity…) e istruzioni per il modello. L'id non si cambia.</label>
        <textarea id=${"lt-" + id} className="mono editor" spellCheck=${false} rows="14" value=${text} onChange=${(e) => setText(e.target.value)}></textarea>
        <div className="row" style=${{ margin: "6px 0" }}><button className="primary" disabled=${!!busy || text === d.text} onClick=${save}>${busy === "save" ? html`<span className="spin"></span>` : "💾"} Salva</button>
          ${d.override && d.has_default && html`<button disabled=${!!busy} onClick=${reset}>Ripristina la predefinita</button>`}
          ${d.override && html`<span className="chip">versione del progetto</span>`}</div></div>`}
    </details>`;
  }

  function AddProvider({ toast, reload }) {
    const [open, setOpen] = useState(false);
    const [types, setTypes] = useState(null);
    const [f, setF] = useState({ type: "", model: "", base_url: "", api_key: "", id: "", roles: true });
    const [busy, setBusy] = useState(false);
    useEffect(() => { if (open && !types) api("GET", "/llm/types").then((d) => { setTypes(d.types); setF((o) => ({ ...o, type: o.type || "lmstudio" })); }).catch((e) => toast(e.message, true)); }, [open]);
    const t = types && types.find((x) => x.type === f.type);
    const loopback = (u) => /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:|\/|$)/i.test(u || "");
    const isLocal = !!t && (t.local || loopback(f.base_url || t.base_url));
    const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
    const save = () => { setBusy(true); api("POST", "/llm/providers", { type: f.type, model: f.model, base_url: f.base_url, api_key: f.api_key, id: f.id, roles: f.roles ? ["triage", "review", "judge", "fix", "study"] : [] })
      .then((r) => { toast(r.cloud && !r.consent ? "Aggiunto. È un provider nel cloud: non verrà usato finché non dai il consenso in «Controllo con il modello»." : "Provider aggiunto"); setF({ type: f.type, model: "", base_url: "", api_key: "", id: "", roles: true }); setOpen(false); reload(); })
      .catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    return html`<details onToggle=${(e) => setOpen(e.target.open)} style=${{ marginTop: 8 }}><summary><b>Aggiungi un provider</b></summary>
      ${open && !types && html`<p className="muted"><span className="spin"></span> Carico…</p>`}
      ${open && types && html`<div>
        <div className="row"><label htmlFor="pt" className="muted">Tipo</label><select id="pt" value=${f.type} onChange=${set("type")}>${types.map((x) => html`<option key=${x.type} value=${x.type}>${x.label}${x.local ? "" : " (cloud)"}</option>`)}</select></div>
        ${t && t.note && html`<p className="muted" style=${{ margin: "4px 0" }}>${t.note}</p>`}
        <div className="row"><label htmlFor="pm" className="muted">Modello</label><input id="pm" type="text" value=${f.model} onChange=${set("model")} placeholder="nome del modello" /></div>
        <div className="row"><label htmlFor="pu" className="muted">Indirizzo</label><input id="pu" type="text" style=${{ minWidth: 0, flex: "1 1 220px" }} value=${f.base_url} onChange=${set("base_url")} placeholder=${t && t.base_url || "https://…/v1"} /></div>
        ${t && t.auth !== "none" && t.auth !== "cli" && t.auth !== "oauth" && html`<div className="row"><label htmlFor="pk" className="muted">Chiave API</label><input id="pk" type="password" autoComplete="off" value=${f.api_key} onChange=${set("api_key")} placeholder=${t.key_env ? "oppure variabile " + t.key_env : ""} />
          <span className="muted">Resta su questo PC, nel registro di aigit, fuori dal repository. Non viene mai mostrata di nuovo.</span></div>`}
        <div className="row"><label htmlFor="pi" className="muted">Nome (facoltativo)</label><input id="pi" type="text" value=${f.id} onChange=${set("id")} /></div>
        <label className="check"><input type="checkbox" checked=${f.roles} onChange=${(e) => setF({ ...f, roles: e.target.checked })} /> Usalo per tutti i ruoli</label>
        ${t && !isLocal && t.auth !== "cli" && html`<p className="banner">Questo provider è nel cloud: il codice (senza segreti) uscirebbe dal PC. Resta inutilizzato finché non dai il consenso qui sopra.</p>`}
        <div className="row"><button className="primary" disabled=${busy || !f.type} onClick=${save}>${busy ? html`<span className="spin"></span>` : "+"} Aggiungi</button></div></div>`}
    </details>`;
  }

  function SettingsPage({ toast }) {
    const [s, reload, setData] = useLoad(() => api("GET", "/settings"), []);
    const [busy, setBusy] = useState(false);
    const [askCloud, setAskCloud] = useState(false);
    const d = s.data;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const run = (fn, ok) => { setBusy(true); return fn().then((x) => { if (x && x.values) setData(x); else reload(); toast(ok); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    const save = (k, v) => { if (k === "llm.cloud_consent" && v === true) { setAskCloud(true); return; } return run(() => api("PUT", "/settings", { changes: { [k]: v } }), "Salvato"); };
    const toggleLens = (id, on) => save("llm.lenses", d.lenses.filter((l) => (l.id === id ? on : l.enabled)).map((l) => l.id));
    return html`<div>
      <h1>Impostazioni</h1>
      <p className="row"><a href="#/spec" className="btn">Regole del progetto (reviews.md) →</a> <a href="#/tests" className="btn">Test proposti →</a></p>
      <p className="muted">Si salvano subito in <code>.aigit/config.yml</code> (valgono per tutti i branch: un branch finisce comunque in main).</p>
      ${GROUPS.map(([title, keys]) => html`<section key=${title} className="card"><h2 style=${{ margin: "0 0 6px" }}>${title}</h2>
        ${keys.map((k) => html`<${Field} key=${k} k=${k} sc=${d.schema[k]} value=${d.values[k]} save=${save} busy=${busy} />`)}
        ${title === "Controllo con il modello" && askCloud && html`<div className="banner" role="alert">Con il consenso, il codice (senza segreti) può uscire dal PC verso i provider cloud e i CLI ad abbonamento. Confermi?
          <div className="row" style=${{ marginTop: 6 }}><button className="primary" onClick=${() => { setAskCloud(false); run(() => api("PUT", "/settings", { changes: { "llm.cloud_consent": true } }), "Consenso dato"); }}>Sì, consento</button><button onClick=${() => setAskCloud(false)}>No</button></div></div>`}
      </section>`)}

      <section className="card"><h2 style=${{ margin: "0 0 6px" }}>Lenti di revisione</h2>
        ${d.lenses.map((l) => html`<div key=${l.id}><label className="check"><input type="checkbox" checked=${l.enabled} disabled=${busy} onChange=${(e) => toggleLens(l.id, e.target.checked)} />
          <span><b>${l.name}</b> <span className="chip">${l.category}</span> <span className="chip">${l.blocking ? "può bloccare" : "solo consigli"}</span> <span className="chip">${l.source}</span></span></label>
          <${LensText} id=${l.id} toast=${toast} onChange=${reload} /></div>`)}
        <p className="muted">Il testo modificato resta nel progetto, in <code>.aigit/lenses/</code> (si può versionare); «Ripristina» torna a quello predefinito.</p></section>

      <section className="card"><h2 style=${{ margin: "0 0 6px" }}>Analizzatori</h2>
        ${Object.entries(d.analyzers).map(([n, a]) => html`<div key=${n} className="row"><label className="check grow"><input type="checkbox" checked=${a.enabled} disabled=${busy} onChange=${(e) => save(`analyzers.${n}.enabled`, e.target.checked)} /> ${n}</label>
          <label className="muted" htmlFor=${"b-" + n}>blocca da</label><select id=${"b-" + n} value=${a.blocking_from} disabled=${busy} onChange=${(e) => save(`analyzers.${n}.blocking_from`, e.target.value)}>${["info", "low", "medium", "high", "critical"].map((o) => html`<option key=${o} value=${o}>${ENUM_IT[o]}</option>`)}</select></div>`)}</section>

      <section className="card"><h2 style=${{ margin: "0 0 6px" }}>Modelli per ruolo</h2>
        ${d.roles.map((r) => html`<div key=${r.role} className="row"><b style=${{ minWidth: 70 }}>${r.role}</b>
          <span className=${"chip " + (r.ok ? "ok" : "warn")}>${r.ok ? "disponibile" : "non disponibile"}</span>
          <select aria-label=${"Provider per " + r.role} value=${d.assigned[r.role] || ""} disabled=${busy || !d.providers.length} onChange=${(e) => run(() => api("POST", "/llm/assign", { role: r.role, provider: e.target.value }), "Assegnato")}>
            <option value="">—</option>${d.providers.map((p) => html`<option key=${p.id} value=${p.id}>${p.id} · ${p.model || p.type}${p.local ? "" : " (cloud)"}</option>`)}</select>
          ${!r.ok && html`<span className="muted" style=${{ flexBasis: "100%", overflowWrap: "anywhere" }}>${r.detail}</span>`}</div>`)}
        ${!d.providers.length && html`<p className="muted">Nessun provider nel registro: aggiungine uno qui sotto.</p>`}
        ${d.providers.map((p) => html`<div key=${p.id} className="row"><span className="grow"><code>${p.id}</code> ${p.model || p.type}${p.local ? "" : " (cloud)"}</span>
          <button disabled=${busy} onClick=${() => run(() => api("POST", "/llm/test", { role: d.roles.find((r) => d.assigned[r.role] === p.id) ? d.roles.find((r) => d.assigned[r.role] === p.id).role : "review" }).then((x) => { if (!x.ok) throw new Error(x.error); return null; }), "Risponde")}>Prova</button>
          <button className="danger" disabled=${busy} onClick=${() => run(() => api("DELETE", `/llm/providers/${encodeURIComponent(p.id)}`).then(() => null), "Provider tolto")}>Togli</button></div>`)}
        <${AddProvider} toast=${toast} reload=${reload} /></section>

      <section className="card"><h2 style=${{ margin: "0 0 6px" }}>Hook git</h2>
        ${[["pre-push", "Blocca i push (consigliato)"], ["pre-commit", "Controllo veloce a ogni commit (facoltativo)"]].map(([n, label]) => html`<div key=${n} className="row">
          <span className="grow"><b>${n}</b> · ${label} <span className=${"chip " + (d.hooks[n] ? "ok" : "")}>${d.hooks[n] ? "installato" : "non installato"}</span></span>
          <button disabled=${busy} onClick=${() => run(() => api("POST", "/hooks", { name: n, action: d.hooks[n] ? "uninstall" : "install" }).then((h) => ({ ...d, hooks: h, values: d.values })).then((x) => { setData(x); return x; }), d.hooks[n] ? "Hook tolto" : "Hook installato")}>${d.hooks[n] ? "Disinstalla" : "Installa"}</button></div>`)}</section>
    </div>`;
  }

  // ---------------------------------------------------------------- librerie
  const LIB_IT = { vulnerable: "vulnerabile", clean: "pulita", unverified: "non verificata", error: "errore" };
  function LibsPage({ toast }) {
    const [s, , setData] = useLoad(() => api("GET", "/deps"), []);
    const [busy, setBusy] = useState("");
    const [q, setQ] = useState("");
    const d = s.data;
    const recheck = (body, key) => { setBusy(key); api("POST", "/deps/recheck", body).then((x) => { setData(x); toast("Verifica fatta"); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const items = d.items.filter((i) => !q || `${i.name} ${i.version} ${i.ecosystem} ${LIB_IT[i.status]} ${i.vulns.map((v) => v.id).join(" ")}`.toLowerCase().includes(q.toLowerCase()));
    const bad = d.items.filter((i) => i.status === "vulnerable").length, unv = d.items.filter((i) => i.status === "unverified" || i.status === "error").length;
    const SEVN = ["info", "low", "medium", "high", "critical"];
    return html`<div>
      <div className="row"><h1 className="grow" style=${{ margin: 0 }}>Librerie</h1>
        <button className="primary" disabled=${!!busy} onClick=${() => recheck({}, "all")}>${busy === "all" ? html`<span className="spin"></span>` : "↻"} Ricontrolla tutte</button></div>
      <p className="muted">${d.items.length} librerie · <b>${bad}</b> vulnerabili · ${unv} non verificate. Una verifica vale ${d.ttl_days ? d.ttl_days + " giorni" : "per sempre"}; versioni diverse della stessa libreria sono voci separate.</p>
      <label className="muted" htmlFor="lq">Cerca</label><br/><input id="lq" type="search" style=${{ width: "100%", maxWidth: 420 }} value=${q} onChange=${(e) => setQ(e.target.value)} placeholder="nome, versione, GHSA…" />
      <ul className="findings" style=${{ marginTop: 10 }}>${items.map((i) => html`<li key=${i.ecosystem + i.name + i.version + i.file} className=${"finding" + (i.status === "vulnerable" ? " s" + Math.min(4, Math.max(1, i.max_severity)) : " grey")}>
        <div className="item" style=${{ display: "block", background: "var(--panel)", border: "1px solid var(--line)", borderLeft: "6px solid var(--line)", borderRadius: 10, padding: "10px 14px" }}>
          <div className="row"><b>${i.name}</b> <code>${i.version || "versione non fissata"}</code> <span className="chip">${i.ecosystem}</span>
            <span className=${"chip " + (i.status === "vulnerable" ? "block" : i.status === "clean" ? "ok" : "warn")}>${LIB_IT[i.status] || i.status}</span>
            ${i.status === "vulnerable" && html`<${Sev} label=${SEVN[Math.min(4, i.max_severity)]} />`}
            ${i.kev && html`<span className="chip block">sfruttata attivamente (KEV)</span>`}
            ${i.vulns.some((v) => v.exploit && v.exploit.length) && html`<span className="chip warn">exploit pubblico (Exploit-DB)</span>`}
            ${i.versions > 1 && html`<span className="chip warn">stessa libreria in ${i.versions} versioni</span>`}</div>
          <div className="muted">${i.file} · verificata ${ago(i.checked_at)}${i.from_cache ? " (stato salvato)" : ""}</div>
          ${i.vulns.map((v) => html`<div key=${v.id} style=${{ overflowWrap: "anywhere" }}><code>${v.id}</code> ${v.summary}${v.fixed && v.fixed.length ? html` → <b>aggiorna a ${v.fixed.join(", ")}</b>` : ""}</div>`)}
          ${i.note && html`<div className="muted">${i.note}</div>`}
          <div style=${{ marginTop: 6 }}><button disabled=${!!busy} onClick=${() => recheck({ name: i.name, version: i.version }, i.name + i.version)}>${busy === i.name + i.version ? html`<span className="spin"></span>` : "↻"} Ricontrolla</button></div>
        </div></li>`)}</ul>
      ${!items.length && html`<p className="muted">Nessuna libreria trovata nei file di dipendenze del progetto.</p>`}
    </div>`;
  }

  // ---------------------------------------------------------------- codice collegato (accordion nella pagina del problema)
  function Related({ id }) {
    const [open, setOpen] = useState(false);
    const [mode, setMode] = useState("auto");
    const [depth, setDepth] = useState(1);
    const query = mode === "depth" ? `?mode=depth&depth=${depth}` : "?mode=auto";
    const [s] = useLoad(() => (open ? api("GET", `/findings/${id}/related${query}`) : Promise.resolve(null)), [open, id, query]);
    return html`<details className="card acc" onToggle=${(e) => setOpen(e.target.open)}>
      <summary><b>Codice collegato</b> <span className="muted">chi usa questo codice e cosa usa</span></summary>
      <div className="row" style=${{ margin: "8px 0" }}>
        <label htmlFor="rmode" className="muted">Profondità</label>
        <select id="rmode" value=${mode} onChange=${(e) => setMode(e.target.value)}><option value="auto">per coesione</option><option value="depth">numero fisso di salti</option></select>
        ${mode === "depth" && html`<input aria-label="Salti" type="number" min="0" max="5" style=${{ width: 80 }} value=${depth} onChange=${(e) => setDepth(Math.max(0, Math.min(5, parseInt(e.target.value || "0", 10))))} />`}</div>
      ${open && s.loading && html`<p className="muted"><span className="spin"></span> Calcolo il grafo…</p>`}
      ${s.error && html`<p className="banner">${s.error}</p>`}
      ${s.data && !s.data.items.length && html`<p className="muted">${s.data.note || "Nessun codice collegato con questa profondità."}</p>`}
      ${s.data && s.data.items.map((r) => html`<div key=${r.file + r.start} className="aig-file">
        <div className="aig-file-head"><span className="aig-path">${r.file}:${r.start}-${r.end}</span><span className="aig-tag">${r.relation}</span><span className="aig-tag">${r.kind} ${r.symbol}</span><span className="aig-tag">salto ${r.hop} · coesione ${r.score}</span></div>
        <pre className="code" style=${{ margin: 0, border: 0 }}>${r.text.split("\n").map((l, i) => html`<span key=${i} className="ln">${l}</span>`)}</pre></div>`)}
    </details>`;
  }

  // ---------------------------------------------------------------- ticket
  const CRIT_ST = { satisfied: ["✔", "soddisfatto", "ok"], partial: ["◐", "in parte", "warn"], unsatisfied: ["✘", "non soddisfatto", "block"], unverifiable: ["?", "non verificabile", ""] };
  const KIND_IT = { comment: "Commento", question: "Domande al ticket", transition: "Cambio di stato", labels: "Etichette", create_issue: "Nuovo ticket" };
  const ACT_IT = { planned: "da approvare", approved: "approvata", done: "eseguita", failed: "fallita", rejected: "rifiutata", superseded: "sostituita da un piano più recente" };

  function ActionPreview({ a }) {
    const p = a.params || {};
    if (a.kind === "comment" || a.kind === "question") return html`<pre className="code" style=${{ whiteSpace: "pre-wrap", padding: 10 }}>${p.text}</pre>`;
    if (a.kind === "transition") return html`<p style=${{ margin: "4px 0" }}>Porta ${a.key} nello stato <b>${p.to}</b></p>`;
    if (a.kind === "labels") return html`<p style=${{ margin: "4px 0" }}>Aggiunge a ${a.key}: ${(p.labels || []).map((l) => html`<span key=${l} className="chip">${l}</span> `)}</p>`;
    if (a.kind === "create_issue") return html`<div><p style=${{ margin: "4px 0" }}><b>${p.summary}</b> · progetto ${p.project} · ${p.issue_type || "Task"}${p.link_to ? " · collegato a " + p.link_to : ""}</p>
      <pre className="code" style=${{ whiteSpace: "pre-wrap", padding: 10 }}>${p.description}</pre></div>`;
    return null;
  }

  function ActionCard({ a, busy, decide, edit }) {
    const [text, setText] = useState(null);
    const editable = a.status === "planned" && (a.kind === "comment" || a.kind === "question");
    return html`<li className="card" style=${{ listStyle: "none" }}>
      <div className="row"><b>${KIND_IT[a.kind] || a.kind}</b><span className="chip">${a.key}</span>
        <span className=${"chip " + (a.status === "done" ? "ok" : a.status === "failed" ? "block" : a.status === "approved" ? "warn" : "")}>${ACT_IT[a.status] || a.status}</span></div>
      ${editable ? html`<div><label className="muted" htmlFor=${"t" + a.id}>Testo del commento (puoi cambiarlo prima di approvare)</label>
        <textarea id=${"t" + a.id} rows="8" style=${{ width: "100%", boxSizing: "border-box" }} value=${text !== null ? text : a.params.text} onChange=${(e) => setText(e.target.value)}></textarea></div>`
        : html`<${ActionPreview} a=${a} />`}
      ${a.error && html`<p className="banner" style=${{ overflowWrap: "anywhere" }}>${a.error}</p>`}
      ${a.response && a.status === "done" && html`<p className="muted">${a.response}</p>`}
      ${a.status === "planned" && html`<div className="row" style=${{ marginTop: 6 }}>
        ${editable && text !== null && text !== a.params.text && html`<button disabled=${busy} onClick=${() => edit(a.id, text).then(() => setText(null))}>Salva il testo</button>`}
        <button className="primary" disabled=${busy || (text !== null && text !== a.params.text)} onClick=${() => decide([a.id], true)}>Approva</button>
        <button disabled=${busy} onClick=${() => decide([a.id], false)}>Rifiuta</button>
        ${editable && text !== null && text !== a.params.text && html`<span className="muted">Salva il testo prima di approvare.</span>`}</div>`}
      ${a.status === "approved" && html`<div className="row" style=${{ marginTop: 6 }}><button disabled=${busy} onClick=${() => decide([a.id], false)}>Ritira l'approvazione</button></div>`}
    </li>`;
  }

  function CriteriaEditor({ t, reload, toast }) {
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState("");
    const [busy, setBusy] = useState("");
    const start = () => { setDraft(t.criteria.items.map((i) => i.text).join("\n")); setEditing(true); };
    const run = (name, fn, ok) => { setBusy(name); fn().then(() => { toast(ok); setEditing(false); return reload(); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    return html`<div>
      <div className="row"><b>Criteri di accettazione</b>${t.criteria.origin && html`<span className="chip">${t.criteria.origin}</span>`}</div>
      ${!t.criteria.items.length && !editing && html`<p className="muted">Nessun criterio trovato nel ticket. Puoi scriverli tu.</p>`}
      ${!editing && html`<ul style=${{ paddingLeft: 0, margin: "6px 0" }}>${t.criteria.items.map((i) => {
        const c = i.check, st = c ? CRIT_ST[c.status] || ["?", c.status, ""] : ["–", "non giudicato", ""];
        return html`<li key=${i.id} style=${{ listStyle: "none", padding: "6px 0", borderTop: "1px solid var(--line)" }}>
          <div className="row"><span className=${"chip " + st[2]}><span aria-hidden="true">${st[0]}</span> ${st[1]}</span><code>${i.id}</code>${c && html`<span className="muted">confidenza ${Math.round(c.confidence * 100)}%</span>`}</div>
          <div style=${{ overflowWrap: "anywhere" }}>${i.text}</div>
          ${c && c.note && html`<div className="muted">${c.note}</div>`}
          ${c && c.evidence && c.evidence.length > 0 && html`<div className="muted">${c.evidence.map((e, n) => html`<code key=${n}>${e.file}${e.line ? ":" + e.line : ""}</code> `)}</div>`}</li>`; })}</ul>`}
      ${editing && html`<div><label className="muted" htmlFor=${"ce" + t.key}>Un criterio per riga. Restano tuoi finché non chiedi di rifarli.</label>
        <textarea id=${"ce" + t.key} rows="7" style=${{ width: "100%", boxSizing: "border-box" }} value=${draft} onChange=${(e) => setDraft(e.target.value)}></textarea></div>`}
      <div className="row" style=${{ marginTop: 6 }}>
        ${editing ? html`<button className="primary" disabled=${!!busy} onClick=${() => run("save", () => api("PUT", `/tickets/${t.key}/criteria`, { texts: draft.split("\n") }), "Criteri salvati")}>Salva</button>
          <button disabled=${!!busy} onClick=${() => setEditing(false)}>Annulla</button>`
          : html`<button disabled=${!!busy} onClick=${start}>Correggi a mano</button>
            <button disabled=${!!busy} onClick=${() => run("redo", () => api("POST", `/tickets/${t.key}/criteria/refresh`), "Criteri rifatti dal ticket")}>${busy === "redo" ? html`<span className="spin"></span>` : "↻"} Rifai dal ticket</button>`}</div>
    </div>`;
  }

  const DRAFT_ST = { draft: ["✎", "bozza", ""], approved: ["✔", "approvata", "ok"], sent: ["✔", "inviata", "ok"], failed: ["✘", "invio fallito", "block"], discarded: ["–", "scartata", ""] };
  function DraftCard({ dr, act, confirm, setConfirm, busy }) {
    const [f, setF] = useState({ to: dr.to_addr, subject: dr.subject, body: dr.body });
    useEffect(() => { setF({ to: dr.to_addr, subject: dr.subject, body: dr.body }); }, [dr.id, dr.to_addr, dr.subject, dr.body, dr.status]);
    const st = DRAFT_ST[dr.status] || ["?", dr.status, ""];
    const dirty = f.to !== dr.to_addr || f.subject !== dr.subject || f.body !== dr.body;
    const done = dr.status === "sent" || dr.status === "discarded";
    const email = dr.channel === "email";
    return html`<li className="card" style=${{ listStyle: "none" }}>
      <div className="row"><span className=${"chip " + st[2]}><span aria-hidden="true">${st[0]}</span> ${st[1]}</span><b>${email ? "Email" : "Commento sul ticket"}</b><span className="muted">#${dr.id}</span></div>
      ${email && html`<div style=${{ marginTop: 6 }}><label className="muted" htmlFor=${"to" + dr.id}>A (indirizzi separati da virgola)</label>
        <input id=${"to" + dr.id} type="text" style=${{ width: "100%", boxSizing: "border-box" }} disabled=${done} value=${f.to} onChange=${(e) => setF({ ...f, to: e.target.value })} />
        <label className="muted" htmlFor=${"su" + dr.id}>Oggetto</label>
        <input id=${"su" + dr.id} type="text" style=${{ width: "100%", boxSizing: "border-box" }} disabled=${done} value=${f.subject} onChange=${(e) => setF({ ...f, subject: e.target.value })} /></div>`}
      <label className="muted" htmlFor=${"bo" + dr.id}>Testo</label>
      <textarea id=${"bo" + dr.id} rows="8" style=${{ width: "100%", boxSizing: "border-box" }} disabled=${done} value=${f.body} onChange=${(e) => setF({ ...f, body: e.target.value })}></textarea>
      ${dr.error && html`<p className="banner" style=${{ overflowWrap: "anywhere" }}>${dr.error}</p>`}
      ${!done && html`<div className="row" style=${{ marginTop: 6 }}>
        <button disabled=${!!busy || !dirty} onClick=${() => act("save" + dr.id, () => api("PUT", `/tickets/drafts/${dr.id}`, f), () => "Bozza salvata")}>Salva</button>
        ${confirm === dr.id
          ? html`<span className="row grow"><span>${email ? `Mando davvero questa email a ${dr.to_addr || "?"}.` : "Pubblico davvero questo commento sul ticket."}</span>
              <button className="primary" disabled=${!!busy || dirty} onClick=${() => act("send" + dr.id, () => api("POST", `/tickets/drafts/${dr.id}/send`, { approve: true, expect_body: dr.body, expect_to: dr.to_addr }), (x) => x.result.ok ? x.result.message : "Non inviata: " + x.result.error)}>Sì, invia</button>
              <button onClick=${() => setConfirm(0)}>No</button></span>`
          : html`<button className="primary" disabled=${!!busy || dirty} onClick=${() => setConfirm(dr.id)}>Approva e invia…</button>`}
        <button className="danger" disabled=${!!busy} onClick=${() => act("disc" + dr.id, () => api("POST", `/tickets/drafts/${dr.id}/discard`), () => "Bozza scartata")}>Scarta</button></div>`}
      ${dirty && !done && html`<p className="muted">Hai modificato il testo: salva, rileggilo, poi approva. Si invia solo quello che hai salvato.</p>`}
    </li>`;
  }

  function CommsPanel({ k, toast }) {
    const [s, , setData] = useLoad(() => api("GET", `/tickets/${k}/comms`), [k]);
    const [busy, setBusy] = useState("");
    const [confirm, setConfirm] = useState(0);
    const [lf, setLf] = useState({ file: "", symbol: "", reason: "" });
    const d = s.data;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const act = (name, fn, ok) => { setBusy(name); return fn().then((x) => { setData(x); if (ok) toast(ok(x)); return true; }).catch((e) => { toast(e.message, true); return false; }).finally(() => { setBusy(""); setConfirm(0); }); };
    const shown = d.drafts.filter((x) => x.status !== "discarded");
    return html`<div style=${{ marginTop: 10 }}>
      ${d.events.length > 0 && html`<div className="banner" role="status"><b>Novità sul ticket${d.stale ? " dopo il pre-studio" : ""}</b>
        <ul style=${{ margin: "4px 0", paddingLeft: 20 }}>${d.events.map((e) => html`<li key=${e.id} style=${{ overflowWrap: "anywhere" }}>${{ comment: "nuovo commento", status: "stato cambiato", text: "testo cambiato" }[e.kind] || e.kind}: ${e.detail}</li>`)}</ul>
        ${d.stale && html`<div>Il pre-studio è più vecchio di queste novità: «Rifai il pre-studio» se serve.</div>`}
        <button disabled=${!!busy} onClick=${() => act("seen", () => api("POST", `/tickets/${k}/events/seen`), () => "Segnate come viste")}>Segna come viste</button></div>`}

      <b>Comunicazioni</b>
      <p className="muted">Qui prepari un'email o un commento con le domande. Sono bozze: non parte niente finché non premi «Approva e invia» su quella bozza. Posta: ${d.mail.configured ? html`${d.mail.from} via ${d.mail.host}` : html`non configurata (<code>aigit ticket mail-connect</code>)`}.</p>
      <div className="row">
        <button disabled=${!!busy} onClick=${() => act("e", () => api("POST", `/tickets/${k}/drafts`, { channel: "email", from_study: true }), () => "Bozza di email pronta (non inviata)")}>Bozza di email con le domande</button>
        <button disabled=${!!busy} onClick=${() => act("c", () => api("POST", `/tickets/${k}/drafts`, { channel: "comment", from_study: true }), () => "Bozza di commento pronta (non pubblicata)")}>Bozza di commento con le domande</button></div>
      ${d.recipients.length > 0 && html`<p className="muted">Indirizzi trovati nel ticket: ${d.recipients.join(", ")}</p>`}
      <ul style=${{ padding: 0, margin: 0 }}>${shown.map((dr) => html`<${DraftCard} key=${dr.id} dr=${dr} act=${act} confirm=${confirm} setConfirm=${setConfirm} busy=${busy} />`)}</ul>
      ${d.log.length > 0 && html`<details><summary>Registro degli invii (${d.log.length})</summary><ul style=${{ margin: "4px 0", paddingLeft: 20 }}>${d.log.slice().reverse().map((l) => html`<li key=${l.id} style=${{ overflowWrap: "anywhere" }}>${l.ok ? "✔" : "✘"} ${new Date(l.at * 1000).toLocaleString()} · ${l.detail}</li>`)}</ul></details>`}

      <b style=${{ display: "block", marginTop: 12 }}>Codice collegato a mano</b>
      <p className="muted">Un file (e magari una funzione) che sai già c'entrare: resta nel pre-studio anche se la ricerca o il modello non lo trovano.</p>
      ${d.links.length > 0 && html`<ul style=${{ margin: "4px 0", paddingLeft: 20 }}>${d.links.map((l) => html`<li key=${l.file + l.symbol} style=${{ overflowWrap: "anywhere" }}><code>${l.file}</code>${l.symbol && html` <code>${l.symbol}</code>`} ${l.reason && html`<span className="muted">${l.reason}</span>`}
        <button disabled=${!!busy} aria-label=${"Scollega " + l.file} onClick=${() => act("u" + l.file, () => api("DELETE", `/tickets/${k}/links?file=${encodeURIComponent(l.file)}&symbol=${encodeURIComponent(l.symbol)}`), () => "Collegamento tolto")}>✕</button></li>`)}</ul>`}
      <div className="row">
        <label className="muted" htmlFor=${"lf" + k}>File</label><input id=${"lf" + k} type="text" style=${{ width: 200, maxWidth: "100%" }} placeholder="src/app.py" value=${lf.file} onChange=${(e) => setLf({ ...lf, file: e.target.value })} />
        <label className="muted" htmlFor=${"ls" + k}>Funzione</label><input id=${"ls" + k} type="text" style=${{ width: 130, maxWidth: "100%" }} placeholder="facoltativa" value=${lf.symbol} onChange=${(e) => setLf({ ...lf, symbol: e.target.value })} />
        <label className="muted" htmlFor=${"lr" + k}>Perché</label><input id=${"lr" + k} type="text" style=${{ width: 200, maxWidth: "100%" }} placeholder="facoltativo" value=${lf.reason} onChange=${(e) => setLf({ ...lf, reason: e.target.value })} />
        <button disabled=${!!busy || !lf.file.trim()} onClick=${() => act("l", () => api("POST", `/tickets/${k}/links`, lf), () => "Collegato").then((ok) => ok && setLf({ file: "", symbol: "", reason: "" }))}>Collega</button></div>
    </div>`;
  }

  const LVL_IT = { low: "basso", medium: "medio", high: "alto" };
  function StudyPanel({ k, reload, toast }) {
    const [s, , setData] = useLoad(() => api("GET", `/tickets/${k}/study`), [k]);
    const [busy, setBusy] = useState(false);
    const run = () => { setBusy(true); api("POST", `/tickets/${k}/study`).then((x) => { setData(x); toast(x.questions_action ? "Pre-studio fatto: le domande aspettano la tua approvazione" : "Pre-studio fatto"); return reload(); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    const implement = () => { setBusy(true); api("POST", `/tickets/${k}/implement`).then((x) => { toast(`Proposta pronta (verifica: ${VERD_IT[x.verification] || x.verification}). Non è stato toccato nessun file.`); location.hash = "#/fix/" + x.fix_id; }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    const mail = () => { const qs = (d.understand && d.understand.questions) || []; const body = `Ciao,\n\nstudiando il ticket ${k} mi sono venute queste domande:\n\n` + qs.map((q, i) => `${i + 1}. ${q}`).join("\n") + "\n\nGrazie";
      window.location.href = "mailto:?subject=" + encodeURIComponent(`Domande sul ticket ${k}`) + "&body=" + encodeURIComponent(body.slice(0, 1500)); };
    const openDoc = () => fetch(`/api/tickets/${k}/study/html`, { headers: { "X-Aigit-Token": TOKEN } }).then((r) => { if (!r.ok) throw new Error("documento non disponibile"); return r.text(); })
      .then((h) => window.open(URL.createObjectURL(new Blob([h], { type: "text/html" })), "_blank", "noopener")).catch((e) => toast(e.message, true));
    const d = s.data;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const u = d.understand, pl = d.plan;
    return html`<div style=${{ marginTop: 8 }}>
      <div className="row"><b>Pre-studio ${k}</b>${d.exists && html`<span className="chip">versione ${d.version}</span><span className="chip">${d.model || "senza modello"}</span>`}</div>
      ${!d.exists && !busy && html`<p className="muted">Non ancora fatto. Legge il ticket, cerca nel progetto il codice che lo riguarda e prepara domande e piano. Non scrive nulla sul sistema di ticket.</p>`}
      ${busy && html`<p className="muted"><span className="spin"></span> Analizzo il ticket e il codice…</p>`}
      ${d.notes && d.notes.map((n, i) => html`<p key=${i} className="banner" style=${{ overflowWrap: "anywhere" }}>${n}</p>`)}
      ${u && html`<div><p style=${{ overflowWrap: "anywhere" }}>${u.summary}</p>
        ${["questions", "missing", "ambiguities", "risks"].filter((x) => u[x].length).map((x) => html`<div key=${x}><b>${{ questions: "Domande da fare", missing: "Informazioni che mancano", ambiguities: "Punti poco chiari", risks: "Rischi" }[x]}</b>
          <ul style=${{ margin: "4px 0", paddingLeft: 20 }}>${u[x].map((q, i) => html`<li key=${i} style=${{ overflowWrap: "anywhere" }}>${q}</li>`)}</ul></div>`)}</div>`}
      ${d.exists && html`<div><b>Codice coinvolto</b>${!d.code.length ? html`<p className="muted">Nessun file del progetto sembra legato al ticket.</p>` : html`<ul style=${{ margin: "4px 0", paddingLeft: 20 }}>
        ${d.code.map((f) => html`<li key=${f.file} style=${{ overflowWrap: "anywhere" }}><code>${f.file}</code> ${f.why || (f.reasons || []).join("; ")} ${f.confidence !== undefined ? html`<span className="muted">(${Math.round(f.confidence * 100)}%)</span>` : html`<span className="muted">(trovato per ricerca)</span>`}</li>`)}</ul>`}</div>`}
      ${pl && html`<div><b>Piano</b><ol style=${{ margin: "4px 0", paddingLeft: 22 }}>${pl.steps.map((st, i) => html`<li key=${i} style=${{ overflowWrap: "anywhere" }}><b>${st.title}</b> ${st.files.map((f) => html`<code key=${f}>${f}</code> `)}<div className="muted">${st.detail}</div></li>`)}</ol>
        <p className="muted">Rischio ${LVL_IT[pl.risk.level]}: ${pl.risk.why} · Complessità ${LVL_IT[pl.complexity.level]}: ${pl.complexity.why}</p></div>`}
      <div className="row" style=${{ marginTop: 6 }}>
        <button className=${d.exists ? "" : "primary"} disabled=${busy} onClick=${run}>${busy ? html`<span className="spin"></span>` : "↻"} ${d.exists ? "Rifai il pre-studio" : "Fai il pre-studio"}</button>
        ${d.exists && html`<button disabled=${busy} onClick=${openDoc}>Apri il documento con i diagrammi</button>`}
        ${pl && html`<button disabled=${busy} onClick=${implement}>Proponi un'implementazione</button>`}
        ${u && u.questions.length > 0 && html`<button disabled=${busy} onClick=${mail}>Bozza nel tuo programma di posta</button>`}</div>
      ${pl && html`<p className="muted">L'implementazione è una proposta come le correzioni: la vedi come diff, la modifichi e la applichi tu; non c'è mai un commit.</p>`}
      ${d.exists && html`<p className="muted" style=${{ overflowWrap: "anywhere" }}>Documento: <code>${d.path}</code></p>`}
      <${CommsPanel} k=${k} toast=${toast} />
    </div>`;
  }

  function TicketCard({ t, reload, toast }) {
    const [busy, setBusy] = useState(false);
    const [study, setStudy] = useState(false);
    const refresh = () => { setBusy(true); api("POST", `/tickets/${t.key}/refresh`).then((x) => { toast(x.note || `${t.key} aggiornato`); return reload(); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    return html`<section className="card">
      <div className="row"><h2 style=${{ margin: 0 }}>${t.url ? html`<a href=${t.url} target="_blank" rel="noopener noreferrer" style=${{ display: "inline-flex", alignItems: "center", minHeight: 48 }}>${t.key}</a>` : t.key}</h2>
        ${t.status && html`<span className="chip">${t.status}</span>`}
        <span className=${"chip " + (t.source === "rete" ? "ok" : "warn")}>${t.source === "rete" ? "letto ora" : t.source === "cache" ? "copia salvata" : "non disponibile"}</span></div>
      ${t.summary && html`<p style=${{ margin: "6px 0", overflowWrap: "anywhere" }}>${t.summary}</p>`}
      ${t.note && html`<p className="muted" style=${{ overflowWrap: "anywhere" }}>${t.note}</p>`}
      ${t.source !== "assente" ? html`<${CriteriaEditor} t=${t} reload=${reload} toast=${toast} />` : html`<p className="muted">Il ticket non è stato letto: nessuna copia salvata.</p>`}
      ${t.out_of_scope.length > 0 && html`<div style=${{ marginTop: 8 }}><b>Modifiche che nessun criterio spiega</b>
        <ul style=${{ margin: "4px 0", paddingLeft: 20 }}>${t.out_of_scope.map((o, n) => html`<li key=${n} style=${{ overflowWrap: "anywhere" }}><code>${o.file}</code> ${o.why}</li>`)}</ul></div>`}
      <div className="row" style=${{ marginTop: 8 }}><button disabled=${busy} onClick=${refresh}>${busy ? html`<span className="spin"></span>` : "↻"} Aggiorna da Jira (solo lettura)</button>
        <button disabled=${busy} onClick=${() => setStudy(!study)} aria-expanded=${study}>${study ? "Chiudi il pre-studio" : "Pre-studio"}</button></div>
      ${study && html`<${StudyPanel} k=${t.key} reload=${reload} toast=${toast} />`}
    </section>`;
  }

  function StudyAnyTicket({ d, reload, toast }) {
    const [key, setKey] = useState("");
    const [open, setOpen] = useState("");
    const [busy, setBusy] = useState(false);
    const go = () => { const k = key.trim().toUpperCase(); if (!k) return; setBusy(true); api("POST", `/tickets/${k}/refresh`).then(() => setOpen(k)).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    return html`<details className="card acc" open=${!!open}><summary><b>Pre-studio di un ticket</b> <span className="muted">anche prima di scrivere codice</span></summary>
      <div className="row" style=${{ margin: "8px 0" }}><label htmlFor="sk" className="muted">Chiave</label>
        <input id="sk" type="text" style=${{ width: 160 }} value=${key} placeholder="PROJ-123" onChange=${(e) => setKey(e.target.value)} onKeyDown=${(e) => { if (e.key === "Enter") go(); }} />
        <button className="primary" disabled=${busy || !key.trim()} onClick=${go}>${busy ? html`<span className="spin"></span>` : "↓"} Scarica e apri</button></div>
      ${d.studies.length > 0 && html`<div className="row">${d.studies.map((s) => html`<button key=${s.key} onClick=${() => setOpen(s.key)}>${s.key} · v${s.version}</button>`)}</div>`}
      ${open && html`<${StudyPanel} key=${open} k=${open} reload=${reload} toast=${toast} />`}
    </details>`;
  }

  function ReconcilePanel({ tick, toast }) {
    const [s, reload, setData] = useLoad(() => api("GET", "/tickets/reconcile"), [tick]);
    const [busy, setBusy] = useState(false);
    const props = (s.data && s.data.proposals) || [];
    if (!props.length) return null;
    const go = (fps) => { setBusy(true); api("POST", "/tickets/reconcile", { fingerprints: fps }).then((x) => { setData(x); toast(`${fps.length} ${fps.length === 1 ? "problema aggiornato" : "problemi aggiornati"}`); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    return html`<section className="card" aria-label="Problemi e ticket">
      <h2 style=${{ marginTop: 0 }}>Ticket chiusi o riaperti (${props.length})</h2>
      <p className="muted">Cambia solo lo stato del problema in questo programma, nulla va al sistema di ticket. «Corretto» vale fino alla prossima review: se il problema c'è ancora, ricompare.</p>
      <ul style=${{ padding: 0, margin: 0, listStyle: "none" }}>${props.map((p) => html`<li key=${p.fingerprint + p.key} className="row" style=${{ padding: "8px 0", borderTop: "1px solid var(--line, #ccc)" }}>
        <div className="grow" style=${{ minWidth: 0, overflowWrap: "anywhere" }}><code>#${p.fingerprint.slice(0, 8)}</code> ${p.rule} · <code>${p.file}</code><br /><span className="muted">${p.why}: ${STATUS_IT[p.from] || p.from} → <b>${STATUS_IT[p.to] || p.to}</b></span></div>
        <button disabled=${busy} onClick=${() => go([p.fingerprint])}>${p.kind === "fixed" ? "Segna corretto" : "Rimetti com'era"}</button></li>`)}</ul>
      ${props.length > 1 && html`<div className="row"><button disabled=${busy} onClick=${() => go(props.map((p) => p.fingerprint))}>Applica tutte (${props.length})</button></div>`}
    </section>`;
  }

  function TicketsPage({ toast }) {
    const [s, reload, setData] = useLoad(() => api("GET", "/tickets"), []);
    const [busy, setBusy] = useState(false);
    const [confirmRun, setConfirmRun] = useState(false);
    const [tick, setTick] = useState(0);
    const d = s.data;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const withActions = (x) => setData({ ...d, actions: x.actions });
    const decide = (ids, approve) => { setBusy(true); return api("POST", "/tickets/actions/decide", { ids, approve }).then((x) => { withActions(x); toast(approve ? "Approvata" : "Rifiutata"); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    const edit = (id, text) => { setBusy(true); return api("PUT", `/tickets/actions/${id}`, { text }).then((x) => { withActions(x); toast("Testo salvato"); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    const runAll = () => { setConfirmRun(false); setBusy(true); api("POST", "/tickets/actions/run", {}).then((x) => { withActions(x); const bad = x.results.filter((r) => !r.ok).length; toast(bad ? `${bad} azioni non riuscite` : `${x.results.length} azioni eseguite`, !!bad); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); };
    const by = (st) => d.actions.filter((a) => a.status === st);
    const planned = by("planned"), approved = by("approved"), history = d.actions.filter((a) => !["planned", "approved"].includes(a.status)).slice().reverse();
    if (!d.enabled) return html`<div><h1>Ticket</h1>
      <section className="card"><p style=${{ marginTop: 0 }}>L'integrazione con i ticket è spenta. Con Jira (Cloud o Data Center) aigit legge il ticket del push, controlla il diff contro i criteri di accettazione e propone commenti e cambi di stato che partono solo se li approvi qui.</p>
        <p>Collegamenti salvati su questo PC: ${d.connections.length ? d.connections.map((n) => html`<code key=${n}>${n}</code> `) : html`<span className="muted">nessuno (<code>aigit ticket connect</code>)</span>`}</p>
        <p className="muted">Per accenderla, in <code>.aigit/config.yml</code>: <code>tickets: {"{"}enabled: true, connection: NOME{"}"}</code>.</p></section></div>`;
    return html`<div>
      <div className="row"><h1 className="grow" style=${{ margin: 0 }}>Ticket</h1>
        <button disabled=${busy} onClick=${() => { setBusy(true); api("POST", "/tickets/sync", {}).then((x) => { const n = Object.values(x.news).reduce((a, v) => a + v.length, 0); const bad = Object.keys(x.errors).length; toast(`Letti ${x.checked} ticket: ${n ? n + " novità" : "nessuna novità"}${bad ? `, ${bad} non letti` : ""}`, !!bad); setTick((v) => v + 1); }).catch((e) => toast(e.message, true)).finally(() => setBusy(false)); }}>Controlla novità (solo lettura)</button>
        <button disabled=${busy} onClick=${reload}>↻ Ricarica</button></div>
      <p className="muted">${d.review_id ? `Dalla review #${d.review_id}` : "Nessuna review ha ancora citato un ticket"} · collegamento ${d.connection ? html`<code>${d.connection}</code>${d.connection_public ? ` (${d.connection_public.variant || d.connection_public.type})` : " non trovato su questo PC"}` : "non impostato"}${d.conformance ? "" : " · giudizio sui criteri spento"}</p>
      <p className="muted">Nulla arriva al sistema di ticket senza il tuo «Approva», azione per azione, e poi «Esegui».</p>
      ${d.notes.map((n, i) => html`<p key=${i} className="banner" style=${{ overflowWrap: "anywhere" }}>${n}</p>`)}

      ${planned.length > 0 && html`<h2>Da approvare (${planned.length})</h2>
        <ul style=${{ padding: 0, margin: 0 }}>${planned.map((a) => html`<${ActionCard} key=${a.id} a=${a} busy=${busy} decide=${decide} edit=${edit} />`)}</ul>
        ${planned.length > 1 && html`<div className="row"><button disabled=${busy} onClick=${() => decide(planned.map((a) => a.id), true)}>Approva tutte (${planned.length})</button><button disabled=${busy} onClick=${() => decide(planned.map((a) => a.id), false)}>Rifiuta tutte</button></div>`}`}
      ${approved.length > 0 && html`<h2>Approvate, non ancora eseguite (${approved.length})</h2>
        <ul style=${{ padding: 0, margin: 0 }}>${approved.map((a) => html`<${ActionCard} key=${a.id} a=${a} busy=${busy} decide=${decide} edit=${edit} />`)}</ul>
        ${!confirmRun ? html`<button className="primary" disabled=${busy} onClick=${() => setConfirmRun(true)}>Esegui le approvate…</button>`
          : html`<div className="banner" role="alert">Verranno scritte su ${d.connection || "il sistema di ticket"}: ${approved.map((a) => (KIND_IT[a.kind] || a.kind).toLowerCase() + " su " + a.key).join(", ")}.
            <div className="row" style=${{ marginTop: 6 }}><button className="primary" onClick=${runAll}>Sì, esegui ora</button><button onClick=${() => setConfirmRun(false)}>Annulla</button></div></div>`}`}

      <${ReconcilePanel} tick=${tick} toast=${toast} />

      <${StudyAnyTicket} d=${d} reload=${reload} toast=${toast} />

      <h2>Ticket di questo push</h2>
      ${!d.tickets.length && html`<p className="muted">Nessun ticket nel nome del branch o nei messaggi dei commit dell'ultima review.</p>`}
      ${d.tickets.map((t) => html`<${TicketCard} key=${t.key} t=${t} reload=${reload} toast=${toast} />`)}

      ${history.length > 0 && html`<details className="card acc"><summary><b>Registro</b> <span className="muted">${history.length} azioni passate</span></summary>
        <ul style=${{ padding: 0, margin: 0 }}>${history.map((a) => html`<${ActionCard} key=${a.id} a=${a} busy=${busy} decide=${decide} edit=${edit} />`)}</ul></details>`}
    </div>`;
  }

  // ---------------------------------------------------------------- test proposti
  const TEST_ST = { verified: ["✔", "verificato", "ok"], passed: ["✔", "passa", "ok"], weak: ["!", "debole: non prova nulla", "warn"], failing: ["✘", "fallisce sul codice attuale", "block"],
    error: ["✘", "errore", "block"], unsafe: ["⛔", "rifiutato, mai eseguito", "block"], skipped: ["–", "non testabile", ""], unverified: ["?", "non provato", "warn"], discarded: ["–", "scartato", ""] };
  function TestsPage({ toast }) {
    const [s, , setData] = useLoad(() => api("GET", "/tests"), []);
    const [busy, setBusy] = useState("");
    const [scope, setScope] = useState("staged");
    const [ticket, setTicket] = useState("");
    const d = s.data;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!d) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const act = (name, fn, ok) => { setBusy(name); fn().then((x) => { setData(x); toast(typeof ok === "function" ? ok(x) : ok); }).catch((e) => toast(e.message, true)).finally(() => setBusy("")); };
    const gen = () => act("gen", () => api("POST", "/tests/generate", ticket.trim() ? { ticket: ticket.trim().toUpperCase() } : { scope }), (x) => x.made.length ? `${x.made.length} proposte` : (x.notes[0] || "Nessuna proposta"));
    return html`<div>
      <h1>Test proposti</h1>
      <p className="muted">Il modello scrive un test per le funzioni cambiate che nessun test nomina (Python, Go, JavaScript, TypeScript, Rust, Java, C#) o uno per ogni criterio di un ticket. Ogni test è provato in una copia del progetto; per le funzioni deve anche <b>fallire quando la funzione viene svuotata</b>. Niente entra nel progetto senza «Accetta», e non c'è mai un commit.</p>
      <section className="card"><div className="row">
        <label htmlFor="ts" className="muted">Cosa</label>
        <select id="ts" value=${scope} disabled=${!!busy || !!ticket.trim()} onChange=${(e) => setScope(e.target.value)}><option value="staged">file in staging</option><option value="range:@{u}..HEAD">il push in corso</option><option value="commit:HEAD">l'ultimo commit</option></select>
        <label htmlFor="tk" className="muted">oppure ticket</label><input id="tk" type="text" style=${{ width: 130 }} placeholder="PROJ-123" value=${ticket} disabled=${!!busy} onChange=${(e) => setTicket(e.target.value)} />
        <button className="primary" disabled=${!!busy} onClick=${gen}>${busy === "gen" ? html`<span className="spin"></span> Genero e provo…` : "Genera"}</button></div></section>
      ${!d.items.length && html`<p className="muted">Nessuna proposta ancora.</p>`}
      <ul style=${{ padding: 0, margin: 0 }}>${d.items.map((t) => { const st = TEST_ST[t.status] || ["?", t.status, ""];
        return html`<li key=${t.id} className="card" style=${{ listStyle: "none" }}>
          <div className="row"><span className=${"chip " + st[2]}><span aria-hidden="true">${st[0]}</span> ${st[1]}</span><b>${t.symbol || (t.ticket + " " + t.criterion)}</b>${t.accepted ? html`<span className="chip ok">accettato</span>` : null}</div>
          <div className="muted" style=${{ overflowWrap: "anywhere" }}>${t.file}${t.path ? " → " : ""}<code>${t.path}</code></div>
          ${t.notes && html`<p style=${{ margin: "6px 0", overflowWrap: "anywhere" }}>${t.notes}</p>`}
          ${t.content && html`<details><summary>Vedi il test</summary><pre className="code" style=${{ padding: 10, whiteSpace: "pre" }}>${t.content}</pre>${t.output && html`<pre className="code" style=${{ padding: 10 }}>${t.output}</pre>`}</details>`}
          ${!t.accepted && !["unsafe", "skipped", "error", "discarded"].includes(t.status) && t.content && html`<div className="row" style=${{ marginTop: 6 }}>
            ${["weak", "failing", "unverified"].includes(t.status)
              ? html`<button disabled=${!!busy} onClick=${() => act("a" + t.id, () => api("POST", `/tests/${t.id}/accept`, { force: true }), (x) => `Scritto ${x.written}`)}>Accetta lo stesso</button>`
              : html`<button className="primary" disabled=${!!busy} onClick=${() => act("a" + t.id, () => api("POST", `/tests/${t.id}/accept`, {}), (x) => `Scritto ${x.written}`)}>Accetta</button>`}
            <button disabled=${!!busy} onClick=${() => act("d" + t.id, () => api("POST", `/tests/${t.id}/discard`), "Scartato")}>Scarta</button></div>`}
        </li>`; })}</ul>
    </div>`;
  }

  // ---------------------------------------------------------------- app
  function App() {
    const route = useRoute();
    const [st] = useLoad(() => api("GET", "/state"), []);
    const [toastMsg, setToast] = useState(null);
    const timer = useRef(null);
    const toast = useCallback((msg, err) => { setToast({ msg, err }); clearTimeout(timer.current); timer.current = setTimeout(() => setToast(null), err ? 9000 : 4500); }, []);
    const state = st.data;
    const page = route.page;
    return html`<div>
      <header className="top"><span className="brand">aigit</span><span className="repo">${state ? state.repo + (state.branch ? " · " + state.branch : "") : ""}</span></header>
      <nav className="tabs" aria-label="Sezioni">
        <a href="#/" aria-current=${["review", "finding", "fix"].includes(page) ? "page" : undefined}><span aria-hidden="true">▤</span>Problemi</a>
        <a href="#/new" aria-current=${page === "new" ? "page" : undefined}><span aria-hidden="true">▶</span>Nuova</a>
        <a href="#/libs" aria-current=${page === "libs" ? "page" : undefined}><span aria-hidden="true">▦</span>Librerie</a>
        <a href="#/tickets" aria-current=${page === "tickets" ? "page" : undefined}><span aria-hidden="true">☑</span>Ticket</a>
        <a href="#/settings" aria-current=${["settings", "spec", "tests"].includes(page) ? "page" : undefined}><span aria-hidden="true">⚙</span>Impostazioni</a></nav>
      <main>
        ${st.error && html`<p className="banner">${st.error}</p>`}
        ${state && (page === "review") && html`<${ReviewPage} id=${route.id} reviews=${state.reviews} toast=${toast} />`}
        ${page === "finding" && route.id && html`<${FindingPage} id=${route.id} toast=${toast} />`}
        ${page === "fix" && route.id && html`<div><p><a href="#/">← Tutti i problemi</a></p><${FixView} fixId=${route.id} toast=${toast} /></div>`}
        ${page === "spec" && html`<${SpecPage} toast=${toast} />`}
        ${page === "new" && html`<${NewReviewPage} toast=${toast} />`}
        ${page === "libs" && html`<${LibsPage} toast=${toast} />`}
        ${page === "tickets" && html`<${TicketsPage} toast=${toast} />`}
        ${page === "tests" && html`<${TestsPage} toast=${toast} />`}
        ${page === "settings" && html`<${SettingsPage} toast=${toast} />`}
      </main>
      ${toastMsg && html`<div className=${"toast" + (toastMsg.err ? " err" : "")} role="status" aria-live="polite">${toastMsg.msg}</div>`}
    </div>`;
  }

  ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
})();
