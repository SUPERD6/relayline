/* The panel area of `ccx ui` (#1423). It starts, reads and sends the page's heartbeat by itself, so a slow or broken
   /api/data leaves it alone. Each panel is a file /panels/<name>.js that calls
   CCX.panels.register("<name>", {mount, render}); one that is missing or fails takes only its own cell with it.
   render(body, data, help) draws into an empty element; help = {t, when, name}. */
(function () {
  "use strict";
  const BEAT_MS = 10000, EVERY_MS = 30000, LOADING_MS = 2000, GIVE_UP_MS = 10000, MOST_MS = 300000;
  /* only what must be said when strings.json itself cannot be read */
  const FEW = {
    zh: {panel_failed: "这一块暂时读不到：{why}", panel_retry: "重试", panel_loading: "读取中…",
         panel_why_script: "页面脚本没加载成功", panel_why_network: "连不上 ccx"},
    en: {panel_failed: "This panel cannot be read right now: {why}", panel_retry: "Retry", panel_loading: "reading…",
         panel_why_script: "its page script did not load", panel_why_network: "ccx does not answer"}};
  const KNOWN = {claude: "Claude", codex: "Codex", deepseek: "DeepSeek", dsh: "DeepSeek (dsh)", gemini: "Gemini"};
  const cells = new Map();
  let STR = {}, TOKEN = "", LANG = "en", failing = 0;

  function t(key, params) {
    if (params && params.n === 1 && (STR[LANG] || {})[key + "_1"] !== undefined) key += "_1";
    let s = [STR[LANG], FEW[LANG], STR.en, FEW.en].map(x => (x || {})[key]).find(x => typeof x === "string");
    if (s === undefined) return "[" + key + "]";
    for (const k in params || {}) s = s.split("{" + k + "}").join(String(params[k]));
    return s;
  }
  function ago(seconds) {
    const m = Math.floor(Math.max(0, Date.now() / 1000 - seconds) / 60);
    return m < 1 ? t("panel_now") : m < 60 ? t("panel_min", {n: m}) : m < 2880 ? t("panel_hours", {n: Math.floor(m / 60)})
      : t("panel_days", {n: Math.floor(m / 1440)});
  }
  function when(seconds) {
    return new Date(seconds * 1000).toLocaleString(LANG === "zh" ? "zh-CN" : "en",
      {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
  }
  const help = {t, when, ago, name: id => KNOWN[id] || String(id)};
  function el(tag, cls, text) {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  }

  /* ---------- drawing: what was shown stays, with its age; only the line under it says what went wrong ---------- */
  function why(code) {
    const s = t("panel_why_" + code);
    return s.startsWith("[") ? String(code) : s;
  }
  function draw(c) {
    c.title.textContent = t("panel_" + c.name);
    if (c.last && c.impl && (c.fresh || c.lang !== LANG)) {
      const body = el("div", "panel-body");
      try {
        c.impl.render(body, c.last.data, help);
        c.body.replaceWith(body); c.body = body;
        if (c.why === "draw") c.why = "";
      } catch (e) { c.why = "draw"; }
      c.fresh = false; c.lang = LANG;
    }
    c.note.textContent = "";
    if (!c.why && !c.last) c.note.append(t("panel_loading"));
    if (c.why) {
      c.note.append(t("panel_failed", {why: why(c.why)}) + " ");
      const b = el("button", "btn", t("panel_retry"));
      b.type = "button";
      b.addEventListener("click", () => retry(c));
      c.note.append(b);
    }
    if (c.last && c.last.as_of) {
      c.note.append((c.why ? " " : "") + t(c.why || c.last.stale ? "panel_old" : "panel_as_of", {a: ago(c.last.as_of)}));
    }
    if (c.config) c.note.append(" " + t("panel_config_stale"));
    c.note.className = "panel-note" + (c.why ? " fail" : "");
  }

  /* ---------- reading ---------- */
  function call(path, opts) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), GIVE_UP_MS);
    return fetch(path, Object.assign({headers: {"X-CCX-Token": TOKEN}, cache: "no-store", credentials: "omit",
                                      signal: stop.signal}, opts || {}))
      .then(async r => { const body = await r.json().catch(() => null); return {status: r.status, body}; })
      .finally(() => clearTimeout(timer));
  }
  async function read(c) {
    if (c.busy) return;
    c.busy = true;
    clearTimeout(c.timer);
    let next = EVERY_MS;
    try {
      const got = await call("/api/panel/" + encodeURIComponent(c.name)), b = got.body;
      if (!b || typeof b !== "object" || b.panel !== c.name) c.why = "bad_shape";
      else {
        c.config = b.config_stale === true;
        const first = b.state === "loading" && !b.data;          // the first read is still going on
        c.why = b.ok || first ? "" : String(b.why_code || "read_error");
        if (b.data && typeof b.data === "object") { c.last = {data: b.data, as_of: b.as_of, stale: !!b.stale}; c.fresh = true; }
        else if (first) next = LOADING_MS;
      }
    } catch (e) { c.why = e && e.name === "AbortError" ? "timeout" : "network"; }
    c.fails = c.why ? c.fails + 1 : 0;
    if (c.fails) next = Math.min(MOST_MS, EVERY_MS * 2 ** (c.fails - 1));
    c.busy = false;
    draw(c);
    if (c.why === "draw") next = MOST_MS;
    c.due = Date.now() + next;
    plan(c);
  }
  /* only the home page shows panels, and a hidden page reads nothing */
  function home() {
    return !/^\/runs(?:\/|$)/.test(location.pathname)
      && /^(?:#\/?|#\/map(?:\/.*)?)?$/.test(location.hash.replace(/^#k=[A-Za-z0-9_-]+(?:&(.*))?$/, (_, r) => "#" + (r || "")));
  }
  function plan(c) {
    clearTimeout(c.timer);
    if (!c.impl || !TOKEN || document.hidden || !home()) return;
    c.timer = setTimeout(() => read(c), Math.max(0, c.due - Date.now()));
  }
  function look() {
    const area = document.getElementById("panels");
    if (area) area.hidden = !home() || !TOKEN;
    for (const c of cells.values()) plan(c);
  }
  function retry(c) {
    c.due = 0; c.fails = 0;
    if (c.impl) { c.fresh = true; read(c); return; }
    c.why = "";
    const s = el("script");
    s.src = "/panels/" + c.name + ".js"; s.dataset.panel = c.name;
    document.body.append(s);
    draw(c);
  }

  /* ---------- the panels ---------- */
  function cell(name) {
    if (cells.has(name)) return cells.get(name);
    const box = document.querySelector('#panels [data-panel="' + name + '"]');
    if (!box) return null;
    const c = {name, box, title: el("h2"), body: el("div", "panel-body"), note: el("p", "panel-note"), impl: null, last: null,
               why: "", fails: 0, due: 0, timer: 0, busy: false, fresh: false, lang: "", config: false};
    box.replaceChildren(c.title, c.body, c.note);
    cells.set(name, c);
    return c;
  }
  function register(name, impl) {
    const c = cell(name);
    if (!c || c.impl) return;
    try { if (impl.mount) impl.mount(c.box, help); } catch (e) { c.why = "draw"; draw(c); return; }
    c.impl = impl; c.why = "";
    draw(c); plan(c);
  }
  /* a panel file that is missing, or that ran without registering (a syntax error) */
  function script(ev) {
    const name = ev.target && ev.target.tagName === "SCRIPT" && ev.target.dataset.panel;
    const c = name && cell(name);
    if (c && !c.impl) { c.why = c.why || "script"; draw(c); }
  }
  document.addEventListener("error", script, true);
  document.addEventListener("load", script, true);

  /* ---------- "still open": the server closes itself when no page says so ---------- */
  function alive() {
    if (!TOKEN) return Promise.resolve();
    return call("/api/alive" + (document.hidden ? "?hidden=1" : ""), {method: "POST"})
      .then(r => { failing = r.status < 300 ? 0 : failing + 1; }, () => { failing++; });
  }
  function beat() { alive().then(() => setTimeout(beat, failing > 6 ? 60000 : BEAT_MS)); }

  function token() {
    const m = location.hash.match(/^#k=([A-Za-z0-9_-]+)(?:&|$)/);
    if (m) return m[1];
    try { return sessionStorage.getItem("ccx-token") || ""; } catch (e) { return ""; }
  }
  function language() {
    let saved = null;
    try { saved = localStorage.getItem("ccx-lang"); } catch (e) { /* private window */ }
    return saved === "zh" || saved === "en" ? saved
      : (navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en";
  }
  window.CCX = {panels: {register}};
  TOKEN = token(); LANG = language();
  for (const box of document.querySelectorAll("#panels [data-panel]")) draw(cell(box.dataset.panel));
  look();
  beat();
  addEventListener("hashchange", look);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) alive(); look(); });
  /* the page's own script sets the language it settled on, also when the person changes it */
  new MutationObserver(() => {
    LANG = document.documentElement.lang.toLowerCase().startsWith("zh") ? "zh" : "en";
    for (const c of cells.values()) draw(c);
  }).observe(document.documentElement, {attributes: true, attributeFilter: ["lang"]});
  fetch("/strings.json", {cache: "no-store"}).then(r => r.json()).then(s => {
    STR = s || {};
    for (const c of cells.values()) { c.lang = ""; draw(c); }
  }).catch(() => { /* the few words above, keys for the rest */ });
})();
