"""What git leaves out of a fresh worktree and the project needs there: small ignored files are copied, dependency
folders are linked. Never stops a run: what could not be done is said and the worktree is used without it.

`.worktreeinclude` in the repository's top folder is the file Claude Code (and orca) already read for their own
worktrees: .gitignore syntax, and only files that git also ignores are taken."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from .runners import exe_path, real_objects
from .transcript import redact

INCLUDE = ".worktreeinclude"
MAX_FILES, MAX_BYTES = 500, 50_000_000        # local configuration, not data or dependencies
GIT_TIMEOUT = 30
# A sub-agent of another vendor reads the worktree, so a file that looks like it holds keys stays behind and is named
_KEYS = re.compile(r"(?:^|/)(?:\.env(?!\.(?:example|sample|template)$)[^/]*|[._]netrc|\.npmrc|\.pypirc|\.htpasswd"
                   r"|id_[a-z0-9]+|[^/]*(?:secret|credential|token(?!iz))[^/]*"
                   r"|[^/]*\.(?:env|pem|key|p12|pfx|jks|keystore|kdbx))$", re.I)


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
    return {k: v for k, v in out.items() if v}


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
        size = src.lstat().st_size
        if src.is_symlink():
            out["skipped"].append(f"{n}: a link")
        elif _KEYS.search(n) or _holds_key(src):
            out["skipped"].append(f"{n}: may hold keys, not given to a sub-agent")
        elif total + size > MAX_BYTES:
            out["skipped"].append(f"{n}: over {MAX_BYTES // 1_000_000} MB in all")
        elif not dst.parent.resolve().is_relative_to(wt.resolve()):
            out["skipped"].append(f"{n}: its folder leads out of the worktree")
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            total += size
            out["copied"].append(n)


def _holds_key(f: Path) -> bool:
    with f.open("rb") as h:
        text = h.read(1_000_000).decode("utf-8", "replace")
    return redact(text) != text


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
    if not _ignored(root, [probe]) or not _ignored(wt, [probe]):
        return "git does not ignore it"
    if _leads_back(src, root):
        return ("it leads back into this checkout (a workspace or an editable install): tests in the worktree would "
                "run this checkout's code, not the change")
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
    """Would code found through `folder` come from `root` itself? npm / pnpm workspaces are links to the packages beside
    it; an editable Python install is a .pth or finder file naming the source folder."""
    top, inside = root.resolve(), folder.resolve()
    for base in (folder, folder / ".pnpm" / "node_modules"):
        for x in (*base.glob("*"), *base.glob("@*/*")):
            to = x.resolve()
            if to.is_relative_to(top) and not to.is_relative_to(inside):
                return True
    spellings = {str(p).lower() for p in (root, top)} | {p.as_posix().lower() for p in (root, top)}
    spellings |= {s.replace("\\", "\\\\") for s in spellings}
    for sp in (*folder.glob("lib/python*/site-packages"), *folder.glob("Lib/site-packages")):
        for f in (*sp.glob("*.pth"), *sp.glob("__editable__*.py"), *sp.glob("*.egg-link")):
            text = f.read_text(encoding="utf-8", errors="replace").lower()
            if any(s in text for s in spellings):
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
