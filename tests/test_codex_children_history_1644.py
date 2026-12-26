"""#1644: a Codex sub-agent started with its parent's history counts only what it used itself."""
import time

import pytest

from ccx import usage
from test_zstd_usage_904 import UUID, fake, iso, sessions_dir, text, tokens  # noqa: F401 — fake is a fixture

CHILD, PARENT = UUID.format(1), UUID.format(2)
KEYS = ("input_tokens", "cached_input_tokens", "output_tokens")


def _write(*rows, written=40, bad=(), says=...):
    """`written`: when its first line was; it was started 40 s ago, as that line says (or `says`; None: not said)."""
    now = time.time()
    meta = {"timestamp": iso(now - written), "type": "session_meta",
            "payload": {"id": CHILD, "timestamp": iso(now - 40), "source": {"subagent": {"thread_spawn": {"parent_thread_id": PARENT}}}}}
    if says is None:
        del meta["payload"]["timestamp"]
    elif says is not ...:
        meta["payload"]["timestamp"] = says
    sessions_dir().mkdir(parents=True, exist_ok=True)
    (sessions_dir() / f"rollout-{CHILD}.jsonl").write_text(
        text([meta, *(tokens(now - ago, *n) for ago, *n in rows), *bad]), encoding="utf-8")
    return usage.codex_children(PARENT, now - 90)


@pytest.mark.parametrize("rows, own", [
    ([(60, 100, 10, 20), (10, 125, 15, 23)], (25, 5, 3)),                       # copied, then its own
    ([(70, 50, 5, 9), (60, 100, 10, 20), (20, 110, 10, 21), (10, 125, 15, 23)], (25, 5, 3)),
    ([(30, 100, 10, 20), (10, 125, 15, 23)], (125, 15, 23)),                    # no history: as before
    ([(60, 100, 10, 20), (10, 30, 5, 3)], (30, 5, 3)),                          # its counter began at zero
])
def test_only_its_own_usage_counts(fake, rows, own):
    assert _write(*rows) == {CHILD: dict(zip(("input", "cached", "output"), own))}


def test_one_that_only_has_the_copied_history_has_used_nothing(fake):
    assert _write((60, 100, 10, 20)) == {}


def test_the_start_it_names_counts_not_when_the_line_was_written(fake):
    assert _write((60, 100, 10, 20), (30, 125, 15, 23), written=20) == {CHILD: {"input": 25, "cached": 5, "output": 3}}


@pytest.mark.parametrize("says", [None, 123, "soon"])
def test_without_a_start_it_names_its_first_line_tells(fake, says):
    assert _write((60, 100, 10, 20), (10, 125, 15, 23), says=says) == {CHILD: {"input": 25, "cached": 5, "output": 3}}


@pytest.mark.parametrize("value", ["x", [1], float("inf")])
def test_a_damaged_number_does_not_drop_the_rest(fake, value):
    bad = {"timestamp": iso(time.time() - 5), "type": "event_msg", "payload": {
        "type": "token_count", "info": {"total_token_usage": {"input_tokens": value}}}}
    assert _write((60, 100, 10, 20), (10, 125, 15, 23), bad=[bad]) == {CHILD: {"input": 25, "cached": 5, "output": 3}}


def test_the_same_as_the_events_say(fake):
    kids = _write((60, 100, 10, 20), (10, 125, 15, 23))
    events, _ = usage.codex_events(time.time() - 90, set())
    u = events[0]["usage"]
    assert kids[CHILD] == {"input": u["input_tokens"] + u["cached_input_tokens"], "cached": u["cached_input_tokens"],
                           "output": u["output_tokens"]}


def _request(ago, used, cached, out):
    return {"timestamp": iso(time.time() - ago), "type": "token_usage_record", "payload": {
        "thread_id": CHILD, "usage": {"input_tokens": used, "cached_input_tokens": cached, "output_tokens": out}}}


@pytest.mark.parametrize("rows, own", [
    ([], (19000, 9000, 345)),                                                   # stopped before its first total
    ([(20, 19000, 9000, 345)], (19000, 9000, 345)),                             # the total came: the same, once
    ([(30, 11000, 5000, 200)], (19000, 9000, 345)),                             # a total, then stopped in a later turn
    ([(60, 100, 10, 20), (20, 19100, 9010, 365)], (19000, 9000, 345)),          # with its parent's history
])
def test_requests_without_a_total_after_them_count_once(fake, rows, own):
    asked = [_request(60, 100, 10, 20), _request(32, 11000, 5000, 200), _request(22, 8000, 4000, 145)]
    assert _write(*rows, bad=asked) == {CHILD: dict(zip(("input", "cached", "output"), own))}
    events, _ = usage.codex_events(time.time() - 90, set())
    assert [sum(e["usage"][k] for e in events) for k in KEYS] == [own[0] - own[1], own[1], own[2]]


def test_a_counter_that_began_at_zero_is_not_dropped_from_the_report(fake):
    assert _write((60, 100, 10, 20), (10, 30, 5, 3), (9, 30, 5, 3)) == {CHILD: {"input": 30, "cached": 5, "output": 3}}
    events, _ = usage.codex_events(time.time() - 90, set())
    assert [tuple(e["usage"][k] for k in KEYS) for e in events] == [(25, 5, 3)]
