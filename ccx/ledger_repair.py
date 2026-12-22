"""`ccx repair`: re-count the Codex attempts written before ccx counted only the growth of a resumed session, in the run
records and in the ledger (`ccx/ledger.py`, which owns that file: this only puts re-counted rows in, under its lock)."""
from __future__ import annotations

import copy
import json
import time
from contextlib import ExitStack

from . import learn, ledger, oslock
from .config import Paths, load_config
from .ledger import Patience, read_record, read_row, record_files, recorded_name, unreadable_lines
from .logfile import log_lines, read_log_text, replace, write_log_text
from .metering import _bad_num, _is_finite_num, _is_num, billing_config

REPAIR_LOCK_TIMEOUT = 10.0     # seconds `repair --apply` waits for the ledger lock before leaving the ledger alone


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
        new.append(slim_by_id[rid] if not row.get("type") and rid in slim_by_id else line)
    try:      # a row an appender wrote without the lock (it fell back after a lock timeout or an unopenable lock file) is kept
        now = log_lines(read_log_text(p.ledger))
    except OSError:
        now = lines
    new += now[len(lines):]
    tmp = p.ledger.with_suffix(".jsonl.tmp")
    write_log_text(tmp, "\n".join(new) + "\n")       # a damaged line goes back as the bytes it was
    replace(tmp, p.ledger)
    out["ledger_backup"] = str(bak)


def _repairable(rec) -> bool:
    """Only whether `repair`'s loop can read this run.json without raising (#1102): the fields it touches have the
    shape it expects. It does not judge whether the record is otherwise sound. A bool is not taken as a number."""
    if not isinstance(rec, dict):
        return False
    attempts = rec.get("attempts", [])
    if not isinstance(attempts, list) or not (not rec.get("ts") or _is_num(rec["ts"])):
        return False
    for a in attempts:
        if not isinstance(a, dict):
            return False
        if a.get("ae_usd") is not None and not _is_num(a["ae_usd"]):
            return False
        if a.get("session_id") is not None and not isinstance(a["session_id"], str):
            return False
        for key, names in (("usage", ("input_tokens", "cached_input_tokens", "output_tokens")),
                           ("codex_total", ("input", "cached", "output"))):   # the keys the loop reads; a None would raise
            v = a.get(key)
            if v and (not isinstance(v, dict) or not all(_is_num(v.get(n, 0)) for n in names)):
                return False
    return True


_USAGE_CORE = ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens",
               "input", "cached", "output")


def _usage_readable(rec: dict) -> bool:
    """Whether every number `repair` and the ledger row take from this run is an ordinary finite one (#1119): the
    attempts' `usage` values (all keys: the row sums every one) and `codex_total`. `inf`/`NaN` would set the session's
    running total out of reach of every later run, a string or list raises a ValueError (not a run's shape error:
    a wrong config is one too). A bool is not a number; None is only taken where the sums skip it. The run's `ts`
    (a NaN makes the sort by it unreliable) and each attempt's `ae_usd` (it reaches `ae_before`/`ae_after` as
    Infinity/NaN) are not to be `inf`/`NaN` either (#1145); a missing or None `ts` and `ae_usd: None` are as before."""
    ts = rec.get("ts")
    if _bad_num(ts):                                # inf / NaN, or an integer too large for a float (#1151)
        return False
    for a in rec.get("attempts", []):
        ae = a.get("ae_usd")                        # an integer too large for a float raised in the sums (#1151)
        if _bad_num(ae):
            return False
        sec = a.get("seconds")                      # the row's "seconds" would be written as Infinity / NaN (#1151)
        if _bad_num(sec):
            return False
        for key in ("usage", "codex_total"):
            v = a.get(key)
            if not isinstance(v, dict):
                continue
            for k, x in v.items():
                if x is None and key == "usage" and k not in _USAGE_CORE:
                    continue
                if not _is_finite_num(x):      # inf / NaN / a string / a bool, and an integer too large for a float (#1158)
                    return False
    return True


# What a run with a shape `repair` cannot handle raises (#1111). Not ValueError: a wrong config is one (#1111).
_SHAPE_ERRORS = (AttributeError, KeyError, TypeError, OverflowError, RecursionError)


def repair(p: Paths, apply: bool = False) -> dict:
    """Re-count Codex attempts written before ccx counted only the growth of a resumed session (`codex exec
    resume` reports the session's running total). Dry run unless apply; idempotent (fixed attempts carry
    codex_total). The ledger is backed up first."""
    from .agents.codex import _codex_growth, _session_total
    recs, skipped, patience, unread, refused = [], 0, Patience(), [], False
    for f in record_files(p):
        try:
            rec = read_record(f, patience=patience)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, ValueError, RecursionError) as e:    # ValueError: bad JSON, an over-long integer (#1087), bytes
            unread.append(f.parent.name)                # that are not UTF-8; RecursionError: nested too deeply (#1111)
            refused |= isinstance(e, OSError)
            continue
        if not isinstance(rec, dict):       # #1082, and damaged for look_record too
            unread.append(f.parent.name)
            continue
        if not _repairable(rec):    # fields the loop below cannot read (#1102): left alone
            continue
        if _usage_readable(rec):
            recs.append((f, rec))
        else:                       # inf / NaN / a non-number among its usage numbers (#1119): left alone, and counted
            skipped += 1
    recs.sort(key=lambda x: x[1].get("ts") or 0)
    seen, changed, fixed = {}, [], []
    cfg, cfg_error = None, None
    for f, rec in recs:
        before = sum(a.get("ae_usd") or 0 for a in rec.get("attempts", []))
        touched = False
        # The loop works on copies, kept only when it went through: a run it cannot handle is left as if it were not
        # there, for the later runs of the same session too (#1111). A run only its ledger row cannot be made for
        # still sets the session's running total (its usage is sound; counting it for the next run avoids
        # charging that stretch to the next run), but is not rewritten.
        try:
            rec_try, seen_try = copy.deepcopy(rec), dict(seen)
            for a in rec_try.get("attempts", []):
                sid = a.get("session_id")
                if not sid or (total := _session_total(a, seen_try.get(sid))) is None:
                    continue
                if a.get("codex_total"):  # keep the baseline without changing the attempt or its identity
                    seen_try[sid] = total
                    continue
                if sid in seen_try:
                    a["usage"] = _codex_growth(total, seen_try[sid])
                    ae = learn.price_usd(p, "codex", a.get("model"), a["usage"])
                    a["ae_usd"] = round(ae, 6) if ae is not None else None
                    touched = True
                a["codex_total"] = total
                seen_try[sid] = total
        except _SHAPE_ERRORS:      # a shape the loop cannot handle (#1111): skipped, usage not trusted, file and row untouched
            skipped += 1
            continue
        seen = seen_try
        if not (touched and isinstance(rec_try.get("run_id"), str)):    # no run_id: it cannot be matched to a row, so it is not rewritten
            continue
        # #1111, #1482: a missing duration or an unattributed charge can block a rewrite,
        # but cannot erase readable usage. The next run still needs this session total.
        if any(not _is_finite_num(a.get("seconds")) or
               (a.get("ae_usd") is not None and not a.get("recovered") and not recorded_name(a.get("agent")))
               for a in rec.get("attempts", [])):
            skipped += 1
            continue
        if cfg is None:               # the ledger row is made here, before the lock
            try:
                cfg = load_config(p)
                billing_config(cfg)   # a wrong config is not a wrong run: it must not skip every run (#1111)
            except Exception as e:  # noqa: BLE001 — only a rewrite of the ledger needs the real config: raised below
                cfg, cfg_error = {}, e
        try:
            slim = ledger._slim(rec_try, cfg)
            after = sum(a.get("ae_usd") or 0 for a in rec_try["attempts"])
        except _SHAPE_ERRORS:          # the row cannot be made (#1111): skipped, file and row untouched
            skipped += 1
            continue
        try:                           # an Infinity / NaN anywhere in the row is not valid JSON: not written (#1151)
            row = json.dumps(slim, ensure_ascii=False, allow_nan=False)
        except (ValueError, *_SHAPE_ERRORS):      # one scope with the row's making above (#1158)
            skipped += 1
            continue
        changed.append({"run_id": rec_try["run_id"], "ae_before": round(before, 5), "ae_after": round(after, 5)})
        fixed.append((f, rec_try, row))
    if cfg_error is not None and apply and fixed and p.ledger.exists():
        raise cfg_error                      # as before: the config is read for a ledger rewrite and its error comes out
    out = {"applied": apply, "runs_fixed": len(changed), "runs": changed, "unreadable_lines": 0,
           "ae_before": round(sum(c["ae_before"] for c in changed), 5),
           "ae_after": round(sum(c["ae_after"] for c in changed), 5)}
    if skipped:                       # runs left alone because they could not be handled (#1111); absent when none
        out["skipped_runs"] = skipped
    if unread:                        # a later run of the same session would be charged for these too (#1566)
        out["unreadable_runs"] = unread
    stopped = refused and apply       # a damaged record stays damaged, so it does not stop the repair of the others
    if stopped or not apply or not fixed:
        try:
            out["unreadable_lines"] = unreadable_lines(p)
        except OSError:     # these paths never read the ledger before the count was added: stay at 0, don't fail
            pass
        if stopped:
            out.update(applied=False, locked=True, note="a run record is locked or closed to this user, so what later "
                       "runs of its session used cannot be told; nothing was rewritten",
                       next="run `ccx repair --apply` again")
        else:
            out["note"] = ("nothing to fix" + (" in the records that can be read" if unread else "") if apply else
                           "dry run: add --apply" + ("; what the runs in unreadable_runs used is not taken off, so the "
                                                     "amounts can be too high" if unread else ""))
        return out
    # Ledger first, run.json after: if a step fails, the run.json files still hold the old numbers, so running
    # `repair --apply` again recomputes and fixes the same rows (the other order would say "nothing to fix").
    if p.ledger.exists():
        # Worked out before the lock (it only needs the run.json files; made in the loop above, so that a run whose
        # row cannot be made is skipped): the locked part below is read, apply, replace.
        slim_by_id = {rec["run_id"]: row for _, rec, row in fixed}
        # The same lock `_append_row` takes: a row appended between our last read and the replace would be lost.
        # Whatever the ledger holds once we have the lock is what gets rewritten (the earlier read is not reused).
        # Only getting the lock counts as "locked"; an error from the work inside it comes out as it always did.
        with ExitStack() as stack:
            why = ""
            try:
                stack.enter_context(oslock.wait_lock(p, name="ledger.lock", timeout=REPAIR_LOCK_TIMEOUT))
            except TimeoutError:
                why = "the ledger is busy (another ccx process holds its lock)"
            except OSError as e:
                why = f"the ledger lock file could not be opened ({type(e).__name__}: {e})"
            if not why:
                _rewrite_ledger(p, slim_by_id, out)
        if why:
            # Not a closing path, so failing is safe; rewriting without the lock is what loses rows. run.json stays
            # as it was, so running `repair --apply` later recomputes the same fix.
            try:      # counted as the dry run does it (the rewrite that would have counted them did not run)
                out["unreadable_lines"] = unreadable_lines(p)
            except OSError:
                pass
            out.update(applied=False, locked=True, note=f"{why}; nothing was rewritten",
                       next="run `ccx repair --apply` again in a moment")
            return out
    for f, rec, _ in fixed:
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        replace(tmp, f)
    return out
