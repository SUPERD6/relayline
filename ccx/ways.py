"""Ways of working by risk (proposal H8) and who is good at what (H9).

H8 — three ways, picked by how costly a wrong result is:
  solo          ordinary work: one agent does it; another vendor reviews when it is worth it (F1, `--review auto`)
  plan_build    visible or important work: one vendor plans, another builds, the planner accepts it (one fix round)
  two_versions  the most critical work: two vendors each build a version in their own worktree, a third (or the
                planner's vendor) compares them and picks; about twice the cost, so only after the person says yes

H9 — from finished runs: per kind of work (code / read / research / write) and per agent, how often a piece was
right the first time (judged right, no follow-up, no review fix) and how often it needed rework (a follow-up, a
review fix, or judged wrong). Only judged pieces count. These rates order who builds, and a low first-time rate
moves a piece one way up (solo -> plan_build). Each agent's rates are also kept per tier (model:effort), so a cheap
tier's misses are seen apart from the strong one's; evaluation runs (ledger.is_eval) are left out unless asked."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import diskroom, gitconfig, jobcost, own_files, remotemain, runlinks
from .config import LimitWrong
from .assessment import misses_the_change, not_seen_to_run
from .jsonfile import atomic_json
from .ledger import OWN_LABELS
from .plan import NoRungLeft

if TYPE_CHECKING:
    from .config import Paths

WAYS = ("solo", "plan_build", "two_versions")
BY_RISK = {"low": "solo", "visible": "plan_build", "critical": "two_versions"}
MIN_JUDGED = 5            # below this many judged pieces a rate is shown but does not steer anything
LOW_FIRST_RIGHT = 0.5     # a builder right the first time less often than this gets a planner on its side
INTERNAL = OWN_LABELS

PLAN = """[ccx way {wid}: plan] You plan, another agent builds, and afterwards you accept or reject its change.
Do not edit anything; read what you need.

## Task
{task}

## Answer
summary: the approach in at most 100 words. open_questions: the plan as items, each starting with `[step] ` (at
most 8, in order, naming files) and then `[accept] ` items: what you will check to accept the change (at most 4)."""

BUILD = """{task}

## Plan from {planner} (follow it; where you depart from it, say so and why in open_questions)
{plan}"""

PICK = """[ccx way {wid}: pick] Two agents each built a version of the same task in their own worktree. Compare them
and pick the better one. Do not edit anything.

## Task
{task}

## Version A ({a}): {a_sum}
```diff
{a_diff}
```

## Version B ({b}): {b_sum}
```diff
{b_diff}
```

## Checks
{checks}

## Answer
Start summary with exactly `PICK: A` or `PICK: B`, then one sentence why. open_questions: `[reason] ...` (at most 4)
and `[take] ...` for anything worth taking over from the other version (at most 2). Status done."""


# ------------------------------------------------------------------ H9: who is good at what

def _records(p: Paths, since: float, unread: list[str] | None = None) -> list[dict]:
    """`unread` is given the ids of the records that are there but cannot be read: they have no say in the table."""
    from . import ledger
    out, patience = [], ledger.Patience()
    if p.runs.exists():
        for d in p.runs.iterdir():
            f = d / "run.json"
            try:
                if f.stat().st_mtime < since:
                    continue
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:                       # not even its date: the look below says that it cannot be read
                pass
            r, why = ledger.look_record(f, ledger.SHOW_WAIT, patience)
            if why in (ledger.REFUSED, ledger.DAMAGED) and unread is not None:
                unread.append(d.name)
            if r and r.get("run_id") and r.get("state") != "running":
                out.append(r)
    return out


def _verdicts(rows: list[dict]) -> dict[str, dict]:
    v: dict[str, dict] = {}
    for r in rows:
        if r.get("type") == "verify" and r.get("run_id"):
            if r.get("soft") and v.get(r["run_id"]) and not v[r["run_id"]].get("soft"):
                continue                      # the person's verdict wins over a probable one
            v[r["run_id"]] = r
    return v


def _attempts(r: dict) -> list[dict]:
    """The attempts of a run record that can be read (#1131): `attempts` that is not a list counts as none, and an item
    that is not an object is left out, so a damaged record does not stop the table. A normal record comes out as is."""
    atts = r.get("attempts")
    return [a for a in atts if isinstance(a, dict)] if isinstance(atts, list) else []


def _tier(r: dict) -> str:
    """model:effort of the attempt that finished the piece (its last rung)."""
    rungs = [a.get("rung") for a in _attempts(r) if a.get("rung")]
    return rungs[-1].split(":", 1)[1] if rungs and ":" in rungs[-1] else "?"


# a failed head run says nothing about the agent when it ended for one of these reasons: the same ones ccx/delegate.py
# leaves out of learning (its `not in (...)` lists) plus learn.NOT_ABILITY; tests/test_first_right_strict_1101.py locks
# it. "refused" (#1130): the settings (security.allowed_models, [permissions]) stopped the run, before any attempt or
# before the task was sent, and that must not count as the agent's failure either
NOT_THE_AGENTS = ("quota", "capacity", "auth", "timeout", "model", "policy", "needs_write", "split", "over_budget",
                  "user_stopped", "killed", "interrupted", "max_usd", "review_issues", "review_failed", "env",
                  "check_broken", "check_baseline_failed", "no_changes", "no_answer", "main_moved", "changed_outside",
                  "refused",        # #1130: security.allowed_models stopped it before any attempt: the settings' doing
                  "stale_receipt",  # #1338: the receipt named an earlier dispatch: nothing to judge the agent on
                  "mcp")            # it named an MCP server it went without (learn.NOT_ABILITY)


def opening_failed(r: dict) -> bool:
    """The head run itself did not get it done (#1101): status failed/blocked, `ok` false, or its acceptance check
    failed, and not for a reason in NOT_THE_AGENTS. A record without those fields (an old one) is not marked."""
    if r.get("kind") in NOT_THE_AGENTS:
        return False
    status = (r.get("result") or {}).get("status")
    return status in ("failed", "blocked") or r.get("ok") in (False, 0) or r.get("kind") == "check_failed"


def attempt_failed(r: dict) -> bool:
    """An attempt before the last one of this run did not get it done itself (#1121): its own `ok` is false or its
    acceptance check failed, and not for a reason in NOT_THE_AGENTS. Whether the same model tried again or another
    took over does not matter, only why the earlier try stopped. A record without those fields (an old one) is not
    marked. (An attempt where the agent itself said failed/blocked keeps neither: that status is not recorded per
    attempt, only for the run's last one.)"""
    for a in _attempts(r)[:-1]:         # the same "last attempt" as _tier and the count (#1131)
        if a.get("kind") in NOT_THE_AGENTS:
            continue
        if a.get("ok") in (False, 0) or a.get("kind") == "check_failed":
            return True
    return False


def pieces(p: Paths, days: float = 90, include_evals: bool = False, unread: list[str] | None = None) -> list[dict]:
    """One row per piece of work (a run that is not a follow-up of another): agent, tier, kind, judged,
    first_right, rework, opening_failed (the head run itself did not get it done, #1101), attempt_failed (an
    earlier attempt of it did not, #1121), began (agent, model and effort of the first attempt that says something about
    its model), by_first (what was judged right is the head run's own work). A run that is `continued` is a piece of its
    own: another task in the same session. Evaluation runs (ledger.is_eval) only with include_evals."""
    from .guardrails import _is_answer
    from .ledger import is_eval, rows
    from .learn import task_kind
    # #917: a `ccx way --preset` stage is left out: its model was pinned, so it would steer who builds without --preset
    recs = [r for r in _records(p, time.time() - days * 86400, unread)
            if not r.get("ephemeral") and not r.get("pipeline") and not str(r.get("label") or "").startswith(INTERNAL)
            and (include_evals or not is_eval({"label": r.get("label"), "no_ab": (r.get("route") or {}).get("no_ab"),
                                                    "dismissed": r.get("dismissed")}))]
    # a run another agent's conversation was carried on with goes on from that one, if ccx ran it (as jobcost counts it)
    book = rows(p)
    sources = jobcost.carried_sources(book, recs)
    visible = {r["run_id"] for r in recs} if sources else set()
    carried = {rid: up for rid, up in sources if up in visible}

    def went_on(r):
        up = None if r.get("continued") else r.get("resumed_from")
        return carried.get(r["run_id"]) if up is None or up == "" else up

    positions = runlinks.positions(recs, went_on, unread)
    chains: dict[str, list[dict]] = {}           # the head run of a piece -> its follow-ups, oldest first
    linked = (r for r in recs if id(r) in positions)
    for r in sorted(linked, key=lambda r: str(r["run_id"])):
        at = positions[id(r)].head
        if at is not None and at != r["run_id"] and not _is_answer(r):  # an answer to a message is no work
            chains.setdefault(at, []).append(r)
    verdicts = _verdicts(book)
    out = []
    for r in recs:
        if id(r) in positions:
            continue
        later = chains.get(r["run_id"], [])
        v = next((verdicts[x] for x in [*(x["run_id"] for x in reversed(later)), r["run_id"]] if x in verdicts), None)
        n_follow = len(later)
        review_fix = (r.get("review") or {}).get("verdict") == "issues"
        row = {"run_id": r["run_id"], "agent": r.get("provider") or r.get("to"), "tier": _tier(r),
               "kind": (r.get("route") or {}).get("kind") or task_kind(r.get("mode")),
               "judged": v is not None, "follow_ups": n_follow, "ts": r.get("ts"), "opening_failed": opening_failed(r),
               "attempt_failed": attempt_failed(r), "p": (r.get("route") or {}).get("p"),
               "attempts": len(_attempts(r)),
               "began": next(((a.get("agent") or r.get("provider") or r.get("to"), a.get("model"), a.get("effort"))
                              for a in _attempts(r) if a.get("kind") not in NOT_THE_AGENTS), None)}
        if v is not None:
            row["ok"] = bool(v.get("ok"))
            first_v = verdicts.get(r["run_id"])
            # a run that reported `partial` itself did not get it right in one go, even when the lead later
            # accepted the work (#1069); `ok` stays the verdict as given
            partial = (r.get("result") or {}).get("status") == "partial" and not r.get("plain_reply")      # #2177
            row["first_right"] = bool(first_v and first_v.get("ok")) and not n_follow and not review_fix \
                and not partial
            # did what routing picked get it done itself? Not when what was judged is what a later round made of it
            row["by_first"] = (not any(map(went_on, later)) if first_v is None or row["opening_failed"] and later
                               else bool(first_v.get("ok")))
            row["rework"] = bool(n_follow or review_fix or not v.get("ok") or partial)
            if partial:
                row["partial"] = True
        out.append(row)
    return out


def _new() -> dict:
    return {"pieces": 0, "judged": 0, "right": 0, "redo": 0, "first_right_dropped": 0}


def _add(s: dict, x: dict) -> None:
    s["pieces"] += 1
    if x["judged"]:
        s["judged"] += 1
        s["right"] += x["first_right"]
        s["redo"] += x["rework"]
        s["first_right_dropped"] += bool(x["first_right"]
                                         and (x["opening_failed"] or x["attempt_failed"]))


def _rates(s: dict) -> dict:
    n = s["judged"]
    s["first_right"] = round(s["right"] / n, 3) if n else None
    # #1101, #1121: the same, but a piece whose head run, or an attempt before the last, did not get it done itself
    # is not right the first time
    s["first_right_strict"] = round((s["right"] - s["first_right_dropped"]) / n, 3) if n else None
    s["rework"] = round(s["redo"] / n, 3) if n else None
    s["enough"] = n >= MIN_JUDGED
    del s["right"], s["redo"]
    return s


def track(p: Paths, days: float = 90, include_evals: bool = False,
          unread: list[str] | None = None) -> dict[str, dict[str, dict]]:
    """kind -> agent -> {judged, first_right, rework, pieces, tiers: {model:effort -> the same}}: rates over judged
    pieces only. The agent's own rates order who builds; `tiers` shows which of its tiers they come from.
    first_right_strict and first_right_dropped (#1101) are shown beside first_right; nothing reads them to steer."""
    out: dict[str, dict[str, dict]] = {}
    for x in pieces(p, days, include_evals, unread):
        s = out.setdefault(x["kind"], {}).setdefault(x["agent"], {**_new(), "tiers": {}})
        _add(s, x)
        _add(s["tiers"].setdefault(x["tier"], _new()), x)
    for agents in out.values():
        for s in agents.values():
            _rates(s)
            for t in s["tiers"].values():
                _rates(t)
    return out


def _score(s: dict | None) -> float:
    """First-time-right, smoothed toward 1/2 so a 1-for-1 agent does not beat a 9-for-10 one."""
    if not s or not s.get("judged"):
        return 0.5
    return (s["first_right"] * s["judged"] + 1) / (s["judged"] + 2)


# ------------------------------------------------------------------ H8: which way

def choose(risk: str, kind: str, stats: dict, candidates: list[str], cfg: dict | None = None) -> dict:
    """The way and who does what. candidates: installed agents, preferred first."""
    from .agents import same_vendor
    if not candidates:
        raise ValueError("no agent installed to do the work")
    way = BY_RISK.get(risk or "low", "solo")
    why = [f"risk {risk or 'low'} -> {way}"]
    ks = stats.get(kind) or {}
    order = sorted(candidates, key=lambda a: (-_score(ks.get(a)) if (ks.get(a) or {}).get("enough") else -0.5,
                                              candidates.index(a)))
    builder = order[0]
    bs = ks.get(builder)
    if bs and bs.get("enough"):
        why.append(f"{builder} was right the first time in {bs['first_right']:.0%} of {bs['judged']} judged "
                   f"{kind} pieces")
        if way == "solo" and bs["first_right"] < LOW_FIRST_RIGHT:
            way = "plan_build"
            why.append(f"below {LOW_FIRST_RIGHT:.0%}: a planner from another vendor checks it")
    others = [a for a in order if not same_vendor(a, builder, cfg)]
    if way != "solo" and not others:
        why.append("only one vendor installed: falls back to solo with review")
        way = "solo"
    roles = {"builder": builder}
    if way == "plan_build":
        roles["planner"] = others[0]
    elif way == "two_versions":
        roles["second"] = others[0]
        third = [a for a in others[1:] if not same_vendor(a, others[0], cfg)]
        roles["judge"] = third[0] if third else others[0]
        if not third:
            why.append("no third vendor: the second builder's vendor also compares (a fresh run, not its own session)")
    return {"way": way, "roles": roles, "why": why, "needs_yes": way == "two_versions"}


def steps_of(choice: dict) -> list[tuple[str, str, str]]:
    """(step, agent, mode) of every sub-agent a way starts first-hand: what `run` below asks for, in its order. A fix
    round resumes the build's own session, so it is not a step of its own here."""
    roles = choice["roles"]
    if choice["way"] == "solo":
        return [("build", roles["builder"], "write")]
    if choice["way"] == "plan_build":
        return [("plan", roles["planner"], "read"), ("build", roles["builder"], "write")]
    return [("build A", roles["builder"], "write"), ("build B", roles["second"], "write"),
            ("pick", roles["judge"], "read")]


def check_listed(p: Paths, cfg: dict, choice: dict, cwd: Path, caller: str) -> None:
    """security.allowed_models (#1059): refuse the whole way before its first step when any step would be given a model
    the list does not allow. Without this the planner would run (and cost) and the builder's refusal come after it.
    #1658: also when a step's agent has no program on this machine, list or no list, or its plan is nearly used up and
    goes on for money."""
    from . import quotaprobe
    from .available import why_not_paid
    from .tiermodels import tier_spec_safe
    from .delegate import ModelNotAllowed, Request, check_listed as first_rung_listed
    quotaprobe.maybe_refresh(p, cfg, [agent for _, agent, _ in steps_of(choice)])
    for step, agent, mode in steps_of(choice):
        try:
            first_rung_listed(Request(to=agent, brief="", mode=mode, cwd=cwd, caller=caller, review="off",
                                      allow_subagents=False, fallback=False), p, cfg)
        except ModelNotAllowed as e:
            said = str(e).split(" Fix:")[0]          # its own Fix line names --model, which `ccx way` does not take
            raise ModelNotAllowed(f"the {step} step ({agent}) of this way: {said} ccx way gives a step the model of "
                                  "its tier (tiers.T2.<agent> in tiers.toml). Nothing was started. Fix: change that "
                                  "model, name other agents with --with, or add the model to the list.",
                                  e.wanted) from None
        if why := why_not_paid(p, cfg, agent, (tier_spec_safe(cfg, "T2", agent) or {}).get("model")):
            raise NoRungLeft(f"nothing was started: the {step} step. {why}. Or name other agents with --with")


# ------------------------------------------------------------------ running a way

NOT_STARTED = "not_started"         # the kind of a step that never became a run

def _usd(rec: dict) -> float:
    return sum(a.get("ae_usd") or 0 for a in _attempts(rec))


def _missing(n: int) -> dict:
    """#922: n attempts have an unknown cost (#1124: they ran, or used tokens, and no price could be worked out), so the
    `usd` beside this is only a floor. Nothing is added when n is 0."""
    return {"missing_cost_n": n} if n else {}


def _unknown_n(attempts: list[dict]) -> int:
    """#1124: attempts whose cost is unknown by `learn.cost_unknown`, the one rule shared with the queue and the
    `--max-usd` receipt. An attempt that never started (a launch that failed, a `ccx stop` before launch) or that the
    service refused on the spot (quota, auth) with no usage is not counted: there was nothing to price."""
    from .learn import cost_unknown
    return sum(cost_unknown(a) for a in attempts)


def _row_unpriced(row: dict) -> int:
    """What one ledger row says on its own about its attempts with an unknown cost (#1153). A row with no price at all
    stands for all its attempts (`attempts`, at least one: a row exists because an attempt did): conservative, it may
    count one that never started or that the service refused on the spot, which the row cannot tell apart (its
    `kind` is the whole run's). A row with a price is only the known part: since #1214 its `ae_unknown` counts the
    attempts beside the priced ones that have none (a row of before that key shows none)."""
    from .learn import _no_price
    if _no_price(row.get("ae_usd")):                    # none, or a number that is no price (#1158, #1240)
        k = row.get("attempts")
        return max(1, k) if isinstance(k, int) and not isinstance(k, bool) else 1
    n = row.get("ae_unknown")
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


def _unpriced_attempts(p: Paths, row: dict) -> tuple[int, bool]:
    """(attempts with an unknown cost behind one ledger row, whether the row alone decided). The row only adds up the
    known prices, so ask the record: its attempts are judged one by one (#1124). With no record only the row is left
    (`_row_unpriced`), and the second item says so, so the output can too (#1153)."""
    from . import ledger
    try:
        atts = _attempts(ledger.load_run(p, str(row.get("run_id"))))
    except (OSError, ValueError):                       # no record: all the row can say
        return _row_unpriced(row), True
    return _unknown_n(atts), False


def _whole(p: Paths, ids: list[str], steps: list[dict]) -> dict:
    """#924: what the whole task cost, when `usd` (the steps' own attempts) leaves part of it out: a review, or the
    round before a review fix. The `cost_chain` of a fix round's record (ledger.chain_cost), over every run of the way,
    plus `missing_cost_n` when some attempts have an unknown cost (`ae_usd` is then a floor, None when none has one).
    The two never disagree: when `ae_usd` is None (no row of the chain has a price) `missing_cost_n` is at least 1,
    counted by rows when the attempts themselves did not say (a conservative cell: as before #1124, it may count a
    refused-on-the-spot attempt). A run whose record is gone is counted from its ledger row alone (`_row_unpriced`),
    and `cost_from_rows_only` says how many runs were (#1153; absent when every record was read). {} when every run
    is a step: the output is then as before."""
    from . import ledger
    try:
        labels = {f"review:{i}" for i in ids}
        mine = [r for r in ledger.rows(p) if not r.get("type") and (r.get("run_id") in ids or r.get("label") in labels)]
        if all(r.get("run_id") in {s["run_id"] for s in steps} for r in mine):
            return {}
        chain = ledger.chain_cost(p, ids)
        found = [_unpriced_attempts(p, r) for r in mine]
        n = sum(c for c, _ in found)
        rows_only = sum(1 for _, by_row in found if by_row)
        if chain.get("ae_usd") is None and not n:       # no row has a price: the total is unknown, so is the count
            n = len(mine)
        # #1153: a run whose record is gone is judged from its ledger row alone; the output says how many were
        return {"cost_chain": {**chain, **_missing(n), **({"cost_from_rows_only": rows_only} if rows_only else {})}}
    except Exception as e:  # noqa: BLE001 — accounting only; never fails the way, but says why it is missing
        return {"cost_chain_error": repr(e)[:300]}


def _diff(p: Paths, rec: dict, limit: int | None = None, failed: list[str] | None = None) -> str:
    """The run's change for a planner or a judge. Git could not give all of it: `failed` (when given) gets why; else
    the text starts with a line that says so. The planner's acceptance passes `failed` and, as a review, is then
    not run; the judge of two versions is told and picks (nothing is merged for it)."""
    from .review import changes, cut_note
    f = p.runs / rec["run_id"] / "undo.json"
    snap = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    diff = changes(Path(rec.get("cwd") or "."), snap, told := [] if failed is None else failed)[1]
    if told and failed is None:
        diff = f"(git could not give the whole change: {told[0]}; open the files)\n{diff}"
    return diff if limit is None or len(diff) <= limit else diff[:limit] + "\n" + cut_note(len(diff), limit)


def run(p: Paths, brief: str, choice: dict, *, cwd: Path, check: str | None = None, caller: str = "unknown",
        risk: str = "low", kind: str | None = None, yes: bool = False, runner=None, max_diff: int = 12000,
        label: str = "") -> dict:
    """Carry out the chosen way. `runner(**request fields) -> run record` is delegate.run (tests pass a fake).
    `label` goes on the build runs (e.g. eval-... so H9 and probable verdicts leave an evaluation out)."""
    import uuid
    from . import review
    from .check_shell import refuse_unless_every_line_runs
    from .delegate import SessionBusy
    from .review_task import name_edit_of_run, rules_of_run
    refuse_unless_every_line_runs(check)
    if runner is None:
        from .delegate import Request, run as delegate_run

        def runner(**kw):
            return delegate_run(Request(**kw), p)
    ask, way, roles = runner, choice["way"], choice["roles"]

    def runner(**kw) -> dict:
        """One step. No space, no copy, or no budget or quota left, for a later one: what the ones before it did is still told."""
        try:
            return ask(**kw)
        except (diskroom.NotStarted, NoRungLeft, LimitWrong) as e:
            if not out["steps"] or kw.get("resume_run"):
                raise
            return {"run_id": None, "to": kw["to"], "ok": False, "kind": NOT_STARTED, "error": str(e), "attempts": []}

    if choice.get("needs_yes") and not yes:
        raise ValueError("two_versions costs about twice as much: ask the person, then run again with --yes")
    wid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    out = {"way": way, "roles": roles, "id": wid, "why": choice.get("why"), "steps": []}
    common = dict(cwd=cwd, caller=caller, route={"kind": kind or "code", "way": way,
                                                  **({"careful": True} if risk == "critical" else {})})   # H9 counts by kind
    ids: list[str] = []          # every run behind the steps, the rounds before a review fix too (#924)

    def step(name: str, rec: dict) -> dict:
        chain = (rec.get("cost_chain") or {}).get("runs") or []
        ids.extend(i for i in (*chain, rec.get("review_of"), rec.get("run_id")) if i and i not in ids)
        out["steps"].append({"step": name, "run_id": rec.get("run_id"), "agent": rec.get("to"),
                             "ok": rec.get("ok"), "status": (rec.get("result") or {}).get("status"),
                             "usd": round(_usd(rec), 6),
                             **({"error": rec["error"]} if rec.get("kind") == NOT_STARTED else {}),
                             **({"agent_not_proven": rec["agent_not_proven"]} if rec.get("agent_not_proven") else {}),
                             **_missing(_unknown_n(_attempts(rec)))})
        gitconfig.note(out["steps"][-1], rec.get("git_config_changed"), rec.get("git_held"))
        remotemain.note(out["steps"][-1], rec)
        own_files.note(out["steps"][-1], own_files.of_run(rec))
        return rec

    def stopped(name: str, rec: dict) -> bool:
        """#923: did `ccx stop` end this step? Then say so on `out`; nothing is started after it. A `ccx stop` counts
        also when the run still ended ok with only stop_requested set (#849). Every step is looked at, not only the
        builds (#920)."""
        if rec.get("git_held"):
            gitconfig.note(out, rec.get("git_config_changed"), rec["git_held"])
        if rec.get("kind") == "user_stopped" or rec.get("stop_requested"):
            out.update(state="stopped", error=f"stopped by `ccx stop` at the {name} step ({rec.get('to')})")
            return True
        if rec.get("git_held"):          # #1656: git waits for a person: no verdict, no pick, nothing to merge yet
            out.update(state="failed", error=f"{gitconfig.said_held(rec['git_held'])} (at the {name} step, {rec.get('to')})")
            return True
        return False

    def unfinished(name: str, rec: dict) -> bool:
        """#920: did this build or fix run not finish? Then say so on `out`; nothing is started after it."""
        status = (rec.get("result") or {}).get("status")
        if stopped(name, rec):
            pass
        elif (rec.get("check") or {}).get("own_files_changed"):
            out.update(state="failed", error=f"the {name} step ({rec.get('to')}): {own_files.then(rec)}")
        elif rec.get("ok") and status == "done":
            return False
        elif rec.get("kind") == NOT_STARTED:
            out.update(state="failed", error=f"the {name} step ({rec['to']}): {rec['error']}")
        else:
            words = [f"kind {rec['kind']}"] if rec.get("kind") not in (None, "ok") else []
            words += [f"status {status}"] if status not in (None, "done") else []
            out.update(state="failed", error=f"the {name} step ({rec.get('to')}) did not finish: "
                                             f"{', '.join(words) or 'no result'}")
        return True

    last = None                     # the run whose work this gives you
    if way == "solo":
        rec = step("build", runner(to=roles["builder"], brief=brief, mode="write", check=check, risk=risk, label=label,
                                   **common))
        out.update(result=_brief_result(rec), run_id=rec["run_id"])
        unfinished("build", rec)
        last = rec
    elif way == "plan_build":
        plan = step("plan", runner(to=roles["planner"], brief=PLAN.format(wid=wid, task=brief), mode="read",
                                   review="off", allow_subagents=False, fallback=False, label=f"way:{wid}:plan",
                                   **common))
        res = plan.get("result") or {}
        if stopped("plan", plan):
            return _done(p, out, ids)
        if not plan.get("ok") or res.get("status") != "done":
            out.update(state="failed", error=f"the planner ({roles['planner']}) did not finish")
            return _done(p, out, ids)
        items = [str(x) for x in res.get("open_questions") or []]
        plan_text = (res.get("summary") or "") + "\n" + "\n".join(f"- {x}" for x in items)
        out["plan"] = {"summary": res.get("summary"), "items": items[:12]}
        build = step("build", runner(to=roles["builder"], brief=BUILD.format(task=brief, planner=roles["planner"],
                                                                             plan=plan_text),
                                     mode="write", check=check, review="off", label=label, **common))
        for rnd in (0, 1):
            if unfinished(("build", "fix")[rnd], build):
                break
            diff = _diff(p, build, failed=(failed := []))
            left = review.review_seen.not_whole(diff, max_diff)
            acc_brief = review.brief(build["run_id"], brief, (build.get("result") or {}).get("summary", ""), diff,
                                     max_diff, build.get("check"), review.tests_edited(p, build, diff), covers=(build.get("check") or {}).get("covers"),
                                     plan=plan_text, static=rules_of_run(p, build), unseen=review.review_seen.named(left, diff, cwd))
            acc = {} if failed else step("accept", runner(to=roles["planner"], brief=acc_brief, mode="read",
                                                          review="off", allow_subagents=False, fallback=False,
                                                          ephemeral=True, label=f"review:{build['run_id']}", **common))
            v = (review.verdict(acc.get("result")) if acc.get("ok") else
                 {"verdict": "not-run", "issues": [], **({"error": failed[0]} if failed else
                                                         {"error": acc["error"]} if acc.get("kind") == NOT_STARTED else {})})
            # the acceptance is this build's independent review: probable verdicts and H9 read it from the record
            # (marked when it is not: the build may have moved to the planner's vendor, out of quota say, #1796)
            build["review"] = review.stage_review(build, v, acc, reason="planner acceptance (plan_build)",
                                                  by=roles["planner"], usd=round(_usd(acc), 6),
                                                  not_whole=left)
            name_edit_of_run(p, build, build["review"])
            out["acceptance"] = {**v, **{k: x for k, x in build["review"].items() if k in review.OF_ITS_WORTH},
                                 "by": roles["planner"], "round": rnd}
            _save_record(p, build)
            if stopped("accept", acc):
                break
            if v["verdict"] != "issues" or rnd == 1 or not build.get("session_id"):
                break
            # the planner's [must] items whole (review.ISSUE_FULL_CHARS each), as delegate's fix round gets them
            issues = "\n".join(f"- {x}" for x in (v.get("issues_full") or v["issues"]))
            first = build
            try:
                fixed = runner(to=roles["builder"], resume_run=build["run_id"], mode="write", check=check,
                               review="off", fallback=False, label=label,
                               brief=f"The planner checked your change against the plan and found:\n{issues}\n"
                                     "Fix the real ones (say which you think are wrong and why).",
                               **common)
            except jobcost.JobSpent as e:           # the build and its acceptance stand; only the fix is not made
                build["max_usd"] = {**e.hit, "stopped_before": "fix round"}
                _save_record(p, build)
                out.update(state="failed", error=f"the plan's builder has used up its cap, so what the planner found is not fixed: {e.used}",
                           next=f"ccx resume {build['run_id']} {' '.join(jobcost.raised(build)) or e.flag + ' N'} --brief-file FILE")
                break
            except (diskroom.NotStarted, NoRungLeft, SessionBusy, LimitWrong) as e:       # the same: no space or copy, no budget (or none that can be read) or quota left, or the builder is still at work
                out.update(state="failed", error=f"what the planner found is not fixed: {e}",
                           next=f"ccx resume {build['run_id']} --brief-file FILE")
                break
            build = step("fix", fixed)
            build["review_of"], build["first_review"] = first["run_id"], first["review"]
            _save_record(p, build)
        out.update(result=_brief_result(build), run_id=build["run_id"])
        last = build
    else:
        recs = {}
        for slot, agent in (("A", roles["builder"]), ("B", roles["second"])):
            recs[slot] = step(f"build {slot}", runner(to=agent, brief=brief, mode="write", check=check,
                                                      worktree=True, review="off", fallback=False,
                                                      label=f"{label}:{slot}" if label else "", **common))
            if stopped(f"build {slot}", recs[slot]):
                break
        done = {k: r for k, r in recs.items() if r.get("ok") and (r.get("result") or {}).get("status") == "done"}
        if out.get("state"):                # #923: no second version after a stop, and no comparison
            out["pick"] = {"slot": None, "why": ("stopped by `ccx stop`" if out["state"] == "stopped" else out["error"])
                           + ": no version was picked"}
        elif len(done) < 2:
            late = [f"; {k} was not started: {r['error']}" for k, r in recs.items() if r.get("kind") == NOT_STARTED]
            out["pick"] = {"slot": next(iter(done), None), "why": ("only one version finished" if done
                           else "neither version finished") + "".join(late)}
        else:
            text = PICK.format(wid=wid, task=brief, a=roles["builder"], b=roles["second"],
                               a_sum=(recs["A"]["result"].get("summary") or "")[:600],
                               b_sum=(recs["B"]["result"].get("summary") or "")[:600],
                               a_diff=_diff(p, recs["A"], max_diff // 2) or "(empty)",
                               b_diff=_diff(p, recs["B"], max_diff // 2) or "(empty)",
                               checks="; ".join(f"{k}: {_check_words(recs[k].get('check'))}" for k in ("A", "B")))
            j = step("pick", runner(to=roles["judge"], brief=text, mode="read", review="off", allow_subagents=False,
                                    fallback=False, ephemeral=True, label=f"way:{wid}:pick", **common))
            s = j["error"] if j.get("kind") == NOT_STARTED else ((j.get("result") or {}).get("summary") or "").strip()
            from .transcript import cut
            slot = "A" if s.upper().startswith("PICK: A") else "B" if s.upper().startswith("PICK: B") else None
            if j.get("plain_reply"):        # #2177: a module's plain words decide nothing
                slot, s = None, f"the judge did not answer in the JSON format, so nothing was picked. It said: {s}"
            if j.get("git_held") and stopped("pick", j):
                slot, s = None, out["error"]
            out["pick"] = {"slot": slot, "why": cut(s, 400), "items": (j.get("result") or {}).get("open_questions") or []}
        slot = out["pick"]["slot"]
        out["versions"] = {k: {"run_id": r.get("run_id"), "agent": r.get("to"), "worktree": r.get("cwd"),
                               "branch": f"ccx/{r.get('run_id')}"} for k, r in recs.items() if r.get("run_id")}
        last = recs.get(slot)
        if slot:
            out.update(run_id=recs[slot]["run_id"], result=_brief_result(recs[slot]))
        out["next"] = ("nothing is picked or merged; first see `needs_lead`, then look at the worktrees in `versions`"
                       if out.get("git_held") else
                       "stopped: nothing is picked or merged; look at the worktrees in `versions`, remove them with "
                       "`git worktree remove`" if out.get("state") == "stopped" else
                       "no version was picked, compare the worktrees in `versions` yourself" if not slot else
                       "merge the picked branch yourself (nothing is merged automatically); remove the other "
                       "worktree with `git worktree remove`")
    if not out.get("state") and last and (last.get("check") or {}).get("passed") is False:
        out.update(state="failed", error=f"its last run ({last['run_id']}, {last.get('to')}) did not pass the check: "
                                         f"{_check_words(last['check'])}",
                   next=f"ccx resume {last['run_id']} --brief-file FILE")
    out.setdefault("state", "done" if out.get("run_id") else "failed")
    return _done(p, out, ids)


def _save_record(p: Paths, rec: dict) -> None:
    if rec.get("run_id") and (p.runs / rec["run_id"]).is_dir():
        from .ledger import write_record
        write_record(p.runs / rec["run_id"], rec)


def _brief_result(rec: dict) -> dict:
    r = rec.get("result") or {}
    return {k: r.get(k) for k in ("status", "summary", "files_changed", "verification", "open_questions")} | \
        {"check": rec.get("check"), "review": rec.get("review")}


def _check_words(c: dict | None) -> str:
    """One version's check, for the judge. A check `ccx stop` ended has no result (#828)."""
    if not c:
        return "no check command"
    if c.get("passed"):
        return (f"check not confirmed: {why}" if (why := not_seen_to_run(c)) else
                "check passed" + (", and passes without the change too" if misses_the_change(c) else ""))
    return "check stopped (no result)" if c.get("stopped") else f"check FAILED (exit {c.get('exit')})"


def _done(p: Paths, out: dict, ids: list[str]) -> dict:
    out["usd"] = round(sum(s["usd"] for s in out["steps"]), 6)
    out.update(_missing(sum(s.get("missing_cost_n", 0) for s in out["steps"])))
    out.update(_whole(p, ids, out["steps"]))
    atomic_json(p.state / "ways" / f"{out['id']}.json", out)
    return out
