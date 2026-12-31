"""The L2 merge (`ccx autonomy merge`): one run's worktree branch into the branch the project is on, when every
condition holds. What it asks of git, and the rules it goes by, are in ccx/autonomy.py."""
from __future__ import annotations

import time
from contextlib import ExitStack
from pathlib import Path

from . import autonomy, jobcost, landing, ledger, notin, oslock, owed, staging
from .assessment import assess, task_program
from .config import Paths, load_config
from .printed import branch_run, folder, is_run_id, made_branch, shown
from .stillthere import not_wanted_back
from .wholejob import is_work, works_of


def _branch(rec: dict, run_id: str) -> str:
    """By the record, for what is said before the branch itself is looked at."""
    return made_branch(rec, run_id)


def merge(p: Paths, run_id: str, info: dict, cfg: dict | None = None, rules: list | None = None,
          apply: bool = False) -> dict:
    """L2: merge run `run_id`'s worktree branch (ccx/<run_id>; ccx/<first run_id> for a resume, #374) into the
    branch the project is on, if every condition holds. Dry run unless apply. Any condition that fails is listed and nothing is merged.
    With apply, all of it is one landing() (#1212): not beside a `ccx q accept` into the same branch. #1254: and,
    holding it, it first looks at what a `ccx q accept` killed after its merge left (ccx/unfinished.py): that merge
    is in the branch unchecked, so nothing is committed or merged on top of it (see _cut_off); a dry run says so."""
    from .workspace import worktree_repo
    rec = ledger.load_run(p, run_id)
    wt = Path(rec.get("cwd") or "")
    repo = autonomy.repo_of(wt) if worktree_repo(wt) is not None and wt.exists() else None
    if not apply and repo is not None:        # the look only, nothing deleted, no lock (as before)
        out = _merge(p, run_id, info, cfg, rules, apply)
        try:              # an advice only: not while an accept is running (its record is not a cut-off one), never a crash
            cut, extra = (None, {}) if landing.landing_busy(p, repo) else _cut_off(p, repo, False)
        except Exception:  # noqa: BLE001 — the real merge looks again, holding the lock
            cut, extra = None, {}
        if cut:
            out = {**out, "can_merge": False, "why_not": [*out.get("why_not", []), cut["why"]],
                   "unfinished": _shown_cut(cut)}
            out.pop("next", None)
        return {**out, **extra}
    if apply:
        if repo is not None:
            try:
                with landing.landing(p, repo, f"ccx autonomy merge {run_id} --apply") as not_locked:
                    cut, extra = _cut_off(p, repo, True)
                    if cut:
                        rc, target = autonomy._git(repo, "symbolic-ref", "--short", "HEAD")   # the keys of a refusal below
                        return {"run_id": run_id, "branch": _branch(rec, run_id), "merged": False, "repo": str(repo),
                                "into": target if rc == 0 else "", "can_merge": False, "why_not": [cut["why"]],
                                "unfinished": _shown_cut(cut), "assessment": assess(rec), **extra,
                                **({"not_locked": not_locked} if not_locked else {})}
                    with landing.copy_lock(p, wt):
                        out = {**_merge(p, run_id, info, cfg, rules, apply), **extra}
                    return {**out, "not_locked": not_locked} if not_locked else out
            except landing.Busy as e:
                rc, target = autonomy._git(repo, "symbolic-ref", "--short", "HEAD")    # the same keys as a refusal below
                return {"run_id": run_id, "branch": _branch(rec, run_id), "merged": False, "repo": str(repo),
                        "into": target if rc == 0 else "", "can_merge": False, "busy": str(e),
                        "why_not": [f"{e}; nothing was committed or merged: "
                                    + autonomy._retry(run_id, "once it has finished", "等它结束后重新合并这次运行就行")],
                        "assessment": assess(rec)}       # no fingerprint read here: revision unknown
    return _merge(p, run_id, info, cfg, rules, apply)


def _shown_cut(cut: dict) -> dict:
    return {k: v for k, v in cut.items() if k != "elsewhere"}      # as `ccx q accept` shows it


def _cut_off(p: Paths, repo: Path, clear: bool) -> tuple[dict | None, dict]:
    """#1254: what `ccx q accept` killed after its merge left in the branch the project is on (ccx/unfinished.py, the
    same records and the same judging as an accept's) -> (that, or None; the keys to add to the answer:
    `unfinished_cleared` for records that no longer matched, dropped (only with `clear`, a real merge holding the
    lock), `unfinished_elsewhere` for one of another branch). No records: nothing, the answer is as it was. Each record
    names the queue its piece is in (`root`); one without (older) is judged against the project's own queue."""
    from . import queue as wq, unfinished
    from .project import find_root
    rc, ref = autonomy._git(repo, "symbolic-ref", "-q", "HEAD")
    queues: dict = {}

    def items(rec: dict) -> dict:
        root = Path(rec["root"]) if rec.get("root") else (find_root(repo) or repo)
        if root not in queues:
            queues[root] = wq.judged(p, wq.load(root))["items"]
        return queues[root]
    cut, cleared, elsewhere = unfinished.look(p, repo, repo, items, ref if rc == 0 else "", clear)
    return cut, {k: v for k, v in (("unfinished_cleared", cleared), ("unfinished_elsewhere", elsewhere)) if v}


def _decisions(p: Paths, run_id: str, rec: dict) -> list[dict]:
    """All the decisions that count, newest run first. Keep this order for put_aside, not for acquiring locks."""
    same = [r for r in works_of(p, rec, all_of_them=True)[0] if r is not rec and r.get("cwd") == rec.get("cwd")]
    current = {**rec, "run_id": run_id}
    # Resuming an older run can fork the job without making another copy. runs() leaves separate messages
    # and their replies out. Keep the direct chain too (older records and explicit carry-on links).
    job, _ = jobcost.runs(p, current, for_merge=True)
    known = {run_id, *(r.get("run_id") for r in same)}
    forks = [r for rid, r in job.items() if rid not in known and is_work(r) and r.get("cwd") == rec.get("cwd")]
    decisions = [current, *same, *forks]
    return sorted(decisions, key=jobcost.when, reverse=True) if forks else decisions


def _of_the_run(p: Paths, run_id: str, rec: dict, decisions: list[dict]) -> tuple[list[str], set[str]]:
    """(what the run's own record says against a merge, which parts of its assessment that has said already)."""
    no: list[str] = []
    for other in decisions:
        if other.get("state") == "running":
            no.append(f"run {other['run_id']} is still working in this copy; retry when it has finished")
    if rec.get("stop_requested") or (p.runs / run_id / "stop.request").exists():
        # also the file itself: a stop can land after the record was written (#828)
        no.append("a stop was requested (`ccx stop`): the person decides")
    if aside := notin.put_aside(decisions):
        put = aside.get("run_id")
        no.append(f"{'it' if put == run_id else f'run {put}, whose work it goes on with,'} was put aside (`ccx verify {put} --dismiss`): "
                  f"only `ccx q accept {run_id}` puts it in after all")
    if not rec.get("ok") or (rec.get("kind") not in (None, "ok")):
        no.append(f"the run did not end ok ({rec.get('kind') or rec.get('state')})")
    c = rec.get("check") or {}
    if not c:
        no.append("no --check ran")
    elif c.get("stopped"):
        no.append("the check was stopped (`ccx stop`): no verdict")
    elif not c.get("passed"):
        no.append("the check failed")
    elif c.get("weak"):
        no.append(f"the check is weak here ({c['weak']})")
    elif planted := task_program(c):                # #774
        no.append(planted)
    rv = (rec.get("review") or {}).get("verdict")
    if rv == "pass" and (rec.get("review") or {}).get("downgraded"):
        no.append("the review's [must] items were only downgraded for lack of a repro (must_needs_repro)")
    elif rv == "skipped":     # #427 [review] skip_when_clean: no review ran, which is not a failed one
        no.append("the independent review was skipped as clean ([review] skip_when_clean): use --review on")
    elif rv == "pass" and (rec.get("review") or {}).get("independent") is False:     # #1315
        # The receipt can report both a same-vendor fallback and missing writer history.
        note = rec["review"].get("note") or (
            "the review was done by the same vendor as the sub-agent, not an independent one")
        no.append(f"{note}: merge it yourself, or have another vendor review it")
    elif owed.is_owed(rec):
        no.append("it is not reviewed yet: ccx reviews it once another company's agent can (`ccx owed`)")
    elif rv != "pass":
        no.append(f"the independent review did not pass ({rv or 'none ran'}): use --review on")
    if (rec.get("result") or {}).get("status") == "partial":
        no.append("the sub-agent reported partial: the work is not finished")
    # #1134: what the record's own fields refused already; assessment.assess adds only what they missed
    told = {k for k, said in (("check", not c or c.get("stopped") or not c.get("passed") or c.get("weak")
                               or task_program(c)),
                              ("review", rv != "pass" or (rec.get("review") or {}).get("downgraded")
                               or (rec.get("review") or {}).get("independent") is False),
                              ("delivery", (rec.get("result") or {}).get("status") == "partial")) if said}
    if rec.get("risk") in ("visible", "critical"):
        no.append(f"risk is {rec['risk']}")
    return no, told


def _turned_down(p: Paths, repo: Path, run_id: str, rec: dict, locked: list[str]) -> tuple[list[str], dict, list[dict]]:
    """Reasons against merging, the current assessment and the earlier work covered by the locks."""
    try:
        now = ledger.load_run(p, run_id)
        if not isinstance(now, dict) or now.get("run_id", run_id) != run_id:
            raise ValueError("not this run")
        decisions = _decisions(p, run_id, now)
        if now.get("cwd") != rec.get("cwd") or [r.get("run_id") for r in decisions] != locked:
            return ["the runs in this copy changed during the merge, retry"], {}, []
        # A record reached by a resume link must be the one in the folder we locked and would credit.
        previous = [r for r in decisions if r["run_id"] != run_id]
        if any(ledger.load_run(p, r["run_id"]) != r for r in previous):
            return ["cannot confirm the earlier runs in this copy"], {}, []
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as e:
        return [f"the runs in this copy cannot be read any more ({type(e).__name__}: {e})"], {}, []
    against, told = _of_the_run(p, run_id, now, decisions)
    assessment = assess(now)
    said = [*against, *autonomy.assessed(assessment, told)]
    if now.get("checked_tree") != rec.get("checked_tree"):
        said.append("it was checked again meanwhile, on other content")
    if gone := not_wanted_back(p, repo, [run_id], f"ccx verify {run_id} --ok 0"):
        said.append(gone)
    return said, {"assessment": assessment}, previous


def _merge(p: Paths, run_id: str, info: dict, cfg: dict | None, rules: list | None, apply: bool) -> dict:
    from .workspace import worktree_repo
    cfg = cfg if cfg is not None else load_config(p)
    st = autonomy.settings(cfg)
    rec = ledger.load_run(p, run_id)
    wt = Path(rec.get("cwd") or "")
    branch = _branch(rec, run_id)
    no = []
    if info["level"] != "L2":
        no.append(f"autonomy is {info['level']}, merging needs L2")
    if not info.get("auto_merge"):
        no.append("this project does not allow merging: `ccx autonomy set L2 --project NAME --auto-merge on`")
    if rules:
        no.append("the project has approval rules: the person merges")
    unsure = []
    try:
        decisions = _decisions(p, run_id, rec)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as e:
        unsure.append(f"cannot confirm the runs in this copy ({type(e).__name__}: {e})")
        decisions = [{**rec, "run_id": run_id}]
    against, told = _of_the_run(p, run_id, rec, decisions)
    no.extend(against)
    out = {"run_id": run_id, "branch": branch, "merged": False}
    repo = autonomy.repo_of(wt) if worktree_repo(wt) is not None and wt.exists() else None
    if not repo:
        own = worktree_repo(wt) if wt.exists() else None
        no.extend(unsure)
        no.append("not a --worktree run (nothing separate to merge)" if own is None else
                  f"cannot tell which working tree this run was given from ({own} is not one of its repository now): "
                  "the person merges it")
        said = assess(rec)                    # no worktree, so no fingerprint: revision unknown
        no.extend(autonomy.assessed(said, told))
        return {**out, "can_merge": False, "why_not": no, "assessment": said}
    rc, target = autonomy._git(repo, "symbolic-ref", "--short", "HEAD")
    target = target if rc == 0 else ""
    rc, head0 = autonomy._git(repo, "rev-parse", "HEAD")      # #1086: where the project stood when the branch was confirmed
    head0 = head0 if rc == 0 else ""
    found, why = autonomy.run_branch(p, rec, wt, run_id)   # #374: a resumed run's branch is the first run's
    if found:
        branch = out["branch"] = found
    else:
        no.append(why)
    out.update(repo=str(repo), into=target)
    if not target:
        no.append("the project is not on a branch")
    elif autonomy.protected(repo, target, st["protected"]):
        no.append(f"{shown(target)} is protected: merging into it always goes to the person")
    _, dirty = autonomy._git(repo, "status", "--porcelain", "--untracked-files=no")
    if dirty:
        no.append("the project has uncommitted changes")
    if gone := not_wanted_back(p, repo, [run_id], f"ccx verify {run_id} --ok 0"):
        no.append(gone)
    start, unmeasured = autonomy.upstream_start(p, rec), False
    if start and start.get("unknown"):   # #349: never fall back to the merge-base, which counts the upstream too
        rc, base = 1, ""
        no.append(autonomy.unknown_start(start))
    elif start:    # #349: a --base upstream run is measured from where its worktree started, not the merge-base
        rc, base = 0, start["sha"]
        why = autonomy.behind_start(repo, target or "HEAD", start)
        if why:
            no.append(why)
        elif found:    # ccx merged it before: what a merge would bring in starts at that commit, not at the start
            rc, meet = autonomy._git(repo, "merge-base", "HEAD", f"refs/heads/{branch}")
            after, said = autonomy._git(repo, "merge-base", "--is-ancestor", base, meet) if rc == 0 else (rc, meet)
            if after == 0:
                base = meet
            elif rc != 0 or after != 1:      # 1: they meet before the start. No answer: the start may count too little
                rc, unmeasured = rc or after, True
                no.append("cannot measure the change (无法统计改动大小), so the person merges it: git merge-base gave no "
                          f"answer ({' '.join(said.split())[-150:] or f'exit {after}'})")
    else:
        rc, base = autonomy._git(repo, "merge-base", target or "HEAD", branch)
    since = base if rc == 0 else None
    seen: dict = {}
    no.extend(autonomy._unverified(rec, wt, since, run_id, seen))
    out["assessment"] = seen["assessment"]
    no.extend(autonomy.assessed(seen["assessment"], told))
    if found and not why:    # `why`: the target lacks where the run started, which says what to do first
        crooked = autonomy._not_straight(p, rec, run_id, start, repo, f"refs/heads/{branch}", branch, wt)
        if crooked and unsure:                  # one broken record can give both: said as one reason
            crooked[-1] += f". {unsure.pop()}"
        no.extend(crooked)
        if head0 and (keys := autonomy.key_commits(repo, head0, f"refs/heads/{branch}", branch, wt)):
            no.append(". ".join(keys))
    no.extend(unsure)
    lines, files = 0, []
    if rc == 0:
        try:        # #1078: its throwaway index can fail like full_tree's (no space, unwritable temp folder)
            lines, files = autonomy._numstat(wt, base)
        except Exception as e:  # noqa: BLE001
            unmeasured = True
            no.append("cannot measure the change (无法统计改动大小), so the person merges it: "
                      + " ".join(f"{type(e).__name__}: {e}".split())[:200])
    out.update(lines=lines, files=files)    # 0 and [] where it could not be measured; the reason says so
    if keys := staging.said(staging.left_out(wt)):
        out["left_out"] = keys
    had = None
    if found and target and head0 and (files or (start and start.get("sha"))):
        # #1086: with nothing left to commit, --apply merges the worktree's HEAD as it is; if the project's branch
        # has it already, --apply refuses below, and the preview says so too. An upstream-based run says so also
        # where nothing is left to merge, unless it never had a commit of its own: that is `nothing changed`
        rc_t, wtip = autonomy._git(wt, "rev-parse", "HEAD")
        if rc_t == 0 and wtip and staging.dirty(wt) is False and (files or wtip != start["sha"]):
            had = autonomy.already_in(repo, wtip, target, head0)
    if not files and not had and found and not unmeasured and not (start and start.get("unknown")):
        no.append("nothing changed")                     # an unknown branch or start says why already
    if lines > int(st["max_lines"]) or len(files) > int(st["max_files"]):
        no.append(f"too big for a merge without the person: {lines} lines in {len(files)} files "
                  f"(limit {st['max_lines']} lines, {st['max_files']} files)")
    if had:
        no.append(had)
    out["can_merge"] = not no
    if no:
        return {**out, "why_not": no}
    if not apply:
        return {**out, "next": f"ccx autonomy merge {run_id} --apply"}
    moved = autonomy._unverified(rec, wt, since, run_id)   # #1054: again, the comparison being the last step before the commit
    if moved:
        return {**out, "can_merge": False, "why_not": moved}
    left: list[str] = []
    sha, err = autonomy.commit_sha(wt, run_id, out=left)
    if left:
        out["left_out"] = staging.said(left)
    if err is not None or sha is None:
        return {**out, "can_merge": False, "why_not": [f"could not commit the worktree: {err or 'unknown'}"]}
    bent = autonomy._not_straight(p, rec, run_id, start, repo, sha, branch, wt)   # again, on the very commit that gets merged
    if keys := autonomy.key_commits(repo, head0, sha, branch, wt):
        bent.append(". ".join(keys))
    if bent:
        return {**out, "can_merge": False, "why_not": bent}
    # #1077: the comparison above is a look at the working tree; writes landing between it and the commit are
    # committed too. So the last word is on the commit itself, and that commit (by sha) is what gets merged. A
    # mismatch leaves the commit on the branch: nothing is rolled back or deleted.
    same = autonomy.committed_matches(wt, sha, rec.get("checked_tree") or "", left)
    if same is not True:
        look = f"the commit {sha[:12]} stays on {branch}: look at it with `git -C {folder(wt)} show {sha[:12]}`; "
        if same is None:
            head = "cannot tell what was committed (无法确认提交的内容)"
            step = autonomy._retry(run_id, "git could not read that commit's content just now; when it can",
                          "git 暂时读不出这次提交的内容，能读之后再合并一次这次运行就行")
        else:
            step = autonomy._next_step(wt, run_id)    # not _retry: this content is not the checked one, so it is refused again
            head = ("what was committed is not what the check and review saw "
                    "(提交的内容和检查过的不一致，没合并): the worktree changed while it was being committed, or a "
                    "commit hook changed it")
            look += (f"what came in after the check: `git -C {folder(wt)} diff {str(rec.get('checked_tree'))[:12]} "
                     f"{sha[:12]}`; ")
        return {**out, "can_merge": False, "why_not": [f"{head}; {look}{step}"]}
    # #1086: what only needs fixed values or is about the commit, not the project's checkout, is asked here, before
    # the last look, so that only merge_branch's own look at the files in the way runs between that look and `git merge`.
    # A commit the project already has: `git merge` would say "Already up to date" and make no merge commit
    had = autonomy.already_in(repo, sha, target, head0)
    if had:
        return {**out, "can_merge": False, "why_not": [f"{had}; it stays on {branch}"]}
    # the merges of this commit that exist already (merged into another branch before): never taken for this one's
    old = autonomy.merges_of(repo, sha, head0)
    if old is None:
        return {**out, "can_merge": False, "why_not": [
            f"cannot tell whether the commit {sha[:12]} was merged before anywhere, so where this merge lands could "
            f"not be told apart (无法确认这个提交以前有没有被合并过，没合并); it stays on {branch}"]}
    # The record, the branch, its tip and the cleanliness were looked at at the top, before the checks and the commit
    # (which can take a while: hooks). Looked at again now, right before `git merge`; a change in between means nothing is
    # merged, and the commit stays on the run's branch. A verdict given from here on waits for the merge.
    stays = f"the commit {sha[:12]} stays on {branch}"
    ids = [r.get("run_id") for r in decisions]
    if not all(is_run_id(i) for i in ids) or len(set(ids)) != len(ids):
        return {**out, "can_merge": False, "why_not": [f"cannot identify the runs in this copy; {stays}"]}
    # As in queue.decision_lock, lock in a fixed order, then read again. Never add another lock out of order.
    with ExitStack() as locks:
        try:
            for rid in sorted(ids):
                locks.enter_context(ledger.verdict_lock(p, rid, required=True))
        except oslock.Unlockable as e:
            who = "this run" if rid == run_id else f"run {rid}"
            return {**out, "can_merge": False, "why_not": [
                (f"somebody is giving a verdict on {who}" if str(e) == "busy" else f"the verdict of {who} could not be locked ({e})")
                + f", so nothing was merged; {stays}: "
                + autonomy._retry(run_id, "once that is done", "等那边写完后重新合并这次运行就行")]}
        said, as_it_is, previous = _turned_down(p, repo, run_id, rec, ids)
        if said:
            return {**out, "can_merge": False, **as_it_is,
                    "why_not": [*said, f"nothing was merged; {stays}"]}
        # Decisions include runs that changed nothing. Only credit changes still here, not an earlier merge.
        included = [r["run_id"] for r in previous if r.get("kind") != "no_changes"
                    and not notin.merged(p.runs / r["run_id"]) and notin.stands(p.runs / r["run_id"], r)
                    and not notin.taken_back(p.runs, r, ids)]
        moved = autonomy.project_moved(repo, target, head0)
        if moved:
            return {**out, "can_merge": False,
                    "why_not": [f"{moved}; {stays}: {autonomy._retry(run_id)}"]}
        m = autonomy.merge_branch(repo, branch, f"Merge {branch} (ccx autonomy L2)", ref=sha)
        # What is left of the window: after project_moved read the branch name, merge_branch's look at the files in the way
        # and the start of `git merge` (after the tip was read, the name's read too). Where the merge landed is read from the
        # merge commit itself, not from what is checked out now or from merge_branch's `prev` (read before `git merge`)
        where = autonomy.landed(repo, sha, target, head0, st["protected"], m["head"], old) if m.get("merged") else None
        if where:                      # written down before anybody can say no to it: then they are told that it is in
            row = {"type": "auto_merge", "run_id": run_id, "repo": str(repo), "into": where["into"],
                   "from": where["from"], "head": where["head"], "lines": lines, "files": len(files), "ts": time.time()}
            if where["warning"]:
                row.update(confirmed_into=target, off_target=True)
            if included:
                row["included_runs"] = included
            ledger.append_event(p, row)
            autonomy.keep_merge(p, run_id, row)
            # A missing link must not turn a completed merge into a failure or lose the other links.
            missing = []
            for rid in included:
                try:
                    notin.merged_with(p.runs, rid, run_id)
                    if notin.merged(p.runs / rid):
                        continue
                except (OSError, ValueError, RecursionError):
                    pass
                missing.append(rid)
    if "in_way" in m:
        return {**out, "can_merge": False, "why_not": [f"{m['error']}; {stays}: {autonomy._retry(run_id)}"]}
    if not m["merged"]:
        return {**out, "can_merge": False, "why_not": [f"merge failed, aborted: {autonomy._failed(m)}"]}
    if where is None:
        # `--no-ff` makes a merge commit whenever there is something to merge, and there is none: what the project
        # had checked out by then had the commit already. No branch moved, so nothing is written and nothing undone
        return {**out, "can_merge": False, "why_not": [
            f"git merge made no new merge commit: by then the project had moved off {shown(target)} at {head0[:12]} (as "
            f"confirmed) to something that has the commit {sha[:12]} already, so nothing was merged and no branch "
            f"moved (git merge 没有建新的合并提交：合并那一刻项目检出的已经包含这个提交，什么也没合并); it stays on "
            f"{branch}: `git -C {folder(repo)} log --graph -5 --oneline --all`"]}
    notin.tried(p.runs / run_id, "ccx", {"result": "merged", "into": where["into"], "was": where["from"], "head": where["head"]})
    note = {"note": "merged locally only: pushing and any PR into main still follow the project's rules"}
    if missing:
        warning = f"already merged with run {run_id}, but could not record the merge in: {', '.join(missing)}"
        note["warning"] = f"{where['warning']}. {warning}" if where["warning"] else warning
    if not where["warning"]:     # into target on top of head0: `from` is head0, the merge's own first parent
        return {**out, "merged": True, "head": where["head"],
                "undo": autonomy.undo_text(repo, where["into"], where["head"], where["from"]), **note}
    # no `undo` key then: where it went is not what was confirmed, and its text would name the wrong branch
    return {**out, "merged": True, "head": where["head"], "into": where["into"], "warning": where["warning"], **note}
