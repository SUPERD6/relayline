/* Shared A+B live stream surface (browser Step A read-only stream -> desktop shell Step B interactive PTY).
 * Zero framework dependencies; safe DOM textContent escaping; bounded ring buffer (default 1000 lines).
 */
"use strict";
(() => {
  const transports = new Map();
  const DEFAULT_MAX_LINES = 1000;
  const DEFAULT_POLL_MS = 2000;
  const CATCH_UP_MS = 50;

  function registerTransport(name, factory) {
    if (!name || typeof factory !== "function") throw new TypeError("transport name and factory required");
    transports.set(String(name), factory);
  }

  function getTransport(name) {
    return transports.get(String(name)) || null;
  }

  function createReadonlyTransport(opts) {
    const endpoint = opts.endpoint || ("/api/workbench/stream/" + encodeURIComponent(opts.runId));
    const token = opts.token || "";
    const fetchFn = opts.fetchFn || (typeof fetch === "function" ? fetch.bind(window) : null);
    const pollMs = opts.pollMs || DEFAULT_POLL_MS;
    const limit = opts.limit || 120;
    let cursor = 0, lastSource = "", timer = null, closed = false, inFlight = null;
    let handlers = null;

    function clearTimer() {
      if (timer !== null) { clearTimeout(timer); timer = null; }
    }

    function pollOnce() {
      if (closed || !fetchFn) return Promise.resolve(null);
      if (inFlight) return inFlight;
      clearTimer();
      inFlight = (async () => {
        try {
          const sep = endpoint.includes("?") ? "&" : "?";
          const url = endpoint + sep + "after=" + cursor + "&limit=" + limit;
          const headers = token ? { "X-CCX-Token": token } : {};
          const resp = await fetchFn(url, { cache: "no-store", headers });
          if (!resp || !resp.ok) {
            throw new Error("HTTP " + (resp ? resp.status : "network"));
          }
          const payload = await resp.json();
          if (closed) return payload;
          const sourceChanged = Boolean(lastSource && payload.source && payload.source !== lastSource);
          if (payload.source) lastSource = payload.source;
          if (sourceChanged && !payload.reset && typeof payload.cursor === "number" && payload.cursor > 0) {
            // Source switched while carrying an old source's byte offset; rewind to 0 and re-poll cleanly.
            cursor = 0;
            if (handlers?.onReset) handlers.onReset(payload);
            clearTimer();
            timer = setTimeout(() => { timer = null; pollOnce(); }, 0);
            return payload;
          }
          const shouldReset = Boolean(payload.reset || sourceChanged);
          if (shouldReset && handlers?.onReset) handlers.onReset(payload);
          if (typeof payload.next_cursor === "number" && (shouldReset || payload.next_cursor >= cursor)) {
            cursor = payload.next_cursor;
          }
          if (Array.isArray(payload.chunks) && payload.chunks.length && handlers?.onChunk) {
            handlers.onChunk(payload.chunks, payload);
          }
          if (handlers?.onMeta) handlers.onMeta(payload);
          if (!payload.eof && !closed) {
            clearTimer();
            // More is already written than fits one answer: catch up now, or a busy agent is never seen live.
            const behind = Boolean(payload.truncated && payload.chunks?.length);
            timer = setTimeout(() => { timer = null; pollOnce(); }, behind ? CATCH_UP_MS : pollMs);
          }
          return payload;
        } catch (err) {
          if (!closed && handlers?.onError) handlers.onError(err);
          return null;
        } finally {
          inFlight = null;
        }
      })();
      return inFlight;
    }

    return {
      mode: "readonly",
      capabilities: { writable: false, resize: false, pty: false },
      connect(h) {
        handlers = h;
        closed = false;
        cursor = 0;
        lastSource = "";
        if (opts.autoStart !== false) pollOnce();
      },
      pollOnce,
      sendInput() { return false; },
      resize() {},
      disconnect() {
        closed = true;
        clearTimer();
      },
    };
  }

  registerTransport("readonly", createReadonlyTransport);

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = String(text);
    return node;
  }

  function create(container, options) {
    const opts = options || {};
    let lang = opts.lang === "zh" ? "zh" : "en";
    const t = (zh, en) => lang === "zh" ? zh : en;
    const rawMax = Number(opts.maxLines);
    const maxLines = Number.isFinite(rawMax) && rawMax >= 1 ? Math.floor(rawMax) : DEFAULT_MAX_LINES;
    const transportName = opts.transportName || "readonly";
    const factory = getTransport(transportName) || createReadonlyTransport;
    const transport = factory(opts);
    const caps = Object.assign({ writable: false, resize: false, pty: false }, transport.capabilities || {});

    let lines = [];
    let following = true;
    let query = "";
    let statusText = t("正在连接输出流…", "Connecting to stream…");
    let sourceText = "";
    let putAway = "";                    // the command that brings back raw output kept in a pack
    let state = "loading"; // loading | empty | streaming | stopped | error
    let lastError = "";
    let destroyed = false;

    const wrap = el("div", "stream-surface");
    wrap.dataset.mode = transport.mode || "readonly";

    // Toolbar
    const bar = el("div", "stream-bar");
    const modePill = el("span", "pill " + (caps.pty ? "good" : "blue"),
      caps.pty ? t("交互终端 (PTY)", "Interactive PTY") : t("只读实时流 · 预留 PTY 接口", "Read-only stream · PTY-ready"));
    modePill.dataset.role = "mode-pill";

    const stat = el("span", "small stream-status", statusText);
    stat.setAttribute("role", "status");

    const filterInput = el("input", "stream-filter");
    filterInput.type = "search";
    filterInput.placeholder = t("筛选输出…", "Filter output…");
    filterInput.setAttribute("aria-label", t("筛选输出", "Filter output"));
    filterInput.oninput = () => { query = (filterInput.value || "").trim().toLowerCase(); render(); };

    const followBtn = el("button", "outline compact", t("暂停跟随", "Pause follow"));
    followBtn.setAttribute("aria-pressed", "true");
    followBtn.onclick = () => {
      following = !following;
      followBtn.setAttribute("aria-pressed", String(following));
      followBtn.textContent = following ? t("暂停跟随", "Pause follow") : t("恢复跟随", "Resume follow");
      if (following) viewport.scrollTop = viewport.scrollHeight;
    };

    const copyBtn = el("button", "outline compact", t("复制", "Copy"));
    copyBtn.onclick = () => {
      const text = visibleLines().map(l => l.text).join("\n");
      if (navigator?.clipboard?.writeText) navigator.clipboard.writeText(text).catch(() => {});
    };

    const clearBtn = el("button", "outline compact", t("清屏", "Clear"));
    clearBtn.onclick = () => { lines = []; state = "empty"; render(); };

    const retryBtn = el("button", "outline compact", t("重试", "Retry"));
    retryBtn.hidden = true;
    retryBtn.onclick = () => {
      state = "loading";
      lastError = "";
      retryBtn.hidden = true;
      render();
      if (typeof transport.pollOnce === "function") transport.pollOnce();
    };

    bar.append(modePill, stat, filterInput, followBtn, copyBtn, clearBtn, retryBtn);

    // Bounded viewport
    const viewport = el("div", "stream-viewport mono");
    viewport.setAttribute("role", "log");
    viewport.setAttribute("aria-live", "polite");
    viewport.dataset.role = "viewport";

    // Step B interactive PTY input bar (hidden automatically when transport is read-only)
    const ptyBar = el("div", "stream-pty-bar");
    ptyBar.dataset.role = "pty-input";
    ptyBar.hidden = !(caps.writable && caps.pty);
    const ptyField = el("input", "stream-pty-field");
    ptyField.type = "text";
    ptyField.placeholder = t("输入终端指令后按回车…", "Send terminal input…");
    ptyField.setAttribute("aria-label", t("终端输入", "Terminal input"));
    const ptySend = el("button", "primary compact", t("发送", "Send"));
    const doSend = () => {
      if (!(caps.writable && caps.pty)) return;
      const val = ptyField.value;
      if (!val) return;
      transport.sendInput(val + "\n");
      ptyField.value = "";
    };
    ptySend.onclick = doSend;
    ptyField.onkeydown = e => { if (e && e.key === "Enter") { e.preventDefault?.(); doSend(); } };
    ptyBar.append(ptyField, ptySend);

    wrap.append(bar, viewport, ptyBar);
    container.replaceChildren(wrap);

    function applyLang() {
      modePill.textContent = caps.pty
        ? t("交互终端 (PTY)", "Interactive PTY")
        : t("只读实时流 · 预留 PTY 接口", "Read-only stream · PTY-ready");
      filterInput.placeholder = t("筛选输出…", "Filter output…");
      filterInput.setAttribute("aria-label", t("筛选输出", "Filter output"));
      followBtn.textContent = following ? t("暂停跟随", "Pause follow") : t("恢复跟随", "Resume follow");
      copyBtn.textContent = t("复制", "Copy");
      clearBtn.textContent = t("清屏", "Clear");
      retryBtn.textContent = t("重试", "Retry");
      ptyField.placeholder = t("输入终端指令后按回车…", "Send terminal input…");
      ptyField.setAttribute("aria-label", t("终端输入", "Terminal input"));
      ptySend.textContent = t("发送", "Send");
    }

    function visibleLines() {
      if (!query) return lines;
      return lines.filter(l => (l.text || "").toLowerCase().includes(query));
    }

    function render() {
      if (destroyed) return;
      const shown = visibleLines();
      stat.textContent = [
        sourceText || null,
        shown.length + (lines.length === maxLines ? "+" : "") + t(" 行", " lines"),
        state === "error" ? (t("连接出错: ", "Error: ") + lastError) :
          state === "stopped" ? t("已结束", "Finished") :
          state === "streaming" ? t("实时更新中", "Streaming") :
          state === "empty" ? t("暂无输出", "No output yet") :
          t("读取中…", "Loading…"),
      ].filter(Boolean).join(" · ");
      retryBtn.hidden = state !== "error";

      if (state === "loading" && !lines.length) {
        viewport.replaceChildren(el("div", "stream-placeholder small", t("正在读取运行输出流…", "Loading live run output…")));
        return;
      }
      if (state === "error" && !lines.length) {
        viewport.replaceChildren(el("div", "stream-placeholder bad",
          t("无法读取输出流：", "Cannot read stream: ") + lastError + t("。点击上方「重试」。", ". Press Retry above.")));
        return;
      }
      const note = putAway ? [el("div", "stream-placeholder small",
        t("原始输出放久了，已收进压缩包，没有删。要看就在终端运行：", "The raw output is old and was put into a pack, not deleted. To see it, run in a terminal: ") + putAway)] : [];
      if (!shown.length && note.length && !query) {
        viewport.replaceChildren(...note);
        return;
      }
      if (!shown.length) {
        viewport.replaceChildren(el("div", "stream-placeholder small",
          query ? t("当前筛选无匹配行。", "No lines match the current filter.")
                : t("该运行暂无实时日志输出；可稍后刷新或在终端用 ccx show 查看。", "No live log lines yet. Refresh later or run `ccx show`.")));
        return;
      }
      const rows = shown.map(item => {
        const row = el("div", "stream-line kind-" + (item.kind || "stdout"));
        row.append(el("span", "stream-seq", String(item.seq)), el("span", "stream-text", item.text));
        return row;
      });
      viewport.replaceChildren(...note, ...rows);
      if (following) viewport.scrollTop = viewport.scrollHeight;
    }

    render();

    transport.connect({
      onReset() {
        if (destroyed) return;
        lines = [];
      },
      onChunk(newChunks, meta) {
        if (destroyed || !Array.isArray(newChunks)) return;
        for (const c of newChunks) {
          lines.push({ seq: c.seq ?? lines.length, kind: c.kind || "stdout", text: String(c.text ?? "") });
        }
        if (lines.length > maxLines) {
          lines = lines.slice(lines.length - maxLines);
        }
        state = "streaming";
        if (!meta) render();                 // else onMeta follows and draws once for both
      },
      onMeta(meta) {
        if (destroyed || !meta) return;
        sourceText = (meta.source && meta.source !== "none") ? meta.source : "";
        putAway = meta.put_away?.bring_back || "";
        if (meta.eof) {
          state = lines.length ? "stopped" : "empty";
        } else {
          state = lines.length ? "streaming" : "empty";
        }
        render();
      },
      onError(err) {
        if (destroyed) return;
        lastError = (err && err.message) ? String(err.message) : t("网络或服务异常", "Connection error");
        state = "error";
        render();
      },
    });

    return {
      mode: transport.mode || "readonly",
      capabilities: caps,
      getLines: () => lines.slice(),
      pollOnce: () => (typeof transport.pollOnce === "function" ? transport.pollOnce() : Promise.resolve(null)),
      setLang(nextLang) {
        const normalized = nextLang === "zh" ? "zh" : "en";
        if (destroyed || normalized === lang) return;
        lang = normalized;
        applyLang();
        render();
      },
      sendInput: data => (caps.writable && caps.pty ? transport.sendInput(data) : false),
      resize: (cols, rows) => transport.resize(cols, rows),
      destroy() {
        destroyed = true;
        transport.disconnect();
      },
    };
  }

  window.CcxStreamSurface = {
    create,
    registerTransport,
    getTransport,
    createReadonlyTransport,
  };
})();
