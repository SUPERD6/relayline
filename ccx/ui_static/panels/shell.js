/* The panel area of `ccx ui` (#1423). It starts, reads and sends the page's heartbeat by itself, so a slow or broken
   /api/data leaves it alone. Each panel is a file /panels/<name>.js that calls
   CCX.panels.register("<name>", {schema, valid, render}); one that is missing or fails takes only its own cell with it.
   render(body, data, help) draws into an empty element; help = {t, when, name}. */
(function () {
  "use strict";
  if (window.CCX?.panels) return;       // a delayed script may finish after a retry
  const BEAT_MS = 10000, EVERY_MS = 30000, LOADING_MS = 2000, GIVE_UP_MS = 10000, MOST_MS = 300000, SCRIPT_MS = 5000;
  /* only what must be said when strings.json itself cannot be read */
  const FEW = {
    zh: {panel_failed: "这一块暂时读不到：{why}", panel_retry: "重试", panel_loading: "读取中…",
         panel_why_script: "页面脚本没加载成功", panel_why_network: "连不上 ccx"},
    en: {panel_failed: "This panel cannot be read right now: {why}", panel_retry: "Retry", panel_loading: "reading…",
         panel_why_script: "its page script did not load", panel_why_network: "ccx does not answer"}};
  const KNOWN = {claude: "Claude", codex: "Codex", deepseek: "DeepSeek", dsh: "DeepSeek (dsh)", gemini: "Gemini"};
  const cells = new Map();
  let requestFromPage = null;
  function connected() { return !!TOKEN || !!requestFromPage; }
  let STR = {}, TOKEN = "", LANG = "en", failing = 0;
  let worded = false;                   // strings.json has come, or has kept us waiting long enough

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
  const reasons = ["timeout", "read_error", "bad_shape", "config"];
  function put(x, text) { if (x.textContent !== text) x.textContent = text; }      // the same words are not read out again
  /* c.next is what just came, c.last what is on the screen: an answer that cannot be drawn never takes its place */
  function draw(c) {
    const minute = Math.floor(Date.now() / 60000);              // a panel may say "2 min ago" too: once a minute again
    const want = c.next || (c.lang !== LANG || c.minute !== minute ? c.last : null);
    put(c.title, worded ? t("panel_" + c.name) : "");
    if (want && c.impl && worded) {             // a reading can come before its words: it waits for them (#2245)
      const body = el("div", "panel-body");
      try {
        c.impl.render(body, want.data, help);
        c.body.replaceWith(body); c.body = body;
        c.last = want; c.lang = LANG; c.minute = minute;
      } catch (e) { c.why = "draw"; }
      c.next = null;
    }
    const why = worded || FEW.en["panel_why_" + c.why] ? c.why : "";
    const age = !c.last ? (why ? "" : t("panel_loading")) : c.last.as_of === null ? ""
      : t(why || c.last.stale ? "panel_old" : "panel_as_of", {a: ago(c.last.as_of)});
    put(c.said, why ? t("panel_failed", {why: t("panel_why_" + why)}) : "");
    const warnings = c.last && c.impl.warnings ? c.impl.warnings(c.last.data, help) : [];
    if (c.config) warnings.push(t("panel_config_stale"));
    put(c.warnings, warnings.join(" "));
    put(c.button, t("panel_retry"));
    put(c.age, age + (c.config ? " " + t("panel_config_stale") : ""));
    if (!why && document.activeElement === c.button) c.title.focus();     // the button goes; the place stays
    c.button.hidden = !why;
    c.note.className = "panel-note" + (why ? " fail" : "");
  }

  /* ---------- reading ---------- */
  function call(path, opts) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), GIVE_UP_MS);
    const pending = requestFromPage ? requestFromPage(path, stop.signal)
      : fetch(path, {headers: {"X-CCX-Token": TOKEN}, cache: "no-store", credentials: "omit", redirect: "error",
                     signal: stop.signal, ...opts});
    return pending
      .then(async r => { const body = await r.json().catch(() => null); return {status: r.status, body}; })
      .finally(() => clearTimeout(timer));
  }
  function accept(c, b) {
    if (!b || b.panel !== c.name || b.schema !== c.impl.schema || typeof b.ok !== "boolean" ||
        (b.config_stale !== undefined && typeof b.config_stale !== "boolean")) return "bad_shape";
    if (!b.ok && b.state === "loading" && b.data === null && b.as_of === null && b.why_code === "timeout") {
      return !c.last && Date.now() < c.deadline ? "loading" : "timeout";
    }
    if (b.ok ? !["ok", "unknown"].includes(b.state) : b.state !== "read_error") return "bad_shape";
    const reason = b.ok ? "" : reasons.includes(b.why_code) ? b.why_code : "read_error";
    if (!b.ok && b.data == null) return reason;
    if (!c.impl.valid(b.data, b.state, b.stale) || typeof b.stale !== "boolean") return "bad_shape";
    if (!b.ok && !b.stale) {
      // A first unreadable source may still explain which files are unavailable, but has no usable value.
      if (c.last?.as_of == null && b.as_of === null) c.next = b;
      c.config = b.config_stale === true;
      return reason;
    }
    if (!Number.isFinite(b.as_of) || b.as_of <= 0 ||
        (c.last && c.last.as_of !== null && b.as_of < c.last.as_of)) return "bad_shape";
    if (c.last?.as_of != null && (!b.ok || b.stale)) {
      // Reused rows cannot replace what is on screen. Source health can change while the snapshot stays put.
      if (b.as_of === c.last.as_of && c.impl.retained) {
        c.next = {...c.last, stale:true, data:c.impl.retained(c.last.data, b.data)};
      }
    } else c.next = b;
    c.config = b.config_stale === true;
    return reason;
  }
  async function read(c) {
    if (c.busy) return;
    c.busy = true;
    clearTimeout(c.timer);
    if (!c.deadline) c.deadline = Date.now() + GIVE_UP_MS;
    let next = EVERY_MS;
    try {
      const got = await call("/api/panel/" + encodeURIComponent(c.name));
      c.why = got.status === 200 ? accept(c, got.body) : "network";
      if (c.why === "loading") { c.why = ""; next = LOADING_MS; }
    } catch (e) { c.why = e && e.name === "AbortError" ? "timeout" : "network"; }
    c.busy = false;
    draw(c);
    c.fails = c.why ? c.fails + 1 : 0;
    if (c.fails) next = Math.min(MOST_MS, EVERY_MS * 2 ** (c.fails - 1));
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
    if (!c.impl || !connected() || document.hidden || !home()) return;
    c.timer = setTimeout(() => read(c), Math.max(0, c.due - Date.now()));
  }
  function look() {
    const area = document.getElementById("panels");
    if (area) area.hidden = !home() || !connected();
    for (const c of cells.values()) plan(c);
  }
  function retry(c) {
    c.due = 0; c.fails = 0; c.deadline = 0;
    if (c.impl) { read(c); return; }
    c.why = "";
    const s = el("script");
    s.src = "/panels/" + c.name + ".js"; s.dataset.panel = c.name;
    watchScript(c, s);
    document.body.append(s);
    draw(c);
  }

  /* ---------- the panels ---------- */
  function watchScript(c, script) {
    clearTimeout(c.watchdog);
    c.script = script;
    c.watchdog = setTimeout(() => {
      if (c.impl) return;
      c.script?.remove();
      c.why = "script"; draw(c);
    }, SCRIPT_MS);
  }
  function cell(name) {
    if (cells.has(name)) return cells.get(name);
    const box = document.querySelector('#panels [data-panel="' + name + '"]');
    if (!box) return null;
    const c = {name, box, title: el("h2"), body: el("div", "panel-body"), note: el("p", "panel-note"),
               said: el("span"), warnings: el("span", "sr-only"), button: el("button", "btn"), age: el("span"),
               impl: null, last: null, next: null,
               why: "", fails: 0, due: 0, timer: 0, busy: false, lang: "", minute: 0, config: false};
    c.title.id = "panel-" + name; c.title.tabIndex = -1;
    box.setAttribute("role", "region"); box.setAttribute("aria-labelledby", c.title.id);
    c.said.setAttribute("role", "status");                       // a failure is read out, the passing minutes are not
    c.warnings.setAttribute("role", "status");
    c.button.type = "button"; c.button.hidden = true;
    c.button.addEventListener("click", () => retry(c));
    c.note.append(c.said, c.button, c.age, c.warnings);
    box.replaceChildren(c.title, c.body, c.note);
    cells.set(name, c);
    watchScript(c, document.querySelector('script[data-panel="' + name + '"]'));
    return c;
  }
  function register(name, impl) {
    const c = cell(name);
    if (!c || c.impl) return;
    clearTimeout(c.watchdog);
    try { if (impl.mount) impl.mount(c.box, help); } catch (e) { c.why = "draw"; draw(c); return; }
    c.impl = impl; c.why = "";
    draw(c); plan(c);
  }
  /* a panel file that is missing, or that ran without registering (a syntax error) */
  function script(ev) {
    const name = ev.target && ev.target.tagName === "SCRIPT" && ev.target.dataset.panel;
    const c = name && cell(name);
    if (c && !c.impl && (!c.script || c.script === ev.target)) {
      clearTimeout(c.watchdog);
      ev.target.remove();
      c.why = c.why || "script"; draw(c);
    }
  }
  document.addEventListener("error", script, true);
  document.addEventListener("load", script, true);

  /* ---------- "still open": the server closes itself when no page says so ---------- */
  function alive() {
    if (!connected()) return Promise.resolve();
    return call("/api/alive" + (document.hidden ? "?hidden=1" : ""), {method: "POST"})
      .then(r => { failing = r.status < 300 ? 0 : failing + 1; }, () => { failing++; });
  }
  function beat() {
    alive().then(() => setTimeout(beat, failing > 6 ? 60000 : BEAT_MS));
    for (const c of cells.values()) draw(c);                    // the age shown goes on between two reads
  }

  function token() {
    const m = location.hash.match(/^#k=([A-Za-z0-9_-]+)(?:&|$)/);
    if (m) return m[1];
    // The page consumed the fresh URL but could not replace an older stored session. Wait for connect().
    if (document.currentScript?.dataset.panelShell === "page") return "";
    try { return sessionStorage.getItem("ccx-token") || ""; } catch (e) { return ""; }
  }
  function language() {
    let saved = null;
    try { saved = localStorage.getItem("ccx-lang"); } catch (e) { /* private window */ }
    return saved === "zh" || saved === "en" ? saved
      : (navigator.language || "en").toLowerCase().startsWith("zh") ? "zh" : "en";
  }
  function connect(request) {
    if (connected()) return;           // the shell already owns the heartbeat
    requestFromPage = request;
    look();
    beat();
  }
  window.CCX = {panels: {register, connect, get ready() { return connected(); }}};
  TOKEN = token();
  LANG = document.documentElement.lang ? (document.documentElement.lang.startsWith("zh") ? "zh" : "en") : language();
  document.documentElement.lang = LANG === "zh" ? "zh-CN" : "en";
  for (const box of document.querySelectorAll("#panels [data-panel]")) draw(cell(box.dataset.panel));
  for (const [name, impl] of window.ccxPendingPanels || []) register(name, impl);
  delete window.ccxPendingPanels;
  look();
  if (connected()) beat();
  addEventListener("hashchange", look);
  addEventListener("focus", alive);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) alive(); look(); });
  /* the page's own script sets the language it settled on, also when the person changes it */
  new MutationObserver(() => {
    LANG = document.documentElement.lang.toLowerCase().startsWith("zh") ? "zh" : "en";
    for (const c of cells.values()) draw(c);
  }).observe(document.documentElement, {attributes: true, attributeFilter: ["lang"]});
  function wordsAreIn() {
    worded = true;
    for (const c of cells.values()) { c.lang = ""; draw(c); }
  }
  setTimeout(() => { if (!worded) wordsAreIn(); }, GIVE_UP_MS);     // a reading does not wait for them for ever
  fetch("/strings.json", {cache: "no-store"}).then(r => r.json()).then(s => { STR = s || {}; })
    .catch(() => { /* the few words above, keys for the rest */ }).then(wordsAreIn);
})();
