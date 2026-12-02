"""#770: `subtype`, `lead_cap_hit` and `env_failure` look at every `result` of one invocation, not only the last.
Hand-built event streams and a fake lead only; no provider calls."""
import copy
import json
from pathlib import Path
import sys

import pytest

from test_p4_costs import TWO_TURN, receipt, replay, stream_of, v2_row
from test_p4_long_session import fake_engine  # noqa: F401
from test_p4_round2 import _ledger, _r2_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
import p4_long_session as P


def turns(first_subtype, is_error=False, text=""):
    """TWO_TURN with the first result's verdict replaced; the second stays a clean success."""
    first, second = copy.deepcopy(TWO_TURN)
    first.update(subtype=first_subtype, is_error=is_error, result=text)
    second.update(is_error=False, result="DONE")
    return first, second


# ---- end to end through step(): the real reproduction (the old code reads only the last result) --------------------

def run_first_row(fake_engine, monkeypatch, tmp_path, subtype, is_error=False, text=""):
    a, ts, _ = _r2_engine(fake_engine, monkeypatch, tmp_path, _ledger())
    fake = ROOT / "tests" / "fakes" / "p4_lead_multi.py"
    monkeypatch.setattr(P.r5.r3, "lead_argv", lambda *x, **k: [sys.executable, str(fake)])
    monkeypatch.setenv("P4_FAKE_FIRST_SUBTYPE", subtype)
    monkeypatch.setenv("P4_FAKE_FIRST_IS_ERROR", "1" if is_error else "0")
    monkeypatch.setenv("P4_FAKE_FIRST_TEXT", text)
    P.run_experiment(a, ts, P.schedule(ts, 1, ("self",), 1))     # may stop on an env failure: the first row is what counts
    return P.read_jsonl(a.out)[0]


def test_row_subtype_shows_a_first_turn_error_behind_a_last_turn_success(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "error_max_turns")
    assert row["lead_result_count"] == 2
    assert row["subtype"] == "error_max_turns"
    assert row["result_subtypes"] == ["error_max_turns", "success"]
    assert row["lead_usd"] is not None       # the cost rule is untouched: both turns still sum and agree


def test_lead_cap_hit_sees_a_budget_stop_in_the_first_turn(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "error_max_budget_usd")
    assert row["lead_cap_hit"] is True and row["cap_hit"] is True
    assert row["subtype"] == "error_max_budget_usd"


def test_env_failure_sees_a_quota_stop_in_the_first_turn(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "success", True, "You've hit your usage limit")
    assert row["env_stop"] == "quota" and row["environment_error"] is True


def test_clean_two_turn_unit_is_unchanged(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "success")
    assert row["subtype"] == "success" and row["result_subtypes"] == ["success", "success"]
    assert row["lead_cap_hit"] is False and not row.get("env_stop")


# ---- function level: env_failure already exists in the old code, so these fail there for the real reason ------------

@pytest.mark.parametrize("text, kind", [("Failed to authenticate. API Error: 401", "auth"),
                                        ("You've hit your usage limit", "quota")])
def test_env_failure_reads_every_result_of_a_stream(text, kind):
    fin = P.lead_result(stream_of(*turns("success", True, text)), 0)
    assert P.env_failure(fin, "", 0, []) == kind


def test_env_failure_still_ignores_a_normal_first_turn_that_mentions_401():
    first, second = turns("success", False, "the log says 401 and quota")
    assert P.env_failure(P.lead_result(stream_of(first, second), 0), "", 0, []) is None


def test_env_failure_single_result_is_unchanged():
    ok = {"subtype": "success", "is_error": False, "result": "401"}
    assert P.env_failure(ok, "", 0, []) is None
    assert P.env_failure({"is_error": True, "result": "You've hit your usage limit"}, "", 1, []) == "quota"


def test_budget_stop_is_not_an_environment_failure_in_any_turn():
    fin = P.lead_result(stream_of(*turns("error_max_budget_usd", False, "401 usage limit")), 0)
    assert P.env_failure(fin, "", 0, []) is None


# ---- the helpers (new functions: a failing run on the old code only means they do not exist there) -----------------

@pytest.mark.parametrize("subtypes, worst, cap", [
    (["success"], "success", False),
    (["error_max_turns"], "error_max_turns", False),
    (["error_max_budget_usd"], "error_max_budget_usd", True),
    (["error_max_budget_usd", "success"], "error_max_budget_usd", True),
    (["success", "error_max_budget_usd"], "error_max_budget_usd", True),
    (["error_during_execution", "error_max_budget_usd"], "error_during_execution", True),
    (["success", "success"], "success", False),
    ([None, "success"], "success", False)])
def test_worst_subtype_and_cap_hit_over_turns(subtypes, worst, cap):
    fin = {"subtype": subtypes[-1], "lead_result_subtypes": subtypes}
    assert P.worst_subtype(fin) == worst and P.budget_cap_hit(fin) is cap


def test_a_result_without_a_list_is_judged_on_its_own_subtype():
    assert P.worst_subtype({"subtype": "error_max_turns"}) == "error_max_turns"
    assert P.budget_cap_hit({"subtype": "error_max_budget_usd"}) is True
    assert P.worst_subtype({}) is None and P.budget_cap_hit({}) is False


def test_lead_result_keeps_the_last_subtype_for_the_cost_rule():
    """Rule v2 and #769 read `subtype` of the merged result as the last turn's; only the new list carries the rest."""
    fin = P.lead_result(stream_of(*turns("error_max_turns")), 0)
    assert fin["subtype"] == "success" and fin["lead_result_subtypes"] == ["error_max_turns", "success"]
    assert P.LeadCost().observe(fin, True)["lead_usd"] == pytest.approx(0.1193798)


def test_single_result_stream_gets_no_new_keys():
    fin = P.lead_result(stream_of(TWO_TURN[0]))
    assert "lead_result_subtypes" not in fin and "lead_turns" not in fin


# ---- replay from the row alone must agree with replay from the stream --------------------------------------------

def stream_row(subtypes):
    first, second = turns(subtypes[0])
    second["subtype"] = subtypes[1]
    fin = P.lead_result(stream_of(first, second), 0)
    row = v2_row(fin)
    row.update(subtype=P.worst_subtype(fin), result_subtypes=P.result_subtypes(fin), rc=0)
    return fin, row


@pytest.mark.parametrize("subtypes", [["error_max_budget_usd", "success"], ["success", "error_max_budget_usd"],
                                      ["error_max_turns", "success"], ["success", "success"]])
def test_row_replay_reaches_the_same_verdicts_as_the_stream(subtypes):
    fin, row = stream_row(subtypes)
    again = P.fin_from_row(row)
    assert P.budget_cap_hit(again) == P.budget_cap_hit(fin)
    assert P.worst_subtype(again) == P.worst_subtype(fin)
    assert again["subtype"] == subtypes[-1]       # the crash check keeps judging the last turn, as the stream does


def test_row_replay_cost_verdict_equals_the_stream_replay(tmp_path):
    fin, row = stream_row(["error_max_turns", "success"])
    out = replay(tmp_path, [row])[0]
    assert out["lead_usd"] == pytest.approx(0.1193798) and out["cost_errors"] == []
    assert out["subtype"] == "error_max_turns"       # recompute leaves the stored verdict fields alone


def test_row_written_before_the_fix_cannot_show_a_first_turn_error(tmp_path):
    """Documented limit: a multi-result row from before #770 stores only the last turn's subtype and no list, so a
    row-only replay (no stream) sees `success` and no cap hit even when turn 1 hit the budget. The stream shows it."""
    old = {k: v for k, v in v2_row(P.lead_result(stream_of(*turns("error_max_budget_usd")), 0)).items()
           if k != "result_subtypes"}
    old["subtype"] = "success"
    assert P.budget_cap_hit(P.fin_from_row(old)) is False
    assert P.budget_cap_hit(P.lead_result(stream_of(*turns("error_max_budget_usd")), 0)) is True


def test_recompute_with_streams_does_not_rewrite_stored_verdicts(tmp_path):
    from test_p4_costs import artifacts_with
    artifacts = artifacts_with(tmp_path, stream_of(*turns("error_max_budget_usd")))
    row = {"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "s", "rc": 0,
           "streams": {"dir": "u1"}, "cost_complete": True, "ccx_usd": 0, "usd": 1,
           "subtype": "success", "lead_cap_hit": False}
    out = P.recompute_rows([row], artifacts)[0]
    assert out["subtype"] == "success" and out["lead_cap_hit"] is False
    assert out["lead_usd"] == pytest.approx(0.1193798)
