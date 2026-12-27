"""When a dispatched agent's program ends without a result (killed, crashed, gave up, or ended by ccx as it gave no output): may another vendor's agent go on,
and if not, why. `delegate.run` does the switch; `ccx/takeover.py` is something else, the session-start notice about
another tool's own stopped conversation."""
from __future__ import annotations

import os
import socket
import sys
import time
from pathlib import Path

from .cliparts import left_of, left_rows
from .metering import attempts_of
from .plan import NOT_KNOWN, who
from .printed import SINGLE_MARKS, one_line, word
from .unattended import keep_limits

PROMPT = "prompt-takeover.md"
WAIT_S = 5.0            # what a dead agent started gets this long to end by itself


def wrong(cfg: dict) -> str | None:
    """What is wrong with a defaults.crash_fallback written by hand (`ccx config set` refuses these); None when nothing."""
    from .agents import NAMES
    value = (cfg.get("defaults") or {}).get("crash_fallback", False)
    if isinstance(value, bool):
        return None
    if not isinstance(value, list):
        return f"{value!r} counts as false: write true, false or a list such as [\"claude\", \"antigravity\"]"
    bad = [x for x in value if x not in NAMES]
    return f"no agent of this name: {', '.join(map(str, bad))} (known: {', '.join(NAMES)})" if bad else None


def enabled(cfg: dict, agent: str | None = None) -> bool:
    """Is it on at all; with `agent`: may a job move on from that one?"""
    names = who(cfg)
    return names is None or (agent in names if agent else bool(names))


def stopped_midway(oc) -> bool:
    """Its program started and ended with an error exit and no result, whatever reason it gave (killed from outside, or
    its service or network failed: another vendor may still get through). A quota or capacity stop, a time-out, a login
    problem, a machine fault (env) and an agent that answered "failed" have kinds or results of their own, and a program
    that ended normally with an answer ccx could not read has likely done its work: none of these is this."""
    return (bool(oc) and not oc.ok and oc.kind == "error" and not oc.result and not oc.auth_problem
            and oc.exit_code not in (None, 0))


def fell_silent(oc) -> bool:
    """ccx ended it because nothing came from it for `run.stall_minutes`, and it had given no result. One that was still busy
    when its time was up (`defaults.timeout_sec`) is not this: the job may just be too long, for the next one too."""
    return bool(oc) and oc.stalled and oc.kind == "timeout" and not oc.result


def not_over(oc, ended: tuple, cfg: dict) -> str | None:
    """Of one that ccx ended itself: why it is not certain that nothing of it is at work any more, so that nobody may edit
    beside it. None when ccx could look at everything and found nothing."""
    left, whole = _left_by(*ended, stopped=oc)
    if left:
        return why_beside(said_left(left))
    if doubt := oc.tree_job or ("" if whole else "ccx could not look at all programs it may have left running"):
        return f"it is not certain that all of it has ended ({doubt})"
    deep = int(os.environ.get("CCX_DEPTH", "0") or 0) + 1 < int((cfg.get("defaults") or {}).get("max_depth", 1))
    # a run of its own, and what that left, are none of the programs above
    return "it may have delegated part of the job (defaults.max_depth), and ccx cannot tell whether that is over" if deep else None


def why_beside(left: list[str]) -> str:
    return f"{', '.join(left)} still runs and may edit the files"


def way_on(cfg: dict, agent: str, oc, ephemeral: bool = False) -> str | None:
    """Who is asked to go on after `agent` ended without a result: "crash" = whom defaults.crash_fallback names (it stopped
    midway or fell silent), "quota" or "" = as after a quota stop (its CLI said that the login was refused). None: nobody."""
    if stopped_midway(oc) or fell_silent(oc):
        return "crash" if enabled(cfg, agent) and not ephemeral else None
    return ("quota" if enabled(cfg) else "") if oc and refused_login(oc) else None


def refused_login(oc) -> bool:
    """Is it logged out for sure? `kind` "auth" alone may be a word such as `login` in what it printed."""
    return oc.login_refused and oc.kind == "auth"           # a time-out or a stop may have come over it


def how_to_log_in(agent: str) -> str:
    from .agents import NAMES, get
    from .config import MODULES, module_names
    if agent not in NAMES and agent in module_names():
        return "turn that module on again (`ccx config set modules.on \"...\"`, the whole list): its file says how to log in"
    if agent not in NAMES:
        return f"its key was refused, check the one that [providers.{agent}] names"
    keys = () if agent in MODULES else get(agent).login_env           # a module's file says how
    return f"its key was refused, check {' or '.join(keys)}" if keys else f"log in once with {get(agent).login_hint()}"


def logins(record: dict) -> list[str]:
    """What the person has to do for each agent that had this job and looked logged out when it stopped."""
    return [f"{ag} looks logged out: {how_to_log_in(ag)}" for ag in dict.fromkeys(x["agent"] for x in hands(record) if x["end"] == "login")]


def left_by(pid: int | None, pid_start: str | None, record: dict | None = None,
            wait: float | None = None) -> list[tuple[int, str, str]]:
    """Programs the agent that ended last (its recorded pid and start) started that still run after a short wait, (number,
    name, start) each; not on Windows also what the run's earlier tries left, and those in a session of their own. Not
    those already named for one before it (`note_left`): the job went on beside them. What a stop named for the last one
    itself is looked for again. Only named, never ended (on Windows the link to the agent is evidence, not proof)."""
    return _left_by(pid, pid_start, record, wait)[0]


def _left_by(pid: int | None, pid_start: str | None, record: dict | None = None, wait: float | None = None,
             stopped=None) -> tuple[list[tuple[int, str, str]], bool]:
    """`left_by`, and whether ccx could look at everything. A look that did not come to its end is made again: it says of nobody that
    they have ended. `stopped`: of one that ccx ended, also the ccx commands it ran and all that ran under it then."""
    from .runners import left_others, still_at_work
    end, record, seen = time.monotonic() + (WAIT_S if wait is None else wait), record or {}, {}
    tries = attempts_of(record)
    known, own = {(n, at) for n, _, at in left_of(tries[:-1])}, left_of(tries[-1:])
    while True:
        found, whole = still_at_work(record.get("run_id"), stopped.was_under if stopped else None, told=own, every=bool(stopped))
        left = {x[0]: x for x in (*left_others(pid, pid_start), *found) if (x[0], x[2]) not in known}
        seen = left if whole else {**seen, **left}
        if not seen and whole or time.monotonic() >= end:
            return list(seen.values()), whole
        time.sleep(0.25)


def still_running(*ended, wait: float | None = None) -> list[str]:
    """The same in words, for an agent that stopped midway: while there are any, nobody else may edit its files."""
    return said_left(left_by(*ended, wait=wait))


def said_left(left) -> list[str]:
    return [f"{name or 'process'} ({number})" for number, name, _ in left[:3]]


def still_left(record: dict) -> list[tuple[int, str, str]]:
    """What was named for one of its agents (`note_left`, a stop) and whose number is still in use."""
    from .runners import pid_alive
    return [x for x in left_of(attempts_of(record)) if pid_alive(x[0])]


def note_left(record: dict, ended: tuple) -> None:
    """Another agent is to go on after a limit: what the one before left running goes on its attempt, for the relay packet,
    the receipt and (not on Windows) the clean-up. It keeps nobody from going on: a server that was meant to stay would hold up the job."""
    if left := left_by(*ended):
        record["attempts"][-1]["left_running"] = left_rows(left)


def itself_at_work(record: dict, ended: tuple, cli: str, wait: float | None = None) -> str | None:
    """Why no other agent may start: it is not certain that the one before (its CLI was `cli`) is over. What it left running
    (`note_left`) keeps nobody from going on, the agent itself does. ccx has waited for the program it started; that one may be
    a small one that started the real one (Codex from npm), which is known by its name. It is noted in the record's
    `agent_running`, for whoever goes on with the job later (`itself_since`)."""
    from .agents import NAMES, find_bin
    from .runners import pid_alive, proc_start, same_process, unreaped, win_unread
    pid, start = ended[:2]
    names = {Path(str(x)).stem.lower() for x in (cli, record.get("child"), find_bin(cli) if cli in NAMES else None) if x}
    names -= {"python", "python3", "node", "cmd", "py", Path(sys.executable).stem.lower()}        # they run anything
    late = time.monotonic() + (WAIT_S if wait is None else wait)
    record.pop("agent_running", None)
    while True:
        if pid and pid_alive(pid) and not unreaped(pid) and start and same_process(pid, start):
            still, whole = [(pid, cli, "")], True
        else:
            left, whole = _left_by(*ended, wait=0)
            whole = whole and not (pid and win_unread(pid, start))
            still = [x for x in left if Path(x[1] or "").stem.lower() in names]
        if not still and whole:
            return None
        if time.monotonic() >= late:
            break
        time.sleep(0.25)
    if not still:
        return f"it is not certain that {cli} itself is over: ccx could not look at all programs. Look for one, then go on"
    record["agent_running"] = [x for row in left_rows(still) if (x := {**row, "start": proc_start(row["pid"])})["start"] or pid_alive(row["pid"])]
    return f"{cli} itself still runs and may edit the files: {', '.join(said_left(still))}. End it, then go on"


def itself_since(rec: dict, not_agent=(), doubts: bool = True) -> str | None:
    """Of a run that is over: why nobody may go on with its job yet. Its agent still ran when it ended (`agent_running`) and
    runs now. `not_agent`: the numbers that the person looked at and said are not it. `doubts` False: one whose start cannot
    be compared (nothing recorded, another container) does not count."""
    from .runners import _start_matches, pid_alive, proc_start, unreaped
    rows = rec.get("agent_running")
    if not isinstance(rows, list) or rec.get("host") not in (None, socket.gethostname()):
        return None
    rows = [r for r in rows if isinstance(r, dict) and type(r.get("pid")) is int and 0 < r["pid"] < 2 ** 31]
    began = {r["pid"]: r.get("start") for r in rows}
    still = [x for x in left_of([{"left_running": rows}]) if x[0] not in (not_agent or ()) and pid_alive(x[0]) and not unreaped(x[0])
             and _start_matches(began[x[0]], proc_start(x[0])) in ((True, None) if doubts else (True,))]
    return (f"run {rec.get('run_id')} is over, but its agent itself still runs and may edit the files: {', '.join(said_left(still))}. "
            f"End it or wait until it ends, then go on (`ccx resume` and `--carry-on`: if you looked and it is not that agent, add "
            f"--not-agent {still[0][0]})") if still else None


def _arg(s: str) -> str | None:
    """`s` as one word that bash and PowerShell read alike and the receipt's JSON shows as it is; None when there is no such
    way, or when it holds a secret."""
    from .transcript import COMMAND_SECRETS, redact
    if not s or s != one_line(s, len(s)) or redact(s, *COMMAND_SECRETS) != s or any(c in s for c in "&|<>^%"):   # as `carry_on._quoted`
        return None
    if (bare := word(s) or '"')[0] != '"':
        return bare if "\\" not in bare else None
    return None if any(c in "'\"\\" + SINGLE_MARKS or 0x201C <= ord(c) <= 0x201E for c in s) else f"'{s}'"


def everyone(cfg: dict) -> dict:
    """The settings with every agent among those that may go on: for a person who is told who could, not for ccx to do."""
    return {**cfg, "defaults": {**(cfg.get("defaults") or {}), "crash_fallback": True}}


def _given(req) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """What was asked for with this job: options that go into the next command, those that have to be given again, and those
    `--carry-on` does not take."""
    keep = {"--check": req.check, "--max-usd": req.max_usd, "--max-tokens": req.max_tokens, "--reviewer": req.reviewer,
            "--review": req.review if req.review in ("on", "off") else None, "--label": req.label or None}
    route = req.route or {}
    left = {"--user-words-file": req.user_words_file, "--task": req.task}
    without = {"--role": route.get("role"), "--worktree": req.worktree}
    return ([(k, str(v)) for k, v in keep.items() if v is not None], [k for k, v in left.items() if v],
            [k for k, v in without.items() if v])


def by_hand(req, record: dict, oc, session: str | None, to, ended: tuple = (None, None)) -> dict:
    """The agent's program ended without a result and nobody went on: the whole command that lets `to()` do so, for the
    receipt, or `why` there is none."""
    from . import takeover
    out = {"agent": record["attempts"][-1]["agent"], "exit": oc.exit_code}

    def none(why: str) -> dict:
        return {**out, "why": why}
    if req.side_message:
        return none("a message answered in an open session stays in that session")
    if str(req.label).startswith("q:"):
        return none("`ccx q run` starts this piece again")
    if not req.fallback:
        return none(req.stays or "it was started to stay with this agent (--no-fallback, or a step of ccx that keeps its agent)")
    if not session:
        return none("it ended before its conversation had an id")
    if not any(name == out["agent"] and rd.state for name, rd in takeover.readers("", own=True)):
        return none(f"ccx cannot read {out['agent']}'s conversations")
    cwd = _arg(Path(record["cwd"]).as_posix()) if record.get("cwd") else None
    if not cwd:
        return none("its folder cannot be written into a command: `ccx run --carry-on` there")
    to = to()
    if not to:
        return none("no other agent can take it now")
    out["to"], (keep, left, without) = to, _given(req)
    more = {k: _arg(v) for k, v in keep if k != "--reviewer" or v.split(":", 1)[0] != to}
    out["command"] = " ".join([f"ccx run --carry-on {out['agent']}:{session} --old-stopped --cwd {cwd} --to {to} --mode {record['mode']}",
                               *(f"{k} {v}" for k, v in more.items() if v)])
    if req.reviewer and "--reviewer" not in more:
        left.append(f"--reviewer (another than {to})")
    if left := [*(k for k, v in more.items() if not v), *left]:
        out["left_out"] = ", ".join(left)
    if without:
        out["without"] = ", ".join(without)
    if still := list(dict.fromkeys([*left_by(*ended, wait=0), *still_left(record)])):          # what was just found first
        out["running"] = said_left(still)
    return out


def keep_prompt(run_dir, text: str) -> str | None:
    """Keep what the agent that goes on was sent, with secrets masked; the file's name, None when it could not be written."""
    from .transcript import redact_words
    name, n = PROMPT, 1
    while (run_dir / name).exists():             # one file for each that went on
        n += 1
        name = PROMPT.replace(".", f"-{n}.")
    try:
        (run_dir / name).write_text(redact_words(text), encoding="utf-8", errors="replace")
        return name
    except OSError:
        return None


def without_prompt(move: dict) -> dict:
    """For the fix round's record: that file is in the earlier run's folder."""
    return {k: without_prompt(v) if k == "before" and isinstance(v, dict) else v for k, v in move.items() if k != "prompt"}


LEFT = {"quota": "out of quota", "capacity": "its model at capacity", "error": "stopped midway", "login": "logged out",
        "stalled": "stuck without output"}


def how_left(x: dict) -> str:
    """One of `hands` that did not end the job, in words."""
    says = {"quota": " was out of quota", "capacity": "'s model was at capacity", "error": " stopped midway", "login": " was logged out",
            "stalled": " was stuck without output"}
    return f"{x['agent']}{says[x['end']]}"


def stopped_as(oc) -> dict:
    """What `record["takeover"]` keeps of how the one before stopped; nothing for one that stopped midway."""
    return {"logged_out": True} if refused_login(oc) else {"stalled": True} if fell_silent(oc) else {}


def how_noted(note: dict) -> str:
    """The same in words."""
    if note.get("itself"):
        return f"{note.get('from')} is not over"
    end = "login" if note.get("logged_out") else "stalled" if note.get("stalled") else "error"
    return how_left({"agent": note.get("from"), "end": end})


def hands(record: dict) -> list[dict]:
    """The agents that had this job in their hands, in order: {"agent", "end": the kind of its last attempt, "login" when its login was
    refused for sure, "stalled" when ccx ended it because nothing came from it}. `hands_before`: those of the run this one goes on from as the same turn (`take_along`)."""
    before = record.get("hands_before")
    before = [x for x in before if isinstance(x, dict) and x.get("agent")] if isinstance(before, list) else []
    out = [{**x, "end": x["end"] if isinstance(x.get("end"), str) else None} for x in before]
    for a in attempts_of(record):
        kind = a.get("kind") if isinstance(a.get("kind"), str) else None
        now = {"agent": a.get("agent"), "end": "login" if a.get("login_refused") else "stalled" if kind == "timeout" and a.get("stalled") else kind,
               "resets_at": a.get("retry_after")}
        if a.get("agent") and out and out[-1]["agent"] == a["agent"]:
            out[-1] = now
        elif a.get("agent"):
            out.append(now)
    return out


def tried(record: dict) -> tuple[str, ...]:
    """Who does not get this job again: everyone who had it. Each vendor has one turn, so a job ends."""
    return tuple(dict.fromkeys(x["agent"] for x in hands(record)))


def take_along(record: dict, prev: dict, fix_round: bool) -> None:
    """What a run knows of those that had the job in `prev`, the run it goes on from. A review's fix round, and a run that goes
    on by itself after a power cut (ccx/standby.py), are still the same turn: nobody gets the job a second time. After a limit
    that was waited for each may have one more turn. Kept in all three: how able the job's agent has to be (`held_to`) and whose
    limits it waits for (`nobody_left`). A resume that a person types begins anew."""
    why = (record.get("went_on") or {}).get("why")
    if fix_round or why == "restart":
        first = (prev.get("attempts") or [{}])[0]
        record["requested_agent"] = prev.get("requested_agent") or first.get("agent") or record["requested_agent"]
        record["requested_model"] = prev.get("requested_model") or first.get("model") or record["requested_model"]
        if prev.get("quota_fallback"):
            record["quota_fallback"] = without_prompt(prev["quota_fallback"])
        if (prev.get("takeover") or {}).get("to"):
            record["takeover"] = without_prompt(prev["takeover"])
        record["hands_before"] = hands(prev)
    if fix_round or why:
        waited = [*(prev.get("waited_for") or []), *(x["agent"] for x in hands(prev) if x["end"] == "quota")]
        record["waited_for"] = list(dict.fromkeys(waited))
        if prev.get("as_able_as"):
            record["as_able_as"] = prev["as_able_as"]


def held_to(record: dict, spec: dict, first: bool) -> dict:
    """`spec`, the rung that stopped, with the one the next may not be weaker than as its "floor" (plan._no_weaker): the one the job
    left its first agent with, or a stronger one it climbed to since. Kept in record["as_able_as"], so that a job that waits and
    goes on by itself, more than once perhaps, can go back to the model it began with and does not climb from vendor to vendor."""
    stands_in = spec.get("floor") or spec.get("instead_of") or spec.get("substituted_for")      # for another; it did not climb
    if not record.get("as_able_as") or not (first or stands_in):
        record["as_able_as"] = {k: spec.get(k) for k in ("agent", "model", "effort")}
    return {**spec, "floor": record["as_able_as"]}


def _with_the_one_at_work(record: dict) -> list[dict]:
    had, now = hands(record), (record.get("current") or {}).get("agent") if record.get("state") == "running" else None
    return [*had, {"agent": now, "end": None}] if had and now and now != had[-1]["agent"] else had


def last_move(record: dict) -> dict:
    """{"from", "to"} of the last change to another vendor's agent that did start, whatever stopped the one before; else {}."""
    had = _with_the_one_at_work(record)
    return {"from": had[-2]["agent"], "to": had[-1]["agent"]} if len(had) > 1 and had[-2]["end"] in LEFT else {}


def went_through(record: dict) -> list[str]:
    """["claude (out of quota)", "codex (out of quota)", "antigravity"] when more than two had the job, else []: with two the
    receipt's own keys say it (`quota_fallback`, `takeover`, `capacity_recovery`), except in the fix round after a model
    was at capacity: that entry stays with the earlier run."""
    had = _with_the_one_at_work(record)
    unsaid = len(had) == 2 and len(hands({"hands_before": record.get("hands_before")})) == 2 and had[0]["end"] in LEFT and not any(
        (record.get(k) or {}).get("to") for k in ("quota_fallback", "takeover"))
    return [x["agent"] + (f" ({LEFT[x['end']]})" if x["end"] in LEFT and n + 1 < len(had) else "") for n, x in enumerate(had)
            ] if len(had) > 2 or unsaid else []


def resets_at(p, agent: str, said) -> float | None:
    """When the quota of `agent` is there again: what its own stop `said`, else the end of the window that was the fullest.
    None when that was not half full: the one that is used up is not among what ccx has read."""
    from . import quota
    windows = quota.pressure(p)["pace"].get(agent) or {}
    used, at = max(((min(w.get("used") or 0, 1), w.get("resets_at") or 0) for w in windows.values()), default=(0, 0))
    return said or (at if used >= 0.5 else None) or None


def nobody_left(p, record: dict, why: str) -> dict:
    """record["quota_no_switch"]: the quota of the one at work is used up and nobody goes on. With several that had the job:
    how each of them ended, and the first of their quotas that is there again."""
    from .quota import reset_text
    had = [{**x, "resets_at": resets_at(p, x["agent"], x["resets_at"]) if x["end"] == "quota" else None} for x in hands(record)]
    last, out, now = had[-1]["agent"], {}, time.time()

    def when(at) -> str:
        return "" if not at else f" until {reset_text(at)}" if at > now else f", there again since {reset_text(at)}"
    if len(had) > 1:
        why = "; ".join([*(f"{x['agent']}: {LEFT.get(x['end'], 'could not do it')}"
                           + when(x["resets_at"]) for x in had), why])
    ats = [*(x["resets_at"] for x in had), *(resets_at(p, ag, None) for ag in record.get("waited_for") or [] if ag not in tried(record))]
    if first := min((at for at in ats if at and at > now), default=None):
        out["resets_at"] = first
    return {"from": last, "why": why, **out, "message": f"{last} 限额已停，没有改派（{why}）"
            + (f"；接过这件活的几家里，最早 {reset_text(first)} 重置" if first else "")}


def crowded(p, record: dict, why: str) -> dict:
    """The same for the entry in record["capacity_recovery"] when the model of the last one is at capacity."""
    left = nobody_left(p, record, why)
    return {k: left[k] for k in ("why", "resets_at") if k in left}


def crowd_not_left(record: dict, why: str) -> None:
    """A model was at capacity and another was to go on, and never started: the entry says so, not that it moved."""
    moves, had = record.get("capacity_recovery"), attempts_of(record)
    if moves and had and had[-1].get("kind") == "capacity" and moves[-1].get("to") and moves[-1].get("from") == had[-1].get("rung"):
        moves[-1].update(to=None, action="stop", why=f"{moves[-1]['to']} was not started: {why}"[:300])


def nobody_went_on(record: dict, note: dict) -> None:
    """`note`: {"from", ..., "not_switched"} of an agent that stopped midway, was logged out or was stuck. The one that had taken over may be the one."""
    if (record.get("takeover") or {}).get("to"):
        record["takeover"]["then"] = {**note, "to": None}
    else:
        record["takeover"] = {**note, "to": None}


def reviewers(prev: dict | None) -> tuple[str, ...]:
    """Agents that reviewed the earlier run: they take its fix round over only when nobody else can (`review_void`).
    NOT_KNOWN among them: the receipt does not say who it was, so it may be anybody (#1677)."""
    review = (prev or {}).get("review")
    review = review if isinstance(review, dict) else {}
    found = []
    for key in ("by", "first_by"):            # "<agent>:<model>:<effort>"; first_by: a second look replaced it
        rungs = review.get(key)
        if key == "first_by" and rungs is None:
            continue
        for rung in rungs.split(" + ") if isinstance(rungs, str) else [""]:       # several reviewed a part each
            name = rung.split(":", 1)[0].strip() or NOT_KNOWN
            if name not in found:
                found.append(name)
    return tuple(found)


def review_void(record: dict, req, cfg: dict) -> str | None:
    """Why the review that asked for this fix round counts for nothing: whoever wrote it went on to write the job itself.
    None: it was somebody else's. An answer that stood counts also when it changed no file (ccx/writers.py). The fix has a review of its own, by one that wrote nothing, or it counts as not reviewed."""
    from .agents import same_vendor
    for agent in dict.fromkeys(a["agent"] for a in attempts_of(record) if a.get("agent") and (a.get("ok") or a.get("contributed") is not False)):
        if same_vendor(agent, req.fix_writer or req.to, cfg):
            continue
        if any(same_vendor(agent, x, cfg) for x in req.reviewed_by if x != NOT_KNOWN):
            return f"{agent} went on with the job it had reviewed (nobody else could): that review does not count"
        if NOT_KNOWN in req.reviewed_by:
            return f"it is not known who reviewed this job before; it may have been {agent}, which went on with it: that review does not count"
    return None


def last_words(oc, before: list[str]) -> str:
    """What the agent that stopped said last; one refused at once said nothing, then it is what the one before it said."""
    raw, err = (oc.raw_text or "").strip(), (oc.error or "").strip()
    said = (oc.result or {}).get("summary") or ("" if raw and err.startswith(raw[:200]) else raw)     # not the refusal itself
    if said:
        before.append(said)
    return before[-1] if before else ""


def may_climb(agent: str, writer: str, reviewed: tuple[str, ...], cfg: dict) -> bool:
    """May the ladder of `writer`'s fix round go on on `agent` (DeepSeek's goes on on Claude, #1687)? Always on a tool
    of the writer's own vendor; else not when that vendor reviewed the job, or when it is not known who did."""
    from .agents import same_vendor
    return same_vendor(agent, writer, cfg) or not (
        NOT_KNOWN in reviewed or any(same_vendor(agent, x, cfg) for x in reviewed))


def stays(req, prev: dict | None, cfg: dict) -> str | None:
    """Why this job may not go to another vendor at all, whoever is free; None when it may."""
    if req.side_message:
        return "a message answered in an open session stays in that session"
    if not req.fallback:
        return req.stays or "it was started to stay with this agent (--no-fallback, or a step of ccx that keeps its agent)"
    if req.review_round and prev and not req.continued and not enabled(cfg):
        return "a review's fix round moves to another vendor only with defaults.crash_fallback on"
    return None


def provider(prev: dict, p=None, cfg: dict | None = None, model: str | None = None) -> str | None:
    """The provider to go on with after an earlier run: none any more when that went on with another vendor's agent,
    unless a model is named now that is the provider's, or in no list and not a subscription's by its name
    (deepseek-v4-pro), and is not the one at work since. Without `p` and `cfg` there is no such model."""
    from .tiermodels import whose
    name, used = prev.get("provider"), prev.get("attempts") or [{}]
    if name == prev.get("to"):
        return name
    pv = ((cfg or {}).get("providers") or {}).get(name)
    if not pv or not model or (used[-1].get("agent"), used[-1].get("model")) == (prev.get("to"), model):
        return None
    its = {*(pv.get("models") or []), *(pv.get("prices") or {}), *(a.get("model") for a in used if a.get("agent") == name)}
    return name if model in its or not whose(p, cfg, model) else None


def inherit(req, prev: dict) -> None:
    """A resume may go to another vendor only when the run it goes on from says that it might have (#917: `--no-fallback`
    is the word of whoever gave the task). A record from before that was written down does not say: it stays."""
    if req.fallback and prev.get("no_fallback") is not False:
        req.fallback = False
        req.stays = prev.get("stays") or (
                     "the run it goes on from was started to stay with this agent (--no-fallback, or a step of ccx that keeps "
                     "its agent)" if prev.get("no_fallback")
                     else "the run it goes on from is older than this rule and does not say whether another vendor may take over")
    keep_limits(req, prev)


def why_not(p, cfg: dict, agent: str, *, left: list[str] | None = None, listed: dict | None = None, no_task: bool = False,
            tried: tuple[str, ...] = (), unfit: dict[str, str] | None = None, takeover: bool | str = True) -> str:
    """Why nobody went on. `listed`: what security.allowed_models said about the one that would have; `unfit`: agents that
    could work but have no model fit for the job, and why; `takeover`: any agent was asked, not only those a quota stop
    may switch between."""
    if left:
        return why_beside(left)
    if no_task:
        return "the task as first given could not be read"
    from .plan import no_switch_reason
    off_list = f"{listed.get('wanted') or 'its model'} is not in security.allowed_models" if listed else ""
    unfit = dict(unfit or {})
    if off_list and listed.get("agent") and off_list not in unfit.get(listed["agent"], ""):      # there: with what else left it out
        unfit[listed["agent"]] = off_list
    why = no_switch_reason(p, cfg, agent, tried, takeover, unfit)
    if off_list and off_list not in (why or ""):
        why = "; ".join(x for x in (f"{listed.get('agent') or 'the other tool'}: {off_list}", why) if x)
    return why or "no other tool is set up and allowed"
