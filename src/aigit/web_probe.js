// Caricato in ogni node che i test avviano (NODE_OPTIONS): chiede al browser che pilotano quali funzioni delle pagine sono girate. Non cambia le pagine ne' i test.
const fs = require("fs"), path = require("path"), OUT = process.env.AIGIT_WEB_COVERAGE;
if (OUT && globalThis.WebSocket) {
  const Real = globalThis.WebSocket, seen = new Map();
  let n = 1e9;                                            // i numeri dei messaggi dei test partono da 1
  const keep = scripts => {
    for (const s of scripts || []) {
      if (!/^https?:.*\.[cm]?js(\?|$)/.test(s.url)) continue;
      const end = Math.max(...s.functions.map(f => f.ranges[0].endOffset)), key = `${s.url.split("?")[0]}|${end}`, all = seen.get(key) || new Map();
      seen.set(key, all);
      for (const f of s.functions) { const r = f.ranges[0], at = `${r.startOffset}|${r.endOffset}`; all.set(at, (all.get(at) || 0) + r.count); }
    }
  };
  globalThis.WebSocket = class WebSocket extends Real {
    constructor(...a) {
      super(...a);
      this.page = /devtools\/page/.test(String(a[0]));
      if (!this.page) return;
      this.addEventListener("open", () => { this.ask("Profiler.enable"); this.ask("Profiler.startPreciseCoverage", { callCount: true, detailed: false }); setInterval(() => this.grab(), 1500).unref(); });
      this.addEventListener("message", ev => {
        if (!/"id":1\d{9}\b/.test(String(ev.data).slice(0, 60))) return;
        const m = JSON.parse(ev.data);
        this.waiting = false;
        if (m.result && m.result.result) keep(m.result.result);
      });
    }
    ask(method, params = {}) { try { super.send(JSON.stringify({ id: ++n, method, params })); } catch (e) { /* gia' chiuso */ } }
    grab(now) { if (now || !this.waiting) { this.waiting = true; this.ask("Profiler.takePreciseCoverage"); } }
    send(d) {                                             // cio' che la pagina ha fatto si perde quando ne arriva un'altra: si chiede prima
      if (this.page && /"method":"Page\.(navigate|reload|close)|"method":"Browser\.close|location\.(reload|href ?=)/.test(d)) this.grab(true);
      return super.send(d);
    }
  };
  process.on("exit", () => {
    if (seen.size) fs.writeFileSync(path.join(OUT, `page-${process.pid}-${Date.now()}.json`), JSON.stringify({ result: [...seen].map(([k, m]) =>
      ({ url: k.split("|")[0], functions: [...m].map(([at, count]) => ({ ranges: [{ startOffset: +at.split("|")[0], endOffset: +at.split("|")[1], count }] })) })) }));
  });
}
