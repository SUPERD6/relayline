"""A spending cap that somebody lowers after a line with `--max-usd` was looked at, and before the piece starts, stays: that line was
let through as one that raises nothing. Fake CLIs only."""
import json
import subprocess
import time
from types import SimpleNamespace

import pytest

from ccx import cli, ledger, listwake, onlyperson, oslock, queue, queuerules, settings
from ccx.agents import all_adapters
from ccx.commands import common, list_on, workqueue
from ccx.config import display_snapshot, load_config, paths
from test_ccx import FAKES


@pytest.fixture
def root(tmp_path, monkeypatch):
    for var in ["CCX_LEAD", *(k for ad in all_adapters() for k in ad.lead_env)]:         # the person types
        monkeypatch.delenv(var, raising=False)
    for name in ("codex", "claude"):
        monkeypatch.setenv(f"CCX_{name.upper()}_BIN", str(FAKES / f"fake_{name}.py"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls"))
    root = tmp_path / "demo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    monkeypatch.chdir(root)
    return root


def add(root, cap=10, line=()):
    assert cli.main(["q", "add", "one", "--brief", "one", "--to", "codex", "--mode", "read"]) == 0
    queue.update(root, "q1", max_usd=cap, **({"status": "failed", "failures": 1} if "--retry" in line else {}))


def meanwhile(monkeypatch, name, then):
    """Another window does `then` just after this one has looked."""
    looked = getattr(onlyperson, name)

    def look(a):
        said = looked(a)
        then()
        return said
    monkeypatch.setattr(onlyperson, name, look)


def calls(root):
    f = root.parent / "calls"
    return f.read_text(encoding="utf-8").count("\n") if f.exists() else 0


LINES = [["q", "run", "--once"], ["q", "run"], ["q", "resume"], ["q", "run", "--retry", "q1", "--force", "--reason", "again"]]


@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("typed", ["8", "0"])
def test_the_lower_cap_stays_and_nothing_starts(root, monkeypatch, capsys, line, typed):
    add(root, 10 if typed == "8" else 0, line)
    meanwhile(monkeypatch, "_lifts", lambda: queue.update(root, "q1", max_usd=5))
    cli.main([*line, "--max-usd", typed])
    it = queue.load(root)["items"]["q1"]
    assert (it["max_usd"], it["status"], calls(root)) == (5, "failed" if "--retry" in line else "todo", 0)
    assert "its spending cap is lower now" in capsys.readouterr().out


@pytest.mark.parametrize("line", LINES)
def test_what_the_person_agreed_to_is_done(root, monkeypatch, line):
    """More than it had: that was said (and asked, where the window is on), so a cap lowered meanwhile does not hold it back."""
    add(root, 5, line)
    meanwhile(monkeypatch, "_lifts", lambda: queue.update(root, "q1", max_usd=3))
    cli.main([*line, "--max-usd", "8"])
    assert queue.load(root)["items"]["q1"]["max_usd"] == 8 and calls(root)


@pytest.mark.parametrize("line", LINES)
def test_a_cap_that_is_as_it_was_is_no_reason(root, line):
    add(root, line=line)
    cli.main([*line, "--max-usd", "8"])
    assert queue.load(root)["items"]["q1"]["max_usd"] == 8 and calls(root)


@pytest.mark.parametrize("typed, was, now, kept", [("8", 10, 5, 5), ("0", 0, 5, 5), ("8", 5, 3, 8), ("8", 10, 10, 8)])
@pytest.mark.parametrize("line", [["q", "run"], ["q", "run", "--once"]])
def test_the_half_in_the_background_goes_by_what_was_looked_at_here(root, monkeypatch, line, typed, was, now, kept):
    add(root, was)
    begun = []
    monkeypatch.setattr(common, "detach", lambda args, log, env, **k: begun.append((args, env)))
    line = [*line, "--max-usd", typed]
    monkeypatch.setattr("sys.argv", ["ccx", *line, "--bg"])
    assert cli.main([*line, "--bg"]) == 0
    queue.update(root, "q1", max_usd=now)                       # before that half has looked
    for k, v in begun[0][1].items():
        monkeypatch.setenv(k, v)
    cli.main(line)
    assert (queue.load(root)["items"]["q1"]["max_usd"], bool(calls(root))) == (kept, kept == 8)


@pytest.mark.parametrize("was, now, kept", [(10, 5, 5), (10, 10, 8)])
def test_a_list_that_goes_on_by_itself_holds_to_it_too(root, monkeypatch, capsys, was, now, kept):
    add(root)
    queue.update(root, "q1", max_usd=None)                      # then it is the usual one
    assert cli.main(["config", "set", "run.max_usd", str(was)]) == cli.main(["q", "nod"]) == 0
    with monkeypatch.context() as m:
        meanwhile(m, "_lifts", lambda: cli.main(["config", "set", "run.max_usd", str(now)]))
        if kept == 8:
            m.setattr("ccx.commands.workqueue._one", lambda it, *a, **k: {"id": it["id"], "status": "todo", "skipped": "later"})
        cli.main(["q", "run", "--max-usd", "8"])
    assert not calls(root)
    e, begun = listwake.begun(paths(), root), []
    monkeypatch.setattr(common, "detach", lambda args, log, env, **k: begun.append((args, env)))
    list_on.start(paths(), root, e, {"at": time.time(), "why": "news", "n": 1, "said": e["said"]})
    [(args, env)] = begun
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    capsys.readouterr()
    cli.main(args)
    assert ("its spending cap is lower now" in capsys.readouterr().out) is (kept == 5)
    assert (queue.load(root)["items"]["q1"].get("max_usd") or 5, bool(calls(root))) == (kept, kept == 8)


def test_the_parts_of_a_piece_keep_the_lower_one_too(root, monkeypatch):
    add(root)
    assert queue.add_split(root, queue.load(root)["items"]["q1"], [{"title": x, "brief": x, "deps": []} for x in "ab"]) == ["q2", "q3"]
    queue.update(root, "q1", cap_of=10, cap_of_at=time.time())
    meanwhile(monkeypatch, "_lifts", lambda: queue.update(root, "q1", cap_of=5, cap_of_at=time.time()))
    cli.main(["q", "run", "--once", "--max-usd", "8"])
    q = queue.load(root)
    assert (q["items"]["q1"]["cap_of"], queue.shared_cap(q, q["items"]["q2"], None)) == (5, 5)


@pytest.mark.parametrize("initial, typed, own, expected", [
    (10, "8", None, None),    # the line was admitted as a reduction, not a raise
    (0, "0", None, None),     # no limit would also be a raise now
    (10, None, None, 5),      # no amount typed: inherit the new setting
    (10, "4", None, 4),       # still a reduction
    (3, "8", None, 8),        # approved as a raise to begin with
    (10, None, 7, 7),         # already has its own cap
    (10, None, 0, 0),         # including an explicit "no limit"
])
def test_default_changes_during_the_first_piece(root, monkeypatch, initial, typed, own, expected):
    settings.set_setting(paths(), "run.max_usd", str(initial))
    for title in ("one", "two"):
        queue.add(root, title, title, to="codex", mode="read")
    if own is not None:
        queue.update(root, "q2", max_usd=own)
    started, run = [], workqueue.run

    def lower(req, p):
        started.append((req.label, req.max_usd or 0, bool(req.caps_named)))
        if req.label == "q:q1":
            settings.set_setting(p, "run.max_usd", "5")
        return run(req, p)

    monkeypatch.setattr(workqueue, "run", lower)
    cli.main(["q", "run", "--max", "1", *(["--max-usd", typed] if typed else [])])
    assert started[:1] == [("q:q1", int(typed) if typed else initial, typed is not None)]
    two = queue.load(root)["items"]["q2"]
    if expected is None:
        assert started[1:] == []
        assert two["status"] == "todo" and two.get("max_usd") is None and not two.get("live")
        # The same line, now expressly authorizing a raise, can start the piece.
        cli.main(["q", "run", "--max-usd", typed])
        assert started[1:] == [("q:q2", int(typed), True)]
    else:
        assert started[1:] == [("q:q2", expected, typed is not None or own is not None)]
        assert two.get("max_usd") == (int(typed) if typed is not None else own)


@pytest.mark.parametrize("retry", [False, True])
def test_default_drops_after_routing_before_publication(root, monkeypatch, retry):
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "one", "one", to="codex", mode="read")
    if retry:
        queue.update(root, "q1", status="failed", failures=1)
    resolve = workqueue.resolve

    def lower(*args, **kwargs):
        routed = resolve(*args, **kwargs)
        settings.set_setting(paths(), "run.max_usd", "5")
        return routed

    monkeypatch.setattr(workqueue, "resolve", lower)
    cli.main(["q", "run", "--max-usd", "8", *(["--retry", "q1", "--force", "--reason", "again"] if retry else [])])
    it = queue.load(root)["items"]["q1"]
    assert (it.get("max_usd"), it["status"], calls(root)) == (None, "failed" if retry else "todo", 0)


def test_split_uses_the_default_when_the_list_is_written(root):
    settings.set_setting(paths(), "run.max_usd", "10")
    old = load_config(paths())
    queue.add(root, "one", "one", to="codex", mode="read")
    queue.add_split(root, queue.load(root)["items"]["q1"], [{"title": x, "brief": x, "deps": []} for x in "ab"])
    settings.set_setting(paths(), "run.max_usd", "5")
    with display_snapshot(paths(), old):
        workqueue._keep_typed(SimpleNamespace(max_usd=8, no_lift=True), root, old, None)
        row = workqueue._one(queue.load(root)["items"]["q2"], root, "claude", paths(), old, max_usd=8, no_lift=True)
    assert "spending cap" in row["skipped"] and not calls(root)
    q = queue.load(root)
    assert q["items"]["q1"].get("cap_of") is None
    assert queue.shared_cap(q, q["items"]["q2"], 5) == 5


def test_split_reserves_and_sends_the_same_new_share(root, monkeypatch):
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "one", "one", to="codex", mode="read")
    queue.add_split(root, queue.load(root)["items"]["q1"], [{"title": x, "brief": x, "deps": []} for x in "ab"])
    update, run, sent = queue.update, workqueue.run, []

    def lower(*args, **kwargs):
        if kwargs.get("starting"):
            settings.set_setting(paths(), "run.max_usd", "5")
        return update(*args, **kwargs)

    def record(req, p):
        sent.append((req.max_usd, req.caps_given, req.caps_named))
        return run(req, p)

    monkeypatch.setattr(queue, "update", lower)
    monkeypatch.setattr(workqueue, "run", record)
    workqueue._one(queue.load(root)["items"]["q2"], root, "claude", paths(), load_config(paths()))
    assert sent == [(2.5, (), ())]
    assert queue.load(root)["items"]["q2"]["cap_now"] == 2.5


def test_settings_cannot_change_between_cap_check_and_write(root, monkeypatch):
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "one", "one", to="codex", mode="read")
    queue.add_split(root, queue.load(root)["items"]["q1"], [{"title": x, "brief": x, "deps": []} for x in "ab"])
    append, checked = queue._append, []

    def changing(folder, event):
        if "cap_of" in event or event.get("status") == "doing":
            with pytest.raises(oslock.Busy):
                settings.set_setting(paths(), "run.max_usd", "5")
            checked.append(event["id"])
        append(folder, event)

    monkeypatch.setattr(settings, "LOCK_WAIT_S", 0)
    monkeypatch.setattr(queue, "_append", changing)
    workqueue._keep_typed(SimpleNamespace(max_usd=8, no_lift=True), root, load_config(paths()), None)
    workqueue._one(queue.load(root)["items"]["q2"], root, "claude", paths(), load_config(paths()))
    assert checked == ["q1", "q2"]
    settings.set_setting(paths(), "run.max_usd", "5")  # released after publication


def after_routing(monkeypatch, change):
    resolve = workqueue.resolve

    def route(*args, **kwargs):
        result = resolve(*args, **kwargs)
        change()
        return result

    monkeypatch.setattr(workqueue, "resolve", route)


@pytest.mark.parametrize("own, within, rest", [(9, True, 1), (10, True, 0), (12, False, 5), (0, False, 5)])
def test_a_cap_named_for_one_part_is_money_beside_the_others_only_when_it_is_more(root, own, within, rest):
    """The first of two parts that come one after the other may use all there is: 10."""
    settings.set_setting(paths(), "run.max_usd", "10")
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, b = queue.add_split(root, parent, [{"title": "a", "brief": "a", "deps": []}, {"title": "b", "brief": "b", "deps": [0]}])
    queue.update(root, a, status="blocked", why=queue.STOPPED)
    cli.main(["q", "run", "--retry", a, "--max-usd", str(own)])
    it = queue.load(root)["items"][a]
    assert (it["cap_own"], it["cap_within"], it["max_usd"]) == (True, within, own)
    queue.update(root, a, status="done", cost_usd=own or 20)
    q = queue.load(root)
    assert queue.may_cost(q, q["items"][b], 10) == (rest or queue.LEAST_CAP)


def test_a_cap_for_one_part_where_there_was_none_is_paid_from_one_that_is_typed_later(root):
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, b = queue.add_split(root, parent, [{"title": "a", "brief": "a", "deps": []}, {"title": "b", "brief": "b", "deps": [0]}])
    queue.update(root, a, status="blocked", why=queue.STOPPED)
    cli.main(["q", "run", "--retry", a, "--max-usd", "9"])
    assert queue.load(root)["items"][a]["cap_within"] is True
    queue.update(root, a, status="done", cost_usd=9)
    queue.update(root, parent["id"], cap_of=10, cap_of_at=time.time() + 1)
    q = queue.load(root)
    assert queue.may_cost(q, q["items"][b], None) == 1


@pytest.mark.parametrize("own", [0, 10])
def test_mixed_split_cannot_start_with_more_than_the_refused_list_cap(root, monkeypatch, own):
    settings.set_setting(paths(), "run.max_usd", "10")
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, b = queue.add_split(root, parent, [{"title": x, "brief": x, "deps": []} for x in "ab"])
    # Give just A a cap through the real retry path. A stale receipt leaves it ready again.
    queue.update(root, a, status="blocked", why=queue.STOPPED)
    with monkeypatch.context() as m:
        m.setenv("FAKE_RECEIPT", '{"task_id":"q2","dispatch_id":"old"}')
        cli.main(["q", "run", "--retry", a, "--max-usd", str(own)])
    first = queue.load(root)["items"][a]
    assert (first["status"], first["why"], first["cap_own"], first["max_usd"], first["cap_now"]) == (
        "todo", "stale_receipt", True, own, own)
    sent, run = [], workqueue.run

    def record(req, p):
        sent.append((req.label, req.max_usd, req.caps_given))
        return run(req, p)

    monkeypatch.setattr(workqueue, "run", record)
    line = ["q", "run", "--max", "1", "--max-usd", "8"]
    with monkeypatch.context() as m:
        meanwhile(m, "_lifts", lambda: settings.set_setting(paths(), "run.max_usd", "5"))
        cli.main(line)
    items = queue.load(root)["items"]
    assert items["q1"].get("cap_of") is None
    assert sent == []
    assert items[a] == first
    assert items[b]["status"] == "todo" and items[b].get("cap_now") is None and not items[b].get("live")

    # Reissuing the line approves the increase for B and actually applies the reduction to A.
    cli.main(line)
    items = queue.load(root)["items"]
    assert items["q1"]["cap_of"] == 8
    assert (items[a]["max_usd"], items[a]["cap_now"]) == (own, 8)
    assert items[b]["cap_now"] == pytest.approx(8 - items[a]["cost_usd"])
    assert sent == [("q:q2", 8, ("max_usd",)), ("q:q3", items[b]["cap_now"], ("max_usd",))]
    assert [items[i]["status"] for i in (a, b)] == ["done", "done"]


def test_lower_default_after_routing_records_the_stop_and_allows_a_named_retry(root, monkeypatch):
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "one", "one", to="codex", mode="read")
    queue.update(root, "q1", cost_usd=6)
    with monkeypatch.context() as m:
        after_routing(m, lambda: settings.set_setting(paths(), "run.max_usd", "5"))
        cli.main(["q", "run"])
    it = queue.load(root)["items"]["q1"]
    assert (it["status"], it.get("why"), it.get("live"), it["failures"], calls(root)) == (
        "blocked", queue.STOPPED, None, 0, 0)
    assert it["cap_hit"]["usd"] == 11 and "$6.0000 of $5" in it["cap_hit"]["said"]
    cli.main(["q", "run", "--retry", "q1", "--max-usd", "8"])
    assert queue.load(root)["items"]["q1"]["status"] == "done" and calls(root)


def test_sibling_reservation_after_routing_waits_without_recording_a_stop(root, monkeypatch):
    settings.set_setting(paths(), "run.max_usd", "10")
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, b = queue.add_split(root, parent, [{"title": x, "brief": x, "deps": []} for x in "ab"])
    after_routing(monkeypatch, lambda: queue.update(root, b, status="doing", cap_now=10))
    row = workqueue._one(queue.load(root)["items"][a], root, "claude", paths(), load_config(paths()))
    it = queue.load(root)["items"][a]
    assert (it["status"], it.get("cap_hit"), it.get("live"), calls(root)) == ("todo", None, None, 0)
    assert "still at work" in row["skipped"]


def test_settings_lock_unavailable_leaves_the_piece_ready_for_a_later_run(root, monkeypatch):
    queue.add(root, "one", "one", to="codex", mode="read")
    take = oslock.take

    def unavailable(path, *args, **kwargs):
        if path == paths().state / "settings.lock":
            raise oslock.Unlockable("no file locks")
        return take(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(oslock, "take", unavailable)
        cli.main(["q", "run"])
    it = queue.load(root)["items"]["q1"]
    assert (it["status"], it["failures"], it.get("live"), calls(root)) == ("todo", 0, None, 0)
    cli.main(["q", "run"])
    assert queue.load(root)["items"]["q1"]["status"] == "done" and calls(root)


@pytest.mark.parametrize("extra, budget, expected", [(2, 8, "done"), (5, 8, "cap"), (2, 3, "budget")])
def test_late_review_cost_during_routing_counts_in_the_request_and_queue(root, monkeypatch, extra, budget, expected):
    settings.set_setting(paths(), "run.max_usd", "5")
    queue.add(root, "one", "one", to="codex", mode="read", budget_usd=9)
    queue.update(root, "q1", run="old", cost_usd=1)
    sent = []

    def charge():
        queuerules.late_cost({"label": "q:q1", "cwd": str(root), "run_id": "old"}, extra, unknown=True)
        queue.update(root, "q1", budget_usd=budget)

    def run(req, p):
        sent.append((req.chain_usd, req.chain_unknown, req.budget_usd, req.max_usd))
        return {"run_id": req.run_id, "to": "codex", "tier": "T1", "cwd": str(root), "mode": "read",
                "ok": True, "result": {"status": "done"}, "attempts": [{"ae_usd": 0.25}]}

    after_routing(monkeypatch, charge)
    monkeypatch.setattr(workqueue, "run", run)
    row = workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()))
    it = queue.load(root)["items"]["q1"]
    if expected == "done":
        assert sent == [(3, 1, 5, 5)]
        assert it["status"] == "done" and it["cost_usd"] == 3.25 and it["cost_unknown"]
    else:
        assert sent == []
        assert (it["status"], it["run"], it["cost_usd"], it.get("live")) == ("blocked", "old", 1 + extra, None)
        assert row["why"] == (queue.STOPPED if expected == "cap" else "budget")


def test_a_different_run_takes_the_piece_during_routing(root, monkeypatch):
    queue.add(root, "one", "one", to="codex", mode="read")
    queue.update(root, "q1", run="old", cost_usd=1)
    after_routing(monkeypatch, lambda: queue.update(root, "q1", run="new", cost_usd=3))
    workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()))
    it = queue.load(root)["items"]["q1"]
    assert (it["run"], it["status"], it["cost_usd"], calls(root)) == ("new", "todo", 3, 0)


def test_late_charge_can_use_up_the_queue_budget_before_start(root, monkeypatch):
    queue.add(root, "one", "one", to="codex", mode="read")
    queue.update(root, "q1", run="old", cost_usd=1)
    queue.set_budget(root, 4)
    after_routing(monkeypatch, lambda: queuerules.late_cost({"label": "q:q1", "cwd": str(root), "run_id": "old"}, 3))
    cli.main(["q", "run"])
    it = queue.load(root)["items"]["q1"]
    assert (it["status"], it["cost_usd"], it.get("live"), calls(root)) == ("todo", 4, None, 0)


@pytest.mark.parametrize("fields, expected", [
    ({"cap_own": True, "max_usd": 3}, [("q:q2", 3)]),    # A can keep its stricter cap
    ({"cap_share": 5, "max_usd": 5}, []),                 # an old share, not an independent cap
    ({"cap_share": 5, "max_usd": 10}, []),                # old share would be 5 instead of 4
])
def test_mixed_split_checks_the_shared_amount_before_dividing_it(root, monkeypatch, fields, expected):
    settings.set_setting(paths(), "run.max_usd", "10")
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, b = queue.add_split(root, parent, [{"title": x, "brief": x, "deps": []} for x in "ab"])
    queue.update(root, a, **fields)
    sent, run = [], workqueue.run

    def record(req, p):
        sent.append((req.label, req.max_usd))
        return run(req, p)

    monkeypatch.setattr(workqueue, "run", record)
    meanwhile(monkeypatch, "_lifts", lambda: settings.set_setting(paths(), "run.max_usd", "5"))
    cli.main(["q", "run", "--max", "1", "--max-usd", "8"])
    items = queue.load(root)["items"]
    assert sent == expected
    assert items["q1"].get("cap_of") is None and items[b]["status"] == "todo"
    assert items[a].get("cap_now") == (3 if expected else None)


@pytest.mark.parametrize("named, expected", [(None, []), (10, [8])])
def test_a_list_cap_kept_by_the_same_line_is_no_reason_to_go_above_a_lower_default(root, monkeypatch, named, expected):
    """The amount was kept for both parts before the first began. It lowered the default then; for the second one it would raise it.
    A cap that somebody had named before counts as ever."""
    settings.set_setting(paths(), "run.max_usd", "10")
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, b = queue.add_split(root, parent, [{"title": x, "brief": x, "deps": []} for x in "ab"])
    if named:
        queue.update(root, "q1", cap_of=named, cap_of_at=time.time())
    sent, run = [], workqueue.run

    def lower(req, p):
        sent.append(req.label)
        settings.set_setting(p, "run.max_usd", "5")
        return run(req, p)

    monkeypatch.setattr(workqueue, "run", lower)
    cli.main(["q", "run", "--max", "1", "--max-usd", "8"])
    items = queue.load(root)["items"]
    assert items["q1"]["cap_of"] == 8 and items[a]["status"] == "done"
    if named:
        assert sent == [f"q:{a}", f"q:{b}"] and items[b]["cap_now"] == pytest.approx(8 - items[a]["cost_usd"])
        return
    assert sent == [f"q:{a}"] and items[b]["status"] == "todo" and not items[b].get("cap_now")
    # typed anew, it is a cap that a person names: 8 is what the parts have
    cli.main(["q", "run", "--max-usd", "8"])
    assert sent == [f"q:{a}", f"q:{b}"]


def test_a_second_try_in_the_same_line_is_held_to_the_lower_default(root, monkeypatch):
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "one", "one", to="codex", mode="read")
    said = dict(max_usd=8, no_lift=True, cap_line="1.0")
    first = workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()), got={"queue_run": "q-1"}, **said)
    assert first["status"] == "done" and queue.load(root)["items"]["q1"]["max_usd"] == 8
    settings.set_setting(paths(), "run.max_usd", "5")
    queue.update(root, "q1", status="todo", verdict=None)
    for line, since, starts in (("1.0", None, False), ("1.0", 1.0, False), ("2.0", None, True)):     # itself, said again by the alarm, typed anew
        n = calls(root)
        row = workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()), got={"queue_run": "q-2"},
                             cap_since=since, **{**said, "cap_line": line})
        assert (calls(root) > n) is starts and ("its spending cap is lower now" in row.get("skipped", "")) is not starts


def split_in_two(req):
    parts = [{"title": x, "brief": x} for x in "ab"]
    return {"run_id": req.run_id, "to": "codex", "tier": "T1", "cwd": str(req.cwd), "mode": "read", "ok": False, "kind": "blocked",
            "result": {"status": "blocked", "summary": "SPLIT: too big", "next_step": json.dumps(parts)}, "attempts": [{"ae_usd": 0.5}]}


@pytest.mark.parametrize("lower", [True, False])
def test_the_parts_of_a_piece_that_splits_at_work_are_held_to_the_lower_default(root, monkeypatch, lower):
    """The piece had begun with the 8 of this line, and split itself in the same line."""
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "whole", "whole", to="codex", mode="read")
    sent, run = [], workqueue.run

    def splits(req, p):
        sent.append(req.label)
        if len(sent) > 1:
            return run(req, p)
        if lower:
            settings.set_setting(p, "run.max_usd", "5")
        rec = split_in_two(req)
        ledger.write_record(p.runs / rec["run_id"], rec)               # as a run does: its parts look there for what holds for the job
        return rec

    monkeypatch.setattr(workqueue, "run", splits)
    cli.main(["q", "run", "--max", "1", "--max-usd", "8"])
    parts = [it for it in queue.load(root)["items"].values() if it.get("part")]
    assert len(parts) == 2 and queue.load(root)["items"]["q1"]["max_usd"] == 8
    assert [it["status"] for it in parts] == (["todo"] * 2 if lower else ["done"] * 2) and len(sent) == (1 if lower else 3)


def test_a_raise_that_was_agreed_to_counts_when_the_line_is_said_again(root):
    """The alarm says it again, and it raises nothing then: the amount the person agreed to is on the piece."""
    settings.set_setting(paths(), "run.max_usd", "1")
    queue.add(root, "one", "one", to="codex", mode="read")

    def one(**said):
        return workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()), cap_line="1.0", max_usd=2, **said)
    assert one()["status"] == "done"
    queue.update(root, "q1", status="todo", verdict=None)
    assert one(no_lift=True, cap_since=1.0)["status"] == "done" and calls(root) == 2


def test_what_another_command_gave_the_piece_is_not_taken_for_the_amount_of_the_line(root):
    settings.set_setting(paths(), "run.max_usd", "10")
    queue.add(root, "one", "one", to="codex", mode="read")

    def one(**said):
        return workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()), **said)
    assert one(max_usd=9, no_lift=True, cap_line="q-2")["status"] == "done"
    settings.set_setting(paths(), "run.max_usd", "5")
    queue.update(root, "q1", status="todo", verdict=None)
    assert one(max_usd=8, no_lift=True, cap_line="1.0", cap_since=1.0)["status"] == "done"       # said before the 9, by the alarm now
    assert queue.load(root)["items"]["q1"]["max_usd"] == 9


def test_an_amount_named_for_the_piece_stays_a_named_one_however_often_the_line_is_said_again(root):
    """The alarm says the line of before again, twice, and the default is lowered in between."""
    settings.set_setting(paths(), "run.max_usd", "2")
    queue.add(root, "one", "one", to="codex", mode="read")

    def one(**said):
        queue.update(root, "q1", status="todo", verdict=None)
        return workqueue._one(queue.load(root)["items"]["q1"], root, "claude", paths(), load_config(paths()), no_lift=True, **said)
    line = dict(max_usd=1.5, cap_line="1.0")
    assert one(**line)["status"] == "done"
    assert one(max_usd=0.5, cap_line="q-2")["status"] == "done"
    assert one(cap_since=1.0, **line)["status"] == "done"
    settings.set_setting(paths(), "run.max_usd", "1")
    assert one(cap_since=1.0, **line)["status"] == "done" and calls(root) == 4
    assert queue.load(root)["items"]["q1"]["max_usd"] == 0.5


@pytest.mark.parametrize("default, starts", [("5", False), ("10", True)])
def test_a_part_is_held_to_the_lower_default_also_where_the_line_may_raise_others(root, default, starts):
    """The person agreed to a raise for some pieces, not for this one, which had begun with the 8 of the line and then split."""
    settings.set_setting(paths(), "run.max_usd", default)
    parent = queue.add(root, "whole", "whole", to="codex", mode="read")
    a, _ = queue.add_split(root, parent, [{"title": x, "brief": x, "deps": []} for x in "ab"])
    queue.update(root, "q1", max_usd=8, cap_line="1.0", cap_at=2.0)
    row = workqueue._one(queue.load(root)["items"][a], root, "claude", paths(), load_config(paths()), max_usd=8, cap_line="1.0", cap_since=1.0)
    assert (calls(root) == 1) is starts and ("its spending cap is lower now" in row.get("skipped", "")) is not starts


def test_waiting_for_the_settings_ends_before_the_queue_lock_is_stale():
    assert queue.CAP_WAIT_S < 9 / 2
