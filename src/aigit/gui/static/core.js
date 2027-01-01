/* aigit GUI, parti comuni: richieste al server, caricamento, gravita', differenze. Espone window.Aigit. */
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
  const TEST_ST = { verified: ["✔", "verificato", "ok"], passed: ["✔", "passa", "ok"], weak: ["!", "debole: non prova nulla", "warn"], failing: ["✘", "fallisce sul codice attuale", "block"],
    error: ["✘", "errore", "block"], unsafe: ["⛔", "rifiutato, mai eseguito", "block"], skipped: ["–", "non testabile", ""], unverified: ["?", "non provato", "warn"], discarded: ["–", "scartato", ""] };

  window.Aigit = { html, TOKEN, SEV_IT, SEV_N, STATUS_IT, VERD_IT, TEST_ST, api, useRoute, useLoad, Sev, DiffTable };
})();
