"""What ccx stopped until a person has looked: one record for every reason, one command to say so (`ccx held --ok`).

A *hold* is for a kind of thing (`git`: a repository's git settings) in one repository, its linked worktrees and
everything below its folder included. Whoever finds a reason writes it with `hold`; whoever would act on it asks `free`
or `held` first. Where a kind can say what the content is now (`fingerprints`), letting a hold go is a yes to that
content only (`looked`), and other content has to be shown again.

In doubt it holds: a record or a folder that cannot be read, letters in another case.
Nothing here starts git: git reads the repository's settings before it answers anything, and those may be the reason.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from .config import hub_dir

SHOWN = 10
# kind -> what identifies the content there now (called with the folder the hold was made for). Only for a kind whose
# yes is remembered; its own module puts it here
fingerprints: dict[str, Callable[[Path], str]] = {}
# kind -> what is there now (folder, language), a line for each file, shown when a person is asked (else the names the hold was made with)
now_there: dict[str, Callable[[Path, str], list[str]]] = {}
FOLDERS = ("held", "held.more")         # below <hub>/ccx; the second for when the first cannot be written
_unwritten: dict[Path, dict] = {}       # holds that could be written nowhere: they count as long as this process runs


class Held(FileNotFoundError):
    """Not here for now. A FileNotFoundError, as when the program is not installed: who can do without goes on."""


def path_in(f: Path) -> str:
    """As git reads it: without the ends of line behind it, up to a NUL. A space is part of a path."""
    return os.fsdecode(f.read_bytes().rstrip(b"\r\n").partition(b"\0")[0])


def follow(own: Path) -> tuple[Path, Path]:
    """(the git folder its worktrees share, this working tree's own one) for a `.git` folder or file, valid or not."""
    if own.is_file():
        own = own.parent / path_in(own).partition("gitdir: ")[2]
    own = own.resolve()
    link = own / "commondir"
    return (own / path_in(link)).resolve() if link.is_file() else own, own


def _places(at: Path) -> Iterator[tuple[Path, Path]]:
    """(folder, where its git folder would be) from `at` up, in the order git tries them: `.git`, and after one that git
    passes over the folder itself (a bare repository, or a git folder)."""
    for top in (at, *at.parents):
        if os.path.lexists(top / ".git"):
            yield top, top / ".git"
        # a file called HEAD alone is nothing of git's
        if os.path.lexists(top / "HEAD") and any(os.path.lexists(top / x) for x in ("refs", "commondir")):
            yield top, top


def _git_takes(common: Path, own: Path) -> bool:
    """Git's own test of a git folder; one that fails it is passed over, and git goes on upwards."""
    try:
        head = own / "HEAD"
        ok = (os.readlink(head).startswith("refs/") if head.is_symlink() else
              re.match(rb"ref:[ \t\r\n]*refs/|[0-9a-fA-F]{40}", head.read_bytes()[:255]))
        return bool(ok) and all(os.access(common / x, os.X_OK) for x in ("objects", "refs"))
    except (OSError, ValueError):
        return False


def is_repo(git: Path) -> bool:
    """Would git take this `.git` folder or file?"""
    try:
        return _git_takes(*follow(git))
    except (OSError, ValueError, RuntimeError):
        return False


def _from_env(at: Path) -> list[Path]:
    """Git goes by these before it looks at the folder."""
    out = []
    for k in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"):
        if v := os.environ.get(k):
            out += [at / v] if k == "GIT_WORK_TREE" else follow(at / v)
    return [x.resolve() for x in out]


def repo_dirs(cwd: Path | str) -> tuple[Path, Path, Path] | None:
    """(the folder with `.git`, the git folder its worktrees share, this working tree's own one) of the repository git
    would take from `cwd` up; None outside git."""
    for top, place in _places(Path(cwd).resolve()):
        with suppress(OSError, ValueError, RuntimeError):
            if _git_takes(*(dirs := follow(place))):
                return top, *dirs
    return None


def git_folders(cwd: Path | str) -> list[tuple[Path, Path]]:
    """Every git folder from `cwd` up, nearest first, as repo_dirs names them (without the first), and also those git
    passes over: what is missing there can be put right later."""
    out = []
    for _, place in _places(Path(cwd).resolve()):
        try:
            out.append(follow(place))
        except (OSError, ValueError, RuntimeError):
            out.append((place, place))
    return out


def leads(common: Path, more: Iterable[Path] = ()) -> dict[Path, tuple[Path, Path] | None]:
    """Where the files that send git somewhere lead (None: nowhere): the one of the shared git folder, and for every
    linked worktree its own folder's and the `.git` in its working tree. `more`: places to look at too, if they are
    still there."""
    places = [common, *more]
    with suppress(OSError):
        for own in sorted(common.glob("worktrees/*")):
            places.append(own)
            with suppress(OSError, ValueError, RuntimeError):
                places.append(own / path_in(own / "gitdir"))
    out: dict[Path, tuple[Path, Path] | None] = {}
    for place in places:
        if os.path.lexists(place):
            try:
                out[place] = follow(place)
            except (OSError, ValueError, RuntimeError):
                out[place] = None
    return out


def led_away(common: Path, before: dict[Path, tuple[Path, Path] | None]) -> list[tuple[Path, tuple[Path, Path]]]:
    """(the `.git`, where git goes from there now) for a working tree of `common`, when it takes that and it is another repository than `leads`
    said before. Not one that leads back here (`git worktree repair`), nor half a folder (`git worktree add` at work)."""
    def here(shared: Path, own: Path) -> bool:
        with suppress(OSError):
            return os.path.samefile(shared, common) and (
                os.path.samefile(own, common) or os.path.samefile(own.parent, common / "worktrees"))
        return False
    return [(place, dirs) for place, dirs in leads(common, before).items()
            if dirs and dirs != before.get(place) and _git_takes(*dirs) and not here(*dirs)]


def _key(path: Path | str) -> str:
    """Two names for one folder on a disk that takes them for the same (macOS keeps the case it was asked with)."""
    return unicodedata.normalize("NFC", str(path)).casefold()


def _home(cwd: Path | str) -> Path:
    """What a yes is remembered for: the repository with its worktrees; outside git, the folder."""
    dirs = repo_dirs(cwd)
    return dirs[1] if dirs else Path(cwd).resolve()


def _record(folder: str, *of: str) -> Path:
    name = hashlib.sha256("\0".join(of).encode("utf-8", "surrogatepass")).hexdigest()[:24]
    return hub_dir() / "ccx" / folder / f"{name}.json"


def _id(path: Path | str) -> str | None:
    """The folder itself, whatever it is called by now."""
    try:
        st = os.stat(path)
        return f"{st.st_dev}:{st.st_ino}" if st.st_ino else None
    except (OSError, ValueError):
        return None


def ids_of(folders: Iterable[Path]) -> set[str]:
    return {i for x in folders if (i := _id(x))}


def _write(f: Path, data: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(f".{os.getpid()}.{time.monotonic_ns()}.tmp")
    try:                                    # as ASCII: a folder name on Linux can hold bytes that are no text
        tmp.write_text(json.dumps({**data, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "nr": uuid.uuid4().hex}),
                       encoding="utf-8")
        os.replace(tmp, f)
    except OSError as e:
        with suppress(OSError):             # a full disk leaves half of it
            tmp.unlink()
        # Windows: somebody reads it. The name is made of what is in it: the same
        if not (isinstance(e, PermissionError) and f.is_file()):
            raise


def hold(kind: str, cwd: Path | str, *, look_at: Path | str, names: list[str], why: str, run_id: str | None = None,
         repo: Path | str | None = None, also: Iterable[Path] = (), ids: Iterable[str] = ()) -> None:
    """`look_at`: the file or folder a person opens. `names`: what in it, never a value (it can be a secret). `why`: one
    sentence on what happened, without the names. `repo`: the shared git folder as it was, when `cwd` may lead
    elsewhere by now; `also`: other git folders this is about; `ids`: from `ids_of` before, for a folder that was
    renamed. Every hold is a record of its own; none replaces another one. When it can be written in none of
    FOLDERS this raises the OSError, and holds for as long as this process runs."""
    # not Path.resolve: up to Python 3.12 that raises for a link that leads to itself, and nothing would be held
    at = Path(os.path.realpath(cwd))
    places = [Path(os.path.realpath(x)) for x in (repo, *also) if x]
    for top, place in _places(at):
        try:
            dirs = follow(place)
        except (OSError, ValueError, RuntimeError):          # a `.git` that cannot be followed
            dirs = (top, top)
        places += [dirs[0], top, dirs[1]]
        if _git_takes(*dirs):
            break
    try:
        places += _from_env(at)
    except (OSError, ValueError, RuntimeError):
        pass
    # the git folders, and for a submodule the one its own is kept in
    git = {y for x in places for y in (x, *x.parents) if os.path.isdir(y / "refs") and os.path.isdir(y / "objects")}
    data = {"kind": kind, "cwd": str(at), "places": list(dict.fromkeys(map(str, [*places, at]))),
            "ids": sorted({*ids, *ids_of(git)}),
            "look_at": str(look_at), "names": sorted(set(names)), "why": why, "run_id": run_id}
    for folder in FOLDERS:
        f = _record(folder, json.dumps(data, sort_keys=True))
        try:
            _write(f, data)
        except OSError as e:
            failed = e
        else:
            _unwritten.pop(f.parent.with_name(FOLDERS[-1]) / f.name, None)      # an earlier look could write nowhere
            return
    _unwritten[f] = data
    raise failed


def _unreadable(f: Path) -> dict:
    return {"kind": None, "cwd": None, "places": None, "names": [], "look_at": str(f), "run_id": None,
            "why": "ccx cannot read what it stopped here, so it stops everywhere", "file": f}


def holds(kind: str | None = None) -> list[dict]:
    """Every hold, with its `file`. One that cannot be read still holds, for every kind and every repository."""
    out, files = [], []
    for folder in (hub_dir() / "ccx" / x for x in FOLDERS):
        out += [{**h, "file": f, "unwritten": True} for f, h in list(_unwritten.items())
                if f.parent == folder and kind in (None, h["kind"])]
        try:
            files += sorted(folder / n for n in os.listdir(folder) if n.endswith(".json"))
        except FileNotFoundError:
            continue
        except OSError:
            out.append(_unreadable(folder))
    for f in files:
        try:
            h = json.loads(f.read_text(encoding="utf-8"))
            if not (isinstance(h, dict) and all(isinstance(h.get(k), str) for k in ("kind", "cwd", "look_at", "why"))
                    and all(isinstance(h.get(k), list) and all(isinstance(x, str) for x in h[k])
                            for k in ("places", "names", "ids")) and h["places"]):
                raise ValueError("not a hold")
            h["file"] = f
        except FileNotFoundError:
            continue                                         # let go just now
        except (OSError, ValueError, RecursionError):
            h = _unreadable(f)
        if kind in (None, h["kind"]) or h["kind"] is None:
            out.append(h)
    return out


def held_all(cwd: Path | str | None = None, kind: str | None = None) -> list[dict]:
    """The holds on where `cwd` is: on its repository, on one around it, or on a submodule git enters from it."""
    if not (found := holds(kind)):                           # nearly always: one look at a folder that is not there
        return []
    try:
        at = Path(cwd or ".").resolve()
        git, taken = set(_from_env(at)), False
        for _, place in _places(at):
            try:
                dirs = follow(place)
            except (OSError, ValueError, RuntimeError):
                if not taken:
                    raise
                dirs = place, place                          # above the one git takes: closed to us, and to git
            git |= set(dirs)
            taken = taken or _git_takes(*dirs)
    except (OSError, ValueError, RuntimeError):
        return found                                         # where it is cannot be told
    here, ids = {_key(x) for x in (at, *at.parents, *git)}, ids_of(git)
    inside = tuple(_key(x) + os.sep for x in git)
    return [h for h in found if h["places"] is None or ids & set(h["ids"])
            or any(k in here or k.startswith(inside) for k in map(_key, h["places"]))]


def held(cwd: Path | str | None = None, kind: str | None = None) -> dict | None:
    return next(iter(held_all(cwd, kind)), None)


def plain(text: str) -> str:
    """For a terminal: a name in a file the sub-agent wrote can hold codes that hide or rewrite other lines."""
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in text)


def listed(names: list[str]) -> str:
    return plain(", ".join(names[:SHOWN])) + (f" and {len(names) - SHOWN} more" if len(names) > SHOWN else "")


def to_type(h: dict, kind: str | None = None) -> str | None:
    """The line that lets `h` go once a person has looked; None where it could not be written down: there is none then."""
    where = f' "{plain(h["cwd"])}"' if h["cwd"] else ""
    of = f" --kind {plain(kind)}" if (kind := h["kind"] or kind) else ""
    return None if h.get("unwritten") else f"ccx held{where}{of} --ok"


def said(h: dict, kind: str | None = None) -> str:
    """`kind`: what was asked for; a record that cannot be read does not say its own."""
    names = f" ({listed(h['names'])})" if h["names"] else ""
    say = (f"see to it that ccx can write to {plain(str(h['file'].parent))}, where it could not say that it stopped, "
           "and then start ccx again"
           if h.get("unwritten") else f"type `{to_type(h, kind)}` in a terminal")
    return (f"held: {plain(h['why'])}{names}; a person has to look at {plain(h['look_at'])} first, put right what is "
            f"not wanted, and {say}")


def free(cwd: Path | str | None = None, kind: str | None = None) -> None:
    """Raises Held, with what to tell the person, while there is a hold."""
    if h := held(cwd, kind):
        raise Held(said(h, kind))


def content(h: dict) -> str | None:
    """What identifies the content `h` is about as it is now; None for a kind whose yes is not remembered, and when it
    cannot be told (the file may be gone: that is one way to put it right)."""
    try:
        return fingerprints[h["kind"]](Path(h["cwd"])) if h["kind"] in fingerprints else None
    except (OSError, ValueError, RuntimeError):
        return None


def there(h: dict, lang: str = "en") -> list[str]:
    try:
        return now_there[h["kind"]](Path(h["cwd"]), lang) if h["kind"] in now_there else h["names"]
    except (OSError, ValueError, RuntimeError):
        return h["names"]


def let_go(h: dict, shown: str | None = None) -> bool:
    """A person looked at `h`. `shown`: its `content` when they were asked. False, and still held, when that or the hold
    itself is another one by now."""
    now = next((x for x in holds() if x["file"] == h["file"]), None)
    if now is None:
        return True                                          # somebody else let it go
    if now != h or content(h) != shown:
        return False
    if shown is not None:
        _write(_looked(h["kind"], h["cwd"], shown), {k: h[k] for k in ("kind", "cwd", "look_at", "names")})
    for i in range(60):
        try:
            h["file"].unlink(missing_ok=True)
            break
        except PermissionError as e:                         # Windows: somebody reads it for a moment
            if i == 59 or h["kind"] is None:
                raise ValueError(f"cannot remove {h['file']}: remove it by hand ({e})") from e
            time.sleep(0.05)
        except OSError as e:
            raise ValueError(f"cannot remove {h['file']}: remove it by hand ({e})") from e
    return True


def _looked(kind: str, cwd: Path | str, fingerprint: str) -> Path:
    return _record("looked", kind, _key(_home(cwd)), fingerprint)


def looked(kind: str, cwd: Path | str) -> bool:
    """Did a person say yes to exactly the content that is there now?"""
    try:
        return _looked(kind, cwd, fingerprints[kind](Path(cwd).resolve())).is_file()
    except (OSError, ValueError, RuntimeError):
        return False
