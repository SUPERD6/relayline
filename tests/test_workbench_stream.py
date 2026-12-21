"""A+B Console Step 1: unified read-only byte-offset live stream API, guardrails/handoff radar, and pluggable StreamSurface."""
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest

from ccx import ledger, project, ui
from ccx.config import Paths

STATIC = Path(ui.__file__).resolve().parent / "ui_static"


@contextmanager
def _running_ui(p: Paths, root: Path, *, workbench: bool = True):
    srv = ui.UI(p, root, days=7, workbench=workbench)
    th = threading.Thread(target=srv.serve, daemon=True)
    th.start()
    try:
        yield srv
    finally:
        srv.stop()
        th.join(timeout=5)


def _get_json(srv: ui.UI, path: str, *, with_token: bool = True):
    headers = {"X-CCX-Token": srv.token} if with_token else {}
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", headers=headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _make_run(p: Paths, root: Path, run_id: str, *, state: str = "running", bg_lines: list[str] | None = None):
    d = p.runs / run_id
    d.mkdir(parents=True, exist_ok=True)
    ledger.write_record(d, {
        "run_id": run_id,
        "ts": time.time(),
        "state": state,
        "to": "codex",
        "cwd": str(root),
        "brief": "Stream test task",
    })
    if bg_lines is not None:
        (d / "bg.log").write_text("\n".join(bg_lines) + "\n", encoding="utf-8", newline="")
    return d


def test_workbench_stream_endpoint_byte_cursor_reset_deep_json_and_validation(tmp_path):
    """GET /api/workbench/stream/<run_id> uses O(64 KiB) byte-offset cursors, handles truncation/deep JSON, and validates queries."""
    root = tmp_path / "proj"
    root.mkdir()
    project.init(root)
    p = Paths(tmp_path / "hub")
    lines = [f"step line {i:03d}" for i in range(15)]
    d = _make_run(p, root, "run-stream-1", state="running", bg_lines=lines)

    with _running_ui(p, root) as srv:
        # 1. Incremental byte-offset pagination
        code, body1 = _get_json(srv, "/api/workbench/stream/run-stream-1?after=0&limit=6")
        assert code == 200
        assert body1["schema"] == "ccx.stream.v1"
        assert body1["mode"] == "readonly"
        assert body1["capabilities"] == {"writable": False, "resize": False, "pty": False}
        assert body1["run_id"] == "run-stream-1"
        assert body1["status"] == "running"
        assert body1["source"] == "bg.log"
        assert body1["cursor"] == 0
        assert body1["next_cursor"] > 0
        assert body1["reset"] is False
        assert body1["eof"] is False
        assert [c["text"] for c in body1["chunks"]] == lines[:6]

        code2, body2 = _get_json(srv, f"/api/workbench/stream/run-stream-1?after={body1['next_cursor']}&limit=20")
        assert code2 == 200
        assert body2["reset"] is False
        assert [c["text"] for c in body2["chunks"]] == lines[6:]

        # 2. Truncated/rotated log resets cleanly instead of sticking at a stale cursor.
        (d / "bg.log").write_text("rotated line\n", encoding="utf-8", newline="")
        code_rot, body_rot = _get_json(srv, f"/api/workbench/stream/run-stream-1?after={body2['next_cursor']}&limit=20")
        assert code_rot == 200
        assert body_rot["reset"] is True
        assert [c["text"] for c in body_rot["chunks"]] == ["rotated line"]

        # 3. Finished run reaches eof=True once all bytes are read.
        _make_run(p, root, "run-stream-done", state="finished", bg_lines=["done line"])
        code3, body3 = _get_json(srv, "/api/workbench/stream/run-stream-done?after=0&limit=20")
        assert code3 == 200
        assert body3["status"] == "finished"
        assert body3["eof"] is True
        assert [c["text"] for c in body3["chunks"]] == ["done line"]

        # 4. Deep-nested JSON (1500 levels) AND malformed field types (changes: 123) in events.visibility.log must NOT 500.
        d_ev = _make_run(p, root, "run-deep-ev", state="finished", bg_lines=None)
        nested = "[" * 1500 + "1" + "]" * 1500
        bad_changes = json.dumps({"timestamp": "2026-12-21T01:00:00Z", "item": {"type": "file_change", "changes": 123}})
        good_ev = json.dumps({"timestamp": "2026-12-21T01:00:01Z", "item": {"type": "agent_message", "text": "safe ok"}})
        (d_ev / "events.visibility.log").write_text(
            nested + "\n" + bad_changes + "\n" + good_ev + "\n", encoding="utf-8", newline="",
        )
        code_ev, body_ev = _get_json(srv, "/api/workbench/stream/run-deep-ev?after=0&limit=10")
        assert code_ev == 200
        assert body_ev["source"] == "events"
        assert len(body_ev["chunks"]) == 3
        assert body_ev["chunks"][1]["kind"] == "change"
        assert body_ev["chunks"][2]["text"] == "safe ok"

        # 5. Huge >2 MiB log jumps cleanly to tail window with reset=True and truncated=True.
        d_big = _make_run(p, root, "run-huge", state="finished", bg_lines=None)
        big_line = ("A" * 200) + "\n"
        (d_big / "bg.log").write_text(big_line * 11500, encoding="utf-8", newline="")  # ~2.3 MiB
        code_big, body_big = _get_json(srv, "/api/workbench/stream/run-huge?after=0&limit=5")
        assert code_big == 200
        assert body_big["reset"] is True
        assert body_big["truncated"] is True
        assert body_big["cursor"] > 0
        assert len(body_big["chunks"]) == 5

        # 6. Chinese/emoji output stays strictly bounded under MAX_BYTES after ASCII JSON escaping.
        d_zh = _make_run(p, root, "run-cjk", state="finished", bg_lines=["中" * 400 for _ in range(40)])
        code_zh, body_zh = _get_json(srv, "/api/workbench/stream/run-cjk?after=0&limit=200")
        assert code_zh == 200
        encoded_len = len(json.dumps(body_zh["chunks"], ensure_ascii=True).encode("ascii"))
        assert encoded_len <= 65536
        assert body_zh["truncated"] is True

        # 7. Validation: non-integer / negative after/limit -> 400; missing token -> 403; traversal -> 404.
        for bad_q in ("?after=abc", "?after=-5", "?limit=-1", "?limit=1.5", "?after=" + "9" * 30):
            with pytest.raises(urllib.error.HTTPError) as exc_q:
                _get_json(srv, "/api/workbench/stream/run-stream-done" + bad_q)
            assert exc_q.value.code == 400

        with pytest.raises(urllib.error.HTTPError) as exc_tok:
            _get_json(srv, "/api/workbench/stream/run-stream-done", with_token=False)
        assert exc_tok.value.code == 403

        with pytest.raises(urllib.error.HTTPError) as exc_path:
            _get_json(srv, "/api/workbench/stream/..%2Fsecret")
        assert exc_path.value.code == 404

        # 8. Static asset isolation: /stream_surface.js is served on workbench (200) and hidden on overview (404).
        req_js = urllib.request.Request(f"http://127.0.0.1:{srv.port}/stream_surface.js")
        with urllib.request.urlopen(req_js, timeout=10) as resp_js:
            assert resp_js.status == 200

    with _running_ui(p, root, workbench=False) as srv_ov:
        with pytest.raises(urllib.error.HTTPError) as exc_ov:
            urllib.request.urlopen(f"http://127.0.0.1:{srv_ov.port}/stream_surface.js", timeout=10)
        assert exc_ov.value.code == 404


def test_workbench_health_endpoint_reports_readonly_guardrails_receipts_and_corrupt_handling(tmp_path):
    """GET /api/workbench/health/<project_key> exposes dry-run #1500 guardrails + #1499 counts and survives deep/corrupt JSON."""
    root = tmp_path / "proj"
    root.mkdir()
    project.init(root)
    p = Paths(tmp_path / "hub")
    _make_run(p, root, "run-health-1", state="finished", bg_lines=["ok"])

    old_rep = root / ".ccx" / "reports" / "old.log"
    old_rep.parent.mkdir(parents=True, exist_ok=True)
    old_rep.write_text("old report\n", encoding="utf-8")
    old_ts = time.time() - 45 * 86400
    os.utime(old_rep, (old_ts, old_ts))
    receipts_file = root / ".ccx" / "handoff.receipts.json"
    receipts_file.write_text(json.dumps({
        "v": 1,
        "items": {
            "h1": {"handoff_id": "h1", "kind": "handoff", "state": "delivered", "from": "codex", "to": "claude", "updated_at": "2026-12-21T01:00:00Z"},
            "h2": {"handoff_id": "h2", "kind": "handoff", "state": "accepted", "from": "codex", "to": "claude", "updated_at": "2026-12-21T02:00:00Z"},
            "h3": {"handoff_id": "h3", "kind": "handoff", "state": "blocked", "from": "claude", "to": "codex", "reason": "ci red", "updated_at": "2026-12-21T03:00:00Z"},
            "r1": {"handoff_id": "r1", "kind": "receipt", "state": "accepted", "from": "claude", "to": "codex", "updated_at": "2026-12-21T03:01:00Z"},
        },
    }), encoding="utf-8")

    with _running_ui(p, root) as srv:
        _, snap = _get_json(srv, "/api/workbench")
        proj_key = snap["projects"][0]["key"]
        code, health = _get_json(srv, f"/api/workbench/health/{proj_key}")
        assert code == 200
        assert health["mode"] == "dry-run"
        assert health["guardrails"]["reports_candidates"] == 1
        assert health["receipts"]["counts"] == {"delivered": 1, "read": 0, "accepted": 1, "blocked": 1}
        assert len(health["receipts"]["recent"]) == 3
        assert old_rep.exists()

        # Malformed unhashable `state` type (list instead of str) must NOT raise HTTP 500.
        receipts_file.write_text(json.dumps({
            "v": 1,
            "items": {"h1": {"handoff_id": "h1", "kind": "handoff", "state": ["bad"]}},
        }), encoding="utf-8")
        code_type, health_type = _get_json(srv, f"/api/workbench/health/{proj_key}")
        assert code_type == 200
        assert health_type["receipts"]["recent"][0]["state"] == "unknown"

        # Deeply nested handoff.receipts.json must degrade gracefully to error="unreadable", never HTTP 500.
        receipts_file.write_text("[" * 1500 + "1" + "]" * 1500, encoding="utf-8")
        code_bad, health_bad = _get_json(srv, f"/api/workbench/health/{proj_key}")
        assert code_bad == 200
        assert health_bad["receipts"]["error"] == "unreadable"

        # Unknown 32-hex project key returns 404.
        with pytest.raises(urllib.error.HTTPError) as exc_p:
            _get_json(srv, "/api/workbench/health/" + "0" * 32)
        assert exc_p.value.code == 404


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_stream_surface_js_supports_readonly_ring_buffer_reset_timer_dedup_and_pty_transport():
    """stream_surface.js caps ring buffer, deduplicates timers, resets on truncation, and upgrades cleanly to Step B PTY."""
    script_path = STATIC / "stream_surface.js"
    assert script_path.is_file(), "ccx/ui_static/stream_surface.js must exist"

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.argv[1], "utf8");

class El {
  constructor(tag) {
    this.tag = tag; this.kids = []; this.own = ""; this.className = ""; this.value = "";
    this.hidden = false; this.disabled = false; this.dataset = {}; this.attrs = {};
    this.scrollTop = 0; this.scrollHeight = 100;
  }
  get textContent() { return this.own + this.kids.map(k => k instanceof El ? k.textContent : String(k)).join(""); }
  set textContent(v) { this.own = String(v); this.kids = []; }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.own = ""; this.kids = k; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  *all() { for (const k of this.kids) if (k instanceof El) { yield k; yield* k.all(); } }
}

const activeTimers = new Map();
let nextTimerId = 1;
const sandbox = {
  window: {},
  document: { createElement: t => new El(t) },
  setTimeout: (fn) => { const id = nextTimerId++; activeTimers.set(id, fn); return id; },
  clearTimeout: (id) => { activeTimers.delete(id); },
  navigator: { clipboard: { writeText: async () => {} } },
};
sandbox.window = sandbox;
vm.runInNewContext(code, sandbox);

(async () => {
  const api = sandbox.CcxStreamSurface;
  if (!api || typeof api.create !== "function" || typeof api.registerTransport !== "function") {
    throw new Error("CcxStreamSurface API missing");
  }

  // 1. Step A: Read-only transport with bounded ring buffer, timer dedup, reset cursor rewind, and source-switch rewind
  const rootA = new El("div");
  const urls = [];
  let call = 0;
  const mockFetch = async (url) => {
    urls.push(url);
    call++;
    if (call === 1) {
      const chunks = Array.from({ length: 8 }, (_, i) => ({ seq: i * 10, kind: "stdout", text: "line-" + i }));
      return {
        ok: true,
        json: async () => ({
          schema: "ccx.stream.v1", mode: "readonly",
          capabilities: { writable: false, resize: false, pty: false },
          run_id: "r1", status: "running", source: "bg.log",
          cursor: 0, next_cursor: 80, reset: false, truncated: false, eof: false, chunks,
        }),
      };
    }
    if (call === 2) {
      return {
        ok: true,
        json: async () => ({
          schema: "ccx.stream.v1", mode: "readonly",
          capabilities: { writable: false, resize: false, pty: false },
          run_id: "r1", status: "running", source: "bg.log",
          cursor: 0, next_cursor: 12, reset: true, truncated: false, eof: false,
          chunks: [{ seq: 0, kind: "stdout", text: "after-reset" }],
        }),
      };
    }
    if (call === 3) {
      // Simulate switching source while client carried cursor=12 -> client must discard misaligned slice and rewind to after=0.
      return {
        ok: true,
        json: async () => ({
          schema: "ccx.stream.v1", mode: "readonly",
          capabilities: { writable: false, resize: false, pty: false },
          run_id: "r1", status: "running", source: "events",
          cursor: 12, next_cursor: 50, reset: false, truncated: false, eof: false,
          chunks: [{ seq: 12, kind: "event", text: "misaligned" }],
        }),
      };
    }
    return {
      ok: true,
      json: async () => ({
        schema: "ccx.stream.v1", mode: "readonly",
        capabilities: { writable: false, resize: false, pty: false },
        run_id: "r1", status: "finished", source: "events",
        cursor: 0, next_cursor: 20, reset: false, truncated: false, eof: true,
        chunks: [{ seq: 0, kind: "event", text: "clean-from-zero" }],
      }),
    };
  };
  const instA = api.create(rootA, {
    runId: "r1", token: "tok", lang: "en", maxLines: 5, fetchFn: mockFetch,
  });
  await instA.pollOnce();
  const renderedA = instA.getLines();
  if (renderedA.length !== 5 || renderedA[0].text !== "line-3" || renderedA[4].text !== "line-7") {
    throw new Error("Ring buffer failed: " + JSON.stringify(renderedA));
  }
  if (activeTimers.size !== 1) {
    throw new Error("Expected exactly 1 scheduled timer, got " + activeTimers.size);
  }
  // Second poll with reset=true and next_cursor=12 < 80
  await instA.pollOnce();
  if (instA.getLines().length !== 1 || instA.getLines()[0].text !== "after-reset") {
    throw new Error("Reset handling failed: " + JSON.stringify(instA.getLines()));
  }
  // Third poll MUST send after=12 (proving cursor rewound from 80 to 12), and seeing source switch discards misaligned slice
  await instA.pollOnce();
  if (!urls[2].includes("after=12")) {
    throw new Error("Cursor did not rewind to 12 on 3rd poll: " + urls[2]);
  }
  if (instA.getLines().length !== 0) {
    throw new Error("Misaligned source-switch slice was not discarded: " + JSON.stringify(instA.getLines()));
  }
  // Fourth poll MUST send after=0 and render clean-from-zero, clearing timers on eof
  await instA.pollOnce();
  if (!urls[3].includes("after=0")) {
    throw new Error("Source-switch did not rewind to after=0: " + urls[3]);
  }
  if (instA.getLines().length !== 1 || instA.getLines()[0].text !== "clean-from-zero") {
    throw new Error("Clean replay after source-switch failed: " + JSON.stringify(instA.getLines()));
  }
  if (activeTimers.size !== 0) {
    throw new Error("Timers leaked after eof: " + activeTimers.size);
  }
  const inputA = [...rootA.all()].find(e => e.dataset.role === "pty-input");
  if (!inputA || !inputA.hidden) {
    throw new Error("Read-only mode must hide PTY input bar");
  }
  instA.destroy();

  // 2. NaN maxLines genuinely falls back to DEFAULT_MAX_LINES (1000) when >1000 lines arrive.
  const rootNaN = new El("div");
  const manyChunks = Array.from({ length: 1005 }, (_, i) => ({ seq: i, kind: "stdout", text: "n-" + i }));
  const instNaN = api.create(rootNaN, {
    runId: "r-nan", maxLines: NaN, fetchFn: async () => ({
      ok: true,
      json: async () => ({
        schema: "ccx.stream.v1", mode: "readonly",
        capabilities: { writable: false, resize: false, pty: false },
        run_id: "r-nan", status: "finished", source: "bg.log",
        cursor: 0, next_cursor: 1005, reset: false, truncated: false, eof: true, chunks: manyChunks,
      }),
    }),
  });
  await instNaN.pollOnce();
  if (instNaN.getLines().length !== 1000 || instNaN.getLines()[0].text !== "n-5") {
    throw new Error("NaN maxLines fallback failed: len=" + instNaN.getLines().length);
  }
  instNaN.destroy();

  // 3. Step B: Register pluggable PTY transport without changing UI component code
  const sent = [];
  api.registerTransport("pty", () => ({
    mode: "pty",
    capabilities: { writable: true, resize: true, pty: true },
    connect(handlers) {
      handlers.onChunk([{ seq: 0, kind: "pty", text: "$ ready" }]);
    },
    sendInput(data) { sent.push(data); },
    resize() {},
    disconnect() {},
  }));

  const rootB = new El("div");
  const instB = api.create(rootB, { runId: "r2", transportName: "pty", lang: "en" });
  const inputB = [...rootB.all()].find(e => e.dataset.role === "pty-input");
  if (!inputB || inputB.hidden) {
    throw new Error("PTY mode must reveal interactive input bar");
  }
  instB.sendInput("ls -la\n");
  if (sent[0] !== "ls -la\n") {
    throw new Error("PTY sendInput did not reach registered transport");
  }
  instB.destroy();
  console.log(JSON.stringify({ ok: true }));
})().catch(e => { console.error(e.stack || e); process.exit(1); });
"""
    res = subprocess.run([shutil.which("node"), "-e", harness, str(script_path)],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["ok"] is True
