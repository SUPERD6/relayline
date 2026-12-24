/* The chat page of `ccx ui --chat` (docs/chat-page.md). It shows what the shared interface answers and sends back clicks; which
   AI does what is never decided here. Everything written by a person or an AI is put in as text, never as HTML. */
"use strict";
(async () => {
  const $ = id => document.getElementById(id), root = document.documentElement;
  const KEEP = "ccx-chat-key";
  const store = (box, key, value) => { try { return value === undefined ? box.getItem(key) : box.setItem(key, value); } catch { return null; } };
  const key = new URLSearchParams(location.hash.slice(1)).get("k") || store(sessionStorage, KEEP) || "";
  store(sessionStorage, KEEP, key);
  if (location.hash) history.replaceState(null, "", location.pathname);

  const words = await (await fetch("/chat-strings.json")).json();
  let lang = store(localStorage, "ccx-chat-lang") || (navigator.language.startsWith("zh") ? "zh" : "en");
  const t = (k, p = {}) => (words[lang][k] ?? words.en[k] ?? k).replace(/\{(\w+)\}/g, (_, n) => p[n] ?? "");
  const has = k => k in words.en;
  /* A word of the interface in the reader's language. One this page does not know yet is "cannot tell", never something good. */
  const word = (kind, w) => { const k = kind + String(w ?? "").replaceAll(" ", "_"); return t(w && has(k) ? k : "unsure"); };
  const zh = () => lang === "zh";
  const usd = n => (n < 0.095 ? n.toFixed(3) : n.toFixed(2)).replace(/(\.\d\d)0$/, "$1");

  /* h("p.small", {onclick}, "text", node): strings become text nodes. */
  function h(tag, props, ...kids) {
    if (props == null || typeof props !== "object" || props instanceof Node || Array.isArray(props)) { kids.unshift(props); props = {}; }
    const [el, ...cls] = tag.split("."), n = document.createElement(el);
    if (cls.length) n.className = cls.join(" ");
    if (el === "button") n.type = "button";
    for (const [k, v] of Object.entries(props)) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else if (k === "class") n.classList.add(...v.split(" ").filter(Boolean)); else n.setAttribute(k, v === true ? "" : v);
    }
    n.append(...kids.flat(3).filter(k => k != null && k !== false && k !== ""));
    return n;
  }
  /* Redraw a part only when what it shows has changed, and give the focus back to the same control. */
  const drawn = {};
  function put(id, sign, make) {
    const s = JSON.stringify([lang, sign]);
    if (drawn[id] === s) return;
    drawn[id] = s;
    const box = $(id), on = box.contains(document.activeElement) ? document.activeElement.dataset.f : null;
    box.replaceChildren(...[make()].flat(3).filter(Boolean));
    if (on) ([...box.querySelectorAll("[data-f]")].find(n => n.dataset.f === on) || (id.startsWith("job") && !$("job").hidden ? $("job") : null))?.focus({preventScroll: true});
  }

  /* ---- asking the server */
  const fail = (code, say) => Object.assign(new Error(code), {code, say});
  let at = 0, got = 0;                                       // the server's clock when it last answered, and ours
  const clock = () => at + (performance.now() - got) / 1000;
  async function call(name, body = {}) {
    let r;
    try {
      r = await fetch("/api/v1/" + name, {method: "POST", headers: {"X-CCX-Token": key, "Content-Type": "application/json"}, body: JSON.stringify({lang, ...body})});
    } catch { throw fail("net"); }
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw fail(r.status === 403 ? "ended" : "server");
    if (out.at) { at = out.at; got = performance.now(); }
    if (!out.ok) throw fail(out.error?.code || "server", [out.error?.say, out.error?.next].filter(Boolean).join(" "));
    return Object.assign(out.data, {made_up: !!out.made_up});
  }
  /* A call that changes something carries an id of its own. When no answer came, the same click again is the same wish, so it
     keeps its id and is not done twice. */
  const unanswered = {};
  async function write(name, body) {
    const sign = name + JSON.stringify(body);
    const id = unanswered[sign] ??= [...crypto.getRandomValues(new Uint8Array(12))].map(b => b.toString(16).padStart(2, "0")).join("");
    try { const out = await call(name, {...body, request_id: id}); delete unanswered[sign]; return out; }
    catch (e) { if (!["net", "server", "unsure"].includes(e.code)) delete unanswered[sign]; throw e; }
  }
  let toastId;
  function toast(text) { $("toast").textContent = text; $("toast").hidden = false; clearTimeout(toastId); toastId = setTimeout(() => { $("toast").hidden = true; }, 3000 + 60 * text.length); }
  const why = e => { const k = "e_" + e.code.replaceAll(" ", "_"); return e.say && !["bad request", "changed", "secret"].includes(e.code) ? e.say : t(has(k) ? k : "e_server"); };
  const oops = e => toast(why(e));

  let data = null, busy = false;
  const TEXT_MAX = 8000, open = {quota: false, pick: false, talk: false};
  let answer = null, sent = null, pick = {}, own = false, seq = 0, cleared = null, limit = 30;     // what came back, what was sent for it, what was clicked before it, whether the project was picked by hand
  let jobId = null, job = null, asked = 0, form = null, confirm = null;
  const drafts = {};

  const name = a => data?.agents.find(x => x.agent === a)?.name || (a ? a[0].toUpperCase() + a.slice(1) : t("unsure"));
  const here = () => data.agents.filter(a => a.installed);
  const place = id => data.projects.find(p => p.id === id)?.name || "";
  const colon = () => zh() ? "：" : ": ";

  /* ---- who is doing what */
  const when = ts => new Date(ts * 1000).toLocaleString(zh() ? "zh-CN" : "en-US", {weekday: Math.abs(ts - clock()) > 72000 ? "short" : undefined, hour: "2-digit", minute: "2-digit"});
  function agents() {
    const s = data.spend;
    return [h("ul", here().map(a => {
      const known = (a.quota || []).filter(q => q.left_pct != null && !q.old), all = known.filter(q => !q.models), left = all.length ? Math.round(Math.min(...all.map(q => q.left_pct))) : null;
      const cls = left === 0 ? "out" : left <= 20 && left != null ? "low" : "", bar = h("i");
      bar.style.width = (left || 0) + "%";
      return h("li", h("div.name", h("span", name(a.agent)), h("span", {class: cls}, left == null ? t("left_unsure") : left ? t("left", {n: left}) : t("out"))), h("div.meter", {class: cls, "aria-hidden": "true"}, bar),
        a.doing?.length ? a.doing.map(b => h("p", t(b.part === "reviews" ? "reviewing_x" : "doing_x", {t: b.title}))) : h("p", a.usable === "yes" ? t("idle") : [a.why, a.fix].filter(Boolean).join(" ") || t(left === 0 ? "wait_reset" : "not_usable")), a.usable !== "yes" && a.back_at && h("p", t("back_at", {at: when(a.back_at)})), a.handed_to && h("p", t("handed", {who: name(a.handed_to.to.agent)})),
        open.quota && h("dl", known.map(q => [h("dt", t(has("win_" + q.minutes) ? "win_" + q.minutes : "win_other", {n: q.minutes}), q.models && ` (${q.models})`), h("dd", t("win_line", {n: Math.round(q.left_pct), at: q.resets_at ? when(q.resets_at) : t("unsure")}))])));
    })), h("div.under", h("span.small", s?.spent?.usd == null ? t("today_unsure") : t(s.cap ? "today_cap" : "today", {n: usd(s.spent.usd), cap: s.cap}), s?.spent?.unpriced > 0 && " " + t("unpriced", {n: s.spent.unpriced})),
      h("button.quiet.more.small", {"data-f": "quota", "aria-expanded": String(open.quota), onclick: () => { open.quota = !open.quota; draw(); }}, t(open.quota ? "less_quota" : "more_quota")))];
  }

  /* ---- the box, and who does it */
  const wish = () => (answer?.plan ? answer.wish : answer ? sent?.wish : pick) || {};
  /* A plan is there: its whole wish goes back with one thing changed. A question is there: only the click is added, so the
     question stays until it is answered. Nothing is there yet: kept for the first plan. */
  function choose(change) {
    const w = {...wish(), ...change};
    for (const k of Object.keys(w)) if (w[k] === undefined) delete w[k];
    pick = answer ? pick : w;
    if (answer) replan(w); else draw();
  }
  const left = (w, a) => { const rest = (w.not_these || []).filter(x => x !== a); return rest.length ? rest : undefined; };
  function picker() {
    const w = wish(), to = w.to?.agent, all = here().map(a => a.agent);
    const chip = (f, on, label, change) => h("button", {"data-f": f, "aria-pressed": String(on), onclick: () => choose(change)}, label);
    const part = (k, title, chips) => h("div", {id: "pick-" + k, role: "group", "aria-label": title}, h("h3", title), h("div.chips", chips));
    return [part("to", t("p_who"), [chip("to-", !to, t("auto"), {to: undefined}), all.map(a => chip("to-" + a, to === a, name(a), {to: {agent: a}, not_these: left(w, a)}))]),
      to && part("model", t("p_model"), [chip("model-", !w.to.model, t("auto"), {to: {agent: to}}), (data.agents.find(a => a.agent === to)?.models || []).map(m => chip("model-" + m, w.to.model === m, m, {to: {agent: to, model: m}}))]),
      part("reviewer", t("p_review"), [chip("rev-", !w.reviewer && !w.no_review, t("auto"), {reviewer: undefined, no_review: undefined}),
        all.filter(a => a !== to).map(a => chip("rev-" + a, w.reviewer?.agent === a, name(a), {reviewer: {agent: a}, no_review: undefined})), chip("rev-none", !!w.no_review, t("no_review"), {reviewer: undefined, no_review: true})]),
      part("split", t("p_how"), [chip("split-", w.split == null, t("auto"), {split: undefined, insist: undefined, with: undefined}), chip("split-no", w.split === false, t("split_no"), {split: false, insist: undefined, with: undefined}),
        chip("split-yes", w.split === true, t("split_yes"), {split: true, insist: true})])];
  }
  function openPick(on, part = "to") { open.pick = on; draw(); if (on) $("pick-" + part)?.querySelector("[aria-pressed=true]")?.focus(); }

  /* The project in the box counts only when it was picked by hand, or was in the last answer; else the text may name another. */
  const body = more => ({text: $("say").value, [own ? "project" : "open"]: $("project").value || undefined, ...(Object.keys(pick).length && {wish: pick}), ...more});
  const replan = (w, more) => plan({wish: w, ...(answer?.project && !own && {project: answer.project, open: undefined}), ...more});
  const flag = text => cleared === text && {not_secret: true};
  /* Only the answer to the last question counts: one that comes late, or for a text that was changed meanwhile, is dropped. */
  async function plan(more) {
    const mine = ++seq, now = body(more);
    if (!now.text.trim() || now.text.length > TEXT_MAX) { busy = false; draw(); toast(t(now.text.trim() ? "e_too_long" : "e_empty")); return $("say").focus(); }
    sent = now; busy = true; draw();
    try {
      const out = await call("plan", {...now, ...flag(now.text)});
      if (mine !== seq) return;
      answer = out;
      if (out.project) $("project").value = out.project;
    } catch (e) {
      if (mine !== seq) return;
      if (e.code === "secret") answer = {secret: true}; else oops(e);
    }
    busy = false; draw();
  }
  function reset() { seq++; answer = sent = null; pick = {}; own = busy = open.pick = false; }
  async function start(first) {
    const mine = seq;
    let p = answer;
    busy = true; draw();
    try {
      if (first && !p.wish.tell_first) {
        const same = x => JSON.stringify([x.plan?.by, x.plan?.reviewer, x.project, x.plan?.pieces.length, x.plan?.mode]);
        const next = await call("plan", {text: sent.text, project: p.project, wish: {...p.wish, tell_first: true}, ...flag(sent.text)});
        if (mine !== seq) return;
        answer = next;
        if (same(next) !== same(p)) { busy = false; return draw(); }        // not what was shown: show it first
        p = next;
      }
      const {done} = await write("start", {plan: p.plan.id});
      if (mine === seq) { reset(); $("say").value = ""; }
      await took(done);
    } catch (e) {
      if (mine !== seq) return;
      busy = false;
      if (e.code === "changed") { toast(t("e_replan")); return replan(p.wish); }
      oops(e);
      draw();
    }
  }
  function pieces(list) {
    return h("div.scroll", h("table", h("thead", h("tr", ["h_piece", "h_who", "h_not", "h_done"].map(k => h("th", {scope: "col"}, t(k))))),
      h("tbody", list.map(x => h("tr", h("td", x.title), h("td", name(x.by?.agent)), h("td", (x.must_not_touch || []).join(", ")), h("td", x.done_when))))));
  }
  function planCard({plan: p, wish: w}) {
    const who = (x, label, part) => h("button.link", {"data-f": label, "aria-label": t(label, {who: name(x.agent)}), onclick: () => openPick(true, part)}, name(x.agent) + (x.model && part === "to" ? " " + x.model : ""));
    const sp = zh() ? "" : " ", reads = p.mode === "read", rev = p.reviewer ? t("rev_line", {who: "\u0000", why: word("rev_", p.why_review)}).split("\u0000") : null;
    const top = p.strongest?.usd, cost = p.cost?.usd;
    return h("section.card", h("p.line", p.by ? who(p.by, "change_who", "to") : t("unsure"), " ", t(reads ? "looks" : "does"), zh() ? `（${word("why_", p.why)}）` : ` (${word("why_", p.why)})`, zh() ? "，" : ". ",
        p.pieces.length ? t("several", {n: p.pieces.length}) : t("one"), sp, rev ? [rev[0], who(p.reviewer, "change_rev", "reviewer"), rev[1]] : reads ? "" : word("rev_none_", p.why_review), sp,
        t(reads ? "touch_read" : p.notes.includes("copy first") ? "touch_copy" : p.can_undo === "yes" ? "touch_undo" : p.can_undo === "no" ? "touch_no_undo" : "touch_unsure", {p: p.project.name})),
      h("p.small", cost == null ? t("cost_unsure") : t("cost", {n: usd(cost)}) + (top > cost ? t("cost_top", {n: usd(top)}) : t("cost_end"))),
      p.notes.filter(n => !["copy first", "no undo", "cost unknown"].includes(n)).map(n => h("p.note", has("n_" + n.replaceAll(" ", "_")) ? word("n_", n) : n, " ", n === "not worth splitting" && h("button.link", {"data-f": "anyway", onclick: () => choose({split: true, insist: true})}, t("split_anyway")))),
      p.pieces.length > 0 && pieces(p.pieces),
      h("div.acts", h("button.primary", {"data-f": "start", "data-busy": "", onclick: () => busy || start(false)}, t(w.tell_first ? "tell_first" : "start")),
        !w.tell_first && !reads && h("button", {"data-f": "first", "data-busy": "", onclick: () => busy || start(true)}, t("tell_first")),
        h("button.quiet", {"data-f": "never", onclick: () => { reset(); draw(); $("say").focus(); }}, t("never"))));
  }
  const option = (o, i, click) => h("div", h("button", {class: o.recommended ? "primary" : "", "data-f": "o" + i, "data-busy": "", onclick: () => busy || click(o)}, o.say + (o.recommended ? (zh() ? `（${t("suggested")}）` : ` (${t("suggested")})`) : "")),
    o.means && o.means !== o.say && h("small", o.means));
  function askCard(q) {
    const take = o => replan(answer.wish, {picked: o.key});
    return h("section.card.ask", h("p.line", q.ask), h("div.acts", q.options.map((o, i) => option(o, i, take))));
  }
  const secretCard = () => h("section.card.ask", h("p.line", t("e_secret")), h("div.acts", h("button", {"data-f": "takeout", onclick: () => { answer = null; draw(); $("say").focus(); }}, t("take_out")),
    h("button.quiet", {"data-f": "notsecret", "data-busy": "", onclick: () => { if (busy) return; cleared = $("say").value; plan({wish: sent?.wish}); }}, t("not_secret"))));

  /* ---- what still needs a yes: `say` as it is; whether it is really the person is checked by the computer, never here */
  function confirmCard(c) {
    const end = !["yours", "asked"].includes(c.state);
    return h("section.card.ask", h("p.line", c.say), c.state !== "yours" && h("p", {role: "status"}, word("c_", c.state)),
      h("div.acts", c.state === "yours" && h("button.primary", {"data-f": "yes", onclick: () => agree(c)}, t(c.kind === "tap" ? "c_tap" : "c_person")),
        h("button.quiet", {"data-f": "no", onclick: () => { confirm = null; draw(); }}, t(end ? "close" : "cancel"))));
  }
  async function agree(c) {
    while (confirm?.token === c.token) {
      let done;
      try { ({done} = await call("confirm", {token: c.token})); }
      catch (e) { if (e.code === "net") { await new Promise(r => setTimeout(r, 2000)); continue; } confirm = null; oops(e); return draw(); }
      if (confirm?.token !== c.token) return;
      if (!done.confirm) { confirm = null; return took(done); }
      confirm = {...done.confirm, job: confirm.job}; draw();
      if (confirm.state !== "asked") return;
      await new Promise(r => setTimeout(r, 1200));
    }
  }
  /* What a click came to. With `confirm` it is not done yet. */
  async function took(done, stay) {
    if (done.confirm) confirm = {...done.confirm, job: done.job?.id};
    else if (done.say) toast(done.say);
    await load();
    if (done.job && !stay && jobId !== done.job.id) await show(done.job.id); else draw();
  }

  /* ---- the list */
  function ago(ts) {
    const m = Math.floor((clock() - ts) / 60);
    return m < 1 ? t("now") : m < 60 ? t("ago_m", {n: m}) : m < 1440 ? t("ago_h", {n: Math.floor(m / 60)}) : t("ago_d", {n: Math.floor(m / 1440)});
  }
  const SURE = ["checked", "read only"], LANES = [["needs you", "needs"], ["doing", "doing"], ["reviewing", "reviewing"], ["ended", "done"]];
  const ODD = ["partial", "blocked", "failed", "check failed", "review found problems", "interrupted", "not started", "unreadable"];        // it ended, and not with a result to accept as it is
  const lane = j => LANES.find(l => l[0] === j.lane)?.[1] || "done";
  const dot = j => h("span.dot", {class: j.state === "stopped" ? "stopped" : lane(j) === "done" && (ODD.includes(j.state) || !SURE.includes(j.proof)) ? "unsure" : lane(j), "aria-hidden": "true"});
  const moved = j => j.moved && t("moved", {a: name(j.moved.from.agent), b: name(j.moved.to.agent)}) + (j.moved.why ? (zh() ? `（${j.moved.why}）` : ` (${j.moved.why})`) : "");
  const closed = j => j.undone ? t("undone") : word("taken_", j.taken);
  function row(j) {
    const g = lane(j), need = data.needs.find(n => n.id === j.need);
    const sub = g === "needs" ? need?.ask : g === "doing" ? (j.stopping ? t("stopping") : j.step) : g === "reviewing" && j.state === "running" ? [j.reviewer && t("rev_by", {who: name(j.reviewer.agent)}), j.step].filter(Boolean).join(colon())
      : [j.state === "stopped" ? h("span.tag", t("stopped")) : j.undone || j.taken ? h("span", closed(j)) : ODD.includes(j.state) ? h("span.tag.warm", word("state_", j.state)) : h("span.tag", {class: j.proof === "checked" ? "good" : j.proof === "read only" ? "" : j.proof === "failed" ? "bad" : "warm"}, word("proof_", j.proof)), j.moved && h("span", moved(j))];
    return h("li", h("button.item", {class: j.taken || j.undone ? "closed" : "", "data-f": j.id, "aria-current": String(j.id === jobId), onclick: () => show(j.id)}, dot(j), h("b", j.title),
      h("span.side", [j.by && name(j.by.agent), place(j.project), j.changed_at && ago(j.changed_at)].filter(Boolean).join(" · ")), h("span.sub", sub)));
  }
  const loose = n => h("li.card.ask", h("p.line", n.ask), n.why && h("p.small", n.why), n.yourself && h("p.small", n.yourself), n.pieces?.length > 0 && pieces(n.pieces), h("div.opts", (n.options || []).map((o, i) => option(o, n.id + i, () => act("answer", {need: n.id, option: o.key})))));
  function list() {
    const running = data.jobs.filter(j => j.state === "running"), places = [...new Set(running.map(j => j.project))], alone = data.needs.filter(n => !data.jobs.some(j => j.need === n.id));
    if (!data.jobs.length && !alone.length) return h("p.small", t("none_yet"));
    return [LANES.map(([l, g]) => {
      const rows = data.jobs.filter(j => lane(j) === g), own = g === "needs" ? alone : [];
      const first = rows.length && g === (running.some(j => lane(j) === "doing") ? "doing" : "reviewing") && running.length;
      return rows.length + own.length > 0 && h("section", {class: g}, h("div.grouphead", h("h2", t("g_" + g)), h("span.count", String((data.counts?.[l.replace(" ", "_")] ?? rows.length) + own.length)),
        first && places.length > 1 && places.map(p => h("button.quiet", {"data-f": "stop" + p, onclick: () => stopMany({project: p})}, t("stop_project", {p: place(p)}))),
        first && h("button.quiet", {"data-f": "stopall", onclick: () => stopMany({all: true})}, t("stop_all"))), h("ul.jobs", own.map(loose), rows.map(row)));
    }), data.more && limit < 200 && h("button.quiet", {"data-f": "older", onclick: () => { limit = Math.min(limit + 30, 200); load(); }}, t("older"))];
  }
  function stoppedSay(r) {
    const n = r.stopped.length + r.stopping.length;
    return [n ? t("t_stopped", {n}) : r.failed.length ? "" : t("t_none"), ...r.failed.map(f => [f.why, f.yourself].filter(Boolean).join(" "))].filter(Boolean).join(" ");
  }
  async function stopMany(what) { try { toast(stoppedSay(await write("stop", what))); } catch (e) { oops(e); } load(); }

  /* ---- one job. Every button is about the job that is shown, also while another one is being fetched. */
  async function show(id) {
    const mine = ++asked;
    jobId = id;
    try {
      const j = await call("job", {id});
      if (mine !== asked) return;
      job = j; form = null;
    } catch (e) { if (mine !== asked) return; oops(e); jobId = job = null; }
    draw();
    if (jobId) { $("job").scrollTop = 0; $("job").focus({preventScroll: true}); if (innerWidth <= 1000) scrollTo(0, 0); }
  }
  function hide() { const was = jobId; asked++; jobId = job = form = null; draw(); [...$("jobs").querySelectorAll("[data-f]")].find(n => n.dataset.f === was)?.focus(); }
  async function act(name, body) {
    if (busy) return false;
    busy = true; draw();
    let ok = false;
    try {
      const out = await write(name, body);
      ok = true; busy = false;
      if (name === "stop") { const s = stoppedSay(out); if (out.failed.length) toast(s); await load(); } else await took(out.done, true);
    } catch (e) { busy = false; if (e.code === "secret") throw e; oops(e); await load(); }
    draw();
    return ok;
  }
  /* What is being written stays in a part of its own that nothing redraws, and is kept when the form is closed. */
  const formKey = f => f.job + " " + f.kind;
  function openForm(j, kind) { form = {job: j.job.id, kind, need: j.job.need, seen: j.job.rev}; draw(); $("words").focus(); }
  async function sendForm(sure) {
    const f = form, box = $("words"), say = box.value;
    if (!say.trim() || say.length > TEXT_MAX) { if (say.trim()) toast(t("e_too_long")); return box.focus(); }
    try {
      const clear = sure === true && {not_secret: true};
      const ok = f.kind === "answer" ? await act("answer", {need: f.need, say, ...clear}) : await act("go_on", {job: f.job, say, seen: f.seen, ...clear});
      if (!ok) { f.seen = job?.job.id === f.job ? job.job.rev : f.seen; return; }
      delete drafts[formKey(f)];
      if (form === f) { form = null; draw(); $("job").focus({preventScroll: true}); }
    } catch { f.secret = true; draw(); $("words").focus(); }
  }
  function formView() {
    const f = form, box = h("textarea", {id: "words", "data-f": "words", oninput: () => { drafts[formKey(f)] = box.value; }});
    box.value = drafts[formKey(f)] || "";
    return h("div", h("label", {for: "words"}, h("h3", t(f.kind === "answer" ? "answer_own" : "more_label"))), box, f.secret && h("p.note", t("e_secret"), " ", h("button.link", {"data-f": "notsecret", onclick: () => sendForm(true)}, t("not_secret"))),
      h("div.acts", h("button.primary", {"data-f": "sendform", "data-busy": "", onclick: () => sendForm()}, t(f.kind === "answer" ? "answer_send" : "more_send")), h("button.quiet", {"data-f": "closeform", onclick: () => { form = null; draw(); $("job").focus({preventScroll: true}); }}, t("cancel"))));
  }
  function way(j) {
    const read = j.mode === "read", steps = [t(read ? "w_look" : "w_do", {who: name(j.by?.agent)}), j.reviewer && t("w_review", {who: name(j.reviewer.agent)}), t("w_done")].filter(Boolean), here = j.lane === "reviewing" ? 1 : 0;
    return h("ol.way", steps.map((label, i) => h("li", {class: i === here ? "now" : "", "aria-current": i === here ? "step" : null}, h("span.dot", {class: i < here ? "done" : i === here ? "doing" : "", "aria-hidden": "true"}), label, i === here && j.step && h("small", j.step))));
  }
  function buttons(j) {
    const id = j.id, can = a => j.can.includes(a), b = (f, label, click, cls = "") => h("button" + cls, {"data-f": f, "data-busy": "", onclick: click}, t(label));
    const seen = {job: id, seen: j.rev}, over = !["stopped", "interrupted", "not started"].includes(j.state);
    return [can("accept") && b("accept", j.mode === "read" ? "got_it" : j.proof === "not reviewed" ? "accept_unreviewed" : "accept", () => act("accept", {...seen, ok: true}), ".primary"),
      can("go_on") && (over ? b("more", "more", () => openForm(job, "go_on")) : b("goon", "go_on", () => act("go_on", seen), ".primary")),
      can("undo") && b("undo", "undo", () => act("undo", seen)), can("bring back") && b("restore", "restore", () => act("undo", {...seen, back: true})), can("stop") && !j.stopping && b("stop", "stop", () => act("stop", {job: id}))].filter(Boolean);
  }
  function result(d) {
    const j = d.job, tone = j.proof === "checked" ? "good" : j.proof === "failed" ? "bad" : "warm";
    const review = !d.reviewer_said && !d.why_review ? "" : d.reviewer_said ? (j.reviewer ? name(j.reviewer.agent) + colon() : "") + d.reviewer_said : word("no_rev_", d.why_review);
    return [(ODD.includes(j.state) || d.problem) && h("div.proof.bad", ODD.includes(j.state) && h("b", word("state_", j.state)), d.problem), j.proof !== "read only" && h("div.proof", {class: tone}, h("b", word("proof_", j.proof)), j.proof_why, d.check_ran && h("small", " ", d.check_ran)),
      d.did?.length > 0 && h("div", h("h3", t("did")), d.did.map(x => h("p", x))), d.because && h("div", h("h3", t("why")), h("p", d.because)),
      !["read only", "not reviewed"].includes(j.proof) && (d.reviewer_said || d.why_review || d.findings?.length > 0) && h("div", h("h3", t("review")), h("p", review), d.findings?.length > 0 && h("ul", d.findings.map(f => h("li", (f.fixed === "yes" ? t("fixed") : f.fixed === "no" ? t("not_fixed") : t("unsure")) + colon() + f.say)))),
      d.files?.length > 0 && h("ul.files", d.files.map(f => h("li", h("span", f.path), h("span", f.added > 0 && h("span.plus", "+" + f.added), f.removed > 0 && h("span.minus", " −" + f.removed))))),
      d.views?.length > 0 && h("div", h("h3", t("views")), d.views.map(v => h("p", name(v.by) + colon() + (v.say || t(v.ok ? "view_ok" : "view_no"))))),
      j.undone ? h("p", t("undone_line")) : j.taken ? h("p", closed(j) + (zh() ? "。" : ".")) : j.in_folder === "no" && h("p", t("in_copy"))];
  }
  function needCard(n, j) {
    return h("section.card.ask", h("p.line", n.ask), n.why && h("p.small", n.why), n.yourself && h("p.small", n.yourself), n.pieces?.length > 0 && pieces(n.pieces),
      j.can.includes("answer") && !form && h("div.opts", (n.options || []).map((o, i) => option(o, i, () => act("answer", {need: n.id, option: o.key}))), h("button.quiet", {"data-f": "own", onclick: () => openForm(job, "answer")}, t("answer_own"))),
      n.meanwhile && h("p.small", t("meanwhile", {t: n.meanwhile})));
  }
  function jobTop() {
    const j = job.job, need = j.need && data.needs.find(n => n.id === j.need), over = !j.need && !["running", "stopped", "needs the person"].includes(j.state), acts = buttons(j);
    return [h("div.jobhead", h("h2", j.title), h("button.quiet", {"data-f": "close", onclick: hide}, t(innerWidth <= 1000 ? "back" : "close"))),
      h("p.small", [j.by && [name(j.by.agent), j.by.model].filter(Boolean).join(" "), place(j.project), j.changed_at && ago(j.changed_at)].filter(Boolean).join(" · "), j.moved && [h("br"), moved(j)]),
      job.asked && job.asked !== j.title && h("div.mine", job.asked), job.heard && h("div", h("h3", t("heard")), h("p", job.heard.say), job.heard.done_when && h("p", job.heard.done_when)),
      need && needCard(need, j), j.state === "running" && h("div", h("h3", t("so_far")), way(j)), j.state === "stopped" && h("p", t("stopped_line")), over && result(job),
      confirm && confirm.job === j.id ? confirmCard(confirm) : !form && acts.length > 0 && h("div.acts", acts)];
  }
  function jobFoot() {
    const j = job.job, talk = job.sessions?.find(s => s.open);
    return [j.spent?.usd != null && h("p.small", t(j.lane === "ended" ? "spent_done" : "spent", {n: usd(j.spent.usd)})),
      talk && h("details", {open: open.talk, ontoggle: e => { open.talk = e.target.open; }}, h("summary", {"data-f": "talk"}, t("talk")), h("p.small", t("talk_line", {who: name(talk.agent)})), h("pre", talk.open),
        h("button", {"data-f": "copy", onclick: () => navigator.clipboard?.writeText(talk.open).then(() => toast(t("copied")), () => {})}, t("copy")))];
  }

  /* ---- drawing and asking again */
  const dark = () => root.dataset.theme === "dark";
  function draw() {
    root.lang = zh() ? "zh-CN" : "en"; document.title = t("title");
    $("lang").textContent = t("lang"); $("lang").title = t("lang_title"); $("theme").textContent = t(dark() ? "theme_light" : "theme_dark");
    if (!data) return;
    $("demo").textContent = t("demo"); $("demo").hidden = !data.made_up;
    $("hello").textContent = t("hello"); $("hello").hidden = data.jobs.length > 0; $("sayLabel").textContent = t("say_label"); $("say").placeholder = t("say_hint"); $("inWord").textContent = t("in");
    $("send").textContent = t(busy ? "sending" : "send"); $("send").dataset.busy = "";
    const w = wish(), set = w.to || w.reviewer || w.no_review || w.split != null;
    $("who").textContent = set ? t("who_set", {who: [w.to ? name(w.to.agent) : t("auto"), w.no_review ? t("no_review") : w.reviewer && t("o_review", {who: name(w.reviewer.agent)}), w.split && t("split_yes")].filter(Boolean).join(zh() ? "，" : ", ")}) : t("who_auto");
    $("who").classList.toggle("set", !!set); $("who").setAttribute("aria-expanded", String(open.pick)); $("pick").hidden = !open.pick;
    put("project", data.projects.map(p => [p.id, p.name]), () => { const was = $("project").value; return data.projects.map(p => h("option", {value: p.id, selected: p.id === was}, p.name)); });
    const minute = Math.floor(clock() / 60), stray = confirm && (!confirm.job || confirm.job !== job?.job.id);
    put("agents", [data.agents, data.spend, open.quota], agents);
    put("pick", [w, here().map(a => [a.agent, a.models])], picker);
    put("reply", [answer, stray && confirm], () => [stray && confirmCard(confirm), answer && (answer.secret ? secretCard() : answer.plan ? planCard(answer) : askCard(answer.ask))]);
    put("jobs", [data.jobs, data.needs, jobId, minute], list);
    $("main").classList.toggle("open", !!job); $("job").hidden = !job;
    put("jobTop", [job, data.needs, form && formKey(form), confirm, minute, innerWidth <= 1000], () => job ? jobTop() : []);
    put("jobForm", form && [formKey(form), !!form.secret], () => form ? formView() : []);
    put("jobFoot", job && [job.job.spent, job.job.lane, job.sessions], () => job ? jobFoot() : []);
    for (const n of document.querySelectorAll("[data-busy]")) n.setAttribute("aria-disabled", String(busy));
  }
  function offline(e) { $("offline").hidden = !e; if (e) $("offline").textContent = t(e.code === "ended" ? "ended" : "offline"); }
  let loads = 0;
  async function load() {
    const mine = ++loads, id = jobId;
    try {
      const [next, one] = await Promise.all([call("look", {limit}), id && call("job", {id}).catch(e => { if (e.code !== "not found") throw e; return null; })]);
      if (mine !== loads) return;                            // a later one is on its way
      data = next; offline(null);
      if (id && id === jobId && (job || one)) { if (one) job = one; else { hide(); toast(t("e_not_found")); } }
      draw();
    } catch (e) { if (mine === loads) offline(e); }
  }
  /* One request waits at the server until something changes; a page nobody looks at asks for nothing. */
  async function follow() {
    for (;;) {
      if (document.hidden) await new Promise(r => document.addEventListener("visibilitychange", r, {once: true}));
      else if (!data || !$("offline").hidden) { await new Promise(r => setTimeout(r, 1500)); await load(); }
      else try {
        const since = data.upto, news = await call("changes", {since, wait: 20});
        if (news.jobs.length || news.again.length) await load(); else data.upto = news.upto;
      } catch (e) { offline(e); }
    }
  }

  $("box").addEventListener("submit", e => { e.preventDefault(); if (!busy) { answer = null; plan(); } });
  $("say").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); $("box").requestSubmit(); } });
  /* Another sentence: what was planned and clicked for the last one is over. */
  $("say").addEventListener("input", () => { if (answer || busy) { seq++; answer = sent = null; pick = {}; busy = false; draw(); } });
  $("project").addEventListener("change", () => { own = true; if (answer) plan({wish: wish()}); });
  $("who").addEventListener("click", () => openPick(!open.pick));
  $("lang").addEventListener("click", () => { lang = zh() ? "en" : "zh"; store(localStorage, "ccx-chat-lang", lang); draw(); load(); if (answer && !answer.secret) replan(wish()); });
  $("theme").addEventListener("click", () => { root.dataset.theme = dark() ? "light" : "dark"; store(localStorage, "ccx-chat-theme", root.dataset.theme); draw(); });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.isComposing || e.keyCode === 229) return;
    if (open.pick) { openPick(false); $("who").focus(); } else if (form) { form = null; draw(); $("job").focus({preventScroll: true}); } else if (jobId) hide();
  });
  root.dataset.theme = store(localStorage, "ccx-chat-theme") || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light");

  const beat = () => fetch("/api/alive" + (document.hidden ? "?hidden=1" : ""), {method: "POST", headers: {"X-CCX-Token": key}}).catch(() => {});
  document.addEventListener("visibilitychange", () => { beat(); if (!document.hidden) load(); });
  setInterval(beat, 10000); setInterval(() => { if (!document.hidden) draw(); }, 30000);
  beat(); draw(); await load(); $("say").focus(); follow();
})();
