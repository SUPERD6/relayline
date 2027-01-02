"""Did the main branch of the project's remote move while a sub-agent worked? Landing work there is the person's to decide,
and a sub-agent is told not to push. Three things go with that:

- `Watch.env`: git started below the sub-agent finds no way to push to this project's remotes. Pushing anywhere else, to a
  throwaway repository of a test for example, works as before, and so do fetch, pull and commit. Only that sub-agent is
  given it: nothing is written into the repository, and whoever else works there pushes as always. It is no wall.
- `Watch.settle`: the remote is asked before and after, for its main branches only, and what moved is written down. Where this
  repository shows that it was pushed from here, it waits for the person (`holds.py`) and a run that went well ends as
  `main_moved` (nothing does the work again): this run pushed it, or somebody else at work here did. Else the receipt says that it moved.
- the first answers are waited for before the sub-agent starts: what it does could be in a later one. Of a remote that does not answer in
  time the receipt says that nobody looked, unless a later answer shows a move all the same; it is waited for once, for FIRST seconds.

Nothing is fetched and no ref is written; git may not ask for a login. ccx puts nothing back."""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import firstchange, holds, outside
from .osproc import group_flags, kill_tree
from .outside import git as _git
from .runners import git_exe

KIND = "main"                   # of the hold
MOVED = "main_moved"            # how such a run ends
NO_WAY = "ccx-leaves-pushing-to-the-lead://"       # git: "'remote-ccx-leaves-…' is not a git command"
TIMEOUT = 10.0                  # for the remotes to answer, all of them together, when the work is done
FIRST = 5.0                     # for the first answers before it begins; most take less than one
REMOTES = 8                     # asked; of any more the receipt says that nobody looked
NOTED = 400                     # of what git here noted about the remotes' branches, the newest
LOGIN = re.compile(r"(?i)(https?|ftps?)://[^/]*@|[^/]*://[^/@]*:[^/@]*@")      # an address with a login in it


_told = False


def _addresses(cwd: Path) -> dict[str, dict[str, list[str]]]:
    """{remote: {"url": [...], "pushurl": [...]}} as they are written in git's settings."""
    out: dict[str, dict[str, list[str]]] = {}
    for entry in _git(cwd, "config", "-z", "--get-regexp", r"^remote\..*\.(url|pushurl)$").split("\0"):
        key, _, value = entry.partition("\n")
        if value and not value.startswith(NO_WAY):            # from the job this one was started by
            name, _, what = key.removeprefix("remote.").rpartition(".")
            out.setdefault(name, {"url": [], "pushurl": []})[what].append(value)
    return out


def told(cwd: Path) -> str | None:
    """What the person hears before a job that changes files starts. None: there is no remote."""
    try:
        return firstchange.PUSHING if holds.repo_dirs(cwd) and _addresses(cwd) else None
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return firstchange.PUSHING


def _no_push(cwd: Path, remotes: dict[str, dict[str, list[str]]]) -> list[tuple[str, str]]:
    """The settings with which a push to these remotes finds no way, by address: they are read in every repository the job goes
    into, and `origin` is another one there. Fetching is left alone. An address with a login in it is not handed on."""
    fetched = {u for r in remotes.values() for u in r["url"]}
    push = {u for r in remotes.values() for u in r["pushurl"]}
    whole = {u for name in remotes for u in _git(cwd, "remote", "get-url", "--all", "--", name).splitlines()}
    pairs = ([(f"url.{NO_WAY}.pushinsteadof", u) for u in sorted(fetched | push | whole)]
             + [(f"url.{NO_WAY}.insteadof", u) for u in sorted(push) if not any(x.startswith(u) for x in fetched | whole)])
    return [x for x in pairs if not LOGIN.match(x[1])]


def _quoted(pairs: list[tuple[str, str]]) -> str:
    """As `git -c` hands settings on (GIT_CONFIG_PARAMETERS), in the form every git reads."""
    return " ".join("'" + re.sub(r"['!]", lambda m: f"'\\{m[0]}'", f"{k}={v}") + "'" for k, v in pairs)


def _quiet_env() -> dict[str, str]:
    """Git and what it starts for a login ask nobody: no window, no prompt."""
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "", "SSH_ASKPASS_REQUIRE": "never"}


class _Asked:
    """`git ls-remote` for each remote, side by side, while ccx goes on."""

    def __init__(self, cwd: Path, remotes: list[str], patterns: list[str], until: float | None = None):
        self.until, self.of = until or time.monotonic() + TIMEOUT, {}
        env = _quiet_env()
        if not (env.get("GIT_SSH_COMMAND") or env.get("GIT_SSH") or _git(cwd, "config", "core.sshCommand")):
            env["GIT_SSH_COMMAND"] = f"ssh -o BatchMode=yes -o ConnectTimeout={TIMEOUT:.0f}"
        for name in remotes:
            said = tempfile.TemporaryFile()  # noqa: SIM115 — closed in `answer`
            self.of[name] = subprocess.Popen(
                [git_exe(cwd), "ls-remote", "--symref", "--", name, "HEAD", *(f"refs/heads/{x}" for x in patterns)], cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.DEVNULL, **group_flags()), said

    def late(self, until: float) -> set[str]:
        """The remotes that have not answered by then; they may still."""
        out = set()
        for name, (proc, _) in self.of.items():
            try:
                proc.wait(max(0.0, until - time.monotonic()))
            except subprocess.TimeoutExpired:
                out.add(name)
        return out

    def answer(self) -> dict[str, dict[str, str] | None]:
        """{remote: {branch: commit}}; None for one that did not answer in time."""
        out: dict[str, dict[str, str] | None] = {}
        for name, (proc, said) in self.of.items():
            with said:
                try:
                    code = proc.wait(max(0.0, self.until - time.monotonic()))
                except subprocess.TimeoutExpired:
                    if not kill_tree(proc.pid):
                        proc.kill()
                    code = None
                said.seek(0)
                out[name] = _tips(os.fsdecode(said.read())) if code == 0 else None
        self.of = {}
        return out


def _tips(said: str) -> dict[str, str]:
    """The branches of the answer, and the one its HEAD names, whatever that is called."""
    out, head, at = {}, None, None
    for line in said.splitlines():
        value, _, ref = line.partition("\t")
        if ref == "HEAD":
            if value.startswith("ref: refs/heads/"):
                head = value.removeprefix("ref: refs/heads/")
            else:
                at = value
        elif ref.startswith("refs/heads/"):
            out[ref.removeprefix("refs/heads/")] = value
    return {head: at, **out} if head and at else out


def _shown(x: dict) -> str:
    was, now = ((x[k] or "")[:12] for k in ("from", "to"))
    return f"{holds.plain(x['branch'])} " + ("is gone" if not now else f"{was or '?'}..{now}")


def from_here(record: dict) -> list[dict]:
    """The main branches that this repository shows were pushed from here while the run worked."""
    return [x for x in (record.get("remote_main") or {}).get("moved") or [] if x["here"]]


def said(record: dict) -> str:
    """For whoever leads, and the person."""
    kept = "" if record["remote_main"].get("not_kept") else "; then the person types what `ccx held` shows"
    return (f"while this run worked, the main branch of the project's remote was changed from this repository "
            f"({', '.join(map(_shown, from_here(record)))}): by this run, or by somebody else at work here. Landing work there is for the "
            f"person to decide, so tell them; do not push anything to put it right yourself. Look at those commits first{kept}")


def stopped(record: dict) -> str:
    """Why the run is no ordinary "done": this, what outside.py saw, or both."""
    return "; ".join([*([said(record)] if from_here(record) else []), *([outside.said(record)] if outside.stops(record) else [])])


def note(out: dict, record: dict) -> None:
    """Put it on a receipt, or on the line of one step of many; with what outside.py saw."""
    found = record.get("remote_main") or {}
    if from_here(record):
        out["needs_lead"] = "; ".join(x for x in (out.get("needs_lead"), f"{MOVED}: {said(record)}") if x)
    if there := [x for x in found.get("moved") or [] if not x["here"]]:
        line = f"moved meanwhile: {', '.join(map(_shown, there))}. Nothing here shows who did it: this run, or anybody else"
        out["remote_main"] = "; ".join(dict.fromkeys(x for x in (out.get("remote_main"), line) if x))
    if found.get("not_checked"):
        why = "" if any(outside.GONE in x for x in found["not_checked"]) else ": no answer, or none in time"
        out["remote_main_not_checked"] = f"nobody looked whether the main branch moved on {', '.join(map(holds.plain, found['not_checked']))}{why}"
    outside.note(out, record)


def carry(before: dict, record: dict) -> None:
    """What was seen in the run `record` goes on from belongs to the same work."""
    outside.carry(before, record)
    if was := before.get("remote_main"):
        now = record.get("remote_main") or {}
        unknown = list(dict.fromkeys([*(was.get("not_checked") or []), *(now.get("not_checked") or [])]))
        record["remote_main"] = {**now, "moved": [*was["moved"], *(now.get("moved") or [])], **({"not_checked": unknown} if unknown else {})}


class Watch:
    """From before the sub-agent starts until its run has ended. Never the end of a run: what cannot be looked at is said."""

    def __init__(self, cwd: Path, cfg: dict):
        from .autonomy import settings
        self.cwd, self.patterns = cwd, settings(cfg)["protected"]
        self.remotes, self.more, self.pairs, self.asked, self.failed, self.noted = [], [], [], None, False, set()
        self.began, self.late = int(time.time()) - 1, None
        try:
            if not holds.repo_dirs(cwd) or not (found := _addresses(cwd)):
                return
            names = sorted(found, key=lambda x: (x != "origin", x))
            self.remotes, self.more = names[:REMOTES], names[REMOTES:]
            self.pairs = _no_push(cwd, found)
            self.noted = set(self._log())
            self.asked = _Asked(cwd, self.remotes, self.patterns)
        except Exception:  # noqa: BLE001
            self.failed = True

    def env(self, env: dict[str, str]) -> None:
        """For what a sub-agent starts, beside the settings that are there already. The last thing before it starts: the first look is over then."""
        if self.asked and self.late is None:
            self.late = self.asked.late(time.monotonic() + FIRST)
        if self.pairs:
            env["GIT_CONFIG_PARAMETERS"] = " ".join(x for x in (env.get("GIT_CONFIG_PARAMETERS", "").strip(), _quoted(self.pairs)) if x)

    def beforehand(self) -> str | None:
        """Said once to whoever starts jobs from here, however many."""
        global _told
        if not self.pairs or _told:
            return None
        _told = True
        return ("an ordinary `git push` to this project's remotes does not go through from a job that may change files; ccx looks before and "
                "after whether their main branch moved")

    def settle(self, run_id: str, record: dict) -> bool:
        """Write down what moved. True: from this repository, so the run is no ordinary "done"."""
        if not self.remotes and not self.failed:
            return False
        try:
            moved, unknown = self._moved()
        except Exception:  # noqa: BLE001
            moved, unknown = [], self.remotes or ["the project's remotes"]
        unknown = [*unknown, *self.more]
        record["remote_main"] = {"moved": moved, **({"not_checked": unknown} if unknown else {})}
        if not (here := from_here(record)):
            return False
        try:
            holds.hold(KIND, self.cwd, look_at=(holds.repo_dirs(self.cwd) or (self.cwd,))[0], names=[x["branch"] for x in here],
                       run_id=run_id, why=f"while run {run_id} worked, commits were pushed from this repository to the main branch of "
                                          "the project's remote: by that run, or by somebody else at work here")
        except OSError:                      # the receipt says it all the same
            record["remote_main"]["not_kept"] = True
        return True

    def unseen(self, record: dict) -> None:
        """In place of `settle`, for a run whose ccx was gone when it ended: what nobody looked at again."""
        if self.remotes or self.failed:
            record["remote_main"] = {"moved": [], "not_checked": [f"the project's remotes {outside.GONE}"]}

    def _moved(self) -> tuple[list[dict], list[str]]:
        """(the branches that are elsewhere now, the remotes of which nobody knows)."""
        end = time.monotonic()
        if self.asked:
            self.asked.until = end                           # it was waited for already
        before = self.asked.answer() if self.asked else {}
        known = [x for x in self.remotes if before.get(x) is not None]
        after = _Asked(self.cwd, known, self.patterns, end + TIMEOUT).answer() if known else {}
        log = [x for x in self._log() if x not in self.noted and x[4] >= self.began]
        out, unknown = [], []
        for name in self.remotes:
            was, now = before.get(name), after.get(name)
            pushed = {b: at for of, b, at, what, _ in reversed(log) if of == name and what.startswith("update by push")}
            if was is None or now is None:
                unknown.append(name)
                was, now = {}, {b: at for b, at in pushed.items() if self._main(b)}
            for branch, new in now.items():
                old = was.get(branch)
                if branch in pushed and new == old:          # the first look came after it
                    old = None
                if new != old and (old or branch in pushed or self._main(branch)):       # else it only became the default
                    out.append({"branch": f"{name}/{branch}", "from": old, "to": new, "here": branch in pushed or self._from_here(new, log)})
            out += [{"branch": f"{name}/{b}", "from": old, "to": None, "here": False} for b, old in was.items() if b not in now and self._main(b)]
            if name in (self.late or ()) and name not in unknown and not any(x["branch"].startswith(f"{name}/") for x in out):
                unknown.append(name)                         # it may have moved before the first answer
        return out, unknown

    def _main(self, branch: str) -> bool:
        return any(fnmatch.fnmatchcase(branch, x) for x in self.patterns)

    def _log(self, *of: str) -> list[tuple[str, str, str, str, int]]:
        """What git here noted about the remotes' branches (or `of`), newest first: (remote, branch, commit, what, when). One git, however
        many branches there are."""
        said = _git(self.cwd, "log", "-g", "-n", str(NOTED), "--date=unix", "--format=%H%x09%gD%x09%gs",
                    *(of or [f"--remotes={x}" for x in self.remotes]), "--")
        out = []
        for commit, at, what in (x.split("\t", 2) for x in said.splitlines() if x.count("\t") >= 2):
            ref, _, when = at.removesuffix("}").rpartition("@{")
            name = next((x for x in self.remotes if ref.startswith(f"refs/remotes/{x}/")), "")
            if (name or of) and when.isdigit():
                out.append((name, ref.removeprefix(f"refs/remotes/{name}/"), commit, what, int(when)))
        return out

    def _from_here(self, commit: str, log: list[tuple[str, str, str, str, int]]) -> bool:
        """It is in this repository and came there neither from the remote meanwhile nor before; or it was made here meanwhile."""
        if not _git(self.cwd, "rev-parse", "--quiet", "--verify", f"{commit}^{{commit}}"):
            return False
        if any(x[2] == commit for x in self.noted):          # also when it was made a second before this began
            return False
        if not any(at == commit and not what.startswith("update by push") for _, _, at, what, _ in log):
            return True
        return any(at == commit and (what.startswith(("commit", "cherry-pick", "revert")) or "Merge made by" in what) and when >= self.began for _, _, at, what, when in self._log("--branches", "HEAD"))


def begin(cwd: Path, cfg: dict) -> Watch:
    """At the first start of a run that may change files, and said to whoever started it."""
    watch = Watch(cwd, cfg)
    if line := watch.beforehand():
        print(f"ccx: {line}", file=sys.stderr, flush=True)
    return watch
