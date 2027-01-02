"""One job that changes files in two repositories (`ccx run --also FOLDER`): one task, one AI, one run.

The second folder is named by whoever gives the job out, on that command, and by nobody later: not by a file in a project,
not by the AI at work, not when the job goes on. It goes through what the first one goes through before an AI may change
files there; when either is refused, nothing starts. How its files were is kept as for the first one (ccx/beside.py), so
that the receipt names what git saw change on both sides and `ccx undo` puts both back (ccx/undoboth.py).

The AI is let into that one folder more, by its own tool's setting for it. Codex keeps its sandbox: one more writable
root, in which `.git` stays closed as in the first one (tried with codex-cli 0.180.0 on Linux, 2026-12-31: a third
repository, the home folder, and `.git/config` and `.git/hooks` of both could not be written). Only Codex and Claude Code
have such a setting that ccx knows, so no other AI starts such a job or takes it over.

Not in this version: `--worktree` (both folders are worked on where they are), and jobs from a list or a plan."""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import autonomy, beside, changed, check_reach, diskroom, firstchange, folderhold, gitconfig, holds, nested, outside, remotemain, repofiles, review_seen, snapshots, timeouts, worktree_files
from .assessment import not_seen_to_run
from .config import Paths
from .gitpaths import worktree_repo
from .jsonfile import read_json
from .printed import folder as typed
from .workspace import chain_snapshot, diffstat, git_base, keep_start, mark_run_end, run_snapshot, undo_snapshot

FOR_REVIEWER = ("\nThe change covers a second repository too, {at}: its files are named by their full path in the diff. Open and judge "
                "them as well, and whether the two sides fit together.\n")
CUT_OFF = ("The run before you was cut off, so ccx cannot tell its edits there from what somebody else edited since: look before "
           "you change or take back anything there")
FILES = 200                     # of each kind a record names
SAME = "no changes"             # workspace.diffstat


class Refused(ValueError):
    """The job does not start, or does not go on: why, and what to do."""


def _name(folder: Path | str) -> str:
    return holds.plain(str(folder))


def place(p: Paths, cwd: Path, named: Path | str) -> Path:
    """The second folder, looked at: two repositories, neither in the other. Raises Refused."""
    at, here = Path(named), Path(os.path.realpath(cwd))
    if not at.is_dir():
        raise Refused(f"--also: there is no folder {_name(at)}")
    at = Path(os.path.realpath(at))
    dirs, first = holds.repo_dirs(at), holds.repo_dirs(here)
    for which, folder, found in (("first", here, first), ("second", at, dirs)):
        if not found:
            raise Refused(f"--also needs both folders under git, and the {which} one is not: {_name(folder)}. Without it ccx "
                          "could not say what changed there, nor take it back")
        if worktree_repo(folder):
            raise Refused(f"--also: {_name(folder)} is a copy ccx made for another job; name the project itself")
    if holds.key_of(dirs[1]) == holds.key_of(first[1]):
        raise Refused(f"--also: {_name(at)} belongs to the same repository as {_name(here)}: one job there needs no second folder")
    tops = [Path(holds.key_of(os.path.realpath(x[0]))) for x in (first, dirs)]
    if tops[0] in tops[1].parents or tops[1] in tops[0].parents:
        raise Refused(f"--also: one of the two repositories is inside the other ({_name(first[0])}, {_name(dirs[0])}); "
                      "ccx could not tell their changes apart")
    for i, dirs_of in enumerate((first, dirs)):            # `git init --separate-git-dir`: its settings and hooks lie elsewhere
        if any(tops[1 - i] in Path(holds.key_of(os.path.realpath(x))).parents for x in dirs_of[1:]):
            raise Refused(f"--also: the git folder of {_name(dirs_of[0])} is inside the other repository, where the AI could write its settings")
    for kept in (Path.home(), p.hub):
        end = Path(holds.key_of(os.path.realpath(kept)))
        if tops[1] == end or tops[1] in end.parents:
            raise Refused(f"--also: {_name(dirs[0])} holds {_name(kept)}: too much for one job to be let into")
    return at


def gates(p: Paths, cfg: dict, cwd: Path, named: Path | str, *, not_agent=()) -> Path:
    """`place`, and all that can stop a job there except what only the person can say (firstchange)."""
    at = place(p, cwd, named)
    diskroom.enough(cfg, p.runs, at)
    if who := folderhold.at_work(p, at, not_agent):
        raise Refused(f"the second folder, {_name(at)}: {who}")
    return at


def newly(p: Paths, cfg: dict, cwd: Path, named: Path | str) -> Path:
    """`gates` for a folder named on this command."""
    if why := nested.inside_job(p, sure=True):
        raise Refused(f"--also: {why}, and only whoever leads can let a job into a second folder: say in your answer which one is needed and why")
    return gates(p, cfg, cwd, named)


def stricter(p: Paths, cfg: dict, level: dict | None, named: Path | str) -> dict | None:
    """The autonomy level of a job in both: L0 (it asks first) when either project has that."""
    return level if (level or {}).get("level") == "L0" else autonomy.plain_l0(p, cfg, named) or level


def seen(snap: dict | None) -> dict:
    """What git sees changed since this snapshot: {"changed", "new", "more": how many are not named}, or {"unknown": why}."""
    try:
        new = {*timeouts.changed_paths({**snap, "base": git_base(snap)}, "--no-renames", "--diff-filter=A")}
        names = timeouts.since(snap)
    except Exception as e:  # noqa: BLE001 — a missing git never fails the run
        return {"unknown": f"git could not list them ({type(e).__name__})"}
    out = {"changed": [n for n in names if n not in new], "new": [n for n in names if n in new]}
    more = sum(max(0, len(x) - FILES) for x in out.values())
    return {**{k: x[:FILES] for k, x in out.items()}, **({"more": more} if more else {})}


def change_there(p: Paths, record: dict, failed: list[str]) -> tuple[list[str], str, list[str]]:
    """changed.changes of the second folder, for a reviewer who works in the first one: every file by its full path, and the
    new files beside that folder, which are only named (changed.beside). `failed` gets why when git could not give all of it."""
    if not beside.kept(p, record["run_id"]):
        return [], "", []
    snap, why = read_json(beside.Beside(p.hub).runs / record["run_id"] / "undo.json")
    if not isinstance(snap, dict):
        failed.append(f"the record of the second folder cannot be read ({why})")
        return [], "", []
    at = Path(record[beside.KEY]["cwd"])
    names, text = changed.changes(at, snap, failed)
    top = Path(snap["repo"]).as_posix().rstrip("/") + "/"
    return [top + n for n in names], _from_top(text, top), [top + n for n in changed.beside(at, snap, failed)]


def _from_top(diff: str, top: str) -> str:
    out, at, quoted = [], 0, top.replace("\\", "\\\\").replace('"', '\\"')            # git quotes a name with such characters in it
    for _, end, text in review_seen.sections(diff):
        head, hunks, rest = text.partition("\n@@ ") if text.startswith("diff --git ") else (*_two_lines(text), "")
        whole = head.partition("\n")[0].removeprefix("diff --git a/")
        half = len(whole) // 2 - 1                              # "x b/x"
        if text.startswith("diff --git a/") and whole[:half] + " b/" + whole[:half] == whole:
            head = head.replace(f"diff --git a/{whole}", f"diff --git a/{top}{whole[:half]} b/{top}{whole[:half]}", 1)
            head = head.replace(f"\nBinary files a/{whole[:half]} and b/{whole[:half]} differ", f"\nBinary files a/{top}{whole[:half]} and b/{top}{whole[:half]} differ")
        head = re.sub(r"(?m)^(--- a/|\+\+\+ b/|(?:rename|copy) (?:from|to) )(?!\")", lambda m: m[1] + top, head)
        head = re.sub(r'(?m)^((?:diff --git |--- |\+\+\+ ).*)$', lambda m: re.sub(r'(?<= )"([ab])/', lambda q: f'"{q[1]}/{quoted}', m[1]), head)
        head = re.sub(r'(?m)^((?:rename|copy) (?:from|to) ")', lambda m: m[1] + quoted, head)
        out += [diff[at:end - len(text)], head, hunks, rest]
        at = end
    return "".join([*out, diff[at:]])


def _two_lines(text: str) -> tuple[str, str]:
    """A section git did not make: its two names, and the text."""
    names = text.split("\n", 2)
    return "\n".join(names[:2]), "\n" + names[2] if len(names) > 2 else ""


class _Watch:
    """remotemain.Watch for both."""

    def __init__(self, first, second, at: Path):
        self.both, self.at = (first, second), at

    def env(self, env: dict[str, str]) -> None:
        for x in self.both:
            x.env(env)

    def settle(self, run_id: str, record: dict) -> bool:
        own: dict = {}
        stop = [x.settle(run_id, r) for x, r in zip(self.both, (record, own))]
        self._add(own, record)
        return any(stop)

    def unseen(self, record: dict) -> None:
        own: dict = {}
        for x, r in zip(self.both, (record, own)):
            x.unseen(r)
        self._add(own, record)

    def _add(self, own: dict, record: dict) -> None:
        if there := own.get("remote_main"):
            was = record.setdefault("remote_main", {"moved": []})
            was["moved"] = [*was["moved"], *({**x, "branch": f"{x['branch']} of {self.at}"} for x in there["moved"])]
            if unknown := there.get("not_checked"):
                was["not_checked"] = [*(was.get("not_checked") or []), *(f"{x} of {self.at}" for x in unknown)]
            if there.get("not_kept"):
                was["not_kept"] = True


def _changes(p: Paths, snap: dict | None, run: str | None = None) -> bool:
    """Is there something in the second folder that the job changed since this snapshot (None: since that of `run`), or before it?"""
    try:
        snap = snap or run_snapshot(beside.fresh(p), {"run_id": "-", "resumed_from": run})
        return bool((snap or {}).get("changed_before")) or diffstat(snap) != SAME
    except Exception:  # noqa: BLE001 — not known: then a check that passed proves nothing for it
        return True


class Second:
    """The second folder of one run; `at` None: it has none that it may change, and everything here does nothing."""

    def __init__(self, p: Paths, at: Path | None = None, snap: dict | None = None, *, named: str | None = None, goes_on_from: str | None = None,
                 after: str | None = None):
        self.p, self.at, self.snap, self.named, self.goes_on_from = p, at, snap, named, goes_on_from
        self.after = after              # the run it goes on from as the first folder's snapshot says it: `goes_on_from`, or a later one that only read
        self.rec: dict = {}             # what the first folder's code writes into a run's record, for this one
        self.dir = self.copied = self.git_was = self.settings_were = None

        cut = bool((snap or {}).get("found"))
        self.told = "" if not at else (
            f". This task covers a second repository too: {at}. You may edit files there in the same way, and nothing outside these "
            "two folders. Before you change files there, read its AGENTS.md or CLAUDE.md if it has one. Name files there by their full path, "
            f"in files_changed too{'. ' + self.so_far() if goes_on_from else ''}{'. ' * cut}{CUT_OFF * cut}")
        self.warned = f"\nIn the second repository, {at}: {CUT_OFF}." if cut else ""       # for one that goes on in its session

    def first_words(self) -> dict:
        """For the run's record, from its first write on."""
        return {beside.KEY: {"cwd": self.named, **({"goes_on_from": self.goes_on_from} if self.goes_on_from else {})}} if self.named else {}

    def begin(self, record: dict, git_before=None, first: dict | None = None) -> None:
        """Once the run's record is written and before its AI starts: how the folder is now. `first`: the snapshot of the first
        one. Where that begins anew (a commit in between), this one does too: an undo goes back to one point on both sides."""
        if not self.at:
            return
        if self.snap.get("chain_from") and first and not first.get("chain_from"):
            if anew := undo_snapshot(self.at):
                # `chain_broken`: in the words by which an undo finds the runs that came later. `changed_before`: the job's changes from
                # before this start are there still, and no check has tested them
                self.snap = {**anew, "chain_broken": f"the first folder changed after run {self.after} ended: this run's undo counts from its own start on both sides",
                             **({"chain_gap": {"after": self.after, "added": []}} if first.get("chain_gap") else {}),
                             **({"changed_before": True} if _changes(self.p, self.snap) else {})}
        run_id = record["run_id"]
        b = beside.Beside(self.p.hub, self.p.guessed)
        self.dir, self.rec = b.runs / run_id, {"run_id": run_id}
        self.dir.mkdir(parents=True, exist_ok=True)
        self.git_was = git_before or gitconfig.state(self.at)
        if self.git_was is None:
            record["git_config_not_compared"] = True
        record[beside.KEY]["check_include"] = worktree_files.listed(self.at)     # as Checks has it of the first one
        self.settings_were = repofiles.before(self.at)
        keep_start(self.dir, self.snap, self.at)
        beside.fresh(self.p)
        self.copied = snapshots.start(self.dir, self.at, True)

    def git(self, record: dict, held: bool) -> bool:
        """gitconfig.settle for this folder too, `held` being the answer for the first one."""
        if not self.dir:
            return held
        now = gitconfig.settle(self.git_was, self.at, record["run_id"], self.rec)
        self._merge(record, "git_config_changed", self.rec.get("git_config_changed"))
        self._merge(record, "git_held", self.rec.get("git_held"))
        return held or now

    def _merge(self, record: dict, key: str, names: list[str] | None) -> None:
        if not names:
            return
        mark = f"{self.at}: "
        loud = [n for n in (gitconfig.NOT_KEPT, gitconfig.NOT_READ) if n in names or n in (record.get(key) or [])]
        first = [n for n in record.get(key) or [] if n not in loud and not n.startswith(mark)]
        record[key] = [*loud, *first, *(mark + n for n in names if n not in loud)][:gitconfig.KEPT]

    def settings(self, record: dict) -> None:
        """repofiles.hold_changed for this folder; raises what that raises."""
        if self.dir:
            repofiles.hold_changed(self.settings_were, self.at, self.rec)
            self._merge(record, "repo_settings_changed", self.rec.get("repo_settings_changed"))
            record[beside.KEY].update({k: self.rec[k] for k in beside.ITS_OWN if k in self.rec})

    def stopped(self, cli: str, cwd: Path, mode: str, loads: bool) -> tuple[Path, repofiles.Stop | None]:
        """(which folder, why this agent is not started because of the AI settings in it)."""
        stop = repofiles.why_not(cli, cwd, mode, loads)
        if stop or not self.at:
            return cwd, stop
        return self.at, repofiles.why_not(cli, self.at, mode, loads)

    def watch(self, cwd: Path, cfg: dict):
        first = remotemain.begin(cwd, cfg)
        both = _Watch(first, remotemain.Watch(self.at, cfg), self.at) if self.at else first
        return outside.Both(both, outside.Watch(self.p, [x for x in (cwd, self.at) if x], cfg))

    def let_in(self, cli: str, perm: list[str], kw: dict, record: dict) -> None:
        """Claude Code: this folder counts as inside, whether its file tools are kept to the folder or not (ccx/stayin.py)."""
        if not self.at or cli != "claude":
            return
        if "stay_in" in kw:
            kw["stay_in"] = (*kw["stay_in"], self.at)
            record["stay_in_folder_inside"] = [*record["stay_in_folder_inside"], str(self.at)]
        else:
            perm += ["--add-dir", str(self.at)]

    def changed(self) -> str | None:
        """workspace.diffstat of this folder now; None when git cannot tell."""
        try:
            return diffstat(self.snap)
        except Exception:  # noqa: BLE001 — a missing git never fails the run
            return None

    def so_far(self) -> str:
        """For an AI that takes the job over: the packet it gets speaks of the first folder."""
        if not self.at:
            return ""
        now = seen(self.snap)
        names = [*now.get("changed", []), *(f"{n} (new)" for n in now.get("new", []))]
        what = ", ".join(names[:40]) + (f" and {len(names) - 40} more" if len(names) > 40 else "") if names else now.get("unknown") or "nothing yet"
        return f"Changed so far in the second repository, {self.at} (look with git there): {what}"

    def _changed_there(self) -> bool:
        """For a run that only read and checked, too: what the job has changed there before it."""
        return bool(self.dir or self.named and self.goes_on_from) and _changes(self.p, self.snap if self.dir else None, self.goes_on_from)

    def before_check(self, checks):
        """ccx/check_reach.py for this folder, whatever [check] sensitivity says: a check that passed in the first one is no
        proof for this one until it was seen to fail without the change here. What changed before a new start is not asked about."""
        if self.dir and not self.snap.get("changed_before") and self.changed() != SAME:
            return check_reach.before(checks, self.at, self.snap, first=checks.cwd)
        return None

    def untested(self, record: dict) -> None:
        """A check that passed ran in the first folder: until it is known that it tests what changed in this one, it is no proof."""
        chk = record.get("check")
        if isinstance(chk, dict) and chk.get("passed") is True and not not_seen_to_run(chk) and self._changed_there():
            seen_to, tests = chk.get("reached_beside") == "yes", chk.get("tests_beside")
            if seen_to and not tests:
                return
            where = f"what changed in {self.at or self.named}"
            why = (f"it tests {where}, but this job wrote or changed tests, test settings or check scripts there ({', '.join(tests[:3])}): look at those" if seen_to else
                   f"it does not test {where}: {chk['reached_beside_why']}" if chk.get("reached_beside") == "no" else
                   f"it ran in the first folder only, and it is not known whether it tests {where}"
                   + (f": {chk['reached_beside_why']}" if chk.get("reached_beside") else ""))
            chk.update(unconfirmed=why, weak=why, note=why)

    def end(self, record: dict, first: dict | None, both_copies: bool) -> None:
        """What changed on both sides, by git, and how this folder was left."""
        if not self.dir:
            return
        also = record[beside.KEY]
        also["repo"], also["first_repo"] = self.snap.get("repo"), (first or {}).get("repo")
        also["files"], also["first_files"] = seen(self.snap), seen(first)
        now = self.changed()
        also["diffstat"] = now or "unknown"
        if now != SAME:                          # one text for both, so that whoever asks "was anything changed" need not know of this
            here = record.get("diffstat")
            record["diffstat"] = f"{'no changes here' if here in (None, SAME) else here}; in {self.at}: {also['diffstat']}"
        try:
            mark_run_end(self.dir, self.at)
            if said := snapshots.finish(beside.fresh(self.p), self.dir, self.at, both_copies, self.copied):
                also["copies"] = said
        except Exception as e:  # noqa: BLE001 — a full disk: the first folder's record and the answer matter more
            also["end_not_noted"] = f"{type(e).__name__}: {e}"[:300]

    def again(self, req):
        """The fix round of this run compares git's settings with how they were before the first one."""
        req.also_git = self.git_was
        return req


def of(p: Paths, cfg: dict, req, prev: dict | None, on_from: str | None) -> Second:
    """The second folder of the run that is about to start: the one named with it, or the one of the run it goes on from as
    the same job (`prev`; `on_from`: its id, None for a message answered in its session). Raises Refused or holds.Held."""
    had = beside.second(prev)
    named = getattr(req, "also", None)
    if named and prev:
        raise Refused("--also is said when a job is given out; one that goes on keeps the folders it has"
                      + (f" (its second one is {_name(had)})" if had else ": give the rest out as a new job"))
    if not (named or had):
        return Second(p)
    if req.mode != "write":
        if named:
            raise Refused("--also is for a job that may change files (--mode write); one that only reads can read other folders already")
        return Second(p, named=had, goes_on_from=beside.last_kept(p, {**prev, "run_id": prev.get("run_id") or req.resume_run}))
    if req.worktree or getattr(req, "own_folder", False):
        raise Refused("--also does not go with --worktree yet: both folders are worked on where they are")
    if why := beside.cannot(req.provider or req.to, cfg):
        raise Refused(why)
    at = newly(p, cfg, req.cwd, named) if named else gates(p, cfg, req.cwd, had, not_agent=req.not_agent)
    firstchange.free(at, "write")
    last = beside.last_kept(p, {**prev, "run_id": prev.get("run_id") or req.resume_run}) if had else None
    snap = undo_snapshot(at) if not (last and on_from) else chain_snapshot(beside.fresh(p), {"run_id": "-", "resumed_from": last}, at, on_from)      # `on_from`, as for the first folder: an undo then sees the same chain on both sides
    if snap and last and not on_from and _changes(p, None, last):        # a message answered in its session: a start of its own
        snap["changed_before"] = True
    if not snap:
        raise Refused(f"the second folder, {_name(at)}: git could not say how its files are now, so nothing could be taken back there")
    if last and on_from and not snap.get("chain_from") and not snap.get("chain_broken"):
        raise Refused(f"the second folder, {_name(at)}: ccx's record of how run {last} found it cannot be read, so it cannot tell whether it is as "
                      f"that one left it. Look at it, then give the rest out as a new job")
    if snap.get("chain_broken") and not snap.get("chain_from"):         # with both, it was broken before the run it goes on from
        raise Refused(f"the second folder, {_name(at)}, is not as run {last} left it: a commit or an edit since. ccx does not go on there by "
                      f"itself. Look at it, then give the rest out as a new job: `ccx run --also {typed(at)} --brief-file FILE`")
    if had and on_from and not last and prev.get("mode") == "write" and prev.get("attempts"):
        raise Refused(f"the second folder, {_name(at)}: ccx has no record of how run {prev.get('run_id')} found it, so it cannot tell what that one "
                      "changed there. Look at it, then give the rest out as a new job")
    req.also = at                        # from here on whoever plans or changes the AI goes by this
    return Second(p, at, snap, named=str(at), goes_on_from=last if on_from else None, after=on_from)
