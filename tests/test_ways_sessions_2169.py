"""The same carry-on links as jobcost.last_id, without a ledger scan for every link."""
import random

from ccx import jobcost, ledger, ways


class CountedRows(list):
    visits = 0

    def __iter__(self):
        for row in super().__iter__():
            self.visits += 1
            yield row


def test_counting_pieces_scans_the_ledger_a_bounded_number_of_times(monkeypatch):
    runs = [{"run_id": str(i), "ts": i, "sessions": [str(i)]} for i in range(1000)]
    rows = CountedRows(runs)
    reads = []

    def read(p):
        reads.append(p)
        return rows

    monkeypatch.setattr(ledger, "rows", read)
    monkeypatch.setattr(ways, "_records", lambda *args: runs)
    assert len(ways.pieces(None)) == 1000
    assert rows.visits == 1000                  # just the verdicts when no agent took over
    assert len(reads) == 1

    rows.visits = 0
    for i in range(9, 1000, 10):
        runs[i]["route"] = {"carried_on": {"session": str(i - 1)}}
    pieces = ways.pieces(None)
    assert len(pieces) == 900
    assert sum(x["follow_ups"] for x in pieces) == 100
    assert rows.visits <= 3000
    assert len(reads) == 2                      # one snapshot per report


def test_latest_run_may_be_outside_the_report(monkeypatch):
    runs = [{"run_id": "a", "ts": 1}, {"run_id": "b", "ts": 2, "continued": True, "resumed_from": "a"},
            {"run_id": "d", "ts": 2, "route": {"carried_on": {"session": "s"}}}]
    rows = [{"run_id": "e", "ts": 2, "sessions": ["s"]},  # later than d by id
            {"run_id": "b", "ts": 2, "sessions": 5, "session_id": "s"},
            {"run_id": "a", "ts": 1, "sessions": [[], "s", "s"]},
            {"type": "verify", "run_id": "c", "ts": 2, "sessions": ["s"]}]
    monkeypatch.setattr(ledger, "rows", lambda p: rows)
    monkeypatch.setattr(ways, "_records", lambda *args: runs)
    assert [(x["run_id"], x["follow_ups"]) for x in ways.pieces(None)] == [("a", 0), ("b", 1)]
    # The newest match has no record in the requested period. Never fall back to an older one.
    rows.append({"run_id": "c", "ts": 2, "sessions": ["s"]})
    assert [x["run_id"] for x in ways.pieces(None)] == ["a", "b", "d"]


def test_carry_on_matches_single_lookups_in_shuffled_ledgers(monkeypatch):
    rng = random.Random(2169)
    monkeypatch.setattr(ledger, "rows", lambda p: rows)
    monkeypatch.setattr(ways, "_records", lambda *args: runs)
    for _ in range(20):
        runs, rows = [], []
        for i in range(24):
            rid = f"20260101-0000{i:02}-x"
            ts = rng.choice([1, 2, 3, None])
            sid = rng.choice(["s", "t", "u"])
            rec = {"run_id": rid, "ts": ts, "route": {"kind": "code"}}
            if i % 3 == 0:
                rec["route"]["carried_on"] = {"session": rng.choice(["s", "t", "missing", None, [], ["bad"]])}
            if i % 5:
                runs.append(rec)
            rows.append({"run_id": rid, "ts": ts, "session_id": rng.choice([sid, None]),
                         "sessions": rng.choice([[sid], [sid, {}, "t"], [sid, ["bad"]], None, 7])})
        rows.extend([{"type": "verify", "run_id": runs[0]["run_id"], "ok": True},
                     {"sessions": ["s"]}, {"run_id": "outside", "ts": 2, "session_id": "t"}])
        rng.shuffle(rows)
        got = ways.pieces(None)
        # Replace each carry-on with the explicit predecessor found by the original single lookup.
        visible = {r["run_id"] for r in runs}
        for rec in runs:
            up = jobcost.carried_from(None, rec)
            rec["route"].pop("carried_on", None)
            if up in visible:
                rec["resumed_from"] = up
        assert got == ways.pieces(None)
