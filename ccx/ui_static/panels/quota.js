/* The quota panel (#1423): one row for each vendor's window, then what could not be read. */
(function () {
  "use strict";
  const states = ["ok", "empty", "partial", "unreadable"];
  const vendor = id => ["codex", "claude", "gemini"].includes(id);
  function valid(data, state, stale) {
    if (!data || !Array.isArray(data.rows) || !data.rows.length || !data.sources ||
        typeof data.sources !== "object" || Array.isArray(data.sources) || Object.keys(data).length !== 2) return false;
    const {rows, sources} = data;
    if (!Object.entries(sources).every(([id, s]) => vendor(id) && states.includes(s))) return false;
    if (!rows.every(r => r && Object.keys(r).length === 7 && vendor(r.vendor) && Object.hasOwn(sources, r.vendor) &&
        (r.window === null || typeof r.window === "string" && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(r.window)) &&
        (r.minutes === null || Number.isFinite(r.minutes) && r.minutes > 0) &&
        (r.used === null || Number.isFinite(r.used) && r.used >= 0) &&
        [r.read_at, r.resets_at].every(v => v === null || Number.isFinite(v)) &&
        Number.isSafeInteger(r.skipped) && r.skipped >= 0)) return false;
    const current = rows.some(r => r.used !== null);
    if (state === "read_error") return stale || !current;
    return (state === "ok") === current &&
      rows.every(r => r.used === null || ["ok", "partial"].includes(sources[r.vendor]));
  }
  function warnings(data, {t, name}) {
    return Object.entries(data.sources).filter(([, state]) => ["partial", "unreadable"].includes(state))
      .map(([id, state]) => t("panel_quota_" + state, {v: name(id)}));
  }
  function render(body, data, {t, when, ago, name}) {
    function el(tag, cls, text) {
      const x = document.createElement(tag);
      if (cls) x.className = cls;
      if (text !== undefined) x.textContent = text;
      return x;
    }
    const WINDOWS = {five_hour: "w_5h", seven_day: "w_7d"};
    const said = new Set();
    for (const r of data.rows) {
      const box = el("div", "quota-window"), row = el("div", "qrow"), bar = el("div", "qbar"), fill = el("i");
      const known = typeof r.used === "number", used = known ? Math.round(r.used * 100) : 0;
      const win = r.minutes === 300 ? t("w_5h") : r.minutes === 10080 ? t("w_7d")
        : Object.hasOwn(WINDOWS, r.window) ? t(WINDOWS[r.window]) : r.minutes ? t("w_min", {n: Math.round(r.minutes / 60)}) : r.window || "";
      row.append(el("span", "", name(r.vendor) + (win ? " · " + win : "")),
                 el("span", "", known ? used + "%" : t("panel_quota_unknown")));
      fill.style.width = Math.min(100, Math.max(0, used)) + "%";
      bar.append(fill);
      box.append(row);
      if (known) box.append(bar);
      const note = [];
      if (r.read_at) note.push(t("panel_quota_read", {a: ago(r.read_at)}));
      if (r.resets_at) note.push(t(r.resets_at * 1000 < Date.now() ? "q_reset" : "q_resets", {at: when(r.resets_at)}));
      if (r.skipped > 0 && !said.has(r.vendor)) { note.push(t("panel_quota_skipped", {n: r.skipped})); said.add(r.vendor); }
      if (note.length) box.append(el("div", "qnote", note.join(" · ")));
      body.append(box);
    }
    for (const [vendor, state] of Object.entries(data.sources || {})) {
      if (["partial", "empty", "unreadable"].includes(state)) {
        body.append(el("div", "qnote" + (state === "empty" ? "" : " fail"), t("panel_quota_" + state, {v: name(vendor)})));
      }
    }
    if (!body.childNodes.length) body.append(el("div", "qnote", t("q_none")));
  }
  function retained(last, current) { return {...last, sources:current.sources}; }
  const panel = {schema: 1, valid, render, warnings, retained};
  if (window.CCX) window.CCX.panels.register("quota", panel);
  else (window.ccxPendingPanels ||= []).push(["quota", panel]);
})();
