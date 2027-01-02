"""#1564: a Codex release that renames or retypes a usage field must read as "unknown", never as 0 or a smaller number.
Every reader is asked through its real entry point; made-up sessions only, no real CLI. Which words are Codex's own is
written once, in ccx/agents/codex_log.py: the last test finds them spelled anywhere else."""
import ast
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from test_ccx import Env

from ccx import actual_model, context, delegate, learn, leadcost, ledger, quota, recover, relay_usage, reqstats
from ccx import quotaview, rolloutcache, trial, ui, usage
from ccx.agents.codex import parse_codex
from ccx.config import Paths, codex_home, paths

ROOT = Path(__file__).resolve().parents[1]
SID = "019a0000-0000-7000-8000-000000001564"
GOOD = {"input_tokens": 5000, "cached_input_tokens": 4000, "output_tokens": 300, "reasoning_output_tokens": 10,
        "total_tokens": 5300}


def changed(old: str, new: str | None = None, value=None) -> dict:
    """GOOD with one field under another name, or with another kind of value."""
    return {(new or k) if k == old else k: value if k == old and new is None else v for k, v in GOOD.items()}


FORMS = {
    "input renamed": changed("input_tokens", "prompt_tokens"),
    "output renamed": changed("output_tokens", "completion_tokens"),
    "cached renamed": changed("cached_input_tokens", "cache_read_tokens"),
    "input a string": changed("input_tokens", value="5000"),
    "input an object": changed("input_tokens", value={"count": 5000}),
    "output null": changed("output_tokens"),
    "output negative": changed("output_tokens", value=-1),
    "cached a string": changed("cached_input_tokens", value="4000"),
    "cached not part of input": changed("cached_input_tokens", value=9000),
    "not an object": [5000, 4000, 300],
}
forms = pytest.mark.parametrize("bad", FORMS.values(), ids=FORMS)


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def meta(sid=SID, t=None, parent=None) -> dict:
    source = {"source": {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}} if parent else {}
    return {"timestamp": iso(t or time.time() - 60), "type": "session_meta", "payload": {"id": sid, "cwd": "/w", **source}}


def turn(model="gpt-6.1-sol") -> dict:
    return {"timestamp": iso(time.time() - 60), "type": "turn_context", "payload": {"model": model}}


def count(total=None, t=None, **payload) -> dict:
    info = {} if total is None else {"info": {"total_token_usage": total}}
    return {"timestamp": iso(t or time.time() - 50), "type": "event_msg", "payload": {"type": "token_count", **info, **payload}}


def request(used, t=None) -> dict:
    return {"timestamp": iso(t or time.time() - 50), "type": "token_usage_record", "payload": {"usage": used}}


def session(*rows, sid=SID, ext="") -> Path:
    d = codex_home() / "sessions" / time.strftime("%Y/%m/%d")
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"rollout-2026-12-20T10-00-00-{sid}.jsonl{ext}"
    f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return f


def times(n: int) -> dict:
    return {"input_tokens": 1000 * n, "cached_input_tokens": 400 * n, "output_tokens": 10 * n}


# ------------------------------------------------------------------ what `codex exec --json` prints
def stdout(*events) -> str:
    return "\n".join(map(json.dumps, [{"type": "thread.started", "thread_id": "t"}, *events, {
        "type": "item.completed", "item": {"type": "agent_message", "text": '{"status": "done", "summary": "ok"}'}}]))


@forms
def test_a_finished_run_with_unreadable_usage_is_of_unknown_cost(bad):
    oc = parse_codex(stdout({"type": "turn.completed", "usage": bad}), "", 0, None)
    assert oc.ok and oc.usage == {}
    # as delegate.py records it: no usage, so no price, and the attempt did run
    assert learn.cost_unknown({"usage": oc.usage, "ae_usd": None, "started_at": "x", "kind": oc.kind})


@pytest.mark.parametrize("events", [
    [{"type": "turn.completed"}],
    [{"type": "turn.completed", "token_usage": GOOD}],
    [{"type": "turn.finished", "usage": GOOD}],
    [{"type": "turn.completed", "usage": GOOD}, {"type": "turn.completed", "usage": FORMS["output renamed"]}],
], ids=["no usage", "usage renamed", "event renamed", "one of two turns"])
def test_a_finished_run_whose_usage_is_not_all_there_is_unknown(events):
    oc = parse_codex(stdout(*events), "", 0, None)
    assert oc.ok and oc.usage == {}


def test_usage_that_can_be_read_is_as_before():
    want = {"input_tokens": 1000, "cache_write_tokens": 0, "cache_write_1h_tokens": 0, "cached_input_tokens": 4000,
            "output_tokens": 300}
    assert parse_codex(stdout({"type": "turn.completed", "usage": GOOD}), "", 0, None).usage == want
    # the cached part is optional: absent or null, nothing was read from the cache
    for cached in ({}, {"cached_input_tokens": None}):
        got = parse_codex(stdout({"type": "turn.completed", "usage": {"input_tokens": 7, "output_tokens": 2, **cached}}), "", 0, None)
        assert (got.usage["input_tokens"], got.usage["cached_input_tokens"], got.usage["output_tokens"]) == (7, 0, 2)


@pytest.mark.parametrize("text,err", [("", "error: unexpected argument"),
                                      ('{"type": "turn.failed", "error": {"message": "usage limit reached"}}', "")])
def test_a_run_that_did_no_work_is_not_made_unknown(text, err):
    assert set(parse_codex(text, err, 1, None).usage.values()) == {0}


class TestARunThroughCcx(Env):
    def test_the_record_and_the_ledger_say_unknown_and_a_resume_catches_up(self):
        r = self.ccx("run", "--from", "claude", "--tier", "T2", "x", env={"FAKE_USAGE_RENAMED": "1"})
        run_id = json.loads(r.stdout)["run_id"]
        rec = ledger.load_run(Paths(self.hub), run_id)
        [a] = rec["attempts"]
        assert a["ok"] and a["usage"] == {} and a["ae_usd"] is None and learn.cost_unknown(a)
        [row] = [x for x in ledger.rows(Paths(self.hub)) if x.get("run_id") == run_id and not x.get("type")]
        assert row["ae_unknown"] == 1
        # the session's running total can be read again: it has both turns, so nothing is lost for good
        out = json.loads(self.ccx("resume", run_id, "go on").stdout)
        [b] = ledger.load_run(Paths(self.hub), out["run_id"])["attempts"]
        assert b["usage"]["output_tokens"] == 300

    def cap(self, timeout=60, **env):
        """A run whose own sub-agent's session cannot be read, watched against `[subagents] max_usd`: (stderr, attempt)."""
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(f"[defaults]\ntimeout_sec = {timeout}\n"
                                                     "[subagents]\nmax_usd = 0.5\nwatch_every_sec = 0.3\n", encoding="utf-8")
        r = self.ccx("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--no-escalate", "--no-fallback", "x",
                     env={"FAKE_BIG_CHILD": "1", "FAKE_CHILD_RENAMED": "1", "FAKE_STATUS": "hang", **env})
        [a] = ledger.load_run(Paths(self.hub), json.loads(r.stdout)["run_id"])["attempts"]
        return r.stderr, a

    def test_the_spending_cap_says_that_it_cannot_see_a_sub_agent_and_goes_on(self):
        err, a = self.cap(FAKE_HANG_S="2.5")
        assert a["ok"], a
        assert err.count("no spending cap counts them") == 1 and "[subagents] max_usd" in err
        assert a["subagents_unread"]["n"] == 1 and "no spending cap counts them" in a["subagents_unread"]["note"]
        # its own usage is known: a lower bound for the caps, not a price
        # (120 at each look while it was at work, and 150 at its end)
        own = a["usage"]["output_tokens"] - 150
        assert own > 0 and own % 120 == 0 and a["ae_usd"] > 0 and a["usage_partial"] and learn.cost_unknown(a)

    def test_a_stopped_run_with_such_a_sub_agent_is_of_unknown_cost_too(self):
        _, a = self.cap(timeout=4, FAKE_HANG_S="30")
        assert a["kind"] == "timeout" and a["usage"]["output_tokens"] > 0
        assert a["usage_partial"] and a["subagents_unread"]["n"] == 1


def child_session(*rows, n=5):
    child = SID[:-1] + str(n)
    return child, session(meta(child, parent=SID), *rows, sid=child)


def test_the_known_part_alone_can_reach_the_sub_agents_cap(capsys):
    child_session(count(FORMS["output renamed"]))
    check = lambda usd: delegate._spend_watch(paths(), {}, "codex", {"model": "gpt-6-luna"},  # noqa: E731
                                              {"session_id": SID, "run_id": "r1"}, 0.0, usd)
    under = check(0.5)
    assert under() is None and under() is None
    assert capsys.readouterr().err.count("--budget") == 1                    # said once, not at every look
    child_session(count(dict(times(1), input_tokens=50_000_000)), n=6)
    assert check(0.5)().startswith("stopped: its own sub-agents spent $")


@forms
def test_the_new_leads_usage_after_a_relay_is_unknown(bad):
    assert relay_usage.child_usage("codex", stdout({"type": "turn.completed", "usage": bad})) is None


# ------------------------------------------------------------------ the lead's own sessions
def read(since=0.0, exclude=(), **kw):
    unread, skipped = [], []
    events, _ = usage.codex_events(since, set(exclude), unread=unread, skipped=skipped, **kw)
    return events, unread, skipped


@forms
def test_a_session_with_unreadable_usage_is_said_to_be_unread(bad):
    f = session(meta(), turn(), count(times(1)), count(bad))
    events, unread, skipped = read()
    assert [e["usage"]["output_tokens"] for e in events] == [10]           # what could be read is kept
    assert unread == [f.name] and [x[0] for x in skipped] == [f]
    assert read(memo={})[1] == [f.name]                                    # `ccx trial report` shares its reads
    assert read(since=time.time() - 10)[1] == []                           # before the window: nothing is missing in it
    assert read(exclude={SID})[1] == []                                    # a ccx run's own session: counted with the run


@pytest.mark.parametrize("payload", [
    {"info": {"session_token_usage": GOOD}}, {"info": [GOOD]}, {"usage_info": {"total_token_usage": GOOD}}],
    ids=["total renamed", "info a list", "info renamed"])
def test_a_token_count_without_the_known_parts_is_unread(payload):
    f = session(meta(), turn(), count(**payload))
    assert read()[:2] == ([], [f.name])


def test_a_token_count_that_only_refreshes_the_quota_is_quiet():
    limits = {"primary": {"used_percent": 3.0, "window_minutes": 300}, "secondary": None}
    session(meta(), turn(), count(times(1)), count(info=None, rate_limits=limits), count(rate_limits=limits), count(info={}))
    events, unread, skipped = read()
    assert len(events) == 1 and unread == skipped == []


def test_the_next_running_total_makes_up_for_one_that_could_not_be_read():
    session(meta(), turn(), count(times(1)), count(FORMS["input renamed"]), count(times(3)))
    events, unread, _ = read()
    assert sum(e["usage"]["output_tokens"] for e in events) == 30 and unread == []


def test_inherited_history_that_cannot_be_read_is_not_charged_to_the_new_session():
    now = time.time()
    f = session(meta(t=now - 60), turn(), count(FORMS["input renamed"], t=now - 900), count(times(50), t=now - 50),
                count(times(51), t=now - 40))
    events, unread, _ = read()
    assert [e["usage"]["output_tokens"] for e in events] == [10] and unread == [f.name]


def test_older_logs_with_per_request_numbers_only_still_count():
    last = lambda used: count(info={"last_token_usage": used})  # noqa: E731
    session(meta(), turn(), last(times(1)), last(times(1)), last(times(2)))
    events, unread, _ = read()
    assert sum(e["usage"]["output_tokens"] for e in events) == 30 and unread == []
    f = session(meta(), turn(), last(times(1)), last(FORMS["output renamed"]))
    assert read()[1] == [f.name]


def test_a_turn_folder_that_cannot_be_read_is_none():
    from ccx.agents import codex_log
    assert codex_log.turn_folder({"type": "turn_context", "payload": {"cwd": "/w"}}) == "/w"
    assert codex_log.turn_folder({"type": "turn_context", "payload": {"cwd": ""}}) == ""      # named, though empty
    for entry in ({"type": "turn_context", "payload": {"cwd": ["/w"]}}, {"type": "turn_context", "payload": {}},
                  {"type": "turn_context", "payload": None}, {"type": "turn_context"},
                  {"type": "session_meta", "payload": {"cwd": "/w"}}):
        assert codex_log.turn_folder(entry) is None, entry


def test_a_model_that_cannot_be_read_is_unknown():
    session(meta(), turn({"name": "gpt-6.1-sol"}), count(times(1)))
    assert [e["model"] for e in read()[0]] == ["?"]


def test_a_compressed_session_with_unreadable_usage_is_read_in_part(monkeypatch):
    packed(monkeypatch)
    f = session(meta(), turn(), count(times(1)), count(FORMS["output renamed"]), ext=".zst")
    for _ in range(2):                                                     # decoded, then from the cache
        events, unread, skipped = read(compressed=True)
        assert len(events) == 1 and unread == [f.name] and len(skipped) == 1
        rolloutcache.forget()


def test_the_reports_say_that_a_session_could_not_be_read():
    from ccx import report
    session(meta(), turn(), count(times(1)), count(FORMS["output renamed"]))
    p = paths()
    data = report.collect(p, 7)
    assert data["codex_format_unread"] == 1 and "codex_compressed_unread" not in data
    assert "1 Codex session file(s) in this window record usage in a form this ccx does not know" in report.render_html(report.summarize(p, data))
    unread = []
    assert len(context.sessions(p, unread=unread)) == 1 and len(unread) == 1
    assert "form this ccx does not know" in usage.unread_note(1)
    lead = trial._lead(p, "codex", 0, time.time(), SID, set())
    assert "form this ccx does not know" in lead["unmeasured"] and lead["usd"] == 0


def test_a_second_conversation_of_a_task_that_is_gone_is_said():
    session(meta(), turn(), count(times(1)))
    now = time.time()
    span = lambda s: (0, now, 0, s, "r1")  # noqa: E731
    lead = lambda *of: trial._lead(paths(), "codex", 0, now, SID, set(), times=[span(s) for s in of], me="r1")  # noqa: E731
    assert lead(SID).get("unmeasured") is None and lead(SID)["turns"] == 1
    assert "no session file for it: lead conversation gone-1" in lead(SID, "gone-1")["unmeasured"]
    session(meta(), turn(), count(times(1)), count(FORMS["output renamed"]))                # there, but not to be read
    assert f"does not know: lead conversation {SID}" in lead("gone-1", SID)["unmeasured"]


def test_a_window_with_unreadable_usage_is_not_summed_as_a_smaller_one():
    session(meta(), turn(), count(times(1)), count(FORMS["output renamed"]))
    for one in (SID, None):
        w = usage.window_usage("codex", 0, None, set(), one)
        assert w["usage"] == {} and w["unread"] == 1
    assert usage.window_usage("codex", 0, None, set(), "another-session")["usage"]["output_tokens"] == 0
    got, _, why = relay_usage.old_lead_usage({"source": "codex", "source_session": SID, "captured_at": iso(time.time())})
    assert got is None and "form this ccx does not know" in why


def packed(monkeypatch):
    """Compressed session files are "decoded" by reading them as they are."""
    from ccx import zstdlines
    rolloutcache.forget()
    monkeypatch.setattr(zstdlines, "decoder_available", lambda: "node")
    monkeypatch.setattr(zstdlines, "iter_rollouts", lambda files, needles, *a: (
        zstdlines.RolloutResult(x, "ok", "", x.read_text(encoding="utf-8").splitlines()) for x in files))


@pytest.mark.parametrize("ext", ["", ".zst"])
def test_a_leads_own_sub_agent_with_unreadable_usage_makes_its_window_unknown(monkeypatch, ext):
    packed(monkeypatch)
    child = SID[:-1] + "5"
    session(meta(), turn(), count(times(1)))
    session(meta(child, parent=SID), turn(), count(times(1)), count(FORMS["output renamed"]), sid=child, ext=ext)
    if not ext:                                                            # `window_usage` reads no compressed files
        w = usage.window_usage("codex", 0, None, set(), SID)
        assert w["usage"] == {} and w["unread"] == 1
    for _ in range(2):                                                     # decoded, then from the cache
        lead = trial._lead(paths(), "codex", 0, time.time(), SID, set(), compressed=True)
        assert "form this ccx does not know" in lead["unmeasured"] and lead["usd"] == 0
        rolloutcache.forget()


@pytest.mark.parametrize("ext", ["", ".zst"])
def test_only_the_window_the_unreadable_usage_falls_in_is_unknown(monkeypatch, ext):
    packed(monkeypatch)
    now = time.time()
    session(meta(t=now - 100), turn(), count(times(1), t=now - 90), count(FORMS["input renamed"], t=now - 60),
            count(FORMS["input renamed"], t=now - 50), count(times(4), t=now - 30), ext=ext)

    def known(start, end):
        lead = trial._lead(paths(), "codex", now - start, now - end, SID, set(), compressed=True)
        if not ext:
            assert ("unread" in usage.window_usage("codex", now - start, now - end, set(), SID)) == ("unmeasured" in lead)
        return None if "unmeasured" in lead else lead["tokens"]
    assert known(95, 70) == 1010                                           # before it
    assert known(95, 55) is known(95, 40) is None                          # in it, not made up for yet
    assert known(95, 10) == 4040                                           # the next running total has it
    assert known(55, 10) is known(45, 10) is None                          # ... with what was used before the window


def test_a_self_run_of_unknown_usage_is_left_out_of_a_trial(monkeypatch):
    row = {"type": "selfrun", "trial": "t1", "usage4": {}, "ae_usd": None, "ts": 1.0, "ok": True, "bucket": "b", "agent": "codex",
           "by_request": True, "messages": 1, "lead_session": "own"}
    monkeypatch.setattr(ledger, "rows", lambda p: [row, {**row, "usage4": usage.usage_dict(fresh=5), "ae_usd": 0.1}])
    got = trial.samples(paths(), {"id": "t1"})
    assert ["form this ccx does not know" in x.get("unmeasured", "") for x in got] == [True, False]


def test_a_self_run_of_unknown_cost_is_not_a_free_one_in_the_reports_ab_check():
    from ccx import report
    p = paths()
    row = {"type": "selfrun", "ts": time.time() - 5, "agent": "codex", "ok": True, "b": 3, "usage4": usage.usage_dict(fresh=5),
           "ae_usd": 1.0, "by_request": True, "messages": 1, "lead_session": "own"}
    for r in (row, {**row, "usage4": {}, "ae_usd": None}, {**row, "b": 5, "usage4": {}, "ae_usd": None}):
        ledger.append_event(p, r)
    for rid, used in (("r1", GOOD), ("r2", FORMS["input renamed"])):
        at = {"agent": "codex", "rung": "codex:gpt-6.1-sol:high", "model": "gpt-6.1-sol", "kind": "ok",
              "started_at": time.time() - 9, "ae_usd": 0.5 if used is GOOD else None,
              "usage": parse_codex(stdout({"type": "turn.completed", "usage": used}), "", 0, None).usage}
        ledger.append(p, {"run_id": rid, "ts": time.time() - 5, "from": "claude", "to": "codex", "kind": "ok", "ok": True,
                          "route": {"b": 3}, "attempts": [at]})
    s = report.summarize(p, report.collect(p, 7))
    assert s["ab"] == [{"b": 3, "self_n": 1, "delegated_n": 1, "self_mean": 1.0, "delegated_mean": 0.5,
                        "self_unknown": 1, "delegated_unknown": 1}]
    assert report.render_html(s).count("1 + 1 of unknown cost") == 2


@pytest.mark.parametrize("ext", ["", ".zst"])
def test_a_quota_percent_in_another_form_does_not_stop_the_report(monkeypatch, ext):
    from ccx import report
    packed(monkeypatch)
    session(meta(), turn(), count(times(1), rate_limits=GOOD_LIMITS),
            count(times(2), rate_limits={"primary": {**GOOD_LIMITS["primary"], "used_percent": "12", "resets_at": "soon"}}), ext=ext)
    p = paths()
    s = report.summarize(p, report.collect(p, 7, compressed=True), compressed=True)
    assert len([e for e in report.collect(p, 7, compressed=True)["events"] if e["role"] == "lead"]) == 2      # its usage stays
    assert [q["used_percent"] for q in s["quota"]] == [12.0] and "12%" in report.render_html(s)


def test_the_model_of_a_pinned_run_is_not_the_turn_befores():
    session(meta(), turn("gpt-6-luna"), turn({"id": "gpt-6.1-sol"}))
    assert actual_model.read("codex", "", SID, 0.0, False, {}) is None
    session(meta(), turn({"id": "gpt-6-luna"}), turn("gpt-6.1-sol"))
    assert actual_model.read("codex", "", SID, 0.0, False, {}) == "gpt-6.1-sol"


# ------------------------------------------------------------------ a stopped run, its requests, its own sub-agents
@forms
@pytest.mark.parametrize("make", [count, request], ids=["running total", "per request"])
def test_a_stopped_run_with_unreadable_usage_is_unknown(make, bad):
    session(meta(), make(times(1), t=time.time() - 40), make(bad, t=time.time() - 30))
    assert recover.partial_usage("codex", SID, since=time.time() - 50)[0] == {}


def test_a_running_total_after_the_unreadable_record_is_enough_for_a_stopped_run():
    session(meta(), request(times(1), t=time.time() - 40), request(FORMS["output renamed"], t=time.time() - 30),
            count(times(2), t=time.time() - 20))
    assert recover.partial_usage("codex", SID, since=time.time() - 50)[0]["output_tokens"] == 20


def test_a_repeated_running_total_does_not_cover_a_request_it_was_written_before():
    now = time.time()
    session(meta(), count(times(1), t=now - 40), request(FORMS["output renamed"], t=now - 30), count(times(1), t=now - 20))
    assert recover.partial_usage("codex", SID, since=now - 50)[0] == {}


NOTHING = pytest.mark.parametrize("payload", [{"usage": None}, {"usage": {}}, {"thread_id": SID}], ids=["null", "empty", "absent"])


@NOTHING
def test_a_request_that_reports_no_usage_is_passed_over(payload):
    row = {**request(None), "payload": payload}
    session(meta(), request(times(1)), row)
    assert reqstats.codex_inputs(SID, 0.0) == [1000]
    assert recover.partial_usage("codex", SID, since=1.0)[0]["output_tokens"] == 10


@NOTHING
def test_a_request_without_usage_still_says_that_the_session_is_older(payload):
    now = time.time()
    session(meta(), {**request(None, t=now - 60), "payload": payload}, count(times(5), t=now - 20))
    assert recover.partial_usage("codex", SID, since=now - 50)[0] == {}     # how much of the total is this attempt's: unknown


def test_a_request_whose_usage_moved_is_unknown():
    session(meta(), request(times(1)), {**request(None), "payload": {"thread_id": SID, "token_usage": GOOD}})
    assert reqstats.codex_inputs(SID, 0.0) == [] and recover.partial_usage("codex", SID, since=1.0)[0] == {}


@forms
def test_request_sizes_are_unknown_when_one_cannot_be_read(bad):
    session(meta(), request(times(1)), request(bad))
    assert reqstats.codex_inputs(SID, 0.0) == []


@forms
def test_a_runs_own_sub_agent_that_cannot_be_read_leaves_the_known_part(bad):
    from ccx.agents.codex import _add_children
    child, _ = child_session(count(times(1)), count(bad))
    unread = []
    known = usage.codex_children(SID, 0.0, unread=unread)       # what it had used before that line, and said (#1644)
    assert known == {child: {"input": 1000, "cached": 400, "output": 10}} and unread == [child]
    other, _ = child_session(count(times(2)), n=6)
    unread, kids = [], {}
    got = _add_children(usage.usage_dict(fresh=1, out=1), SID, 0.0, kids, unread)
    assert (got["input_tokens"], got["cached_input_tokens"], got["output_tokens"]) == (1801, 1200, 31)
    assert unread == [child] and set(kids) == {child, other}
    child_session(count(times(1)), count(bad), count(times(3)))            # readable again: the rest is counted then
    got, unread = _add_children(usage.usage_dict(), SID, 0.0, kids, unread := []), unread
    assert (got["input_tokens"], got["output_tokens"], unread) == (1200, 20, [])


@forms
def test_a_sub_agent_whose_inherited_history_cannot_be_read_is_unknown(bad):
    child, unread = SID[:-1] + "5", []
    start = time.time() - 40
    session({**meta(child, parent=SID), "timestamp": iso(start)}, count(bad, t=start - 20), count(times(5), t=start + 5), sid=child)
    assert usage.codex_children(SID, 0.0, unread=unread) == {} and unread == [child]


# ------------------------------------------------------------------ the page, the lead's cost view, the quota
@forms
def test_live_tokens_on_the_page_are_unknown(bad):
    session(meta(), count(times(1)), count(bad))
    rec = {"run_id": "r1", "to": "codex", "session_id": SID, "state": "running", "ts": time.time()}
    assert ui.live(ui.Reader(paths()), rec)["tokens"] is None
    # not what the attempts before this one used
    rec["attempts"] = [{"usage": usage.usage_dict(fresh=700, out=50)}]
    assert ui.piece_of_run(ui.Reader(paths()), rec, None, time.time(), "t")["tokens"] is None


@forms
def test_the_first_turn_of_a_lead_is_unknown_not_a_later_turn(bad):
    f = session(meta(), turn(), count(info={"last_token_usage": bad}), count(info={"last_token_usage": times(30)}))
    assert leadcost.breakdown(paths(), "codex", f)["first_turn_tokens"] is None


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_page_says_an_unknown_first_turn_is_unknown():
    js = (ROOT / "ccx" / "ui_static" / "app.js").read_text(encoding="utf-8")
    body = js[js.index("  function leadBody(key) {"):js.index("  function leadsCostHTML(d) {")]
    code = ("const LEADC = {k: {ok: {found: true, first_turn_tokens: null}}, n: {ok: {found: true, first_turn_tokens: 7}}};"
            "const t = (k, p) => p ? k + JSON.stringify(p) : `<${k}>`, tok = String;" + body +
            "console.log(leadBody('k')); console.log(leadBody('n'));")
    out = subprocess.run([shutil.which("node"), "-e", code], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    unknown, known = out.splitlines()
    assert '"t":"<unknown>"' in unknown and '"t":"7"' in known


def test_cache_breaks_say_how_many_requests_could_not_be_read():
    f = session(meta(), turn(), count(info={"last_token_usage": times(30)}),
                count(info={"last_token_usage": FORMS["input renamed"]}))
    got = leadcost.cache_breaks(paths(), "codex", f)
    assert got["unread_requests"] == 1 and "form this ccx does not know" in got["note"]
    f = session(meta(), turn(), count(info={"last_token_usage": times(30)}), count(info=None))
    assert "unread_requests" not in leadcost.cache_breaks(paths(), "codex", f)
    zero = {k: 0 for k in times(1)}
    f = session(meta(), turn(), count(info={"total_token_usage": zero}),
                *(count(info={"total_token_usage": times(n), "latest_token_usage": times(60)}) for n in (60, 120)))
    assert leadcost.cache_breaks(paths(), "codex", f)["unread_requests"] == 2
    f = session(meta(), turn(), count(info={"total_token_usage": zero}),
                *[count(info={"total_token_usage": times(60), "latest_token_usage": times(60)})] * 2)       # one line, twice
    assert leadcost.cache_breaks(paths(), "codex", f)["unread_requests"] == 1
    for form in (count(FORMS["output renamed"]), count(usage_info={"total_token_usage": times(60)})):
        f = session(meta(), turn(), form, form)
        assert leadcost.cache_breaks(paths(), "codex", f)["unread_requests"] == 1


GOOD_LIMITS = {"primary": {"used_percent": 12.0, "window_minutes": 300, "resets_at": 2_000_000_000}, "secondary": None}


@pytest.mark.parametrize("limits", [
    {"five_hour": GOOD_LIMITS["primary"], "weekly": None}, [GOOD_LIMITS["primary"]],
    {"primary": {"percent": 12.0, "window_minutes": 300}}, {"primary": {"used_percent": "12"}}],
    ids=["windows renamed", "a list", "percent renamed", "percent a string"])
def test_quota_that_cannot_be_read_is_counted_as_damaged(limits):
    session(meta(), count(info=None, rate_limits=GOOD_LIMITS), count(info=None, rate_limits=limits))
    source = quota._Source()
    assert [r["used"] for r in quota.codex_readings(p=Paths(paths().hub), _source=source)] == [0.12]
    assert source.bad_lines == 1
    rd = ui.Reader(paths())
    assert len(quotaview._codex_rates(rd)) == 1 and rd.codex_source["bad_lines"] == 1


def test_a_plan_without_quota_windows_is_not_damaged():
    session(meta(), count(info=None, rate_limits={"primary": None, "secondary": None, "credits": {"unlimited": True}}))
    source = quota._Source()
    assert quota.codex_readings(p=paths(), _source=source) == [] and source.bad_lines == 0


# ------------------------------------------------------------------ the words are written in one place
WORDS = ("total_token_usage", "last_token_usage", "token_count", "token_usage_record", "turn.completed", "turn.failed",
         "turn_context", "rate_limits")
# file under ccx/ -> (words still spelled there, why). Only ever shorter: a new reader asks codex_log.
STILL_SPELLED: dict[str, tuple[set[str], str]] = {}


def spelled(f: Path) -> set[str]:
    """WORDS in the strings of a module's code (not its comments and docstrings)."""
    tree = ast.parse(f.read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.body and isinstance(n.body[0], ast.Expr)}
    found = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)) and id(n) not in docs:
            text = n.value if isinstance(n.value, str) else n.value.decode("latin-1")
            found |= {w for w in WORDS if w in text}
    return found


def test_codex_usage_words_are_spelled_in_one_module():
    one = ROOT / "ccx" / "agents" / "codex_log.py"
    got = {f.relative_to(ROOT / "ccx").as_posix(): words for f in sorted((ROOT / "ccx").rglob("*.py"))
           if f != one and (words := spelled(f))}
    assert got == {name: words for name, (words, _) in STILL_SPELLED.items()}, (
        "Codex's usage words belong in ccx/agents/codex_log.py: ask it, or shorten STILL_SPELLED when a file is done")
    assert spelled(one) == set(WORDS)                 # the scan does see them
