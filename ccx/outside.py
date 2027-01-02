"""What changed while a sub-agent worked and is the person's to decide, or ccx's alone to write: the main branch in this repository,
ccx's settings, what the person said yes to, and the records of earlier runs. A sub-agent is told to leave them alone and ccx's own
commands refuse it; this looks afterwards, before and after compared, whether they are as they were. It notices, it prevents nothing,
and ccx puts nothing back.

Who did it is said only where something shows it. Git started below the sub-agent writes down in the run's folder when it ran and where
(its own trace, `ledger.GIT_TRACE`), and git's log of a branch says when it moved and by which command: the two together say whether it was this
run. A commit, merge or pull at another moment was begun somewhere else, by the person for example, and stops nothing. So does
what ccx wrote itself (ownwrites.py), and a branch that only followed the one of its name on the remote (remotemain.py looks at that). Of
everything else ccx cannot tell, and says so; then the run is not done until the person has looked (`holds.py`, kind `outside`)."""
from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from . import holds, ledger, mainguard, own_files, ownwrites
from .runners import git_exe

KIND = "outside"                # of the hold
CHANGED = "changed_outside"     # how such a run ends
SETTINGS, RECORDS_OF = "ccx's settings and the yeses", "the records of earlier runs"        # what is looked at, beside the branches
GONE = "(ccx was gone when the run ended)"
# what git notes for the commands people use on a branch; not `git branch -f`, `git update-ref`, a push to this same folder
USUAL = re.compile(r"(commit|merge|pull|rebase|cherry-pick|revert|reset|am|fetch|ccx q accept)\b")
HERE = {"commit", "merge", "pull", "rebase", "cherry-pick", "revert", "reset", "am", "checkout", "switch"}     # move what is checked out where they run
ANY = {"branch", "update-ref", "fetch", "fast-import", "filter-branch"}                                        # may move any branch of the repository
WORD = re.compile(r"[\w-]*")
NOTED = 1000                    # of what git noted about one branch, the newest
RECORDS = 1000                  # of earlier runs, the newest: compared one by one; of older ones only whether they are there
TIMEOUT = 10.0                  # for one git command here


def git(cwd: Path, *args: str) -> str:
    """"" when git says no."""
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    return os.fsdecode(r.stdout) if r.returncode == 0 else ""


def _noted(cwd: Path, ref: str) -> list[tuple[str, int, str]]:
    """git's own log of a branch or of HEAD, newest first: (commit, when, how it came there)."""
    out = []
    for line in git(cwd, "log", "-g", "--no-show-signature", "-n", str(NOTED), "--date=unix", "--format=%H%x09%gd%x09%gs", ref, "--").splitlines():
        commit, when, noted = (line.split("\t", 2) + ["", ""])[:3]
        when = when.removesuffix("}").rpartition("@{")[2]
        out.append((commit, int(when) if when.isdigit() else 0, noted))
    return out


def _places(repo: Path) -> list[Path]:
    """The folders in which a branch of it is checked out, its own one and its worktrees."""
    said = (x.splitlines() for x in git(repo, "worktree", "list", "--porcelain").split("\n\n"))
    return [at for x in said if x and "bare" not in x and (at := Path(x[0].removeprefix("worktree "))).is_dir()]


class _Gits:
    """The git commands of this run that can move a branch, as git wrote them down: (names, folder, from, to) in seconds."""

    def __init__(self, file: Path):
        self.ran: list[tuple[set[str], str, float, float]] = []
        self.heads: dict[str, tuple[Path | None, list[tuple[str, int, str]]] | None] = {}
        self.copies: set[str] = set()                               # the folders it asked `git worktree` for, by their last name
        self.kept = True                                            # False: this git writes nothing of the kind
        seen: dict[str, dict] = {}
        try:
            lines = file.open("rb")
        except FileNotFoundError:                                   # it used no git, as far as git says
            self.kept = tuple(map(int, re.findall(r"\d+", git(file.parents[1], "--version"))[:2])) >= (2, 22)
            return
        with lines:
            for line in lines:
                if not any(x in line[:40] for x in (b'"start"', b'"cmd_name"', b'"def_repo"', b'"atexit"')):
                    continue
                with suppress(ValueError, KeyError, TypeError, AttributeError):          # the last one half written
                    row = json.loads(line)
                    at = datetime.fromisoformat(row["time"]).timestamp()
                    one = seen.setdefault(row["sid"], {"names": set(), "in": "", "from": at})
                    one["to"] = at + (row["event"] != "atexit")      # ended by force: a moment more
                    if row["event"] == "start":
                        one["said"] = row["argv"]
                    elif row["event"] == "cmd_name":
                        one["names"].add(row["name"])
                    elif row["event"] == "def_repo":
                        one["in"] = one["in"] or row.get("worktree") or ""
        for x in seen.values():
            said = x.get("said") or []
            if "worktree" in x["names"]:
                self.copies |= {os.path.basename(a.rstrip("/\\")) for a in said}
            how = said[said.index("branch") + 1:] if "branch" in said else []           # `git branch` alone only shows them
            if x["names"] & (HERE | ANY) and ("branch" not in x["names"] or any(re.match(r"-[a-zA-Z]*[fmMcCdD]|--(force|move|copy|delete)", a) for a in how)):
                self.ran.append((x["names"], x["in"], x["from"], x["to"]))

    def did(self, commit: str, when: int, noted: str, repo: Path) -> bool:
        """Was it one of them, when git noted this about a branch of `repo`?"""
        usual, gone = USUAL.match(noted), False
        for names, folder, begun, ended in self.ran:
            if not int(begun) <= when <= ended or usual and usual[1] not in names and "update-ref" not in names:
                continue
            if folder not in self.heads:
                there = Path(folder) if folder and os.path.isdir(folder) else None
                self.heads[folder] = ((holds.repo_dirs(there) or (None, None))[1], _noted(there, "HEAD")) if there else None
            # what was done where a branch is checked out is in the log of HEAD there too
            if at := self.heads[folder]:
                if at[0] == repo and (names & ANY or any(x[:2] == (commit, when) for x in at[1])):
                    return True
            elif os.path.basename(folder) in self.copies if folder else names & ANY:
                # a folder that is gone: a worktree of this run's, or some other repository; "": a repository without one
                gone = gone or bool(usual or names & ANY)
        return gone and not any(x[:2] == (commit, when) and WORD.match(x[2])[0] == WORD.match(noted)[0]
                                for at in _places(repo) for x in _noted(at, "HEAD"))


class _Branches:
    """The main branches of one repository."""

    def __init__(self, cwd: Path, repo: Path, patterns: list[str]):
        self.cwd, self.repo, self.patterns = cwd, repo, patterns
        self.since = int(time.time()) - 1
        self.was = self._tips()

    def _tips(self) -> dict[str, str]:
        said = git(self.cwd, "for-each-ref", "--format=%(objectname) %(refname)", *(f"refs/heads/{x}" for x in self.patterns))
        return {ref: at for at, _, ref in (x.partition(" ") for x in said.splitlines())}

    def moved(self, gits) -> tuple[list[dict], list[dict]]:
        """(what waits for the person, what somebody else did). gits(): _Gits."""
        now, stop, seen = self._tips(), [], []
        for ref, was in self.was.items():
            if (at := now.get(ref, "")) == was:
                continue
            row = {"what": "branch", "name": ref.removeprefix("refs/heads/"), "from": was, "to": at, "by": None}
            steps = self._steps(ref, was, at) if at else None
            own = [x for commit, when, x in steps or [] if gits().did(commit, when, x, self.repo)]
            if at and not any(x.startswith(("commit", "cherry-pick", "revert", "am")) for x in own) and self._from_remote(row["name"], was, at):
                continue
            if own:
                stop.append({**row, "by": "run"})
            elif gits().kept and steps and all(USUAL.match(x) and self.since <= when <= time.time() + 1 for _, when, x in steps):
                seen.append(row)
            else:
                stop.append(row)
        return stop, seen

    def _from_remote(self, name: str, was: str, at: str) -> bool:
        """It only followed the branch of this name on a remote."""
        return bool(git(self.cwd, "for-each-ref", "--count=1", "--contains", at, f"refs/remotes/*/{name}")) and \
            git(self.cwd, "merge-base", was, at).strip() == was

    def _steps(self, ref: str, was: str, at: str) -> list[tuple[str, int, str]] | None:
        """What git noted about it from `was` to `at`; None when that does not say how it got there."""
        log = _noted(self.cwd, ref)
        ends = next((i for i, x in enumerate(log) if x[0] == was), 0)
        return log[:ends] if ends and log[0][0] == at else None


def _stat(f: Path) -> tuple | None:
    try:
        st = f.stat()
        return st.st_size, st.st_mtime_ns, st.st_ino
    except OSError:
        return None


def _records(runs: Path) -> tuple[set[str], dict[str, tuple]]:
    """(the folders of all runs, how the records of the newest ones that have ended lie there)."""
    try:
        names = sorted(x.name for x in os.scandir(runs) if x.is_dir(follow_symlinks=False))
    except FileNotFoundError:
        return set(), {}
    return set(names), {n: at for n in names[-RECORDS:] if (runs / n / "final.lock").exists() and (at := _stat(runs / n / "run.json"))}


class Watch:
    """From before the sub-agent starts until its run has ended. Never the end of a run: what cannot be looked at is said."""

    def __init__(self, p, folders: list[Path], cfg: dict):
        from .autonomy import settings
        self.p, self.folders, self.failed = p, folders, []
        self.begun = time.time()
        self.own, self.raw, self.runs, self.rows, self.branches = None, {}, None, None, []
        try:
            self.own, self.raw = own_files.look(p), self._raw()
        except Exception:  # noqa: BLE001
            self.failed.append(SETTINGS)
        try:
            self.runs, self.rows = _records(p.runs), ledger.first_part(p)
        except Exception:  # noqa: BLE001
            self.failed.append(RECORDS_OF)
        if self.runs and not self.rows:
            self.failed.append("the ledger, which is very long")
        done = set()
        for at in folders:
            try:
                if (dirs := holds.repo_dirs(at)) and dirs[1] not in done:
                    done.add(dirs[1])
                    self.branches.append(_Branches(at, dirs[1], settings(cfg)["protected"]))
            except Exception:  # noqa: BLE001
                self.failed.append(f"the main branch in {at}")

    def _raw(self) -> dict[Path, str]:
        files = [*own_files.fixed(self.p), *own_files.growing(self.p), self.p.state / own_files.STOPPED,
                 *(f for x in ownwrites.FOLDERS for f in own_files.files_in(self.p.state / x).values())]
        return {f: ownwrites.digest(ownwrites.read(f)) for f in files}

    def env(self, env: dict[str, str]) -> None:
        if run := env.get("CCX_PARENT_RUN"):
            # git 2.22 or later: one line for each thing a git command did, no more than the first level of them
            env.update(GIT_TRACE2_EVENT=str(self.p.runs / run / ledger.GIT_TRACE), GIT_TRACE2_EVENT_NESTING="1", GIT_TRACE2_EVENT_BRIEF="0")

    def settle(self, run_id: str, record: dict) -> bool:
        """Write down what changed. True: something waits for the person, so the run is no ordinary "done"."""
        changed, seen, unknown = [], [], list(self.failed)
        log = ownwrites.rows(self.p.state, self.begun - 5)       # a write that was said just before this, and done just after
        for what, look in ((SETTINGS, self._own), (RECORDS_OF, self._old)):
            if what not in unknown:
                try:
                    changed += look(log)
                except Exception:  # noqa: BLE001
                    unknown.append(what)
        gits = functools.cache(lambda: _Gits(self.p.runs / run_id / ledger.GIT_TRACE))          # only when a branch moved
        for b in self.branches:
            try:
                stop, other = b.moved(gits)
            except Exception:  # noqa: BLE001
                unknown.append(f"the main branch in {b.cwd}")
                continue
            there = {"folder": str(b.cwd)} if b.cwd != self.folders[0] else {}
            changed += [{**x, **there} for x in stop]
            seen += [{**x, **there} for x in other]
        ledger.drop_git_trace(self.p.runs / run_id)
        if changed or seen or unknown:
            record["outside"] = {"changed": changed, **({"moved": seen} if seen else {}), **({"not_checked": unknown} if unknown else {})}
        if not changed:
            return False
        try:
            holds.hold(KIND, self.folders[0], look_at=self._look_at(changed[0]), names=[_name(x) for x in changed], run_id=run_id,
                       why=f"while run {run_id} worked, this changed and ccx has no note of a command for it, {' or '.join(dict.fromkeys(map(_by, changed)))}")
        except OSError:                      # the receipt says it all the same
            record["outside"]["not_kept"] = True
        return True

    def unseen(self, record: dict) -> None:
        """In place of `settle`, for a run whose ccx was gone when it ended: what it was compared with was only in memory."""
        what = dict.fromkeys([*self.failed, SETTINGS, RECORDS_OF, *(f"the main branch in {b.cwd}" for b in self.branches)])
        record["outside"] = {"changed": [], "not_checked": [f"{', '.join(what)} {GONE}"]}

    def _look_at(self, row: dict) -> Path:
        if row["what"] == "branch":
            at = Path(row.get("folder") or self.folders[0])
            return (holds.repo_dirs(at) or (at,))[0]
        return Path(row["name"])

    def _own(self, log: list[dict]) -> list[dict]:
        files, longer = own_files.compare(self.p, self.own)
        now, out = self._raw(), []
        # of a list that got longer by a yes: the files that came or are others now; what ccx stops (`holds.FOLDERS`) is no yes
        for name in longer:
            files += [str(f) for f in {*now, *self.raw} if (f.parent.name == name or f.name == name) and now.get(f) != self.raw.get(f)]
        for f in map(Path, dict.fromkeys(files)):
            was = self.raw.get(f, ownwrites.GONE)
            if f.name == "grants.jsonl":
                if self._granted(f, log):
                    continue
            elif f.name == own_files.TYPED:                  # some of its files are gone
                if all(ownwrites.explains(log, x, d, begun=self.begun) for x, d in self.raw.items() if x.parent == f and now.get(x) != d):
                    continue
            elif ownwrites.explains(log, f, was, begun=self.begun) or f.parent.name == own_files.QUEUES and ownwrites.anew(log, f, in_job=False):
                continue
            out.append({"what": "settings" if f in own_files.fixed(self.p) else "yes", "name": str(f), "by": None})
        return out

    def _granted(self, f: Path, log: list[dict]) -> bool:
        """Only lines came, and ccx wrote each one that is a yes."""
        was, now = self.own["growing"][f], ownwrites.read(f) or b""
        was = was if isinstance(was, bytes) else b""
        own = {r["line"] for r in log if r.get("line") and not r.get("in")}
        return now.startswith(was) and all(ownwrites.digest(x.strip()) in own for x in now[len(was):].splitlines() if own_files.approved(x))

    def _old(self, log: list[dict]) -> list[dict]:
        names, were = self.runs
        now, at = _records(self.p.runs)
        out = [{"what": "record", "name": str(self.p.runs / n), "by": None} for n in sorted(names - now)]
        for n, was in were.items():
            f = self.p.runs / n / "run.json"
            if n in now and (at.get(n) or _stat(f)) != was and not ownwrites.explains(log, f, None, in_job=True):
                out.append({"what": "record", "name": str(f), "by": None})
        if self.rows and ledger.first_part(self.p, self.rows[0]) != self.rows and not ledger.put_in_order(self.p, log):
            out.append({"what": "record", "name": str(self.p.state / ledger.NAME), "by": None})
        return out


def guard(cfg: dict, folders: list[Path | None]) -> dict:
    """The hook with which a Claude sub-agent is refused the plain git commands that would move a main branch of these folders; {} without one."""
    from .autonomy import settings
    repos = [dirs[1] for x in folders if x and (dirs := holds.repo_dirs(x))]
    return mainguard.hook_settings(repos, settings(cfg)["protected"]) if repos else {}


def _name(x: dict) -> str:
    return f"{x['name']} in {x['folder']}" if x.get("folder") else x["name"]


def _shown(x: dict) -> str:
    if x["what"] != "branch":
        return {"settings": "ccx's settings", "yes": "what you said yes to", "record": "an earlier run's record"}[x["what"]] + f" ({holds.plain(x['name'])})"
    return f"the branch {holds.plain(_name(x))} here " + (f"({x['from'][:12]}..{x['to'][:12]})" if x["to"] else "(it is gone)")


def _few(rows: list[dict]) -> str:
    return "; ".join(map(_shown, rows[:holds.SHOWN])) + (f"; and {len(rows) - holds.SHOWN} more" if len(rows) > holds.SHOWN else "")


def _by(x: dict) -> str:
    return "by a git command of this run" if x["by"] else "by this run or by somebody else at work here, which ccx cannot tell"


def _who(rows: list[dict]) -> str:
    """The same changes, by who made them as far as it can be told."""
    return "; ".join(f"{by}: {_few([x for x in rows if _by(x) == by])}" for by in dict.fromkeys(map(_by, rows)))


def said(record: dict) -> str:
    """For whoever leads, and the person."""
    kept = "" if record["outside"].get("not_kept") else "; then the person types what `ccx held` shows"
    return ("while this run worked, something changed that is the person's to decide or that only ccx writes, and ccx has no note of a command "
            f"for it: {_who(record['outside']['changed'])}. Tell the person, and do not put it right yourself; the work itself may well be "
            f"right and need not be done again. Look at what changed first{kept}")


def stops(record: dict) -> bool:
    return bool((record.get("outside") or {}).get("changed"))


def note(out: dict, record: dict) -> None:
    """Put it on a receipt, or on the line of one step of many."""
    found = record.get("outside") or {}
    if found.get("changed"):
        out["needs_lead"] = "; ".join(x for x in (out.get("needs_lead"), f"{CHANGED}: {said(record)}") if x)
    if found.get("moved"):
        out["local_main"] = f"moved meanwhile: {_few(found['moved'])}. git has no note that a command of this run did it"
    if found.get("not_checked"):
        out["outside_not_checked"] = f"nobody could look whether these changed meanwhile: {', '.join(map(holds.plain, found['not_checked']))}"


def carry(before: dict, record: dict) -> None:
    """What was seen in the run `record` goes on from belongs to the same work."""
    if was := before.get("outside"):
        now = record.get("outside") or {}
        both = {k: list({json.dumps(x, sort_keys=True): x for x in (*(was.get(k) or []), *(now.get(k) or []))}.values())
                for k in ("changed", "moved", "not_checked")}
        record["outside"] = {**now, "changed": both.pop("changed"), **{k: v for k, v in both.items() if v}}


class Both:
    """remotemain.Watch and this one: what a run that may change files has."""

    def __init__(self, *watches):
        self.watches = watches

    def env(self, env: dict[str, str]) -> None:
        for x in self.watches:
            x.env(env)

    def settle(self, run_id: str, record: dict) -> bool:
        return any([x.settle(run_id, record) for x in self.watches])

    def unseen(self, record: dict) -> None:
        for x in self.watches:
            x.unseen(record)
