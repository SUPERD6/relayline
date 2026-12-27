"""#867: a run that finished but had a `ccx stop` requested near its end says so in the receipt (hint and the Next
line), and `ccx stop` after a passed check says the same "look at the result first" as the receipt, before its
unchanged `resume` command. Display only: ok / kind / state / headline stay as they were. Fake data, no CLI."""
import copy
import json
import time

from test_stop import StopEnv

from ccx import ledger, leadview
from ccx.receipt import compact, human_summary, stop_note
from ccx.stop import stopped_hint
from ccx.stop import stop

RID = "20261202-000000-867a"
CHECK_OK = {"cmd": "pytest -q", "passed": True, "exit": 0}


def finished(check=None, review=None, **extra):
    rec = {"run_id": RID, "to": "codex", "tier": "T1", "ok": True, "state": "finished", "stop_requested": True,
           "cwd": "", "attempts": [{"model": "gpt-x", "effort": "low", "ae_usd": 0.0025}],
           "result": {"status": "done", "summary": "did it"}, **extra}
    if check is not None:
        rec["check"] = check
    if review is not None:
        rec["review"] = review
    return rec


def test_late_stop_without_review_says_so_in_hint_and_next():
    rec = finished(review_skip={"stopped": "not run: `ccx stop` was requested before it began"})
    res = compact(rec)
    for part in ("a ccx stop was requested near the end", "no independent review, no fix round",
                 f"ccx show {RID}"):
        assert part in res["hint"], res["hint"]
    assert "--full" not in res["hint"]
    nxt = human_summary(rec, res)[2]
    assert nxt.startswith("Next: look at the result, then record your verdict") and "ccx stop was requested" in nxt


def test_late_stop_after_a_review_that_had_finished():
    res = compact(finished(CHECK_OK, review={"verdict": "pass"}))
    assert "the review had already said pass; no fix round was started" in res["hint"]
    issues = compact(finished(CHECK_OK, review={"verdict": "issues"}, kind="review_issues", ok=False))
    assert "the review had already said issues; its issues were not sent to a fix round" in issues["hint"]


def test_ok_kind_state_status_and_headline_are_untouched():
    rec = finished(CHECK_OK, review={"verdict": "pass"})
    plain = {k: v for k, v in rec.items() if k != "stop_requested"}
    before = copy.deepcopy(rec)
    res, base = compact(rec), compact(plain)
    assert rec == before                                          # the display does not change the record
    for key in ("ok", "kind", "status", "reported_status"):
        assert res.get(key) == base.get(key), key
    assert leadview.record_headline(rec) == leadview.record_headline(plain)
    assert (res["ok"], res.get("kind")) == (True, None)


def test_a_run_without_a_stop_and_a_user_stopped_run_keep_their_text():
    plain = finished(CHECK_OK, review={"verdict": "pass"})
    del plain["stop_requested"]
    assert "hint" not in compact(plain) and stop_note(plain) == ""
    assert human_summary(plain, compact(plain))[2] == (
        f"Next: look at the result, then record your verdict: ccx verify {RID} --ok 1   (wrong: --ok 0)")
    stopped = finished(CHECK_OK, ok=False, kind="user_stopped", state="stopped")
    assert stop_note(stopped) == ""
    assert compact(stopped)["hint"] == stopped_hint(stopped)      # not repeated


def test_other_finished_failures_do_not_get_the_note():
    # timeout / quota / check_failed / blocked end with state finished too; their own hint stands, a "the work had
    # finished" sentence would contradict it
    for kind in ("timeout", "quota", "check_failed", "blocked"):
        rec = finished(CHECK_OK, ok=False, kind=kind)
        assert stop_note(rec) == "", kind
        assert "stop was requested near the end" not in (compact(rec).get("hint") or ""), kind
    blocked = finished(ok=False)
    blocked["result"]["status"] = "blocked"
    assert stop_note(blocked) == ""


class TestStopAfterAPassedCheck(StopEnv):
    def dead_run(self, check, session="sess-1"):
        d = self.run_dir(RID)
        d.mkdir(parents=True, exist_ok=True)
        rec = {"run_id": RID, "to": "codex", "attempts": [], "ts": time.time(), "state": "running", "ccx_pid": 2147483000,
               "cwd": str(self.work), "session_id": session, "result": {"status": "done"}}
        if check is not None:
            rec["check"] = check
        ledger.write_record(d, rec)

    def stop_out(self):
        from ccx.config import Paths
        return stop(Paths(self.hub), RID)

    def test_passed_check_gets_the_receipts_sentence_before_resume_and_resume_stays(self):
        self.dead_run(CHECK_OK)
        out = self.stop_out()
        assert (out["stopped"], out["state"], out["kind"]) == (True, "stopped", "user_stopped")
        assert out["resume"] == f"ccx resume {RID}"                 # the key stays: JSON readers may use it
        assert out["why"] == stopped_hint(self.record(RID)) and "look at the result first" in out["why"]
        assert list(out).index("why") < list(out).index("resume")   # a person reads the sentence first

    def test_no_check_or_a_failed_check_is_exactly_as_before(self):
        for check in (None, {"cmd": "x", "passed": False, "exit": 3}):
            self.dead_run(check)
            out = self.stop_out()
            assert out["resume"] == f"ccx resume {RID}" and "why" not in out, out
            import shutil
            shutil.rmtree(self.run_dir(RID))
            ledger_file = self.hub / "ccx" / "ledger.jsonl"
            if ledger_file.exists():
                ledger_file.unlink()

    def test_no_session_means_no_resume_as_before(self):
        self.dead_run(CHECK_OK, session=None)
        out = self.stop_out()
        assert "resume" not in out and "why" not in out
        json.dumps(out)
