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

def run_first_row(fake_engine, monkeypatch, tmp_path, subtype, is_error=False, text="", rc=0, cut=False):
    a, ts, _ = _r2_engine(fake_engine, monkeypatch, tmp_path, _ledger())
    fake = ROOT / "tests" / "fakes" / "p4_lead_multi.py"
    monkeypatch.setattr(P.r5.r3, "lead_argv", lambda *x, **k: [sys.executable, str(fake)])
    monkeypatch.setenv("P4_FAKE_FIRST_SUBTYPE", subtype)
    monkeypatch.setenv("P4_FAKE_FIRST_IS_ERROR", "1" if is_error else "0")
    monkeypatch.setenv("P4_FAKE_FIRST_TEXT", text)
    monkeypatch.setenv("P4_FAKE_RC", str(rc))
    monkeypatch.setenv("P4_FAKE_CUT", "1" if cut else "0")
    P.run_experiment(a, ts, P.schedule(ts, 1, ("self",), 1))     # may stop on an env failure: the first row is what counts
    return P.read_jsonl(a.out)[0]


def test_row_subtype_shows_a_first_turn_error_behind_a_last_turn_success(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "error_max_turns")
    assert row["lead_result_count"] == 2
    assert row["subtype"] == "error_max_turns"
    assert row["lead_usd"] is not None       # the cost rule is untouched: both turns still sum and agree


def test_lead_cap_hit_sees_a_budget_stop_in_the_first_turn(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "error_max_budget_usd")
    assert row["lead_cap_hit"] is True and row["cap_hit"] is True
    assert row["subtype"] == "error_max_budget_usd"


def test_env_failure_sees_a_quota_stop_in_the_first_turn(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "success", True, "You've hit your usage limit")
    assert row["env_stop"] == "quota" and row["environment_error"] is True


def test_first_turn_quota_with_a_trusted_sum_is_charged_what_the_lead_spent(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "success", True, "You've hit your usage limit")
    assert row["lead_usd"] == pytest.approx(0.15)
    assert row["cost_complete"] is True and row["usd"] == pytest.approx(0.15)


@pytest.mark.parametrize("rc, cut", [(1, False), (0, True)])
def test_env_stop_never_turns_an_unknown_lead_spend_into_a_known_zero(fake_engine, monkeypatch, tmp_path, rc, cut):
    """The sum of several results is untrusted (rc != 0, or the stream goes on after the last result): the lead's
    spend is unknown, and a first-turn quota stop must not record usd 0 / cost_complete True for it."""
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "success", True, "You've hit your usage limit", rc, cut)
    assert row["env_stop"] == "quota" and row["environment_error"] is True
    assert row["lead_usd"] is None
    assert row["cost_complete"] is False and row["usd"] is None and row["episode_usd"] is None
    replayed = P.recompute_rows([row])[0]       # the stored row and its replay agree
    assert (replayed["cost_complete"], replayed["usd"], replayed["lead_usd"]) == (False, None, None)


def test_clean_two_turn_unit_is_unchanged(fake_engine, monkeypatch, tmp_path):
    row = run_first_row(fake_engine, monkeypatch, tmp_path, "success")
    assert row["subtype"] == "success"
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
    fin = {"subtype": subtypes[-1], "lead_turns": [{"subtype": x} for x in subtypes]}
    assert P.worst_subtype(fin) == worst and P.budget_cap_hit(fin) is cap


def test_a_result_without_turns_is_judged_on_its_own_subtype():
    assert P.worst_subtype({"subtype": "error_max_turns"}) == "error_max_turns"
    assert P.budget_cap_hit({"subtype": "error_max_budget_usd"}) is True
    assert P.worst_subtype({}) is None and P.budget_cap_hit({}) is False


def test_worst_subtype_reads_the_subtype_only_not_is_error():
    fin = {"subtype": "success", "lead_turns": [{"subtype": "success", "is_error": True}, {"subtype": "success"}]}
    assert P.worst_subtype(fin) == "success"


def test_lead_result_keeps_the_last_subtype_for_the_cost_rule():
    """Rule v2 and #769 read `subtype` of the merged result as the last turn's; `lead_turns` carries every turn."""
    fin = P.lead_result(stream_of(*turns("error_max_turns")), 0)
    assert fin["subtype"] == "success" and [t["subtype"] for t in fin["lead_turns"]] == ["error_max_turns", "success"]
    assert P.LeadCost().observe(fin, True)["lead_usd"] == pytest.approx(0.1193798)


def test_single_result_stream_gets_no_new_keys():
    assert "lead_turns" not in P.lead_result(stream_of(TWO_TURN[0]))


# ---- replay from the row alone: the row stores only the worst `subtype`; the cost verdict must agree with the stream

def stream_and_row(subtypes):
    first, second = turns(subtypes[0])
    second["subtype"] = subtypes[1]
    fin = P.lead_result(stream_of(first, second), 0)
    row = v2_row(fin)
    row.update(subtype=P.worst_subtype(fin), rc=0)
    return fin, row


@pytest.mark.parametrize("subtypes", [["error_max_budget_usd", "success"], ["success", "error_max_budget_usd"],
                                      ["error_max_turns", "success"], ["success", "success"],
                                      ["error_during_execution", "error_max_turns"]])
def test_row_replay_and_stream_replay_agree_on_cost(tmp_path, subtypes):
    from test_p4_costs import artifacts_with
    fin, row = stream_and_row(subtypes)
    from_row = replay(tmp_path, [row])[0]
    artifacts = artifacts_with(tmp_path / "a", stream_of(*turns(subtypes[0])[:1], dict(turns(subtypes[0])[1], subtype=subtypes[1])))
    from_stream = P.recompute_rows([{**row, "streams": {"dir": "u1"}}], artifacts)[0]
    for key in ("lead_usd", "cost_errors", "cost_complete", "usd"):
        assert from_row[key] == from_stream[key], key
    assert from_row["subtype"] == P.worst_subtype(fin)       # recompute leaves the stored verdict alone


def test_recompute_with_streams_does_not_rewrite_stored_verdicts(tmp_path):
    from test_p4_costs import artifacts_with
    artifacts = artifacts_with(tmp_path, stream_of(*turns("error_max_budget_usd")))
    row = {"tag": "t", "round": 1, "episode": 1, "turn": 1, "arm": "self", "session_id": "s", "rc": 0,
           "streams": {"dir": "u1"}, "cost_complete": True, "ccx_usd": 0, "usd": 1,
           "subtype": "success", "lead_cap_hit": False}
    out = P.recompute_rows([row], artifacts)[0]
    assert out["subtype"] == "success" and out["lead_cap_hit"] is False
    assert out["lead_usd"] == pytest.approx(0.1193798)
