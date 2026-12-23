"""When a dispatched agent's program ends without a result (killed, crashed, gave up): may another vendor's agent go on,
and if not, why. `delegate.run` does the switch; `ccx/takeover.py` is something else, the session-start notice about
another tool's own stopped conversation."""
from __future__ import annotations

import time

from .plan import NOT_KNOWN, who

PROMPT = "prompt-takeover.md"
MOVED = "it has already moved to another vendor once"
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


def still_running(pid: int | None, pid_start: str | None, wait: float = WAIT_S) -> list[str]:
    """Programs the stopped agent (its recorded pid and start) started that still run after a short wait: then nobody
    else may edit its files. Only named, never ended (on Windows the link to the agent is evidence, not proof)."""
    from .runners import left_others
    end = time.monotonic() + wait
    while True:
        left = left_others(pid, pid_start)
        if not left or time.monotonic() >= end:
            return [f"{name or 'process'} ({number})" for number, name, _ in left[:3]]
        time.sleep(0.25)


def keep_prompt(run_dir, text: str) -> str | None:
    """Keep what the agent that goes on was sent, with secrets masked; the file's name, None when it could not be written."""
    from .transcript import redact
    try:
        (run_dir / PROMPT).write_text(redact(text), encoding="utf-8", errors="replace")
        return PROMPT
    except OSError:
        return None


def switched_before(prev: dict) -> bool:
    """Did the earlier run already go on with another vendor's agent (quota, sudden stop, model at capacity)?"""
    moves = prev.get("capacity_recovery")
    return bool(prev.get("quota_fallback") or (prev.get("takeover") or {}).get("to")
                or any(isinstance(m, dict) and m.get("to") and m.get("same_vendor") is False
                       for m in (moves if isinstance(moves, list) else [])))


def reviewers(prev: dict | None) -> tuple[str, ...]:
    """Agents that reviewed the earlier run: whoever takes its fix round over must be of another vendor. NOT_KNOWN
    among them: the receipt does not say who it was, so it may be anybody and nobody takes over (#1677)."""
    review = (prev or {}).get("review")
    review = review if isinstance(review, dict) else {}
    found = []
    for key in ("by", "first_by"):            # "<agent>:<model>:<effort>"; first_by: a second look replaced it
        rung = review.get(key)
        if key == "first_by" and rung is None:
            continue
        name = rung.split(":", 1)[0].strip() if isinstance(rung, str) else ""
        name = name or NOT_KNOWN
        if name not in found:
            found.append(name)
    return tuple(found)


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
    if req.review_round and prev and not req.continued:
        if switched_before(prev):
            return MOVED
        agent = prev.get("agent") or prev.get("to")
        if not enabled(cfg, agent):
            return f"a review's fix round moves to another vendor only with defaults.crash_fallback on for {agent}"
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


def why_not(p, cfg: dict, agent: str, *, left: list[str] | None = None, listed: dict | None = None, no_task: bool = False,
            tried: tuple[str, ...] = (), reviewed: tuple[str, ...] = (), unfit: dict[str, str] | None = None,
            takeover: bool = True) -> str:
    """Why nobody went on. `listed`: what security.allowed_models said about the one that would have; `unfit`: agents that
    could work but have no model fit for the job, and why; `takeover`: any agent was asked, not only those a quota stop
    may switch between."""
    if left:
        return f"{', '.join(left)} still runs and may edit the files"
    if no_task:
        return "the task as first given could not be read"
    if NOT_KNOWN in reviewed:
        return "it is not known who reviewed this job, so it could be the one that would go on"
    from .plan import no_switch_reason
    off_list = f"{listed.get('wanted') or 'its model'} is not in security.allowed_models" if listed else ""
    unfit = dict(unfit or {})
    if off_list and listed.get("agent") and off_list not in unfit.get(listed["agent"], ""):      # there: with what else left it out
        unfit[listed["agent"]] = off_list
    why = no_switch_reason(p, cfg, agent, tried + reviewed, takeover, unfit)
    if off_list and off_list not in (why or ""):
        why = "; ".join(x for x in (f"{listed.get('agent') or 'the other tool'}: {off_list}", why) if x)
    if why:
        return why + (f"; {', '.join(reviewed)} reviewed this job" if reviewed else "")
    return (
        f"no other tool is set up and allowed, besides {', '.join(reviewed)} which reviewed this job" if reviewed
        else "no other tool is set up and allowed")
