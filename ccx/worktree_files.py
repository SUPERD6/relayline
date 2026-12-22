"""What git leaves out of a fresh worktree and the project needs there: small ignored files are copied, dependency
folders are linked. Never stops a run: what could not be done is said and the worktree is used without it.

`.worktreeinclude` in the repository's top folder is the file Claude Code (and orca) already read for their own
worktrees: .gitignore syntax, and only files that git also ignores are taken."""
from __future__ import annotations

import json
import locale
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .runners import exe_path, real_objects
from .transcript import redact

INCLUDE = ".worktreeinclude"
MAX_FILES, MAX_BYTES, MAX_ONE = 500, 50_000_000, 5_000_000     # local configuration, not data or dependencies
GIT_TIMEOUT = 30
# A sub-agent of another vendor reads the worktree, so a file that looks like it holds keys stays behind and is named
_KEYS = re.compile(r"(?:^|/)(?:\.env(?!\.(?:example|sample|template)$)[^/]*|[._]netrc|\.npmrc|\.pypirc|\.htpasswd"
                   r"|id_[a-z0-9]+|[^/]*\.(?:env|pem|key|p12|pfx|jks|keystore|kdbx))$"
                   r"|(?:^|/)(?:\.(?:ssh|aws|docker|kube|gnupg|azure)/"
                   r"|[^/]*(?:secret|credential|passw|token(?!iz)))", re.I)
# A key's name with a value: "password": "x" (JSON), SECRET_KEY = 'x' (Python), 'PASSWORD' => 'x' and
# define('AUTH_KEY', 'x') (PHP), <password>x</password>; or scheme://user:pass@host. A bare number, true/false or
# null is a setting (`max_tokens: 4096`). Wider than `redact`: one file too many left out costs a line, a key handed
# over cannot be undone
_KEY_IN = re.compile(r"""
    (?: passw | pass(?:phrase|code) | (?:pass|auth)(?![a-z]) | pwd | secret | credential | token(?!iz) | authorization
      | (?:api|app|access|private|auth|account|encrypt\w{0,3}|sign\w{0,3}|license|master)[_.-]?key )
    \w{0,40}+ (?: ["']? \]? [ \t]*+ (?: =>?+ | :=?+ | > ) (?: [ \t]*+ \r?\n (?=[ \t]) )?
      | ["'][ \t]*+ (?: , | value[ \t]*= ) ) [ \t]*+
    (?: ["'][^"'\n] | (?! (?:true|false|yes|no|on|off|none|null|-?[\d.]+) (?:[\s,;}\])<]|$) ) [^\s"',;}<] )
    | ://[^/\s:@]*:[^/\s@]+@""", re.I | re.X)


def bring(root: Path, wt: Path, links: list[str] | None = None) -> dict:
    """Copy and link into the new worktree `wt` of `root`. {"copied": [...], "linked": [...], "skipped": ["name: why"]},
    each only when there is something in it."""
    out: dict[str, list[str]] = {"copied": [], "linked": [], "skipped": []}
    try:
        if (root / INCLUDE).is_file():
            _copy(root, wt, out)
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        out["skipped"].append(f"{INCLUDE}: {e}")
    for name in links or []:
        try:
            why = _link(root, wt, name)
        except (OSError, subprocess.SubprocessError, RuntimeError) as e:
            why = str(e)
        if why is None:
            out["linked"].append(name)
        elif why:
            out["skipped"].append(f"{name}: {why}")
    # a name that is not valid text (POSIX) can be copied but not printed or written to run.json
    return {k: [x.encode("utf-8", "backslashreplace").decode() for x in v] for k, v in out.items() if v}


def _names(cwd: Path, *args: str, names: list[str] | None = None) -> list[str]:
    r = subprocess.run([exe_path("git"), *args], cwd=cwd, capture_output=True, env=real_objects(), timeout=GIT_TIMEOUT,
                       **({"input": "\0".join(names).encode("utf-8", "surrogateescape")} if names is not None
                          else {"stdin": subprocess.DEVNULL}))
    if r.returncode not in (0, 1):            # check-ignore: 1 = none of them
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[:200] or f"git {args[0]} failed")
    return [os.fsdecode(x) if os.name != "nt" else x.decode("utf-8", "replace") for x in r.stdout.split(b"\0") if x]


def _ignored(cwd: Path, names: list[str]) -> set[str]:
    return set(_names(cwd, "check-ignore", "-z", "--stdin", names=names)) if names else set()


def _copy(root: Path, wt: Path, out: dict) -> None:
    listed = [n for n in _names(root, "ls-files", "-z", "--others", "--ignored", f"--exclude-from={INCLUDE}")
              if not n.endswith("/") and not n.startswith(".ccx/")]      # "x/" is another repository
    if len(listed) > MAX_FILES:
        out["skipped"].append(f"{INCLUDE}: matches {len(listed)} files, more than {MAX_FILES}; nothing copied "
                              "(for dependencies: ccx config set worktree.link)")
        return
    # ignored here and there: an older or newer .gitignore must not turn a copy into a change of the run
    there, total = _ignored(root, listed) & _ignored(wt, listed), 0
    for n in listed:
        src, dst = root / n, wt / n
        if n not in there or os.path.lexists(dst):
            continue
        try:
            size = src.lstat().st_size
            why = ("a link" if src.is_symlink() else
                   "may hold keys, not given to a sub-agent" if _KEYS.search(n) else
                   f"over {MAX_ONE // 1_000_000} MB" if size > MAX_ONE else
                   f"over {MAX_BYTES // 1_000_000} MB in all" if total + size > MAX_BYTES else
                   "its folder leads out of the worktree" if not dst.parent.resolve().is_relative_to(wt.resolve()) else
                   "may hold keys, not given to a sub-agent" if _holds_key(src) else "")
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
    return bool(_KEY_IN.search(text)) or redact(text) != text


def _link(root: Path, wt: Path, name: str) -> str | None:
    """Give the worktree the dependency folder `name`: a real folder whose entries are links to the main checkout's.
    (A single link would not match the usual `node_modules/` ignore rule.) None = done, "" = nothing to do, else why
    not. Symbolic links only, never a Windows junction: `git worktree remove` is said to delete what that points to."""
    parts = Path(name).parts
    if not parts or Path(name).is_absolute() or ".." in parts or parts[0] in (".git", ".ccx"):
        return "not a folder of this repository"
    src, dst = root / name, wt / name
    if not src.is_dir() or os.path.lexists(dst):
        return ""
    probe = f"{Path(name).as_posix()}/x"
    if not _ignored(root, [probe]):
        return "git does not ignore it"
    if not _ignored(wt, [probe]):              # uv and Python 3.13 put a .gitignore inside the environment itself
        return "git ignores it here but not in the worktree; name it in the committed .gitignore"
    if _leads_back(src, root):
        return ("it leads back into this checkout (a workspace, an editable install or Composer): tests in the "
                "worktree would run this checkout's code, not the change")
    if not dst.parent.resolve().is_relative_to(wt.resolve()):
        return "its folder leads out of the worktree"
    dst.mkdir(parents=True)
    made: list[Path] = []
    try:
        for child in src.iterdir():
            os.symlink(child, dst / child.name, target_is_directory=child.is_dir())
            made.append(dst / child.name)
    except OSError as e:
        for x in made:
            x.unlink()
        dst.rmdir()
        return ("Windows lets this account make no links; turn on Developer Mode" if getattr(e, "winerror", 0) == 1314
                else str(e))
    return None


def _leads_back(folder: Path, root: Path) -> bool:
    """Would code found through `folder` come from `root` itself? npm / pnpm workspaces and `flit install -s` are links
    to packages beside it; an editable Python install says so in direct_url.json (PEP 610: pip, uv, poetry) and names
    the source in a .pth or finder file; Composer's autoloader finds the project from its own real path."""
    if (folder / "composer").is_dir():
        return True
    top, inside = root.resolve(), folder.resolve()

    def back(path: Path) -> bool:
        to = path.resolve()
        return to.is_relative_to(top) and not to.is_relative_to(inside)

    sites = [x for at in ("", "*/")            # the environment itself, or several in one folder (.tox, .nox)
             for lib in ("lib/py*/site-packages", "Lib/site-packages") for x in folder.glob(at + lib)]
    if any(back(x) for base in (folder, folder / ".pnpm" / "node_modules", *sites)
           for x in (*base.glob("*"), *base.glob("@*/*"))):
        return True
    for sp in sites:
        for f in sp.glob("*.dist-info/direct_url.json"):
            try:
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


def note(done: dict) -> str:
    """One line for stderr, "" when nothing happened."""
    bits = []
    if done.get("copied"):
        bits.append(f"copied {len(done['copied'])} file(s) named in {INCLUDE}")
    if done.get("linked"):
        bits.append(f"linked {', '.join(done['linked'])} from the main checkout")
    if done.get("skipped"):
        more = len(done["skipped"]) - 5
        bits.append("left out " + "; ".join(done["skipped"][:5]) + (f"; {more} more" if more > 0 else ""))
    return "ccx: worktree: " + "; ".join(bits) if bits else ""
