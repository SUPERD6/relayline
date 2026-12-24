"""Rewriting a file that also holds the person's own words, so that a write cut short never loses them (#1875)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

KEPT = ".ccx-before"       # <name>.ccx-before: the whole old file, there only while (or since) a rewrite is not finished


class NotRewritten(RuntimeError):
    """The file was not rewritten; the message says what it holds now and where the old text is."""


def read(path: Path) -> bytes | None:
    """The bytes of `path`, to work out the new content from and to hand to `rewrite`; None when it is not there."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def text_of(raw: bytes) -> str:
    """What `read_text(encoding="utf-8")` gives for these bytes."""
    return raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _put(f, at: int, data: bytes) -> None:
    f.seek(at)
    view = memoryview(data)
    while view:                                     # a raw write may take only a part, e.g. just before the disk is full
        view = view[f.write(view):]


def _keep(path: Path, old: bytes) -> Path:
    """The old bytes in a file next to `path`, on the disk before the first byte of `path` changes. It gets its name
    only when it is whole, so a file of that name can be trusted."""
    kept, part = path.with_name(path.name + KEPT), path.with_name(path.name + KEPT + ".part")
    if kept.exists() and kept.read_bytes() != old:
        raise NotRewritten(f"{path} was not changed: an earlier rewrite of it was cut off, or another one is running. "
                           f"The text from before that is in {kept}. Compare the two, put back what is missing, "
                           f"delete {kept.name} and try again")
    try:
        part.unlink(missing_ok=True)
        with os.fdopen(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600),
                       "wb", buffering=0) as f:     # only for this user: the original may be private
            _put(f, 0, old)
            os.fsync(f.fileno())
        os.replace(part, kept)                      # one that is there holds the same bytes: that rewrite changed nothing
    except OSError as e:
        raise NotRewritten(f"{path} was not changed: no copy of it could be made first ({e})") from e
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
    if os.name != "nt":                             # the name too should be on the disk before the old bytes go
        try:
            d = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        except OSError:                             # some network disks cannot do that for a folder
            pass
    return kept


def rewrite(path: Path, new: bytes, was: bytes | None) -> None:
    """Give `path` new content. `was` is what `read` gave and `new` was made from (None: no file). In place on purpose:
    the file may be a hard link or a symlink other tools read, and a replace would cut that link. When a write fails,
    the old text is still there: in the file itself, or whole in the copy the error names. A file somebody else saved
    in the meantime is left alone; only a save in the moment of the write itself can still be missed."""
    if was is None:
        with open(path, "xb") as f:                 # not over a file that came in the meantime
            f.write(new)
        return
    if new == was:
        return
    with open(path, "r+b", buffering=0) as f:       # opened first: a file that may not be written needs no copy
        kept = _keep(path, was)
        if _all(f) != was:
            _drop(kept)
            raise NotRewritten(f"{path} was not changed: somebody else saved it just now. Try again")
        try:
            # What goes past the old end first: it is the part that needs new space on the disk, and it changes no old byte
            _put(f, len(was), new[len(was):])
            os.fsync(f.fileno())
            _put(f, 0, new[:len(was)])
            f.truncate(len(new))
            os.fsync(f.fileno())
        except BaseException as e:                  # also Ctrl-C
            try:
                _put(f, 0, was)
                f.truncate(len(was))
                os.fsync(f.fileno())
            except BaseException:                   # noqa: B036 - a second Ctrl-C too: it must not hide where the text is
                raise NotRewritten(f"{path} may be incomplete: writing it failed ({e or type(e).__name__}) and so did "
                                   f"putting the old text back. All of the old text is in {kept}: copy it back once the "
                                   f"disk works again, then delete {kept.name}") from e
            _drop(kept)
            if isinstance(e, OSError):
                raise NotRewritten(f"{path} is as it was before: writing it failed ({e})") from e
            raise
    _drop(kept)


def _all(f) -> bytes:
    f.seek(0)
    return f.readall()


def _drop(kept: Path) -> None:
    for _ in range(60):                             # Windows: another program may be reading it for a moment
        try:
            kept.unlink(missing_ok=True)
            return
        except OSError as e:
            why = e
            time.sleep(0.05)
    print(f"ccx: {kept} is no longer needed but could not be deleted ({why}); delete it, or the next rewrite of that "
          "file stops at it", file=sys.stderr)
