"""Which folder a path really is, and which repository a worktree belongs to, without a git process. For a ccx worktree
the path alone says it, so the worktree need not exist any more; for any other the `.git` file in it does. What only
git knows, `places` asks it in one go."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
from collections.abc import Callable
from pathlib import Path

SIBLING_WORKTREE_DIR = ".ccx-worktrees"
PROJECT_NOTE = ".project"       # beside the worktrees in a folder the person chose: the project they are of


def canonical(path: str | Path) -> Path:
    """Resolve aliases while keeping paths usable by Git (Windows can return an extended-length prefix)."""
    resolved = str(Path(path).resolve())
    if resolved.startswith("\\\\?\\UNC\\"):
        resolved = "\\\\" + resolved[8:]
    elif resolved.startswith("\\\\?\\"):
        resolved = resolved[4:]
    return Path(resolved)


def places(ask: Callable[..., str | None], cwd: Path, *wanted: tuple[str, ...]) -> list[Path] | None:
    """The path git names for each of `wanted` (`("--show-toplevel",)`, `("--git-path", "index")`, ...), in one git
    process: on Windows starting one costs more than its answer (#1999). `ask` runs `git <its arguments>` in `cwd` and
    gives what it printed, None (or it raises) when git failed; then so does this.

    An answer that is not one absolute path for each (git before 2.31 prints --path-format back and gives relative
    paths; a folder's name may hold a line break) is asked again one at a time."""
    said = ask("rev-parse", "--path-format=absolute", *(x for one in wanted for x in one))
    if said is None:
        return None
    found = [Path(x.rstrip("\r")) for x in said.removesuffix("\n").split("\n")]
    if len(found) == len(wanted) and all(x.is_absolute() for x in found):
        return found
    out = [ask("rev-parse", *one) for one in wanted]
    return None if None in out else [cwd / x.rstrip("\r\n") for x in out]


def remove_tree(d: Path) -> list[str]:
    """shutil.rmtree that also removes read-only files (git keeps its objects read-only on Windows) and paths past
    260 characters (removed through the Windows long-path prefix). Return paths and errors that persist after clearing
    read-only flags; a folder that could not be read can be on the next call."""
    failures = []
    if os.name == "nt" and not str(d).startswith("\\\\"):
        d = Path("\\\\?\\" + str(canonical(d)))
    def again(fn, path, exc):
        try:
            if not os.path.islink(path):
                os.chmod(path, stat.S_IRWXU if os.path.isdir(path) else stat.S_IWRITE)
            if fn not in (os.unlink, os.rmdir):         # os.open, os.scandir: they do not delete
                raise exc if isinstance(exc, OSError) else exc[1]
            fn(path)
        except OSError as error:
            failures.append(f"{path}: {error}")
    if sys.version_info >= (3, 12):
        shutil.rmtree(d, onexc=again)
    else:
        shutil.rmtree(d, onerror=again)
    return failures


def canonical_or_as_is(path: str | Path) -> Path:
    """`canonical`, and the path as it is written where the system does not say (a locked drive on Windows)."""
    try:
        return canonical(path)
    except OSError:
        return Path(path)


def noted_project(place: Path) -> Path | None:
    """The project whose worktrees lie in `place`, a folder ccx made in the one that worktree.location names. None for
    ccx's other two places, whose path says it."""
    if place.parent.name != SIBLING_WORKTREE_DIR:
        return None
    try:
        said = (place / PROJECT_NOTE).read_bytes().decode("utf-8")
    except (OSError, ValueError):
        return None
    return Path(said) if Path(said).is_absolute() else None


def place_name(root: Path) -> str:
    """What the folder for this project's worktrees is called in the one that worktree.location names: two projects of one
    name do not meet there."""
    return f"{root.name}-{hashlib.sha256(os.path.normcase(str(root)).encode('utf-8', 'surrogatepass')).hexdigest()[:8]}"


def place_of(place: Path, root: Path) -> bool:
    """Is `place` that folder of the project at `root` (canonical)? By its note, or by its name when the note is gone or its
    drive is not there."""
    if place.parent.name != SIBLING_WORKTREE_DIR:
        return False
    noted = noted_project(place)
    return noted == root if noted else place.name == place_name(root)


def worktree_repo(cwd: str | Path | None, *, root_only: bool = False) -> Path | None:
    """Repository owning a ccx worktree in any layout, regardless of today's location setting.
    Resolve aliases without requiring the worktree to exist: saved runs and the UI also need this after removal.
    root_only preserves check statistics' historic treatment of a worktree's subdirectories."""
    if not cwd:
        return None
    parts = canonical_or_as_is(str(cwd).replace("\\", "/")).parts
    compared = tuple(p.casefold() for p in parts) if os.name == "nt" else parts
    for i in range(len(parts) - 2, -1, -1):
        if root_only and i + 3 != len(parts):
            continue
        if compared[i] == SIBLING_WORKTREE_DIR and i + 2 < len(parts):
            return noted_project(Path(*parts[:i + 2])) or canonical_or_as_is(Path(*parts[:i]) / parts[i + 1])
        if compared[i:i + 2] == (".ccx", "worktrees") and i + 2 < len(parts):
            return canonical(Path(*parts[:i]))
    return None


def _owner(cwd: Path) -> Path:
    """Read the common directory of ordinary linked Git worktrees without running Git on a poll. Each run's own
    folder decides: never this process's CHECKPOINT_ROOT, which names one project for a whole command."""
    for base in (cwd, *cwd.parents):
        marker = base / ".git"
        if marker.is_dir():
            return base.resolve()
        if marker.is_file():
            line = marker.read_text(encoding="utf-8").strip()
            if not line.startswith("gitdir: "):
                raise ValueError("invalid worktree")
            gitdir = (base / line[8:]).resolve()
            common = gitdir / "commondir"
            if common.is_file():
                gitdir = (gitdir / common.read_text(encoding="utf-8").strip()).resolve()
            return gitdir.parent
    return cwd.resolve()


def _group(home: Path) -> Path:
    """The repository a linked Git worktree (`git worktree add`) belongs to, for showing and counting only.

    `home` is where a run's queue and board live (`ui.project_root`), and every read or write still uses it. A
    submodule, a bare repository's worktree or a broken `.git` file keeps its own folder: one entry, never the page.
    """
    try:
        if (home / ".git").is_file():
            repo = _owner(home)
            if repo != home and (repo / ".git").is_dir():
                return repo
    except (OSError, ValueError, UnicodeDecodeError, RuntimeError):    # RuntimeError: a symlink loop (3.11, 3.12)
        pass
    return home


def z_names(raw: bytes) -> list[str]:
    """The names in git's `-z` output: bytes split on NUL, each decoded as UTF-8 (a byte that is not UTF-8 becomes
    U+FFFD). Never read this output in text mode: that turns a CR or CR LF inside a name into LF (#1007)."""
    return [x.decode("utf-8", "replace") for x in raw.split(b"\0") if x]


def _known(names: object) -> set[str]:
    """The real names in a record's list (or a fresh `_untracked_record`) for comparing: each item `unquoted` can read
    as its real name, one it cannot (not UTF-8, #982) as it is, anything that is not a string left out. The one
    measure for every reader that sets a list from an undo record against a fresh listing."""
    return {unquoted(n) if _readable(n) else n for n in (names or []) if isinstance(n, str)}


def _readable(name: object) -> bool:
    """A string that `unquoted` takes: a damaged record may hold C quotes around bytes that are not UTF-8, or around
    a broken escape (both raise a ValueError)."""
    if not isinstance(name, str):
        return False
    try:
        unquoted(name)
    except ValueError:
        return False
    return True


def unquoted(name: str) -> str:
    """A path as `git ls-files` prints it (C-quoted when core.quotepath is on and the name is not ASCII) -> the real
    name. Unquoted names come back as they are. With core.quotepath=false git keeps the non-ASCII characters as they
    are inside the quotes (#1005): the inner text goes to UTF-8 bytes first, so only the backslash escapes are decoded
    and the characters survive (a lone surrogate, which has no UTF-8 form, stays a `\\udcXX` literal as before)."""
    if len(name) >= 2 and name[0] == name[-1] == '"':
        import codecs
        inner = name[1:-1]
        try:
            raw = inner.encode("utf-8")
        except UnicodeEncodeError:
            import re
            # Keep backslash pairs intact. A single preceding backslash already escapes
            # the one in the surrogate's literal spelling for escape_decode (#2291).
            inner = re.sub(r"\\\\|\\?([\ud800-\udfff])",
                           lambda m: rf"\\u{ord(m[1]):04x}" if m[1] else m[0], inner)
            raw = inner.encode("utf-8")
        return codecs.escape_decode(raw)[0].decode("utf-8")
    return name


def is_link_or_reparse(path: Path) -> bool:
    """True for POSIX symlinks and Windows symlinks / NTFS junctions."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attrs & reparse)


def path_stays_inside(path: Path, parent: Path) -> bool:
    """Ensure `path` stays strictly inside `parent` with no symlink/junction at any descendant step.

    The `parent` directory itself is not rejected if it lives on a reparse point (e.g. OneDrive),
    while any symlink/junction strictly below `parent` — including one pointing back to `parent`
    itself, outside `parent`, or dangling — is rejected.
    """
    try:
        parent_norm = Path(os.path.normpath(os.path.abspath(str(parent))))
        path_norm = Path(os.path.normpath(os.path.abspath(str(path))))
        rel = os.path.relpath(str(path_norm), str(parent_norm))
    except (OSError, ValueError):
        return False
    if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
        return False
    cur = parent_norm
    if rel != ".":
        for part in Path(rel).parts:
            cur = cur / part
            if is_link_or_reparse(cur):
                return False
    try:
        parent_can = canonical(parent_norm)
        path_can = canonical(path_norm)
    except (OSError, ValueError):
        return False
    return path_can == parent_can or path_can.is_relative_to(parent_can)
