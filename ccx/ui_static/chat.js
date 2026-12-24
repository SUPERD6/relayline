/* The chat page of `ccx ui --chat` (docs/chat-page.md). It shows what the server answers and sends back clicks; which AI
   does what is never decided here. Everything written by a person or an AI is put in as text, never as HTML. */
"use strict";
(async () => {
  const $ = id => document.getElementById(id), root = document.documentElement;
  const KEEP = "ccx-chat-key";
  const store = (box, key, value) => { try { return value === undefined ? box.getItem(key) : box.setItem(key, value); } catch { return null; } };
  const key = new URLSearchParams(location.hash.slice(1)).get("k") || store(sessionStorage, KEEP) || "";
  store(sessionStorage, KEEP, key);
  if (location.hash) history.replaceState(null, "", location.pathname);

  const NAME = {claude: "Claude", codex: "Codex", antigravity: "Antigravity"};
  const words = await (await fetch("/chat-strings.json")).json();
  let lang = store(localStorage, "ccx-chat-lang") || (navigator.language.startsWith("zh") ? "zh" : "en");
  const t = (k, p = {}) => (words[lang][k] ?? words.en[k] ?? k).replace(/\{(\w+)\}/g, (_, n) => p[n] ?? "");
  const said = x => x == null ? "" : typeof x === "object" ? x[lang] ?? x.en ?? "" : String(x);
  const name = a => NAME[a] || a || "";
  const both = list => list.map(name).join(lang === "zh" ? " 和 " : " and ");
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
    const box = $(id), on = box.contains(document.activeElement) ? document.activeElement.dataset.f : null, top = box.scrollTop;
    const typed = [...box.querySelectorAll("textarea")].map(n => [n.id, n.value]);
    box.replaceChildren(...[make()].flat(3).filter(Boolean));
    for (const [n, v] of typed) if ($(n)) $(n).value = v;
    box.scrollTop = top;
    if (on) [...box.querySelectorAll("[data-f]")].find(n => n.dataset.f === on)?.focus({preventScroll: true});
  }

  async function ask(path, body) {
    let r;
    try {
      r = await fetch("/api/chat-page" + path, {method: body ? "POST" : "GET", headers: {"X-CCX-Token": key, ...(body && {"Content-Type": "application/json"})}, body: body && JSON.stringify(body)});
    } catch { throw Object.assign(new Error("net"), {code: "net"}); }
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(out.error), {code: r.status === 403 ? "ended" : out.error || "server"});
    return out;
  }
  let toastId;
  function toast(text) { $("toast").textContent = text; $("toast").hidden = false; clearTimeout(toastId); toastId = setTimeout(() => { $("toast").hidden = true; }, 4200); }
  const oops = e => toast(e.code === "ended" ? t("ended") : t("e_" + (e.code || "server")));

  let data = null, job = null, jobId = null, pick = {}, answer = null, open = {quota: false, pick: false, more: false, own: false}, busy = false;

  /* ---- who is doing what */
  const least = a => a.windows.reduce((m, w) => w.left < m.left ? w : m, a.windows[0]);
  const at = ts => new Date(ts * 1000).toLocaleString(lang === "zh" ? "zh-CN" : "en-US", {weekday: Math.abs(ts - data.now) > 72000 ? "short" : undefined, hour: "2-digit", minute: "2-digit"});
  function agents() {
    return [h("ul", data.agents.map(a => {
      const w = least(a), left = w ? Math.round(w.left * 100) : null, cls = !left ? "out" : left <= 20 ? "low" : "";
      const bar = h("i"); bar.style.width = (left || 0) + "%";
      return h("li", h("div.name", h("span", name(a.agent)), left != null && h("span", {class: cls}, left ? t("left", {n: left}) : t("out"))), h("div.meter", {class: cls, "aria-hidden": "true"}, bar),
        a.busy.length ? a.busy.map(b => h("p", t(b.part === "review" ? "reviewing_x" : "doing_x", {t: said(b.title)}))) : h("p", a.handed_to ? t("handed", {who: name(a.handed_to)}) : t("idle")),
        open.quota && h("dl", a.windows.map(x => [h("dt", t(["win_300", "win_10080"].includes("win_" + x.minutes) ? "win_" + x.minutes : "win_other", {n: x.minutes})), h("dd", t("win_line", {n: Math.round(x.left * 100), at: at(x.resets_at)}))])));
    })), h("button.quiet.more.small", {"data-f": "quota", "aria-expanded": String(open.quota), onclick: () => { open.quota = !open.quota; draw(); }}, t(open.quota ? "less_quota" : "more_quota"))];
  }

  /* ---- the box, and who does it */
  const chosen = k => k in pick ? pick[k] ?? undefined : answer?.asked?.[k] ?? undefined;        // clicked, else what the sentence named
  function picker() {
    const choose = (k, v) => { pick[k] = v ?? null; if (k === "to") pick.model = null; delete pick.auto; draw(); if (answer?.kind === "plan") plan(); };
    const chip = (k, v, label) => h("button", {"data-f": k + v, "aria-pressed": String(chosen(k) === v), onclick: () => choose(k, v)}, label);
    const part = (title, chips) => h("div", h("h3", title), h("div.chips", chips));
    const all = data.agents.map(a => a.agent);
    return [part(t("p_who"), [chip("to", undefined, t("auto")), all.map(a => chip("to", a, name(a)))]),
      chosen("to") && part(t("p_model"), [chip("model", undefined, t("auto")), (data.models[chosen("to")] || []).map(m => chip("model", m, m))]),
      part(t("p_review"), [chip("reviewer", undefined, t("auto")), all.filter(a => a !== chosen("to")).map(a => chip("reviewer", a, name(a))), chip("reviewer", "none", t("no_review"))]),
      part(t("p_how"), [chip("split", undefined, t("auto")), chip("split", false, t("split_no")), chip("split", true, t("split_yes"))])];
  }
  const openPick = on => { open.pick = on; draw(); if (on) $("pick").querySelector("[aria-pressed=true]")?.focus(); };

  async function plan(extra) {
    if (extra) pick = {...pick, ...extra};
    const text = $("say").value;
    busy = true; draw();
    try { answer = await ask("/plan", {text, project: $("project").value || null, pick}); answer.said ??= text; }
    catch (e) { oops(e); if (["empty", "too_long", "secret"].includes(e.code)) $("say").focus(); }
    busy = false; draw();
  }
  function reset() { answer = null; pick = {}; open.pick = false; }
  async function start(first) {
    busy = true; draw();
    try {
      const {id} = await ask("/start", {nonce: answer.nonce, tell_first: !!first});
      reset(); $("say").value = ""; busy = false; await load(); show(id);
    } catch (e) {
      busy = false; oops(e);
      if (e.code === "plan_gone") return plan();
      draw();
    }
  }
  function planCard(p) {
    const who = (a, label, model) => h("button.link", {"data-f": label, "aria-label": t(label, {who: name(a)}), onclick: () => openPick(true)}, name(a) + (model ? " " + model : ""));
    const sp = lang === "zh" ? "" : " ", rev = p.reviewer ? t("rev_line", {who: "\u0000", why: t("rev_" + p.review_why)}).split("\u0000") : null;
    return h("section.card", h("p.line", who(p.to, "change_who", p.model), " ", t(p.reads ? "looks" : "does"), lang === "zh" ? `（${t("why_" + p.why)}）` : ` (${t("why_" + p.why)})`, lang === "zh" ? "，" : ". ",
        p.split ? t("several", {n: p.pieces.length}) : t("one"), sp, rev ? [rev[0], who(p.reviewer, "change_rev"), rev[1]] : t("rev_none_" + p.review_why), sp,
        t(p.reads ? "touch_read" : p.copy_first ? "touch_copy" : "touch_undo", {p: p.project})),
      h("p.small", t("cost", {n: usd(p.usd)}), p.usd_strongest > p.usd ? t("cost_top", {n: usd(p.usd_strongest)}) : t("cost_end")),
      p.notes.map(n => h("p.note", t("n_" + n), " ", n === "not_worth_split" && h("button.link", {"data-f": "anyway", onclick: () => plan({split: true})}, t("split_anyway")))),
      p.split && h("div.scroll", h("table", h("thead", h("tr", ["h_piece", "h_who", "h_not", "h_done"].map(k => h("th", t(k))))), h("tbody", p.pieces.map(x => h("tr", h("td", said(x.title)), h("td", name(x.by)), h("td", said(x.not)), h("td", said(x.done))))))),
      h("div.acts", h("button.primary", {"data-f": "start", disabled: busy, onclick: () => start(p.tell_first)}, t(p.tell_first ? "tell_first" : "start")), !p.tell_first && !p.reads && h("button", {"data-f": "first", disabled: busy, onclick: () => start(true)}, t("tell_first")),
        h("button.quiet", {"data-f": "never", onclick: () => { reset(); draw(); $("say").focus(); }}, t("never"))));
  }
  function askCard(q) {
    const all = data.agents.map(a => a.agent), opt = (label, extra) => h("button", {"data-f": label, onclick: () => plan(extra)}, label);
    const options = {
      who: () => [q.agents.map(a => opt(t("o_do", {who: name(a)}), {to: a})), q.agents.length === 1 && opt(t("o_review", {who: name(q.agents[0])}), {reviewer: q.agents[0]}), opt(t("o_auto"), {auto: true})],
      unknown: () => [all.map(a => opt(t("o_do", {who: name(a)}), {to: a})), opt(t("o_auto"), {auto: true})],
      reviewer: () => q.agents.map(a => opt(t("o_review", {who: name(a)}), {reviewer: a})),
      same: () => [all.filter(a => !q.agents.includes(a)).map(a => opt(t("o_review", {who: name(a)}), {reviewer: a})), opt(t("no_review"), {reviewer: "none"})],
      project: () => (q.projects || []).map(p => h("button", {"data-f": p, onclick: () => { $("project").value = p; plan(); }}, p)),
      task: () => []
    }[q.about]();
    const text = t(q.about === "who" && q.agents.length > 1 ? "ask_who_many" : "ask_" + q.about, {who: both(q.agents || [])});
    return h("section.card.ask", h("p.line", text), h("div.acts", options));
  }

  /* ---- the list */
  function ago(ts) {
    const m = Math.floor((data.now - ts) / 60);
    return m < 1 ? t("now") : m < 60 ? t("ago_m", {n: m}) : m < 1440 ? t("ago_h", {n: Math.floor(m / 60)}) : t("ago_d", {n: Math.floor(m / 1440)});
  }
  const dot = j => h("span.dot", {class: j.state === "stopped" ? "stopped" : j.group === "done" && ["said", "not_reviewed", "mutual"].includes(j.proof) ? "unsure" : j.group, "aria-hidden": "true"});
  const proofTag = p => h("span.tag", {class: p === "checked" ? "good" : "warm"}, t("proof_" + p));
  function closedWord(j) { return j.closed === "accepted" && j.proof === "not_reviewed" ? t("took_unreviewed") : j.closed ? t(j.closed) : ""; }
  function row(j) {
    const sub = j.group === "needs" ? said(j.waits_for) : j.group === "reviewing" ? [t("rev_by", {who: name(j.reviewer)}), said(j.step)].filter(Boolean).join(lang === "zh" ? "：" : ": ") : j.group === "doing" ? said(j.step)
      : [j.state === "stopped" ? h("span.tag", t("stopped")) : j.closed ? h("span", closedWord(j)) : j.proof && proofTag(j.proof), j.moved_from && h("span", t("moved", {a: name(j.moved_from), b: name(j.by[0])}))];
    return h("li", h("button.item", {class: j.closed ? "closed" : "", "data-f": j.id, "aria-current": String(j.id === jobId), onclick: () => show(j.id)}, dot(j), h("b", said(j.title)),
      h("span.side", [name(j.by[0]), j.project, ago(j.at)].join(" · ")), h("span.sub", sub)));
  }
  function list() {
    const running = data.jobs.filter(j => j.state === "running"), places = [...new Set(running.map(j => j.project))];
    if (!data.jobs.length) return h("p.small", t("none_yet"));
    return ["needs", "doing", "reviewing", "done"].map(g => {
      const rows = data.jobs.filter(j => j.group === g);
      const first = rows.length && g === (running.some(j => j.group === "doing") ? "doing" : "reviewing");
      return rows.length > 0 && h("section", {class: g}, h("div.grouphead", h("h2", t("g_" + g)), h("span.count", String(rows.length)),
        first && places.length > 1 && places.map(p => h("button.quiet", {"data-f": "stop" + p, onclick: () => stopMany("stop_project", p)}, t("stop_project", {p}))),
        first && h("button.quiet", {"data-f": "stopall", onclick: () => stopMany("stop_all")}, t("stop_all"))), h("ul.jobs", rows.map(row)));
    });
  }
  async function stopMany(what, value) { try { const r = await ask("/act", {what, value}); toast(r.stopped ? t("t_stopped", {n: r.stopped}) : t("t_none")); } catch (e) { oops(e); } load(); }

  /* ---- one job */
  async function show(id) {
    jobId = id; open.more = open.own = false;
    if (id) try { job = await ask("/job/" + id); } catch (e) { oops(e); jobId = null; }
    draw();
    if (jobId) { $("job").focus({preventScroll: true}); if (innerWidth <= 1000) scrollTo(0, 0); }
  }
  function hide() { const was = jobId; jobId = job = null; draw(); [...$("jobs").querySelectorAll("[data-f]")].find(n => n.dataset.f === was)?.focus(); }
  async function act(what, value) {
    try { const r = await ask("/act", {what, id: jobId, value}); if (!r.ok) toast(t("e_changed")); open.more = open.own = false; } catch (e) { return oops(e); }
    load();
  }
  function form(id, label, send, onsend) {
    const box = h("textarea", {id, "data-f": id, maxlength: 8000});
    return h("div", h("label", {for: id}, h("h3", label)), box, h("div.acts", h("button.primary", {"data-f": id + "go", onclick: () => { if (box.value.trim()) onsend(box.value); else box.focus(); }}, send),
      h("button.quiet", {"data-f": id + "no", onclick: () => { open.more = open.own = false; draw(); }}, t("cancel"))));
  }
  function way(j) {
    const reads = j.plan?.reads, steps = [["doing", t(reads ? "w_look" : "w_do", {who: name(j.by[0])})], !reads && ["checking", t("w_check")], j.reviewer && ["reviewing", t("w_review", {who: name(j.reviewer)})], ["done", t("w_done")]].filter(Boolean);
    const here = steps.findIndex(s => s[0] === j.phase);
    return h("ol.way", steps.map(([, label], i) => h("li", {class: i === here ? "now" : ""}, h("span.dot", {class: i < here ? "done" : i === here ? "doing" : "", "aria-hidden": "true"}), label, i === here && j.step && h("small", said(j.step)))));
  }
  function result(j) {
    const r = j.result, b = (k, what, cls) => h("button" + (cls || ""), {"data-f": k, onclick: () => act(what)}, t(k));
    const proof = r.proof && h("div.proof", {class: r.proof === "checked" ? "good" : "warm"}, h("b", t("proof_" + r.proof)), t(r.proof === "checked" && !r.check ? "pw_checked_plain" : "pw_" + r.proof, {c: r.check}));
    return [proof, h("div", h("h3", t("did")), r.did.map(x => h("p", said(x)))), r.why && h("div", h("h3", t("why")), h("p", said(r.why))),
      r.proof && r.proof !== "not_reviewed" && h("div", h("h3", t(r.review ? "review" : "p_review")), h("p", r.review ? name(r.review.by) + (lang === "zh" ? "：" : ": ") + said(r.review.said) : t("no_rev_" + r.review_why))),
      r.files.length > 0 && h("ul.files", r.files.map(f => h("li", h("span", f.path), h("span", f.added > 0 && h("span.plus", "+" + f.added), f.removed > 0 && h("span.minus", " −" + f.removed))))),
      j.closed === "undone" ? h("div", h("p", t("undone_line")), h("div.acts", b("undo_back", "undo_back"))) : j.closed ? h("div", h("p", closedWord(j) + (lang === "zh" ? "。" : ".")), r.undo && h("div.acts", b("undo", "undo")))
        : open.more ? form("moretext", t("more_label"), t("more_send"), v => act("more", v))
        : h("div.acts", b(r.proof ? "accept" : "got_it", "accept", ".primary"), h("button", {"data-f": "more", onclick: () => { open.more = true; draw(); $("moretext").focus(); }}, t("more")), r.undo && b("undo", "undo"))];
  }
  function needs(j) {
    const n = j.needs;
    return h("section.card.ask", h("p.line", said(n.question)), open.own ? form("owntext", t("answer_own"), t("answer_send"), v => act("answer", v))
      : h("div.acts", n.options.map((o, i) => h("button", {class: i === n.recommended ? "primary" : "", "data-f": "o" + i, onclick: () => act("answer", i)}, said(o) + (i === n.recommended && n.options.length > 1 ? (lang === "zh" ? `（${t("suggested")}）` : ` (${t("suggested")})`) : ""))),
        h("button.quiet", {"data-f": "own", onclick: () => { open.own = true; draw(); $("owntext").focus(); }}, t("answer_own"))), n.meanwhile && h("p.small", t("meanwhile", {t: said(n.meanwhile)})));
  }
  function jobView() {
    const j = job, talk = j.talk?.[0];
    return [h("div.jobhead", h("h2", said(j.title)), h("button.quiet", {"data-f": "close", onclick: hide}, t(innerWidth <= 1000 ? "back" : "close"))),
      h("p.small", [name(j.by[0]) + " " + (j.by[1] || ""), j.project, ago(j.at)].join(" · "), j.moved_from && [h("br"), t("moved", {a: name(j.moved_from), b: name(j.by[0])})]),
      j.said && j.said !== said(j.title) && h("div.mine", j.said), j.heard && h("div", h("h3", t("heard")), h("p", said(j.heard))),
      j.needs && needs(j), j.state === "running" && h("div", h("h3", t("so_far")), way(j)), j.state === "stopped" && h("p", t("stopped_line")), j.result && result(j),
      ["running", "needs the person"].includes(j.state) && h("div.acts", h("button", {"data-f": "stop", onclick: () => act("stop")}, t("stop"))),
      j.state === "stopped" && h("div.acts", h("button.primary", {"data-f": "goon", onclick: () => act("go_on")}, t("go_on"))),
      j.usd != null && h("p.small", t(j.state === "done" ? "spent_done" : "spent", {n: usd(j.usd)})),
      talk && h("details", {open: open.talk, ontoggle: e => { open.talk = e.target.open; }}, h("summary", {"data-f": "talk"}, t("talk")), h("p.small", t("talk_line", {who: name(talk.who)})), h("pre", talk.command),
        h("button", {"data-f": "copy", onclick: () => navigator.clipboard.writeText(talk.command).then(() => toast(t("copied")), () => {})}, t("copy")))];
  }

  /* ---- drawing and asking again */
  const dark = () => root.dataset.theme === "dark";
  function draw() {
    root.lang = lang === "zh" ? "zh-CN" : "en"; document.title = t("title");
    $("lang").textContent = t("lang"); $("lang").title = t("lang_title"); $("theme").textContent = t(dark() ? "theme_light" : "theme_dark");
    $("offline").textContent = t("offline");
    if (!data) return;
    $("demo").textContent = t("demo"); $("demo").hidden = !data.made_up;
    $("hello").textContent = t("hello"); $("hello").hidden = data.jobs.length > 0; $("sayLabel").textContent = t("say_label"); $("say").placeholder = t("say_hint"); $("inWord").textContent = t("in");
    $("send").textContent = t(busy ? "sending" : "send"); $("send").disabled = busy;
    const [to, rev, split] = ["to", "reviewer", "split"].map(chosen), set = to || rev || split != null;
    $("who").textContent = set ? t("who_set", {who: [to ? name(to) : t("auto"), rev && (rev === "none" ? t("no_review") : t("o_review", {who: name(rev)})), split && t("split_yes")].filter(Boolean).join(lang === "zh" ? "，" : ", ")}) : t("who_auto");
    $("who").classList.toggle("set", !!set); $("who").setAttribute("aria-expanded", String(open.pick)); $("pick").hidden = !open.pick;
    put("project", data.projects, () => { const was = $("project").value || data.last_project; return data.projects.map(p => h("option", {value: p.id, selected: p.id === was}, p.name)); });
    const minute = Math.floor(data.now / 60);
    put("agents", [data.agents, open.quota], agents);
    put("pick", [pick, answer?.asked, data.models, data.agents.length], picker);
    put("reply", [answer, busy], () => answer && (answer.kind === "ask" ? askCard(answer) : planCard(answer)));
    put("jobs", [data.jobs, jobId, minute], list);
    $("main").classList.toggle("open", !!jobId); $("job").hidden = !jobId;
    put("job", [job, open.more, open.own, minute], () => job ? jobView() : []);
  }
  let loading = false, again = false;
  async function load() {
    if (loading) { again = true; return; }                // what was just clicked must not wait for the next round
    loading = true; again = false;
    try {
      const next = await ask("");
      if (jobId) { const id = jobId, j = await ask("/job/" + id); if (id === jobId && !(open.more || open.own)) job = j; }
      data = next; $("offline").hidden = true; draw();
    } catch (e) {
      $("offline").hidden = false; $("offline").textContent = t(e.code === "ended" ? "ended" : "offline");
    }
    loading = false;
    if (again) await load();
  }

  $("box").addEventListener("submit", e => { e.preventDefault(); if (!busy) { answer = null; plan(); } });
  $("say").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("box").requestSubmit(); } });
  $("say").addEventListener("input", () => { if (answer) { answer = null; pick = {}; draw(); }       /* another sentence: what was clicked for the last one is over */ });
  $("project").addEventListener("change", () => { if (answer) plan(); });
  $("who").addEventListener("click", () => openPick(!open.pick));
  $("lang").addEventListener("click", () => { lang = lang === "zh" ? "en" : "zh"; store(localStorage, "ccx-chat-lang", lang); draw(); });
  $("theme").addEventListener("click", () => { root.dataset.theme = dark() ? "light" : "dark"; store(localStorage, "ccx-chat-theme", root.dataset.theme); draw(); });
  document.addEventListener("keydown", e => { if (e.key !== "Escape") return; if (open.pick) { openPick(false); $("who").focus(); } else if (jobId) hide(); });
  root.dataset.theme = store(localStorage, "ccx-chat-theme") || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light");

  const beat = () => fetch("/api/alive" + (document.hidden ? "?hidden=1" : ""), {method: "POST", headers: {"X-CCX-Token": key}}).catch(() => {});
  addEventListener("visibilitychange", () => { beat(); if (!document.hidden) load(); });
  setInterval(beat, 10000); setInterval(() => { if (!document.hidden) load(); }, 2000);
  beat(); draw(); await load(); $("say").focus();
})();
