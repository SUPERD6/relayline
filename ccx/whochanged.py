"""Which jobs changed one file (`ccx show FILE`), told from the copies each run was compared with: the file as the run
found it against the file as it left it. Never from what an agent says, unless nothing else is left, and then as a maybe.

A run is a maybe when somebody else can have written the same change: it worked in the project folder itself, commits came
in while it was at work, or its copies are gone. What cannot be told at all is named (`not_checked`), never left out in
silence. Not per line, and a file's name only: a renamed file has two. Reads only, one git call for all runs of a project."""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
import time
from pathlib import Path

from . import beside, keptgit, landed, ledger, notin
from .folders import LEFT_OUT
from .gitpaths import _group, _known, canonical, worktree_repo
from .notkept import copies
from .printed import one_line
from .runners import git_exe, real_objects
from .stillthere import taken_out, tip_of

RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
BAD = (OSError, ValueError, TypeError, KeyError, AttributeError)         # what a damaged record of one run may raise
JOBS_MAX = 20
IDS_MAX = 10
GONE, THERE, BIG = "gone", "there", "big"        # no such file; one whose text was not kept; one too large to keep
MAYBE = "maybe (可能)"
# the tree without files: git has it in every repository, so it says nothing about where a run was (SHA-1, SHA-256)
EMPTY = ("4b825dc642cb6eb9a060e54bf8d69288fbee4904", "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321")
SHARED = "it worked in the project folder itself, where somebody else can have changed the file meanwhile"
COMMITS = "commits that touch the file came in while it was at work, and they need not be its own"
LOG = "what came into its branch while it was at work is not known"
MERGING = "a merge was still open when it ended: the change may be the other branch's"
BETWEEN = "no copy of the file from right before it was kept: somebody can have changed it since the run before"
LATE = "it was cut off, and the files were looked at only later"
WORD = "only the agent says so: ccx has no copy of the file from then"


def _git(top: Path, *args: str, data: bytes = b"") -> tuple[int, bytes]:
    r = subprocess.run([git_exe(top), "-c", "core.quotepath=off", *args], cwd=top, input=data, capture_output=True,
                       env={**real_objects(), "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"})
    return r.returncode, r.stdout


def _place(file: Path) -> tuple[Path, str, Path, bool]:
    """(the top of the project, the file's name in it, the whole path, is it in git). The file and its folder need not be
    there any more. Without git the top is only the folder it is in."""
    folder = file.parent
    while not folder.is_dir():
        if folder == folder.parent:
            raise ValueError(f"there is no {folder} here (没有这个盘或共享文件夹)")
        folder = folder.parent
    full = canonical(folder) / file.relative_to(folder)          # the file itself may be a link: not followed
    rc, out = _git(canonical(folder), "rev-parse", "--show-toplevel")
    if rc != 0:
        if any((x / ".git").exists() for x in (canonical(folder), *canonical(folder).parents)):
            raise ValueError(f"git cannot read the project {file} is in: try `git status` there (git 读不了这个项目)")
        full = full.with_name(_listed(full))
        return canonical(folder), full.relative_to(canonical(folder)).as_posix(), full, False
    top = canonical(out.decode("utf-8", "surrogateescape").rstrip("\r\n"))
    return top, full.relative_to(top).as_posix(), full, True


def _listed(full: Path) -> str:
    """Its name as the folder has it: on some disks `A.py` finds `a.py`."""
    names = os.listdir(full.parent) if os.path.lexists(full) else []
    return full.name if full.name in names else next((x for x in names if x.casefold() == full.name.casefold()), full.name)


def _spelled(top: Path, rel: str) -> str:
    """The name as git has it: on a disk that takes `A.py` for `a.py` the person may type either."""
    if _git(top, "config", "--type=bool", "core.ignorecase")[1].strip() != b"true":
        return rel
    names = _git(top, "ls-files", "-z", "--full-name", "--cached", "--others", "--", f":(top,icase,literal){rel}")[1].split(b"\0")
    names = {x.decode("utf-8", "surrogateescape") for x in names if x}
    return rel if rel in names or len(names) != 1 else names.pop()


def _top_of(cwd: Path) -> Path:
    """The top of the project a run worked in, when only its folder is known."""
    return worktree_repo(cwd) or next((x for x in (cwd, *cwd.parents) if os.path.exists(x / ".git")), cwd)


def _main(top: Path) -> Path:
    """The folder a ccx worktree was made from; that may be one as well."""
    seen = set()                                    # two notes may name each other
    while (its := worktree_repo(top)) and its not in seen:
        seen.add(top := its)
    return canonical(top)


def _home(repo: object) -> str:
    """One name for a project and all its worktrees."""
    return os.path.normcase(_group(_main(Path(str(repo)))))


class _Asked:
    """What git has of `rel` in the trees that are asked for: all in one call."""

    def __init__(self, rel: str):
        self.rel, self.trees, self.got = rel, set(), {}

    def want(self, *trees: object) -> None:
        self.trees |= {t for t in trees if isinstance(t, str) and t and set(t) <= set("0123456789abcdef")}

    def ask(self, top: Path) -> None:
        todo = sorted(self.trees - self.got.keys())
        if not todo:
            return
        lines = "".join(f"{t}^{{tree}}\n{t}:{self.rel}\n" for t in todo).encode("utf-8", "surrogateescape")
        rc, out = _git(top, "cat-file", "--batch-check=%(objectname)", data=lines)
        said = [x if len(x) >= 40 and b" " not in x else None for x in out.split(b"\n")]
        for i, t in enumerate(todo if rc == 0 and len(said) > 2 * len(todo) else ()):
            self.got[t] = (said[2 * i + 1] or GONE.encode()).decode() if said[2 * i] else None

    def has_both(self, run: _Run) -> bool:
        """Did git track the file both before and after this run?"""
        return all(self(x.get("tree")) not in (None, GONE) for x in (run.first, run.after))

    def __call__(self, tree: object) -> str | None:
        """The id of its text, GONE, or None when git does not have the tree any more."""
        return self.got.get(tree) if isinstance(tree, str) else None


def _dict(x: object) -> dict:
    return x if isinstance(x, dict) else {}


def _mark(marks: object, rel: str) -> object:
    return next((m for raw, m in _dict(marks).items() if rel in _known([raw])), None)


class _Run:
    """One write run in the project, and what its folder in the hub says of the files."""

    def __init__(self, folder: Path, rec: dict, snap: dict):
        self.id, self.folder, self.rec, self.snap = folder.name, folder, rec, snap
        self.repo = Path(str(snap.get("repo") or _top_of(Path(str(rec.get("cwd") or "")))))
        self.outside = False                                # in another project, or in none, whose folder the file is under
        self.goes_on = bool(snap.get("chain_from"))         # its undo.json then counts from the first run of the chain
        self.first = self.last = self.after = {}

    def read(self) -> _Run:
        first, last = copies(self.folder)
        self.first, self.last, self.after = first or {}, last or {}, _dict(self.snap.get("after"))
        if self.goes_on and self.snap.get("store"):         # and without git so does its copy
            self.first = {k: v for k, v in self.first.items() if k == "in_copy"}
        return self

    def base(self, full: Path) -> Path:
        """Of the folder it worked in and the one that was made from, the one the file is under."""
        return at if full.is_relative_to(at := canonical(self.repo)) else _main(self.repo)

    def trees(self) -> list:
        return [self.first.get("tree"), self.last.get("tree"), self.first.get("commit"), self.snap.get("base"),
                self.snap.get("head"), self.after.get("tree"), self.after.get("head")]

    def _copied(self, asked: _Asked, copy: dict, rel: str) -> str | None:
        """The file in one of the two copies; None when it was left out there, or may have been."""
        got = asked(copy.get("tree"))
        named = any(rel == _dict(x).get("path") for x in copy.get("not_saved") or [])
        return None if named or got == GONE and copy.get("not_saved_more") else got

    def _noted(self, tree: str | None, listed: object, blob: object, big: object, rel: str) -> str | None:
        """The file by a tree of the files git tracked and the list of those it did not."""
        if rel in _known(_dict(big)):
            return BIG
        if tree != GONE:
            return tree
        return GONE if rel not in _known(listed) else blob if isinstance(blob, str) else THERE

    def end(self, asked: _Asked, rel: str) -> str | None:
        after = self.after
        return self._copied(asked, self.last, rel) or (self._noted(
            asked(after.get("tree")), after.get("untracked"), _dict(self.snap.get("end_blobs")).get(rel), after.get("big"),
            rel) if after else None)

    def changed(self, asked: _Asked, rel: str, before: _Run | None) -> tuple[bool | None, list[str]]:
        """(did the file end as another one than it began, None when that cannot be told; why it need not be this run's)."""
        was, now, why = self._copied(asked, self.first, rel), self.end(asked, rel), []
        if was is None:
            if self.goes_on and not before:
                return None, why
            marks = [_mark(self.snap.get(k), rel) for k in ("untracked_marks", "end_marks")]
            if self.goes_on:                        # its marks at the start are its own only where the run before left the file alone
                theirs = [_mark(before.snap.get(k), rel) for k in ("untracked_marks", "end_marks")]
                if theirs[0] is None or theirs[0] != theirs[1]:
                    marks[0], why = theirs[1], [BETWEEN] if rel in _known(before.after.get("untracked")) else []
            if None not in marks and (marks[0] == marks[1] or all(isinstance(x, str) for x in marks)):
                return marks[0] != marks[1], why             # else only size and write time: the text can be the same
            was = before.end(asked, rel) if self.goes_on else self._noted(
                asked(self.snap.get("base")), self.snap.get("untracked"), None, self.snap.get("big"), rel)
        if None in (was, now):
            return None, why
        if was in (THERE, BIG) and now in (THERE, BIG) or THERE in (was, now) and GONE not in (was, now):
            return None, why
        return was != now, why

    def doubts(self, asked: _Asked, rel: str, before: _Run | None) -> list[str]:
        """Why the change need not be this run's."""
        alone = self.first["in_copy"] if "in_copy" in self.first else worktree_repo(self.repo) is not None
        out = [] if alone else [SHARED]
        if self.last.get("when") == "late":
            out.append(LATE)
        if self.snap.get("store"):
            return out
        if self.after and self.snap.get("merging") is not False:
            out.append(MERGING if self.snap.get("merging") else LOG)
        if self.last.get("merged_unknown"):
            out.append(LOG)
        elif self.last.get("tree"):
            if rel in _known(self.last.get("merged_files")) or self.last.get("merged_files_more"):
                out.append(COMMITS)
        else:
            was = self.first.get("commit") or (before.after.get("head") if self.goes_on and before else self.snap.get("head"))
            if was != (now := self.after.get("head")):
                ids = asked(was) if was else GONE, asked(now) if now else GONE
                out += [LOG] if None in ids else [COMMITS] if ids[0] != ids[1] else []
        return list(dict.fromkeys(out))

    def named(self, file: Path) -> bool:
        """Does the agent say that it changed the file?"""
        said, cwd = _dict(self.rec.get("result")).get("files_changed"), Path(str(self.rec.get("cwd") or self.repo))
        ours = os.path.normcase(os.path.abspath(file))
        return isinstance(said, list) and any(ours in (os.path.normcase(os.path.abspath(x / str(name))) for x in (cwd, self.repo))
                                              for name in said)


def _runs(p, top: Path, full: Path, in_git: bool) -> tuple[list[_Run], list[_Run], list[str], list[str], int]:
    """(the write runs that ended in this project or in another folder the file is under; those that may have been in a
    worktree of it, which only git can tell; the ids of those still at work; of those whose record cannot be read; how many runs
    have no record that says even the project)."""
    found, strays, going, unread, lost, homes, home = [], [], [], [], 0, {}, _home(top)
    path = Path(os.path.normcase(full))

    def where(folder: object) -> str:
        """"ours", "around" (another project or none, and the file is in there), "ask" git (the folder is gone, or a
        worktree of a repository that has no folder of its own), or ""."""
        if (name := str(folder)) not in homes:       # many runs, few folders
            its = _home(name)
            at = _main(Path(name))
            homes[name] = ("ours" if its == home and in_git else "around" if in_git else "ours") \
                if its == home or path.is_relative_to(its) else \
                "ask" if in_git and (not os.path.exists(at) or its == os.path.normcase(at) and os.path.isfile(at / ".git")) else ""
        return homes[name]
    try:
        folders = list(p.runs.iterdir())
    except FileNotFoundError:
        return [], [], [], [], 0
    twice = beside.folders(beside.Beside(p.hub))         # what a job did in its second folder is kept apart (ccx/beside.py)
    for d in [*folders, *twice]:
        one = p.runs / d.name                            # its record, for both
        try:
            (one / "run.json").stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            lost += 1
            continue
        snap = notin.snapshot(d)
        if snap.get("repo") and not where(snap["repo"]):
            continue
        rec = ledger.look_record(one / "run.json", 0)[0]
        if one != d and beside.second(rec):
            rec = beside.record(rec)
        if not isinstance(rec, dict):
            known = snap.get("repo") and where(snap["repo"]) != "ask"
            unread += [d.name] if known else []
            lost += not known
        elif rec.get("mode") == "write" and (snap.get("repo") or rec.get("cwd")):
            run = _Run(d, rec, snap)
            if (place := where(run.repo)) == "ask":
                strays.append(run)
            elif place and rec.get("state") == "running":
                going.append(d.name)
            elif place:
                run.outside = place == "around"
                found.append(run)
    return found, strays, going, unread, lost


def _task(p, run: _Run, recs: dict) -> str:
    """The first line of what the job was asked. A run that goes on from another one has only what was said to it then."""
    from .transcript import redact_all
    with contextlib.suppress(*BAD):                 # no more than the title of the job
        for i in (run.id, *sorted(notin.earlier(recs, run.id), reverse=True)):
            if (f := p.runs / i / "brief.md").is_file():
                with f.open(encoding="utf-8", errors="replace") as text:
                    first = next((x for x in text.read(4000).splitlines() if x.strip()), "")
                return one_line(redact_all(first), 120)
    return ""


def _whereabouts(p, runs: list[_Run], recs: dict, where: dict[str, str]) -> str | None:
    """What became of the change, by the newest run that says so. `where`: landed.copies()."""
    for r in runs:
        _, put, later = landed.recorded(p, r.id, where)                          # itself, or a later run took its work along
        if put:
            into, project = put[0].get("into"), notin.project_of(r.rec)
            gone = taken_out(p, project, [put[0]["run"]], tip_of(project, into)) if into and project else None
            return (f"was put into {one_line(into or 'the project', 80)}"
                    + (f" and taken out again with commit {gone['commit'][:12]} (收下以后又撤掉了)" if gone else " (收下了)"))
        job = [i for i, x in recs.items() if x.get("task_id") == r.rec.get("task_id")]
        on_page = notin.taken_in(p.runs / r.id)
        if on_page == "in":                                # also after `ccx undo`: that one works in the copy
            return "was put into the project folder on the chat page, where ccx commits nothing by itself (收下了，ccx 没有替你提交)"
        if on_page == "unclear":
            return notin.CUT_OFF + " (放到一半断了、只放进来一部分，或者记录坏了)"
        if by := notin.taken_back(r.folder.parent, recs[r.id], job):
            return f"taken back{' in its own copy' if notin.project_of(r.rec) else ''} (`ccx undo {by}`) (撤回了)"
        if on_page == "out":
            return "taken back on the chat page (撤回了)"
        if notin.project_of(r.rec):
            if lost := [i for i in later if not isinstance(ledger.look_record(p.runs / i / "run.json", 0)[0], dict)]:
                return (f"ccx cannot tell whether it was put into the project: it does not find it written down, and the record "
                        f"of {', '.join(lost[:3])}, which went on in the same copy, cannot be read (看不出收没收下)")
            if r.rec.get("dismissed") or r.rec.get("left_out") or any(
                    recs[i].get("left_out") and notin.speaks(p.runs, recs, i, r.id, False) for i in later if i in recs):
                return "not put into the project: it was said not to be wanted (`ccx verify RUN --dismiss`) (说过不要了)"
            return ("in a copy of its own, not put into the project by ccx (还在它自己的副本里)" if Path(r.rec["cwd"]).is_dir()
                    else "it worked in a copy that is gone now, and ccx did not put it into the project (副本已经不在了)")
    return None


def _few(ids: list[str]) -> dict:
    return {"runs": ids[:IDS_MAX], **({"more_runs": len(ids) - IDS_MAX} if len(ids) > IDS_MAX else {})}


def _job(p, runs: list[tuple[_Run, list[str]]], recs: dict, where: dict[str, str]) -> dict:
    """One line of the answer: the runs of one job that changed the file, newest first, each with its doubts."""
    ours = [r for r, _ in runs]
    sure = any(not why for _, why in runs)
    whys = [] if sure else list(dict.fromkeys(x for _, why in runs for x in why))
    try:
        now = _whereabouts(p, ours, recs, where)
    except BAD as e:
        now = f"not known, a record cannot be read ({type(e).__name__}) (记录读不出来)"
    return {"task": _task(p, ours[-1], recs), **_few([r.id for r in ours]),
            "by": list(dict.fromkeys(" ".join(str(x) for x in (r.rec.get("agent"), r.rec.get("model")) if x) for r in ours)),
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(_ts(ours[0]))),
            "changed": "yes" if sure else MAYBE, **({"why_maybe": whys} if whys else {}), **({"now": now} if now else {})}


def _ts(run: _Run) -> float:
    ts = run.rec.get("ts")
    return ts if isinstance(ts, (int, float)) and 0 < ts < 1e11 else 0


def is_file(p, word: str) -> bool:
    """Is what `ccx show` was given a file, not the id of a run?"""
    return not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", word) or not (p.runs / word).is_dir() and not RUN_ID.fullmatch(word)


def history(p, file: str) -> dict:
    """What `ccx show FILE` answers."""
    path = Path(os.path.abspath(os.path.expanduser(file)))
    if path.is_dir():
        raise ValueError(f"{file} is a folder: name one file (这是文件夹，请写一个文件)")
    if any(x in str(path) for x in "\r\n") or str(path) != os.fsencode(path).decode("utf-8", "replace"):
        raise ValueError("a name with a line break or that is not UTF-8 cannot be looked up (这种文件名查不了)")
    top, rel, full, in_git = _place(path)
    if in_git:
        rel = _spelled(top, rel)
    runs, strays, going, unknown, lost = _runs(p, top, full, in_git)
    if not in_git and runs:                         # each run by its own folder; the answer names the innermost
        top = max((r.base(full) for r in runs), key=lambda x: len(x.parts))
        rel = full.relative_to(top).as_posix()
    found, readable, sure = [], [], {r.id for r in runs}
    for r in (*runs, *strays):
        try:
            readable.append(r.read())
        except BAD:
            unknown += [r.id] if r.id in sure else []
    asked = _Asked(rel)
    asked.want(*(x for r in readable if not r.snap.get("store") for x in r.trees()))
    if in_git:
        asked.ask(top)
    # such a folder was a worktree of this project when a commit or tree of its run is here
    readable = [r for r in readable if r.id in sure or any(asked(x) is not None for x in r.trees() if x not in EMPTY)]
    going += [r.id for r in readable if r.rec.get("state") == "running"]
    readable = [r for r in readable if r.rec.get("state") != "running"]
    by_id = {r.id: r for r in (*runs, *readable)}
    unseen = _unseen(top, rel, in_git, readable)
    for r in readable:
        before = by_id.get(str(r.rec.get("resumed_from")))
        try:
            its = asked if in_git and not r.snap.get("store") else _in_copies(
                p, r, before, rel if in_git else full.relative_to(r.base(full)).as_posix())
            seen = not r.outside and (not unseen or not _ccx_own(rel) and its.has_both(r))
            did, why = r.changed(its, its.rel, before) if seen else (None, [])
            why = why + r.doubts(its, its.rel, before) if did else why
        except BAD:
            did, why = None, []
        if did is None and not unseen:
            did, why = r.named(r.repo / rel if in_git and not r.outside else full), [WORD]
            unknown += [] if did else [r.id]
        if did:
            found.append((r, why))
    if not (found or unknown or going or lost or unseen and runs or os.path.lexists(path)):
        raise FileNotFoundError(f"no ccx run {file!r}, and no file of that name now or in what ccx knows of its runs here "
                                "(没有这个运行编号，也没有这个文件)")
    return _answer(p, top, rel, in_git, found, unknown, going, lost, unseen, {i: {**r.rec, "run_id": i} for i, r in by_id.items()})


def _in_copies(p, run: _Run, before: _Run | None, rel: str) -> _Asked:
    """A folder without git: each run has its own copy in the hub, or none."""
    asked = _Asked(rel)
    if not run.snap.get("store"):
        return asked
    with keptgit.kept(run.snap, index=False):
        for r in (run, before) if before else (run,):
            asked.want(*r.trees())
        asked.ask(p.runs)
    return asked


def _ccx_own(rel: str) -> bool:
    return "/.ccx/" in f"/{rel}"


def _unseen(top: Path, rel: str, in_git: bool, runs: list[_Run]) -> str | None:
    """Why ccx does not see a change to this file, unless git tracked it."""
    if _ccx_own(rel):
        return "ccx does not keep track of its own folder .ccx (.ccx 是 ccx 自己的文件夹，改没改它不记)"
    asks, ignored = ("check-ignore", "-q", "--", f"./{rel}"), any(f"{x}/" in LEFT_OUT for x in rel.split("/")[:-1])
    if in_git:
        ignored = _git(top, *asks)[0] == 0
    elif not ignored and top.is_dir():
        for r in runs:
            if r.snap.get("store") and canonical(r.repo) == top:
                with contextlib.suppress(*BAD), keptgit.kept(r.snap, index=False):
                    ignored = _git(top, *asks)[0] == 0
                    break
    return "git ignores this file, so ccx does not see a change to it (被忽略的文件，改没改 ccx 看不到)" if ignored else None


def _answer(p, top: Path, rel: str, in_git: bool, found: list, unknown: list[str], going: list[str], lost: int,
            unseen: str | None, recs: dict) -> dict:
    jobs: dict[str, list] = {}
    for r, why in sorted(found, key=lambda x: (_ts(x[0]), x[0].id), reverse=True):
        jobs.setdefault(str(r.rec.get("task_id") or r.id), []).append((r, why))
    where = landed.copies(p) if jobs else {}
    out = {"file": rel, "project": str(top), "jobs": [_job(p, runs, recs, where) for runs in list(jobs.values())[:JOBS_MAX]]}
    if len(jobs) > JOBS_MAX:
        out["more_jobs"] = len(jobs) - JOBS_MAX
    if unknown:
        out["not_checked"] = {**_few(sorted(unknown, reverse=True)),
                              "why": "how the file was before or after them is not known (看不出这几次动没动它)"}
    if going:
        out["still_running"] = _few(sorted(going, reverse=True))
    notes = [unseen] if unseen else [] if jobs else ["no job that ccx ran here is known to have changed it (没查到哪件活改过它)"]
    if not jobs and not os.path.lexists(top / rel):
        notes.append("there is no such file now, nor a run of that id (现在没有这个文件，也没有这个运行编号)")
    if lost:
        notes.append(f"{lost} runs have no readable record: which project they were in is not known (有 {lost} 次运行的记录读不出来)")
    notes.append("only jobs run through ccx (只看经 ccx 派的活)" + (
        "; changes made by hand or in an app's own conversation: `git log --follow -- FILE`" if in_git else ""))
    return {**out, "note": "; ".join(notes)}
