"""The other calls of the one interface that do something (ccx/apidoes.py, ccx/filemoves.py) with fake AIs: go_on, stop, accept,
undo with confirm, answer. None of them acts on what the caller has not seen, and none acts twice."""
import contextlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest import mock

from ccx import (adopt, apidoes, apijobs, apistart, decisions, events, filemoves, handoff_store, joblimits, keptgit, ledger,
                 mcp_jobs, notin, onlyperson, owed, queue, queuecopy, runners, stop, ui, whochanged)
from ccx.api import Api
from ccx.apistart import Starts
from test_api_starts import LINE, ME, Caller, Calls
from test_ccx import FAKES
from test_stop import wait_for


HANGS = {"FAKE_STATUS": "hang", "FAKE_HANG_S": "60"}


def writes(what="a.py=x = 1", **env):
    return mock.patch.dict(os.environ, {"FAKE_WRITE": what, **env})


class Writes(Calls):
    def begin(self, task="add x to a.py", caller=ME, rid=None, **wish):
        plan = self.ask("plan", caller, wish={"task": task, "mode": "write", "to": {"agent": "codex"}, **wish})["plan"]
        self.count = getattr(self, "count", 0) + 1
        return self.ask("start", caller, plan=plan["id"], request_id=rid or f"s{self.count}")["done"]["job"]["id"]

    def made(self, what="a.py=x = 1", caller=ME, **wish):
        """A job that changed files, to its end."""
        with writes(what):
            return self.ended(self.begin(caller=caller, **wish), caller)

    def copied(self, what="b.py=y = 2"):
        """One that ran in a copy, because another was writing in the folder meanwhile."""
        with writes(**HANGS):
            first = self.begin()
        with writes(what):
            row = self.ended(self.begin("add y to b.py"))
        self.ask("stop", job=first, request_id="free")
        self.assertEqual(self.ended(first)["state"], "stopped")        # until then it is in the way
        self.assertEqual((row["in_folder"], (self.work / "b.py").exists()), ("no", False))
        return row

    def commit(self, **files):
        for name, text in files.items():
            (self.work / name.replace("_", ".")).write_text(text, encoding="utf-8", newline="")
        subprocess.run(["git", "add", "."], cwd=self.work, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-qm", "more"], cwd=self.work, check=True, capture_output=True)

    def rounds(self):
        """The runs that are no reviews."""
        return [r for r in self.runs() if not str(ledger.load_run(self.p, r).get("label")).startswith("review:")]

    def steps(self, jid, caller=ME):
        return [(s["what"], s["who"]) for s in self.ask("job", caller, id=jid).get("steps", [])]


class TestGoOn(Writes):
    def test_the_same_job_goes_on_once(self):
        row = self.made()
        self.no("changed", "go_on", job=row["id"], seen="r-old", say="and y", request_id="g0")
        with writes("a.py=x = 3"):
            got = self.ask("go_on", job=row["id"], seen=row["rev"], say="make it 3", request_id="g1")["done"]
            again = self.ask("go_on", job=row["id"], seen=row["rev"], say="make it 3", request_id="g1")["done"]
        self.assertEqual((got["did"], got["job"]["id"], again["job"]["id"]), (True, row["id"], row["id"]))
        after = self.ended(row["id"])
        self.assertEqual((len(self.rounds()), (self.work / "a.py").read_text(), after["title"]), (2, "x = 3", "add x to a.py"))
        self.assertNotEqual(after["rev"], row["rev"])
        self.assertEqual(self.ask("job", id=self.rounds()[1])["job"]["id"], row["id"])          # the later round's own id
        self.no("bad_request", "go_on", job=row["id"], seen=after["rev"], say="other words", request_id="g1")

    def test_somebody_else_takes_over(self):
        row = self.made()
        with writes("a.py=x = 4"):
            got = self.ask("go_on", job=row["id"], seen=row["rev"], to={"agent": "claude"}, request_id="g")["done"]["job"]
        self.assertEqual((got["id"], self.ended(row["id"])["by"]["agent"]), (row["id"], "claude"))

    def test_first_say_then_do(self):
        plan = self.ask("plan", wish={"task": "add x to a.py", "to": {"agent": "codex"}, "tell_first": True})["plan"]
        self.assertEqual(plan["mode"], "read")
        row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        with writes():
            self.ask("go_on", job=row["id"], seen=row["rev"], say="yes, do it", mode="write", request_id="2")
        after = self.ended(row["id"])
        self.assertEqual((after["mode"], after["by"]["agent"], (self.work / "a.py").exists()), ("write", "codex", True))

    def who_took_part(self):
        return {ledger.load_run(self.p, r).get("agent") for r in self.runs()}

    def test_who_takes_no_part_stays_out_of_what_goes_on(self):
        """Said of the job, not of its first round: the one who works, the one who takes over and the reviewer."""
        wish = {"task": "add x to a.py", "to": {"agent": "codex"}, "tell_first": True}
        seldom = self.ask("plan", wish={**wish, "tell_first": False, "mode": "write"})["plan"]["reviewer"]["agent"]
        plan = self.ask("plan", wish={**wish, "not_these": [seldom]})["plan"]
        row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        for n, say in enumerate(("yes, do it", "and once more")):
            with writes(f"a.py=x = {n}"):
                self.ask("go_on", job=row["id"], seen=row["rev"], say=say, mode="write", request_id=f"g{n}")
            row = self.ended(row["id"])
            self.assertNotEqual(row["reviewer"]["agent"], seldom)
        self.assertNotIn(seldom, self.who_took_part())
        self.assertTrue(all(ledger.load_run(self.p, r)["no_fallback"] for r in self.rounds()))

    def test_a_named_reviewer_and_check_hold_after_it_said_what_it_means_to_do(self):
        plan = self.ask("plan", wish={"task": "add x to a.py", "to": {"agent": "codex"}, "tell_first": True, "check": "fine",
                                      "reviewer": {"agent": "claude", "model": "opus", "effort": "high"}})["plan"]
        row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        for n in range(2):
            with writes(f"a.py=x = {n}"):
                self.ask("go_on", job=row["id"], seen=row["rev"], say="yes, do it", mode="write", request_id=f"g{n}")
            row, rec = self.ended(row["id"]), ledger.load_run(self.p, self.rounds()[-1])
            self.assertEqual((row["reviewer"], rec["check"]["passed"]), ({"agent": "claude", "model": "opus", "effort": "high"}, True))

    def told_first(self, **wish):
        """A job that has only said what it means to do so far; the run to go on from."""
        plan = self.ask("plan", wish={"task": "add x to a.py", "to": {"agent": "codex"}, "tell_first": True, **wish})["plan"]
        return self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])

    def terminal(self, *args, what="a.py=" + "x = 1\n" * 60, code=0, **env):
        with writes(what, **env):
            r = subprocess.run([sys.executable, str(Path(__file__).parents[1] / "ccx.py"), *args], cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, code, r.stderr + r.stdout)
        return json.loads(r.stdout) if r.stdout.startswith("{") else r.stdout

    def by_an_ai(self, **a):
        """Through the tool that an AI has in this project, to its end."""
        state = self.p.state / "handoff"
        self.terminal("autonomy", "set", "L2", "--project", str(self.work))
        handoff_store.init(state, "one", self.work, ("claude", "codex"))
        jobs = mcp_jobs.Jobs(state, "one", "claude", "write", rules_ok=True)
        with writes("a.py=" + "x = 2\n" * 60):
            rid = jobs.run(a, threading.Event())["id"]
            while (now := jobs.show({"id": rid, "wait": 20}, threading.Event()))["state"] == "running":
                pass
        self.assertEqual(now["state"], "done", now)
        return ledger.load_run(self.p, rid)

    def claude_ran(self):
        return [r for r in self.runs() if ledger.load_run(self.p, r).get("agent") == "claude"]

    def set_test_model(self, name):
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text(f'[review]\nmode = "tests"\ntests_model = "{name}"\n', encoding="utf-8")

    def check_test_model_without_candidates(self, exclude_claude):
        self.set_test_model("antigravity:custom:high")
        wish = {"task": "change x to 2 in a.py", "to": {"agent": "codex"}, "mode": "write"}
        bins = {"CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py"), "CCX_GEMINI_BIN": "none"}
        if exclude_claude:
            wish["not_these"] = ["claude"]
        else:
            bins["CCX_CLAUDE_BIN"] = "none"
        with mock.patch.dict(os.environ, bins), writes("a.py=x = 2"):
            plan = self.ask("plan", wish=wish)["plan"]
            row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        expected = {"agent": "antigravity", "model": "custom", "effort": "high"}
        self.assertEqual(plan.get("reviewer"), expected)
        self.assertEqual(row.get("reviewer"), expected)
        self.assertNotIn("reviewer", rec)
        self.assertEqual(self.who_took_part(), {"codex", "antigravity"})
        self.assertEqual(rec["review"]["reviewer_calls"][0]["by"], "antigravity:custom:high")
        argv, = [c["argv"] for c in self.calls() if c.get("agent") == "antigravity"]
        self.assertEqual((argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]), ("custom", "high"))

    def test_the_page_can_use_a_test_model_when_no_automatic_reviewer_is_installed(self):
        self.check_test_model_without_candidates(exclude_claude=False)

    def test_the_page_can_use_a_test_model_when_the_only_automatic_reviewer_is_excluded(self):
        self.check_test_model_without_candidates(exclude_claude=True)

    def test_the_list_can_allow_the_test_model_but_no_automatic_model(self):
        self.set_test_model("claude:custom:high")
        with self.p.user_tiers.open("a", encoding="utf-8") as f:
            f.write('[security]\nallowed_models = ["claude:custom"]\n')
        with mock.patch.dict(os.environ, {"CCX_GEMINI_BIN": "none"}):
            row = self.made("a.py=x = 2", task="change x to 2 in a.py")
        rv = ledger.load_run(self.p, self.rounds()[-1])["review"]
        self.assertEqual((row["review"], rv["verdict"], rv.get("by")), ("passed", "pass", "claude:custom:high"))
        self.assertEqual(rv["unknown_reasons"], [])

    def check_no_test_reviewer(self, row):
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 2")
        self.assertEqual(self.who_took_part(), {"codex"})
        self.assertNotIn("reviewer", rec)
        self.assertEqual(rec["job_limits"]["not_these"], ["claude"])
        rv = rec["review"]
        self.assertEqual((rv["verdict"], rv["independent"], rv["reviewer_calls"]), ("unknown", False, []))
        self.assertIn("claude is to take no part", rv["unknown_reasons"][0])
        self.assertEqual(row["review"], "unknown")
        self.assertNotIn("reviewer", row)
        self.assertNotIn("reviewed", [what for what, _ in self.steps(row["id"])])

    def test_the_page_does_not_replace_an_excluded_test_reviewer(self):
        self.set_test_model("claude:opus:high")
        plan = self.ask("plan", wish={"task": "change x to 2 in a.py", "to": {"agent": "codex"},
                                      "mode": "write", "not_these": ["claude"]})["plan"]
        with writes("a.py=x = 2"):
            row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        self.check_no_test_reviewer(row)
        self.assertEqual((plan.get("reviewer"), plan["why_review"]), (None, "none_free"))

    def test_the_page_keeps_the_test_pin_when_it_goes_from_plan_to_write(self):
        self.set_test_model("claude:opus:high")
        plan = self.ask("plan", wish={"task": "change x to 2 in a.py", "to": {"agent": "codex"},
                                      "tell_first": True, "not_these": ["claude"]})["plan"]
        self.assertEqual((plan["mode"], plan["why_review"], plan.get("reviewer")), ("read", "read", None))
        row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        with writes("a.py=x = 2"):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="change x to 2", mode="write", request_id="g")
        self.check_no_test_reviewer(self.ended(row["id"]))

    def test_a_reviewer_named_before_the_plan_overrides_the_configured_test_model_on_write(self):
        self.set_test_model("gemini:flash:high")
        chosen = {"agent": "claude", "model": "sonnet", "effort": "high"}
        row = self.told_first(reviewer=chosen, not_these=["gemini"])
        with writes("a.py=x = 2"):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="change x to 2", mode="write", request_id="g")
        after = self.ended(row["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertEqual((after["reviewer"], rec["job_limits"]["reviewer"]), (chosen, chosen))
        self.assertEqual(rec["review"]["reviewer_calls"][0]["by"], "claude:sonnet:high")
        self.assertTrue(ledger.load_run(self.p, self.claude_ran()[0])["pinned"])

    def test_the_page_uses_the_configured_test_model_without_pinning_the_run(self):
        self.set_test_model("claude:opus:high")
        plan = self.ask("plan", wish={"task": "change x to 2 in a.py", "to": {"agent": "codex"},
                                      "mode": "write", "not_these": ["gemini"]})["plan"]
        self.assertEqual(plan["reviewer"], {"agent": "claude", "model": "opus", "effort": "high"})
        with writes("a.py=x = 2"):
            row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertNotIn("reviewer", rec)
        self.assertEqual((row["reviewer"], rec["review"]["verdict"]), (plan["reviewer"], "pass"))
        self.assertEqual(rec["review"]["reviewer_calls"][0]["by"], "claude:opus:high")
        self.assertFalse(ledger.load_run(self.p, self.claude_ran()[0]).get("pinned"))

    def test_page_previews_the_configured_test_model_but_keeps_a_real_name(self):
        self.set_test_model("claude:opus:high")
        wish = {"task": "change x to 2 in a.py", "to": {"agent": "codex"}, "mode": "write", "not_these": ["gemini"]}
        plan = self.ask("plan", wish=wish)["plan"]
        self.assertEqual(plan["reviewer"], {"agent": "claude", "model": "opus", "effort": "high"})
        self.set_test_model("gemini:flash:high")
        self.no("changed", "start", plan=plan["id"], request_id="stale")
        chosen = {"agent": "claude", "model": "sonnet", "effort": "high"}
        plan = self.ask("plan", wish={**wish, "reviewer": chosen})["plan"]
        self.assertEqual((plan["reviewer"], plan["why_review"]), (chosen, "named"))
        with writes("a.py=x = 2"):
            row = self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertEqual((row["reviewer"], rec["reviewer"], rec["review"]["verdict"]), (chosen, "claude:sonnet:high", "pass"))
        self.assertTrue(ledger.load_run(self.p, self.claude_ran()[0])["pinned"])

    def test_a_preview_cannot_turn_into_a_pin_when_review_mode_changes(self):
        plan = self.ask("plan", wish={"task": "change x to 2 in a.py", "to": {"agent": "codex"},
                                      "mode": "write", "not_these": ["gemini"]})["plan"]
        by = plan["reviewer"]
        self.set_test_model(f"{by['agent']}:{by['model']}:{by['effort']}")
        self.no("changed", "start", plan=plan["id"], request_id="stale")

    def test_a_plan_shown_in_one_review_mode_does_not_start_in_another(self):
        """Nobody could test it, for the one configured takes no part; in read mode nobody else is there. The page shows the same."""
        wish = {"task": "change x to 2 in a.py", "to": {"agent": "codex"}, "mode": "write", "not_these": ["claude", "gemini"]}
        self.set_test_model("claude:opus:high")
        plan = self.ask("plan", wish=wish)["plan"]
        self.assertNotIn("reviewer", plan)
        self.p.user_tiers.write_text("", encoding="utf-8")
        self.no("changed", "start", plan=plan["id"], request_id="to-read")
        plan = self.ask("plan", wish=wish)["plan"]
        self.set_test_model("claude:opus:high")
        self.no("changed", "start", plan=plan["id"], request_id="to-tests")

    def test_the_first_run_keeps_the_exclusions_when_the_review_mode_changes_after_the_start(self):
        self.set_test_model("claude:opus:high")
        plan = self.ask("plan", wish={"task": "change x to 2 in a.py", "to": {"agent": "codex"}, "mode": "write",
                                      "not_these": ["claude", "gemini"]})["plan"]
        real = apistart.Plans._reviewer

        def then_read(*a, **kw):
            out = real(*a, **kw)
            self.p.user_tiers.write_text("", encoding="utf-8")       # after the last look, before the run reads its settings
            return out

        with mock.patch.object(apistart.Plans, "_reviewer", then_read), writes("a.py=x = 2"):
            self.ended(self.ask("start", plan=plan["id"], request_id="1")["done"]["job"]["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertEqual(rec["job_limits"]["not_these"], ["claude", "gemini"])
        self.assertEqual(self.who_took_part(), {"codex"})

    def test_going_on_does_not_inherit_an_automatic_read_reviewer_as_a_test_pin(self):
        row = self.made(not_these=["claude"])
        self.assertEqual(row["reviewer"]["agent"], "gemini")
        self.set_test_model("claude:opus:high")
        with writes("a.py=x = 2"):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="change x to 2", mode="write", request_id="g")
        after = self.ended(row["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertNotIn("reviewer", rec)
        self.assertEqual((after["review"], rec["review"]["reviewer_calls"]), ("unknown", []))
        self.assertIn("claude is to take no part", rec["review"]["unknown_reasons"][0])

    def test_a_reviewer_named_at_a_terminal_still_reviews_when_the_page_goes_on(self):
        self.set_test_model("claude:opus:high")
        first = self.terminal("run", "--to", "codex", "--mode", "write", "--force", "--reviewer", "claude:sonnet:high", "add x to a.py")
        row = self.ask("job", id=first["run_id"])["job"]
        with writes("a.py=x = 2"):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="change x to 2", mode="write", request_id="g")
        self.ended(row["id"])
        rec = ledger.load_run(self.p, self.rounds()[-1])
        self.assertEqual((len(self.rounds()), rec["reviewer"], rec["review"]["by"]), (2, "claude:sonnet:high", "claude:sonnet:high"))

    def test_a_test_review_pin_cannot_bring_back_an_excluded_agent(self):
        self.set_test_model("claude:opus:high")
        self.told_first(not_these=["claude"])
        self.terminal("run", "--after", self.rounds()[-1], "--to", "codex", "--mode", "write", "--review", "on",
                      "--force", "do it, in both modules")
        cli = ledger.load_run(self.p, self.rounds()[-1])
        mcp = self.by_an_ai(task="and more", after=cli["run_id"], mode="write", to="codex")
        self.assertEqual(self.who_took_part(), {"codex"})     # neither Claude nor a substitute (Gemini is here)
        for rec in (cli, mcp):
            self.assertEqual(rec["job_limits"]["not_these"], ["claude"])
            rv = rec["review"]
            self.assertEqual((rv["verdict"], rv["independent"], rv["reviewer_calls"]), ("unknown", False, []))
            self.assertIn("claude is to take no part", rv["unknown_reasons"][0])

    def test_it_holds_too_when_the_job_goes_on_elsewhere(self):
        """From a terminal or an AI's tool: who takes no part, the reviewer and the check are those of the job."""
        row = self.told_first(not_these=["claude"], check="fine")
        for to in ((), ("--to", "codex")):
            rec = self.terminal("run", "--after", self.rounds()[-1], *to, "--mode", "write", "--force", "do it, in both modules")
            self.assertEqual((rec["agent"], rec["check"]["passed"]), ("codex", True))
        self.terminal("resume", self.rounds()[-1], "and once more", what="a.py=" + "x = 3\n" * 60)
        for more in ({"mode": "write"}, {"mode": "read"}, {"mode": "write", "to": "codex"}):
            rec = self.by_an_ai(task="and more", after=self.rounds()[-1], **more)
            self.assertEqual((rec["agent"], rec["job_limits"]["not_these"]), ("codex", ["claude"]))
        self.assertEqual(rec["check"]["cmd"], "exit 0")
        self.assertEqual(self.claude_ran(), [])
        row = self.ask("job", id=row["id"])["job"]
        with writes("a.py=x = 9"):                         # and at the page again
            self.ask("go_on", job=row["id"], seen=row["rev"], say="the last bit", request_id="g")
        self.ended(row["id"])
        self.assertEqual((self.claude_ran(), len(self.rounds())), ([], 8))
        self.assertIn("claude is to take no part", self.terminal("resume", self.rounds()[-1], "more", "--reviewer", "claude", code=3)["error"])
        self.terminal("run", "--after", self.rounds()[-1], "--to", "claude", "--mode", "write", "--force", "you do it", what="a.py=x = 4")
        self.assertEqual(ledger.load_run(self.p, self.rounds()[-1])["job_limits"].get("not_these"), None)          # named, it takes part again
        row = self.ask("job", id=row["id"])["job"]
        self.assertEqual(row["by"]["agent"], "claude")
        with writes("a.py=x = 5"):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="more", request_id="h")
        self.assertEqual(self.ended(row["id"])["by"]["agent"], "claude")

    def test_who_takes_no_part_is_no_later_rung_either(self):
        """DeepSeek's ladder goes on on Claude: not where Claude is to take no part, in this round or the next."""
        self.told_first(not_these=["claude"])
        fails = {"DEEPSEEK_API_KEY": "sk-test", "FAKE_BLOCK_MODELS": "deepseek-flash"}
        for args in (("run", "--after", self.rounds()[-1], "--to", "deepseek", "--model", "deepseek-flash", "--effort", "max",
                      "--mode", "write", "--review", "off", "--force", "do it"), ("resume", None, "--review", "off", "and once more")):
            out = self.terminal(*(a or self.rounds()[-1] for a in args), **fails)
            rec = ledger.load_run(self.p, self.rounds()[-1])
            self.assertEqual({a["agent"] for a in rec["attempts"]}, {"deepseek"}, rec["attempts"])
            self.assertEqual((rec["agent"], rec["job_limits"]["not_these"]), ("deepseek", ["claude"]))
            self.assertIn("claude is to take no part", json.dumps(out))       # why nobody stronger went on
        self.assertEqual(self.claude_ran(), [])

    def test_a_rung_added_after_the_plan_still_cannot_start(self):
        from ccx import delegate
        from ccx.plan import _rung_spec

        first_plan, rung = delegate.first_plan, "claude:sonnet:high"

        def later(*args):
            plan, requested, cheap, env, before = first_plan(*args)
            self.assertEqual([x["agent"] for x in plan], ["deepseek"])
            plan.append(_rung_spec(rung))    # put it back after the plan left it out
            return plan, requested, cheap, env, before

        req = delegate.Request(to="deepseek", model="deepseek-flash", effort="max", brief="look at a.py",
                               cwd=self.work, mode="read", fallback=False, route={"ladder": [rung]}, review="off")
        with (mock.patch.object(joblimits, "asked", return_value={"not_these": ["claude"]}),
              mock.patch.object(delegate, "first_plan", later),
              mock.patch.dict(os.environ, DEEPSEEK_API_KEY="sk-test", FAKE_BLOCK_MODELS="deepseek-flash")):
            rec = delegate.run(req, self.p)
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["deepseek"])
        self.assertEqual(rec["result"]["status"], "blocked")
        self.assertIn("claude is to take no part", " ".join(rec["rung_why"]["changes"]))
        self.assertIn("claude is to take no part", rec["not_started"]["why"])
        self.assertFalse([c for c in self.calls() if c["prompt"] and not c.get("base_url")])

    def spend_deepseek_budget(self):
        ledger.append_event(self.p, {"run_id": "other", "ts": time.time(), "to": "deepseek", "ok": True,
                                     "ae_by_agent": {"deepseek": 5.0}})

    def after_deepseek(self, **wish):
        self.told_first(**wish)
        args = ("--to", "deepseek", "--model", "deepseek-flash", "--effort", "max", "--mode", "write",
                "--review", "off", "--force")
        out = self.terminal("run", "--after", self.rounds()[-1], *args, "add x", DEEPSEEK_API_KEY="sk-test")
        self.assertEqual(out["agent"], "deepseek")
        self.spend_deepseek_budget()
        return ("run", "--after", out["run_id"], *args)

    def test_after_keeps_the_proposal_when_nobody_can_start(self):
        from ccx import proposals
        args = self.after_deepseek(not_these=["claude"])
        self.terminal("config", "set", "policy.picked", "balanced")
        size = ("--minutes", "60", "--files", "4")
        prop = self.terminal("propose", *size, "--to", "codex", "--lead", "claude:opus:high", "--lead-ctx", "0",
                             "rework the parser")["proposal"]
        self.assertTrue(proposals.preauthorized(self.p, prop))
        out = self.terminal(*args, "--proposal", prop, *size, "rework the parser", code=3, DEEPSEEK_API_KEY="sk-test")
        self.assertIn("budget is used up", out["error"])
        self.assertIn("claude is to take no part", out["error"])
        self.assertFalse(proposals.claimed(self.p, prop))
        self.assertFalse(proposals.answered(self.p, prop))

    def test_after_stays_in_the_foreground_when_nobody_can_start(self):
        args = self.after_deepseek(not_these=["claude"])
        before = self.runs()
        out = self.terminal(*args, "--bg", "--wait", "30", "add y", code=3, DEEPSEEK_API_KEY="sk-test")
        self.assertIn("budget is used up", out["error"])
        self.assertIn("claude is to take no part", out["error"])
        self.assertEqual(self.runs(), before)

    def test_after_can_still_start_on_claude_when_nobody_was_excluded(self):
        args = self.after_deepseek()
        out = self.terminal(*args, "--bg", "--wait", "30", "add y", DEEPSEEK_API_KEY="sk-test")
        self.assertEqual(out["agent"], "claude")

    def test_after_leaves_a_missing_program_to_the_background_when_nobody_was_excluded(self):
        self.told_first(no_review=True)
        out = self.terminal("run", "--after", self.rounds()[-1], "--bg", "--wait", "30", "--to", "codex",
                            "--mode", "read", "read notes", CCX_CODEX_BIN="none", code=2)
        rec = ledger.load_run(self.p, out["run_id"])
        self.assertEqual((rec["state"], rec["kind"], rec["attempts"]), ("finished", "refused", []))
        self.assertIn("codex CLI not found", rec["error"])

    def test_not_installed_also_says_who_was_left_out(self):
        from ccx import delegate
        from ccx.config import load_config
        from ccx.plan import _rung_spec

        self.spend_deepseek_budget()
        req = delegate.Request(to="deepseek", brief="add x", cwd=self.work, job_limits={"not_these": ["claude"]})
        plan = [_rung_spec(r) for r in ("deepseek:deepseek-flash:max", "claude:sonnet:high", "gemini:pro:high")]
        with (mock.patch.dict(os.environ, DEEPSEEK_API_KEY="sk-test", CCX_GEMINI_BIN="none"),
              mock.patch.object(delegate, "_plan", return_value=plan),
              self.assertRaises(delegate.NotInstalled) as seen):
            delegate.first_plan(req, self.p, load_config(self.p), 2)
        self.assertIn("gemini:pro:high", str(seen.exception))
        self.assertIn("claude is to take no part", str(seen.exception))

    def test_the_reviewer_of_the_job_reviews_what_goes_on_elsewhere(self):
        self.told_first(reviewer={"agent": "claude", "model": "opus", "effort": "high"})
        for go_on in (lambda: self.terminal("run", "--after", self.rounds()[-1], "--mode", "write", "--force", "do it"),
                      lambda: self.by_an_ai(task="and more", after=self.rounds()[-1], mode="write")):
            go_on()
            rec = ledger.load_run(self.p, self.rounds()[-1])
            self.assertEqual((rec["reviewer"], rec["review"]["by"]), ("claude:opus:high", "claude:opus:high"))

    def test_a_reviewer_of_whom_only_the_effort_was_said_reviews_what_goes_on_elsewhere(self):
        self.told_first(reviewer={"agent": "claude", "effort": "high"})
        self.terminal("run", "--after", self.rounds()[-1], "--mode", "write", "--force", "do it")
        self.assertRegex(ledger.load_run(self.p, self.rounds()[-1])["review"]["by"], "^claude:[^:]+:high$")

    def test_nobody_reviews_what_goes_on_elsewhere_when_that_was_said(self):
        self.told_first(no_review=True)
        self.terminal("run", "--after", self.rounds()[-1], "--mode", "write", "--force", "do it")
        self.assertEqual((ledger.load_run(self.p, self.rounds()[-1])["review_mode"], self.claude_ran()), ("off", []))
        self.terminal("run", "--after", self.rounds()[-1], "--mode", "write", "--force", "--review", "on", "more", what="a.py=" + "x = 7\n" * 60)
        self.assertEqual(len(self.claude_ran()), 1)

    def test_what_was_said_of_the_job_cannot_be_read(self):
        self.told_first(not_these=["claude"])
        (self.p.state / joblimits.SEEN).write_bytes(b"no database" * 200)
        self.assertIn("cannot be read", self.terminal("run", "--after", self.rounds()[-1], "--mode", "write", "--force", "do it", code=3)["error"])
        self.assertEqual(len(self.rounds()), 1)

    def test_a_model_named_alone_and_an_ai_s_word_let_nobody_in_again(self):
        self.told_first(not_these=["claude"])
        first, state = self.rounds()[0], self.p.state / "handoff"
        go_on = ("run", "--after", first, "--mode", "write", "--force")
        self.assertIn("is a model of claude", self.terminal(*go_on, "--model", "opus", "do it", code=3)["error"])
        said = self.terminal(*go_on, "--dry-run", "do it")
        self.assertEqual((said["to"], said["job_limits"]["not_these"]), ("codex", ["claude"]))
        self.assertEqual(self.terminal(*go_on, "--dry-run", "--model", "opus", "--to", "claude", "do it")["to"], "claude")
        handoff_store.init(state, "one", self.work, ("claude", "codex"))
        for plan_only in (True, False):
            with self.assertRaisesRegex(ValueError, f"takes no part in this job.*--after {first} --to claude"):
                mcp_jobs.Jobs(state, "one", "codex", "write", rules_ok=True).run(
                    {"task": "do it", "after": first, "to": "claude", "mode": "write", "plan_only": plan_only}, threading.Event())
        self.assertEqual(self.rounds(), [first])

    def test_a_record_that_cannot_be_read_hides_none_of_it(self):
        self.told_first(not_these=["claude"])
        first = self.rounds()[0]
        # #2289: --bg still writes wake files after the job ends. Once run.json is broken, teardown loses its pid.
        rec = ledger.load_run(self.p, first)
        self.assertTrue(rec.get("ccx_pid"), f"{first} has no background process id")
        self.assertTrue(wait_for(lambda: not runners.ccx_alive(rec) or runners.unreaped(rec["ccx_pid"])),
                        f"the background process for {first} did not exit")
        later = {"run_id": "later", "resumed_from": first}
        (self.p.runs / first / "run.json").write_text("{", encoding="utf-8", newline="")
        self.assertEqual(joblimits.of(self.p, later)["not_these"], ["claude"])
        self.assertIsNone(joblimits.of(self.p, {**later, "continued": True}))             # a new task in that session
        (self.p.state / joblimits.SEEN).rename(self.p.state / "moved.db")
        with self.assertRaisesRegex(ValueError, "cannot be read"):
            joblimits.of(self.p, later)

    def test_no_reviewer_for_want_of_one_is_not_the_person_s_no(self):
        nobody = mock.patch("ccx.apistart.same_vendor_reviewers", lambda *a, **k: [])
        with nobody, mock.patch("ccx.apistart.reviewers", lambda *a, **k: [("claude", "haiku", "low")]):
            row = self.made(not_these=["claude"])
        self.assertEqual(ledger.load_run(self.p, row["id"])["review_mode"], "off")
        for n, to in enumerate(({"to": {"agent": "claude"}}, {})):
            with writes(f"a.py=x = 1{n}"):
                self.ask("go_on", job=row["id"], seen=row["rev"], say="more", request_id=f"o{n}", **to)
            row = self.ended(row["id"])
        quiet = self.made("c.py=z = 1", task="add z to c.py", no_review=True)
        with writes("c.py=z = 2"):                         # that is one
            self.ask("go_on", job=quiet["id"], seen=quiet["rev"], say="more", request_id="q")
        self.ended(quiet["id"])
        self.assertEqual([ledger.load_run(self.p, r)["review_mode"] for r in self.rounds()], ["off", "auto", "auto", "off", "off"])

    def test_named_as_the_one_who_goes_on_it_takes_part_again(self):
        row = self.made(not_these=["claude"])
        with writes("a.py=x = 4"):
            self.ask("go_on", job=row["id"], seen=row["rev"], to={"agent": "claude"}, request_id="1")
        row = self.ended(row["id"])
        self.assertEqual(row["by"]["agent"], "claude")
        with writes("a.py=x = 5"):                         # from then on
            self.ask("go_on", job=row["id"], seen=row["rev"], say="more", request_id="2")
        self.assertEqual(self.ended(row["id"])["by"]["agent"], "claude")
        other = self.made("b.py=y = 1", task="add y to b.py", not_these=["claude"])
        self.assertIn("claude", self.no("cannot", "go_on", job=other["id"], seen=other["rev"], say="more", reviewer={"agent": "claude"}, request_id="3"))

    def test_what_is_turned_down(self):
        with writes(**HANGS):
            jid = self.begin()
        row = self.ask("job", id=jid)["job"]
        self.assertIn("not passed on", self.no("cannot", "go_on", job=jid, seen=row["rev"], say="more", request_id="1"))
        self.no("not_allowed", "stop", Caller("ai", "claude", self.work), job=jid, request_id="1")
        self.ask("stop", job=jid, request_id="2")
        row = self.ended(jid)
        self.no("secret", "go_on", job=jid, seen=row["rev"], say="use sk-ant-" + "a1B2" * 12, request_id="3")
        self.no("bad_request", "go_on", job=jid, seen=row["rev"], check="rm -rf .", request_id="4")
        self.no("not_built", "go_on", Caller("ai", "claude", self.work), job=jid, seen=row["rev"], request_id="5")
        self.assertEqual(len(self.rounds()), 1)


class TestStop(Writes):
    def test_one(self):
        with writes(**HANGS):
            jid = self.begin()
        self.assertEqual(self.ask("job", id=jid)["job"]["can"], ["stop"])
        for _ in range(2):                                 # sent again: how it stands, not "it was over"
            got = self.ask("stop", job=jid, request_id="1")
            self.assertEqual((got["stopped"] + got["stopping"], got["failed"]), ([jid], []))
        self.assertEqual(self.ended(jid)["state"], "stopped")
        self.assertIn(("stopped", "page"), self.steps(jid))
        self.assertEqual([x["job"] for x in self.ask("stop", job=jid, request_id="2")["failed"]], [jid])
        with writes(**HANGS):
            row = self.ask("job", id=jid)["job"]
            self.ask("go_on", job=jid, seen=row["rev"], request_id="more")
        for rid in ("1", "2"):                             # sent once more, long after: it was about the round of then
            self.ask("stop", job=jid, request_id=rid)
        self.assertEqual(self.ask("job", id=jid)["job"]["lane"], "doing")
        self.assertIn(("stopped", "page"), self.steps(jid))                          # #2031: of the round before, while the next is at work
        self.ask("stop", job=jid, request_id="3")
        self.ended(jid)
        self.assertEqual([x for x in self.steps(jid) if x[0] == "stopped"], [("stopped", "page")] * 2)

    def test_what_goes_on_after_a_stop_is_told(self):
        """#2037: the AI has ended, but not a command that it had put in a session of its own."""
        real = stop.stop_for_cli

        def some_go_on(*a):
            return {**real(*a), "status": "stop_unknown", "stopped": False,
                    "hint": "ps -p 7",
                    "left_running": {"sub_agent_ended": True, "others": [{"pid": 7, "name": "bash", "started": ""}]}}
        with writes(**HANGS):
            jid = self.begin()
        with mock.patch.object(stop, "stop_for_cli", some_go_on):
            got = self.ask("stop", job=jid, request_id="1")
        self.assertEqual((got["stopped"], got["stopping"]), ([], []))
        self.assertIn("bash (7)", got["failed"][0]["why"])
        self.assertEqual(got["failed"][0]["yourself"], "ps -p 7")
        self.assertEqual(self.ended(jid)["state"], "stopped")

    def at_work(self, **more):
        """The record of a job at work that no ccx looks after: it stays as it is, however fast this computer is."""
        rid = ledger.new_run_id(self.p)
        ledger.write_record(self.p.runs / rid, {
            "run_id": rid, "cwd": str(self.work), "to": "codex", "agent": "codex", "tier": "T2", "first_rung": "codex:gpt-x:low", "mode": "write",
            "state": "running", "label": f"job {rid}", "caller": "user", "attempts": [], "ts": time.time(), "host": socket.gethostname(),
            "ccx_pid": os.getpid(), "pid": os.getpid(), **more})
        (self.p.runs / rid / "beat").touch()
        (self.p.runs / rid / "stop.request").touch()
        return rid

    def test_what_goes_on_is_told_also_before_the_record_is_closed(self):
        """On a slow computer the job is still "at work" in its record when the stop is answered; also when it is asked for again."""
        jid, kid = self.at_work(), subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: (kid.kill(), kid.wait()))
        said = {**self.left(jid, kid.pid), "state": "running", "requested": True}
        over = {"run_id": jid, "stopped": True, "status": "stopped", "state": "running"}
        for which in ({"job": jid}, {"project": self.pid}, {"all": True}):
            for row in (said, over):                       # asked for again, `stop` finds its AI gone and names nothing more
                with self.subTest(which, again=row is over), mock.patch.object(stop, "stop_for_cli", lambda *_: row), \
                        mock.patch.object(stop, "stop_all", lambda p, wait: {"stopped": [], "stop_unknown": [row]}):
                    got = self.ask("stop", **which, request_id=str(which))
                    self.assertEqual((got["stopped"], got["stopping"], [x["job"] for x in got["failed"]]), ([], [], [jid]))
                    self.assertIn(f"bash ({kid.pid})", got["failed"][0]["why"])

    def test_what_the_fix_round_left_is_told_when_the_round_before_it_was_asked_to_stop(self):
        """That round had just ended: `stop` stops the one that began after it, and says so in `run_id`."""
        jid, then = self.at_work(), []

        def on_to_the_next(p, rid, wait):
            if not then:
                ledger.write_record(self.p.runs / jid, {**ledger.load_run(self.p, jid), "state": "finished", "ok": True})
                then.append(self.at_work(resumed_from=jid, review_round=1))
            return {**self.left(then[0], 7), "state": "running", "requested": True}
        with mock.patch.object(stop, "stop_for_cli", on_to_the_next):
            got = self.ask("stop", job=jid, request_id="1")
        self.assertEqual((got["stopped"], got["stopping"], [x["job"] for x in got["failed"]]), ([], [], [jid]))
        self.assertIn("bash (7)", got["failed"][0]["why"])

    def test_a_stop_of_everything_names_what_an_earlier_one_left(self):
        """#2079: `stop.stop_all` names it each time; no job is at work any more, so nothing else would."""
        with writes(**HANGS):
            jid = self.begin()
            self.ask("stop", job=jid, request_id="1")
            self.ended(jid)
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: (kid.kill(), kid.wait()))
        left = self.left(jid, kid.pid)
        for n, rows in enumerate(([left, {**left, "run_id": "not-listed"}], [{**left, "left_running": {"pid": kid.pid}, "why": "Not sure."}])):
            with self.subTest(n), mock.patch.object(stop, "stop_all", lambda p, wait: {"stopped": [], "stop_unknown": rows}):
                got = self.ask("stop", all=True, request_id=f"all{n}")
                self.assertEqual((got["stopped"], got["stopping"], [x["job"] for x in got["failed"]]), ([], [], [jid, "not-listed"][:len(rows)]))
                self.assertIn("Not sure." if n else f"bash ({kid.pid})", got["failed"][0]["why"])
                self.assertEqual(got["failed"][0]["yourself"], "look")
                self.assertEqual(self.ask("stop", all=True, request_id=f"all{n}"), got)                # its answer got lost
                if n:                                                      # words there are in English only are marked so, once
                    for _ in range(2):
                        zh = self.ask("stop", all=True, request_id="zh", lang="zh")
                        self.assertEqual([x["why"].count("ccx 的原话（英文）") for x in zh["failed"]], [1])
        kid.kill()
        kid.wait()
        self.assertEqual(self.ask("stop", all=True, request_id="all0"), {"stopped": [], "stopping": [], "failed": []})

    def test_a_stopped_project_names_what_a_piece_of_its_list_left(self):
        """#2136: begun after ccx had looked, that piece is only among what the stop of its list says."""
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: (kid.kill(), kid.wait()))
        q, jid = "q-" + "0" * 32, self.at_work()
        for n, (on, said) in enumerate((({"sub_agent_ended": True, "others": [{"pid": kid.pid, "name": "bash", "started": ""}]}, f"bash ({kid.pid})"),
                                        ({"pid": kid.pid}, "Not sure."),                                              # its AI itself, perhaps
                                        ({"pid": 7, "others": [{"pid": kid.pid, "name": "bash", "started": ""}]}, "Not sure."))):
            late = []

            def the_list(p, rid, wait):
                if rid != q:
                    return {"run_id": rid, "stopped": True, "state": "running"}
                late.append(self.at_work(parent_run=q))
                return {"run_id": q, "stopped": True, "children": [{**self.left(late[0], kid.pid), "why": "Not sure.", "left_running": on},
                                                                   {"run_id": jid, "stopped": True}]}
            with self.subTest(on), mock.patch.object(stop, "stop_for_cli", the_list), \
                    mock.patch.object(stop, "queue_runners", return_value={q: self.work}), mock.patch.object(stop, "queue_runs", return_value=[]):
                got = self.ask("stop", project=self.pid, request_id=str(n))
                self.assertEqual([x["job"] for x in got["failed"]], late, got)
                self.assertIn(said, got["failed"][0]["why"])

    @staticmethod
    def left(rid, pid):
        """What `stop` says of a run whose AI has ended and left this program."""
        return {"run_id": rid, "stopped": False, "status": "stop_unknown", "state": "stopped", "hint": "look",
                "left_running": {"sub_agent_ended": True, "others": [{"pid": pid, "name": "bash", "started": ""}]}}

    def test_a_job_at_work_that_left_something_is_told_so_each_time(self):
        """Also when the answer is asked for once more, or when it was an earlier round that left it."""
        real, kid = stop.stop_all, subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: (kid.kill(), kid.wait()))
        with writes(**HANGS):
            jid = self.begin()
            self.ask("stop", job=jid, request_id="1")
            self.ended(jid)
            row = self.ask("job", id=jid)["job"]
            self.ask("go_on", job=jid, seen=row["rev"], request_id="more")
            last = self.api.free[0].reads._now("en")["facts"][jid].rec["run_id"]
            self.assertNotEqual(last, jid)
            until = time.time() + 40                       # stopped while it gets ready, it would only be `stopping`
            while not ledger.load_run(self.p, last).get("pid") and time.time() < until:
                time.sleep(0.1)
        unsure = {**self.left(last, kid.pid), "why": "Not sure that it exited.", "left_running": {"pid": kid.pid}}
        with mock.patch.object(stop, "stop_all", lambda p, wait: {"stopped": [], "stop_unknown": [self.left(jid, kid.pid), unsure]}):
            got = self.ask("stop", all=True, request_id="unsure")               # the round at work may go on: both are said
        self.assertEqual((got["stopped"], got["stopping"], [x["job"] for x in got["failed"]]), ([], [], [jid]))
        self.assertTrue(got["failed"][0]["why"].startswith("Not sure that it exited.") and f"bash ({kid.pid})" in got["failed"][0]["why"], got)
        for which in ([jid], [jid, last]):
            def some_left(p, wait):
                got = real(p, wait)
                rows = [x for x in (*got["stopped"], *got["stop_unknown"]) if x["run_id"] not in which]
                return {"stopped": [x for x in rows if x["stopped"]], "stop_unknown": [*(x for x in rows if not x["stopped"]), *(self.left(r, kid.pid) for r in which)]}
            with self.subTest(which), mock.patch.object(stop, "stop_all", some_left):
                self.ask("stop", all=True, request_id=f"a{len(which)}")
                self.ended(jid)                            # on a slow machine the first answer may still be `stopping`
                got = self.ask("stop", all=True, request_id=f"a{len(which)}")
                self.assertEqual((got["stopped"], got["stopping"], [x["job"] for x in got["failed"]]), ([], [], [jid]), got)
                self.assertEqual(got["failed"][0]["why"].count(str(kid.pid)), 1)
                self.assertEqual(self.ask("stop", all=True, request_id=f"a{len(which)}"), got)

    def test_a_round_that_ends_while_it_is_stopped_has_left_nothing(self):
        """`stop` names the AI's own number as long as it has not seen it end."""
        real = stop.stop_all
        with writes(**HANGS):
            jid = self.begin()

        def slow(p, wait):
            real(p, 20)
            return {"stopped": [], "stop_unknown": [{**self.left(jid, os.getpid()), "requested": True, "left_running": {"pid": os.getpid()}}]}
        with mock.patch.object(stop, "stop_all", slow):
            got = self.ask("stop", all=True, request_id="1")
        self.assertEqual((got["stopped"] + got["stopping"], got["failed"]), ([jid], []))

    def test_it_is_written_down_who_it_was(self):
        """The page's own start and stop say so, one by one and all at once; the command line's are not the page's."""
        def told(jid):
            return {(e["kind"], e["who"]) for e in events.read(self.p.runs / jid)[0] if e["kind"] in ("start", "stop")}
        with writes(**HANGS):
            one = self.begin()
            self.ask("stop", job=one, request_id="1")
            self.ended(one)
            two = self.begin()
            self.ask("stop", all=True, request_id="2")
            self.ended(two)
            line = self.begin(caller=LINE)
            self.ask("stop", LINE, job=line, request_id="3")
            self.ended(line, LINE)
        for jid in (one, two):
            self.assertEqual({who for _, who in told(jid)}, {"page"}, told(jid))
        self.assertNotIn("page", {who for _, who in told(line)})

    def test_everything_once(self):
        """Sent again it leaves alone what began since, and a call that was cut off does not keep new jobs out."""
        real = self.api.free[0].does._note

        def note(a, caller, *, kept=None, **more):
            if kept and "paused" not in kept:
                raise KeyboardInterrupt
            real(a, caller, kept=kept, **more)
        with writes(**HANGS):
            old = self.begin()
            with mock.patch.object(self.api.free[0].does, "_note", note), self.assertRaises(KeyboardInterrupt):
                self.api.call("stop", {"all": True, "request_id": "1"}, ME)
            self.ended(old)
            new = self.begin("add y to b.py")
        got = self.ask("stop", all=True, request_id="1")
        self.assertEqual(self.ask("job", id=new)["job"]["lane"], "doing", got)
        self.ask("stop", job=new, request_id="2")
        self.ended(new)

    def test_a_project_and_everything(self):
        self.no("bad_request", "stop", request_id="0")
        self.no("bad_request", "stop", all=False, request_id="0")
        self.no("bad_request", "stop", all=True, project=self.pid, request_id="0")
        self.no("not_allowed", "stop", Caller("ai", "claude", self.work), all=True, request_id="0")
        self.no("not_found", "stop", project="p-nope", request_id="0")
        for n, which in enumerate(({"project": self.pid}, {"all": True})):
            with self.subTest(which), writes(**HANGS):
                jids = {self.begin(), self.begin("add y to b.py")}
                got = self.ask("stop", **which, request_id=f"all{n}")
                self.assertEqual((set(got["stopped"] + got["stopping"]), got["failed"]), (jids, []))
                self.assertEqual({self.ended(j)["state"] for j in jids}, {"stopped"})
        self.made()                                        # new work is let in again

    def test_one_that_was_still_getting_ready_when_all_were_stopped(self):
        with writes(**HANGS):
            jid = rid = self.begin()                       # (a job has the name of its first run)

        def told(p, wait):
            (p.runs / rid / "stop.request").touch()
            return {"stopped": [], "stop_unknown": [{"run_id": rid, "stopped": False, "status": "stop_unknown", "state": "running",
                                                     "requested": True, "why": "Stop requested.", "hint": "Look."}]}
        with mock.patch.object(stop, "stop_all", told):
            got = self.ask("stop", all=True, request_id="ready")
        self.assertEqual((got["stopping"] + got["stopped"], got["failed"]), ([jid], []))       # (it may have ended by then)
        self.assertEqual(self.ended(jid)["state"], "stopped")

    def test_which_answers_of_a_stop_mean_that_it_will(self):
        unknown = {"status": "stop_unknown", "stopped": False}
        asked = {**unknown, "requested": True}
        for said, will in (({}, True), (unknown, False), (asked, True), ({**asked, "host": "other"}, False),
                           ({**asked, "children": [{"stopped": True}, asked]}, True), ({**asked, "children": [asked, unknown]}, False)):
            with self.subTest(said):
                self.assertIs(apidoes.Does._will_stop(said), will)

    def test_the_queue_of_a_project_stops_too(self):
        items = [{"id": f"q{n}", "title": f"piece {n}", "brief": f"add x{n} to a.py", "b": 1, "to": "codex"} for n in (1, 2)]
        plan = Path(self.tmp.name) / "plan.json"
        plan.write_text(json.dumps({"tasks": items}), encoding="utf-8")
        r = self.ccx("q", "add", "--plan", str(plan))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with writes(**HANGS):
            going = subprocess.Popen([sys.executable, str(Path(filemoves.__file__).parents[1] / "ccx.py"), "q", "run", "--from", "claude"],
                                     cwd=self.work, env={**os.environ}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: going.poll() is None and going.kill())
        until = time.time() + 40
        while not (doing := [r for r in self.ask("look")["jobs"] if r["lane"] == "doing"]) and time.time() < until:
            time.sleep(0.2)
        got = self.ask("stop", project=self.pid, request_id="q")
        self.assertEqual(got["failed"], [])                 # the second piece may have started after that look
        self.assertLessEqual({r["id"] for r in doing}, {*got["stopped"], *got["stopping"]})
        going.wait(40)
        time.sleep(0.5)
        self.assertEqual([r for r in self.ask("look")["jobs"] if r["lane"] == "doing"], [])


class TestAccept(Writes):
    def test_taken_and_turned_down(self):
        row = self.made()
        self.no("changed", "accept", job=row["id"], seen="r-old", ok=True, request_id="1")
        self.no("bad_request", "accept", job=row["id"], seen=row["rev"], ok=False, request_id="2")
        with mock.patch.object(self.api.free[0].does, "_ccx", return_value={"refused": "verdict not written"}):
            said = self.no("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="3")
            self.assertIn("verdict not written", said)
        for _ in range(2):
            got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="3")["done"]
            self.assertTrue(got["did"])
            self.assertNotIn("queue", got["say"])
        self.assertEqual((got["job"]["taken"], got["job"]["in_folder"], "accept" in got["job"]["can"]), ("yes", "yes", False))
        self.assertIn(("taken", "page"), self.steps(row["id"]))
        other = self.made("c.py=z = 1", caller=LINE)
        got = self.ask("accept", LINE, job=other["id"], seen=other["rev"], ok=False, say="wrong file", request_id="4")["done"]
        self.assertEqual((got["job"]["taken"], (self.work / "c.py").exists()), ("no", True))
        self.assertIn(("turned_down", "line"), self.steps(other["id"]))

    def check_queue_warning(self, done, lang="en"):
        words = ("写入运行记录", "队列可能尚未完全更新") if lang == "zh" else (
            "recorded for this run", "queue may not be fully up to date")
        for phrase in (*words, "ccx q ls"):
            self.assertIn(phrase, done["say"])

    def test_a_verdict_on_the_run_did_not_update_the_queue(self):
        """#2308: verify cannot tell whether a later repair supersedes this run. The same request only reads the result."""
        self.ccx("q", "add", "--to", "codex", "--mode", "read", "look at a.py")
        self.ccx("q", "run", "--from", "claude")
        rid = queue.load(self.work)["items"]["q1"]["run"]
        row = self.ask("job", id=rid)["job"]
        rejected = self.ask("accept", job=rid, seen=row["rev"], ok=False, say="wrong file", request_id="no")["done"]
        self.assertNotIn("queue", rejected["say"])
        queue.note_resume(self.p, rid, "20990101-000000-0000")       # the repair's record is missing
        args = dict(job=rid, seen=rejected["job"]["rev"], ok=True, request_id="yes")
        first = self.ask("accept", lang="en", **args)["done"]
        again = self.ask("accept", lang="zh", **args)["done"]
        self.assertIs(queue.load(self.work)["items"]["q1"]["verdict"], False)
        self.assertEqual([r["ok"] for r in ledger.rows(self.p) if r.get("type") == "verify" and r["run_id"] == rid], [False, True])
        for done in (first, again):
            self.assertEqual((done["did"], done["job"]["taken"]), (True, "yes"))
        self.check_queue_warning(first)
        self.check_queue_warning(again, "zh")

    def test_only_the_parent_is_out_of_date_after_accept(self):
        """#2308: the same warning also covers a saved queue verdict with a parent still open."""
        from test_api_reads import TestReads

        parent = queue.add(self.work, "whole", "parent")["id"]
        queue.update(self.work, parent, status="split")
        child = queue.add(self.work, "part", "child", parent=parent)["id"]
        rid = TestReads.record(self, mode="read", attempts=[{"kind": "ok"}], label="q:" + child)
        queue.update(self.work, child, status="unverified", run=rid)
        args = dict(job=rid, seen=self.ask("job", id=rid)["job"]["rev"], ok=True, request_id="yes")

        # verify runs in a child process. Fail only the follow-up after it writes the child's verdict.
        code = (f"import sys\nsys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
                "from unittest.mock import patch\nfrom ccx import cli, queue\n"
                "with patch.object(queue, 'close_parents', side_effect=OSError('queue busy')):\n"
                "    raise SystemExit(cli.main())")
        with mock.patch("ccx.config.ccx_argv", return_value=[sys.executable, "-c", code]):
            first = self.ask("accept", lang="zh", **args)["done"]
        again = self.ask("accept", lang="en", **args)["done"]
        items = queue.load(self.work)["items"]
        self.assertEqual((items[child]["status"], items[child]["verdict"], items[parent]["status"]), ("done", True, "split"))
        self.assertEqual([r["ok"] for r in ledger.rows(self.p) if r.get("type") == "verify" and r["run_id"] == rid], [True])
        self.assertEqual(queue.settle(self.work)["closed_parents"], [parent])
        self.check_queue_warning(first, "zh")
        self.check_queue_warning(again)

    def test_a_late_queue_update_keeps_the_decision_and_file_result(self):
        row = self.copied()
        does = self.api.free[0].does
        run = does._ccx

        def busy(*args):
            return {**run(*args), "not_updated": {"why": "queue lock still busy", "next": "the next ccx q run does it"}}

        with mock.patch.object(does, "_ccx", side_effect=busy) as verify:
            no = self.ask("accept", job=row["id"], seen=row["rev"], ok=False, say="wrong", request_id="no")["done"]
            args = dict(job=row["id"], seen=no["job"]["rev"], ok=True, request_id="yes")
            yes = self.ask("accept", **args)["done"]
            again = self.ask("accept", **args)["done"]
        self.assertEqual(verify.call_count, 2)
        self.assertEqual((no["job"]["taken"], no["job"]["in_folder"]), ("no", "no"))
        self.assertIn("turned down", no["say"])
        self.assertIn("Files put into", yes["say"])
        self.assertEqual((yes["job"]["in_folder"], (self.work / "b.py").read_text()), ("yes", "y = 2"))
        for done in (no, yes, again):
            self.assertTrue(done["did"])
            self.check_queue_warning(done)

    def test_a_request_to_merge_it_does_not_wait_after_that(self):
        row = self.copied()
        rid = self.rounds()[-1]
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):               # what the person typed is not kept for them
            for x in (rid, "r-other"):
                self.assertTrue(onlyperson.leave(self.p, "merge", self.work, ["q", "accept", x, "--into-protected"], [x], []))
        (self.work / "b.py").write_text("mine\n")
        self.no("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="n")
        self.assertEqual(len(onlyperson.waiting(self.p)[0]), 2)
        (self.work / "b.py").unlink()
        self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="a")
        self.assertEqual([r["about"] for r in onlyperson.waiting(self.p)[0]], [["r-other"]])

    def test_an_ai_only_says_what_it_thinks(self):
        row = self.made()
        ai = Caller("ai", "claude", self.work)
        for _ in range(2):
            got = self.ask("accept", ai, job=row["id"], seen=row["rev"], ok=False, say="no test", request_id="v")["done"]
        self.assertNotIn("taken", got["job"])
        self.assertEqual(self.ask("job", id=row["id"])["views"], [{"by": "claude", "ok": False, "say": "no test"}])

    def test_what_was_made_in_a_copy_comes_into_the_folder(self):
        self.commit(old_txt="one\r\ntwo\r\n")
        row = self.copied("b.py=y = 2")
        self.assertEqual(row["can"], ["accept", "go_on"])
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]
        self.assertEqual(((self.work / "b.py").read_text(), got["job"]["in_folder"], got["job"]["can"]), ("y = 2", "yes", ["go_on", "undo"]))
        self.assertIn("1", got["say"])
        # undone and brought back, as any other
        ask = self.ask("undo", job=row["id"], seen=got["job"]["rev"], request_id="2")["done"]
        self.assertEqual((ask["did"], (self.work / "b.py").exists()), (False, True))
        done = self.ask("confirm", token=ask["confirm"]["token"])["done"]
        self.assertEqual((done["did"], (self.work / "b.py").exists(), done["job"]["undone"], done["job"]["in_folder"]), (True, False, True, "no"))
        self.assertIs(done["job"]["as_before"], True)
        self.assertIn("bring_back", done["job"]["can"])
        back = self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="3")["done"]
        self.assertEqual(((self.work / "b.py").read_text(), "undone" in back["job"]), ("y = 2", False))

    def test_the_rest_of_ccx_knows_where_it_is(self):
        """What was taken in here waits for nobody, is not put in a second time, and is named as the page's."""
        row, before = self.copied("b.py=y = 2"), self.runs()
        rid = row["id"]
        at, rec = self.p.runs / rid, lambda: ledger.load_run(self.p, rid)
        self.assertEqual(notin.waits(at, rec(), {"ok": True}), self.work.resolve())
        yes = self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="1")["done"]["job"]
        self.assertEqual((rec()["verdict"]["who"], notin.waits(at, rec()), notin.taken_in(at)), ("page", None, "in"))
        self.assertIn("commit them, or take", adopt._row(self.p, self.work, self.work, queue.load(self.work), rid)[2])
        told = lambda: " ".join(json.dumps(whochanged.history(self.p, str(self.work / "b.py")), default=str).split())  # noqa: E731
        self.assertIn("project folder on the chat page", told())
        self.assertFalse(owed.undone(self.p, rid))
        dry = json.loads(self.ccx("undo", rid).stdout)     # and says that the project keeps them
        self.assertEqual((dry["still_in_project"], "in_project" in dry), (["b.py"], False))
        kept = (self.work / "b.py").read_bytes()
        (self.work / "b.py").write_bytes(kept + b"# mine\n")            # the person went on with that file
        dry = json.loads(self.ccx("undo", rid).stdout)
        self.assertIn(f"of the work of {rid} is not touched here", dry["still_in_project_note"])
        self.assertNotIn("still_in_project", dry)
        (self.work / "b.py").write_bytes(kept)
        (at / "undone.json").write_text('{"ts": 1}')       # `ccx undo` works in the copy: the folder still has it
        self.assertIn("commits nothing", told())
        (at / "undone.json").unlink()
        note = json.loads((at / "taken.json").read_text())
        for cut in ({**note, "in": False, "to": True}, {**note, "to": False}):
            (at / "taken.json").write_text(json.dumps(cut))
            self.assertEqual((notin.taken_in(at), owed.undone(self.p, rid), notin.waits(at, rec())), ("unclear", False, self.work.resolve()))
            self.assertIn("cut off", told())
            self.assertIn("cut off", adopt._row(self.p, self.work, self.work, queue.load(self.work), rid)[2])
        (at / "taken.json").write_text(json.dumps(note))
        ask = self.ask("undo", job=rid, seen=yes["rev"], request_id="2")["done"]
        self.ask("confirm", token=ask["confirm"]["token"])
        self.assertEqual((notin.waits(at, rec()), notin.taken_in(at), owed.undone(self.p, rid)), (None, "out", True))
        self.assertIn("taken back", told())
        self.assertEqual(self.runs(), before)

    def test_a_round_after_q_accept_comes_in_too(self):
        """`ccx q accept` on the command line, then one more round, by the same AI or another, taken on the page."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        row = self.copied("b.py=y = 2")
        said = self.ccx("q", "accept", row["id"], "--cwd", str(self.work))
        self.assertTrue((self.work / "b.py").exists(), said.stdout + said.stderr)
        for n, (to, text) in enumerate((({}, "y = 3"), ({"to": {"agent": "claude"}}, "y = 4"))):
            row = self.ask("job", id=row["id"])["job"]
            with writes("b.py=" + text):
                self.ask("go_on", job=row["id"], seen=row["rev"], say="one more", request_id=f"g{n}", **to)
                row = self.ended(row["id"])
            self.assertEqual((row["in_folder"], "accept" in row["can"]), ("no", True), row)
            got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id=f"a{n}")["done"]
            self.assertEqual(((self.work / "b.py").read_text(), got["job"]["in_folder"]), (text, "yes"), got)

    def merged(self, what="b.py=y = 2"):
        """A job that ran in a copy and that `ccx q accept` merged."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        rid = self.copied(what)["id"]
        said = self.ccx("q", "accept", rid, "--cwd", str(self.work))
        self.assertTrue((self.work / "b.py").exists(), said.stdout + said.stderr)
        return rid

    def on(self, jid, text, n, **more):
        """One more round of it."""
        with writes(text):
            self.ask("go_on", job=jid, seen=self.ask("job", id=jid)["job"]["rev"], say="one more", request_id=f"g{n}", **more)
            return self.ended(jid)

    def error(self, call, row, **more):
        self.asked = getattr(self, "asked", 0) + 1
        said = self.api.call(call, {"job": row["id"], "seen": row["rev"], "request_id": f"e{self.asked}", **more}, ME)["error"]
        return said["code"], said["next"]

    def out(self, run):
        """`ccx undo` in a terminal: the commit, as the answers here write it."""
        said = self.ccx("undo", run, "--apply")
        self.assertIn('"commit"', said.stdout, said.stderr)
        return json.loads(said.stdout)["commit"][:12]

    def told(self, jid):
        return " | ".join(s.get("say", "") for s in self.ask("job", id=jid)["steps"])

    def test_what_a_terminal_took_out_of_the_project_is_shown_as_undone(self):
        """Git merged it, so the page does not undo it but says how; once `ccx undo` did, the row says so and promises nothing."""
        rid = self.merged()
        row = self.ask("job", id=rid)["job"]
        self.assertEqual((row["in_folder"], "undo" in row["can"], "undone" in row), ("yes", False, False), row)
        self.assertEqual(self.error("undo", row), ("cannot", f"ccx undo {rid}"))
        self.assertIn(f"ccx undo {rid}", self.told(rid))
        commit = self.out(rid)
        self.assertFalse((self.work / "b.py").exists())
        now = self.ask("job", id=rid)["job"]
        self.assertEqual((now["in_folder"], now["undone"], now["can"]), ("no", True, ["go_on"]), now)
        self.assertNotEqual(now["rev"], row["rev"])
        self.assertIn(("undone", "line"), self.steps(rid))
        self.assertIn(f"git revert {commit}", self.told(rid))
        self.assertNotIn("ccx undo", self.told(rid))
        for call, more in (("undo", {"back": True}), ("undo", {}), ("accept", {"ok": True})):
            self.assertEqual(self.error(call, now, **more), ("cannot", f"git revert {commit}"), (call, more))

    def taken_out_and_stopped(self, back=False):
        """The same words after a terminal took out two rounds, merged by the name of the last, and a message was stopped."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        jid = self.copied()["id"]
        self.on(jid, "d.py=w = 1", 1)
        last = next(r for r in self.runs() if ledger.load_run(self.p, r).get("resumed_from") == jid)
        said = self.ccx("q", "accept", last, "--cwd", str(self.work))
        self.assertTrue((self.work / "b.py").exists() and (self.work / "d.py").exists(), said.stdout + said.stderr)
        commit = self.out(last)
        with writes(**HANGS):
            self.ask("go_on", job=jid, seen=self.ask("job", id=jid)["job"]["rev"], say="why so?", request_id="q")
            self.ask("stop", job=jid, request_id="s")
            self.assertEqual(self.ended(jid)["state"], "stopped")
        if back:
            subprocess.run(["git", "revert", "--no-edit", commit], cwd=self.work, check=True, capture_output=True)
        same = self.ask("plan", wish={"task": "add y to b.py", "mode": "write", "to": {"agent": "codex"}})["plan"].get("same_as")
        self.assertEqual(same, jid if back else None)

    def test_the_same_words_after_it_was_taken_out(self):
        self.taken_out_and_stopped()

    def test_the_same_words_after_it_was_put_back(self):
        self.taken_out_and_stopped(back=True)

    def goes_on_after(self, **to):
        """A round after a terminal took it out does not come in without that part, whoever made it; with it back, it does."""
        rid = self.merged()
        commit = self.out(rid)
        row = self.on(rid, "c.py=z = 3", 1, **to)
        self.assertEqual((row["in_folder"], "undone" in row), ("no", False))
        self.assertIn(f"git revert {commit}", self.no("cannot", "accept", job=rid, seen=row["rev"], ok=True, request_id="a"))
        said = self.ccx("q", "accept", self.rounds()[-1], "--cwd", str(self.work))
        self.assertIn(commit, said.stdout, said.stderr)    # the command line says the same
        self.assertFalse((self.work / "c.py").exists())
        subprocess.run(["git", "revert", "--no-edit", commit], cwd=self.work, check=True, capture_output=True)
        row = self.ask("job", id=rid)["job"]
        got = self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="b")["done"]["job"]
        self.assertEqual((got["in_folder"], (self.work / "b.py").read_text(), (self.work / "c.py").read_text()), ("yes", "y = 2", "z = 3"))

    def test_a_round_after_what_a_terminal_took_out(self):
        self.goes_on_after()

    def test_a_round_of_another_ai_after_what_a_terminal_took_out(self):
        self.goes_on_after(to={"agent": "claude"})

    def test_an_undo_names_the_round_that_git_merged(self):
        rid = self.merged()
        row = self.on(rid, "b.py=y = 3", 1)
        self.assertEqual(self.error("undo", row), ("cannot", f"ccx undo {rid}"))
        row = self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="a")["done"]["job"]
        self.assertEqual(self.error("undo", row), ("cannot", f"ccx undo {rid}"))

    def merged_along(self, which):
        """The page noted for the later round that the merge took it along: whichever of the two `ccx undo` is given."""
        rid = self.merged()
        self.on(rid, "b.py=y = 2", 1)
        both = [r for r in self.rounds() if ledger.job_of(self.p.runs / r) == ledger.job_of(self.p.runs / rid)]
        self.assertEqual(len(both), 2)
        notin.merged_with(self.p.runs, both[1], both[0])
        self.assertEqual(self.ask("job", id=rid)["job"]["in_folder"], "yes")
        commit = self.out(both[which])
        now = self.ask("job", id=rid)["job"]
        self.assertEqual((now["in_folder"], now.get("undone")), ("no", True), now)
        self.assertEqual(self.error("undo", now), ("cannot", f"git revert {commit}"))

    def test_what_was_merged_along_goes_out_with_the_first(self):
        self.merged_along(0)

    def test_what_was_merged_along_goes_out_by_its_own_name(self):
        self.merged_along(1)

    def test_what_was_taken_out_and_put_back_is_there(self):
        rid = self.merged()
        commit = self.out(rid)
        self.assertEqual(self.ask("job", id=rid)["job"]["in_folder"], "no")
        subprocess.run(["git", "revert", "--no-edit", commit], cwd=self.work, check=True, capture_output=True)
        row = self.ask("job", id=rid)["job"]
        self.assertEqual((row["in_folder"], "undone" in row), ("yes", False), row)

    def undone_and_merged(self, rounds):
        """Undone on the page, then `ccx q accept` by the name of the first round: git takes the whole copy."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        row = self.copied("b.py=y = 2")
        rid = row["id"]
        for n in range(1, rounds):
            row = self.on(rid, "b.py=y = 3", n)
        row = self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="1")["done"]["job"]
        self.ask("confirm", token=self.ask("undo", job=rid, seen=row["rev"], request_id="2")["done"]["confirm"]["token"])
        self.assertTrue(self.ask("job", id=rid)["job"]["undone"])
        self.assertEqual(notin.taken_in(self.p.runs / rid), "out")
        said = self.ccx("q", "accept", rid, "--cwd", str(self.work))
        self.assertTrue((self.work / "b.py").exists(), said.stdout + said.stderr)
        note, out = self.p.runs / rid / "merge.json", next(self.p.runs.glob("*/taken.json"))
        moved = json.loads(out.read_text(encoding="utf-8"))["moved"]
        note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), "ts": moved + 0.2}), encoding="utf-8")       # a fast computer
        now = self.ask("job", id=rid)["job"]
        self.assertEqual((now["in_folder"], "undone" in now, "bring_back" in now["can"]), ("yes", False, False), now)
        self.assertEqual(self.error("undo", now), ("cannot", f"ccx undo {rid}"))
        mine = [r for r in self.rounds() if ledger.job_of(self.p.runs / r) == ledger.job_of(self.p.runs / rid)]
        self.assertEqual([(notin.taken_in(self.p.runs / r), owed.undone(self.p, r)) for r in mine], [(None, False)] * rounds)
        self.out(rid)
        self.assertEqual(self.ask("job", id=rid)["job"].get("undone"), True)

    def test_undone_here_and_then_merged_by_git(self):
        self.undone_and_merged(1)

    def test_two_rounds_undone_here_and_then_merged_by_git(self):
        self.undone_and_merged(2)

    def test_two_merges_of_one_job_go_out_one_by_one(self):
        """While one of them stays, the job is not undone, and the row changes with each. The branch may be gone by then."""
        one = self.merged()
        self.on(one, "c.py=z = 3", 1)
        two = next(r for r in reversed(self.rounds()) if ledger.job_of(self.p.runs / r) == ledger.job_of(self.p.runs / one))
        said = self.ccx("q", "accept", two, "--cwd", str(self.work))
        self.assertTrue((self.work / "c.py").exists(), said.stdout + said.stderr)
        revs = [self.ask("job", id=one)["job"]["rev"]]
        first = self.out(two)
        row = self.ask("job", id=one)["job"]
        self.assertEqual((row["in_folder"], "undone" in row, (self.work / "b.py").exists()), ("yes", False, True), row)
        self.assertEqual(self.error("undo", row), ("cannot", f"ccx undo {one}"))
        self.assertIn(f"git revert {first}", self.told(one))
        revs.append(row["rev"])
        self.out(one)
        row = self.ask("job", id=one)["job"]
        self.assertEqual((row["in_folder"], row.get("undone")), ("no", True), row)
        self.assertEqual(len({*revs, row["rev"]}), 3)
        subprocess.run(["git", "switch", "-qc", "later"], cwd=self.work, check=True)
        subprocess.run(["git", "branch", "-qD", "work"], cwd=self.work, check=True)
        self.assertEqual(self.ask("job", id=one)["job"], row)

    def test_a_round_after_the_person_merged_is_not_there_yet(self):
        """That merge is noted when they say so, which may be after the next round began."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        rid = self.copied("b.py=y = 2")["id"]
        copy = Path(ledger.load_run(self.p, rid)["cwd"])
        subprocess.run(["git", "add", "b.py"], cwd=copy, check=True)
        subprocess.run(["git", "commit", "-qm", "b"], cwd=copy, check=True)
        subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "by hand", f"ccx/{copy.name}"], cwd=self.work, check=True)
        said = self.ccx("verify", rid, "--ok", "1")
        note = self.p.runs / rid / "merge.json"
        self.assertEqual(json.loads(note.read_text(encoding="utf-8"))["result"], "by_hand", said.stdout + said.stderr)
        row = self.on(rid, "c.py=z = 3", 1)
        note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), "ts": time.time()}), encoding="utf-8")
        row = self.ask("job", id=rid)["job"]
        self.assertEqual((row["in_folder"], "accept" in row["can"]), ("no", True), row)
        self.ask("accept", job=rid, seen=row["rev"], ok=True, request_id="a")
        self.assertTrue((self.work / "c.py").exists())

    def test_a_round_that_was_at_work_during_the_merge_is_not_there_yet(self):
        """Only one that had ended before goes along. Its late review may come after the merge."""
        rid = self.merged()
        row = self.on(rid, "c.py=z = 3", 1)
        self.assertEqual(row["in_folder"], "no")
        run = next(r for r in reversed(self.rounds()) if ledger.job_of(self.p.runs / r) == ledger.job_of(self.p.runs / rid))
        rec, note = ledger.load_run(self.p, run), self.p.runs / rid / "merge.json"
        begun = rec["attempts"][-1]["started_at"]
        begun = apijobs.when(begun)
        for ts, there in ((begun, "no"), (time.time() + 60, "yes")):
            note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), "ts": ts}), encoding="utf-8")
            self.assertEqual(self.ask("job", id=rid)["job"]["in_folder"], there)

    def test_a_merge_whose_note_cannot_be_read_is_still_one(self):
        rid = self.merged()
        (self.p.runs / rid / "merge.json").write_text("{", encoding="utf-8")
        row = self.ask("job", id=rid)["job"]
        self.assertEqual((row["in_folder"], "accept" in row["can"], self.error("undo", row)), ("yes", False, ("cannot", f"ccx undo {rid}")))

    def test_what_was_put_back_in_part_is_said(self):
        """A later round does not come in as if all of it were there."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        rid = self.copied("b.py=y = 2")["id"]
        self.on(rid, "d.py=d = 1", 0)
        run = next(r for r in reversed(self.rounds()) if ledger.job_of(self.p.runs / r) == ledger.job_of(self.p.runs / rid))
        said = self.ccx("q", "accept", run, "--cwd", str(self.work))
        self.assertTrue((self.work / "d.py").exists(), said.stdout + said.stderr)
        commit = self.out(run)
        subprocess.run(["git", "checkout", "-q", commit + "^", "--", "b.py"], cwd=self.work, check=True)
        subprocess.run(["git", "commit", "-qm", "one of them"], cwd=self.work, check=True)
        row = self.on(rid, "c.py=z = 3", 1)
        self.assertIn(commit, self.no("cannot", "accept", job=rid, seen=row["rev"], ok=True, request_id="a"))
        self.assertFalse((self.work / "c.py").exists())

    def test_a_piece_of_a_queue_that_went_on_comes_in(self):
        """Its row names the first run. After a merge, a further round comes in as changes that are not committed; a round that
        changed nothing is taken too; and a call that was cut off after the merge is finished."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)

        def go_on(text=None, rid="g"):
            row = self.ask("job", id=first)["job"]
            with writes("b.py=" + text) if text else contextlib.nullcontext():
                self.ask("go_on", job=first, seen=row["rev"], say="one more", request_id=rid)
                return self.ended(first)

        def take(row, rid):
            return self.ask("accept", job=first, seen=row["rev"], ok=True, request_id=rid)["done"]["job"]
        for title in ("add y to b.py", "beside it"):       # two that write at once each get a copy
            self.ccx("q", "add", "--to", "codex", "--mode", "write", title)
        said = self.ccx("q", "run", "--max", "2", env={"FAKE_WRITE": "b.py=y = 2"})
        first, other = (queue.load(self.work)["items"][i].get("run") for i in ("q1", "q2"))
        self.assertTrue(first and other, said.stdout + said.stderr)
        row = go_on("y = 3", "g1")
        run, args = Starts._ccx, {"job": first, "seen": row["rev"], "ok": True, "request_id": "a1"}
        with mock.patch.object(Starts, "_ccx", lambda jobs, *a, **k: {"error": "no"} if a[0] == "verify" else run(jobs, *a, **k)):
            self.no("unsure", "accept", **args)            # merged, and the yes is not on record: sent again it is finished
        done = self.ask("accept", **args)["done"]
        got, (one, two) = done["job"], [ledger.load_run(self.p, r) for r in self.rounds() if r != other]
        self.assertTrue(queue.load(self.work)["items"]["q1"].get("merged"))
        self.assertIn("merged into work", done["say"])
        self.assertEqual((notin.merged(self.p.runs / two["run_id"]), notin.taken_in(self.p.runs / two["run_id"])), (True, None))
        (self.p.runs / two["run_id"] / "merge.json").unlink()                     # as when it was cut off before that was noted
        self.assertEqual(filemoves.take(self.p, [one, two], {first}), 0)
        self.assertEqual(((self.work / "b.py").read_text(), got["in_folder"], "accept" in got["can"]), ("y = 3", "yes", False), got)
        self.assertTrue(queue.load(self.work)["items"]["q1"].get("merged"))
        got = take(go_on("y = 4", "g2"), "a2")
        self.assertEqual(((self.work / "b.py").read_text(), got["in_folder"]), ("y = 4", "yes"), got)
        got = take(go_on(None, "g3"), "a3")
        self.assertEqual(((self.work / "b.py").read_text(), got["taken"] is not None), ("y = 4", True), got)

    def test_a_piece_the_person_merged_goes_on(self):
        """Merged by hand, then one more round: only what is new comes in. From a branch without that merge, all of it does."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        for title in ("add y to b.py", "beside it"):
            self.ccx("q", "add", "--to", "codex", "--mode", "write", title)
        said = self.ccx("q", "run", "--max", "2", env={"FAKE_WRITE": "b.py=y = 2"})
        it = queue.load(self.work)["items"]["q1"]
        self.assertTrue(it.get("worktree"), said.stdout + said.stderr)
        subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "by hand", it["branch"]], cwd=self.work, check=True)
        said = self.ccx("verify", it["run"], "--ok", "1")
        self.assertTrue(queue.load(self.work)["items"]["q1"].get("merged"), said.stdout + said.stderr)
        row = self.ask("job", id=it["run"])["job"]
        self.assertEqual((row["in_folder"], self.error("undo", row)), ("yes", ("cannot", f"ccx undo {it['run']}")))
        with writes("c.py=z = 3"):
            self.ask("go_on", job=it["run"], seen=row["rev"], say="and c", request_id="g")
            row = self.ended(it["run"])
        got = self.ask("accept", job=it["run"], seen=row["rev"], ok=True, request_id="a")["done"]
        changed = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=self.work, capture_output=True, text=True).stdout.split()
        self.assertEqual([x for x in changed if x.endswith(".py")], ["c.py"])
        self.assertIn(": 1.", got["say"])
        (self.work / "c.py").unlink()
        subprocess.run(["git", "switch", "-qc", "without", "HEAD~1"], cwd=self.work, check=True)
        for f in self.p.runs.glob("*/taken.json"):
            f.unlink()
        last = [ledger.load_run(self.p, r) for r in self.rounds()]
        last = [r for r in last if r["cwd"] == it["worktree"]]
        self.assertEqual((filemoves.take(self.p, last, {it["run"]}), (self.work / "b.py").exists(), (self.work / "c.py").exists()), (2, True, True))

    def test_a_piece_of_the_queue_that_was_changed_after_its_run(self):
        """The page takes in what the run left. Who put it right by hand says so in a terminal, which names the files."""
        subprocess.run(["git", "switch", "-qc", "work"], cwd=self.work, check=True)
        for title in ("add y to b.py", "beside it"):
            self.ccx("q", "add", "--to", "codex", "--mode", "write", title)
        said = self.ccx("q", "run", "--max", "2", env={"FAKE_WRITE": "b.py=y = 2"})
        it = queue.load(self.work)["items"]["q1"]
        self.assertTrue(it.get("worktree"), said.stdout + said.stderr)
        mine = Path(it["worktree"]) / "b.py"
        was, row = mine.read_bytes(), self.ask("job", id=it["run"])["job"]
        mine.write_bytes(b"y = 3")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.work, capture_output=True, text=True).stdout
        got = self.api.call("accept", {"job": it["run"], "seen": row["rev"], "ok": True, "request_id": "a"}, ME)["error"]
        self.assertTrue(got["code"] == "cannot" and "b.py" in got["say"] and got["next"].startswith("ccx q accept q1"), got)
        self.assertEqual((subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.work, capture_output=True, text=True).stdout, mine.read_bytes()), (head, b"y = 3"))
        look = json.loads(self.ccx("q", "accept", "q1", "--dry-run", "--cwd", str(self.work)).stdout)
        self.assertIn("b.py", look["plan"][0]["changed_after"])
        with self.assertRaisesRegex(LookupError, r"ccx q accept q1(.|\n)*b\.py"):
            ui.merge_preview(self.p, ["ccx", "q", "accept", "q1", "--cwd", str(self.work)])
        mine.write_bytes(was)
        (mine.parent / "more.py").write_text("m")                      # a new one counts too
        self.assertIn("more.py", self.no("cannot", "accept", job=it["run"], seen=row["rev"], ok=True, request_id="a"))
        (mine.parent / "more.py").unlink()
        note = self.p.runs / it["run"] / "undo.json"                     # of a round that was cut off nobody can tell
        kept = note.read_text(encoding="utf-8")
        note.write_text(json.dumps({k: v for k, v in json.loads(kept).items() if k != "after"}), encoding="utf-8")
        self.no("cannot", "accept", job=it["run"], seen=row["rev"], ok=True, request_id="a")
        look = json.loads(self.ccx("q", "accept", "q1", "--dry-run", "--cwd", str(self.work)).stdout)
        self.assertIn("no record", look["plan"][0]["changed_after"])
        note.write_text(kept, encoding="utf-8")
        look = json.loads(self.ccx("q", "accept", "q1", "--dry-run", "--cwd", str(self.work)).stdout)
        self.assertNotIn("changed_after", look["plan"][0])
        self.assertTrue(self.ask("accept", job=it["run"], seen=row["rev"], ok=True, request_id="a")["done"]["did"])
        self.assertEqual((self.work / "b.py").read_bytes(), was)

    def test_a_round_that_another_took_along_waits_no_more(self):
        """The first AI's round was judged right on the command line, another went on in its copy, and the page took both."""
        row = self.copied("b.py=y = 2")
        first = row["id"]
        self.ccx("verify", first, "--ok", "1")
        at = self.p.runs / first
        self.assertEqual(notin.waits(at, ledger.load_run(self.p, first)), self.work.resolve())
        row = self.ask("job", id=first)["job"]
        with writes("c.py=z = 3"):
            self.ask("go_on", job=first, seen=row["rev"], say="and c", to={"agent": "claude"}, request_id="g")
            row = self.ended(first)
        self.ask("accept", job=first, seen=row["rev"], ok=True, request_id="a")
        self.assertEqual(((self.work / "b.py").exists(), (self.work / "c.py").exists()), (True, True))
        self.assertEqual((notin.taken_in(at), notin.waits(at, ledger.load_run(self.p, first))), ("in", None))

    def test_a_copy_that_no_longer_fits_changes_nothing(self):
        row = self.copied("b.py=y = 2")
        (self.work / "b.py").write_text("mine", encoding="utf-8")
        said = self.no("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        self.assertIn("b.py", said)
        self.assertEqual((self.work / "b.py").read_text(), "mine")
        self.assertNotIn("taken", self.ask("job", id=row["id"])["job"])
        (self.work / "b.py").unlink()                      # out of the way: the same request goes through
        self.assertTrue(self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]["did"])

    def test_cut_off_after_the_files_were_in(self):
        row = self.copied("b.py=y = 2")
        with self.last_note(KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.api.call("accept", {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}, ME)
        self.assertTrue((self.work / "b.py").exists())
        half = self.ask("job", id=row["id"])["job"]
        self.assertEqual((half["in_folder"], half["can"]), ("unknown", ["accept", "undo"]))
        for name, more in (("accept", {"ok": False, "say": "no"}), ("go_on", {"say": "more"})):              # they would build on half of it
            self.assertIn("half-way", self.no("cannot", name, job=row["id"], seen=half["rev"], request_id=name, **more))
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]["job"]
        self.assertEqual((got["in_folder"], (self.work / "b.py").read_text()), ("yes", "y = 2"))
        # cut off on the way out, then on the way back in: the same request finishes it
        token = self.ask("undo", job=row["id"], seen=got["rev"], request_id="2")["done"]["confirm"]["token"]
        with self.last_note(KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.api.call("confirm", {"token": token}, ME)
        self.assertEqual(self.ask("undo", job=row["id"], seen=got["rev"], request_id="2")["done"]["confirm"]["token"], token)
        out = self.ask("confirm", token=token)["done"]["job"]
        self.assertEqual((out["in_folder"], (self.work / "b.py").exists(), "bring_back" in out["can"]), ("no", False, True))
        with self.last_note(KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.api.call("undo", {"job": row["id"], "seen": out["rev"], "back": True, "request_id": "3"}, ME)
        got = self.ask("undo", job=row["id"], seen=out["rev"], back=True, request_id="3")["done"]["job"]
        self.assertEqual((got["in_folder"], (self.work / "b.py").exists()), ("yes", True))

    def test_a_question_of_a_job_that_cannot_go_on(self):
        """Its files are half in the folder: that comes first, so no box for an answer is shown."""
        row = self.copied("b.py=y = 2")
        with self.last_note(KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.api.call("accept", {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}, ME)
        rec = ledger.load_run(self.p, row["id"])
        ledger.write_record(self.p.runs / row["id"], {**rec, "result": {"status": "blocked", "summary": "", "open_questions": ["Which zone?"]}, "ok": False})
        look = self.ask("look")
        need, = look["needs"]
        self.assertEqual((need["kind"], need.get("in_words"), look["jobs"][0]["can"]), ("question", None, ["accept", "undo"]))
        self.no("cannot", "answer", need=need["id"], say="the shop's", request_id="2")

    @staticmethod
    def last_note(exc):
        """It stops when the files are in place and that is to be written down."""
        real = filemoves.atomic_json

        def note(f, x, **more):
            if f.name == filemoves.TAKEN and "to" not in x:
                raise exc
            real(f, x, **more)
        return mock.patch.object(filemoves, "atomic_json", note)

    def test_what_an_older_ccx_brought_in_only_in_part(self):
        """It was cut off, a file was saved meanwhile, and that ccx called the rest all of it."""
        row = self.copied("b.py=y = 2;c.py=z = 3")
        self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        f = self.p.runs / row["id"] / filemoves.TAKEN
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "left": ["b.py"]}), encoding="utf-8")
        (self.work / "b.py").write_text("mine\n", encoding="utf-8")
        rev = self.ask("job", id=row["id"])["job"]["rev"]
        with mock.patch.object(self.api.free[0].does, "_ccx", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.ask("accept", job=row["id"], seen=rev, ok=True, request_id="again")
        self.assertIn("b.py", self.ask("accept", job=row["id"], seen=rev, ok=True, request_id="again")["done"]["say"])          # not "all of it is in"
        full = self.ask("job", id=row["id"])
        got = full["job"]
        self.assertEqual((got["in_folder"], "b.py" in full["heed"], "undo" in got["can"], notin.taken_in(f.parent)), ("unknown", True, True, "unclear"), got)
        token = self.ask("undo", job=row["id"], seen=got["rev"], request_id="2")["done"]["confirm"]["token"]
        self.ask("confirm", token=token)
        self.assertEqual(((self.work / "b.py").read_text(encoding="utf-8"), (self.work / "c.py").exists()), ("mine\n", False))
        self.assertNotEqual(self.ask("job", id=row["id"])["job"]["in_folder"], "yes")

    def test_undone_after_it_was_cut_off(self):
        row = self.copied("b.py=y = 2")
        with self.last_note(KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.api.call("accept", {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}, ME)
        half = self.ask("job", id=row["id"])["job"]
        token = self.ask("undo", job=row["id"], seen=half["rev"], request_id="2")["done"]["confirm"]["token"]
        out = self.ask("confirm", token=token)["done"]["job"]
        self.assertEqual((out["in_folder"], (self.work / "b.py").exists()), ("no", False))
        self.no("changed", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")

    def cut(self, name, **args):
        with self.last_note(KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.fail(f"not cut off: {self.api.call(name, args, ME)}")

    def test_taken_again_after_an_undo_was_cut_off(self):
        row = self.copied("b.py=y = 2")
        self.cut("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        half = self.ask("job", id=row["id"])["job"]
        self.cut("confirm", token=self.ask("undo", job=row["id"], seen=half["rev"], request_id="2")["done"]["confirm"]["token"])
        self.assertFalse((self.work / "b.py").exists())
        self.no("changed", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")          # the undo was the newer word
        self.assertFalse((self.work / "b.py").exists())
        half = self.ask("job", id=row["id"])["job"]
        got = self.ask("accept", job=row["id"], seen=half["rev"], ok=True, request_id="3")["done"]["job"]
        self.assertEqual((got["in_folder"], (self.work / "b.py").exists()), ("yes", True))
        # the same where the first yes had come to its end
        self.cut("confirm", token=self.ask("undo", job=row["id"], seen=got["rev"], request_id="4")["done"]["confirm"]["token"])
        self.assertFalse((self.work / "b.py").exists())
        half = self.ask("job", id=row["id"])["job"]
        got = self.ask("accept", job=row["id"], seen=half["rev"], ok=True, request_id="5")["done"]["job"]
        self.assertEqual((got["in_folder"], (self.work / "b.py").exists()), ("yes", True))

    def test_an_old_yes_does_not_go_against_an_undo_that_was_cut_off(self):
        self.old_yes(KeyboardInterrupt)                    # killed when the files were in

    def test_nor_when_ccx_had_noted_the_yes(self):
        real = self.api.free[0].does._ccx

        def noted(*a, **k):
            real(*a, **k)
            raise KeyboardInterrupt
        self.old_yes(noted)

    def old_yes(self, stops):
        row = self.copied("b.py=y = 2")
        with mock.patch.object(self.api.free[0].does, "_ccx", side_effect=stops), self.assertRaises(KeyboardInterrupt):
            self.api.call("accept", {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}, ME)
        half = self.ask("job", id=row["id"])["job"]
        self.cut("confirm", token=self.ask("undo", job=row["id"], seen=half["rev"], request_id="2")["done"]["confirm"]["token"])
        self.no("changed", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        self.assertFalse((self.work / "b.py").exists())

    def test_what_was_saved_after_it_was_cut_off_stays(self):
        """In comes all of it or nothing: it is never counted as taken with a file left out."""
        row = self.copied("a.py=x = 1;b.py=y = 2")
        self.cut("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        (self.work / "a.py").write_text("mine", encoding="utf-8")
        half = self.ask("job", id=row["id"])["job"]
        for i, seen in ("1", row["rev"]), ("2", half["rev"]):
            self.assertIn("a.py", self.no("cannot", "accept", job=row["id"], seen=seen, ok=True, request_id=i))
            now = self.ask("job", id=row["id"])["job"]
            self.assertEqual((now["in_folder"], now["rev"], now["can"], "taken" in now), ("unknown", half["rev"], ["accept", "undo"], False))
            self.assertEqual(((self.work / "a.py").read_text(), (self.work / "b.py").read_text()), ("mine", "y = 2"))
        token = self.ask("undo", job=row["id"], seen=half["rev"], request_id="3")["done"]["confirm"]["token"]
        done = self.ask("confirm", token=token)["done"]
        self.assertEqual(((self.work / "a.py").read_text(), (self.work / "b.py").exists(), "a.py" in done["say"]), ("mine", False, True))
        self.assertNotIn("taken", done["job"])
        now = done["job"]
        self.assertIn("a.py", self.no("cannot", "undo", job=row["id"], seen=now["rev"], back=True, request_id="4"))
        self.no("cannot", "accept", job=row["id"], seen=now["rev"], ok=True, request_id="5")
        self.assertEqual(((self.work / "a.py").read_text(), (self.work / "b.py").exists()), ("mine", False))
        (self.work / "a.py").unlink()                      # as it was before the job: nothing of the person's is in the way any more
        done = self.ask("undo", job=row["id"], seen=now["rev"], back=True, request_id="6")["done"]
        self.assertEqual(((self.work / "a.py").read_text().strip(), (self.work / "b.py").read_text(), done["job"]["in_folder"]), ("x = 1", "y = 2", "yes"))

    def test_an_error_before_anything_moved_leaves_nothing_half_done(self):
        row = self.copied("b.py=y = 2")
        with mock.patch.object(filemoves, "swap", side_effect=PermissionError(13, "Permission denied")):
            self.no("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        self.assertEqual(self.ask("job", id=row["id"])["job"]["in_folder"], "no")

    def test_what_is_in_but_not_on_record_is_unsure(self):
        row = self.copied("b.py=y = 2")
        full = OSError(28, "No space left on device")
        asked = {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}
        with self.last_note(full):
            self.no("unsure", "accept", **asked)
        self.assertTrue((self.work / "b.py").exists())
        with mock.patch.object(self.api.free[0].does, "_ccx", return_value={"error": "locked"}):
            self.assertIn("locked", self.no("unsure", "accept", **asked))
        got = self.ask("accept", **asked)["done"]["job"]
        self.assertEqual((got["taken"], got["in_folder"]), ("unreviewed" if got["proof"] == "not_reviewed" else "yes", "yes"))

    def test_an_old_yes_is_no_answer_to_a_newer_no(self):
        row = self.copied("b.py=y = 2")
        (self.work / "b.py").write_text("mine", encoding="utf-8")
        asked = {"job": row["id"], "seen": row["rev"], "ok": True, "request_id": "1"}
        self.no("cannot", "accept", **asked)
        self.ask("accept", job=row["id"], seen=row["rev"], ok=False, say="no", request_id="2")
        (self.work / "b.py").unlink()
        self.no("changed", "accept", **asked)
        self.assertFalse((self.work / "b.py").exists())

    def goes_on(self, row, what, rid, **more):
        with writes(what):
            self.ask("go_on", job=row["id"], seen=row["rev"], say="more", request_id=rid, **more)
            return self.ended(row["id"])

    def test_no_review_holds_when_the_job_goes_on(self):
        row = self.made(no_review=True)
        for n, more in enumerate(({}, {"to": {"agent": "claude"}})):
            row = self.goes_on(row, "c.py=z = 3", str(n), **more)
            self.assertEqual((row["review"], row.get("reviewer")), ("missing", None), more)
        row = self.goes_on(row, "c.py=z = 4", "3", reviewer={"agent": "codex"})              # asked for now
        self.assertEqual(row["reviewer"]["agent"], "codex")

    def test_no_review_holds_after_it_said_what_it_means_to_do(self):
        row = self.ended(self.begin(no_review=True, tell_first=True))
        self.assertEqual(self.goes_on(row, "c.py=z = 3", "1", mode="write")["review"], "missing")
        self.assertEqual([json.loads(f.read_text(encoding="utf-8"))["review_mode"] for f in ledger.record_files(self.p)], ["off"] * 2)

    def test_no_review_holds_when_another_takes_over_a_stopped_job(self):
        with writes(**HANGS):
            job = self.begin(no_review=True)
            self.ask("stop", job=job, request_id="1")
            row = self.ended(job)
        row = self.goes_on(row, "c.py=z = 3", "2", to={"agent": "claude"})
        self.assertEqual((row["by"]["agent"], row["review"], row.get("reviewer")), ("claude", "missing", None))

    def test_all_rounds_in_the_copy_come_in(self):
        row = self.copied("b.py=y = 2")
        row = self.goes_on(row, "c.py=z = 3", "1", to={"agent": "claude"})                   # another AI: its own record of files
        self.assertEqual([x["path"] for x in self.ask("job", id=row["id"])["files"]], ["b.py", "c.py"])
        text = self.ask("text", id=row["id"], what="diff")["text"]
        self.assertEqual(("b.py" in text, "c.py" in text), (True, True))
        file = max(self.p.runs.glob("*/undo.json"))              # how the last round left the copy cannot be told: nothing is left out
        whole = file.read_bytes()
        file.write_text(json.dumps({k: v for k, v in json.loads(whole).items() if k != "after"}), encoding="utf-8")
        text = self.ask("text", id=row["id"], what="diff")["text"]
        file.write_bytes(whole)
        self.assertEqual(("b.py" in text, "not known how" in text), (True, True))
        row = self.goes_on(row, "", "2", mode="read")
        self.assertEqual((row["mode"], row["in_folder"], "accept" in row["can"]), ("write", "no", True))       # a question about it: the job is still one that changed files
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="3")["done"]
        self.assertEqual([(self.work / n).read_text() for n in ("b.py", "c.py")], ["y = 2", "z = 3"])
        self.assertEqual((got["job"]["in_folder"], "undo" in got["job"]["can"]), ("yes", True))
        row = self.goes_on(got["job"], "b.py=y = 4", "4", mode="write")                      # only what is new since
        self.assertEqual((row["in_folder"], (self.work / "b.py").read_text()), ("no", "y = 2"))
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="5")["done"]
        self.assertEqual(((self.work / "b.py").read_text(), "undo" in got["job"]["can"]), ("y = 4", True))
        # and both go out together, from the last one back, and come in again together
        ask = self.ask("undo", job=row["id"], seen=got["job"]["rev"], request_id="6")["done"]["confirm"]
        self.assertTrue("b.py" in ask["say"] and "c.py" in ask["say"], ask["say"])
        done = self.ask("confirm", token=ask["token"])["done"]["job"]
        self.assertEqual(((self.work / "b.py").exists(), (self.work / "c.py").exists(), done["in_folder"], done["undone"], done["as_before"]),
                         (False, False, "no", True, True))
        done = self.ask("undo", job=row["id"], seen=done["rev"], back=True, request_id="7")["done"]
        self.assertEqual(((self.work / "b.py").read_text(), (self.work / "c.py").read_text(), done["job"]["in_folder"]), ("y = 4", "z = 3", "yes"))
        self.assertIn(": 2.", done["say"])

    def test_the_note_of_an_earlier_accept_is_damaged(self):
        """Whether that round is in the project cannot be told then: nothing goes out or in, and the note is named."""
        row = self.copied("b.py=y = 2")
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]
        row = self.goes_on(got["job"], "c.py=z = 3", "2", mode="write")
        note = self.p.runs / self.rounds()[1] / filemoves.TAKEN
        whole = note.read_bytes()
        note.write_bytes(whole[:40])
        now = self.ask("job", id=row["id"])["job"]
        self.assertEqual((now["in_folder"], [x for x in now["can"] if x in ("accept", "undo")]), ("unknown", []))
        self.assertIn(str(note), self.no("cannot", "accept", job=row["id"], seen=now["rev"], ok=True, request_id="3"))
        self.assertFalse((self.work / "c.py").exists())
        note.write_bytes(whole)
        now = self.ask("job", id=row["id"])["job"]
        got = self.ask("accept", job=row["id"], seen=now["rev"], ok=True, request_id="4")["done"]["job"]
        ask = self.ask("undo", job=row["id"], seen=got["rev"], request_id="5")["done"]["confirm"]
        note.write_bytes(b"\xef\xbb\xbf" + whole)                              # an editor's mark in front of it hides nothing
        self.assertIn("b.py", self.ask("undo", job=row["id"], seen=got["rev"], request_id="bom")["done"]["confirm"]["say"])
        for bad in (whole[:40], b"[]", b"{}", b'{"in": true}', None):          # None: it is gone, and the later round tells of it
            if bad is None:
                note.unlink()
            else:
                note.write_bytes(bad)
            now = self.ask("job", id=row["id"])["job"]
            self.assertEqual((now["in_folder"], now["taken"], [x for x in now["can"] if x in ("accept", "undo")]), ("unknown", "yes", []))
            self.assertIn(str(note), self.ask("job", id=row["id"])["heed"])
            self.assertIn(str(note), self.no("cannot", "undo", job=row["id"], seen=now["rev"], request_id=f"6{bad and len(bad)}"))
            self.no("changed", "confirm", token=ask["token"])
            self.assertEqual([(self.work / n).read_text() for n in ("b.py", "c.py")], ["y = 2", "z = 3"])
        note.write_bytes(whole)                                                # there again: as if nothing had been
        self.assertTrue(self.ask("confirm", token=ask["token"])["done"]["job"]["undone"])
        self.assertEqual([(self.work / n).exists() for n in ("b.py", "c.py")], [False, False])
        for n, spoil in enumerate((lambda: note.write_bytes(b"{"), note.unlink)):
            spoil()
            now = self.ask("job", id=row["id"])["job"]
            self.assertEqual(("bring_back" in now["can"], "undone" in now), (False, False))
            self.assertIn(str(note), self.no("cannot", "undo", job=row["id"], seen=now["rev"], back=True, request_id=f"7{n}"))
            self.assertEqual([(self.work / x).exists() for x in ("b.py", "c.py")], [False, False])

    def test_the_record_of_an_earlier_round_is_damaged(self):
        """The later one does not know then that it goes on with that; it says so before it asks."""
        row = self.copied("b.py=y = 2")
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]
        row = self.goes_on(got["job"], "c.py=z = 3", "2", mode="write")
        self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="3")
        late, early = self.rounds()[:2]
        (self.p.runs / early / "run.json").write_bytes(b"{")
        now = self.ask("job", id=late)["job"]
        self.assertIn(early, self.no("cannot", "undo", job=now["id"], seen=now["rev"], request_id="4"))
        self.assertEqual([(self.work / n).read_text() for n in ("b.py", "c.py")], ["y = 2", "z = 3"])

    def test_a_second_round_that_was_cut_off_on_its_way_in_does_not_go_out_alone(self):
        row = self.copied("b.py=y = 2")
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]
        row = self.goes_on(got["job"], "c.py=z = 3", "2", mode="write")
        self.cut("accept", job=row["id"], seen=row["rev"], ok=True, request_id="3")
        half = self.ask("job", id=row["id"])["job"]
        self.assertEqual((half["in_folder"], half["can"]), ("unknown", ["accept"]))
        self.assertIn("Take it first", self.no("cannot", "undo", job=row["id"], seen=half["rev"], request_id="4"))
        got = self.ask("accept", job=row["id"], seen=half["rev"], ok=True, request_id="5")["done"]["job"]
        ask = self.ask("undo", job=row["id"], seen=got["rev"], request_id="6")["done"]["confirm"]
        self.assertTrue("b.py" in ask["say"] and "c.py" in ask["say"], ask["say"])
        done = self.ask("confirm", token=ask["token"])["done"]["job"]
        self.assertEqual(((self.work / "b.py").exists(), (self.work / "c.py").exists(), done["in_folder"], done["undone"]), (False, False, "no", True))
        # they come in again together, or that is finished first
        self.cut("undo", job=row["id"], seen=done["rev"], back=True, request_id="7")
        half = self.ask("job", id=row["id"])["job"]
        self.assertEqual((half["can"], self.api.call("undo", {"job": row["id"], "seen": half["rev"], "request_id": "8"}, ME)["error"]["code"]), (["accept"], "cannot"))
        got = self.ask("accept", job=row["id"], seen=half["rev"], ok=True, request_id="9")["done"]["job"]
        self.assertEqual(((self.work / "b.py").read_text(), (self.work / "c.py").read_text(), got["in_folder"]), ("y = 2", "z = 3", "yes"))
        # cut off on the way out: the question names the files of both
        self.cut("confirm", token=self.ask("undo", job=row["id"], seen=got["rev"], request_id="10")["done"]["confirm"]["token"])
        half = self.ask("job", id=row["id"])["job"]
        ask = self.ask("undo", job=row["id"], seen=half["rev"], request_id="11")["done"]["confirm"]
        self.assertTrue("b.py" in ask["say"] and "c.py" in ask["say"], ask["say"])
        done = self.ask("confirm", token=ask["token"])["done"]["job"]
        self.assertEqual(((self.work / "b.py").exists(), (self.work / "c.py").exists(), done["undone"]), (False, False, True))
        # an older ccx took only the last round out, and left it at that
        note = self.p.runs / self.rounds()[-2] / filemoves.TAKEN
        note.write_text(json.dumps({**json.loads(note.read_text("utf-8")), "in": True}), encoding="utf-8")
        row = self.ask("job", id=row["id"])["job"]
        self.assertEqual((row["in_folder"], "undone" in row), ("yes", False))

    def test_the_question_says_of_which_files_only_a_part_goes(self):
        lines = [f"line {i}\n" for i in range(20)]
        for args in (("add", "long.txt"), ("commit", "-qm", "long")):
            (self.work / "long.txt").write_text("".join(lines), encoding="utf-8", newline="")
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        row = self.copied("long.txt=" + "".join(["two\n", *lines[1:]]))
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]
        ask = self.ask("undo", job=row["id"], seen=got["job"]["rev"], request_id="2")["done"]["confirm"]
        self.assertNotIn("changed again since", ask["say"])
        (self.work / "long.txt").write_text("".join(["two\n", *lines[1:19], "mine\n"]), encoding="utf-8", newline="")
        self.assertIn("error", self.api.call("confirm", {"token": ask["token"]}, ME))             # not what the question said
        ask = self.ask("undo", job=row["id"], seen=self.ask("job", id=row["id"])["job"]["rev"], request_id="3")["done"]["confirm"]
        self.assertIn("changed again since", ask["say"])
        self.ask("confirm", token=ask["token"])
        self.assertEqual((self.work / "long.txt").read_text(encoding="utf-8"), "".join([*lines[:19], "mine\n"]))

    def test_only_what_was_seen_is_taken(self):
        row = self.copied("b.py=y = 2")
        copy = Path(self.ask("job", id=row["id"])["folder"])
        (copy / "b.py").write_text("edited later", encoding="utf-8")
        self.assertIn("b.py", self.no("cannot", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1"))
        (copy / "b.py").write_text("y = 2", encoding="utf-8", newline="")
        self.goes_on(row, "b.py=y = 5", "2")               # a new round since: the first word was not about it
        self.no("changed", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        self.assertFalse((self.work / "b.py").exists())

    def test_a_note_may_begin_with_a_dash(self):
        row = self.made()
        got = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, say="--ok 0", request_id="1")["done"]
        self.assertEqual(got["job"]["taken"], "yes")

    def test_yes_and_no_at_once(self):
        row = self.made()
        with ThreadPoolExecutor(2) as pool:
            got = list(pool.map(lambda ok: self.api.call("accept", {"job": row["id"], "seen": row["rev"], "ok": ok, "say": "so", "request_id": f"r{ok}"}, ME),
                                (True, False)))
        self.assertEqual(sorted(x["ok"] for x in got), [False, True], got)
        self.assertIn(next(x for x in got if not x["ok"])["error"]["code"], ("changed", "busy"))

    def test_not_while_somebody_writes_there(self):
        row = self.copied()
        with writes(**HANGS):
            jid = self.begin("add z to z.py")
        self.no("busy", "accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")
        self.assertFalse((self.work / "b.py").exists())
        self.ask("stop", job=jid, request_id="2")


class TestUndo(Writes):
    def setUp(self):
        super().setUp()
        self.commit(a_py="x = 0\n", keep_txt="same\n")

    def undone(self, row, rid="u", caller=ME):
        ask = self.ask("undo", caller, job=row["id"], seen=row["rev"], request_id=rid)["done"]
        return ask, lambda who=caller: self.ask("confirm", who, token=ask["confirm"]["token"])["done"]

    def test_there_and_back(self):
        row = self.made("a.py=x = 1")
        ask, yes = self.undone(row)
        self.assertEqual((ask["did"], ask["confirm"]["kind"], (self.work / "a.py").read_text()), (False, "tap", "x = 1"))
        self.assertIn("a.py", ask["confirm"]["say"])
        self.assertTrue(ask["confirm"]["say"].rstrip('."').endswith("add x to a.py"))        # an AI's or a person's words come last
        self.assertEqual(self.undone(row)[0]["confirm"]["token"], ask["confirm"]["token"])
        self.no("changed", "confirm", LINE, token=ask["confirm"]["token"])                   # another place's question
        self.no("changed", "confirm", token="c-nope")
        for _ in range(2):
            done = yes()
            self.assertEqual((done["did"], (self.work / "a.py").read_text(), done["job"]["undone"]), (True, "x = 0\n", True))
        self.assertIn(("undone", "page"), self.steps(row["id"]))
        self.assertTrue(self.ask("undo", job=row["id"], seen=row["rev"], request_id="u")["done"]["did"])
        for _ in range(2):
            back = self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")["done"]
            self.assertEqual(((self.work / "a.py").read_text(), "undone" in back["job"], "undo" in back["job"]["can"]), ("x = 1", False, True))
        self.assertEqual(self.undone(back["job"], "u2")[1]()["did"], True)                   # and once more
        self.assertEqual((self.work / "a.py").read_text(), "x = 0\n")

    def test_only_its_own_undo_is_taken_back(self):
        """`ccx undo` keeps its own copies: what an earlier undo from here kept is older than what the person had last."""
        row = self.made("new.py=n = 1")
        done = self.undone(row)[1]()
        back = self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")["done"]["job"]
        self.assertTrue((self.work / "new.py").exists())
        r = self.ccx("undo", back["id"], "--apply")
        self.assertEqual((r.returncode, (self.work / "new.py").exists()), (0, False), r.stdout + r.stderr)
        now = self.ask("job", id=row["id"])["job"]
        self.assertEqual((now["undone"], "bring_back" in now["can"]), (True, False))
        self.no("cannot", "undo", job=row["id"], seen=now["rev"], back=True, request_id="b2")
        self.assertFalse((self.work / "new.py").exists())

    def test_of_a_file_git_does_not_track_only_its_own_lines_go(self):
        rows = [f"line {i}" for i in range(40)]
        text = "\n".join(rows)
        (self.work / "app.py").write_text(text, encoding="utf-8", newline="")            # there before, and not given to git
        first = self.made("app.py=" + text.replace("line 10", "one") + ";h.py=h")
        self.made("app.py=" + text.replace("line 10", "one").replace("line 30", "two"))
        ask = self.ask("undo", job=first["id"], seen=self.ask("job", id=first["id"])["job"]["rev"], request_id="1")["done"]["confirm"]
        self.assertTrue("app.py" in ask["say"] and "h.py" in ask["say"], ask["say"])
        self.assertTrue(self.ask("confirm", token=ask["token"])["done"]["job"]["undone"])
        self.assertEqual(((self.work / "app.py").read_text(encoding="utf-8"), (self.work / "h.py").exists()), (text.replace("line 30", "two"), False))

    def test_of_a_file_git_does_not_track_the_same_line_stops_all_of_it(self):
        rows = [f"line {i}" for i in range(40)]
        text = "\n".join(rows)
        (self.work / "app.py").write_text(text, encoding="utf-8", newline="")
        first = self.made("app.py=" + text.replace("line 10", "one") + ";h.py=h")
        self.made("app.py=" + text.replace("line 10", "one").replace("line 11", "two"))
        now = (self.work / "app.py").read_bytes()
        self.assertIn("app.py", self.no("cannot", "undo", job=first["id"], seen=self.ask("job", id=first["id"])["job"]["rev"], request_id="1"))
        self.assertEqual(((self.work / "app.py").read_bytes(), (self.work / "h.py").exists()), (now, True))

    def test_what_git_ignores_by_now_stays_and_the_rest_goes(self):
        row = self.made("a.py=x = 1;build.log=log")
        exclude = self.work / ".git/info/exclude"
        exclude.write_text(exclude.read_text(encoding="utf-8") + "*.log\n", encoding="utf-8")
        ask = self.ask("undo", job=row["id"], seen=row["rev"], request_id="1")["done"]["confirm"]
        self.assertIn("build.log", ask["say"])
        said = self.ask("confirm", token=ask["token"])["done"]["say"]
        self.assertEqual([(self.work / n).read_text(encoding="utf-8") for n in ("a.py", "build.log")], ["x = 0\n", "log"])
        self.assertIn("build.log", said)

    def test_two_yeses_at_once_undo_once(self):
        row = self.copied("b.py=y = 2")
        row = self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="1")["done"]["job"]
        token, real, moves, said = self.ask("undo", job=row["id"], seen=row["rev"], request_id="2")["done"]["confirm"]["token"], filemoves.move_taken, [], []

        both = [threading.Thread(target=lambda: said.append(self.ask("confirm", token=token)["done"]["did"])) for _ in range(2)]

        def slowly(*args):                                 # the second yes comes while the first moves files: it waits 2 seconds at most
            moves.append(1)
            if len(moves) == 1:
                both[1].start()
                time.sleep(.3)
            return real(*args)
        with mock.patch.object(filemoves, "move_taken", slowly):
            both[0].start()
            for t in both:
                t.join()
        self.assertEqual((moves, said), ([1], [True, True]))

    def test_brought_back_but_not_on_record(self):
        row = self.made("a.py=x = 1")
        done = self.undone(row)[1]()
        with mock.patch.object(filemoves.ledger, "append_event", side_effect=OSError(28, "No space left")):
            self.no("unsure", "undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")
        self.assertTrue(self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")["done"]["did"])
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")

    def test_a_copy_that_somebody_changed_since_is_not_what_comes_back(self):
        row = self.made("a.py=x = 1;b.py=y = 1")
        done = self.undone(row)[1]()
        copies = {n: next(x for x in self.work.rglob(n) if ".ccx" in x.parts and "undo" in x.parts) for n in ("a.py", "b.py")}
        for name, copy in copies.items():                  # one that was there before, and a new one
            with self.subTest(name):
                was, now = copy.read_bytes(), {x.name: x.read_bytes() for x in self.work.iterdir() if x.is_file()}
                copy.write_bytes(b"x = 7")
                got = self.no("cannot", "undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id=name)
                self.assertIn(name, str(got))
                self.assertEqual({x.name: x.read_bytes() for x in self.work.iterdir() if x.is_file()}, now)
                copy.write_bytes(was)
        for copy in copies.values():
            copy.write_bytes(b"x = 7")
        got = str(self.no("cannot", "undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="all"))
        self.assertTrue("a.py" in got and "b.py" in got, got)
        for name, copy in copies.items():
            copy.write_bytes(b"x = 1" if name == "a.py" else b"y = 1")
        self.assertTrue(self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")["done"]["did"])
        self.assertEqual(((self.work / "a.py").read_text(), (self.work / "b.py").read_text()), ("x = 1", "y = 1"))

    def test_a_copy_that_could_not_be_read_just_then_is_compared_with_what_the_job_left(self):
        """As one of an older ccx, whose note says nothing about the copies. Changed, or with nothing to compare it with, it stays out."""
        row, real = self.made("a.py=x = 1;b.py=y = 1"), filemoves.print_of

        def busy(f):
            if ".ccx" in f.parts and "undo" in f.parts:
                raise PermissionError(13, "in use", str(f))
            return real(f)
        with mock.patch.object(filemoves, "print_of", busy):
            done = self.undone(row)[1]()
        self.assertEqual(json.loads((self.p.runs / row["id"] / "back.json").read_text(encoding="utf-8"))["copies_are"], {})
        copies = {n: next(x for x in self.work.rglob(n) if ".ccx" in x.parts and "undo" in x.parts) for n in ("a.py", "b.py")}
        now = {x.name: x.read_bytes() for x in self.work.iterdir() if x.is_file()}

        def stays(*names):
            got = str(self.no("cannot", "undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="-".join(names) + str(time.time())))
            self.assertEqual([n for n in copies if n in got], list(names), got)
            self.assertEqual({x.name: x.read_bytes() for x in self.work.iterdir() if x.is_file()}, now)
            self.assertTrue((self.p.runs / row["id"] / "undone.json").exists())
        for name, copy in copies.items():
            was = copy.read_bytes()
            for other in (b"x = 7", was + b"\r\n"):
                copy.write_bytes(other)
                stays(name)
            copy.write_bytes(was)
        note = self.p.runs / row["id"] / "undo.json"
        snap = json.loads(note.read_text(encoding="utf-8"))
        note.write_text(json.dumps({k: v for k, v in snap.items() if k not in ("wrote", "end_raw")}), encoding="utf-8")
        stays("a.py", "b.py")
        note.write_text(json.dumps(snap), encoding="utf-8")
        self.assertTrue(self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")["done"]["did"])
        self.assertEqual(((self.work / "a.py").read_text(), (self.work / "b.py").read_text()), ("x = 1", "y = 1"))

    def test_what_could_only_be_undone_in_part_can_be_brought_back(self):
        (self.work / ".env").write_text("KEY=1\n", encoding="utf-8")                      # may hold a key: no copy is kept
        ask, yes = self.undone(self.made("a.py=x = 1;.env=KEY=2"))
        done = yes()
        self.assertEqual((done["did"], (self.work / "a.py").read_text(), "undone" in done["job"]), (True, "x = 0\n", False))
        self.assertIn(".env", done["say"])
        self.assertIn("bring_back", done["job"]["can"])
        self.ask("undo", job=done["job"]["id"], seen=done["job"]["rev"], back=True, request_id="b")
        self.assertEqual(((self.work / "a.py").read_text(), (self.work / ".env").read_text()), ("x = 1", "KEY=2"))

    def test_killed_between_the_undo_and_its_note(self):
        row = self.made("a.py=x = 1")
        ask, yes = self.undone(row)
        with mock.patch.object(filemoves, "note_undo", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.api.call("confirm", {"token": ask["confirm"]["token"]}, ME)
        done = yes()
        self.assertEqual((done["did"], (self.work / "a.py").read_text(), "bring_back" in done["job"]["can"], "brought back" in done["say"]),
                         (True, "x = 0\n", False, False))

    def test_new_and_deleted_files(self):
        with writes("new.py=n = 1", FAKE_DELETE="keep.txt"):
            row = self.ended(self.begin())
        self.assertFalse((self.work / "keep.txt").exists())
        done = self.undone(row)[1]()
        self.assertEqual(((self.work / "keep.txt").exists(), (self.work / "new.py").exists()), (True, False))
        self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")
        self.assertEqual(((self.work / "keep.txt").exists(), (self.work / "new.py").read_text()), (False, "n = 1"))

    def test_after_somebody_took_over(self):
        """It is one job over its AIs: an undo takes all of it. What was committed in between is no longer its to take."""
        for committed in (False, True):
            with self.subTest(committed=committed):
                row = self.made(f"a.py=x = {1 + committed}")
                if committed:
                    subprocess.run(["git", "commit", "-qam", "the person"], cwd=self.work, check=True, capture_output=True)
                with writes("b.py=y = 1"):
                    self.ask("go_on", job=row["id"], seen=row["rev"], to={"agent": "claude"}, request_id=f"g{committed}")
                ask, yes = self.undone(self.ended(row["id"]), f"u{committed}")
                self.assertEqual("rounds before" in ask["confirm"]["say"], committed, ask["confirm"]["say"])
                done = yes()
                self.assertEqual(((self.work / "b.py").exists(), (self.work / "a.py").read_text().strip()), (False, "x = 2" if committed else "x = 0"))
                self.assertEqual(("undone" in done["job"], done["job"]["in_folder"], "bring_back" in done["job"]["can"]),
                                 (not committed, "yes" if committed else "no", True))
                self.assertEqual(done["job"].get("as_before"), None if committed else True)
                self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id=f"b{committed}")
                self.assertEqual(((self.work / "b.py").exists(), (self.work / "a.py").read_text()), (True, f"x = {1 + committed}"))
                (self.work / "b.py").unlink()

    def test_a_round_that_only_read_breaks_no_chain(self):
        row = self.made("a.py=x = 1")
        self.ask("go_on", job=row["id"], seen=row["rev"], mode="read", say="look", request_id="g1")
        row = self.ended(row["id"])
        with writes("b.py=y = 1"):
            self.ask("go_on", job=row["id"], seen=row["rev"], mode="write", say="more", request_id="g2")
        ask, yes = self.undone(self.ended(row["id"]), "u")
        self.assertNotIn("rounds before", ask["confirm"]["say"])
        done = yes()["job"]
        self.assertEqual(((self.work / "b.py").exists(), (self.work / "a.py").read_text().strip(), "undone" in done, done["in_folder"]),
                         (False, "x = 0", True, "no"))

    def test_a_yes_is_for_what_was_shown(self):
        row = self.made("a.py=x = 1")
        ask, yes = self.undone(row)
        self.ask("accept", job=row["id"], seen=row["rev"], ok=True, request_id="a")
        self.no("changed", "confirm", token=ask["confirm"]["token"])
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")
        self.undone(self.ask("job", id=row["id"])["job"], "u2")[1]()
        with closing(self.api.free[0].does._db()) as db:           # days later, when the question is forgotten
            db.execute("DELETE FROM yes")
        self.assertTrue(self.ask("undo", job=row["id"], seen=row["rev"], request_id="u2")["done"]["did"])

    def test_nothing_newer_is_lost(self):
        row = self.made("a.py=x = 1")
        ask, yes = self.undone(row)
        (self.work / "extra.py").write_text("mine", encoding="utf-8")                        # elsewhere: no reason to refuse
        (self.work / "a.py").write_text("x = 2", encoding="utf-8")                           # it is not as it was shown any more
        got = self.api.call("confirm", {"token": ask["confirm"]["token"]}, ME)
        self.assertEqual((got["ok"], (self.work / "a.py").read_text()), (False, "x = 2"))
        (self.work / "a.py").write_text("x = 1", encoding="utf-8")
        done = yes()
        self.assertEqual(((self.work / "a.py").read_text(), (self.work / "extra.py").read_text()), ("x = 0\n", "mine"))
        (self.work / "a.py").write_text("newer", encoding="utf-8")
        self.assertIn("a.py", self.no("cannot", "undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b"))
        self.assertEqual((self.work / "a.py").read_text(), "newer")

    def test_what_cannot_be_undone(self):
        row = self.made("a.py=x = 1")
        self.no("changed", "undo", job=row["id"], seen="r-old", request_id="1")
        self.no("cannot", "undo", job=row["id"], seen=row["rev"], back=True, request_id="2")
        self.no("not_allowed", "undo", Caller("ai", "claude", self.work), job=row["id"], seen=row["rev"], request_id="3")
        with mock.patch("ccx.apidoes.YES_FOR", -1):
            self.no("changed", "undo", job=row["id"], seen=row["rev"], request_id="4")


class TestNoGit(Calls):
    def test_there_and_back(self):
        """With `[snapshots] no_git` ccx copies a folder that is not in git, and an undo on the page goes by that copy."""
        (self.work / ".git").rename(self.work.parent / "git-was")
        (self.work / "a.py").write_text("x = 0\n", encoding="utf-8")
        (self.work / "big.bin").write_bytes(b"0" * (keptgit.BIG_BYTES + 1))
        self.ccx("config", "set", "snapshots.no_git", "true")
        plan = self.ask("plan", wish={"task": "change a.py", "mode": "write", "to": {"agent": "codex"}})["plan"]
        self.assertEqual(plan["can_undo"], "yes")
        with writes("a.py=x = 1"):
            row = self.ended(self.ask("start", plan=plan["id"], request_id="s")["done"]["job"]["id"])
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")
        self.assertIn("+x = 1", self.ask("text", id=row["id"], what="diff")["text"])
        (self.work / "big.bin").write_bytes(b"1" * (keptgit.BIG_BYTES + 1))              # never copied, and changed since
        ask = self.ask("undo", job=row["id"], seen=row["rev"], request_id="u")["done"]
        done = self.ask("confirm", token=ask["confirm"]["token"])["done"]
        self.assertEqual((done["did"], (self.work / "a.py").read_text(), "undone" in done["job"]), (True, "x = 0\n", False))      # it may be the job's
        self.assertIn("big.bin", ask["confirm"]["say"])
        self.assertIn("big.bin", done["say"])
        self.assertNotIn("as_before", done["job"])
        self.assertIn("bring_back", done["job"]["can"])
        self.ask("undo", job=row["id"], seen=done["job"]["rev"], back=True, request_id="b")
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")


class TestQueueAnswer(Calls):
    def hold(self, brief):
        # Even the full timestamps of the pieces and their questions can coincide.
        with mock.patch.object(time, "time", return_value=1700000000.25):
            queue.add(self.work, "Chart", brief)
            asked = decisions.hold(self.work, "q1", "Colour?", "blue,red")
        self.assertEqual(asked, {"id": "q1.1", "question": "Colour?", "options": ["blue", "red"]})

    def start_over(self, saved="old.jsonl"):
        queuecopy.in_project(self.work).rename(self.work / saved)
        code = queue.confirm(self.work, ["deleted"])["code"]
        self.assertTrue(queue.confirm(self.work, ["deleted"], code=code)["confirmed"])

    def import_question(self, rows):
        mirror = queuecopy.in_project(self.work)
        mirror.parent.mkdir(parents=True, exist_ok=True)
        with mirror.open("ab") as f:
            f.write(rows)
        self.confirm_question()

    def confirm_question(self):
        code = queue.confirm(self.work, ["q1"])["code"]
        self.assertTrue(queue.confirm(self.work, ["q1"], code=code)["confirmed"])

    def rebuild(self, rows, saved="old.jsonl"):
        with mock.patch.object(time, "time", return_value=1700000000.25):
            self.start_over(saved)
            self.import_question(rows)

    def look_while_replacing(self, replace):
        journal = queue.journal(self.work).resolve()
        rd = self.api.free[-1].reads.rd
        read = rd.records
        replacements = []

        def after_read(f, *args, **kwargs):
            found = read(f, *args, **kwargs)
            if f.resolve() == journal:  # a short Windows temp path can name the same journal
                replace()
                replacements.append(f)
            return found

        with mock.patch.object(rd, "records", after_read):
            shown = self.ask("look")
        self.assertEqual(len(replacements), 1)
        return shown

    def check_replaced(self, before):
        old, = before["needs"]
        journal, mirror = queue.journal(self.work), queuecopy.in_project(self.work)
        untouched = journal.read_bytes(), mirror.read_bytes()
        with mock.patch.object(self, "api", type(self.api)(self.p)):   # no intervening look by the new client
            self.no("changed", "answer", need=old["id"], option="blue", request_id="old")
            self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])
        self.assertEqual((journal.read_bytes(), mirror.read_bytes()), untouched)
        self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])
        current, = self.ask("look")["needs"]
        self.assertNotEqual(current["id"], old["id"])
        self.ask("answer", need=current["id"], option="red", request_id="new")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_importing_the_same_question_in_another_project_at_this_path(self):
        self.hold("Plot rainfall")
        before = self.ask("look")
        mirror = queuecopy.in_project(self.work).read_bytes()
        moved = self.work.rename(self.work.with_name("moved"))
        queue.add(moved, "Key", "Draw a key")       # the original copy follows its project
        original = queue.journal(moved).read_bytes()
        self.work.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        self.import_question(mirror)
        self.check_replaced(before)
        self.assertEqual(queue.journal(moved).read_bytes(), original)

    def test_a_question_of_a_folder_that_is_away_is_still_listed(self):
        self.hold("Plot rainfall")
        before, = self.ask("look")["needs"]
        away = self.work.rename(self.work.with_name("away"))
        for api in (self.api, type(self.api)(self.p)):       # one that has read it before, and a new one
            with mock.patch.object(self, "api", api):
                shown = self.ask("look")
                need, = shown["needs"]
                self.assertEqual((need["ask"], shown.get("unread")), (before["ask"], None))
                self.no("cannot", "answer", need=need["id"], option="blue", request_id="away")
                self.assertFalse(self.work.exists())         # nor made anew for the lock
        away.rename(self.work)
        current, = self.ask("look")["needs"]
        self.assertEqual(current["id"], before["id"])
        self.ask("answer", need=current["id"], option="red", request_id="back")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_an_answer_to_a_queue_whose_first_line_is_damaged(self):
        self.hold("Plot rainfall")
        journal = queue.journal(self.work)
        journal.write_bytes(b"{damaged\n" + journal.read_bytes().partition(b"\n")[2])
        need, = self.ask("look")["needs"]
        self.ask("answer", need=need["id"], option="red", request_id="new")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")
        self.assertEqual(json.loads(journal.read_bytes().partition(b"\n")[0])["ev"], "queue")

    def test_an_answer_that_is_saved_is_not_called_changed_for_a_line_behind_it(self):
        self.hold("Plot rainfall")
        need, = self.ask("look")["needs"]
        journal, put = queue.journal(self.work), queuecopy._put

        def and_more(fh, data):
            put(fh, data)
            if b'"answer": "red"' in data and queuecopy._there(journal, fh):
                with journal.open("ab") as f:
                    f.write(b'{"ev": "budget", "usd": 5, "ts": 1700000001}\n')

        with mock.patch.object(queuecopy, "_put", and_more):
            self.ask("answer", need=need["id"], option="red", request_id="new")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_an_answer_in_a_moved_project_can_be_its_first_write_there(self):
        self.hold("Plot rainfall")
        moved = self.work.rename(self.work.with_name("moved"))
        need, = self.ask("look", project=self.known(moved))["needs"]
        self.ask("answer", need=need["id"], option="red", request_id="new")
        self.assertEqual(queue.load(moved)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_reimport_after_declining_the_moved_queue_requires_a_new_answer(self):
        self.hold("Plot rainfall")
        rows = queuecopy.in_project(self.work).read_bytes()
        queue.add(self.work, "Key", "Draw a key")
        self.work = self.work.rename(self.work.with_name("moved"))
        before = self.ask("look", project=self.known(self.work))
        # Lose only the unrelated piece. Decline the old copy, then accept q1 unchanged.
        queuecopy.in_project(self.work).write_bytes(rows)
        code = queue.confirm(self.work, ["moved"], ok=False)["code"]
        self.assertTrue(queue.confirm(self.work, ["moved"], ok=False, code=code)["set_aside"])
        with mock.patch.object(time, "time", return_value=1700000000.25):
            self.confirm_question()
        self.check_replaced(before)

    def test_unrelated_write_after_moving_a_rebuilt_queue_keeps_the_question(self):
        self.hold("Plot rainfall")
        self.start_over()
        self.hold("Plot wind")
        moved = self.work.rename(self.work.with_name("moved"))
        need, = self.ask("look", project=self.known(moved))["needs"]
        queue.add(moved, "Key", "Draw a key")
        self.ask("answer", need=need["id"], option="red", request_id="new")
        self.assertEqual(queue.load(moved)["items"]["q1"]["questions"][0]["answer"], "red")

    def check_rebuilt_copy(self):
        old, = self.ask("look", project=self.pid)["needs"]
        journal, mirror = queue.journal(self.work), queuecopy.in_project(self.work)
        rows, shadow = journal.read_bytes(), mirror.read_bytes()
        saved = journal.rename(journal.with_suffix(".old"))
        journal.write_bytes(rows)  # even the origin was copied
        self.assertFalse(saved.samefile(journal))
        with mock.patch.object(self, "api", type(self.api)(self.p)):
            self.no("changed", "answer", need=old["id"], say="blue", request_id="late")
            self.assertEqual((journal.read_bytes(), mirror.read_bytes()), (rows, shadow))
            current, = self.ask("look", project=self.pid)["needs"]
            self.assertNotEqual(current["id"], old["id"])
            self.ask("answer", need=current["id"], say="red", request_id="new")
        self.assertEqual(saved.read_bytes(), rows)
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_identical_copy_rebuilt_after_takeover_needs_a_new_answer(self):
        self.older_question()
        queuecopy.begin(self.p, self.work)
        self.check_rebuilt_copy()

    def test_identical_copy_rebuilt_after_migration_needs_a_new_answer(self):
        self.hold("Plot rainfall")
        self.work = self.work.rename(self.work.with_name("moved"))
        self.pid = self.known(self.work)
        queue.add(self.work, "Key", "Draw a key")
        self.check_rebuilt_copy()

    def test_rebuild_after_read_cannot_give_old_rows_the_new_question_id(self):
        self.hold("Plot rainfall")
        rows = queuecopy.in_project(self.work).read_bytes()
        self.rebuild(rows)
        old, = self.ask("look")["needs"]

        def replace():
            self.rebuild(rows, "again.jsonl")
            queue.update(self.work, "q1", title="Wind chart", brief="Plot wind")

        before = self.look_while_replacing(replace)
        self.assertEqual(before["needs"][0]["why"], "Chart")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["title"], "Wind chart")
        self.check_replaced(before)
        self.assertEqual(before["needs"][0]["id"], old["id"])

    def test_rebuilt_queues_with_a_reused_file_number_are_distinct(self):
        self.hold("Plot rainfall")
        rows = queuecopy.in_project(self.work).read_bytes()
        # Simulate a filesystem without birth times reusing an earlier file number.
        with mock.patch.object(queuecopy, "_file_id", return_value=[1, 2, None]) as file_id:
            self.rebuild(rows)
            before = self.ask("look")
            file_id.return_value = [1, 3, None]  # the replacement frees number 2
            self.rebuild(rows, "middle.jsonl")
            file_id.return_value = [1, 2, None]
            self.rebuild(rows, "again.jsonl")
            self.check_replaced(before)

    def test_rebuild_between_cache_check_and_open_reads_the_whole_new_queue(self):
        self.hold("Plot rainfall")
        rows = queuecopy.in_project(self.work).read_bytes()
        self.rebuild(rows)
        journal = queue.journal(self.work)

        def replace_before_open(f, *args, **kwargs):
            if f == journal:
                self.rebuild(rows, "again.jsonl")
                queue.update(self.work, "q1", title="Wind chart")
            return open(f, *args, **kwargs)

        with mock.patch("ccx.viewreader.open", replace_before_open, create=True):
            need, = self.ask("look")["needs"]
        self.assertEqual(need["why"], "Wind chart")
        self.assertEqual(self.ask("look")["needs"], [need])
        self.ask("answer", need=need["id"], option="red", request_id="new")

    def test_an_unread_replacement_keeps_the_cached_id_until_the_locked_check(self):
        self.hold("Plot rainfall")
        rows = queuecopy.in_project(self.work).read_bytes()
        self.rebuild(rows)
        before = self.ask("look")
        old, = before["needs"]
        journal = queue.journal(self.work)
        self.rebuild(rows, "again.jsonl")
        rd = self.api.free[-1].reads.rd
        read = rd.lines

        def busy(f, *args, **kwargs):
            if f == journal:
                raise PermissionError("held")
            return read(f, *args, **kwargs)

        with mock.patch.object(rd, "lines", busy):
            cached = self.ask("look")
            self.assertIn("needs", cached["unread"])
            self.assertEqual(cached["needs"], [old])
            self.no("changed", "answer", need=old["id"], option="blue", request_id="held")
        self.check_replaced(before)

    def test_rebuilding_notifies_and_refuses_an_old_answer(self):
        self.hold("Plot rainfall")
        before = self.ask("look")
        old, = before["needs"]
        self.start_over()
        self.hold("Plot wind")
        journal = queue.journal(self.work)
        untouched = journal.read_bytes()
        again = self.ask("changes", since=before["upto"])["again"]
        current, = self.ask("look")["needs"]
        self.no("changed", "answer", need=old["id"], option="blue", request_id="old")
        self.assertEqual(journal.read_bytes(), untouched)
        self.assertIn("needs", again)
        self.assertNotEqual(current["id"], old["id"])
        self.assertEqual(self.ask("look", lang="zh")["needs"][0]["id"], current["id"])
        self.ask("answer", need=current["id"], option="red", request_id="new")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_identical_queue_rebuilt_just_before_the_answer_gets_the_lock(self):
        self.hold("Plot rainfall")
        old, = self.ask("look")["needs"]
        lock = queue._lock

        def after_rebuild(root):
            # Another writer won the lock after the API found the question.
            with mock.patch.object(queue, "_lock", lock):
                self.start_over()
                self.hold("Plot rainfall")
            return lock(root)

        with mock.patch.object(queue, "_lock", after_rebuild):
            self.no("changed", "answer", need=old["id"], option="blue", request_id="late")
        current, = self.ask("look")["needs"]
        self.assertNotEqual(current["id"], old["id"])
        self.assertNotIn("answer", queue.load(self.work)["items"]["q1"]["questions"][0])

    def test_only_the_question_text_changes_before_the_answer_gets_the_lock(self):
        self.hold("Plot rainfall")
        before = self.ask("look")
        old, = before["needs"]
        lock = queue._lock

        def reword(root):
            question, = queue.load(root)["items"]["q1"]["questions"]
            with mock.patch.object(queue, "_lock", lock), mock.patch.object(time, "time", return_value=1700000000.25):
                queue.update(root, "q1", questions=[{**question, "question": "Background colour?"}])
            return lock(root)

        with mock.patch.object(queue, "_lock", reword):
            self.no("changed", "answer", need=old["id"], option="blue", request_id="late")
        self.assertNotIn("answer", queue.load(self.work)["items"]["q1"]["questions"][0])
        self.check_replaced(before)

    def replace_project_with_mirror(self):
        moved = self.work.rename(self.work.with_name("moved"))
        self.work.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        mirror = queuecopy.in_project(self.work)
        mirror.parent.mkdir(parents=True)
        mirror.write_bytes(queuecopy.in_project(moved).read_bytes())

    def test_identical_mirror_in_another_folder_at_the_preview_path(self):
        self.hold("Plot rainfall")
        before = self.ask("look")
        self.replace_project_with_mirror()
        self.check_replaced(before)

    def test_a_copy_read_before_the_project_changes_keeps_its_owner(self):
        self.hold("Plot rainfall")
        old, = self.ask("look")["needs"]

        def replace():
            self.replace_project_with_mirror()
            queue.update(self.work, "q1", title="Wind chart")

        shown = self.look_while_replacing(replace)
        self.assertEqual(shown["needs"][0]["why"], "Chart")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["title"], "Wind chart")
        self.check_replaced(shown)
        self.assertEqual(shown["needs"][0]["id"], old["id"])

    def test_another_project_moves_in_after_the_locked_question_check(self):
        self.hold("Plot rainfall")
        need, = self.ask("look")["needs"]
        other, moved = self.work.with_name("other"), self.work.with_name("moved")
        other.mkdir()
        queue.add(other, "Wind", "Plot wind")
        decisions.hold(other, "q1", "Colour?", "blue,red")
        decisions.decide(other, "q1.1", "red")
        originals = [queuecopy.in_project(r).read_bytes() for r in (self.work, other)]
        copies = {f: f.read_bytes() for f in queuecopy.folder(self.p).glob("*.jsonl")}
        append = queuecopy.append
        if os.name == "nt":
            # Windows keeps the folder of an open lock in place. Its junction can still change.
            import _winapi
            self.work.rename(moved)
            _winapi.CreateJunction(str(moved), str(self.work))

        def swap(*args, **kwargs):
            if os.name == "nt":
                self.work.rmdir()
            else:
                self.work.rename(moved)
            other.rename(self.work)
            return append(*args, **kwargs)

        with mock.patch.object(queuecopy, "append", swap):
            result = self.api.call("answer", {"need": need["id"], "option": "blue", "request_id": "late"}, ME)
        self.assertFalse(other.exists(), result)
        self.assertEqual([queuecopy.in_project(r).read_bytes() for r in (moved, self.work)], originals)
        self.assertEqual({f: f.read_bytes() for f in queuecopy.folder(self.p).glob("*.jsonl")}, copies)
        self.assertEqual(result["error"]["code"], "changed")

    def check_changed_at_open(self, change, *, moved=False):
        self.hold("Plot rainfall")
        if moved:
            self.work = self.work.rename(self.work.with_name("moved"))
            self.pid = self.known(self.work)
            queue.add(self.work, "Key", "Draw a key")  # the copy now carries the old journal's origin
        need, = self.ask("look", project=self.pid)["needs"]
        journal, mirror = queue.journal(self.work), queuecopy.in_project(self.work)
        before = []

        def on_open(f, mode, *args, **kwargs):
            if mode == "r+b" and Path(f).resolve() == journal.resolve():
                change(journal, mirror)
                before.append((journal.read_bytes(), mirror.read_bytes()))
            return open(f, mode, *args, **kwargs)

        with mock.patch.object(queuecopy, "open", on_open, create=True):
            self.no("changed", "answer", need=need["id"], option="blue", request_id="late")
        self.assertEqual([(journal.read_bytes(), mirror.read_bytes())], before)

    def test_answer_rechecks_the_lock_when_the_copy_opens(self):
        def taken(journal, mirror):
            (mirror.parent / "queue.lock").write_bytes(b"another writer")
        self.check_changed_at_open(taken)

    def test_answer_rechecks_the_open_copy_before_appending(self):
        def replaced(journal, mirror):
            saved = journal.rename(journal.with_suffix(".old"))
            journal.write_bytes(saved.read_bytes())
        self.check_changed_at_open(replaced)

    def test_answer_does_not_follow_an_open_handle_to_a_displaced_copy(self):
        self.hold("Plot rainfall")
        need, = self.ask("look")["needs"]
        journal, mirror = queue.journal(self.work), queuecopy.in_project(self.work)
        rows, shadow = journal.read_bytes(), mirror.read_bytes()
        saved = journal.with_suffix(".old")

        def swap(f, mode, *args, **kwargs):
            if mode != "r+b" or Path(f).resolve() != journal.resolve():
                return open(f, mode, *args, **kwargs)
            if os.name == "nt":
                # Windows prevents renaming an open file. Return the same displaced handle as on POSIX.
                journal.rename(saved)
                fh = open(saved, mode, *args, **kwargs)
            else:
                fh = open(f, mode, *args, **kwargs)
                journal.rename(saved)
            journal.write_bytes(rows)
            return fh

        with mock.patch.object(queuecopy, "open", swap, create=True):
            self.no("changed", "answer", need=need["id"], option="blue", request_id="late")
        self.assertFalse(journal.samefile(saved))
        self.no("changed", "answer", need=need["id"], option="blue", request_id="late")
        self.assertEqual((journal.read_bytes(), saved.read_bytes(), mirror.read_bytes()), (rows, rows, shadow))

    def test_question_reworded_in_place_before_the_copy_opens(self):
        def reword(journal, mirror):
            journal.write_bytes(journal.read_bytes().replace(b"Colour?", b"Background colour?"))
        self.check_changed_at_open(reword)

    def sync_edit(self, path, old, new):
        # A local sync can preserve both the file and the source's modification time.
        before = path.stat()
        data = path.read_bytes()
        self.assertIn(old, data)
        path.write_bytes(data.replace(old, new))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = path.stat()
        self.assertEqual((after.st_ino, after.st_size, after.st_mtime_ns),
                         (before.st_ino, before.st_size, before.st_mtime_ns))

    def test_same_question_from_a_new_hold_synced_just_before_append(self):
        def sync(journal, mirror):
            hold = queue.load(self.work)["items"]["q1"]["hold_id"].encode()
            self.sync_edit(journal, hold, b"0" * len(hold))
        self.check_changed_at_open(sync, moved=True)

    def test_an_old_reader_can_answer_the_new_question_shown_by_another(self):
        self.hold("rain " * 1000)
        queue.add(self.work, "Key", "wind " * 1000)
        old, = self.ask("look")["needs"]
        hold = queue.load(self.work)["items"]["q1"]["hold_id"].encode()
        paths = queue.journal(self.work), queuecopy.in_project(self.work)
        for path in paths:
            self.assertIn(hold, path.read_bytes()[4096:-4096])
            self.sync_edit(path, hold, b"0" * len(hold))
        queue.update(self.work, "q2", title="Legend")
        with self.api._desk() as first:
            current, = self.ask("look")["needs"]
        self.assertNotEqual(current["id"], old["id"])
        self.assertIs(self.api.free[-1], first)
        for _ in range(2):
            self.ask("answer", need=current["id"], option="blue", request_id="new")
        for path in paths:
            self.assertEqual(path.read_bytes().count(b'"answer": "blue"'), 1)
        self.assertEqual(queue.load(self.work)["items"]["q2"]["title"], "Legend")

    def test_refresh_after_conflict_reads_a_synced_hold_in_the_middle(self):
        self.hold("rain " * 1000)
        queue.add(self.work, "Key", "wind " * 1000)
        before = self.ask("look")
        old, = before["needs"]
        with self.api._desk():  # a second reader on this same connection also saw the old question
            self.assertEqual(self.ask("look")["needs"], [old])
        hold = queue.load(self.work)["items"]["q1"]["hold_id"].encode()
        paths = queue.journal(self.work), queuecopy.in_project(self.work)
        for path in paths:
            self.sync_edit(path, hold, b"0" * len(hold))
        queue.update(self.work, "q2", title="Legend")  # looks like an append at both ends of the old read
        untouched = [p.read_bytes() for p in paths]
        self.no("changed", "answer", need=old["id"], option="blue", request_id="late")
        self.assertEqual([p.read_bytes() for p in paths], untouched)
        self.assertIn("needs", self.ask("changes", since=before["upto"])["again"])
        current, = self.ask("look")["needs"]
        self.assertNotEqual(current["id"], old["id"])
        with self.api._desk():
            self.assertEqual(self.ask("look")["needs"], [current])
        self.ask("answer", need=current["id"], option="red", request_id="new")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_normal_refresh_only_parses_the_new_queue_rows(self):
        self.hold("Plot rainfall")
        with mock.patch.object(queue, "read_event", wraps=queue.read_event) as read:
            need, = self.ask("look")["needs"]
            self.assertGreater(read.call_count, 1)
            read.reset_mock()
            self.assertEqual(self.ask("look")["needs"], [need])
            self.assertEqual(read.call_count, 0)
            queue.add(self.work, "Key", "Draw a key")
            self.assertEqual(self.ask("look")["needs"], [need])
            self.assertEqual(read.call_count, 1)

    def test_changed_legacy_question_stops_the_answer_before_migration(self):
        self.older_question()
        queuecopy.begin(self.p, self.work)
        journal = queue.journal(self.work)
        moved = self.work.rename(self.work.with_name("moved"))
        need, = self.ask("look", project=self.known(moved))["needs"]
        mirror = queuecopy.in_project(moved)
        append = queuecopy.append

        def sync(*args, **kwargs):
            for path in (journal, mirror):
                self.sync_edit(path, b"Colour?", b"Format?")
            return append(*args, **kwargs)

        with mock.patch.object(queuecopy, "append", sync):
            self.no("changed", "answer", need=need["id"], say="blue", request_id="late")
        self.assertFalse(queuecopy.file_for(self.p, moved).exists())
        for path in (journal, mirror):
            self.assertIn(b"Format?", path.read_bytes())
            self.assertNotIn(b'"answer"', path.read_bytes())

    def test_inherited_origin_does_not_authorize_a_late_replacement(self):
        def replace(journal, mirror):
            saved = journal.rename(journal.with_suffix(".old"))
            journal.write_bytes(saved.read_bytes().replace(b"Colour?", b"Background colour?"))
        self.check_changed_at_open(replace, moved=True)

    def test_an_answer_synced_during_migration_survives_the_header_rewrite(self):
        self.check_migration_sync(after_read=False)

    def test_an_answer_synced_after_reading_the_moved_copy_survives(self):
        self.check_migration_sync(after_read=True)

    def check_migration_sync(self, *, after_read):
        self.hold("Plot rainfall")
        question, = queue.load(self.work)["items"]["q1"]["questions"]
        update = {"ev": "update", "ts": 2, "id": "q1", "questions": [{**question, "answer": "red"}]}
        original = queue.journal(self.work)
        synced = []
        moved = self.work.rename(self.work.with_name("moved"))
        need, = self.ask("look", project=self.known(moved))["needs"]
        journal, replace = queuecopy.file_for(self.p, moved), queuecopy.replace
        mirror = queuecopy.in_project(moved)
        before = mirror.read_bytes()

        def sync():
            with journal.open("ab") as f:
                f.write(json.dumps(update).encode() + b"\n")
            synced.append(journal.read_bytes())

        def after_move(src, dst, **kwargs):
            replace(src, dst, **kwargs)
            if src.name == original.name and dst.resolve() == journal.resolve():
                sync()

        read = queuecopy._read

        def after_snapshot(f, *args, **kwargs):
            data = read(f, *args, **kwargs)
            if data and f.resolve() == journal.resolve() and not synced:
                sync()
            return data

        hook = ("_read", after_snapshot) if after_read else ("replace", after_move)
        with mock.patch.object(queuecopy, *hook):
            result = self.api.call("answer", {"need": need["id"], "option": "blue", "request_id": "late"}, ME)
        self.assertEqual(queue.load(moved)["items"]["q1"]["questions"][0]["answer"], "red")
        self.assertEqual(synced, [journal.read_bytes()])
        self.assertEqual(mirror.read_bytes(), before)
        self.assertEqual(result["error"]["code"], "changed")

    def test_a_sync_preserving_size_and_time_stops_a_header_repair(self):
        with mock.patch.object(queuecopy, "_node", return_value=0):
            self.hold("Plot rainfall")  # a copy begun when folders had no number
        need, = self.ask("look")["needs"]
        journal, mirror = queue.journal(self.work), queuecopy.in_project(self.work)
        put, before = queuecopy._put, mirror.read_bytes()
        synced = []

        def sync(out, data):
            put(out, data)
            header, _, body = data.partition(b"\n")
            if body == before and json.loads(header).get("ev") == "queue":
                self.sync_edit(journal, b"Colour?", b"Format?")
                synced.append(journal.read_bytes())

        with mock.patch.object(queuecopy, "_put", sync):
            self.no("changed", "answer", need=need["id"], option="blue", request_id="late")
        self.assertEqual(synced, [journal.read_bytes()])
        self.assertIn(b"Format?", journal.read_bytes())
        self.assertNotIn(b'"answer"', journal.read_bytes())
        self.assertEqual(mirror.read_bytes(), before)

    def check_busy_migration(self, sync):
        self.hold("Plot rainfall")
        question, = queue.load(self.work)["items"]["q1"]["questions"]
        original = queue.journal(self.work)
        moved = self.work.rename(self.work.with_name("moved"))
        need, = self.ask("look", project=self.known(moved))["needs"]
        journal, mirror = queuecopy.file_for(self.p, moved), queuecopy.in_project(moved)
        before, attempts, synced = mirror.read_bytes(), [], []

        def busy_once(src, dst):
            if dst.resolve() == journal.resolve() and src.name != original.name:
                attempts.append(src)
                if len(attempts) == 1:
                    if os.name == "nt":
                        with journal.open("rb"):
                            return os.replace(src, dst)  # real sharing violation
                    raise PermissionError("busy")
            return os.replace(src, dst)

        def during_wait(delay):
            if sync:
                update = {"ev": "update", "ts": 2, "id": "q1", "questions": [{**question, "answer": "red"}]}
                with journal.open("ab", buffering=0) as f:
                    f.write(json.dumps(update).encode() + b"\n")
                    os.fsync(f.fileno())
                synced.append(journal.read_bytes())

        with mock.patch("ccx.logfile.os", wraps=os) as system, mock.patch("ccx.logfile.time") as clock:
            system.replace.side_effect = busy_once
            clock.sleep.side_effect = during_wait
            result = self.api.call("answer", {"need": need["id"], "option": "blue", "request_id": "same"}, ME)
        clock.sleep.assert_called_once()
        self.assertEqual(len(attempts), 1 if sync else 2)
        if sync:
            self.assertEqual(synced, [journal.read_bytes()])
            self.assertEqual(mirror.read_bytes(), before)
            self.assertEqual(result["error"]["code"], "changed")
            self.no("changed", "answer", need=need["id"], option="blue", request_id="same")
            self.assertEqual((journal.read_bytes(), mirror.read_bytes()), (synced[0], before))
            self.assertEqual(queue.load(moved)["items"]["q1"]["questions"][0]["answer"], "red")
        else:
            self.assertTrue(result["ok"], result)
            self.ask("answer", need=need["id"], option="blue", request_id="same")
            for path in (journal, mirror):
                self.assertEqual(path.read_bytes().count(b'"answer": "blue"'), 1)

    def test_an_answer_synced_while_retrying_a_header_rewrite_survives(self):
        self.check_busy_migration(sync=True)

    def test_retrying_a_busy_header_without_a_sync_saves_once(self):
        self.check_busy_migration(sync=False)

    def test_replacement_immediately_after_the_answer_moves_the_copy(self):
        self.hold("Plot rainfall")
        moved = self.work.rename(self.work.with_name("moved"))
        need, = self.ask("look", project=self.known(moved))["needs"]
        journal, replace = queuecopy.file_for(self.p, moved), queuecopy.replace
        before = queuecopy.in_project(moved).read_bytes()

        def replaced(src, dst, **kwargs):
            replace(src, dst, **kwargs)
            if src.suffix == ".tmp" and dst.resolve() == journal.resolve():
                saved = journal.rename(journal.with_suffix(".old"))
                journal.write_bytes(saved.read_bytes().replace(b"Colour?", b"Background colour?"))

        with mock.patch.object(queuecopy, "replace", replaced):
            self.no("changed", "answer", need=need["id"], option="blue", request_id="late")
        self.assertIn(b"Background colour?", journal.read_bytes())
        self.assertNotIn(b'"answer"', journal.read_bytes())
        self.assertEqual(queuecopy.in_project(moved).read_bytes(), before)

    def test_repeated_hold_on_the_same_piece_is_a_different_question(self):
        self.hold("Plot rainfall")
        old, = self.ask("look")["needs"]
        queue.update(self.work, "q1", questions=[])
        with mock.patch.object(time, "time", return_value=1700000000.25):
            decisions.hold(self.work, "q1", "Colour?", "blue,red")
        self.no("changed", "answer", need=old["id"], option="blue", request_id="old")

    def test_confirming_the_same_legacy_question_again_needs_a_new_answer(self):
        queue.add(self.work, "Chart", "Plot rainfall")
        update = {"ev": "update", "id": "q1", "ts": 1}
        asked = {"id": "q1.1", "question": "Colour?", "options": ["blue", "red"]}
        ask = json.dumps({**update, "questions": [asked]}).encode() + b"\n"
        clear = json.dumps({**update, "questions": []}).encode() + b"\n"
        self.import_question(ask)
        old, = self.ask("look")["needs"]
        queue.update(self.work, "q1", title="Chart with key", questions=[asked])
        before = self.ask("look")
        self.assertEqual(before["needs"][0]["id"], old["id"])
        self.import_question(clear + ask)  # even the timestamp and the bytes of the two asks match
        self.check_replaced(before)

    def test_a_legacy_reask_does_not_inherit_a_prior_manual_hold(self):
        self.hold("Plot rainfall")
        before = self.ask("look")
        asked = queue.load(self.work)["items"]["q1"]["questions"]
        queue.update(self.work, "q1", questions=[])
        queue.update(self.work, "q1", questions=asked)
        self.check_replaced(before)

    def older_question(self):
        # Before ccx kept its own copy. The first write takes over this journal.
        mirror = queuecopy.in_project(self.work)
        mirror.parent.mkdir(parents=True, exist_ok=True)
        old = {"ev": "add", "id": "q1", "ts": 1, "title": "Chart", "brief": "Plot rainfall", "deps": [], "depth": 0,
               "questions": [{"id": "q1.1", "question": "Colour?", "options": []}]}
        mirror.write_text(json.dumps(old) + "\n", encoding="utf-8", newline="")

    def test_first_copy_preserves_an_answer_synced_after_the_legacy_read(self):
        self.older_question()
        need, = self.ask("look")["needs"]
        mirror = queuecopy.in_project(self.work)
        read = queuecopy._read
        synced = []

        def after_read(file, wait=3.0, sources=None):
            data = read(file, wait, sources)
            if sources is not None and file.resolve() == mirror.resolve() and not synced:
                item = json.loads(data)
                item["questions"][0]["answer"] = "red"
                mirror.write_bytes(json.dumps(item).encode() + b"\n")
                synced.append(mirror.read_bytes())
            return data

        with mock.patch.object(queuecopy, "_read", after_read):
            self.no("changed", "answer", need=need["id"], say="blue", request_id="late")
        self.assertEqual(synced, [mirror.read_bytes()])
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_equal_size_sync_after_read_stops_a_header_repair(self):
        with mock.patch.object(queuecopy, "_node", return_value=0):
            self.hold("Plot rainfall")
        need, = self.ask("look")["needs"]
        journal, mirror = queue.journal(self.work), queuecopy.in_project(self.work)
        before, read = mirror.read_bytes(), queuecopy._read
        synced = []

        def after_read(file, wait=3.0, sources=None):
            data = read(file, wait, sources)
            if file == journal and sources is not None and wait == 0 and not synced:
                self.sync_edit(journal, b"Colour?", b"Format?")
                synced.append(journal.read_bytes())
            return data

        with mock.patch.object(queuecopy, "_read", after_read):
            self.no("changed", "answer", need=need["id"], option="blue", request_id="late")
        self.assertEqual(synced, [journal.read_bytes()])
        self.assertIn(b"Format?", journal.read_bytes())
        self.assertNotIn(b'"answer"', journal.read_bytes())
        self.assertEqual(mirror.read_bytes(), before)

    def test_same_folder_number_on_another_device_needs_a_new_answer(self):
        self.hold("Plot rainfall")
        need, = self.ask("look")["needs"]
        journal = queue.journal(self.work)
        before, stat = journal.read_bytes(), Path.stat
        names = self.work, self.work.resolve()  # a short Windows temp path can name the same folder

        def switched(folder, *args, **kwargs):
            result = stat(folder, *args, **kwargs)
            if folder in names:
                fields = list(result)
                fields[2] = result.st_dev + 1
                return os.stat_result(fields)
            return result

        with mock.patch.object(Path, "stat", switched):
            self.no("changed", "answer", need=need["id"], option="blue", request_id="old")
            fresh, = self.ask("look")["needs"]
            self.assertNotEqual(fresh["id"], need["id"])
        self.assertEqual(journal.read_bytes(), before)

    def test_older_question_survives_refresh_and_unrelated_work(self):
        self.older_question()
        need, = self.ask("look")["needs"]
        queue.add(self.work, "Key", "Draw a key")
        self.assertEqual(self.ask("look")["needs"][0]["id"], need["id"])
        self.ask("answer", need=need["id"], say="red", request_id="old-format")
        self.assertEqual(queue.load(self.work)["items"]["q1"]["questions"][0]["answer"], "red")

    def test_same_old_question_in_a_replacement_file_before_takeover(self):
        self.older_question()
        old, = self.ask("look")["needs"]
        mirror = queuecopy.in_project(self.work)
        rows = mirror.read_bytes()
        lock = queue._lock

        def replace_before_takeover(root):
            mirror.rename(self.work / "old.jsonl")
            mirror.write_bytes(rows)
            return lock(root)

        with mock.patch.object(queue, "_lock", replace_before_takeover):
            self.no("changed", "answer", need=old["id"], say="blue", request_id="late")
        self.assertEqual(mirror.read_bytes(), rows)
        self.assertNotIn("answer", queue.load(self.work)["items"]["q1"]["questions"][0])
        current, = self.ask("look")["needs"]
        self.assertNotEqual(current["id"], old["id"])
        self.ask("answer", need=current["id"], say="red", request_id="current")

    def test_after_takeover_replacing_only_the_mirror_keeps_the_question(self):
        self.older_question()
        need, = self.ask("look")["needs"]
        mirror = queuecopy.in_project(self.work)
        rows = mirror.read_bytes()
        queuecopy.begin(self.p, self.work)
        self.assertEqual(mirror.read_bytes(), rows)
        mirror.rename(self.work / "old.jsonl")
        mirror.write_bytes(rows)
        with mock.patch.object(self, "api", type(self.api)(self.p)):
            self.assertEqual(self.ask("look")["needs"][0]["id"], need["id"])
        for name in ("moved", "again"):
            self.work = self.work.rename(self.work.with_name(name))
            need, = self.ask("look", project=self.known(self.work))["needs"]
            queue.add(self.work, "Key", "Draw a key")
            self.assertEqual(self.ask("look")["needs"][0]["id"], need["id"])
        self.ask("answer", need=need["id"], say="red", request_id="current")

    def test_a_pre_copy_question_belongs_to_the_folder_that_was_read(self):
        self.older_question()
        old, = self.ask("look")["needs"]

        def replace():
            self.work.rename(self.work.with_name("moved"))
            self.work.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
            self.older_question()

        shown, = self.look_while_replacing(replace)["needs"]
        self.no("changed", "answer", need=shown["id"], say="blue", request_id="old")
        self.assertEqual(shown["id"], old["id"])
        current, = self.ask("look")["needs"]
        self.ask("answer", need=current["id"], say="red", request_id="current")

    def test_same_old_records_accepted_into_a_new_queue_need_a_new_answer(self):
        queue.add(self.work, "Chart", "Plot rainfall")
        queue.update(self.work, "q1", questions=[{"id": "q1.1", "question": "Colour?", "options": []}])
        old, = self.ask("look")["needs"]
        self.start_over()
        self.import_question((self.work / "old.jsonl").read_bytes())
        self.no("changed", "answer", need=old["id"], say="red", request_id="late")
        current, = self.ask("look")["needs"]
        self.assertNotEqual(current["id"], old["id"])


class TestAnswer(Writes):
    def test_a_job_that_asks(self):
        rid = self.made()["id"]
        rec = ledger.load_run(self.p, rid)
        ledger.write_record(self.p.runs / rid, {**rec, "result": {"status": "blocked", "summary": "", "open_questions": ["Which zone?"]}, "ok": False})
        need, = self.ask("look")["needs"]
        self.assertEqual((need["kind"], need["ask"], need["job"], need["in_words"]), ("question", "Which zone?", rid, True))
        self.assertIn("answer", self.ask("job", id=rid)["job"]["can"])
        self.no("bad_request", "answer", need=need["id"], request_id="0")
        self.no("bad_request", "answer", need=need["id"], option="x", request_id="1")
        with writes("a.py=x = 9"):
            for _ in range(2):
                got = self.ask("answer", need=need["id"], say="the shop's", request_id="2")["done"]
                self.assertEqual((got["did"], got["job"]["id"]), (True, rid))
        self.ended(rid)
        self.assertEqual((len(self.rounds()), (self.work / "a.py").read_text()), (2, "x = 9"))
        self.no("changed", "answer", need=need["id"], say="again", request_id="3")

    def test_an_old_answer_does_not_start_what_a_newer_one_ended(self):
        rid = self.made()["id"]
        ledger.write_record(self.p.runs / rid, {**ledger.load_run(self.p, rid), "ok": False,
                                                "result": {"status": "blocked", "summary": "", "open_questions": ["Which zone?"]}})
        need, = self.ask("look")["needs"]
        with mock.patch("ccx.apistart.Starts.run", side_effect=handoff_store.Rejected("not now")):
            self.no("cannot", "answer", need=need["id"], say="A", request_id="1")
        with writes("a.py=x = 9"):
            self.ask("answer", need=need["id"], say="B", request_id="2")
            self.ended(rid)
            self.no("changed", "answer", need=need["id"], say="A", request_id="1")
        self.assertEqual(len(self.rounds()), 2)
        self.no("not_found", "answer", need="nothing", say="again", request_id="4")

    def test_a_question_of_the_queue(self):
        self.ccx("q", "add", "pager", "--brief", "fix the pager")
        r = self.ccx("q", "hold", "q1", "--question", "Which one?", "--options", "old,new,the conflict")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        need, = self.ask("look")["needs"]
        self.assertEqual(([o["key"] for o in need["options"]], need.get("in_words")), (["old", "new", "the conflict"], None))
        self.no("cannot", "answer", need=need["id"], say="neither", request_id="0")
        got = self.api.call("answer", {"need": need["id"], "say": "neither", "request_id": "0b"}, ME)
        self.assertEqual(got["error"]["next"], need["yourself"])
        with mock.patch("ccx.decisions.decide", side_effect=ValueError("answer_conflict")):          # another answer came first
            got = self.api.call("answer", {"need": need["id"], "option": "new", "request_id": "0c"}, ME)
        self.assertEqual(got["error"]["code"], "changed")
        self.assertNotIn("decide", got["error"]["next"])
        self.no("bad_request", "answer", need=need["id"], option="none", request_id="1")
        for _ in range(2):
            self.assertTrue(self.ask("answer", need=need["id"], option="new", request_id="2")["done"]["did"])
        self.assertEqual(self.ask("look")["needs"], [])
        self.ccx("q", "add", "bell", "--brief", "fix the bell")
        self.ccx("q", "hold", "q2", "--question", "How loud?")
        need, = self.ask("look")["needs"]
        self.assertEqual((need["options"], need["in_words"]), ([], True))
        self.assertTrue(self.ask("answer", need=need["id"], say="not at all", request_id="3")["done"]["did"])

    def test_the_folder_of_the_last_round_is_gone(self):
        rid = self.made()["id"]
        rec = ledger.load_run(self.p, rid)
        ledger.write_record(self.p.runs / rid, {**rec, "result": {"status": "blocked", "summary": "", "open_questions": ["Which zone?"]}, "ok": False,
                                                "cwd": str(self.work / "gone")})
        look = self.ask("look")
        need, = look["needs"]
        self.assertEqual((need.get("in_words"), "answer" in look["jobs"][0]["can"]), (None, False))
        for name, more in (("answer", {"need": need["id"]}), ("go_on", {"job": rid, "seen": look["jobs"][0]["rev"]})):
            self.assertIn("folder it worked in is gone", self.no("cannot", name, say="the shop's", request_id=name, **more))

    def test_what_only_the_person_can_do(self):
        rid = self.made()["id"]
        rec = ledger.load_run(self.p, rid)
        ledger.write_record(self.p.runs / rid, {**rec, "kind": "quota", "ok": False})
        need, = self.ask("look")["needs"]
        got = self.api.call("answer", {"need": need["id"], "say": "ok", "request_id": "1"}, ME)
        self.assertEqual((got["error"]["code"], got["error"]["next"]), ("cannot", need["yourself"]))


class TestAllow(Writes):
    """#2336: a round that only read stopped because files have to change. The person lets it, or says that it is not needed."""

    def asked(self, wrote_before, **more):
        """Such a job, and what waits for the person."""
        told = {"FAKE_STATUS": "blocked", "FAKE_SUMMARY": "NEEDS_WRITE: edit b.py", "FAKE_QUESTION": "May I edit b.py?"}
        if wrote_before:
            row = self.made()
            with mock.patch.dict(os.environ, told):
                self.ask("go_on", job=row["id"], seen=row["rev"], say="what about b.py", mode="read", request_id=f"look {self._testMethodName}")
        else:
            with mock.patch.dict(os.environ, told):
                plan = self.ask("plan", wish={"task": "what about b.py", "mode": "read", "to": {"agent": "codex"}})["plan"]
                row = self.ask("start", plan=plan["id"], request_id="look")["done"]["job"]
        row = self.ended(row["id"])
        self.assertEqual(ledger.load_run(self.p, self.rounds()[-1])["kind"], "needs_write")
        need, = self.ask("look", **more)["needs"]
        self.assertEqual((need["job"], need["kind"], row["need"]), (row["id"], "only_you", need["id"]))
        return row, need

    def test_the_person_lets_it_change_files(self):
        for before in (False, True):
            with self.subTest(wrote_before=before):
                row, need = self.asked(before)
                self.assertEqual(([o["key"] for o in need["options"]], need.get("in_words"), "answer" in row["can"]), (["write", "no"], None, True))
                n = len(self.runs())
                self.no("cannot", "answer", need=need["id"], say="yes, go ahead", request_id=f"words {before}")
                self.assertEqual(len(self.runs()), n)                        # words alone start nothing
                with writes("b.py=y = 2"):
                    for _ in range(2):
                        got = self.ask("answer", need=need["id"], option="write", say="only that file", request_id=f"yes {before}")["done"]
                        self.assertEqual((got["did"], got["job"]["id"]), (True, row["id"]))
                    after = self.ended(row["id"])
                rec = ledger.load_run(self.p, self.rounds()[-1])
                self.assertEqual((rec["mode"], (self.work / "b.py").read_text(), after["mode"], after.get("need")), ("write", "y = 2", "write", None))
                sent = (self.p.runs / rec["run_id"] / "prompt.md").read_text(encoding="utf-8")
                for told in ("only that file", "allows the changes", "NEEDS_WRITE: edit b.py"):
                    self.assertIn(told, sent)
                self.assertEqual(self.ask("look")["needs"], [])
                self.no("changed", "answer", need=need["id"], option="write", request_id=f"again {before}")
                (self.work / "b.py").unlink()

    def test_the_person_says_that_it_is_not_needed(self):
        for before in (False, True):
            with self.subTest(wrote_before=before):
                row, need = self.asked(before)
                n = len(self.runs())
                for _ in range(2):
                    got = self.ask("answer", need=need["id"], option="no", request_id=f"no {before}")["done"]
                    self.assertEqual((got["did"], got["job"]["id"]), (True, row["id"]))
                after = self.row_of(row["id"])
                self.assertEqual((len(self.runs()), self.ask("look")["needs"], after.get("need"), after["lane"]), (n, [], None, "ended"))
                self.assertEqual("accept" in after["can"], before)           # nothing was said of the work before it
                self.assertNotIn("taken", after if before else {})
                self.assertFalse((self.work / "b.py").exists())
                self.no("changed", "answer", need=need["id"], option="no", request_id=f"again {before}")

    def row_of(self, jid):
        return self.ask("job", id=jid)["job"]

    def test_after_a_round_that_never_began_it_still_only_reads(self):
        """#2334, with rounds that really run: words, then the person's choice."""
        row, _ = self.asked(True)
        asked = ledger.load_run(self.p, self.rounds()[-1])
        rid = ledger.new_run_id(self.p)
        ledger.write_record(self.p.runs / rid, {**{k: asked[k] for k in ("cwd", "agent", "to", "tier", "label", "caller")}, "run_id": rid, "mode": "read", "kind": "refused",
                                                "state": "finished", "ok": False, "error": "not now", "attempts": [], "resumed_from": asked["run_id"], "resume_chain": 9, "ts": time.time()})
        for n, (mode, there) in enumerate((("read", False), ("write", True))):
            row = self.row_of(row["id"])
            with writes("b.py=y = 2") if mode == "write" else contextlib.nullcontext():
                self.ask("go_on", job=row["id"], seen=row["rev"], say="and b.py?", request_id=f"g{n}", **({"mode": mode} if mode == "write" else {}))
                self.ended(row["id"])
            rec = ledger.load_run(self.p, self.rounds()[-1])
            self.assertEqual((rec["mode"], (self.work / "b.py").exists()), (mode, there))

    def allowed_but_refused(self, option, look_first):
        row, need = self.asked(False)
        asked = ledger.load_run(self.p, self.rounds()[-1])
        rid = ledger.new_run_id(self.p)
        ledger.write_record(self.p.runs / rid, {**{k: asked[k] for k in ("cwd", "agent", "to", "tier", "label", "caller")}, "run_id": rid, "mode": "write",
                                                "kind": "refused", "state": "finished", "ok": False, "error": "held: look at .mcp.json" if look_first else "not now",
                                                "attempts": [], "resumed_from": asked["run_id"], "resume_chain": 1, "ts": time.time()})
        again, = [n for n in self.ask("look", lang="en")["needs"] if n.get("job") == row["id"]]
        self.assertEqual((again["kind"], [o["key"] for o in again["options"]]), ("only_you", ["write", "no"]))
        self.assertIn("did not start", again["why"])
        n = f"{option} {look_first}"
        with writes("b.py=y = 2"):
            self.assertTrue(self.ask("answer", need=again["id"], option=option, request_id=n)["done"]["did"])
            self.ended(row["id"])
        self.assertEqual([n for n in self.ask("look")["needs"] if n.get("job") == row["id"]], [])
        if option == "no":
            self.assertIs(ledger.load_run(self.p, asked["run_id"])["verdict"]["ok"], False)
        else:
            self.assertEqual(ledger.load_run(self.p, self.rounds()[-1])["mode"], "write")

    def test_the_request_is_there_again_when_what_was_allowed_did_not_start(self):
        self.allowed_but_refused("write", False)

    def test_it_can_be_turned_down_then(self):
        self.allowed_but_refused("no", False)

    def test_it_is_there_again_when_the_person_had_to_look_first(self):
        self.allowed_but_refused("write", True)

    def test_and_can_be_turned_down_then_too(self):
        self.allowed_but_refused("no", True)

    def test_an_ai_is_not_offered_it(self):
        row, need = self.asked(True)
        ai = Caller("ai", "claude", self.work)
        seen, = self.ask("look", ai)["needs"]
        self.assertEqual((seen["id"], seen["options"], seen.get("in_words")), (need["id"], [], None))
        self.assertNotIn("answer", self.ask("job", ai, id=row["id"])["job"]["can"])
        n = len(self.runs())
        for option in ("write", "no"):
            self.no("not_allowed", "answer", ai, need=need["id"], option=option, request_id=option)
        self.assertEqual((len(self.runs()), len(self.ask("look")["needs"])), (n, 1))

    def test_what_has_to_be_typed_is_not_a_button(self):
        """A higher cap is the person's to type, and nothing can go on in a folder that is gone. It can be turned down all the same."""
        row, _ = self.asked(False)
        rid = self.rounds()[-1]
        rec = ledger.load_run(self.p, rid)
        for more, words in (({"max_usd_cap": 1.0, "cap_chain": {"usd": 1.0}}, "--max-usd"), ({"cwd": str(self.work / "gone")}, "gone")):
            with self.subTest(words):
                ledger.write_record(self.p.runs / rid, {**rec, **more})
                need, = self.ask("look", lang="en")["needs"]
                self.assertEqual([o["key"] for o in need["options"]], ["no"])
                self.assertIn(words, need["yourself"])
                self.no("bad_request", "answer", need=need["id"], option="write", request_id=words)
        self.assertTrue(self.ask("answer", need=need["id"], option="no", request_id="no")["done"]["did"])
        self.assertEqual(self.ask("look")["needs"], [])


def test_every_call_is_answered(tmp_path):
    from ccx.config import Paths
    api = Api(Paths(tmp_path))
    assert set(api.free[0].calls) == set(api.spec["calls"])
