"""#2314: "passed, but no test was seen to run" is one answer, and everything that reads a check gives the same one."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ccx import daily, happened, ledger, nod, receipt, relay, relaypack, review, stop, verdicts, viewdata, ways  # noqa: E402
from ccx.assessment import assess, check_status, not_seen_to_run, why_stop  # noqa: E402
from ccx.checkerrors import LABEL  # noqa: E402
from ccx.config import paths  # noqa: E402
from ccx.commands import relay as relay_command  # noqa: E402
from ccx.workspace import run_check  # noqa: E402
from test_autonomy import _git_identity, refused, repo_with_run  # noqa: E402,F401
from test_mcp_jobs import PATIENT, JobsEnv  # noqa: E402

WHY = "nothing shows it"
CHECKS = {key: {"cmd": "gradle test", "passed": True, "exit": 0, key: WHY, "weak": WHY, "note": "look"} for key in ("none_ran", "unconfirmed")}


def record(check, **more):
    return {"run_id": "r1", "to": "codex", "tier": "T1", "mode": "write", "attempts": [{"agent": "codex", "model": "m", "effort": "low"}],
            "result": {"status": "done", "summary": "did it"}, "ok": True, "kind": "ok", "state": "finished", "cwd": "/w", "check": check, **more}


@pytest.mark.parametrize("check", CHECKS.values(), ids=CHECKS)
def test_nothing_that_reads_a_record_calls_it_passed(check):
    rec = record(check)
    said = assess(rec)
    assert (check_status(rec), said["check"], not_seen_to_run(check)) == ("unconfirmed", "unconfirmed", WHY)
    assert verdicts.evidence(rec) is None and verdicts.unverified_write(rec) and WHY in verdicts.check_not_counted(rec)
    assert why_stop(said, ok=True) is None                                   # no failure either: a review may follow
    out = receipt.compact(rec)
    assert (out["check"]["status"], receipt.evidence(rec)["evidence_level"]) == ("unconfirmed", "unverified")
    told = receipt.recap(rec, out)
    assert "unconfirmed" in told and "check passed" not in told.lower()
    assert viewdata.check_view(check)["unconfirmed"] is True
    assert stop.stop_check_state(rec) == f"not confirmed: {WHY}"
    assert ways._check_words(check) == f"check not confirmed: {WHY}"
    assert "not confirmed" in happened._words("check", "ccx", {"passed": True, "unconfirmed": True})


@pytest.mark.parametrize("check", CHECKS.values(), ids=CHECKS)
def test_nor_does_the_brief_of_the_reviewer_or_the_ledger(check):
    said = review.brief("r1", "a task", "did it", "+x", 1000, check)
    assert WHY in said and "after the change: passed" not in said
    row = ledger._slim(record(check))
    assert row["check"]["unconfirmed"] is True and "unconfirmed" not in ledger._slim(record({"cmd": "pytest", "passed": True}))["check"]
    wrong = {"type": "verify", "run_id": "r1", "ok": False}
    assert ledger.check_trust([row, wrong]) == {}                            # it passed nothing, so it misjudged nothing


@pytest.mark.parametrize("check", CHECKS.values(), ids=CHECKS)
def test_nor_does_what_the_next_ai_is_told(check):
    told = relaypack.render({"task": "a task", "check": {"cmd": "gradle test", "passed": True, **{k: True for k in check if k in CHECKS}}})
    assert "Last check (passed, but " in told
    rec = record(check, state="failed", kind="crashed")
    rec["attempts"][0]["kind"] = "ok"
    tries = nod._ended({"id": "q1"}, rec, None)
    assert tries and "its check passed" not in json.dumps(tries)
    assert "its check passed" in json.dumps(nod._ended({"id": "q1"}, {**rec, "check": {"cmd": "pytest", "passed": True}}, None))


def test_the_page_of_a_day_names_it():
    day = {"type": "relay_check", "ts": 1.0, "verification": "unconfirmed"}
    assert daily._real_use([day], [], {}, daily._day_of(1.0, None), None)["receipts"]["unconfirmed"] == 1


def test_every_word_for_a_check_has_its_sentence_on_the_page():
    words = json.loads((Path(ledger.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
    for lang, table in words.items():
        for word in ("passed", "failed", "self_checked", "weak", "broken", "missing", "not_yet", "unconfirmed"):
            assert table.get(f"api_why_check_{word}"), (lang, word)


def test_a_check_that_counts_reads_as_before():
    check = {"cmd": "pytest", "passed": True, "exit": 0}
    rec = record(check)
    assert (check_status(rec), not_seen_to_run(check), stop.stop_check_state(rec)) == ("passed", "", "passed")
    assert verdicts.evidence(rec) and "status" not in receipt.compact(rec)["check"]
    assert "unconfirmed" not in viewdata.check_view(check) and ways._check_words(check) == "check passed"


@pytest.mark.parametrize("more", [{"verdict": {"ok": True}}, {"review": {"verdict": "pass", "by": "claude"}}], ids=["verdict", "review"])
def test_a_verdict_or_an_independent_review_is_enough(more):
    assert verdicts.evidence(record(CHECKS["unconfirmed"], **more))
    assert not verdicts.unverified_write(record(CHECKS["unconfirmed"], **more))


@pytest.mark.parametrize("check", CHECKS.values(), ids=CHECKS)
def test_it_is_not_merged_by_itself(tmp_path, check):
    repo, run_id = repo_with_run(tmp_path)
    path = paths().runs / run_id / "run.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "check": check}), encoding="utf-8")
    refused(repo, run_id, WHY)


def test_work_whose_check_reports_a_failed_test_is_not_merged_by_itself(tmp_path):
    """An independent review passed it, and the command ended with exit code 0."""
    repo, run_id = repo_with_run(tmp_path)
    path = paths().runs / run_id / "run.json"
    rec = json.loads(path.read_text(encoding="utf-8"))
    (tmp_path / "test_bad.py").write_text("def test_bad():\n    assert False\n", encoding="utf-8")
    check = run_check(f'"{sys.executable}" -B -m pytest -q -p no:cacheprovider test_bad.py || echo done', tmp_path)
    assert (check["exit"], check["passed"]) == (0, True)
    path.write_text(json.dumps({**rec, "check": check}), encoding="utf-8")
    refused(repo, run_id, "its report says that a test failed (1 failed in ")


@pytest.mark.parametrize("name, text, verdict, code", [
    ("test_shown.py", "import unittest\n\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\n\nunittest.main()\n", "pass", 0),
    ("test_silent.py", "pass\n", "unconfirmed", 2),
    ("plain.py", "pass\n", "pass", 0)])
def test_the_check_after_a_relay(tmp_path, monkeypatch, name, text, verdict, code):
    (tmp_path / name).write_text(text, encoding="utf-8")
    out = {"check": {"cmd": f'"{sys.executable}" {name}', "source": "flag"}, "check_timeout_seconds": 60, "packet": "p", "to": "codex"}
    relay._run_check(tmp_path, out)
    assert out["verification"] == verdict
    assert bool(out["check_result"].get("unconfirmed")) == (verdict == "unconfirmed")
    monkeypatch.setattr(relay_command.state, "root", lambda cwd, timeout: tmp_path)
    monkeypatch.setattr(relay_command.relay, "require_enabled", lambda cfg: None)
    monkeypatch.setattr(relay_command.relay, "continue_packet", lambda *a: {**out, "state": "exited", "exit_code": 0})
    asked = SimpleNamespace(relay_cmd="continue", git_timeout_seconds=30, cwd=str(tmp_path), packet="p", to="codex", budget_seconds=1,
                            old_stopped=True, launch=True, force_unconfirmed=False, check=None, check_timeout_seconds=60, use_packet_check=False)
    assert relay_command.command(asked) == code


class TestAnotherAiAsks(JobsEnv):
    def test_the_answer_says_it_is_not_confirmed(self):
        c = self.client("write", "--check", "small=python -m pytest --version", server=PATIENT)
        got = c.call("run", task="add half.py", to="codex", check="small")
        out = self.done(c, got["id"])
        self.assertEqual((out["state"], out["check"]), ("done", "unconfirmed"), (out, self.rec(got["id"])["check"]))
        self.assertIn("only lists", out["check_unconfirmed"])
        self.assertIn("unconfirmed: ", c.call("show", id=got["id"], part="check")["check"])
        rec = self.rec(got["id"])
        rec["check"]["errors"] = [{"at": "test_a", "said": "E   assert 1 == 2"}]                 # ccx/checkerrors.py: and what those lines are
        (self.hub / "ccx" / "runs" / rec["run_id"] / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.assertIn(f"{LABEL}:\ntest_a\nE   assert 1 == 2\n[...]\n", c.call("show", id=got["id"], part="check")["check"])


del JobsEnv
