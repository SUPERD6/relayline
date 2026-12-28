"""Several files changed together: every one is looked at first, then all are changed, and what goes wrong half-way is put back.
For what comes into the project at the person's word (ccx/filemoves.py) and what `ccx undo` writes itself (ccx/undoback.py)."""
from __future__ import annotations

import contextlib
import errno
import filecmp
import hashlib
import os
import re
import shutil
import signal
import stat
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from pathlib import Path

from .lang import Keyed
from .logfile import to_disk
from .untracked import behind_link


_CHECK: ContextVar[Callable[[], None] | None] = ContextVar("ccx_swap_check", default=None)


@contextlib.contextmanager
def guarded(checkout: Callable[[], None]):
    """Guard all writes in this undo, including retries, cleanup and rollback. Other users of swap
    (and simultaneous calls in other threads) keep their own context, as with keptgit.kept."""
    token = _CHECK.set(checkout)
    try:
        yield
    finally:
        _CHECK.reset(token)


def check() -> None:
    """The checkout must still be ours. A refusal must escape even best-effort cleanup."""
    if checkout := _CHECK.get():
        checkout()


class Cannot(Keyed):
    """Nothing was changed; the words say why."""


class Halfway(Keyed):
    """It stopped with some files changed, and they could not all be put back; the words say which."""


@contextlib.contextmanager
def no_stop():
    """While things are put back, Ctrl+C is not listened to: a second one would leave them half-way."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, signal.SIG_DFL if before is None else before)


def few(names: list[str]) -> str:
    return ", ".join(names[:5]) + ("\u2026" if len(names) > 5 else "")


def print_of(f: Path) -> str | None:
    """What is at this place: None when nothing is, "" when it is neither a file nor a link."""
    try:
        st = os.lstat(f)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISLNK(st.st_mode):
        return "link " + os.readlink(f)
    if not stat.S_ISREG(st.st_mode):
        return ""
    with f.open("rb") as text:
        return hashlib.file_digest(text, "sha256").hexdigest() + ("+x" if os.name != "nt" and st.st_mode & 0o100 else "")


def same_text(a: str | None, b: str | None) -> bool:
    """Of two such prints. Whether a file may be run is not looked at: there are disks where all may, or none."""
    return (a or "").removesuffix("+x") == (b or "").removesuffix("+x")


def copy_file(src: Path, dst: Path) -> None:
    check()
    dst.parent.mkdir(parents=True, exist_ok=True)
    check()
    shutil.copy2(src, dst, follow_symlinks=False)


def remove(top: Path, f: Path, was: str | None) -> None:
    """The file, which is `was`, and the folders that are empty without it, as git does."""
    if was:
        switch(None, f, was)
    for folder in f.parents:
        if folder == top:
            break
        try:
            check()
            folder.rmdir()
        except OSError:
            break


def beside(target: Path) -> Path:
    return target.with_name(".ccx-" + hashlib.sha256(os.fsencode(target.name)).hexdigest()[:16])


LEFT = re.compile(r"\.ccx-[0-9a-f]{16}-was")


def aside(target: Path) -> Path:
    return target.with_name(beside(target).name + "-was")


def put(new: Path, target: Path) -> None:
    """Give the file `new` this name. FileExistsError when there is something of that name; nothing is written over. As `replace`,
    it waits for a program that looks at a file (Windows)."""
    _move(_put, new, target)


def replace(new: Path, target: Path) -> None:
    """As logfile.replace, but a busy file can be in a different checkout by the next try."""
    _move(os.replace, new, target)


def _move(move, new: Path, target: Path) -> None:
    for i in range(60):
        try:
            check()
            return move(new, target)
        except PermissionError:
            if i == 59:
                raise
            time.sleep(0.05)


def _put(new: Path, target: Path) -> None:
    if os.name != "nt":                                    # there a rename does that by itself
        try:
            os.link(new, target, follow_symlinks=False)
            check()
            return os.unlink(new)
        except FileExistsError:
            raise
        except (OSError, NotImplementedError):             # no second name for a file on this disk
            if os.path.lexists(target):
                raise FileExistsError(errno.EEXIST, "there is a file of that name", str(target)) from None
        check()
    os.rename(new, target)


class Saved(Cannot):
    """Somebody saved this file at the very moment it was to be changed; it is as they have it."""

    def __init__(self, name: str, also: str = ""):
        super().__init__("changed since: " + name + also)
        self.also = also


def switch(new: Path | None, target: Path, was: str | None) -> None:
    """The file `new` (None: nothing) in the place of `target`, which is `was`. What is there is moved away first and looked at
    then: whatever an editor saved up to that moment is seen, and goes back. One that writes in the file it has open writes in
    the one that was moved, so that is looked at once more."""
    old, to, also = aside(target), print_of(new) if new else None, ""
    if os.path.lexists(old):
        raise _holds(old, target.name)
    try:
        if was is None:
            return put(new, target)
        replace(target, old)
        if print_of(old) == was:
            if new:
                put(new, target)
            if print_of(old) == was and (new or not os.path.lexists(target)):
                return _gone(old)
        raise Saved(target.name)
    except BaseException as exc:
        with no_stop():
            if not os.path.lexists(old):
                pass
            elif not os.path.lexists(target):
                put(old, target)
            elif print_of(old) == was:                     # there is a copy of that, and somebody's new file where it was
                _gone(old)
            elif print_of(target) == to:
                replace(old, target)
            else:                                          # saved in both
                also = f" (what was saved in it before that is in {old})"
        if also or isinstance(exc, (FileExistsError, FileNotFoundError)):
            raise Saved(target.name, also) from exc
        raise


def _holds(old: Path, name: str) -> Cannot:
    return Cannot(f"{old} holds what was in {name} as an earlier call was stopped: look at it and move it away first", "holds_older", old=old, file=name)


def _gone(old: Path) -> None:
    for _ in range(60 if os.name == "nt" else 2):          # in use there, for a moment: the next call takes away what stays
        try:
            check()
            return old.unlink(missing_ok=True)
        except OSError:
            with contextlib.suppress(OSError):
                if not old.is_symlink():                   # Windows does not delete one that is only for reading
                    check()
                    old.chmod(stat.S_IWRITE)
            time.sleep(0.05)


def recover(top: Path, names: dict[str, tuple], strict: bool = True) -> None:
    """What a call that was killed inside `switch` left beside these files: {name: the prints of what may go, because there is a
    copy of it}. A file whose place is empty is put back. To do before anybody looks at the files: one of them may seem gone."""
    for name, known in names.items():
        if os.path.lexists(old := aside(top / name)):
            if not os.path.lexists(top / name):
                put(old, top / name)
            elif (held := print_of(old)) in known or held == print_of(top / name):
                _gone(old)
            elif strict:
                raise _holds(old, name)


def place(src: Path, target: Path, was: str | None) -> None:
    """A copy of `src` in the place of `target`, which is `was`."""
    if target.is_dir() and not target.is_symlink():        # only empty folders are left in it: `swap` looked
        for folder, _, _ in os.walk(target, topdown=False):
            check()
            os.rmdir(folder)
    new = beside(target)
    try:
        copy_file(src, new)
        if not src.is_symlink() and not filecmp.cmp(src, new, shallow=False):
            raise OSError(errno.EIO, "what was written is not what was kept")
        if os.name != "nt" and not src.is_symlink():       # a power cut: a file that gets a new name may be empty else
            with new.open("rb") as text:
                to_disk(text)
        switch(new, target, was)
    finally:
        with contextlib.suppress(OSError):
            check()
            new.unlink()


def swap(top: Path, moves: list[tuple], kept: str = "") -> None:
    """moves: (name, what is there, a copy of that, what is to be there, a copy of that) for each file. A file that is as it
    is to be already is one that a call which was cut off had done. `kept`: where the copies are, for the words when it fails."""
    def in_way(name: str) -> bool:
        """A folder where a file goes, with something in it that does not go away, or a file where a folder has to be."""
        for up in Path(name).parents:
            if str(up) != "." and os.path.lexists(top / up) and not (top / up).is_dir() and up.as_posix() not in gone:
                return True
        if print_of(top / name) != "":
            return False
        return not (top / name).is_dir() or any((Path(at) / x).relative_to(top).as_posix() not in gone
                                                for at, folders, files in os.walk(top / name)
                                                for x in (*files, *(d for d in folders if (Path(at) / d).is_symlink())))
    gone = {n for n, _, _, to, _ in moves if to is None}
    recover(top, {name: (was, to) for name, was, _, to, _ in moves})
    now = {n: print_of(top / n) or None for n, *_ in moves}
    linked = behind_link(top, [n for n in now if not any(up.as_posix() in gone for up in Path(n).parents)])
    if other := [n for n, was, _, to, _ in moves if n in linked or now[n] not in (was, to) or to and in_way(n)]:
        raise Cannot("changed since, or in the way: " + few(other))
    todo = [m for m in moves if now[m[0]] != m[3]]
    if lost := [n for n, was, old, to, new in todo if was and print_of(old) != was or to and print_of(new) != to]:
        raise Cannot(f"the copy of {lost[0]} is not there any more")
    for name in now:                                       # one that was killed while it wrote a file left this
        with contextlib.suppress(OSError):
            check()
            beside(top / name).unlink()
    begun = []
    try:
        for name, _, _, to, new in sorted(todo, key=lambda m: m[3] is not None):       # what goes away first
            if (print_of(top / name) or None) != now[name]:                              # saved while the others were moved
                raise Cannot("changed since: " + name)
            begun.append(name)
            if to:
                place(new, top / name, now[name])
            else:
                remove(top, top / name, now[name])
    except BaseException as exc:
        if isinstance(exc, Saved):
            begun.remove(name)
            exc = Saved(name, exc.also)                     # with the folder it is in
        with no_stop():
            check()
            going = [m for m in todo if m[0] in begun]
            with contextlib.suppress(OSError):             # one that was in use as it was to go (Windows) would stop that
                recover(top, {name: (was, to) for name, was, _, to, _ in going}, strict=False)
            left = put_back(top, going)
        if left:
            raise Halfway(f"it stopped half-way ({getattr(exc, 'strerror', None) or (exc if isinstance(exc, Cannot) else type(exc).__name__)}), and these could not be put back: {few(left)}; "
                          f"what they held is kept {kept or f'with the records of the job ({todo[0][2].parent.name})'}") from exc
        if isinstance(exc, OSError):
            raise Cannot(f"{exc.strerror or type(exc).__name__}: {name}") from exc
        raise exc


def put_back(top: Path, moves: list[tuple]) -> list[str]:
    """What it was again, where nobody has saved something else since; the names of the others."""
    left = []
    for name, was, old, to, _ in sorted(moves, key=lambda m: m[1] is not None):
        try:
            if (there := print_of(top / name) or None) == was:
                continue
            if not same_text(there, to):
                left.append(name)
            else:
                place(old, top / name, there) if was else remove(top, top / name, there)
        except (OSError, Cannot):
            left.append(name)
    return left
