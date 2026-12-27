"""What a job of several runs says of itself (ccx/wholejob.py) in the rarer cases of #2044: a damaged record in the middle, a
pipeline cut off between its review and the note of it, a message answered in the session, the hour that the clock goes back,
a verdict given while a review is at work. Real git and the real command line, fake AIs."""
import contextlib
import json
import os
import time
from unittest import mock

import pytest

from ccx import delegate, handdown, happened, jobcost, ledger, pipeline, wholejob, workbench, workbench_history
from ccx.config import Paths
from test_pipeline_resume_917 import PY_OK, StopResume, preset
from test_whole_job import BAD, FOUND, Whole, _rec


class TestADamagedRecord(Whole):
    def damage(self, rid):
        (self.p.runs / rid / "run.json").write_text("{", encoding="utf-8")

    def job_with_a_middle(self):
        first = self.work_with_problems("--review", "off")["run_id"]
        middle = self.run_it("resume", first, "--review", "off", "and y", write="b.py=y = 1")["run_id"]
        return middle, self.run_it("resume", middle, "--review", "off", "and z", write="c.py=z = 1")["run_id"]

    def test_that_the_review_covers_is_not_named(self):
        middle, last = self.job_with_a_middle()
        self.damage(middle)
        got = self.run_it("resume", last, "--review", "on", "and w", write="d.py=w = 1", review="pass")
        self.assertNotIn("files_before_error", got)
        self.assertEqual(got["assessment"]["review"], "not-independent")        # who wrote that part is not known: said as that, and once

    def test_of_one_whose_files_are_named_as_those_of_its_chain(self):
        middle, last = self.job_with_a_middle()
        self.damage(middle)
        self.edited(last)
        got = self.run_it("resume", last, "--review", "on", "and w", write="d.py=w = 1", review="pass")
        self.assertNotIn("files_before_error", got)
        self.assertEqual(got["assessment"]["review"], "part")
        self.assertLessEqual({"a.py", "b.py", "c.py"}, {*got["files_before"]["files"]})

    def test_of_one_that_only_read(self):
        first = self.work_with_problems(review="pass")["run_id"]
        asked = self.ask_about(first)["run_id"]
        self.damage(asked)
        self.edited(first)
        got = self.run_it("resume", first, "--review", "on", "and y", write="b.py=y = 1", review="pass")
        self.assertNotIn("files_before_error", got)
        self.assertEqual(got["assessment"]["review"], "passed")

    def test_one_that_changed_files_after_the_last_that_is_known_is_still_named(self):
        first = self.work_with_problems(review="pass")["run_id"]
        middle = self.run_it("resume", first, "--review", "off", "and y", write="b.py=y = 1")["run_id"]
        self.damage(middle)
        got = self.run_it("resume", first, "--review", "on", "and z", write="c.py=z = 1", review="pass")
        self.assertIn(middle, got["files_before_error"])
        self.assertEqual(got["assessment"]["review"], "part")


@pytest.mark.parametrize("repo, mode, named", [("here", "write", True), ("there", "write", False), ("here", "read", False)])
def test_what_is_known_of_a_run_without_a_record_and_a_row(tmp_path, repo, mode, named):
    p = Paths(tmp_path)
    folder = p.runs / "20261101-120000-aaaa"
    folder.mkdir(parents=True)
    (folder / "undo.json").write_text(json.dumps({"repo": repo, "base": "HEAD"}), encoding="utf-8")
    first = _rec("20261101-110000-aaaa", ts=1.0)
    with mock.patch.object(happened, "began", return_value={"mode": mode}):
        lost = delegate._not_known(p, {folder.name: None, first["run_id"]: first}, [first], {"repo": "here"})
    assert lost == ([folder.name] if named else [])


def test_problems_known_are_kept_when_the_folder_of_the_runs_cannot_be_looked_through(tmp_path):
    p, bad, record = Paths(tmp_path), _rec("r1", review=BAD), {"run_id": "r2", "mode": "write"}
    p.runs.mkdir(parents=True)
    with mock.patch.object(jobcost, "runs", side_effect=PermissionError("a closed folder")):
        delegate._note_the_ones_before(p, record, bad, {"repo": "."}, False)
    assert "a closed folder" in record["files_before_error"]
    assert record["open_before"]["run"] == "r1"


def test_the_ledger_is_read_once_however_many_records_are_missing(tmp_path):
    p, first = Paths(tmp_path), _rec("20261101-110000-aaaa")
    for n in range(20):
        (p.runs / f"20261101-1200{n:02}-aaaa").mkdir(parents=True)
    (p.runs / first["run_id"]).mkdir()
    ledger.write_record(p.runs / first["run_id"], first)
    with mock.patch.object(ledger, "_read_rows", wraps=ledger._read_rows) as read:
        jobcost.in_its_folder(p, first)
    assert read.call_count == 1


class TestAMessageAnsweredInTheSession(Whole):
    def answer(self, rid, write="", review=""):
        """As board.resume_answer has it done."""
        req = delegate.Request(to="codex", brief="a message", resume_run=rid, caller="claude", escalate=False, cwd=self.work, side_message=True)
        with mock.patch.dict(os.environ, {**self.env, "FAKE_WRITE": write, "FAKE_REVIEW": review}):
            rec = delegate.run(req, self.p)
        said = next(r for r in map(self.rec, self.rounds()) if r["run_id"] == rec["run_id"] or r["run_id"] == rec.get("resumed_from") and rec.get("review_round"))
        self.assertTrue(wholejob.is_side(said))             # (its fix round goes on from it)
        return rec["run_id"]

    def test_what_it_changed_is_named_by_whoever_goes_on(self):
        self.no_fix_rounds()
        for n, (review, says) in enumerate((("pass", "passed"), ("not-run", "part"), ("issues", "issues"))):        # of the answer itself
            with self.subTest(review):
                first = self.work_with_problems(review="pass", write=f"a{n}.py=x = 1")["run_id"]
                self.answer(first, f"s{n}.py=s = 1", review)
                got = self.run_it("resume", first, "--review", "on", "and y", write=f"b{n}.py=y = 1", review="pass")
                self.assertEqual((got["assessment"]["review"], "open_issues" in got), (says, says == "issues"))
                self.assertEqual((got.get("files_before") or {}).get("files"), None if says == "passed" else [f"s{n}.py"])

    def test_one_that_changed_nothing_breaks_no_chain(self):
        first = self.work_with_problems("--review", "off")["run_id"]
        self.answer(first)
        got = self.run_it("resume", first, "--review", "on", "and y", write="b.py=y = 1", review="pass")
        self.assertNotIn("files_before", got)
        self.assertEqual(got["assessment"]["review"], "passed")

    def on(self, first, n, review="pass"):
        return self.run_it("resume", first, "--review", "on", "and y", write=f"b{n}.py=y = 1", review=review)

    def test_reviewed_accepted_or_taken_back_it_settles_nothing_of_the_work(self):
        """The review found problems in the work, or there was none: that is said whatever became of the answer, or of its fix round."""
        def nothing(said):
            pass

        def accepted(said):
            fix = max(self.rounds())                        # the fix round of it when there was one: what its receipt names
            self.ccx("verify", fix, "--ok", "1")

        def taken_back(said):
            self.ccx("undo", said, "--apply")
        cases = [("pass", nothing, []), ("pass", accepted, []), ("issues,pass", accepted, []), ("not-run", taken_back, None)]
        for n, (review, then, named) in enumerate(cases):
            for work in "issues,issues", None:
                with self.subTest(review, then=then.__name__, work=work):
                    m = f"{n}{'i' if work else 'n'}"
                    more = {"review": work} if work else {}
                    first = self.work_with_problems(*(() if work else ("--review", "off")), write=f"a{m}.py=x = 1", **more)["run_id"]
                    (self.log.parent / "fake-review-count").unlink(missing_ok=True)
                    then(self.answer(first, f"s{m}.py=s = 1", review))
                    got = self.on(first, m)
                    if named is None:                       # as if it had never been: the review saw all that there is
                        self.assertEqual((got["assessment"]["review"], got.get("files_before"), "open_issues" in got), ("passed", None, False))
                    else:
                        self.assertEqual((got["assessment"]["review"], got["files_before"]["files"]), ("issues" if work else "part", [f"a{m}.py"]))
                    self.ccx("verify", got["run_id"], "--ok", "1")

    def test_problems_in_it_stay_known_when_it_is_committed(self):
        self.no_fix_rounds()
        first = self.work_with_problems(review="pass")["run_id"]
        self.answer(first, "s.py=s = 1", "issues")
        self.commit(s_py="s = 1", a_py="x = 1")
        got = self.on(first, 1)
        self.assertEqual((got["assessment"]["review"], "s.py" in (got.get("files_before") or {}).get("files", ())), ("issues", False))

    def test_going_on_from_the_answer_itself(self):
        """What was there before it is no part of any chain that begins with it, and is settled by nobody who looked at it alone."""
        for n, accepted in enumerate((False, True)):
            with self.subTest(accepted=accepted):
                first = self.work_with_problems(write=f"a{n}.py=x = 1")["run_id"]
                said = self.answer(first, f"s{n}.py=s = 1" if accepted else "")
                if accepted:
                    self.ccx("verify", said, "--ok", "1")
                got = self.on(said, n)
                self.assertEqual((got["assessment"]["review"], got["open_issues"]["issues"]), ("issues", [FOUND]))
                self.assertIn(f"a{n}.py", got["files_before"]["files"])
                last = got["run_id"]
                self.run_it("resume", last, "--review", "off", "anything else?")
                got = self.on(last, f"{n}c")
                self.assertEqual((got["assessment"]["review"], got["open_issues"]["issues"]), ("issues", [FOUND]))
                self.ccx("verify", got["run_id"], "--ok", "1")

    def test_going_on_from_its_fix_round(self):
        first = self.work_with_problems(review="issues,issues")["run_id"]
        (self.log.parent / "fake-review-count").unlink(missing_ok=True)
        self.answer(first, "s.py=s = 1", "issues,pass")
        fix = max(self.rounds())
        self.assertNotEqual(self.rec(fix)["resumed_from"], first)
        got = self.on(fix, 1)
        self.assertEqual((got["assessment"]["review"], got["open_issues"]["issues"]), ("issues", [FOUND]))

    def test_what_went_on_from_it_was_reviewed_in_its_own_part_only(self):
        first = self.work_with_problems(review="pass")["run_id"]
        said = self.answer(first, "s.py=s = 1", "not-run")
        self.edited(first)                                  # so the next one counts from its own start
        self.assertEqual(self.on(said, 1)["assessment"]["review"], "part")
        got = self.on(first, 2)
        self.assertEqual((got["assessment"]["review"], got["files_before"]["files"]), ("part", ["s.py"]))

    def test_problems_of_its_fix_round_stay_known_when_the_work_was_accepted(self):
        for n, committed in enumerate((False, True)):
            with self.subTest(committed=committed):
                first = self.work_with_problems(review="issues,issues", write=f"a{n}.py=x = 1")["run_id"]
                (self.log.parent / "fake-review-count").unlink(missing_ok=True)
                self.answer(first, f"s{n}.py=s = 1", "issues,issues")
                fix = max(self.rounds())
                self.assertEqual(self.rec(fix)["open_before"]["run"] in (first, fix), True)
                self.ccx("verify", first, "--ok", "1")
                if committed:
                    self.commit(**{f"s{n}_py": "s = 1", f"a{n}_py": "x = 1"})
                got = self.on(first, n)
                self.assertEqual((got["assessment"]["review"], got["open_issues"]["run"]), ("issues", fix))
                self.ccx("verify", got["run_id"], "--ok", "1")

    def test_problems_of_the_work_stay_known_when_it_has_its_own(self):
        self.no_fix_rounds()
        first = self.work_with_problems()["run_id"]
        self.commit(a_py="x = 1")
        said = self.answer(first, "s.py=s = 1", "issues")
        got = self.on(said, 1)
        self.assertEqual((got["assessment"]["review"], got["open_issues"]["run"]), ("issues", first))
        got = self.on(got["run_id"], 2)
        self.assertEqual((got["assessment"]["review"], got["open_issues"]["run"]), ("issues", first))

    def test_accepted_with_a_later_run_it_is_not_named_again(self):
        first = self.work_with_problems(review="pass")["run_id"]
        said = self.answer(first, "s.py=s = 1", "not-run")
        after = self.on(first, 1)
        self.assertEqual(after["files_before"]["files"], ["s.py"])
        self.ccx("verify", after["run_id"], "--ok", "1")
        self.run_it("resume", said, "--review", "off", "and y", write="b2.py=y = 1")
        self.assertNotIn("s.py", (self.on(after["run_id"], 3).get("files_before") or {}).get("files", ()))

    def test_accepted_it_settles_nothing_of_the_work(self):
        first = self.work_with_problems("--review", "off")["run_id"]
        said = self.answer(first, "s.py=s = 1")
        self.ccx("verify", said, "--ok", "1")
        got = self.run_it("resume", first, "--review", "on", "and y", write="b.py=y = 1", review="pass")
        self.assertEqual(got["files_before"]["files"], ["a.py"])


class TestAQuestionInBetween(Whole):
    def test_is_no_chain_of_its_own_for_the_next_piece(self):
        first = self.work_with_problems("--review", "off")["run_id"]
        asked = self.ask_about(first)["run_id"]
        last = self.run_it("run", "--from", "user", "--to", "codex", "--mode", "write", "--review", "off", "--new", "--after", asked, "and y",
                           write="b.py=y = 1")["run_id"]
        self.ccx("undo", last, "--apply")
        self.assertEqual([(self.work / n).exists() for n in ("a.py", "b.py")], [False, False])
        state, names, _ = handdown._left(self.p, [(r, self.rec(r)) for r in (last, asked, first)], self.work)
        self.assertEqual((state, names), ("UNDONE: its changes were put back", []))


@pytest.mark.parametrize("about, settled, stands", [("r1", False, "r2"), ("r2", False, "r2"), ("r1", True, "r2"), ("r2", True, "r3")])
def test_a_question_about_one_of_two_attempts_makes_no_older_one_the_newest(tmp_path, about, settled, stands):
    """`settled`: the attempt that it is about was accepted before; then the question speaks for itself, as of that attempt."""
    step = {"task": "t", "step": 1, "cwd": str(tmp_path)}
    yes = {about: {"verdict": {"ok": True, "ts": 2.5}}} if settled else {}
    runs = [_rec("r1", ts=1.0, **step, **yes.get("r1", {})), _rec("r2", ts=2.0, **step, **yes.get("r2", {})), _rec("r3", ts=3.0, mode="read", resumed_from=about, **step)]
    (group, latest), = workbench_history.same_work({r["run_id"]: (tmp_path, r) for r in runs})[1]
    assert (sorted(group), latest) == (["r1", "r2", "r3"], stands)
    if not settled:                                    # the same when the answer was said to be right
        runs[2]["verdict"] = {"ok": True, "ts": 3.5}
        assert workbench_history.same_work({r["run_id"]: (tmp_path, r) for r in runs})[1][0][1] == stands


STOPPED = {"mode": "read", "ok": False, "result": {"status": "blocked", "open_questions": ["Which?"]}}


def _statuses(tmp_path, *runs, **step) -> dict:
    """What the workbench says of these runs; `ts`: seconds after the first."""
    p, root, t = Paths(tmp_path / "hub"), tmp_path / "work", time.time() - 100
    (root / ".git").mkdir(parents=True)
    for more in runs:
        rec = {"cwd": str(root), "to": "codex", "kind": "ok", "ok": True, "state": "finished", "attempts": [], "mode": "write",
               "result": {"status": "done", "summary": "x"}, **step, **more, "ts": t + more["ts"]}
        if "verdict" in rec:
            rec["verdict"] = {**rec["verdict"], "ts": t + rec["verdict"]["ts"]}
        (p.runs / rec["run_id"]).mkdir(parents=True)
        ledger.write_record(p.runs / rec["run_id"], rec)
    return {r["run_id"]: r["status"] for r in workbench.Desk(p, root, 7).snapshot()["tasks"]}


@pytest.mark.parametrize("answered", [False, True])
@pytest.mark.parametrize("ok", [True, False])
@pytest.mark.parametrize("running", [False, True])
def test_a_question_that_nobody_waits_for_hides_no_newer_attempt(tmp_path, ok, running, answered):
    """It broke off, and then the attempt that it was about was judged: that one is still older than the next attempt.
    `answered`: it went on from a question that was answered and then dismissed, which the workbench does not list."""
    between = [{"run_id": "r0", "ts": 1.5, "mode": "read", "resumed_from": "r1", "dismissed": True}] if answered else []
    rows = _statuses(tmp_path, {"run_id": "r1", "ts": 0, "verdict": {"ok": ok, "ts": 50}},
                     {"run_id": "r2", "ts": 1, **({"state": "running", "ccx_pid": os.getpid()} if running else {})}, *between,
                     {"run_id": "r3", "ts": 2, "resumed_from": "r0" if answered else "r1", **STOPPED}, task="t", step=1)
    assert (rows["r1"], rows["r3"]) == ("history", "history") and rows["r2"] == ("running" if running else "unverified"), rows


@pytest.mark.parametrize("first", [STOPPED, {"mode": "read"}])
def test_two_questions_about_work_that_was_judged_between_are_no_conflict(tmp_path, first):
    """Both are as new as that work. The last one was asked when it was settled, and so speaks for itself."""
    rows = _statuses(tmp_path, {"run_id": "r1", "ts": 0, "verdict": {"ok": True, "ts": 50 if first is STOPPED else 0.5}},
                     {"run_id": "r2", "ts": 1, "resumed_from": "r1", **first}, {"run_id": "r3", "ts": 60, "mode": "read", "resumed_from": "r1"})
    assert "conflict" not in rows.values() and (rows["r2"], rows["r3"]) == ("history", "unverified"), rows


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="no way to set the time zone of this process")
def test_the_hour_that_comes_twice(tmp_path, monkeypatch):
    """New York, 1 November 2026: at 2:00 the clocks go back to 1:00."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        p, began = Paths(tmp_path), 1793512200.0                      # 1:50, for the first time
        runs = []
        for n in range(3):                                          # 1:50, 1:10, 1:30
            rid = time.strftime("%Y%m%d-%H%M%S-", time.localtime(began + 1200 * n)) + "aaaa"
            (p.runs / rid).mkdir(parents=True)
            runs.append(_rec(rid, ts=began + 1200 * n, resume_chain=n, **({"resumed_from": runs[0]["run_id"]} if n else {})))
            ledger.write_record(p.runs / rid, runs[-1])
        assert [r["run_id"][9:13] for r in runs] == ["0150", "0110", "0130"]
        found = jobcost.in_its_folder(p, runs[0])
        assert sorted(found.values(), key=jobcost.when) == runs
        assert jobcost.root(p, runs[2]) == runs[0]["run_id"]
        assert jobcost.when({"run_id": runs[1]["run_id"]}) < jobcost.when({"run_id": "20261101-030000-aaaa"})       # an old one, without `ts`
    finally:
        monkeypatch.undo()
        time.tzset()


class TestAPipeline(StopResume):
    def test_cut_off_before_it_noted_that_its_fix_passed(self):
        self.cut_off("issues,pass", open_=False)

    def test_cut_off_after_its_fix_did_not_pass(self):
        self.cut_off("issues,issues", open_=True)

    def cut_off(self, review, open_):
        out = self.go("change x to 2", env={"FAKE_REVIEW": review}, code=int(open_))
        fix, again = (self.p.runs / s["run_id"] for s in out["stages"][3:5])
        rec = self.rec(fix.name)
        self.assertEqual(rec["pipeline"].pop("passed", None), None if open_ else True)
        ledger.write_record(fix, rec)
        file = self.hub / "ccx" / "ways" / out["pipeline"] / "pipeline.json"
        doc = json.loads(file.read_text(encoding="utf-8"))
        for cut in False, True:                         # ... or before it wrote down that this review had ended
            if cut:
                doc["progress"]["runs"].pop("review (again)")
                doc["progress"]["running"] = {"stage": "review (again)", "run_id": again.name}
                file.write_text(json.dumps(doc), encoding="utf-8")
            r = self.ccx("run", "--from", "user", "--after", fix.name, "--to", "codex", "--mode", "write", "--review", "off", "more", env=self.env)
            self.assertEqual("open_issues" in json.loads(r.stdout), open_, r.stdout + r.stderr)

    def test_a_verdict_given_while_a_review_is_at_work_stays(self):
        self.env["FAKE_HANG_ONCE_S"] = "8"
        self.conf(preset(review="HANGONCE[r]"))
        proc = self.start("--check", PY_OK)
        self.hanging("r")
        build, = [r for r in map(self.rec, self.runs()) if r["pipeline"]["stage"] == "build"]
        self.assertEqual(self.ccx("verify", build["run_id"], "--ok", "1", env=self.env).returncode, 0)
        self.ended(proc, code=0)
        rec = self.rec(build["run_id"])
        self.assertEqual((rec["review"]["verdict"], (rec.get("verdict") or {}).get("ok")), ("pass", True))

    @property
    def p(self):
        return Paths(self.hub)


@pytest.mark.parametrize("had", [False, True])
def test_what_a_pipeline_found_is_written_when_the_lock_is_busy_and_where_none_can_be_had(tmp_path, had):
    p, rec = Paths(tmp_path), {"run_id": "r1", "kind": "ok", "review": {"verdict": "issues"}, "dismissed": {"ts": 1.0}}
    (p.runs / "r1").mkdir(parents=True)
    ledger.write_record(p.runs / "r1", {"run_id": "r1", "kind": "ok", "review": None})

    def judged(*_):                                 # by whoever has the lock, before it lets go
        ledger.write_record(p.runs / "r1", {"run_id": "r1", "kind": "ok", "verdict": {"ok": True}, "review": None})
        return contextlib.nullcontext()
    busy = [ValueError("could not lock"), ValueError("could not lock")]
    with mock.patch.object(ledger, "verdict_lock", side_effect=[*busy, judged()] if had else ValueError("no locks here")) as lock:
        judged()
        pipeline._note_in(p, rec, "review")
    assert lock.call_count == 3 if had else lock.call_count > 3
    now = ledger.load_run(p, "r1")
    assert (now["review"], now["verdict"], rec["verdict"], "dismissed" in now) == ({"verdict": "issues"}, {"ok": True}, {"ok": True}, False)
