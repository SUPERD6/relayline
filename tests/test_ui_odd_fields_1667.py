"""#1667: one line of the ledger or the queue whose field is of the wrong type does not take the whole `ccx ui` page down:
it is counted as a line that cannot be read, and the rest is shown."""
import json
import time

import pytest

from ccx import ledger, ui
from ccx import queue as wq
from ccx.config import Paths

RID = "20260101-000000-0001"


def append(f, **row):
    with f.open("a", encoding="utf-8", newline="") as fh:
        fh.write(json.dumps({"ts": time.time(), **row}) + "\n")


@pytest.fixture
def hub(tmp_path):
    p, work = Paths(tmp_path / "hub"), tmp_path / "work"
    work.mkdir()
    (p.runs / RID).mkdir(parents=True)
    rec = {"run_id": RID, "ts": time.time(), "to": "codex", "label": "q:q1", "cwd": str(work), "ok": True, "state": "finished",
           "result": {"status": "done"}, "attempts": []}
    (p.runs / RID / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    append(p.ledger, run_id=RID, to="codex", status="done")
    wq.add(work, "One", "brief", minutes=5)
    wq.update(work, "q1", status="done", run=RID, cost_usd=0.5)
    return p, work


def page(hub):
    p, work = hub
    rd = ui.Reader(p)
    [task] = [t for pr in ui.collect(p, work, rd=rd, quota_wait=False)["projects"] for t in pr["tasks"]]
    return task["spent"], [pc["title"] for pc in task["pieces"]], {f.name: n for f, n in rd.skipped.items() if n}


def test_the_page_as_it_is(hub):
    assert page(hub) == (0.5, ["One"], {})


@pytest.mark.parametrize("field", [{"cost_usd": "n/a"}, {"cost_usd": ["1"]}, {"run": [RID]}, {"run": {"a": 1}},
                                   {"worktree": ["x"]}, {"worktree": 5}], ids=str)
def test_a_queue_line(hub, field):
    append(wq.journal(hub[1]), ev="update", id="q1", **field)
    assert page(hub) == (0.5, ["One"], {wq.journal(hub[1]).name: 1})


@pytest.mark.parametrize("run_id", [[RID], {"a": 1}, 5], ids=str)
def test_a_ledger_line(hub, run_id):
    append(hub[0].ledger, run_id=run_id, to="codex")
    assert page(hub) == (0.5, ["One"], {"ledger.jsonl": 1})
    assert [r["run_id"] for r in ledger.rows(hub[0])] == [RID] and ledger.unreadable_lines(hub[0]) == 1


def test_a_budget_as_text_or_without_end_keeps_the_piece(hub):
    """`q add --plan` and `--budget inf` write these; the page does not read a piece's own budget."""
    for i, budget in enumerate(("0.50", float("inf")), 2):
        append(wq.journal(hub[1]), ev="add", id=f"q{i}", title=f"T{i}", brief="b", budget_usd=budget)
    assert page(hub) == (0.5, ["One", "T2", "T3"], {})


def test_a_field_that_is_empty_is_no_damage(hub):
    append(wq.journal(hub[1]), ev="update", id="q1", run=None, live=None, budget_usd=None)
    append(hub[0].ledger, type="note")
    assert page(hub)[2] == {}


def test_a_queue_budget_without_end_is_no_limit(hub):
    p, work = hub
    wq.set_budget(work, float("inf"))
    data = ui.collect(p, work, rd=ui.Reader(p), quota_wait=False)
    [task] = [t for pr in data["projects"] for t in pr["tasks"]]
    assert task["budget"] is None
    json.dumps(data, allow_nan=False, default=list)        # a browser cannot read `Infinity`
