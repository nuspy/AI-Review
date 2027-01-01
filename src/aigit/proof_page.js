"use strict";
/* A small page for the tests aigit writes: elements, events, timers the test moves by hand, and a server that answers what the test says.
   page({files, answers, html}), or page({whole: "the/page.html", answers}) for a page of the project with all its scripts -> {window, document, calls, run(code), tick(ms), settle(), find(selector), all(selector), broken} */
const fs = require("fs"), path = require("path"), vm = require("vm"), zlib = require("zlib");
/* what a real server answered, recorded by the project: a whole page gets it for everything the test does not answer itself */
const kept = (() => { const f = process.env.AIGIT_PAGE_ANSWERS; if (!f) return {}; const raw = fs.readFileSync(f); return JSON.parse((f.endsWith(".gz") ? zlib.gunzipSync(raw) : raw).toString("utf8")); })();
const recorded = kept.answers && typeof kept.answers.answers === "object" ? kept.answers : typeof kept.answers === "object" ? kept : { answers: kept };

const VOID = new Set(["br", "img", "input", "hr", "meta", "link", "source", "wbr", "col", "area", "base", "embed", "track", "param"]);
const unescape = s => s.replace(/&(amp|lt|gt|quot|#39|nbsp);/g, (_, n) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'", nbsp: "\u00a0" })[n]);
const escape = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
const camel = s => s.replace(/-(\w)/g, (_, c) => c.toUpperCase()), dashed = s => s.replace(/[A-Z]/g, c => "-" + c.toLowerCase());

class Target {
  constructor() { this._on = {}; }
  addEventListener(type, fn, o) { (this._on[type] = this._on[type] || []).push({ fn, once: !!(o && o.once) }); }
  removeEventListener(type, fn) { this._on[type] = (this._on[type] || []).filter(x => x.fn !== fn); }
  dispatchEvent(e) {
    if (!e.target) e.target = this;
    for (let at = this; at; at = e.bubbles ? at.parentNode : null) {
      e.currentTarget = at;
      if (typeof at["on" + e.type] === "function" && at["on" + e.type](e) === false) e.preventDefault();
      for (const x of [...(at._on[e.type] || [])]) {
        if (x.once) at.removeEventListener(e.type, x.fn);
        if (typeof x.fn === "function") x.fn.call(at, e); else x.fn.handleEvent(e);
        if (e._now) break;
      }
      if (e._stop) break;
    }
    return !e.defaultPrevented;
  }
}
class Event {
  constructor(type, o = {}) { Object.assign(this, { bubbles: false, cancelable: true, detail: undefined }, o, { type, defaultPrevented: false, target: null }); }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this._stop = true; }
  stopImmediatePropagation() { this._stop = this._now = true; }
}

class Node extends Target {
  constructor(doc) { super(); this.ownerDocument = doc; this.parentNode = null; this.childNodes = []; }
  get parentElement() { return this.parentNode instanceof Element ? this.parentNode : null; }
  get children() { return this.childNodes.filter(n => n instanceof Element); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  get childElementCount() { return this.children.length; }
  get isConnected() { for (let n = this; n; n = n.parentNode) if (n === this.ownerDocument) return true; return false; }
  _beside(step, only) { const all = this.parentNode ? (only ? this.parentNode.children : this.parentNode.childNodes) : []; return all[all.indexOf(this) + step] || null; }
  get nextSibling() { return this._beside(1); }
  get previousSibling() { return this._beside(-1); }
  get nextElementSibling() { return this._beside(1, true); }
  get previousElementSibling() { return this._beside(-1, true); }
  _put(at, items) {
    const list = items.flatMap(x => x instanceof Fragment ? [...x.childNodes] : [x instanceof Node ? x : new Text(this.ownerDocument, String(x))]);
    for (const n of list) { const was = n.parentNode; if (was) { const i = was.childNodes.indexOf(n); if (was === this && i < at) at--; was.childNodes.splice(i, 1); } n.parentNode = this; this.childNodes.splice(at++, 0, n); }
  }
  append(...xs) { this._put(this.childNodes.length, xs); }
  prepend(...xs) { this._put(0, xs); }
  appendChild(n) { this.append(n); return n; }
  insertBefore(n, ref) { this._put(ref ? this.childNodes.indexOf(ref) : this.childNodes.length, [n]); return n; }
  removeChild(n) { n.remove(); return n; }
  replaceChildren(...xs) { for (const n of this.childNodes) n.parentNode = null; this.childNodes = []; this.append(...xs); }
  before(...xs) { if (this.parentNode) this.parentNode._put(this.parentNode.childNodes.indexOf(this), xs); }
  after(...xs) { if (this.parentNode) this.parentNode._put(this.parentNode.childNodes.indexOf(this) + 1, xs); }
  replaceWith(...xs) { this.before(...xs); this.remove(); }
  remove() { if (this.parentNode) { this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1); this.parentNode = null; } }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  get textContent() { return this.childNodes.map(n => n.textContent).join(""); }
  set textContent(t) { this.replaceChildren(...(t === "" || t == null ? [] : [new Text(this.ownerDocument, String(t))])); }
  _all() { return this.children.flatMap(c => [c, ...c._all()]); }
  querySelectorAll(sel) { return this._all().filter(e => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
class Text extends Node {
  constructor(doc, t) { super(doc); this.data = t; this.nodeType = 3; }
  get textContent() { return this.data; }
  set textContent(t) { this.data = String(t); }
  get nodeValue() { return this.data; }
}
class Fragment extends Node { constructor(doc) { super(doc); this.nodeType = 11; } }

class Element extends Node {
  constructor(doc, tag) {
    super(doc); this.nodeType = 1; this.localName = tag.toLowerCase(); this.tagName = tag.toUpperCase(); this._a = {}; this._value = null; this._checked = null;
    this.style = new Proxy({ setProperty(k, v) { this[k] = String(v); }, getPropertyValue(k) { return this[k] || ""; }, removeProperty(k) { delete this[k]; } }, { get: (o, k) => k in o ? o[k] : "" });
    this.dataset = new Proxy({}, {
      get: (_, k) => typeof k === "string" ? this._a["data-" + dashed(k)] : undefined, set: (_, k, v) => { this._a["data-" + dashed(k)] = String(v); return true; }, has: (_, k) => "data-" + dashed(String(k)) in this._a,
      deleteProperty: (_, k) => { delete this._a["data-" + dashed(k)]; return true; },
      ownKeys: () => Object.keys(this._a).filter(k => k.startsWith("data-")).map(k => camel(k.slice(5))), getOwnPropertyDescriptor: (_, k) => ({ enumerable: true, configurable: true, value: this._a["data-" + dashed(k)] }) });
    const names = () => (this._a.class || "").split(/\s+/).filter(Boolean), keep = l => { this._a.class = l.join(" "); };
    this.classList = { add: (...c) => keep([...new Set([...names(), ...c])]), remove: (...c) => keep(names().filter(x => !c.includes(x))), contains: c => names().includes(c),
      toggle: (c, on) => { const want = on === undefined ? !names().includes(c) : !!on; if (want) this.classList.add(c); else this.classList.remove(c); return want; }, [Symbol.iterator]: () => names()[Symbol.iterator]() };
    for (const k of ["scrollTop", "scrollLeft", "scrollHeight", "scrollWidth", "clientHeight", "clientWidth", "offsetHeight", "offsetWidth", "offsetTop", "offsetLeft"]) this[k] = 0;
  }
  getAttribute(k) { return k in this._a ? this._a[k] : null; }
  setAttribute(k, v) { this._a[k] = String(v); }
  removeAttribute(k) { delete this._a[k]; }
  hasAttribute(k) { return k in this._a; }
  toggleAttribute(k, on) { const want = on === undefined ? !(k in this._a) : !!on; if (want) this._a[k] = ""; else delete this._a[k]; return want; }
  get className() { return this._a.class || ""; }
  set className(v) { this._a.class = String(v); }
  get value() {
    if (this.localName === "select") { const o = this.options, on = o.find(x => x._picked) || o.find(x => "selected" in x._a) || o[0]; return this._none || !on ? "" : on.value; }
    if (this.localName === "option") return "value" in this._a ? this._a.value : this.textContent;
    return this._value !== null ? this._value : this.localName === "textarea" ? this.textContent : this._a.value || "";
  }
  set value(v) {
    v = v == null ? "" : String(v);
    if (this.localName === "select") { const o = this.options; o.forEach(x => { x._picked = false; }); const on = o.find(x => x.value === v); this._none = !on; if (on) on._picked = true; }
    else if (this.localName === "option") this._a.value = v; else this._value = v;
  }
  get options() { return this.querySelectorAll("option"); }
  get selectedIndex() { const v = this.value; return this._none ? -1 : this.options.findIndex(o => o.value === v); }
  get checked() { return this._checked !== null ? this._checked : "checked" in this._a; }
  set checked(v) { this._checked = !!v; }
  get innerHTML() { return this.childNodes.map(n => n instanceof Text ? escape(n.data) : n.outerHTML).join(""); }
  set innerHTML(html) { this.replaceChildren(); parse(this, String(html)); }
  get outerHTML() { return `<${this.localName}${Object.entries(this._a).map(([k, v]) => ` ${k}="${escape(v)}"`).join("")}>` + (VOID.has(this.localName) ? "" : `${this.innerHTML}</${this.localName}>`); }
  get innerText() { return this.textContent; }
  set innerText(t) { this.textContent = t; }
  insertAdjacentElement(where, e) { ({ beforebegin: () => this.before(e), afterbegin: () => this.prepend(e), beforeend: () => this.append(e), afterend: () => this.after(e) })[where](); return e; }
  insertAdjacentText(where, t) { this.insertAdjacentElement(where, new Text(this.ownerDocument, String(t))); }
  cloneNode(deep) { const f = new Fragment(this.ownerDocument); parse(f, this.outerHTML); const e = f.firstChild; if (!deep) e.replaceChildren(); e.remove(); return e; }
  insertAdjacentHTML(where, html) { const f = new Fragment(this.ownerDocument); parse(f, html); ({ beforebegin: () => this.before(f), afterbegin: () => this.prepend(f), beforeend: () => this.append(f), afterend: () => this.after(f) })[where](); }
  matches(sel) { return split(sel, ",").some(s => fits(this, s.trim())); }
  closest(sel) { for (let n = this; n instanceof Element; n = n.parentNode) if (n.matches(sel)) return n; return null; }
  get form() { return this.closest("form"); }
  get elements() { return this.querySelectorAll("input,select,textarea,button"); }
  click() {
    if (this.disabled) return;
    const box = this.localName === "input" && ["checkbox", "radio"].includes(this.type);
    if (box) this.checked = this.type === "radio" || !this.checked;
    const go = this.dispatchEvent(new Event("click", { bubbles: true }));
    if (box) { this.dispatchEvent(new Event("input", { bubbles: true })); this.dispatchEvent(new Event("change", { bubbles: true })); }
    if (go && this.localName === "button" && (this._a.type || "submit") === "submit" && this.form) this.form.dispatchEvent(new Event("submit", { bubbles: true }));
    if (go && this.localName === "summary" && this.parentNode) { this.parentNode.open = !this.parentNode.open; this.parentNode.dispatchEvent(new Event("toggle")); }
  }
  focus() { this.ownerDocument.activeElement = this; this.dispatchEvent(new Event("focus")); }
  blur() { if (this.ownerDocument.activeElement === this) this.ownerDocument.activeElement = this.ownerDocument.body; this.dispatchEvent(new Event("blur")); }
  requestSubmit() { this.dispatchEvent(new Event("submit", { bubbles: true })); }
  showModal() { this.open = true; } show() { this.open = true; } close() { this.open = false; this.dispatchEvent(new Event("close")); }
  select() {} scrollIntoView() {} scrollTo() {} setSelectionRange() {} animate() { return { finished: Promise.resolve(), cancel() {} }; }
  getBoundingClientRect() { return { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
}
for (const k of ["id", "type", "name", "href", "src", "title", "placeholder", "htmlFor", "role", "lang", "min", "max", "step", "accept"])
  Object.defineProperty(Element.prototype, k, { get() { return this._a[k === "htmlFor" ? "for" : k] || (k === "type" && this.localName === "button" ? "submit" : ""); }, set(v) { this._a[k === "htmlFor" ? "for" : k] = String(v); } });
for (const k of ["disabled", "hidden", "open", "required", "readOnly", "multiple", "selected", "draggable"])
  Object.defineProperty(Element.prototype, k, { get() { return k.toLowerCase() in this._a; }, set(v) { if (v) this._a[k.toLowerCase()] = ""; else delete this._a[k.toLowerCase()]; if (k === "selected") this._picked = !!v; } });

function split(s, by) { const out = [""]; let deep = 0; for (const c of s) { if ("([".includes(c)) deep++; if (")]".includes(c)) deep--; if (c === by && !deep) out.push(""); else out[out.length - 1] += c; } return out; }
function simple(e, s) {
  const re = /^(?:([\w-]+|\*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:([~^$*|]?=)["']?([^"'\]]*)["']?)?\]|:not\(([^()]*(?:\([^()]*\))?[^()]*)\)|:([\w-]+)(?:\(([^)]*)\))?)/;
  while (s) {
    const m = re.exec(s); if (!m) throw new Error("the page of the test does not know the selector " + s);
    s = s.slice(m[0].length);
    const [, tag, id, cls, attr, op, want, not, pseudo] = m, have = attr && e.getAttribute(attr), among = e.parentNode ? e.parentNode.children : [e];
    if (tag && tag !== "*" && tag.toLowerCase() !== e.localName) return false;
    if (id && e.id !== id) return false;
    if (cls && !e.classList.contains(cls)) return false;
    if (attr && (have === null || op && !({ "=": have === want, "^=": have.startsWith(want), "$=": have.endsWith(want), "*=": have.includes(want), "~=": have.split(/\s+/).includes(want), "|=": have === want || have.startsWith(want + "-") })[op])) return false;
    if (not && e.matches(not)) return false;
    if (pseudo && !({ checked: e.checked || e.localName === "option" && e._picked, disabled: e.disabled, enabled: !e.disabled, "first-child": among[0] === e, "last-child": among[among.length - 1] === e, empty: !e.childNodes.length, focus: e.ownerDocument.activeElement === e })[pseudo]) return false;
  }
  return true;
}
function fits(e, sel) {
  const parts = sel.replace(/\s*([>+~])\s*(?![^[]*\])/g, " $1 ").trim().split(/\s+(?![^[(]*[\])])/);
  const go = (at, i) => {
    if (!simple(at, parts[i])) return false;
    if (!i) return true;
    const how = parts[i - 1];
    if (how === ">") return at.parentNode instanceof Element && go(at.parentNode, i - 2);
    if (how === "+") return !!at.previousElementSibling && go(at.previousElementSibling, i - 2);
    if (how === "~") { for (let n = at.previousElementSibling; n; n = n.previousElementSibling) if (go(n, i - 2)) return true; return false; }
    for (let n = at.parentNode; n instanceof Element; n = n.parentNode) if (go(n, i - 1)) return true;
    return false;
  };
  return go(e, parts.length - 1);
}
function parse(into, html) {
  const doc = into.ownerDocument; let at = into;
  for (const m of html.matchAll(/<!--[\s\S]*?-->|<(\/?)([\w-]+)((?:\s+[\w:@.-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+|<)/g)) {
    if (m[5] !== undefined) { at.append(new Text(doc, unescape(m[5]))); continue; }
    if (!m[2]) continue;
    const tag = m[2].toLowerCase();
    if (m[1]) { for (let n = at; n !== into; n = n.parentNode) if (n.localName === tag) { at = n.parentNode; break; } continue; }
    const e = new Element(doc, tag);
    for (const a of (m[3] || "").matchAll(/([\w:@.-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) e._a[a[1]] = unescape(a[2] !== undefined ? a[2] : a[3] !== undefined ? a[3] : a[4] || "");
    at.append(e);
    if (!VOID.has(tag) && !m[4]) at = e;
  }
}

class Document extends Node {
  constructor() {
    super(null); this.ownerDocument = this; this.nodeType = 9; this.documentElement = new Element(this, "html"); this.head = new Element(this, "head"); this.body = new Element(this, "body");
    this.append(this.documentElement); this.documentElement.append(this.head, this.body); this.activeElement = this.body; this.hidden = false; this.visibilityState = "visible"; this.readyState = "complete"; this.cookie = ""; this.title = "";
  }
  get scrollingElement() { return this.documentElement; }
  createElement(tag) { return new Element(this, tag); }
  createElementNS(_, tag) { return new Element(this, tag); }
  createTextNode(t) { return new Text(this, String(t)); }
  createDocumentFragment() { return new Fragment(this); }
  getElementById(id) { return this._all().find(e => e.id === id) || null; }
  getElementsByClassName(c) { return this.querySelectorAll("." + c); }
  getElementsByTagName(t) { return this.querySelectorAll(t); }
}

/* answers: {"GET api/x": value | (body, url) => value | {status, body} | Error}; a promise is answered when the test settles it */
function page({ files = [], whole = "", answers = {}, html = "", globals = {} } = {}) {
  const document = new Document(), calls = [], silent = [], timers = new Map(); let now = whole && recorded.at || 1_700_000_000_000, next = 1;
  const at = (fn, ms, every, args) => { timers.set(next, { fn, at: now + Math.max(0, Number(ms) || 0), every, args }); return next++; };
  const store = () => { const d = new Map(); return { getItem: k => d.has(String(k)) ? d.get(String(k)) : null, setItem: (k, v) => d.set(String(k), String(v)), removeItem: k => d.delete(String(k)), clear: () => d.clear(), key: i => [...d.keys()][i] || null, get length() { return d.size; } }; };
  const fetch = async (url, o = {}) => {
    const method = (o.method || "GET").toUpperCase(), plain = String(url), body = typeof o.body === "string" && /^[[{"]/.test(o.body) ? JSON.parse(o.body) : o.body;
    calls.push({ method, url: plain, body });
    const key = [`${method} ${plain}`, `${method} ${plain.split("?")[0]}`, plain, plain.split("?")[0]].find(k => k in answers);
    const real = key === undefined && whole && method === "GET" ? [`GET ${plain}`, plain, `GET ${plain.split("?")[0]}`, plain.split("?")[0]].find(k => k in recorded.answers) : undefined;
    if (real !== undefined && recorded.answers[real] && recorded.answers[real].stream) return { ok: true, status: 200, headers: { get: () => "text/event-stream" }, body: { getReader: () => ({ read: () => new Promise(() => {}), cancel: async () => {} }) }, text: () => new Promise(() => {}), json: () => new Promise(() => {}) };
    let got = real !== undefined ? structuredClone(recorded.answers[real]) : key === undefined ? { status: 404, body: {} } : answers[key];
    if (typeof got === "function") got = got(body, plain);
    got = await got;
    if (key === undefined && real === undefined && !silent.some(x => x.url === plain)) silent.push({ method, url: plain });
    if (got instanceof Error) throw got;
    const full = got && typeof got === "object" && typeof got.status === "number" && "body" in got ? got : { status: 200, body: got }, text = typeof full.body === "string" ? full.body : JSON.stringify(full.body);
    return { ok: full.status >= 200 && full.status < 300, status: full.status, headers: { get: () => null }, json: async () => JSON.parse(text), text: async () => text, blob: async () => ({ size: text.length }), body: null };
  };
  class Clock extends Date { constructor(...a) { if (a.length) super(...a); else super(now); } static now() { return now; } }
  const window = Object.assign(new Target(), { document, console, fetch, Event, CustomEvent: Event, KeyboardEvent: Event, MouseEvent: Event, InputEvent: Event, Node, Element, HTMLElement: Element, Text, Date: Clock,
    setTimeout: (f, ms, ...a) => at(f, ms, 0, a), setInterval: (f, ms, ...a) => at(f, ms, Math.max(1, Number(ms) || 1), a), clearTimeout: id => { timers.delete(id); }, clearInterval: id => { timers.delete(id); },
    requestAnimationFrame: f => at(f, 16, 0, [now]), cancelAnimationFrame: id => { timers.delete(id); }, queueMicrotask, structuredClone, URL, URLSearchParams, TextEncoder, TextDecoder, AbortController, Blob, performance: { now: () => now },
    localStorage: store(), sessionStorage: store(), navigator: { language: "en", languages: ["en"], userAgent: "aigit", clipboard: { writeText: async () => {} }, onLine: true }, innerWidth: 1280, innerHeight: 800, devicePixelRatio: 1,
    location: { href: "http://localhost/", origin: "http://localhost", host: "localhost", hostname: "localhost", protocol: "http:", pathname: "/", search: "", hash: "", reload() {} }, history: { pushState() {}, replaceState() {} },
    matchMedia: () => Object.assign(new Target(), { matches: false }), getComputedStyle: e => e.style, scrollTo() {}, confirm: () => true, alert() {}, prompt: () => null, CSS: { escape: s => s, supports: () => false },
    ResizeObserver: class { observe() {} unobserve() {} disconnect() {} }, IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} }, MutationObserver: class { observe() {} disconnect() {} takeRecords() { return []; } }, authHeaders: () => ({}) }, globals);
  window.window = window.self = window.globalThis = window.top = window;
  document.defaultView = window;
  for (const k of ["addEventListener", "removeEventListener", "dispatchEvent"]) window[k] = Target.prototype[k].bind(window);
  if (html) document.body.innerHTML = html;
  vm.createContext(window);
  const settle = async (turns = 30) => { for (let i = 0; i < turns; i++) await new Promise(r => setImmediate(r)); };
  const tick = async ms => {                                    // moves the clock: the timers due in between go off in their order
    await settle();
    for (const end = now + ms; ;) {
      const due = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
      if (!due) { now = end; break; }
      const [id, t] = due; now = Math.max(now, t.at);
      if (t.every) t.at = now + t.every; else timers.delete(id);
      t.fn(...t.args); await settle();
    }
  };
  const run = code => vm.runInContext(code, window);
  for (const f of files) vm.runInContext(fs.readFileSync(path.resolve(process.cwd(), f), "utf8"), window, { filename: f });
  const broken = [];                                            // the scripts of a whole page that stopped while loading, as a browser would leave them
  if (whole) {
    const text = fs.readFileSync(path.resolve(process.cwd(), whole), "utf8").replace(/<!--[\s\S]*?-->/g, ""), body = /<body([^>]*)>([\s\S]*)<\/body>/i.exec(text), scripts = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
    document.body.innerHTML = (body ? body[2] : text).replace(scripts, "");
    for (const m of (/<html([^>]*)>/i.exec(text) || ["", ""])[1].matchAll(/([\w-]+)="([^"]*)"/g)) document.documentElement.setAttribute(m[1], m[2]);
    for (const [, head, code] of text.matchAll(scripts)) {
      const src = (/\bsrc\s*=\s*["']([^"']+)["']/.exec(head) || [])[1], kind = (/\btype\s*=\s*["']([^"']+)["']/.exec(head) || [])[1];
      if (kind && !/javascript/.test(kind) || src && /^(?:\w+:)?\/\//.test(src)) continue;
      const file = src ? found(path.dirname(whole), src.split(/[?#]/)[0].replace(/^\//, "")) : whole;
      if (!file) { broken.push(`${src}: the file is not in the project`); continue; }
      try { vm.runInContext(src ? fs.readFileSync(path.resolve(process.cwd(), file), "utf8") : code, window, { filename: file }); }
      catch (e) { broken.push(`${file}: ${e && e.message}`); }
    }
    document.dispatchEvent(new Event("DOMContentLoaded", { bubbles: true })); window.dispatchEvent(new Event("load"));
  }
  opened.push({ broken, silent, document });
  return { window, document, calls, answers, broken, run, tick, settle, find: s => document.querySelector(s), all: s => document.querySelectorAll(s) };
}
/* the file a page names: beside the page, or in one of the folders above it (a server may serve a folder under another name) */
function found(dir, src) { for (let at = dir; ; at = path.dirname(at)) { const f = path.join(at, src); if (fs.existsSync(path.resolve(process.cwd(), f))) return f.split(path.sep).join("/"); if (at === "." || at === path.dirname(at)) return null; } }
const opened = [];
/* what a person would see if the page were on the screen now: for whoever has to understand why a test failed */
function state() {
  const last = opened[opened.length - 1]; if (!last) return "";
  const seen = e => { for (let n = e; n instanceof Element; n = n.parentNode) if (n.hidden || n.style.display === "none" || n.localName === "template" || n.localName === "dialog" && !n.open) return false; return true; };
  const label = e => `${e.localName}${e.id ? "#" + e.id : e.className ? "." + e.className.trim().split(/\s+/).join(".") : ""}${e.textContent.trim() ? ` "${e.textContent.trim().replace(/\s+/g, " ").slice(0, 40)}"` : ""}`;
  return [last.broken.length ? "scripts that stopped while loading: " + last.broken.slice(0, 5).join("; ") : "", last.silent.length ? "requests that had no answer (404): " + last.silent.slice(0, 40).map(x => `${x.method} ${x.url}`).join(", ") : "",
    "on the page now: " + last.document.querySelectorAll("button,select,input,h1,h2,h3").filter(seen).slice(0, 60).map(label).join(" | ")].filter(Boolean).join("\n").slice(0, 4500);
}
module.exports = { page, state };
