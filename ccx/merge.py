"""`ccx batch --merge` (B3 item 5, measured in M4): small independent write pieces for the same folder, agent, model
and mode become one run instead of one run each. Opt-in: `--merge`, or `[merge] default = true`; without it `ccx batch`
is exactly what it was.

Why: a sub-agent's input is mostly a fixed prefix re-sent on every request (Codex ~18-25k, Claude ~13-15k; about 5
requests a run), so k separate runs pay that start about k times; one run doing the k pieces in a row pays it once
(round-2 PAR10, pieces of the same small size: 5.7-7.4x fewer tokens, work cost about 1/5, wall clock about 2.5x).
Not measured on mixed difficulty: hence opt-in until M4 (plan: .ccx/plans/b3-plan-20261030.md).

Which pieces: write pieces only, each with an estimate (`minutes` <= piece_minutes; a piece without one is not
merged: it may be big), not part of a task-checkpoint step, sharing folder / agent / provider / model rung or tier /
worktree / namecheck, and with no declared path (`paths`) in common; at most max_pieces and total_minutes a group.

What stays per piece: its acceptance check (run by ccx after the merged run), its own entry in the batch's `results`
(one per piece, plan order, with `merged_run` / `merged_with`), and `ccx undo <run> --piece <id>` for the paths it
declared. Shared: the session, the review (triggered and judged on the whole diff), the merged run's ledger row.

After the merged run, per piece:
- it has a check: the check decides (passed = done), whatever the run's overall status;
- its check passed but shows nothing, as it ran no test (or a program the run brought in): `unverified` unless a review passed the
  whole diff, as in a queue. Not done, and not redone: doing the work again gives the check no test to run;
- no check: its own `[id] done|partial|failed` line decides, except that a plain reply cannot certify completion.
  No line = `unconfirmed` (not done, not redone: the lead looks), partial counts as not done.
If the run stopped for a reason a retry does not fix (quota, auth, `ccx stop`, timeout, the machine, over budget,
needs write), nothing more is started: pieces not shown done are `not_run`, with the run's kind, for `ccx resume`.
Plain replies still awaiting evidence keep their `unverified` state alongside the reason for the stop.
Otherwise the pieces not done (and the unconfirmed ones) get one follow-up in the same session; a piece whose check
still fails, or that it still reports failed/partial, becomes a run of its own on the usual ladder. The merged run
never escalates and starts no sub-agents of its own. Every follow-up and spun-off run carries `merge_of` (run.json
and its ledger row), and a `merge` ledger event lists each piece's outcome: what M4 needs to count a plan's cost.
"""
from __future__ import annotations

import contextlib
import dataclasses
import os
import re
from pathlib import Path

from . import check_reach, check_script, checkerrors, diskroom, gitconfig, jobcost, outlived, plan_check, remotemain
from .assessment import assess, misses_the_change, unproven, what_it_lacks
from .check_baseline import BASELINE_FAILED, Checks, log_fields, only_baseline
from .config import LimitWrong
from .pieces import _norm, _under, piece_files, restrict  # noqa: F401  (moved there, #1589)
from .plan import NoRungLeft
from .testsran import hides_a_failure
from .verdicts import NOT_COUNTED, evidence, shows_nothing

DEFAULTS = {"default": False, "max_pieces": 5, "piece_minutes": 5.0, "total_minutes": 15.0}
# a piece line as models write it: "- [p1] done: ...", "**[p1]** — DONE", "1. `[p1]`: 完成", several on one line
STATUS_LINE = re.compile(r"\[(?P<id>[^\]\n]{1,80})\][*_`]*\s*[:：\-—–]?\s*[*_`]*\s*"
                         r"(?P<st>(?:done|partial|failed)(?![a-z])|完成|部分完成|部分|失败)", re.I)
_ST = {"完成": "done", "部分完成": "partial", "部分": "partial", "失败": "failed"}
TAIL_CHARS = 1500            # of a failed check's output, in the follow-up
NOT_DONE = ("check_failed", "check_broken", "check_baseline_failed", "no_changes", "review_issues", "review_failed")
# the merged run's own verdict that no piece can pass on its own check: the review (after its fix round) or ccx
# turned the whole diff down, or nothing changed
HELD = ("check_broken", "no_changes", "review_issues", "review_failed", "main_moved", "changed_outside")
UNVERIFIED = "unverified"
NOT_REDONE = (BASELINE_FAILED, UNVERIFIED)       # not done, and doing the piece again would not change that
# the run stopped for a reason another run would meet again: start nothing more, hand it back to the lead
STOPPED = ("quota", "capacity", "auth", "user_stopped", "env", "timeout", "over_budget", "max_usd", "needs_write", "interrupted",
           "split", "model")

HEAD = ("[ccx merged pieces] The {n} pieces below are independent small tasks, merged into this one run to save "
        "start-up cost. Do them one at a time, in this order, each inside its own files; finish one (its own check "
        "included, when it names one) before starting the next. If a piece cannot be done, say so for that piece and "
        "go on with the others.\n")
PIECE = "\n### Piece {k} of {n} - id: {id}{files}\n{brief}\n{check}"
FINISH = ("ccx runs each piece's check again afterwards, outside your sandbox, and that result counts: run each "
          "piece's own check once when you finish that piece, not a whole test suite. Status: done when every piece "
          "is done, partial when some are not; never failed or blocked because one piece could not be done. Summary: "
          "first one line per piece, `[id] done|partial|failed: what changed` (at most 15 words each), then anything "
          "the lead must know; put questions in open_questions. List what you ran in commands_run and its outcome in "
          "verification.")
FIX = ("[ccx merged pieces] ccx checked each piece after your run. These are not done:\n{failed}\n"
       "Fix only these pieces; keep the other pieces and the rest of your change as they are. Do not start sub-agents. "
       "Finish with the JSON result again, summary beginning with one `[id] done|partial|failed: ...` line per piece "
       "you worked on.")


def settings(cfg: dict) -> dict:
    c = cfg.get("merge") or {}
    out = dict(DEFAULTS)
    out["default"] = c.get("default") is True
    for k in ("max_pieces", "piece_minutes", "total_minutes"):
        try:
            out[k] = max(1, int(c[k])) if k == "max_pieces" else max(0.0, float(c[k]))
        except (KeyError, TypeError, ValueError):
            pass
    return out


def choose(merge_flag, lanes_flag, cfg: dict) -> tuple[bool, str | None]:
    """(merge?, error). An explicit flag wins over the other's config default; both explicit: an error; both from
    config: lanes (the older default), merge stays off."""
    lanes_cfg = int((cfg.get("lanes") or {}).get("default", 0) or 0)
    want = settings(cfg)["default"] if merge_flag is None else bool(merge_flag)
    if not want:
        return False, None
    if lanes_flag:                      # lanes asked for on the command line
        if merge_flag is not None:
            return False, ("--merge and --lanes do not mix: --merge puts small pieces in one run, --lanes keeps a "
                           "run per piece in a few sessions; pick one")
        return False, None
    if lanes_flag is None and lanes_cfg and merge_flag is None:
        return False, None              # both from config: lanes, as before [merge] existed
    return True, None


def _files(t: dict) -> set[str]:
    """The paths a piece declared: `paths` (a list; in a batch plan `files` is the routing rubric's count)."""
    got = t.get("paths")
    if not isinstance(got, list):
        return set()
    return {_norm(f) for f in got if str(f).strip()}


def key(req, t: dict) -> tuple:
    """What pieces must share to run as one: folder, agent, provider, mode, model rung or tier, worktree, namecheck,
    the reviewer named for them."""
    return (str(Path(req.cwd).resolve()), req.to, req.provider, req.mode, req.model, req.effort,
            req.tier if not req.model else None, bool(req.worktree), req.namecheck, req.reviewer, req.from_branch,
            (req.branch_preview or {}).get("base_ref"), (req.branch_preview or {}).get("base_sha"))


def _minutes(t: dict) -> float | None:
    try:
        return float(t["minutes"]) if t.get("minutes") is not None else None
    except (TypeError, ValueError):
        return None


def groups(items: list[tuple], cfg: dict) -> list[list[int]]:
    """items: [(Request, task dict)] in plan order -> groups of indexes, order kept; a piece that may not merge is a
    group of one."""
    s = settings(cfg)
    out: list[list[int]] = []
    open_groups: list[dict] = []
    for i, (req, t) in enumerate(items):
        minutes = _minutes(t)
        if (minutes is None or minutes > s["piece_minutes"] or req.mode != "write" or getattr(req, "resume_run", None)
                or req.task or req.step):
            out.append([i])
            continue
        files = _files(t)
        k = key(req, t)
        for g in open_groups:
            if g["key"] == k and len(g["idx"]) < s["max_pieces"] and g["minutes"] + minutes <= s["total_minutes"] \
                    and not (files and g["files"] & files):
                g["idx"].append(i)
                g["minutes"] += minutes
                g["files"] |= files
                break
        else:
            g = {"key": k, "idx": [i], "minutes": minutes, "files": set(files)}
            open_groups.append(g)
            out.append(g["idx"])
    return out


def piece_ids(reqs: list) -> list[str]:
    """One id per piece, the same in the brief, the record and the results; unique."""
    out: list[str] = []
    for k, r in enumerate(reqs, 1):
        pid = (r.label or "").strip() or f"#{k}"
        while pid in out:
            pid += f"#{k}"
        out.append(pid)
    return out


def _review_of(reqs: list) -> str:
    vals = {str(r.review or "auto") for r in reqs}
    return "on" if "on" in vals else "auto" if "auto" in vals else "off"


_RISK = {None: 0, "low": 0, "visible": 1, "critical": 2}


def _risk_of(reqs: list) -> str | None:
    return max((r.risk for r in reqs), key=lambda x: _RISK.get(x, 0))


def brief(reqs: list, tasks: list[dict]) -> str:
    n = len(reqs)
    parts = [HEAD.format(n=n)]
    for k, (r, t, pid) in enumerate(zip(reqs, tasks, piece_ids(reqs)), 1):
        files = sorted(_files(t))
        parts.append(PIECE.format(k=k, n=n, id=pid, brief=r.brief.strip(),
                                  files=(" (files: " + ", ".join(files) + ")") if files else "",
                                  check=f"Check for this piece: `{plan_check.shown(r)}`\n" if r.check else ""))
    return "".join(parts)


def _label(reqs: list) -> str:
    ids = piece_ids(reqs)
    # an evaluation's pieces (label eval-...) keep the prefix, so ledger.is_eval still leaves the merged run out
    pre = "eval-merge:" if all((r.label or "").startswith("eval-") for r in reqs) else "merge:"
    return pre + "+".join(ids)


def _route(reqs: list) -> dict | None:
    """The comparison flags of the pieces (no_ab, trial, bucket), kept so the ledger still tells; no difficulty: the
    merged run teaches routing nothing about any one piece."""
    keep = {k: v for k in ("no_ab", "trial", "bucket") for v in [(reqs[0].route or {}).get(k)] if v}
    return keep or None


def merged_request(reqs: list, tasks: list[dict]):
    """One Request for the group: the first piece's agent / model / folder, the strictest review, the highest risk,
    no check of its own (the pieces' checks run afterwards), no escalation, no sub-agents, the merged Finish text."""
    # no check of its own, and none of the first piece's reason or origin either (each piece reports its own)
    return dataclasses.replace(reqs[0], brief=brief(reqs, tasks), label=_label(reqs), check=None, escalate=False,
                               check_not_run=None, check_origin=plan_check.FLAG, check_spec=None,
                               allow_subagents=False, parallel=None, review=_review_of(reqs), risk=_risk_of(reqs),
                               route=_route(reqs), task=None, step=None, finish_note=FINISH,
                               budget_usd=None)       # a spending cap is for its own sub-agents: it has none


def self_reported(summary: str | None) -> dict[str, str]:
    """{piece id: done|partial|failed} from the summary's piece lines. The first line for an id wins: the per-piece
    lines come first (FINISH asks so), later notes may mention another piece in passing."""
    out: dict[str, str] = {}
    for m in STATUS_LINE.finditer(summary or ""):
        st = m.group("st")
        out.setdefault(m.group("id").strip().strip("`*_"), _ST.get(st, st.lower()))
    return out


def _piece_files(t: dict, changed: list[str], others: list[dict]) -> list[str] | None:
    declared = _files(t)
    return restrict(changed, declared, [f for x in others for f in _files(x)]) if declared else None


def _summary_lines(p, rec: dict) -> dict[str, tuple[str, bool]]:
    """Keep each line's status and whether it came from plain text. A fix may replace just some of the lines."""
    from . import ledger

    def lines(run: dict):
        reported = self_reported((run.get("result") or {}).get("summary"))
        return {pid: (state, bool(run.get("plain_reply"))) for pid, state in reported.items()}

    said = {}
    if rec.get("review_of"):
        try:
            said = lines(ledger.load_run(p, rec["review_of"]))
        except Exception:  # noqa: BLE001 — the record's own lines still count
            pass
    return {**said, **lines(rec)}


def _judge(x: dict, said: dict[str, tuple[str, bool]]) -> None:
    """A piece's state from its check (when it has one) or its own line. After a check that shows nothing, what its own line says is
    not done stays so."""
    st, plain = said.get(x["id"], (None, False))
    x["said"] = st or x.get("said")
    if plain:
        x["plain_reply"] = True
    if x.get("check"):
        x["ok"] = bool(x["check"]["passed"])
        if x["check"].get("own_files_changed"):
            x["state"] = "check_broken"
            return
        if x["ok"] and shows_nothing(x["check"]):
            x["ok"], x["state"] = False, UNVERIFIED
            if x["said"] in ("partial", "failed"):
                x["state"] = x["said"]
            return
        x["state"] = "done" if x["ok"] else BASELINE_FAILED if only_baseline(x["check"]) else "check_failed"
        return
    x["state"] = UNVERIFIED if plain and st == "done" else st or "unconfirmed"
    x["ok"] = x["state"] == "done"


def _unseen(check: dict, run_id: str) -> str:
    return f"{NOT_COUNTED}{shows_nothing(check)}; nothing shows it is right: look at the files `ccx show {run_id}` names, with `git diff`"


def _own_files(pieces: list[dict]) -> bool:
    """A check changed ccx's own files: start nothing more under what it left there, a person looks first. Another
    check would find them as they are by then, and pass."""
    return any((x.get("check") or {}).get("own_files_changed") for x in pieces)


def _check(checks: Checks, cmd: str, pieces: list[dict]) -> dict:
    """The command's result for a piece. One that does not count holds for every piece with that command: once more, it
    would find ccx's files as they are by then, and pass."""
    return next((x["check"] for x in pieces if x["check_cmd"] == cmd and _own_files([x])), None) or checks(cmd)


def _still_to_do(todo: list[dict], told: dict) -> str:
    """What the follow-up is told of each piece that is not done."""
    lines = []
    for x in todo:
        if x.get("check") and x["check"]["passed"] and x["state"] in ("partial", "failed"):
            said = f"- [{x['id']}] you reported it as {x['state']}; its check `{told.get(x['id']) or x['check_cmd']}` "
            if hides_a_failure(x["check"]):
                what, tail = checkerrors.said(x["check"], TAIL_CHARS)
                lines.append(f"{said}does not count: {x['check'].get('unconfirmed')}. {what}:\n```\n{tail}\n```")
            else:
                lines.append(said + "passed, but shows nothing about it")
        elif x.get("check"):
            what, tail = checkerrors.said(x["check"], TAIL_CHARS)
            lines.append(f"- [{x['id']}] `{told.get(x['id']) or x['check_cmd']}` failed (exit "
                         f"{x['check'].get('exit')}). {what}:\n```\n{tail}\n```")
        elif x["state"] == "unconfirmed":
            lines.append(f"- [{x['id']}] your summary had no line for it: do it if it is not done, then report it")
        else:
            lines.append(f"- [{x['id']}] you reported it as {x['state']}")
    return "\n".join(lines)


def _look_again(p, rec: dict, pieces: list[dict], spun: dict[int, dict], git_held: bool, check_of) -> None:
    """Later runs changed the same folder: a check that passed before is run again, the last result counts."""
    from . import ledger
    for n, x in enumerate(pieces):
        if n not in spun and x.get("check_cmd") and (x["ok"] or x["state"] == UNVERIFIED) and not (git_held or rec.get("git_held")):
            x["check"] = check_of(n, pieces)
            _judge(x, {})
    for n in [n for n in spun if n != max(spun)]:        # so is that of a piece whose own run was not the last one
        own = spun[n]
        if not (own.get("check") or {}).get("passed") or git_held or rec.get("git_held") or _own_files([*pieces, *spun.values()]):
            continue
        again = check_of(n, pieces)
        if again["passed"] and not shows_nothing(again):
            continue
        own.update(check=again)
        if not again["passed"]:
            own["kind"] = "check_broken" if again.get("own_files_changed") else "check_failed"
        with contextlib.suppress(Exception):           # bookkeeping; the results below still say it
            ledger.write_record(p.runs / own["run_id"], {**ledger.load_run(p, own["run_id"]), "check": own["check"], "kind": own.get("kind")})
    for own in [spun[n] for n in spun if n != max(spun)] if git_held or rec.get("git_held") else ():     # it cannot be: what passed was before that
        if (own.get("check") or {}).get("passed"):
            own.pop("check")
            own["check_not_run"] = f"more was done in the same folder after its check, by {spun[max(spun)]['run_id']} too, and git is held there now, so it was not checked again"
            with contextlib.suppress(Exception):
                kept = ledger.load_run(p, own["run_id"])
                kept.pop("check", None)
                ledger.write_record(p.runs / own["run_id"], {**kept, "check_not_run": own["check_not_run"]})


def _write_down(p, rec: dict, first: str, fix_id, pieces: list[dict], merged: dict, baseline_held: bool, not_tested: list) -> None:
    """`pieces` and `merged` in the records of the runs, and the `merge` line of the ledger."""
    import time
    from . import ledger
    rows = []
    for x in pieces:                       # run.json keeps the verdicts, not the checks' output
        row = {k: v for k, v in x.items() if k != "check"}
        if x.get("check"):
            row["check"] = {k: x["check"].get(k) for k in ("cmd", "passed", "exit", *(("reached",) if x["check"].get("reached") else ()))}
            row["check"].update(log_fields(x["check"]))
        rows.append(row)
    lacks = {"pieces_not_tested": not_tested} if not_tested else {}
    if by := next((x["check"]["script_changed"] for x in pieces if x["id"] in not_tested and not misses_the_change(x["check"])), None):
        lacks["pieces_script_changed"] = by
    if not_tested and fix_id:                            # the last run of the job is the one that is shown for it
        with contextlib.suppress(Exception):
            ledger.write_record(p.runs / fix_id, {**ledger.load_run(p, fix_id), **lacks})
    for rid in dict.fromkeys([rec["run_id"], first]):
        try:
            d = ledger.load_run(p, rid)
            d.update(lacks)
            d.update(pieces=rows, merged=merged)
            if baseline_held:
                d["kind"] = BASELINE_FAILED
            d.update({k: rec[k] for k in ("checks", "check_baseline", "check_baselines", "check_baseline_seconds",
                                        "git_config_changed", "git_held", "own_files_longer", "max_usd") if k in rec})
            if rid != rec["run_id"]:
                d["checks_of"] = rec["run_id"]
            ledger.write_record(p.runs / rid, d)
        except Exception:  # noqa: BLE001 — bookkeeping; the results below still say everything
            pass
    try:
        ledger.append_event(p, {"type": "merge", "run_id": first, "last_run": rec["run_id"], "fix_run": fix_id,
                                "ts": time.time(),
                                **({"kind": BASELINE_FAILED} if baseline_held else {}),
                                **({"check_baseline_seconds": rec["check_baseline_seconds"]}
                                   if "check_baseline_seconds" in rec else {}),
                                **({"stopped": merged["stopped"]} if merged.get("stopped") else {}),
                                **({"held": merged["held"]} if merged.get("held") else {}),
                                "pieces": [{"id": x["id"], "ok": x["ok"], "state": x["state"],
                                            "check_passed": (x.get("check") or {}).get("passed"),
                                            "fixed_in": x.get("fixed_in"), "spun_off": x.get("spun_off")}
                                           for x in pieces]})
    except Exception:  # noqa: BLE001
        pass


def _own_run(x: dict, own: dict, rec: dict, ids: list, held, cfg: dict) -> dict:
    """The result of a piece that got a run of its own."""
    from .receipt import compact
    out = compact(own, cfg)
    # `ccx run` keeps exit 0 for a failed check (its old exit code); a piece whose check failed is not done
    out.update(label=x["id"], merged_run=rec["run_id"], merged_with=ids, spun_off=True,
               ok=bool(out.get("ok")) and out.get("kind") not in NOT_DONE and
               out.get("status") in ("done", None) and not held)
    if held and not out.get("kind"):
        out["kind"] = held
    if out["ok"] and shows_nothing(own.get("check") or {}) and evidence(own) is None:
        out.update(ok=False, kind=UNVERIFIED, hint=_unseen(own["check"], own["run_id"]))
    if x.get("fixed_in"):
        out["piece_fix"] = x["fixed_in"]
    return out


def _say_why(out: dict, x: dict, rec: dict, last: dict, *, stop_kind, stop_run: str, held, still, unbegun: str, asked: bool) -> None:
    """A piece that is not done: its kind, and what to do next. `last`: the follow-up, or the merged run itself."""
    if x["state"] == BASELINE_FAILED:
        out["kind"] = BASELINE_FAILED
        out["hint"] = "baseline already fails; no check repair or escalation; fix the baseline before accepting"
        out["recap"] = "check_baseline_failed: baseline already fails; no check repair or escalation"
    elif stop_kind and x["state"] in ("not_run", UNVERIFIED):
        out["kind"] = stop_kind
        out["hint"] = f"the merged run stopped ({stop_kind}); continue with `{' '.join(['ccx resume', stop_run, *jobcost.raised(last)])}`" + (f". {still}" if still else "")
    elif held:
        out["kind"] = held
        out["hint"] = (f"ccx or its review turned down the merged run as a whole ({held}): its pieces are not "
                       f"taken as done; see `ccx show {rec['run_id']}`")
    elif x["state"] == "unconfirmed":
        out["kind"] = "unconfirmed"
        out["hint"] = ("no check and no line of its own in the summary: nothing shows it was done; look at "
                       f"the files `ccx show {rec['run_id']}` names, with `git diff`" + (f"; {unbegun}" if unbegun and not asked else ""))
    elif x["state"] == UNVERIFIED:
        out["kind"] = UNVERIFIED
        if x.get("check"):
            out["hint"] = _unseen(x["check"], rec["run_id"])
    elif _own_files([x]):
        out["kind"], out["hint"] = x["state"], x["check"]["broken"]
    else:
        out["kind"] = x["state"]
        out["hint"] = (f"not done, and {unbegun}. Run this piece again when that is put right" if unbegun else
                       "not done after the merged run and its follow-up") + f"; see `ccx show {rec['run_id']}`"


def finish(rec: dict, reqs: list, tasks: list[dict], p, cfg: dict) -> dict:
    """After the merged run: each piece's check, one follow-up for the pieces not done, a run of its own for each
    still failing; writes `pieces` / `merged` into run.json (the merged run's and, after a review fix round, the
    first one's too), a `merge` ledger event, and returns {"results": [per piece, plan order], "merged": {...}}."""
    from . import ledger
    from .delegate import Request, SessionBusy, run  # noqa: F401
    from .receipt import compact, note_plain_reply
    from .workspace import run_check, run_snapshot
    cwd = Path(rec["cwd"])
    first = rec.get("review_of") or rec["run_id"]       # run() hands back a review fix round's record
    start = rec.get("check_baseline_start")
    check_cfg = cfg.get("check") or {}
    if first != rec["run_id"] and (check_cfg.get("baseline") == "on_fail"
                                   or check_cfg.get("sensitivity", "off") != "off"):
        try:
            start = ledger.load_run(p, first).get("check_baseline_start") or start
        except (OSError, ValueError):
            start = None
    start = start or {"status": "Unknown", "reason": "merged dispatch snapshot unavailable"}
    runs = Path(getattr(p, "runs", "."))
    asked_of: dict = {}                                 # the piece whose check runs

    def from_here(changed: list[str]) -> dict[str, str]:
        """{the name as seen from the run's folder, as a piece's own paths are: the one git gives}"""
        top, folder = Path(run_snapshot(p, rec)["repo"]).resolve(), cwd.resolve()
        return {os.path.relpath(top / f, folder): f for f in changed}

    def its_own(changed: list[str]) -> list[str]:
        """Of the changed files, those of that piece: what its check is asked to test. None when it named no files."""
        here, others = from_here(changed), [f for n, t in enumerate(tasks) if n != asked_of["n"] for f in _files(t)]
        return [here[f] for f in restrict(list(here), sorted(_files(tasks[asked_of["n"]])), others)]

    def check_of(n: int, before: list[dict]) -> dict:
        asked_of["n"] = n
        return _check(checks, reqs[n].check, before)

    checks = Checks(cfg, cwd, runs / rec["run_id"], rec, run_check, enabled=True,
                    start=start, mark_attempt=False, reach=lambda: check_reach.before(checks, cwd, run_snapshot(p, rec), its_own),
                    script=lambda cmd: check_script.before(checks, cmd, cwd, run_snapshot(p, rec), "\n".join(r.brief for r in reqs)))
    base = compact(rec)
    kind = rec.get("kind")
    ids = piece_ids(reqs)
    said = _summary_lines(p, rec)
    pieces: list[dict] = []
    for n, (r, t, pid) in enumerate(zip(reqs, tasks, ids)):
        x = {"id": pid, "paths": sorted(_files(t)) or None, "check_cmd": r.check}
        if r.check and not rec.get("git_held"):
            x["check"] = check_of(n, pieces)
        _judge(x, said)
        pieces.append(x)
    # how the group ends when no piece can be judged done on its own: the run's own verdict holds for every piece
    git_held = bool(rec.get("git_held"))                 # #1656: no git and no run there now, and no piece is done
    held = "env" if git_held else kind if kind in HELD else None      # the review or ccx said no to the whole diff
    stop_kind = kind if kind in STOPPED else None        # stopped: another run would meet the same wall
    stop_run = rec["run_id"]
    if rec.get("result") is None and not stop_kind and not held:
        stop_kind = kind or "error"                      # it ended without a result: nothing was reported done
    fix_id, fix_runs, fix, no_net = None, [], None, None      # no_net: the later run that met a computer without a network
    still = None                                      # which agent of these runs is at work after its run was over
    no_more = None                                    # why nothing more was started for what is not done
    began = [rec]                                     # the runs of this group so far

    def later(req):
        """One more run for this group; None when it was not started. What the group has done stays."""
        nonlocal no_net, no_more, stop_kind, stop_run, still
        still = outlived.once_over(lambda: next(filter(None, map(outlived.itself_since, began)), None))
        # An unfinished review can leave the writer's kind intact. A stop can also arrive after its last write.
        for parent in (rec, fix):
            if parent and (parent.get("stop_requested") or (runs / parent["run_id"] / "stop.request").exists()):
                stop_kind, stop_run = "user_stopped", parent["run_id"]
                return None
        if no_more := still:                              # two of them would edit the same files (#2148)
            return None
        try:
            got = run(req, p)
        except (diskroom.NotStarted, NoRungLeft, SessionBusy, LimitWrong) as e:
            no_more = str(e)
            return None
        began.append(got)
        if got.get("offline"):
            no_net, no_more = got["run_id"], f"{got['offline']} ({got['run_id']})"
        return got

    todo = [] if _own_files(pieces) else [x for x in pieces if not x["ok"] and x["state"] not in NOT_REDONE]
    told = {x["id"]: plan_check.shown(r) for x, r in zip(pieces, reqs)}      # a plan's check in words (plan_check)
    if todo and not (stop_kind or held) and rec.get("session_id"):
        try:
            fix = later(Request(to=rec["to"], brief=FIX.format(failed=_still_to_do(todo, told)), resume_run=rec["run_id"],
                                caller=reqs[0].caller, cwd=cwd, check=None, escalate=False, allow_subagents=False,
                                review=_review_of(reqs), risk=_risk_of(reqs), fallback=False, label=rec.get("label") or "",
                                progress=reqs[0].progress, merge_of=first, finish_note=FINISH))
        except jobcost.JobSpent as e:           # what is done stands; only the follow-up does not start
            stop_kind, rec["max_usd"] = "max_usd", {**e.hit, "stopped_before": "fix round"}
    if fix:
        fix_id = fix["run_id"]
        if names := fix.get("git_config_changed"):       # #1656: `base` was made before the follow-up ran
            gitconfig.note(base, sorted({*names, *(base.get("git_config_changed") or [])}), fix.get("git_held"))
        remotemain.note(base, fix)
        git_held = bool(fix.get("git_held"))
        if git_held:                          # the group's receipt and record say it too, whoever caused it
            rec["git_held"] = fix["git_held"]
        fix_runs = list(dict.fromkeys([fix.get("review_of") or fix_id, fix_id]))
        fkind = fix.get("kind")
        if fkind in STOPPED or fix.get("result") is None:
            stop_kind, stop_run = fkind or "error", fix_id
        elif fkind in HELD:
            held = fkind
        held = "env" if git_held else held
        fsaid = _summary_lines(p, fix)
        for x in todo:
            x["fixed_in"] = fix_id
            if x.get("check_cmd"):
                if not (git_held or rec.get("git_held")):
                    x["check"] = check_of(pieces.index(x), pieces)
                _judge(x, fsaid)
            else:
                # its line in the follow-up, else what it said before (a failed / partial stays that)
                _judge(x, fsaid if x["id"] in fsaid else said)
    spun: dict[int, dict] = {}
    for n, (x, r) in enumerate(zip(pieces, reqs)):
        if (x["ok"] or stop_kind or held or no_more or git_held or rec.get("git_held") or _own_files([*pieces, *spun.values()])
                or x["state"] in ("unconfirmed", *NOT_REDONE)):
            continue                       # unconfirmed: no sign it failed; redoing it could undo good work
        # a run of its own, in the folder the merged run worked in (a worktree stays that worktree), with the
        # piece's own settings and ladder; the follow-up above was its one shared chance
        own = later(dataclasses.replace(r, cwd=cwd, worktree=False, from_branch=None, resume_run=None, merge_of=first,
                                        reviewer_kept=True))      # named for this work: gone by now, its review says so
        if own is None:
            break
        x["spun_off"] = own["run_id"]
        spun[n] = own
        git_held = bool(own.get("git_held"))
        if git_held:
            rec["git_held"] = own["git_held"]
    if fix_id or spun:
        _look_again(p, rec, pieces, spun, git_held, check_of)
    if rec.get("git_held") and not base.get("git_held"):                # a check or a later run
        gitconfig.note(base, rec.get("git_config_changed"), rec["git_held"])
    if git_held or rec.get("git_held"):
        held = "env"
    seen = assess(fix or rec)["review"] == "passed"           # of the whole diff, so of each piece in it
    for x in pieces:
        if held:
            x["ok"], x["state"] = False, held
        elif stop_kind and x["state"] == UNVERIFIED and x.get("plain_reply"):
            continue  # keep both the provisional state and the stop, even if a review came back as it stopped
        elif x["state"] == UNVERIFIED and seen:
            x["ok"], x["state"] = True, "done"
        elif stop_kind and not x["ok"]:
            x["state"] = "not_run"
    changed = list(base.get("files_changed") or [])
    declared = set().union(*[_files(t) for t in tasks]) if tasks else set()
    unsaid = from_here(base["changed_not_said"]) if base.get("changed_not_said") else {}
    unattributed = [f for f, name in [*((f, f) for f in changed), *((f, here) for here, f in unsaid.items())]
                    if declared and not _under(_norm(name), declared)]
    merged = {"pieces": ids, "first_run": first, "fix_run": fix_id, "fix_runs": fix_runs,
              "spun_off": {pieces[n]["id"]: v["run_id"] for n, v in spun.items()},
              **({"unattributed": unattributed} if unattributed else {}),
              **({"changed_not_said_more": base["changed_not_said_more"]} if unsaid and base.get("changed_not_said_more") else {}),
              **({"stopped": stop_kind, "stopped_run": stop_run} if stop_kind else {}),
              **({"held": held} if held else {})}
    baseline_held = (not (stop_kind or held) and any(x["state"] == BASELINE_FAILED for x in pieces)
                     and all(x["ok"] or x["state"] == BASELINE_FAILED for x in pieces))
    not_tested = [x["id"] for x in pieces if unproven(x.get("check")) and not x.get("spun_off")]       # one with a run of its own: that says it
    _write_down(p, rec, first, fix_id, pieces, merged, baseline_held, not_tested)
    results = []
    unbegun = f"nothing more was started for it: {no_more}" if no_more else ""
    asked = fix_id and no_net != fix_id         # the follow-up asked for what nobody had reported; no run of its own does
    for n, (x, t, r) in enumerate(zip(pieces, tasks, reqs)):
        if n in spun:
            results.append(_own_run(x, spun[n], rec, ids, held, cfg))
            continue
        out = dict(base)
        files = _piece_files(t, changed, [x for x in tasks if x is not t])
        out.update(label=x["id"], ok=x["ok"], piece_state=x["state"], merged_run=rec["run_id"], merged_with=ids,
                   files_changed=files if files is not None else changed, status=x["state"])
        if files is not None and unsaid:         # each piece names its own
            out["changed_not_said"] = [unsaid[x] for x in _piece_files(t, list(unsaid), [x for x in tasks if x is not t])]
            out.pop("changed_not_said_more", None)         # not known whose those are: `merged` has the number
            if not out["changed_not_said"]:
                del out["changed_not_said"]
        if files is None:
            out["files_note"] = "this piece declared no paths: these are the whole merged run's files"
        out.pop("check", None)
        out.pop("check_not_run", None)
        if r.check_not_run:                  # a check from the plan that ccx did not run: this piece is not verified
            out["check_not_run"] = r.check_not_run
        out.pop("kind", None)
        out.pop("hint", None)
        # #1134: a piece has no run record of its own, and the merged run's assessment describes another check and
        # the whole run: none here (its headline reads its own fields, as before); a spun-off piece has its run's
        out.pop("assessment", None)
        if x.get("check"):
            c = x["check"]
            out["check"] = {"cmd": c["cmd"], "passed": c["passed"], "exit": c["exit"],
                            **{k: c[k] for k in ("weak", "note", "reached", "reached_why") if c.get(k) and (c.get("reached") or c.get("script_changed"))}}
            if unproven(c) and not held:                 # held: the review said no to all of it
                out["needs_lead"] = "; ".join(filter(None, (out.get("needs_lead"), "not_tested: " + what_it_lacks({"check": c}, fix_id or rec["run_id"]) + " (that accepts all pieces of this run)")))
            out["check"].update(log_fields(c))
            if x["check_cmd"] in checks.baselines:
                out["check_baseline"] = checks.baselines[x["check_cmd"]]
        if not x["ok"]:
            _say_why(out, x, rec, fix or rec, stop_kind=stop_kind, stop_run=stop_run, held=held, still=still, unbegun=unbegun, asked=asked)
        if out.get("plain_reply") or x.get("plain_reply"):
            note_plain_reply(out)
        if x.get("fixed_in"):
            out["piece_fix"] = x["fixed_in"]
        results.append(out)
    return {"results": results, "merged": {"run_id": rec["run_id"], **merged}, "offline": no_net}

