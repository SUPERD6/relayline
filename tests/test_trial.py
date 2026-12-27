"""H11: a formal week-long comparison — balanced halves, both measured the same way (fake CLIs and transcripts)."""
import json
import random
import shutil
import time
import unittest
from pathlib import Path

from ccx import trial
from ccx.config import Paths
from test_report import ReportEnv, iso


class TestAssign(unittest.TestCase):
    def test_keeps_each_bucket_near_the_split(self):
        t = {"id": "t", "rate": 0.5}
        counts = {"self": 0, "delegated": 0}
        orig = trial._counts
        trial._counts = lambda p, t: {trial.bucket("code", 4): dict(counts)}
        try:
            rng = random.Random(3)
            for _ in range(40):
                counts[trial.assign(None, t, "code", 4, rng)] += 1
                self.assertLessEqual(abs(counts["self"] - counts["delegated"]), 1)
        finally:
            trial._counts = orig
        self.assertEqual(counts["self"] + counts["delegated"], 40)


class TestTrial(ReportEnv):
    def test_start_route_both_halves_and_report(self):
        p = Paths(self.hub)
        t = self.j("trial", "start", "--days", "7", "--note", "first week")
        self.assertEqual(t["rate"], 0.5)
        self.assertEqual(self.ccx("trial", "start").returncode != 0, True)          # one at a time
        env = {"CLAUDE_CODE_SESSION_ID": "lead-1"}
        arms = {"self": 0, "delegated": 0}
        for i in range(6):
            out = self.j("run", "--from", "claude", "--to", "codex", "--b", "4", "--kind", "code",
                         f"implement thing {i}", env=env)
            if out.get("delegated") is False:
                arms["self"] += 1
                self.assertIn("trial-", out["advice"])
                self.claude_transcript("lead-1", ts=time.time())
                self.claude_transcript("other-lead", ts=time.time())        # another conversation: not counted
                row = self.j("ab", "done", out["route"]["ab"], "--ok", "1", env=env)
                self.assertEqual(row["trial"], t["id"])
                self.assertEqual(row["messages"], 2)
            else:
                arms["delegated"] += 1
                self.assertEqual(out["route"]["trial"], t["id"])
        self.assertEqual(arms, {"self": 3, "delegated": 3})                 # balanced within the bucket
        # the lead's own built-in helper counts with its conversation (usage events carry the parent)
        from ccx import usage
        sub = self.home_claude / "projects" / "-work" / "lead-1" / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-x.jsonl").write_text(json.dumps({
            "type": "assistant", "isSidechain": True, "sessionId": "lead-1", "timestamp": iso(time.time()),
            "message": {"id": "h1", "model": "claude-haiku-5-5", "usage": {"input_tokens": 7, "output_tokens": 3}}}),
            encoding="utf-8")
        w = usage.window_usage("claude", time.time() - 60, time.time() + 5, set(), "lead-1")
        self.assertEqual(w["messages"], 3, usage.claude_events(time.time() - 60, set()))  # lead-1 (2 messages) + its helper
        self.assertTrue(any(e.get("parent") == "lead-1" for e in usage.claude_events(time.time() - 60, set())))
        s = self.j("trial", "report")
        self.assertEqual(s["arms"]["self"]["n"], 3)
        self.assertEqual(s["arms"]["delegated"]["n"], 3)
        self.assertGreater(s["arms"]["self"]["lead_usd_mean"], 0)
        self.assertGreater(s["arms"]["delegated"]["sub_usd_mean"], 0)
        self.assertFalse(s["enough"])
        self.assertIn("deferred, no conclusion", s["note"])
        md = self.ccx("trial", "report", "--markdown").stdout
        self.assertIn("| Lead spend per task |", md)
        self.j("report", "--no-lead")
        summ = json.loads((self.hub / "ccx" / "report" / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summ["trial"]["arms"]["self"]["n"], 3)
        html = (self.hub / "ccx" / "report" / "index.html").read_text(encoding="utf-8")
        self.assertIn("Formal comparison", html)
        self.assertIsNotNone(self.j("trial", "stop")["stopped"])
        self.assertIsNone(trial.active(p))
        out = self.j("run", "--from", "claude", "--to", "codex", "--b", "4", "after", env=env)
        self.assertNotIn("trial", out.get("route", {}))                     # stopped: back to normal

    def test_the_review_and_every_later_round_count(self):
        """What ccx spent on a delegated task is all of it: before, only the writer's first run counted."""
        import subprocess
        from ccx import ledger
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x", "--allow-empty"]):
            subprocess.run(["git", *args], cwd=self.work, check=True)
        p = Paths(self.hub)
        t = self.j("trial", "start")
        (p.state / "trial.json").write_text(json.dumps({**t, "rate": 0}), encoding="utf-8")         # never the lead's own
        env = {"CLAUDE_CODE_SESSION_ID": "lead-1", "FAKE_REVIEW": "issues,pass", "FAKE_WRITE": f"{self.work / 'a.py'}=x = 1"}
        self.claude_transcript("lead-1", ts=time.time())
        out = self.j("run", "--from", "claude", "--to", "codex", "--b", "4", "--mode", "write", "--review", "on",
                     "write a.py", env=env)
        last = self.j("resume", out["run_id"], "--review", "off", "now more of it", env=env)
        runs = [r for r in ledger.rows(p) if not r.get("type")]
        self.assertGreaterEqual(len(runs), 4, runs)                       # the run, its review, the fix round, the resume
        one, = trial.samples(p, t)
        self.assertNotIn("unmeasured", one)
        self.assertAlmostEqual(one["sub_usd"], sum(r["ae_usd"] for r in runs), places=5)
        self.assertGreater(one["sub_usd"], 2 * runs[0]["ae_usd"])
        self.assertEqual(trial._counts(p, t)["code:b4"]["delegated"], 1)           # the halves count tasks, not rounds
        self.assertEqual((one["ok"], one["judged"]), (True, "none"))
        self.j("verify", last["run_id"], "--ok", "0")                              # the lead judges the last round
        one, = trial.samples(p, t)
        self.assertEqual((one["ok"], one["judged"]), (False, "lead"))
        # rows of an older ccx, whose later rounds kept the trial; and records that are gone or damaged
        rows = [json.loads(x) for x in p.ledger.read_text(encoding="utf-8").splitlines()]
        odd = {"run_id": "20260101-000000-odd", "sessions": 5, "ts": "long ago", "status": "done"}     # a damaged row
        p.ledger.write_text("".join(json.dumps({**r, "trial": t["id"]} if r.get("resume_chain") else r) + "\n"
                                    for r in [odd, *rows]), encoding="utf-8")
        for rid, text in ((last["run_id"], "null"), (out["run_id"], None), (last["run_id"], None)):
            f = p.runs / rid / "run.json"
            f.write_text(text, encoding="utf-8") if text else f.unlink()
            again, = trial.samples(p, t)
            self.assertEqual((again["sub_usd"], again["judged"]), (one["sub_usd"], "lead"), (rid, text))
        shutil.rmtree(p.runs)                                                      # old folders cleared away: by the session
        again, = trial.samples(p, t)
        self.assertEqual(again["sub_usd"], one["sub_usd"])
        self.assertEqual(trial._counts(p, t)["code:b4"]["delegated"], 1)

    def test_a_saving_is_none_once_the_review_counts(self):
        from ccx import ledger
        p, now = Paths(self.hub), time.time()
        t = self.j("trial", "start")
        self.claude_transcript("lead-1", n=1, ts=now - 1000)               # while it was reviewed, long after its own end
        row = {"caller": "claude", "to": "codex", "status": "done", "seconds": 60}
        ledger.append_event(p, {**row, "run_id": "r1", "trial": t["id"], "bucket": "code:b4", "ts": now - 9000,
                                "lead_session": "lead-1", "ae_usd": 1.0})
        ledger.append_event(p, {**row, "run_id": "r2", "label": "review:r1", "caller": "ccx-review", "ts": now - 1100,
                                "ae_usd": 2.0})
        own = {"type": "selfrun", "trial": t["id"], "bucket": "code:b4", "agent": "claude", "ok": True, "seconds": 60,
               "by_request": True, "messages": 1, "lead_session": "own"}
        ledger.append_event(p, {**own, "ae_usd": 2.0, "usage4": {"input_tokens": 5}})
        s = self.j("trial", "report")
        lead = s["arms"]["delegated"]["lead_usd_mean"]
        self.assertGreater(lead, 0)
        self.assertEqual((s["arms"]["delegated"]["sub_usd_mean"], s["arms"]["delegated"]["minutes_mean"]), (3.0, 2.0))
        self.assertAlmostEqual(s["saving_per_task_usd"], -1.0 - lead, places=4)
        ledger.append_event(p, {**own, "model": "new-model", "ae_usd": None, "usage4": {"input_tokens": 5}})
        s = self.j("trial", "report")                                      # no price: left out, not a task that cost $0
        self.assertEqual((s["arms"]["self"]["n"], s["arms"]["self"]["unmeasured"]), (1, 1))
        self.assertIn("no price for claude:new-model", s["unmeasured"][0]["why"])
        ledger.append_event(p, {**row, "run_id": "r3", "trial": t["id"], "bucket": "code:b4", "ae_usd": 1.0})
        self.assertEqual(self.j("trial", "report")["arms"]["delegated"]["unmeasured"], 1)          # it says no time

    def own(self, lead, at, *turns, model="claude-haiku-5-5"):
        """The lead's requests: (when, fresh input[, model])."""
        d = self.home_claude / "projects" / "-work"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{lead}.jsonl", "a", encoding="utf-8") as h:
            for ago, fresh, *other in turns:
                h.write(json.dumps({"type": "assistant", "sessionId": lead, "timestamp": iso(at + ago), "message": {
                    "id": f"{lead}-{ago}", "model": (other or [model])[0],
                    "usage": {"input_tokens": fresh, "output_tokens": 0}}}) + "\n")

    def test_the_lead_doing_it_itself_is_priced_by_request(self):
        """As a delegated task's lead turns are: one of 200k came to $0.02 here and to $0.10 there."""
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        def done(i, *turns):
            self.own(f"self-{i}", now - 100, *turns)
            (p.state / "ab").mkdir(parents=True, exist_ok=True)
            (p.state / "ab" / f"x{i}.json").write_text(json.dumps({
                "id": f"x{i}", "caller": "claude", "ts": now - 110, "b": 4, "would_route": None, "trial": t["id"],
                "bucket": "code:b4", "lead_session": f"self-{i}"}), encoding="utf-8")
            return self.j("ab", "done", f"x{i}", "--ok", "1")["ae_usd"]
        self.assertEqual(done(1, (0, 200_000)), 0.1)
        self.own("lead-1", now - 5000, (0, 200_000))
        ledger.append_event(p, {"run_id": "r1", "trial": t["id"], "bucket": "code:b4", "ts": now - 5010, "seconds": 60,
                                "caller": "claude", "to": "codex", "status": "done", "lead_session": "lead-1", "ae_usd": 0.05})
        self.assertEqual(self.j("trial", "report")["saving_per_task_usd"], -0.05)      # the same request in both
        self.assertEqual(done(2, (0, 10_000), (1, 10_000), (2, 100_000, "claude-sonnet-5-5")), 0.202)      # each its own model
        self.assertIsNone(done(3, (0, 10_000), (1, 10_000), (2, 5, "claude-unheard-of-9")))
        self.assertEqual(self.j("trial", "report")["arms"]["self"]["unmeasured"], 1)
        self.assertEqual(done(4), 0)                                     # nothing of it was found: that is no free one
        # an older ccx's row: one price for all of it, whatever the model and length of each request
        old = {"type": "selfrun", "trial": t["id"], "bucket": "code:b4", "agent": "claude", "ok": True, "seconds": 60, "b": 4,
               "model": "claude-haiku-5-5", "ts": now - 9000}
        ledger.append_event(p, {**old, "usage4": {"input_tokens": 50_000}, "ae_usd": 0.005})
        got = self.j("trial", "report")["arms"]["self"]
        self.assertEqual((got["n"], got["unmeasured"]), (2, 3))
        from ccx import report
        ab, = report.summarize(p, report.collect(p, days=1, include_lead=False))["ab"]
        self.assertEqual((ab["self_n"], ab["self_unknown"]), (2, 3))

    def test_a_turn_of_the_lead_counts_for_one_task(self):
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        def ran(rid, ago, lead="lead-1", **more):
            ledger.append_event(p, {"run_id": rid, "trial": t["id"], "bucket": "code:b4", "ts": now - ago, "seconds": 60,
                                    "caller": "claude", "to": "codex", "status": "done", "lead_session": lead, "ae_usd": 0, **more})
        def lead():
            return {s["run_id"]: s["lead_usd"] for s in trial.samples(p, t) if s["arm"] == "delegated"}
        self.own("lead-1", now - 5000, (0, 200_000), (200, 200_000))
        self.own("lead-9", now - 5000, (200, 200_000))
        ran("r1", 5010)
        self.assertEqual(lead(), {"r1": 0.2})
        ran("r2", 4810)                                                     # begun while the lead may still look at r1
        self.assertEqual(lead(), {"r1": 0.1, "r2": 0.1})
        ran("r3", 4805, trial=None)                                         # one outside the trial takes its turns too
        self.assertEqual(lead(), {"r1": 0.1, "r2": 0.0})
        ran("r4", 4806, "lead-9")                                           # another conversation: nothing to do with it
        self.assertEqual(lead(), {"r1": 0.1, "r2": 0.0, "r4": 0.1})
        # the lead then did one itself: those turns are in that sample already
        own = {"type": "selfrun", "trial": t["id"], "bucket": "code:b4", "agent": "claude", "ok": True, "seconds": 10,
               "ae_usd": 0.1, "usage4": {"input_tokens": 200_000}, "by_request": True, "messages": 1,
               "lead_session": "lead-9"}
        ledger.append_event(p, {**own, "ts": now - 4793})
        self.assertEqual(lead()["r4"], 0.0)
        self.assertEqual([s.get("unmeasured") for s in trial.samples(p, t) if s["arm"] == "self"], [None])
        # one in whose time another task was handed out has that task's turns in it: not known what it cost
        ledger.append_event(p, {**own, "ts": now - 4700, "seconds": 400, "lead_session": "lead-1"})
        self.assertIn("another task", [s.get("unmeasured") for s in trial.samples(p, t) if s["arm"] == "self"][1])

    def test_a_review_of_ccx_begins_nothing(self):
        """A review and its fix round belong to what the lead began before them: another task may have come after that."""
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        def ran(rid, at, seconds=20, lead="lead-1", **more):
            ledger.append_event(p, {"run_id": rid, "trial": t["id"], "bucket": "code:b4", "ts": now - 5000 + at, "ae_usd": 0,
                                    "seconds": seconds, "caller": "claude", "to": "codex", "status": "done",
                                    "sessions": [rid], "session_id": rid, "lead_session": lead, **more})
        def lead():
            return {s["run_id"]: s["lead_usd"] for s in trial.samples(p, t) if s["arm"] == "delegated"}
        self.own("lead-1", now - 5000, *((at, 200_000) for at in (50, 150, 200, 250)))
        ran("r1", 0, 140)
        ran("v1", 141, label="review:r1")
        ran("f1", 165, resume_chain=1, sessions=["r1"], session_id="r1")          # the fix round
        ran("r2", 120, 10)
        self.assertEqual(lead(), {"r1": 0.1, "r2": 0.3})
        own = {"type": "selfrun", "ab_id": "x", "trial": t["id"], "bucket": "code:b4", "agent": "claude", "ok": True, "b": 4,
               "ts": now - 4700, "seconds": 170, "ae_usd": 0.3, "usage4": {"input_tokens": 600_000}, "model": "claude-haiku-5-5"}
        ledger.append_event(p, {**own, "by_request": True, "messages": 3, "lead_session": "lead-1"})
        self.assertEqual(lead(), {"r1": 0.1, "r2": 0.0})
        self.assertEqual([s.get("unmeasured") for s in trial.samples(p, t) if s["arm"] == "self"], [None])
        # the lead asks for more of r1 much later, from another conversation: its turns there are r1's
        self.own("lead-7", now - 5000, (3000, 200_000))
        ran("f2", 2990, lead="lead-7", resume_chain=2, sessions=["r1"], session_id="r1")
        self.assertEqual(lead(), {"r1": 0.2, "r2": 0.0})

    def test_a_self_run_of_an_older_ccx_makes_no_number_wrong(self):
        """Its row does not say which conversation's turns it has: neither it nor the task it began in is known."""
        from ccx import ledger, report
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        ledger.append_event(p, {"run_id": "r1", "trial": t["id"], "bucket": "code:b4", "ts": now - 5000, "seconds": 60, "b": 4,
                                "caller": "claude", "to": "codex", "status": "done", "lead_session": "lead-1", "ae_usd": 0.05})
        self.own("lead-1", now - 5000, (200, 50_000))
        ledger.append_event(p, {"type": "selfrun", "ab_id": "x", "trial": t["id"], "bucket": "code:b4", "agent": "claude", "b": 4,
                                "ok": True, "ts": now - 4600, "seconds": 300, "ae_usd": 0.005, "usage4": {"input_tokens": 50_000},
                                "model": "claude-haiku-5-5"})
        said = [s.get("unmeasured") or "" for s in trial.samples(p, t)]
        self.assertIn("does not say in which conversation", said[0])
        self.assertIn("older ccx", said[1])
        got = report.collect(p, days=1, include_lead=False)["selfruns"]
        self.assertEqual([r["ae_usd"] for r in got], [None])                    # the A/B card leaves out the same

    def test_a_task_that_does_not_say_its_conversation_takes_no_turn_silently(self):
        """`ccx ask`, `ccx batch` and a list's pieces do not: the lead's turn may be for them or not."""
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        row = {"bucket": "code:b4", "seconds": 60, "caller": "claude", "to": "codex", "status": "done", "ae_usd": 0.05}
        ledger.append_event(p, {**row, "run_id": "r1", "trial": t["id"], "ts": now - 5000, "lead_session": "lead-1"})
        self.own("lead-1", now - 5000, (50, 100_000), (200, 200_000))
        ledger.append_event(p, {**row, "run_id": "ask", "ts": now - 4700, "seconds": 20})         # begun after both turns
        got, = trial.samples(p, t)
        self.assertEqual((got["lead_usd"], got.get("unmeasured")), (0.11, None))
        ledger.append_event(p, {**row, "run_id": "ask2", "ts": now - 4900, "seconds": 20})
        got, = trial.samples(p, t)
        self.assertIn("does not say in which conversation", got["unmeasured"])
        ledger.append_event(p, {**row, "run_id": "r2", "ts": now - 4850, "lead_session": "lead-1"})       # the turn is this one's
        got, = trial.samples(p, t)
        self.assertEqual((got["lead_usd"], got.get("unmeasured")), (0.01, None))

    def test_a_self_run_nobody_closed_has_its_turns(self):
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        ledger.append_event(p, {"run_id": "r1", "trial": t["id"], "bucket": "code:b4", "ts": now - 5000, "seconds": 60,
                                "caller": "claude", "to": "codex", "status": "done", "lead_session": "lead-1", "ae_usd": 0.05})
        self.own("lead-1", now - 5000, (50, 100_000), (200, 200_000))
        (p.state / "ab").mkdir(parents=True)
        (p.state / "ab" / "x.json").write_text(json.dumps({"id": "x", "caller": "claude", "ts": now - 4900, "b": 4,
                                                           "trial": t["id"], "bucket": "code:b4", "lead_session": "lead-1"}), encoding="utf-8")
        got, = trial.samples(p, t)
        self.assertEqual((got["lead_usd"], got.get("unmeasured")), (0.01, None))
        # the part of the conversation tagged as another task: its turn is not the first one's too
        (p.state / "ab" / "x.json").unlink()
        self.assertEqual(trial.samples(p, t)[0]["lead_usd"], 0.11)
        self.j("trial", "tag", "--session", "lead-1", "--since", iso(now - 4900))
        self.assertEqual([(s["lead_usd"], s.get("unmeasured")) for s in trial.samples(p, t)], [(0.01, None), (0.1, None)])
        # the whole of it, tagged too, has the turns of both
        self.j("trial", "tag", "--arm", "self", "--session", "lead-1", "--kind", "code", "--b", "4")
        self.assertEqual(trial.samples(p, t)[-1]["unmeasured"], "another task was begun in its time")

    def test_a_tagged_conversation_with_another_task_in_it_is_left_out(self):
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        self.own("lead-1", now - 5000, (0, 100_000), (300, 200_000))
        self.j("trial", "tag", "--session", "lead-1")
        self.assertEqual([(s["lead_usd"], s.get("unmeasured")) for s in trial.samples(p, t)], [(0.11, None)])
        self.j("trial", "tag", "--session", "lead-1", "--since", iso(now - 6000))                 # the same turns, twice
        self.assertEqual(sorted(bool(s.get("unmeasured")) for s in trial.samples(p, t)), [False, True])
        ledger.append_event(p, {"run_id": "r1", "ts": now - 4900, "seconds": 60, "caller": "claude", "to": "codex",
                                "status": "done", "lead_session": "lead-1"})
        self.assertEqual([s.get("unmeasured") for s in trial.samples(p, t)], ["another task was begun in its time"] * 2)

    def test_another_lead_that_goes_on_with_a_task_has_its_turns_there(self):
        from ccx import ledger
        p, now, t = Paths(self.hub), time.time(), self.j("trial", "start")
        row = {"bucket": "code:b4", "seconds": 60, "to": "codex", "status": "done", "ae_usd": 0.05}
        ledger.append_event(p, {**row, "run_id": "r0", "ts": now - 8000, "caller": "codex", "lead_session": "cx",
                                "sessions": ["r0"], "session_id": "r0"})
        ledger.append_event(p, {**row, "run_id": "r1", "ts": now - 5000, "caller": "claude", "lead_session": "lead-1",
                                "trial": t["id"], "sessions": ["r1"], "session_id": "r1"})
        self.own("lead-1", now - 5000, (300, 200_000))
        self.assertEqual(trial.samples(p, t)[0]["lead_usd"], 0.1)
        ledger.append_event(p, {**row, "run_id": "f0", "ts": now - 4800, "caller": "claude", "lead_session": "lead-1",
                                "resume_chain": 1, "sessions": ["r0"], "session_id": "r0"})
        got, = trial.samples(p, t)
        self.assertEqual((got["lead_usd"], got.get("unmeasured")), (0.0, None))
        # begun by the lead before, and carried on by a person in a terminal since: in no lead's conversation then
        self.own("lead-1", now - 5000, (100, 100_000))
        ledger.append_event(p, {**row, "run_id": "c1", "ts": now - 7000, "caller": "claude", "lead_session": "lead-1",
                                "sessions": ["c1"], "session_id": "c1"})
        ledger.append_event(p, {**row, "run_id": "c2", "ts": now - 4950, "caller": "user", "carried_on": "c1",
                                "sessions": ["c2"], "session_id": "c2"})
        got, = trial.samples(p, t)
        self.assertEqual((got["lead_usd"], got.get("unmeasured")), (0.01, None))

    def test_a_damaged_task_with_a_review_is_said_not_a_crash(self):
        from ccx import ledger
        p, t = Paths(self.hub), self.j("trial", "start")
        row = {"trial": t["id"], "bucket": "code:b4", "to": "codex", "status": "done", "ae_usd": 0}
        ledger.append_event(p, {**row, "run_id": "r1", "ts": "?", "caller": "claude", "lead_session": "lead-1"})
        ledger.append_event(p, {**row, "run_id": "v1", "ts": time.time() - 900, "caller": "ccx-review", "label": "review:r1",
                                "trial": None})
        self.assertEqual([s.get("unmeasured") for s in trial.samples(p, t)], ["no start time in its ledger row"])

    def test_a_lead_turn_without_a_price_is_said_in_the_report(self):
        from unittest import mock
        from ccx import report, usage
        p = Paths(self.hub)
        ev = {"ts": time.time() - 60, "agent": "claude", "role": "lead", "session": "s", "usage": {"input_tokens": 90_000}}
        def summary(*models):
            with mock.patch.object(usage, "lead_events", return_value=([{**ev, "model": m} for m in models], [])):
                return report.summarize(p, report.collect(p, days=1))
        known, some = summary("claude-opus-5-5"), summary("claude-opus-5-5", "claude-unheard-of-9")
        self.assertNotIn("requests_cost_open", known["totals"])
        self.assertEqual((some["totals"]["requests_cost_open"], some["totals"]["lead_ae"]), (1, known["totals"]["lead_ae"]))
        self.assertIn("+ unknown", report.render_html(some))
        # a rung that has no price saves nothing on the one below
        from ccx import learn
        real = learn.price_usd
        with mock.patch.object(learn, "price_usd", lambda p, a, m, *r, **k: None if "opus" in (m or "") else real(p, a, m, *r, **k)):
            self.assertIsNone(summary("claude-opus-5-5")["totals"]["lead_one_rung_down_saving"])
        with mock.patch.object(learn, "price_usd", lambda p, a, m, *r, **k: None if m == "sonnet" else real(p, a, m, *r, **k)):
            self.assertIsNone(summary("claude-opus-5-5")["totals"]["lead_one_rung_down_saving"])      # nor below it
            part = summary("claude-opus-5-5", "claude-sonnet-5-6")
        self.assertGreater(part["totals"]["lead_one_rung_down_saving"], 0)                          # sonnet's part alone
        self.assertEqual(part["totals"]["lead_one_rung_down_open"], 1)
        self.assertRegex(report.render_html(part), r"one model rung down would have cost \S+ \+ unknown less")
        self.assertEqual(summary("claude-haiku-5-5")["totals"]["lead_one_rung_down_saving"], 0)         # the lowest already
        self.assertEqual(summary("claude-opus-5-5", "claude-fable-5-1")["totals"]["lead_one_rung_down_open"], 1)   # no rung
        # a helper of the lead whose cost is not known is no cheap task
        helpers = [{**ev, "role": "builtin", "parent": "s", "session": m, "model": m} for m in ("claude-opus-5-5", "claude-unheard-of-9")]
        with mock.patch.object(usage, "lead_events", return_value=(helpers, [])):
            got, = report.summarize(p, report.collect(p, days=1))["compare"]
        self.assertEqual((got["tasks"], got["mean_ae"]), (1, 0.36))

    def test_the_total_saving_counts_tasks(self):
        """The dashboard multiplies the saving per task by the tasks, not by every run and review of them."""
        from unittest import mock
        from ccx import ledger, report
        p = Paths(self.hub)
        row = {"caller": "claude", "to": "codex", "status": "done", "ts": time.time() - 60, "ae_usd": 1.0,
               "usage4": {"input_tokens": 5}}
        for more in ({"run_id": "r1"}, {"run_id": "r2", "label": "review:r1"}, {"run_id": "r3", "resume_chain": 1}):
            ledger.append_event(p, {**row, **more})
        won = {"trial": {"id": "t"}, "enough": True, "saving_per_task_usd": -1.0, "saving_ci95": None}
        with mock.patch.object(report, "_trial", return_value=won):
            s = report.summarize(p, report.collect(p, days=1, include_lead=False))
        self.assertEqual((s["totals"]["saving"], s["totals"]["saving_n"]), (-1.0, 1))

    def test_the_report_compares_whole_tasks_and_leaves_no_one_out_of_the_total(self):
        """The A/B card, the cost per task and the estimated saving left the review out; the total the lead's helpers."""
        from unittest import mock
        from ccx import ledger, report, usage
        p, now = Paths(self.hub), time.time()
        row = {"caller": "claude", "to": "codex", "status": "done", "ts": now - 60, "ae_usd": 1.0, "b": 4,
               "session_id": "x", "sessions": ["x"], "usage4": {"input_tokens": 5, "output_tokens": 100_000}}
        ledger.append_event(p, {"type": "selfrun", "ts": now - 50, "agent": "claude", "ok": True, "b": 4, "ae_usd": 2.0,
                                "by_request": True, "messages": 1, "lead_session": "own"})
        def summary(events=()):
            with mock.patch.object(usage, "lead_events", return_value=(list(events), [])):
                return report.summarize(p, report.collect(p, days=1))
        ledger.append_event(p, {**row, "run_id": "r1"})
        alone = summary()["totals"]["saving"]
        ledger.append_event(p, {**row, "run_id": "r2", "label": "review:r1", "ae_usd": 2.0, "session_id": "y",
                                "sessions": ["y"]})
        ledger.append_event(p, {**row, "run_id": "r3", "resume_chain": 1, "status": "failed", "ae_usd": 0.5,
                                "ts": now - 45})
        ledger.append_event(p, {"type": "verify", "ts": now - 40, "run_id": "r1", "ok": True})
        s = summary()
        self.assertEqual([(a["self_mean"], a["delegated_n"], a["delegated_mean"]) for a in s["ab"]], [(2.0, 1, 3.5)])
        self.assertEqual([(c["tasks"], c["mean_ae"]) for c in s["compare"]], [(1, 3.5)])
        self.assertAlmostEqual(s["totals"]["saving"], alone - 2.5, places=3)       # the same work, for more
        self.assertEqual([r["saving"] is None for r in sorted(s["runs"], key=lambda r: r["run_id"])], [False, True, True])
        said = {"ts": now - 30, "agent": "claude", "session": "s", "model": "claude-opus-5-5",
                "usage": usage.usage_dict(fresh=10_000, out=10_000)}
        t = summary([{**said, "role": "lead"}, {**said, "role": "builtin"}])
        one, t = t["totals"]["lead_ae"], t["totals"]
        self.assertGreater(one, 0)
        self.assertEqual((t["builtin_ae"], t["ae"]), (one, round(3.5 + 2 * one, 4)))
        self.assertAlmostEqual(t["quota_units"], t["sub_quota_units"] + 2 * t["lead_quota_units"], places=5)

    def test_a_lead_model_without_a_price_is_not_free(self):
        self.claude_transcript("lead-2", n=1, ts=time.time(), model="claude-unheard-of-9")
        got = trial._lead(Paths(self.hub), "claude", time.time() - 60, time.time() + 5, "lead-2", set())
        self.assertIn("no price for claude:claude-unheard-of-9", got["unmeasured"])

    def test_a_conversation_an_older_ccx_tagged_without_a_price_is_not_free(self):
        from ccx import ledger
        p, t = Paths(self.hub), self.j("trial", "start")
        row = {"type": "trialtag", "trial": t["id"], "arm": "native", "bucket": "code:b4", "lead_tokens": 100,
               "lead_usd": 0.01, "sub_tokens": 0, "sub_usd": 0.0, "ok": True, "by_request": True}
        for more in ({}, {"lead_usd": 0.0}, {"sub_tokens": 50_000}, {"by_request": False}):
            ledger.append_event(p, {**row, **more})
        self.assertEqual(["unmeasured" in x for x in trial.samples(p, t)], [False, True, True, True])

    def test_no_trial(self):
        self.assertIsNone(self.j("trial", "report")["trial"])
        self.assertNotEqual(self.ccx("trial", "tag", "--session", "x").returncode, 0)

    def test_native_tag_reads_helpers_and_workflow_agents(self):
        from test_report import iso
        t = self.j("trial", "start", "--days", "7")
        now = time.time()
        self.claude_transcript("nat-1", n=2, ts=now)
        base = self.home_claude / "projects" / "-work" / "nat-1" / "subagents"
        for rel, mid in (("agent-h.jsonl", "h1"), ("workflows/wf_ab12/agent-a1.jsonl", "w1"),
                         ("workflows/wf_ab12/agent-a2.jsonl", "w2")):
            f = base / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({
                "type": "assistant", "isSidechain": True, "sessionId": "nat-1", "timestamp": iso(now + 1),
                "message": {"id": mid, "model": "claude-sonnet-5-5",
                            "usage": {"input_tokens": 100, "cache_read_input_tokens": 5000, "output_tokens": 200}}}),
                encoding="utf-8")
        self.claude_transcript("unrelated", n=3, ts=now)                       # another conversation: not read
        row = self.j("trial", "tag", "--arm", "native", "--session", "nat-1", "--kind", "code", "--b", "4",
                     "--ok", "1")
        self.assertEqual((row["trial"], row["arm"], row["bucket"]), (t["id"], "native", "code:b4"))
        self.assertEqual((row["turns"], row["helper_turns"], row["helpers"], row["workflows"]), (2, 3, 3, 1))
        self.assertEqual(row["sub_tokens"], 3 * 5300)
        self.assertGreater(row["sub_usd"], 0)
        self.assertGreater(row["lead_usd"], 0)
        self.assertNotEqual(self.ccx("trial", "tag", "--session", "nat-1").returncode, 0)   # counted once
        self.assertNotEqual(self.ccx("trial", "tag", "--session", "missing").returncode, 0)
        s = self.j("trial", "report")
        self.assertEqual(s["arms"]["native"]["n"], 1)
        self.assertEqual(s["arms"]["native"]["ok_rate"], 1.0)
        self.assertAlmostEqual(s["arms"]["native"]["total_usd_mean"], row["lead_usd"] + row["sub_usd"], places=4)
        self.assertIn("deferred, no conclusion", s["compare"]["native"]["note"])
        md = self.ccx("trial", "report", "--markdown").stdout
        self.assertIn("Claude Code's own helpers / workflow", md)
        self.assertIn("deferred, no conclusion", md)
        # the usage reader ties workflow agents to their conversation too (window_usage for self-runs)
        from ccx import usage
        evs = [e for e in usage.claude_events(now - 60, set()) if e.get("workflow")]
        self.assertEqual({(e["parent"], e["workflow"]) for e in evs}, {("nat-1", "wf_ab12")})


def _s(arm, bucket, usd):
    return {"arm": arm, "bucket": bucket, "lead_usd": usd, "sub_usd": 0.0}


class TestBalanced(unittest.TestCase):
    def test_compares_within_buckets_only(self):
        ss = ([_s("self", "a", 1.0)] * 3 + [_s("delegated", "a", 0.5)]
              + [_s("self", "b", 2.0)] + [_s("delegated", "b", 1.5)] * 3 + [_s("native", "c", 0.1)])
        d = trial.balanced(ss, "delegated")
        # pooled means would say 1.25 vs 1.25 (no saving); within each bucket it saves 0.5
        self.assertAlmostEqual(d["saving_per_task_usd"], 0.5)
        self.assertEqual((d["n_base"], d["n_arm"], d["left_out"]), (4, 4, 0))
        self.assertFalse(d["enough"])
        self.assertIn("deferred, no conclusion", d["note"])
        n = trial.balanced(ss, "native")
        self.assertIsNone(n["saving_per_task_usd"])            # no bucket shared with the lead's own runs
        self.assertEqual(n["left_out"], 5)

    def test_interval_once_enough(self):
        rng = random.Random(5)
        ss = ([_s("self", "a", 1.0 + rng.uniform(-0.2, 0.2)) for _ in range(12)]
              + [_s("native", "a", 0.6 + rng.uniform(-0.2, 0.2)) for _ in range(12)])
        n = trial.balanced(ss, "native")
        self.assertTrue(n["enough"])
        self.assertNotIn("note", n)
        lo, hi = n["saving_ci95"]
        self.assertLess(lo, n["saving_per_task_usd"])
        self.assertLess(n["saving_per_task_usd"], hi)
        self.assertLess(lo, 0.4)
        self.assertGreater(hi, 0.4)
        self.assertGreater(lo, 0)


class TestWalk(unittest.TestCase):
    """A session folder that cannot be listed (removed while walking, or past the Windows path limit) is skipped
    and noted; Path.rglob raised FileNotFoundError / WinError 3 there and ended `ccx trial report`."""
    def test_skips_and_notes_unlistable_folders(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock
        from ccx import usage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("a/x.jsonl", "b/gone/subagents/y.jsonl", "c/locked/z.jsonl", "a/note.txt"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("{}", encoding="utf-8")
            real = os.scandir

            def scandir(path):
                if str(path).endswith("subagents"):
                    raise FileNotFoundError(3, "The system cannot find the path specified", str(path))
                if str(path).endswith("locked"):
                    raise PermissionError(13, "denied", str(path))
                return real(path)
            skipped = []
            with mock.patch.object(usage.os, "scandir", scandir):
                got = sorted(f.name for f in usage.walk(root, "*.jsonl", skipped))
            self.assertEqual(got, ["x.jsonl"])
            self.assertEqual(sorted((d.name, why) for d, why in skipped),
                             [("locked", "files unreadable (PermissionError)"), ("subagents", "files gone")])
            self.assertEqual(list(usage.walk(root / "missing", "*.jsonl", skipped)), [])   # no root: nothing

    def test_sibling_folders_in_rglob_order(self):
        import tempfile
        from pathlib import Path
        from ccx import usage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("top.jsonl", "A/f.jsonl", "A/sub/g.jsonl", "B/f.jsonl", "C/f.jsonl"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("{}", encoding="utf-8")
            want = [f.relative_to(root).as_posix() for f in root.rglob("*.jsonl")]
            got = [f.relative_to(root).as_posix() for f in usage.walk(root, "*.jsonl")]
            self.assertEqual(sorted(got), sorted(want))
            # rglob's depth order differs by Python version (3.12+ lists a level before going deeper), so
            # only sibling folders' order is compared: walk must not reverse it
            siblings = lambda xs: [x for x in xs if x.count("/") == 1]  # noqa: E731
            self.assertEqual(siblings(got), siblings(want))

    def test_session_files_one_bad_folder_entry_and_symlinked_folder(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock
        from ccx import usage
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for name in ("good", "bad", "real"):
                (home / "projects" / name).mkdir(parents=True)
                (home / "projects" / name / "S1.jsonl").write_text("{}", encoding="utf-8")
            linked = False
            try:
                os.symlink(home / "projects" / "real", home / "projects" / "link", target_is_directory=True)
                linked = True
            except (OSError, NotImplementedError):
                pass                       # no symlink privilege (Windows): the rest still runs
            real = os.scandir

            class Entry:
                def __init__(self, e):
                    self._e, self.path, self.name = e, e.path, e.name

                def is_dir(self, follow_symlinks=True):
                    if self.name == "bad":
                        raise PermissionError(13, "denied", self.path)
                    return self._e.is_dir(follow_symlinks=follow_symlinks)

            class Scan:
                def __init__(self, path):
                    self._it = real(path)

                def __enter__(self):
                    return (Entry(e) for e in self._it)

                def __exit__(self, *a):
                    self._it.close()
            skipped = []
            with mock.patch.object(usage.os, "scandir", Scan):
                got = usage.session_files("S1", home, skipped)
            names = sorted(Path(str(f)).parent.name for f in got)
            self.assertEqual(names, sorted(["good", "real"] + (["link"] if linked else [])))
            self.assertEqual([(Path(d).name, r) for d, r in skipped], [("bad", "files unreadable (PermissionError)")])


class TestTrialMissingFiles(ReportEnv):
    def _delegated(self, p, t, run_id, lead, ts):
        from ccx import ledger
        ledger.append_event(p, {"run_id": run_id, "ts": ts, "seconds": 30, "caller": "claude", "to": "codex",
                                "lead_session": lead, "trial": t["id"], "bucket": "code:b4", "ae_usd": 0.01,
                                "status": "done", "sessions": [f"sub-{run_id}"]})

    def test_report_survives_missing_session_folders(self):
        import os
        from unittest import mock
        from ccx import ledger, usage
        p = Paths(self.hub)
        t = self.j("trial", "start", "--days", "7")
        now = time.time()
        self.claude_transcript("lead-ok", ts=now - 5)
        self.claude_transcript("lead-sub", ts=now - 5)
        (self.home_claude / "projects" / "-work" / "lead-sub" / "subagents").mkdir(parents=True)
        self._delegated(p, t, "r-ok", "lead-ok", now - 10)
        self._delegated(p, t, "r-gone", "lead-scratch", now - 10)     # its conversation's files were deleted
        self._delegated(p, t, "r-sub", "lead-sub", now - 10)           # its helpers' folder vanishes mid-walk
        ledger.append_event(p, {"type": "selfrun", "trial": t["id"], "bucket": "code:b4", "ae_usd": 0.02,
                                "usage4": {"input_tokens": 10}, "seconds": 60, "ok": True, "agent": "claude",
                                "by_request": True, "messages": 1, "lead_session": "own"})
        s = self.j("trial", "report")                                   # the real CLI: no crash
        self.assertEqual([u["run_id"] for u in s["unmeasured"]], ["r-gone"])
        self.assertIn("files gone", s["unmeasured"][0]["why"])
        real = os.scandir

        def scandir(path):
            if str(path).endswith(os.path.join("lead-sub", "subagents")):
                raise FileNotFoundError(3, "The system cannot find the path specified", str(path))
            return real(path)
        with mock.patch.object(usage.os, "scandir", scandir):
            s = trial.summarize(p)
        self.assertEqual(sorted(u["run_id"] for u in s["unmeasured"]), ["r-gone", "r-sub"])
        self.assertEqual(s["arms"]["delegated"]["n"], 1)                 # measured only
        self.assertEqual(s["arms"]["delegated"]["unmeasured"], 2)
        self.assertEqual(s["compare"]["delegated"]["n_arm"], 1)          # left out of the comparison too
        self.assertIn("unmeasured and left out", s["note"])
        self.assertGreater(s["arms"]["delegated"]["lead_tokens_mean"], 0)
        md = trial.markdown(s)
        self.assertIn("Unmeasured, left out: delegated r-sub", md)
        self.assertIn("files gone", md)


class TestLeadNotRead(ReportEnv):
    """A lead whose turns could not be read is unmeasured, not a zero spend that makes delegation look cheap."""
    def _delegated(self, p, t, run_id, lead, ts, caller):
        from ccx import ledger
        ledger.append_event(p, {"run_id": run_id, "ts": ts, "seconds": 30, "caller": caller, "to": "claude",
                                "lead_session": lead, "trial": t["id"], "bucket": "code:b4", "ae_usd": 0.01,
                                "status": "done", "sessions": [f"sub-{run_id}"]})

    def test_codex_lead_without_rollout_and_unreadable_claude_file(self):
        import os
        from unittest import mock
        from ccx import usage
        p = Paths(self.hub)
        t = self.j("trial", "start", "--days", "7")
        now = time.time()
        self.codex_rollout("cx-ok", ts=now - 5)
        self.claude_transcript("cl-locked", ts=now - 5)
        self._delegated(p, t, "r-cx-ok", "cx-ok", now - 10, "codex")
        self._delegated(p, t, "r-cx-gone", "cx-gone", now - 10, "codex")   # its rollout file is gone
        self._delegated(p, t, "r-cl-locked", "cl-locked", now - 10, "claude")
        real = Path.stat

        def stat(self_, *a, **k):
            if self_.name == "cl-locked.jsonl":
                raise PermissionError(13, "denied", str(self_))
            return real(self_, *a, **k)
        with mock.patch.object(Path, "stat", stat):
            s = trial.summarize(p)
        why = {u["run_id"]: u["why"] for u in s["unmeasured"]}
        self.assertEqual(sorted(why), ["r-cl-locked", "r-cx-gone"])
        self.assertIn("no lead turns found", why["r-cx-gone"])
        self.assertIn("files unreadable (PermissionError)", why["r-cl-locked"])
        self.assertEqual(s["arms"]["delegated"]["n"], 1)
        self.assertGreater(s["arms"]["delegated"]["lead_tokens_mean"], 0)

    def test_idle_lead_with_readable_files_is_a_real_zero(self):
        from ccx import ledger
        p = Paths(self.hub)
        t = self.j("trial", "start", "--days", "7")
        now = time.time()
        self.claude_transcript("cl-idle", ts=now - 100000)     # readable, but no turns in the run's window
        self.codex_rollout("cx-idle", ts=now - 100000)
        self._delegated(p, t, "r-cl-idle", "cl-idle", now - 10, "claude")
        self._delegated(p, t, "r-cx-idle", "cx-idle", now - 10, "codex")
        ledger.append_event(p, {"type": "selfrun", "trial": t["id"], "bucket": "code:b4", "ae_usd": 0.02,
                                "usage4": {"input_tokens": 10}, "seconds": 60, "ok": True, "agent": "claude",
                                "by_request": True, "messages": 1, "lead_session": "own"})
        s = trial.summarize(p)
        self.assertEqual(s["unmeasured"], [])
        self.assertEqual((s["arms"]["delegated"]["n"], s["arms"]["delegated"]["lead_usd_mean"]), (2, 0.0))

    @unittest.skipUnless(__import__("os").name == "nt", "the 260-character path limit is Windows only")
    def test_file_past_the_path_limit_in_a_shorter_folder(self):
        import os
        import shutil
        import tempfile
        from ccx import usage
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, "\\\\?\\" + os.path.abspath(tmp), True)   # rmtree too needs the prefix
        sid = "0123abcd-0000-4000-8000-00000000abcd"
        base = os.path.join(tmp, "projects")
        folder = os.path.join(base, "x" * max(1, 230 - len(base) - 1))   # under 240, its file over 260
        self.assertLess(len(folder), 240)
        os.makedirs(folder)
        f = os.path.join(folder, f"{sid}.jsonl")
        self.assertGreaterEqual(len(f), 260)
        with open("\\\\?\\" + f, "w", encoding="utf-8") as h:
            h.write(json.dumps({"type": "assistant", "sessionId": sid, "timestamp": "2026-10-25T00:00:00Z",
                                "message": {"id": "m1", "model": "claude-opus-5-5",
                                            "usage": {"input_tokens": 10, "output_tokens": 5}}}) + "\n")
        skipped = []
        evs = usage.claude_events(0.0, set(), home=Path(tmp), skipped=skipped)
        self.assertEqual(([e["session"] for e in evs], skipped), ([sid], []))
        got = list(usage.walk(Path(base), "*.jsonl"))
        self.assertTrue(str(got[0]).startswith("\\\\?\\"), got)


class TestTrialVoid(ReportEnv):
    def test_stop_void_records_reason_and_report_claims_nothing(self):
        p = Paths(self.hub)
        t = self.j("trial", "start", "--days", "7")
        from ccx import ledger
        for i in range(12):
            ledger.append_event(p, {"type": "selfrun", "trial": t["id"], "bucket": "code:b4", "ae_usd": 0.02,
                                    "usage4": {"input_tokens": 10}, "seconds": 60, "ok": True, "agent": "claude",
                                "by_request": True, "messages": 1, "lead_session": "own"})
            ledger.append_event(p, {"type": "trialtag", "trial": t["id"], "arm": "delegated", "bucket": "code:b4", "by_request": True,
                                    "lead_tokens": 5, "lead_usd": 0.001 * (1 + i % 3), "sub_usd": 0.005,
                                    "minutes": 1.0, "ok": True, "agent": "claude", "session": f"s{i}"})
        before = self.j("trial", "report")                               # enough rows: a saving is claimed
        self.assertTrue(before["enough"])
        self.assertIsNotNone(before["saving_per_task_usd"])
        self.assertIn("saving per task", self.ccx("trial", "report", "--markdown").stdout)
        out = self.j("trial", "stop", "--void", "skill text changed mid-trial")
        self.assertEqual(out["void"], "skill text changed mid-trial")
        self.assertIsNone(trial.active(p))
        s = self.j("trial", "report")
        self.assertEqual(s["void"], "skill text changed mid-trial")
        self.assertEqual(s["trial"]["void"], "skill text changed mid-trial")
        self.assertEqual(s["arms"]["self"]["n"], 12)                     # numbers stay visible
        self.assertEqual((s["compare"], s["saving_per_task_usd"], s["enough"]), ({}, None, False))
        self.assertIn("no result is claimed", s["note"])
        md = self.ccx("trial", "report", "--markdown").stdout
        self.assertIn("**Void** — skill text changed mid-trial", md)
        self.assertNotIn("saving per task", md)
        self.j("report", "--no-lead")
        html = (self.hub / "ccx" / "report" / "index.html").read_text(encoding="utf-8")
        self.assertIn("(void)", html)
        summ = json.loads((self.hub / "ccx" / "report" / "summary.json").read_text(encoding="utf-8"))
        self.assertNotEqual(summ.get("saving_kind"), "measured")

    def test_plain_stop_unchanged_and_void_after_stop(self):
        self.j("trial", "start", "--days", "7")
        out = self.j("trial", "stop")
        self.assertIsNotNone(out["stopped"])
        self.assertNotIn("void", out)
        self.assertNotIn("void", self.j("trial", "report"))
        stopped = out["stopped"]
        out = self.j("trial", "stop", "--void", "voided afterwards")     # an ended trial can still be voided
        self.assertEqual((out["void"], out["stopped"]), ("voided afterwards", stopped))
        self.assertEqual(self.j("trial", "report")["void"], "voided afterwards")

    def test_empty_void_reason_is_an_error(self):
        p = Paths(self.hub)
        self.j("trial", "start", "--days", "7")
        r = self.ccx("trial", "stop", "--void", "  ")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--void needs a reason", r.stdout + r.stderr)
        self.assertIsNotNone(trial.active(p))                          # nothing stopped

    def test_next_start_keeps_the_voided_trial(self):
        p = Paths(self.hub)
        first = self.j("trial", "start", "--days", "7")
        self.j("trial", "stop", "--void", "changed mid-trial")
        second = self.j("trial", "start", "--days", "7")
        kept = [json.loads(x) for x in (p.state / "trials.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(k["id"], k.get("void")) for k in kept], [(first["id"], "changed mid-trial")])
        self.assertEqual(trial.active(p)["id"], second["id"])


class TestNoUltracodeInSubRuns(unittest.TestCase):
    def test_settings_flag_and_effort_env(self):
        import os
        from pathlib import Path
        from ccx.agents.claude import claude_invocation
        from ccx.delegate import _child_env
        from test_ccx import FAKES
        old_bin = os.environ.get("CCX_CLAUDE_BIN")
        os.environ["CCX_CLAUDE_BIN"] = str(FAKES / "fake_claude.py")      # never the real CLI in tests
        try:
            inv = claude_invocation(model="m", effort="low", perm=[], cwd=Path("."), prompt="ultracode please",
                                    run_dir=Path("."))
        finally:
            if old_bin is None:
                os.environ.pop("CCX_CLAUDE_BIN")
            else:
                os.environ["CCX_CLAUDE_BIN"] = old_bin
        settings = json.loads(inv.argv[inv.argv.index("--settings") + 1])
        self.assertEqual(settings, {"ultracode": False, "workflowKeywordTriggerEnabled": False})
        old = os.environ.get("CLAUDE_CODE_EFFORT_LEVEL")
        os.environ["CLAUDE_CODE_EFFORT_LEVEL"] = "ultracode"
        try:
            self.assertNotIn("CLAUDE_CODE_EFFORT_LEVEL", _child_env("claude", "r1"))
        finally:
            if old is None:
                os.environ.pop("CLAUDE_CODE_EFFORT_LEVEL")
            else:
                os.environ["CLAUDE_CODE_EFFORT_LEVEL"] = old


if __name__ == "__main__":
    unittest.main()
