/* Fixed desktop-agent view. Only a deliberate refresh moves tasks. The server still owns
   the command allowlist, previews and single-use confirmations. Never parse data as HTML.
   Each part of the page fills on its own: one that cannot be read says so, the others carry on. */
"use strict";
(async function () {
  const $ = id => document.getElementById(id);
  const settings = location.pathname === "/settings";
  const key = location.hash.match(/^#k=([A-Za-z0-9_-]+)/);
  let token = key ? key[1] : "";
  try {
    if (token) sessionStorage.setItem("ccx-token", token);
    else token = sessionStorage.getItem("ccx-token") || "";
  } catch (_) { /* storage disabled */ }
  if (key) history.replaceState(null, "", location.pathname);
  // Until the words and the data are in, the refresh button in the page reloads it.
  $("refresh").onclick = () => location.reload();
  let words;
  try {
    words = await (await fetch("/agent-strings.json", {cache: "no-store"})).json();
    if (!words.zh?.af_unknown || !words.en?.af_unknown) throw Error("strings");
  } catch (_) {
    $("receipt").textContent = "这一页的文字读不到，请刷新。 · This page's text could not be loaded. Please refresh.";
    $("receipt").classList.add("error");
    return;
  }
  if (settings) document.body.classList.add("settings");
  let lang = navigator.language.toLowerCase().startsWith("zh") ? "zh" : "en";
  let step = 0, busy = false, action = 0;
  let copyOnly = false, replyCopyOnly = false;
  let unavailableWhy = "";
  const t = (key, args = {}) => (words[lang][key] || words[lang].af_unknown)
    .replace(/\{(\w+)\}/g, (_, name) => args[name] ?? "");
  const short = text => {
    const s = String(text ?? "").replace(/\s+/g, " ").trim();
    return s.length > 30 ? s.slice(0, 29) + "…" : s;
  };
  const PARTS = ["decisions", "tasks", "reviews", "budget", "progress"];

  function add(parent, tag, text = "") {
    const el = document.createElement(tag);
    el.textContent = text;
    parent.append(el);
    return el;
  }
  function receipt(text, error = false) {
    $("receipt").textContent = text;
    $("receipt").classList.toggle("error", error);
    $("receipt").scrollTop = 0;
  }
  function failed(err) {
    if (err.unknown) return receipt(t("af_outcome_unknown"), true);
    if (err.denied) {
      $("preview").replaceChildren();
      return receipt(t("af_refused") + " " + err.message, true);
    }
    if (err.refusal) {
      $("preview").replaceChildren();
      add($("preview"), "p", err.message);
      if (err.copy) add($("preview"), "pre", err.copy);
      receipt([err.message, err.copy].filter(Boolean).join("\n"), true);
      return;
    }
    receipt(t("af_failed", {reason: err.message || t("af_error")}), true);
  }
  function unavailable(box) {
    box.replaceChildren();
    add(box, "p", t("af_unavailable")).className = "unavailable";
  }
  function words_() {
    document.documentElement.lang = lang;
    for (const node of document.querySelectorAll("[data-word]")) node.textContent = t(node.dataset.word);
  }

  // The server's common refusals in the page's language; anything else keeps its original text in brackets.
  const EXPIRED = /^this confirmation has expired or was used/;
  const REASONS = [
    [/^token$/, "af_err_token"],
    [/^(origin|host)$/, "af_err_origin"],
    [/^(json only|bad_request)$/, "af_err_bad"],
    [/^not found$/, "af_err_route"],
    [/^server$/, "af_err_server"],
    [EXPIRED, "af_err_expired"],
    [/no longer (on the page|there|exists)|not on the board|not in this thread/, "af_err_gone"],
    [/^too many unconfirmed/, "af_err_busy"],
    [/^role configuration or template changed/, "af_err_changed"],
    [/^preview unavailable: preview again$/, "af_err_preview"],
    [/^(changed|(content|undo plan) changed: preview again)$/, "af_changed"],
    [/^verification_busy$/, "af_prompt_busy"],
    [/^verification_cooldown$/, "af_cooldown"],
    [/^not_verified$/, "af_not_verified"],
    [/^canceled$/, "af_canceled"],
    [/^verification_error$/, "af_verification_error"],
    [/^expired$/, "af_err_expired"],
    [/^not_executed$/, "af_not_executed"],
    [/^select a project shown on the page/, "af_missing"],
    [/^an empty message$/, "af_err_empty"],
    [/^af_save_error$/, "af_save_error"],
  ];
  function reasonText(raw) {
    raw = String(raw);
    for (const [pattern, word] of REASONS) if (pattern.test(raw)) return t(word);
    return t("af_err_other", {raw});
  }

  const copyReason = why => [t("af_not_you"), why].filter(Boolean).join(" · ");

  async function api(path, body, verifiedRun = false) {
    const headers = {"X-CCX-Token": token};
    const opts = {headers, cache: "no-store"};
    if (body) {
      headers["Content-Type"] = "application/json";
      opts.method = "POST";
      opts.body = JSON.stringify(body);
    }
    let res, data;
    try {
      res = await fetch(path, opts);
      data = await res.json();
      if (verifiedRun) {
        const hasText = value => typeof value === "string" && value.trim() !== "";
        // The pending message shows the run ID first, otherwise the log. Check the exact value it will show.
        const pending = data?.confirmed === false;
        const receipt = pending
          ? data.started === true && hasText(data.run_id || data.log) &&
            (data.grant_state == null || ["approved", "consuming"].includes(data.grant_state))
          : data?.grant_state === "done";
        const accepted = res.ok && data?.ok === true && receipt;
        const refused = hasText(data?.error) || (data?.ok === false && hasText(data.reason));
        if (res.status >= 500 || (!accepted && !refused)) throw Error("unknown");
      }
    } catch (_) { throw Object.assign(Error(t("af_error")), {unknown: verifiedRun}); }
    if (res.status === 409 && typeof data.error === "string" &&
        (verifiedRun || EXPIRED.test(data.error) || data.error.endsWith(": preview again"))) {
      // Expired previews are stale even across mode changes. Keep ordinary non-expiry errors unchanged.
      throw Object.assign(Error(reasonText(data.error)), {refusal: true});
    }
    if (res.status === 403 && ["person_check_unavailable", "off_from_terminal"].includes(data.error)) {
      const message = data.error === "off_from_terminal" ? t("af_off_terminal") : copyReason(data.why);
      throw Object.assign(Error(message), {refusal: true, copy: data.copy});
    }
    if (!res.ok || data.ok === false || data.delegated === false || data.error) {
      const reason = data.canceled === true ? "canceled" : data.reason || data.error || data.err || data.out;
      if (reason === "outcome_unknown") throw Object.assign(Error(reason), {unknown: true});
      if (data.grant_state === "refused" || (verifiedRun && reason === "changed")) {
        throw Object.assign(Error(reason === "refused" ? t("af_not_executed") : reasonText(reason)), {denied: true});
      }
      throw Error(reason ? reasonText(reason) : t("af_error"));
    }
    return data;
  }

  // One receipt slot, including synchronous validation, preview, failed HTTP and command errors.
  // keep: a confirmation leaves the command it confirms on screen.
  function bind(el, work, {preview = false, keep = false} = {}) {
    el.type = "button";
    el.onclick = async () => {
      if (busy) return;
      busy = true;
      const label = el.textContent;
      const id = t("af_step", {n: ++step});
      const controls = document.querySelectorAll("button, input, select, textarea");
      controls.forEach(c => c.disabled = true);
      receipt(t("af_started", {action: preview ? t("af_checking") : label, id}));
      try {
        if (!keep) resetPreview();
        const result = await work();
        receipt(result.message || t(result.started ? "af_started" : "af_done", {
          action: result.action || label, id: result.id ?? id
        }));
      } catch (err) { failed(err); }
      finally {
        controls.forEach(c => c.disabled = false);
        busy = false;
      }
    };
    return el;
  }
  function button(parent, label, work, opts) {
    return bind(add(parent, "button", label), work, opts);
  }

  function resetPreview() {
    $("preview").textContent = t("af_guide");
  }
  document.addEventListener("input", resetPreview);
  document.addEventListener("change", resetPreview);

  // Keep a literal escape sequence distinct from a control character in a name.
  function displayField(value) {
    const text = String(value);
    if (!/["\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}]|^\s|\s$/u.test(text)) return text;
    return JSON.stringify(text).replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, c =>
      c.split("").map(unit => "\\u" + unit.charCodeAt(0).toString(16).padStart(4, "0")).join(""));
  }

  function grantPreview(box, r) {
    const target = r.target;
    add(box, "strong", t("af_match", {hash: r.fingerprint}));
    add(box, "p", r.summary);
    add(box, "p", displayField(r.project));
    if (!r.spends) add(box, "p", t("af_no_agent"));
    if (target.mode) add(box, "p", t("af_mode", {mode: target.mode}));
    if (r.effective_defaults) add(box, "p", t("af_defaults") + " " + JSON.stringify(r.effective_defaults));
    if (target.budget_usd != null) {
      add(box, "p", t("af_limit", {limit: target.budget_usd, spent: target.spent_usd}));
      if (r.spent_unknown) add(box, "p", t("af_spent_unknown", {count: r.spent_unknown}));
    }
    if (r.ready_count != null) add(box, "p", t("af_ready_count", {count: r.ready_count}));
    if (r.interrupted_count) add(box, "p", t("af_interrupted", {count: r.interrupted_count}));
    if (target.branch) {
      add(box, "p", displayField(target.branch));
      if (target.tip) add(box, "p", target.tip);
    }
    if (target.pieces) {
      const list = add(box, "ul");
      for (const id of target.order || Object.keys(target.pieces)) {
        const p = target.pieces[id];
        const fields = [id, p.title, p.mode, p.to, p.branch, p.head, p.check_says || p.check].filter(Boolean);
        const item = add(list, "li");
        for (const field of fields) add(item, "div", displayField(field));
      }
    }
    add(box, "p", t("af_expires", {time: new Date(r.expires * 1000).toLocaleTimeString(lang)}));
  }

  async function prepare(kind, body, label, note) {
    const r = await api("/api/" + kind + "/prepare" + (kind === "say" ? "" : "?grant_preview=1"), body);
    const box = $("preview");
    box.replaceChildren();
    add(box, "strong", label);
    add(box, "pre", r.cmd);
    if (kind === "say") add(box, "p", r.to + " · " + r.thread + "\n" + body.text);
    if (r.main_repo) add(box, "p", t("chat_in_main", {name: r.main_repo}));
    if (note) add(box, "p", t(note));
    if (r.demo && r.spends) {
      add(box, "p", t("act_demo"));
      return {action: t("af_demo")};
    }
    if (!r.nonce) throw Error(t("af_error"));
    if (r.spends) add(box, "p", t("af_cost"));
    if (r.undo) {
      for (const [key, title] of [["restore", "undo_restore"], ["move_aside", "undo_aside"],
                                  ["unstage", "af_undo_unstage"]]) {
        if (!r.undo[key]?.length) continue;
        const group = add(box, "p", t(title));
        for (const path of r.undo[key]) {
          group.append("\n");
          add(group, "span", displayField(path));
        }
      }
      if (r.undo.chain_from) add(box, "p", t("undo_chain", {r: r.undo.chain_from}));
      for (const said of [r.undo.cannot_undo, r.undo.not_checked, r.undo.only_its_copy, r.undo.still_in_project_note, r.undo.joined_note, r.undo.staged_lost_note]) if (said) add(box, "p", said);
    }
    if (r.fingerprint) grantPreview(box, r);
    const confirm = t(r.fingerprint ? "af_verify" : kind === "say" ? "af_send" : r.spends ? "af_spend" : "af_confirm");
    const submit = button(box, confirm, async () => {
      if (r.fingerprint) receipt(t("af_wait_system") + " · #" + r.fingerprint);
      let out;
      try {
        out = await api("/api/" + kind + "/run", {nonce: r.nonce}, !!r.fingerprint);
      } finally {
        if (r.fingerprint) {
          // Only a successful receipt can keep this preview. A fallback supplies its own rechecked copy.
          if (out) submit.remove();
          else box.replaceChildren();
        }
      }
      if (out.executed === false) throw Error(t("act_demo"));
      if (!out.ok) throw Error(t("af_error"));
      if ("command_exit" in out) {
        const message = out.command_exit == null ? t("af_executed_timeout") : t("af_executed_exit", {exit: out.command_exit});
        return {message: [message, out.log || out.err || out.out].filter(Boolean).join("\n")};
      }
      if (out.started && out.confirmed === false) {
        return {message: t("af_pending", {where: out.run_id ? "ccx show " + out.run_id : out.log})};
      }
      if (out.left) return {message: t("af_ran") + "\n" + t("af_left") + "\n" + out.left};
      return {started: out.started, action: t(out.started ? "af_launch" : kind === "say" ? "af_sent" : "af_ran"),
              id: out.run_id || out.posted?.id || out.action || out.pid};
    }, {keep: true});
    submit.className = "primary";
    return {action: t("af_ready")};
  }

  // Do not interpolate shell expansions or ambiguous quotes into a command.
  function copyDraft(box, path, text, commands) {
    // A backslash in a POSIX name is literal. Only drive and UNC paths have Windows separators.
    const cwd = /^(?:[A-Za-z]:[\\/]|\\\\)/.test(path) ? path.replaceAll("\\", "/") : path;
    if ([cwd, text].some(s => /["“”„$!`%\\\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(s) || /[&|<>^]/.test(s) && !/\s/.test(s)) || text === "-") {
      add(box, "p", t("af_manual"));
      return;
    }
    for (const cmd of commands(' --cwd "' + cwd + '"')) add(box, "pre", cmd + ' -- "' + text + '"');
  }

  // Only IDs go to the server, after a pause in typing. An edit or a refresh retires the old
  // check immediately, even if the user switches back to the same project and text.
  const copyChecks = new Set();
  function watchDraft(panel, input, selected, commands, select, msg) {
    add(panel, "p", t("af_not_you"));
    if (unavailableWhy) add(panel, "small", unavailableWhy);
    const box = add(panel, "div");
    box.setAttribute("role", "status");
    let timer, version = 0;
    function update(check = true) {
      const current = ++version;
      clearTimeout(timer);
      box.replaceChildren();
      const pr = selected(), text = input.value;
      if (!text.trim() || !check || document.hidden) return;
      if (!pr?.path || !/^p[0-9a-f]{10}$/.test(pr.id) || !copyChecks.has(update)) {
        add(box, "p", t("af_copy_unavailable"));
        return;
      }
      box.textContent = t("af_checking");
      timer = setTimeout(async () => {
        const url = "/api/copy-project/" + pr.id + (msg ? "/" + msg.id : "");
        const result = await api(url).catch(() => null);
        if (current !== version || !box.isConnected || document.hidden || input.value !== text ||
            selected() !== pr || input.closest("[hidden]") || !input.getClientRects().length) return;
        box.replaceChildren();
        const path = result?.cwd ?? result?.path;
        if (!pr.copy_version || result?.copy_version !== pr.copy_version) {
          if (select && result) select.selectedIndex = -1;
          add(box, "p", t("af_copy_unavailable"));
          return;
        }
        if (result.id !== pr.id || result.path !== pr.path || typeof path !== "string" || !path ||
            (msg && (result.thread !== msg.key || !msg.reply_version || result.reply_version !== msg.reply_version))) {
          add(box, "p", t("af_copy_unavailable"));
          return;
        }
        copyDraft(box, path, text, commands);
      }, 180);
    }
    copyChecks.add(update);
    input.onfocus = input.oninput = () => update();
    if (select) select.onchange = select.oninput = () => update();
    update();
  }
  function checkDrafts(check = true) {
    for (const update of copyChecks) update(check);
  }
  document.addEventListener("visibilitychange", () => checkDrafts(!document.hidden));
  window.addEventListener("pagehide", () => checkDrafts(false));
  window.addEventListener("pageshow", () => checkDrafts());
  window.addEventListener("focus", () => checkDrafts());

  function compose(data) {
    const panel = $("compose"), old = $("project"), draft = $("draft")?.value || "";
    try {
      panel.replaceChildren();
      const projects = data.projects.filter(pr => pr.tasks.some(tk => tk.kind !== "start"));
      if (!projects.length && !(copyOnly && draft)) { add(panel, "p", t("af_empty")); return; }
      const select = add(add(panel, "label", t("runs_project")), "select");
      select.id = "project";
      for (const pr of projects) {
        const option = add(select, "option", pr.name + " · " + pr.path);
        option.value = pr.id;
        option.dataset.path = pr.path;
        option.dataset.version = pr.copy_version || "";
      }
      if (copyOnly && old) {
        const previous = old.selectedOptions[0];
        select.selectedIndex = projects.findIndex(pr => pr.id === previous?.value && pr.path === previous.dataset.path &&
          pr.copy_version && pr.copy_version === previous.dataset.version);
      } else if (old?.value) select.value = old.value;
      const input = add(add(panel, "label", t("af_task")), "textarea");
      input.id = "draft";
      input.rows = 2;
      input.value = draft;
      if (copyOnly) {
        return watchDraft(panel, input, () => projects.find(pr => pr.id === select.value &&
            pr.path === select.selectedOptions[0]?.dataset.path),
          cwd => ["codex", "claude"].map(agent => "ccx run --to " + agent + " --mode read" + cwd), select);
      }
      for (const agent of ["codex", "claude"]) {
        const label = t("af_" + agent);
        button(panel, label, () => {
          if (!select.value || !input.value.trim()) throw Error(t("af_missing"));
          // chat_argv uses POSIX shlex. Quote as one task even for flags, quotes and newlines.
          const text = "ccx run --to " + agent + " --mode read -- '" + input.value.replaceAll("'", "'\\''") + "'";
          return prepare("chat", {project: select.value, text}, label);
        }, {preview: true});
      }
    } catch (_) { unavailable(panel); }
  }

  // `what` names the task or piece, so each button reads on its own and stays unique on the screen.
  function actions(card, group, where, prefix, what) {
    (group || []).forEach((b, index) => {
      if (!b.run || (copyOnly && b.person)) {
        add(card, "p", t("af_copy") + " · " + t(b.label));
        if (copyOnly && b.person) add(card, "p", t("af_not_you"));
        add(card, "code", b.cmd);
        if (copyOnly && b.person && unavailableWhy) add(card, "small", unavailableWhy);
        return;
      }
      const fields = {};
      if (b.argv.includes("{usd}")) {
        fields.usd = add(add(card, "label", t("act_usd")), "input");
        fields.usd.type = "number";
        fields.usd.step = "0.01";
        if (b.usd) fields.usd.value = b.usd;
      }
      if (b.argv.includes("{note}")) {
        fields.note = add(add(card, "label", t("af_reason")), "input");
        fields.note.maxLength = 200;
      }
      const choice = {b_ok: "af_accept", b_bad: "af_return"}[b.label] || b.label;
      const label = t("af_check", {n: ++action, action: t(choice), what});
      button(card, label, () => {
        const fill = {};
        for (const [key, field] of Object.entries(fields)) fill[key] = field.value;
        return prepare("act", {...where, btn: prefix + index, fill}, label, b.note);
      }, {preview: true});
    });
  }

  // Every piece of every task, children included. A part built from pieces never reads a broken list as empty:
  // it says it cannot be read instead (no "no decisions" when the decisions could not be read).
  function eachPiece(data, fn) {
    for (const pr of data.projects) {
      for (const task of pr.tasks) {
        const visit = p => { fn(pr, task, p); (p.children || []).forEach(visit); };
        task.pieces.forEach(visit);
      }
    }
  }
  const pieceName = p => [...new Set([p.run_id || p.id, p.title])].join(" · ");
  const pieceTag = p => p.run_id || short(p.title || p.id);   // runs often share a title; the run ID does not
  const taskTitle = (pr, task) => [pr.name, task.folder, task.kind === "start" ? "" : task.title || task.id].filter(Boolean).join(" · ");

  // A refresh can remove a board altogether. Keep its unsent text with the original question,
  // never in a different project's reply box, even when the message numbers coincide.
  const replyDrafts = new Map();
  function renderReply(box, conv, msg, present) {
    const row = add(box, "article");
    add(row, "strong", [conv.name, msg.from, msg.id].join(" · "));
    add(row, "p", msg.text);
    const input = add(add(row, "label", t("af_answer", {id: msg.id})), "textarea");
    if (replyCopyOnly) {
      const key = JSON.stringify([conv.id, conv.path, conv.copy_version, msg.key, msg.id, msg.kind, msg.from, msg.ts,
                                  msg.text, msg.reply_version]);
      input.value = replyDrafts.get(key)?.input.value || "";
      replyDrafts.set(key, {input, conv, msg});
      if (present && Number.isSafeInteger(msg.id) && msg.id > 0) {
        watchDraft(row, input, () => conv, cwd => ["ccx reply" + cwd + " " + msg.id], null, msg);
      } else {
        add(row, "p", copyReason(unavailableWhy));
        add(row, "p", t("af_copy_unavailable"));
      }
      return;
    }
    const label = t("af_reply", {n: ++action, id: msg.id});
    button(row, label, () => prepare("say", {project: conv.id, thread: msg.key,
      reply_to: msg.id, text: input.value}, label), {preview: true});
  }
  function keepReplies(box) {
    for (const [key, {input, conv, msg}] of replyDrafts) {
      if (input.isConnected) continue;
      if (input.value) renderReply(box, conv, msg, false);
      else replyDrafts.delete(key);
    }
  }

  /* what waits for the person and is no run, piece or message (data.asks), as the ordinary overview tells it */
  function renderAsk(box, a) {
    const p = {w: a.who, look: a.look_at, do: a.do, path: a.path}, row = add(box, "article");
    add(row, "strong", t("ask_t_" + (["held_main", "held_outside"].includes(a.need) ? a.need : a.kind), p));
    add(row, "p", [a.project, a.title].filter(Boolean).join(" · "));
    if (a.against) add(row, "p", t("ask_against", {what: a.against}));
    add(row, "p", t("ask_" + a.need, p));
    if (a.cmd) add(row, "code", a.cmd);
    if (a.url) add(row, "p", a.url);
    if (a.kind === "job" && !["job_other", "job_again"].includes(a.need)) add(row, "p", t("ask_again", p));
    if (a.kind === "big") add(row, "p", t("ask_leave"));
  }

  function renderDecisions(data) {
    const box = $("decisions");
    try {
      box.replaceChildren();
      for (const a of data.asks) if (!a.test) renderAsk(box, a);
      eachPiece(data, (pr, task, p) => {
        if (!p.act) return;
        const row = add(box, "article");
        add(row, "strong", t(p.act.what));
        add(row, "p", pr.name + " · " + pieceName(p));
        if (p.act.why) add(row, "p", t(...p.act.why));
        if (p.act.went_on) add(row, "p", t(...p.act.went_on));
        for (const issue of p.review?.issues || []) add(row, "p", issue);
        actions(row, p.act.buttons, {project: pr.id, task: task.id, piece: p.id}, "a", pieceTag(p));
      });
      for (const conv of data.conversations) {
        for (const msg of conv.todos) renderReply(box, conv, msg, true);
      }
    } catch (_) { unavailable(box); }
    keepReplies(box);
    if (data.unreadable_lines) add(box, "p", t("unreadable_lines", {n: data.unreadable_lines}));
    else if (!box.childElementCount) add(box, "p", t("af_clear"));
  }

  function renderTasks(data) {
    const box = $("tasks");
    try {
      box.replaceChildren();
      for (const pr of data.projects) {
        for (const task of pr.tasks) {
          const where = {project: pr.id, task: task.id};
          const card = add(box, "article");
          add(card, "strong", taskTitle(pr, task));
          actions(card, task.ctl, where, "c", short(task.title || task.id));
          const piece = p => {
            const status = t(p.status === "run" ? "af_running" :
              p.status === "done" && p.verdict?.soft ? "st_done_soft" : "st_" + p.status);
            add(card, "p", pieceName(p) + " · " + status);
            if (p.summary) add(card, "p", p.summary);
            actions(card, p.ctl, {...where, piece: p.id}, "c", pieceTag(p));
            (p.children || []).forEach(piece);
          };
          task.pieces.forEach(piece);
        }
      }
      if (!box.childElementCount) add(box, "p", t("af_empty"));
    } catch (_) { unavailable(box); }
  }

  function renderProgress(data) {
    const box = $("progress");
    try {
      box.replaceChildren();
      const summary = [t("ov_running", {n: data.running.length}),
                       t("af_updated", {time: new Date(data.generated * 1000).toLocaleTimeString(lang)})];
      add(box, "p", summary.join(" · "));
      eachPiece(data, (pr, task, p) => {
        if (p.live) add(box, "p", [p.worker, pieceName(p), t("af_duration", {n: p.secs})].join(" · "));
      });
    } catch (_) { unavailable(box); }
  }

  function renderReviews(data) {
    const box = $("reviews");
    try {
      box.replaceChildren();
      const reviewed = [];
      eachPiece(data, (pr, task, p) => {
        if (p.review?.verdict && !["not-run", "skipped"].includes(p.review.verdict)) reviewed.push(p);
      });
      reviewed.sort((a, b) => b.ts - a.ts);
      for (const p of reviewed.slice(0, 5)) {
        add(box, "p", [p.run_id || p.id, p.reviewer, t("rv_" + p.review.verdict)].filter(Boolean).join(" · "));
      }
      if (!box.childElementCount) add(box, "p", t("af_unreviewed"));
    } catch (_) { unavailable(box); }
  }

  function renderBudget(data) {
    const box = $("budget");
    try {
      box.replaceChildren();
      for (const pr of data.projects) {
        for (const task of pr.tasks) {
          if (task.budget == null) continue;
          const left = "$" + (task.budget - (task.spent || 0)).toFixed(2);
          add(box, "p", taskTitle(pr, task) + " · " + (task.spent_unknown ? t("af_left_most", {left, count: task.spent_unknown}) : left));
        }
      }
      if (!box.childElementCount) add(box, "p", t("af_unlimited"));
    } catch (_) { unavailable(box); }
  }

  function render(data) {
    action = 0;
    compose(data);
    renderDecisions(data);
    renderTasks(data);
    renderReviews(data);
    renderBudget(data);
    renderProgress(data);
  }
  let loadVersion = 0;
  async function load() {
    const current = ++loadVersion;
    checkDrafts(false);
    copyChecks.clear();
    let data;
    try { data = await api("/api/data"); }
    catch (err) {
      if (current !== loadVersion) return;
      PARTS.forEach(id => unavailable($(id)));
      if (copyOnly) $("draft")?.oninput?.();
      if (replyCopyOnly) keepReplies($("decisions"));
      throw err;
    }
    if (current === loadVersion) render(data);
  }

  function mode(enabled) {
    $("mode").replaceChildren();
    add($("mode"), "small", "ui.agent_friendly");
    button($("mode"), t(enabled ? "af_disable" : "af_enable"), async () => {
      const result = await api("/api/agent-friendly", {enabled: !enabled});
      mode(result.enabled);
      return {action: t("af_saved")};
    });
    if (settings || !enabled) add($("mode"), "a", t("af_home")).href = "/";
  }

  words_();
  bind($("refresh"), async () => {
    await load();
    return {};
  });
  try {
    if (!token) {
      if (!settings) PARTS.forEach(id => unavailable($(id)));
      throw Error(t("no_token"));
    }
    const cfg = await api("/api/agent-friendly");
    if (cfg.lang) lang = cfg.lang;
    words_();
    const check = await api("/api/person-check").catch(() => ({available: false}));
    copyOnly = cfg.enabled && check.available !== true;
    unavailableWhy = copyOnly ? check.why : "";
    replyCopyOnly = copyOnly || check.reply_copy_only === true;
    const beat = () => api("/api/alive" + (document.hidden ? "?hidden=1" : ""), {}).catch(() => {});
    beat();
    setInterval(beat, 10000);
    mode(cfg.enabled);
    resetPreview();
    receipt(t("af_idle"));
    if (!settings) await load();
  } catch (err) { failed(err); }
})();
