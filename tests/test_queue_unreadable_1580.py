"""#1580: a queue file that is there but cannot be read is not an empty queue. Windows refuses to open a file another
program holds; that is played here by Path.read_text raising PermissionError. Synthetic tasks only."""
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from ccx import cli, decisions, queue

FOREVER = 10 ** 9


@contextmanager
def refused(times=FOREVER, error=PermissionError(13, "in use")):
    seen, read, opened = SimpleNamespace(left=times, waited=0.0), Path.read_text, Path.open

    def read_text(self, *a, **kw):
        if self.name == "queue.jsonl" and seen.left > 0:
            seen.left -= 1
            raise error
        return read(self, *a, **kw)

    def open_(self, mode="r", *a, **kw):             # the page may read it in parts
        if self.name == "queue.jsonl" and "r" in mode and seen.left > 0:
            raise error
        return opened(self, mode, *a, **kw)

    def sleep(s):
        seen.waited += s
    with mock.patch.object(Path, "read_text", read_text), mock.patch.object(Path, "open", open_), \
            mock.patch("ccx.queue.time.sleep", sleep):
        yield seen


@pytest.fixture
def root(tmp_path):
    queue.add(tmp_path, "One", "Keep me")
    return tmp_path


def journal(root):
    return queue.qdir(root) / "queue.jsonl"


def test_no_file_is_an_empty_queue_at_once(tmp_path):
    with refused(0) as seen:
        assert queue.load(tmp_path)["items"] == {} and queue.unfinished_line(tmp_path) == ""
    assert seen.waited == 0
    (tmp_path / "f").write_text("a file, not a project", encoding="utf-8")
    assert queue.load(tmp_path / "f")["items"] == {}


def test_a_piece_added_while_the_file_is_briefly_refused_gets_its_own_id(root):
    with refused(3):
        assert queue.add(root, "Two", "Keep me too")["id"] == "q2"
    assert [it["title"] for it in queue.load(root)["items"].values()] == ["One", "Two"]


@pytest.mark.parametrize("error", [PermissionError(13, "in use"), OSError(5, "Input/output error")])
@pytest.mark.parametrize("change", [
    lambda r: queue.add(r, "Two", "x"), lambda r: queue.add_plan(r, {"tasks": [{"brief": "x"}]}),
    lambda r: decisions.hold(r, "q1", "Which?", None), queue.propagate, queue.close_parents,
    lambda r: queue.set_budget(r, 1, lower_only=True)])
def test_nothing_is_written_over_a_queue_that_stays_unreadable(root, change, error):
    before = journal(root).read_bytes()
    with refused(error=error), pytest.raises(queue.QueueUnreadable, match="cannot read the work queue"):
        change(root)
    assert journal(root).read_bytes() == before


def test_the_wait_is_bounded_and_only_for_a_refusal(root):
    with refused() as seen, pytest.raises(queue.QueueUnreadable):
        queue.load(root)
    assert 2.5 < seen.waited < 3.5
    with refused(error=OSError(5, "Input/output error")) as seen, pytest.raises(queue.QueueUnreadable):
        queue.load(root)
    assert seen.waited == 0


@pytest.mark.parametrize("cmd", [["ls"], ["add", "Two"], ["done", "q1", "--ok", "1"], ["run"]])
def test_the_command_line_says_it_and_fails(root, cmd, monkeypatch, capsys):
    monkeypatch.setenv("CCX_HUB", str(root / "hub"))
    monkeypatch.chdir(root)
    before = journal(root).read_bytes()
    with refused():
        assert cli.main(["q", *cmd]) == 3
    said = json.loads(capsys.readouterr().out)
    assert said["ok"] is False and "cannot read the work queue" in said["error"]
    assert journal(root).read_bytes() == before


def test_the_session_start_line_says_it_without_holding_the_hook(root):
    with refused() as seen:
        assert "cannot be read" in queue.unfinished_line(root) or "读不到" in queue.unfinished_line(root)
    assert seen.waited < 0.5


def test_a_plan_cut_off_in_the_middle_names_what_is_already_in(root, monkeypatch):
    real, calls = queue.add, []

    def add(*a, **kw):
        calls.append(1)
        if len(calls) == 2:
            with refused():
                return real(*a, **kw)
        return real(*a, **kw)
    monkeypatch.setattr(queue, "add", add)
    with pytest.raises(queue.QueueUnreadable, match="Already added from this plan: a as q2; add only the rest"):
        queue.add_plan(root, {"tasks": [{"id": "a", "brief": "x"}, {"id": "b", "brief": "y"}]})
    assert list(queue.load(root)["items"]) == ["q1", "q2"]


def test_the_page_shows_the_other_projects_while_one_queue_is_refused(root):
    from ccx import ui
    from ccx.config import paths
    p, rd = paths(), ui.Reader(paths())
    with refused() as seen:
        assert ui.collect(p, root, rd=rd)["projects"] is not None and seen.waited == 0     # no wait in a poll

    def titles():
        return [piece["title"] for pr in ui.collect(p, root, rd=rd)["projects"] for tk in pr["tasks"]
                for piece in tk["pieces"]]
    assert titles() == ["One"]                       # a refused read was not kept as an empty queue
    queue.add(root, "Two", "x")
    with refused():
        assert titles() == ["One"]                   # what was seen before
    assert titles() == ["One", "Two"]
