"""The reviews ccx owes (ccx/owed.py), made once somebody can make them: `[review] late`, off as shipped.

`kick` is what other commands call: a look into one folder, and when something is owed, `ccx owed --run` in the
background. Nothing stays running; what is on record here decides whether to wait (a tool that only says its quota itself is
asked when it may go on for money past its plan, available.paid_hold). An old reading is refreshed right before a review.

`pay` makes the review of one run on a copy of its files as it left them, so it neither waits for nor disturbs whoever
works in the folder now:
  - a company that wrote none of the change can work again: it reviews the whole change;
  - else, when two companies wrote it and it is known which wrote what: each reviews the part the other wrote, once both
    can. That is "mutual", which finishes the work but is not an independent review;
  - else the review stays owed.
Problems go back to the agent that wrote the change, as after any review, if the files are still as it left them and
nobody has decided about the work. Otherwise the person is told."""
from __future__ import annotations

import copy
import os
import posixpath
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path

from . import beside, diskroom, holds, jobcost, joblimits, ledger, notin, oslock, owed, waitlist, wholejob
from .assessment import check_status, each_by_another, given_up, own_review, review_shown, review_status, review_word
from .check_baseline import remove_tree
from .config import Paths, load_config, require_hub
from .gitpaths import canonical, worktree_repo, z_names
from .jsonfile import utc_now
from .paidreview import may_come_back, not_today
from .printed import file_name
from .receipt import _capped, _spent, _tokens, _unknown
from .runners import git_exe, proc_start, real_objects, without_launcher_vars
from .transcript import cut
from .verdicts import settle_plain_reply
from .winproc import BACKGROUND, ON_ITS_OWN
from .writers import Writer, implementation_writers, review_overlap

LOOK_EVERY_S = 120              # `kick` starts the background look at most this often, sooner for a new debt
AGAIN_S = 600                   # after a refusal; the quota on record says when it is worth asking before that
MAX_TRIES = 5                   # failures that are no quota: then only `ccx owed --run` tries again
REPOSITORY = "160000"           # git's mode of a repository inside another one
OFF = "CCX_NO_LATE_REVIEW"      # set for what the background process starts, and by whoever wants none

# starts the look and ends: the look is no part of the jobs that the command which asked for it does meanwhile (ccx/nested.py)
HIDDEN_NOTE = ("\nNot in the diff above: {names} (paths from the top of the repository). They are not as they were before this "
               "work, or that cannot be told. The diff leaves them out because git ignores them, because they lie outside the "
               "folder the agent worked in, because they are large or many and git did not track them, or because they are a "
               "repository of their own. Open those that belong to the task, and review them with it.")
PART_NOTE = ("\nAgents of more than one company wrote this change one after the other. The diff above is only the part {writer} "
             "wrote ({where}); somebody else reviews the rest. The files you can open are as the whole change left them: "
             "a problem of this part that a later part has already put right is none.")
CUT_OFF = "ccx was cut off before the fix could start"
MUTUAL_NOTE = ("more than one company wrote this change and none without a hand in it could review it: each part was reviewed "
               "by a company that did not write it. Nobody without a hand in it has seen the whole")
ALONE_NOTE = ("more than one company was at work on this change and no other could review it. What is left of it is what one of "
              "them wrote, reviewed by another of them")


NEVER = "it cannot be reviewed any more: look at the change yourself"
NOBODY = ("nobody here can review it, now or later: look at the change yourself (an agent of a third company could, once it is "
          "installed)")


class NotNow(Exception):
    """No review of this run now; the text says why. `waiting`: as from owed.able. `by_hand`: nor later, as things are
    here; what the person is told to do (owed.left_to_you)."""
    def __init__(self, why: str, waiting: list[dict] = (), by_hand: str = ""):
        super().__init__(why)
        self.waiting, self.by_hand = list(waiting), "" if waiting else by_hand


class NotHere(Exception):
    """This computer has no network or no space: the review did not fail, and any other would end the same way now."""


class Stopped(Exception):
    """`ccx stop` ended the review, not the work: that is as it was, and still not reviewed."""
    def __init__(self):
        super().__init__("its review was stopped (`ccx stop`); `ccx owed --run` makes it")


def agent_around(p: Paths) -> bool:
    from .nested import inside_job
    return inside_job(p, sure=True) is not None


def _looked(p: Paths) -> Path:
    return p.state / owed.FOLDER / "looked"


def kick(p: Paths) -> bool:
    """Start the background look when something is owed and the last look is not just now. Never raises."""
    try:
        have = owed.ids(p)
        if not have or os.environ.get(OFF):
            return False
        try:
            last = _looked(p).stat().st_mtime
        except OSError:
            last = 0.0
        newest = max((owed.file_of(p, rid).stat().st_mtime for rid in have), default=0.0)
        if 0 <= time.time() - last < LOOK_EVERY_S and newest <= last:
            return False
        from .config import load_config, no_hub
        if no_hub(p) or not owed.on(load_config(p)) or agent_around(p):
            return False
        _looked(p).touch()
        from .childenv import FROM_AGY, INBOX
        from .config import ccx_argv
        env = without_launcher_vars(os.environ)
        for key in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CCX_PARENT_RUN", "CCX_RUN_ID", "CCX_LEAD", *FROM_AGY, *INBOX):
            env.pop(key, None)
        with open(p.state / owed.FOLDER / "last.log", "w", encoding="utf-8") as log:
            subprocess.run([sys.executable, "-I", "-S", "-c", ON_ITS_OWN, *ccx_argv(), "owed", "--due"], stdin=subprocess.DEVNULL,
                           stdout=log, stderr=subprocess.STDOUT, cwd=p.state, env={**env, OFF: "1", "CCX_UNHEARD": "1"},
                           timeout=30, **BACKGROUND)
        return True
    except Exception:  # noqa: BLE001 — a review that waits must not break the command that looked for it
        return False


def _why(e: Exception, named: bool = True) -> str:
    return cut(f"{type(e).__name__}: {e}" if named else str(e), 300)


def pay_all(p: Paths, cfg: dict, only: str | None = None, due: bool = False, then=lambda run_id: None,
            queue_run: str | None = None) -> list[dict]:
    """Make what can be made now, one after the other: [{run_id, review, why}]. One process at a time (oslock.Busy).
    `due`: leave out those that were refused moments ago or failed too often. `then` is called for each that is owed no longer.
    `queue_run`: the `ccx q run` that has this made, so that a stop of the list reaches it."""
    require_hub(p)                           # once for all: it is no failed attempt of theirs
    owed.restore(p)
    out = []
    with oslock.hold(p.state / owed.FOLDER / "pay.lock", 0, "the late review"):
        for rec, note in owed.owing(p):
            if only and rec["run_id"] != only:
                continue
            if due and (note.get("tries", 0) >= MAX_TRIES or note.get("next_try", 0) > time.time()):
                continue
            rec = ledger.look_record(p.runs / rec["run_id"] / "run.json")[0]      # the ones before it took their time
            if rec and owed.waits(p, rec):
                try:
                    out.append(pay(p, cfg, {**rec, "queue_run": queue_run}, note))
                except Exception as e:  # noqa: BLE001 — a full disk, a file in use: the others still get their turn
                    out.append({"run_id": rec["run_id"], "review": review_word(rec["review"]),
                                "why": _why(e)})
                if out[-1].get("not_here"):
                    break
                if not owed.is_owed(ledger.look_record(p.runs / rec["run_id"] / "run.json")[0]):
                    then(rec["run_id"])
        if out:
            _looked(p).touch()                            # what this wrote is no new debt for `kick`
    return out


def _went_on(p: Paths, rid: str, *, whole: bool = False) -> dict | None:
    """The newest run that went on with this one's work and changed files or may do so now, None when there is none.
    `whole`: only one whose review counts from where this one began. A new task in the same session does not, nor a
    resume after somebody else's commit or edit (workspace.chain_snapshot)."""
    from .workspace import run_snapshot
    after: dict = {}
    for name in sorted(os.listdir(p.runs)):
        if name[:15] >= rid[:15] and name != rid:
            later, _ = ledger.look_record(p.runs / name / "run.json")
            if (later and later.get("resumed_from") and not (whole and (later.get("continued") or (
                    later.get("mode") == "write" and not (run_snapshot(p, later) or {}).get("chain_from"))))):
                after.setdefault(later["resumed_from"], []).append(later)
    found, todo = [], [rid]
    while todo:                                           # one that only read is on the way, not what is looked for
        for later in after.pop(todo.pop(), []):
            todo.append(later["run_id"])
            found += [later] if later.get("mode") == "write" else []
    return max(reversed(found), key=lambda r: r["run_id"][:15], default=None)     # in the same second: the one that went on last


def pay(p: Paths, cfg: dict, rec: dict, note: dict) -> dict:
    """Review one run now, if somebody can. {run_id, review: the word for it, why: when it is still owed}."""
    me = {"ccx_pid": os.getpid(), "ccx_start": proc_start(os.getpid()), "host": socket.gethostname()}
    with owed.making(p, rec["run_id"], me, note):
        return _pay(p, cfg, rec, {**note, "making": me})


def _pay(p: Paths, cfg: dict, rec: dict, note: dict) -> dict:
    from .stop import DispatchStopped
    rid, cost = rec["run_id"], []                         # what was paid for a review that came to nothing
    try:
        review, kind = _review(p, cfg, rec, note, cost)
    except NotNow as e:
        if e.by_hand:                                     # nothing here changes that soon: not looked at every two minutes
            owed.change(p, rid, note, next_try=time.time() + AGAIN_S)
        _still_owed(p, rid, str(e), e.waiting, by_hand=e.by_hand)
        return {"run_id": rid, "review": review_word(rec["review"]), "why": str(e)}
    except Stopped as e:
        owed.change(p, rid, note, tries=MAX_TRIES)
        _still_owed(p, rid, str(e), [], _together(cost))
        return {"run_id": rid, "review": review_word(rec["review"]), "why": str(e), "stopped": True}
    except DispatchStopped as e:                          # `ccx stop --all`, until it is lifted: no failure of the review
        _still_owed(p, rid, str(e), [], _together(cost))
        return {"run_id": rid, "review": review_word(rec["review"]), "why": str(e), "held": True}
    except Exception as e:  # noqa: BLE001 — one that cannot be made leaves the debt, and the others their turn
        here = isinstance(e, NotHere)                     # a disk that only the copy of this work fills is its own trouble
        why = _why(e, named=not here)
        _failed(p, rid, note, count=not here)
        _still_owed(p, rid, why, [], _together(cost))
        return {"run_id": rid, "review": review_word(rec["review"]), "why": why,
                **({"not_here": "nothing else was begun: it would end the same way on this computer now"} if here else {})}
    if review.get("owed"):
        _failed(p, rid, note, count=not review.get("quota"))
        why = str(review.get("error") or "").removeprefix("not reviewed yet: ")
        _still_owed(p, rid, why, [{"who": a} for a in review.get("waiting_for") or []], review)
        return {"run_id": rid, "review": review_word(rec["review"]), "why": why}
    try:
        done = _settle(p, rid, review, kind)
    except Exception:                                     # it was paid for and could not be written down
        with suppress(OSError):
            _failed(p, rid, note)                         # not every two minutes
        raise
    out = {"run_id": rid, "review": review_word(review)}
    if done and done.get("kind") in ("review_issues", "review_failed"):
        out["fix"] = _fix(p, cfg, done, note, rec.get("queue_run"))
    return out


# --- who can review what -------------------------------------------------------------------------------------------

WHO = ("which company wrote which part is not known here, so they cannot review each other: it waits for a third one or for "
       "you")


def _plan(p: Paths, cfg: dict, rec: dict) -> tuple[list[dict] | None, list[dict], str]:
    """(None, [], ""): somebody without a hand in the change can review all of it. Else (its parts, each with who
    reviews it, `rung`; NotNow's `waiting` and `by_hand`, should they turn out not to be). NotNow when neither can."""
    from .agents import find_bin
    from .review import at_full_effort, named_reviewer, reviewers
    cfg = joblimits.within(cfg, rec.get("job_limits"))
    seen = dict(rec)                                     # reading who wrote may add a mark to it
    writers = implementation_writers(None, seen, cfg)
    if named := joblimits.reviewer_of(cfg, rec):
        try:
            can, waiting = owed.able(p, cfg, [named_reviewer(cfg, named, find_bin)])
        except ValueError as e:
            only = {getattr(e, "rung", named): str(e)}
            raise NotNow(str(e), not_today(p, cfg, only, writers, named=True), "" if may_come_back(p, cfg, only, writers) else
                         "the reviewer named for this work cannot be asked: look at the change yourself") from None
        if can:
            return None, [], ""
        raise NotNow(waiting[0]["why"], waiting)
    unusable: dict[str, str] = {}
    can, waiting = owed.able(p, cfg, reviewers(cfg, writers[0], find_bin, p, coauthors=writers[1:], unusable=unusable))
    if can:
        return None, [], ""
    waiting += not_today(p, cfg, unusable, writers)
    third = "; ".join([*(x["why"] for x in waiting)] or [f"{rung}: {no}" for rung, no in unusable.items()]
                      or ["no third company's agent is installed here"])
    nobody = "" if may_come_back(p, cfg, unusable, writers) else NOBODY
    if len({w.vendor for w in writers}) < 2:
        raise NotNow(third, waiting, nobody)
    parts = rec.get("written")
    if not isinstance(parts, list) or len(parts) < 2 or seen.get("writer_history_incomplete"):
        raise NotNow(f"{third}; {WHO}", waiting, nobody)
    out, short = [], []
    for part in parts:
        wrote = Writer(part["agent"], part["vendor"])
        barred: dict[str, str] = {}
        ok, busy = owed.able(p, cfg, at_full_effort(p, cfg, reviewers(cfg, wrote, find_bin, p, cheapest=True,
                                                                      unusable=barred)))
        busy = busy or not_today(p, cfg, barred, (wrote,))
        if ok:
            out.append({**part, "rung": ":".join(ok[0])})
        short += [] if ok else busy or [{"who": "?", "why": f"nobody can review the part {part['agent']} wrote"}]
    if short:
        both = {x["who"]: x for x in [*waiting, *short]}
        raise NotNow("; ".join(x["why"] for x in both.values()), [x for a, x in both.items() if a != "?"])
    return out, waiting, nobody


def _review(p: Paths, cfg: dict, rec: dict, note: dict, cost: list[dict]) -> tuple[dict, str | None]:
    """(the review, the run's kind when it found problems)."""
    from .piececost import why_no_more
    from .workspace import run_snapshot
    if (later := _went_on(p, rec["run_id"], whole=True)) and (said := _said_there(p, later)):
        said.update(_together(list((note.get("parts_done") or {}).values())))
        return said, "review_failed" if said["verdict"] == "issues" else None          # its fix round is over
    if why := why_no_more(rec, lost=False):
        raise NotNow(why, by_hand=f"{why}: raise it or look at the change yourself; `ccx owed --run {rec['run_id']}` has it reviewed then"
                     if "budget" in why else f"{why}: look at the change yourself")
    cfg = joblimits.within(cfg, rec.get("job_limits"))
    at_once = False
    try:
        parts, waiting, nobody = _plan(p, cfg, rec)
    except NotNow as e:                   # ccx was gone when it ended (delegate.finish_cut_off): reviewed by whom it would have been then
        if not rec.get("cut_off_after") or owed.on(cfg) and (e.waiting or len({w.vendor for w in implementation_writers(None, dict(rec), cfg)}) > 1):
            raise
        parts, waiting, nobody, at_once = None, [], "", True
    snap = run_snapshot(p, rec)
    if not snap or not note.get("tree"):
        raise NotNow("the change was not kept (no git snapshot of it), so it cannot be reviewed later: look at it yourself",
                     by_hand=NEVER)
    try:
        diskroom.enough(cfg, p.runs, Path(tempfile.gettempdir()))
    except OSError as e:
        raise NotHere(str(e)) from None
    with _copy(note, snap) as at:
        if parts is None:
            whole = {**_shown(p, rec, note, snap, at, None, note["tree"]), "at_once": at_once}
            half = list((note.get("parts_done") or {}).values())      # paid for before a third company was back
            review, kind = _ask(p, cfg, rec, at, whole, cost, half)
            return review if review.get("owed") else {**review, **_together([review, *half])}, kind
        out_of_sight: set[str] = set()
        for part in parts:
            part.update(_shown(p, rec, note, snap, at, part["from"], part["to"]))
            if part["in_doubt"] and not part["change"][1].strip():
                raise NotNow(f"{file_name(part['hidden'][0])} may have changed in the part {part['agent']} wrote and cannot be shown to a "
                             "reviewer: it waits for a third company or for you", waiting, nobody)
            if part.get("ignored"):
                out_of_sight.update(at.git("cat-file", "blob", part["ignored"]).casefold().split("\0"))
            for name in map(str.casefold, part["change"][0]):
                above = [name[:i + 1] for i, c in enumerate(name) if c == "/"]
                if out_of_sight.intersection([name, name + "/", *above]):       # "name/": a repository of its own
                    raise NotNow(f"{name} was ignored by git when one company took over from the other, and is in the "
                                 f"change now; {WHO}", waiting, nobody)
        at.show(note["tree"])
        return _each_other(p, cfg, rec, note, at, cost, [x for x in parts if x["change"][0]])


def _shown(p: Paths, rec: dict, note: dict, snap: dict, at: _Copy, start: str | None, end: str) -> dict:
    """{change, hidden, in_doubt}: what the reviewer of the change from `start` (None: where the run began) to `end` is given; the
    names of what may have changed too and is not in it; and may something of this work be among those? Not when each run said what it
    changed and that names none of them. What another session wrote outside the run's folder is given to nobody."""
    from .review import named_beside, own_words
    change = at.change(start, end)
    hidden = at.unseen(start, end, change[0])
    beside = [n for n in hidden if not n.startswith(at.inside)]
    asked = Path(note.get("asked") or rec.get("cwd") or note["cwd"])
    its_own = beside if worktree_repo(note["cwd"]) else named_beside(p, rec, Path(note["cwd"]), asked, snap, beside, [*change[0], *at.all_inside()])
    if start is None:
        if show := [n for n in hidden if (n in its_own or n in at.kept) and at.has_text(n)]:
            change = at.change(None, end, show)
            hidden = [n for n in hidden if n not in change[0]]
    else:
        then = at.files(end)
        hidden = [n for n in hidden if n not in its_own or then.get(n, "").startswith(REPOSITORY)]
        if hidden:
            change = at.change(start, end, leave=hidden)
    words, _, listed = own_words(p, rec)
    tops = [str(snap["repo"]), str(asked)[:-len(at.inside)] if at.inside else str(asked)]
    return {"change": change, "hidden": hidden, "in_doubt": bool(hidden) and (
        not listed or any(n in its_own or n not in beside for n in hidden) or _may_be_named(hidden, words, at.inside, tops, change[0]))}


def _may_be_named(hidden: list[str], words: set[str], inside: str, tops: list[str], shown: list[str]) -> bool:
    """Does one of these names, as the work wrote them, look like one of `hidden` or like a file in it (a repository of its own),
    and is not that of a file that was shown? `inside`: the run's folder, from the repository's top; `tops`: that one, in full."""
    given, tops = {n.casefold() for n in shown}, [x.replace("\\", "/").rstrip("/").casefold() + "/" for x in tops]
    for word in (x.replace("\\", "/").casefold() for x in words):
        full = posixpath.normpath(word if os.path.isabs(word) or word[1:2] == ":" else inside.casefold() + word)
        full = next((full[len(top):] for top in tops if full.startswith(top)), full)
        if full not in given and any(f"/{x.strip('/')}/".endswith(f"/{n}/") or f"/{n}/" in f"/{full}/" for x in (word, full) for n in map(str.casefold, hidden)):
            return True
    return False


def _said_there(p: Paths, later: dict) -> dict | None:
    """What the review of a run that went on with the work says of the whole of it, this run's part included. None: it
    has none, so this run needs its own. NotNow while that one is still to come."""
    from .standby import cut_at
    rid, status, said = later["run_id"], own_review(later), later.get("review") or {}
    if owed.undone(p, rid):                               # `ccx undo` takes back the whole chain and marks the one run
        return {"verdict": "not-run", "error": f"the change was taken back with run {rid} before anybody reviewed it"}
    waits = waitlist.listed(p).get(rid)                   # without a time: its window was closed, or the power just came back
    if later.get("state") != "running" and not given_up(later) and waits and (
            waits.get("at") or waits.get("new") or waits.get("cut") or cut_at(p.runs / rid)):
        raise NotNow(f"run {rid} took this work on and goes on by itself later (not wanted: ccx stop {rid}): the review of that is of all of it")
    if later.get("state") != "running" and (given_up(later) or status not in ("passed", "mutual", "issues", "owed")):
        return None
    if later.get("state") == "running" or status == "owed" or status == "issues" and not (
            (later.get("verdict") or {}).get("ok") is not None
            or time.time() - (p.runs / rid / "run.json").stat().st_mtime > AGAIN_S):         # its fix may be starting
        raise NotNow(f"run {rid} went on with this work, and the review of that one is of all of it",
                     by_hand=owed.left_to_you(later))
    return {**{k: said[k] for k in ("verdict", "by", "summary", "independent", "mutual", "note", "parts", "all_of_it", "run_id",
                                    "reviewer_not_proven") if k in said},
            "issues": said.get("issues") or [], "in_run": rid}


def _together(reviews: list[dict]) -> dict:
    """What these cost: {"usd", "used", "usd_unknown", "used_unknown"}: the tokens only when they were counted, and how many
    agents had no known cost, or tokens that were not read, when there were any."""
    used, unknown = _used(*reviews), {k: n for k in ("usd_unknown", "used_unknown") if (n := sum(int(r.get(k) or 0) for r in reviews))}
    return {"usd": round(sum(r.get("usd") or 0 for r in reviews), 4), **({"used": used} if used else {}),
            **unknown}


def _used(*reviews: dict) -> dict:
    """The tokens of these reviews together; {} when none was counted (no cap was set)."""
    out: dict = {}
    for r in reviews:
        for k, v in (r.get("used") or {}).items():
            out[k] = out.get(k, 0) + int(v or 0)
    return out


def _ask(p: Paths, cfg: dict, rec: dict, at: _Copy, part: dict, cost: list[dict],
         before: list[dict] = ()) -> tuple[dict, str | None]:
    """One review through the ordinary path (review.review_run), on the copy. `cost` gets what each agent it asked
    used, for a caller that gets no review out of it. `part`: _shown, with what _plan says of it when it is one of several. `before`: reviews of this change that are
    paid for already; with what the run says of its own they count against its cap."""
    from .delegate import all_asked, asked_here, run
    from .request import Request
    from .review import Saved, review_run
    from .workspace import run_snapshot
    shadow = {k: v for k, v in copy.deepcopy(rec).items() if k not in ("review", "review_skip", "max_usd")}
    shadow["kind"] = None
    spent = [rec["review"], *before]
    shadow["review"] = {"usd": sum(r.get("usd") or 0 for r in spent), "used": _used(*spent)}
    fix_of = rec.get("resumed_from") if rec.get("review_round") and not rec.get("continued") else None
    chain = rec.get("max_usd_chain") or (0.0, 0)           # when the note was lost, the record still has this cap
    caps = {k: v for k, v in (_again(p, rec) or {"max_usd": rec.get("max_usd_cap"), "chain_usd": chain[0],
                                                 "chain_unknown": chain[1]}).items() if k.startswith(("max_", "chain_"))}
    asked = all_asked(p, rec)
    req = Request(to=rec["to"], brief=asked, whole_task=asked_here(p, rec, run_snapshot(p, rec)) or asked, cwd=at.cwd, review="on", risk=rec.get("risk"), resume_run=fix_of,
                  review_round=int(rec.get("review_round") or 0), user_task=rec.get("user_task"),
                  reviewer=part.get("rung") or joblimits.reviewer_of(cfg, rec), **caps)
    jobcost.later(p, req, rec, shadow)
    started, t0 = utc_now(), time.perf_counter()
    capped = req.max_usd is not None or req.max_tokens is not None

    def reviewer(asked: Request, hub: Paths) -> dict:
        if owed.asked_to_stop(p, rec["run_id"]):
            raise Stopped
        today, out = ledger.midnight(), run(replace(asked, queue_run=rec.get("queue_run")), hub)
        cost.append({"usd": sum(a.get("ae_usd") or 0 for a in ledger.attempts_of(out)), "usd_unknown": _unknown(out),
                     "used_unknown": sum(map(ledger.usage_unread, ledger.attempts_of(out))), "used": _tokens(out) if capped else {}})
        day = (out.get("max_usd") or {}).get("day")
        if day and not day.get("unreadable"):             # a record that cannot be read now can be in a moment
            owed.day_over(p, day, today)
        if out.get("kind") == "user_stopped":
            raise Stopped                                 # nor is the next one asked
        if not out.get("ok"):                             # nor of a second look: review_run would drop what asked for it
            if out.get("offline"):
                raise NotHere(str(out["offline"]))
            if out.get("disk_full"):                      # there was room before the copy: the trouble of this one
                raise RuntimeError(str(out["disk_full"]))
        return out
    said = PART_NOTE.format(writer=part["agent"], where=part["where"]) if part.get("where") else ""
    if hidden := part["hidden"]:
        names = ", ".join(f"`{file_name(n)}`" for n in hidden[:20]) + (f" and {len(hidden) - 20} more" if len(hidden) > 20 else "")
        said += HIDDEN_NOTE.format(names=names)
    review_run(req, p, cfg, shadow, at.cwd, p.runs / rec["run_id"], run_agent=reviewer,
               saved=Saved(at.snap, part["change"], said, bool(part.get("at_once"))))
    review = shadow["review"] if "verdict" in shadow["review"] else {"verdict": "not-run", "error": "no review was made"}
    if review["verdict"] == "not-run" and not review.get("owed"):
        raise RuntimeError("the cost cap of the run is reached" if shadow.get("max_usd") else
                           review.get("error") or "no review was made")
    review.update(started_at=started, ended_at=utc_now(), seconds=round(time.perf_counter() - t0, 3))
    if hidden and not review.get("owed"):
        review["notes"] = [f"[ccx] not in what the reviewer was shown, only named to it: {names}", *(review.get("notes") or [])]
        if part["in_doubt"]:
            review["status"] = "not all seen"             # as in a review made at once: a pass is no clear one then
    kind = shadow.get("kind") if shadow.get("kind") in ("review_issues", "review_failed") else None
    return review, kind


def _each_other(p: Paths, cfg: dict, rec: dict, note: dict, at: _Copy, cost: list[dict],
                parts: list[dict]) -> tuple[dict, str | None]:
    """Every part reviewed by a company that did not write it, put together into one review. Finished parts are kept in
    the note while another is still owed, and not made twice."""
    rid, done, kind = rec["run_id"], dict(note.get("parts_done") or {}), None
    if not parts:
        raise NotNow("nothing is left of this change: look at it yourself", by_hand=NEVER)
    for i, part in enumerate(parts):
        key = f"{part['from'] or 'start'}..{part['to']}"
        if key in done:
            continue
        part["where"] = f"part {i + 1} of {len(parts)}" if len(parts) > 1 else ""
        review, _ = _ask(p, cfg, rec, at, part, cost, list(done.values()))
        if review.get("owed") or review["verdict"] == "not-run":
            return review, None
        by = ledger.load_run(p, review["run_id"])
        if any(review_overlap((Writer(part["agent"], part["vendor"]),), by, wrote_tests=False)):
            raise RuntimeError(f"the part {part['agent']} wrote was not reviewed by another company")
        done[key] = {**review, "wrote": part["agent"], "from": part["from"], "to": part["to"]}
        note["parts_done"] = done                         # paid for: also when its file cannot be read any more
        owed.change(p, rid, note, parts_done=done)
        cost.clear()                                      # it is in there now
    said = [done[f"{x['from'] or 'start'}..{x['to']}"] for x in parts]
    words = {r["verdict"] for r in said}
    verdict = "issues" if "issues" in words else "pass" if words == {"pass"} else next(iter(words - {"pass"}))
    out = {"verdict": verdict, "reason": rec["review"].get("reason"), "by": " + ".join(dict.fromkeys(r["by"] for r in said)),
           "mutual": True, "independent": False, "note": MUTUAL_NOTE if len(said) > 1 else ALONE_NOTE,
           "run_id": said[-1]["run_id"],
           "issues": [x for r in said for x in r.get("issues") or []],
           "issues_full": [x for r in said for x in r.get("issues_full") or r.get("issues") or []],
           "notes": list(dict.fromkeys(x for r in said for x in r.get("notes") or [])),
           "summary": cut(" / ".join(r.get("summary") or "" for r in said), 400),
           "reviewer_not_proven": "; ".join(dict.fromkeys(filter(None, (r.get("reviewer_not_proven") for r in said)))) or None,
           "all_of_it": _all_of_it(p, rec) or None,
           "parts": [{k: r.get(k) for k in ("wrote", "by", "verdict", "run_id", "from", "to")} for r in said], **_together(said)}
    if any(r.get("status", "done") != "done" for r in said):
        out["status"] = "partial"
    if verdict == "issues":
        from .fixrounds import fix_rounds
        kind = "review_issues" if int(rec.get("review_round") or 0) < fix_rounds(cfg.get("review") or {}) else "review_failed"
    return {k: v for k, v in out.items() if v not in (None, [])} | {"issues": out["issues"]}, kind


# --- the copy ------------------------------------------------------------------------------------------------------

class _Copy:
    """A repository of its own that reads the objects of the run's one: nothing is written there, and neither its hooks
    nor its settings come along."""

    def __init__(self, folder: Path, note: dict, snap: dict):
        repo, cwd = os.path.realpath(snap["repo"]), os.path.realpath(note["cwd"])
        if os.path.isdir(cwd) and holds.held(cwd, "git"):
            raise NotNow("this repository's git settings wait for a person to look at them (`ccx held`)")
        dirs = holds.repo_dirs(repo) if os.path.isdir(repo) else None
        source = Path(note.get("git") or (dirs[1] if dirs else ""))
        if not (source / "objects").is_dir():
            raise NotNow("the repository this work was done in is not there any more: look at the change yourself",
                         by_hand=NEVER)
        self.top = folder / (os.path.basename(repo) or "project")
        self.top.mkdir()
        sha = "sha256" if len(str(note["tree"])) == 64 else "sha1"
        self.git("init", "-q", "--template=", f"--object-format={sha}")
        info = self.top / ".git" / "objects" / "info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "alternates").write_text((source / "objects").as_posix() + "\n", encoding="utf-8", newline="")
        if (source / "shallow").is_file():
            shutil.copy(source / "shallow", self.top / ".git" / "shallow")
        for key in ("core.autocrlf", "core.eol", "core.symlinks", "core.filemode", "core.ignorecase"):
            r = subprocess.run([git_exe(self.top), f"--git-dir={source}", "config", "--get", key], cwd=self.top, text=True, encoding="utf-8",
                               errors="replace", capture_output=True, stdin=subprocess.DEVNULL, env=self._env())
            if r.returncode == 0 and r.stdout.strip():
                self.git("config", key, r.stdout.strip())
        if len(str(snap.get("head") or "")) in (40, 64):
            self.git("update-ref", "HEAD", snap["head"])
        inside = os.path.relpath(cwd, repo)
        self.cwd = self.top if inside.startswith("..") or os.path.isabs(inside) else self.top / inside
        self.inside = "" if self.cwd == self.top else inside.replace(os.sep, "/") + "/"
        from .untracked import marks_of_changed, real_names
        marks, ended = snap.get("untracked_marks") or {}, snap.get("end_marks") or {}
        # files of the start that git did not track: as they were, or told apart by `changes`, or by nobody (no mark)
        self.old = {n.rstrip("/") for n in snap.get("untracked") or [] if (was := marks.get(n)) is None or isinstance(was, str) or ended.get(n) == was}
        self.moved = [n for n in snap.get("untracked") or [] if n.rstrip("/") not in self.old]
        self.marks = marks_of_changed(marks, self.moved)
        self.behind = {n for raw, n in real_names(self.moved).items() if raw not in self.marks}      # a link: never read
        self.end = str(note["tree"])
        # a mark by write time says nothing about a copy (`change` gives one to those it knows of)
        self.snap = {**snap, "repo": str(self.top), "untracked_marks": {
            n: marks.get(n) if isinstance(marks.get(n), str) else None for n in snap.get("untracked") or []}}
        from .changed import diff_base
        self.base = diff_base(self.top, self.snap)
        self.git("read-tree", self.base)
        self.kept: set[str] = set()                       # what git had when the run ended, by a commit or `git add`
        with suppress(RuntimeError):
            if tree := (snap.get("after") or {}).get("tree"):
                self.kept = set(self.files(tree))

    @staticmethod
    def _env(**more) -> dict:
        return {**real_objects(without_launcher_vars(os.environ)), **more}

    def git(self, *args: str, **env) -> str:
        r = subprocess.run([git_exe(self.top), *args], cwd=self.top, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, env=self._env(**env))
        if r.returncode != 0:
            said = cut(r.stderr.strip(), 200)
            raise RuntimeError(f"the kept change cannot be read (git {args[0]}: {said or f'exit {r.returncode}'})")
        return r.stdout

    def raw(self, *args: str, given: bytes | None = None, **env) -> bytes:
        r = subprocess.run([git_exe(self.top), *args], cwd=self.top, capture_output=True, env=self._env(**env),
                           **({"stdin": subprocess.DEVNULL} if given is None else {"input": given}))
        if r.returncode != 0:
            raise RuntimeError(f"the kept change cannot be read (git {args[0]}: exit {r.returncode})")
        return r.stdout

    def files(self, tree: str) -> dict[str, str]:
        """{name: "mode kind id"} of all in `tree`."""
        return {n: what for what, _, n in (x.partition("\t") for x in z_names(self.raw("ls-tree", "-r", "-z", "--full-tree", tree)))}

    def differ(self, start: str, end: str) -> list[str]:
        return z_names(self.raw("diff", "--name-only", "-z", "--no-renames", start, end))

    def all_inside(self) -> list[str]:
        """What the whole of the work changed in the run's folder."""
        return [n for n in self.differ(self.base, self.end) if n.startswith(self.inside)]

    def has_text(self, name: str) -> bool:
        """A file or a link in the folder (`show`), or one that is gone: no repository of its own, of which only the name is kept."""
        from .untracked import untracked_changed
        f = self.top / name
        return name not in self.behind and (f.is_symlink() or f.is_file()) or untracked_changed(self.snap).get(name) == "gone"

    def without(self, names: list[str], start: str, end: str) -> str:
        """`start` with these files as they are in `end`, so that the diff of the two has nothing of them."""
        left, sides = set(names), []
        for tree in (start, end):
            sides.append({n: what for what, _, n in (x.partition(b"\t") for x in self.raw("ls-tree", "-r", "-z", "--full-tree", tree).split(b"\0"))
                          if n.decode("utf-8", "replace") in left})
        gone = b"0 " + b"0" * len(end)
        index = str(self.top / ".git" / "without.index")
        self.git("read-tree", start, GIT_INDEX_FILE=index)
        self.raw("update-index", "-z", "--add", "--replace", "--index-info", GIT_INDEX_FILE=index,
                 given=b"".join(sides[1].get(n, gone) + b"\t" + n + b"\0" for n in {**sides[0], **sides[1]}))
        return self.git("write-tree", "--missing-ok", GIT_INDEX_FILE=index).strip()

    def show(self, tree: str) -> None:
        """The files of `tree` in the folder; what a diff counts from (the index) stays the start of the change."""
        for f in self.top.iterdir():
            if f.name != ".git":
                shutil.rmtree(f) if f.is_dir() and not f.is_symlink() else f.unlink()
        index = str(self.top / ".git" / "shown.index")
        self.git("read-tree", tree, GIT_INDEX_FILE=index)
        self.git("checkout-index", "-a", "-f", "-q", GIT_INDEX_FILE=index)
        self.cwd.mkdir(parents=True, exist_ok=True)

    def change(self, start: str | None, end: str, also: list[str] = (), leave: list[str] = ()) -> tuple[list[str], str]:
        """(files, diff) from one tree to another, without `leave`; `start` None: from where the run began, with `also` (changed.changes)."""
        if start is None:
            from .changed import changes
            from .untracked import real_names
            self.show(end)
            if self.moved:                                # not one that somebody changed after `end`: whether it was changed before, nobody knows
                then, last = self.files(end), self.files(self.end)
                self.snap["untracked_marks"].update({raw: mark if then.get(n) == last.get(n) else None
                                                     for raw, n in real_names(self.moved).items() for mark in [self.marks.get(raw)]})
            failed: list[str] = []
            got = changes(self.cwd, self.snap, failed, also=also)
            if failed:
                raise RuntimeError(f"the kept change cannot be read ({failed[0]})")
            return got
        from .changed import key_file_notes, key_files, left_out
        keys = key_files(self.top, start, end, self.snap)     # before `leave`: a key's text may be in another file by now
        if keys is None:
            raise RuntimeError("the kept change cannot be read (git diff)")
        if leave:
            start, keys = self.without(leave, start, end), [x for x in keys if any(n and n not in leave for n in x)]
        return self.differ(start, end), key_file_notes(keys) + self.git("-c", "core.quotepath=off", "diff", "--submodule=short", start, end, "--", ":(top)", *left_out(keys))

    def unseen(self, start: str | None, end: str, shown: list[str]) -> list[str]:
        """What may not be as it was at `start` in `end` although the diff of `change` (which names `shown`) does not have it: that
        leaves out ignored files added by force, new ones outside the run's folder, and those told by size and time that changed. After
        `start`: what that diff has and may be another session's (outside the folder and never git's), and a repository of its own."""
        from .untracked import real_names, untracked_changed
        if start is not None:
            began, then = self.files(self.base), self.files(end)
            return [n for n in shown if n not in began and (not n.startswith(self.inside) and n not in self.kept
                                                           or then.get(n, "").startswith(REPOSITORY) and n not in self.old)]
        there, left = self.old.union(shown), self.files(end) if self.moved else {}
        old = [n for n in untracked_changed(self.snap) if n not in shown]
        old += [n for n in real_names(self.moved).values() if n not in left and n not in shown]          # gone; git's diff has none of these
        return [n for n in dict.fromkeys([*old, *(n for n in self.differ(self.base, end) if n not in there)]) if "/.ccx/" not in "/" + n]


@contextmanager
def _copy(note: dict, snap: dict):
    folder = Path(tempfile.mkdtemp(prefix="ccx-late-review-"))
    try:
        yield _Copy(folder, note, snap)
    finally:
        with suppress(OSError):
            remove_tree(folder)


# --- what comes of it ----------------------------------------------------------------------------------------------

def _again(p: Paths, rec: dict) -> dict | None:
    again = owed.read(p, rec["run_id"]).get("again")
    return again if isinstance(again, dict) else None


def _failed(p: Paths, rid: str, note: dict, *, count: bool = True) -> None:
    """Not again before a while. `count`: as one of its MAX_TRIES; not a used-up quota, nor a computer without network or space."""
    tries = (owed.read(p, rid) or note).get("tries", 0) + count
    owed.change(p, rid, note, tries=tries, next_try=time.time() + AGAIN_S * (2 ** min(tries, 5) if count else 1))


def _still_owed(p: Paths, rid: str, why: str, waiting: list[dict], tried: dict | None = None, *,
                by_hand: str = "") -> None:
    """Say in the record what it waits for now, when that is not what it says already."""
    with ledger.verdict_lock(p, rid):
        rec = ledger.load_run(p, rid)
        if not owed.is_owed(rec):
            return
        old = rec["review"]
        new = {k: v for k, v in old.items() if k not in ("until", "waiting_for", "quota", "by_hand")}
        new.update({k: v for k, v in owed.mark(old.get("reason"), why, waiting).items() if k != "since"})
        if not by_hand and owed.read(p, rid).get("tries", 0) >= MAX_TRIES:
            by_hand = f"ccx does not try again by itself: `ccx owed --run {rid}` does, or look at the change yourself"
        if by_hand:
            new["by_hand"] = by_hand
        if tried:                                         # what it cost is not lost
            new.update(_together([old, tried]))
        if new != old:
            rec["review"] = new
            ledger.write_record(p.runs / rid, rec)
    _count(rec, tried or {})


def _settle(p: Paths, rid: str, review: dict, kind: str | None) -> dict | None:
    """Write the review into the run's record; None when somebody else did meanwhile."""
    with ledger.verdict_lock(p, rid):
        rec = ledger.load_run(p, rid)
        if not owed.is_owed(rec):
            owed.drop(p, rid)
            return None
        old = rec["review"]
        rec["review"] = {**_as_the_whole(p, rec, review), **_together([old, review]), "reason": old.get("reason"),
                         "late": True, "since": old.get("since"), "at": time.time()}
        if kind:
            rec["kind"] = kind
            rec["fix_round_not_started"] = CUT_OFF        # until it starts: a crash from here on still tells the person
        elif rec.get("plain_reply") and review_status(rec) == "passed":
            settle_plain_reply(rec)
        ledger.write_record(p.runs / rid, rec)
    with suppress(OSError):                               # a line for the history: what comes of the review goes on
        ledger.append_event(p, {"type": "late_review", "run_id": rid, "review": review_shown(rec["review"]),
                                "by": review.get("by"), "usd": review.get("usd"), "ts": time.time()})
    _count(rec, review)
    if not kind:                                          # else _fix still needs the note
        owed.drop(p, rid)
        try:
            from . import archive, nod, queuerules
            queuerules.late_review(wholejob.Earlier(p)(rec), nod.each_other)
            archive.after_run(p, rec)
        except Exception:  # noqa: BLE001 — housekeeping: the review stands
            pass
    return rec


def _as_the_whole(p: Paths, rec: dict, review: dict) -> dict:
    """The fix of work that two companies reviewed for each other: a review of the fix alone (it began from files that
    were committed since) does not make a review of the whole by somebody without a hand in it. It names who reviewed
    which part, the fix too, when that is known of all of it."""
    from .workspace import run_snapshot
    first = rec.get("first_review") or {}
    if review.get("verdict") != "pass" or not first.get("mutual") or (run_snapshot(p, rec) or {}).get("chain_from"):
        return review
    out = {k: v for k, v in review.items() if k not in ("parts", "all_of_it")} | {
        "mutual": True, "independent": False, "note": first.get("note") or MUTUAL_NOTE}
    with suppress(Exception):                             # a damaged record: then nobody can say who reviewed what
        if parts := _parts_with_fix(rec, first, review):
            out.update(parts=parts, all_of_it=True)
    return out


def _all_of_it(p: Paths, rec: dict) -> bool:
    """Has somebody looked at all that the runs before this one did in the same work? The review of this one begins where the runs
    do that go on from exactly what the one before left (run_snapshot). What came before that, committed since by ccx or by a person, is
    not in it: each run that left a change there has to have a review of its own, of all of it, or the person's yes. So does a
    try that the work was begun anew after in the same folder (`again_of`): what it wrote is still there."""
    from .workspace import run_snapshot
    whole, run, seen = wholejob.Earlier(p), rec, {rec["run_id"]}
    first = (run_snapshot(p, rec) or {}).get("began_in")
    inside = first != rec["run_id"]                       # not yet back at the run where that review begins
    while first and (rid := (on := wholejob.went_on_from(run)) or (run.get("route") or {}).get("again_of")):
        at, run = run.get("cwd"), ledger.look_record(p.runs / str(rid) / "run.json")[0]
        if not run or rid in seen:
            return False
        if not on and canonical(run.get("cwd") or "") != canonical(at or ""):
            break                                         # in a new copy, without what that one wrote
        seen.add(rid)
        if inside or not notin.stands(p.runs / rid, run) or notin.only_spoke(p.runs / rid, run):
            inside = inside and rid != first
        elif wholejob.said(run) is not None or each_by_another(run):
            return wholejob.said(run) is not False
        elif review_status(whole(run)) != "passed":
            return False
        else:
            first = (run_snapshot(p, run) or {}).get("began_in")
            inside = first != rid
    return bool(first) and not inside


def _parts_with_fix(rec: dict, first: dict, review: dict) -> list[dict]:
    """The parts of `first`, a review by each other, and those of the fix `rec` that `review` passed; [] when one of them is not known,
    was not all seen, or was reviewed by one that then went on with the work itself (`review_void`)."""
    had, new = first.get("parts") or [], review.get("parts") if review.get("mutual") else None
    if any(x.get("fixed_in") for x in new or []):
        return new                                        # they are in there already
    if not first.get("all_of_it") or rec.get("review_void"):
        return []
    if new is None and own_review({"review": review}) == "passed":                 # by somebody who wrote nothing of the fix
        who = " + ".join(dict.fromkeys(x["agent"] for x in rec.get("written") or []))
        new = [{"wrote": who, "by": review.get("by"), "verdict": "pass", "run_id": review.get("run_id")}] if who else None
    if not had or not new or first.get("status", "done") != "done":
        return []
    return [*({**x, "fixed_in": rec["run_id"]} if x.get("verdict") == "issues" else x for x in had), *new]


def _why_no_fix(p: Paths, rec: dict, note: dict) -> str | None:
    from .workspace import full_tree
    from .piececost import why_no_more
    from .queuerules import piece_of
    v, piece = rec.get("verdict") or {}, piece_of(rec)
    if piece.get("merged") or piece.get("verdict") is not None:
        v = {"ok": piece.get("verdict") is not False}
    if v and not v.get("soft") or rec.get("dismissed"):
        return "the work was already " + ("accepted" if v.get("ok") else "rejected or put aside") + " before this review"
    if said_in := (rec.get("review") or {}).get("in_run"):
        return f"run {said_in} went on with this work, and these are the problems found there"
    if rec.get("kind") != "review_issues":
        return "it had its fix round already"
    if not rec.get("session_id") or not isinstance(note.get("again"), dict):
        return "how to go on in the session it was written in was not kept"
    if rec.get("stop_requested") or owed.asked_to_stop(p, rec["run_id"]):
        return "it was stopped (`ccx stop`)"
    if rec.get("repo_settings_not_compared"):             # a fix round would take what this run changed as given
        return "it is not known whether the run changed settings of the repository that start programs"
    if not os.path.isdir(note["cwd"]):
        return "its folder is not there any more"
    if full_tree(Path(note["cwd"])) != note["tree"]:
        return "the files were changed since, so what the review says may not fit them any more"
    later = _went_on(p, rec["run_id"])
    return f"run {later['run_id']} went on with this work since" if later else why_no_more(rec)


def _asks_first(p: Paths, *folders: str | None) -> str:
    """Why nobody may be sent to edit there without the person's word, "" when somebody may: the level as it is set now,
    which may not be what it was when the work was given out. A folder of no project has one too."""
    from . import autonomy
    cfg = load_config(p)
    level = next((x for f in dict.fromkeys(folders) if f and (x := autonomy.plain_l0(p, cfg, f))), None)
    if not level:
        return ""
    return ("the autonomy level that counts for its folder cannot be read (`ccx doctor` says why), so ccx only proposes there"
            if level.get("problem") else f"ccx only proposes in its folder now (autonomy level L0, {level['source']})")


def _fix(p: Paths, cfg: dict, rec: dict, note: dict, queue_run: str | None = None) -> str:
    """Hand the problems back to the agent that wrote the change, once, as after any review. What came of it."""
    from . import delegate, folderhold
    from .livecap import flag
    from .piececost import why_no_more
    from .request import Request
    from .review import fix_rereview
    from .stop import DispatchStopped, HubUnknown
    from .workspace import run_snapshot, write_end_tree
    rid, release, halted = rec["run_id"], None, False

    def last_look(*_) -> None:
        if why := _asks_first(p, rec["cwd"], rec.get("asked_in"), beside.second(rec)):
            raise RuntimeError(why)
        if owed.asked_to_stop(p, rid):
            raise RuntimeError("it was stopped (`ccx stop`)")
        if why := why_no_more(rec):
            raise RuntimeError(why)
        _change(p, rid, fix_round_not_started=None)
    try:
        try:
            release = folderhold.hold(p, Path(note["cwd"]), "a fix after a late review")
            why = _why_no_fix(p, rec, note)
        except (folderhold.InUse, OSError, ValueError) as e:
            why = str(e)
        if not why:
            req = Request(to=rec["to"], brief="", cwd=Path(note["cwd"]), mode="write", reviewer=joblimits.reviewer_of(cfg, rec),
                          risk=rec.get("risk"), task=rec.get("task"), label=rec.get("label") or "",
                          check_origin=rec.get("check_origin") or "flag", namecheck=rec.get("namecheck_mode"),
                          whole_task=delegate.asked_here(p, rec, run_snapshot(p, rec)),
                          **{k: v for k, v in note["again"].items() if k in owed.AGAIN})
            jobcost.later(p, req, rec, rec)
            if _capped(req, rec, "fix round"):
                why = f"the budget cap of the run is reached ({flag(rec['max_usd'])})"
        if not why:
            if fix_rereview(cfg.get("review") or {}) == "focus":
                write_end_tree(p.runs / rid, Path(note["cwd"]))
            try:
                asked = replace(delegate.fix_request(req, rec), before_start=last_look, queue_run=queue_run)
                fix = delegate.link_fix(p, rec, delegate.run(asked, p))
                _take_over(p, rec, fix)
                owed.drop(p, rid)
                return f"fixed in run {fix['run_id']}" if _ended(fix) else f"run {fix['run_id']} did not fix it"
            except Exception as e:  # noqa: BLE001 — nothing started, or it broke off: the problems go to the person
                why, halted = _why(e, named=False) or type(e).__name__, isinstance(e, DispatchStopped) and not isinstance(e, HubUnknown)
    finally:
        if release:
            release()
    halted = owed.asked_to_stop(p, rid) or halted
    _change(p, rid, fix_round_not_started=why, max_usd=rec.get("max_usd"), **({"stop_requested": True} if halted else {}))
    owed.drop(p, rid)
    return f"not started: {why}"


def _change(p: Paths, rid: str, **fields) -> None:
    """Write these fields into a run's record; None takes one out."""
    with ledger.verdict_lock(p, rid):
        rec = {**ledger.load_run(p, rid), **fields}
        ledger.write_record(p.runs / rid, {k: v for k, v in rec.items() if v is not None or k not in fields})


def leave(p: Paths, rid: str, why: str | None = None, *, stopped: bool = False) -> None:
    """The review of a run that was cut off could not be made (`why`, else what it says already), and without `[review] late` none is
    made later: it says so, as it would have when the run ended. `stopped`: `ccx stop` came, which ends such a run as stopped."""
    with ledger.verdict_lock(p, rid):
        rec = ledger.load_run(p, rid)
        if owed.is_owed(rec):
            rec["review"] = {k: v for k, v in rec["review"].items() if k not in ("owed", "since", "until", "waiting_for", "quota", "by_hand", "not_kept")}
            rec["review"]["error"] = why or str(rec["review"].get("error") or "").removeprefix("not reviewed yet: ")
            if stopped:
                rec.update(ok=False, kind="user_stopped", state="stopped", error="stopped by `ccx stop`", stop_requested=True)
            ledger.write_record(p.runs / rid, rec)
            owed.drop(p, rid)
        elif stopped and rec.get("fix_round_not_started"):      # it came between the review and the fix
            ledger.write_record(p.runs / rid, {**rec, "stop_requested": True})


def _count(rec: dict, cost: dict) -> None:
    from . import piececost
    with suppress(Exception):                             # accounting only
        piececost.late_cost(rec, cost.get("usd") or 0, bool(cost.get("usd_unknown")))


def _ended(run: dict) -> bool:
    return bool(run.get("ok")) and (run.get("result") or {}).get("status") == "done"


def _take_over(p: Paths, rec: dict, fix: dict) -> None:
    """The fix is there and linked: what it stands for from now on. Nothing in here undoes it. A piece of the queue
    stays with the run whose review found the problems when the fix broke off: that one says what is wrong with it."""
    from . import lanes, nod, queuerules
    told = review_status(fix) == "issues" or check_status(fix) in ("failed", "broken")
    with suppress(Exception):
        review = _as_the_whole(p, fix, fix.get("review") or {})
        if review is not fix.get("review") and review:
            fix["review"] = review
            _change(p, fix["run_id"], review=review)
    with suppress(Exception):
        if (_ended(fix) or told) and queuerules.piece_of(rec):
            lanes.commit_block(fix)                       # as `ccx q run` does: a merge of the piece takes commits only
            queuerules.late_fix(rec, fix, nod.each_other)
