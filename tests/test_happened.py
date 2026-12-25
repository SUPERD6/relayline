"""Who did what and when in one job, in events.jsonl and in `ccx show RUN --full` (ccx/happened.py). Whole runs with a fake
sub-agent, and records written by hand for what is hard to bring about."""
import contextlib
import copy
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import events, happened, lead, ledger, oslock, recover, stop, ui, verdicts, workbench_actions  # noqa: E402
from ccx.commands import records  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_accept_run import proj  # noqa: E402,F401

TRY = {"agent": "codex", "model": "m", "effort": "low", "ok": True, "kind": "ok", "seconds": 2.0}
GOOD, BAD = ({"passed": x, "seconds": 1.0, "cmd": "secret --token abc"} for x in (True, False))


def rows(run_dir, *kinds):
    return [r for r in events.read(run_dir)[0] if not kinds or r["kind"] in kinds]


def told(run_dir, *kinds):
    """[(kind, who, data without the time)]"""
    return [(r["kind"], r["who"], {k: v for k, v in r["data"].items() if k != "ts"}) for r in rows(run_dir, *kinds)]


@pytest.fixture
def run(tmp_path):
    d = tmp_path / "runs" / "20260101-000000-aaaa"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def rec(run):
    r = {"run_id": run.name, "ts": 1.0, "task_id": run.name, "mode": "write", "state": "running", "ok": False, "kind": None,
         "attempts": [], "started_by": {"pid": 1, "who": "line"}}
    ledger.write_record(run, r)
    return r


def test_a_line_for_each_thing_and_none_twice(run, rec):
    ledger.write_record(run, rec)
    rec["attempts"].append(dict(TRY))
    ledger.write_record(run, rec)
    rec["attempts"][0]["kind"] = "check_failed"                     # known only after the check
    rec["checks"] = [BAD]
    ledger.write_record(run, rec)
    rec["attempts"].append({**TRY, "agent": "claude"})
    rec["checks"] = [BAD, GOOD]
    rec["check"] = GOOD
    ledger.write_record(run, rec)
    rec["review"] = {"verdict": "issues", "by": "claude:opus:high", "run_id": "r", "issues": ["what it said", "more"], "summary": "words"}
    rec.update(state="finished", ok=True, kind="ok", result={"summary": "an answer"})
    for _ in range(3):
        ledger.write_record(run, rec)
    a = {"n": 1, "agent": "codex", "model": "m", "effort": "low", "ok": True, "seconds": 2.0}
    assert told(run) == [
        ("start", "line", {"mode": "write"}),
        ("attempt", "ccx", {**a, "kind": "ok"}), ("attempt", "ccx", {**a, "kind": "check_failed"}),
        ("check", "ccx", {"n": 1, "passed": False, "seconds": 1.0}),
        ("attempt", "ccx", {**a, "n": 2, "agent": "claude", "kind": "ok"}),
        ("check", "ccx", {"n": 2, "passed": True, "seconds": 1.0}),
        ("review", "ccx", {"run": "r", "verdict": "issues", "by": "claude:opus:high", "issues": 2}),
        ("end", "ccx", {"state": "finished", "ok": True, "kind": "ok"})]
    text = (run / events.NAME).read_text(encoding="utf-8")
    assert not any(x in text for x in ("secret", "what it said", "words", "an answer"))
    assert happened.missing(rows(run), happened.facts(run, rec)) == [] and events.trouble(run) is None


def test_a_review_that_comes_later_is_a_line_of_its_own(run, rec):
    for review in ({"verdict": "not-run", "owed": True, "error": "not reviewed yet: x"},
                   {"verdict": "not-run", "owed": True, "error": "not reviewed yet: y"},
                   {"verdict": "pass", "by": "claude", "late": True}):
        ledger.write_record(run, {**rec, "review": review})
    assert [x for _, x in happened.lines(run, None) if "review" in x] == ["not reviewed yet", "reviewed later by claude: pass"]


def test_what_a_late_review_finds_is_no_second_end(run, rec):
    rec.update(state="finished", ok=True, kind="ok", review={"verdict": "not-run", "owed": True})
    ledger.write_record(run, rec)
    rec.update(kind="review_issues", review={"verdict": "issues", "by": "claude", "issues": ["x"], "late": True})
    ledger.write_record(run, rec)
    assert told(run, "end") == [("end", "ccx", {"state": "finished", "ok": True, "kind": "ok"})]
    said = [x for _, x in happened.lines(run, rec)]
    assert "reviewed later by claude: issues, 1 found" in said and not any("review_issues" in x for x in said)


@pytest.mark.parametrize("review, words", [
    ({"verdict": "pass", "by": "codex", "independent": True}, "reviewed by codex: pass"),
    ({"verdict": "pass", "by": "a + b", "independent": False, "mutual": True}, "reviewed by each other: a + b"),
    ({"verdict": "pass", "by": "codex", "independent": False}, "reviewed by codex: pass (not independent: counts as not reviewed)"),
    ({"verdict": "pass", "by": "codex", "issues": ["x"]}, "reviewed by codex: pass (it lists problems: not counted as passed), 1 found"),
    ({"verdict": "not-run", "error": "x"}, "not reviewed"),
    ({"verdict": "skipped", "reason": "x"}, "not reviewed: the settings let it go without")])
def test_a_review_reads_as_it_does_everywhere(run, rec, review, words):
    ledger.write_record(run, {**rec, "review": review})
    assert [x for _, x in happened.lines(run, None) if "review" in x] == [words]


def test_the_second_yes_is_a_line_of_its_own(run, rec):
    rec.update(state="finished", verdict={"ok": True, "soft": True, "ts": 5.0, "who": "ccx"})
    ledger.write_record(run, rec)
    for ts, who in ((6.0, {"who": "ai", "by": "claude"}), (7.0, {"who": "page"})):
        rec["verdict"] = {"ok": True, "note": "private words", "ts": ts, **who}
        ledger.write_record(run, rec)
    assert told(run, "verdict") == [("verdict", "ccx", {"ok": True, "soft": True}), ("verdict", "ai", {"ok": True, "by": "claude"}),
                                    ("verdict", "page", {"ok": True})]
    late = copy.deepcopy(rec)
    del late["verdict"]                                             # an older copy written over it takes nothing back
    ledger.write_record(run, late)
    assert len(rows(run, "verdict")) == 3 and "private" not in (run / events.NAME).read_text(encoding="utf-8")


def test_the_check_that_counts_when_it_is_none_of_the_list(run, rec):
    rec.update(attempts=[dict(TRY)], checks=[GOOD], check={"passed": False, "reason": "namecheck"})
    ledger.write_record(run, rec)
    assert told(run, "check")[1:] == [("check", "ccx", {"passed": False, "counts": True})]
    rec["checks_of"] = "another run"                                # merge.finish puts the last run's checks into the first one's
    rec["checks"] = [GOOD, BAD, GOOD]
    ledger.write_record(run, rec)
    assert len(rows(run, "check")) == 2


def test_nothing_is_made_up_for_a_run_of_an_older_ccx(run):
    old = {"run_id": run.name, "mode": "write", "state": "finished", "ok": True, "attempts": [TRY], "started_by": {"pid": 1},
           "verdict": {"ok": True, "ts": 5.0, "who": "line"}, "cwd": str(run.parent / "worktrees" / "x")}
    ledger.write_record(run, old)
    happened.note(run, old, "undo", {"piece": "p"}, {"who": "line"})
    assert not (run / events.NAME).exists()                         # notin.waits: would bring it up again


def test_what_could_not_be_written_is_made_up_for_with_who_it_was(run, rec, monkeypatch, capsys):
    rec.update(attempts=[dict(TRY)], state="finished", ok=True, kind="ok", verdict={"ok": True, "ts": 5.0, "who": "page"})
    monkeypatch.setattr(events, "add", lambda *a, **kw: (_ for _ in ()).throw(OSError(28, "no space")))
    for _ in range(3):
        ledger.write_record(run, rec)
    assert capsys.readouterr().err.count("could not be written down") == 1 and len(rows(run)) == 1
    shown = [what for _, what in happened.lines(run, rec)]
    assert "judged right by you, on the page (from its record: it was not written down when it happened)" in shown
    monkeypatch.undo()
    monkeypatch.setattr(lead, "caused_by", lambda: "ai")            # whoever writes the record next is not the one who said yes
    ledger.write_record(run, rec)
    assert told(run, "verdict") == [("verdict", "page", {"ok": True})]
    assert not any("from its record" in what for _, what in happened.lines(run, rec))


def test_the_first_line_too_can_come_late(run, rec):
    (run / events.NAME).unlink()
    rec["attempts"] = [dict(TRY)]
    ledger.write_record(run, rec)
    assert [r["kind"] for r in rows(run)] == ["start", "attempt"]


def test_a_busy_file_costs_no_time(run, rec):
    held = oslock.take(run / "events.lock", 5, lambda: oslock.Busy("x"))
    rec.update(state="finished")
    try:
        t = time.monotonic()
        ledger.write_record(run, rec)
        assert time.monotonic() - t < 1.2 and happened.WAIT < 0.5   # the caller may hold the lock of the queue
    finally:
        oslock.let_go(held)
    assert json.loads((run / "run.json").read_text(encoding="utf-8"))["state"] == "finished" and not rows(run, "end")


def test_two_that_write_the_same_record_add_it_once(run, rec):
    rec.update(attempts=[dict(TRY)] * 5, state="finished")
    go = threading.Barrier(6)

    def write():
        go.wait()
        happened.keep(run, lambda: rec)
    all_ = [threading.Thread(target=write) for _ in range(6)]
    [t.start() for t in all_]
    [t.join() for t in all_]
    happened.keep(run, lambda: rec)
    assert [r["kind"] for r in rows(run)] == ["start", *["attempt"] * 5, "end"]


def test_an_older_copy_of_the_record_adds_nothing(run, rec):
    """`ccx stop` read the record, and before it could write here the run wrote a newer one."""
    old = {**rec, "attempts": [dict(TRY)]}
    new = {**rec, "attempts": [{**TRY, "kind": "check_failed"}]}
    seen = [old]

    def look():
        try:
            return seen[-1]
        finally:
            if len(seen) == 1:
                seen.append(new)
                ledger.write_record(run, new)
    happened.keep(run, look)
    assert [x["kind"] for _, _, x in told(run, "attempt")] == ["check_failed"]


@pytest.mark.parametrize("bad", [
    {"attempts": "x"}, {"attempts": [None, 3]}, {"checks": {"a": 1}}, {"check": []}, {"review": "pass"}, {"verdict": True},
    {"verdict": {"ok": True, "ts": "soon", "who": ["line"]}, "dismissed": {"ts": 3}},
    {"ts": float("nan"), "mode": "\ud800", "parent_run": {"x": 1}}, {"started_by": {"who": "me"}}, {"state": ["x"]}])
def test_a_damaged_record_never_stops_the_run(run, rec, bad, capsys):
    happened.keep(run, lambda: {**rec, **bad})
    happened.keep(run, lambda: {**rec, **bad})
    happened.lines(run, {**rec, **bad})
    assert len({json.dumps([r["kind"], r["who"], r["data"]]) for r in rows(run)}) == len(rows(run))


def test_a_newer_file_is_left_alone(run, rec):
    f = run / events.NAME
    f.write_text(f.read_text(encoding="utf-8").replace('"fmt":1', '"fmt":2', 1), encoding="utf-8", newline="")
    was = f.read_bytes()
    rec["state"] = "finished"
    ledger.write_record(run, rec)
    assert f.read_bytes() == was


def test_who_asked_for_the_stop(run, rec, monkeypatch):
    monkeypatch.setattr(lead, "caused_by", lambda: "line")
    stop._request(run, "here")
    ledger.write_record(run, rec)
    assert told(run, "stop") == [("stop", "line", {})]
    monkeypatch.setattr(lead, "caused_by", lambda: "page")
    stop._request(run, "here")                                      # the run wrote nothing in between
    assert told(run, "stop") == [("stop", "line", {}), ("stop", "page", {})]
    (run / "stop.request").write_text("", encoding="utf-8")         # of an older ccx, or cut short
    ledger.write_record(run, rec)
    assert told(run, "stop")[-1] == ("stop", "unknown", {})


def test_given_up(run, rec, tmp_path, monkeypatch):
    monkeypatch.setattr(lead, "caused_by", lambda: "line")
    p = Paths(tmp_path)
    d = p.runs / run.name
    d.mkdir(parents=True)
    ledger.write_record(d, rec)
    assert stop._abandon(p, run.name)["status"] == "abandoned"
    assert told(d, "stop", "end") == [("end", "ccx", {"state": "abandoned", "ok": False, "kind": "abandoned"}), ("stop", "line", {"abandoned": True})]


@pytest.mark.parametrize("how", ["busy", "closed by itself"])
def test_not_given_up_after_all(run, rec, tmp_path, monkeypatch, how):
    def close_dead(*a, **kw):
        if how == "busy":
            raise RuntimeError("Cannot abandon")
    p = Paths(tmp_path)
    d = p.runs / run.name
    d.mkdir(parents=True)
    ledger.write_record(d, rec)
    monkeypatch.setattr(recover, "close_dead", close_dead)
    with contextlib.suppress(RuntimeError):
        stop._abandon(p, run.name)
    assert not rows(d, "stop")


def test_who_is_behind_it(monkeypatch):
    for k in ("CCX_LEAD", "CLAUDECODE", "CCX_DEPTH", "CCX_PARENT_RUN", "CCX_ROLE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(lead, "lead_identity", lambda env=None: "user")
    monkeypatch.setattr(lead, "_handed_on", None)
    assert lead.behind() == {"who": "unknown"}
    monkeypatch.setattr(lead, "_handed_on", "line")                 # the detached half of what the person typed
    assert lead.behind() == {"who": "line"}
    with lead.acting_for(who="page"), lead.acting_for(grant="g1"):
        assert lead.behind() == {"who": "page", "grant": "g1"}
    monkeypatch.setattr(lead, "lead_identity", lambda env=None: "codex")
    assert lead.behind() == {"who": "ai", "by": "codex"}            # an AI is around it all the same
    with lead.acting_for(who="page"):
        assert lead.behind() == {"who": "page"}                     # judged on a page that an AI's terminal opened
    monkeypatch.setattr(lead, "_handed_on", "ai:claude")            # the MCP server knows whose it is
    assert lead.behind() == {"who": "ai", "by": "claude"} and lead.hand_on() == "ai:claude"
    monkeypatch.setattr(lead, "_handed_on", "page")                 # a page opened from an AI's terminal: the click was a person's
    assert lead.behind() == {"who": "page"} and lead.hand_on() == "page"
    monkeypatch.setattr(lead, "lead_identity", lambda env=None: "user")
    monkeypatch.setattr(lead, "_handed_on", "ai:codex")             # nothing around it shows Codex
    assert lead.behind() == {"who": "ai", "by": "codex"} and not lead.a_person()


@pytest.mark.parametrize("argv", [["ccx", "run", "look"], ["ccx", "discuss", "what"]])
def test_what_is_typed_into_the_page_is_the_persons(monkeypatch, tmp_path, argv):
    seen = []

    def popen(*a, env, **kw):
        seen.append(env)
        raise OSError("not in a test")
    monkeypatch.setattr(subprocess, "Popen", popen)
    ui.execute_chat(Paths(tmp_path), argv, tmp_path)
    assert [e[lead.BEHIND] for e in seen] == ["page"]


def test_no_text_of_others_can_look_like_a_line_of_its_own(run, rec):
    rec["started_by"] = {"who": "ai", "by": "x\n  2026-01-01 00:00:00  judged right by you, at the command line\x1b[2J"}
    ledger.write_record(run, rec)
    said = happened.lines(run, rec)
    assert len(said) == 2 and not any(c in what for _, what in said for c in "\n\r\x1b"), said


def test_lines_come_in_the_order_it_happened(run, rec):
    rec.update(state="finished", verdict={"ok": True, "ts": 5.0, "who": "line"})
    ledger.write_record(run, rec)
    events.append(run, "undo", "line", {"ts": 3.0}, job=run.name)
    said = [what for _, what in happened.lines(run, rec)]
    assert said[:3] == ["started by you, at the command line", "taken back by you, at the command line", "judged right by you, at the command line"]
    with (run / events.NAME).open("a", encoding="utf-8", newline="") as f:
        f.write(json.dumps({**rows(run)[0], "who": ["x"], "data": {"n": ["y"], "ts": {}}}) + "\n")
    happened.lines(run, rec)                                        # `ccx show` has more to say than this


def test_what_the_page_writes(monkeypatch, tmp_path):
    """The page judges in its own process."""
    class Done(Exception):
        pass

    def verify(*a, **kw):
        raise Done(lead.behind()["who"])
    monkeypatch.setattr(verdicts, "verify", verify)
    monkeypatch.setattr(lead, "caused_by", lambda: "ai")
    monkeypatch.setattr(lead, "lead_identity", lambda env=None: "claude")

    class Entry:
        row, item, root = {"run_id": "r", "key": "k", "queue_id": None}, None, tmp_path

    class Page:
        p = None
    with pytest.raises(Done, match="page"):
        workbench_actions.Clerk._verdict(Page(), Entry(), {"action": "accept", "text": "", "reason": ""})


# ---- whole runs ----

@pytest.fixture
def ai(proj):  # noqa: F811
    """The commands are typed by Claude Code."""
    proj.env.update(CLAUDECODE="1", CCX_LEAD_VIEW="full")
    return proj


def story(proj, run):
    out = proj.ccx("show", run, "--full").stdout
    return [x.strip().split("  ", 1)[-1] for x in out[out.index("what happened:"):].splitlines()[1:]]


def test_a_job_from_its_start_to_the_undo(ai):
    proj = ai
    one = proj.give("open('a.txt','w').write('two')", "change a, the password is hunter2", "--force", "--check", f'"{sys.executable}" -c 1')["run_id"]
    two = proj.give("open('b.txt','w').write('b')", "and b", after=one)["run_id"]
    proj.accept(two)
    proj.undo(two)
    said = story(proj, one)
    assert said == story(proj, two), "the whole job, whichever run of it is asked for"
    who = "an AI (claude)"
    at = [next((i for i, x in enumerate(said) if x.startswith(w)), None) for w in (
        one, f"started by {who}", "attempt 1 by codex", "check 1: passed", "ended: finished", two, f"judged right by {who}",
        f"put into the project into work by {who}", f"taken back by {who}")]
    assert None not in at and at == sorted(at), said
    assert f"started by {who}, going on from {one}" in said
    for r in (one, two):
        text = (proj.runs / r / events.NAME).read_text(encoding="utf-8")
        assert "hunter2" not in text and "change a" not in text
        assert len(rows(proj.runs / r, "start")) == len(rows(proj.runs / r, "end")) == 1


def test_a_record_that_cannot_be_read(proj):  # noqa: F811
    run = proj.give("open('a.txt','w').write('two')", "change a")["run_id"]
    for bad in "{", "[]", "null":
        (proj.runs / run / "run.json").write_text(bad, encoding="utf-8")
        r = proj.ccx("show", run)
        out = json.loads(r.stdout)
        assert (r.returncode, out["ok"]) == (3, False) and "attempt 1 by codex" in str(out["what_happened"]), r.stdout + r.stderr


def test_one_of_the_job_whose_record_cannot_be_read(proj):  # noqa: F811
    ids = [proj.give("open('a.txt','w').write('two')", "change a", "--force")["run_id"]]
    for name in "bcd":
        ids.append(proj.give(f"open('{name}.txt','w').write('b')", f"and {name}", after=ids[-1])["run_id"])
    proj.give("open('z.txt','w').write('z')", "something else", "--force")
    for n in 1, 2:
        (proj.runs / ids[n] / "run.json").write_text("{", encoding="utf-8")
    for asked in ids[0], ids[3]:                                    # from before them and from after
        said = story(proj, asked)
        assert [x for x in said if x in ids] == ids and sum("cannot be read" in x for x in said) == 2, said
        assert sum(x.startswith("attempt 1 by codex") for x in said) == 4, said


def test_a_damaged_record_of_the_same_second_keeps_its_place(proj):  # noqa: F811
    ids = [f"20260101-000000-{x}000" for x in "abc"]
    for i, before in zip(ids, (None, *ids)):
        (proj.runs / i).mkdir(parents=True)
        (proj.runs / i / "run.json").write_text(json.dumps({"run_id": i, "task_id": ids[0], "ts": 5.0, "resumed_from": before, "state": "finished",
                                                            "cwd": str(proj.work)}), encoding="utf-8")
        events.append(proj.runs / i, "start", "ai", {"after": before} if before else {}, job=ids[0])
    (proj.runs / ids[1] / "run.json").write_text("{", encoding="utf-8")
    p = Paths(proj.hub)
    said = [x.strip() for x in records._happened(p, ledger.read_record(proj.runs / ids[2] / "run.json"))]
    assert [x for x in said if x in ids] == ids, said


def test_a_fix_round_and_its_review_are_not_said_to_be_the_persons(ai):
    proj = ai
    proj.env["FAKE_REVIEW"] = "issues,pass"
    rec, r = proj.run_it("open('a.txt','a').write('x')", "run", "--to", "codex", "--mode", "write", "--worktree", "--no-escalate",
                         "--review", "on", "--force", "change a")
    by = {d.name: (told(d, "start"), ledger.read_record(d / "run.json")) for d in proj.runs.iterdir()}
    who = sorted((x["caller"], bool(x.get("review_round")), s[0][1]) for s, x in by.values())
    assert who[-1] == ("claude", True, "ccx") and who[-2] == ("claude", False, "ai"), (who, r.stdout, r.stderr)
    assert {w for c, _, w in who if c == "ccx-review"} == {"ccx"}
    first = next(d for d in proj.runs.iterdir() if not by[d.name][1].get("review_round") and by[d.name][1]["caller"] == "claude")
    assert told(first, "review")[-1][2]["verdict"] == "issues"


def test_a_page_command_that_detaches_is_the_pages(proj):  # noqa: F811
    proj.env[lead.BEHIND] = "page"
    r = proj.ccx("run", "--to", "codex", "--mode", "read", "--no-escalate", "--bg", "--wait", "60", "look")
    run = json.loads(r.stdout)["run_id"]
    assert told(proj.runs / run, "start")[0][1] == "page", r.stdout + r.stderr


def test_stopped_before_it_began(ai):
    proj, p = ai, Paths(ai.hub)
    run = ledger.new_run_id(p)
    proj.ccx("stop", run)
    proj.ccx("stop", run, env={lead.BEHIND: "page"})                # the second one does not hide the first
    r = proj.ccx("run", "--to", "codex", "--mode", "read", "--no-escalate", "--force", "look", env={"CCX_RUN_ID": run})
    said = told(p.runs / run, "start", "stop", "end")
    assert [x[:2] for x in said] == [("start", "ai"), ("stop", "ai"), ("end", "ccx")], (said, r.stdout, r.stderr)


@pytest.mark.parametrize("bad", ["{", "[" * 100_000], ids=["cut off", "nested"])
def test_a_damaged_record_of_the_job_hides_no_other(proj, bad):  # noqa: F811
    ids = [proj.give("open('a.txt','w').write('two')", "change a", "--force")["run_id"]]
    for name in "bcd":
        ids.append(proj.give(f"open('{name}.txt','w').write('b')", f"and {name}", after=ids[-1])["run_id"])
    (proj.runs / ids[2] / "run.json").write_text(bad, encoding="utf-8")
    (proj.runs / ids[1] / "events.jsonl").unlink()                  # written by an older ccx: its record says where it came from
    for asked in ids[0], ids[3]:
        assert [x for x in story(proj, asked) if x in ids] == ids


def test_a_leg_that_carried_the_conversation_on_is_told_whichever_record_is_damaged(tmp_path):
    """The leg's row says which conversation it took over, and the rows which run was the last in it."""
    p = Paths(tmp_path / "hub")
    ids = [f"20260101-12000{n}-aaaa" for n in range(3)]
    for n, rid in enumerate(ids):
        (p.runs / rid).mkdir(parents=True)
        rec = {"run_id": rid, "ts": 1000.0 + n, "attempts": [], "state": "finished", "sessions": ["s" if n < 2 else "t"],
               **({"resumed_from": ids[0], "resume_chain": 1} if n == 1 else {}), **({"route": {"carried_on": {"session": "s"}}} if n == 2 else {}),
               "started_by": {"who": "line"}}
        ledger.write_record(p.runs / rid, rec)
        p.ledger.parent.mkdir(parents=True, exist_ok=True)
        with p.ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps({**rec, **({"carried_on": "s"} if n == 2 else {})}) + "\n")
    whole = {rid: ledger.load_run(p, rid) for rid in ids}
    for damaged in ids:
        (p.runs / damaged / "run.json").write_text("{", encoding="utf-8")
        for asked in ids:
            if asked != damaged:
                said = [x.strip() for x in records._happened(p, whole[asked])]
                assert [x for x in said if x in ids] == ids and sum("cannot be read" in x for x in said) == 1, (damaged, asked, said)
        (p.runs / damaged / "run.json").write_text(json.dumps(whole[damaged]), encoding="utf-8")
    with p.ledger.open("a", encoding="utf-8") as f:                 # an odd old row: the run that was asked for is still told
        f.write(json.dumps({"run_id": "20250101-000000-aaaa", "sessions": 5}) + "\n")
    assert f"  {ids[2]}" in records._happened(p, whole[ids[2]])
