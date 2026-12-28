"""History readers share the parent walk, but keep their own link and ordering rules."""
import random

import pytest

from ccx import ledger, queueruns, runlinks, ways


def report(monkeypatch, runs, *verdicts, unread=None):
    monkeypatch.setattr(ledger, "rows", lambda p: list(verdicts))
    monkeypatch.setattr(ways, "_records", lambda *args: runs)
    return ways.pieces(None, unread=unread)


class Counted(dict):
    links = 0

    def get(self, key, *args):
        if key in ("review_of", "resumed_from"):
            Counted.links += 1
        return super().get(key, *args)


@pytest.mark.parametrize("reverse", [False, True])
def test_long_chain_costs_a_bounded_number_of_parent_reads_per_row(monkeypatch, reverse):
    runs = [Counted(run_id=str(i), ts=1, resumed_from=str(i - 1) if i else None) for i in range(1100)]
    if reverse:
        runs.reverse()  # parent is not necessarily in the cache
    Counted.links = 0
    (piece,) = report(monkeypatch, runs)
    assert (piece["run_id"], piece["follow_ups"]) == ("0", 1099)
    assert Counted.links <= 8 * len(runs)
    Counted.links = 0
    assert [r["run_id"] for r in queueruns._by_start(runs)] == [str(i) for i in range(1100)]
    assert Counted.links <= 8 * len(runs)


@pytest.mark.parametrize("bad", [7, ["a"], {"id": "a"}, 0, [], {}, "../a"])
def test_bad_resume_is_neither_a_completed_head_nor_a_reason_to_lose_other_work(monkeypatch, bad):
    runs = [{"run_id": "z"}, {"run_id": "b", "resumed_from": bad},
            {"run_id": "c", "resumed_from": "b"}, {"run_id": "a", "resumed_from": "z"}]
    unread = []
    (piece,) = report(monkeypatch, runs, {"type": "verify", "run_id": "c", "ok": True}, unread=unread)
    assert (piece["run_id"], piece["follow_ups"], piece["judged"]) == ("z", 1, False)
    assert unread == ["b"]
    assert [r["run_id"] for r in queueruns._by_start(runs)] == ["b", "z", "a", "c"]


def test_independent_work_does_not_need_a_chain_index():
    runs = [{"run_id": str(i)} for i in range(1000)]
    assert runlinks.positions(runs, lambda r: r.get("resumed_from")) == {}
    runs[-1]["resumed_from"] = "0"
    assert runlinks.positions(runs, lambda r: r.get("resumed_from")) == {id(runs[-1]): ("0", 1)}


def test_duplicate_ids_do_not_replace_a_records_own_start(monkeypatch):
    broken = {"run_id": "a", "resumed_from": "gone"}
    head = {"run_id": "a"}
    for runs in ([broken, head], [head, broken]):
        (piece,) = report(monkeypatch, runs)
        assert (piece["run_id"], piece["follow_ups"]) == ("a", 0)
    review = {"run_id": "a", "review_of": "z"}
    other = {"run_id": "z"}
    assert queueruns._by_start([review, head, other]) == [head, other, review]
    # A broken copy can also point back to a different record with its own ID.
    (piece,) = report(monkeypatch, [{"run_id": "a", "resumed_from": "b"}, {"run_id": "b", "resumed_from": "a"}, head])
    assert (piece["run_id"], piece["follow_ups"]) == ("a", 1)


def test_legacy_numeric_review_is_not_a_numeric_resume(monkeypatch):
    runs = [{"run_id": 7}, {"run_id": "b", "review_of": 7}, {"run_id": "c", "resumed_from": 7}]
    unread = []
    (piece,) = report(monkeypatch, runs, unread=unread)
    assert (piece["run_id"], piece["follow_ups"], unread) == (7, 1, ["c"])
    assert [r["run_id"] for r in queueruns._by_start(runs)] == [7, "c", "b"]


def test_answers_are_skipped_as_work_but_link_their_children_and_verdicts(monkeypatch):
    runs = [{"run_id": "d", "resumed_from": "a", "resume_chain": 0},
            {"run_id": "b", "resumed_from": "a", "continued": True},
            {"run_id": "a"}, {"run_id": "c", "resumed_from": "d"},
            {"run_id": "e", "review_of": "c", "resumed_from": "b"}]
    out = report(monkeypatch, runs, {"type": "verify", "run_id": "e", "ok": False},
                 {"type": "verify", "run_id": "c", "ok": True})
    assert [(x["run_id"], x["follow_ups"], x.get("ok")) for x in out] == [("b", 0, None), ("a", 2, False)]


def test_shared_tails_missing_roots_and_cycles_match_a_fresh_walk_per_record(monkeypatch):
    rng = random.Random(1179)
    ids = [f"r{i}" for i in range(32)]
    for _ in range(50):
        rng.shuffle(ids)
        parents = {rid: rng.choice([*ids, None, None, "outside"]) for rid in ids}
        runs = [{"run_id": rid, "resumed_from": parent, "ts": rng.randrange(3)} for rid, parent in parents.items()]
        counts = {rid: 0 for rid, parent in parents.items() if not parent}
        depths = {}
        for rid in ids:
            at, seen = rid, set()
            while parents[at] in parents and parents[at] not in seen:
                seen.add(at)
                at = parents[at]
            depths[rid] = len(seen)
            if at in counts and at != rid:
                counts[at] += 1
        assert [(r["run_id"], r["follow_ups"]) for r in report(monkeypatch, runs)] == list(counts.items())
        want = sorted(runs, key=lambda r: (r["ts"], depths[r["run_id"]], r["run_id"]))
        assert queueruns._by_start(runs) == want
