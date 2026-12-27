"""Queue snapshots still fit when the final Windows path is just below the limit."""
import errno
from pathlib import Path

import pytest

from ccx import queuecopy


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
