/* La lingua della pagina: i testi nel codice sono in italiano e si traducono mentre si disegnano, con lo stesso catalogo dei comandi (aigit/lang.py).
   Cio' che il catalogo non conosce (codice, nomi, testi scritti dal modello) resta com'e'. */
(function () {
  const { now, words } = window.AIGIT_LANG;
  const known = new Map(Object.entries(words)), kept = new Map();
  const CUTS = ["\n", "; ", " · ", " — ", ". ", ": ", ", ", " «"], SLOT = /\{\d+\}/g;
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const patterns = [];
  for (const [it, other] of known) {
    const fixed = it.split(SLOT), slots = it.match(SLOT);
    const letters = fixed.join("").replace(/[^\p{L}]/gu, "").length;
    if (!slots || !letters || Math.max(...fixed.map((x) => x.length)) < 3) continue;
    const seen = new Set();
    const rx = slots.reduce((r, s, i) => { const n = s.slice(1, -1), again = seen.has(n); seen.add(n); return r + (again ? `\\k<s${n}>` : `(?<s${n}>.*?)`) + esc(fixed[i + 1]); }, esc(fixed[0]));
    patterns.push({ rx: new RegExp("^" + rx + "$", "s"), key: fixed.reduce((a, b) => (b.length > a.length ? b : a)).trim(), other, short: letters < 12, size: fixed.join("").length });
  }
  patterns.sort((a, b) => b.size - a.size);

  function say(text, deep) {
    const bare = text.trim();
    if (bare.length < 2 || !/\p{L}/u.test(bare)) return text;
    if (known.has(text)) return known.get(text);
    const at = text.indexOf(bare), around = (x) => text.slice(0, at) + x + text.slice(at + bare.length);
    const flat = bare.replace(/\s+/g, " ");
    if (known.has(flat)) return around(known.get(flat));
    if (deep > 6) return text;
    if (!bare.includes("\n")) for (const p of patterns) {
      const m = bare.includes(p.key) && !(p.short && bare.length > 90) && p.rx.exec(bare);
      if (m) return around(p.other.replace(SLOT, (s) => say(m.groups["s" + s.slice(1, -1)], deep + 1)));
    }
    for (const cut of CUTS) if (text.includes(cut)) {
      const was = text.split(cut), parts = was.map((x) => say(x, deep + 1));
      if ((cut === ", " || cut === ". ") && parts.some((p, i) => p === was[i] && p.trim().includes(" "))) break;
      return parts.join(cut);
    }
    const m = /^([#>*\-\s|✔✘?•]+|[\d.,]+\s+)(.+)$/s.exec(text);
    return m ? m[1] + say(m[2], deep + 1) : text;
  }
  function tr(text) {
    if (now === "it" || typeof text !== "string" || text.length > 3000) return text;
    let t = kept.get(text);
    if (t === undefined) { t = say(text, 0); if (kept.size > 20000) kept.clear(); kept.set(text, t); }
    return t;
  }
  const CODE = new Set(["code", "pre", "mark", "textarea", "script", "style"]), NAMES = ["title", "placeholder", "aria-label", "alt", "label"];
  function element(type, props, ...children) {
    const host = typeof type === "string";
    if (now === "it" || !host || CODE.has(type) || (props && (props.translate === "no" || props.className === "aig-code"))) return React.createElement(type, props, ...children);
    let p = props;
    for (const n of NAMES) if (props && typeof props[n] === "string") { if (p === props) p = { ...props }; p[n] = tr(props[n]); }
    return React.createElement(type, p, ...children.map((c) => (Array.isArray(c) ? c.map(tr) : tr(c))));
  }
  window.AigitLang = { tr, element };
})();
