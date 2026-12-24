"""#1134 step 2: the queue, the merge previews and the receipt headline take their reading from assessment.assess,
the stricter of it and their own fields; outputs add `assessment` and change nothing else. Fakes and git only."""
import json
import sys
from pathlib import Path

import pytest

from ccx import accept, automerge, delegate, leadview
from ccx.assessment import assess, why_stop
from ccx.commands import workqueue
from ccx.config import Paths, paths

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autonomy import L2, _git_identity, record_of, repo_with_run  # noqa: E402,F401
from test_queue_accept import AcceptEnv  # noqa: E402

DONE = {"run_id": "r1", "to": "codex", "tier": "T1", "attempts": [{"model": "m", "effort": "low"}],
        "result": {"status": "done", "summary": "did it"}, "ok": True, "kind": None, "state": "finished", "cwd": "/w",
        "check": {"cmd": "pytest -q", "passed": True, "exit": 0}, "review": {"verdict": "pass", "by": "claude"}}


EDITED = {"basis_changed": True, "edited": ["tests/test_a.py"]}     # a check on tests the sub-agent edited


def run(**kw):
    """DONE with some fields replaced; None removes one."""
    rec = {**DONE, **kw}
    return {k: v for k, v in rec.items() if v is not None}


# ---- why_stop: the one question the pipeline (#917) asks -------------------------------------------------------

GO = {"version": 1, "execution": "finished", "delivery": "done", "check": "passed", "review": "passed",
      "decision": "pending", "revision": "unknown"}


@pytest.mark.parametrize("change, ok, stops", [
    ({}, True, None),
    ({"check": "missing", "review": "missing"}, True, None),          # nothing asked for: not a failure
    ({"check": "self_checked"}, True, None),
    ({"check": "weak"}, True, None),
    ({"review": "skipped"}, True, None),
    ({"review": "not-independent"}, True, None),                       # #1315: only one vendor installed; not a failure
    ({"decision": "provisional"}, True, None),
    ({"revision": "changed"}, True, None),                             # not its question
    ({}, False, "did not end ok"),                                     # no_changes, no_answer: finished and done
    ({"execution": "running"}, True, "did not finish"),
    ({"execution": "stopped"}, True, "did not finish"),
    ({"execution": "unknown"}, True, "did not finish"),
    ({"decision": "rejected"}, True, "rejected"),
    ({"delivery": "partial"}, True, "not done"),
    ({"delivery": "unknown"}, True, "not done"),
    ({"check": "failed"}, True, "check did not pass"),
    ({"check": "broken"}, True, "check did not pass"),
    ({"check": "unknown"}, True, "check did not pass"),
    ({"check": "something-new"}, True, "check did not pass"),          # an allow-list
    ({"review": "issues"}, True, "review did not pass"),
    ({"review": "not-run"}, True, "review did not pass"),
    ({"review": "unknown"}, True, "review did not pass"),
    ({"review": None}, True, "review did not pass"),                   # a missing key
    ({"version": 2}, True, "no readable assessment"),
    ({"decision": "accepted", "check": "failed", "delivery": "partial"}, False, None),   # the lead's verdict
    ({"decision": "accepted", "execution": "running"}, True, "did not finish"),
])
def test_why_stop(change, ok, stops):
    a = {k: v for k, v in {**GO, **change}.items() if v is not None}
    got = why_stop(a, ok=ok)
    assert got is None if stops is None else stops in got, got


def test_why_stop_reads_what_assess_gives():
    assert why_stop(assess(run(review={"verdict": "pass", "independent": False})), ok=True) is None   # #1315
    assert why_stop(assess(DONE), ok=True) is None
    assert why_stop(assess(run(state="stopped")), ok=False)
    assert why_stop("not an assessment", ok=True) == "no readable assessment of the previous step"


# ---- the queue: _settle turns done into failed when assess says the check or the review failed --------------------

@pytest.mark.parametrize("rec, settled", [
    (DONE, ("done", None)),
    (run(check=None, review=None), ("done", None)),                    # no evidence asked for, as before
    (run(check={"cmd": "x", "passed": True, "exit": 0, "covers": EDITED}), ("done", None)),
    (run(kind="ok_self_checked"), ("done", None)),
    (run(review={"verdict": "not-run", "error": "x"}), ("done", None)),
    (run(review={"verdict": "pass", "independent": False}), ("done", None)),     # #1315: a same-vendor pass
    (run(kind="check_failed", check={"cmd": "x", "passed": False, "exit": 1}), ("failed", None)),
    (run(kind="check_baseline_failed", check={"cmd": "x", "passed": False, "exit": 1}), ("blocked", None)),
    (run(kind="needs_write"), ("needs_write", None)),
    (run(kind="no_changes"), ("failed", None)),
    (run(result={"status": "partial"}), ("blocked", "partial")),
    # only assess sees these: the kind says nothing
    (run(check={"cmd": "x", "passed": True, "exit": 1}), ("failed", None)),
    (run(check={"cmd": "x", "passed": True, "exit": 0, "broken": "exit 5"}), ("failed", None)),
    (run(review={"verdict": "issues"}), ("failed", None)),
    # assess only ever turns done into failed
    (run(result={"status": "partial"}, check={"cmd": "x", "passed": True, "exit": 1}), ("blocked", "partial")),
    (run(result={"status": "blocked"}, review={"verdict": "issues"}), ("blocked", None)),
])
def test_queue_settle(rec, settled):
    assert workqueue._settle(rec) == settled


# ---- the receipt headline --------------------------------------------------------------------------------------

@pytest.mark.parametrize("rec, headline", [
    (DONE, "DONE"),
    (run(review=None), "DONE"),
    (run(check=None), "DONE"),
    (run(check=None, review=None), "UNVERIFIED"),
    (run(kind="check_failed", check={"cmd": "x", "passed": False, "exit": 1}), "CHECK_FAILED"),
    (run(kind="check_broken", check={"cmd": "x", "passed": False, "exit": 4, "broken": "x"}), "CHECK_BROKEN"),
    (run(kind="user_stopped", ok=False, state="stopped"), "STOPPED"),
    (run(kind="review_failed", review={"verdict": "issues"}), "REVIEW_ISSUES"),
    (run(result={"status": "partial"}), "PARTIAL"),
    (run(kind="ok_self_checked", review=None), "SELF_CHECKED"),
    (run(state="running", ok=False, result=None), "RUNNING"),
    (run(check={"cmd": "x", "passed": True, "exit": 0, "covers": {"unknown": "not python"}}, review=None),
     "UNVERIFIED"),                                                    # kept: assess calls this check passed
    # only assess sees these
    (run(check={"cmd": "x", "passed": True, "exit": 1}), "CHECK_FAILED"),
    (run(state="stopped"), "STOPPED"),
    (run(review={"verdict": "pass", "status": "partial"}, check=None), "UNVERIFIED"),
    (run(check={"cmd": "x", "passed": True, "exit": "0"}, review=None), "UNVERIFIED"),
])
def test_record_headline(rec, headline):
    assert leadview.record_headline(rec) == headline


@pytest.mark.parametrize("rec, headline", [
    (DONE, "DONE"),
    (run(check={"cmd": "x", "passed": True, "exit": 1}), "CHECK_FAILED"),
    (run(review={"verdict": "pass", "status": "partial"}, check=None), "UNVERIFIED"),
    (run(state="stopped"), "STOPPED"),
])
def test_receipt_headline_reads_the_receipts_assessment(rec, headline):
    res = delegate.compact(rec)
    assert res["assessment"] == assess(rec)
    assert leadview.receipt_headline(res) == headline
    assert json.loads(leadview.dumps(res, True))["headline"] == headline
    res.pop("assessment")                               # the wiring is what tells these apart
    assert (leadview.receipt_headline(res) == headline) == (headline == "DONE")


def test_a_clean_receipt_only_gains_the_field():
    res = delegate.compact(DONE)
    said = res.pop("assessment")
    assert said == {"version": 1, "execution": "finished", "delivery": "done", "check": "passed",
                    "review": "passed", "decision": "pending", "revision": "unknown"}
    with_it = {**res, "assessment": said}
    assert leadview.receipt_headline(with_it) == leadview.receipt_headline(res) == "DONE"
    one = leadview.line({**with_it, "recap": "x"})
    without = leadview.line({**res, "recap": "x"})
    assert one.pop("assessment") == said and one == without
    assert list(one)[-1] == "recap"


def test_show_adds_the_assessment_and_keeps_the_record():
    rec = run(attempts=[{"model": "m", "effort": "low"}], verdict={"ok": False, "note": "wrong"})
    out = leadview.with_headline(rec)
    assert out.pop("headline") == "DONE"                # the run's own evidence; your verdict is beside it
    assert out.pop("assessment")["decision"] == "rejected"
    assert out == rec and "assessment" not in rec


# ---- the merge preview: `ccx autonomy merge` ---------------------------------------------------------------------

def rewrite(run_id, **kw):
    rec = {**record_of(run_id), **kw}
    rec = {k: v for k, v in rec.items() if v is not None}
    (paths().runs / run_id / "run.json").write_text(json.dumps(rec), encoding="utf-8")


def test_a_clean_merge_preview_only_gains_the_field(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    out = automerge.merge(paths(), run_id, L2)
    said = out.pop("assessment")
    assert said == {"version": 1, "execution": "finished", "delivery": "done", "check": "passed",
                    "review": "passed", "decision": "pending", "revision": "same"}
    assert Path(out.pop("repo")).resolve() == repo.resolve()
    assert out == {"run_id": run_id, "branch": f"ccx/{run_id}", "merged": False, "into": "work",
                   "lines": 3, "files": ["a.py"], "can_merge": True,
                   "next": f"ccx autonomy merge {run_id} --apply"}


@pytest.mark.parametrize("change, why", [
    # only assess sees these
    ({"verdict": {"ok": False, "note": "wrong"}}, "you rejected this run"),
    ({"state": "stopped"}, "did not finish (execution: stopped)"),
    ({"result": {"status": "blocked"}}, "did not report done (delivery: blocked)"),
    ({"result": None}, "did not report done (delivery: unknown)"),
    ({"check": {"cmd": "true", "passed": True, "exit": 1}}, "the check did not pass (failed)"),
    ({"check": {"cmd": "true", "passed": True, "exit": 0, "started": False}}, "the check did not pass (unknown)"),
    ({"check": {"cmd": "true", "passed": True, "exit": 0, "programs_passed_over": ["x.cmd"]}}, "x.cmd"),        # #774
    ({"review": {"verdict": "pass", "error": "x"}}, "review did not pass (unknown)"),
    ({"checked_tree": None}, "cannot tell whether the content changed"),          # revision unknown
    ({"checked_tree": "0" * 40}, "the worktree changed after the run's check"),    # revision changed
])
def test_the_merge_preview_refuses_what_assess_refuses(tmp_path, change, why):
    repo, run_id = repo_with_run(tmp_path)
    rewrite(run_id, **change)
    out = automerge.merge(paths(), run_id, L2)
    assert not out["can_merge"] and any(why in x for x in out["why_not"]), out["why_not"]
    assert out["assessment"]["version"] == 1


@pytest.mark.parametrize("change, said", [
    ({"check": {"cmd": "true", "passed": False, "exit": 1}}, "the check failed"),
    ({"check": {"cmd": "true", "passed": True, "exit": 0, "weak": "2/3 passed but judged wrong"}}, "check is weak"),
    ({"review": {"verdict": "issues"}}, "review did not pass (issues)"),
    ({"result": {"status": "partial"}}, "reported partial"),
])
def test_one_reason_each_where_the_records_fields_said_it_already(tmp_path, change, said):
    repo, run_id = repo_with_run(tmp_path)
    rewrite(run_id, **change)
    why = automerge.merge(paths(), run_id, L2)["why_not"]
    key = "check" if "check" in change else "review" if "review" in change else "sub-agent"
    assert any(said in x for x in why) and sum(key in x for x in why) == 1, why


def test_a_check_on_edited_tests_still_merges_as_before(tmp_path):
    repo, run_id = repo_with_run(tmp_path)
    rewrite(run_id, check={"cmd": "true", "passed": True, "exit": 0, "covers": EDITED})
    out = automerge.merge(paths(), run_id, L2)
    assert out["assessment"]["check"] == "weak" and out["can_merge"], out.get("why_not")


# ---- the merge preview: `ccx q accept` ---------------------------------------------------------------------------

class TestAcceptReadsTheAssessment(AcceptEnv):
    def why(self, n, record, joint=False, check='python -c "print(1)"'):
        i = self.piece(f"piece {n}", {f"f{n}.txt": "x\n"}, record=record, check=check)
        q = workqueue.wq.load(self.work)
        return accept.why_not(Paths(self.hub), q, q["items"][i], joint, self.work)

    def test_table(self):
        cases = [
            ({}, False, None),
            ({"check": {"cmd": "x", "passed": True, "covers": EDITED}}, False, None),   # kept
            ({"kind": "ok_self_checked", "check": {"cmd": "x", "passed": True, "covers": {"self_authored": True}}},
             False, None),                                                                          # kept
            ({"review": {"verdict": "pass"}, "check": None}, False, None),
            # only assess sees these
            ({"check": {"cmd": "x", "passed": True, "exit": 1}}, False, "its run's check failed"),
            ({"check": {"cmd": "x", "passed": True, "exit": 1}}, True, "its run's check failed"),     # --check too
            ({"check": {"cmd": "x", "passed": True, "broken": "exit 5"}}, False, "its run's check broken"),
            ({"review": {"verdict": "issues"}}, False, "its run's review found issues"),
            ({"check": {"cmd": "x", "passed": True, "status": "odd"}}, False, "not verified"),
            ({"check": {"cmd": "x", "passed": True, "status": "odd"}}, True, None),                  # --check: as before
            ({"review": {"verdict": "pass", "status": "partial"}, "check": None}, False, "not verified"),
            # your verdict lands it whatever its check said
            ({"check": {"cmd": "x", "passed": True, "exit": 1}, "verdict": {"ok": True}}, False, None),
        ]
        self.repo()
        for n, (record, joint, why) in enumerate(cases):
            with self.subTest(record=record, joint=joint):
                rec = {k: v for k, v in record.items() if v is not None}
                got = self.why(n, rec, joint, check=None if "check" in record else 'python -c "print(1)"')
                self.assertTrue(got is None if why is None else why in (got or ""), got)

    def test_a_clean_plan_only_gains_the_field(self):
        self.repo()
        i = self.piece("one", {"a.txt": "a\n"})
        out = self.accept(i, "--dry-run")
        row = out["plan"][0]
        said = row.pop("assessment")
        self.assertEqual(said, {"version": 1, "execution": "finished", "delivery": "done", "check": "passed",
                                "review": "missing", "decision": "pending", "revision": "unknown"})
        run_id = workqueue.wq.load(self.work)["items"][i]["run"]
        self.assertEqual(row, {"id": i, "run": run_id, "branch": f"ccx/{run_id}", "check": None})
        self.assertEqual(sorted(out), ["into", "next", "plan"])


# ---- `ccx batch --merge`: a piece of a merged run has no run record of its own --------------------------------------

def _merged(monkeypatch, rec0, reqs, checks=(), runs=()):
    from test_merge import _Fake
    fake = _Fake(monkeypatch, checks, runs)
    from ccx import merge
    return merge.finish(rec0, reqs, [{} for _ in reqs], Path("."), {"defaults": {}})["results"], fake


def test_merged_pieces_whose_checks_passed_are_done(monkeypatch):
    from test_merge import rec, req
    res, _ = _merged(monkeypatch, rec("M", None, ""), [req("a", check="c"), req("b", check="c")], checks=[True, True])
    for r in res:
        assert "assessment" not in r                     # the merged run's would describe another check
        assert leadview.receipt_headline(r) == "DONE"


def test_a_merged_piece_whose_check_failed_says_so(monkeypatch):
    from test_merge import rec, req
    res, _ = _merged(monkeypatch, rec("M", None, "[a] done: x"), [req("a", check="c"), req("b", check="c")],
                     checks=[True, False, False, True], runs=[("quota", "")])
    assert leadview.receipt_headline(res[0]) == "DONE"
    assert "assessment" not in res[1] and res[1]["check"]["passed"] is False and res[1]["ok"] is False
    assert leadview.receipt_headline(res[1]) == "CHECK_FAILED"


def test_a_partial_merged_run_leaves_a_done_piece_done(monkeypatch):
    from test_merge import rec, req
    whole = rec("M", None, "")
    whole["result"]["status"] = "partial"
    res, _ = _merged(monkeypatch, whole, [req("a", check="c")], checks=[True])
    assert res[0]["status"] == "done" and "assessment" not in res[0]
    assert leadview.receipt_headline(res[0]) == "DONE"


def test_a_spun_off_piece_keeps_its_own_runs_assessment(monkeypatch):
    from test_merge import rec, req
    res, fake = _merged(monkeypatch, rec("M", None, "[a] done: x\n[b] failed: no"), [req("a"), req("b")],
                        runs=[(None, "[c] done"), (None, "")])
    assert res[1]["spun_off"] is True
    assert res[1]["assessment"] == assess(rec(fake.started[1][0], None, ""))
