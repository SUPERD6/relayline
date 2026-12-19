/* Fixed desktop-agent view. Only a deliberate refresh moves tasks. The server still owns
   the command allowlist, previews and single-use confirmations. Never parse data as HTML. */
"use strict";
(async function () {
  const $ = id => document.getElementById(id);
  const settings = location.pathname === "/settings";
  if (settings) document.body.classList.add("settings");
  const key = location.hash.match(/^#k=([A-Za-z0-9_-]+)/);
  let token = key ? key[1] : "";
  try {
    if (token) sessionStorage.setItem("ccx-token", token);
    else token = sessionStorage.getItem("ccx-token") || "";
  } catch (_) { /* storage disabled */ }
  if (key) history.replaceState(null, "", location.pathname);
  const words = await (await fetch(settings ? "/agent-strings.json" : "/strings.json")).json();
  let lang = navigator.language.toLowerCase().startsWith("zh") ? "zh" : "en";
  let step = 0, busy = false, action = 0;
  const t = (key, args = {}) => (words[lang][key] || words[lang].af_unknown)
    .replace(/\{(\w+)\}/g, (_, name) => args[name] ?? "");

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
    receipt(t("af_failed", {reason: err.message || t("af_error")}), true);
  }
  async function api(path, body) {
    const headers = {"X-CCX-Token": token};
    const opts = {headers, cache: "no-store"};
    if (body) {
      headers["Content-Type"] = "application/json";
      opts.method = "POST";
      opts.body = JSON.stringify(body);
    }
    let res, data;
    try {
      res = await fetch("/api/" + path, opts);
      data = await res.json();
    } catch (_) { throw Error(t("af_error")); }
    if (!res.ok || data.ok === false || data.delegated === false || data.error) {
      const reason = data.reason || data.error || data.err || data.out;
      throw Error(reason === "af_save_error" ? t(reason) : reason || t("af_error"));
    }
    return data;
  }

  // One receipt slot, including synchronous validation, preview, failed HTTP and command errors.
  function button(parent, label, work, preview = false) {
    const el = add(parent, "button", label);
    el.type = "button";
    el.onclick = async () => {
      if (busy) return;
      busy = true;
      const id = t("af_step", {n: ++step});
      const controls = document.querySelectorAll("button, input, select, textarea");
      controls.forEach(c => c.disabled = true);
      receipt(t("af_started", {action: preview ? t("af_checking") : label, id}));
      try {
        resetPreview();
        const result = await work();
        receipt(t(result.started ? "af_started" : "af_done", {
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

  function resetPreview() {
    $("preview").textContent = t("af_guide");
  }
  document.addEventListener("input", resetPreview);
  document.addEventListener("change", resetPreview);

  async function prepare(kind, body, label, note) {
    const r = await api(kind + "/prepare", body);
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
      for (const [key, title] of [["restore", "undo_restore"], ["move_aside", "undo_aside"]]) {
        if (r.undo[key]?.length) add(box, "p", t(title) + "\n" + r.undo[key].join("\n"));
      }
      if (r.undo.chain_from) add(box, "p", t("undo_chain", {r: r.undo.chain_from}));
    }
    const confirm = t(kind === "say" ? "af_send" : r.spends ? "af_spend" : "af_confirm");
    button(box, confirm, async () => {
      const out = await api(kind + "/run", {nonce: r.nonce});
      if (out.executed === false) throw Error(t("act_demo"));
      if (!out.ok) throw Error(t("af_error"));
      return {started: out.started, action: t(out.started ? "af_launch" : kind === "say" ? "af_sent" : "af_ran"),
              id: out.run_id || out.posted?.id || out.action || out.pid};
    }).className = "primary";
    return {action: t("af_ready")};
  }

  function compose(projects) {
    const panel = $("compose"), old = $("project")?.value, draft = $("draft")?.value || "";
    panel.replaceChildren();
    if (!projects.length) { add(panel, "p", t("af_empty")); return; }
    const select = add(add(panel, "label", t("runs_project")), "select");
    select.id = "project";
    for (const pr of projects) add(select, "option", pr.name + " · " + pr.path).value = pr.id;
    if (old) select.value = old;
    const input = add(add(panel, "label", t("af_task")), "textarea");
    input.id = "draft";
    input.rows = 2;
    input.value = draft;
    for (const agent of ["codex", "claude"]) {
      const label = t("af_" + agent);
      button(panel, label, () => {
        if (!select.value || !input.value.trim()) throw Error(t("af_missing"));
        // chat_argv uses POSIX shlex. Quote as one task even for flags, quotes and newlines.
        const text = "ccx run --to " + agent + " --mode read -- '" + input.value.replaceAll("'", "'\\''") + "'";
        return prepare("chat", {project: select.value, text}, label);
      }, true);
    }
  }

  function actions(card, group, where, prefix) {
    (group || []).forEach((b, index) => {
      if (!b.run) {
        add(card, "p", t("af_copy") + " · " + t(b.label));
        add(card, "code", b.cmd);
        return;
      }
      const fields = {};
      if (b.argv.includes("{usd}")) {
        fields.usd = add(add(card, "label", t("act_usd")), "input");
        fields.usd.type = "number";
        fields.usd.step = "0.01";
      }
      if (b.argv.includes("{note}")) {
        fields.note = add(add(card, "label", t("af_reason")), "input");
        fields.note.maxLength = 200;
      }
      const choice = {b_ok: "af_accept", b_bad: "af_return"}[b.label] || b.label;
      const label = t("af_check", {n: ++action, action: t(choice)});
      button(card, label, () => {
        const fill = {};
        for (const [key, field] of Object.entries(fields)) fill[key] = field.value;
        return prepare("act", {...where, btn: prefix + index, fill}, label, b.note);
      }, true);
    });
  }

  function render(data) {
    action = 0;
    for (const id of ["decisions", "tasks", "reviews", "budget", "progress"]) $(id).replaceChildren();
    compose(data.projects);
    button($("progress"), t("af_refresh"), async () => {
      render(await api("data"));
      return {};
    });
    const summary = [t("ov_running", {n: data.running.length}),
                     t("af_updated", {time: new Date(data.generated * 1000).toLocaleTimeString(lang)})];
    add($("progress"), "p", summary.join(" · "));
    const reviewed = [];
    for (const pr of data.projects) {
      for (const task of pr.tasks) {
        const where = {project: pr.id, task: task.id};
        const card = add($("tasks"), "article");
        const title = [pr.name, task.folder, task.title || task.id].filter(Boolean).join(" · ");
        add(card, "strong", title);
        if (task.budget != null) {
          const left = (task.budget - (task.spent || 0)).toFixed(2);
          add($("budget"), "p", title + " · $" + left);
        }
        actions(card, task.ctl, where, "c");
        function piece(p) {
          const address = {...where, piece: p.id};
          const name = [p.run_id || p.id, p.title].join(" · ");
          const status = t(p.status === "run" ? "af_running" :
            p.status === "done" && p.verdict?.soft ? "st_done_soft" : "st_" + p.status);
          add(card, "p", name + " · " + status);
          if (p.summary) add(card, "p", p.summary);
          if (p.review?.verdict && !["not-run", "skipped"].includes(p.review.verdict)) reviewed.push(p);
          if (p.act) {
            const row = add($("decisions"), "article");
            add(row, "strong", t(p.act.what));
            add(row, "p", pr.name + " · " + name);
            if (p.act.why) add(row, "p", t(...p.act.why));
            for (const issue of p.review?.issues || []) add(row, "p", issue);
            actions(row, p.act.buttons, address, "a");
          }
          actions(card, p.ctl, address, "c");
          if (p.live) add($("progress"), "p", [p.worker, name, t("af_duration", {n: p.secs})].join(" · "));
          (p.children || []).forEach(piece);
        }
        task.pieces.forEach(piece);
      }
    }
    for (const conv of data.conversations) {
      for (const msg of conv.todos) {
        const row = add($("decisions"), "article");
        add(row, "strong", [conv.name, msg.from, msg.id].join(" · "));
        add(row, "p", msg.text);
        const input = add(add(row, "label", t("af_answer", {id: msg.id})), "textarea");
        const label = t("af_reply", {n: ++action, id: msg.id});
        button(row, label, () => prepare("say", {project: conv.id, thread: msg.key,
          reply_to: msg.id, text: input.value}, label), true);
      }
    }
    reviewed.sort((a, b) => b.ts - a.ts);
    for (const p of reviewed.slice(0, 5)) {
      add($("reviews"), "p", [p.run_id || p.id, p.reviewer, t("rv_" + p.review.verdict)].filter(Boolean).join(" · "));
    }
    for (const [id, key] of [["reviews", "af_unreviewed"], ["budget", "af_unlimited"],
                             ["decisions", "af_clear"], ["tasks", "af_empty"]]) {
      if (!$(id).childElementCount) add($(id), "p", t(key));
    }
  }

  function mode(enabled) {
    $("mode").replaceChildren();
    add($("mode"), "small", "ui.agent_friendly");
    button($("mode"), t(enabled ? "af_disable" : "af_enable"), async () => {
      const result = await api("agent-friendly", {enabled: !enabled});
      mode(result.enabled);
      return {action: t("af_saved")};
    });
    if (settings || !enabled) add($("mode"), "a", t("af_home")).href = "/";
  }

  try {
    if (!token) throw Error(t("no_token"));
    const cfg = await api("agent-friendly");
    if (cfg.lang) lang = cfg.lang;
    document.documentElement.lang = lang;
    for (const node of document.querySelectorAll("[data-word]")) node.textContent = t(node.dataset.word);
    const beat = () => api("alive" + (document.hidden ? "?hidden=1" : ""), {}).catch(() => {});
    beat();
    setInterval(beat, 10000);
    mode(cfg.enabled);
    resetPreview();
    receipt(t("af_idle"));
    if (!settings) render(await api("data"));
  } catch (err) { failed(err); }
})();
