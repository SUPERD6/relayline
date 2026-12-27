"""What the reviewers of a review that is called off had already used stays on the record of the run, once (fakes only)."""
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_same_vendor_review_1315 import record_of, run_with  # noqa: E402

from ccx import delegate, jobcost, receipt, review  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.request import Request  # noqa: E402

TWO = [("claude", "haiku", "low"), ("codex", "gpt-6-luna", "low")]
SPENT = {"model": "haiku", "started_at": "x", "ae_usd": 0.4, "usage": {"input_tokens": 30, "output_tokens": 10}}
UNPRICED = {**SPENT, "ae_usd": None}
UNREAD = {"model": "haiku", "started_at": "x", "ae_usd": None, "usage": {}, "kind": "timeout"}


def start(tmp_path, monkeypatch, one, reviewers=TWO):
    """A review beside the check of a run; `one(cancel)`: what the first reviewer does and returns. (what is asked, bg, record)"""
    _, run_id, wt = run_with(tmp_path, {"n.py": b"n = 1\n"})
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: reviewers)
    asked, ready = [], threading.Event()

    def run(req, p):
        asked.append(req.to)
        ready.wait(10)
        return one(bg["cancel"])
    monkeypatch.setattr(delegate, "run", run)
    record = {**record_of(run_id), "review": None, "result": {"status": "done", "summary": "s", "files_changed": ["n.py"]}}
    req = Request(to="codex", brief="b", mode="write", cwd=wt, review="on", check="exit 1", max_usd=5)
    bg = delegate._start_review(req, paths(), {}, record, wt, paths().runs / run_id, record["result"])
    while not asked and bg["thread"].is_alive():
        bg["thread"].join(0.02)
    return asked, ready, bg, record


def used(*attempts):
    return {"ok": False, "run_id": "r", "agent": "claude", "error": "it broke", "attempts": list(attempts)}


@pytest.mark.parametrize("reviewers", [TWO, TWO[:1]], ids=["another one was next", "it was the only one"])
@pytest.mark.parametrize("attempt, dropped", [
    (SPENT, {"usd": 0.4, "tokens": 40}),
    (UNPRICED, {"usd": 0, "tokens": 40, "usd_unknown": 1}),
    (UNREAD, {"usd": 0, "tokens": 0, "usd_unknown": 1, "used_unknown": 1}),
], ids=["priced", "without a price", "not read"])
def test_called_off_after_the_first_reviewer(tmp_path, monkeypatch, reviewers, attempt, dropped):
    def one(cancel):
        cancel.set()
        return used(attempt)
    asked, ready, bg, record = start(tmp_path, monkeypatch, one, reviewers)
    ready.set()
    delegate._finish_review(bg, record, paths(), keep=False, wait=20)
    assert asked == ["claude"]
    assert {k: v for k, v in record["review_dropped"].items() if k != "by"} == dropped
    assert receipt._spent(record) == pytest.approx(dropped["usd"])
    assert jobcost.before(paths(), {**record, "attempts": []})["chain_usd"] == pytest.approx(dropped["usd"])


def test_one_that_does_not_stop_is_of_unknown_cost(tmp_path, monkeypatch):
    hangs = threading.Event()

    def one(cancel):
        if len(asked) == 1:
            return used(SPENT)
        hangs.wait(30)
        return used(SPENT)
    asked: list = []
    more, ready, bg, record = start(tmp_path, monkeypatch, lambda cancel: (asked.append(1), one(cancel))[1])
    ready.set()
    try:
        while len(asked) < 2 and bg["thread"].is_alive():
            bg["thread"].join(0.05)
        delegate._finish_review(bg, record, paths(), keep=False, wait=0.2)
        for _ in range(2):                  # asked again when a disk is full: counted once
            assert record["review_dropped"] == {"usd": 0.4, "tokens": 40, "usd_unknown": 1, "used_unknown": 1}
            delegate._finish_review(bg, record, paths(), keep=False, wait=0.2)
    finally:
        hangs.set()
        bg["thread"].join(20)
    assert len(more) == 2


def test_a_review_that_breaks_after_a_reviewer_keeps_what_that_one_cost(tmp_path, monkeypatch):
    asked, ready, bg, record = start(tmp_path, monkeypatch, lambda cancel: used(SPENT))

    def broken(*a, **k):
        raise RuntimeError("broken")
    monkeypatch.setattr(review, "mark_independence", broken)
    ready.set()
    delegate._finish_review(bg, record, paths(), keep=True)
    assert record["review"]["verdict"] == "not-run" and "RuntimeError" in record["review"]["error"]
    assert record["review"]["usd"] == pytest.approx(0.4 * len(asked)) and record["review"]["used"]["tokens"] == 40 * len(asked)


def test_the_next_attempt_does_not_start_when_the_called_off_review_used_the_cap_up(tmp_path, monkeypatch):
    def one(cancel):
        cancel.set()
        return used(SPENT)
    _, ready, bg, record = start(tmp_path, monkeypatch, one)
    ready.set()
    delegate._finish_review(bg, record, paths(), keep=False, wait=20)
    assert receipt._capped(Request(to="codex", brief="b", max_usd=0.4), record, "fix round")
    assert not receipt._capped(Request(to="codex", brief="b", max_usd=0.5), {**record, "max_usd": None}, "fix round")
