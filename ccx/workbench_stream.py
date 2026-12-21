"""A+B Console Step 1: strictly read-only incremental run stream and per-project guardrails/handoff radar.

Designed around a unified `ccx.stream.v1` contract so browser Step A (read-only incremental byte-offset polling)
and future desktop shell Step B (interactive PTY) share the exact same frontend component (`stream_surface.js`).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import guardrails, ledger
from .config import Paths, loads_deep_safe

RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_LIMIT = 120
MAX_LIMIT = 250
MAX_BYTES = 65536
MAX_LINE_CHARS = 1000
MAX_TAIL_READ_BYTES = 2 * 1024 * 1024  # cap initial tail window to 2 MiB on huge logs
MAX_RECEIPTS_FILE_BYTES = 2 * 1024 * 1024


def _clip_line(text: str) -> str:
    clean = text.rstrip("\r\n")
    return clean if len(clean) <= MAX_LINE_CHARS else clean[: MAX_LINE_CHARS - 1] + "…"


def _format_event_line(raw: str) -> tuple[str, str, str | None]:
    """Turn one JSONL line from `events.visibility.log` into (kind, display_text, ts)."""
    try:
        ev = loads_deep_safe(raw)
    except ValueError:
        return "event", _clip_line(raw), None
    if not isinstance(ev, dict):
        return "event", _clip_line(raw), None
    raw_ts = ev.get("timestamp")
    ts = raw_ts[:64] if isinstance(raw_ts, str) else None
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
            raw_changes = item.get("changes")
            changes = raw_changes if isinstance(raw_changes, list) else []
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


def _read_byte_slice(
    path: Path,
    *,
    after: int,
    limit: int,
    is_running: bool,
    formatter,
) -> tuple[list[dict], int, int, int, bool, bool]:
    """Read an incremental bounded slice starting at byte offset `after`.

    Returns (chunks, start_cursor, next_cursor, file_size, truncated, reset).
    Only reads at most MAX_BYTES per poll from disk so memory and CPU stay O(64 KiB) regardless of file size.
    """
    size = path.stat().st_size
    reset = False
    truncated = False
    start = after
    if start > size:
        # Log rotated or truncated; reset cleanly to current head/tail window.
        reset = True
        start = 0
    if start == 0 and size > MAX_TAIL_READ_BYTES:
        start = size - MAX_TAIL_READ_BYTES
        truncated = True
        reset = True

    with path.open("rb") as fh:
        fh.seek(start)
        # If we jumped into the middle of a huge file, advance past a bounded partial first line.
        if truncated and start > 0:
            skipped = fh.readline(MAX_LINE_CHARS * 4)
            if skipped.endswith(b"\n"):
                start += len(skipped)
            else:
                fh.seek(start)
        buf = fh.read(MAX_BYTES)

    chunks: list[dict] = []
    used_json_bytes = 0
    offset = start
    pos = 0
    buf_len = len(buf)
    more_in_file = False

    while pos < buf_len and len(chunks) < limit:
        nl = buf.find(b"\n", pos)
        if nl == -1:
            if is_running and (offset + (buf_len - pos)) >= size:
                # Hold back an incomplete trailing line while the writer is still running.
                break
            raw_line = buf[pos:]
            step = buf_len - pos
        else:
            raw_line = buf[pos : nl + 1]
            step = (nl + 1) - pos

        line_offset = offset
        decoded = raw_line.decode("utf-8", errors="replace")
        if formatter is None:
            kind, text, ts = "stdout", _clip_line(decoded), None
        else:
            if not decoded.strip():
                pos += step
                offset += step
                continue
            kind, text, ts = formatter(decoded)

        chunk = {"seq": line_offset, "ts": ts, "kind": kind, "text": text}
        # Measure actual ASCII-escaped JSON size so Chinese/emoji cannot exceed MAX_BYTES.
        chunk_bytes = len(json.dumps(chunk, ensure_ascii=True, allow_nan=False).encode("ascii")) + 2
        if chunks and used_json_bytes + chunk_bytes > MAX_BYTES:
            more_in_file = True
            break
        chunks.append(chunk)
        used_json_bytes += chunk_bytes
        pos += step
        offset += step

    if offset < size:
        more_in_file = True

    return chunks, start, offset, size, (truncated or more_in_file), reset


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
    if guardrails._path_stays_inside(rf, p.runs) and rf.is_file():
        try:
            loaded = ledger.read_record(rf)
            if isinstance(loaded, dict):
                rec = loaded
        except (OSError, ValueError, RecursionError):
            rec = {}

    raw_state = rec.get("state")
    status = raw_state if isinstance(raw_state, str) and raw_state else "unknown"
    is_running = status == "running"
    bg_log = run_dir / "bg.log"
    ev_log = run_dir / "events.visibility.log"

    source = "none"
    chunks: list[dict] = []
    start = 0
    next_cursor = 0
    total_bytes = 0
    truncated = False
    reset = after_n > 0

    if guardrails._path_stays_inside(bg_log, p.runs) and bg_log.is_file():
        source = "bg.log"
        chunks, start, next_cursor, total_bytes, truncated, reset = _read_byte_slice(
            bg_log, after=after_n, limit=limit_n, is_running=is_running, formatter=None,
        )
    elif guardrails._path_stays_inside(ev_log, p.runs) and ev_log.is_file():
        source = "events"
        chunks, start, next_cursor, total_bytes, truncated, reset = _read_byte_slice(
            ev_log, after=after_n, limit=limit_n, is_running=is_running, formatter=_format_event_line,
        )
    else:
        res = rec.get("result") if isinstance(rec.get("result"), dict) else {}
        summary = str(res.get("summary") or rec.get("error") or "").strip()
        if summary:
            source = "summary"
            lines = summary.splitlines()
            total_bytes = len(lines)
            if after_n > total_bytes:
                reset = True
                start = 0
            else:
                reset = False
                start = after_n
            idx = start
            used_json_bytes = 0
            while idx < total_bytes and len(chunks) < limit_n:
                chunk = {"seq": idx, "ts": None, "kind": "summary", "text": _clip_line(lines[idx])}
                cbytes = len(json.dumps(chunk, ensure_ascii=True, allow_nan=False).encode("ascii")) + 2
                if chunks and used_json_bytes + cbytes > MAX_BYTES:
                    truncated = True
                    break
                chunks.append(chunk)
                used_json_bytes += cbytes
                idx += 1
            next_cursor = idx
            truncated = truncated or idx < total_bytes

    eof = (not is_running) and (next_cursor >= total_bytes)
    return {
        "schema": "ccx.stream.v1",
        "mode": "readonly",
        "capabilities": {"writable": False, "resize": False, "pty": False},
        "run_id": run_id,
        "status": status,
        "source": source,
        "cursor": start,
        "next_cursor": next_cursor,
        "total_bytes": total_bytes,
        "reset": reset,
        "truncated": truncated,
        "eof": eof,
        "chunks": chunks,
    }


def _read_receipts_summary(root: Path) -> dict:
    """Read-only summary of `.ccx/handoff.receipts.json` (gracefully empty/unreadable without raising)."""
    counts = {"delivered": 0, "read": 0, "accepted": 0, "blocked": 0}
    store = root / ".ccx" / "handoff.receipts.json"
    if not guardrails._path_stays_inside(store, root):
        return {"present": False, "error": "unsafe_path", "counts": counts, "recent": []}
    if not store.is_file():
        return {"present": False, "counts": counts, "recent": []}
    try:
        with store.open("rb") as fh:
            raw_bytes = fh.read(MAX_RECEIPTS_FILE_BYTES + 1)
        if len(raw_bytes) > MAX_RECEIPTS_FILE_BYTES:
            return {"present": True, "error": "too_large", "counts": counts, "recent": []}
        raw = loads_deep_safe(raw_bytes.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return {"present": True, "error": "unreadable", "counts": counts, "recent": []}
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, dict):
        return {"present": True, "error": "unreadable", "counts": counts, "recent": []}

    handoffs = []
    for row in items.values():
        if not isinstance(row, dict) or row.get("kind") != "handoff":
            continue
        st = row.get("state")
        st_str = st if isinstance(st, str) else "unknown"
        if st_str in counts:
            counts[st_str] += 1
        handoffs.append({
            "handoff_id": str(row.get("handoff_id") or ""),
            "from": str(row.get("from") or ""),
            "to": str(row.get("to") or ""),
            "state": st_str,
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
