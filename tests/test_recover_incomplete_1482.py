"""#1482: close a synthetic run once even when its current attempt lost identity fields."""
import os
import time
from unittest.mock import Mock, patch

import pytest
from _own_sleep import own_sleep

from ccx import learn, ledger, ledger_repair, recover
from ccx.config import Paths

PREVIOUS = {"agent": "previous", "model": "old", "rung": "previous:old:high", "seconds": 2,
            "usage": {"input_tokens": 7}, "ae_usd": 0.01, "session_id": "earlier"}
USAGE = {"input_tokens": 11, "output_tokens": 3}
TOTAL = {"input": 31, "cached": 0, "output": 5}


def close(tmp_path, current, attempts=(), *, takeover=False, booked=False, sid="session", usage=USAGE):
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    folder = p.runs / rid
    rec = dict(run_id=rid, state="running", ts=time.time(), cwd=str(tmp_path), session_id=sid,
               to="requested", agent="previous", model="old", effort="high", attempts=list(attempts))
    if current is not None:
        rec["current"] = current
    ledger.write_record(folder, rec)
    if takeover:
        lock = folder / "final.lock"
        lock.write_text('{"by":"sweep","host":"elsewhere"}', encoding="utf-8")
        os.utime(lock, (1, 1))
    if booked:
        ledger.append(p, {**rec, "kind": "interrupted"})

    with (patch("os.getpid", return_value=50000001), patch("ccx.runners.proc_start", return_value="synthetic"),
          patch.object(recover, "_partial", return_value=(usage, TOTAL if usage else None, [])) as read,
          patch.object(learn, "price_usd", return_value=0.023) as price):
        closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep", attempt_kind="killed")
        saved = ledger.load_run(p, rid)
        assert closed == saved
        assert (saved["state"], saved["kind"], saved["ok"]) == ("interrupted", "interrupted", False)
        assert (folder / "final.row").exists()
        assert (folder / "final.lock.1").exists() == takeover
        row, = ledger.rows(p)
        assert row["run_id"] == rid
        assert recover.close_dead(p, rid, "user_stopped", "stopped", "retry", "ccx stop") is None
        assert recover.sweep(p) == []
        assert ledger.load_run(p, rid) == saved
        assert ledger.rows(p) == [row]
    return saved, row, read, price


@pytest.mark.parametrize("identity,expected", [
    ({"vendor": "example-vendor"}, "unknown"),
    ({"agent": "actual", "vendor": "example-vendor"}, "actual"),
])
def test_recovered_summary_does_not_attribute_the_attempt_to_the_requested_agent(tmp_path, identity, expected):
    from ccx.delegate import compact

    saved, _, _, _ = close(tmp_path, {"n": 0, **identity}, usage={})
    result = compact({**saved, "tier": "T1"}, {})
    assert result["agent"] == expected
    assert saved["to"] == "requested" and saved["agent"] == identity.get("agent")
    assert not result["ok"]


def test_summary_before_the_first_attempt_still_uses_the_requested_agent(tmp_path):
    from ccx.delegate import compact

    pending = dict(run_id="pending", state="running", ok=False, tier="T1", to="requested",
                   attempts=[], cwd=str(tmp_path))
    assert compact(pending, {})["agent"] == "requested"


@pytest.mark.parametrize("current", [{"n": 0, "vendor": "example-vendor"},
                                     {"n": 0, "t0": 100, "agent": "  ", "vendor": "codex"}])
def test_vendor_alone_is_neither_an_agent_nor_a_usage_reader(tmp_path, current):
    saved, row, read, price = close(tmp_path, current, usage={})
    attempt, = saved["attempts"]
    assert attempt["vendor"] == current["vendor"]
    assert attempt["recovered"] and attempt["kind"] == "killed"
    for record in (saved, attempt):
        assert record.get("agent") is record.get("model") is record.get("effort") is None
    assert attempt["usage"] == {} and "codex_total" not in attempt
    assert attempt["ae_usd"] is attempt["cost_usd"] is None
    assert (row["attempts"], row["usage4"], row["ae_usd"], row["ae_unknown"]) == (1, {}, None, 1)
    assert "requested" not in row["quota_by_agent"]
    read.assert_not_called()
    price.assert_not_called()


@pytest.mark.parametrize("identity,agent,model", [
    ({"model": "new"}, None, "new"),
    ({"agent": "provider"}, "provider", None),
    ({"agent": ["bad"], "model": {"bad": 1}}, None, None),
])
def test_takeover_keeps_known_usage_but_cannot_price_partial_identity(tmp_path, identity, agent, model):
    current = {"n": 1, "cli": "codex", "vendor": "other", "t0": 100, **identity}
    saved, row, read, price = close(tmp_path, current, [PREVIOUS], takeover=True)
    previous, attempt = saved["attempts"]
    assert previous == PREVIOUS
    assert attempt["vendor"] == "other"
    for record in (saved, attempt):
        assert (record.get("agent"), record.get("model")) == (agent, model)
    assert attempt["usage"] == USAGE and attempt["codex_total"] == TOTAL
    assert attempt["ae_usd"] is attempt["cost_usd"] is None
    assert (row["attempts"], row["usage"]["input"], row["ae_by_agent"], row["ae_unknown"]) == (
        2, 18, {"previous": 0.01}, 1)
    assert row["quota_by_agent"] == {"previous": 7, agent or "unknown": 14}
    assert ledger.record_quota(saved, {}) == row["quota_by_agent"]
    read.assert_called_once_with("codex", "session", "", tmp_path, 100, None, short=[])
    price.assert_not_called()


@pytest.mark.parametrize("start,sid", [(None, "session"), ("bad", "session"), (100, None)])
def test_no_attempt_window_or_session_never_counts_unrelated_usage(tmp_path, start, sid):
    current = {"n": 0, "agent": "codex", "model": "new", "t0": start}
    saved, row, read, price = close(tmp_path, current, sid=sid)
    assert saved["attempts"][0]["usage"] == {}
    assert row["ae_usd"] is None and row["ae_unknown"] == 1
    read.assert_not_called()
    price.assert_not_called()


def test_known_agent_with_no_readable_usage_has_no_price(tmp_path):
    current = {"n": 0, "agent": "codex", "model": "new", "vendor": ["bad"], "t0": 100}
    saved, row, read, price = close(tmp_path, current, usage={})
    attempt, = saved["attempts"]
    assert not attempt.get("vendor") and attempt["usage"] == {}
    assert saved["current"] == current
    assert row["ae_usd"] is None and row["ae_unknown"] == 1
    read.assert_called_once_with("codex", "session", "", tmp_path, 100, None, short=[])
    price.assert_not_called()


def test_complete_attempt_uses_its_own_reader_baseline_and_price(tmp_path):
    before = {"input": 20, "cached": 0, "output": 2}
    current = {"n": 0, "agent": "provider", "cli": "codex", "model": "new", "effort": "low",
               "t0": 100, "before": before, "rung": "provider:new:low"}
    saved, row, read, price = close(tmp_path, current)
    attempt, = saved["attempts"]
    assert (saved["agent"], saved["model"], saved["effort"]) == ("provider", "new", "low")
    assert (attempt["usage"], attempt["codex_total"], attempt["ae_usd"]) == (USAGE, TOTAL, 0.023)
    assert (row["attempts"], row["ae_by_agent"]) == (1, {"provider": 0.023})
    read.assert_called_once_with("codex", "session", "", tmp_path, 100, before, short=[])
    price.assert_called_once_with(Paths(tmp_path), "provider", "new", USAGE, ts=100, requests=None)


@pytest.mark.parametrize("current", [None, "damaged", {"n": 1, "vendor": "other"}])
def test_no_pending_attempt_leaves_history_and_existing_row_alone(tmp_path, current):
    # n counts every list item, even the unreadable one before the completed attempt.
    attempts = ["unreadable", PREVIOUS]
    saved, row, read, price = close(tmp_path, current, attempts, takeover=True, booked=True)
    assert saved["attempts"] == attempts
    assert (saved["agent"], saved["model"]) == ("previous", "old")
    assert (row["attempts"], row["ae_usd"]) == (1, 0.01)
    read.assert_not_called()
    price.assert_not_called()


@pytest.mark.parametrize("agent", [None, "", "  "])
def test_sweep_books_a_missing_row_without_charging_the_requested_agent(tmp_path, agent):
    # The closer saved the interrupted record, then died before writing its row (#1132).
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    folder = p.runs / rid
    attempt = dict(recovered=True, agent=agent, vendor="other", seconds=1, usage=USAGE, ae_usd=None)
    ledger.write_record(folder, dict(run_id=rid, state="interrupted", kind="interrupted",
                                     to="requested", attempts=[attempt]))
    lock = folder / "final.lock"
    lock.write_text('{"by":"sweep","host":"elsewhere"}', encoding="utf-8")
    os.utime(lock, (1, 1))
    assert recover.sweep(p) == [rid]
    assert recover.sweep(p) == []
    row, = ledger.rows(p)
    assert row["to"] == "requested" and row["quota_by_agent"] == {"unknown": 14}
    assert ledger.load_run(p, rid)["attempts"] == [attempt]


def test_quota_resolves_each_attempt_before_applying_provider_weights():
    cfg = {"billing": {"providers": {"requested": {"quota_unit": 3}, "actual": {"models": {"new": 2}}}}}
    rec = {"to": "requested", "attempts": [
        {"recovered": True, "usage": USAGE},
        {"recovered": True, "agent": "  ", "quota_units": 5},
        {"recovered": True, "agent": "actual", "model": "new", "usage": USAGE},
        {"usage": USAGE},  # an ordinary legacy attempt still falls back to the requested agent
    ]}
    assert ledger.record_quota(rec, cfg) == {"unknown": 19, "actual": 28, "requested": 42}


def test_close_keeps_existing_recovered_attempt_but_clears_stale_identity(tmp_path):
    attempt = dict(recovered=True, seconds=1, usage=USAGE)
    saved, row, read, price = close(tmp_path, None, [PREVIOUS, attempt], takeover=True)
    assert saved["attempts"] == [PREVIOUS, attempt]
    assert saved["agent"] is saved["model"] is saved["effort"] is None
    assert row["quota_by_agent"] == {"previous": 7, "unknown": 14}
    read.assert_not_called()
    price.assert_not_called()


@pytest.mark.parametrize("deferred", [False, True])
def test_already_saved_attempt_without_agent_keeps_its_amount_once(tmp_path, deferred):
    attempt = dict(seconds=1, ae_usd=0.02, cost_usd=0.01234)
    if not deferred:
        saved, row, read, price = close(tmp_path, {"n": 0}, [attempt])
        read.assert_not_called()
        price.assert_not_called()
    else:
        p = Paths(tmp_path)
        rid = ledger.new_run_id(p)
        folder = p.runs / rid
        ledger.write_record(folder, dict(run_id=rid, state="interrupted", kind="interrupted",
                                         to="requested", attempts=[attempt]))
        lock = folder / "final.lock"
        lock.write_text('{"by":"sweep","host":"elsewhere"}', encoding="utf-8")
        os.utime(lock, (1, 1))
        assert recover.sweep(p) == [rid]
        assert recover.sweep(p) == []
        row, = ledger.rows(p)
        saved = ledger.load_run(p, rid)
    assert saved["attempts"] == [attempt]
    assert row["ae_by_agent"] == {"unknown": 0.02}
    assert row["ae_usd"] == 0.02 and row["cost_usd"] == 0.01234


def test_earlier_recovered_attempt_keeps_its_recorded_cost_without_an_agent(tmp_path):
    attempt = dict(recovered=True, seconds=1, usage=USAGE, ae_usd=0.02, cost_usd=0.01234)
    saved, row, _, _ = close(tmp_path, None, [attempt, PREVIOUS])
    assert saved["attempts"] == [attempt, PREVIOUS]
    assert row["cost_usd"] == 0.01234
    assert row["ae_by_agent"] == {"unknown": 0.02, "previous": 0.01}
    assert row["quota_by_agent"] == {"unknown": 14, "previous": 7}


@pytest.mark.parametrize("last,expected", [
    ({"recovered": True}, ("unknown", "None/None", None)),
    ({"recovered": True, "agent": "  ", "model": "new"}, ("unknown", "new/None", None)),
    ({"recovered": True, "agent": "actual", "effort": "low"}, ("actual", "None/low", "low")),
    ({"recovered": True, "agent": "actual", "model": "new", "effort": "low"}, ("actual", "new/low", "low")),
    ({}, ("previous", "old/high", "high")),
])
def test_receipt_of_an_old_record_only_inherits_identity_for_ordinary_attempts(tmp_path, last, expected):
    from ccx.delegate import compact

    rec = dict(run_id="old-run", cwd=str(tmp_path), tier="T1", ok=False, to="requested",
               agent="previous", model="old", effort="high", attempts=[PREVIOUS, last])
    result = compact(rec, {})
    assert (result["agent"], result["model"], result["effort"]) == expected


def _deferred_row(tmp_path, current, attempts):
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    folder = p.runs / rid
    ledger.write_record(folder, dict(run_id=rid, state="interrupted", kind="interrupted", to="requested",
                                     agent="previous", model="old", effort="high", current=current,
                                     attempts=attempts))
    lock = folder / "final.lock"
    lock.write_text('{"by":"sweep","host":"elsewhere"}', encoding="utf-8")
    os.utime(lock, (1, 1))
    assert recover.sweep(p) == [rid]
    assert recover.sweep(p) == []
    saved = ledger.load_run(p, rid)
    row, = ledger.rows(p)
    return saved, row


@pytest.mark.parametrize("agent", [None, "actual"])
@pytest.mark.parametrize("owed", [False, True])
def test_saved_current_attempt_uses_its_own_identity_even_before_recovery_marker(tmp_path, agent, owed):
    from ccx.delegate import compact

    current = {"n": 2, "model": "new", "effort": "low"}
    if agent:
        current["agent"] = agent
    # n indexes the original list, including unreadable entries. Only this last entry belongs to current.
    attempts = [PREVIOUS, "unreadable", dict(seconds=1, quota_units=14, ae_usd=0.02)]
    if owed:
        saved, row = _deferred_row(tmp_path, current, attempts)
    else:
        saved, row, read, price = close(tmp_path, current, attempts)
        assert (saved["agent"], saved["model"], saved["effort"]) == (agent, "new", "low")
        read.assert_not_called()
        price.assert_not_called()
    assert saved["attempts"] == attempts
    who = agent or "unknown"
    assert row["ae_by_agent"] == {"previous": 0.01, who: 0.02}
    assert row["quota_by_agent"] == {"previous": 7, who: 14}
    receipt = compact({**saved, "cwd": str(tmp_path), "tier": "T1", "ok": False}, {})
    assert (receipt["agent"], receipt["model"], receipt["effort"]) == (who, "new/low", "low")


@pytest.mark.parametrize("current", [{"n": 0, "model": "wrong"}, {"n": True}, {"model": "wrong"}])
def test_current_must_identify_the_saved_attempt_exactly(tmp_path, current):
    saved, row, _, _ = close(tmp_path, current, [PREVIOUS, {"seconds": 1, "quota_units": 14}])
    assert (saved["agent"], saved["model"], saved["effort"]) == ("previous", "old", "high")
    assert row["quota_by_agent"] == {"previous": 7, "requested": 14}


def test_completed_identity_overrides_outdated_current(tmp_path):
    current = {"n": 1, "agent": "different", "model": "wrong", "effort": "low"}
    attempts = [PREVIOUS, {"agent": "actual", "seconds": 1, "quota_units": 14}]
    saved, row, _, _ = close(tmp_path, current, attempts)
    assert (saved["agent"], saved["model"], saved["effort"]) == ("actual", None, None)
    assert row["quota_by_agent"] == {"previous": 7, "actual": 14}
    assert saved["attempts"] == attempts


def test_missing_elapsed_time_in_saved_attempt_still_closes(tmp_path):
    attempts = [PREVIOUS, {"quota_units": 14, "ae_usd": 0.02}]
    saved, row, _, _ = close(tmp_path, {"n": 1}, attempts)
    assert saved["attempts"] == attempts
    assert row["quota_by_agent"] == {"previous": 7, "unknown": 14}
    assert row["seconds"] == 2 and row["seconds_unknown"] == 1


def test_a_different_saved_model_does_not_inherit_the_planned_agent(tmp_path):
    current = {"n": 0, "agent": "configured", "model": "different", "effort": "high"}
    attempts = [{"model": "actual", "seconds": 1, "quota_units": 9, "ae_usd": 0.03}]
    saved, row, _, _ = close(tmp_path, current, attempts)
    assert saved["attempts"] == attempts
    assert (saved["agent"], saved["model"], saved["effort"]) == (None, "actual", None)
    assert row["quota_by_agent"] == {"unknown": 9} and row["ae_by_agent"] == {"unknown": 0.03}


@pytest.mark.parametrize("owed", [False, True])
@pytest.mark.parametrize("actual,known", [
    ({"vendor": "different"}, False),
    ({"vendor": "expected", "cli": "alternate"}, False),
    ({"vendor": "expected", "cli": "same"}, True),
])
def test_saved_provider_identity_must_agree_before_inheriting_fields(tmp_path, actual, known, owed):
    from ccx.delegate import compact

    current = dict(n=0, agent="planned", vendor="expected", cli="same", model="new", effort="low")
    attempts = [dict(actual, seconds=1, quota_units=14, ae_usd=0.02)]
    if owed:
        saved, row = _deferred_row(tmp_path, current, attempts)
    else:
        saved, row, read, price = close(tmp_path, current, attempts)
        expected = ("planned", "new", "low") if known else (None, None, None)
        assert (saved["agent"], saved["model"], saved["effort"]) == expected
        read.assert_not_called()
        price.assert_not_called()
    assert saved["attempts"] == attempts
    who = "planned" if known else "unknown"
    assert row["ae_by_agent"] == {who: 0.02}
    assert row["quota_by_agent"] == {who: 14}
    receipt = compact({**saved, "cwd": str(tmp_path), "tier": "T1", "ok": False}, {})
    assert receipt["agent"] == who
    assert receipt["model"] == ("new/low" if known else "None/None")
    assert receipt["effort"] == ("low" if known else None)


@pytest.mark.parametrize("start", [None, 0, "invalid", 1_750_000_000])
def test_recovery_distinguishes_an_unknown_duration_from_a_measured_zero(tmp_path, start):
    current = dict(n=1, agent="second", model="new", t0=start)
    with patch("ccx.recover.time.time", return_value=1_750_000_000):
        saved, row, _, _ = close(tmp_path, current, [PREVIOUS], usage={})
    last = saved["attempts"][-1]
    assert last["seconds"] == 0.0 and row["seconds"] == 2
    assert last.get("seconds_unknown", False) is (start != 1_750_000_000)
    assert row.get("seconds_unknown", 0) == int(start != 1_750_000_000)


def _session_records(tmp_path, groups):
    import json

    p = Paths(tmp_path)
    p.state.mkdir(parents=True, exist_ok=True)
    rows = []
    for n, attempts in enumerate(groups, 1):
        rid = f"r{n}"
        folder = p.runs / rid
        folder.mkdir(parents=True)
        ledger.write_record(folder, dict(run_id=rid, ts=n, to="codex", attempts=attempts))
        count = attempts[0]["usage"]["input_tokens"]
        rows.append(json.dumps({"run_id": rid, "to": "codex", "usage": {"input": count}}))
    p.ledger.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="")
    return p, rows


@pytest.mark.parametrize("problem,stored", [
    ("no_duration", True), ("no_duration", False), ("no_agent", True), ("no_agent", False),
    ("invalid_total", True),
])
def test_repair_can_read_a_session_total_without_rewriting_the_middle_run(tmp_path, problem, stored):
    groups = []
    for n in (1, 2, 3):
        attempt = dict(agent="codex", session_id="s", model="example", seconds=1, usage={"input_tokens": 10 * n})
        if n == 1 or (n == 2 and stored):
            attempt["codex_total"] = {"input": n * 10, "cached": 0, "output": 0}
            attempt["usage"] = {"input_tokens": 10}
        attempts = [attempt]
        if n == 2:
            if problem == "no_duration":
                del attempt["seconds"]
            elif problem == "no_agent":
                attempts.append({"seconds": 1, "ae_usd": 0.05})
            else:
                attempt["codex_total"]["input"] = "bad"
        groups.append(attempts)
    p, rows = _session_records(tmp_path, groups)
    middle = p.runs / "r2" / "run.json"
    original = middle.read_bytes()
    assert ledger_repair.repair(p)["runs_fixed"] == 1
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
    assert middle.read_bytes() == original
    assert p.ledger.read_text(encoding="utf-8").splitlines()[1] == rows[1]
    last, = ledger.load_run(p, "r3")["attempts"]
    assert last["usage"]["input_tokens"] == (20 if problem == "invalid_total" else 10)
    assert last["codex_total"]["input"] == 30
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


@pytest.mark.parametrize("agent", [None, "provider", "codex"])
@pytest.mark.parametrize("total", [20, 5, 0, None, -1, "bad"])
def test_recovered_usage_is_never_a_session_total_but_a_recorded_baseline_is(tmp_path, agent, total):
    from ccx.agents.codex import _codex_seen

    # A recovered attempt reports its own usage, never a cumulative turn. The reader can also
    # have found a separate token_count for the same session, with or without an agent name.
    first = dict(agent="codex", seconds=1, usage={"input_tokens": 10}, session_id="s",
                 codex_total={"input": 10, "cached": 0, "output": 0})
    middle = dict(recovered=True, agent=agent, seconds=1, session_id="s", ae_usd=None,
                  usage={"input_tokens": 4})
    if total is not None:
        middle["codex_total"] = {"input": total, "cached": 0, "output": 0}
    last = dict(agent="codex", seconds=1, usage={"input_tokens": 30}, session_id="s")
    p, rows = _session_records(tmp_path, ([first], [middle], [last]))
    saved = (p.runs / "r2" / "run.json").read_bytes()
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
    assert (p.runs / "r2" / "run.json").read_bytes() == saved
    assert p.ledger.read_text(encoding="utf-8").splitlines()[1] == rows[1]
    expected = 20 if total == 20 else 10
    assert ledger.load_run(p, "r3")["attempts"][0]["usage"]["input_tokens"] == 30 - expected
    assert _codex_seen({"attempts": [first, middle]}) == {"s": {"input": expected, "cached": 0, "output": 0}}
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


@pytest.mark.parametrize("stale", [
    {"input": 15, "cached": 2, "output": 7},
    {"input": 15, "cached": 4, "output": 0},
    {"input": 15},
    pytest.param({"input": 11, "cached": 5, "output": 6}, id="fresh-input-regressed"),
])
def test_recovery_keeps_the_last_complete_total_when_one_counter_regresses(tmp_path, stale):
    from ccx.agents.codex import _codex_seen

    old = {"input": 10, "cached": 3, "output": 5}
    first = dict(agent="codex", seconds=1, session_id="s", usage={"input_tokens": 10}, codex_total=old)
    middle = dict(recovered=True, seconds=1, session_id="s", usage={"input_tokens": 4}, codex_total=stale)
    last = dict(agent="codex", seconds=1, session_id="s",
                usage={"input_tokens": 27, "cached_input_tokens": 5, "output_tokens": 9})
    p, _ = _session_records(tmp_path, [[first], [middle], [last]])
    assert _codex_seen({"attempts": [first, middle]}) == {"s": old}
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
    assert ledger.load_run(p, "r3")["attempts"][0]["usage"]["input_tokens"] == 20
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


def test_repair_does_not_count_an_unrelated_incomplete_attempt_as_skipped(tmp_path):
    p, rows = _session_records(tmp_path, [[{"agent": "claude", "usage": {"input_tokens": 4}}]])
    for apply in (False, True):
        out = ledger_repair.repair(p, apply=apply)
        assert out["runs_fixed"] == 0 and "skipped_runs" not in out
    assert p.ledger.read_text(encoding="utf-8").splitlines() == rows


@pytest.mark.parametrize("cached,out", [(3, 0), (1, 6), (3, 6)])
def test_recovery_and_repair_charge_one_session_increment(tmp_path, monkeypatch, cached, out):
    import json
    from ccx.agents.codex import _codex_seen

    # Use the real partial reader and an old-style transcript with only a running total.
    sessions = tmp_path / "private-test-home" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setattr(recover, "codex_home", lambda: sessions.parent)
    reading = {"input_tokens": 15, "cached_input_tokens": cached, "output_tokens": out}
    line = {"payload": {"type": "token_count", "info": {"total_token_usage": reading}}}
    (sessions / "rollout-demo-sid.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")

    p = Paths(tmp_path)
    before = {"input": 10, "cached": 3, "output": 5}
    rid = ledger.new_run_id(p)
    current = {"cli": "codex", "n": 0, "before": before, "t0": 1}
    ledger.write_record(p.runs / rid, dict(run_id=rid, state="running", ts=1, session_id="sid", to="codex",
                                           current=current, attempts=[], cwd=str(tmp_path)))
    closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep")
    assert recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep") is None
    attempt, = closed["attempts"]
    valid = cached >= 3 and out >= 5
    if not valid:
        assert attempt["usage"] == {}
    expected = {"input": 15, "cached": cached, "output": out} if valid else before
    assert _codex_seen(closed) == {"sid": expected}

    rid2 = ledger.new_run_id(p)
    last = dict(agent="codex", seconds=1, session_id="sid",
                usage={"input_tokens": 27, "cached_input_tokens": 3, "output_tokens": 7})
    ledger.write_record(p.runs / rid2, dict(run_id=rid2, ts=2, to="codex", attempts=[last]))
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
    end, = ledger.load_run(p, rid2)["attempts"]
    for key, delta in (("input_tokens", 20), ("output_tokens", 2)):
        assert attempt["usage"].get(key, 0) + end["usage"][key] == delta
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


def test_recovery_keeps_individual_request_usage_when_the_total_is_stale():
    before = {"input": 10, "cached": 3, "output": 5}
    spent = {"input": 4, "cached": 1, "output": 1}
    stale = {"input": 15, "cached": 3, "output": 0}
    with patch.object(recover, "_codex_attempt", return_value=(spent, stale)):
        usage, total = recover.partial_usage("codex", "test-session", before=before)
    assert total == before
    assert (usage["input_tokens"], usage["cached_input_tokens"], usage["output_tokens"]) == (3, 1, 1)


@pytest.mark.parametrize("measured", [False, True])
def test_invalid_start_is_not_an_empty_session(tmp_path, measured):
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    current = dict(cli="codex", n=0, t0=1, before={"input": 10, "cached": 12, "output": 5})
    ledger.write_record(p.runs / rid, dict(run_id=rid, state="running", ts=1, session_id="sid", to="codex",
                                           current=current, attempts=[]))
    reading = {"input": 15, "cached": 3, "output": 6}
    spent = {"input": 4, "cached": 1, "output": 1} if measured else None
    with patch.object(recover, "_codex_attempt", return_value=(spent, reading)):
        closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep")
    attempt, = closed["attempts"]
    assert attempt["codex_total"] == reading  # a boundary for later work, not the interrupted turn's own cost
    assert attempt["usage"] == (recover.usage_dict(fresh=3, cached=1, out=1) if measured else {})


@pytest.mark.parametrize("counted", [False, True])
def test_request_and_session_totals_are_independent_across_recovery(tmp_path, monkeypatch, counted):
    import json
    from ccx.agents.codex import _codex_seen

    def snapshot(i, c, o):
        counts = dict(input_tokens=i, cached_input_tokens=c, output_tokens=o)
        return {"payload": {"type": "token_count", "info": {"total_token_usage": counts}}}

    # A stopped request has its own charge. Only a session reading tells us it also entered the running total.
    sessions = tmp_path / "private-test-home" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setattr(recover, "codex_home", lambda: sessions.parent)
    usage = dict(input_tokens=4, cached_input_tokens=1, output_tokens=1)
    rows = [snapshot(10, 3, 5), dict(timestamp="2026-01-02T00:00:00Z", type="token_usage_record",
                                    payload={"usage": usage})]
    if counted:
        rows.append(snapshot(14, 4, 6))
    rows.append(snapshot(15, 3, 0))  # trailing regression must not erase the last good snapshot
    (sessions / "rollout-demo-sid.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    before = dict(input=10, cached=3, output=5)
    current = dict(cli="codex", n=0, before=before, t0=1)
    ledger.write_record(p.runs / rid, dict(run_id=rid, state="running", ts=1, session_id="sid", to="codex",
                                           current=current, attempts=[]))
    closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep")
    attempt, = closed["attempts"]
    assert attempt["usage"] == recover.usage_dict(fresh=3, cached=1, out=1)
    expected = dict(input=14, cached=4, output=6) if counted else before
    assert _codex_seen(closed) == {"sid": expected}
    # The next turn itself used 16 inputs and 1 output in both sessions.
    rid2 = ledger.new_run_id(p)
    final = dict(agent="codex", seconds=1, session_id="sid",
                 usage=dict(input_tokens=expected["input"] - expected["cached"] + 16,
                            cached_input_tokens=expected["cached"], output_tokens=expected["output"] + 1))
    ledger.write_record(p.runs / rid2, dict(run_id=rid2, ts=2, to="codex", attempts=[final]))
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
    end, = ledger.load_run(p, rid2)["attempts"]
    assert end["usage"] == recover.usage_dict(fresh=16, cached=0, out=1)
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


def test_unchanged_start_does_not_prove_zero_cost_for_an_interrupted_request():
    before = dict(input=10, cached=3, output=5)
    with patch.object(recover, "_codex_attempt", return_value=(None, before)):
        usage, total = recover.partial_usage("codex", "test-session", before=before)
    assert usage == {} and total == before


@pytest.mark.parametrize("event", [
    {"timestamp": "1970-01-01T00:00:05Z", "payload": {"type": "token_count",
     "info": {"total_token_usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}}}},
    {"timestamp": "1970-01-01T00:00:05Z", "type": "token_usage_record",
     "payload": {"usage": {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}}},
])
def test_zero_only_codex_reading_leaves_interrupted_usage_and_cost_unknown(tmp_path, monkeypatch, event):
    import json

    sessions = tmp_path / "private-test-home" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setattr(recover, "codex_home", lambda: sessions.parent)
    (sessions / "rollout-demo-sid.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")

    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    ledger.write_record(p.runs / rid, dict(
        run_id=rid, state="running", ts=5, session_id="sid", to="codex",
        current=dict(agent="codex", model="gpt-6-luna", cli="codex", n=0, t0=5),
        attempts=[],
    ))
    closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep")
    attempt, = closed["attempts"]
    assert attempt["usage"] == {}
    assert attempt["ae_usd"] is None
    row, = ledger.rows(p)
    assert row.get("ae_unknown") == 1


@pytest.mark.parametrize("before,rows,expected,end", [
    (None, [(1, 10)], None, 10),
    (None, [(1, 10), (5, 14)], 4, 14),
    (None, [(5, 14), (1, 10)], 4, 14),
    (None, [(5, 14)], 14, 14),
    (None, [(None, 10)], None, 10),
    ({"input": 8}, [(1, 10), (5, 14)], 4, 14),
    ({"input": 10, "cached": 12}, [(5, 14)], None, 14),
    ({"input": 10, "cached": 12}, [(1, 10), (5, 14)], 4, 14),
])
def test_session_history_before_the_interruption_window(tmp_path, monkeypatch, before, rows, expected, end):
    import json
    from ccx.agents.codex import _codex_seen

    sessions = tmp_path / "private-test-home" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setattr(recover, "codex_home", lambda: sessions.parent)
    events = []
    for second, value in rows:
        stamp = f"1970-01-01T00:00:0{second}Z" if second is not None else None
        events.append({"timestamp": stamp, "payload": {"type": "token_count",
                       "info": {"total_token_usage": {"input_tokens": value, "output_tokens": 0}}}})
    (sessions / "rollout-demo-sid.jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf-8")

    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    current = dict(cli="codex", n=0, t0=5)
    if before is not None:
        current["before"] = before
    ledger.write_record(p.runs / rid, dict(run_id=rid, state="running", ts=5, session_id="sid", to="codex",
                                           current=current, attempts=[]))
    closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep")
    attempt, = closed["attempts"]
    assert attempt["usage"] == (recover.usage_dict(fresh=expected) if expected is not None else {})
    assert _codex_seen(closed) == {"sid": dict(input=end, cached=0, output=0)}
    rid2 = ledger.new_run_id(p)
    later = dict(agent="codex", seconds=1, session_id="sid", usage={"input_tokens": end + 7})
    ledger.write_record(p.runs / rid2, dict(run_id=rid2, ts=6, to="codex", attempts=[later]))
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
    assert ledger.load_run(p, rid2)["attempts"][0]["usage"] == recover.usage_dict(fresh=7)
    assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


def test_missing_old_usage_cannot_prevent_closing_a_known_attempt(tmp_path):
    earlier = dict(agent="codex", session_id="session", seconds=1, usage={"input_tokens": None})
    before = dict(input=10, cached=3, output=5)
    current = dict(cli="codex", n=1, t0=5, before=before)
    saved, _, read, _ = close(tmp_path, current, [earlier])
    assert saved["attempts"][0] == earlier
    read.assert_called_once_with("codex", "session", "", tmp_path, 5, before, short=[])


@pytest.mark.parametrize("case", ["broken-history", "stale-tail", "undated-copy", "damaged-request"])
def test_interrupted_usage_is_independent_of_rollout_order(tmp_path, monkeypatch, case):
    import itertools
    import json

    sessions = tmp_path / "private-test-home" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setattr(recover, "codex_home", lambda: sessions.parent)
    path = sessions / "rollout-demo-sid.jsonl"

    def snapshot(t, i, c, o):
        usage = dict(input_tokens=i, cached_input_tokens=c, output_tokens=o)
        return dict(timestamp=f"1970-01-01T00:00:0{t}Z" if t is not None else None,
                    payload={"type": "token_count", "info": {"total_token_usage": usage}})

    start, end = snapshot(1, 10, 3, 5), snapshot(5, 14, 4, 6)
    rows, expected = {
        "broken-history": ([snapshot(1, 10, 12, 5), end], {}),
        "stale-tail": ([snapshot(6, 15, 3, 0), start, end], recover.usage_dict(fresh=3, cached=1, out=1)),
        "undated-copy": ([end, snapshot(None, 14, 4, 6)], recover.usage_dict(fresh=10, cached=4, out=6)),
        "damaged-request": ([start, end, dict(type="token_usage_record", timestamp="1970-01-01T00:00:05Z",
                                              payload={"usage": {"input_tokens": "bad"}})],
                            recover.usage_dict(fresh=3, cached=1, out=1)),
    }[case]
    for order in itertools.permutations(rows):
        path.write_text("\n".join(map(json.dumps, order)), encoding="utf-8")
        measured, total = recover.partial_usage("codex", "sid", since=5)
        assert measured == expected and total == dict(input=14, cached=4, output=6)


@pytest.mark.parametrize("evidence", ["old-attempt", "last-request-only", "prior-request", "mixed-clocks"])
def test_missing_totals_never_prove_a_fresh_session(tmp_path, monkeypatch, evidence):
    import json
    from ccx.agents.codex import _codex_seen

    sessions = tmp_path / "private-test-home" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setattr(recover, "codex_home", lambda: sessions.parent)
    attempts, rows = [], []
    now, past = "1970-01-01T00:00:05Z", "1970-01-01T00:00:01Z"

    def reading(t, i):
        return dict(timestamp=t, payload={"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": i, "output_tokens": 0}}})

    if evidence == "old-attempt":
        attempts.append(dict(agent="codex", session_id="sid", usage={"input_tokens": 10, "output_tokens": None},
                             seconds=1))
    elif evidence == "last-request-only":
        rows.append(dict(timestamp=past, payload={"type": "token_count", "info": {"last_token_usage": {
            "input_tokens": 2, "output_tokens": 0}}}))
    elif evidence == "prior-request":
        rows.append(dict(timestamp=past, type="token_usage_record", payload={"usage": {"input_tokens": 2, "output_tokens": 0}}))
    else:
        rows.extend([reading(now, 10),
                     dict(timestamp=now, type="token_usage_record", payload={"usage": {"input_tokens": 5, "output_tokens": 0}})])
    mixed = evidence == "mixed-clocks"
    rows.append(reading(None if mixed else now, 15))
    (sessions / "rollout-demo-sid.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    p = Paths(tmp_path)
    rid = ledger.new_run_id(p)
    current = dict(cli="codex", n=len(attempts), t0=5)
    if mixed:
        current["before"] = {"input": 10}
    ledger.write_record(p.runs / rid, dict(run_id=rid, state="running", ts=5, session_id="sid", to="codex",
                                           current=current, attempts=attempts))
    closed = recover.close_dead(p, rid, "interrupted", "interrupted", "gone", "sweep")
    assert closed["attempts"][-1]["usage"] == (recover.usage_dict(fresh=5) if mixed else {})
    assert _codex_seen(closed) == {"sid": dict(input=15, cached=0, output=0)}
    if mixed:
        rid2 = ledger.new_run_id(p)
        later = dict(agent="codex", seconds=1, session_id="sid", usage={"input_tokens": 30})
        ledger.write_record(p.runs / rid2, dict(run_id=rid2, ts=6, to="codex", attempts=[later]))
        assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 1
        assert ledger.load_run(p, rid2)["attempts"][0]["usage"] == recover.usage_dict(fresh=15)
        assert ledger_repair.repair(p, apply=True)["runs_fixed"] == 0


@pytest.mark.parametrize("records", [False, True])
def test_first_live_reading_in_the_start_second(tmp_path, monkeypatch, records):
    """The fake has written just one reading when stopped, as in test_preflight_e2e."""
    import io
    import runpy
    import sys
    from pathlib import Path

    fakes = Path(__file__).parent / "fakes"
    env = {"CODEX_HOME": str(tmp_path), "CODEX_SQLITE_HOME": str(tmp_path), "FAKE_STATUS_CODEX": "hang"}
    if records:
        env["FAKE_RECORDS"] = "1"
    monkeypatch.syspath_prepend(str(fakes))
    monkeypatch.setattr(sys, "argv", ["fake_codex.py", "exec", "resume", "sample"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("hello"))
    when = 1_750_000_000.75
    with (patch.dict(os.environ, env, clear=True), patch.object(time, "time", return_value=when),
          patch.object(time, "gmtime", return_value=time.gmtime(when)),
          patch.object(time, "sleep", own_sleep(Mock(side_effect=InterruptedError))), pytest.raises(InterruptedError)):
        runpy.run_path(str(fakes / "fake_codex.py"), run_name="__main__")

    spent, _ = recover._codex_attempt("sample", when - 0.25, tmp_path)
    assert spent == ({"input": 19245, "cached": 0, "output": 207} if records else
                     {"input": 3000, "cached": 1000, "output": 120})
    # The same reading really is history for a later attempt. No grace window.
    assert recover._codex_attempt("sample", when + 0.125, tmp_path)[0] is None
