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

        # 6. Chinese/emoji output AND huge non-ASCII timestamp stay strictly bounded under MAX_BYTES.
        d_zh = _make_run(p, root, "run-cjk", state="finished", bg_lines=["中" * 400 for _ in range(40)])
        code_zh, body_zh = _get_json(srv, "/api/workbench/stream/run-cjk?after=0&limit=200")
        assert code_zh == 200
        encoded_len = len(json.dumps(body_zh["chunks"], ensure_ascii=True).encode("ascii"))
        assert encoded_len <= 65536
        assert body_zh["truncated"] is True

        d_ts = _make_run(p, root, "run-huge-ts", state="finished", bg_lines=None)
        (d_ts / "events.visibility.log").write_text(
            json.dumps({"timestamp": "中" * 5000, "item": {"type": "agent_message", "text": "ok"}}) + "\n",
            encoding="utf-8",
            newline="",
        )
        code_ts, body_ts = _get_json(srv, "/api/workbench/stream/run-huge-ts?after=0&limit=10")
        assert code_ts == 200
        assert len(body_ts["chunks"][0]["ts"]) <= 64
        assert len(json.dumps(body_ts["chunks"], ensure_ascii=True).encode("ascii")) <= 65536

        # 6b. No-newline >2 MiB single line jumps cleanly to tail window without hanging or exceeding MAX_BYTES.
        d_noln = _make_run(p, root, "run-noln", state="finished", bg_lines=None)
        (d_noln / "bg.log").write_bytes(b"X" * (2 * 1024 * 1024 + 100000))
        code_nl, body_nl = _get_json(srv, "/api/workbench/stream/run-noln?after=0&limit=5")
        assert code_nl == 200
        assert body_nl["reset"] is True
        assert body_nl["truncated"] is True
        assert len(body_nl["chunks"]) == 1
        assert len(json.dumps(body_nl["chunks"], ensure_ascii=True).encode("ascii")) <= 65536

        # 6c. source="summary" pagination must NOT set reset=True for 0 < after <= total_bytes,
        #     and must reset=True only when after > total_bytes.
        d_sum = p.runs / "run-summary"
        d_sum.mkdir(parents=True, exist_ok=True)
        ledger.write_record(d_sum, {
            "run_id": "run-summary", "ts": time.time(), "state": "finished", "to": "codex", "cwd": str(root),
            "brief": "Summary test", "result": {"summary": "\n".join(f"sum-{i}" for i in range(5))},
        })
        code_s1, body_s1 = _get_json(srv, "/api/workbench/stream/run-summary?after=0&limit=2")
        assert code_s1 == 200 and body_s1["source"] == "summary" and body_s1["reset"] is False
        assert body_s1["next_cursor"] == 2 and [c["text"] for c in body_s1["chunks"]] == ["sum-0", "sum-1"]

        code_s2, body_s2 = _get_json(srv, "/api/workbench/stream/run-summary?after=2&limit=2")
        assert code_s2 == 200 and body_s2["source"] == "summary" and body_s2["reset"] is False
        assert body_s2["cursor"] == 2 and body_s2["next_cursor"] == 4
        assert [c["text"] for c in body_s2["chunks"]] == ["sum-2", "sum-3"]

        code_s3, body_s3 = _get_json(srv, "/api/workbench/stream/run-summary?after=99&limit=2")
        assert code_s3 == 200 and body_s3["reset"] is True and body_s3["cursor"] == 0
        assert [c["text"] for c in body_s3["chunks"]] == ["sum-0", "sum-1"]

        # 6d. source="none" resets cursor when after > 0, and transitions cleanly when bg.log appears.
        #     Also verify non-string `state` in run.json normalizes to "unknown".
        d_none = p.runs / "run-none"
        d_none.mkdir(parents=True, exist_ok=True)
        ledger.write_record(d_none, {
            "run_id": "run-none", "ts": time.time(), "state": ["bad"], "to": "codex", "cwd": str(root),
            "brief": "Empty run",
        })
        code_n0, body_n0 = _get_json(srv, "/api/workbench/stream/run-none?after=0&limit=10")
        assert code_n0 == 200 and body_n0["source"] == "none" and body_n0["reset"] is False
        assert body_n0["status"] == "unknown"
        code_n1, body_n1 = _get_json(srv, "/api/workbench/stream/run-none?after=25&limit=10")
        assert code_n1 == 200 and body_n1["source"] == "none" and body_n1["reset"] is True
        assert body_n1["cursor"] == 0 and body_n1["next_cursor"] == 0
        (d_none / "bg.log").write_text("arrived\n", encoding="utf-8", newline="")
        code_n2, body_n2 = _get_json(srv, "/api/workbench/stream/run-none?after=0&limit=10")
        assert code_n2 == 200 and body_n2["source"] == "bg.log" and body_n2["reset"] is False
        assert [c["text"] for c in body_n2["chunks"]] == ["arrived"]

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


def test_workbench_health_endpoint_reports_readonly_guardrails_receipts_and_corrupt_handling(tmp_path, monkeypatch):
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

        # Oversized (> 2 MiB) handoff.receipts.json degrades to error="too_large".
        receipts_file.write_bytes(b" " * (2 * 1024 * 1024 + 16))
        code_big, health_big = _get_json(srv, f"/api/workbench/health/{proj_key}")
        assert code_big == 200
        assert health_big["receipts"]["present"] is True
        assert health_big["receipts"]["error"] == "too_large"

        # Out-of-repo / unsafe symlink path degrades to error="unsafe_path".
        from ccx import gitpaths
        orig_stays = gitpaths._path_stays_inside
        monkeypatch.setattr(
            gitpaths, "_path_stays_inside",
            lambda candidate, base: False if candidate.name == "handoff.receipts.json" else orig_stays(candidate, base),
        )
        code_unsafe, health_unsafe = _get_json(srv, f"/api/workbench/health/{proj_key}")
        assert code_unsafe == 200
        assert health_unsafe["receipts"]["error"] == "unsafe_path"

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
    if (call === 4) {
      return {
        ok: true,
        json: async () => ({
          schema: "ccx.stream.v1", mode: "readonly",
          capabilities: { writable: false, resize: false, pty: false },
          run_id: "r1", status: "running", source: "events",
          cursor: 0, next_cursor: 20, reset: false, truncated: false, eof: false,
          chunks: [{ seq: 0, kind: "event", text: "clean-from-zero" }],
        }),
      };
    }
    // Fifth poll switches source back to "none" with eof=true -> stale source label must clear.
    return {
      ok: true,
      json: async () => ({
        schema: "ccx.stream.v1", mode: "readonly",
        capabilities: { writable: false, resize: false, pty: false },
        run_id: "r1", status: "finished", source: "none",
        cursor: 0, next_cursor: 0, reset: true, truncated: false, eof: true, chunks: [],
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
  // Fourth poll MUST send after=0 and render clean-from-zero
  await instA.pollOnce();
  if (!urls[3].includes("after=0")) {
    throw new Error("Source-switch did not rewind to after=0: " + urls[3]);
  }
  if (instA.getLines().length !== 1 || instA.getLines()[0].text !== "clean-from-zero") {
    throw new Error("Clean replay after source-switch failed: " + JSON.stringify(instA.getLines()));
  }
  // Live language switching updates toolbar labels in-place without dropping buffered lines.
  instA.setLang("zh");
  const zhText = rootA.textContent;
  const zhFilter = [...rootA.all()].find(e => e.className === "stream-filter");
  if (!zhText.includes("暂停跟随") || !zhFilter || zhFilter.placeholder !== "筛选输出…" || instA.getLines().length !== 1) {
    throw new Error("setLang('zh') failed: " + zhText);
  }
  // Fifth poll returns source="none" + eof=true -> clears stale "events" label and stops timers.
  await instA.pollOnce();
  const statEl = [...rootA.all()].find(e => e.className.includes("stream-status"));
  if (!statEl || statEl.textContent.includes("events")) {
    throw new Error("Stale sourceText not cleared on source=none: " + (statEl && statEl.textContent));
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

  // The raw output lies in a pack: said above what is left of it, with the command that brings it back.
  for (const chunks of [[], [{ seq: 0, kind: "summary", text: "all done" }]]) {
    const rootP = new El("div");
    const instP = api.create(rootP, {
      runId: "r-away", lang: "en", fetchFn: async () => ({
        ok: true,
        json: async () => ({
          schema: "ccx.stream.v1", mode: "readonly", run_id: "r-away", status: "finished", source: "summary",
          cursor: 0, next_cursor: chunks.length, reset: false, truncated: false, eof: true, chunks,
          put_away: { bring_back: "ccx project prune --restore r-away" },
        }),
      }),
    });
    await instP.pollOnce();
    if (!rootP.textContent.includes("not deleted") || !rootP.textContent.includes("--restore r-away")
        || (chunks.length && !rootP.textContent.includes("all done"))) {
      throw new Error("put_away not shown: " + rootP.textContent);
    }
    instP.destroy();
  }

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


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_workbench_js_preserves_stream_in_place_handles_changed_lang_unreadable_and_health():
    """workbench.js updates header in-place without detaching stream host, recovers from transient changed, syncs lang, cleans up unreadable, and localizes health errors."""
    import re
    html = (STATIC / "workbench.html").read_text("utf-8")
    ids = re.findall(r'\bid="([\w-]+)"', html)
    stream_js = (STATIC / "stream_surface.js").read_text("utf-8")
    wb_js = (STATIC / "workbench.js").read_text("utf-8")

    harness = r"""
const vm = require("vm");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
class El {
  constructor(tag) {
    Object.assign(this, {
      tag, kids: [], own: "", id: "", className: "", value: "", placeholder: "",
      hidden: false, disabled: false, open: false, dataset: {}, attrs: {},
      scrollTop: 0, scrollHeight: 200, replaceCount: 0,
    });
    const set = new Set();
    this.classList = {
      add: x => set.add(x), remove: (...x) => x.forEach(v => set.delete(v)),
      contains: x => set.has(x), toggle: (x, on) => (on ?? !set.has(x)) ? set.add(x) : set.delete(x),
    };
  }
  get textContent() { return this.own + this.kids.map(k => k instanceof El ? k.textContent : String(k)).join(""); }
  set textContent(v) { this.own = String(v); this.kids = []; }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.replaceCount++; this.own = ""; this.kids = k; }
  *all() { for (const k of this.kids) if (k instanceof El) { yield k; yield* k.all(); } }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  focus() {} setSelectionRange() {}
  querySelector(sel) {
    if (sel.includes("aria-pressed=true")) return [...this.all()].find(e => e.attrs["aria-pressed"] === "true") || null;
    return null;
  }
  showModal() { this.open = true; }
  close() { this.open = false; this.onclose?.(); }
}

const fixed = new Map(input.ids.map(id => [id, new El("div")]));
const find = id => fixed.get(id) || [...fixed.values()].flatMap(e => [...e.all()]).find(e => e.id === id) || null;
const made = () => [...fixed.values()].flatMap(e => [...e.all()]);
const store = { "ccx-lang": "zh" };
const storage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
const intervals = [];
const timers = new Map();
let nextTimer = 1;

const projKey = "a".repeat(32);
const taskKey = "b".repeat(32);
let taskStatus = "running";
let taskRev = "rev-1";
let taskHeartbeat = 1700000001;
let taskUnreadable = false;
let failDetailChangedOnce = false;
let healthQueue = [
  { mode: "dry-run", guardrails: { handoffs_total: 4, handoffs_candidates: 1, reports_total: 2, reports_candidates: 1, worktrees_candidates: 0, errors_count: 0 }, receipts: { present: true, error: "unreadable", counts: { delivered: 0, read: 0, accepted: 0, blocked: 0 }, recent: [] } },
  { mode: "dry-run", guardrails: { handoffs_total: 4, handoffs_candidates: 1, reports_total: 2, reports_candidates: 1, worktrees_candidates: 0, errors_count: 0 }, receipts: { present: true, error: "too_large", counts: { delivered: 0, read: 0, accepted: 0, blocked: 0 }, recent: [] } },
  { mode: "dry-run", guardrails: { handoffs_total: 4, handoffs_candidates: 1, reports_total: 2, reports_candidates: 1, worktrees_candidates: 0, errors_count: 0 }, receipts: { present: false, error: "unsafe_path", counts: { delivered: 0, read: 0, accepted: 0, blocked: 0 }, recent: [] } },
];

function makeTask() {
  return {
    key: taskKey, project: projKey, run_id: "run-live-1", source: "run",
    title: "Live test task", worker: "codex", model: "gpt", mode: "write",
    status: taskStatus, revision: taskRev, at: 1700000000, heartbeat: taskHeartbeat,
    owner_alive: taskStatus === "running", activity: null, overlap: [], changed: [],
    unreadable: taskUnreadable,
    summary: "Summary text", actions: [], facts: { execution: taskStatus === "running" ? "running" : "finished", delivery: "done", check: "passed", review: "pending", decision: "pending" },
    issues: [], files: [], related: [], handoffs: [], usage: { count: 1, seconds: 10 }, attempts: [],
  };
}
function makeIndex() {
  return {
    lang: "zh", days: 7, demo: false, generated: 1700000010, incomplete: false,
    attention: ["review", "asks", "stuck"],
    seen: { state: "ok", unreadable: [] },
    projects: [{ key: projKey, name: "demo-proj", path: "/tmp/demo", counts: { [taskStatus]: 1 }, progress: { accepted: 0, total: 1 } }],
    tasks: [makeTask()],
  };
}

let streamPolls = 0;
const sandbox = {
  window: {},
  location: { hash: "#k=tok", pathname: "/workbench", search: "" },
  history: { replaceState() {} },
  navigator: { language: "zh-CN", clipboard: { writeText: async () => {} } },
  matchMedia: () => ({ matches: false }),
  document: {
    getElementById: find, documentElement: new El("html"), body: new El("body"), hidden: false,
    createElement: t => new El(t), createElementNS: (_, t) => new El(t), addEventListener() {},
    querySelectorAll: () => [], querySelector: () => null,
  },
  setInterval: (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; },
  setTimeout: (fn) => { const id = nextTimer++; timers.set(id, fn); return id; },
  clearTimeout: (id) => { timers.delete(id); },
  fetch: async (path) => {
    if (path.startsWith("/api/alive")) return { ok: true, status: 200, json: async () => ({}) };
    if (path === "/api/workbench") return { ok: true, status: 200, json: async () => makeIndex() };
    if (path === "/api/workbench/" + taskKey) {
      if (failDetailChangedOnce) {
        failDetailChangedOnce = false;
        return { ok: false, status: 409, json: async () => ({ error: "changed" }) };
      }
      return { ok: true, status: 200, json: async () => makeTask() };
    }
    if (path.startsWith("/api/workbench/stream/run-live-1")) {
      streamPolls++;
      return {
        ok: true, status: 200,
        json: async () => ({
          schema: "ccx.stream.v1", mode: "readonly",
          capabilities: { writable: false, resize: false, pty: false },
          run_id: "run-live-1", status: taskStatus, source: "bg.log",
          cursor: 0, next_cursor: 10, reset: false, truncated: false, eof: false,
          chunks: streamPolls === 1 ? [{ seq: 0, kind: "stdout", text: "live-line-1" }] : [],
        }),
      };
    }
    if (path === "/api/workbench/health/" + projKey) {
      return { ok: true, status: 200, json: async () => healthQueue.shift() };
    }
    throw new Error("Unexpected fetch: " + path);
  },
};
sandbox.window = sandbox;
sandbox.window.localStorage = storage;
sandbox.window.sessionStorage = storage;

vm.runInNewContext(input.stream_js, sandbox);
vm.runInNewContext(input.wb_js, sandbox);

const settle = async () => { for (let i = 0; i < 25; i++) await new Promise(setImmediate); };
const click = async (e) => { await e.onclick({ currentTarget: e }); await settle(); };

(async () => {
  await settle();
  // 1. Open Live stream tab
  const streamTab = [...find("detail").all()].find(e => e.dataset.tab === "stream");
  if (!streamTab) throw new Error("Missing Live stream tab");
  await click(streamTab);

  const detailEl = find("detail");
  const hostBefore = detailEl.kids.find(k => k.className === "stream-host");
  if (!hostBefore) throw new Error("stream-host not mounted in #detail");
  const replaceCountAfterMount = detailEl.replaceCount;
  if (!detailEl.textContent.includes("执行中")) throw new Error("Expected initial running badge");

  // 2. Simulate 5s background refresh with status transition (running -> review) & heartbeat change
  const refreshTick = intervals.find(x => x.ms === 5000).fn;
  taskStatus = "review";
  taskRev = "rev-2";
  taskHeartbeat = 1700000099;
  refreshTick();
  await settle();

  const hostAfter = detailEl.kids.find(k => k.className === "stream-host");
  if (hostAfter !== hostBefore) throw new Error("stream-host was recreated/detached on background refresh");
  if (detailEl.replaceCount !== replaceCountAfterMount) {
    throw new Error("#detail.replaceChildren was called during preserveStream (would reset scrollTop & blur input)");
  }
  if (!detailEl.textContent.includes("待验收")) {
    throw new Error("Header badge did not update to 待验收 on status transition: " + detailEl.textContent);
  }

  // 3. Transient "changed" error on background refresh preserves stream AND clears lastIndex so next tick catches up
  taskStatus = "accepted";
  taskRev = "rev-3";
  failDetailChangedOnce = true;
  refreshTick();
  await settle();
  if (detailEl.kids.find(k => k.className === "stream-host") !== hostBefore) {
    throw new Error("Transient changed error destroyed stream host");
  }
  if (!detailEl.textContent.includes("待验收")) {
    throw new Error("Expected previous header preserved during transient changed");
  }
  // Next 5s tick (with NO new disk change!) must retry and update header to 已验收
  refreshTick();
  await settle();
  if (!detailEl.textContent.includes("已验收")) {
    throw new Error("Header stayed stale after transient changed recovery: " + detailEl.textContent);
  }

  // 4. Language toggle while on Live stream tab updates both header and stream toolbar in place without detaching
  await click(find("language"));
  if (detailEl.replaceCount !== replaceCountAfterMount) {
    throw new Error("Language toggle detached stream-host");
  }
  if (!detailEl.textContent.includes("Pause follow") || !detailEl.textContent.includes("Accepted")) {
    throw new Error("Language toggle did not update stream toolbar + header: " + detailEl.textContent);
  }

  // 5. Health bar renders localized receipts.error in EN and ZH
  const projBtn = [...find("projects").all()].find(e => e.title === "/tmp/demo");
  await click(projBtn);
  const runHealth = async () => {
    const hbBtn = [...find("healthbar").all()].find(e => e.tag === "button");
    await click(hbBtn);
    return find("healthbar").textContent;
  };
  const h1 = await runHealth(); // EN unreadable
  if (!h1.includes("Receipts error: unreadable")) throw new Error("Missing EN unreadable chip: " + h1);
  await click(find("language")); // back to ZH
  const h2 = await runHealth(); // ZH too_large
  if (!h2.includes("交接回执异常：文件过大")) throw new Error("Missing ZH too_large chip: " + h2);
  const h3 = await runHealth(); // ZH unsafe_path
  if (!h3.includes("交接回执异常：路径受限")) throw new Error("Missing ZH unsafe_path chip: " + h3);

  // 6. Re-open Live stream tab, then record becomes unreadable -> old stream timers MUST be destroyed
  const streamTab2 = [...find("detail").all()].find(e => e.dataset.tab === "stream");
  await click(streamTab2);
  const timersBeforeUnreadable = timers.size;
  if (timersBeforeUnreadable < 1) throw new Error("Expected active stream poll timer before unreadable");
  taskUnreadable = true;
  taskRev = "rev-4";
  refreshTick();
  await settle();
  if (timers.size !== 0) {
    throw new Error("Stream timer leaked when record became unreadable: timers=" + timers.size);
  }

  console.log(JSON.stringify({ ok: true }));
})().catch(e => { console.error(e.stack || e); process.exit(1); });
"""
    res = subprocess.run(
        [shutil.which("node"), "-e", harness],
        input=json.dumps({"ids": ids, "stream_js": stream_js, "wb_js": wb_js}),
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["ok"] is True
