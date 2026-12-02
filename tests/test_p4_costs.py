"""Cumulative Claude receipts: fake streams only, no provider calls."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/eval"))
import p4_long_session as P
from test_p4_long_session import fake_engine

COSTS = [.1229, .1755, .2583]
READS = [105337, 79423, 215807]


def receipt(turn, sid="session"):
    usage = dict.fromkeys(P.USAGE_COUNTERS, 0)
    usage["cache_read_input_tokens"] = READS[turn - 1]
    model = {v: 0 for v in P.USAGE_COUNTERS.values()}
    model["cacheReadInputTokens"] = sum(READS[:turn])
    return {"type": "result", "session_id": sid, "total_cost_usd": COSTS[turn - 1],
            "usage": usage, "modelUsage": {"fake": model}, "subtype": "success"}


def cumulative_engine(monkeypatch):
    original = P.r5.r3.last_result

    def result(out):
        fin = original(out)
        messages = list(P.PF._events(out))
        turn = messages[0]["message"]["usage"]["cache_read_input_tokens"] // 100
        return receipt(turn, fin["session_id"])

    monkeypatch.setattr(P.r5.r3, "last_result", result)


def self_units(tasks):
    return [u for u in P.schedule(tasks) if u["arm"] == "self"][:3]


def test_shared_fake_cli_emits_native_cumulative_protocol(fake_engine):
    a, tasks, _ = fake_engine
    assert P.run_experiment(a, tasks, P.schedule(tasks)) == 0
    rows = P.read_jsonl(a.out)
    for arm in P.ARMS:
        arm_rows = [r for r in rows if r["arm"] == arm]
        assert [r["lead_cumulative_usd"] for r in arm_rows] == [.1, .2, .3, .4]
        assert [r["lead_usd"] for r in arm_rows] == pytest.approx([.1] * 4)
        assert [r["lead_result_usage"]["cache_read_input_tokens"] for r in arm_rows] == [100, 200, 300, 400]
        assert [r["lead_model_usage"]["cache_read_input_tokens"] for r in arm_rows] == [100, 300, 600, 1000]
        assert all(r["cost_complete"] and r["cost_cumulative_check"] for r in arm_rows)
        assert sum(r["usd"] for r in arm_rows) == pytest.approx(.4)


def test_three_resumed_receipts_charge_only_deltas(fake_engine, monkeypatch):
    a, tasks, _ = fake_engine
    cumulative_engine(monkeypatch)
    assert P.run_experiment(a, tasks, self_units(tasks)) == 0
    rows = P.read_jsonl(a.out)
    assert [r["lead_cumulative_usd"] for r in rows] == COSTS
    assert [r["lead_usd"] for r in rows] == pytest.approx([.1229, .0526, .0828])
    assert sum(r["usd"] for r in rows) == pytest.approx(.2583)
    assert rows[-1]["episode_usd"] == .2583
    assert all(r["cost_cumulative_check"] and r["cost_complete"] for r in rows)
    assert P.read_jsonl(a.out.with_suffix(".events.jsonl"))[0]["spent_known_usd"] == pytest.approx(.2583)
    assert P.summary(rows, 4)["all"]["arms"]["self"]["cost_known_usd"] == .2583


@pytest.mark.parametrize("bad", ["backwards", "missing", "mismatch", "missing result"])
def test_bad_resume_is_unknown_retains_previous_and_stops(fake_engine, monkeypatch, bad):
    a, tasks, log = fake_engine
    cumulative_engine(monkeypatch)
    original = P.r5.r3.last_result

    def result(out):
        fin = original(out)
        if fin["total_cost_usd"] == COSTS[1]:
            if bad == "backwards":
                fin["total_cost_usd"] = .1
            elif bad == "missing":
                fin.pop("total_cost_usd")
            elif bad == "mismatch":
                fin["modelUsage"]["fake"]["cacheReadInputTokens"] += 1
            else:
                return {}
        return fin

    monkeypatch.setattr(P.r5.r3, "last_result", result)
    assert P.run_experiment(a, tasks, self_units(tasks)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == len(log.read_text(encoding="utf-8").splitlines()) == 2
    assert rows[-1]["lead_previous_cumulative_usd"] == .1229
    assert rows[-1]["lead_usd"] is None and rows[-1]["usd"] is None
    assert not rows[-1]["cost_complete"]
    if bad in ("mismatch", "missing result"):
        assert rows[-1]["cost_cumulative_check"] is False
    event, = P.read_jsonl(a.out.with_suffix(".events.jsonl"))
    assert event["cost_unknown"] and event["reason"] == "budget_unknown"
    assert event["spent_known_usd"] == pytest.approx(.1229)


@pytest.mark.parametrize("counter", list(P.USAGE_COUNTERS.values()))
def test_all_four_usage_counters_are_cross_checked(counter):
    state = P.LeadCost()
    fin = receipt(1)
    fin["modelUsage"]["fake"][counter] += 1
    row = state.observe(fin)
    assert row["cost_cumulative_check"] is False and row["lead_usd"] is None
    assert state.cumulative == 0 and state.failed


@pytest.mark.parametrize("field", ["usage", "modelUsage", "total_cost_usd"])
def test_missing_first_receipt_fields_are_unknown_and_poison_session(field):
    state = P.LeadCost()
    fin = receipt(1)
    fin.pop(field)
    assert state.observe(fin)["lead_usd"] is None
    assert state.observe(receipt(2))["lead_usd"] is None
    assert state.cumulative == 0


# #662: a background task that finishes after the first turn starts a second turn, and the CLI prints a second
# `result` in the same invocation. Numbers below are the two real receipts of one such unit, reduced to the counters.
TWO_TURN = [
    {"type": "result", "session_id": "s", "total_cost_usd": 0.1096408, "subtype": "success",
     "usage": {"input_tokens": 18, "output_tokens": 4805, "cache_read_input_tokens": 108548,
               "cache_creation_input_tokens": 12675},
     "modelUsage": {"m": {"inputTokens": 18, "outputTokens": 4805, "cacheReadInputTokens": 108548,
                          "cacheCreationInputTokens": 12675}}},
    {"type": "result", "session_id": "s", "total_cost_usd": 0.1193798, "subtype": "success",
     "usage": {"input_tokens": 2, "output_tokens": 228, "cache_read_input_tokens": 18590,
               "cache_creation_input_tokens": 1399},
     "modelUsage": {"m": {"inputTokens": 20, "outputTokens": 5033, "cacheReadInputTokens": 127138,
                          "cacheCreationInputTokens": 14074}}},
]


def stream_of(*results):
    return "\n".join(json.dumps(r) for r in results) + "\n"


def test_last_turn_alone_is_still_unknown():
    """The old reading: only the last result's usage is compared, so the cumulative modelUsage differs."""
    assert P.LeadCost().observe(TWO_TURN[-1])["lead_usd"] is None


def test_two_result_turns_are_summed_and_charged_the_cumulative_cost():
    row = P.LeadCost().observe(P.lead_result(stream_of(*TWO_TURN), 0), True)
    assert row["cost_cumulative_check"] is True and row["cost_errors"] == []
    assert row["lead_usd"] == pytest.approx(0.1193798)
    # the last turn's raw usage and the summed counters are kept apart
    assert row["lead_result_usage"]["output_tokens"] == 228
    assert row["lead_summed_usage"]["output_tokens"] == 5033 and row["lead_result_count"] == 2
    assert "rule v2" in row["cost_basis"] and row["cost_basis"] != OLD_BASIS


def test_single_result_row_has_count_one_and_the_new_basis():
    row = P.LeadCost().observe(receipt(1))
    assert row["lead_result_count"] == 1 and row["lead_summed_usage"] == row["lead_model_usage"]
    assert row["cost_basis"] == P.COST_BASIS and row["cost_basis"] != OLD_BASIS


OLD_BASIS = ("CLI session cumulative total_cost_usd minus previous validated cumulative; modelUsage counters "
             "checked against summed per-invocation result.usage")


def assistant(parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent, "message": {}}


@pytest.mark.parametrize("tail", [[assistant()], [{"type": "system", "subtype": "init"}]])
def test_run_cut_after_the_second_result_is_unknown(tail):
    """3 turns, killed in turn 3: only two results are printed and their sum equals the turn-2 cumulative."""
    fin = P.lead_result(stream_of(*TWO_TURN, *tail), 0)
    row = P.LeadCost().observe(fin, True)
    assert row["lead_usd"] is None and row["cost_cumulative_check"] is False
    assert any("stream continues" in e for e in row["cost_errors"])


def test_subagent_events_after_the_last_result_do_not_count_as_a_cut():
    fin = P.lead_result(stream_of(*TWO_TURN, assistant(parent="toolu_1")), 0)
    assert P.LeadCost().observe(fin, True)["lead_usd"] == pytest.approx(0.1193798)


@pytest.mark.parametrize("rc", [None, 1, 143])
def test_several_results_need_a_clean_exit(rc):
    row = P.LeadCost().observe(P.lead_result(stream_of(*TWO_TURN), rc), True)
    assert row["lead_usd"] is None and row["lead_summed_usage"] == dict.fromkeys(P.USAGE_COUNTERS)


def test_model_cost_sum_must_match_total_cost():
    first, second = (json.loads(json.dumps(r)) for r in TWO_TURN)
    second["modelUsage"]["m"]["costUSD"] = 0.1193798
    assert P.LeadCost().observe(P.lead_result(stream_of(first, second), 0), True)["lead_usd"] is not None
    second["modelUsage"]["m"]["costUSD"] = 0.2
    row = P.LeadCost().observe(P.lead_result(stream_of(first, second), 0), True)
    assert row["lead_usd"] is None and "costUSD" in " ".join(row["cost_errors"])


def replay(tmp_path, rows, name="rows.jsonl"):
    source = tmp_path / name
    for r in rows:
        P.append_jsonl(source, r)
    return P.recompute_rows(P.read_jsonl(source))


def test_old_row_without_new_fields_replays_with_the_old_rule_and_label(tmp_path):
    """A row written before rule v2: replayed from the row alone, same verdict, its own basis label, no v2 fields."""
    fin = receipt(1)
    old = {"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "session",
           "lead_cumulative_usd": COSTS[0], "lead_result_usage": fin["usage"],
           "lead_model_usage": {k: sum(m[v] for m in fin["modelUsage"].values()) for k, v in P.USAGE_COUNTERS.items()},
           "cost_basis": OLD_BASIS, "cost_complete": True, "ccx_usd": 0, "usd": COSTS[0], "lead_usd": COSTS[0]}
    out = replay(tmp_path, [old])[0]
    assert out["lead_usd"] == pytest.approx(COSTS[0]) and out["cost_basis"] == OLD_BASIS
    assert "lead_summed_usage" not in out and "lead_result_count" not in out


def test_v2_row_replays_from_its_own_fields(tmp_path):
    row = P.LeadCost().observe(P.lead_result(stream_of(*TWO_TURN), 0), True)
    row.update({"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "s",
                "cost_complete": True, "ccx_usd": 0, "usd": row["lead_usd"]})
    out = replay(tmp_path, [row])[0]
    assert out["lead_usd"] == pytest.approx(0.1193798) and out["lead_result_count"] == 2
    # a v2 row that was unknown stays unknown
    bad = dict(row, lead_summed_usage=dict.fromkeys(P.USAGE_COUNTERS))
    assert replay(tmp_path, [bad], "bad.jsonl")[0]["lead_usd"] is None


def v2_row(fin, **extra):
    row = P.LeadCost().observe(fin, True)
    row.update({"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "s",
                "cost_complete": True, "ccx_usd": 0, "usd": row["lead_usd"]}, **extra)
    return row


def test_runtime_unknown_from_cost_usd_stays_unknown_when_replayed_from_the_row(tmp_path):
    first, second = (json.loads(json.dumps(r)) for r in TWO_TURN)
    second["modelUsage"]["m"]["costUSD"] = 0.2   # not the cumulative total
    row = v2_row(P.lead_result(stream_of(first, second), 0))
    assert row["lead_usd"] is None and row["lead_cost_usd_ok"] is False
    out = replay(tmp_path, [row])[0]
    assert out["lead_usd"] is None and any("costUSD" in e for e in out["cost_errors"])


def test_runtime_cut_error_stays_unknown_when_replayed_from_the_row(tmp_path):
    row = v2_row(P.lead_result(stream_of(*TWO_TURN, assistant()), 0))
    assert row["lead_usd"] is None and row["lead_result_error"]
    assert replay(tmp_path, [row])[0]["lead_usd"] is None


@pytest.mark.parametrize("tail", [{"type": "user"}, {"type": "system", "subtype": "task_notification"},
                                  {"type": "rate_limit_event"}])
def test_any_main_conversation_event_after_the_last_result_is_a_cut(tail):
    row = P.LeadCost().observe(P.lead_result(stream_of(*TWO_TURN, tail), 0), True)
    assert row["lead_usd"] is None


def test_last_result_without_usage_still_counts_all_results():
    first, second = (json.loads(json.dumps(r)) for r in TWO_TURN)
    second.pop("usage")
    fin = P.lead_result(stream_of(first, second), 0)
    assert fin["lead_result_count"] == 2
    row = P.LeadCost().observe(fin, True)
    assert row["lead_result_count"] == 2 and row["lead_usd"] is None


def test_costusd_is_skipped_when_absent_and_all_models_must_report_it_when_any_does():
    first, second = (json.loads(json.dumps(r)) for r in TWO_TURN)
    assert "costUSD" not in second["modelUsage"]["m"]
    assert P.LeadCost().observe(P.lead_result(stream_of(first, second), 0), True)["lead_usd"] is not None
    # two models, the counters split between them, only one reports costUSD
    m = second["modelUsage"]["m"]
    half = {k: v // 2 for k, v in m.items()}
    other = {k: v - half[k] for k, v in m.items()}
    half["costUSD"] = 0.1193798
    second["modelUsage"] = {"a": half, "b": other}
    row = P.LeadCost().observe(P.lead_result(stream_of(first, second), 0), True)
    assert row["cost_cumulative_check"] is True and row["lead_cost_usd_ok"] is False and row["lead_usd"] is None


def artifacts_with(tmp_path, stream_text):
    stream = tmp_path / "artifacts" / "u1" / "streams" / "lead.jsonl"
    stream.parent.mkdir(parents=True)
    stream.write_text(stream_text, encoding="utf-8")
    return tmp_path / "artifacts"


@pytest.mark.parametrize("rc, known", [(0, True), (None, False), (1, False)])
def test_artifacts_replay_of_a_multi_result_stream_reads_rc_from_the_row(tmp_path, rc, known):
    artifacts = artifacts_with(tmp_path, stream_of(*TWO_TURN))
    row = {"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "s",
           "streams": {"dir": "u1"}, "cost_complete": True, "ccx_usd": 0, "usd": 1}
    if rc is not None:
        row["rc"] = rc
    out = P.recompute_rows([row], artifacts)[0]
    assert (out["lead_usd"] is not None) is known
    if known:
        assert out["lead_usd"] == pytest.approx(0.1193798) and out["lead_result_count"] == 2


def test_old_and_v2_rows_can_share_one_results_file(tmp_path):
    fin = receipt(1)
    old = {"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "session",
           "lead_cumulative_usd": COSTS[0], "lead_result_usage": fin["usage"],
           "lead_model_usage": {k: sum(m[v] for m in fin["modelUsage"].values()) for k, v in P.USAGE_COUNTERS.items()},
           "cost_basis": OLD_BASIS, "cost_complete": True, "ccx_usd": 0, "usd": COSTS[0], "lead_usd": COSTS[0]}
    new = v2_row(P.lead_result(stream_of(*TWO_TURN), 0))
    old_out, new_out = replay(tmp_path, [old, new])
    assert old_out["cost_basis"] == OLD_BASIS and "lead_summed_usage" not in old_out
    assert new_out["cost_basis"] == P.COST_BASIS and new_out["lead_result_count"] == 2
    assert old_out["lead_usd"] == pytest.approx(COSTS[0]) and new_out["lead_usd"] == pytest.approx(0.1193798)


@pytest.mark.parametrize("edit", ["counter", "bad_first", "session", "no_first_usage"])
def test_two_result_turns_stay_unknown_when_anything_is_off(edit):
    first, second = (json.loads(json.dumps(r)) for r in TWO_TURN)
    if edit == "counter":
        first["usage"]["output_tokens"] += 1
    elif edit == "bad_first":
        first["usage"]["input_tokens"] = "18"
    elif edit == "session":
        first["session_id"] = "other"
    else:
        first.pop("usage")
    fin = P.lead_result(stream_of(first, second), 0)
    assert P.LeadCost().observe(fin, fin.get("session_id") == "s")["lead_usd"] is None


def test_single_result_stream_is_unchanged():
    assert P.lead_result(stream_of(TWO_TURN[0])) == TWO_TURN[0]


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), True, "0.1"])
def test_invalid_cumulative_values_are_unknown(value):
    fin = receipt(1)
    fin["total_cost_usd"] = value
    assert P.LeadCost().observe(fin)["lead_usd"] is None


@pytest.mark.parametrize("turn", [1, 2])
def test_interrupt_retains_last_valid_cumulative_and_stops(fake_engine, monkeypatch, turn):
    a, tasks, _ = fake_engine
    cumulative_engine(monkeypatch)
    run = P.PF.run
    calls = []

    def interrupt(*args, **kwargs):
        calls.append(1)
        if len(calls) == turn:
            raise KeyboardInterrupt
        return run(*args, **kwargs)

    monkeypatch.setattr(P.PF, "run", interrupt)
    assert P.run_experiment(a, tasks, self_units(tasks)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == turn
    assert rows[-1]["usd"] is None and not rows[-1]["cost_complete"]
    assert rows[-1]["lead_previous_cumulative_usd"] == (0 if turn == 1 else .1229)


def test_readonly_recompute_cli_outside_repo(tmp_path):
    source = tmp_path / "results.jsonl"
    artifacts = tmp_path / "artifacts"
    for arm in P.ARMS:
        for turn in range(1, 4):
            unit = f"{arm}-{turn}"
            stream = artifacts / unit / "streams" / "lead.jsonl"
            stream.parent.mkdir(parents=True)
            stream.write_text(json.dumps(receipt(turn, arm)) + "\n", encoding="utf-8")
            P.append_jsonl(source, {"tag": "replay", "round": 1, "episode": 1, "turn": turn,
                                  "task": f"task-{turn}", "arm": arm, "session_id": arm,
                                  "streams": {"dir": unit}, "cost_complete": True, "ok": True,
                                  "env_clean": True, "wall_s": 1, "lead_usd": COSTS[turn - 1],
                                  "usd": COSTS[turn - 1], "ccx_usd": 0})
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    run = subprocess.run([sys.executable, str(Path(P.__file__).resolve()), "--recompute", str(source),
                          "--artifacts-root", str(artifacts), "--tag", "replay"], cwd=tmp_path,
                         capture_output=True, text=True, encoding="utf-8")
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert result["summary"]["all"]["ratios"]["cost"] == {
        "numerator": .2583, "denominator": .2583, "ratio": 1}
    assert result["summary"]["all"]["verdict"] == "Unknown"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert P.recompute_rows(result["rows"])[-1]["episode_usd"] == .2583


# #769: a crashed CLI prints one `result` with `usage`, `total_cost_usd` and `modelUsage` all cleared. Hand-built from
# the shape in the issue (subtype error_during_execution; counters 0; one model key whose values are 0), not from
# a real run.
def crash_zero_result(**changes):
    zero = dict.fromkeys(P.USAGE_COUNTERS, 0)
    result = {"type": "result", "subtype": "error_during_execution", "is_error": True, "session_id": "s",
              "total_cost_usd": 0, "usage": zero,
              "modelUsage": {"m": {v: 0 for v in P.USAGE_COUNTERS.values()}}}
    result.update(changes)
    return result


@pytest.mark.parametrize("changes", [
    {}, {"is_error": False}, {"subtype": "success"}, {"subtype": "error_max_turns", "is_error": False},
    {"modelUsage": {"m": {v: 0 for v in P.USAGE_COUNTERS.values()}, "n": {v: 0 for v in P.USAGE_COUNTERS.values()}}}])
def test_crash_cleared_result_is_unknown_not_zero_dollars(changes):
    result = crash_zero_result(**changes)
    # `is_error` alone, or a non-success subtype alone, is enough
    row = P.LeadCost().observe(result)
    assert row["lead_usd"] is None and row["cost_errors"] and CRASH_ERR in row["lead_result_error"]
    assert row["cost_cumulative_check"] is True   # the counters do agree (all zero): that is the bug's blind spot


CRASH_ERR = "all-zero usage"


def test_crash_cleared_result_is_unknown_through_the_stream_reader_too():
    for rc in (0, 1):
        fin = P.lead_result(stream_of(crash_zero_result()), rc)
        assert P.LeadCost().observe(fin)["lead_usd"] is None
        assert CRASH_ERR in fin["lead_result_error"]


def test_crash_cleared_result_among_several_results_is_unknown():
    fin = P.lead_result(stream_of(*TWO_TURN[:1], crash_zero_result()), 0)
    row = P.LeadCost().observe(fin, True)
    assert row["lead_usd"] is None and CRASH_ERR in row["lead_result_error"]


def test_crash_cleared_result_stays_unknown_when_replayed_from_the_row(tmp_path):
    row = v2_row(P.lead_result(stream_of(crash_zero_result()), 0))
    assert row["lead_usd"] is None and CRASH_ERR in row["lead_result_error"]
    out = replay(tmp_path, [row])[0]
    assert out["lead_usd"] is None and any(CRASH_ERR in e for e in out["cost_errors"])
    assert out["cost_complete"] is False


def test_crash_cleared_result_in_a_later_turn_poisons_the_session():
    state = P.LeadCost()
    assert state.observe(receipt(1))["lead_usd"] == pytest.approx(COSTS[0])
    row = state.observe(crash_zero_result(total_cost_usd=0))
    assert row["lead_usd"] is None and state.failed
    # the crash reason itself is recorded (the old code only noticed "cumulative cost decreased")
    assert CRASH_ERR in " ".join(row["cost_errors"])


def test_crash_cleared_first_turn_is_unknown_and_poisons_the_next_turn():
    """The case #769 is about: the session's very first receipt is crash-cleared (cumulative 0 = 0, no decrease)."""
    state = P.LeadCost()
    first = state.observe(crash_zero_result())
    assert first["lead_usd"] is None and CRASH_ERR in " ".join(first["cost_errors"]) and state.failed
    assert state.observe(receipt(1))["lead_usd"] is None


def test_row_only_replay_catches_a_pre_769_row_through_its_subtype(tmp_path):
    """A v2 row written before #769 has no lead_result_error; its stored subtype is still enough. The row keeps no
    is_error, so a success-subtype crash is the documented blind spot."""
    row = v2_row(P.lead_result(stream_of(crash_zero_result()), 0), subtype="error_during_execution")
    row.update(lead_result_error=None, lead_usd=0.0, cost_errors=[])
    out = replay(tmp_path, [row])[0]
    assert out["lead_usd"] is None and any(CRASH_ERR in e for e in out["cost_errors"])
    blind = dict(row, subtype="success")
    assert replay(tmp_path, [blind], "blind.jsonl")[0]["lead_usd"] == 0


def test_crash_blind_spots_stay_known_zero_dollars():
    """Not caught on purpose: no subtype/is_error at all, or is_error the string "true"."""
    bare = {k: v for k, v in crash_zero_result().items() if k not in ("subtype", "is_error")}
    assert P.LeadCost().observe(bare)["lead_usd"] == 0
    assert P.LeadCost().observe(crash_zero_result(subtype=None, is_error="true"))["lead_usd"] == 0


def test_error_results_that_did_spend_keep_the_normal_checks():
    """Narrow on purpose: any non-zero counter or non-zero cost is not the crash shape."""
    spent = receipt(1)
    spent.update(subtype="error_max_turns", is_error=True)
    row = P.LeadCost().observe(spent)
    assert row["lead_usd"] == pytest.approx(COSTS[0]) and row["lead_result_error"] is None
    assert P.crash_zero(crash_zero_result(total_cost_usd=0.01)) is False
    one = dict.fromkeys(P.USAGE_COUNTERS, 0)
    one["output_tokens"] = 1
    assert P.crash_zero(crash_zero_result(usage=one)) is False
    assert P.crash_zero(crash_zero_result(usage={"input_tokens": 0})) is False


def test_clean_success_with_zero_counters_is_still_known_zero_dollars():
    """What is not caught: `subtype` success and `is_error` false (or absent) with all zeros keeps the old verdict,
    because nothing in the receipt tells it apart from a turn that really cost nothing."""
    clean = crash_zero_result(subtype="success", is_error=False)
    assert P.crash_zero(clean) is False
    row = P.LeadCost().observe(clean)
    assert row["lead_usd"] == 0 and row["lead_result_error"] is None
    bare = {k: v for k, v in clean.items() if k not in ("subtype", "is_error")}
    assert P.LeadCost().observe(bare)["lead_usd"] == 0


# ---- #779: a session_id mismatch judged at run time stays unknown when the row is replayed ----------------------------

def mismatch_row(**extra):
    """A row as step() stores it after a result whose session_id is not the lead's: judged unknown at run time."""
    lc = P.LeadCost()
    row = lc.observe(P.lead_result(stream_of(*TWO_TURN), 0), False)
    assert row["lead_usd"] is None and row["cost_errors"] == ["session_id mismatch"]
    row.update({"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "SID", "rc": 0,
                "session_match": False, "cost_complete": False, "ccx_usd": 0, "usd": None}, **extra)
    return row


def test_session_mismatch_stays_unknown_when_replayed_from_the_row(tmp_path):
    out = replay(tmp_path, [mismatch_row()])[0]
    assert out["lead_usd"] is None and "session_id mismatch" in out["cost_errors"]
    assert out["cost_complete"] is False and out["usd"] is None and out["side_cost_status"] == "Unknown"


def test_session_mismatch_makes_the_rest_of_the_session_unknown_on_replay(tmp_path):
    second = {**mismatch_row(turn=2), "session_match": True}
    rows = replay(tmp_path, [mismatch_row(), second])
    assert [r["lead_usd"] for r in rows] == [None, None]


def test_session_mismatch_is_unknown_with_the_stream_and_from_the_row_alike(tmp_path):
    """Streams replay: the stream's own id (s) is not the row's (SID). Row alone: the stored session_match."""
    row = mismatch_row()
    row["streams"] = {"dir": "u1"}
    from_stream = P.recompute_rows([row], artifacts_with(tmp_path, stream_of(*TWO_TURN)))
    from_row = P.recompute_rows([row])
    keys = ("lead_usd", "cost_complete", "usd", "side_cost_status")
    assert [{k: r[k] for k in keys} for r in from_stream] == [{k: r[k] for k in keys} for r in from_row]
    assert from_row[0]["lead_usd"] is None


@pytest.mark.parametrize("stored", [True, "absent"])
def test_matching_or_unrecorded_session_match_replays_as_before(tmp_path, stored):
    """session_match True, or a row without the field (an older row): still known, as before the change."""
    row = v2_row(P.lead_result(stream_of(*TWO_TURN), 0))
    row.pop("session_match", None)
    if stored is True:
        row["session_match"] = True
    out = replay(tmp_path, [row])[0]
    assert out["lead_usd"] == pytest.approx(0.1193798) and out["cost_errors"] == []
