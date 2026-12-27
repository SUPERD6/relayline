"""What a job hands back to the AI that asked for it is shown with secrets masked, as over MCP; the record keeps it as it was."""
import json
import sys
import time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from ccx import discuss, latereview, leadview, owed, receipt, review, transcript, wake
from ccx.commands.common import answer_out, lead_out
from ccx.config import paths
from ccx.review import downgrade, verdict
from ccx.request import Request
from test_ccx import Env
from test_diff_attributes_and_cut_1162 import record_of, run_with

KEY = "sk-" + "a1B2c3D4" * 5
SAID = f"It works; the server takes {KEY} here."
COMMIT = "0123456789abcdef" * 2 + "01234567"


class TestAnswers(Env):
    def record(self, rid):
        return json.loads((self.hub / "ccx" / "runs" / rid / "run.json").read_text(encoding="utf-8"))

    def go(self, *args, code=0, **env):
        r = self.ccx(*args, env={"FAKE_SUMMARY": SAID, **env})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertNotIn(KEY[8:], r.stdout + r.stderr)
        self.assertIn("It works; the server takes", r.stdout)
        return r.stdout

    def test_run_show_and_go_on(self):
        rid = json.loads(self.go("run", "--to", "codex", "--mode", "read", "--review", "off", "How does it work?"))["run_id"]
        self.assertEqual(self.record(rid)["result"]["summary"], SAID)
        self.go("show", rid)
        self.go("show", rid, "--wait", "1")
        self.go("show", rid, "--any")
        self.go("resume", rid, "Say it again")
        self.go("say", "--to", "codex", "Say it to me", "--from", "claude", "--resume", rid)
        self.assertIn(KEY, self.ccx("show", rid, "--full").stdout)              # the record, as it is
        self.assertNotIn(KEY, wake.final_line(paths(), rid))

    def test_ask_and_batch(self):
        self.go("ask", "--to", "codex", "How does it work?")
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"brief": "How does it work?", "to": "codex", "tier": "T1", "mode": "read", "label": x, "review": "off"} for x in "ab"]}), encoding="utf-8")
        self.go("batch", str(plan))

    def test_way(self):
        self.go("way", "build-review", "make a.py", FAKE_WRITE="a.py=x = 1")
        self.assertNotIn(KEY[8:], self.ccx("verify", "--list").stdout)

    def test_talk(self):
        did = discuss.new_id()
        discuss.save(paths(), {"id": did, "ts": time.time(), "question": "How?", "state": "done", "turns": [{"agent": "codex", "summary": SAID}]})
        self.go("discuss", "--show", did)

    def test_all_the_review_found(self):
        """`ccx show` has the whole of what a receipt cuts: hints send there."""
        rid = json.loads(self.go("run", "--to", "codex", "--mode", "read", "--review", "off", "How does it work?"))["run_id"]
        f = self.hub / "ccx" / "runs" / rid / "run.json"
        f.write_text(json.dumps({**self.record(rid), "review": {"verdict": "issues", "by": "claude", "issues": ["short"], "issues_full": ["the whole of it " + KEY]}}), encoding="utf-8")
        shown = json.loads(self.go("show", rid))
        self.assertIn("the whole of it", shown["review"]["issues"][0])

    def test_the_list_keeps_what_was_said(self):
        """What the batch hands back is masked; the list itself keeps the words as they were, and prints them in full when asked to."""
        self.ccx("q", "add", "look", "--brief", "How does it work?", "--mode", "read", "--to", "codex")
        r = self.ccx("q", "run", env={"FAKE_SUMMARY": SAID})
        self.assertEqual(json.loads(r.stdout)["results"][0]["status"], "done")
        self.assertNotIn(KEY[8:], r.stdout + r.stderr)
        self.assertIn(KEY, self.ccx("q", "ls", "--long").stdout)

    def test_a_check_that_failed_shows_the_end_of_what_it_printed(self):
        (self.work / "t.py").write_text(f"print('{KEY}')\nraise SystemExit(3)\n", encoding="utf-8")
        cmd = f'"{Path(sys.executable).as_posix()}" t.py'
        r = self.ccx("run", "--to", "codex", "--mode", "write", "--review", "off", "--no-escalate", "--check", cmd, "Change it",
                     env={"FAKE_WRITE": "a.py=x = 1"})
        out = json.loads(r.stdout)
        self.assertNotIn(KEY[8:], r.stdout + r.stderr)
        self.assertNotIn("--full", r.stdout)
        shown = json.loads(self.ccx("show", out["run_id"]).stdout)
        self.assertIn("[redacted]", shown["check"]["tail"])
        self.assertNotIn(KEY[8:], json.dumps(shown))


def printed(show, obj):
    out = StringIO()
    with redirect_stdout(out):
        show(obj)
    return out.getvalue()


def test_every_text_that_is_handed_back():
    """Whatever field it is in; a commit's number and what the person is to copy stay."""
    given = {"summary": f"at {COMMIT}", "check": {"cmd": f"x --password {KEY}"}, "review": {"issues": [SAID]}, "n": 1, "none": None}
    for show in (answer_out, lead_out):
        said = printed(show, {**given, "run_id": "r", "status": "done", "ok": False})
        assert KEY[:8] not in said and COMMIT in said and '"n": 1' in said
    assert KEY in given["check"]["cmd"]
    copied = {"for_the_person": "ccx held " + "a" * 64}
    assert "a" * 64 in printed(answer_out, copied)
    told = {"git_pending": {"fingerprints": {"a.py": "b" * 64, "gone.py": "missing"}}, "contract_diagnostic": {"contract_hash": "c" * 64}}
    assert json.loads(printed(answer_out, told)) == told
    assert KEY[:8] not in printed(answer_out, {"fingerprints": {"a.py": KEY}, "contract_hash": KEY})


def test_masked_before_it_is_cut():
    long, some = "x" * 280 + " " + KEY, KEY[:8]
    done = {"run_id": "r", "agent": "codex", "ok": True, "status": "done", "summary": long, "files_changed": ["a.py"], "check": {"cmd": "t", "passed": True, "exit": 0}}
    assert leadview.render(done, {})[1]                                       # one line, with the summary cut
    assert some not in printed(lead_out, done)
    for review in (verdict({"summary": "REVIEW: issues", "open_questions": ["[must] " + long]}), verdict({"summary": "REVIEW: pass", "open_questions": ["[note] " + long]}),
                   downgrade({"verdict": "issues", "issues": ["[must] " + long]}), downgrade({"verdict": "issues", "issues": ["[must] a repro: b", "[must] " + long]})):
        assert some not in json.dumps([review["issues"], review.get("notes")]) and "xxx" in json.dumps([review["issues"], review.get("notes")])
    assert KEY in verdict({"summary": "REVIEW: issues", "open_questions": ["[must] " + long]})["issues_full"][0]
    rec = {"run_id": "r", "to": "codex", "tier": "T1", "ok": False, "state": "finished", "kind": "review_failed", "cwd": "", "attempts": [],
           "result": {"status": "done", "summary": long[135:]}, "review": {"verdict": "issues", "by": "claude", "issues": ["x" * 270 + " " + KEY]}}
    out = receipt.compact(rec)
    assert some not in out["needs_lead"] and some not in "".join(receipt.human_summary(rec, out))
    off = {**out, "review": {"verdict": "not-run", "error": "x" * 63 + " " + KEY}}
    assert "review not run (xxx" in receipt.recap(rec, off) and some not in receipt.recap(rec, off)
    assert KEY[:8] not in discuss._clip("x" * 30 + " " + KEY, 40) and discuss._clip(SAID, 200) == SAID
    assert KEY[:8] not in wake.final_line(paths(), "none", ValueError("x" * 275 + " " + KEY))
    assert KEY[:8] not in latereview._why(ValueError("x" * 275 + " " + KEY)) and latereview._why(ValueError("no disk"), named=False) == "no disk"
    assert latereview._why(ValueError(), named=False) == ""
    assert KEY[:8] not in owed.mark("w", "x" * 370 + " " + KEY, [])["error"]
    late = {**rec, "kind": "review_issues", "review": {**rec["review"], "late": True}, "fix_round_not_started": "x" * 210 + " " + KEY}
    assert KEY[:8] not in receipt.compact(late)["needs_lead"] and "The person decides" in receipt.compact({**late, "fix_round_not_started": "no"})["needs_lead"]


def test_why_no_reviewer_could_is_masked_before_it_is_cut(tmp_path, monkeypatch):
    _, run_id, wt = run_with(tmp_path, {"n.py": b"x = 1\n"})
    monkeypatch.setattr(review, "reviewers", lambda *a, **k: [("claude", "haiku", "low")])
    for kind, room in (("error", 285), ("quota", 180)):                     # out of quota: ccx's own words come before it
        for before in range(room, 299, 12):
            record = {**record_of(run_id), "review": None, "result": {"status": "done", "summary": "s", "files_changed": ["n.py"]}}
            said = {"ok": False, "run_id": "r", "attempts": [], "kind": kind, "error": "x" * before + " " + KEY}
            review.review_run(Request(to="codex", brief="b", mode="write", cwd=wt, review="on"), paths(), {}, record, wt,
                              paths().runs / run_id, run_agent=lambda req, p: said)
            assert record["review"]["verdict"] == "not-run" and "xxx" in record["review"]["error"]
            assert KEY[:8] not in json.dumps(transcript.masked(record["review"])), (kind, before)


def test_the_lines_for_a_terminal():
    rec = {"run_id": "r", "to": "codex", "tier": "T1", "ok": True, "state": "finished", "cwd": "", "attempts": [], "result": {"status": "done", "summary": SAID}}
    said = receipt.human_summary(rec, {**receipt.compact(rec), "for_the_person": "ccx held " + "a" * 64})
    assert KEY[:8] not in "".join(said) and "It works" in said[0]
    assert receipt.human_summary(rec, {**receipt.compact(rec), "for_the_person": "x\nccx held " + "a" * 64})[-1] == "ccx held " + "a" * 64


def test_the_end_of_a_check_that_was_cut_in_a_key():
    assert transcript.check_tail({"tail": KEY[9:] + " and\nmore", "tail_cut": True}) == "and\nmore"
    assert transcript.check_tail({"tail": "ccx: a note\n" + KEY[9:], "tail_cut": True}) == "ccx: a note\n(one long word, cut: not shown)"
    for note in ("ccx: a note\n", "ccx's own files changed while it ran\n", "ccx's own files changed\nccx: a note\n"):
        assert transcript.check_tail({"tail": note + KEY[9:] + " more", "tail_cut": True}) == note + "more"
        assert transcript.check_tail({"tail": note + "\nmore", "tail_cut": True}).startswith(note)
    assert transcript.check_tail({"tail": "all of it"}) == "all of it"
