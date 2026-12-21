"""A+B Console Step 1: strictly read-only incremental run stream and per-project guardrails/handoff radar.

Designed around a unified `ccx.stream.v1` contract so browser Step A (read-only incremental cursor polling)
and future desktop shell Step B (interactive PTY) share the exact same frontend component (`stream_surface.js`).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import guardrails, ledger
from .config import Paths

RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_LIMIT = 120
MAX_LIMIT = 250
MAX_BYTES = 65536
MAX_LINE_CHARS = 1000
MAX_TAIL_READ_BYTES = 2 * 1024 * 1024  # cap single-file read to 2 MiB to bound server memory


def _clip_line(text: str) -> str:
    clean = text.rstrip("\r\n")
    return clean if len(clean) <= MAX_LINE_CHARS else clean[: MAX_LINE_CHARS - 1] + "…"


def _format_event_line(raw: str) -> tuple[str, str, str | None]:
    """Turn one JSONL line from `events.visibility.log` into (kind, display_text, ts)."""
    try:
        ev = json.loads(raw)
    except ValueError:
        return "event", _clip_line(raw), None
    if not isinstance(ev, dict):
        return "event", _clip_line(raw), None
    ts = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None
    item = ev.get("item") if isinstance(ev.get("item"), dict) else None
    if item:
        itype = str(item.get("type") or "item")
        if itype == "command_execution":
            cmd = str(item.get("command") or "").strip()
            rc = item.get("exit_code")
            out = str(item.get("aggregated_output") or "").strip()
            parts = [f"$ {cmd}" if cmd else "$ (command)"]
            if rc is not None:
                parts.append(f"[exit {rc}]")
            if out:
                parts.append(out.splitlines()[0][:240])
            return "command", _clip_line(" ".join(parts)), ts
        if itype == "file_change":
            changes = item.get("changes") or []
            names = [str(c.get("path") or "") for c in changes if isinstance(c, dict) and c.get("path")]
            return "change", _clip_line("files: " + (", ".join(names[:8]) or "updated")), ts
        if itype == "agent_message":
            return "message", _clip_line(str(item.get("text") or "")), ts
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else None
    if msg and isinstance(msg.get("content"), list):
        names = []
        for blk in msg["content"]:
            if isinstance(blk, dict) and blk.get("type") == "tool_use":
                names.append(str(blk.get("name") or "tool"))
            elif isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                return "message", _clip_line(str(blk["text"])), ts
        if names:
            return "tool", _clip_line("tool: " + ", ".join(names[:6])), ts
    return "event", _clip_line(raw), ts


def _read_lines_bounded(path: Path) -> tuple[list[str], bool]:
    """Read lines from a log file with a hard 2 MiB ceiling so runaway logs cannot OOM the server."""
    size = path.stat().st_size
    truncated_head = False
    with path.open("rb") as fh:
        if size > MAX_TAIL_READ_BYTES:
            fh.seek(size - MAX_TAIL_READ_BYTES)
            raw = fh.read(MAX_TAIL_READ_BYTES)
            # Drop the partial first line after seeking into the middle of a file.
            nl = raw.find(b"\n")
            if nl >= 0:
                raw = raw[nl + 1:]
            truncated_head = True
        else:
            raw = fh.read()
    text = raw.decode("utf-8", errors="replace")
    return text.splitlines(), truncated_head


def read_stream(p: Paths, run_id: str, *, after: int = 0, limit: int = DEFAULT_LIMIT) -> dict:
    """Read an incremental bounded slice of a run's live output (read-only, Step A contract)."""
    if not RUN_ID_RE.fullmatch(run_id or ""):
        raise ValueError("invalid run_id")
    after_n = max(0, int(after))
    limit_n = max(1, min(MAX_LIMIT, int(limit)))

    run_dir = p.runs / run_id
    if not p.runs.is_dir() or not guardrails._path_stays_inside(run_dir, p.runs) or not run_dir.is_dir():
        raise FileNotFoundError("not found")

    rec: dict = {}
    rf = run_dir / "run.json"
    if rf.is_file() and guardrails._path_stays_inside(rf, p.runs):
        try:
            loaded = ledger.read_record(rf)
            if isinstance(loaded, dict):
                rec = loaded
        except (OSError, ValueError, RecursionError):
            rec = {}

    status = str(rec.get("state") or "unknown")
    bg_log = run_dir / "bg.log"
    ev_log = run_dir / "events.visibility.log"

    source = "none"
    raw_entries: list[tuple[str, str, str | None]] = []
    truncated = False

    if bg_log.is_file() and guardrails._path_stays_inside(bg_log, p.runs):
        source = "bg.log"
        lines, truncated = _read_lines_bounded(bg_log)
        raw_entries = [("stdout", _clip_line(ln), None) for ln in lines]
    elif ev_log.is_file() and guardrails._path_stays_inside(ev_log, p.runs):
        source = "events"
        lines, truncated = _read_lines_bounded(ev_log)
        raw_entries = [_format_event_line(ln) for ln in lines if ln.strip()]
    else:
        res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
        summary = str(res.get("summary") or rec.get("error") or "").strip()
        if summary:
            source = "summary"
            raw_entries = [("summary", _clip_line(ln), None) for ln in summary.splitlines()]

    total = len(raw_entries)
    start = min(after_n, total)
    chunks: list[dict] = []
    used_bytes = 0
    idx = start
    while idx < total and len(chunks) < limit_n:
        kind, text, ts = raw_entries[idx]
        est = len(text.encode("utf-8")) + 32
        if chunks and used_bytes + est > MAX_BYTES:
            truncated = True
            break
        chunks.append({"seq": idx, "ts": ts, "kind": kind, "text": text})
        used_bytes += est
        idx += 1

    eof = status != "running" and idx >= total
    return {
        "schema": "ccx.stream.v1",
        "mode": "readonly",
        "capabilities": {"writable": False, "resize": False, "pty": False},
        "run_id": run_id,
        "status": status,
        "source": source,
        "cursor": start,
        "next_cursor": idx,
        "total_lines": total,
        "truncated": truncated or idx < total,
        "eof": eof,
        "chunks": chunks,
    }


def _read_receipts_summary(root: Path) -> dict:
    """Read-only summary of `.ccx/handoff.receipts.json` (gracefully empty if absent or unreadable)."""
    counts = {"delivered": 0, "read": 0, "accepted": 0, "blocked": 0}
    store = root / ".ccx" / "handoff.receipts.json"
    if not guardrails._path_stays_inside(store, root) or not store.is_file():
        return {"present": False, "counts": counts, "recent": []}
    try:
        raw = json.loads(store.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"present": True, "error": "unreadable", "counts": counts, "recent": []}
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, dict):
        return {"present": True, "error": "unreadable", "counts": counts, "recent": []}

    handoffs = []
    for row in items.values():
        if not isinstance(row, dict) or row.get("kind") != "handoff":
            continue
        st = row.get("state")
        if st in counts:
            counts[st] += 1
        handoffs.append({
            "handoff_id": str(row.get("handoff_id") or ""),
            "from": str(row.get("from") or ""),
            "to": str(row.get("to") or ""),
            "state": str(st or "unknown"),
            "step": str(row.get("step") or ""),
            "reason": str(row.get("reason") or ""),
            "updated_at": str(row.get("updated_at") or row.get("delivered_at") or ""),
        })
    handoffs.sort(key=lambda r: r["updated_at"], reverse=True)
    return {"present": True, "counts": counts, "recent": handoffs[:5]}


def project_health(root: Path, p: Paths) -> dict:
    """Read-only dry-run snapshot of `#1500` storage guardrails and `#1499` handoff receipt status."""
    pruned = guardrails.prune_project(root, p, apply=False, prune_worktrees=True)
    h = pruned["handoffs"]
    r = pruned["reports"]
    runs = pruned["runs"]
    wt = pruned["worktrees"]
    return {
        "mode": "dry-run",
        "guardrails": {
            "handoffs_total": int(h.get("total") or 0),
            "handoffs_candidates": len(h.get("candidates") or []),
            "reports_total": int(r.get("total_files") or 0),
            "reports_candidates": len(r.get("candidates") or []),
            "runs_total": int(runs.get("total_runs") or 0),
            "runs_old_finished": int(runs.get("old_finished_count") or 0),
            "worktrees_candidates": len(wt.get("candidates") or []),
            "worktrees_kept": len(wt.get("kept") or []),
            "errors_count": (
                len(h.get("errors") or []) + len(r.get("errors") or []) + len(wt.get("errors") or [])
            ),
        },
        "receipts": _read_receipts_summary(root),
    }
