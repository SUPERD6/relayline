"""What git leaves out of a new worktree and the project's check needs there. The project names it in `.worktreeinclude`
in its top folder: .gitignore syntax, and only what git ignores too. Claude Code and orca read the same file for their own
worktrees. Nothing is brought where there is no such file.

  * a dependency folder (`node_modules`, a Python virtual environment) is linked, see `_link`
  * anything else is copied: small local settings, not data
  * what may hold a key stays behind: the AI that reads the worktree may be another company's

Never stops a run: what could not be brought is said, and the worktree is used without it."""
from __future__ import annotations

import filecmp
import json
import locale
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from .gitpaths import is_link_or_reparse, path_stays_inside
from .keyfiles import is_key
from .printed import one_line
from .runners import git_exe, real_objects
from .transcript import readings, without_keys

INCLUDE = ".worktreeinclude"
MAX_FILES, MAX_BYTES, MAX_ONE = 500, 50_000_000, 5_000_000
GIT_TIMEOUT = 30
_TROUBLE = (OSError, ValueError, RuntimeError, IndexError, subprocess.SubprocessError)   # RuntimeError: a loop of links (3.11, 3.12)
KEYS = "may hold keys"
OWN_CACHES = {".cache", ".vite", ".vite-temp"}      # of node_modules: written by every run of a tool, so not shared
_KEY_NAMED = re.compile(r"secret|credential|passw|token(?!iz)|(?:^|/)\.(?:docker|kube|azure)/", re.I)
# A key's name with a value: "password": "x" (JSON), SECRET_KEY = 'x' (Python), 'PASSWORD' => 'x' and
# define('AUTH_KEY', 'x') (PHP), <password>x</password>; or a login or a key in an address. A bare number, true/false or
# null is a setting (`max_tokens: 4096`), but not behind a password's whole name. Beside what ccx masks in a text
# (`without_keys`): one file too many left out costs a line, a key handed over cannot be taken back
_KEY_IN = re.compile(r"""
    (?: passw | pass(?:phrase|code) | (?<!by)(?<!com)pass(?![a-z]) | auth(?![a-z]) (?!["']?[ \t]*[:=][ \t]*\{[ \t]*\r?$) | pwd | secret | credential | token(?!iz) | authorization
      | (?:api|app|access|private|auth|account|encrypt\w{0,3}|sign\w{0,3}|license|master)[_.-]?key
      | client-key-data | (?:jwt|ssh|hmac|shared|webhook)[_.-]?keys? | (?:[a-z0-9][_.-]key | (?-i:[a-z0-9]Key)) (?=s?(?![a-z]))
        (?<!primary.key)(?<!foreign.key)(?<!partition.key)(?<!sort.key)(?<!cache.key)(?<!public.key)(?<!index.key)
        (?<!primaryKey)(?<!foreignKey)(?<!partitionKey)(?<!sortKey)(?<!cacheKey)(?<!publicKey)(?<!indexKey) )
    \w{0,40}+ (?: ["']? \]? [ \t]*+ (?: =>?+ | :=?+ | > ) (?: [ \t]*+ \r?\n (?=[ \t]) )?
      | ["'][ \t]*+ (?: , | value[ \t]*= ) ) [ \t]*+
    (?: ["'][^"'\n] | (?! \{[ \t]*\} | \[[ \t]*\] | (?:true|false|yes|no|on|off|none|null|-?[\d.]+) (?:[\s,;}\])<]|$) ) [^\s"',;}<] )
    | (?: passw(?:or)?d | passcode | pwd ) ["']? [ \t]*+ [:=] [ \t]*+ \d{4}
    | ^ [ \t]* (?: requirepass | password | passwd ) [ \t]++ (?![:=]) \S | (?<!\w)--?pass(?:word|wd)?[ \t]++ (?!-) \S
    | (?: 密码 | 口令 | 密钥 ) [ \t]*+ [:=：＝] [ \t]*+ \S
    | ://[^/\s:@]*:[^/\s@]+@ | ://[^/\s:@]{16,}@ | [?&]sig=
    | hooks\.slack\.com/services/ | discord(?:app)?\.com/api/webhooks/""", re.I | re.X | re.M)


def bring(root: Path, wt: Path, *, include: Path | None = None, link: bool = True) -> dict:
    """Into the new worktree `wt` of the checkout `root`: {"linked": [...], "copied": [...], "skipped": ["name: why"]}, each
    only when there is something in it. `include`: the list to go by, for a clean copy for a check; else `wt` is a run's
    worktree, where what git would show as a change stays out. `link` False: a command installs the dependencies there next,
    which through a link would do it to the main checkout's."""
    out: dict[str, list[str]] = {"linked": [], "copied": [], "skipped": []}
    try:
        if names := include or _include(root):
            _bring(root, wt, names, include is None, out, link)
    except _TROUBLE as e:
        out["skipped"].append(f"{INCLUDE}: {e}")
    # a name that is not valid text (POSIX) can be brought but not printed or written to run.json; and it is someone
    # else's text, on its way to a terminal and into a brief
    return {k: [one_line(x.encode("utf-8", "backslashreplace").decode(), 300) for x in v] for k, v in out.items() if v}


def listed(cwd: Path) -> str | None:
    """The project's list as it is now, for a clean copy made later: until then the sub-agent can write a new one."""
    try:
        include = _include(next((x for x in (cwd, *cwd.parents) if (x / ".git").exists()), cwd))
        return include.read_text(encoding="utf-8", errors="replace") if include else None
    except _TROUBLE:
        return None


def _git(cwd: Path, *args: str, names: list[str] | None = None) -> list[str]:
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, capture_output=True, env=real_objects(), timeout=GIT_TIMEOUT,
                       **({"input": "\0".join(names).encode("utf-8", "surrogateescape")} if names is not None
                          else {"stdin": subprocess.DEVNULL}))
    if r.returncode not in (0, 1):            # check-ignore: 1 = none of them
        raise OSError(r.stderr.decode("utf-8", "replace").strip()[:200] or f"git {args[0]} failed")
    return [os.fsdecode(x) if os.name != "nt" else x.decode("utf-8", "replace") for x in r.stdout.split(b"\0") if x]


def _project(root: Path) -> list[Path]:
    """The folders of the project: this checkout, and the main one when this is a worktree of it."""
    if not (root / ".git").is_file():
        return [root]
    return [root, Path(_git(root, "worktree", "list", "--porcelain")[0].splitlines()[0].removeprefix("worktree "))]


def _include(root: Path) -> Path | None:
    """The project's file. One that git does not track is only in the main checkout, not in a worktree of it."""
    return next((x / INCLUDE for x in _project(root) if (x / INCLUDE).is_file()), None)


def _bring(root: Path, wt: Path, include: Path, watched: bool, out: dict, link: bool = True) -> None:
    def ignored(names: list[str]) -> set[str]:
        """Ignored here, and there as well: an older or newer .gitignore must not turn it into a change of the run."""
        found = set(_git(root, "check-ignore", "-z", "--stdin", names=names)) if names else set()
        return found & set(_git(wt, "check-ignore", "-z", "--stdin", names=sorted(found))) if watched and found else found

    listing = ("ls-files", "-z", "--others", "--ignored", f"--exclude-from={include}")
    named = [n for n in _git(root, *listing, "--directory") if not n.startswith(".ccx/")]
    deps = [n for n in named if n.endswith("/") and _is_dependencies(root / n)]
    deps = [n for n in deps if not any(n != d and n.startswith(d) for d in deps)]
    homes = [(x / d).resolve() for x in _project(root) for d in deps]
    if not link:
        out["skipped"] += [f"{n.rstrip('/')}: the project's prepare command installs here" for n in deps]
    for name in deps if link else ():
        why = _link(root, wt, name.rstrip("/"), f"{name}x" in ignored([f"{name}x"]), homes, out["skipped"])
        if why is None:
            out["linked"].append(name.rstrip("/"))
        elif why:
            out["skipped"].append(f"{name.rstrip('/')}: {why}")
    rest = [n for n in named if not any(n.startswith(d) for d in deps)]
    if any(n.endswith("/") for n in rest):
        # what is in the other folders, without those that are repositories of their own ("x/")
        rest = [n for n in _git(root, *listing, "--", ".", *(f":(exclude,literal){d}" for d in deps))
                if not n.endswith("/") and not n.startswith(".ccx/")]
    _copy(root, wt, rest, ignored, watched, out)


def _copy(root: Path, wt: Path, names: list[str], ignored, watched: bool, out: dict) -> None:
    if len(names) > MAX_FILES:
        out["skipped"].append(f"{INCLUDE}: names {len(names)} files, more than {MAX_FILES}; none of them copied")
        return
    there, total = ignored(names), 0
    for n in names:
        src, dst = root / n, wt / n
        if os.path.lexists(dst) or not watched and n not in there:      # not ignored: a file of the work itself
            continue
        try:
            size = src.lstat().st_size
            why = ("git does not ignore it" if n not in there else
                   "a link" if src.is_symlink() or not src.resolve().is_relative_to(root.resolve()) else
                   KEYS if is_key(n) or _KEY_NAMED.search(n) else
                   f"over {MAX_ONE // 1_000_000} MB" if size > MAX_ONE else
                   f"over {MAX_BYTES // 1_000_000} MB in all" if total + size > MAX_BYTES else
                   "its folder leads out of the worktree" if not dst.parent.resolve().is_relative_to(wt.resolve()) else
                   KEYS if _holds_key(src) else "")
            if not why:
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    dst.unlink(missing_ok=True)        # no half a file
                    raise
                total += size
        except OSError as e:                           # locked, unreadable, gone: this one only
            why = e.strerror or str(e)
        if why:
            out["skipped"].append(f"{n}: {why}")
        else:
            out["copied"].append(n)


def _holds_key(f: Path) -> bool:
    raw = f.read_bytes()
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    return any(_KEY_IN.search(x) for x in readings(text)) or without_keys(text) != text


def _login_in(f: Path) -> bool:
    """For a list of packages, where `"js-tokens": "^4.0.0"` is no key: only what looks like one itself."""
    text = f.read_bytes().decode("utf-8", "replace")
    return without_keys(text) != text or bool(re.search(r"://[^/\s:@]*:[^/\s@]+@", text))


def _is_dependencies(folder: Path) -> bool:
    return folder.name == "node_modules" or (folder / "pyvenv.cfg").is_file()


def _link(root: Path, wt: Path, name: str, ignored: bool, homes: list[Path], left: list[str]) -> str | None:
    """A real folder in the worktree whose folders are links to those of `root`, see `_fill`. A single link would not match
    the usual `node_modules/` ignore rule. None = done, "" = it has one already, else why not.
    Symbolic links only: a sandbox that keeps the sub-agent in its folder stops a write through one, which it cannot with a
    hard link; and `git worktree remove` is said to delete what a Windows junction leads to."""
    src, dst = root / name, wt / name
    if os.path.lexists(dst):
        return ""
    if not ignored:                            # uv and Python 3.13 put a .gitignore inside the environment itself
        return "git does not ignore it in the worktree; name it in the .gitignore you commit"
    if _leads_back(src, root, homes):
        return ("it leads back into this checkout (a workspace or an editable install): tests in the worktree would run "
                "this checkout's code, not the change")
    if not dst.parent.resolve().is_relative_to(wt.resolve()):
        return "its folder leads out of the worktree"
    out: list[str] = []
    try:
        dst.mkdir(parents=True)
        _fill(src, dst, name, homes, out)
    except _TROUBLE as e:
        shutil.rmtree(dst, ignore_errors=True)               # removes links, never what they lead to
        return ("Windows lets this account make no links; turn on Developer Mode" if getattr(e, "winerror", 0) == 1314
                else getattr(e, "strerror", None) or str(e))
    left += out
    return None


def _fill(src: Path, dst: Path, name: str, homes: list[Path], left: list[str]) -> None:
    """Real: the folder, the files beside its packages (what is installed, where Python is), and the folders that npm and
    pnpm put more into, so that an install in the worktree adds its own there and leaves the original's alone. A package is
    a link. `homes`: the project's dependency folders, the only place a link may lead to."""
    for child in src.iterdir():
        if child.name in OWN_CACHES or not child.exists():
            continue
        to, at = child.resolve(), dst / child.name           # resolved: `root` may be a worktree with links, and go first
        if not any(to.is_relative_to(x) for x in homes):
            left.append(f"{name}/{child.name}: leads out of the dependency folders")
        elif child.is_dir() and to.parent == src.resolve() and (
                child.name in (".bin", ".pnpm") or child.name.startswith("@") or name.endswith("/.pnpm") and child.name == "node_modules"):
            at.mkdir()
            _fill(child, at, f"{name}/{child.name}", homes, left)
        elif child.is_dir():
            os.symlink(to, at, target_is_directory=True)
        elif why := (KEYS if any(is_key(x) or _KEY_NAMED.search(x) for x in (child.name, to.name)) else
                     "" if child.is_symlink() else
                     "not a file" if not child.is_file() else
                     f"over {MAX_ONE // 1_000_000} MB" if child.stat().st_size > MAX_ONE else
                     KEYS if _login_in(child) else ""):
            left.append(f"{name}/{child.name}: {why}")
        elif child.is_symlink():
            os.symlink(to, at)
        else:
            shutil.copy2(child, at)


def _leads_back(folder: Path, root: Path, homes: list[Path]) -> bool:
    """Would code found through `folder` come from `root` itself, not from its dependency folders (`homes`)? npm / pnpm workspaces and `flit install -s` are links
    to packages beside it; an editable Python install says so in direct_url.json (PEP 610: pip, uv, poetry) and names
    the source in a .pth or finder file."""
    top = root.resolve()

    def back(path: Path) -> bool:
        try:
            to = path.resolve()
        except RuntimeError:                   # a loop of links leads nowhere
            return False
        return to.is_relative_to(top) and not any(to.is_relative_to(x) for x in homes)

    sites = [x for lib in ("lib/py*/site-packages", "Lib/site-packages") for x in folder.glob(lib)]
    if any(back(x) for base in (folder, folder / ".pnpm" / "node_modules", *sites)
           for x in (*base.glob("*"), *base.glob("@*/*"))):
        return True
    for sp in sites:
        for f in sp.glob("*.dist-info/direct_url.json"):
            try:
                from urllib.request import url2pathname          # brings ssl along: not for every hook that loads delegate.py
                said = json.loads(f.read_text(encoding="utf-8"))
                url = urlsplit(said["url"])
                host = "" if url.netloc in ("", "localhost") else "//" + url.netloc      # a Windows share
                if said.get("dir_info", {}).get("editable") and (
                        url.scheme != "file" or back(Path(url2pathname(host + url.path)))):
                    return True
            except (ValueError, KeyError, TypeError, AttributeError):
                return True                    # an install record it cannot read: not taken for safe
        for f in (*sp.glob("*.pth"), *sp.glob("*.egg-link"), *sp.glob("*editable*.py")):
            raw = f.read_bytes()
            for text in {raw.decode("utf-8", "replace"), raw.decode(locale.getencoding(), "replace")}:
                # a .pth line is a path; a finder holds paths as quoted strings
                quoted = re.findall(r"""['"]([^'"\n]+)['"]""", text)
                for x in (*text.splitlines(), *(q.replace("\\\\", "\\") for q in quoted)):
                    x = x.strip()
                    if os.path.isabs(x) and len(x) < 1000 and back(Path(x)):
                        return True
    return False


def _fail(e: OSError) -> None:
    raise e


def still_there(wt: Path, name: str) -> bool:
    """Is what git ignores in `wt` under `name` also in the main checkout, to the byte? Then it goes with `wt` without a loss."""
    try:
        main = _project(wt)[-1]
        if main == wt:
            return False
        files, total = [wt / name], 0
        if files[0].is_dir():
            files = []
            for folder, inside, names in os.walk(wt / name, onerror=_fail):      # one it cannot read: not known to be there
                files += [Path(folder, x) for x in names]
                if len(files) > MAX_FILES or any(is_link_or_reparse(Path(folder, x)) for x in inside):
                    return False
        for x in files:
            other = main / x.relative_to(wt)
            # no link on the way either: main's folder may be one to this very worktree
            if not (path_stays_inside(x, wt) and path_stays_inside(other, main) and x.is_file() and other.is_file()):
                return False
            total += x.stat().st_size
            if total > MAX_BYTES or os.path.samefile(x, other) or not filecmp.cmp(x, other, shallow=False):
                return False
        return bool(files)
    except _TROUBLE:
        return False


def left_out(brought: dict | None) -> str:
    """What the project named and the worktree does not have, for the person and for the AI. "" when nothing."""
    names = (brought or {}).get("skipped") or []
    more = f"; {len(names) - 5} more" if len(names) > 5 else ""
    return f"named in {INCLUDE} but not in the worktree: {'; '.join(names[:5])}{more}" if names else ""


def note(brought: dict) -> str:
    """One line for the person who starts the run."""
    bits = [f"{k} {', '.join(brought[k]) if len(brought[k]) < 6 else f'{len(brought[k])} {what}'}"
            for k, what in (("linked", "folders"), ("copied", "files")) if brought.get(k)]
    return "ccx: worktree: " + "; ".join([*bits, *filter(None, [left_out(brought)])])


def for_agent(brought: dict | None) -> str:
    """What the sub-agent has to know, behind the sentence about its permissions. "" when there is nothing."""
    linked = (brought or {}).get("linked")
    shared = (f"{', '.join(linked)} in this worktree {'lead' if len(linked) > 1 else 'leads'} to the installed dependencies of the main "
              "checkout: use them, do not install, upgrade or remove packages there") if linked else ""
    return "".join(f"; {x}" for x in (shared, left_out(brought)) if x)
