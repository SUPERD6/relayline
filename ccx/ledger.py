"""Run records and the token ledger.

Every run appends one line to <hub>/ccx/ledger.jsonl. `ccx stats` reads it so
routing can be tuned from real numbers instead of guesses.
"""
from __future__ import annotations

import copy
import json
import math
import os
import socket
import sys
import time
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path

from . import oslock
from .config import SUBAGENT_SWITCHES, Paths, load_config
from .gitpaths import canonical, worktree_repo
from .logfile import loads_line, log_lines, open_append, read_log_text, replace, write_log_text
from .rungs import model_of


def billing_config(cfg: dict) -> dict:
    """Validate billing settings where they are consumed, including hand-edited TOML."""
    b = cfg.get("billing", {})
    if not isinstance(b, dict):
        raise ValueError("billing must be a table")
    if b.get("mode", "api") not in ("api", "subscription"):
        raise ValueError("billing.mode must be api or subscription")

    def weight(v, key):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{key} must be a finite non-negative number (units per token)")

    weight(b.get("quota_unit", 1.0), "billing.quota_unit")
    for group in ("vendors", "providers"):
        entries = b.get(group, {})
        if not isinstance(entries, dict):
            raise ValueError(f"billing.{group} must be a table")
        for name, entry in entries.items():
            key = f"billing.{group}.{name}"
            if not isinstance(entry, dict):
                raise ValueError(f"{key} must be a table")
            if "quota_unit" in entry:
                weight(entry["quota_unit"], f"{key}.quota_unit")
            models = entry.get("models", {})
            if not isinstance(models, dict):
                raise ValueError(f"{key}.models must be a table of model weights")
            for model, value in models.items():
                weight(value, f"{key}.models.{model}")
    return {"mode": b.get("mode", "api"), "quota_unit": b.get("quota_unit", 1.0),
            "vendors": b.get("vendors", {}), "providers": b.get("providers", {})}


def _is_num(x) -> bool:
    """A number. A bool is not one (`True` is an int to Python, but nobody means 1 by it in a record). The one place
    that says so: the other checks here and in `report` build on it (#1158)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_finite_num(x) -> bool:
    """A real number: not `inf` / `NaN`, not an integer too large for a float (`math.isfinite` raises OverflowError
    on it) (#1151)."""
    if not _is_num(x):
        return False
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


def _bad_num(x) -> bool:
    """A number that is not a real one (`inf`, `NaN`, an integer no float can hold): what a damaged record or ledger
    line can carry. A string, None or a bool is not this: it is as wrong or as fine as it was before (#1158)."""
    return _is_num(x) and not _is_finite_num(x)


def _ok_num(x, default=0):
    """`x`, or `default` when it is a bad number: such a value is "not known", not a figure to add up or show (#1158)."""
    return default if _bad_num(x) else x


def _count(v) -> int:
    """A token count as an int. A bad number (`inf` / `NaN`, which `int()` raises on; an integer too large for a
    float, which raises when it is weighted) is not a count and is taken as 0 (#1151, #1158); anything else is
    converted as before."""
    if _bad_num(v):
        return 0
    return int(v or 0)


def _token_total(u: dict) -> int:
    """Normalized buckets only: the 1-hour cache-write subset must not be counted twice."""
    if any(k in u for k in ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens")):
        return sum(_count(u.get(k)) for k in
                   ("input_tokens", "cache_write_tokens", "cached_input_tokens", "output_tokens"))
    # Old compact usage: input already includes cache_write.
    return sum(_count(u.get(k)) for k in ("input", "cached", "output"))


def quota_units(cfg: dict, agent: str, model: str, u: dict) -> float:
    """A configured token proxy, not the vendor's remaining quota or an invoice."""
    from .agents import vendor
    b = billing_config(cfg)
    unit = b["quota_unit"]
    for entry in (b["vendors"].get(vendor(agent, cfg), {}), b["providers"].get(agent, {})):
        unit = entry.get("models", {}).get(model, entry.get("quota_unit", unit))
    return round(_token_total(u) * unit, 6)


def attempts_of(record) -> list[dict]:
    """#1140: a run's attempts that can be read. run.json's `attempts` is a list of objects; another shape (a number,
    a string, an object: hand-edited or damaged) counts as no attempts, and an item that is not an object as no
    attempt, so reading the record (`ccx show`, the ledger row, the sweep) does not raise on it. The record is not
    changed; the items themselves are not checked."""
    atts = record.get("attempts") if isinstance(record, dict) else None
    return [a for a in atts if isinstance(a, dict)] if isinstance(atts, list) else []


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
    return _token_total(row.get("usage4") or row.get("usage") or {})


def new_run_id(p: Paths) -> str:
    """A fresh run id (YYYYMMDD-HHMMSS-xxxx) whose folder this call created, so no other run can have it: two runs
    started in the same second drew the same 4 hex digits once in a while (1 in 65536 per pair), shared one run
    folder, and the second found the first one's final.lock (CI: 'final.lock was already taken by run')."""
    import uuid
    if getattr(p, "runs", None) is None:         # no hub paths (a caller's stand-in): an id, nothing reserved
        return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    p.runs.mkdir(parents=True, exist_ok=True)
    while True:
        rid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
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


def _append_row(p: Paths, row: dict) -> None:
    line = _dumps(row, strict=True) + "\n"
    # final.lock only guards one run. Serialize the tail check through close across all writers.
    with ExitStack() as stack:
        why = ""
        try:
            stack.enter_context(oslock.wait_lock(p, name="ledger.lock"))
        except TimeoutError:
            # A finalized run has no later retry. Only lock acquisition can fall back (TimeoutError is an OSError: first).
            why = "was busy"
        except OSError:
            why = "could not be opened"        # the lock file itself: the ledger may still be writable
        with open_append(p.ledger) as f:
            f.write(line)
        if why:
            try:
                if sys.stderr is not None:     # print(file=None) would write to stdout, into any JSON there
                    print(f"ccx: ledger lock {why}, appended row without it", file=sys.stderr)
            except (OSError, ValueError):      # stderr is gone or closed: the row is written, say nothing
                pass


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
        with oslock.wait_lock(p, name="ledger.lock"):
            if any(not r.get("type") and r.get("run_id") == rid for r in _read_rows(p)):
                return False
            with open_append(p.ledger) as f:
                f.write(line)
    except OSError:                    # TimeoutError included: busy, or the lock file can't be opened
        return None
    _mark_booked(p, record)
    return True


def _slim(record: dict, cfg: dict | None = None) -> dict:
    atts = attempts_of(record)                # #1140: an `attempts` of another shape is no attempts
    slim = {k: record.get(k) for k in ("run_id", "label", "to", "caller", "caller_vendor", "tier", "start_tier",
                                       "mode", "ok", "ts", "kind", "task", "step", "cwd", "session_id",
                                       "lead_session", "continue_depth", "ephemeral", "mode_source")}
    if record.get("asked_by"):
        slim["asked_by"] = record["asked_by"]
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
    changed = sorted(k for k, v in (record.get("subagent_switches") or {}).items()
                     if k in SUBAGENT_SWITCHES and v != SUBAGENT_SWITCHES[k])
    if changed:            # [subagent] switches away from today's default (absent: every one at its default)
        slim["subagent_switches"] = changed
    # an attempt's amount or seconds that is `inf` / `NaN` / too large for a float is "not known": left out of the sums,
    # not written as Infinity / NaN, and no OverflowError (#1158)
    ae = [a["ae_usd"] for a in atts if a.get("ae_usd") is not None and not _bad_num(a["ae_usd"])]
    slim["ae_usd"] = round(sum(ae), 6) if ae else None
    from .learn import cost_unknown
    unknown = sum(1 for a in atts if cost_unknown(a))
    if unknown:              # #1214: attempts whose cost is unknown (ae_usd above leaves them out: a floor, not the sum)
        slim["ae_unknown"] = unknown
    by: dict[str, float] = {}
    for a in atts:
        if a.get("ae_usd") is not None and not _bad_num(a["ae_usd"]):
            agent = agent_or_unknown(interrupted_identity(record, a) or a)
            by[agent] = round(by.get(agent, 0.0) + a["ae_usd"], 6)
    slim["ae_by_agent"] = by
    slim["quota_by_agent"] = record_quota(record, cfg or {})
    slim["quota_units"] = round(sum(slim["quota_by_agent"].values()), 6)
    slim["status"] = (record.get("result") or {}).get("status", "error")
    slim["usage"] = sum_usage(atts)
    u4: dict[str, int] = {}
    for a in atts:
        for k, v in (a.get("usage") or {}).items():
            u4[k] = u4.get(k, 0) + _count(v)
    slim["usage4"] = u4
    elapsed = [a["seconds"] for a in atts if _is_finite_num(a.get("seconds"))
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
        if c.get("unchanged_tree"):                 # the run changed nothing: the check ran on the tree it found
            slim["check"]["unchanged_tree"] = True
        cov = c.get("covers") or {}
        if cov:                                     # P1-10: how many test files it ran; did the run change them
            slim["check"]["covers_n"] = None if cov.get("unknown") else cov.get("n_files")
            for k in ("basis_changed", "own_tests_only", "filtered", "added_to", "self_authored"):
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
    ids = list(dict.fromkeys(run_ids))
    labels = {f"review:{i}" for i in ids}
    mine = [r for r in rows(p) if not r.get("type") and (r.get("run_id") in ids or r.get("label") in labels)]
    tok = {"input": 0, "cache_write": 0, "cached": 0, "output": 0}
    for r in mine:
        for k in tok:
            tok[k] += _count((r.get("usage") or {}).get(k))
    def total(key, nd):
        known = [r[key] for r in mine if r.get(key) is not None and not _bad_num(r[key])]
        return round(sum(known), nd) if known else None
    return {"runs": ids, "reviews": sum(r.get("label") in labels for r in mine), "tokens": tok,
            "ae_usd": total("ae_usd", 6), "cost_usd": total("cost_usd", 5),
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


def record_files(p: Paths) -> list[Path]:
    """The run.json of every run folder, for look_record: also one that is not there (MISSING), and one in a folder
    closed to this user, which `glob("*/run.json")` may leave out as if there were no such run (#1640)."""
    return [d / "run.json" for d in sorted(p.runs.iterdir())] if p.runs.exists() else []


def cannot_read(run_id: str) -> str:
    """The words for a record that is there but gives no answer; the same wherever it is said."""
    return f"the record of run {run_id} cannot be read (runs/{run_id}/run.json is locked, damaged or closed to this user)"


def spent_today(p: Paths, agent: str) -> float:
    """USD this agent's attempts cost since local midnight (for a daily cap on pay-per-token providers)."""
    t = time.localtime()
    midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    # A row whose `ts` is not a finite number (it cannot be dated: `inf` would count as today) and an amount that is
    # `inf` / `NaN` / too large for a float (it would make the sum `inf` / `NaN`, or raise) are left out (#1151).
    amounts = ((r.get("ae_by_agent") or {}).get(agent, 0.0) for r in rows(p)
               if _is_finite_num(r.get("ts")) and r["ts"] >= midnight)
    return sum(v for v in amounts if _is_finite_num(v))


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
    return {"key": key, "cmd": c.get("cmd", ""), "passed": bool(c.get("passed"))}


def check_trust(rows_: list[dict], p: Paths | None = None) -> dict[str, dict]:
    """J7: per acceptance command (and place), how often it passed work that a person or the lead then judged
    wrong. Evaluation runs count too: their verdicts come from hidden tests, the best evidence there is.
    Rows from before ccx kept the check in the ledger are read from their run.json when `p` is given."""
    final = {}
    for r in rows_:                                     # the person's or the lead's last word; not probable ones
        if r.get("type") == "verify" and r.get("run_id") and not r.get("soft"):
            final[r["run_id"]] = bool(r.get("ok"))
    out: dict[str, dict] = {}
    for r in rows_:
        if r.get("type") or r.get("run_id") not in final:
            continue
        c = _run_check(r, p)
        if not c or not c.get("passed"):
            continue
        key = c.get("key") or check_key(c.get("cmd", ""), r.get("cwd"))[0]
        _, cmd, place = check_key(c.get("cmd", ""), r.get("cwd"))
        g = out.setdefault(key, {"cmd": cmd, "place": place, "judged": 0, "wrong": 0, "runs": []})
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
    object, or a verdict or dismissal that names no run."""
    try:
        row = loads_line(line.strip())
    except ValueError:  # includes JSONDecodeError and integers over Python's digit limit
        return None
    if not isinstance(row, dict) or row.get("type") in ("verify", "dismiss") and not isinstance(row.get("run_id"), str):
        return None
    return row


def last_verdicts(rows_: list[dict]) -> dict[str, dict]:
    """run id -> its latest verdict row."""
    return {r["run_id"]: r for r in rows_ if r.get("type") == "verify"}


def read_verdicts(p: Paths) -> dict[str, dict]:
    """`last_verdicts(rows(p))` without parsing the other rows: a session start waits for this. A file that cannot be
    opened raises, so the caller shows no count instead of a wrong one."""
    try:
        with open(p.ledger, "rb") as f:
            lines = [raw.decode("utf-8", errors="surrogateescape") for raw in f if b'"verify"' in raw]
    except FileNotFoundError:
        return {}
    return last_verdicts([row for line in lines if (row := read_row(line)) is not None])


def unreadable_lines(p: Paths) -> int:
    """Count skipped nonblank lines without exposing their contents or changing the file."""
    if not p.ledger.exists():
        return 0
    return sum(read_row(line) is None for line in log_lines(read_log_text(p.ledger)) if line.strip())


def _read_rows(p: Paths) -> list[dict]:
    if not p.ledger.exists():
        return []
    # cut at "\n" only; a line with a non-UTF-8 byte is a damaged row (#1000)
    return finish_rows([row for line in log_lines(read_log_text(p.ledger)) if (row := read_row(line)) is not None])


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


def stats(p: Paths) -> list[dict]:
    billing_config(load_config(p))
    agg: dict[tuple, dict] = defaultdict(lambda: {"runs": 0, "done": 0, "escalated": 0,
                                                 "input": 0, "cached": 0, "output": 0,
                                                 "seconds": 0.0, "cost_usd": 0.0, "cost_known": 0,
                                                 "quota_units": 0.0, "ae_usd": 0.0, "ae_known": 0, "unknown": 0})
    for r in rows(p):
        if r.get("type"):
            continue
        a = agg[(r["to"], r["start_tier"])]
        a["runs"] += 1
        a["done"] += r.get("status") == "done"
        a["escalated"] += r.get("attempts", 1) > 1
        for k in ("input", "cached", "output"):
            a[k] += _ok_num(r["usage"].get(k, 0))          # a bad number in a damaged row is not summed (#1158)
        a["seconds"] += _ok_num(r.get("seconds", 0))
        a["quota_units"] += row_quota(r)
        if r.get("ae_usd") is not None and not _bad_num(r["ae_usd"]):
            a["ae_usd"] += r["ae_usd"]
            a["ae_known"] += 1
        a["unknown"] += row_cost_unknown(r)
        if r.get("cost_usd") is not None and not _bad_num(r["cost_usd"]):
            a["cost_usd"] += r["cost_usd"]
            a["cost_known"] += 1
    out = []
    for (agent, tier), a in sorted(agg.items()):
        n = a["runs"]
        out.append({"agent": agent, "tier": tier, "runs": n,
                    "done_rate": round(a["done"] / n, 2), "escalated": a["escalated"],
                    "avg_input": a["input"] // n, "avg_cached": a["cached"] // n,
                    "avg_output": a["output"] // n, "avg_seconds": round(a["seconds"] / n, 1),
                    "cost_usd": round(a["cost_usd"], 4) if a["cost_known"] else None,
                    "ae_usd": round(a["ae_usd"], 6) if a["ae_known"] else None,
                    "quota_units": round(a["quota_units"], 6), "cost_unknown_runs": a["unknown"]})
    return out


def row_cost_unknown(r: dict) -> bool:
    """#1214: some of this run's cost is unknown: an attempt of it (`ae_unknown`, rows written since), or, for an older
    row, the row itself by learn.cost_unknown. Its ae_usd counts only the rest."""
    from .learn import cost_unknown
    return bool(r.get("ae_unknown")) or cost_unknown(r)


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
    import time
    from . import learn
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
            slim = _slim(rec_try, cfg)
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


def claim_final(run_dir: Path, by: str) -> bool:
    """Only one writer closes a run (its own ccx process, or `ccx stop` when that process is gone): the first to
    create final.lock writes the final state and the ledger row; the other leaves both alone. #1132: the file also
    names the machine and the process (`host`, `start`), so a closer that died before its row can be told apart."""
    return _claim(run_dir / "final.lock", by)


def _claim(f: Path, by: str) -> bool:
    from .runners import proc_start
    # worked out before the file exists: between creating it and writing it, a reader sees an empty claim
    text = json.dumps({"by": by, "pid": os.getpid(), "ts": time.time(), "host": socket.gethostname(),
                       "start": proc_start(os.getpid())})
    try:
        fd = os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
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
    tmp = run_dir / "run.json.tmp"
    tmp.write_text(_dumps(record, indent=2), encoding="utf-8")      # a part too deep to write is a note: the run keeps its final record (#1037)
    replace(tmp, run_dir / "run.json")      # ccx's own file: atomic replace is fine here
