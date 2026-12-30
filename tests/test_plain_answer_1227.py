"""#2177: only a module's clean last turn may supply a plain, unverified answer."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import assessment, latereview, leadview, ledger, modules, owed, receipt, review, verdicts, ways, wholejob
from ccx.agents import acp, antigravity, declared
from ccx.cliparts import read_back
from ccx.config import Paths
from test_ccx import FAKES
from test_modules import plugin, put
from test_queue_pipeline import QEnv


def event(name, **fields):
    return json.dumps({"type": "acp." + name, **fields}) + "\n"


def reply(text, *, rc=0, before="", parse=None, stop="end_turn", **fields):
    if parse is None:
        agent = modules.check(plugin(error_marks=["Service failure"]), "demo", set(), "0.8.2")
        parse = declared.adapter(agent).parse
    stream = event("session", session_id="s") + before + event("result", text=text, stop_reason=stop, **fields)
    return read_back(parse, stream, "", rc)


def test_plain_answer_is_not_a_review_or_a_builtin_result():
    text = "REVIEW: pass"
    assert not reply(text, parse=antigravity.ADAPTER.parse).ok
    oc = reply(text)
    assert oc.ok and oc.result["summary"] == text
    assert review.verdict(oc.result)["verdict"] != "pass"


@pytest.mark.parametrize("text", ["[p1] done: A\n[p2] done: B", "[p1] done", "[#1] partial: missing A",
                                  "[module-2] failed: missing B"])
def test_bare_piece_lines_are_plain_text_only_for_modules(text):
    assert not reply(text, parse=antigravity.ADAPTER.parse).ok
    oc = reply(text)
    assert oc.ok and oc.plain_reply and oc.result["summary"] == text and oc.result["status"] == "partial"


@pytest.mark.parametrize("text", ["", "  \n", "{}", '{"status": "done"}', '{"status":', "[]",
                                  "[1]", "[1, 2", '["p1"] done: A', '["[p1] done: A"]', "[[p1] done: A]",
                                  "[ ] done: A", "[1, 2] done: A", '["api v2"] done: A', "[ui:nav] done: {broken",
                                  "[p1] doneish: A", "[p1] done: {broken", "[p1] error: failed", "[p1] done,",
                                  "[p1] done: A\nTraceback (most recent call last):", "[p1] done: A\nError: offline",
                                  "broken: {bad}", "Service failure: try again", "Error: failed to start",
                                  "Traceback (most recent call last):\nRuntimeError: failed", "RuntimeError: offline",
                                  "429 Too many requests", "```json\nnot valid\n```"])
def test_not_plain(text):
    assert not reply(text).ok


@pytest.mark.parametrize("opts", [dict(rc=1), dict(stop="cancelled"), dict(stop="max_tokens"),
                                  dict(error="offline", kind="rpc"), dict(before=event("denied", tool="write")),
                                  dict(denied=1), dict(kind="timeout")])
def test_no_recovery_from_failure(opts):
    assert not reply("It looks fine.", **opts).ok


def test_structured_reports_keep_their_own_status_and_receipt():
    report = dict(status="partial", summary="Not finished", files_changed=[], commands_run=[],
                  verification="not-run", open_questions=[], next_step="", task_id="a", dispatch_id="b")
    oc = reply(json.dumps(report))
    assert oc.ok and oc.result == report and not oc.plain_reply
    assert verdicts.how_it_ended({"ok": True, "result": oc.result}) == ("blocked", "partial")
    short = reply('{"status": "done", "summary": "All done", "model": "m1"}')        # what is missing or added is no reason to lose it
    assert short.ok and short.result["summary"] == "All done" and not short.plain_reply
    null = reply(json.dumps({**report, "next_step": None, "commands_run": None}))
    assert null.ok and "next_step" not in null.result
    for wrong in (dict(status="ok"), dict(summary=3), dict(files_changed="x"), dict(open_questions=[None])):
        assert not reply(json.dumps({**report, **wrong})).ok


def test_a_question_after_it_keeps_apart_whose_answer_was_plain():
    plain = {"ok": True, "kind": "ok", "mode": "read", "plain_reply": True, "result": {"status": "partial", "summary": "42"}}
    asked = {**plain, "plain_reply": None, "result": {"status": "done", "summary": "yes"}}
    for later, work, want in ((plain, {"status": "partial"}, ("blocked", "partial")), (plain, {"status": "done"}, ("unverified", None)),
                              (asked, None, ("unverified", None))):
        before = {**plain, "mode": "write"} if work is None else {"ok": True, "kind": "ok", "mode": "read", "result": work}
        assert verdicts.how_it_ended(wholejob.carried(later, before)) == want


class TestPlain(QEnv):
    def setUp(self):
        super().setUp()
        self.env.update(CCX_DEMO_BIN=str(FAKES / "fake_acp.py"), FAKE_STATUS_ANTIGRAVITY="plain")
        put(self.hub / "modules")
        self.j("config", "set", "modules.on", "demo")

    def test_read_and_write_wait_for_explicit_acceptance(self):
        ids = [self.q("add", mode, "--brief", "calculate the answer", "--to", "demo", "--mode", mode)["id"]
               for mode in ("read", "write")]
        dep = self.q("add", "next", "--brief", "use the answer", "--mode", "read",
                     "--dep", ids[0], "--dep", ids[1])["id"]
        out = self.q("run", "--from", "claude")
        assert out.get("unverified") == ids, out
        for i in ids:
            rec = self.rec(self.items()[i]["run"])
            assert rec["result"]["summary"] == "The answer is 42.\nSee the calculation above."
            assert "JSON" in rec["result"]["verification"]
            assert leadview.record_headline(rec) == "UNVERIFIED"
            compact = receipt.compact(rec)
            assert leadview.receipt_headline(compact) == "UNVERIFIED"
            assert assessment.why_stop(compact["assessment"], ok=compact["ok"])
            assert verdicts.evidence(rec) is None and receipt.evidence(rec)["evidence_level"] == "unverified"
            assert not rec.get("verdict") and not rec.get("learned")
        assert [row["id"] for row in self.q("accept", "--all-ready")["left_unverified"]] == ids
        self.q("accept", ids[1], "--check", "python missing_check.py", code=2)
        assert self.items()[ids[1]]["status"] == "unverified"
        for i in ids:
            assert self.q("ls", "--long")["ready"] == []
            self.q("accept", i)
        assert self.q("ls", "--long")["ready"] == [dep]

    def test_the_check_still_decides(self):
        for code in (1, 0):
            out = self.j("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read",
                         "--no-escalate", "--no-fallback", "--review", "off", "--check",
                         f'python -c "raise SystemExit({code})"', "calculate the answer")
            rec = self.rec(out["run_id"])
            assert rec["check"]["exit"] == code
            assert verdicts.how_it_ended(rec)[0] == ("failed" if code else "done")
            assert out["ok"] == (not code)
            assert leadview.record_headline(rec) == ("CHECK_FAILED" if code else "DONE")

    def test_a_passed_check_does_not_supply_the_leads_approval(self):
        item = self.q("add", "read", "--brief", "calculate the answer", "--to", "demo", "--mode", "read",
                      "--check", "python -c pass")["id"]
        dep = self.q("add", "next", "--brief", "use the answer", "--mode", "read", "--dep", item)["id"]
        self.q("run", "--from", "claude", "--gate")
        assert self.items()[item]["status"] == "done"
        assert self.q("ls", "--long", "--gate")["ready"] == []
        self.q("done", item, "--ok", "1")
        assert self.q("ls", "--long", "--gate")["ready"] == [dep]

    def test_short_answer_keeps_the_warning(self):
        out = self.j("ask", "--from", "claude", "--to", "demo", "calculate the answer")
        assert "42" in out["summary"] and "JSON" in out["hint"] and "unverified" in out["hint"]

    def queued_write(self, writer, *extra):
        self.git_init()
        self.env[latereview.OFF] = "1"
        self.env["CCX_GEMINI_BIN"] = "none"
        Paths(self.hub).user_tiers.write_text(
            '[review]\nlate = true\nmode = "on"\nby = {codex = "demo:some-model:low"}\n', encoding="utf-8")
        item = self.q("add", "work", "--brief", "write one file", "--to", writer, "--mode", "write", *extra)["id"]
        dep = self.q("add", "next", "--brief", "use it", "--mode", "read", "--dep", item)["id"]
        self.q("run", "--from", "claude")
        return item, dep, self.rec(self.items()[item]["run"])

    def test_plain_review_leaves_a_checked_write_owing_review(self):
        self.env.update(CCX_CLAUDE_BIN="none", FAKE_WRITE="one.py=x", FAKE_PLAIN_ANSWER="REVIEW: pass")
        item, dep, rec = self.queued_write("codex", "--check", "python -c pass")
        assert rec["check"]["passed"]
        assert self.rec(rec["review"]["run_id"])["result"]["summary"] == "REVIEW: pass"
        assert owed.is_owed(rec) and "JSON" in rec["review"]["error"], rec["review"]
        assert self.items()[item]["status"] == "unverified"
        assert self.q("ls", "--long")["ready"] == [] and not self.items()[dep].get("run")
        assert not self.q("accept", "--all-ready")["accepted"]
        self.env["FAKE_STATUS_ANTIGRAVITY"] = "done"
        assert self.j("owed", "--run")["reviewed"][0]["review"] == "pass"
        assert self.q("ls", "--long")["ready"] == [dep]

    def test_plain_review_tries_the_next_reviewer(self):
        self.env.update(FAKE_WRITE="one.py=x", FAKE_PLAIN_ANSWER="REVIEW: pass")
        _, _, rec = self.queued_write("codex", "--check", "python -c pass")
        assert [r.split(":")[0] for r in rec["review"]["tried"]][:2] == ["demo", "claude"]
        assert assessment.review_status(rec) == "passed"

    def late_pass(self, status):
        self.env.update(FAKE_STATUS_CODEX="api_error", CCX_CLAUDE_BIN="none", FAKE_STATUS_ANTIGRAVITY=status)
        item, dep, rec = self.queued_write("demo")
        assert owed.is_owed(rec) and rec["result"]["status"] == "partial"
        assert self.items()[item]["status"] != "done" and dep not in self.q("ls", "--long")["ready"]
        self.env.update(FAKE_STATUS_CODEX="done", FAKE_SUMMARY="REVIEW: pass")
        assert self.j("owed", "--run")["reviewed"][0]["review"] == "pass"
        after = self.rec(rec["run_id"])
        assert assessment.review_status(after) == "passed"
        return item, dep, after

    def test_late_pass_finishes_a_plain_write(self):
        item, dep, after = self.late_pass("plain")
        assert after["result"]["status"] == "done" and verdicts.evidence(after) == "review passed"
        assert "JSON" in receipt.compact(after)["hint"]
        assert self.items()[item]["status"] == "done" and self.q("ls", "--long")["ready"] == [dep]

    def test_late_pass_does_not_finish_structured_partial(self):
        item, dep, after = self.late_pass("partial")
        assert after["result"]["status"] == "partial"
        assert self.items()[item]["status"] != "done" and dep not in self.q("ls", "--long")["ready"]

    def plain_batch(self, answer, fault, ids=("p1", "p2"), **first):
        self.git_init()
        self.env["FAKE_PLAIN_ANSWER"] = answer
        if fault:
            self.ccx_entrypoint = FAKES / "ccx_after_reply.py"
        if fault == "stop":
            self.env.update(CCX_CODEX_BIN="none", CCX_GEMINI_BIN="none")
        mode = "on" if fault == "stop" else "off"
        tasks = [{"id": pid, "to": "demo", "tier": "T1", "mode": "write", "review": mode, "minutes": 2,
                  "brief": f"write piece {i}", "cwd": str(self.work)} for i, pid in enumerate(ids, 1)]
        tasks[0].update(first)
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        return self.j(*([fault] if fault else []), "batch", str(plan), "--from", "claude", "--merge", "--force", code=2)

    def merged(self, *, answer="- [p1] done: A\n- [p2] done: B", fault=None, ids=("p1", "p2"), **first):
        out = self.plain_batch(answer, fault, ids, **first)
        res = out["results"]
        assert len(res) == 2 and res[0]["run_id"] == res[1]["run_id"]
        assert [r["label"] for r in res] == list(ids)
        assert all("JSON" in r["hint"] and r["status"] == r["piece_state"] for r in res)
        rec = self.rec(res[0]["run_id"])
        assert (Path(rec["cwd"]) / "agy.txt").is_file()
        assert rec["result"]["summary"] == self.env["FAKE_PLAIN_ANSWER"]
        assert rec["plain_reply"] and rec["result"]["status"] == "partial"
        if fault:
            kind = "user_stopped" if fault == "stop" else "env"
            assert not rec["ok"] and rec["kind"] == kind
            assert all(r["kind"] == kind and r["plain_reply"] for r in res)
            if fault == "stop":
                assert rec["stop_requested"] and rec["review"]["verdict"] == self.env["FAKE_REVIEW"]
            else:
                assert rec["disk_full"] and ("synthetic disk full" in rec["disk_full"]) == (fault == "enospc")
        ev, = [r for r in ledger.rows(Paths(self.hub)) if r.get("type") == "merge"]
        if fault:
            assert ev["stopped"] == out["merged"][0]["stopped"] == rec["kind"]
        for rows in (rec["pieces"], ev["pieces"]):
            assert [(r["ok"], r["state"]) for r in rows] == [(r["ok"], r["status"]) for r in res]
        return [(r["ok"], r["status"]) for r in res]

    def test_merged_plain_lines_need_evidence_per_piece(self):
        assert self.merged() == [(False, "unverified")] * 2

    def test_merged_plain_one_check_only_verifies_its_piece(self):
        assert self.merged(check={"file_exists": "agy.txt"}) == [(True, "done"), (False, "unverified")]

    def test_merged_as_prompted_without_bullets(self):
        assert self.merged(answer="[p1] done: A\n[p2] done: B", check={"file_exists": "agy.txt"}) == [
            (True, "done"), (False, "unverified")]

    def test_space_in_first_piece_id(self):
        assert self.merged(ids=("api v2", "ui:nav"), answer="[api v2] done: A\n[ui:nav] done: B",
                           check={"file_exists": "agy.txt"}) == [(True, "done"), (False, "unverified")]

    def test_colon_in_first_piece_id(self):
        assert self.merged(ids=("ui:nav", "api v2"), answer="[ui:nav] done: B\n[api v2] done: A") == [
            (False, "unverified")] * 2

    def test_stop_during_unfinished_review_prevents_partial_retry(self):
        put(self.hub / "modules", name="judge", vendor="judge-co", command="judge")
        self.env.update(CCX_JUDGE_BIN=self.env["CCX_DEMO_BIN"], CCX_CLAUDE_BIN="none")
        self.j("config", "set", "modules.on", "demo;judge")
        Paths(self.hub).user_tiers.write_text('[review]\nby = {demo = "judge:some-model:low"}\n', encoding="utf-8")
        answer = "[p1] partial: missing A\n[p2] done: B"
        out = self.plain_batch(answer, "stop")
        group, = out["merged"]
        rec = self.rec(group["run_id"])
        assert rec["stop_requested"] and rec["review"]["verdict"] == "not-run"
        assert self.rec(rec["review"]["run_id"])["plain_reply"] and rec["result"]["summary"] == answer
        assert len([c for c in self.calls() if "prompt" in c]) == 2, group
        assert not group["fix_run"] and not group["spun_off"] and group["stopped"] == "user_stopped"
        assert group["stopped_run"] == rec["run_id"]
        assert all(not r["ok"] and r["kind"] == "user_stopped" and "JSON" in r["hint"] for r in out["results"])
        ev, = [r for r in ledger.rows(Paths(self.hub)) if r.get("type") == "merge"]
        assert ev["stopped"] == "user_stopped"
        for rows in (rec["pieces"], ev["pieces"]):
            assert [r["state"] for r in rows] == ["not_run", "unverified"]

    def test_stop_during_review_keeps_plain_pieces_unverified(self):
        self.env["FAKE_REVIEW"] = "issues"
        assert self.merged(fault="stop") == [(False, "unverified")] * 2

    def test_stop_is_not_overruled_by_a_passing_review(self):
        self.env["FAKE_REVIEW"] = "pass"
        assert self.merged(fault="stop") == [(False, "unverified")] * 2

    def test_no_room_after_answer_keeps_plain_pieces_unverified(self):
        assert self.merged(fault="no_room") == [(False, "unverified")] * 2

    def test_emergency_record_keeps_plain_pieces_unverified(self):
        assert self.merged(fault="enospc") == [(False, "unverified")] * 2

    def test_module_exits_nonzero_after_its_last_message(self):
        self.env["FAKE_STATUS_ANTIGRAVITY"] = "plain_then_error"
        out = self.j("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read",
                     "--no-escalate", "--no-fallback", "--check", "python -c pass", "calculate the answer", code=2)
        rec = self.rec(out["run_id"])
        assert not rec["ok"] and not rec.get("check") and not rec.get("plain_reply")
        assert "exit code 3" in rec["error"]

    def test_a_module_that_stays_after_its_answer_is_no_failure(self):
        self.env["FAKE_STAYS_S"] = "60"                  # ccx ends it: that exit code is not the module's own
        for status, plain in (("plain", True), ("done", False)):
            self.env["FAKE_STATUS_ANTIGRAVITY"] = status
            out = self.j("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "--review", "off",
                         "--no-escalate", "--no-fallback", "calculate the answer")
            rec = self.rec(out["run_id"])
            assert rec["ok"] and bool(rec.get("plain_reply")) is plain, rec.get("error")
            assert rec["result"]["status"] == ("partial" if plain else "done")

    def test_a_stop_as_the_answer_arrives_keeps_it_and_blames_nobody(self):
        self.ccx_entrypoint = FAKES / "ccx_after_reply.py"
        out = self.j("late_stop", "run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "--review", "off",
                     "--no-escalate", "--no-fallback", "calculate the answer")
        rec = self.rec(out["run_id"])
        assert rec["stop_requested"] and rec["plain_reply"] and rec["result"]["summary"].startswith("The answer is 42.")
        assert leadview.record_headline(rec) == "UNVERIFIED" and not rec.get("learned")

    def test_accepting_a_plain_answer_teaches_that_it_was_right(self):
        out = self.j("run", "--from", "claude", "--to", "demo", "--force", "--mode", "read", "--review", "off",
                     "--no-escalate", "--no-fallback", "calculate the answer")
        said = self.j("verify", out["run_id"], "--ok", "1")
        assert "note" not in said, said
        assert "run_status" not in self.rec(out["run_id"])["verdict"]
        p = Paths(self.hub)
        row, = [x for x in ways.pieces(p) if x["run_id"] == out["run_id"]]
        assert row["first_right"] and not row["rework"] and "partial" not in row
        assert ledger.rows(p)[0]["plain_reply"]

    def test_the_answer_is_out_before_the_program_has_left(self):
        self.env.update(FAKE_STAYS_S="60", FAKE_STATUS_ANTIGRAVITY="done")
        proc = subprocess.Popen([sys.executable, "-I", str(acp.CLIENT), "--module", "demo", "--", sys.executable, str(FAKES / "fake_acp.py"), "acp"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=self.work, env=self.env)
        try:
            proc.stdin.write(b"calculate the answer")
            proc.stdin.close()
            seen = next(json.loads(x) for x in proc.stdout if b'"acp.result"' in x)
            assert proc.poll() is None and "done" in seen["text"]           # so a stop now finds it
            assert not [x for x in proc.stdout if b'"acp.result"' in x] and proc.wait(30) == 0
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()

    def test_failing_check_uses_the_next_configured_attempt(self):
        (self.hub / "ccx" / "tiers.toml").write_text(
            '[tiers.T1]\ndemo = { model = "some-model", effort = "low" }\n'
            '[tiers.T2]\ndemo = { model = "some-model", effort = "high" }\n', encoding="utf-8")
        out = self.j("run", "--from", "claude", "--to", "demo", "--tier", "T1", "--mode", "read",
                     "--review", "off", "--no-fallback", "--check", 'python -c "raise SystemExit(1)"',
                     "calculate the answer")
        rec = self.rec(out["run_id"])
        assert [a["effort"] for a in rec["attempts"]] == ["low", "high"]
        assert rec["attempts"][0]["kind"] == rec["kind"] == "check_failed"
        assert not out["ok"] and verdicts.how_it_ended(rec)[0] == "failed"
