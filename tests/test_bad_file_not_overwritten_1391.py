"""An unreadable state file must survive the next write, including a DSH flush."""
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from ccx import archive, intake, jsonfile, ledger, memsuggest
from ccx.config import Paths


@pytest.fixture(params=["oserror", "bad-json", "wrong-type"])
def bad_read(request, monkeypatch):
    @contextmanager
    def fault(path):
        good = path.read_bytes()
        with monkeypatch.context() as patch:
            if request.param == "bad-json":
                path.write_bytes(good.rstrip()[:-1])
            elif request.param == "wrong-type":
                path.write_bytes(b"null")
            else:
                read = Path.read_text

                def fail(target, *args, **kwargs):
                    if target == path:
                        raise OSError("read failed")
                    return read(target, *args, **kwargs)

                patch.setattr(Path, "read_text", fail)
            before = path.read_bytes()
            try:
                yield
            finally:
                assert path.exists() and path.read_bytes() == before
        if request.param != "oserror":
            path.write_bytes(good)

    return fault


def test_suggestions_preserve_history(tmp_path, bad_read):
    p = Paths(tmp_path)
    assert memsuggest.load(p) == []
    old = memsuggest.add(p, [{"text": "old preference"}, {"text": "another rule"}])
    path = memsuggest._file(p)
    with bad_read(path), pytest.raises(ValueError) as error:
        memsuggest.add(p, [{"text": "new preference"}])
    assert path.name in str(error.value)
    assert memsuggest.load(p) == old


def test_intake_preserves_taken_issues(tmp_path, monkeypatch, bad_read):
    p = Paths(tmp_path)
    monkeypatch.setattr(intake.ghpriv, "check_private", lambda *args: None)
    monkeypatch.setattr(intake.ghpriv, "login", lambda: "me")
    issues = [{"number": 1, "author": "me"}, {"number": 2, "author": "me"}]
    monkeypatch.setattr(intake, "_issues", lambda *args: issues)
    assert intake.scan(p, "o/tasks", "task", True)["open"] == 2
    path = intake._file(p)
    issues.append({"number": 3, "author": "me"})
    with bad_read(path), pytest.raises(ValueError) as error:
        intake.scan(p, "o/tasks", "task", True)
    assert path.name in str(error.value)
    assert set(intake.load(p)["issues"]) == {"o/tasks#1", "o/tasks#2"}
    assert [row["number"] for row in intake.scan(p, "o/tasks", "task", True)["new"]] == [3]


@pytest.fixture
def queue(monkeypatch):
    workspace, pend = archive._dsh_files()
    workspace.parent.mkdir(parents=True, exist_ok=True)
    workspace.write_bytes(b'{"global":{"archivedSessionIds":["old"]}}')
    assert archive.dsh_flush() == ""
    monkeypatch.setenv("CCX_DSH_DESKTOP", "open")
    assert archive.dsh_mark("old", False)[0]
    assert archive.dsh_mark("queued", True)[0]
    return workspace, pend


@pytest.mark.parametrize("action", ["enqueue", "flush", "mark-closed"])
def test_dsh_preserves_pending_changes(queue, monkeypatch, bad_read, action):
    workspace, pend = queue
    before = workspace.read_bytes()
    if action != "enqueue":
        monkeypatch.setenv("CCX_DSH_DESKTOP", "closed")
    with bad_read(pend):
        if action == "flush":
            message = archive.dsh_flush()
        else:
            ok, message = archive.dsh_mark("new", True)
            assert not ok
        assert pend.name in message
    assert workspace.read_bytes() == before
    monkeypatch.setenv("CCX_DSH_DESKTOP", "closed")
    assert archive.dsh_flush() == "ok"
    assert not pend.exists()
    assert json.loads(workspace.read_bytes())["global"]["archivedSessionIds"] == ["queued"]


def test_failed_replacement_leaves_originals(tmp_path, queue, monkeypatch):
    p = Paths(tmp_path)
    memsuggest.add(p, [{"text": "old preference"}])
    suggestions, pend = memsuggest._file(p), queue[1]
    before = suggestions.read_bytes(), pend.read_bytes()

    def fail(tmp, dest):
        raise OSError("replace failed")

    monkeypatch.setattr(ledger, "replace", fail)
    monkeypatch.setattr(jsonfile, "replace", fail)
    with pytest.raises(OSError, match="replace failed"):
        memsuggest.add(p, [{"text": "new preference"}])
    ok, message = archive.dsh_mark("new", True)
    assert not ok and "replace failed" in message
    assert (suggestions.read_bytes(), pend.read_bytes()) == before
    assert not list(suggestions.parent.glob("*.tmp")) and not list(pend.parent.glob("*.tmp"))
