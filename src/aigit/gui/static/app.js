/* aigit GUI: React (UMD) + htm, nessun passaggio di build. Routing a hash: #/  #/review/N  #/finding/N  #/fix/N  #/spec */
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
    const fix = s.data;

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
              <button className="primary" disabled=${!!busy} onClick=${() => act("apply", () => api("POST", `/fixes/${fix.id}/apply`, { force: risky }), (d) => `Scritto: ${d.written.join(", ")}`)}>Sì, sostituisci tutto</button>
              <button onClick=${() => setConfirm("")}>No</button></span>`
          : html`<button className="primary" disabled=${!!busy || !pending.length} onClick=${() => setConfirm("all")}>⇄ ${risky ? "Applica comunque" : "Sostituisci tutto"}</button>`}
        <button disabled=${!!busy} onClick=${() => act("verify", () => api("POST", `/fixes/${fix.id}/verify`), (d) => "Verifica: " + (VERD_IT[d.verification] || d.verification))}>${busy === "verify" ? html`<span className="spin"></span>` : "✓"} Verifica di nuovo</button>
        <button className="danger" disabled=${!!busy} onClick=${() => act("discard", () => api("POST", `/fixes/${fix.id}/discard`).then(() => ({ ...fix, status: "discarded", files: fix.files })), () => "Correzione scartata")}>Scarta</button>
      </div>`}
      <details className="cmds"><summary>Gli stessi comandi da terminale</summary>
        <div><code>aigit fix show ${fix.id}</code> rivedere</div>
        <div><code>aigit fix apply ${fix.id}</code> sostituire tutto nel progetto (nessun commit)</div>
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
      ${live.length ? html`<${FixView} key=${live[0].id} fixId=${live[0].id} toast=${toast} onChange=${reload} />`
        : html`<p className="muted">Nessuna correzione ancora. Con «Genera correzione» il modello la scrive, la prova in una copia temporanea del progetto e te la mostra come diff: il progetto non cambia finché non scegli di sostituire.</p>`}
    </div>`;
  }

  // ---------------------------------------------------------------- elenco problemi con filtro E / O / NON
  function matches(item, query) {
    const hay = `${item.file} ${item.rule_id} ${item.source} ${item.message} ${item.category} ${item.severity_label} ${SEV_IT[item.severity_label]} ${STATUS_IT[item.status] || ""}`.toLowerCase();
    return query.toLowerCase().split(/\s+/).filter(Boolean).every((t) => {
      const neg = t.startsWith("-") && t.length > 1; const body = neg ? t.slice(1) : t;
      const hit = body.split("|").filter(Boolean).some((p) => hay.includes(p));
      return neg ? !hit : hit;
    });
  }
  function ReviewPage({ id, reviews }) {
    const rid = id || (reviews[0] && reviews[0].id);
    const [s] = useLoad(() => (rid ? api("GET", `/reviews/${rid}`) : Promise.resolve(null)), [rid]);
    const [q, setQ] = useState("");
    const [grey, setGrey] = useState(true);
    const [sort, setSort] = useState("sev");
    const rv = s.data;
    const list = useMemo(() => {
      if (!rv) return [];
      const l = rv.findings.filter((f) => matches(f, q) && (grey || f.status === "open"));
      const key = { sev: (a, b) => b.severity - a.severity || a.file.localeCompare(b.file), file: (a, b) => a.file.localeCompare(b.file) || (a.line || 0) - (b.line || 0), rule: (a, b) => a.rule_id.localeCompare(b.rule_id) }[sort];
      return l.sort(key);
    }, [rv, q, grey, sort]);
    if (!rid) return html`<div className="card"><h1>Nessuna review ancora</h1><p>Lancia <code>aigit review</code> in questo progetto, oppure fai un <code>git push</code> con l'hook installato.</p></div>`;
    if (s.error) return html`<p className="banner">${s.error}</p>`;
    if (!rv) return html`<p className="muted"><span className="spin"></span> Carico…</p>`;
    const counts = {}; rv.findings.filter((f) => f.status === "open").forEach((f) => { counts[f.severity_label] = (counts[f.severity_label] || 0) + 1; });
    return html`<div>
      <div className="row"><h1 className="grow" style=${{ margin: 0 }}>Review #${rv.id} <span className="muted" style=${{ fontWeight: 400 }}>${rv.scope}</span></h1>
        <span className=${"chip " + (rv.blocked ? "block" : "ok")}>${rv.blocked ? "PUSH BLOCCATO" : "push consentito"}</span></div>
      <p className="row">${["critical", "high", "medium", "low", "info"].filter((k) => counts[k]).map((k) => html`<span key=${k}><${Sev} label=${k} /> ${counts[k]}</span>`)}
        ${!Object.keys(counts).length && html`<span className="muted">nessun problema aperto</span>`}</p>
      ${rv.llm && rv.llm.plan && html`<p className="muted">Sessioni da <code>reviews.md</code>: ${rv.llm.plan.steps.join(" · ")}</p>`}
      <div className="row card">
        <div className="grow"><label className="muted" htmlFor="q">Filtra: parole separate da spazio = E · <code>a|b</code> = O · <code>-parola</code> = NON</label>
          <input id="q" type="search" style=${{ width: "100%" }} value=${q} placeholder="es. bandit -test alta|media" onChange=${(e) => setQ(e.target.value)} /></div>
        <div><label className="muted" htmlFor="sort">Ordina</label><br/><select id="sort" value=${sort} onChange=${(e) => setSort(e.target.value)}>
          <option value="sev">gravità</option><option value="file">file</option><option value="rule">regola</option></select></div>
        <label className="check"><input type="checkbox" checked=${grey} onChange=${(e) => setGrey(e.target.checked)} /> mostra anche i grigi</label>
      </div>
      <p className="muted" aria-live="polite">${list.length} di ${rv.findings.length} problemi</p>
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
      <header className="top"><span className="brand">aigit</span><span className="repo">${state ? state.repo + (state.branch ? " · " + state.branch : "") : ""}</span>
        <nav className="tabs" aria-label="Sezioni">
          <a href="#/" aria-current=${page === "review" || page === "finding" || page === "fix" ? "page" : undefined}>Problemi</a>
          <a href="#/spec" aria-current=${page === "spec" ? "page" : undefined}>Regole</a></nav></header>
      <main>
        ${st.error && html`<p className="banner">${st.error}</p>`}
        ${state && (page === "review") && html`<${ReviewPage} id=${route.id} reviews=${state.reviews} />`}
        ${page === "finding" && route.id && html`<${FindingPage} id=${route.id} toast=${toast} />`}
        ${page === "fix" && route.id && html`<div><p><a href="#/">← Tutti i problemi</a></p><${FixView} fixId=${route.id} toast=${toast} /></div>`}
        ${page === "spec" && html`<${SpecPage} toast=${toast} />`}
      </main>
      ${toastMsg && html`<div className=${"toast" + (toastMsg.err ? " err" : "")} role="status" aria-live="polite">${toastMsg.msg}</div>`}
    </div>`;
  }

  ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
})();
