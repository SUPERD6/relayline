"""#1567: ledger.jsonl, board.jsonl and queue.jsonl are each understood by one module. The page reads them a few new
lines at a time, but gets the same rows as the owner, and a line nobody could read is counted where people look."""
import ast
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

import pytest
from _own_sleep import own_sleep

from ccx import board, cli, ledger, needsyou, notify, queue, queuerules, ui, viewreader, waitcount, workbench
from ccx.config import Paths
from ccx.workbench_actions import Refused
from test_ui import pieces, put_run
from test_workbench import _find, _job, _run, clerk, desk  # noqa: F401 - the workbench's fixtures

CCX = Path(ui.__file__).resolve().parent
STATIC = CCX / "ui_static"


def j(**row) -> bytes:
    return json.dumps(row).encode()


# What no reader may take for a record, each on a line of its own.
BAD = {"half a line": b'{"run_id": "r9", "to', "not an object": b'["verify"]', "a number": b"3", "null": b"null",
       "a byte that is not UTF-8": b'{"id": 9, "run_id": "r9", "text": "a\xffb"}',
       "nested too deep": b'{"id": 9, "a": ' + b"[" * 100_000 + b"]" * 100_000 + b"}",
       "a number too long": b'{"id": 9, "a": ' + b"9" * 5000 + b"}"}

RUN1, RUN2 = (j(run_id=r, to="codex", start_tier="T1", usage={"input": 5}, sessions=["s-" + r]) for r in ("r1", "r2"))
DISMISS = j(type="dismiss", run_id="r1")
LEDGERS = {
    "plain": [RUN1, RUN2, j(type="verify", run_id="r1", ok=True)],
    "dismissed": [RUN1, RUN2, DISMISS],
    "dismissed, then judged": [RUN1, DISMISS, j(type="verify", run_id="r1", ok=False)],
    "dismissed, then a probable verdict": [RUN1, DISMISS, j(type="verify", run_id="r1", ok=True, soft=True)],
    "a verdict changed": [RUN1, j(type="verify", run_id="r1", ok=True), j(type="verify", run_id="r1", ok=False)],
    **{name: [RUN1, bad, RUN2] for name, bad in BAD.items()},
}
MESSAGES = [j(id=n, **{"from": "codex", "to": "all", "thread": "t", "text": str(n)}) for n in (1, 2)]
BOARDS = {"plain": MESSAGES, "no id": [MESSAGES[0], j(id="2", text="x"), j(id=True), MESSAGES[1]],
          **{name: [MESSAGES[0], bad, MESSAGES[1]] for name, bad in BAD.items()}}
ENDINGS = {"newline": b"\n", "no newline yet": b"", "half of the next line": b'\n{"id": 3, "run_id'}


@pytest.fixture
def digits():
    old = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(4300)
    yield
    sys.set_int_max_str_digits(old)


@pytest.fixture
def p(tmp_path, digits):
    p = Paths(tmp_path / "hub")
    p.state.mkdir(parents=True)
    return p


@pytest.fixture
def work(tmp_path):
    work = tmp_path / "work"
    (work / ".git").mkdir(parents=True)
    (work / ".ccx" / "queue").mkdir(parents=True)
    return work


# ---- the same file gives the owner and the page the same rows
@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("case", LEDGERS)
def test_ledger_rows_are_the_owners(p, case, ending):
    server = ui.UI(p)
    lines = LEDGERS[case]
    p.ledger.write_bytes(lines[0] + b"\n")
    assert server._ledger_rows() == ledger.rows(p)
    p.ledger.write_bytes(b"\n".join(lines) + ENDINGS[ending])             # grown since: only the new lines are read
    assert server._ledger_rows() == ledger.rows(p) != []
    assert server._ledger_rows() == ledger.rows(p)                        # asking again changes nothing


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("case", BOARDS)
def test_board_entries_are_the_owners(p, work, case, ending):
    rd, f = ui.Reader(p), work / ".ccx" / "board.jsonl"
    f.write_bytes(BOARDS[case][0] + b"\n")
    assert ui.board_entries(rd, work) == board.entries(work)
    f.write_bytes(b"\n".join(BOARDS[case]) + ENDINGS[ending])
    assert [e["id"] for e in ui.board_entries(rd, work)] == [1, 2]
    assert ui.board_entries(rd, work) == board.entries(work)


def test_a_line_is_read_once_when_its_end_arrives_later(p, work):
    rd, f = ui.Reader(p), work / ".ccx" / "board.jsonl"
    for text, ids in ((MESSAGES[0], [1]), (MESSAGES[0] + b"\n", [1]), (MESSAGES[0] + b"\n" + MESSAGES[1][:20], [1]),
                      (MESSAGES[0] + b"\n" + MESSAGES[1], [1, 2]), (MESSAGES[0] + b"\n" + MESSAGES[1] + b"\n", [1, 2])):
        f.write_bytes(text)
        assert [e["id"] for e in ui.board_entries(rd, work)] == ids == [e["id"] for e in board.entries(work)]


def _queue_pieces(p, work):
    """(id, title, status) of the queue as the page and the workbench list it."""
    page = [(x["id"], x["title"]) for x in pieces(ui.collect(p, work))]
    desk = [(r["queue_id"], r["title"]) for r in workbench.collect(ui.Reader(p), work, 7)[0]["tasks"]]
    return sorted(page), sorted(desk)


def test_queue_items_are_the_owners(p, work):
    queue.add(work, "One", "a")
    queue.add(work, "Two", "b")
    f = queue.journal(work)
    f.write_bytes(f.read_bytes() + b'{"ev": "upd\n' + j(ev="update", id="q1", title="First", ts=5.0))
    want = [(i, it["title"]) for i, it in sorted(queue.load(work)["items"].items())]
    assert want == [("q1", "First"), ("q2", "Two")]
    page, desk = _queue_pieces(p, work)
    assert page == desk == want


# ---- what could not be read is counted, and the count is shown
@pytest.mark.parametrize("source", ["ledger", "board", "queue"])
@pytest.mark.parametrize("case", BAD)
def test_unreadable_lines_are_counted_and_the_rest_stays(p, work, source, case):
    put_run(p.hub, "r1", work)
    queue.add(work, "One", "a")
    board.post(work, "codex", "all", "@person which?", "topic")
    p.ledger.write_bytes(RUN1 + b"\n")
    data = ui.collect(p, work)
    assert data["unreadable_lines"] == 0
    assert workbench.collect(ui.Reader(p), work, 7)[0]["incomplete"] == 0
    f = {"ledger": p.ledger, "board": work / ".ccx" / "board.jsonl",
         "queue": queue.journal(work)}[source]
    good = f.read_bytes()
    f.write_bytes(good + BAD[case] + b"\n" + BAD[case] + b"\n")
    rd, desk = ui.Reader(p), ui.Reader(p)
    for _ in range(2):                                                     # not counted again on the next refresh
        now = ui.collect(p, work, rd=rd)
        assert now["unreadable_lines"] == 2
        assert len(pieces(now)) == len(pieces(data)) == 2 and len(now["conversations"]) == 1
        index = workbench.collect(desk, work, 7)[0]
        assert index["incomplete"] == 2
        assert sorted(r["source"] for r in index["tasks"]) == ["message", "queue", "run"]
    if source == "ledger":
        assert ledger.unreadable_lines(p) == 2                             # `ccx doctor` says the same number
    f.write_bytes(good)                                                    # repaired: the notice goes away
    assert ui.collect(p, work, rd=rd)["unreadable_lines"] == 0


def test_a_file_that_cannot_be_opened_is_counted(p, work):
    f = work / ".ccx" / "board.jsonl"
    f.write_bytes(MESSAGES[0] + b"\n")
    page, desk = ui.Reader(p), ui.Reader(p, keep_last=False)
    assert ui.board_entries(page, work) == ui.board_entries(desk, work) != []
    f.unlink()
    f.mkdir()
    assert [e["id"] for e in ui.board_entries(page, work)] == [1] and len(ui.board_entries(desk, work)) == 1
    assert page.skipped[f] == desk.skipped[f] == 1
    f.rmdir()
    assert ui.board_entries(page, work) == [] and page.skipped[f] == 0       # no board is not a damaged one


@pytest.fixture
def locked(monkeypatch):
    """Files in the returned set cannot be opened by the page (a scanner or another program holds them)."""
    shut = set()

    def opener(f, *a, **kw):
        if f in shut:
            raise PermissionError(13, "held by another program")
        return open(f, *a, **kw)
    monkeypatch.setattr(viewreader, "open", opener, raising=False)
    return shut


def test_a_file_that_stays_shut_keeps_showing_what_was_read(p, work, locked):
    f = work / ".ccx" / "board.jsonl"
    f.write_bytes(b"null\n" + MESSAGES[0] + b"\n" + MESSAGES[1])            # a damaged line; the last one has no newline
    page, desk = ui.Reader(p), ui.Reader(p, keep_last=False)
    assert [e["id"] for e in ui.board_entries(page, work)] == [1, 2] and ui.board_entries(desk, work)
    with f.open("ab") as fh:
        fh.write(b"\n" + j(id=3) + b"\n")
    locked.add(f)
    for _ in range(3):
        assert [e["id"] for e in ui.board_entries(page, work)] == [1, 2] and page.skipped[f] == 2
        assert [e["id"] for e in ui.board_entries(desk, work)] == [1, 2] and desk.skipped[f] == 2
    locked.clear()
    for rd in (page, desk):
        assert [e["id"] for e in ui.board_entries(rd, work)] == [1, 2, 3] and rd.skipped[f] == 1


def test_a_judged_run_does_not_wait_again_while_the_ledger_is_shut(p, work, locked):
    for rid in ("r1", "r2"):
        put_run(p.hub, rid, work)
    verdict = j(type="verify", run_id="r1", ok=True, ts=1.0) + b"\n"
    p.ledger.write_bytes(RUN1 + b"\n" + RUN2 + b"\n" + verdict)
    rd = ui.Reader(p)
    assert needsyou.waiting(p, rd=rd) == 1
    with p.ledger.open("ab") as f:
        f.write(j(type="verify", run_id="r2", ok=True, ts=2.0) + b"\n")
    locked.add(p.ledger)
    for _ in range(3):
        ui.collect(p, work, rd=rd)
        assert needsyou.waiting(p, rd=rd) == 1
    locked.clear()                                                         # same size and times: only now readable
    assert needsyou.waiting(p, rd=rd) == 0


def test_the_session_start_count_parses_only_the_verdicts(p, work, monkeypatch):
    put_run(p.hub, "r1", work)
    p.ledger.write_bytes(RUN1 + b"\n" + BAD["a byte that is not UTF-8"] + b"\n" + RUN2 + b"\n"
                         + j(type="verify", run_id="r1", ok=False) + b"\n" + BAD["not an object"] + b"\n"
                         + j(type="verify", run_id="r1", ok=True))
    assert ledger.read_verdicts(p) == ledger.last_verdicts(ledger.rows(p)) != {}
    real, seen = ledger.read_row, []
    monkeypatch.setattr(ledger, "read_row", lambda line: seen.append(line) or real(line))
    assert waitcount.recount(p)[0] == 0
    assert seen and all('"verify"' in line for line in seen)


def test_a_ledger_that_cannot_be_opened_gives_the_session_start_no_count(p, work, monkeypatch):
    put_run(p.hub, "r1", work, kind="env", ok=False)
    p.ledger.write_bytes(j(type="verify", run_id="r1", ok=True, ts=1.0) + b"\n")

    def shut(f, *a, **k):
        if f == p.ledger:
            raise PermissionError(13, "held by another program")
        return open(f, *a, **k)
    monkeypatch.setattr(ledger, "open", shut, raising=False)
    with pytest.raises(OSError):
        waitcount.recount(p)
    assert not (p.state / waitcount.FILE).exists()


# ---- the page shows a damaged queue; nothing is written that the queue then refuses
# What `queue.load` refuses, or reads otherwise than the page.
SKIPPED = ("half a line", "a byte that is not UTF-8")
REFUSED = {**{k: v for k, v in BAD.items() if k not in SKIPPED},
           "an item with no time": j(ev="add", id="q2", title="Two"),
           "an update with an odd time": j(ev="update", id="q1", status="failed", ts="now")}


def _piece(desk, work):  # noqa: F811
    _run(desk.p, work, label="q:q1", check={"passed": True})
    queue.add(work, "One", "a")
    queue.update(work, "q1", status="done", run="receipt")
    return _find(desk, queue_id="q1")


def _records(p, work):
    return [f.read_bytes() for f in (p.runs / "receipt" / "run.json", p.ledger, queue.journal(work))]


@pytest.mark.parametrize("end", [b"\n", b""], ids=["whole line", "no newline"])
@pytest.mark.parametrize("case", REFUSED)
def test_a_verdict_is_refused_before_a_damaged_queue_can_refuse_half_of_it(
        tmp_path, desk, clerk, digits, case, end):  # noqa: F811
    work = tmp_path / "work"
    row = _piece(desk, work)
    preview = clerk.prepare(_job(row))
    with queue.journal(work).open("ab") as f:
        f.write(REFUSED[case] + end)
    if not end and case in BAD:                                            # cut off while it was written: it never counted
        clerk.confirm({"nonce": preview["nonce"]})
        assert queue.load(work)["items"]["q1"]["verdict"] is True and len(queue.journal(work).read_bytes().splitlines()) == 4
        return
    before = _records(desk.p, work)
    for action in ("accept", "reject"):
        with pytest.raises(Refused, match="queue_unreadable|changed"):
            clerk.prepare(_job(row, action))
    with pytest.raises(Refused, match="queue_unreadable|changed"):
        clerk.confirm({"nonce": preview["nonce"]})
    assert _records(desk.p, work) == before
    if end:
        shown = _find(desk, queue_id="q1")                                 # still listed, with nothing to press
        assert shown["title"] == "One" and shown["actions"] == [] and desk.snapshot()["incomplete"] == 1


@pytest.mark.parametrize("run, asks_on", [("receipt", False), ("resume", False), ("resume2", False), ("other", True)])
def test_the_check_stops_at_the_queue_the_verdict_goes_to(tmp_path, desk, monkeypatch, run, asks_on):  # noqa: F811
    """The piece keeps its first run, was rejected with a resume of it and then redone: a verdict on any of the three
    goes to its own queue, so a damaged one asked after it is no reason to refuse."""
    mine, damaged = tmp_path / "work", tmp_path / "damaged"
    _piece(desk, mine)
    queue.update(mine, "q1", verdict=False, verdict_run="resume")
    queue.add(damaged, "Another", "a")
    with queue.journal(damaged).open("ab") as f:
        f.write(b"null\n")
    first = json.loads((desk.p.runs / "receipt" / "run.json").read_text(encoding="utf-8"))
    for rid, up in (("resume", "receipt"), ("resume2", "resume"))[:2 if run == "resume2" else 1]:
        (desk.p.runs / rid).mkdir()
        (desk.p.runs / rid / "run.json").write_text(json.dumps({**first, "run_id": rid, "resumed_from": up}),
                                                    encoding="utf-8")
    monkeypatch.setattr(queuerules, "_verdict_queues", lambda record: [(mine, "q1"), (damaged, "q1")])
    rec = {**first, "run_id": run, "verdict": {"ok": True}, **({"resumed_from": "resume"} if run == "resume2" else {})}
    for step in (queuerules.check_run_verdict, lambda r, p: queuerules.record_run_verdict(r, p=p)):
        with pytest.raises(ValueError) if asks_on else nullcontext():
            step(rec, desk.p)
    if run != "receipt":                            # that one was not the last word on the piece
        assert queue.load(mine)["items"]["q1"]["verdict"] is (not asks_on)


def test_a_refused_queue_is_named(tmp_path, desk, clerk):  # noqa: F811
    row = _piece(desk, tmp_path / "work")
    with queue.journal(tmp_path / "work").open("ab") as f:
        f.write(b"null\n")
    with pytest.raises(Refused, match="queue_unreadable"):
        clerk.prepare(_job(row))
    assert "queue_unreadable:[" in (STATIC / "workbench.js").read_text(encoding="utf-8")


class Held:
    """Refuses to open `f` the first `times` times."""
    def __init__(self, monkeypatch, f, times):
        self.f, self.left, self.slept = f, times, 0
        monkeypatch.setattr(viewreader, "open", self.open, raising=False)
        monkeypatch.setattr(ui.time, "sleep", own_sleep(self.sleep))

    def open(self, f, *a, **kw):
        if f == self.f and self.left > 0:
            self.left -= 1
            raise PermissionError(13, "held by another program")
        return open(f, *a, **kw)

    def sleep(self, seconds):
        self.slept += seconds


def test_a_queue_held_for_a_moment_does_not_stop_a_verdict(tmp_path, desk, clerk, monkeypatch):  # noqa: F811
    work = tmp_path / "work"
    row = _piece(desk, work)
    Held(monkeypatch, queue.journal(work), 3)
    preview = clerk.prepare(_job(row))
    Held(monkeypatch, queue.journal(work), 3)
    clerk.confirm({"nonce": preview["nonce"]})
    assert queue.load(work)["items"]["q1"]["verdict"] is True


def test_a_queue_that_stays_held_is_the_reason_given(tmp_path, desk, clerk, monkeypatch):  # noqa: F811
    work = tmp_path / "work"
    row = _piece(desk, work)
    before = _records(desk.p, work)
    held = Held(monkeypatch, queue.journal(work), 10 ** 6)
    with pytest.raises(Refused, match="queue_unreadable"):
        clerk.prepare(_job(row))
    assert 0 < held.slept < 4 and _records(desk.p, work) == before


def test_a_run_of_no_queue_can_be_judged_while_a_queue_is_held(tmp_path, desk, clerk, monkeypatch):  # noqa: F811
    work = tmp_path / "work"
    _piece(desk, work)
    _run(desk.p, work, "alone", check={"passed": True})
    row = _find(desk, run_id="alone")
    Held(monkeypatch, queue.journal(work), 10 ** 6)
    assert clerk.prepare(_job(row))["nonce"]


def test_a_queue_with_half_a_line_that_is_held_for_a_moment(tmp_path, desk, clerk, monkeypatch):  # noqa: F811
    work = tmp_path / "work"
    _piece(desk, work)
    with queue.journal(work).open("ab") as f:
        f.write(BAD["half a line"] + b"\n")
    row = _find(desk, queue_id="q1")
    real, left, mine = Path.read_bytes, [2], queue.journal(work)

    def read_bytes(f):
        if f == mine and left[0]:
            left[0] -= 1
            raise PermissionError(13, "held by another program")
        return real(f)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert clerk.prepare(_job(row))["nonce"] and not left[0]


def test_the_first_scan_of_notify_waits_for_a_held_queue(tmp_path, desk, monkeypatch):  # noqa: F811
    work, sent = tmp_path / "work", []
    _piece(desk, work)
    Held(monkeypatch, queue.journal(work), 3)
    watch = notify.Watcher(desk.p, {"hook_file": "", "hold_programs": [], "hold_seconds": 60}, sent.append)
    for _ in range(2):
        watch.poll(full=False)
    assert watch.seen and not sent and not watch.pending


def test_the_workbench_list_keeps_a_queue_it_cannot_open_just_now(tmp_path, desk, monkeypatch):  # noqa: F811
    work = tmp_path / "work"
    _piece(desk, work)
    queue.add(work, "Two", "b")
    held = Held(monkeypatch, queue.journal(work), 1)
    index = desk.snapshot()
    assert [t["status"] for t in index["tasks"]] == ["review"] and index["incomplete"] == 1 and not held.slept
    assert len(desk.snapshot()["tasks"]) == 2


@pytest.mark.parametrize("case", SKIPPED)
def test_a_line_queue_commands_skip_does_not_stop_a_verdict(tmp_path, desk, clerk, case):  # noqa: F811
    work = tmp_path / "work"
    _piece(desk, work)
    with queue.journal(work).open("ab") as f:
        f.write(BAD[case] + b"\n")
    row = _find(desk, queue_id="q1")
    assert row["actions"] == ["accept", "reject"]
    clerk.confirm({"nonce": clerk.prepare(_job(row))["nonce"]})
    assert queue.load(work)["items"]["q1"]["verdict"] is True


def test_nor_does_it_after_an_earlier_yes_in_that_queue(tmp_path, desk):  # noqa: F811
    """The page and the commands count the lines they skip differently: what they make of the queue is the same."""
    work = tmp_path / "work"
    _piece(desk, work)
    queue.update(work, queue.add(work, "Two", "b")["id"], status="done", verdict=True)
    with queue.journal(work).open("ab") as f:
        f.write(BAD["half a line"] + b"\n")
    assert _find(desk, queue_id="q1")["actions"] == ["accept", "reject"]


@pytest.mark.parametrize("line, said", [(b"null", ".jsonl line 4: expected"), (REFUSED["an item with no time"], "KeyError")])
def test_ccx_verify_refuses_before_it_writes(tmp_path, desk, monkeypatch, capsys, line, said):  # noqa: F811
    """The page's `ccx verify` buttons: a queue's run whose piece the page could not read is listed on its own."""
    work = tmp_path / "work"
    _piece(desk, work)
    with queue.journal(work).open("ab") as f:
        f.write(line + b"\n")
    monkeypatch.chdir(tmp_path)
    before = _records(desk.p, work)
    assert cli.main(["verify", "receipt", "--ok", "1"]) != 0
    assert said in capsys.readouterr().out
    assert _records(desk.p, work) == before


@pytest.mark.parametrize("event", ["verify", "dismiss"])
@pytest.mark.parametrize("rid", [None, 3, ["r1"], {}])
def test_a_verdict_that_names_no_run_is_unreadable(p, work, event, rid):
    put_run(p.hub, "r1", work)
    p.ledger.write_bytes(RUN1 + b"\n" + j(type=event, run_id=rid, ok=True) + b"\n")
    assert [r["run_id"] for r in ledger.rows(p)] == ["r1"] and ledger.unreadable_lines(p) == 1
    assert ui.collect(p, work)["unreadable_lines"] == 1
    assert workbench.collect(ui.Reader(p), work, 7)[0]["incomplete"] == 1


def test_the_card_does_not_wait_for_a_queue_file_that_is_in_use(p, work):
    queue.add(work, "One", "a")
    q = queue.load(work)
    rd = ui.Reader(p, keep_last=False)
    rd.skipped[queue.journal(work)] = 1
    assert workbench._writable(rd, work, q) is True
    with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "in use")), \
            mock.patch("ccx.queuecopy.time.sleep", own_sleep(sleep := mock.Mock())):
        assert workbench._writable(rd, work, q) is False and not sleep.called


def test_a_queue_event_of_an_unknown_kind_is_noticed(p, work):
    queue.add(work, "One", "a")
    with queue.journal(work).open("ab") as f:
        f.write(j(ev="rename", id="q1", to="Two", ts=5.0) + b"\n")
    assert list(queue.load(work)["items"]) == ["q1"]
    assert ui.collect(p, work)["unreadable_lines"] == 1


def test_a_message_with_no_writer_is_shown_on_the_home_page_and_counted_in_the_workbench(p, work):
    put_run(p.hub, "r1", work)
    (work / ".ccx" / "board.jsonl").write_bytes(MESSAGES[0] + b"\n" + j(id=2, text="who?") + b"\n")
    data = ui.collect(p, work)
    assert data["conversations"][0]["messages"] == 2 and data["unreadable_lines"] == 0      # nothing is left out
    assert workbench.collect(ui.Reader(p), work, 7)[0]["incomplete"] == 1                   # it cannot list this one


def test_the_pages_say_the_number():
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "D.unreadable_lines" in app and 't("unreadable_lines"' in app
    strings = json.loads((STATIC / "strings.json").read_text(encoding="utf-8"))
    assert all("{n}" in strings[lang]["unreadable_lines"] for lang in ("en", "zh"))
    assert '+data.incomplete+' in (STATIC / "workbench.js").read_text(encoding="utf-8")


# ---- guard: nobody else opens or parses these three files
OWNERS = {"ledger.py": "ledger.jsonl", "board.py": "board.jsonl", "queue.py": "queue.jsonl"}
READERS = {"read_row", "read_entry", "read_event"}          # the owner's reader of one line
LOOKS = {"exists", "is_file", "stat", "resolve"}            # asking about the file, not reading it
NAMED_ELSEWHERE = {
    ("config.py", "ledger.jsonl"): "Paths.ledger: where the hub keeps it",
    ("beside.py", "ledger.jsonl"): "Beside.ledger: a name of its own, so that the hub's is not taken for the second folders'; no such file is written",
    ("commands/board.py", "board.jsonl"): "asks only whether the project has a board, on every prompt",
    ("project.py", "board.jsonl"): "left_outside asks only whether there is anything in it (#1425)",
    ("queuecopy.py", "queue.jsonl"): "queue.load asks it for the lines, queue.journal for the file they are in",
    ("backup.py", "ledger.jsonl"): "a file that goes into a pack, by its name",
    ("backup.py", "ccx/ledger.jsonl"): "a restore puts the rows of two copies together byte for byte (backup._join), damaged "
                                       "ones too; of a row it reads only which one it is and whether it is whole",
    ("project.py", "queue/queue.jsonl"): "left_outside asks only whether there is anything in it (#1425)",
}


def _parsed_elsewhere(name: str, source: str) -> list[str]:
    """`line: what` for each place in a module that names, opens or parses another module's journal."""
    tree = ast.parse(source)
    up = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    files = {f for owner, f in OWNERS.items() if owner != name}
    out = [f"{n.lineno}: {n.value}" for n in ast.walk(tree) if isinstance(n, ast.Constant) and id(n) not in docs
           and isinstance(n.value, str) and n.value.endswith(tuple(files)) and (name, n.value) not in NAMED_ELSEWHERE]

    def is_path(n):
        return (isinstance(n, ast.Attribute) and n.attr == "ledger"
                or isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("journal", "_file")
                or isinstance(n, ast.Call) and ast.unparse(n.func).endswith("queuecopy.read_from") and name != "queue.py")
    kept = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and is_path(n.value)
            for t in n.targets if isinstance(t, ast.Name)}
    for n in ast.walk(tree):
        if not (is_path(n) or isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in kept):
            continue
        by = up[n]
        reads = (isinstance(by, ast.Call) and isinstance(by.func, ast.Attribute) and by.func.attr == "records"
                 and len(by.args) == 2 and isinstance(by.args[1], ast.Attribute) and by.args[1].attr in READERS)
        if not (reads or isinstance(by, (ast.Assign, ast.Compare))
                or isinstance(by, ast.Attribute) and by.attr in LOOKS):
            out.append(f"{n.lineno}: {ast.unparse(by)[:100]}")
    return out


def test_only_the_owner_parses_a_journal():
    found = {}
    for f in sorted(CCX.rglob("*.py")):
        name = f.relative_to(CCX).as_posix()
        if name != "ledger.py" and (hits := _parsed_elsewhere(name, f.read_text(encoding="utf-8"))):
            found[name] = hits
    assert not found, ("read these through their owner (Reader.records with ledger.read_row, board.read_entry or "
                       f"queue.read_event; ledger.rows, board.entries, queue.load): {found}")


@pytest.mark.parametrize("code", [
    "for x in p.ledger.read_text().splitlines(): json.loads(x)",
    "rd.lines(rd.p.ledger, _fold_rows, [])",
    "with open(self.p.ledger) as f: pass",
    "rd.records(p.ledger, json.loads)",
    "f = board.journal(root)\nf.read_bytes()",
    "log_lines(read_log_text(wq.journal(root)))",
    "queuecopy.read_from(p, root).read_bytes()",
    "x = root / '.ccx' / 'board.jsonl'",
    "x = f'{root}/.ccx/queue/queue.jsonl'"])
def test_the_guard_sees_another_reader(code):
    assert _parsed_elsewhere("other.py", code)


def test_the_guard_lets_the_owners_reader_pass():
    assert not _parsed_elsewhere("other.py", '"""Reads board.jsonl."""\nf = board.journal(r)\nif f.exists():\n'
                                             "    rd.records(f, board.read_entry)\nrd.records(p.ledger, ledger.read_row)")
