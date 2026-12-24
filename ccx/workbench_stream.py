"""A+B Console Step 1: strictly read-only incremental run stream and per-project guardrails/handoff radar.

Designed around a unified `ccx.stream.v1` contract so browser Step A (read-only incremental byte-offset polling)
and future desktop shell Step B (interactive PTY) share the exact same frontend component (`stream_surface.js`).
"""
from __future__ import annotations

import json
import re
import socket
from pathlib import Path

from . import closing, gitpaths, guardrails, ledger, tidy
from .agents.codex_log import TURN_DONE
from .config import Paths, loads_deep_safe
from .runners import ccx_alive

EVENTS_RE = re.compile(r"events\.(\d{1,6})\.log")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_LIMIT = 120
MAX_LIMIT = 250
MAX_BYTES = 65536
# Events that only say where the CLI is: their name is enough, the rest is ids and counts.
BOOKKEEPING = ("system", "rate_limit_event", "thread.started", "turn.started", TURN_DONE)
MAX_EVENT_BYTES = 2 * 1024 * 1024
MAX_LINE_CHARS = 1000
MAX_TAIL_READ_BYTES = 2 * 1024 * 1024  # cap initial tail window to 2 MiB on huge logs
MAX_RECEIPTS_FILE_BYTES = 2 * 1024 * 1024


def _clip_line(text: str) -> str:
    clean = text.rstrip("\r\n")
    return clean if len(clean) <= MAX_LINE_CHARS else clean[: MAX_LINE_CHARS - 1] + "…"


def _format_event_line(raw: str) -> tuple[str, str, str | None]:
    """Turn one JSONL line a sub-agent printed (Codex or Claude Code) into (kind, display_text, ts)."""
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
            if isinstance(blk, dict) and blk.get("type") == "tool_result":
                body = blk.get("content")
                if isinstance(body, list):
                    body = next((x["text"] for x in body if isinstance(x, dict) and x.get("text")), "")
                return "tool", _clip_line("result: " + (str(body or "").strip().splitlines() or [""])[0][:240]), ts
            if isinstance(blk, dict) and blk.get("type") == "tool_use":
                args = blk.get("input") if isinstance(blk.get("input"), dict) else {}
                what = next((args[k] for k in ("command", "file_path", "path", "pattern") if args.get(k)), "")
                names.append(f"{blk.get('name') or 'tool'} {str(what).strip()[:240]}".strip())
            elif isinstance(blk, dict) and blk.get("type") in ("thinking", "redacted_thinking"):
                names.append("(thinking)")
            elif isinstance(blk, dict) and blk.get("type") == "text" and blk.get("text"):
                return "message", _clip_line(str(blk["text"])), ts
        if names:
            return "tool", _clip_line("tool: " + ", ".join(names[:6])), ts
    if isinstance(ev.get("result"), str) and ev["result"]:
        return "message", _clip_line(ev["result"]), ts
    if ev.get("type") in BOOKKEEPING:
        return "event", _clip_line(" ".join(str(ev[k]) for k in ("type", "subtype") if ev.get(k))), ts
    return "event", _clip_line(raw), ts


def _read_part(path: Path, at: int, end: int, *, base: int, limit: int, used: int, hold: bool, skip: bool,
               last: bool, formatter) -> tuple[list[dict], int, int, bool]:
    """Whole lines of one file from byte `at`, at most MAX_BYTES of them. `base`: where the file starts in the stream;
    `used`: JSON bytes already in this answer; `hold`: keep an unfinished last line back, its writer is still running;
    `skip`: `at` is in the middle of a line; `last`: no file comes after this one. Returns (chunks, where to go on, used, stopped before the end)."""
    chunks: list[dict] = []
    with path.open("rb") as fh:
        fh.seek(at)
        # If we jumped into the middle of a huge file, advance past a bounded partial first line.
        if skip:
            skipped = fh.readline(MAX_EVENT_BYTES if formatter else MAX_LINE_CHARS * 4)
            if skipped.endswith(b"\n") and not (last and at + len(skipped) >= end):   # else that line is all there is
                at += len(skipped)
            else:
                fh.seek(at)
        buf = fh.read(MAX_BYTES)
        pos = 0
        while pos < len(buf) and len(chunks) < limit:
            nl = buf.find(b"\n", pos)
            raw_line = buf[pos:] if nl == -1 else buf[pos : nl + 1]
            if nl == -1 and formatter and pos + len(raw_line) == MAX_BYTES:
                # An event is one line, often longer than a slice (a whole file in a tool's answer): read it to its end.
                raw_line += fh.readline(MAX_EVENT_BYTES)
            elif nl == -1 and pos and pos + len(raw_line) == MAX_BYTES:
                break                                  # the slice ends inside this line: it starts the next one
            if hold and not raw_line.endswith(b"\n") and at + len(raw_line) >= end:
                break
            decoded = raw_line.decode("utf-8", errors="replace")
            if formatter is None:
                kind, text, ts = "stdout", _clip_line(decoded), None
            elif decoded.strip():
                kind, text, ts = formatter(decoded)
            else:
                kind = ""
            if kind:
                chunk = {"seq": base + at, "ts": ts, "kind": kind, "text": text}
                # Measure actual ASCII-escaped JSON size so Chinese/emoji cannot exceed MAX_BYTES.
                size = len(json.dumps(chunk, ensure_ascii=True, allow_nan=False).encode("ascii")) + 2
                if used and used + size > MAX_BYTES:
                    return chunks, at, used, True
                chunks.append(chunk)
                used += size
            pos += len(raw_line)
            at += len(raw_line)
    return chunks, at, used, at < end


def _read_parts(parts: list[tuple[Path, object]], *, after: int, limit: int, is_running: bool,
                ) -> tuple[list[dict], int, int, int, bool, bool]:
    """Read an incremental bounded slice starting at byte offset `after` of the (file, formatter) parts, taken as one
    stream: only the last part may still grow, so an offset keeps its meaning.

    Returns (chunks, start_cursor, next_cursor, total_size, truncated, reset). However large the files are, a poll
    reads about MAX_BYTES, or one event when that is longer (up to MAX_EVENT_BYTES).
    """
    sizes = [path.stat().st_size for path, _ in parts]
    total = sum(sizes)
    start, truncated = after, False
    reset = start > total
    if reset:
        start = 0                    # Log rotated or truncated; reset cleanly to current head/tail window.
    if start == 0 and total > MAX_TAIL_READ_BYTES:
        start = total - MAX_TAIL_READ_BYTES
        truncated = reset = True

    chunks: list[dict] = []
    offset, base, used, skip, first = start, 0, 0, truncated, None
    for (path, formatter), size in zip(parts, sizes):
        last = path == parts[-1][0]
        if offset < base + size and len(chunks) < limit:
            got, at, used, stopped = _read_part(
                path, offset - base, size, base=base, limit=limit - len(chunks), used=used, formatter=formatter,
                hold=is_running and last, skip=skip, last=last)
            chunks += got
            offset, skip = base + at, False
            if first is None and got:
                first = got[0]["seq"]
            if stopped:
                break
        base += size
    if truncated and first is not None:
        start = first
    return chunks, start, offset, total, truncated or offset < total, reset


def _stream_parts(p: Paths, run_dir: Path, is_running: bool) -> tuple[str, list[tuple[Path, object]]]:
    """Which files the stream of a run is made of, and what to call them."""
    def inside(path: Path) -> bool:
        return gitpaths._path_stays_inside(path, p.runs) and path.is_file()

    bg = [(f, None) for f in (run_dir / "bg.log",) if inside(f)]
    # What each attempt's sub-agent printed, written as it comes (delegate.py). An earlier attempt no longer changes.
    # One that printed nothing leaves an empty file: what ccx says about the failure is worth more than that.
    numbered = sorted((int(m[1]), f) for f in run_dir.glob("events.*.log") if (m := EVENTS_RE.fullmatch(f.name)))
    events = [(f, _format_event_line) for _, f in numbered if inside(f) and f.stat().st_size]
    if events:
        # ccx's own output comes last, and only once it cannot grow in front of another attempt.
        return "events", events + [part for part in bg if not is_running and part[0].stat().st_size]
    if bg:
        return "bg.log", bg
    demo = run_dir / "events.visibility.log"
    return ("events", [(demo, _format_event_line)]) if inside(demo) else ("none", [])


def read_stream(p: Paths, run_id: str, *, after: int = 0, limit: int = DEFAULT_LIMIT) -> dict:
    """Read an incremental bounded slice of a run's live output (read-only, Step A contract)."""
    if not RUN_ID_RE.fullmatch(run_id or ""):
        raise ValueError("invalid run_id")
    after_n = max(0, int(after))
    limit_n = max(1, min(MAX_LIMIT, int(limit)))

    run_dir = p.runs / run_id
    if not p.runs.is_dir() or not gitpaths._path_stays_inside(run_dir, p.runs) or not run_dir.is_dir():
        raise FileNotFoundError("not found")

    rec: dict = {}
    rf = run_dir / "run.json"
    if gitpaths._path_stays_inside(rf, p.runs) and rf.is_file():
        try:
            loaded = ledger.read_record(rf)
            if isinstance(loaded, dict):
                rec = loaded
        except (OSError, ValueError, RecursionError):
            rec = {}

    raw_state = rec.get("state")
    status = raw_state if isinstance(raw_state, str) and raw_state else "unknown"
    # After `ccx stop --abandon` the closed run's ccx, and its sub-agent, may still be writing.
    pid = rec.get("ccx_pid")
    is_running = status == "running" or (
        status == "abandoned" and rec.get("host") == socket.gethostname() and type(pid) is int and 0 < pid < 2**31
        and ccx_alive(rec))
    chunks: list[dict] = []
    start = 0
    next_cursor = 0
    total_bytes = 0
    truncated = False
    reset = after_n > 0

    source, parts = _stream_parts(p, run_dir, is_running)
    if parts:
        chunks, start, next_cursor, total_bytes, truncated, reset = _read_parts(
            parts, after=after_n, limit=limit_n, is_running=is_running)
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
        **({"put_away": away} if (away := tidy.away(run_dir)) else {}),
    }


def _read_receipts_summary(root: Path) -> dict:
    """Read-only summary of `.ccx/handoff.receipts.json` (gracefully empty/unreadable without raising)."""
    counts = {"delivered": 0, "read": 0, "accepted": 0, "blocked": 0}
    store = root / ".ccx" / "handoff.receipts.json"
    if not gitpaths._path_stays_inside(store, root):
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
    pruned = guardrails.prune_project(root, p, apply=False, prune_worktrees=True, leave=closing.needed(root, p)[0])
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
