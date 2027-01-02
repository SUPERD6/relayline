"""Run records and the token ledger.

Every run appends one line to <hub>/ccx/ledger.jsonl. `ccx stats` reads it so
routing can be tuned from real numbers instead of guesses.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import secrets
import socket
import sys
import time
from collections import defaultdict
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from . import happened, hookbudget, oslock, ownwrites
from .config import SUBAGENT_SWITCHES, Paths, load_config
from .gitpaths import canonical, worktree_repo
from .jsonfile import atomic_json, atomic_text
from .logfile import loads_line, log_lines, open_append, read_log_text, replace, to_disk, write_log_text
from .metering import (_bad_num, _count, is_finite_num, _is_num, _ok_num, _token_total,  # noqa: F401 — moved there, old names kept (#1589)
                       attempts_of, billing_config, cost_unknown, day_lost, day_part, quota_units, usage_unread)
from .rungs import model_of


def recorded_name(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def agent_or_unknown(attempt: dict) -> str:
    """#1482: never infer a missing name from the request when attributing a recorded amount."""
    return recorded_name(attempt.get("agent")) or "unknown"


def interrupted_identity(record: dict, attempt: dict) -> dict | None:
    """A closer can find the last attempt already saved, without a recovery marker (#1482).
    current.n counts all raw entries. Use current only for that exact slot, never a previous executor."""
    current, raw = record.get("current"), record.get("attempts")
    matched = (isinstance(current, dict) and type(current.get("n")) is int
               and isinstance(raw, list) and raw and current["n"] == len(raw) - 1 and raw[-1] is attempt)
    if not matched and not attempt.get("recovered"):
        return None
    fields = {key: recorded_name(attempt.get(key)) for key in ("agent", "model", "effort")}
    if matched:
        # A contradictory launch record cannot fill in even the fields that happen to be blank.
        for key in (*fields, "vendor", "cli"):
            saved, planned = recorded_name(attempt.get(key)), recorded_name(current.get(key))
            if saved and planned and saved != planned:
                return fields
        return {key: value or recorded_name(current.get(key)) for key, value in fields.items()}
    return fields


def never_sent(rec: dict) -> bool:
    """No sub-agent of this run was ever started with its text (held or stopped before the first attempt, or its
    program did not start): #1681, #1715. False when the record does not say."""
    tried = rec.get("attempts")
    return (isinstance(tried, list) and not rec.get("current")
            and all(isinstance(a, dict) and "(ccx launch " in str(a.get("error")) for a in tried))


def record_quota(record: dict, cfg: dict) -> dict[str, float]:
    """Each attempt uses its own provider/model, including cross-provider fallback."""
    billing_config(cfg)
    out: dict[str, float] = {}
    for a in attempts_of(record):
        identity = interrupted_identity(record, a)
        if identity is not None:
            agent = agent_or_unknown(identity)
            model = identity["model"]
        else:
            agent = a.get("agent") or record.get("to") or ""
            model = a.get("model")
        value = a.get("quota_units")
        if value is None or _bad_num(value):       # a stored figure that is not a real number: worked out again (#1158)
            value = quota_units(cfg, agent, model or model_of(a.get("rung") or ""), a.get("usage") or {})
        out[agent] = round(out.get(agent, 0) + value, 6)
    return out


def row_quota(row: dict) -> float:
    """Stored units win (including zero). Legacy rows use unweighted tokens, independent of today's weights."""
    if row.get("quota_units") is not None and not _bad_num(row["quota_units"]):    # inf / NaN stored: as if absent (#1158)
        return row["quota_units"]
    use = row.get("usage4") or row.get("usage") or {}
    return _token_total(use) if _are_tokens(use, unknown=True) else 0


def _are_tokens(use, unknown: bool = False) -> bool:
    """`use` is a set of token counts; `unknown`: a count may be null."""
    return isinstance(use, dict) and all(isinstance(v, (int, float)) or unknown and v is None for v in use.values())


# how the labels of runs begin that ccx starts for itself: not work somebody gave it
OWN_LABELS = ("review:", "discuss:", "way:", "quota-probe", "selftest", "handoff-from-transcript")
VIEW_INTERNAL = ("review:", "quota-probe", "selftest", "handoff-from-transcript")


def _run_id(in_order: bool = True) -> str:
    """YYYYMMDD-HHMMSS-xxxx: the last four are the part of the second in 1/256 and two drawn ones, so that of two runs of a
    job that begin in the same second the later one has the larger id (#1975), 4 ms apart (16 on Windows before Python 3.13)."""
    import uuid
    now, drawn = time.time(), uuid.uuid4().hex[:4]
    return time.strftime("%Y%m%d-%H%M%S-", time.localtime(now)) + (f"{int(now % 1 * 256):02x}{drawn[:2]}" if in_order else drawn)


def new_run_id(p: Paths) -> str:
    """A fresh run id whose folder this call created, so no other run can have it: two runs that drew the same one shared one
    run folder, and the second found the first one's final.lock (CI: 'final.lock was already taken by run')."""
    if getattr(p, "runs", None) is None:         # no hub paths (a caller's stand-in): an id, nothing reserved
        return _run_id()
    p.runs.mkdir(parents=True, exist_ok=True)
    tries = 0
    while True:
        tries += 1
        rid = _run_id(in_order=tries < 200)      # a clock that stands still has only 256 of them
        try:
            (p.runs / rid).mkdir()
        except FileExistsError:
            continue
        return rid


MAX_NESTING = 50          # a record or row ccx writes nests about ten levels; one deeper than this is not ccx's own data
NESTED_NOTE = f"(left out: nested more than {MAX_NESTING} levels deep)"


def _plain(v, strict: bool, level: int = 1):
    """A copy of `v` that `json.dumps` can write when it could not (#1037, #1158): what is nested below MAX_NESTING
    levels is NESTED_NOTE, an integer too long to be written is None, and, when `strict`, so is an `inf` / `NaN`.
    Only called after the plain dump failed: a record that dumps is written as it is. Recurses at most MAX_NESTING
    deep, so it cannot fail the way the dump did."""
    if isinstance(v, (dict, list, tuple)):
        if level > MAX_NESTING:
            return NESTED_NOTE
        if isinstance(v, dict):
            return {k: _plain(x, strict, level + 1) for k, x in v.items()}
        return [_plain(x, strict, level + 1) for x in v]
    if isinstance(v, float):
        return None if strict and not math.isfinite(v) else v
    if isinstance(v, int) and not isinstance(v, bool):
        try:
            str(v)
        except ValueError:                  # more digits than sys.get_int_max_str_digits() lets json write
            return None
    return v


def _dumps(obj, strict: bool = False, **kw) -> str:
    """`json.dumps(obj, ensure_ascii=False)`, and when that fails for a value in `obj` (nested too deep for the
    encoder: Python 3.12 and later parse some documents it then cannot write, even without `indent`; an `inf` /
    `NaN` when `strict`, which is not valid JSON; an integer too long to be written) the same of a copy with that
    value left out. The record or row is written, the bad part is a note or null, and nothing else changes."""
    try:
        return json.dumps(obj, ensure_ascii=False, allow_nan=not strict, **kw)
    except (RecursionError, ValueError):
        return json.dumps(_plain(obj, strict), ensure_ascii=False, allow_nan=not strict, **kw)


_SIDE_SEQ = itertools.count()
SIDE_DIR = "ledger-side"     # rows written while ledger.lock could not be had, one file each, until merged (#1679)


def side_dir(p: Paths) -> Path:
    return p.state / SIDE_DIR


def _side_files(p: Paths) -> list[Path]:
    """The side files waiting to be merged, oldest first (their names start with the time they were written)."""
    try:
        return sorted(f for f in side_dir(p).iterdir() if f.suffix == ".jsonl" and f.is_file())
    except OSError:                 # no folder yet (the usual case), or it cannot be listed
        return []


def side_lines(p: Paths) -> list[str]:
    """The lines of the side files, oldest first. Read these BEFORE the ledger: a merge in between then shows them in
    the ledger, where `side_id` drops the copy here; read after, a merged and deleted file would be missed."""
    out = []
    for f in _side_files(p):
        try:
            text = read_log_text(f)
        except OSError:             # merged and deleted meanwhile: the ledger has it now
            continue
        out += [ln for ln in log_lines(text) if ln.strip()]
    return out


def side_stamp(p: Paths) -> tuple:
    """Changes whenever a side file comes or goes: for caches keyed on the ledger's stat."""
    return tuple(f.name for f in _side_files(p))


def _line_key(line: str) -> str:
    """A short fingerprint of one ledger line: a side row's anchor (`side_anchor`)."""
    return hashlib.sha256(line.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _side_mark(p: Paths) -> tuple[int | None, str | None]:
    """Where a row kept aside now belongs: (how many lines the ledger has, the fingerprint of its last one). Taken
    without the lock, so a merge can change the ledger right after: the fingerprint finds that line again even when a
    merge put rows in before it; None, None when the ledger cannot be read (the row then goes last)."""
    try:
        lines = log_lines(read_log_text(p.ledger)) if p.ledger.exists() else []
    except OSError:
        return None, None
    return len(lines), (_line_key(lines[-1]) if lines else None)


def _position(main: list[str], row: dict | None, merged: dict[str, int]) -> int:
    """How many of `main`'s lines go before this side row: those up to its anchor line (looked for from where it was
    when the row was written on: a merge only ever puts lines in before it; if it is gone, e.g. rewritten by repair,
    the count is used), and every merged side row written before it (a smaller `side_id`), wherever it went."""
    if row is None:
        return len(main)
    n = row.get("side_after")
    if type(n) is not int or n < 0:
        return len(main)
    pos = min(n, len(main))
    anchor = row.get("side_anchor")
    if n and isinstance(anchor, str):
        for j in range(min(n - 1, len(main)), len(main)):
            if _line_key(main[j]) == anchor:
                pos = j + 1
                break
    sid = row.get("side_id")
    if isinstance(sid, str):
        for s, j in merged.items():
            if s < sid and j >= pos:
                pos = j + 1
    return pos


def _placed(main: list[str], side: list[str]) -> list[tuple[int, str]]:
    """(where, line) for each side line, in the side files' order, whose row is not in `main` yet (a merge that could
    not delete its file leaves a copy): `where` is how many ledger lines go before it (`_position`), never fewer than
    for the side line before it (written earlier). A damaged line, or one without a usable `side_after`, goes last."""
    merged: dict[str, int] = {}
    for i, line in enumerate(main):
        if '"side_id"' in line:
            row = read_row(line)
            if row is not None and isinstance(row.get("side_id"), str):
                merged[row["side_id"]] = i
    out, floor, seen = [], 0, set()
    for line in side:
        row = read_row(line)
        sid = row.get("side_id") if row is not None else None
        if not isinstance(sid, str) and _merged_line(line) in main:         # merged before, its file not deleted
            continue
        if isinstance(sid, str):
            if sid in merged or sid in seen:        # `seen`: a copy of a side file (a sync tool's) is the same row
                continue
            seen.add(sid)
        floor = max(floor, _position(main, row, merged))
        out.append((floor, line))
    return out


def _in_place(main: list[str], placed: list[tuple[int, str]]) -> list[str]:
    """`main` with the placed lines put in, each after its `where` ledger lines, side lines in the order given."""
    by = defaultdict(list)
    for at, line in placed:
        by[at].append(line)
    out = []
    for i, line in enumerate(main):
        out += by.pop(i, [])
        out.append(line)
    for at in sorted(by):
        out += by[at]
    return out


def _write_side(p: Paths, row: dict) -> Path:
    """The row in a new side file of its own: no two writers ever share one, so nothing interleaves. Written to a
    .tmp first and renamed, so a reader never sees half a row. `side_after` and `side_anchor` (`_side_mark`): where the
    ledger stood, so readers and the merge put the row where it was written, not after rows the lock's holder wrote
    later. Raises OSError when even this cannot be written."""
    d = side_dir(p)
    after, anchor = _side_mark(p)
    # Sorted by name = written order: the clock first (Windows' can repeat for a few writes), then this process's count.
    sid = f"{time.time_ns():020d}-{os.getpid()}-{next(_SIDE_SEQ):08d}-{secrets.token_hex(4)}"
    f = d / f"{sid}.jsonl"
    # Strict, as an append to the ledger is: a row the ledger refuses is refused here too, not kept as a damaged line.
    atomic_text(f, _dumps({**row, "side_id": sid, "side_after": after, "side_anchor": anchor}, strict=True) + "\n")
    return f


def _merged_line(line: str) -> str:
    """The side line as it goes into the ledger: `side_id` stays (a copy left in an undeletable file must still match
    it), `side_after` and `side_anchor` go (in the ledger the line is where it belongs). A damaged line goes in as it
    is."""
    row = read_row(line)
    if row is None or not ("side_after" in row or "side_anchor" in row):
        return line
    row.pop("side_after", None)
    row.pop("side_anchor", None)
    return _dumps(row, strict=True)


SIDE_TMP_STALE_S = 3600     # a side .tmp older than this is a writer's that died before renaming it


def _merge_side(p: Paths) -> int:
    """Move the side rows into the ledger, each where it was written (see `_placed`), and delete their files. Call
    with `ledger.lock` held. When nothing was appended since they were written (the usual case), they are appended;
    otherwise the ledger is rewritten with them in place, as `repair` does it: a copy first
    (`ledger.jsonl.bak-merge`, one file, replaced by the next such merge), then a .tmp put in its place. A row the
    ledger already has is not added again. A file that cannot be deleted now (Windows: a reader has it open) stays
    and is deleted by a later merge. A row an older ccx appended without the lock while the rewrite was being made is
    kept, as in `_rewrite_ledger`. Returns how many rows were added."""
    files = _side_files(p)
    if not files:
        return 0
    _clear_stale_tmp(p)
    main = log_lines(read_log_text(p.ledger)) if p.ledger.exists() else []
    side, done = [], []
    for f in files:
        try:
            side += [ln for ln in log_lines(read_log_text(f)) if ln.strip()]
        except OSError:
            continue
        done.append(f)
    placed = [(at, _merged_line(line)) for at, line in _placed(main, side)]
    if placed and all(at == len(main) for at, _ in placed):
        with open_append(p.ledger) as out:
            out.flush()                 # the separator open_append may have written; then bytes, as they were read
            out.buffer.write(("\n".join(line for _, line in placed) + "\n").encode("utf-8", "surrogateescape"))
            to_disk(out)
    elif placed:
        write_log_text(p.ledger.with_name("ledger.jsonl.bak-merge"), "\n".join(main) + "\n")
        new = _in_place(main, placed)
        try:      # an older ccx's unlocked append since our read is kept (the window is the rest of this block)
            now = log_lines(read_log_text(p.ledger))
        except OSError:
            now = main
        new += now[len(main):]
        tmp = p.ledger.with_name("ledger.jsonl.merge.tmp")
        write_log_text(tmp, "\n".join(new) + "\n")
        with open(tmp, "ab") as out:
            to_disk(out)
        ownwrites.put_in_order(p.ledger, p.state)
        replace(tmp, p.ledger)
    elif done and p.ledger.exists():        # merged by an earlier try that could not delete them, or not reach the disk
        with open(p.ledger, "ab") as out:
            to_disk(out)
    for f in done:
        try:
            f.unlink()
        except OSError:
            pass
    return len(placed)


def _merge_soon(p: Paths) -> None:
    """`_merge_side`, which never stops the row the caller is about to write: the side rows stay where they are, are
    still read, and are merged next time."""
    try:
        _merge_side(p)
    except Exception as e:  # noqa: BLE001
        _say(f"ccx: rows kept in {side_dir(p)} could not be merged now ({type(e).__name__}); they are still read")


def _clear_stale_tmp(p: Paths) -> None:
    """Side .tmp files left by a writer that died before renaming one; a young one may still be about to be renamed."""
    try:
        for f in side_dir(p).glob("*.tmp"):
            try:
                if time.time() - f.stat().st_mtime > SIDE_TMP_STALE_S:
                    f.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _lock_hint(p: Paths) -> str:
    f = p.state / "ledger.lock"
    if f.is_dir():
        return f"{f} is a folder: remove it"
    return f"check that this user can create and write {f}"


def _say(text: str) -> None:
    try:
        if sys.stderr is not None:     # print(file=None) would write to stdout, into any JSON there
            print(text, file=sys.stderr)
    except (OSError, ValueError):      # stderr is gone or closed: the row is kept, say nothing
        pass


LOCK_WAIT_S = 10.0          # for ledger.lock; inside a session hook far less (hookbudget.lock_wait)


def _append_row(p: Paths, row: dict) -> None:
    """One row, under `ledger.lock`. #1679: when the lock cannot be had (busy past its wait, or its file cannot be
    opened) the row goes to a side file instead of being appended without the lock (two such appends could
    interleave). Readers read side rows as ledger rows; the next writer that gets the lock merges them in."""
    line = _dumps(row, strict=True) + "\n"
    # final.lock only guards one run. Serialize the tail check through close across all writers.
    with ExitStack() as stack:
        why = ""
        try:
            stack.enter_context(oslock.wait_lock(p, name="ledger.lock", timeout=hookbudget.lock_wait(LOCK_WAIT_S)))
        except oslock.NoLocks as e:
            why = f"could not be taken ({e})"
        except TimeoutError:
            # A finalized run has no later retry. Only lock acquisition falls back (TimeoutError is an OSError: first).
            why = "was busy"
        except OSError as e:
            why = f"could not be opened ({type(e).__name__}: {e})"
        if not why:
            _merge_soon(p)
            with open_append(p.ledger) as f:
                f.write(line)
            return
    try:
        side = _write_side(p, row)
    except OSError as e:
        again = OSError(f"ccx: the ledger lock {why}, and the row could not be kept in {side_dir(p)} either "
                        f"({type(e).__name__}: {e}); it is not recorded")
        again.errno = e.errno
        raise again from e
    if why == "was busy":
        _say(f"ccx: ledger lock was busy, row kept in {side}; the next ledger write merges it")
    else:
        _say(f"ccx: ledger lock {why}, row kept in {side}; ccx reads it as a ledger row, and merges it once the lock "
             f"opens again ({_lock_hint(p)})")


def append_event(p: Paths, event: dict) -> None:
    """Non-run rows (e.g. the lead's verdict). Readers that aggregate runs skip rows with a 'type'."""
    _append_row(p, event)


def append(p: Paths, record: dict) -> None:
    _append_row(p, _slim(record, load_config(p)))
    _mark_booked(p, record)


def _mark_booked(p: Paths, record: dict) -> None:
    """#1132: `final.row` in the run's folder: its row reached the ledger. The sweep only writes the row of a run
    without it, so a row taken out of the ledger by hand, or a ledger replaced, does not come back."""
    try:
        (p.runs / str(record["run_id"]) / "final.row").touch()
    except (OSError, KeyError, TypeError):    # a stand-in hub (demo) or no run folder: nothing to mark
        pass


def append_once(p: Paths, record: dict) -> bool | None:
    """#1132: the run's row, only if the ledger has none for its run_id yet, checked and written inside `ledger.lock`
    (two sweeps at once write it once). True: written. False: it was there already. None: the lock could not be had
    (or the ledger not be read or written): nothing is written, and the next sweep tries again (unlike `append`, nothing
    here is the last chance)."""
    line = _dumps(_slim(record, load_config(p)), strict=True) + "\n"
    rid = record.get("run_id")
    try:
        with oslock.wait_lock(p, name="ledger.lock", timeout=hookbudget.lock_wait(LOCK_WAIT_S)):
            _merge_soon(p)
            if any(not r.get("type") and r.get("run_id") == rid for r in _read_rows(p)):
                return False
            with open_append(p.ledger) as f:
                f.write(line)
    except OSError:                    # TimeoutError included: busy, or the lock file can't be opened
        return None
    _mark_booked(p, record)
    return True


def _agent_over(record: dict, attempts: list[dict]) -> bool:
    """Only the run itself can confirm this. A skipped attempt or unreadable check could hide work it left behind."""
    if record.get("agent_over") is not True or record.get("agent_running") or record.get("work_left") or record.get("pid"):
        return False
    # The closing scan describes only the last launcher, never an earlier attempt's process tree.
    if len(attempts) != 1 or len(record["attempts"]) != 1:
        return False
    if attempts[0].get("left_running") or attempts[0].get("tree_job"):
        return False
    checks = record.get("checks", [])
    return (isinstance(checks, list) and all(isinstance(c, dict) and not c.get("tree_job") for c in checks)
            and not (record.get("check") or {}).get("tree_job"))


def _slim(record: dict, cfg: dict | None = None) -> dict:
    atts = attempts_of(record)                # #1140: an `attempts` of another shape is no attempts
    slim = {k: record.get(k) for k in ("run_id", "label", "to", "caller", "caller_vendor", "tier", "start_tier",
                                       "mode", "ok", "ts", "kind", "task", "step", "cwd", "session_id",
                                       "lead_session", "continue_depth", "ephemeral", "mode_source")}
    if record.get("asked_by"):
        slim["asked_by"] = record["asked_by"]
    if record.get("session_kept"):            # a review billed per token: its session can be archived
        slim["session_kept"] = True
    slim["role"] = record.get("role") or (record.get("route") or {}).get("role")
    if record.get("merge_of"):        # a follow-up / spun-off run of a `ccx batch --merge` run: count it with that plan
        slim["merge_of"] = record["merge_of"]
    if record.get("pinned"):          # #917; `ccx task resume` reads it from the row
        slim.update(pinned=True, actual_model=record.get("actual_model"))
    if record.get("pipeline"):        # #917: which `ccx way --preset` stage the run was
        slim["pipeline"] = record["pipeline"]
    slim["rungs"] = [a.get("rung") for a in atts]
    slim["sessions"] = sorted({a["session_id"] for a in atts if a.get("session_id")})
    slim["b"] = (record.get("route") or {}).get("b")
    for k in ("trial", "bucket", "no_ab", "proposal"):  # H11: which half of a formal comparison; H12: the offer
        if (record.get("route") or {}).get(k):
            slim[k] = record["route"][k]
    tp = (record.get("route") or {}).get("policy") or {}
    if tp:                       # the whole-workflow tier (task-routing tier_plan): band, estimate, planned mode
        slim.update(policy_tier=tp.get("tier"), band=tp.get("band"), planned_mode=tp.get("mode"),
                    tier_explicit=bool(tp.get("explicit")),
                    estimate_minutes=(tp.get("signals") or {}).get("minutes"))
        if tp.get("proposal_band"):          # a pre-authorised proposal's run: the band it was authorised for
            slim["proposal_band"] = tp["proposal_band"]
    # what actually happened (this is a ccx run, so never "self"): from a person or a script, or the run of a
    # proposal the picked tier pre-authorised as direct (the lead takes the check result as it is), nobody re-checks
    # it (direct); otherwise the lead accepts it (ccx2). planned_mode "self" with actual ccx2 = the run went out
    # although the tier said self
    unchecked = record.get("caller") in (None, "user") or (tp.get("from_proposal") and tp.get("mode") == "direct")
    slim["actual_mode"] = "direct" if unchecked else "ccx2"
    if record.get("resume_chain"):
        slim["resume_chain"] = record["resume_chain"]     # follow-ups of the same task that led to this run
    on = (record.get("route") or {}).get("carried_on")
    if isinstance(on, dict) and on.get("session"):
        slim["carried_on"] = on["session"]                # the conversation it took over (ccx/jobcost.py: one job, one cap)
    changed = sorted(k for k, v in (record.get("subagent_switches") or {}).items()
                     if k in SUBAGENT_SWITCHES and v != SUBAGENT_SWITCHES[k])
    if changed:            # [subagent] switches away from today's default (absent: every one at its default)
        slim["subagent_switches"] = changed
    # an attempt's amount or seconds that is `inf` / `NaN` / too large for a float is "not known": left out of the sums,
    # not written as Infinity / NaN, and no OverflowError (#1158)
    ae = [a["ae_usd"] for a in atts if a.get("ae_usd") is not None and not _bad_num(a["ae_usd"])]
    slim["ae_usd"] = round(sum(ae), 6) if ae else None
    unknown = sum(1 for a in atts if cost_unknown(a))
    if unknown:              # #1214: attempts whose cost is unknown (ae_usd above leaves them out: a floor, not the sum)
        slim["ae_unknown"] = unknown
    if part := day_part(record):          # ccx/daymoney.py: the day it counts for, and what counts beside `ae_by_agent`
        slim["day_ts"] = part.get("till") or part.get("since")
        if lost := day_lost(record):
            slim["day_lost"] = lost
        if part.get("module"):                                 # turned off, it is in no list of who shares this money
            slim["day_with"] = part["with"]
    if unread := sum(1 for a in atts if usage_unread(a)):       # #1564: `usage` below leaves their tokens out
        slim["usage_unread"] = unread
    by: dict[str, float] = {}
    for a in atts:
        if a.get("ae_usd") is not None and not _bad_num(a["ae_usd"]):
            agent = agent_or_unknown(interrupted_identity(record, a) or a)
            by[agent] = round(by.get(agent, 0.0) + a["ae_usd"], 6)
    slim["ae_by_agent"] = by
    slim["quota_by_agent"] = record_quota(record, cfg or {})
    slim["quota_units"] = round(sum(slim["quota_by_agent"].values()), 6)
    if refused := {a["agent"]: a["login_refused"] for a in atts if a.get("agent") and is_finite_num(a.get("login_refused")) and a["login_refused"] is not True}:
        slim["login_refused"] = refused       # when, also of one that another agent went on for (ccx/available.py)
    slim["status"] = (record.get("result") or {}).get("status", "error")
    if record.get("plain_reply"):             # #2177: its "partial" is ccx's own word for "not verified"
        slim["plain_reply"] = True
    # A damaged ancestor (#1179): keep just the flag, never the names or process numbers of anything it left behind.
    if slim["ok"] is True and slim["kind"] == "ok" and slim["status"] == "done" and _agent_over(record, atts):
        slim["agent_over"] = True
    slim["usage"] = sum_usage(atts)
    u4: dict[str, int] = {}
    for a in atts:
        for k, v in (a.get("usage") or {}).items():
            u4[k] = u4.get(k, 0) + _count(v)
    slim["usage4"] = u4
    elapsed = [a["seconds"] for a in atts if is_finite_num(a.get("seconds"))
               and not (a.get("recovered") and a.get("seconds_unknown") is True)]
    slim["seconds"] = round(sum(elapsed), 1)
    if len(elapsed) < len(atts):
        slim["seconds_unknown"] = len(atts) - len(elapsed)
    if "check_baseline_seconds" in record:
        slim["check_baseline_seconds"] = record["check_baseline_seconds"]
    slim.update(timing_fields(record))
    if (record.get("review") or {}).get("verdict") == "skipped":
        # #427 [review] skip_when_clean: a review was due and skipped as clean (it has no review_timing), told apart
        # from a run that needed none, so an evaluation can group the two
        slim["review_skipped"] = True
    if "dispatch" in record:
        slim["dispatch"] = record["dispatch"]
    costs = [a["cost_usd"] for a in atts if a.get("cost_usd") is not None and not _bad_num(a["cost_usd"])]
    slim["cost_usd"] = round(sum(costs), 5) if costs else None
    slim["attempts"] = len(atts)
    try:                                            # requests / prefix_tokens / first_input, when an attempt recorded them
        from .reqstats import run_fields
        slim.update(run_fields(atts))
    except Exception:  # noqa: BLE001 — a ruler; the row is written all the same
        pass
    den = [a["permission_denials"] for a in atts if a.get("permission_denials") is not None]
    if den:                      # tool calls the CLI refused (Claude reports them); e.g. a reviewer's shell reads
        slim["permission_denials"] = sum(den)
    if record.get("check"):                         # J7: which acceptance command passed or failed it
        c = record["check"]
        slim["check"] = {"key": check_key(c.get("cmd", ""), record.get("cwd"))[0], "cmd": (c.get("cmd") or "")[:200],
                         "passed": None if c.get("stopped") else bool(c.get("passed"))}
        if c.get("stopped"):                        # #828: ended by `ccx stop`: no verdict, not a failure
            slim["check"]["stopped"] = True
        if c.get("none_ran") or c.get("unconfirmed"):       # #2314: it ended well, and its tests were not seen to pass
            slim["check"]["unconfirmed"] = True
        if c.get("unchanged_tree"):                 # the run changed nothing: the check ran on the tree it found
            slim["check"]["unchanged_tree"] = True
        cov = c.get("covers") or {}
        if cov:                                     # P1-10: how many test files it ran; did the run change them
            slim["check"]["covers_n"] = None if cov.get("unknown") else cov.get("n_files")
            for k in ("basis_changed", "own_tests_only", "filtered", "may_leave_out", "added_to", "self_authored"):
                if cov.get(k):
                    slim["check"][k] = True
    return slim


def timing_fields(record: dict) -> dict:
    """#392: the handover timings of a run, for its ledger row; {} for a record written before they existed.

    startup_seconds  sum over attempts of CLI launch -> first event (None when an attempt that started saw no event)
    check_seconds    sum of every check's seconds on this run (passed ones too); check_timing lists each check as
                     {"started_at", "seconds"} ([] when no check ran: its presence marks a record that has timings)
    review_timing    {"started_at", "ended_at", "seconds", "background"} of the review recorded on this run, if any
    """
    atts = attempts_of(record)
    started = [a for a in atts if "started_at" in a]
    if not started and not any("check_started_at" in a for a in atts) and not (
            isinstance(record.get("review"), dict) and "started_at" in record["review"]):
        return {}
    out: dict = {}
    if started:
        ups = [a.get("startup_seconds") for a in started]
        out["startup_seconds"] = round(sum(ups), 3) if all(u is not None for u in ups) else None
    out["check_timing"] = [{"started_at": a["check_started_at"], "seconds": a.get("check_seconds")}
                           for a in atts if "check_started_at" in a]
    secs = [c["seconds"] for c in out["check_timing"] if c["seconds"] is not None]
    out["check_seconds"] = round(sum(secs), 3) if secs else None
    rv = record.get("review")
    if isinstance(rv, dict) and "started_at" in rv:
        out["review_timing"] = {k: rv.get(k) for k in ("started_at", "ended_at", "seconds", "background")}
    return out


def sum_usage(attempts: list[dict]) -> dict:
    """input = fresh + cache writes (all non-cached prompt), cached = cache reads, output."""
    tot = {"input": 0, "cache_write": 0, "cached": 0, "output": 0}
    for a in attempts:
        u = a.get("usage") or {}
        tot["input"] += _count(u.get("input_tokens", 0)) + _count(u.get("cache_write_tokens", 0))
        tot["cache_write"] += _count(u.get("cache_write_tokens", 0))
        tot["cached"] += _count(u.get("cached_input_tokens", 0))
        tot["output"] += _count(u.get("output_tokens", 0))
    return tot


def chain_cost(p: Paths, run_ids: list[str]) -> dict:
    """What a chain of runs (a run and its review fix rounds) cost in all, from the ledger: their own rows plus the
    review runs ccx started for them (label review:<run id>). tokens as sum_usage; ae_usd (API-equivalent) and
    cost_usd (billed) sum the rows that know theirs, None when none does."""
    # tokens: null when nothing of them is known, and how many of the runs are not (all) in the sum (#1564)
    ids = list(dict.fromkeys(run_ids))
    labels = {f"review:{i}" for i in ids}
    mine = [r for r in rows(p) if not r.get("type") and (r.get("run_id") in ids or r.get("label") in labels)]
    tok = {"input": 0, "cache_write": 0, "cached": 0, "output": 0}
    for r in mine:
        for k in tok:
            tok[k] += _count((r.get("usage") or {}).get(k))
    unread = sum(1 for r in mine if row_usage_unread(r))
    if unread and not any(tok.values()):
        tok = dict.fromkeys(tok)

    def total(key, nd):
        known = [r[key] for r in mine if r.get(key) is not None and not _bad_num(r[key])]
        return round(sum(known), nd) if known else None
    return {"runs": ids, "reviews": sum(r.get("label") in labels for r in mine), "tokens": tok,
            "ae_usd": total("ae_usd", 6), "cost_usd": total("cost_usd", 5),
            **({"cost_unknown_runs": n} if (n := sum(1 for r in mine if row_cost_unknown(r))) else {}),
            **({"usage_unread_runs": unread} if unread else {}),
            "quota_units": round(sum(row_quota(r) for r in mine), 6)}


def load_run(p: Paths, run_id: str) -> dict:
    f = p.runs / run_id / "run.json"
    if not f.exists():
        raise FileNotFoundError(f"no ccx run {run_id!r} under {p.runs}")
    return read_record(f)


_ASK_AGAIN = 0.05


class Patience:
    """What one look over many records may wait in all (#1566): with a wait for each, twenty locked ones would take a
    minute. Counts the waiting only, not the time it takes to read them. Once it is used up, each further record is
    still asked for a second time: a few that stay locked must not hide one that is being replaced just now."""
    def __init__(self, seconds: float = 3.0):
        self.left = round(seconds / _ASK_AGAIN)


def read_record(f: Path, wait: float = 3.0, patience: Patience | None = None) -> dict:
    """run.json, read while its run may be replacing it: on Windows the open is refused for that moment (the read
    side of write_record's retry; seen in CI on a test polling a live run). `wait`: how long to go on asking;
    `patience`: shared by the records of one scan."""
    left, first = round(wait / _ASK_AGAIN), True
    while True:
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except PermissionError:
            if left <= 0 or patience and patience.left <= 0 and not first:
                raise
            left, first = left - 1, False
            if patience:
                patience.left -= 1
            time.sleep(_ASK_AGAIN)


# Why look_record has no record (#1566). Only MISSING means that there is no such run.
MISSING = "missing"
REFUSED = "refused"             # there, but it could not be opened, not even after the wait
DAMAGED = "damaged"             # opened, but not a JSON object: ccx replaces the file whole, so waiting does not help
SHOW_WAIT = 0.2                 # for what is only shown (a page, a table over many runs): a replace takes milliseconds


def look_record(f: Path, wait: float = 3.0, patience: Patience | None = None) -> tuple[dict | None, str | None]:
    """(the record, None), or (None, why not: MISSING, REFUSED or DAMAGED). The one way to read a run.json where "there
    but unreadable" is an answer of its own (#1566): never "no such run", "not running" or "costs nothing". One open
    when the file can be read, like read_record."""
    try:
        rec = read_record(f, wait, patience)
    except (FileNotFoundError, NotADirectoryError):
        return None, MISSING
    except OSError:
        return None, REFUSED
    except (ValueError, RecursionError):
        return None, DAMAGED
    return (rec, None) if isinstance(rec, dict) else (None, DAMAGED)


def hidden_on_list(row: dict, *, demo=False) -> bool:
    """One filter for a pending start and its run. A discussion or a way can be visible work."""
    label = str(row.get("label") or "")
    if row.get("ephemeral") or row.get("dismissed") or label.startswith(VIEW_INTERNAL):
        return True
    route = row.get("route")
    return not demo and is_eval({"label": label, "no_ab": isinstance(route, dict) and route.get("no_ab")})


def note_background(folder: Path, cwd, hidden: bool, pid: int | None, start: str | None = None) -> str | None:
    """For lists only: a child exists, but it might not have written run.json yet. Never record its arguments.
    Nothing here may turn a successful detach into a failure (and a retry launching the same job twice)."""
    from .runners import proc_start
    if start is None and type(pid) is int:
        start = proc_start(pid)
    marker = folder / "bg.pending"
    try:
        data = {"run_id": folder.name, "ts": time.time(), "hidden": hidden}
        if cwd and not hidden:
            data["cwd"] = str(canonical(cwd))
            if type(pid) is int:
                data["started_by"] = {"host": socket.gethostname(), "pid": pid, "start": start}
        atomic_json(marker, data, until=time.monotonic(), cache=True)
    except (OSError, ValueError, TypeError, RuntimeError):
        # If the replace failed, at least signal a successful but unattributed launch. An empty
        # bg.log cannot say this: it was opened before Popen and can outlive a failed launch.
        if not hidden:
            try:
                marker.touch(exist_ok=False)
            except OSError:
                pass
    return start


def look_run(p: Paths, run_id: str) -> tuple[dict | None, str | None]:
    """Like load_run for a validated run id, keeping the reason a record could not be read."""
    return look_record(p.runs / run_id / "run.json")


def record_files(p: Paths) -> list[Path]:
    """The run.json of every run folder, for look_record: also one that is not there (MISSING), and one in a folder
    closed to this user, which `glob("*/run.json")` may leave out as if there were no such run (#1640)."""
    return [d / "run.json" for d in sorted(p.runs.iterdir())] if p.runs.exists() else []


def cannot_read(run_id: str) -> str:
    """The words for a record that is there but gives no answer; the same wherever it is said."""
    return f"the record of run {run_id} cannot be read (runs/{run_id}/run.json is locked, damaged or closed to this user)"


def midnight(ahead: int = 0) -> float:
    """When today began; `ahead`: so many days later."""
    t = time.localtime(time.time())
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday + ahead, 0, 0, 0, 0, 0, -1))


def day_of(row: dict) -> float:
    """When a run counts for the day's money: its last paid attempt's end, for one that took no part of it its start."""
    return next((float(t) for t in (row.get("day_ts"), row.get("ts")) if is_finite_num(t)), 0.0)


def spent_today(p: Paths, *agents: str, among: list[dict] | None = None) -> float:
    """USD the attempts of these agents cost since local midnight, as the ledger (or `among`, its rows) has it. What a
    daily cap still leaves: ccx/daymoney.py."""
    since = midnight()
    # A row whose `ts` is not a finite number (it cannot be dated: `inf` would count as today) and an amount that is
    # `inf` / `NaN` / too large for a float (it would make the sum `inf` / `NaN`, or raise) are left out (#1151).
    amounts = ((r.get("ae_by_agent") or {}).get(a, 0.0) for r in (rows(p) if among is None else among)
               if day_of(r) >= since for a in agents)
    return sum(v for v in amounts if is_finite_num(v))


EVAL_PREFIX = "eval-"                       # runs an evaluation script made (scripts/eval, A/B rounds)
SELFTEST_LABELS = ("selftest", "quota-probe", "startup-probe", "two-way-")   # ccx's own probes: say nothing
                                                                            # about how good a rung is


def is_eval(row: dict, runs: dict[str, dict] | None = None) -> bool:
    """True for a run that measured ccx rather than did the person's work: label `eval-...`, started with
    `--no-ab`, one of ccx's own probes, or dismissed (`ccx verify RUN --dismiss`: a test or leftover that counts
    neither way). Statistics that learn or judge from real use leave these out.
    A verdict row has no label of its own: pass `runs` (run_id -> run row, see `runs_by_id`) to judge it by
    the run it points at."""
    if row.get("type") and runs is not None:
        row = runs.get(row.get("run_id") or "", row)
    label = row.get("label") or ""
    return bool(row.get("no_ab") or row.get("dismissed")) or label.startswith(EVAL_PREFIX)         or label.startswith(SELFTEST_LABELS)


def runs_by_id(rows_: list[dict]) -> dict[str, dict]:
    """run_id -> run row (rows without a 'type'), for `is_eval` on the verdict rows that point at them."""
    return {r["run_id"]: r for r in rows_ if not r.get("type") and r.get("run_id")}


SOFT_MAX_OVERTURN = 0.2    # J7: above this share of overturned probable verdicts they stop feeding routing ...
SOFT_MIN_RECHECKED = 5      # ... once at least this many were judged again by the person or the lead


def soft_trust(rows_: list[dict]) -> dict:
    """How often a probable verdict ccx drew by itself (H13, `soft`) was later judged the other way by the person
    or the lead. Too often, and a weak check is passing wrong work as right: probable verdicts then stop teaching."""
    soft: dict[str, bool] = {}
    rechecked = overturned = 0
    for r in rows_:                                     # the ledger is in time order
        if r.get("type") != "verify" or not r.get("run_id"):
            continue
        rid = r["run_id"]
        if r.get("soft"):
            soft.setdefault(rid, bool(r.get("ok")))
        elif rid in soft:
            rechecked += 1
            overturned += bool(r.get("ok")) != soft.pop(rid)
    n_soft = rechecked + len(soft)
    rate = overturned / rechecked if rechecked else None
    learn_ok = not (rechecked >= SOFT_MIN_RECHECKED and rate > SOFT_MAX_OVERTURN)
    return {"soft": n_soft, "rechecked": rechecked, "overturned": overturned,
            "overturn_rate": None if rate is None else round(rate, 3), "learn": learn_ok}


CHECK_MIN_JUDGED = 3        # J7: a check command that passed this many runs judged by a person or the lead ...
CHECK_MAX_WRONG = 0.2       # ... of which more than this share were wrong lets wrong work through


def check_key(cmd: str, cwd: str | None) -> tuple[str, str, str]:
    """(key, command, place) of an acceptance check. The same command means different things in different
    projects, so the place counts: the folder's name, numbers collapsed (round-1 / round-2 copies of a task
    are one place) and a ccx worktree counted as its repository."""
    import hashlib
    import re
    norm = " ".join((cmd or "").split())
    repo = worktree_repo(cwd, root_only=True)
    place_path = str(repo) if repo is not None else (str(canonical(cwd)) if cwd else "")
    parts = [x for x in re.split(r"[\\/]+", place_path.lower()) if x]
    place = re.sub(r"\d+", "#", parts[-1]) if parts else ""
    return hashlib.sha1(f"{norm}\0{place}".encode("utf-8")).hexdigest()[:12], norm, place


def _run_check(row: dict, p: Paths | None) -> dict | None:
    if "check" in row:
        return row["check"]
    if p is None or not row.get("run_id"):
        return None
    try:
        c = load_run(p, row["run_id"]).get("check")
    except (FileNotFoundError, ValueError, OSError):
        return None
    if not c:
        return None
    key, _, _ = check_key(c.get("cmd", ""), row.get("cwd"))
    return {"key": key, "cmd": c.get("cmd", ""), "passed": bool(c.get("passed")),
            **({"unconfirmed": True} if c.get("none_ran") or c.get("unconfirmed") else {})}


def _final_words(rows_: list[dict]) -> dict[str, bool]:
    """run id -> was it right, by the person's or the lead's last word; not probable ones."""
    return {r["run_id"]: bool(r.get("ok")) for r in rows_ if r.get("type") == "verify" and r.get("run_id") and not r.get("soft")}


def weak_check(rows_: list[dict], p: Paths, cmd: str, cwd: str | None) -> dict | None:
    """What `check_trust` has on this one command (and place) when it is weak, else None. A run whose row does not name its
    check has its run.json read: those judged right are left out at first, for they can only make the command look better."""
    key, final, judged, wrong = check_key(cmd, cwd)[0], _final_words(rows_), 0, 0
    for r in rows_:
        if r.get("type") or r.get("run_id") not in final or "check" not in r and final[r["run_id"]]:
            continue
        c = _run_check(r, p)
        if c and c.get("passed") and not c.get("unconfirmed") and (c.get("key") or check_key(c.get("cmd", ""), r.get("cwd"))[0]) == key:
            judged, wrong = judged + 1, wrong + (not final[r["run_id"]])
    if not wrong or round(wrong / judged, 3) <= CHECK_MAX_WRONG:
        return None
    g = check_trust(rows_, p).get(key)
    return g if g and g["weak"] else None


def check_trust(rows_: list[dict], p: Paths | None = None) -> dict[str, dict]:
    """J7: per acceptance command (and place), how often it passed work that a person or the lead then judged
    wrong. Evaluation runs count too: their verdicts come from hidden tests, the best evidence there is.
    Rows from before ccx kept the check in the ledger are read from their run.json when `p` is given."""
    final = _final_words(rows_)
    out: dict[str, dict] = {}
    for r in rows_:
        if r.get("type") or r.get("run_id") not in final:
            continue
        c = _run_check(r, p)
        if not c or not c.get("passed") or c.get("unconfirmed"):
            continue
        key = c.get("key")
        if not key or key not in out:                   # its command and place are those of the first
            own, cmd, place = check_key(c.get("cmd", ""), r.get("cwd"))
            key = key or own
            out.setdefault(key, {"cmd": cmd, "place": place, "judged": 0, "wrong": 0, "runs": []})
        g = out[key]
        g["judged"] += 1
        if not final[r["run_id"]]:
            g["wrong"] += 1
            g["runs"].append(r["run_id"])
    for g in out.values():
        g["wrong_rate"] = round(g["wrong"] / g["judged"], 3)
        g["weak"] = g["judged"] >= CHECK_MIN_JUDGED and g["wrong_rate"] > CHECK_MAX_WRONG
    return out


WEAK_CHECK_NOTE = "this acceptance command has let wrong work through before: look at the change, not only the check"


def rows(p: Paths) -> list[dict]:
    from .readscope import read
    return read(p.ledger, lambda: _read_rows(p))


def read_row(line: str) -> dict | None:
    """One ledger line, the only place that knows its shape (#1567): a row, or None when it is blank, damaged, not an
    object, names its run by anything but text (#1667), or is a verdict or dismissal that names no run."""
    try:
        row = loads_line(line.strip())
    except ValueError:  # includes JSONDecodeError and integers over Python's digit limit
        return None
    if not isinstance(row, dict):
        return None
    run_id = row.get("run_id")
    if not isinstance(run_id, str) and (run_id is not None or row.get("type") in ("verify", "dismiss")):
        return None
    return row


def last_verdicts(rows_: list[dict]) -> dict[str, dict]:
    """run id -> its latest verdict row."""
    return {r["run_id"]: r for r in rows_ if r.get("type") == "verify"}


def read_verdicts(p: Paths) -> dict[str, dict]:
    """`last_verdicts(rows(p))` without parsing the other rows: a session start waits for this. A file that cannot be
    opened raises, so the caller shows no count instead of a wrong one."""
    if side_stamp(p):              # rare (#1679): a verdict still in a side file has its place among the others
        return last_verdicts([row for line in _all_lines(p) if (row := read_row(line)) is not None])
    try:
        with open(p.ledger, "rb") as f:
            lines = [raw.decode("utf-8", errors="surrogateescape") for raw in f if b'"verify"' in raw]
    except FileNotFoundError:
        return {}
    return last_verdicts([row for line in lines if (row := read_row(line)) is not None])


def ordered_lines(p: Paths) -> tuple[list[str], int | None]:
    """The ledger's lines with (#1679) those of the side files not merged into it yet, each where it was written (see
    `_placed`), and the index among them of the ledger's last line when it has no final newline yet (a row still being
    written), else None. The side files are read first: see `side_lines`."""
    side = side_lines(p)
    text = read_log_text(p.ledger) if p.ledger.exists() else ""
    main = log_lines(text)
    tail = len(main) - 1 if text and not text.endswith("\n") else None
    if not side:
        return main, tail
    placed = _placed(main, side)
    if tail is not None:
        tail += sum(at <= tail for at, _ in placed)
    return _in_place(main, placed), tail


def rows_with_side(p: Paths) -> tuple[Path, list[dict], int]:
    """For viewreader.ledger_rows, while side files wait: (the ledger file, every row in its place, how many lines
    cannot be read). A last line without its newline is still being written: not counted. OSError when it cannot be
    opened."""
    lines, tail = ordered_lines(p)
    rows, bad = [], 0
    for i, line in enumerate(lines):
        if (row := read_row(line)) is not None:
            rows.append(row)
        elif line.strip() and i != tail:
            bad += 1
    return p.ledger, rows, bad


def _all_lines(p: Paths) -> list[str]:
    return ordered_lines(p)[0]


def unreadable_lines(p: Paths) -> int:
    """Count skipped nonblank lines without exposing their contents or changing the file."""
    return sum(read_row(line) is None for line in _all_lines(p) if line.strip())


def _read_rows(p: Paths) -> list[dict]:
    # cut at "\n" only; a line with a non-UTF-8 byte is a damaged row (#1000)
    return finish_rows([row for line in _all_lines(p) if (row := read_row(line)) is not None])


_written: tuple = (None, 0, b"", [])      # the last ledger asked about, how many lines it had, their digest, and their rows


def written(p: Paths) -> list[dict]:
    """The rows as they are in the ledger, without what `rows` adds. To look at, never to change: whoever asks again in
    this process gets the same ones. A job asks three times within its run, and only what was added is parsed again."""
    global _written
    lines = _all_lines(p)
    ledger, n, digest, rows_ = _written
    if ledger != p.ledger or _digest(lines[:n]) != digest:
        n, rows_ = 0, []
    if n < len(lines):
        rows_ = rows_ + [row for line in lines[n:] if (row := read_row(line)) is not None]
    _written = p.ledger, len(lines), _digest(lines), rows_
    return rows_


def _digest(lines: list[str]) -> bytes:
    return hashlib.blake2b("\n".join(lines).encode("utf-8", "surrogatepass")).digest()


def _rewrite_ledger(p: Paths, slim_by_id: dict[str, str], out: dict) -> None:
    """Back up the ledger and put the re-counted rows in. Call with `ledger.lock` held."""
    lines = log_lines(read_log_text(p.ledger))
    bak = p.ledger.with_name(f"ledger.jsonl.bak-{time.strftime('%Y%m%d%H%M%S')}")
    write_log_text(bak, "\n".join(lines) + "\n")
    new = []
    for line in lines:
        row = read_row(line)
        if row is None:
            if line.strip():
                out["unreadable_lines"] += 1
            new.append(line)
            continue
        rid = row.get("run_id")
        if not row.get("type") and rid in slim_by_id:
            fixed = slim_by_id[rid]
            if isinstance(row.get("side_id"), str):     # #1679: a copy left in a side file must still match it
                fixed = _dumps({**json.loads(fixed), "side_id": row["side_id"]}, strict=True)
            new.append(fixed)
        else:
            new.append(line)
    try:      # a row an older ccx appended without the lock (after a lock timeout or an unopenable lock file) is kept
        now = log_lines(read_log_text(p.ledger))
    except OSError:
        now = lines
    new += now[len(lines):]
    tmp = p.ledger.with_suffix(".jsonl.tmp")
    write_log_text(tmp, "\n".join(new) + "\n")       # a damaged line goes back as the bytes it was
    ownwrites.put_in_order(p.ledger, p.state)
    replace(tmp, p.ledger)
    out["ledger_backup"] = str(bak)


NAME = "ledger.jsonl"
LOOKED_AT = 200 << 20           # of a longer ledger nobody asks whether its first part is as it was


def first_part(p: Paths, size: int | None = None) -> tuple[int, str] | None:
    """(how long it is up to its last whole line, the digest of that), or of its first `size` bytes; None: too long to look at."""
    try:
        with open(p.ledger, "rb") as f:
            data = f.read(LOOKED_AT + 1 if size is None else size)
    except FileNotFoundError:
        data = b""
    if len(data) > LOOKED_AT:
        return None
    data = data[:data.rfind(b"\n") + 1] if size is None else data
    return len(data), ownwrites.digest(data)


def put_in_order(p: Paths, own: list[dict]) -> bool:
    """Did ccx write it anew itself, by these notes (ownwrites.rows)?"""
    return ownwrites.anew(own, p.ledger)


def finish_rows(rows_: list[dict]) -> list[dict]:
    """What `rows` adds to the rows as written (changes them in place): the quota units of runs, and `dismissed`."""
    for row in rows_:
        if not row.get("type") or row.get("type") == "selfrun":
            row["quota_units"] = row_quota(row)
    return _mark_dismissed(rows_)


def _mark_dismissed(rows_: list[dict]) -> list[dict]:
    """Run rows of runs dismissed later (a `dismiss` row; a later verdict of the person or the lead undoes it) get
    `dismissed: True`, so `is_eval` leaves them out wherever real use is counted."""
    gone: set[str] = set()
    for r in rows_:
        if r.get("type") == "dismiss" and r.get("run_id"):
            gone.add(r["run_id"])
        elif r.get("type") == "verify" and not r.get("soft"):
            gone.discard(r.get("run_id"))
    if gone:
        for r in rows_:
            if not r.get("type") and r.get("run_id") in gone:
                r["dismissed"] = True
    return rows_


def countable(row: dict, use) -> bool:
    """A run row a table can add up: it names its agent, `use` holds its tokens, and its tokens and amounts are numbers
    (or not known). Old rows, another ccx's and ones edited by hand may lack that: such a row is left out and said to
    be, and must not take the other rows with it (#1895)."""
    def number(v) -> bool:
        return v is None or isinstance(v, (int, float))
    shares = [v for k in ("ae_by_agent", "quota_by_agent") if isinstance(row.get(k), dict) for v in row[k].values()]
    return (isinstance(row.get("to"), str) and _are_tokens(use)
            and all(_are_tokens(row.get(k) or {}) for k in ("usage", "usage4"))
            and all(number(row.get(k)) for k in ("ae_usd", "cost_usd", "quota_units", "seconds", "attempts"))
            and all(number(v) and v is not None for v in shares))


def left_out(p: Paths) -> int:
    """How many lines of the ledger `stats` does not count: damaged ones, and run rows it cannot add up."""
    return unreadable_lines(p) + sum(not r.get("type") and not countable(r, r.get("usage")) for r in rows(p))


def left_out_note(p: Paths, n: int) -> str:
    return (f"{n} ledger line(s) not counted here, so runs and spend may be higher: damaged, or a run without its agent, "
            f"its tokens, its id or its date. They are left as they are in {p.ledger}")


def run_sessions(rows_: list[dict]) -> set[str]:
    """The session ids of the runs in these rows: they are sub-agents', not a lead's."""
    return {s for r in rows_ if not r.get("type") and isinstance(r.get("sessions"), list)
            for s in r["sessions"] if isinstance(s, str)}


def stats(p: Paths) -> list[dict]:
    billing_config(load_config(p))
    agg: dict[tuple, dict] = defaultdict(lambda: {"runs": 0, "done": 0, "escalated": 0,
                                                 "input": 0, "cached": 0, "output": 0,
                                                 "seconds": 0.0, "cost_usd": 0.0, "cost_known": 0,
                                                 "quota_units": 0.0, "ae_usd": 0.0, "ae_known": 0, "unknown": 0,
                                                 "unread": 0})
    for r in rows(p):
        if r.get("type") or not countable(r, r.get("usage")):
            continue
        a = agg[(r["to"], r["start_tier"] if isinstance(r.get("start_tier"), str) else None)]
        a["runs"] += 1
        a["done"] += r.get("status") == "done"
        a["escalated"] += (r.get("attempts") or 0) > 1
        if row_usage_unread(r):                            # not 0 tokens: left out of the averages (#1564)
            a["unread"] += 1
        else:
            for k in ("input", "cached", "output"):
                a[k] += _ok_num(r["usage"].get(k, 0))      # a bad number in a damaged row is not summed (#1158)
        a["seconds"] += _ok_num(r.get("seconds") or 0)
        a["quota_units"] += row_quota(r)
        if r.get("ae_usd") is not None and not _bad_num(r["ae_usd"]):
            a["ae_usd"] += r["ae_usd"]
            a["ae_known"] += 1
        a["unknown"] += row_cost_unknown(r)
        if r.get("cost_usd") is not None and not _bad_num(r["cost_usd"]):
            a["cost_usd"] += r["cost_usd"]
            a["cost_known"] += 1
    out = []
    for (agent, tier), a in sorted(agg.items(), key=lambda x: (x[0][0], str(x[0][1]))):
        n, read = a["runs"], a["runs"] - a["unread"]
        out.append({"agent": agent, "tier": tier, "runs": n,
                    "done_rate": round(a["done"] / n, 2), "escalated": a["escalated"],
                    **{f"avg_{k}": a[k] // read if read else None for k in ("input", "cached", "output")},
                    "avg_seconds": round(a["seconds"] / n, 1),
                    "cost_usd": round(a["cost_usd"], 4) if a["cost_known"] else None,
                    "ae_usd": round(a["ae_usd"], 6) if a["ae_known"] else None,
                    "quota_units": round(a["quota_units"], 6), "cost_unknown_runs": a["unknown"],
                    "usage_unread_runs": a["unread"]})
    return out


def row_cost_unknown(r: dict) -> bool:
    """#1214: some of this run's cost is unknown: an attempt of it (`ae_unknown`, rows written since), or, for an older
    row, the row itself by metering.cost_unknown. Its ae_usd counts only the rest."""
    return bool(r.get("ae_unknown")) or cost_unknown(r)


def row_usage_unread(r: dict) -> bool:
    """#1564: some of the tokens of this run are not known, so its `usage` is at most a part: an attempt of it
    (`usage_unread`, rows written since), or, for an older row, one of unknown cost that names no tokens at all."""
    return bool(r.get("usage_unread")) or (row_cost_unknown(r)
                                           and not _token_total(r.get("usage4") or r.get("usage") or {}))


def claim_final(run_dir: Path, by: str) -> bool:
    """Only one writer closes a run (its own ccx process, or `ccx stop` when that process is gone): the first to
    create final.lock writes the final state and the ledger row; the other leaves both alone. #1132: the file also
    names the machine and the process (`host`, `start`), so a closer that died before its row can be told apart."""
    if got := _claim(run_dir / "final.lock", by):
        drop_git_trace(run_dir)
    return got


GIT_TRACE = "git-trace.jsonl"       # which git commands its AI gave and when (outside.py): with every word of them, so only while it works


def drop_git_trace(run_dir: Path) -> None:
    with suppress(OSError):
        (run_dir / GIT_TRACE).unlink(missing_ok=True)


def _claim(f: Path, by: str) -> bool:
    from .runners import proc_start
    # worked out before the file exists: between creating it and writing it, a reader sees an empty claim
    text = json.dumps({"by": by, "pid": os.getpid(), "ts": time.time(), "host": socket.gethostname(),
                       "start": proc_start(os.getpid())})
    try:
        fd = os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:                        # a full disk (#1876): an empty claim would be somebody else's to everyone
        f.unlink(missing_ok=True)
        raise
    return True


def final_holder(run_dir: Path) -> tuple[Path, dict] | None:
    """#1132: the newest claim on closing this run (final.lock, or the final.lock.<n> of the latest takeover) and what it
    says ({} when unreadable: a closer that died between creating and writing it). None: nobody claimed it."""
    f = run_dir / "final.lock"
    if not f.exists():
        return None
    n = 1
    while (run_dir / f"final.lock.{n}").exists():
        f = run_dir / f"final.lock.{n}"
        n += 1
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        data = {}
    return f, data if isinstance(data, dict) else {}


TAKEOVER_MAX = 2      # final.lock.1 and .2: a taker that died too is taken over once; a third failure is the record's


def take_over_final(run_dir: Path, held: Path, by: str) -> bool:
    """#1132: claim closing after `held`'s holder was found gone, by creating the next final.lock.<n> the way final.lock
    is created: of several callers that judged the same holder gone exactly one wins, and nothing is renamed or removed,
    so a live claim made meanwhile is never moved aside (a takeover can itself be taken over). Not past TAKEOVER_MAX:
    closing a record that fails every time is left alone, as before #1132, not retried by every sweep."""
    n = 1 if held.name == "final.lock" else int(held.name.rsplit(".", 1)[1]) + 1
    return n <= TAKEOVER_MAX and _claim(run_dir / f"final.lock.{n}", by)


def takeovers_used_up(run_dir: Path) -> bool:
    """#1132: closing this run was taken over TAKEOVER_MAX times and failed each time (see recover.closing_stuck)."""
    return (run_dir / f"final.lock.{TAKEOVER_MAX}").exists()


def write_record(run_dir: Path, record: dict) -> None:
    record["role"] = record.get("role") or (record.get("route") or {}).get("role")
    # a part too deep to write is a note: the run keeps its final record (#1037)
    atomic_text(run_dir / "run.json", _dumps(record, indent=2))
    happened.keep(run_dir, lambda: record)


def keep_told(run_dir: Path) -> None:
    """After a change to what lies beside the record (undone.json, stop.request): what happened is told from all of it."""
    happened.keep(run_dir, lambda: look_record(run_dir / "run.json", SHOW_WAIT)[0])


def job_of(run_dir: Path) -> str | None:
    """The job a run is a part of: its `task_id`, which a resume and a hand-over to another AI keep."""
    rec = look_record(run_dir / "run.json")[0]
    return happened.job(rec, run_dir) if rec else None


@contextmanager
def verdict_lock(p: Paths, run_id: str, *, required=False):
    """Serialize verdict changes. A busy writer must never be bypassed after a timeout."""
    if not (p.runs / run_id).is_dir():
        # Do not create a run folder for a mistyped ID.
        if required:
            raise oslock.Unlockable("missing run")
        raise FileNotFoundError(f"no ccx run {run_id!r} under {p.runs}")
    from . import hookbudget
    try:      # in a session hook (the start upkeep's sweeps) far shorter than 2 s (hookbudget.lock_wait)
        f = oslock.take(p.runs / run_id / "verdict.lock", hookbudget.lock_wait(2),
                        lambda: oslock.Unlockable("busy"))
    except oslock.Unlockable as exc:
        if required:
            raise
        raise ValueError(f"could not lock verdict for {run_id}: {exc}. No verdict written, retry.") from exc
    try:
        yield
    finally:
        oslock.let_go(f)
