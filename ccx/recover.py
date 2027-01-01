"""What a killed or abandoned run spent, and closing runs whose ccx process is gone.

A sub-agent stopped mid-run (timeout, spending cap, `ccx stop`, Ctrl+C) or gone mid-run (#1214) prints no final usage
line: Codex's comes with turn.completed, Claude's with the result event. Its tokens were spent all the same, so they
are read back from what is there: Claude's transcript (never the stream's placeholders, #818), Codex's session file
(rollout); with nothing to read, what it spent is unknown, never 0. A run
whose ccx process died leaves a record that says `running` forever; `sweep` closes it as interrupted, with that
usage, so `ccx stats` counts it and `ccx resume` continues it. A run whose closer died after the final record but
before its ledger row gets that row from `sweep` too (#1132).
"""
from __future__ import annotations

import os
import socket
import time
from contextlib import nullcontext
from pathlib import Path

from . import diskroom, ledger
from .config import Paths, codex_home, loads_deep_safe
from .ledger import recorded_name
from .metering import day_settle
from .osproc import _same_image
from .cliparts import read_back, usage_dict
from .runners import _start_matches, ccx_alive, pid_alive, same_process

STALE_SEC = 600            # no heartbeat for this long, and liveness can't be checked: the run is gone
SWEEP_DAYS = 14            # only runs this young are looked at


def _session_window(readings, before, since):
    """Establish the start before checking the window, even if the files were read in another order."""
    from .agents.codex import _checked_total

    start = _checked_total(before)
    has_history = before is not None
    total = None
    dated = sorted((r for r in readings if r[0] is not None), key=lambda r: r[0])
    for stamp, counts in dated:
        if stamp < since:
            has_history = True  # even damaged history rules out assuming a new session
            start = _checked_total(counts, start) or start
        else:
            total = _checked_total(counts, total or start) or total
    # A consistent undated total can move the next resume boundary forward. It cannot
    # turn unknown history into a first turn or override a dated charge for this turn.
    dated_end = total
    for stamp, counts in readings:
        if stamp is None:
            total = _checked_total(counts, total or start) or total
    end = dated_end or (total if start or not since else None)
    growth = None
    if end and end != start and (start or not has_history):
        growth = {k: v - (start or {}).get(k, 0) for k, v in end.items()}
    return growth, total or start


def _codex_attempt(sid: str, since: float, home: Path | None = None, *,
                   before: dict | None = None, lost: list | None = None) -> tuple[dict | None, dict | None]:
    """From the session's rollout file(s): (what its requests since `since` cost, as {input, cached, output}; the
    last reliable running total for completed work). codex-cli 0.164 writes a record per request, also for a turn that
    never finished; its running total covers only what got that far (a turn stopped during its first request was in
    none at all: real run, 2026-10-25). What cannot be read (#1564) leaves the
    cost unknown (None), unless a running total written after it covers it; `lost` gets the times of what could not."""
    from .agents import codex_log
    from .agents.codex import _checked_total
    from .usage import _ts, walk
    root = (home or codex_home()) / "sessions"
    spent, readings, lost = None, [], [] if lost is None else lost
    for f in walk(root, f"rollout-*{sid}.jsonl") if sid else []:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if codex_log.REQUEST_MARK in line or codex_log.COUNT_MARK in line:
                try:
                    e = loads_deep_safe(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                stamp = e.get("timestamp")
                try:
                    t = _ts(stamp) if isinstance(stamp, str) else None
                except (OSError, OverflowError):
                    t = None
                count = codex_log.token_count(e.get("payload"))
                if codex_log.REQUEST_MARK in line and t is not None and t < since:
                    readings.append((t, None))      # there was a prior request, even without a session total
                elif (used := codex_log.request(e)) is not None:
                    if not used:
                        lost.append(t)
                    elif t is not None:
                        spent = spent or dict.fromkeys(used, 0)
                        for key, value in used.items():
                            spent[key] += value
                elif count and count != (None, None):
                    readings.append((t, _checked_total(count[0])))
                    if count[0] == {} and (t is None or t >= since):
                        lost.append(t)
    growth, total = _session_window(readings, before, since)
    if lost:
        spent = None                                # without it the sum is too small
        # the first time that total was written: Codex repeats the line, and a repeat holds nothing newer
        covered = min((t for t, counts in readings if t is not None and counts and counts == total), default=None)
        if covered is None or any(t is None or t > covered for t in lost):
            growth = None
    # Interrupted requests can be absent from token_count. Do not add both sources together.
    return spent if spent is not None else growth, total


def unread(cli: str, sid: str | None, since: float, home: Path | None = None) -> bool:
    """Has this conversation itself (not its sub-agents) used something since then that its file records in a form ccx
    does not know (#1564)? By the reader `partial_usage` has. False for a tool whose reader does not tell."""
    lost: list = []
    _partial(cli, sid, "", None, since, None, home, lost=lost)
    return bool(lost)


def stream_floor(cli: str, stdout: str) -> dict:
    """#1240 review: what a stopped attempt whose transcript cannot be read surely spent at least, from its stream.
    Asked of the tool's own reader (`sessions` adapter field, #1199 step 4); {} for a tool without one, or whose
    stream has no usage before the end, or nothing there."""
    from . import sessions
    return sessions.stream_floor(cli, stdout)


def home_of(cli: str, env: dict, cwd: Path | None = None) -> Path | None:
    """The folder a CLI started with `env` keeps its sessions in, where that names one; None: the usual one."""
    from .agents import NAMES, get
    home = env.get(get(cli).home_env) if cli in NAMES else None
    return (cwd or Path()) / Path(home).expanduser() if home else None


def _partial(cli: str, sid: str | None, stdout: str, cwd: Path | None, since: float,
             before: dict | None, home: Path | None = None,
             lost: list | None = None, short: list | None = None) -> tuple[dict, dict | None, list[str]]:
    """`partial_usage`'s result plus, for Claude, the lines the usage was read from (read once, not twice). Something in
    `short` afterwards: that usage is a lower bound (`cliparts.counts`)."""
    if cli == "claude":
        from .agents.sessions_claude import _claude_partial
        u, lines = _claude_partial(sid, cwd, since, home, short)
        return (u if any(u.values()) else {}), None, lines
    if cli == "codex" and sid:
        from .agents.codex import _checked_total
        start = _checked_total(before)
        spent, reading = _codex_attempt(sid, since, home, before=before, lost=lost)
        total = _checked_total(reading, start)
        if spent and any(spent.values()):
            return usage_dict(fresh=max(0, spent["input"] - spent["cached"]), cached=spent["cached"],
                              out=spent["output"]), total or start, []
        return {}, total or start, []
    return {}, None, []


def partial_usage(cli: str, sid: str | None, stdout: str = "", cwd: Path | None = None, since: float = 0.0,
                  before: dict | None = None, home: Path | None = None,
                  short: list | None = None) -> tuple[dict, dict | None]:
    """What an attempt that ended without its final usage line spent: (usage, Codex's running total to remember
    for the session, or None); empty usage: nothing could be read back, so what it spent is unknown. Claude: its
    transcript's rows since the attempt began (`since`), never the stream (#818); `home`: its config folder, of either. Codex: its per-request records since the attempt began (`since`); older Codex without them:
    the growth of its running total over `before`, the total already counted for the session."""
    return _partial(cli, sid, stdout, cwd, since, before, home, short=short)[:2]


def so_far(cli: str, session: str | None, stdout: str, cwd: Path, since: float, before: dict | None = None,
           home: Path | None = None, kids: dict | None = None) -> list[tuple]:
    """What this attempt's finished requests used, as (model or None for the attempt's own, usage, the usage of each
    request or None); [] when nothing can be read yet. `kids`: Codex's own sub-agents counted so far; None when the
    attempt may have none, of either CLI (their files are then not looked for)."""
    from .agents import get
    from . import livecap, sessions
    # nothing left to stop. Not taken from the parsed result: what a CLI at work says can hold JSON that looks like one
    if livecap.over(cli, stdout):
        return []
    if get(cli).usage_live == "stream":
        got = read_back(get(cli).parse, stdout, "", 0, None)
        # a resumed conversation's result counts it from its start: what this process used is `own_usage` (#1691)
        usage = got.usage if got.own_usage is None else got.own_usage
        return [(None, usage, None)] if usage else []
    by_request = getattr(sessions.of(cli), "by_request", None)
    if by_request and session:
        usage, requests = by_request(session, cwd, since, home)
        own = [(None, usage, requests)] if any(usage.values()) else []
    else:
        usage = partial_usage(cli, session, stdout, cwd, since=since, before=before, home=home)[0]
        own = [(None, usage, None)] if usage else []
    if not own:                                   # no transcript (an ephemeral run): what its stream surely shows, its
        floor = stream_floor(cli, stdout)         # sub-agents' requests possibly among it
        if floor and get(cli).turns_after_result and before is None:      # with its first turn's, as on the receipt
            floor = livecap.at_least(read_back(get(cli).parse, stdout, "", 0).usage, floor)
        return [(None, floor, None)] if floor else []
    return own + (livecap.children(cli, session, cwd, since, home, kids) if session and kids is not None else [])


def _its_end(cli: str | None, run_dir: Path, n) -> dict:
    """Of an attempt whose ccx was gone: had its AI ended its turn all the same, and how? So that it is counted as one that
    worked on the task (nod.py)."""
    from . import livecap
    from .agents import NAMES, get
    if cli not in NAMES:
        return {}
    try:
        printed = (run_dir / f"events.{int(n)}.log").read_text(encoding="utf-8", errors="replace")
    except (OSError, TypeError, ValueError):
        return {}
    if not livecap.over(cli, printed):
        return {}
    got = read_back(get(cli).parse, printed, "", 0)
    said = got.how_it_went().get("said")
    return {"ended": "ok" if got.ok else got.kind, **({"said": said} if said else {})}


def close_dead(p: Paths, run_id: str, kind: str, state: str, why: str, by: str,
               attempt_kind: str | None = None, *, claim_guard=None) -> dict | None:
    """Close a run whose own ccx process is gone: the attempt it was in the middle of becomes one attempt with the
    usage read back (kind `attempt_kind`, else `kind`), then the final state and its one ledger row. None if
    someone else closed it."""
    from . import learn
    from .agents.codex import _checked_total, _codex_seen
    run_dir = p.runs / run_id
    diskroom.drop(run_dir)                 # #1876: what the dead one kept free for this very record
    taken_over = False
    # --abandon serializes the claim with live writes. Once final.lock exists the
    # owner skips them, so reading transcripts and writing the ledger need no guard.
    with claim_guard or nullcontext():
        claimed = ledger.claim_final(run_dir, by)
    if not claimed:
        # #1132: claimed by a closer that died before it wrote the final record (the run's own ccx, a sweep, `ccx stop`):
        # the first caller to see it gone takes the claim over; a live closer keeps it, as before
        held, rec = ledger.final_holder(run_dir), ledger.load_run(p, run_id)
        if not held or rec.get("state") != "running" or not _holder_gone(run_dir, *held, time.time(), rec):
            return None                # a live closer, or one that wrote the final record (its row is _row_owed's)
        if not ledger.take_over_final(run_dir, held[0], by):
            return None                # another taker won, or TAKEOVER_MAX takeovers failed already (closing_stuck)
        taken_over = True
    rec = ledger.load_run(p, run_id)
    if taken_over and rec.get("state") != "running":
        return None                    # closed between the look above and the takeover
    cur = rec.get("current") or {}
    # #1140: an `attempts` of another shape is read as no attempts (an item that is not an object as no attempt), so
    # closing does not stop half way, after final.lock was claimed. `current.n` is the list's length when the attempt
    # began, items that are not objects included: compared with the list's own length (another shape: 0)
    atts = ledger.attempts_of(rec)
    raw = rec.get("attempts")
    if isinstance(cur, dict) and cur and (len(raw) if isinstance(raw, list) else 0) <= int(cur.get("n", 0)):
        # #1482: a provider can use another agent's CLI, and the run's target or last agent may have changed.
        # Keep the vendor separately. Explicit nulls below also clear stale executor fields on the run.
        agent, model = recorded_name(cur.get("agent")), recorded_name(cur.get("model"))
        # Extract identity before copying launch metadata. The original record stays intact.
        cur = cur.copy()
        vendor = recorded_name(cur.pop("vendor", None))
        cli = recorded_name(cur.get("cli")) or agent
        sid = recorded_name(rec.get("session_id"))
        since = cur.get("t0")
        if not ledger.is_finite_num(since) or since <= 0:
            since = None
        u, total, lines, short = {}, None, [], []
        if cli and sid and since is not None:  # a zero start would count the whole resumed session
            cwd = Path(rec["cwd"]) if rec.get("cwd") else None
            # The launcher saves a baseline only for CLIs with cumulative token readings.
            prior = _codex_seen({**rec, "attempts": atts}).get(sid)
            before = cur.get("before")
            if prior is not None:
                before = _checked_total(before, prior) or prior
            elif before is None and any(a.get("session_id") == sid for a in atts):
                before = {}  # a prior attempt exists but its baseline is unreadable
            u, total, lines = _partial(cli, sid, "", cwd, since, before, short=short)
        req_usages = None
        if cli == "claude" and u:
            try:           # a request over the model's long-prompt threshold is priced higher (#759, #794)
                from . import reqstats
                req_usages = reqstats.claude_request_usages(lines)
            except Exception:  # noqa: BLE001 — only refines the estimate; without it the flat price stays
                req_usages = None
        ae = learn.price_usd(p, agent, model, u, ts=since, requests=req_usages) if u and agent and model else None
        unread: list = []
        if u:                                   # its own sub-agents' too, once: `codex_children` has what earlier attempts counted
            from . import livecap
            kids = rec.get("codex_children")
            kids = {k: t for k, v in kids.items() if (t := _checked_total(v))} if isinstance(kids, dict) else {}
            u, extra_usd = livecap.with_children(cli, u, sid, cwd, since, None, kids, livecap.pricer(
                p, agent, model, since) if ae is not None else lambda part: None, unread)
            ae = None if ae is None else ae + extra_usd
            rec["codex_children"] = kids
        if not isinstance(rec.get("attempts"), list):
            rec["attempts"] = []        # #1140: a value of another shape (no attempt in it) gives way to this attempt
        rec["attempts"].append({
            "agent": agent, "tier": cur.get("tier"), "rung": cur.get("rung"), "model": model,
            **({"vendor": vendor} if vendor else {}),
            "effort": recorded_name(cur.get("effort")), "ok": False, "kind": attempt_kind or kind,
            # Keep a numeric seconds field for older readers, without claiming we measured zero.
            "seconds": round(max(0.0, time.time() - since), 1) if since is not None else 0.0, "usage": u,
            **({"seconds_unknown": True} if since is None else {}),
            "cost_usd": None, "ae_usd": round(ae, 6) if ae is not None else None, "error": why,
            "auth_problem": False, "retry_after": None, "session_id": sid, "recovered": True, **_its_end(cli, run_dir, cur.get("n", 0)),
            **({"usage_partial": True} if short else {}),
            **({"usage_partial": True, "subagents_unread": {"n": len(unread), "note": livecap.blind_note(len(unread))}}
               if unread else {}),
            **{k: cur[k] for k in ("vendor", "credential_guard", "env_rule", "env_withheld", "env_scrub", "env_note", "pictures", "pictures_not_shown")
               if k in cur},
            **({"codex_total": total} if total else {})})
    if rec.get("ccx_pid"):                 # its agent had started (runs without a part of the day's money: nothing)
        at_work = rec.get("host") == socket.gethostname() and _at_work(rec)
        day_settle(rec, time.time() if at_work else seen_last(run_dir), at_work)
    else:
        rec.pop("day_part", None)
    last = (ledger.attempts_of(rec) or [{}])[-1]
    # Older recovered attempts may omit the keys entirely. Clear stale run fields without rewriting history.
    identity = ledger.interrupted_identity(rec, last)
    for key in ("agent", "model", "effort"):
        if identity is not None:
            rec[key] = identity[key]
        elif key in last:
            rec[key] = last[key]
    rec.update(state=state, kind=kind, ok=False, error=why)
    ledger.write_record(run_dir, rec)
    from .piececost import count_apart
    count_apart(rec)
    if taken_over or (run_dir / "final.lock.1").exists():
        # A holder taken for gone must not make it two rows (nor one whose final.lock was deleted by hand
        # while its takeovers stayed).
        ledger.append_once(p, rec)
    else:
        ledger.append(p, rec)
    return rec


class Left(tuple):
    """What left_running answers: (pid, sure), as before (it unpacks and compares as that pair), and, when the sub-agent
    itself ended but processes it started still run (#1236), `others`: (number, program name, start as UTC text) of
    each, for the messages to name."""
    others: tuple = ()

    def __new__(cls, pid: int, sure: bool, others=()):
        self = super().__new__(cls, (pid, sure))
        self.others = tuple(others)
        return self


def left_running(rec: dict, run_dir: Path) -> Left | None:
    """#1213: the sub-agent process a run left behind when its own ccx process ended (killed, crashed, closed window),
    while that number still runs on this machine, or (#1236) processes it started still run after it ended itself (Linux
    and macOS: in the process group its number names; Windows: found through the parent each names, never sure):
    (pid, sure), else None. Asked of a record that is `running` with its
    ccx gone, or that someone other than the run's own ccx closed (the sweep, `ccx stop`): a run that closed itself
    waited for its sub-agent. Only the recorded process counts, never one found by name.
    sure: the record kept its start (`pid_start`) and the process holding the number now has that start (#1045): it is
    the sub-agent, and `ccx stop` may end it. Not sure (a record without it, or one that cannot be read): the number only
    still looks like the sub-agent (Windows: the same program; POSIX: the leader of its own process group, as
    start_new_session made it), so a resume is refused and the person is asked to look, but nothing is ended. Never
    guessed: process 1, this process, its parent, or a record older than SWEEP_DAYS."""
    from .runners import left_others, proc_start, unreaped
    pid = rec.get("pid")
    if type(pid) is not int or not 0 < pid < 2 ** 31 or rec.get("host") != socket.gethostname():
        return None
    if rec.get("ccx_pid") == os.getpid():
        return None                     # this process's own run: it ends its sub-agents itself
    if rec.get("state") == "running":
        if ccx_alive(rec):
            return None                 # its ccx is there and looks after it (delegate._busy's case)
    else:
        held = ledger.final_holder(run_dir)
        if not held or held[1].get("by") in (None, "run"):
            return None
    # #1236: the sub-agent itself ended (or, on Linux, ended and nobody reaped it), but processes it started may still
    # run in its process group: they count as it. Its number cannot be reused while that group has members, and an
    # unreaped one still shows its start, so the same two kinds apply; a reaped one has no start left: a guess
    ended = not pid_alive(pid) or unreaped(pid)
    others = left_others(pid, rec.get("pid_start")) if ended else []
    if ended and not others:
        return None
    # Windows (#1236): the number of an ended sub-agent holds no start to read (or another process's, which says the
    # sub-agent ended), so what the sub-agent began is looked for with the recorded start (runners.win_left, not sure)
    sure = None if ended and os.name == "nt" else _start_matches(rec.get("pid_start"), proc_start(pid))
    if os.name == "nt" and sure is False:
        ended, others = True, left_others(pid, rec.get("pid_start"))
    elif sure is not None:
        return Left(pid, True, others) if sure else None
    ts = rec.get("ts")
    if (pid in (1, os.getpid(), os.getppid())
            or not isinstance(ts, (int, float)) or time.time() - ts > SWEEP_DAYS * 86400):
        return None
    if ended:
        # what is left: processes in the group its number names (Linux, macOS), or that began under it (Windows): named
        return Left(pid, False, others) if others else None
    if os.name == "nt":
        return Left(pid, False) if rec.get("child") and _same_image(pid, rec.get("child")) else None
    try:
        return Left(pid, False) if os.getpgid(pid) == pid else None
    except OSError:
        return None


LEFT_RUNNING = ("its sub-agent (process {pid}) was still running when this was noticed: end it with `ccx stop {run_id}` "
                "(only that process and the ones it started), or let it finish, then continue with `ccx resume {run_id}`")
MAY_BE_LEFT = ("process {pid} was still running when this was noticed and may be its sub-agent (ccx cannot check its start "
               "here, so it ends nothing): look at it (`tasklist /FI \"PID eq {pid}\"` on Windows, `ps -s {pid} -o "
               "pid,lstart,command` on Linux (it and what it started), `ps -p {pid} -o pid,lstart,command` "
               "elsewhere). If it is the sub-agent, end it yourself (`taskkill /PID {pid} /T /F` on Windows, `kill -- "
               "-{pid}` elsewhere: it and what it started) or let it finish; if it is not, continue with "
               "`ccx resume {run_id}{skip} --not-agent {pid}`")


ORPHANS_LEFT = ("its sub-agent (process {pid}) has ended, but {count} process(es) it started still run: {listing}. ccx "
                "cannot be sure they are from this run (a process number can be reused, and ccx finds them only through "
                "what started them), so it ends nothing: look at them (`tasklist /FI \"PID eq <number>\"` on Windows, `ps "
                "-p <number> -o pid,lstart,command` elsewhere). If they are working in that folder, end them yourself "
                "(`taskkill {pids} /T /F` on Windows, `kill -- -{pid}` elsewhere: them and what they started) or let them "
                "finish; if they are not from this run, continue with `ccx resume {run_id}{skip} --not-agent {pid}`")
SHOWN_LEFT = 10                     # processes named in a message; the rest are counted


def may_be_left(left, run_id: str, skip: str = "") -> str:
    """The sentence for a number that may be the sub-agent but ccx is not sure of (nothing is ended): when the sub-agent
    itself has ended and `left.others` names what it started that still runs (#1236), those; else the number itself."""
    others = tuple(getattr(left, "others", ()) or ())
    if not others:
        return MAY_BE_LEFT.format(pid=left[0], run_id=run_id, skip=skip)
    shown = ", ".join(f"process {p}" + (f" ({name}{', started ' + at if at else ''})" if name or at else "")
                      for p, name, at in others[:SHOWN_LEFT])
    more = (f" (+{len(others) - SHOWN_LEFT} more: `ccx stop` lists all of them in `left_running.others`)"
            if len(others) > SHOWN_LEFT else "")
    return ORPHANS_LEFT.format(pid=left[0], run_id=run_id, skip=skip, count=len(others), listing=shown + more,
                               pids=" ".join(f"/PID {p}" for p, _, _ in others[:SHOWN_LEFT]))


UNJUDGED = ("process {pid} still runs and may be its sub-agent, but this record is from an older version or older than "
            "14 days, so ccx does not judge it and ends nothing: look at it (`tasklist /FI \"PID eq {pid}\"` on "
            "Windows, `ps -p {pid} -o pid,lstart,command` elsewhere) and end it yourself if it is (`taskkill /PID "
            "{pid} /T /F` on Windows, `kill -- -{pid}` elsewhere)")


def unjudged_left(rec: dict) -> int | None:
    """#1233 review: the recorded sub-agent number of a record that left_running does not judge (no `host`: written by
    an older version; or older than SWEEP_DAYS) while it still runs here and is not proven another process: only named
    (UNJUDGED), never ended. None for another machine's record, process 1, this process or its parent."""
    from .runners import proc_start, unreaped
    pid, ts, host = rec.get("pid"), rec.get("ts"), rec.get("host")
    if type(pid) is not int or not 0 < pid < 2 ** 31 or pid in (1, os.getpid(), os.getppid()):
        return None
    old = not isinstance(ts, (int, float)) or time.time() - ts > SWEEP_DAYS * 86400
    if host not in (None, socket.gethostname()) or (host and not old):
        return None                     # another machine's, or one left_running judges
    if not pid_alive(pid) or unreaped(pid) or _start_matches(rec.get("pid_start"), proc_start(pid)) is False:
        return None
    return pid


def left_note(left: tuple[int, bool], run_id: str) -> str:
    return LEFT_RUNNING.format(pid=left[0], run_id=run_id) if left[1] else may_be_left(left, run_id)


def _at_work(rec: dict) -> bool:
    """Does the run's agent still run?"""
    from .runners import unreaped
    pid = rec.get("pid")
    return type(pid) is int and pid_alive(pid) and not unreaped(pid) and same_process(pid, rec.get("pid_start"))


def being_closed(run_dir: Path) -> bool:
    """Is a live process writing the end of a run whose own ccx is gone?"""
    held = ledger.final_holder(run_dir)
    return bool(held) and not _holder_gone(run_dir, *held, time.time())


def seen_last(run_dir: Path) -> float:
    """When a run last showed a sign of life; now, for one without any."""
    return max((f.stat().st_mtime for f in (run_dir / "beat", run_dir / "run.json") if f.exists()), default=time.time())


def gone(rec: dict, run_dir: Path, now: float) -> bool:
    if rec.get("ccx_pid") and rec.get("host") == socket.gethostname():
        return not ccx_alive(rec)
    beats = [f.stat().st_mtime for f in (run_dir / "beat", run_dir / "run.json") if f.exists()]
    return bool(beats) and now - max(beats) > STALE_SEC


def _holder_gone(run_dir: Path, held: Path, lock: dict, now: float, rec: dict | None = None) -> bool:
    """#1132: is the process that claimed closing this run (final.lock, or a takeover's) gone? On this machine its number
    and start say so (#1045: a number taken over later is not it). An older claim with no host, written by the run's own
    ccx (needs `rec`): that process's record says. Anything else (another machine): untouched for STALE_SEC, the
    sweep's rule for a run that cannot be asked; for a claim of the run's own ccx (`by` run), which beats until its
    row is written, the claim or the heartbeat, whichever is newer. A sweep's or `ccx stop`'s claim is judged by its
    own age only (the run's heartbeat is not theirs)."""
    pid, start = lock.get("pid"), lock.get("start")
    # a number no process can have (a hand-edited or damaged claim) is not asked about: it would raise, or answer for
    # something else; such a claim is judged by its age, as one from another machine
    if type(pid) is int and 0 < pid < 2 ** 31:
        if lock.get("host") == socket.gethostname():
            return not pid_alive(pid) or not same_process(pid, start if isinstance(start, str) else None)
        if rec and not lock.get("host") and pid == rec.get("ccx_pid") and rec.get("host") == socket.gethostname():
            return not ccx_alive(rec)
    try:
        seen = [f.stat().st_mtime for f in (held, *([run_dir / "beat"] if lock.get("by") == "run" else []))
                if f.exists()]
    except OSError:
        return False
    return bool(seen) and now - max(seen) > STALE_SEC


def _row_owed(run_dir: Path, now: float) -> bool:
    """#1132: asked of a final record with no ledger row: did its closer claim final.lock (every closer writes the row
    right after the record) and is it gone? A final record nobody claimed (one that never gets a row) is not owed one."""
    held = ledger.final_holder(run_dir)
    # only a claim made by this version (it has `host`) and no `final.row`: a closer that wrote its row marks it, so
    # a row someone took out of the ledger, a replaced ledger or a damaged line does not make the sweep write one
    return (bool(held) and "host" in held[1] and not (run_dir / "final.row").exists()
            and _holder_gone(run_dir, *held, now))


def closing_stuck(p: Paths, run_id: str) -> bool:
    """#1132: a `running` record whose closing was taken over ledger.TAKEOVER_MAX times and failed each time (its
    run.json makes closing fail, e.g. a field of the wrong shape): nothing retries it any more; it needs a person."""
    run_dir = p.runs / run_id
    try:
        rec = ledger.load_run(p, run_id)
        held = ledger.final_holder(run_dir)
        # the last taker may be this very process (`ccx show`'s sweep or `ccx stop` just failed to close it): alive, but
        # it has finished trying
        return (rec.get("state") == "running" and ledger.takeovers_used_up(run_dir) and bool(held)
                and (held_by_me(run_dir) or _holder_gone(run_dir, *held, time.time(), rec)))
    except Exception:  # noqa: BLE001 — a hint only
        return False


def held_by_me(run_dir: Path) -> bool:
    """#1132: the newest claim on closing this run is this process's own."""
    held = ledger.final_holder(run_dir)
    return bool(held) and held[1].get("pid") == os.getpid() and held[1].get("host") == socket.gethostname()


BROKE_OFF = "its ccx process ended before the run finished (closed window, crash or kill); "
STUCK_NOTE = ("closing this run failed at least {n} times after its ccx process ended (its run.json may have a field of "
              "an unexpected shape); ccx no longer retries it, and the record stays `running`. To let ccx try once more: "
              "fix that field in {dir}/run.json, delete {dir}/final.lock.{n}, then run `ccx show` or `ccx stats`")


def row_missing(p: Paths, run_id: str) -> bool:
    """#1132: a closed run that is owed its ledger row (see _row_owed) and still has none after the sweep tried: writing
    it failed (its run.json makes the row fail, e.g. a field of the wrong shape), the ledger lock was busy, or the run
    is older than SWEEP_DAYS."""
    run_dir = p.runs / run_id
    try:
        rec = ledger.load_run(p, run_id)
        return (rec.get("state") != "running" and _row_owed(run_dir, time.time())
                and not any(r.get("run_id") == run_id and not r.get("type") for r in ledger.rows(p)))
    except Exception:  # noqa: BLE001 — a hint only
        return False


TRY_AGAIN = ("closing this run failed just now ({why}); the record stays `running`, and the next sweep or `ccx stop` "
             "tries again (at most {n} takeovers in all)")
ROW_LATER = ("this run is stopped, but its ledger row could not be written just now ({why}); the next sweep (`ccx stats`, "
             "`show`, `resume`, `q`) writes it, for runs of the last {days} days")
ROW_NOTE = ("this run ended but its ledger row could not be written (its run.json may have a field of an unexpected "
            "shape), so `ccx stats` and the spending caps do not count it; fix {dir}/run.json and run `ccx stats` again "
            "(only runs of the last {days} days are filled in)")


def sweep(p: Paths, now: float | None = None) -> list[str]:
    """Close every `running` record whose ccx process is gone (dead pid on this machine, or no heartbeat for
    STALE_SEC) as interrupted, and (#1132) write the row of a closed run whose closer died before writing it. Cheap:
    only run folders with no ledger row are opened. Returns their ids."""
    now = now or time.time()
    if not p.runs.exists():
        return []
    done = {r.get("run_id") for r in ledger.rows(p) if not r.get("type")}
    cutoff = time.strftime("%Y%m%d", time.localtime(now - SWEEP_DAYS * 86400))
    out, ledger_busy = [], False
    for d in p.runs.iterdir():
        if d.name in done or d.name[:8] < cutoff:
            continue
        if not (d / "run.json").exists():
            diskroom.drop_old(d, now)      # #1876: its ccx was killed before the record was there
            continue
        try:
            rec = ledger.read_record(d / "run.json")
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(rec, dict):
            continue
        try:
            if rec.get("state") != "running":
                # #1132: closed, but its closer died before the ledger row: write that row, once
                if not ledger_busy and _row_owed(d, now):
                    wrote = _guarded(_owed_row, p, rec)
                    ledger_busy = wrote is None        # waited for it once: the other owed rows wait for the next sweep
                    if wrote:
                        out.append(d.name)
                continue
            if not gone(rec, d, now):
                continue
        except (OSError, ValueError, KeyError):
            continue
        left = _guarded(left_running, rec, d)       # #1213: say so when the sub-agent outlived its ccx
        if _guarded(close_dead, p, d.name, "interrupted", "interrupted",
                    (f"the disk was full when it ended ({diskroom.FULL}): what the sub-agent answered could not be written "
                     "down, its files are where it left them; " if diskroom.marked(d) else
                     BROKE_OFF)
                    + (left_note(left, d.name) if left else f"continue with `ccx resume {d.name}`"),
                    "sweep", attempt_kind="killed"):
            out.append(d.name)
    return out


def _owed_row(p: Paths, rec: dict) -> bool:
    from .piececost import count_apart
    count_apart(rec)
    return ledger.append_once(p, rec)


def _guarded(fn, *args, **kw):
    """#1132: the sweep's two writing steps (closing a dead run, writing an owed row). A record whose run.json makes
    them fail every time (a field of the wrong shape) is skipped, never the command the sweep runs inside (`ccx stats`,
    `show`, `resume`, `q`); ledger.TAKEOVER_MAX bounds how often closing is tried, and `ccx show` says what is left
    (`closing_failed`, `ledger_row_missing`). Ctrl+C is not caught."""
    try:
        return fn(*args, **kw)
    except Exception:  # noqa: BLE001 — skip this record only; see the docstring
        return False


def _changed_lately(f: Path) -> bool:
    """Did `f` change within STALE_SEC? When its date cannot be asked, its folder's stands for it: that one is
    kept in the folder above, and changes whenever ccx replaces the record. Neither: nothing says that a run is at
    work. A date further ahead than that says nothing either (the clock was put back)."""
    for x in (f, f.parent):
        try:
            return abs(time.time() - x.stat().st_mtime) <= STALE_SEC
        except FileNotFoundError:
            return False
        except OSError:
            continue
    return False


def _look_for_undo(run_dir: Path, patience: ledger.Patience) -> tuple[dict | None, bool]:
    """(the run's record or None, whether it could not be read and the run may be at work). #1566: "cannot be read" is
    not "not running", but one record that stays unreadable must not block every undo for good either. So it blocks only
    while there is a sign that its run is at work, by the rule that takes a silent run for gone (STALE_SEC):
    a heartbeat younger than that. ccx beats from the moment the record exists until its row is written. A record that
    could not be opened also counts by its own age: it may be being replaced now, by a ccx that writes no heartbeat. A
    damaged one does not: ccx replaces the file whole, so its date says when it was damaged, not that a run works."""
    f = run_dir / "run.json"
    rec, why = ledger.look_record(f, ledger.SHOW_WAIT, patience)
    if why in (None, ledger.MISSING):
        return rec, False
    if _changed_lately(run_dir / "beat") or why == ledger.REFUSED and _changed_lately(f):
        rec, why = ledger.look_record(f, patience=patience)      # worth the long wait: a run may be writing it
        return rec, why not in (None, ledger.MISSING)
    return None, False


def may_be_at_work(rec: dict, run_dir: Path) -> bool:
    """Is a run still at it, for whoever wants to put its files away: its ccx is there, or the sub-agent it left behind
    is, also when a sweep or `ccx stop` has closed the record since; another machine's, which cannot be asked, when it
    gave a sign of life lately."""
    if rec.get("state") not in ("running", "interrupted", "stopped", "abandoned"):
        return False                                    # it closed itself, having waited for its sub-agent
    its_ccx = rec["state"] in ("running", "abandoned")  # `ccx stop --abandon` closes the record while it may still work
    if rec.get("host") not in (None, socket.gethostname()):
        return its_ccx and _changed_lately(run_dir / "beat")
    return its_ccx and ccx_alive(rec) or left_running(rec, run_dir) is not None
