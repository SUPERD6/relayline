"""What waits for the person: whether a finished run asks something of them and which buttons answer it, and how many such
runs there are (the line a session starts with). The web page and `ccx mem delta` both ask here. Reads only."""
from __future__ import annotations

import time
from pathlib import Path

from . import holds, images, jobcost, leadview, ledger, livecap, notin, owed, own_files, wholejob
from .assessment import asks, files_before, late_problems, open_issues, review_of, review_shown
from .config import Paths
from .ledger import is_eval
from .pagebuttons import _btn, _diff_cmd
from .receipt import clock
from .runroot import capped_piece, project_root
from .viewdata import INTERNAL, STALE_MIN, is_scratch, said, scratch_roots
from .viewreader import Reader


def is_test(rec: dict, roots: list[Path]) -> bool:
    """A run that was a test, an evaluation, a probe or a dismissed leftover: nobody waits on it."""
    return bool(is_eval({**rec, "no_ab": (rec.get("route") or {}).get("no_ab")}) or is_scratch(rec.get("cwd"), roots))


LEAD_FIXES = ("Run {rid} did not pass its independent review: check each [must] item in "
              "`ccx show {rid}` (review.issues) against the diff, fix the real ones yourself and drop the wrong ones, "
              "then `ccx verify {rid} --ok 1|0`.")


def _names(left: dict | None) -> str:
    """The files that were not in a review (assessment.files_before)."""
    files = [str(f) for f in (left or {}).get("files") or []]
    return ", ".join(files[:5]) + (" ..." if len(files) > 5 or (left or {}).get("more") else "") or "?"


def _who_rung(rung: str | None) -> str:
    if not rung:
        return ""
    bits = str(rung).split(":")
    return " · ".join(b for b in bits[:2] if b)


def late_issues(rec: dict, verdict: dict | None) -> dict | None:
    """assessment.late_problems: the person is told, also when they had accepted the work before."""
    if not late_problems(rec, verdict):
        return None
    review = rec["review"]
    judged = any(isinstance(v, dict) and v.get("ok") is not None for v in (rec.get("verdict"), verdict))
    rid, issues = rec["run_id"], [said(x) for x in review.get("issues") or []]
    found = "; ".join(issues)[:300]
    return {"kind": "decide", "what": "a_late_issues", "issues": issues,
            "why": ["w_late_issues_accepted" if judged else "w_late_issues",
                    {"by": _who_rung(review.get("by")), "s": rec["fix_round_not_started"]}],
            "buttons": [_btn("b_see", f"ccx show {rid} --full"),
                        _btn("b_one_more", ["ccx", "resume", rid, "A later review finds: " + found], "primary"),
                        _btn("b_accept_anyway", ["ccx", "verify", rid, "--ok", "1", "--note",
                                                 "review overruled: the person accepted it"], "good"),
                        _btn("b_myself", ["ccx", "verify", rid, "--ok", "0", "--reason", "wrong", "--note",
                                          "handled by hand"])]}


def _act(rec: dict, verdict: dict | None, now: float, beat: float | None,
         runs: Path | None = None) -> dict | None:
    """What the person is asked to do about this run, or None. kind: decide (red) | review (amber). `runs`: where the runs
    are, for one judged right that is not in the project yet."""
    act = _asks(rec, verdict, now, beat) or (_waits(rec, verdict, runs) if runs else None)
    came = rec.get("went_on")
    if act and isinstance(came, dict):               # nobody was there when it went on: ccx/standby.py
        act["went_on"] = ["w_went_on", {"when": clock(came.get("at")), "times": came.get("n") or 1}]
    more = jobcost.raised(rec) if act and rec.get("state") != "running" else None
    if more:                                         # the job has used up its cap: going on needs a higher one
        for i, b in enumerate(act["buttons"]):
            argv = b.get("argv") or []
            if "{usd}" in argv and more[0] == "--max-usd":
                if "--max-usd" in argv:
                    b["usd"] = more[1]                   # what the form starts with
                else:
                    act["buttons"][i] = _btn(b["label"], [*argv, *more], b["style"])
            elif argv[:3] == ["ccx", "resume", rec["run_id"]] and not {"--max-usd", "--max-tokens"} & {*argv}:
                act["buttons"][i] = _btn(b["label"], [*argv, *more], b["style"])
    return act


def accept_btn(name: str, project: Path) -> dict:
    """The one button that puts the change of a piece, or of a run in a copy of its own, into the project (ccx/accept.py)."""
    return {**_btn("b_q_merge", ["ccx", "q", "accept", name, "--cwd", str(project)], "primary"), "note": "act_merge_note"}


def _waits(rec: dict, verdict: dict | None, runs: Path) -> dict | None:
    project = notin.waits(runs / rec["run_id"], rec, verdict)
    return not_in(rec, runs, accept_btn(rec["run_id"], project)) if project else None


def not_in(rec: dict, runs: Path, accept: dict) -> dict:
    """Judged right, but its change is still only in its own copy: `accept` is the button that puts it in."""
    tried = notin.last_try(runs / rec["run_id"])
    why = tried.get("why") or tried.get("result")
    files = ", ".join(str(x) for x in (tried.get("conflicts") or [])[:5])
    return {"kind": "review", "what": "a_not_in", "why": ["w_not_in_tried", {"s": f"{why}: {files}" if files else str(why)}]
            if why else ["w_not_in", {}],
            "buttons": [accept, _btn("b_leave_out", ["ccx", "verify", rec["run_id"], "--dismiss"]),
                        _btn("b_see_change", _diff_cmd(rec))]}


def _used_up(cap: dict) -> list:
    """What was spent and which cap that reached, for the page."""
    if day := cap.get("day"):
        if day.get("unreadable"):
            return ["w_day_unreadable", {"runs": ", ".join(day["unreadable"])}]
        return ["w_day_money", {"cap": f"{day.get('setting') or 'daily_usd'} = {day.get('daily_usd')}"}]
    return ["w_max_usd", {"used": livecap.amount(cap, "spent", ",.2f"), "cap": livecap.amount(cap)} if {"cap", "spent"} <= {*cap}
            else {"used": "?", "cap": "?"}]


def _found(rid: str, review: dict, show: dict, left: str | None = None) -> dict:
    """What a review found and nobody has settled: `review` of this run, or (`left`) of an earlier run of the same work."""
    found = [said(x) for x in review.get("issues") or []]
    issues = "; ".join(found)[:300]
    return {"kind": "decide", "what": "a_review_open" if left else "a_review_failed",
            "why": ["w_review_open" if left else "w_review_failed", {"by": _who_rung(review.get("by")), **({"rid": left} if left else {})}],
            "issues": found,
            # the same rule as the run's hint and the agent-delegate skill: the lead checks each [must] against
            # the diff and fixes the real ones itself (a message to paste to the lead, copy only); another round
            # is the secondary choice, as it costs a run. The person may also overrule the review: an ok verdict
            # with a note saying so (ccx verify), which starts nothing
            "buttons": [show, _btn("b_lead_fixes", LEAD_FIXES.format(rid=rid), "primary", prose=True),
                        _btn("b_one_more", ["ccx", "resume", rid, "The review still finds: " + issues]),
                        _btn("b_accept_anyway", ["ccx", "verify", rid, "--ok", "1", "--note",
                                                 "review overruled: the person accepted it"], "good"),
                        _btn("b_myself", ["ccx", "verify", rid, "--ok", "0", "--reason", "wrong", "--note",
                                          "handled by hand"])]}


def answer_line(rec: dict) -> str:
    """What the person types to answer the question of a run (assessment.asks), the answer in FILE, with a higher cap when its job has used up the one it had."""
    return " ".join([f'ccx resume {rec["run_id"]} --brief-file FILE', *raised_cap(rec)])


def raised_cap(rec: dict) -> list[str]:
    """The option with a higher cap that going on needs, when the job has used up the one it had."""
    try:
        return jobcost.raised(rec)
    except (TypeError, ValueError, AttributeError, OverflowError):              # a damaged record
        return []


def _asks(rec: dict, verdict: dict | None, now: float, beat: float | None) -> dict | None:
    act = _actions(rec, verdict, now, beat)
    if act and images.attached(rec):
        # The page cannot select local files. Keep decisions, but no runnable or copyable text-only retry.
        for i, button in enumerate(act["buttons"]):
            if button.get("cmd", "").startswith("ccx resume "):
                act["buttons"][i] = _btn(button["label"], images.manual(rec), button["style"], prose=True)
    return act


def _actions(rec: dict, verdict: dict | None, now: float, beat: float | None) -> dict | None:
    rid = rec["run_id"]
    res = rec.get("result") or {}
    kind = rec.get("kind")
    show = _btn("b_see", f"ccx show {rid} --full")
    if rec.get("state") == "running":
        if beat and now - beat > STALE_MIN * 60:
            return {"kind": "decide", "what": "a_stale", "why": ["w_stale", {"m": int((now - beat) // 60)}],
                    "buttons": [show, _btn("b_stop", ["ccx", "stop", rid], "bad")]}
        return None
    if late := late_issues(rec, verdict):
        return late
    if verdict is not None or (rec.get("verdict") or {}).get("ok") is not None or rec.get("dismissed"):
        return None                                  # judged (by the person, the lead or ccx's soft verdict), dismissed
    from . import gitconfig
    unkept = gitconfig.not_kept(rec)                 # there is no hold to let go
    if rec.get("git_held") and (kind == "env" or unkept):       # #1656: only a person at a terminal can say ok
        ok = _btn("b_git_ok", "ccx held --kind git --ok", "primary")
        if rec["git_held"][:1] == [gitconfig.NOT_READ]:
            return {"kind": "decide", "what": "a_git_held_unread", "why": ["w_git_held_unread", {"rid": rid}],
                    "buttons": [show, _btn("b_git_which", "ccx held"), ok]}
        keys = rec["git_held"][1:] if unkept else rec["git_held"]
        return {"kind": "decide", "what": "a_git_held",
                "why": ["w_git_held_unkept" if unkept else "w_git_held", {"keys": ", ".join(keys[:10]), "rid": rid}],
                "buttons": [show] if unkept else [show, ok]}
    if kind == "needs_write":
        buttons = [show]
        if not images.attached(rec):
            buttons.append(_btn("b_allow_write",
                                ["ccx", "run", "--mode", "write", "--cwd", rec.get("cwd") or ".",
                                 f"Make the changes run {rid} listed as needed (see ccx show {rid})"], "primary"))
        buttons.append(_btn("b_not_needed", ["ccx", "verify", rid, "--ok", "0", "--reason", "other", "--note",
                                            "not needed"]))
        why = "w_needs_write_images" if images.attached(rec) else "w_needs_write"
        return {"kind": "decide", "what": "a_needs_write", "why": [why, {}], "buttons": buttons}
    if kind == "review_failed":
        return _found(rid, rec.get("review") or {}, show)
    if kind == "main_moved" and not rec["remote_main"].get("not_kept"):
        if any(h["run_id"] == rid for h in holds.holds("main") if h.get("run_id")):
            return None                              # the hold is on the list itself (waiting.py)
        was = rec.get("main_moved_from") or "ok"             # the person looked: what the run itself asks for is left
        was = "review_failed" if was == "review_issues" else was          # no fix round follows by itself now
        return _asks({**rec, "kind": was, "ok": True, "error": None}, verdict, now, beat)
    if kind == "main_moved":
        moved = [x["branch"] for x in rec["remote_main"]["moved"] if x["here"]]
        return {"kind": "decide", "what": "a_main_moved", "why": ["w_main_moved", {"branches": said(", ".join(moved))}], "buttons": [show]}
    if kind == "check_broken":                       # the command tested nothing: fix the check, not the code
        c = rec.get("check") or {}
        if c.get("own_files_changed"):
            ok, *then = own_files.accept_with(rec)
            why = {"files": ", ".join(c["own_files_changed"]), "ok": ok, **({"then": then[0]} if then else {})}
            text = "w_own_files" + ("_q" if then else "")
            if c.get("cmd"):
                why["cmd"] = said(c["cmd"])
            else:                                    # it was the page of `ccx walk`: there is no check to run again
                text += "_page"
            return {"kind": "decide", "what": "a_own_files", "buttons": [show], "why": [text, why]}
        return {"kind": "decide", "what": "a_check_broken", "why": ["w_check_broken", {"cmd": said(c.get("cmd")),
                                                                                         "why": said(c.get("broken"))}],
                "buttons": [show, _btn("b_new_check", f'ccx resume {rid} --brief-file FILE --check "..."', "primary")]}
    if kind == "no_changes":                         # said done/partial, changed nothing: met already, or not done
        return {"kind": "decide", "what": "a_no_changes", "why": ["w_no_changes", {}],
                "buttons": [show, _btn("b_make_change", ["ccx", "resume", rid, "nothing was changed: make the change"],
                                       "primary"),
                            _btn("b_already_met", ["ccx", "verify", rid, "--ok", "1", "--note",
                                                   "the task was already met"])]}
    if (asked := asks(rec)) and not leadview.waits_for_the_person(rec):          # it goes on with the answer, not when told to try again
        return {"kind": "decide", "what": "a_asks", "why": ["w_asks", {"s": said(" ".join(asked))}],
                "buttons": [_btn("b_answer", answer_line(rec), "primary"), show]}
    cap = rec.get("max_usd") if isinstance(rec.get("max_usd"), dict) else {}
    if cap and (queue := capped_piece(rec)):         # goes on in its queue; copied, since its folder may not be known
        more = jobcost.raised(rec) or ["--max-usd", "N"]
        return {"kind": "decide", "what": "a_over_budget", "why": _used_up(cap),
                "buttons": [show, _btn("b_resume" if cap.get("day") else "b_more_budget",
                                       queue + ("" if cap.get("day") else f" --max-usd {more[1]}"), "primary")]}
    if kind == "check_failed":
        c = rec.get("check") or {}
        return {"kind": "decide", "what": "a_check_failed", "why": ["w_check_failed", {"cmd": said(c.get("cmd")),
                                                                                         "exit": c.get("exit")}],
                "buttons": [show, _btn("b_fix_check", ["ccx", "resume", rid, "the check fails: fix it"], "primary")]}
    if kind in ("quota", "capacity", "timeout"):
        ra = ((rec.get("attempts") or [{}])[-1]).get("retry_after")
        # a stalled run (run.stall_minutes, #339) is kept as kind "timeout": named as what stopped it (#343)
        name = "stalled" if kind == "timeout" and rec.get("stalled") else kind
        if images.attached(rec):
            return {"kind": "decide", "what": "a_" + name,
                    "why": ["w_image_retry", {"cmd": images.command(rec), "at": ra or ""}], "buttons": [show]}
        on = rec["go_on"].get("at") if isinstance(rec.get("go_on"), dict) else None
        if ledger.is_finite_num(on) and now < on + 3600:           # past that something kept it from going on
            return {"kind": "decide", "what": "a_" + name, "why": ["w_goes_on", {"when": clock(on)}], "alone": True,
                    "buttons": [show, _btn("b_stop", ["ccx", "stop", rid], "bad")]}
        return {"kind": "decide", "what": "a_" + name,
                "why": ["w_" + name, {"at": ra}],
                "buttons": [_btn("b_resume", ["ccx", "resume", rid], "primary"), show]}
    if kind in ("over_budget", "max_usd"):
        if cap.get("day"):                           # today's money of an account billed per token (ccx/daymoney.py)
            return {"kind": "decide", "what": "a_over_budget", "why": _used_up(cap),
                    "buttons": [_btn("b_resume", ["ccx", "resume", rid], "primary"), show]}
        if cap.get("unit") == "tokens" and isinstance(cap.get("cap"), int):        # as many again on top; no form for a number
            used = cap["spent"] if isinstance(cap.get("spent"), int) else cap["cap"]
            return {"kind": "decide", "what": "a_over_budget", "why": _used_up(cap), "buttons": [show, _btn(
                "b_resume", ["ccx", "resume", rid, "--max-tokens", str(max(used, cap["cap"]) + cap["cap"])], "primary")]}
        return {"kind": "decide", "what": "a_over_budget", "why": _used_up(cap) if kind == "max_usd" else ["w_over_budget", {}], "buttons": [show, _btn(
            "b_more_budget", ["ccx", "resume", rid, "--budget" if kind == "over_budget" else "--max-usd", "{usd}"], "primary")]}
    if rec.get("auth_problem"):
        return {"kind": "decide", "what": "a_auth", "why": ["w_auth", {"agent": rec.get("to")}],
                "buttons": [_btn("b_login", f"{rec.get('to')} login", "primary")]}
    if kind == "env":
        # the machine, not the task (envfail.env_failure): trying again meets the same wall, so no "Try again";
        # the fix (envfail.env_hint's, in the page's language) says what to do, doctor checks the setup (copy only,
        # not run from the page), and ccx resume continues once it is fixed
        agent = rec.get("to") or ""
        err = rec.get("env_error") or ""
        if not err:                                  # no reason kept: the exit code, else no empty brackets
            ex = ((rec.get("attempts") or [{}])[-1]).get("exit")
            err = f"exit {ex}" if ex not in (None, "") else ""
        why = (("w_env_codex" if agent == "codex" else "w_env") if err else
               ("w_env_codex_noerr" if agent == "codex" else "w_env_noerr"))
        from .envfail import CANNOT_READ, disk_full, env_cause
        if disk_full(err):
            why = "w_env_disk"
        elif rec.get("offline"):
            why = "w_env_offline"
        elif err.startswith(CANNOT_READ):
            why = "w_env_newer"
        elif env_cause(err, agent):                   # Codex's sandbox UAC prompt cancelled: named as the hint names it
            why = "w_env_codex_uac"
        if images.attached(rec):
            return {"kind": "decide", "what": "a_env",
                    "why": ["w_image_env", {"cmd": images.command(rec, fixed=True), "err": said(err)}],
                    "buttons": [show, _btn("b_doctor", "ccx doctor", "primary")]}
        return {"kind": "decide", "what": "a_env_newer" if why == "w_env_newer" else "a_env",
                "why": [why, {"agent": agent, "err": said(err), "rid": rid}],
                "buttons": [show, _btn("b_doctor", "ccx doctor", "primary")]}
    if words := leadview.waits_for_the_person(rec):
        return {"kind": "decide", "what": "a_look", "why": ["w_look", {"s": words}], "buttons": [show]}
    if not rec.get("ok") or res.get("status") in ("failed", "blocked"):
        return {"kind": "decide", "what": "a_failed", "why": ["w_failed", {}],
                "buttons": [show, _btn("b_retry", ["ccx", "resume", rid, "Try again: " + said(res.get("summary") or rec.get("error"))[:200]], "primary")]}
    if res.get("status") in ("done", "partial"):
        # P0-8: its check passed only on tests the sub-agent wrote or changed: say so where the person decides
        if left := open_issues(rec):
            return _found(rid, left, show, str(left.get("run")))
        review = review_of(rec)
        seen = review_shown(review)
        waits = str(review.get("error") or "").removeprefix("not reviewed yet: ")
        why = (["w_owed_by_hand" if owed.left_to_you(rec) else "w_owed", {"s": waits}] if seen == "owed" else
               ["w_mutual", {}] if seen == "mutual" else ["w_part", {"files": _names(files_before(rec))}] if seen == "part" else
               ["w_self_checked", {}] if kind == "ok_self_checked" else None)
        ok = _btn("b_ok", ["ccx", "verify", rid, "--ok", "1"], "good")
        # a run in a copy of its own: accepting it is putting it into the project. A piece of a queue has its own order
        apart = None if str(rec.get("label") or "").startswith("q:") or rec.get("main_moved_from") else notin.project_of(rec)
        # done in part, or not reviewed yet: it goes in only after the person's own yes, so that one comes first
        land = [accept_btn(rid, apart)] if apart and res["status"] == "done" and seen != "owed" else []
        return {"kind": "review", "what": "a_review", "why": why,
                "reasons": True,
                "buttons": [*(land or [ok]),
                            _btn("b_bad", ["ccx", "verify", rid, "--ok", "0", "--reason", "{reason}", "--note",
                                           "{note}"], "bad"),
                            *([{**ok, "style": ""}] if land else []), _btn("b_see_change", _diff_cmd(rec))]}
    return None


def _decided(rec: dict, row: dict | None) -> bool:
    """Accepted or rejected by the person or the lead: not ccx's probable verdict, and not two that disagree."""
    said = {v["ok"] for v in (rec.get("verdict"), row)
            if isinstance(v, dict) and type(v.get("ok")) is bool and not v.get("soft")}
    return len(said) == 1


def _moved_on(open_ids: list, recs: dict, verdicts: dict, scratch: list, runs: Path) -> set:
    """Run ids that a later run of the same work was accepted or rejected for: nobody waits on them any more
    (#1195). "The same work" and "later" are the workbench's rule (workbench_history.same_work), over the runs the
    workbench would show; a run that rule cannot place keeps waiting, and so does one judged right that a later one does
    not speak for (notin.kept). No git, no writes."""
    from . import workbench_history
    from .workspace import worktree_repo
    # Resolving folders is what costs (this runs at every session start): do it only where the records' own links
    # join a waiting run to a judged one. These links are wider than the rule's, so nothing it would join is lost.
    links: dict = {}
    for rid, rec in recs.items():
        keys = [x for x in (rec.get("resumed_from"), rec.get("review_of")) if x and isinstance(x, str)]
        if rec.get("task") and rec.get("step"):
            keys.append((str(rec["task"]), str(rec["step"])))
        for key in keys:
            links.setdefault(rid, []).append(key)
            links.setdefault(key, []).append(rid)

    def reached(start):
        seen, todo = set(), list(start)
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x)
                todo += links.get(x, ())
        return seen

    decided = {rid for rid, rec in recs.items() if _decided(rec, verdicts.get(rid))}
    near = reached(open_ids) & reached(decided)
    observed, roots = {}, {}
    for rid, rec in recs.items():
        cwd = rec.get("cwd")
        if rid not in near or rec.get("run_id") != rid or rec.get("dismissed") \
                or not isinstance(cwd, str) or not Path(cwd).is_absolute():
            continue
        try:
            if cwd not in roots:
                # a ccx worktree counts as its repository, so a redo done in one is still seen
                roots[cwd] = None if is_scratch(worktree_repo(cwd) or cwd, scratch) else project_root(cwd)
        except (OSError, ValueError, RuntimeError):
            continue
        if roots[cwd] and not is_eval({**rec, "no_ab": (rec.get("route") or {}).get("no_ab")}):
            observed[rid] = roots[cwd], rec
    _, groups = workbench_history.same_work(observed)
    return {rid for group, latest in groups for rid in group
            if (not notin.kept(runs, recs, rid, group, latest) if notin.waits(runs / rid, recs[rid])
                else rid != latest and latest in decided)}


def git_stop(rec: dict) -> bool:
    """Did this run end because git settings wait for the person (`ccx held`, ccx/waiting.py)?"""
    return bool(rec.get("git_held")) and rec.get("kind") == "env"


def waiting(p: Paths, days: float = 7, rd: Reader | None = None) -> int:
    """How many recent runs wait for the person (for the session-start line)."""
    return len(waiting_runs(p, days, rd))


def waiting_runs(p: Paths, days: float = 7, rd: Reader | None = None) -> dict[str, bool]:
    """The recent runs that wait for the person: {id: git_stop}, evaluation runs left out, and runs a
    later, judged run of the same work replaced. Reads run records and the ledger; only where a waiting run is linked
    to a judged one does it also find their project roots and read `.git` files. Starts no git process. In a hook,
    the loops check the hook's deadline and a share given with `hookbudget.within` (#1746)."""
    from .hookbudget import check
    now = time.time()
    once, rd = rd is None, rd or Reader(p)
    files, stamps = [], []
    for f in p.runs.glob("*/run.json"):
        check()
        try:
            st = f.stat()
        except OSError:
            continue
        if st.st_mtime >= now - days * 86400:
            files.append(f)
            stamps.append((str(f), st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns))
    try:
        st = p.ledger.stat()
        book = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
    except OSError:
        book = None
    book = (book, ledger.side_stamp(p))              # #1679: a row kept in a side file changes the count too
    key = (days, book, tuple(sorted(stamps)))
    if rd._waiting and rd._waiting[0] == key:
        return rd._waiting[1]
    check()
    verdicts = ledger.read_verdicts(p) if once else ledger.last_verdicts(rd.ledger_rows())
    scratch = scratch_roots(p)
    recs, ended, open_ = {}, [], []
    for f in files:
        check()
        rec = rd.json_file(f)
        if not isinstance(rec, dict) or rec.get("ephemeral") or str(rec.get("label") or "").startswith(INTERNAL):
            continue
        recs[f.parent.name] = rec                    # a redo may still be running, or be judged: see _moved_on
        if is_test(rec, scratch):
            continue                                 # an evaluation, test or dismissed run: nobody waits on it
        if rec.get("state") == "running" or not rec.get("run_id"):
            continue
        ended.append(f.parent.name)
    earlier = wholejob.Earlier(p, recs)
    for rid in ended:
        check()
        act = _act(earlier(recs[rid]), verdicts.get(recs[rid]["run_id"]), now, None, p.runs)
        if act and not act.get("alone"):
            open_.append(rid)
    check()
    gone = _moved_on(open_, recs, verdicts, scratch, p.runs) if open_ else set()
    gone |= {rid for rid in open_ if wholejob.about_open_work(p, recs[rid])}      # as its card: the work is what waits
    n = {rid: git_stop(recs[rid]) for rid in open_ if rid not in gone}
    if not once and p.ledger not in rd.shut and all(map(rd.settled, files)):          # opened again, it may have the same size and times
        rd._waiting = (key, n)
    return n
