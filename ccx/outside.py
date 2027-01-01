"""What changed while a sub-agent worked and is the person's to decide, or ccx's alone to write: the main branch in this repository,
ccx's settings, what the person said yes to, and the records of earlier runs. A sub-agent is told to leave them alone and ccx's own
commands refuse it; this looks afterwards, before and after compared, whether they are as they were. It notices, it prevents nothing,
and ccx puts nothing back.

Who did it is said only where something shows it. Git started below the sub-agent signs what it notes in git's log of a branch (`MARK`, by
GIT_REFLOG_ACTION); a commit, merge or pull without that sign was begun somewhere else, by the person for example, and stops nothing. So does
what ccx wrote itself (ownwrites.py), and a branch that only followed the remote (remotemain.py looks at that one). Of everything
else ccx cannot tell, and says so; then the run is not done until the person has looked (`holds.py`, kind `outside`)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import holds, mainguard, own_files, ownwrites
from .runners import git_exe

KIND = "outside"                # of the hold
CHANGED = "changed_outside"     # how such a run ends
MARK = "ccx-run-"               # and the run's number: how git begins what it notes for this run
MARKED = re.compile(re.escape(MARK) + r"(\S+?)(?: \(([^)]*)\))?: (.*)", re.S)
# what git notes for the commands people use on a branch; not `git branch -f`, `git update-ref`, a push to this same folder
USUAL = re.compile(r"(commit|merge|pull|rebase|cherry-pick|revert|reset|am|fetch|ccx q accept)\b")
NOTED = 400                     # of what git noted about one branch, the newest
RECORDS = 1000                  # of earlier runs, the newest: compared one by one; of older ones only whether they are there
LEDGER_MAX = 200 << 20
TIMEOUT = 10.0                  # for one git command here


def git(cwd: Path, *args: str) -> str:
    """"" when git says no."""
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    return os.fsdecode(r.stdout) if r.returncode == 0 else ""


def how(noted: str) -> str:
    """What git would have noted without this run's sign, as near as it can be told."""
    if not (m := MARKED.match(noted)):
        return noted
    part, what = m[2], m[3]
    if part:
        return f"rebase ({part}): {what}"
    if "Merge made by" in what or what.lower() == "fast-forward":
        return f"merge: {what}"
    return f"reset: {what}" if what.startswith(("updating ", "moving to ")) else f"commit: {what}"


class _Branches:
    """The main branches of one repository."""

    def __init__(self, cwd: Path, patterns: list[str]):
        self.cwd, self.patterns = cwd, patterns
        self.was = self._tips()

    def _tips(self) -> dict[str, str]:
        said = git(self.cwd, "for-each-ref", "--format=%(objectname) %(refname)", *(f"refs/heads/{x}" for x in self.patterns))
        return {ref: at for at, _, ref in (x.partition(" ") for x in said.splitlines())}

    def moved(self, run_id: str) -> tuple[list[dict], list[dict]]:
        """(what waits for the person, what somebody else did)."""
        now, stop, seen = self._tips(), [], []
        for ref, was in self.was.items():
            if (at := now.get(ref)) == was:
                continue
            row = {"what": "branch", "name": ref.removeprefix("refs/heads/"), "from": was, "to": at, "by": None}
            if at and self._from_remote(was, at):
                continue
            steps = self._steps(ref, was, at) if at else None
            if steps and any((m := MARKED.match(x)) and m[1] == run_id for x in steps):
                stop.append({**row, "by": "run"})
            elif steps and all(MARKED.match(x) or USUAL.match(x) for x in steps):
                seen.append(row)
            else:
                stop.append(row)
        return stop, seen

    def _from_remote(self, was: str, at: str) -> bool:
        return bool(git(self.cwd, "for-each-ref", "--count=1", "--contains", at, "refs/remotes")) and \
            git(self.cwd, "merge-base", was, at).strip() == was

    def _steps(self, ref: str, was: str, at: str) -> list[str] | None:
        """What git noted about it from `was` to `at`; None when that does not say how it got there."""
        out = []
        for line in git(self.cwd, "log", "-g", "--no-show-signature", "-n", str(NOTED), "--format=%H%x09%gs", ref, "--").splitlines():
            commit, _, noted = line.partition("\t")
            if not out and commit != at:
                return None
            if commit == was:
                return out or None
            out.append(noted)
        return None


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


def _ledger(f: Path, size: int | None = None) -> tuple[int, str] | None:
    """(how long it is up to its last whole line, the digest of that), or of its first `size` bytes."""
    try:
        if f.stat().st_size > LEDGER_MAX:
            return None
        data = f.read_bytes()
    except FileNotFoundError:
        return 0, ownwrites.digest(b"")
    size = data.rfind(b"\n") + 1 if size is None else size
    return size, ownwrites.digest(data[:size])


class Watch:
    """From before the sub-agent starts until its run has ended. Never the end of a run: what cannot be looked at is said."""

    def __init__(self, p, folders: list[Path], cfg: dict):
        from .autonomy import settings
        self.p, self.folders, self.failed = p, folders, []
        self.since = time.time() - 5                         # a write that was said just before this, and done just after
        self.own, self.raw, self.runs, self.ledger, self.branches = None, {}, None, None, []
        try:
            self.own, self.raw = own_files.look(p), self._raw()
        except Exception:  # noqa: BLE001
            self.failed.append("ccx's settings and the yeses")
        try:
            self.runs, self.ledger = _records(p.runs), _ledger(p.ledger)
        except Exception:  # noqa: BLE001
            self.failed.append("the records of earlier runs")
        done = set()
        for at in folders:
            try:
                if (dirs := holds.repo_dirs(at)) and dirs[1] not in done:
                    done.add(dirs[1])
                    self.branches.append(_Branches(at, settings(cfg)["protected"]))
            except Exception:  # noqa: BLE001
                self.failed.append(f"the main branch in {at}")

    def _raw(self) -> dict[Path, str]:
        files = [*own_files.fixed(self.p), *own_files.growing(self.p), self.p.state / own_files.STOPPED,
                 *(f for x in ownwrites.FOLDERS for f in own_files.files_in(self.p.state / x).values())]
        return {f: ownwrites.digest(ownwrites.read(f)) for f in files}

    def env(self, env: dict[str, str]) -> None:
        if run := env.get("CCX_PARENT_RUN"):
            env["GIT_REFLOG_ACTION"] = MARK + run

    def settle(self, run_id: str, record: dict) -> bool:
        """Write down what changed. True: something waits for the person, so the run is no ordinary "done"."""
        changed, seen, unknown = [], [], list(self.failed)
        log = ownwrites.rows(self.p.state, self.since)
        for what, look in (("ccx's settings and the yeses", self._own), ("the records of earlier runs", self._old)):
            if what not in unknown:
                try:
                    changed += look(log)
                except Exception:  # noqa: BLE001
                    unknown.append(what)
        for b in self.branches:
            try:
                stop, other = b.moved(run_id)
            except Exception:  # noqa: BLE001
                unknown.append(f"the main branch in {b.cwd}")
                continue
            there = {"folder": str(b.cwd)} if b is not self.branches[0] else {}
            changed += [{**x, **there} for x in stop]
            seen += [{**x, **there} for x in other]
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
                if all(ownwrites.explains(log, x, d) for x, d in self.raw.items() if x.parent == f and now.get(x) != d):
                    continue
            elif ownwrites.explains(log, f, was):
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
        if self.ledger is None:
            raise ValueError("too long")
        if _ledger(self.p.ledger, self.ledger[0]) != self.ledger and not any(
                r["f"] == ownwrites.key(self.p.ledger) for r in log):       # ccx put it in order, it says no more than that
            out.append({"what": "record", "name": str(self.p.ledger), "by": None})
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
        out["local_main"] = f"moved meanwhile: {_few(found['moved'])}. By git commands that this run did not start"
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
