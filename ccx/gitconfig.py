"""What a write run left in the repository's git config (#1656): a warning, or a stop until a person has looked.

`.git/config` is in no diff, and some of its keys name programs git starts by itself, say where a push goes or who a
commit is by. Codex keeps `.git` read-only in its workspace-write sandbox; Claude's edit tools do too, but ccx lets its
write runs call `git` and `python`. Blocking the file is no way out: `git push -u`, `git checkout --track` and `git
branch -m` write it and fail when they cannot. So it is read before and after, and what those commands do not write is
named. Key names only: a value can hold a token, and so can the middle part of a key (`url.https://<token>@…`).

A few keys make git start a program by itself, or read its settings or an address from somewhere else (`RISKY`). When
one of those changed, the next git command in that repository could run what the sub-agent wrote, so the run ends
there: no check, no review, and `git_exe` gives ccx no git in that repository until a person has looked and said so
(`ccx git-config --ok`). ccx never puts the file back.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .config import hub_dir
from .runners import exe_path, real_objects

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
SHOWN, KEPT = 10, 50

State = dict[Path, "dict[str, list[str]] | None"]     # None: git cannot read the file


class GitHeld(FileNotFoundError):
    """No git here for now. A FileNotFoundError, as when git is not installed: who can do without git goes on."""


def _dirs(cwd: Path) -> tuple[Path, Path, Path] | None:
    """(the folder with `.git`, the shared git folder, this working tree's own one), found without starting git: git
    reads the repository's config before it answers anything."""
    try:
        at = Path(cwd).resolve()
        for top in (at, *at.parents):
            own = top / ".git"
            if own.is_file():
                to = own.read_text(encoding="utf-8", errors="replace").partition("gitdir:")[2].strip()
                own = (top / to).resolve()
            elif not own.is_dir():
                if not ((top / "HEAD").is_file() and (top / "objects").is_dir() and (top / "refs").is_dir()):
                    continue
                own = top                                    # a bare repository, or the git folder itself
            link = own / "commondir"
            return top, (own / link.read_text(encoding="utf-8").strip()).resolve() if link.is_file() else own, own
    except (OSError, ValueError):
        pass
    return None


def _read(path: Path) -> dict[str, list[str]] | None:
    if not path.exists():
        return {}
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
    """The repository's own config files as they are now; None outside a repository or when git cannot be run. It holds
    the values: keep it in memory, never write it to a record."""
    found = _dirs(cwd)
    if not found:
        return None
    _, common, own = found
    try:
        # the main working tree's own file too: a run in a linked one can write it
        return {f: _read(f) for f in (common / "config", common / "config.worktree", own / "config.worktree")}
    except (OSError, subprocess.SubprocessError):
        return None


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


def _changes(before: State | None, cwd: Path | None) -> tuple[set[str], set[str]]:
    """(all names, those of them git would act on by itself)."""
    names: set[str] = set()
    risky: set[str] = set()
    now = _dirs(cwd) if before and cwd else None
    if before and cwd and (not now or now[1] / "config" not in before or now[2] / "config.worktree" not in before):
        risky.add(MOVED)
    for path, old in (before or {}).items():
        try:
            new = _read(path)
        except (OSError, subprocess.SubprocessError):
            new = None
        if old is None or new is None:
            if (old is None) != (new is None):
                (risky if new is None else names).add(UNREADABLE)
            continue
        remotes = {".", *(k.split(".", 1)[1].rpartition(".")[0] for k in {*old, *new} if k.startswith("remote."))}
        for k in {*old, *new}:
            if old.get(k) != new.get(k) and not _ordinary(k, new.get(k, []), remotes):
                (risky if RISKY.fullmatch(k) else names).add(_shown(k))
    return names | risky, risky


def changed(before: State | None, cwd: Path | None = None) -> list[str]:
    """The names of the keys added, changed or removed since `before`, without what ordinary git commands write."""
    return sorted(_changes(before, cwd)[0])[:KEPT]


def settle(before: State | None, cwd: Path, run_id: str, record: dict) -> bool:
    """Write what changed since `before` into the run's record. True when git would act on some of it by itself: the
    repository is then held (`git_exe`) until a person has looked."""
    names, risky = _changes(before, cwd)
    if names:
        # the ones that stop the run first: they are not what the limit leaves out
        record["git_config_changed"] = [*sorted(risky), *sorted(names - risky)][:KEPT]
    if risky:
        record["git_held"] = sorted(risky)[:KEPT]
        _hold(before, cwd, run_id, record["git_held"])
    return bool(risky)


def _holds() -> Path:
    return hub_dir() / "ccx" / "git-held"


def _hold(before: State, cwd: Path, run_id: str, names: list[str]) -> None:
    now = _dirs(cwd)
    common = next(iter(before)).parent
    names = sorted({*names, *(n for h in holds() if str(common) in (h["places"] or ()) for n in h["names"])})
    places = {str(common), *(map(str, now[:2]) if now else ()), str(Path(cwd).resolve())}
    f = _holds() / (hashlib.sha256(str(common).encode("utf-8")).hexdigest()[:16] + ".json")
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"config": str(common / "config"), "places": sorted(places), "names": names,
                               "run_id": run_id, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, f)


def holds() -> list[dict]:
    """The repositories ccx starts no git in, each with its file. A hold that cannot be read still holds: which
    repository it is for is then unknown, so `places` is None and it stands for every one."""
    try:
        files = sorted(_holds().glob("*.json"))
    except OSError:
        return []
    out = []
    for f in files:
        try:
            h = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(h, dict) or not isinstance(h.get("places"), list):
                raise ValueError("not a hold")
        except FileNotFoundError:
            continue                                     # a person's `--ok` just now
        except (OSError, ValueError):
            h = {"config": "(unknown)", "places": None, "names": [], "run_id": None}
        out.append({**h, "file": f})
    return out


def held(cwd: Path | str | None = None) -> dict | None:
    """The hold on the repository `cwd` is in, if there is one."""
    if not (found := holds()):
        return None
    at = Path(cwd or ".").resolve()
    dirs = _dirs(at)
    here = {str(at), *(map(str, dirs[:2]) if dirs else ())}
    return next((h for h in found if h["places"] is None or here & set(h["places"])), None)


def repo_root(cwd: Path) -> Path:
    """The main checkout's folder, without starting git (learn.cp_root while the repository is held)."""
    found = _dirs(cwd)
    return found[1].parent if found else Path(cwd)


def why(h: dict) -> str:
    names = h.get("names") or []
    return (f"run {h.get('run_id') or '?'} changed settings in {h['config']} that make git start a program or read "
            f"from another place ({_listed(names)}), so ccx starts no git and no sub-agent in this repository until a "
            "person has looked at that file (open it in an editor, do not run git there), put right what is not wanted, "
            "and typed `ccx git-config --ok` in a terminal")


def git_free(cwd: Path | str | None = None) -> None:
    """GitHeld while the repository `cwd` is in is held."""
    if h := held(cwd):
        raise GitHeld("git_config: " + why(h))


def git_exe(cwd: Path | str | None = None) -> str:
    """`exe_path("git")` for a git command that runs in `cwd`: every one ccx starts in a project goes through here.
    GitHeld while that repository is held."""
    git_free(cwd)
    return exe_path("git")


class AsksFirst:
    """`subprocess` for a skill script that ccx loads (the copy in the hub may be an older one): its git commands ask
    first like ccx's own. GitHeld is an OSError, which it takes for a missing git."""
    def __getattr__(self, name: str):
        return getattr(subprocess, name)

    def run(self, argv, **kwargs):
        if argv[0] == "git":
            argv = [git_exe(kwargs.get("cwd")), *argv[1:]]
        return subprocess.run(argv, **kwargs)


def note(out: dict, names: list[str] | None, held: list[str] | None = None) -> None:
    """Put them on a receipt. Without `held` it is a warning, which changes no result and no gate."""
    if names:
        out["git_config_changed"] = names
        if held:
            out["git_held"] = held
        out["needs_lead"] = (((out["needs_lead"] + "; ") if out.get("needs_lead") else "")
                             + (said_held(held) if held else said(names)))


def _listed(names: list[str]) -> str:
    return ", ".join(names[:SHOWN]) + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")


def said(names: list[str]) -> str:
    return (f"git_config: the repository's git config changed during this run ({_listed(names)}); it "
            "is in no diff and `ccx undo` does not put it back: look at it before you run git here")


def said_held(names: list[str]) -> str:
    return (f"git_config: settings that make git start a program or read from another place changed during this run "
            f"({_listed(names)}); nothing was checked, reviewed or accepted after that, and ccx starts no git and no "
            "sub-agent in this repository until a person has looked: run no git here either, ask the person to open "
            "the repository's .git/config in an editor and then type `ccx git-config --ok` in a terminal")
