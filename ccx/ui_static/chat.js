/* The chat page of `ccx ui` (docs/chat-page.md). It shows what the shared interface answers and sends back clicks; which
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
  const word = (kind, w) => { const k = kind + w; return t(w && has(k) ? k : "unsure"); };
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
      r = await fetch("/api/v1/" + name, {method: "POST", headers: {"X-CCX-Token": key, "Content-Type": "application/json"}, body: JSON.stringify({lang, trial: true, ...body})});
    } catch { throw fail("net"); }
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw fail(r.status === 403 ? "ended" : "server");
    if (out.at) { at = out.at; got = performance.now(); }
    if (!out.ok) throw fail(out.error?.code || "server", [out.error?.say, out.error?.next].filter(Boolean).join(" "));
    return Object.assign(out.data, {made_up: !!out.made_up});
  }
  /* While an input method composes a word nothing is redrawn or taken out of its box: that would break it off. */
  let composing = null;
  document.addEventListener("compositionstart", e => { composing = e.target; });
  document.addEventListener("compositionend", () => { composing = null; });
  const composed = async () => { while (composing?.isConnected) await new Promise(r => setTimeout(r, 60)); };
  /* A call that changes something carries an id of its own. When no answer came, the same click again is the same wish: for a
     while the very same call goes out once more, also when the job looks different by now, and is not done twice. A stop always
     is a new one, as other jobs may be running by then. */
  const unanswered = {}, AGAIN_MS = 120000, UNSURE = ["net", "server", "unsure"];
  async function write(name, body) {
    const sign = name + JSON.stringify({...body, seen: undefined}), old = unanswered[sign];
    const sent = old && name !== "stop" && Date.now() - old.at < AGAIN_MS ? old.sent : {...body, request_id: [...crypto.getRandomValues(new Uint8Array(12))].map(b => b.toString(16).padStart(2, "0")).join("")};
    unanswered[sign] = {sent, at: Date.now()};
    try { const out = await call(name, sent); delete unanswered[sign]; return out; }
    catch (e) { if (!UNSURE.includes(e.code)) delete unanswered[sign]; throw e; }
    finally { await composed(); }
  }
  let toastId;
  function toast(text) { $("toast").textContent = text; $("toast").hidden = false; clearTimeout(toastId); toastId = setTimeout(() => { $("toast").hidden = true; }, 3000 + 60 * text.length); }
  const why = e => { const k = "e_" + (e.code || "server"); return e.say && !["bad_request", "changed", "secret"].includes(e.code) ? e.say : t(has(k) ? k : "e_server"); };
  const oops = e => toast(why(e));

  let data = null, busy = false, acting = false;
  const TEXT_MAX = 8000, open = {quota: false, pick: false, talk: false, steps: false, raw: false};
  let answer = null, sent = null, pick = {}, own = false, seq = 0, cleared = null, limit = 30;     // what came back, what was sent for it, what was clicked before it, whether the project was picked by hand
  let queued = [], part = {};                                // jobs of a divided sentence that still have to go out, each {text, pick, at: its project, own: picked by hand, secret}; and the one in the box: also {whole: the sentence, n: how many of it are queued}
  let jobId = null, job = null, opening = null, form = null, sending = null, maybe = {}, confirm = null, halted = null;        // halted: stopped to say something, asked as soon as it stands still
  const drafts = {}, keyed = new Set();                      // what is being written about a job; where a key was refused, until that went through or was emptied

  const name = a => a ? a[0].toUpperCase() + a.slice(1) : t("unsure");
  const here = () => data.agents.filter(a => a.installed);
  const place = id => data.projects.find(p => p.id === id)?.name || "";
  const colon = () => zh() ? "：" : ": ";

  /* ---- files: pasted, dropped or picked, for the box or for what is said about a job. ccx keeps them; a call names them by id. */
  const FILE_MAX = 20000000, bags = {}, bag = k => bags[k] ||= [];
  const holder = at => form && $("job").contains(at) ? formKey(form) : "box";
  const waiting = k => bag(k).some(f => !f.id) && (toast(t("e_files")), true);
  const attached = k => ({attached: bag(k).length ? bag(k).map(f => f.id) : undefined});
  /* What was planned without this file, or with one that is gone, is planned again. */
  function changed(k) {
    draw();
    if (k !== "box" || bag(k).some(f => !f.id)) return;
    if (busy) later.push(() => changed(k)); else if (answer && !answer.secret) again();
  }
  function add(k, files) {
    if (locked(k)) return toast(t("sending"));
    for (const file of files) {
      if (file.size > FILE_MAX) { toast(t("file_big", {n: file.name})); continue; }
      if (bag(k).reduce((n, f) => n + f.size, file.size) > 5 * FILE_MAX) { toast(t("files_big")); break; }
      const f = {file, name: file.name, size: file.size};
      bag(k).push(f);
      if (file.type.startsWith("image/")) { const r = new FileReader(); r.onload = () => { f.view = r.result; draw(); }; r.readAsDataURL(file); }
      upload(k, f);
    }
    draw();
  }
  async function upload(k, f, sure) {
    f.secret = false; draw();
    let out = {};
    try {
      const r = await fetch("/api/attach?" + new URLSearchParams({name: f.name, lang, ...(sure && {not_secret: "1"})}), {method: "POST", headers: {"X-CCX-Token": key, "Content-Type": "application/octet-stream"}, body: f.file});
      out = await r.json();
    } catch { /* told of below */ }
    k = Object.keys(bags).find(x => bags[x].includes(f));             // it may have been moved meanwhile, or taken out
    if (!k) return;
    if (out.ok) f.id = out.data.id; else if (out.error?.code === "secret") f.secret = true; else { drop(k, f); return toast(out.error?.say || t("file_bad", {n: f.name})); }
    changed(k);
  }
  /* ccx no longer has one of them (it keeps the newest 100 MB): those that were sent along go there once more. Each is looked
     through for a key again, unless the person said of this very file that it holds none. */
  function resend(e, k, asked) {
    if (e.code !== "files_gone") return;
    const sent = bag(k).filter(f => asked.attached.includes(f.id)), lost = sent.filter(f => !f.file);          // the page was loaded anew since: only ccx had these
    bags[k] = bag(k).filter(f => !lost.includes(f));
    for (const f of sent.filter(f => f.file)) { f.id = null; upload(k, f, f.sure); }
    if (lost.length) { lostFiles(lost); changed(k); }
  }
  function lostFiles(lost) { if (lost.length) toast(t("file_again", {n: lost.map(f => f.name).join(zh() ? "、" : ", ")})); }
  function drop(k, f) { bags[k] = bag(k).filter(x => x !== f); changed(k); }
  const filesView = k => bag(k).length > 0 && h("ul.bag", bag(k).map((f, i) => h("li", {class: f.secret ? "warm" : f.id ? "" : "wait"}, f.view && h("img", {src: f.view, alt: ""}),
    h("span", f.id ? f.name : t(f.secret ? "file_secret" : "file_wait", {n: f.name})), f.secret && h("button.link", {"data-f": "sure" + i, onclick: () => { f.sure = true; upload(k, f, true); }}, t("not_secret")),
    h("button.quiet", {"data-f": "drop" + i, "aria-label": t("file_remove", {n: f.name}), onclick: () => drop(k, f)}, "×"))));
  const fileSign = k => bag(k).map(f => [f.name, f.id, f.secret, !!f.view]);
  function pickFiles(k) { const from = $("file"); from.onchange = () => { add(k, [...from.files]); from.value = ""; }; from.click(); }

  /* ---- who is doing what */
  const when = ts => new Date(ts * 1000).toLocaleString(zh() ? "zh-CN" : "en-US", {weekday: Math.abs(ts - clock()) > 72000 ? "short" : undefined, hour: "2-digit", minute: "2-digit"});
  /* When a window is used up if it goes on as it has since it began; nothing while too little of it has passed to tell, or when it lasts. */
  function gone(q) {
    const all = q.minutes * 60, past = all - (q.resets_at - clock()), used = 100 - q.left_pct;
    if (!(past > all / 10 && used > 0 && q.left_pct > 0)) return null;
    const end = clock() + past * q.left_pct / used;
    return end < q.resets_at ? end : null;
  }
  function agents() {
    const s = data.spend;
    return [h("ul", here().map(a => {
      const known = (a.quota || []).filter(q => q.left_pct != null && !q.old), all = known.filter(q => !q.models), left = a.left_pct ?? null;
      const soon = left === 0 ? [] : [all, known.filter(q => q.models)].map(l => l.filter(gone).sort((a, b) => gone(a) - gone(b))[0]).filter(Boolean);
      const cls = left === 0 ? "out" : left <= 20 && left != null ? "low" : "", bar = h("i");
      bar.style.width = (left || 0) + "%";
      return h("li", h("div.name", h("span", name(a.agent)), h("span", {class: cls}, left == null ? t("left_unsure") : left ? t("left", {n: left}) : t("out"))), h("div.meter", {class: cls, "aria-hidden": "true"}, bar),
        a.doing?.length ? a.doing.map(b => h("p", t(b.part === "reviews" ? "reviewing_x" : "doing_x", {t: b.title}))) : h("p", a.usable === "yes" ? t("idle") : [a.why, a.fix].filter(Boolean).join(" ") || t(left === 0 ? "wait_reset" : a.usable === "no" ? "not_usable" : "unsure")), a.usable !== "yes" && a.back_at && h("p", t("back_at", {at: when(a.back_at)})), a.handed_to && h("p", t("handed", {who: name(a.handed_to.to.agent)})),
        soon.map(q => h("p", t("gone_at", {at: when(gone(q))}), q.models && ` (${q.models})`)),
        open.quota && h("dl", known.map(q => [h("dt", t(has("win_" + q.minutes) ? "win_" + q.minutes : "win_other", {n: q.minutes}), q.models && ` (${q.models})`), h("dd", t("win_line", {n: Math.round(q.left_pct), at: q.resets_at ? when(q.resets_at) : t("unsure")}))])));
    })), h("div.under", h("span.small", s?.spent?.usd == null ? t("today_unsure") : t("today", {n: usd(s.spent.usd)}), s?.spent?.unpriced > 0 && " " + t("unpriced", {n: s.spent.unpriced})),
      h("button.quiet.more.small", {"data-f": "quota", "aria-expanded": String(open.quota), onclick: () => { open.quota = !open.quota; draw(); }}, t(open.quota ? "less_quota" : "more_quota")))];
  }

  /* ---- the box, and who does it */
  const wish = () => answer?.wish || sent?.wish || pick;
  /* A click while an answer is on its way waits for it, so none is lost. */
  let later = [];
  function idle() { busy = false; while (later.length && !busy) later.shift()(); draw(); }
  /* A plan is there: its whole wish goes back with one thing changed. A question is there: the click is kept here and goes along
     with the answer to it. Nothing is there yet: kept for the first plan. */
  let beside = {};
  function choose(change) {
    if (busy) return later.push(() => choose(change));
    for (const k of ["to", "reviewer"]) if (change[k]) change = {...change, ...allow({...wish(), ...change}, change[k].agent)};
    const w = {...wish(), ...change}, gone = Object.keys(w).filter(k => w[k] === undefined);
    for (const k of gone) delete w[k];
    if (answer?.plan) return replan(w);
    if (answer?.wish) { answer.wish = w; beside = {...beside, ...change}; delete beside.not_these; return draw(); }
    pick = w;
    if (sent) sent.wish = w;
    draw();
  }
  /* Whoever is picked is no longer left out; looked at when the click counts, not when the button was drawn. */
  const allow = (w, a) => { const rest = (w.not_these || []).filter(x => x !== a); return {not_these: rest.length ? rest : undefined}; };
  function picker() {
    const w = wish(), to = w.to?.agent, all = here().map(a => a.agent);
    const chip = (f, on, label, change) => h("button", {"data-f": f, "aria-pressed": String(on), onclick: () => choose(change)}, label);
    const part = (k, title, chips) => h("div", {id: "pick-" + k, role: "group", "aria-label": title}, h("h3", title), h("div.chips", chips));
    return [part("to", t("p_who"), [chip("to-", !to, t("auto"), {to: undefined}), all.map(a => chip("to-" + a, to === a, name(a), {to: {agent: a}}))]),
      to && part("model", t("p_model"), [chip("model-", !w.to.model, t("auto"), {to: {agent: to}}), (data.agents.find(a => a.agent === to)?.models || []).map(m => chip("model-" + m, w.to.model === m, m, {to: {agent: to, model: m}}))]),
      part("reviewer", t("p_review"), [chip("rev-", !w.reviewer && !w.no_review, t("auto"), {reviewer: undefined, no_review: undefined}),
        all.filter(a => a !== to).map(a => chip("rev-" + a, w.reviewer?.agent === a, name(a), {reviewer: {agent: a}, no_review: undefined})), chip("rev-none", !!w.no_review, t("no_review"), {reviewer: undefined, no_review: true})])];
  }
  function openPick(on, part = "to") { open.pick = on; draw(); if (on) $("pick-" + part)?.querySelector("[aria-pressed=true]")?.focus(); }

  /* The project in the box counts only when it was picked by hand, or was in the last answer; else the text may name another. */
  let wanted = "";                 // the project of the last plan: one found a moment ago is not in the list yet
  const inside = () => $("project").value || wanted;
  const where = () => ({project: own ? inside() : undefined, open: own ? undefined : inside() || undefined});
  const body = more => ({text: $("say").value, ...where(), ...(Object.keys(pick).length && {wish: pick}), ...more});
  const replan = (w, more) => plan({wish: w, ...(answer?.project && !own && {project: answer.project, open: undefined}), ...more});
  const flag = text => cleared === text && {not_secret: true};
  /* Only the answer to the last question counts: one that comes late, or for a text that was changed meanwhile, is dropped. */
  async function plan(more) {
    const mine = ++seq, now = {...body(more), ...attached("box")};
    if (!now.text.trim() || now.text.length > TEXT_MAX) { busy = false; draw(); toast(t(now.text.trim() ? "e_too_long" : "e_empty")); return $("say").focus(); }
    if (waiting("box")) { busy = false; return draw(); }
    busy = true; draw();
    try {
      const out = await call("plan", {...now, ...flag(now.text)});
      if (mine !== seq) return;
      answer = out; sent = now; beside = {}; keyed.delete("box");
      if (out.project) $("project").value = wanted = out.project;
      if (out.project && !data?.projects.some(p => p.id === out.project)) load();         // found a moment ago: no news tells of it
    } catch (e) {
      if (e.code === "secret") { if ($("say").value) keyed.add("box"); part = {}; for (const x of queued) x.secret = true; }                     // changed meanwhile, it still holds the key
      if (mine !== seq) return;
      if (e.code === "secret") { answer = {secret: true}; sent = now; } else { oops(e); resend(e, "box", now); }
    }
    idle();
  }
  /* The same again, for another project or in another language: nothing that was picked is lost. */
  function again(more) {
    if (answer?.plan) return replan(answer.wish, more);
    const kept = beside;
    plan({...sent, ...more});
    if (Object.keys(kept).length) later.unshift(() => choose(kept));
  }
  function reset() { seq++; answer = sent = null; pick = {}; own = open.pick = test.open = false; busy = acting; later = []; beside = {}; }
  async function start(first) {
    const mine = seq;
    let p = answer;
    if (waiting("box")) return;
    const moved = own && inside() !== p.project;
    if (moved || attached("box").attached?.join() !== sent.attached?.join()) { toast(t("e_replan")); return again(moved ? where() : undefined); }       // not what was planned
    const used = [...bag("box")];
    const mail = onItsWay.box = {say: sent.text};
    busy = true; draw();
    try {
      if (first && !p.wish.tell_first) {
        const same = x => JSON.stringify([x.plan?.by, x.plan?.same_as, x.project, x.plan?.tests?.state, x.plan?.tests?.cmd, x.plan?.tests?.means, x.plan?.tests?.ask?.options?.[0]?.key]);
        const next = await call("plan", {text: sent.text, project: p.project, wish: {...p.wish, tell_first: true}, attached: sent.attached, ...flag(sent.text)});
        if (mine !== seq) throw fail("changed");        // nothing was started: it is said below
        answer = next;
        if (same(next) !== same(p)) return idle();        // not what was shown: show it first
        p = next;
      }
      const {done} = await write("start", {plan: p.plan.id});
      if (!queued.length) bags.box = bag("box").filter(f => !used.includes(f));          // each of them gets the files
      let next = false;
      if (mine === seq) { keepProject(); reset(); next = queued.length > 0; nextPart(); }
      else if (onItsWay.box === mail && holds(mail, $("say").value)) {      // the rest is the next job: what was planned with the sent words is over, what was clicked is not
        const kept = beside;
        seq++; answer = sent = null; busy = acting; beside = part = {};
        if (Object.keys(kept).length) later.unshift(() => choose(kept));
        $("say").value = $("say").value.slice(mail.say.length);
        if (!acting) idle();
      }
      draw();
      await took(done);
      if (next) toast(t("rest_now"));
    } catch (e) {
      if (mine !== seq) {                                                      // the text has changed since: it is still said
        if (onItsWay.box !== mail || !holds(mail, $("say").value)) { setAside(e, mail.say); toast(aside.at(-1).why); draw(); }
        else toast(UNSURE.includes(e.code) ? t("aside_maybe") : t("e_start", {why: why(e)}));
        return load();                         // whether it is there after all
      }
      busy = false;
      if (e.code === "changed") { toast(t("e_replan")); return replan(p.wish); }
      resend(e, "box", sent);
      if (UNSURE.includes(e.code)) part = {};          // it may be on its way: the whole sentence would ask for it again
      later = [];                              // perhaps it did start: what was clicked meanwhile makes no second one, and the lists tell
      oops(e);
      idle();
      load();
    }
  }
  function costs(p) {
    if (p.cost?.usd == null) return t(has("cost_" + p.why_cost) ? "cost_" + p.why_cost : "cost_unsure", {who: name(p.by?.agent)});
    return p.cost_low == null ? t("cost", {n: usd(p.cost.usd)}) : t("cost_earlier", {low: usd(p.cost_low), high: usd(p.cost_high), runs: p.cost_runs});
  }
  /* Nothing of a divided sentence went out yet: it stands there again as it was. Later on, what is left stays listed. */
  function dismissPlan() {
    keepProject(); reset();
    if (part.text && $("say").value === part.text) {
      pick = part.pick; sameProject();
      if (part.whole) { $("say").value = part.whole; queued = queued.slice(part.n); part = {}; }
    }
    draw(); $("say").focus();
  }
  function nextPart() {
    part = queued.shift() || {}; $("say").value = part.text || ""; pick = part.pick || {}; sameProject();
    if (part.secret) keyed.add("box");
  }
  /* The project is picked by hand for the part in the box; while it is the first one, for the others of its sentence too. */
  function keepProject() {
    if (own && part.text && $("say").value === part.text) for (const x of [part, ...queued.slice(0, part.n || 0)]) Object.assign(x, {at: inside(), own});
  }
  const sameProject = () => { if (part.at) { own = !!part.own; $("project").value = wanted = part.at; } };
  const othersLeft = () => queued.length > 0 && !answer?.plan && (!!answer || !sent && !busy);
  const leftCard = () => h("section.card", queued.map(x => h("p.note", t("rest_waits", {t: x.text}))), h("div.acts", !$("say").value.trim() && h("button.primary", {"data-f": "restnext", onclick: () => { reset(); nextPart(); draw(); $("say").focus(); }}, t("rest_next")),
    h("button.quiet", {"data-f": "restdrop", onclick: () => { queued = []; part = {}; draw(); $("say").focus(); }}, t("rest_drop"))));
  /* The command that tests the project (`tests` of the plan). It is shown as it is, and runs only after the person's click. */
  const test = {open: false, text: ""};      // another one is being picked or written
  async function testWith(more) {
    if (busy || !answer?.plan?.tests?.ask) return;
    try { if (await act("answer", {need: answer.plan.tests.ask.id, ...more})) Object.assign(test, {open: false, text: ""}); }
    catch { return toast(t("e_secret")); }
    if (answer?.plan) await replan(answer.wish);   // what was shown, was shown without it
    if (document.activeElement === document.body) testFocus("testmore", "testuse", "testown", "start");
  }
  const testFocus = (...names) => names.map(f => document.querySelector(`#reply [data-f=${f}]`)).find(Boolean)?.focus({preventScroll: true});
  function testBox(x, first) {
    if (!x) return null;
    const ask = x.ask, set = x.state === "agreed", none = x.state === "none", rest = (ask?.options || []).slice(set || none ? 0 : 1), wide = test.open || none;
    const own = wide && ask && h("input", {type: "text", "data-f": "testown", "aria-label": t("test_own"), placeholder: t("test_own"), maxlength: 400, value: test.text, spellcheck: "false", autocomplete: "off", oninput: () => { test.text = own.value; },
      onkeydown: e => { if (e.key === "Escape" && test.open) { e.preventDefault(); e.stopPropagation(); more(); } else if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); use(); } }});
    const use = () => own.value.trim() ? testWith({say: own.value.trim()}) : own.focus(), more = () => { test.open = !test.open; draw(); testFocus(test.open ? "testown" : "testmore"); };
    return h("div.test", {"data-f": "test", class: x.state === "changed" ? "warm" : ""}, h("p", set ? t(first ? "test_will_later" : "test_will") : ask?.ask || t(none ? "test_none" : "test_not_yet"), set && [zh() ? "" : " ", h("code", x.cmd)]), !set && x.cmd && h("p", h("code", x.cmd)),
      x.means && h("p.small", t("test_means"), h("span.means", x.means)), x.files?.length > 0 && h("p.small", t("test_files", {f: x.files.join(zh() ? "、" : ", ")})), x.all_scripts && h("p.small", t("test_all")), x.moved?.length > 0 && h("p.small", h("b", t("test_moved", {f: x.moved.join(zh() ? "、" : ", ")}))), !set && x.where && h("p.small", t("test_where", {f: x.where})), !ask && !set && h("p.small", t("test_yours")),
      ask && h("div.acts", !set && !none && h("button", {"data-f": "testuse", "data-busy": "", onclick: () => testWith({option: ask.options[0].key})}, t(x.state === "changed" ? "test_again" : "test_use")),
        !none && h("button.quiet", {"data-f": "testmore", "aria-expanded": String(test.open), onclick: more}, t(test.open ? "cancel" : "test_other"))),
      wide && ask && h("div.opts", rest.map((o, i) => h("button", {"data-f": "test" + i, "data-busy": "", onclick: () => testWith({option: o.key})}, o.say)), h("div.own", own, h("button", {"data-f": "testsave", "data-busy": "", onclick: use}, t("test_save")))));
  }
  function planCard({plan: p, wish: w}) {
    const who = (x, label, part) => h("button.link", {"data-f": label, "aria-label": t(label, {who: name(x.agent)}), onclick: () => openPick(true, part)}, name(x.agent) + (x.model ? " " + x.model : ""));
    const notes = n => p.notes.includes(n), sp = zh() ? "" : " ", reads = p.mode === "read", first = notes("says_first"), twice = p.same_as;
    const rev = p.reviewer ? t("rev_line", {who: "\u0000", why: word("rev_", p.why_review)}).split("\u0000") : null, because = word("why_", p.why);
    const touch = t(reads ? "touch_read" : p.can_undo === "yes" ? "touch_undo" : p.can_undo === "no" ? "touch_no_undo" : "touch_unsure", {p: "\u0000"}).split("\u0000");
    const also = [w.not_these?.length > 0 && t("without", {who: w.not_these.map(name).join(zh() ? "、" : ", ")}), w.pace && word("pace_", w.pace)].filter(Boolean);
    return h("section.card", h("p.task", h("b", t("heard")), w.task), h("p.line", p.by ? who(p.by, "change_who", "to") : t("unsure"), " ", t(reads ? "looks" : "does"), zh() ? `（${because}）。` : ` (${because}).`, sp,
        rev ? [rev[0], who(p.reviewer, "change_rev", "reviewer"), rev[1]] : reads ? "" : word("rev_none_", p.why_review), sp,
        touch[0], touch.length > 1 && [h("b", p.project.name), touch[1]], !reads && p.why_review !== "no_check" && [sp, p.tests ? p.tests.state !== "agreed" && t("no_test_" + p.tests.state) : t(p.check ? "will_test" : "no_test")]),
      also.length > 0 && h("p.small", also.join(zh() ? "；" : "; ") + (zh() ? "。" : ".")), h("p.small", costs(p), p.cost?.unpriced > 0 && " " + t("unpriced", {n: p.cost.unpriced})),
      queued.map(x => h("p.note", t("rest_later", {t: x.text}))),
      p.notes.filter(n => !["no_undo", "cost_unknown"].includes(n)).map(n => h("p.note", has("n_" + n) ? t("n_" + n) : n)), testBox(p.tests, first),
      h("div.acts", twice && h("button.primary", {"data-f": "same", onclick: () => show(twice)}, t("see_same")),
        h("button", {class: twice ? "" : "primary", "data-f": "start", "data-busy": "", onclick: () => busy || start(false)}, t(twice ? "once_more" : first ? "tell_first" : "start")),
        !w.tell_first && !reads && !twice && h("button", {"data-f": "first", "data-busy": "", onclick: () => busy || start(true)}, t("tell_first")),
        reads && !first && h("button", {"data-f": "write", "data-busy": "", onclick: () => busy || choose({mode: "write"})}, t("let_change")),
        h("button.quiet", {"data-f": "never", onclick: dismissPlan}, t("never"))));
  }
  const option = (o, i, click) => h("div", h("button", {class: o.recommended ? "primary" : "", "data-f": "o" + i, "data-busy": "", onclick: () => busy || click(o)}, o.say + (o.recommended ? (zh() ? `（${t("suggested")}）` : ` (${t("suggested")})`) : "")));
  function askCard(q) {
    const take = o => {
      const [, what, id] = /^\d+\/(part|job|leave)(?::(.*))?$/.exec(o.key) || [];
      if (what === "leave") return dismissPlan();
      if (what === "job") return goOn(id, o.text);
      if (what !== "part") return replan(answer.wish, {picked: o.key});
      const {to, ...clicked} = {...pick, ...beside};                       // each part names who does it, the rest that was clicked counts for all
      const oneOf = text => ({text, pick: o.who ? clicked : {...clicked, ...(to && {to})}, at: inside(), own});
      part = {...oneOf(o.text), whole: $("say").value, n: o.then.length};
      answer = sent = null; pick = part.pick; queued = [...o.then.map(oneOf), ...queued]; $("say").value = o.text;          // a job of its own, asked for in these words
      return plan();
    };
    return h("section.card.ask", asks(q, q.options.length > 0), h("div.acts", q.options.map((o, i) => option(o, i, take))));
  }
  /* A job that is there goes on: what else was said stands in its form, to be looked at and sent. */
  async function goOn(id, words) {
    const said = $("say").value, k = formKey({job: id, kind: "go_on"});
    busy = true; draw();
    try { await show(id); } finally { idle(); }
    if (jobId !== id || !job) return;
    if (!job.job.can.includes("go_on") || locked(k)) return toast(t("go_on_not"));
    if (words) drafts[k] = drafts[k] ? drafts[k] + "\n" + words : words;
    if (bag("box").length) { bags[k] = [...bag(k), ...bag("box")]; bags.box = []; }
    if ($("say").value === said) { reset(); $("say").value = ""; }              // else something new was written meanwhile
    form = null; openForm(job, "go_on");
  }
  const secretCard = () => h("section.card.ask", h("p.line", t("e_secret")), h("div.acts", h("button", {"data-f": "takeout", onclick: () => { answer = sent = null; draw(); $("say").focus(); }}, t("take_out")),
    h("button.quiet", {"data-f": "notsecret", "data-busy": "", onclick: () => { if (busy) return; cleared = $("say").value; plan(sent); }}, t("not_secret"))));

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
    const typing = $("say").value || form && (drafts[formKey(form)] || document.activeElement === $("words"));              // something else is being written: it is not left for this one
    if (done.job && !stay && !typing && jobId !== done.job.id) await show(done.job.id); else draw();
  }

  /* ---- the list */
  function ago(ts) {
    const m = Math.floor((clock() - ts) / 60);
    return m < 1 ? t("now") : m < 60 ? t("ago_m", {n: m}) : m < 1440 ? t("ago_h", {n: Math.floor(m / 60)}) : t("ago_d", {n: Math.floor(m / 1440)});
  }
  /* When it ended; of one at work, when it last moved; else since when it waits, or when it began. `changed_at` alone will not do: a new version of ccx may notice a change in every job. */
  const age = (j, at = j.ended_at || j.state === "running" && j.changed_at || data.needs.find(n => n.id === j.need)?.since || j.started_at) => at && ago(at);
  const LANES = [["needs_you", "needs"], ["doing", "doing"], ["reviewing", "reviewing"], ["", "broken"], ["ended", "done"]];
  const ODD = ["partial", "blocked", "failed", "check_failed", "review_found_problems", "interrupted", "not_started", "needs_the_person", "unreadable"];        // it ended, and not with a result to accept as it is
  /* A lane this page does not know is not "finished", nor is what stopped or went wrong before somebody took it or undid it. */
  const lane = j => j.lane === "ended" && !j.taken && !j.undone && (j.state === "stopped" || ODD.includes(j.state)) ? "broken" : LANES.find(l => l[0] && l[0] === j.lane)?.[1] || "unsure";
  /* One that only looked has nothing to check but its word: that is no lack. */
  const proof = j => j.mode === "read" && j.proof === "own_word" ? "read_only" : j.proof, sure = j => ["reviewed", "read_only"].includes(proof(j));
  const inReview = j => j.lane === "reviewing" && !!j.reviewer && j.check !== "not_yet";       // before that ccx runs the check
  const dot = j => h("span.dot", {class: j.state === "stopped" ? "stopped" : lane(j) === "broken" || lane(j) === "done" && !sure(j) ? "unsure" : lane(j), "aria-hidden": "true"});
  const moved = j => j.moved && t(j.moved.named ? "moved_named" : "moved", {a: name(j.moved.from.agent), b: name(j.moved.to.agent)}) + (j.moved.why ? (zh() ? `（${j.moved.why}）` : ` (${j.moved.why})`) : "");
  const copied = j => j.mode === "write" && j.in_folder === "no" && j.files !== 0 && !j.taken && !j.undone;
  const stopSay = j => t(inReview(j) ? "stopping_review" : "stopping");
  const closed = j => j.undone ? t("undone") : word("taken_", j.taken);
  function row(j) {
    const g = lane(j), need = data.needs.find(n => n.id === j.need);
    const sub = g === "needs" ? need?.ask : j.stopping ? stopSay(j) : g === "doing" ? j.step : g === "reviewing" && j.state === "running" ? [inReview(j) && t("rev_by", {who: name(j.reviewer.agent)}), j.step].filter(Boolean).join(colon())
      : [j.state === "stopped" ? h("span.tag", t("stopped")) : j.undone || j.taken ? h("span", closed(j)) : ODD.includes(j.state) ? h("span.tag.warm", word("state_", j.state)) : h("span.tag", {class: j.proof === "reviewed" ? "good" : sure(j) ? "" : j.proof === "failed" ? "bad" : "warm"}, word("proof_", proof(j)) + (j.proof === "reviewed" && ["missing", "broken"].includes(j.check) ? t("no_tests_short") : j.proof === "reviewed" && j.check === "unconfirmed" ? t("tests_unsure_short") : "")), j.moved && h("span", moved(j)), copied(j) && h("span", t("in_copy_short"))];
    return h("li", h("button.item", {class: j.taken || j.undone ? "closed" : "", "data-f": j.id, "aria-current": String(j.id === jobId), onclick: () => show(j.id)}, dot(j), h("b", j.title),
      h("span.side", [j.by && name(j.by.agent), place(j.project), age(j)].filter(Boolean).join(" · ")), h("span.sub", sub)));
  }
  /* What can be answered here is, with one of its options or in words; for the rest `yourself` says what to do, a line to type in backticks. */
  const asks = (n, can = n.in_words || n.options?.length) => [h("p.line", n.ask), n.why && h("p.small", n.why), (!can || onlyNo(n)) && n.yourself && h("p.small", n.yourself.split("`").map((x, i) => i % 2 ? h("code", x) : x))];
  /* A request to change files: here it can always be turned down, and allowed only where nothing has to be typed for that. */
  const lets = n => n?.kind === "only_you" && !!n.options?.some(o => o.key === "write"), onlyNo = n => n.kind === "only_you" && n.options?.length > 0 && !lets(n);
  const replies = (n, write) => h("div.opts", (n.options || []).map((o, i) => option(o, n.id + i, () => act("answer", {need: n.id, option: o.key}))), n.in_words && h("button.primary", {"data-f": "own" + n.id, onclick: write}, t("answer_own")));
  const loose = n => h("li.card.ask", asks(n), replies(n, () => { opening = jobId = job = null; form = {job: n.id, kind: "answer", need: n.id, loose: n}; draw(); $("words").focus(); }));
  function list() {
    const running = data.jobs.filter(j => j.state === "running"), places = [...new Set(running.map(j => j.project))], alone = data.needs.filter(n => !data.jobs.some(j => j.need === n.id));
    const odd = data.unread?.length > 0 && h("p.note", t("unread"));
    if (!data.jobs.length && !alone.length) return odd || h("p.small", t("none_yet"));
    return [odd, [...LANES, ["", "unsure"]].map(([l, g]) => {
      const rows = data.jobs.filter(j => lane(j) === g), own = g === "needs" ? alone : [];
      const first = rows.length > 0 && g === (running.some(j => lane(j) === "doing") ? "doing" : "reviewing") && running.length;
      return rows.length + own.length > 0 && h("section", {class: g}, h("div.grouphead", h("h2", t("g_" + g)), h("span.count", g === "needs" ? String(rows.length + own.length) : ["done", "broken"].includes(g) ? rows.length + (data.more ? "+" : "") : String(data.counts?.[l] ?? rows.length)),
        first && places.length > 1 && places.map(p => h("button.quiet", {"data-f": "stop" + p, onclick: () => stopMany({project: p})}, t("stop_project", {p: place(p)}))),
        first && h("button.quiet", {"data-f": "stopall", onclick: () => stopMany({all: true})}, t("stop_all"))), h("ul.jobs", own.map(loose), rows.map(row)));
    }), data.more && limit < 200 && h("button.quiet", {"data-f": "older", onclick: () => { limit = Math.min(limit + 30, 200); load(); }}, t("older"))];
  }
  function stoppedSay(r) {
    const n = r.stopped.length, m = r.stopping.length;
    return [n && t("t_stopped", {n}), m && t("t_stopping", {n: m}), !n && !m && !r.failed.length && t("t_none"), ...r.failed.map(f => [f.why, f.yourself].filter(Boolean).join(" "))].filter(Boolean).join(" ");
  }
  async function stopMany(what) { try { toast(stoppedSay(await write("stop", what))); } catch (e) { oops(e); } load(); }

  /* ---- one job. Every button is about the job that is shown, also while another one is being fetched. */
  async function show(id) {
    // Keep polling the displayed job until the new one arrives. Escape can discard just this request.
    const mine = opening = {id};
    try {
      let j;
      do {
        mine.changed = false;
        j = await call("job", {id});
        if (mine !== opening) return;
      } while (mine.changed);   // a poll saw this job change while its detail was on the way
      jobId = id;
      if (job?.job.id !== id || (j.job.changed_at || 0) >= (job.job.changed_at || 0)) job = j;       // the list may have brought a newer one meanwhile
      form = null;
    } catch (e) {
      // A failed switch must not detach a draft from the job still on screen.
      if (mine === opening) { opening = null; oops(e); }
      return;
    }
    opening = null;
    draw();
    if (jobId) { $("job").scrollTop = 0; $("job").focus({preventScroll: true}); if (innerWidth <= 1000) scrollTo(0, 0); }
  }
  function hide() { const was = jobId; opening = jobId = job = form = null; draw(); [...$("jobs").querySelectorAll("[data-f]")].find(n => n.dataset.f === was)?.focus(); }
  /* What was sent from a box last, by its key; what was written in it since: what was added, or all of it where the sent words are not there.
     anew: the box was emptied since, or all that was sent was put over: what is in it now is new, however it begins. */
  const onItsWay = {};
  const holds = (mail, w) => !mail.anew && w.startsWith(mail.say), addedTo = (k, w) => holds(onItsWay[k], w) ? w.slice(onItsWay[k].say.length) : w;
  const changing = (k, box) => { if (onItsWay[k] && !box.selectionStart && box.selectionEnd >= onItsWay[k].say.length) onItsWay[k].anew = true; };
  const typed = (k, box) => { if (onItsWay[k] && !box.value) onItsWay[k].anew = true; };
  /* Words that did not get there, when their box holds others by now: in sight until the person puts them away. */
  let aside = [];
  function setAside(e, say) { if (say.trim()) aside = [...aside, {why: UNSURE.includes(e.code) ? t("aside_maybe") : t("aside_no", {why: why(e)}), say, secret: e.code === "secret"}]; }
  const asideView = () => aside.map((x, i) => h("section.card", h("p.line", x.why), h("pre", x.say), h("div.acts", h("button.quiet", {"data-f": "aside" + i, onclick: () => { aside = aside.filter(y => y !== x); draw(); }}, t("put_away")))));
  let arrived = null;              // what a form sent and ccx took, until the form lets go of it: not to be put away as unsent
  async function act(name, body, files) {
    if (busy) return false;
    busy = acting = true; draw();
    let ok = false;
    try {
      const out = await write(name, body);
      ok = true;
      if (files) arrived = {k: files, say: body.say || "", ids: body.attached || []};
      if (name === "stop") { ok = !out.failed.length; const s = stoppedSay(out); if (out.failed.length) toast(s); await load(); } else await took(out.done, true);
    } catch (e) { if (files && !holds(onItsWay[files], drafts[files] || "")) setAside(e, onItsWay[files].say); if (e.code === "secret") { acting = false; idle(); throw e; } if (name === "answer" && UNSURE.includes(e.code)) maybe[body.need] = true; oops(e); resend(e, files, body); await load(); }
    acting = false; idle();
    return ok;
  }
  function closeForm() {
    const was = form?.loose && "own" + form.need;
    form = null; draw();
    if (!was) $("job").focus({preventScroll: true}); else ([...$("jobs").querySelectorAll("[data-f]")].find(n => n.dataset.f === was) || $("say")).focus({preventScroll: true});
  }
  /* What is being written stays in a part of its own that nothing redraws, and is kept when the form is closed. */
  const formKey = f => f.job + " " + f.kind;
  /* An answer that is on its way: a question without a job has no "say more" to keep what comes meanwhile, so nothing does. */
  const locked = k => k === sending && !!form?.loose && formKey(form) === k;
  function openForm(j, kind, quiet) { form = {job: j.job.id, kind, need: j.job.need, seen: j.job.rev, by: j.job.by?.agent, half: j.job.state === "stopped"}; draw(); if (!quiet) $("words").focus(); }
  async function sendForm(sure) {
    const f = form, box = $("words"), say = box.value;
    const bare = !say.trim() && (bag(formKey(f)).length > 0 || !f.to && !f.half);            // to go on as before needs no words
    if (bare || say.length > TEXT_MAX) { toast(t(!bare ? "e_too_long" : f.kind === "answer" ? "e_no_answer" : "e_empty")); return box.focus(); }
    const k = formKey(f), used = [...bag(k)], still = () => form && formKey(form) === k;        // it may have been closed and opened again
    if (busy || waiting(k)) return;
    sending = k; onItsWay[k] = {say}; box.readOnly = locked(k);
    try {
      const clear = {...attached(formKey(f)), ...(sure === true && {not_secret: true})};
      const ok = f.kind === "answer" ? await act("answer", {need: f.need, say, ...clear}, k) : await act("go_on", {job: f.job, say: say.trim() ? say : undefined, seen: f.seen, to: f.to && {agent: f.to}, ...clear}, k);
      if (!ok) { f.seen = job?.job.id === f.job ? job.job.rev : f.seen; return; }
      await composed();
      // what was added or written meanwhile stays, for "say more": the question it was typed under is answered
      const on = formKey({...f, kind: "go_on"}), more = bag(k).filter(x => !used.includes(x)), words = addedTo(k, drafts[k] || "");
      bags[k] = []; drafts[k] = ""; keyed.delete(k);
      bags[on] = [...bag(on), ...more]; drafts[on] = (drafts[on] || "") + words;
      if (more.length || words) toast(t("left_over"));
      if (still()) closeForm();
    } catch {
      if (!holds(onItsWay[k], drafts[k] || "")) return;            // it was those words, not the ones in the box now
      keyed.add(k); if (still()) { form.secret = true; draw(); $("words").focus(); } else toast(t("e_secret"));
    }
    finally { sending = arrived = null; if (form) { draw(); $("words").readOnly = false; } }
  }
  /* The question that is being answered was answered elsewhere meanwhile, or asks something else by now. */
  const settled = () => form?.kind === "answer" && sending !== formKey(form) && !data.needs.some(n => n.id === form.need);
  function formView() {
    delete drawn.formFiles;
    const f = form, box = h("textarea", {id: "words", "data-f": "words", onbeforeinput: () => changing(formKey(f), box),
      oninput: () => { drafts[formKey(f)] = box.value; typed(formKey(f), box); if (!box.value) keyed.delete(formKey(f)); }});
    box.value = drafts[formKey(f)] || ""; box.readOnly = locked(formKey(f));
    const next = f.kind === "go_on" && h("label.next", t("next_who"), " ", h("select", {id: "next", "data-f": "next", onchange: e => { f.to = e.target.value; }}, h("option", {value: ""}, t("next_same", {who: name(f.by)})),
      here().filter(a => a.agent !== f.by).map(a => h("option", {value: a.agent, selected: a.agent === f.to}, name(a.agent)))));
    return h("div", h("label", {for: "words"}, h("h3", t(f.kind === "answer" ? "answer_own" : "more_label"))), box, h("div", {id: "formFiles"}), settled() && h("p.note", t(maybe[f.need] ? "answered_maybe" : "answered")), next, f.secret && h("p.note", t("e_secret"), " ", h("button.link", {"data-f": "notsecret", onclick: () => sendForm(true)}, t("not_secret"))),
      h("div.acts", !settled() && h("button.primary", {"data-f": "sendform", "data-busy": "", onclick: () => sendForm()}, t(f.kind === "answer" ? "answer_send" : "more_send")), h("button.quiet", {"data-f": "clip", onclick: () => pickFiles(formKey(f))}, t("attach")), h("button.quiet", {"data-f": "closeform", onclick: closeForm}, t("cancel"))));
  }
  function way(j) {
    const read = j.mode === "read", steps = [t(read ? "w_look" : j.check === "missing" ? "w_only" : "w_do", {who: name(j.by?.agent)}), j.reviewer && t("w_review", {who: name(j.reviewer.agent)}), t("w_done")].filter(Boolean), here = inReview(j) ? 1 : 0;
    return h("ol.way", steps.map((label, i) => h("li", {class: i === here ? "now" : "", "aria-current": i === here ? "step" : null}, h("span.dot", {class: i < here ? "done" : i === here ? "doing" : "", "aria-hidden": "true"}), label, i === here && (j.stopping || j.step) && h("small", j.stopping ? stopSay(j) : j.step))));
  }
  /* Does its button take files that it changed? Then the page says how sure they are, whatever else it waits for. */
  const takes = j => j.can.includes("accept") && (j.mode !== "read" || ["no", "unknown"].includes(j.in_folder)),
    unseen = j => j.proof === "not_reviewed" || (j.proof === "not_tested" || j.proof === "unfinished" && j.mode !== "read") && !["passed", "skipped"].includes(j.review);
  // Older replies use "skipped" for both an explicit policy skip and no review record.
  function unknownSkip(d) {
    return d.job.mode === "write" && d.job.review === "skipped" && d.review_gap == null && d.acceptance_hint == null;
  }
  function needsCheck(d) {
    const j = d.job;
    const incomplete = unknownSkip(d) || (d.acceptance_hint != null && d.acceptance_hint !== "ready");
    // The two other pages go by these two alone. Its button then still says that nobody reviewed it. This page has the
    // whole job in one place: what an earlier round was found to have and nobody looked at again counts here too, and so
    // does a later round that ended with a question.
    const enough = d.acceptance_hint === "ready" && d.review_gap === false;
    return takes(j) && (incomplete || d.review_gap || j.check !== "passed" || !["reviewed", "own_word", enough && "not_reviewed"].includes(j.proof) ||
      !["passed", "skipped", enough && "missing"].includes(j.review) || ODD.includes(j.state) || (d.findings || []).some(f => f.fixed !== "yes"));
  }
  const onlyAsks = d => d.job.can.includes("answer") && d.job.check === "passed" && d.acceptance_hint === "ready" && d.review_gap === false && !(d.findings || []).some(f => f.fixed !== "yes");
  function buttons(j, exception) {
    const id = j.id, can = a => j.can.includes(a), b = (f, label, click, cls = "") => h("button" + cls, {"data-f": f, "data-busy": "", onclick: click}, t(label));
    const waits = data.needs.find(n => n.id === j.need)?.kind === "out_of_quota", seen = {job: id, seen: j.rev}, over = !waits && !["stopped", "interrupted", "not_started"].includes(j.state);
    const label = !takes(j) ? "got_it" : unseen(j) ? "accept_unreviewed" : exception ? "accept_anyway" : "accept";
    const accept = can("accept") && b("accept", label, () => act("accept", {...seen, ok: true}), exception || can("answer") || !over ? "" : ".primary");       // its question, or going on, comes first
    const more = can("go_on") && [!over && b("goon", "go_on", () => act("go_on", seen), ".primary"),
      b("more", over ? "more" : "go_on_say", () => openForm(job, "go_on"), exception && over && !can("answer") ? ".primary" : "")];
    return [...(exception ? [more, accept] : [accept, more]),
      can("go_on") && (over || j.state === "not_started") && j.mode === "read" && !lets(data.needs.find(n => n.id === j.need)) && b("change", "now_change", () => act("go_on", {...seen, mode: "write"})),
      can("undo") && b("undo", "undo", () => act("undo", seen)), can("bring_back") && b("restore", "restore", () => act("undo", {...seen, back: true})), can("stop") && !j.stopping && [b("stop", "stop", () => act("stop", {job: id})), b("stopsay", "stop_say", async () => { if (await act("stop", {job: id})) { halted = id; draw(); } })]].filter(Boolean);
  }
  const event = e => h("li", h("b", word("step_", e.what)), " ", [e.by ? name(e.by.agent) : word("by_", e.who), e.at && when(e.at)].filter(Boolean).join(" · "), e.say && [colon(), e.say], e.ok === false && [" ", h("span.tag.bad", t("not_ok"))]);
  const heed = d => d.heed && h("div.proof.warm", d.heed.split("\n").map(x => h("div", x)));
  function result(d) {
    const j = d.job, tone = j.proof === "reviewed" ? "good" : j.proof === "failed" ? "bad" : "warm", found = d.findings || [], looked = ["passed", "issues", "not_independent", "part"].includes(j.review);
    const review = j.mode === "write" && j.review === "skipped" && d.review_gap && [null, undefined, "small"].includes(d.why_review)      // no reason is known
      ? t("review_unrecorded")
      : d.reviewer_said ? (j.reviewer ? name(j.reviewer.agent) + colon() : "") + d.reviewer_said : looked ? word("review_", j.review) : d.why_review && j.proof !== "not_reviewed" ? word("no_rev_", d.why_review) + (["small", "if_big"].includes(d.why_review) && j.check !== "unconfirmed" && !(j.check === "missing" && d.reached) ? (zh() ? "" : " ") + t(j.check === "missing" ? "not_tested" : "only_tested") : "") : "";
    return [(ODD.includes(j.state) || d.problem) && h("div.proof.bad", ODD.includes(j.state) && h("b", word("state_", j.state)), d.problem), proof(j) !== "read_only" && h("div.proof", {class: tone}, h("b", word("proof_", j.proof)), j.proof_why), heed(d),
      d.said && h("div", h("h3", t("said", {who: name(j.by?.agent)})), h("p", d.said)),
      j.mode !== "read" && !["not_yet", "read_only"].includes(proof(j)) && h("div", {"data-f": "tests"}, h("h3", t("tests")), !(j.check === "missing" && d.reached) && h("p", word("check_", j.check), d.check_ran && [" ", h("code", d.check_ran)]), d.reached && h("p", word("reached_", d.reached))),
      proof(j) !== "read_only" && (review || found.length > 0) && h("div", h("h3", t("review")), review && h("p", review), found.length > 0 && h("ul", found.map(f => h("li", (f.fixed === "yes" ? t("fixed") : f.fixed === "no" ? t("not_fixed") : t("unsure")) + colon() + f.say)))),
      d.files?.length > 0 && h("ul.files", d.files.map(f => h("li", f.path))),
      d.views?.length > 0 && h("div", h("h3", t("views")), d.views.map(v => h("p", name(v.by) + colon() + (v.say || t(v.ok ? "view_ok" : "view_no"))))),
      j.undone ? h("p", t(j.as_before ? "undone_line" : "undone_text"), j.can.includes("bring_back") && (zh() ? "" : " ") + t("undone_back")) : j.can.includes("bring_back") ? h("p", t("undone_part")) : j.taken && !takes(j) ? h("p", closed(j) + (zh() ? "。" : ".")) : j.in_folder === "no" && h("p", t("in_copy"))];
  }
  function needCard(n, j) {
    return h("section.card.ask", asks(n, j.can.includes("answer")),
      j.can.includes("answer") && !form && replies(n, () => openForm(job, "answer")),
      ["answer", "accept"].every(a => j.can.includes(a)) && h("p.small", t("accept_leaves")), n.meanwhile && h("p.small", t("meanwhile", {t: n.meanwhile})));
  }
  const jobHead = (title, close) => h("div.jobhead", h("h2", title), h("button.quiet", {"data-f": "close", onclick: close}, t(innerWidth <= 1000 ? "back" : "close")));
  function jobTop() {
    const j = job.job, need = j.need && data.needs.find(n => n.id === j.need), over = !j.need && !["running", "stopped", "needs_the_person"].includes(j.state);
    const exception = needsCheck(job), acts = buttons(j, exception);
    return [jobHead(j.title, hide),
      h("p.small", [j.by && [name(j.by.agent), j.by.model].filter(Boolean).join(" "), place(j.project), age(j)].filter(Boolean).join(" · "), j.moved && [h("br"), moved(j)]),
      job.asked && job.asked !== j.title && h("div.mine", job.asked),
      need && needCard(need, j), j.state === "running" && h("div", h("h3", t("so_far")), way(j)), j.state === "stopped" && h("p", t("stopped_line")), over || takes(j) ? result(job) : heed(job),
      exception && !form && h("p.proof.warm",
        onlyAsks(job) ? t("before_question") : [t(unknownSkip(job) ? "before_unknown_skip" : job.acceptance_hint === "coverage" ? "before_coverage" : job.acceptance_hint === "edited_tests" ? "before_edited_tests" : "before_override"), " ", t(j.in_folder === "yes" ? "override_here" : "override_files")]),
      confirm && confirm.job === j.id ? confirmCard(confirm) : !form && acts.length > 0 && h("div.acts", acts)];
  }
  /* A long text of the job as it is, a part at a time; which there are the interface says when asked. */
  let raw = null;
  async function read(what, from) {
    const id = jobId, rev = job.job.rev, before = from ? raw.text : "";
    const mine = raw = {id, rev, what, text: before}; draw();
    let got;
    try { got = await call("text", {id, what, ...(from && {from})}); } catch (e) { got = {text: before, none: why(e)}; }
    if (raw !== mine) return;
    raw = {id, rev, what, text: before + (got.none ? "" : got.text), next: got.next, none: got.none || (before + got.text ? null : t("raw_none"))}; draw();
  }
  function rawView() {
    const mine = raw?.id === jobId && raw.rev === job.job.rev ? raw : null, line = l => /^[+-](?![+-]{2} )/.test(l) ? h(l[0] === "+" ? "span.plus" : "span.minus", l + "\n") : l + "\n";
    return [h("div.chips", ["diff", "answer", "check", "review"].map(w => h("button", {"data-f": "raw-" + w, "aria-pressed": String(mine?.what === w), onclick: () => read(w)}, t("raw_" + w)))),
      mine?.text && h("pre", {tabindex: "0"}, mine.what === "diff" ? mine.text.split("\n").map(line) : mine.text), mine?.none && h("p.small", mine.none),
      mine?.next && h("button.quiet", {"data-f": "raw-more", onclick: () => read(mine.what, mine.next)}, t("raw_more"))];
  }
  function jobFoot() {
    const j = job.job, talk = job.sessions || [], fold = (f, label, inside) => h("details", {open: open[f], ontoggle: e => { open[f] = e.target.open; }}, h("summary", {"data-f": f}, t(label)), inside);
    return [(j.spent?.usd != null || j.spent?.unpriced > 0) && h("p.small", j.spent.usd == null ? t("cost_unsure") : t(j.lane === "ended" ? "spent_done" : "spent", {n: usd(j.spent.usd)}), j.spent.unpriced > 0 && " " + t("unpriced", {n: j.spent.unpriced})),
      job.steps?.length > 0 && fold("steps", "steps", h("ul.steps", job.steps.map(event))),
      job.job.state !== "running" && fold("raw", "raw", rawView()),
      talk.length > 0 && fold("talk", "talk", talk.map(s => h("p.small", t("talk_line", {who: name(s.agent)}), " ", h("code", s.id))))];
  }

  /* ---- drawing and asking again */
  const dark = () => root.dataset.theme === "dark";
  function draw() {
    root.lang = zh() ? "zh-CN" : "en"; document.title = t("title");
    $("lang").textContent = t("lang"); $("lang").title = t("lang_title"); $("over").textContent = t("over"); $("over").title = t("over_title"); $("theme").textContent = t(dark() ? "theme_light" : "theme_dark");
    if (!data) return;
    if (halted && halted === job?.job.id && !form && job.job.can.includes("go_on")) { halted = null; return openForm(job, "go_on", document.activeElement === $("say")); }
    if (halted !== jobId) halted = null;
    $("demo").textContent = t("demo"); $("demo").hidden = !data.made_up; $("over").hidden = data.made_up;
    $("hello").textContent = t("hello"); $("hello").hidden = data.jobs.length > 0; $("sayLabel").textContent = t("say_label"); $("say").placeholder = t("say_hint"); $("inWord").textContent = t("in"); $("clip").textContent = t("attach");
    $("send").textContent = t(busy ? "sending" : "send"); $("send").dataset.busy = "";
    const w = wish(), set = w.to || w.reviewer || w.no_review;
    $("who").textContent = set ? t("who_set", {who: [w.to ? name(w.to.agent) : t("auto"), w.no_review ? t("no_review") : w.reviewer && t("o_review", {who: name(w.reviewer.agent)})].filter(Boolean).join(zh() ? "，" : ", ")}) : t("who_auto");
    $("who").classList.toggle("set", !!set); $("who").setAttribute("aria-expanded", String(open.pick)); $("pick").hidden = !open.pick;
    put("project", data.projects.map(p => [p.id, p.name]), () => { const was = inside(); return data.projects.map(p => h("option", {value: p.id, selected: was ? p.id === was : !!p.here}, p.name)); });
    const minute = Math.floor(clock() / 60), stray = confirm && (!confirm.job || confirm.job !== job?.job.id);
    put("agents", [data.agents, data.spend, open.quota], agents);
    put("pick", [w, here().map(a => [a.agent, a.models])], picker);
    put("files", fileSign("box"), () => [filesView("box")]);
    put("aside", aside, asideView);
    put("reply", [answer, stray && confirm, test.open, othersLeft() && [queued, !$("say").value.trim()]], () => [stray && confirmCard(confirm), answer && (answer.secret ? secretCard() : answer.plan ? planCard(answer) : askCard(answer.ask)), othersLeft() && leftCard()]);
    put("jobs", [data.jobs, data.needs, data.unread, jobId, minute], list);
    $("main").classList.toggle("open", !!(job || form)); $("job").hidden = !job && !form;
    put("jobTop", [job, data.needs, form && formKey(form), confirm, minute, innerWidth <= 1000], () => job ? jobTop() : form ? [jobHead(form.loose.ask, closeForm), form.loose.why && h("p.small", form.loose.why)] : []);
    put("jobForm", form && [formKey(form), !!form.secret, settled()], () => form ? formView() : []);
    if (form) put("formFiles", fileSign(formKey(form)), () => [filesView(formKey(form))]);
    put("jobFoot", job && [job.job.spent, job.job.lane, job.job.state, job.job.rev, job.sessions, job.steps, raw], () => job ? jobFoot() : []);
    for (const n of document.querySelectorAll("[data-busy]")) n.setAttribute("aria-disabled", String(busy));
    if (document.hidden) putAway();                          // a browser may drop a page nobody looks at, without a word
  }
  let lost = 0;
  function offline(e) {
    lost = e ? lost || clock() : 0; $("offline").hidden = !e;
    if (e) $("offline").textContent = e.code === "cannot" && e.say || t(e.code === "ended" ? "ended" : e.code !== "net" || clock() - lost < 20 ? "offline" : "offline_long");
  }
  let loads = 0;
  async function load() {
    const mine = ++loads, id = jobId;
    try {
      const [next, one] = await Promise.all([call("look", {limit}), id && call("job", {id}).catch(e => { if (e.code !== "not_found") throw e; return null; })]);
      if (mine !== loads) return;                            // a later one is on its way
      const row = (index, target) => JSON.stringify(index?.jobs?.find(j => j.id === target));
      const changed = target => row(data, target) !== row(next, target);
      // A switch can finish before this poll (reload the newly displayed job) or after it (reread on arrival).
      if (jobId && jobId !== id && changed(jobId)) return load();
      if (opening && changed(opening.id)) opening.changed = true;
      data = {projects: [], agents: [], jobs: [], needs: [], ...next}; offline(null);
      if (id && id === jobId && (job || one)) {
        if (one) job = one;
        else {
          if (opening) jobId = job = form = null;     // losing the old job does not cancel the new one
          else hide();
          toast(t("e_not_found"));
        }
      }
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

  /* What was written and not sent outlives a reload of the page: it is put away as the page goes, in this tab only, and taken out
     again as it comes back. What looked like a key is not put away, and a file stays by the id ccx knows it by. */
  const LEFT = "ccx-chat-left";
  let left = null;                 // what was put away, until all of it is back
  try { left = JSON.parse(store(sessionStorage, LEFT)) || null; } catch { /* nothing there that can be read */ }
  if (left) {                      // what was written at once, the rest when ccx has said what there is
    if ($("say").value !== left.text) $("say").value = left.text + $("say").value;
    if (!left.planned) pick = left.wish; else if ($("say").value === left.text) sent = {text: left.text, wish: left.wish};
    wanted = left.project; own = left.own; queued = left.queued || []; part = left.part || {};
    Object.assign(drafts, Object.fromEntries(left.written)); Object.assign(unanswered, left.unanswered);
    aside = left.aside || [];
    for (const [k, l] of left.files) bags[k] = l.filter(f => f.id);
    lostFiles(left.files.flatMap(([, l]) => l.filter(f => !f.id)));
  }
  function putAway() {
    const mail = arrived, rest = (k, w) => k === mail?.k ? addedTo(k, w) : w;
    const files = Object.entries(bags).map(([k, l]) => [k, l.filter(f => k !== mail?.k || !mail.ids.includes(f.id)).map(f => ({name: f.name, size: f.size, id: f.id, sure: f.sure}))]).filter(([, l]) => l.length);
    const written = Object.entries(drafts).map(([k, w]) => [k, rest(k, w || "")]).filter(([k, w]) => w && !keyed.has(k)), text = keyed.has("box") ? "" : $("say").value;
    const asked = keyed.size ? {} : Object.fromEntries(Object.entries(unanswered).filter(([, u]) => Date.now() - u.at < AGAIN_MS));
    const {task, ...picked} = wish(), planned = !!(text && (answer?.plan || sent && !answer));          // sent and no answer: a plan that is to come back
    const at = form || left?.form, done = mail && at && formKey(at) === mail.k && !written.some(([k]) => k === mail.k) && !files.some(([k]) => k === mail.k);
    const kept = aside.filter(x => !x.secret), all = {text, queued: queued.filter(x => !x.secret), part: part.secret || keyed.has("box") ? {} : part, files, written, aside: kept, unanswered: asked, wish: planned ? wish() : picked, planned, own, project: inside(), form: at && !done ? {...at, secret: undefined} : null};
    store(sessionStorage, LEFT, text || all.queued.length || files.length || written.length || kept.length || all.form || all.own || Object.keys(all.wish).length || Object.keys(asked).length ? JSON.stringify(all) : "");
  }
  async function takeOut() {
    while (left && !data) { await new Promise(r => setTimeout(r, 1500)); await load(); }
    const was = left;
    if (!was) return;
    if (!answer) {
      const known = id => data.projects.find(p => id ? p.id === id : p.here)?.id;
      if (!known(wanted)) { wanted = ""; own = false; }
      if (known(wanted)) $("project").value = known(wanted);
      if (sent && !busy) again();                            // else it was changed, or is asked already
    }
    const f = was.form;
    if (f?.loose) form = f; else if (f) { await show(f.job); if (job && jobId === f.job) form = {...f, seen: job.job.rev, by: job.job.by?.agent}; }
    left = null;
    if (!document.hidden) store(sessionStorage, LEFT, "");   // on the page again, and nowhere else
    draw();
    if (form) $("words").focus();
  }
  addEventListener("pagehide", putAway);

  $("box").addEventListener("submit", e => { e.preventDefault(); if (!busy) again(); });
  $("say").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); $("box").requestSubmit(); } });
  /* Another sentence: what was planned and clicked for the last one is over. */
  $("say").addEventListener("beforeinput", () => changing("box", $("say")));
  $("say").addEventListener("input", () => { typed("box", $("say")); if (!$("say").value) keyed.delete("box"); if (queued.length && !answer && !sent) draw(); if (answer || sent || busy) { seq++; answer = sent = null; pick = {}; busy = acting; later = []; beside = {}; draw(); } });
  const project = id => { own = true; if (busy) return later.push(() => project(id)); $("project").value = id; if (answer?.secret) sent = {...sent, ...where()}; else if (answer) again(where()); };
  $("project").addEventListener("change", () => project($("project").value));
  $("clip").addEventListener("click", () => pickFiles("box"));
  /* Text that was copied together with its picture (a table, a page) stays text. */
  addEventListener("paste", e => { const c = e.clipboardData, files = [...c.files]; if (files.length && !c.types.includes("text/plain")) { e.preventDefault(); add(holder(e.target), files); } });
  const drag = on => e => { if (e.dataTransfer?.types.includes("Files")) { e.preventDefault(); root.classList.toggle("drop", on); } };
  addEventListener("dragover", drag(true)); addEventListener("dragleave", e => { if (!e.relatedTarget) drag(false)(e); });
  addEventListener("drop", e => { drag(false)(e); if (e.dataTransfer.files.length) add(holder(e.target), [...e.dataTransfer.files]); });
  $("who").addEventListener("click", () => openPick(!open.pick));
  $("over").addEventListener("click", async () => {
    try {
      const r = await fetch("/api/overview", {method: "POST", headers: {"X-CCX-Token": key}}).catch(() => { throw fail("net"); });
      const out = await r.json().catch(() => ({}));
      if (!r.ok) throw fail(out.error === "token" ? "ended" : out.away ? "away" : r.status === 403 ? "not_allowed" : "server");
      const page = window.open(out.url);
      if (page) page.opener = null; else toast(t("over_blocked"));
    } catch (e) { oops(e); }
  });
  $("lang").addEventListener("click", () => { lang = zh() ? "en" : "zh"; store(localStorage, "ccx-chat-lang", lang); draw(); load(); const same = () => { if (answer && !answer.secret) again(); }; if (busy) later.push(same); else same(); });
  $("theme").addEventListener("click", () => { root.dataset.theme = dark() ? "light" : "dark"; store(localStorage, "ccx-chat-theme", root.dataset.theme); draw(); });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.defaultPrevented || e.repeat || e.isComposing || e.keyCode === 229 || composing?.isConnected) return;
    if (opening) { opening = null; return; }
    // The job can cover the composer on a small screen or sit beside it on a wide one.
    if ((form || jobId) && !$("top").contains(e.target)) {
      if (form) closeForm(); else hide();
    } else if (open.pick) {
      openPick(false); $("who").focus();
    } else if (answer?.plan && document.activeElement.closest("#box, #reply > .card:not(.ask)")) {
      dismissPlan();
    }
  });
  root.dataset.theme = store(localStorage, "ccx-chat-theme") || (matchMedia("(prefers-color-scheme:dark)").matches ? "dark" : "light");

  const beat = () => fetch("/api/alive" + (document.hidden ? "?hidden=1" : ""), {method: "POST", headers: {"X-CCX-Token": key}}).catch(() => {});
  document.addEventListener("visibilitychange", () => { beat(); if (document.hidden) putAway(); else { if (!left) store(sessionStorage, LEFT, ""); load(); } });
  setInterval(beat, 10000); setInterval(() => { if (!document.hidden) draw(); }, 30000);
  beat(); draw(); await load(); $("say").focus(); await takeOut(); follow();
})();
