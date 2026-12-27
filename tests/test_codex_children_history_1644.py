"""#1644: a Codex sub-agent started with its parent's history counts only what it used itself."""
import json
import os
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
    asked += [tokens(time.time() - ago, *n) for ago, *n in rows]                # a request is written before its total
    assert _write(bad=sorted(asked, key=lambda r: r["timestamp"])) == {CHILD: dict(zip(("input", "cached", "output"), own))}
    events, _ = usage.codex_events(time.time() - 90, set())
    assert [sum(e["usage"][k] for e in events) for k in KEYS] == [own[0] - own[1], own[1], own[2]]


def test_a_counter_that_began_at_zero_is_not_dropped_from_the_report(fake):
    assert _write((60, 100, 10, 20), (10, 30, 5, 3), (9, 30, 5, 3)) == {CHILD: {"input": 30, "cached": 5, "output": 3}}
    events, _ = usage.codex_events(time.time() - 90, set())
    assert [tuple(e["usage"][k] for k in KEYS) for e in events] == [(25, 5, 3)]


@pytest.mark.parametrize("asked", [[], [(32, 11000, 5000, 200), (22, 8000, 4000, 145)]])
def test_a_repeated_total_does_not_end_the_copied_history(fake, asked):
    """Codex writes the inherited total once more (a rate limit's refresh), then its counter begins at zero."""
    rows = [_request(*r) for r in asked] + [tokens(time.time() - ago, *n) for ago, *n in (
        (60, 50000, 12000, 2000), (35, 50000, 12000, 2000), (20, 19000, 9000, 345), (19, 19000, 9000, 345))]
    assert _write(bad=sorted(rows, key=lambda r: r["timestamp"])) == {CHILD: {"input": 19000, "cached": 9000, "output": 345}}


def test_a_counter_that_began_at_zero_and_passed_the_inherited_total(fake):
    """Its first total is the first request itself, so nothing was before it."""
    rows = [tokens(time.time() - 60, 10_000, 0, 0), tokens(time.time() - 20, 12_000, 0, 0)]
    for r in rows:
        info = r["payload"]["info"]
        info["last_token_usage"] = dict(info["total_token_usage"])
    assert _write(bad=rows)[CHILD]["input"] == 12_000
    rows.insert(1, {**rows[0], "timestamp": iso(time.time() - 30)})              # the parent's one request, once more: not its own
    assert _write(bad=rows)[CHILD]["input"] == 12_000


def test_a_request_that_was_cut_short_stays_on_its_own_time_and_model(fake):
    turn = lambda ago, model: {"timestamp": iso(time.time() - ago), "type": "turn_context", "payload": {"model": model}}      # noqa: E731
    def used():
        return [(round(time.time() - e["ts"], -1), e["model"], e["usage"]["input_tokens"])
                for e in usage.codex_events(time.time() - 90, set())[0]]
    cut = [turn(39, "a"), _request(38, 8000, 0, 0), turn(21, "b"), _request(20, 500, 0, 0)]
    assert _write(bad=[*cut[:3], tokens(time.time() - 20, 8000, 0, 0)])[CHILD]["input"] == 8000
    assert used() == [(40, "a", 8000)]                                          # a total before the next turn's request
    for total in (8500, 500):                                                   # Codex's next total has it in, or not
        assert _write(bad=[*cut, tokens(time.time() - 20, total, 0, 0)])[CHILD]["input"] == 8500
        assert used() == [(40, "a", 8000), (20, "b", 500)]
    # totals of a Codex that wrote no requests, then a newer one that was cut short; and a total written twice
    old = [turn(39, "a"), tokens(time.time() - 38, 11_000, 0, 0), tokens(time.time() - 37, 11_000, 0, 0)]
    assert _write(bad=[*old, _request(20, 8000, 0, 0)])[CHILD]["input"] == 19_000
    assert used() == [(40, "a", 11_000), (20, "a", 8000)]


def test_a_request_in_another_form_is_said_and_an_odd_line_costs_nothing(fake):
    other = {"timestamp": iso(time.time() - 20), "type": "token_usage_record", "payload": {"usage": {
        "input_tokens": 5, "completion_tokens": 1}}}
    odd = [["token_usage_record", "token_count"], {"type": "event_msg", "payload": ["token_count"]}]
    for more, unread in (([], [CHILD]), ([tokens(time.time() - 10, 30, 5, 3)], [])):      # a total after it says it all
        _write(bad=[*odd, _request(25, 20, 5, 2), other, *more])
        got: list = []
        assert usage.codex_children(PARENT, time.time() - 90, unread=got)[CHILD]["input"] == (30 if more else 20)
        assert got == unread


@pytest.mark.parametrize("first", ["[]", '{"type": "session_meta", "payload": {"id": "r", "source": {"subagent": "review"}}}'])
def test_another_session_with_an_odd_header_costs_nothing(fake, first):
    """Codex's own `/review` is such a session: while it was recent, no usage of Codex could be read."""
    sessions_dir().mkdir(parents=True, exist_ok=True)
    (sessions_dir() / "rollout-r.jsonl").write_text(
        first + "\n" + text([tokens(time.time() - 9, 7, 0, 0)]), encoding="utf-8")
    assert _write((10, 125, 15, 23)) == {CHILD: {"input": 125, "cached": 15, "output": 23}}
    events, _ = usage.codex_events(time.time() - 90, set())
    assert sorted(e["usage"]["input_tokens"] for e in events) == [7, 110]


def test_a_handoff_is_not_written_from_codex_own_review(tmp_path):
    from ccx.transcript import find_codex_session
    day = tmp_path / "sessions" / "2026" / "12" / "26"
    day.mkdir(parents=True)
    for name, age, source in (("talk", 60, "cli"), ("review", 5, {"subagent": "review"})):
        f = day / f"rollout-2026-12-26T10-00-00-{name}.jsonl"
        f.write_text(json.dumps({"type": "session_meta", "payload": {
            "id": name, "cwd": str(tmp_path), "source": source}}) + "\n", encoding="utf-8")
        os.utime(f, (time.time() - age,) * 2)
    assert "talk" in find_codex_session(tmp_path, set(), home=tmp_path).name
