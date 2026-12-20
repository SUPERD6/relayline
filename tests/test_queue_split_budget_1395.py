"""#1395: each split shares only what is left after the run that requested it."""
import json
from decimal import Decimal
from unittest.mock import patch

import pytest

from ccx import queue as wq
from ccx.commands import workqueue
from ccx.config import Paths


def split(root, item, cost, count=2):
    result = {"status": "blocked", "summary": "SPLIT: too big",
              "next_step": json.dumps([{"brief": f"part {i}"} for i in range(count)])}
    rec = {"run_id": "run-" + item["id"], "to": "codex", "tier": "T1", "cwd": str(root),
           "ok": False, "attempts": [{"ae_usd": cost}], "result": result}
    with patch.object(workqueue, "resolve", return_value=({"to": "codex"}, {})), \
            patch.object(workqueue, "run", return_value=rec):
        row = workqueue._one(item, root, "claude", Paths(root / "hub"), {})
    assert "split_into" in row, row
    items = wq.load(root)["items"]
    return [items[k] for k in row["split_into"]]


def test_split_uses_written_cost(tmp_path):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=1)
    children = split(tmp_path, parent, 0.4)
    assert wq.load(tmp_path)["items"][parent["id"]]["cost_usd"] == 0.4
    assert sum(c["budget_usd"] for c in children) <= 0.6
    assert [c["budget_usd"] for c in children] == [0.3, 0.3]


def test_nested_split_charges_each_level(tmp_path):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=1, cost_usd=0.1)
    child, sibling = split(tmp_path, parent, 0.3)
    parts = split(tmp_path, child, 0.1)
    assert [p["budget_usd"] for p in parts] == [0.1, 0.1]
    items = wq.load(tmp_path)["items"]
    spent = sum(Decimal(str(items[x["id"]]["cost_usd"])) for x in (parent, child))
    remaining = sum(Decimal(str(x["budget_usd"])) for x in [sibling, *parts])
    assert spent + remaining <= Decimal(str(parent["budget_usd"]))


@pytest.mark.parametrize("budget", [1e23, 1e308])
def test_large_finite_budget_can_still_be_split(tmp_path, budget):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=budget)
    pieces = [{"title": k, "brief": k, "deps": []} for k in ("one", "two")]
    keys = wq.add_split(tmp_path, parent, pieces)
    items = wq.load(tmp_path)["items"]
    assert [items[k]["budget_usd"] for k in keys] == [budget / 2, budget / 2]


def test_stored_shares_cannot_round_back_over_the_limit(tmp_path):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=1e16)
    pieces = [{"title": k, "brief": k, "deps": []} for k in ("one", "two", "three")]
    keys = wq.add_split(tmp_path, parent, pieces)
    items = wq.load(tmp_path)["items"]
    shares = [Decimal(str(items[k]["budget_usd"])) for k in keys]
    assert len(shares) == 3 and len(set(shares)) == 1
    assert Decimal("9999999999999998") <= sum(shares) <= Decimal("1e16")


def test_zero_cost_preserves_equal_shares(tmp_path):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=1)
    assert [c["budget_usd"] for c in split(tmp_path, parent, 0)] == [0.5, 0.5]


def test_split_does_not_round_up_past_balance(tmp_path):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=1)
    parts = split(tmp_path, parent, 0.2, count=3)
    assert sum(p["budget_usd"] for p in parts) <= 0.8


@pytest.mark.parametrize("cost", [1, 1.5])
def test_nothing_left_means_parts_do_not_start(tmp_path, cost):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=1)
    parts = split(tmp_path, parent, cost)
    assert [p["budget_usd"] for p in parts] == [0, 0]      # 0 is a spent budget, never "no limit"
    with patch.object(workqueue, "resolve", return_value=({"to": "codex"}, {})), \
            patch.object(workqueue, "run", side_effect=AssertionError("started")):
        workqueue._one(parts[0], tmp_path, "claude", Paths(tmp_path / "hub"), {})
    assert wq.load(tmp_path)["items"][parts[0]["id"]]["status"] == "blocked"


@pytest.mark.parametrize("budget", [None, float("inf")])
def test_no_limit_stays_no_limit(tmp_path, budget):
    parent = wq.add(tmp_path, "job", "inspect job", budget_usd=budget)
    assert [p.get("budget_usd") for p in split(tmp_path, parent, 0.4)] == [budget, budget]
