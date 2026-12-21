"""A+B Console Step 1: unified read-only live stream API, guardrails/handoff health radar, and pluggable StreamSurface."""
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
def _running_ui(p: Paths, root: Path):
    srv = ui.UI(p, root, days=7, workbench=True)
    th = threading.Thread(target=srv.serve, daemon=True)
    th.start()
    try:
        yield srv
    finally:
        srv.stop()
        th.join(timeout=5)


def _get_json(srv: ui.UI, path: str):
    req = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", headers={"X-CCX-Token": srv.token})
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


def test_workbench_stream_endpoint_incremental_cursor_caps_and_schema(tmp_path):
    """GET /api/workbench/stream/<run_id> returns unified Step-A/Step-B schema with bounded cursor pagination."""
    root = tmp_path / "proj"
    root.mkdir()
    project.init(root)
    p = Paths(tmp_path / "hub")
    lines = [f"step line {i:03d}" for i in range(15)]
    _make_run(p, root, "run-stream-1", state="running", bg_lines=lines)

    with _running_ui(p, root) as srv:
        # First chunk: cursor 0, limit 6 -> returns lines 0..5, next_cursor=6, eof=False (running)
        code, body1 = _get_json(srv, "/api/workbench/stream/run-stream-1?after=0&limit=6")
        assert code == 200
        assert body1["schema"] == "ccx.stream.v1"
        assert body1["mode"] == "readonly"
        assert body1["capabilities"] == {"writable": False, "resize": False, "pty": False}
        assert body1["run_id"] == "run-stream-1"
        assert body1["status"] == "running"
        assert body1["source"] == "bg.log"
        assert body1["cursor"] == 0
        assert body1["next_cursor"] == 6
        assert body1["eof"] is False
        assert [c["text"] for c in body1["chunks"]] == lines[:6]

        # Second chunk: after=6, limit=20 -> returns lines 6..14, next_cursor=15
        code2, body2 = _get_json(srv, "/api/workbench/stream/run-stream-1?after=6&limit=20")
        assert code2 == 200
        assert body2["next_cursor"] == 15
        assert [c["text"] for c in body2["chunks"]] == lines[6:]

        # Finished run reaches eof=True once all lines are read.
        _make_run(p, root, "run-stream-done", state="finished", bg_lines=["done line"])
        code3, body3 = _get_json(srv, "/api/workbench/stream/run-stream-done?after=0&limit=20")
        assert code3 == 200
        assert body3["status"] == "finished"
        assert body3["eof"] is True
        assert [c["text"] for c in body3["chunks"]] == ["done line"]

        # Invalid run_id (path traversal) is rejected with 404.
        with pytest.raises(urllib.error.HTTPError) as exc:
            _get_json(srv, "/api/workbench/stream/..%2Fsecret")
        assert exc.value.code == 404


def test_workbench_health_endpoint_reports_readonly_guardrails_and_receipt_counts(tmp_path):
    """GET /api/workbench/health/<project_key> exposes dry-run #1500 guardrails + #1499 handoff receipt counts."""
    root = tmp_path / "proj"
    root.mkdir()
    project.init(root)
    p = Paths(tmp_path / "hub")
    _make_run(p, root, "run-health-1", state="finished", bg_lines=["ok"])

    # Seed an old report file (>30 days) and a sample handoff.receipts.json (read-only check).
    old_rep = root / ".ccx" / "reports" / "old.log"
    old_rep.parent.mkdir(parents=True, exist_ok=True)
    old_rep.write_text("old report\n", encoding="utf-8")
    old_ts = time.time() - 45 * 86400
    os.utime(old_rep, (old_ts, old_ts))
    (root / ".ccx" / "handoff.receipts.json").write_text(json.dumps({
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
        # Strictly read-only: old_rep must still exist untouched.
        assert old_rep.exists()


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_stream_surface_js_supports_readonly_ring_buffer_and_pluggable_pty_transport():
    """stream_surface.js works standalone in Node/DOM: caps ring buffer in Step A and upgrades cleanly to Step B PTY."""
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

const sandbox = {
  window: {},
  document: { createElement: t => new El(t) },
  setTimeout: () => 1,
  clearTimeout: () => {},
  navigator: { clipboard: { writeText: async () => {} } },
};
sandbox.window = sandbox;
vm.runInNewContext(code, sandbox);

(async () => {
  const api = sandbox.CcxStreamSurface;
  if (!api || typeof api.create !== "function" || typeof api.registerTransport !== "function") {
    throw new Error("CcxStreamSurface API missing");
  }

  // 1. Step A: Read-only transport with bounded ring buffer (maxLines = 5)
  const rootA = new El("div");
  const chunks = Array.from({ length: 8 }, (_, i) => ({ seq: i, kind: "stdout", text: "line-" + i }));
  const mockFetch = async () => ({
    ok: true,
    json: async () => ({
      schema: "ccx.stream.v1",
      mode: "readonly",
      capabilities: { writable: false, resize: false, pty: false },
      run_id: "r1",
      status: "finished",
      source: "bg.log",
      cursor: 0,
      next_cursor: 8,
      total_lines: 8,
      truncated: false,
      eof: true,
      chunks,
    }),
  });
  const instA = api.create(rootA, {
    runId: "r1",
    token: "tok",
    lang: "en",
    maxLines: 5,
    fetchFn: mockFetch,
  });
  await instA.pollOnce();
  const renderedA = instA.getLines();
  if (renderedA.length !== 5 || renderedA[0].text !== "line-3" || renderedA[4].text !== "line-7") {
    throw new Error("Ring buffer failed: " + JSON.stringify(renderedA));
  }
  const inputA = [...rootA.all()].find(e => e.dataset.role === "pty-input");
  if (!inputA || !inputA.hidden) {
    throw new Error("Read-only mode must hide PTY input bar");
  }
  instA.destroy();

  // 2. Step B: Register pluggable PTY transport without changing UI component code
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
  const instB = api.create(rootB, {
    runId: "r2",
    transportName: "pty",
    lang: "en",
  });
  const inputB = [...rootB.all()].find(e => e.dataset.role === "pty-input");
  if (!inputB || inputB.hidden) {
    throw new Error("PTY mode must reveal interactive input bar");
  }
  instB.sendInput("ls -la\n");
  if (sent[0] !== "ls -la\n") {
    throw new Error("PTY sendInput did not reach registered transport");
  }
  instB.destroy();
  console.log(JSON.stringify({ ok: true, stepA: renderedA.length, stepBSent: sent }));
})().catch(e => { console.error(e.stack || e); process.exit(1); });
"""
    res = subprocess.run([shutil.which("node"), "-e", harness, str(script_path)],
                         capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["ok"] is True
