"""Rewriting a file that also holds the person's own words, so that a write cut short never loses them (#1875)."""
from __future__ import annotations

import os
import time
from pathlib import Path

KEPT = ".ccx-before"       # <name>.ccx-before: the whole old file, there only while (or since) a rewrite is not finished


class NotRewritten(RuntimeError):
    """The file was not rewritten; the message says what it holds now and where the old text is."""


def _put(f, at: int, data: bytes) -> None:
    f.seek(at)
    view = memoryview(data)
    while view:                                     # a raw write may take only a part, e.g. just before the disk is full
        view = view[f.write(view):]


def _keep(path: Path, old: bytes) -> Path:
    """The old bytes in a file next to `path`, on the disk before the first byte of `path` changes. It gets its name
    only when it is whole, so a file of that name can be trusted."""
    kept, part = path.with_name(path.name + KEPT), path.with_name(path.name + KEPT + ".part")
    if kept.exists():
        if kept.read_bytes() != old:
            raise NotRewritten(f"{path} was not changed: an earlier rewrite of it was cut off, or another one is running. "
                               f"The text from before that is in {kept}. Compare the two, put back what is missing, "
                               f"delete {kept.name} and try again")
        return kept                                 # the earlier one had not changed anything yet
    try:
        part.unlink(missing_ok=True)
        with os.fdopen(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600),
                       "wb", buffering=0) as f:     # only for this user: the original may be private
            _put(f, 0, old)
            os.fsync(f.fileno())
        os.replace(part, kept)
        if os.name != "nt":                         # the name too must be on the disk before the old bytes go
            d = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
    except OSError as e:
        raise NotRewritten(f"{path} was not changed: no copy of it could be made first ({e})") from e
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
    return kept


def rewrite(path: Path, new: bytes) -> None:
    """Give an existing file new content under the caller's lock. In place on purpose: the file may be a hard link or
    a symlink other tools read, and a replace would cut that link. Whatever goes wrong, the old text is still there: in
    the file itself, or whole in the copy the error names. A file that is not there yet is simply written."""
    if not path.exists():
        path.write_bytes(new)
        return
    old = path.read_bytes()
    if new == old:
        return
    with open(path, "r+b", buffering=0) as f:       # opened first: a file that may not be written needs no copy
        kept = _keep(path, old)
        try:
            # What goes past the old end first: it is the part that needs new space on the disk, and it changes no old byte
            _put(f, len(old), new[len(old):])
            os.fsync(f.fileno())
            _put(f, 0, new[:len(old)])
            f.truncate(len(new))
            os.fsync(f.fileno())
        except BaseException as e:                  # also Ctrl-C
            try:
                _put(f, 0, old)
                f.truncate(len(old))
                os.fsync(f.fileno())
            except OSError:
                raise NotRewritten(f"{path} may be incomplete: writing it failed ({e}) and so did putting the old text "
                                   f"back. All of the old text is in {kept}: copy it back once the disk works again, "
                                   f"then delete {kept.name}") from e
            _drop(kept)
            if isinstance(e, OSError):
                raise NotRewritten(f"{path} is as it was before: writing it failed ({e})") from e
            raise
    _drop(kept)


def _drop(kept: Path) -> None:
    for _ in range(60):                             # Windows: another program may be reading it for a moment
        try:
            kept.unlink(missing_ok=True)
            return
        except OSError:
            time.sleep(0.05)                        # still there after 3 s: the next rewrite names it
