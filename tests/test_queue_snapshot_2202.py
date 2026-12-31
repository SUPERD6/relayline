"""Queue snapshots still fit when the final Windows path is just below the limit."""
import errno
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import queuecopy
from ccx.config import Paths
from ccx.jsonfile import LEFT_S
from ccx.statefiles import clear_left


def test_replacement_fits_beside_the_queue_file(tmp_path, monkeypatch):
    dest = tmp_path / "queues" / ("a" * 64 + ".jsonl")
    dest.parent.mkdir()
    dest.write_bytes(b"old\n")
    # Give the directory a synthetic length, independent of temp paths and OS policy.
    parent_len = 223 - len(dest.name) - 1
    created = []

    def limited_open(path, *args, **kwargs):
        path = Path(path)
        assert path.parent == dest.parent and path != dest
        if parent_len + 1 + len(path.name) >= 260:
            raise FileNotFoundError(errno.ENOENT, "temporary path too long")
        created.append(path)
        return open(path, *args, **kwargs)

    monkeypatch.setattr(queuecopy, "open", limited_open, raising=False)
    queuecopy._replace(dest, b"new\n")
    assert dest.read_bytes() == b"new\n"
    assert len(created) == 1 and not created[0].exists()
    assert list(dest.parent.iterdir()) == [dest]


@pytest.mark.parametrize("step", ["_put", "replace"])
def test_failed_replacement_leaves_the_previous_snapshot(tmp_path, monkeypatch, step):
    dest = tmp_path / "queues" / ("b" * 64 + ".jsonl")
    dest.parent.mkdir()
    dest.write_bytes(b"old\n")

    def fail(*args):
        raise OSError("synthetic write failure")

    monkeypatch.setattr(queuecopy, step, fail)
    with pytest.raises(OSError, match="synthetic write failure"):
        queuecopy._replace(dest, b"new\n")
    assert dest.read_bytes() == b"old\n"
    assert list(dest.parent.iterdir()) == [dest]


def test_what_a_killed_replacement_left_is_cleared(tmp_path):
    p = Paths(tmp_path)
    dest = queuecopy.folder(p) / ("c" * 64 + ".jsonl")
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"old\n")
    # The process ends between the write and the replacement, so no `finally` runs.
    killed = "import os, sys; from pathlib import Path; from ccx import queuecopy; " \
             "queuecopy.replace = lambda *a: os._exit(9); queuecopy._replace(Path(sys.argv[1]), b'new')"
    r = subprocess.run([sys.executable, "-c", killed, str(dest)], cwd=Path(__file__).resolve().parents[1], timeout=60)
    left, = dest.parent.glob("*.tmp")
    assert (r.returncode, left.read_bytes()) == (9, b"new")
    clear_left(p)
    assert left.exists()                                          # it may still be written
    elsewhere, named = p.state / left.name, dest.parent / f"{dest.name}.{'0' * 32}.tmp"
    other = dest.parent / "notes.tmp"
    for f in (left, elsewhere, named, other):
        f.touch()
        os.utime(f, (time.time() - 2 * LEFT_S,) * 2)
    clear_left(p)
    assert sorted(dest.parent.iterdir()) == sorted([dest, other])      # `named`: as an older ccx called it
    assert elsewhere.exists() and dest.read_bytes() == b"old\n"


@pytest.mark.parametrize("kept_in", ["old", "set-aside"])
def test_what_was_left_among_the_older_copies_is_cleared_too(tmp_path, kept_in):
    """#2337: the copies that `queuecopy` puts by are written the same way, one folder down."""
    p = Paths(tmp_path)
    there = queuecopy.folder(p) / kept_in
    (there / "deeper").mkdir(parents=True)
    name = "0" * 32 + ".tmp"
    left, new = there / name, there / ("1" * 32 + ".tmp")
    kept = [there / ("c" * 64 + ".jsonl"), there / "notes.tmp", there / ("0" * 31 + ".tmp"), there / "deeper" / name]
    for f in (left, new, *kept):
        f.write_bytes(b"x")
        if f != new:
            os.utime(f, (time.time() - 2 * LEFT_S,) * 2)
    clear_left(p)
    assert not left.exists() and all(f.exists() for f in (new, *kept))      # `new`: it may still be written
