"""What a write run left in the repository's git config (#1656): a warning, or a stop until a person has looked.

`.git/config` is in no diff, and some of its keys name programs git starts by itself, say where a push goes or who a
commit is by. Codex keeps `.git` read-only in its workspace-write sandbox; Claude's edit tools do too, but ccx lets its
write runs call `git` and `python`. Blocking the file is no way out: `git push -u`, `git checkout --track` and `git
branch -m` write it and fail when they cannot. So it is read before and after, and what those commands do not write is
named. Key names only: a value can hold a token, and so can the middle part of a key (`url.https://<token>@…`).

A few keys make git start a program by itself, or read its settings or an address from somewhere else (`RISKY`). When
one of those changed, the next git command in that repository could run what the sub-agent wrote, so the run ends
there: no check, no review, and `runners.git_exe` gives ccx no git in that repository until a person has looked and
said so (`holds.py`, `ccx held --kind git --ok`). ccx never puts the file back.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Set
from contextlib import suppress
from pathlib import Path

from . import holds
from .runners import exe_path, git_exe, real_objects

# what `git push -u`, `git checkout --track`, `git branch -m`, `git submodule add` / `init` and editors write
ORDINARY = re.compile(r"branch\..+\.(?:merge|rebase|description|vscode-merge-base)|submodule\..+\.(?:url|active)",
                      re.I | re.S)
REMOTE = re.compile(r"branch\..+\.(?:push)?remote", re.I | re.S)    # ordinary with the name of a remote, not an address
UPDATE = re.compile(r"submodule\..+\.update", re.I | re.S)          # ordinary with one of git's words, not a command
UPDATES = {"checkout", "rebase", "merge", "none"}
# Every key in git's own documentation (git-config, 2.54) whose value is a program git starts, or that sends git to
# other settings, another address or another working tree; and git-lfs's two that name programs.
RISKY = re.compile(r"""
    alias\..+ | hook\..+ | pager\..+
  | core\.(?:alternaterefscommand|askpass|editor|fsmonitor|gitproxy|hookspath|pager|sshcommand|worktree)
  | sequence\.editor | interactive\.difffilter | init\.templatedir | gc\.recentobjectshook
  | uploadpack\.packobjectshook | imap\.tunnel
  | credential\.(?:.+\.)?helper
  | diff\.external | diff\..+\.(?:command|textconv) | merge\..+\.driver | filter\..+\.(?:clean|smudge|process)
  | (?:diff|merge)tool\..+\.(?:cmd|path) | guitool\..+\.cmd
  | gpg\.(?:.+\.)?program | gpg\.ssh\.defaultkeycommand
  | (?:browser|man)\..+\.(?:cmd|path) | (?:web|help)\.browser | man\.viewer
  | instaweb\.(?:browser|httpd|modulepath)
  | sendemail\.(?:.+\.)?(?:smtpserver|sendmailcmd|tocmd|cccmd|headercmd)
  | tar\..+\.command | trailer\..+\.(?:command|cmd)
  | remote\..+\.(?:receivepack|uploadpack|vcs) | submodule\..+\.update
  | include\.path | includeif\..+\.path | url\..+\.(?:push)?insteadof | protocol\.(?:.+\.)?allow
  | lfs\.(?:customtransfer|extension)\..+
""", re.I | re.S | re.X)
PLAIN = re.compile(r"[\w./+-]{1,60}")     # a middle part shown as it is; anything else becomes "…"
UNREADABLE = "(git cannot read this file)"
MOVED = "(`.git` leads to another repository)"
NOT_KEPT = "(ccx could not write down that it stopped here)"
NOT_READ = "(ccx cannot read what it stopped earlier)"
KEPT = 50

Dirs = tuple[Path, Path]        # (the git folder the worktrees share, this working tree's own one)


class State(dict):
    """config file -> its keys, None when it cannot be read. Of every git folder from the run's folder up, `taken` (the
    one git goes by) first: a run can make git pass over that one and take another. `asked`: what git itself says."""
    taken: Dirs | None = None
    asked: Dirs | None = None
    ids: Set[str] = frozenset()     # of `taken`: a run can rename the folder around it
    leads: dict[Path, Dirs | None] = {}     # the other working trees of that repository (holds.leads)


def _files(common: Path, own: Path) -> tuple[Path, Path, Path]:
    # the main working tree's own file too: a run in a linked one can write it
    return common / "config", common / "config.worktree", own / "config.worktree"


def _worktrees(taken: Dirs | None) -> list[Path]:
    """The own files of all its linked worktrees: a run in one of them, or in the main one, can write another one's."""
    try:
        return sorted(taken[0].glob("worktrees/*/config.worktree")) if taken else []
    except OSError:
        return []


def _folders(cwd: Path) -> tuple[Dirs | None, list[Dirs]]:
    """(the one git takes, every one from `cwd` up)."""
    try:
        found = holds.repo_dirs(cwd)
        return found and found[1:], holds.git_folders(cwd)
    except (OSError, ValueError, RuntimeError):
        return None, []


def _ask(cwd: Path) -> Dirs | None:
    """`taken` in git's own words, None when it takes none or refuses. ccx reads the folders by itself as well, for it
    has to know them where it must not start git; this is for what git reads in another way. These two questions start
    no program, whatever the config says: no index, no working tree, no alias, no pager."""
    cwd = next((x for x in (cwd, *cwd.parents) if x.is_dir()), cwd)         # a run can move the folder it started in
    r = subprocess.run([git_exe(cwd), "rev-parse", "--git-common-dir", "--absolute-git-dir"], cwd=cwd,
                       capture_output=True, stdin=subprocess.DEVNULL, env=real_objects(), timeout=20)
    said = [os.fsdecode(x.rstrip(b"\r")) for x in r.stdout.split(b"\n")]
    try:
        return ((cwd / said[0]).resolve(), Path(said[1]).resolve()) if r.returncode == 0 and len(said) == 3 else None
    except (OSError, ValueError, RuntimeError):
        return None


def _same(a: Dirs | None, b: Dirs | None) -> bool:
    try:
        return a == b or bool(a and b) and all(os.path.samefile(x, y) for x, y in zip(a, b, strict=True))
    except OSError:
        return False


def _read(path: Path) -> dict[str, list[str]] | None:
    try:
        if not path.exists():
            return {}
    except OSError:                                      # in a folder that is closed to us (Python up to 3.13)
        return None
    # from the top of the drive: inside a repository git reads that one's config first, and stops if it is broken.
    # With the files it includes: a change there counts as much, and only `include.path` would show
    r = subprocess.run([exe_path("git"), "config", "--file", str(path), "--includes", "--list", "-z"],
                       cwd=path.anchor or None, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, env=real_objects(), timeout=20)
    if r.returncode != 0:
        return None
    out: dict[str, list[str]] = {}
    for item in r.stdout.split("\0"):
        if item:
            key = item.partition("\n")[0]
            out.setdefault(key, []).append(item[len(key):])       # "\n…"; "" for a key without `=`, which means true
    return out


def state(cwd: Path) -> State | None:
    """The repository's own config files as they are now; empty outside a repository, None when git cannot be run. It
    holds the values: keep it in memory, never write it to a record."""
    taken, all_of_them = _folders(cwd)
    try:
        out = State({f: _read(f) for dirs in ([taken] if taken else []) + all_of_them for f in _files(*dirs)})
        out |= {f: _read(f) for f in _worktrees(taken) if f not in out}
    except (OSError, subprocess.SubprocessError):
        return None
    out.taken, out.ids = taken, holds.ids_of(taken or ())
    out.leads = holds.leads(taken[0]) if taken else {}
    try:
        out.asked = _ask(cwd)
    except holds.Held:
        pass                                             # nothing goes on here either way
    except (OSError, subprocess.SubprocessError):
        return None if out else out                      # without git there is nothing to compare outside a repository
    return out


def _shown(key: str) -> str:
    section, _, rest = key.partition(".")
    middle, dot, name = rest.rpartition(".")
    return f"{section}.{middle if PLAIN.fullmatch(middle) else '…'}.{name}" if dot else key


def _ordinary(key: str, values: list[str], remotes: set[str]) -> bool:
    if REMOTE.fullmatch(key):
        return {v.strip() for v in values} <= remotes
    if UPDATE.fullmatch(key):
        return {v.strip() for v in values} <= UPDATES
    return bool(ORDINARY.fullmatch(key))


def _changes(before: State | None, cwd: Path | None) -> tuple[set[str], set[str], Path | None]:
    """(all names, those of them git would act on by itself, the file to look at for those)."""
    names: set[str] = set()
    risky: set[str] = set()
    look_at = None
    if before is None:
        return names, risky, look_at
    look = dict(before)
    now = None
    if cwd:
        now, _ = _folders(cwd)
        if now and not before.taken:                     # made during the run, or put right: all in it is new to git
            look |= {f: {} for f in _files(*now)}
        elif now != before.taken:
            risky.add(MOVED)
            look_at = _files(*(now or before.taken))[0]
        if before.taken:                                 # git in another working tree of this repository
            for place, dirs in holds.leads(before.taken[0], before.leads).items():
                if dirs != before.leads[place] if place in before.leads else not dirs or dirs[0] != before.taken[0]:
                    risky.add(MOVED)
                    look_at = look_at or (_files(*dirs)[0] if dirs else place)
            look |= {f: {} for f in _worktrees(before.taken) if f not in look}
    mine = _files(*before.taken) if before.taken else ()     # elsewhere only what git acts on is worth a word
    after: State = State()
    for path in look:
        if path in mine or os.path.lexists(path.parent):     # else that repository or worktree is gone
            try:
                after[path] = _read(path)
            except (OSError, subprocess.SubprocessError):
                after[path] = None

    def moved(k: str) -> bool:                           # `git sparse-checkout` takes it out of the one into the other
        one, other = ([v for f in mine[:2] for v in (x.get(f) or {}).get(k, [])] for x in (before, after))
        return k == "core.worktree" and one == other
    for path, new in after.items():
        old = look[path]
        if new is None:
            if old is not None:
                risky.add(UNREADABLE)
                look_at = look_at or path
            continue
        only_risky = path not in mine or old is None
        if old is None:                                  # nobody can say what was in it
            names |= {UNREADABLE} if path in mine else set()
            old = {}
        if path not in mine and path.name == "config.worktree":     # `git worktree add` copies what another one has
            old = old | {k: v for f, x in before.items() if f.name == path.name and x for k, v in x.items()
                         if v == new.get(k)}
        remotes = {".", *(k.split(".", 1)[1].rpartition(".")[0] for k in {*old, *new} if k.startswith("remote."))}
        for k in {*old, *new}:
            if old.get(k) != new.get(k) and not _ordinary(k, new.get(k, []), remotes):
                if RISKY.fullmatch(k):
                    if path in mine and moved(k):
                        continue
                    risky.add(_shown(k))
                    look_at = look_at or path
                elif not only_risky:
                    names.add(_shown(k))
    if cwd and not risky:                                # git is asked only where nothing speaks against starting it
        try:
            asked = _ask(cwd)
        except holds.Held:
            return names, risky, look_at                 # somebody else's run: settle says so
        except (OSError, subprocess.SubprocessError):
            asked = None
        # where git took none before (or refused), it may take what ccx sees there as well
        if not _same(asked, before.asked) and (before.asked or not _same(asked, now)):
            risky.add(MOVED)
            look_at = _files(*(asked or before.taken or before.asked))[0]
    return names | risky, risky, look_at


def changed(before: State | None, cwd: Path | None = None) -> list[str]:
    """The names of the keys added, changed or removed since `before`, without what ordinary git commands write."""
    return sorted(_changes(before, cwd)[0])[:KEPT]


def settle(before: State | None, cwd: Path, run_id: str | None, record: dict, by: str = "") -> bool:
    """Write what changed since `before` into the run's record (`by`: what did it, when it is no run). True when git
    would act on some of it by itself: the repository is then held (holds.py) until a person has looked. True as well
    when somebody else's run got it held in the meantime: what comes next would start git there all the same."""
    names, risky, look_at = _changes(before, cwd)
    if names:
        # the ones that stop the run first: they are not what the limit leaves out
        record["git_config_changed"] = [*sorted(risky), *sorted(names - risky)][:KEPT]
    if risky:
        record["git_held"] = sorted(risky)[:KEPT]
        try:
            holds.hold("git", cwd, look_at=look_at, names=record["git_held"], run_id=run_id,
                       repo=before.taken and before.taken[0], also=look_at.parent, ids=before.ids,
                       why="ccx starts no git and no sub-agent in this repository, and you should run no git there "
                           f"either, because {by or f'run {run_id}'} changed settings that make git start a program or "
                           "read from another place")
        except OSError:                          # the hub cannot be written: this one ends all the same, and says so
            record["git_held"] = [NOT_KEPT, *record["git_held"]][:KEPT]
            with suppress(OSError, ValueError):      # at once: there may be no receipt. That log can be full as well
                print(f"ccx: {said_held(record['git_held'])}", file=sys.stderr, flush=True)
    elif other := holds.held(cwd, "git"):
        record["git_held"] = [NOT_READ] if other["kind"] is None else (other["names"] or [UNREADABLE])[:KEPT]
        if other.get("unwritten"):
            record["git_held"] = [NOT_KEPT, *record["git_held"]][:KEPT]
    return bool(record.get("git_held"))


def not_kept(record: dict) -> bool:
    """The run was stopped, and ccx could write that down nowhere: its next process would start git there."""
    return (record.get("git_held") or [])[:1] == [NOT_KEPT]


def way_out(record: dict) -> str:
    """What a person does about `git_held`, after "a person": for the lines that point to said_held."""
    if not_kept(record):
        return "looks at .git/config and lets ccx write to its hub again"
    return "looks at the file `ccx held` names, then types `ccx held --kind git --ok`"


def note(out: dict, names: list[str] | None, held: list[str] | None = None) -> None:
    """Put them on a receipt. Without `held` it is a warning, which changes no result and no gate."""
    if names:
        out["git_config_changed"] = names
    if held:
        out["git_held"] = held
    if names or held:
        out["needs_lead"] = (((out["needs_lead"] + "; ") if out.get("needs_lead") else "")
                             + (said_held(held) if held else said(names)))


def said(names: list[str]) -> str:
    return (f"git_config: the repository's git config changed during this run ({holds.listed(names)}); it "
            "is in no diff and `ccx undo` does not put it back: look at it before you run git here")


def said_held(names: list[str]) -> str:
    if names[:1] == [NOT_READ]:
        return ("git_config: ccx cannot read one of its own records of what it stopped until a person has looked, so it "
                "starts no git and no sub-agent anywhere, and nothing more was checked, reviewed or accepted: `ccx held` "
                "names the file; ask the person to look at it and then type `ccx held --kind git --ok` in a terminal")
    return (f"git_config: settings that make git start a program or read from another place changed while this ran "
            f"({holds.listed(names)}); nothing was checked, reviewed or accepted after that, and "
            + ("the next run would not know of it: start no git and no sub-agent in this repository until a person "
               "has opened its .git/config in an editor and put right what is not wanted" if names[:1] == [NOT_KEPT] else
               "ccx starts no git and no sub-agent in this repository until a person has looked: run no git here "
               "either, ask the person to open the file `ccx held` names in an editor and then type "
               "`ccx held --kind git --ok` in a terminal"))
