"""A job stays one job whoever goes on with it: `ccx run --after` (another agent, another mode), and the caps `--max-usd` /
`--max-tokens`, which count all of its runs. Fake CLIs only."""
import json
import os
import subprocess
import sys
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import board, delegate, jobcost, ledger, needsyou, receipt, ui, unattended  # noqa: E402
from ccx.commands import after, workqueue  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.mcp_jobs import Jobs  # noqa: E402
from ccx.request import Request  # noqa: E402
from ccx.runners import proc_start  # noqa: E402
from test_ccx import Env  # noqa: E402

CHECKPOINT = Path(__file__).resolve().parent.parent / "skills" / "task-checkpoint" / "scripts" / "checkpoint.py"
G = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


class Job(Env):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*G, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*G, "commit", "-qm", "init"], cwd=self.work, check=True)
        self.p = Paths(self.hub)

    def go(self, *args, write="", code=(0, 2), **env):
        if write:
            env["FAKE_WRITE"] = "".join(f"{self.work / name}={text}" for name, text in [write.split("=", 1)])
        r = self.ccx(*args, env=env)
        self.assertIn(r.returncode, code, r.stderr)
        self.err = r.stderr + r.stdout
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {}

    def rec(self, rid):
        return ledger.load_run(self.p, rid)

    def first(self, *args, to="claude", write="half.py=x = 1", **env):
        return self.go("run", "--to", to, "--mode", "write", "--new", *args, "write half.py: x is 1", write=write, **env)["run_id"]

    def after(self, rid, *args, to="codex", words="now other.py", write="other.py=y = 1", **env):
        return self.go("run", "--after", rid, "--to", to, *args, words, write=write, **env)

    def prompts(self, agent, *, review=False):
        return [c["prompt"] for c in self.calls() if c["agent"] == agent and ("[ccx review" in c["prompt"]) == review]


class TestNextLeg(Job):
    def test_another_agent_goes_on_with_the_same_job(self):
        one = self.first("--review", "off", "--label", "mine", "--check", "exit 0")
        out = self.after(one, "--review", "on")
        two = self.rec(out["run_id"])
        self.assertEqual((two["resumed_from"], two["task_id"], two["label"], two["check_cmd"], two["mode"], two["resume_chain"]),
                         (one, one, "mine", "exit 0", "write", 1))
        self.assertEqual(two["went_on_from"], {"run": one, "agent": "claude"})
        self.assertEqual(out["went_on_from"], two["went_on_from"])
        self.assertNotIn("continued_from", out)
        self.assertNotEqual(two["session_id"], self.rec(one)["session_id"])
        self.assertEqual(two["prior_writers"], ["claude"])
        said = self.prompts("codex")[-1]
        for x in ("write half.py: x is 1", "Done by: claude", "half.py", "What to do now", "now other.py"):
            self.assertIn(x, said)
        self.assertLess(said.index("write half.py"), said.index("Done by: claude"))
        review = [c["prompt"] for c in self.calls() if "[ccx review" in c["prompt"]][-1]
        for x in ("write half.py: x is 1", "now other.py", "+x = 1", "+y = 1"):          # all that was asked, and the whole change
            self.assertIn(x, review)

    def test_a_run_that_died_gets_its_second_snapshot_when_this_closes_it(self):
        one = self.first("--review", "off")
        with mock.patch("ccx.snapshots.sweep") as sweep:                       # not recover.sweep, which only closes it (#1971)
            after.begin(self.p, Namespace(after=one, cwd=None, mode=None, review=None))
        sweep.assert_called_once_with(self.p)

    def test_undo_takes_back_the_whole_job(self):
        one = self.first("--review", "off")
        two = self.after(one, "--review", "off")["run_id"]
        self.go("undo", two, "--apply")
        self.assertEqual([x.name for x in self.work.glob("*.py")], ["a.py"])

    def test_what_changed_in_between_is_named(self):
        one = self.first("--review", "off")
        (self.work / "mine.py").write_text("z = 1\n", encoding="utf-8")
        out = self.after(one, "--review", "off")
        self.assertEqual(out["files_before"]["files"], ["half.py"])

    def test_the_review_setting_and_the_reviewer_go_on(self):
        one = self.first("--review", "off")
        self.assertEqual(self.rec(self.after(one)["run_id"])["review_mode"], "off")
        one = self.first("--reviewer", "codex")
        two = self.rec(self.after(one, to="claude", words="again")["run_id"])
        self.assertEqual((two["review_mode"], two["reviewer"]), ("on", "codex"))
        three = self.rec(self.after(one, to="codex")["run_id"])              # who does the work does not review it
        self.assertEqual((three["review_mode"], three.get("reviewer")), ("on", None))

    def test_a_reader_goes_on_as_a_reader_unless_told(self):
        one = self.first("--mode", "read", write="")
        self.assertEqual(self.rec(self.after(one, write="")["run_id"])["mode"], "read")
        self.assertEqual(self.rec(self.after(one, "--mode", "write")["run_id"])["mode"], "write")

    def test_a_third_leg_and_a_resume_know_all_that_was_asked(self):
        one = self.first("--review", "off")
        two = self.after(one, words="second ask")["run_id"]
        self.go("resume", two, "third ask", write="c.py=c = 1")
        last = max(d.name for d in self.p.runs.iterdir() if self.rec(d.name)["resumed_from"] == two)
        self.after(last, to="claude", words="fourth ask")
        said = self.prompts("claude")[-1]
        at = [said.index(x) for x in ("write half.py: x is 1", "second ask", "third ask", "fourth ask")]
        self.assertEqual(at, sorted(at))
        self.assertEqual([said.count(x) for x in ("write half.py: x is 1", "second ask", "third ask")], [1, 1, 1])

    def test_the_first_task_said_again_does_not_drop_what_was_asked_since(self):
        one = self.first("--review", "off")
        two = self.go("resume", one, "also keep Python 3.9")["run_id"]
        three = self.after(two, words="write half.py: x is 1, and then other.py")["run_id"]
        for text in (self.prompts("codex")[-1], (self.p.runs / three / "brief.md").read_text(encoding="utf-8")):
            self.assertIn("also keep Python 3.9", text)
            self.assertIn("and then other.py", text)

    def test_a_task_that_cannot_be_read_any_more_is_said(self):
        one = self.first("--review", "off")
        (self.p.runs / one / "brief.md").unlink()
        self.after(one)
        self.assertIn("can no longer be read", self.prompts("codex")[-1])

    def test_words_of_the_person_named_now_are_read(self):
        one = self.first("--review", "off")
        f = self.hub / "said.txt"
        f.write_text("the person wants tabs", encoding="utf-8")
        self.after(one, "--user-words-file", str(f))
        self.assertIn("the person wants tabs", self.prompts("codex")[-1])

    def test_it_says_who_chose_the_model_and_keeps_no_fallback(self):
        one = self.first("--review", "off", "--no-fallback")
        out = self.go("run", "--after", one, "--to", "codex", "--dry-run", "x")
        self.assertNotIn("resumed", out["rung_why"]["model"])
        self.assertTrue(self.rec(self.after(one)["run_id"])["no_fallback"])

    def test_it_keeps_what_the_job_was_held_to(self):
        def held(rid):
            rec = self.rec(rid)
            return rec.get("held_to"), rec["no_fallback"]
        for say, want in ((["--no-escalate"], {"escalate": False}), (["--subagents", "2"], {"subagents": "2"}),
                          (["--no-subagents", "--context", "off"], {"allow_subagents": False, "subagents": "off", "share_context": "off"})):
            one = self.first("--review", "off", *say)
            two = self.after(one)["run_id"]
            self.assertEqual([held(two), held(self.after(two, to="claude")["run_id"])], [(want, False)] * 2)
        self.assertEqual(held(self.after(self.first("--review", "off", "--no-fallback"))["run_id"]), (None, True))

    def test_what_ccx_chose_itself_holds_for_that_run_only(self):
        said = self.go("ask", "--to", "codex", "is x right?")["run_id"]
        self.assertEqual(self.rec(said)["held_to"], {"escalate": 0})
        self.assertIsNone(self.rec(self.after(said)["run_id"]).get("held_to"))

    def test_what_was_only_taken_over_does_not_outweigh_what_was_said(self):
        one = self.first("--review", "off", "--subagents", "3")
        two = self.after(one, "--no-subagents", "--context", "on")["run_id"]          # said together with another
        ban = {"allow_subagents": False, "subagents": "off"}
        f = self.p.runs / two / "run.json"
        whole = f.read_bytes()
        f.write_bytes(b"{")
        three = self.rec(self.after(one)["run_id"])                                   # goes on past the ban
        self.assertEqual((three["held_to"], three["limits_kept"]), ({"subagents": "3"}, ["subagents"]))
        f.write_bytes(whole)
        self.assertEqual(self.rec(self.after(three["run_id"])["run_id"])["held_to"], ban)
        self.assertEqual(self.rec(self.after(two)["run_id"])["held_to"], ban)
        four = self.rec(self.after(one)["run_id"])                                    # took the ban over, and that is gone then
        self.assertEqual((four["held_to"], four["limits_kept"]), (ban, ["subagents"]))
        for rid in (two, *(r.name for r in self.p.runs.iterdir() if r.name > three["run_id"] and r.name != four["run_id"])):
            (self.p.runs / rid / "run.json").write_bytes(b"{")
        self.assertEqual(self.rec(self.after(four["run_id"])["run_id"])["held_to"], ban)
        fix = Request(to="codex", brief="fix it", review_round=1, subagents="3")      # a review's fix round says nothing new either
        unattended.keep_limits(self.p, fix, self.rec(one))
        self.assertEqual(unattended.limits(fix)["limits_kept"], ["subagents"])

    def test_a_taken_over_no_escalate_holds_where_the_run_that_said_it_is_gone(self):
        one = self.go("ask", "--to", "codex", "is x right?")["run_id"]
        two = self.after(one, "--no-escalate")["run_id"]
        three = self.after(one)["run_id"]
        self.assertEqual(self.rec(three)["limits_kept"], ["escalate"])
        (self.p.runs / two / "run.json").write_bytes(b"{")
        self.assertEqual(self.rec(self.after(three)["run_id"])["held_to"], {"escalate": False})

    def test_context_on_lifts_it_for_the_job(self):
        one = self.first("--review", "off", "--context", "off")
        two = self.after(one, "--context", "on")["run_id"]
        self.assertIsNone(self.rec(two).get("held_to"))
        self.assertIsNone(self.rec(self.go("resume", two, "go on")["run_id"]).get("held_to"))

    def test_no_escalate_is_lifted_only_by_name(self):
        one = self.first("--review", "off", "--no-escalate")
        two = self.after(one)["run_id"]
        self.assertIsNone(self.rec(self.go("resume", two, "--auto-escalate", "go on")["run_id"]).get("held_to"))
        self.assertIsNone(self.rec(self.after(one, to="claude")["run_id"]).get("held_to"))      # and holds for the job from then on

    def test_not_beside_another_agent_on_the_same_job(self):
        one = self.first("--review", "off")
        two = self.after(one)["run_id"]
        three = self.go("resume", two, "go on")["run_id"]
        f = self.p.runs / three / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "state": "running"}), encoding="utf-8")
        with mock.patch("ccx.runners.ccx_alive", lambda r: r.get("run_id") == three):
            for rid in (one, two, three):
                with self.assertRaisesRegex(delegate.SessionBusy, three):
                    delegate.refuse_if_busy(self.p, self.rec(rid))
            delegate.refuse_if_busy(self.p, {**self.rec(one), "mode": "read"})     # a look does not get in its way
            other = self.first("--review", "off", write="d.py=d = 1")
            delegate.refuse_if_busy(self.p, self.rec(other))                       # another job is not in its way

    def test_not_beside_an_agent_of_the_same_job_that_is_not_over_itself(self):
        """Its run is over, a program of its own is not (takeover_run.itself_at_work): whichever run of the job is named."""
        one = self.first("--review", "off")
        two = self.after(one)["run_id"]
        three = self.go("resume", two, "go on")["run_id"]
        f = self.p.runs / three / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "agent_running": [
            {"pid": os.getpid(), "name": "codex", "started": "", "start": proc_start(os.getpid())}]}), encoding="utf-8")
        for rid in (one, two, three):
            with self.subTest(rid=rid), self.assertRaisesRegex(delegate.SessionBusy, f"run {three} is over, but its agent itself still runs"):
                delegate.refuse_if_busy(self.p, self.rec(rid))
            delegate.refuse_if_busy(self.p, self.rec(rid), not_agent=(os.getpid(),))
        delegate.refuse_if_busy(self.p, self.rec(self.first("--review", "off", write="d.py=d = 1")))

    def test_cut_off_before_it_had_a_session_it_starts_again_with_all_of_it(self):
        one = self.first("--review", "off")
        two = self.after(one)["run_id"]
        f = self.p.runs / two / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec.update(session_id=None, attempts=[], state="interrupted", kind="interrupted", ok=False)
        f.write_text(json.dumps(rec), encoding="utf-8")
        self.go("resume", two, "go on", write="other.py=y = 1")
        said = self.prompts("codex")[-1]
        self.assertIn("write half.py: x is 1", said)
        self.assertIn("now other.py", said)

    def test_what_does_not_fit_is_refused_and_nothing_starts(self):
        one = self.first("--review", "off")
        n = len(self.calls())
        for args, words in ((("--seat", "x"), "--after does not go with --seat"), (("--worktree",), "--worktree"),
                            (("--carry-on", "claude"), "--carry-on"), (("--cwd", str(self.hub)), "that run's own folder")):
            self.go("run", "--after", one, "--to", "codex", *args, "x", code=(1, 2, 3))
            self.assertIn(words, self.err)
        self.go("run", "--after", "20200101-000000-abcd", "--to", "codex", "x", code=(1, 2, 3))
        self.assertIn("no ccx run", self.err)
        self.assertEqual(len(self.calls()), n)

    def test_a_few_words_do_not_make_it_a_small_job(self):
        one = self.first("--review", "off")
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "lead-1"}                # a lead that lets ccx choose
        self.assertIn("do-it-yourself", self.go("run", "--to", "auto", "--dry-run", "go on", **env)["advice"])
        out = self.go("run", "--after", one, "--to", "auto", "--dry-run", "go on", **env)
        self.assertNotIn("advice", out)
        self.assertTrue(out["first_rung"])
        for key in ("routing.default=self_first", "routing.small_self_run=true"):
            self.ccx("config", "set", *key.split("="))
            self.assertTrue(self.go("run", "--after", one, "--to", "auto", "--dry-run", "go on", **env).get("first_rung"), key)

    def test_the_folder_of_the_job_not_the_one_asked_from(self):
        one = self.first("--review", "off")
        job, self.work = self.work, self.hub
        self.addCleanup(setattr, self, "work", job)
        r = self.ccx("run", "--after", one, "--to", "codex", "--review", "off", "now other.py",
                     env={"FAKE_WRITE": f"{job / 'other.py'}=y = 1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(self.rec(json.loads(r.stdout)["run_id"])["cwd"]).resolve(), job.resolve())


class TestCap(Job):
    def cost(self, rid):
        return self.rec(rid)["attempts"][0]["ae_usd"]

    def test_a_cap_named_once_holds_for_the_resume_too(self):
        one = self.first("--review", "off", "--max-usd", "0.5", "--max-tokens", "900000")
        two = self.go("resume", one, "go on")
        rec = self.rec(two["run_id"])
        self.assertEqual((rec["max_usd_cap"], rec["max_tokens_cap"], rec["caps_given"]), (0.5, 900000, ["max_usd", "max_tokens"]))
        self.assertAlmostEqual(rec["max_usd_chain"][0], self.cost(one))
        self.assertAlmostEqual(two["cap_used"]["usd"], self.cost(one) + self.cost(two["run_id"]), places=3)
        self.assertGreater(rec["cap_chain"]["tokens"], 0)

    def test_every_run_of_the_job_counts_whoever_did_it(self):
        one = self.first("--review", "on")
        two = self.after(one)["run_id"]
        side = self.go("resume", one, "a second look")["run_id"]                    # beside the one that goes on now
        three = self.rec(self.go("resume", two, "--max-usd", "5", "go on")["run_id"])
        job = [self.rec(x) for x in (one, two, side)]
        want = sum(self.cost(r["run_id"]) + ((r.get("review") or {}).get("usd") or 0) for r in job)
        self.assertGreater((job[0]["review"] or {}).get("usd") or 0, 0)
        self.assertAlmostEqual(three["max_usd_chain"][0], want, places=3)

    def test_a_used_up_cap_starts_nothing_and_says_how_to_go_on(self):
        one = self.first("--review", "off", "--max-usd", "0.0000001")
        n = len(self.calls())
        for args in (("resume", one, "go on"), ("resume", one, "--bg", "go on"), ("run", "--after", one, "--to", "codex", "go on"),
                     ("run", "--after", one, "--to", "codex", "--bg", "go on"), ("resume", one, "--max-usd", "0.0000002", "go on")):
            self.go(*args, code=(1, 3))
            self.assertIn("nothing was started: this job has used $", self.err, args)
            self.assertIn("--max-usd N (0 = no limit)", self.err)
        self.assertEqual(len(self.calls()), n)
        self.assertEqual(self.rec(self.go("resume", one, "--max-usd", "5", "go on")["run_id"])["max_usd_cap"], 5)

    def test_no_limit_stays_so(self):
        self.ccx("config", "set", "run.max_usd", "0.0000001")
        one = self.first("--review", "off", "--max-usd", "0")
        two = self.rec(self.go("resume", one, "go on")["run_id"])
        self.assertIsNone(two.get("max_usd_cap"))
        self.assertEqual(two["caps_given"], ["max_usd"])

    def test_the_cap_counts_the_whole_job_whatever_the_run_is_called(self):
        one = self.first("--review", "off", "--max-usd", "0.001")
        before = len(self.calls())
        self.after(one, "--label", "q:q1", code=(3,))
        self.assertIn("nothing was started: this job has used", self.err)
        self.assertEqual(len(self.calls()), before)

    def test_a_cap_from_the_settings_is_the_one_of_now(self):
        self.ccx("config", "set", "run.max_usd", "0.0000001")
        one = self.first("--review", "off")
        self.assertEqual(self.rec(one)["caps_given"], [])
        self.go("resume", one, "go on", code=(1, 3))
        self.assertIn("this job has used $", self.err)
        self.ccx("config", "set", "run.max_usd", "3")
        self.assertEqual(self.rec(self.go("resume", one, "go on")["run_id"])["max_usd_cap"], 3)

    def test_a_fix_round_is_not_counted_twice(self):
        out = self.go("run", "--to", "codex", "--mode", "write", "--new", "--review", "on", "--max-usd", "5", "write half.py",
                      write="half.py=x = 1", FAKE_REVIEW="issues,pass")
        fix, first = self.rec(out["run_id"]), self.rec(out["fixed_after_review_of"])
        before = self.cost(first["run_id"]) + first["review"]["usd"]
        self.assertAlmostEqual(fix["max_usd_chain"][0], before)
        two = self.rec(self.go("resume", fix["run_id"], "go on")["run_id"])
        self.assertAlmostEqual(two["max_usd_chain"][0], before + self.cost(fix["run_id"]) + fix["review"]["usd"], places=3)
        self.assertEqual(two["max_usd_cap"], 5)

    def test_another_task_in_the_same_session_starts_at_nothing(self):
        one = self.first("--review", "off", "--max-usd", "0.0000001")
        rec = self.rec(one)
        self.assertEqual(jobcost.before(self.p, {**rec, "run_id": "20990101-000000-abcd", "continued": True, "resumed_from": one,
                                                 "attempts": []})["chain_usd"], 0)

    def test_a_record_that_is_gone_is_counted_from_the_ledger(self):
        one = self.first("--review", "off")
        two = self.go("resume", one, "go on")["run_id"]
        want = self.cost(one) + self.cost(two)
        (self.p.runs / one / "run.json").unlink()
        got = jobcost.before(self.p, self.rec(two))
        self.assertAlmostEqual(got["chain_usd"], want, places=5)
        self.assertEqual(got["chain_unknown"], 0)
        rows = [x for x in self.p.ledger.read_text(encoding="utf-8").splitlines() if json.loads(x).get("run_id") != one]
        self.p.ledger.write_text("\n".join(rows) + "\n", encoding="utf-8")
        self.assertEqual(jobcost.before(self.p, self.rec(two))["chain_unknown"], 1)          # not known, not nothing

    def test_the_cap_named_last_holds_whichever_run_is_named(self):
        one = self.first("--review", "off", "--max-usd", "9")
        self.go("resume", one, "--max-usd", "1.6", "go on")
        self.assertEqual(self.rec(self.go("resume", one, "go on")["run_id"])["max_usd_cap"], 1.6)
        one = self.first("--review", "off", "--max-usd", "0.0000001")
        self.go("resume", one, "--max-usd", "5", "go on")
        self.assertEqual(self.rec(self.go("resume", one, "go on")["run_id"])["max_usd_cap"], 5)

    def test_runs_begun_in_one_second_keep_their_order(self):
        """Their ids say nothing about which was first: what follows the second in an id is random."""
        ids = [f"20260101-120000-{x}" for x in ("ffff", "8888", "0000")]
        for n, rid in enumerate(ids):
            (self.p.runs / rid).mkdir(parents=True)
            rec = {"run_id": rid, "ts": 1000.0 + n / 10, "attempts": [], "sessions": ["s"], "caps_named": ["max_usd"],
                   "max_usd_cap": n + 1, **({"resumed_from": ids[n - 1], "resume_chain": n} if n else {})}
            (self.p.runs / rid / "run.json").write_text(json.dumps(rec), encoding="utf-8")
            with self.p.ledger.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        last = self.rec(ids[2])
        self.assertEqual({jobcost.root(self.p, self.rec(rid)) for rid in ids}, {ids[0]})
        self.assertEqual(jobcost.named_last(jobcost.runs(self.p, last)[0], "max_usd")["max_usd_cap"], 3)
        self.assertEqual(jobcost.last_id(self.p, "s"), ids[2])
        self.assertEqual(jobcost.last_id(self.p, "s", last), ids[1])

    def test_a_leg_that_carried_the_conversation_on_counts(self):
        """Seen from the first run and from the leg: the ledger row of a run that has ended says which conversation it took over."""
        one, two = self.first("--review", "off"), self.first("--review", "off", to="codex", write="other.py=y = 1")
        f = self.p.runs / two / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        rec["route"] = {**(rec.get("route") or {}), "carried_on": {"from": "claude", "session": self.rec(one)["session_id"]}}
        f.write_text(json.dumps(rec), encoding="utf-8")
        rows = [json.loads(x) for x in self.p.ledger.read_text(encoding="utf-8").splitlines()]
        rows = [ledger._slim(rec) if r.get("run_id") == two else r for r in rows]
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        for rid in (one, two):
            self.assertAlmostEqual(jobcost.before(self.p, self.rec(rid))["chain_usd"], self.cost(one) + self.cost(two), places=5)
        leg, both = {**self.rec(two), "cap_chain": None}, self.cost(one) + self.cost(two)
        (self.p.runs / one / "run.json").write_text("{", encoding="utf-8")      # damaged: its row still says what it cost, once
        got = jobcost.before(self.p, leg)
        self.assertAlmostEqual(got["chain_usd"], both, places=5)
        self.assertEqual(got["chain_unknown"], 0)
        rows = [{**r, "carried_on": "s"} if r.get("run_id") == one else r for r in rows]       # and it had gone on from another
        self.p.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.assertEqual(jobcost.before(self.p, leg)["chain_unknown"], 1)

    def test_a_run_before_the_one_that_is_gone_is_not_known(self):
        one = self.first("--review", "off")
        two = self.go("resume", one, "go on")["run_id"]
        three = self.go("resume", two, "go on")["run_id"]
        (self.p.runs / two / "run.json").unlink()
        self.assertEqual(jobcost.before(self.p, self.rec(three))["chain_unknown"], 1)

    def test_a_review_that_was_dropped_counts(self):
        one = self.first("--review", "off")
        row = {"run_id": "20990101-000000-aaaa", "label": f"review:{one}", "ae_usd": 0.5, "usage": {"input": 10, "cached": 5, "output": 1}}
        was = jobcost.before(self.p, self.rec(one))
        with self.p.ledger.open("a", encoding="utf-8", newline="") as f:
            f.write(json.dumps(row) + "\n")
        got = jobcost.before(self.p, {**self.rec(one), "review": {"verdict": "pass", "usd": 0.5, "used": {"tokens": 16, "cache_reads": 5}}})
        self.assertAlmostEqual(got["chain_usd"] - was["chain_usd"], 0.5)                          # once, not twice
        self.assertEqual((got["chain_tokens"] - was["chain_tokens"], got["chain_cache_reads"] - was["chain_cache_reads"]), (16, 5))

    def test_a_review_that_was_dropped_counts_once_for_the_job(self):
        one = self.first("--review", "off", "--max-usd", "5")
        was = jobcost.before(self.p, self.rec(one))
        dropped = {**self.rec(one), "review_dropped": {"usd": 0.5, "tokens": 16}}
        self.assertAlmostEqual(jobcost.before(self.p, dropped)["chain_usd"] - was["chain_usd"], 0.5)      # its record has it
        row = {"run_id": "r-review", "label": f"review:{one}", "agent": "codex", "ae_usd": 0.5, "usage": {"input": 9, "cached": 5, "output": 2}}
        with open(self.p.ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        self.assertAlmostEqual(jobcost.before(self.p, dropped)["chain_usd"] - was["chain_usd"], 0.5)      # and the ledger, too
        self.assertAlmostEqual(receipt._spent(dropped) - receipt._spent(self.rec(one)), 0.5)               # within the run itself
        self.assertEqual(receipt._tokens(dropped)["tokens"] - receipt._tokens(self.rec(one))["tokens"], 16)
        for of in (workqueue._item_cost, ui._usd, Jobs._usd):                        # a queue's budgets, the page, a tool's answer
            self.assertAlmostEqual(of(dropped) - of(self.rec(one)), 0.5, msg=of)
        self.assertIn("$1.6000", board.post_run(self.p.hub / "board.jsonl", {"run_id": "r-x", "attempts": [{"ae_usd": 1.0, "usage": {"input": 1}}],
                                                "review": {"usd": 0.1}, "review_dropped": {"usd": 0.5}}, "finished")["text"])

    def test_a_dropped_review_of_unknown_cost_is_said(self):
        done = mock.Mock(is_alive=lambda: False)
        rec = {"run_id": "r", "attempts": [], "review_dropped": {"usd": 0.1, "tokens": 5, "usd_unknown": 1, "by": "codex:x"}}
        delegate._finish_review({"thread": done, "cancel": mock.Mock(), "run_id": "r",
                                 "shadow": {"review": {"usd": 0, "usd_unknown": 1, "used_unknown": 1}}}, rec, self.p, keep=False)
        self.assertEqual(rec["review_dropped"], {"usd": 0.1, "tokens": 5, "usd_unknown": 2, "used_unknown": 1, "by": "codex:x"})
        self.assertEqual(receipt._unknown(rec), 2)
        self.assertTrue(workqueue._cost_unknown(self.p, rec))

    def test_what_a_button_starts_has_a_higher_cap(self):
        out = self.go("run", "--to", "claude", "--mode", "write", "--new", "--no-escalate", "--no-fallback", "--check", "exit 1", "--review", "on",
                      "--max-usd", "0.0000001", "write half.py", write="half.py=x = 1")
        rec = self.rec(out["run_id"])
        self.assertEqual(rec["kind"], "check_failed")
        argv = next(b["argv"] for b in needsyou._act(rec, None, 0, None)["buttons"] if b.get("argv", ["", ""])[1] == "resume")
        self.assertEqual(argv[-2], "--max-usd")
        self.assertGreater(float(argv[-1]), self.cost(out["run_id"]))
        self.go(*argv[1:])
        stopped = needsyou._act({**rec, "kind": "max_usd"}, None, 0, None)["buttons"][-1]
        self.assertGreater(float(stopped["usd"]), self.cost(out["run_id"]))
        own = needsyou._act({**rec, "kind": "over_budget"}, None, 0, None)["buttons"][-1]
        self.assertEqual((own["argv"][3:6], own.get("usd")), (["--budget", "{usd}", "--max-usd"], None))
        self.assertEqual(jobcost.raised(self.rec(self.first("--review", "off"))), [])
        self.assertEqual(jobcost.raised({"max_usd_cap": 1, "review": {"usd": 0.9}, "review_dropped": {"usd": 0.3}}), ["--max-usd", "2.2"])

    def test_a_step_of_a_long_task_is_one_job_too(self):
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        one = self.first("--task", task, "--step", "1", "--review", "off", "--no-fallback", "--max-usd", "5", "--no-escalate",
                         "--no-subagents", "--context", "off", FAKE_STATUS_CLAUDE="quota_real", to="codex", FAKE_STATUS_CODEX="quota_real")
        out = self.go("task", "resume", task)
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["resumed_from"], rec["to"], rec["max_usd_cap"]), (one, "claude", 5))
        held = {"allow_subagents": False, "subagents": "off", "escalate": False, "share_context": "off"}
        self.assertEqual(rec["held_to"], held)
        out = self.go("task", "resume", task)                 # the same session again
        self.assertIn("do not start sub-agents of your own", self.calls()[-1]["prompt"])
        f = self.p.runs / one / "run.json"                                         # where it was named
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "max_usd_cap": 0.0000001}), encoding="utf-8")
        self.go("task", "resume", task, code=(1, 3))
        self.assertIn(f"ccx resume {out['run_id']} --max-usd N", self.err)

    def test_a_step_whose_folder_is_gone_keeps_its_cap(self):
        task = subprocess.run([sys.executable, str(CHECKPOINT), "init", "--title", "long job", "--step", "part a"], cwd=self.work,
                              env=self.env, check=True, capture_output=True, text=True).stdout.strip()
        one = self.first("--task", task, "--step", "1", "--mode", "read", "--no-fallback", "--max-usd", "5", to="codex", write="",
                         FAKE_STATUS_CODEX="quota_real")
        f = self.p.runs / one / "run.json"
        rec = {**json.loads(f.read_text(encoding="utf-8")), "cwd": str(self.work / "gone"), "held_to": {"escalate": False}}
        own = {"pid": os.getpid(), "name": "codex", "started": "", "start": proc_start(os.getpid())}
        f.write_text(json.dumps({**rec, "agent_running": [own]}), encoding="utf-8")                # its agent is not over itself
        runs = len(list(self.p.runs.iterdir()))
        self.go("task", "resume", task, code=(1, 3))
        self.assertIn("agent itself still runs", self.err)
        self.assertEqual(len(list(self.p.runs.iterdir())), runs)
        f.write_text(json.dumps(rec), encoding="utf-8")
        got = self.rec(self.go("task", "resume", task)["run_id"])
        self.assertEqual((got["max_usd_cap"], got["mode"], got.get("resumed_from"), got["held_to"]), (5, "read", None, {"escalate": False}))
        f.write_text(json.dumps({**rec, "max_usd_cap": 0.0000001, "review": {"usd": 1.0}}), encoding="utf-8")
        with self.p.ledger.open("w", encoding="utf-8", newline="") as out:            # the step's only run again
            out.write(json.dumps(ledger._slim(rec)) + "\n")
        self.go("task", "resume", task, code=(1, 3))
        self.assertIn("nothing was started: this job has used $1.0", self.err)
        f.unlink()                                   # the cap it had is said nowhere else: the row does not hold it
        runs = len(list(self.p.runs.iterdir()))
        self.go("task", "resume", task, code=(1, 3))
        self.assertIn("the job limits cannot be checked", self.err)
        self.assertIn(one, self.err)
        self.assertEqual(len([d for d in self.p.runs.iterdir() if (d / "run.json").exists()]), runs - 1)

    def test_a_late_review_counts(self):
        one = self.first("--review", "off")
        f = self.p.runs / one / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "review": {"verdict": "pass", "usd": 0.25, "used": {"tokens": 7, "cache_reads": 2}}}), encoding="utf-8")
        got = jobcost.before(self.p, self.rec(one))
        self.assertAlmostEqual(got["chain_usd"], self.cost(one) + 0.25)
        req = Request(to="codex", brief="x", max_usd=0.2)
        with self.assertRaises(jobcost.JobSpent):
            jobcost.take_over(self.p, req, self.rec(one))


del Job, Env
if __name__ == "__main__":
    unittest.main()
