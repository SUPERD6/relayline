"""--max-arm-usd, the per-arm cumulative spend stop rule (#630). Fake CLIs only: no paid request, no real Claude/Codex."""
import json
from pathlib import Path
import sys

import pytest

from test_p4_baseline import FLAGS, baseline_dry, baseline_engine
from test_p4_long_session import fake_engine  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
sys.path.insert(0, str(ROOT))
import baseline_arms as BL
import p4_long_session as P


def events(a):
    return [json.loads(x) for x in a.out.with_suffix(".events.jsonl").read_text(encoding="utf-8").splitlines()]


def rows_next_arm(event):
    return event["not_started"]["arm"]


def arm_sum(rows, arm):
    return sum(r["usd"] for r in rows if r["arm"] == arm)


# ------------------------------------------------------------------ the pure rule

def test_no_limit_never_hits():
    assert P.arm_limit_hit(None, {"self": 1e9}, "self", 1e9) is None


def test_every_arm_is_checked_with_the_same_reservation_and_equal_is_allowed():
    assert P.arm_limit_hit(3.0, {"self": 0.5, "ccxroute": 0.5}, "self", 2.5) is None         # 3.0 <= 3.0
    assert P.arm_limit_hit(3.0, {"self": 0.5 + 1e-12}, "self", 2.5) is None                  # same slack as Budget.reserve
    assert P.arm_limit_hit(3.0, {"self": 0.6, "ccxroute": 0.1}, "ccxroute", 2.5) == "self"   # the other arm's line
    assert P.arm_limit_hit(3.0, {}, "self", 3.5) == "self"                                  # R alone is too big


def test_the_units_own_arm_is_reported_first_and_an_arm_already_over_is_covered():
    assert P.arm_limit_hit(3.0, {"self": 3.2, "ccxroute": 3.4}, "ccxroute", 1.0) == "ccxroute"
    assert P.arm_limit_hit(3.0, {"self": 3.2, "ccxroute": 0.0}, "ccxroute", 1.0) == "self"
    assert P.arm_limit_hit(3.0, {"self": 0.2, "ccxroute": 2.9}, "self", 0.0) is None


def test_the_reservation_is_the_largest_one_among_the_runs_arms():
    a = P.parser().parse_args(["--lead-budget", "1.5", "--child-budget", "1"])
    assert P.arm_reservation(a, ["self", "ccxroute"]) == 2.5 and P.arm_reservation(a, ["self"]) == 1.5


def test_previous_rows_count_known_cost_unknown_rows_at_their_reservation_and_fills():
    rows = [{"arm": "self", "usd": 0.4},
            {"arm": "self", "usd": None, "known_usd": 0.2, "reservation_usd": 1.5},      # cost unknown: reservation
            {"arm": "ccxroute", "usd": None, "known_usd": 0.7},                          # no reservation: known part
            {"arm": "ccxroute", "usd": 0.1, "fill_reserved_usd": 0.5, "fill_usd": 0.3},
            {"usd": 9.0}]                                                                # no arm: not an arm's spend
    out = P.previous_arm_usd(rows)
    assert out == pytest.approx({"self": 0.4 + 1.5, "ccxroute": 0.7 + 0.1 + 0.3})
    assert P.previous_arm_usd([]) == {}


# ------------------------------------------------------------------ the command line

def test_the_option_is_off_by_default_and_the_dry_run_plan_does_not_change(tmp_path):
    assert P.parser().parse_args([]).max_arm_usd is None
    r = baseline_dry(tmp_path)
    assert r.returncode == 0, r.stderr
    assert "max_arm_usd" not in json.loads(r.stdout)


def test_the_dry_run_plan_shows_the_limit_and_the_stop_reason_when_set(tmp_path):
    r = baseline_dry(tmp_path, "--max-arm-usd", "15")
    assert r.returncode == 0, r.stderr
    block = json.loads(r.stdout)["max_arm_usd"]
    assert block["limit"] == 15 and block["stop_reason"] == "arm_usd_limit" and block["reservation_r_usd"] == 2.5


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf"])
def test_a_limit_that_is_not_positive_and_finite_is_refused(tmp_path, value):
    r = baseline_dry(tmp_path, "--max-arm-usd", value)
    assert r.returncode != 0 and "--max-arm-usd must be positive and finite" in r.stderr and "no model called" in r.stderr


def test_a_limit_below_one_reservation_is_refused_because_the_first_unit_could_not_start(tmp_path):
    r = baseline_dry(tmp_path, "--max-arm-usd", "2.4")           # ccxroute reserves 1.5 + 1.0 = 2.5
    assert r.returncode != 0 and "below the largest task reservation (2.5)" in r.stderr and "no model called" in r.stderr
    assert baseline_dry(tmp_path, "--max-arm-usd", "2.5").returncode == 0


def test_the_baseline_command_line_keeps_working_without_the_option(tmp_path):
    assert "--max-arm-usd" not in FLAGS
    assert baseline_dry(tmp_path).returncode == 0


# ------------------------------------------------------------------ a run with the fake lead (each unit costs $0.1)

def test_the_arm_that_reaches_the_limit_first_stops_the_whole_group_and_is_named(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=6)
    a.max_arm_usd = 2.7                                           # R = 2.5 for both arms: 0.2 + 2.5 fits, 0.3 + 2.5 does not
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    rows = P.read_jsonl(a.out)
    assert len(rows) == 5                                         # self reaches 0.3 on the fifth row
    event = events(a)[-1]
    named = event["stopped_by_arm"]
    assert event["event"] == "stop" and event["reason"] == "arm_usd_limit" and named in ("self", "ccxroute")
    spent = event["max_arm_usd"]["spent_by_arm"]
    assert event["max_arm_usd"]["limit"] == 2.7 and event["max_arm_usd"]["stopped_by_arm"] == named
    assert spent["self"] == pytest.approx(arm_sum(rows, "self")) and spent["ccxroute"] == pytest.approx(arm_sum(rows, "ccxroute"))
    # both arms are on the same line: the named arm no longer fits R, and nothing ran after the stop
    assert spent[named] + 2.5 > 2.7
    assert event["not_started"]["arm"] == rows_next_arm(event) and "also_over_arm_limit" not in event["not_started"]
    last = rows[-1]                                               # the last row carries it too
    assert last["stopped_by_arm"] == named and last["arm_spent_usd"] == pytest.approx(spent)
    assert all("stopped_by_arm" not in r for r in rows[:-1])
    assert len(log.read_text(encoding="utf-8").splitlines()) == len(rows)


def test_the_arms_stop_at_the_same_cumulative_cost_whichever_reservation_is_smaller(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    # self's own reservation is 1.5 and 0.5 + 1.5 would fit 2.8, but R is ccxroute's 2.5, and 0.5 + 2.5 does not
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=4)
    P.append_jsonl(a.out, {"arm": "self", "usd": 0.5, "tag": "earlier", "task": "earlier-1"})
    a.max_arm_usd = 2.8
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    assert [r for r in P.read_jsonl(a.out) if r.get("tag") != "earlier"] == []
    event = events(a)[-1]
    assert event["reason"] == "arm_usd_limit" and event["stopped_by_arm"] == "self"
    assert event["max_arm_usd"]["spent_by_arm"]["self"] == pytest.approx(0.5)


def test_the_largest_reservation_is_used_for_both_arms_when_self_reserves_more(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=6)
    a.self_lead_budget = 3.0                                      # R = 3.0 now, from self
    a.max_arm_usd = 3.1
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    event = events(a)[-1]
    named = event["stopped_by_arm"]
    assert event["reason"] == "arm_usd_limit" and event["max_arm_usd"]["spent_by_arm"][named] + 3.0 > 3.1


def test_an_arm_that_never_reaches_the_limit_changes_nothing_but_adds_the_accounting(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=2)
    a.max_arm_usd = 15
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 0
    rows = P.read_jsonl(a.out)
    assert len(rows) == 4 and all("stopped_by_arm" not in r and "arm_spent_usd" not in r for r in rows)
    event = events(a)[-1]
    assert event["event"] == "complete" and event["reason"] is None and "stopped_by_arm" not in event
    assert event["max_arm_usd"] == {"limit": 15, "spent_by_arm": {"ccxroute": pytest.approx(arm_sum(rows, "ccxroute")),
                                                                 "self": pytest.approx(arm_sum(rows, "self"))},
                                    "stopped_by_arm": None, "previous_by_arm": {}, "over_limit": []}


@pytest.mark.parametrize("unset", ["absent", "none"])
def test_without_the_option_rows_and_event_are_what_they_were(fake_engine, monkeypatch, tmp_path, unset):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=2)
    if unset == "none":
        a.max_arm_usd = None
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 0
    rows = P.read_jsonl(a.out)
    assert len(rows) == 4 and all("stopped_by_arm" not in r and "arm_spent_usd" not in r for r in rows)
    event = events(a)[-1]
    assert "max_arm_usd" not in event and "stopped_by_arm" not in event


# ------------------------------------------------------------------ stacking with the other stop rules

def test_when_the_total_budget_and_an_arm_limit_hit_at_the_same_unit_the_budget_is_the_reason(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=2)
    a.budget = 1.0                                                # the first unit (reserves at least 1.5) does not fit
    a.max_arm_usd = 1.0                                           # nor does R (2.5) fit the arm limit
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    event = events(a)[-1]
    assert event["reason"] == "budget" and "stopped_by_arm" not in event
    assert event["not_started"]["also_over_arm_limit"] == event["not_started"]["arm"]
    assert event["max_arm_usd"]["stopped_by_arm"] is None


def test_the_total_budget_alone_still_gives_budget_with_an_arm_limit_that_is_not_reached(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=2)
    a.budget = 1.0
    a.max_arm_usd = 15
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    event = events(a)[-1]
    assert event["reason"] == "budget" and "also_over_arm_limit" not in event["not_started"]


def test_an_invalid_row_limit_that_trips_before_the_arm_limit_keeps_its_reason(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, route_skills=[], n=6)
    a.max_arm_usd = 2.8                                           # the fourth ccxroute unit still fits (0.3 + 2.5), the fifth would not
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    event = events(a)[-1]
    assert event["reason"] == "baseline_invalid_over_limit" and event["baseline_invalid_rows"] == 4
    assert event["max_arm_usd"]["stopped_by_arm"] is None and "stopped_by_arm" not in event
    assert all("stopped_by_arm" not in r for r in P.read_jsonl(a.out))


def test_an_arm_limit_that_trips_before_the_invalid_row_limit_is_the_reason(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, route_skills=[], n=6)
    a.max_arm_usd = 2.7
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    event = events(a)[-1]
    assert event["reason"] == "arm_usd_limit" and event["baseline_invalid_rows"] == 2   # still under the limit of 3


# ------------------------------------------------------------------ a run that starts with rows already in the file

def test_rows_already_in_the_results_file_count_toward_their_arm(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=4)
    P.append_jsonl(a.out, {"arm": "ccxroute", "usd": 2.5, "tag": "earlier", "task": "earlier-1"})
    a.max_arm_usd = 2.7
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    rows = [r for r in P.read_jsonl(a.out) if r.get("tag") != "earlier"]
    assert rows == []                                             # ccxroute: 2.5 + R (2.5) > 2.7, so no unit of either arm runs
    event = events(a)[-1]
    assert event["reason"] == "arm_usd_limit" and event["stopped_by_arm"] == "ccxroute"
    assert event["max_arm_usd"]["spent_by_arm"]["ccxroute"] == pytest.approx(2.5)
    assert event["max_arm_usd"]["previous_by_arm"]["ccxroute"] == pytest.approx(2.5)


def test_an_arm_already_over_the_limit_in_the_file_stops_before_any_unit_of_the_other_arm(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=4)
    P.append_jsonl(a.out, {"arm": "ccxroute", "usd": 3.0, "tag": "earlier", "task": "earlier-1"})
    a.max_arm_usd = 2.7
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    assert [r for r in P.read_jsonl(a.out) if r.get("tag") != "earlier"] == []     # self's first unit did not run
    event = events(a)[-1]
    assert event["reason"] == "arm_usd_limit" and event["stopped_by_arm"] == "ccxroute"


def test_rows_of_an_arm_that_is_not_in_this_run_do_not_count(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=2)
    P.append_jsonl(a.out, {"arm": "ccxlong", "usd": 50.0, "tag": "earlier", "task": "earlier-1"})
    a.max_arm_usd = 15
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 0
    block = events(a)[-1]["max_arm_usd"]
    assert "ccxlong" not in block["spent_by_arm"] and block["previous_by_arm"] == {} and block["over_limit"] == []


def test_previous_spend_is_reported_apart_from_this_runs(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, n=1)
    P.append_jsonl(a.out, {"arm": "ccxroute", "usd": 2.65, "tag": "earlier", "task": "earlier-1"})
    a.max_arm_usd = 2.7
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    block = events(a)[-1]["max_arm_usd"]
    assert block["previous_by_arm"] == {"ccxroute": pytest.approx(2.65)}
