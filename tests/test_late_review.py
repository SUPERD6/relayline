"""[review] late: work nobody from another company can review now is "not reviewed yet", and reviewed later (ccx/owed.py,
ccx/latereview.py). Fake CLIs only."""
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from ccx import queue as wq
from ccx import (agents, archive, assessment, automerge, closing, delegate, guardrails, jobcost, lanes, latereview, ledger, nested, nod, owed, paidreview, piececost,
                 queuecopy, quota, review, runners, stop, ui, verdicts, workbench)
from ccx.commands import workqueue
from ccx.config import Paths, load_config
from ccx.mcp_jobs import Jobs
from ccx.needsyou import _act
from ccx.receipt import _spent, compact
from ccx.request import Request
from ccx.viewreader import Reader
from ccx.writers import Writer
from test_adapters import AdapterEnv
from test_ccx import FAKES
from test_third_vendor import _path_with_only_python_and_git

ONE = "def one():\n    return 1\n"
TWO = "def two():\n    return 2\n"
IN_DOUBT = "pass" + assessment.NOT_CERTAIN


class Late(AdapterEnv):
    installed = ("codex", "claude")

    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        self.plan = Path(self.tmp.name) / "plan"
        self.plan.mkdir()
        self.env[latereview.OFF] = "1"                       # no background process unless a test wants it
        self.env.pop("CCX_GEMINI_BIN")
        for agent in self.installed:
            self.there(agent)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        (self.repo / "old.py").write_text("old = 1\n", encoding="utf-8")
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["add", "old.py"], ["commit", "-q", "-m", "start"],
                     ["checkout", "-q", "-b", "work"]):              # `ccx q accept` leaves the main branch to the person
            self.git(*args)
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[review]\nlate = true\n", encoding="utf-8")

    def there(self, agent):
        run = self.plan / f"run_{agent}.py"
        run.write_text(f"import runpy, sys\nsys.argv = ['x', {agent!r}, {str(self.plan)!r}, "
                       f"{str(FAKES / f'fake_{agent}.py')!r}, *sys.argv[1:]]\n"
                       f"runpy.run_path({str(FAKES / 'fake_shift.py')!r}, run_name='__main__')\n", encoding="utf-8")
        self.env[f"CCX_{agent.upper()}_BIN"] = str(run)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def steps(self, agent, *steps):
        for n, step in enumerate(steps):
            (self.plan / f"{agent}.{n}.taken").unlink(missing_ok=True)       # of an earlier one in the same test
            (self.plan / f"{agent}.{n}.json").write_text(json.dumps(step), encoding="utf-8")

    def says(self, agent, *words):
        (self.plan / f"{agent}.says").write_text("\n".join(words), encoding="utf-8")

    def reviews(self):
        f = self.plan / "reviews.jsonl"
        got = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
        return [{**x, "prompt": x["prompt"].replace(os.linesep, "\n")} for x in got]          # as ccx had it before runners sent it

    def quota(self, agent, used, paid=False):
        """What is on record here about its quota from now on. `paid`: it goes on for money once its plan is used up."""
        time.sleep(0.02)                                     # two in one tick of Windows's clock: neither is the later one
        now = time.time()
        if agent == "codex":
            f = self.home_codex / "sessions" / time.strftime("%Y/%m/%d") / f"rollout-{now}.jsonl"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "type": "event_msg", "payload": {
                "type": "token_count", "rate_limits": {"primary": {
                    "used_percent": used * 100, "window_minutes": 300, "resets_at": int(now + 7200)},
                    "credits": {"has_credits": paid}}}}) + "\n",
                encoding="utf-8")
            return
        self.p.state.mkdir(parents=True, exist_ok=True)
        if agent == "gemini":                                # it tells no quota: only a refusal is on record
            with open(quota._stops_file(self.p), "w", encoding="utf-8") as f:
                f.write(json.dumps({"ts": now - 60, "agent": agent, "retry_after": now + 7200 if used >= 1 else now - 1}) + "\n")
            return
        with open(self.p.state / "quota.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now, "agent": agent, "window": "five_hour", "used": used, "resets_at": now + 7200,
                                "window_minutes": 300, "paid": paid}) + "\n")

    def write(self, *args, to="codex", code=0):
        r = self.ccx("run", "--from", "user", "--to", to, "--tier", "T2", "--mode", "write", "--review", "on",
                     "--cwd", str(self.repo), *args, "write one.py and two.py")
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        return out, self.rec(out["run_id"])

    def now(self):
        self.work = self.repo                                # its folder is the project it tells of
        return self.ccx("now").stdout

    def pay(self, *args):
        return self.j("owed", "--run", *args)["reviewed"]

    def pay_begun(self, only=None):
        """The same, where the review had begun before its list was stopped or had no money left: only the fix comes after that."""
        real, looks = piececost.why_no_more, []

        def why(rec, lost=True):
            looks.append(lost)
            return None if len(looks) == 1 else real(rec, lost)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(piececost, "why_no_more", why), contextlib.chdir(self.repo):
            return latereview.pay_all(self.p, load_config(self.p), only)

    def one_vendor(self, **kw):
        """Codex had begun nothing when its quota ran out; Claude did all of it."""
        for f in ("one.py", "two.py", "three.py"):           # of an earlier one in the same test
            (self.repo / f).unlink(missing_ok=True)
        self.steps("codex", {"quota": True})
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}}, *kw.pop("more", ()))
        return self.write(*kw.pop("args", ("--no-worktree",)), **kw)

    def two_vendors(self, *args):
        """Codex wrote one.py, then its quota ran out; Claude wrote two.py."""
        self.steps("codex", {"files": {"one.py": ONE}, "quota": True})
        self.steps("claude", {"files": {"two.py": TWO}})
        return self.write(*(args or ("--no-worktree",)))


class TestOneCompanyWroteIt(Late):
    def test_it_is_not_reviewed_yet_and_reviewed_once_when_the_other_one_is_back(self):
        out, rec = self.one_vendor()
        self.assertEqual(self.reviews(), [])
        self.assertTrue(owed.is_owed(rec), rec["review"])
        self.assertEqual(rec["review"]["waiting_for"], ["codex"])
        self.assertNotEqual(out["status"], "done")
        self.assertIn("not reviewed yet", out["needs_lead"])
        self.assertIn("not reviewed yet", out["recap"])
        self.assertEqual(Jobs._state(rec, False), "not reviewed yet")
        self.quota("codex", 1.0)
        self.assertIn("used up", self.pay()[0]["why"])
        self.assertTrue(owed.is_owed(self.rec(rec["run_id"])))
        self.assertEqual(self.reviews(), [])
        self.quota("codex", 0.1)
        self.assertEqual(self.pay(), [{"run_id": rec["run_id"], "review": "pass"}])
        self.assertEqual(self.pay(), [])
        now = self.rec(rec["run_id"])
        self.assertEqual([x["who"] for x in self.reviews()], ["codex"])
        self.assertEqual((now["review"]["verdict"], now["review"]["late"], owed.ids(self.p)), ("pass", True, []))
        self.assertIn("def two", self.reviews()[0]["prompt"])
        self.assertEqual(sorted(self.reviews()[0]["files"]), ["old.py", "one.py", "two.py"])
        self.assertNotEqual(Path(self.reviews()[0]["cwd"]), self.repo)      # a copy, not the person's folder


    def test_a_sub_agent_cannot_use_up_the_tries(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)
        for args in (["--run"], ["--run", rec["run_id"]], ["--due"]):
            said = self.ccx("owed", *args, env={"CCX_DEPTH": "1", "CCX_ROLE": "subagent"})
            self.assertEqual("a sub-agent does not start" in said.stdout + said.stderr, "--run" in args, said)
        self.assertEqual((owed.read(self.p, rec["run_id"]).get("tries", 0), self.reviews()), (0, []))
        self.assertEqual(self.pay(), [{"run_id": rec["run_id"], "review": "pass"}])

    def test_no_network_or_no_space_is_no_failure_of_the_review(self):
        first = self.one_vendor()[1]["run_id"]
        self.git("add", "one.py", "two.py")
        self.git("commit", "-q", "-m", "first")
        first = min(first, self.one_vendor()[1]["run_id"])                         # within one second the names are in any order
        self.quota("codex", 0.1)
        self.says("codex", "api_error")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("ccx.netlook.offline", return_value=True), \
                mock.patch("ccx.netlook.sounds_offline", return_value=True):
            off = latereview.pay_all(self.p, load_config(self.p))
        tiers = self.hub / "ccx" / "tiers.toml"
        was = tiers.read_text(encoding="utf-8")
        tiers.write_text(was + "[run]\nmin_free_mb = 1000000000\n", encoding="utf-8")
        full = self.pay()
        tiers.write_text(was, encoding="utf-8")
        for got, why in ((off, "no network"), (full, "MB")):
            self.assertEqual([x["run_id"] for x in got], [first], got)         # the second would end the same way
            self.assertIn(why, got[0]["why"])
            self.assertIn("this computer", got[0]["not_here"])
        note = owed.read(self.p, first)
        self.assertEqual((note.get("tries", 0), note["next_try"] > time.time(), len(self.reviews())), (0, True, 1))
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(latereview, "_copy", side_effect=OSError(28, "full")):
            latereview.pay_all(self.p, load_config(self.p))
        self.assertEqual(owed.read(self.p, first)["tries"], 1)                    # what the copy alone fills is its own trouble
        real = delegate.run
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(delegate, "run", lambda *a: {**real(*a), "disk_full": "a disk is full"}):
            got = latereview.pay_all(self.p, load_config(self.p))
        self.assertEqual([x["review"] for x in got], ["pass", "pass"])            # it had answered before the disk was full

    def test_a_second_look_that_could_not_start_makes_no_pass_of_what_the_first_found(self):
        rid = self.one_vendor()[1]["run_id"]
        self.quota("codex", 0.1)
        real, asked = delegate.run, []

        def run(*a):
            out = real(*a)
            asked.append(out["run_id"])
            return out if len(asked) == 1 else {**out, "ok": False, ended: "nothing works"}
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write('also = ["codex:gpt-6-astra:high"]\n')
        for ended, tries in (("offline", 0), ("disk_full", 1)):
            asked.clear()
            self.says("codex", "issues", "pass")
            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "run", run), \
                    mock.patch.object(review, "repro_for", return_value="confirm"), \
                    mock.patch.object(review, "_musts", lambda v: ["[must] two.py is wrong"] if v["verdict"] == "issues" else []):
                got = latereview.pay_all(self.p, load_config(self.p))
            self.assertEqual((len(asked), got[0]["review"], got[0]["why"][-13:]), (2, "not reviewed yet", "nothing works"), got)
            self.assertEqual((owed.is_owed(self.rec(rid)), owed.read(self.p, rid).get("tries", 0)), (True, tries))

    def test_a_reviewer_whose_read_only_limit_leaks_is_waited_for(self):
        def found(result):
            with mock.patch.dict(os.environ, self.env):
                program = agents.program("codex")
            row = {"result": result, "what": "readonly" if result == "broken" else "", "said": "x", "program": program,
                   "readonly": result == "ok", "looked": time.time(), "found": time.time()}
            self.p.state.mkdir(parents=True, exist_ok=True)
            (self.p.state / "cli-check.json").write_text(json.dumps({"fmt": 1, "agents": {"codex": {program[0]: row}}}), encoding="utf-8")
        found("broken")
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}})
        _, rec = self.write("--no-worktree", to="claude")
        self.assertEqual((self.reviews(), owed.is_owed(rec), rec["review"].get("waiting_for")), ([], True, ["codex"]), rec["review"])
        got = self.pay()[0]
        self.assertIn("self-check", got["why"])
        self.assertNotIn("installed here", got["why"])
        rec = self.rec(rec["run_id"])
        self.assertEqual((owed.left_to_you(rec), rec["review"]["waiting_for"]), ("", ["codex"]))
        with mock.patch.dict(os.environ, self.env, clear=True):
            who = [[x["who"] for x in paidreview.not_today(self.p, load_config(self.p), {"gemini:x:high": "gone"}, (Writer("claude", "anthropic"),),
                                                           named)] for named in (False, True)]
            with mock.patch.object(review, "named_reviewer", side_effect=ValueError("gemini is gone")), \
                    self.assertRaises(latereview.NotNow) as no:
                latereview._plan(self.p, load_config(self.p), {**rec, "reviewer": "gemini:x:high"})
            shadow = {k: v for k, v in rec.items() if k != "review"}
            with mock.patch.object(review, "named_reviewer", side_effect=ValueError("gemini is gone")):
                review.review_run(Request(to="claude", brief="x", cwd=self.repo, review="on", reviewer="gemini:x:high"), self.p,
                                  load_config(self.p), shadow, self.repo, self.p.runs / rec["run_id"], run_agent=mock.Mock(side_effect=AssertionError))
        self.assertEqual(who, [["codex"], []])                                    # asked for by name: nobody else will do
        self.assertEqual((no.exception.waiting, "look at the change yourself" in no.exception.by_hand), ([], True))
        self.assertEqual((shadow["review"]["verdict"], "owed" in shadow["review"]), ("not-run", False))
        found("ok")
        self.assertEqual(self.pay()[0]["review"], "pass")
        self.assertEqual([x["who"] for x in self.reviews()], ["codex"])

    def test_off_as_shipped_nothing_is_owed(self):
        (self.hub / "ccx" / "tiers.toml").write_text("", encoding="utf-8")
        self.says("codex", "quota")
        _, rec = self.one_vendor()
        self.assertEqual((rec["review"]["verdict"], "owed" in rec["review"]), ("not-run", False))
        self.assertEqual((owed.ids(self.p), self.j("owed")), ([], {"not_reviewed_yet": []}))

    def test_off_a_hand_over_leaves_the_record_as_it_was(self):
        (self.hub / "ccx" / "tiers.toml").write_text("", encoding="utf-8")
        _, rec = self.two_vendors()
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["codex", "claude"])
        self.assertNotIn("handover_tree", json.dumps(rec))
        self.assertNotIn("written", rec)
        self.assertFalse((self.p.state / owed.FOLDER).exists())

    def test_what_is_due_no_review_is_not_marked(self):
        self.steps("codex", {"quota": True})
        self.steps("claude", {"files": {"one.py": ONE}})
        _, rec = self.write("--no-worktree", "--review", "off")
        self.assertFalse(owed.is_owed(rec))
        self.assertEqual(owed.ids(self.p), [])

    def test_a_share_of_the_day_that_was_too_small_is_not_halved_again_today(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)

        def ran_out(asked, hub):
            return {"run_id": "r", "ok": False, "kind": "max_usd", "error": "enough", "max_usd": {"day": {"daily_usd": 1.0, "setting": "run.paid_daily_usd", "with": ["codex"]}},
                    "attempts": [{"agent": "codex", "ae_usd": 0.5}]}
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(delegate, "run", side_effect=ran_out), \
                mock.patch("ccx.daymoney.paid", return_value=["codex"]):
            cfg = load_config(self.p)
            cfg["pay_per_token"] = {"codex": {"daily_usd": 1.0}}
            cfg.setdefault("run", {})["paid_daily_usd"] = 1.0                    # the same amount, and the one that held it
            self.assertEqual(latereview.pay_all(self.p, cfg)[0]["review"], "not reviewed yet")
            self.assertEqual(owed.read(self.p, rec["run_id"])["tries"], 1)
            asked = delegate.run.call_count
            got = latereview.pay_all(self.p, cfg)[0]                      # the next piece, or the next look
            self.assertIn("its share of today's money was not enough", got["why"])
            self.assertIn("a higher run.paid_daily_usd counts at once", got["why"])
            self.assertEqual((delegate.run.call_count, owed.read(self.p, rec["run_id"])["tries"]), (asked, 1))
            self.assertGreater(self.rec(rec["run_id"])["review"]["until"], ledger.midnight() + 86400)
            self.assertEqual(owed.able(self.p, cfg, [("codex", "m", "high"), ("claude", "m", "high")])[0][0][0], "claude")
            for own, total, waits in ((2.0, 1.0, True), (2.0, 0.5, True), (1.0, 2.0, False)):    # only more of what held it helps
                cfg["pay_per_token"]["codex"]["daily_usd"], cfg["run"]["paid_daily_usd"] = own, total
                self.assertEqual(bool(owed.able(self.p, cfg, [("codex", "m", "high")])[1]), waits, (own, total))

    def test_a_review_that_ran_over_midnight_leaves_the_agent_out_of_the_old_day_only(self):
        midnight = ledger.midnight()
        for day, began in (("today", midnight), ("yesterday", midnight - 86400)):
            owed.day_over(self.p, {"daily_usd": 1.0, "with": [day]}, began)
        self.assertEqual(owed.day_over(self.p)["today"]["until"], int(midnight) + 25 * 3600)
        with mock.patch.object(owed.time, "time", return_value=midnight + 2 * 3600):
            self.assertEqual(list(owed.day_over(self.p)), ["today"])

    def test_a_project_cannot_switch_it_on(self):
        """It spends the person's quota: only the person's own settings count, not what is in a repository."""
        (self.hub / "ccx" / "tiers.toml").write_text("", encoding="utf-8")
        for name in ("tiers.toml", "ccx/tiers.toml", "config/tiers.toml", ".ccx/tiers.toml", ".ccx/settings.toml", ".ccx/config.toml",
                     ".ccx/autonomy.toml"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("[review]\nlate = true\n", encoding="utf-8")
        self.git("add", "-f", ".")
        self.git("commit", "-q", "-m", "settings")
        self.assertFalse(owed.is_owed(self.one_vendor()[1]))
        self.assertEqual(owed.ids(self.p), [])

    def test_a_piece_of_the_queue_without_a_limit_has_none_in_its_fix(self):
        for given, cap in ((["max_usd"], None), ([], 3.0)):
            req = Request(to="claude", brief="x", cwd=self.repo)
            jobcost.later(self.p, req, {"run_id": "r", "label": "q:a", "parent_run": "q-1", "caps_given": given}, {})
            jobcost.usual(req, {"run": {"max_usd": 3}})
            self.assertEqual(req.max_usd, cap)

    def test_a_run_that_only_has_such_a_label_is_held_by_its_job(self):
        req = Request(to="claude", brief="x", cwd=self.repo)
        jobcost.later(self.p, req, {"run_id": "r", "label": "q:a", "caps_given": ["max_usd"], "max_usd_cap": 2.0}, {})
        self.assertEqual((req.max_usd, req.chain_usd), (2.0, 0))

    def test_a_paid_reviewer_whose_day_is_used_up_is_waited_for(self):
        rung = "deepseek:deepseek-flash:high"
        self.env["DEEPSEEK_API_KEY"] = "sk-test"
        del self.env["CCX_CODEX_BIN"]
        self.env["PATH"] = _path_with_only_python_and_git()
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as f:
            f.write(f'also = ["{rung}"]\n')
        led = self.hub / "ccx" / "ledger.jsonl"
        led.write_text(json.dumps({"run_id": "old", "ts": time.time(), "to": "deepseek", "ae_by_agent": {"deepseek": 1.0}}) + "\n",
                       encoding="utf-8")
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}})
        _, rec = self.write(to="claude")
        self.assertTrue(owed.is_owed(rec), rec["review"])                 # not one by a session of the company that wrote it
        self.assertEqual(rec["review"]["waiting_for"], ["deepseek"])
        self.assertIn("today's budget is used up", rec["review"]["error"])
        self.assertEqual(self.pay()[0]["review"], "not reviewed yet")
        self.assertIn("today's budget is used up", self.rec(rec["run_id"])["review"]["error"])
        self.assertEqual(self.reviews(), [])
        rows = [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines()]
        rows[0]["ts"] -= 86400                                            # the next day
        led.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        self.assertEqual(self.pay()[0]["review"], "pass")
        self.assertEqual(self.rec(rec["run_id"])["review"]["by"], rung)

    def test_a_plan_that_would_go_on_for_money_is_waited_for(self):
        self.steps("codex", {"files": {"one.py": ONE}})
        self.quota("claude", 0.9, paid=True)
        _, rec = self.write("--no-worktree")
        self.assertTrue(owed.is_owed(rec), rec["review"])
        self.assertEqual(rec["review"]["waiting_for"], ["claude"])
        self.assertGreater(rec["review"]["until"], time.time() + 3600)
        self.assertEqual(self.pay()[0]["review"], "not reviewed yet")
        self.assertEqual(owed.left_to_you(self.rec(rec["run_id"])), "")       # its quota comes back
        with mock.patch.dict(os.environ, self.env, clear=True), self.assertRaises(latereview.NotNow) as no:
            latereview._plan(self.p, load_config(self.p), {**rec, "reviewer": "claude"})
        self.assertEqual([x["who"] for x in no.exception.waiting], ["claude"])         # named for the run
        self.assertEqual(self.reviews(), [])
        self.quota("claude", 0.1)
        self.assertEqual(self.pay()[0]["review"], "pass")

    def test_a_plan_found_over_the_line_right_before_the_review_is_no_failed_try(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)
        over = lambda *a, **k: self.quota("codex", 0.9, paid=True)             # noqa: E731 — what the refresh brings in
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("ccx.quotaprobe.maybe_refresh", over):
            self.assertEqual(latereview.pay_all(self.p, load_config(self.p))[0]["review"], "not reviewed yet")
        self.assertEqual(owed.read(self.p, rec["run_id"]).get("tries", 0), 0)
        self.assertEqual(self.rec(rec["run_id"])["review"]["waiting_for"], ["codex"])
        self.assertEqual(self.reviews(), [])

    def test_a_tool_with_several_quotas_named_alone_is_waited_for(self):
        """Its T1 model is on the one that is over the line; the other one has room."""
        _, rec = self.one_vendor()
        home = Path(self.tmp.name) / "agy"
        home.mkdir()
        (home / "settings.json").write_text(json.dumps({"useG1Credits": True}), encoding="utf-8")
        rows = [{"window": f"{g}-weekly", "group": g, "used": u, "resets_at": time.time() + 7200, "window_minutes": 10080}
                for g, u in (("gemini", 0.9), ("3p", 0.1))]
        (self.p.state / "agents-asked.jsonl").write_text(
            json.dumps({"ts": time.time(), "agent": "antigravity", "quota": rows}) + "\n", encoding="utf-8")
        cfg = load_config(self.p)
        cfg["tiers"]["T1"]["antigravity"] = {"model": "gemini-3.6-flash", "effort": "low"}
        shadow = {k: v for k, v in rec.items() if k != "review"}
        env = {**self.env, "CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("ccx.agents.antigravity.antigravity_home", lambda: home):
            review.review_run(Request(to="claude", brief="x", cwd=self.repo, review="on", reviewer="antigravity"), self.p, cfg,
                              shadow, self.repo, self.p.runs / rec["run_id"], run_agent=mock.Mock(side_effect=AssertionError))
            with self.assertRaises(latereview.NotNow) as no:
                latereview._plan(self.p, cfg, {**rec, "reviewer": "antigravity"})
        self.assertEqual((shadow["review"].get("owed"), shadow["review"].get("waiting_for")), (True, ["antigravity"]), shadow["review"])
        self.assertEqual([x["who"] for x in no.exception.waiting], ["antigravity"])

    def test_one_whose_model_is_no_longer_allowed_does_not_come_back_either(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.9, paid=True)
        cfg = {**load_config(self.p), "security": {"allowed_models": ["codex:other"]}}
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertFalse(paidreview.may_come_back(self.p, cfg, {"codex:gpt-6.3-luna:low": "x"}, (Writer("claude", "anthropic"),)))
            cfg["security"]["allowed_models"].append("codex:gpt-6.3-luna")
            self.assertTrue(paidreview.may_come_back(self.p, cfg, {"codex:gpt-6.3-luna:low": "x"}, (Writer("claude", "anthropic"),)))
        self.assertTrue(owed.is_owed(rec))

    def test_one_that_was_uninstalled_does_not_come_back_with_its_quota(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.9, paid=True)
        gone = {**self.env, "PATH": _path_with_only_python_and_git()}
        for env, left in ((self.env, False), ({k: v for k, v in gone.items() if k != "CCX_CODEX_BIN"}, True)):
            with self.subTest(left), mock.patch.dict(os.environ, env, clear=True), self.assertRaises(latereview.NotNow) as no:
                latereview._plan(self.p, load_config(self.p), {**rec, "reviewer": "codex:gpt-6.3-luna:low"})
            self.assertEqual((bool(no.exception.by_hand), bool(no.exception.waiting)), (left, not left), no.exception)

    def test_what_a_paid_agent_wrote_yesterday_is_not_taken_off_today(self):
        cfg = {**load_config(self.p), "agents": {}}
        rec = {"run_id": "20260101-000000-aaaa", "attempts": [{"agent": "deepseek", "ae_usd": 0.7}]}
        req = mock.Mock(max_usd=5.0, chain_usd=0.0)

        def left():
            with mock.patch.object(paidreview, "not_payable", return_value=""):
                got, why = paidreview.limits(self.p, cfg, "deepseek", "m", req, rec, 0.0)
                return round(got.get("max_usd", 0), 4), why
        self.assertEqual(left(), (0.05, ""))                               # of $1, a quarter of it kept; just made: its row is not written yet
        led = self.hub / "ccx" / "ledger.jsonl"
        row = {"run_id": rec["run_id"], "ts": time.time(), "to": "deepseek", "ae_by_agent": {"deepseek": 0.7}}
        led.write_text(json.dumps(row) + "\n", encoding="utf-8")
        self.assertEqual(left(), (0.05, ""))                               # once, not twice
        led.write_text(json.dumps({**row, "ts": row["ts"] - 86400}) + "\n", encoding="utf-8")
        self.assertEqual(left(), (0.75, ""))
        req.max_usd = 0.9                                                 # the run's own cap holds on any day
        self.assertEqual(left(), (0.2, ""))

    def test_who_is_waited_for_and_when_a_disk_is_full(self):
        """Only an agent that is there and out of money is waited for; a full disk is no lack of a reviewer."""
        self.env["DEEPSEEK_API_KEY"] = "sk-test"
        rec = self.one_vendor()[1]
        cfg = load_config(self.p)
        req = Request(to="claude", brief="x", cwd=self.repo, review="on")

        def said(answer, money):
            shadow = {k: v for k, v in rec.items() if k != "review"}

            def reviewers(*a, unusable, **kw):
                unusable["gemini:x:high"] = "gemini is not installed"
                return [("codex", "m", "high")]
            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(review, "reviewers", reviewers), \
                    mock.patch.object(owed, "able", lambda p, cfg, cands: (list(cands), [])), \
                    mock.patch.object(review, "limits", return_value=({}, money)):
                review.review_run(req, self.p, cfg, shadow, self.repo, self.p.runs / rec["run_id"],
                                  run_agent=mock.Mock(return_value=answer))
            return shadow["review"]
        got = said(None, "codex: today's budget is used up")
        self.assertEqual((got["owed"], got["waiting_for"]), (True, ["codex"]))
        full = {"run_id": "r", "ok": False, "error": "a disk is full", "attempts": [], "disk_full": "a disk is full"}
        self.assertEqual(said(full, "")["verdict"], "not-run")
        self.assertNotIn("owed", said(full, ""))
        self.assertIs(said({**full, "disk_full": None}, "")["owed"], True)

    def test_a_mutual_review_alone_does_not_finish_a_piece(self):
        rec = {"ok": True, "kind": "ok", "mode": "write", "check": {"passed": True}, "result": {"status": "done"}}
        ends = {name: verdicts.how_it_ended({**rec, "review": rv})[0] for name, rv in (
            ("mutual", {"verdict": "pass", "mutual": True, "independent": False}), ("pass", {"verdict": "pass", "independent": True}))}
        self.assertEqual(ends, {"mutual": "unverified", "pass": "done"})

    def test_a_paid_reviewer_named_for_the_run_is_waited_for_too(self):
        real, rung = review.named_reviewer, "deepseek:deepseek-flash:high"
        self.env["DEEPSEEK_API_KEY"] = "sk-test"
        _, rec = self.one_vendor()
        led = self.hub / "ccx" / "ledger.jsonl"
        with open(led, "a", encoding="utf-8") as f:
            f.write(json.dumps({"run_id": "old", "ts": time.time(), "to": "deepseek", "ae_by_agent": {"deepseek": 9.0}}) + "\n")
        cfg = load_config(self.p)
        req = Request(to="claude", brief="x", cwd=self.repo, review="on", reviewer=rung)

        def said(late):
            shadow = {k: v for k, v in rec.items() if k != "review"}
            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(review, "named_reviewer", real):
                review.review_run(req, self.p, {**cfg, "review": {**cfg["review"], "late": late}}, shadow, self.repo,
                                  self.p.runs / rec["run_id"], run_agent=mock.Mock(side_effect=AssertionError))
            return shadow["review"]
        got = said(True)
        self.assertEqual((got.get("owed"), got["waiting_for"]), (True, ["deepseek"]), got)
        self.assertNotIn("owed", said(False))
        with mock.patch.dict(os.environ, self.env, clear=True), self.assertRaises(latereview.NotNow) as no:
            latereview._plan(self.p, cfg, {**rec, "reviewer": rung})
        self.assertEqual([x["who"] for x in no.exception.waiting], ["deepseek"])       # a later look says so too
        led.unlink()
        for name in (rung, "deepseek:deepseek-flash", "deepseek"):                     # the key may be there in another terminal
            with mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k != "DEEPSEEK_API_KEY"}, clear=True), \
                    self.assertRaises(latereview.NotNow) as no:
                latereview._plan(self.p, cfg, {**rec, "reviewer": name})
            self.assertEqual((no.exception.waiting, no.exception.by_hand), ([], ""), no.exception)
            self.assertIn("DEEPSEEK_API_KEY", str(no.exception))
            with mock.patch.dict(os.environ, self.env, clear=True), self.assertRaises(latereview.NotNow) as no, \
                    mock.patch.object(review, "named_reviewer", side_effect=ValueError("claude is not installed here")):
                latereview._plan(self.p, cfg, {**rec, "reviewer": name})
            self.assertIn("look at the change yourself", no.exception.by_hand)         # the key and the money are there

    def test_it_says_when_it_is_left_to_the_person(self):
        _, rec = self.one_vendor()
        rid = rec["run_id"]
        self.assertEqual(owed.left_to_you(rec), "")
        self.quota("codex", 0.1)
        with mock.patch.object(latereview, "_review", side_effect=RuntimeError("broken")):
            for _ in range(latereview.MAX_TRIES):
                self.assertEqual(owed.left_to_you(self.rec(rid)), "")
                latereview.pay_all(self.p, load_config(self.p))
        rec = self.rec(rid)
        self.assertIn("does not try again by itself", owed.left_to_you(rec))
        self.assertIn("does not try again by itself", compact(rec)["needs_lead"])
        self.assertNotIn("once another company", compact(rec)["needs_lead"])
        self.assertEqual(_act(rec, None, time.time(), None)["why"][0], "w_owed_by_hand")
        self.assertIn("does not try again", self.j("owed")["not_reviewed_yet"][0]["left_to_you"])
        self.assertEqual(self.pay()[0]["review"], "pass")                  # asked for, it is made
        bare = {"run_id": rid, "review": owed.mark("on", "x", [])}
        with mock.patch("ccx.workspace.full_tree", return_value=None):
            owed.keep(self.p, bare, self.repo)
        self.assertIn("cannot review it later", owed.left_to_you(bare))

    def test_one_that_cannot_be_written_down_does_not_hold_up_the_others(self):
        first = self.one_vendor()[1]["run_id"]
        self.git("add", "one.py", "two.py")
        self.git("commit", "-q", "-m", "first")
        second = self.one_vendor()[1]["run_id"]
        self.quota("codex", 0.1)
        real = latereview._settle

        def settle(p, rid, *a):
            if rid == first:
                raise OSError(28, "No space left on device")
            return real(p, rid, *a)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(latereview, "_settle", settle):
            got = {x["run_id"]: x for x in latereview.pay_all(self.p, load_config(self.p))}
        self.assertEqual(got[second]["review"], "pass")
        self.assertIn("No space left", got[first]["why"])
        note = owed.read(self.p, first)
        self.assertEqual((note["tries"], note["next_try"] > time.time(), "making" in note), (1, True, False))
        self.assertTrue(owed.is_owed(self.rec(first)))

    def test_a_third_company_with_quota_reviews_at_once(self):
        self.there("gemini")
        _, rec = self.one_vendor()
        self.assertEqual([x["who"] for x in self.reviews()], ["gemini"])
        self.assertEqual((rec["review"]["verdict"], owed.ids(self.p)), ("pass", []))

    def test_problems_go_back_to_the_writer_and_the_fix_is_reviewed(self):
        _, rec = self.one_vendor(more=({"files": {"two.py": TWO + "# fixed\n"}},))
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass")
        got = self.pay()[0]
        self.assertEqual(got["review"], "issues")
        self.assertIn("fixed in run ", got["fix"])
        fix = self.rec(got["fix"].split()[-1])
        self.assertEqual((fix["resumed_from"], fix["agent"], fix["review"]["verdict"], fix["review_of"]),
                         (rec["run_id"], "claude", "pass", rec["run_id"]))
        self.assertEqual(fix["session_id"], rec["session_id"])
        self.assertIn("# fixed", (self.repo / "two.py").read_text(encoding="utf-8"))
        self.assertEqual((len(self.reviews()), owed.ids(self.p), self.pay()), (2, [], []))

    def test_problems_in_files_somebody_changed_since_go_to_the_person(self):
        _, rec = self.one_vendor(more=({"files": {"two.py": "overwritten"}},))
        (self.repo / "two.py").write_text("mine = 1\n", encoding="utf-8")
        self.quota("codex", 0.1)
        self.says("codex", "issues")
        got = self.pay()[0]
        self.assertIn("the files were changed since", got["fix"])
        self.assertIn("return 2", self.reviews()[0]["files"]["two.py"])           # what the run left, not what is there now
        self.assertEqual((self.repo / "two.py").read_text(encoding="utf-8"), "mine = 1\n")
        now = self.rec(rec["run_id"])
        card = _act(now, None, time.time(), None)
        self.assertEqual((card["kind"], card["what"], card["why"][0]), ("decide", "a_late_issues", "w_late_issues"))
        self.assertIn("a later review found problems", compact(now)["needs_lead"])
        self.assertEqual((self.pay(), owed.ids(self.p)), ([], []))

    def test_a_reviewer_that_runs_out_again_does_not_lose_the_mark(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)
        self.says("codex", "quota")
        self.assertEqual(self.pay()[0]["review"], "not reviewed yet")
        self.assertTrue(owed.is_owed(self.rec(rec["run_id"])))
        self.assertEqual(owed.read(self.p, rec["run_id"])["tries"], 0)            # being out of quota is no failure
        time.sleep(0.01)
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "pass")

    def test_the_mark_outlives_its_file(self):
        """A crash between the two writes, or a cleaned state folder: the run's record is what counts."""
        _, rec = self.one_vendor()
        shutil.rmtree(self.p.state / owed.FOLDER)
        self.assertEqual(self.j("owed")["not_reviewed_yet"][0]["run_id"], rec["run_id"])
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "pass")

    def test_accepted_before_it_was_reviewed(self):
        out, rec = self.one_vendor()
        self.assertEqual(_act(rec, None, time.time(), None)["why"][0], "w_owed")
        self.j("verify", rec["run_id"], "--ok", "1")
        rec = self.rec(rec["run_id"])
        self.assertIs(rec["verdict"]["unreviewed"], True)
        self.assertTrue(owed.is_owed(rec))
        self.assertFalse(archive.is_final(rec))
        self.quota("codex", 0.1)
        self.says("codex", "issues")
        self.assertIn("already accepted", self.pay()[0]["fix"])
        rec = self.rec(rec["run_id"])
        self.assertEqual(_act(rec, None, time.time(), None)["why"][0], "w_late_issues_accepted")
        self.assertRegex(self.now(), rf"Stuck or failed(?s:.*){rec['run_id']}.*rework.*review issues, decision accepted")
        self.j("verify", rec["run_id"], "--ok", "1", "--note", "seen")
        self.assertNotIn(rec["run_id"], self.now())
        rec = self.rec(rec["run_id"])
        self.assertNotIn("unreviewed", rec["verdict"])
        self.assertIsNone(_act(rec, None, time.time(), None))

    def test_an_automatic_merge_refuses_it_and_its_worktree_is_kept(self):
        _, rec = self.one_vendor(args=("--worktree", "--check", "python -c 1"))
        info = {"level": "L2", "auto_merge": True, "project": str(self.repo)}
        got = automerge._merge(self.p, rec["run_id"], info, None, None, True)
        self.assertFalse(got["merged"])
        self.assertIn("not reviewed yet", json.dumps(got))
        kept = guardrails.prune_project(self.repo, self.p, apply=True, keep_runs_days=0)["worktrees"]["kept"]
        self.assertIn("review_owed", [x["reason"] for x in kept])
        self.assertTrue(Path(rec["cwd"]).is_dir())

    def test_accepted_and_its_worktree_gone_it_is_reviewed_all_the_same(self):
        _, rec = self.one_vendor(args=("--worktree",))
        self.j("verify", rec["run_id"], "--ok", "1")
        self.git("worktree", "remove", "--force", rec["cwd"])
        self.assertFalse(Path(rec["cwd"]).exists())
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "pass")
        self.assertIn("def two", self.reviews()[0]["prompt"])

    def test_rejected_or_taken_back_work_is_not_reviewed(self):
        _, rec = self.one_vendor()
        self.j("undo", rec["run_id"], "--apply")
        self.assertFalse((self.repo / "two.py").exists())
        self.quota("codex", 0.1)
        self.assertEqual((self.pay(), self.reviews(), owed.ids(self.p)), ([], [], []))
        rec["verdict"] = {"ok": False}
        self.assertTrue(archive.is_final(rec))

    def test_a_run_that_went_on_with_it_is_reviewed_once_for_both(self):
        _, rec = self.one_vendor(more=({"files": {"three.py": "three = 3\n"}},))
        self.j("resume", rec["run_id"], "write three.py too", "--review", "on")
        self.quota("codex", 0.1)
        got = self.pay()
        if got[0]["review"] != "pass":                       # the older one waited for the newer one, which is due now
            self.assertIn("went on with this work", got[0]["why"])
            got = self.pay()
        self.assertEqual({x["review"] for x in got}, {"pass"})
        self.assertEqual((len(self.reviews()), owed.ids(self.p)), (1, []))
        self.assertIn("def two", self.reviews()[0]["prompt"])
        self.assertIn("three = 3", self.reviews()[0]["prompt"])

    def test_the_reviewer_is_told_all_that_was_asked(self):
        _, first = self.one_vendor()
        self.steps("claude", {"files": {"two.py": TWO + "# more\n"}})
        self.j("resume", first["run_id"], "--review", "on", "and say more in two.py")
        self.quota("codex", 0.1)
        self.pay()
        asked = self.reviews()[0]["prompt"]
        self.assertIn("write one.py and two.py", asked)
        self.assertIn("and say more in two.py", asked)

    def test_the_reviewer_of_a_fix_is_told_all_that_was_asked(self):
        """The fix round's own review was owed: what was asked when the work went on is part of what it is judged by."""
        self.quota("codex", 0.1)
        self.says("codex", "pass", "issues", "quota", "pass")
        self.steps("claude", {"files": {"one.py": ONE}}, {"files": {"two.py": TWO}}, {"files": {"two.py": TWO + "# fixed\n"}})
        _, first = self.write("--new", to="claude")
        self.j("resume", first["run_id"], "--review", "on", "and two.py, which must keep Y")
        fix = next(r for r in map(self.rec, sorted(os.listdir(self.p.runs))) if r.get("review_round"))
        self.assertTrue(owed.is_owed(fix), fix["review"])
        self.quota("codex", 0.1)
        self.assertIn("pass", [x["review"] for x in self.pay()])
        asked = self.reviews()[-1]["prompt"]
        self.assertIn("# fixed", asked)
        self.assertIn("write one.py and two.py", asked)
        self.assertIn("which must keep Y", asked)

    def test_what_a_review_found_is_no_part_of_the_task(self):
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass")
        self.steps("claude", {"files": {"one.py": ONE}}, {"files": {"one.py": ONE + "# fixed\n"}}, {"files": {"two.py": TWO}})
        self.write("--new", to="claude")
        fix = next(r for r in map(self.rec, sorted(os.listdir(self.p.runs))) if r.get("review_round"))
        self.quota("codex", 1.0)
        rec = self.rec(self.j("resume", fix["run_id"], "--review", "on", "and now two.py")["run_id"])
        self.assertTrue(owed.is_owed(rec), rec["review"])
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "pass")
        asked = self.reviews()[-1]["prompt"]
        self.assertIn("write one.py and two.py", asked)
        self.assertIn("and now two.py", asked)
        self.assertNotIn("An independent review of your change found problems", asked)

    def test_the_run_before_points_to_the_one_that_is_left_to_the_person(self):
        _, first = self.one_vendor()
        self.steps("claude", {"files": {"two.py": TWO + "# more\n"}})
        later = self.j("resume", first["run_id"], "--review", "on", "one more line")["run_id"]
        owed.write(self.p, later, {**owed.read(self.p, later), "tries": latereview.MAX_TRIES})
        latereview._still_owed(self.p, later, "stopped", [])
        with mock.patch.dict(os.environ, self.env, clear=True):
            latereview.pay_all(self.p, load_config(self.p), only=first["run_id"])
        said = owed.left_to_you(self.rec(first["run_id"]))
        self.assertIn(f"ccx owed --run {later}", said)
        self.assertNotIn("nobody", said)

    def test_a_new_task_in_the_same_session_settles_nothing_for_the_one_before(self):
        self.env["CCX_LEAD_SESSION"] = "one-conversation"
        _, rec = self.one_vendor(more=({"files": {"three.py": "three = 3\n"}},))
        self.quota("codex", 0.1)
        _, new = self.write("--no-worktree", to="claude")
        self.assertEqual((new["resumed_from"], bool(new["continued"]), new["review"]["verdict"]), (rec["run_id"], True, "pass"))
        self.assertEqual([x["review"] for x in self.pay()], ["pass"])
        self.assertIn("def two", self.reviews()[-1]["prompt"])                    # its own review, of its own change
        self.assertNotIn("in_run", self.rec(rec["run_id"])["review"])

    def test_a_resume_after_a_commit_settles_nothing_for_the_one_before(self):
        _, rec = self.one_vendor(more=({"files": {"three.py": "three = 3\n"}},))
        self.git("add", "one.py", "two.py")
        self.git("commit", "-q", "-m", "mine")
        self.quota("codex", 0.1)
        self.j("resume", rec["run_id"], "write three.py too", "--review", "on")
        self.assertNotIn("+def two", self.reviews()[0]["prompt"])
        self.assertEqual([x["review"] for x in self.pay()], ["pass"])
        self.assertEqual(len(self.reviews()), 2)
        self.assertIn("def two", self.reviews()[1]["prompt"])

    def went_on(self, **fields):
        """A run whose work another run went on with, that one ended as `fields` say. (the first, the second)"""
        _, rec = self.one_vendor(more=({"files": {"three.py": "three = 3\n"}},))
        self.j("resume", rec["run_id"], "write three.py too", "--review", "on")
        later = next(self.rec(f.name) for f in self.p.runs.iterdir()
                     if self.rec(f.name).get("resumed_from") == rec["run_id"])
        f = self.p.runs / later["run_id"] / "run.json"
        f.write_text(json.dumps({**later, **fields}), encoding="utf-8")
        return rec["run_id"], later["run_id"]

    def test_the_word_on_the_run_that_went_on_ends_the_wait_of_the_one_before(self):
        said = {"by": "codex:x", "summary": "s", "run_id": "r"}
        for review, more, word in (
                ({**said, "verdict": "pass", "mutual": True, "independent": False}, {}, "reviewed by each other"),
                ({**said, "verdict": "issues", "issues": ["[must] x"]}, {"verdict": {"ok": True, "ts": 1}}, "issues")):
            with self.subTest(word=word):
                rid, _ = self.went_on(review=review, **more)
                self.assertEqual([(x["run_id"], x["review"]) for x in self.pay()], [(rid, word)])
                self.assertEqual((self.reviews(), owed.ids(self.p)), ([], []))
                self.assertEqual(Jobs._state(self.rec(rid), False), "review found problems" if word == "issues" else "done")

    def test_a_fix_of_the_run_that_went_on_is_waited_for(self):
        self.went_on(review={"verdict": "issues", "issues": ["[must] x"]}, kind="review_issues")
        self.assertIn("went on with this work", self.pay()[0]["why"])

    def test_the_run_that_went_on_was_rejected_or_taken_back(self):
        rid, later = self.went_on(verdict={"ok": False, "ts": 1})
        self.quota("codex", 0.1)
        self.assertEqual([(x["run_id"], x["review"]) for x in self.pay()], [(rid, "pass")])
        self.assertNotIn("three = 3", self.reviews()[0]["prompt"])
        rid, later = self.went_on()
        self.j("undo", later, "--apply")                     # takes back both
        self.assertEqual([(x["run_id"], x["review"]) for x in self.pay()], [(rid, "not-run")])
        self.assertEqual((len(self.reviews()), owed.ids(self.p)), (1, []))

    def problems(self, *args, **fields):
        """A late review finds problems in a run whose record says `fields` too: (what `ccx owed --run` says, the record)."""
        _, rec = self.one_vendor(args=("--no-worktree", *args), more=({"files": {"two.py": "fixed = 1\n"}},))
        f = self.p.runs / rec["run_id"] / "run.json"
        f.write_text(json.dumps({**rec, **fields}), encoding="utf-8")
        self.quota("codex", 0.1)
        self.says("codex", "issues")
        got = self.pay(rec["run_id"])[0]
        return got, self.rec(rec["run_id"])

    def test_no_fix_over_the_cap(self):
        _, rec = self.one_vendor()
        spent = sum(a.get("ae_usd") or 0 for a in rec["attempts"])
        self.assertGreater(spent, 0)
        got, rec = self.problems("--new", "--max-usd", f"{spent * 1.01:.6f}")     # the work fits in, its review goes over
        self.assertGreater(rec["review"]["usd"], 0)
        self.assertIn("--max-usd", got["fix"])
        self.assertEqual(rec["max_usd"]["stopped_before"], "fix round")
        self.assertIn("return 2", (self.repo / "two.py").read_text(encoding="utf-8"))
        self.assertEqual(_act(rec, None, time.time(), None)["what"], "a_late_issues")

    def test_the_cap_of_the_job_counts_what_went_on_meanwhile(self):
        _, rec = self.one_vendor(args=("--no-worktree", "--max-usd", "0.05"))
        self.assertEqual(rec["max_usd_cap"], 0.05)
        self.steps("claude", {"files": {"two.py": TWO + "# more\n"}})
        later = self.j("resume", rec["run_id"], "--review", "off", "--max-usd", "0.04", "one more line")["run_id"]
        self.quota("codex", 0.1)
        asked = []

        def look(req, p, cfg, shadow, *a, **kw):
            asked.append((req.max_usd, round(req.chain_usd + _spent(shadow), 6)))
            raise RuntimeError("enough")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(review, "review_run", look):
            latereview.pay_all(self.p, load_config(self.p))
        spent = round(_spent(self.rec(rec["run_id"])) + _spent(self.rec(later)), 6)
        self.assertEqual(asked, [(0.04, spent)])                         # the cap named last, and all of the job
        self.assertGreater(spent, _spent(rec))
        note = {**owed.read(self.p, rec["run_id"]), "again": {"max_usd": 0.05}}
        done = {**self.rec(rec["run_id"]), "kind": "review_issues", "fix_round_not_started": "x"}
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(latereview, "_why_no_fix", return_value=None), \
                mock.patch.object(latereview, "_capped", side_effect=lambda req, r, _: asked.append(
                    (req.max_usd, round(req.chain_usd + _spent(r), 6))) or r.update(max_usd={"cap": 1}) or True):
            latereview._fix(self.p, load_config(self.p), done, note)           # and so does the round of fixes
        self.assertEqual(asked[1:], [(0.04, spent)])

    def test_the_fix_of_work_that_went_on_by_itself_has_the_task_as_given(self):
        _, rec = self.one_vendor()
        heard, note = [], {**owed.read(self.p, rec["run_id"]), "again": {}}
        for on in (None, {"why": "quota"}):
            done = {**self.rec(rec["run_id"]), "kind": "review_issues", "went_on": on}
            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(latereview, "_why_no_fix", return_value=None), \
                    mock.patch.object(latereview, "_capped", side_effect=lambda req, r, _: heard.append(req.whole_task)
                                      or r.update(max_usd={"cap": 1}) or True):
                latereview._fix(self.p, load_config(self.p), done, note)
        self.assertEqual(heard, [None, delegate.all_asked(self.p, rec)])
        self.assertTrue(heard[1] and "cannot be read" not in heard[1])

    def test_of_two_that_went_on_in_one_second_the_last_counts(self):
        at = "20260101-000000-"
        for name, after in (("bbbb", None), ("ffff", "bbbb"), ("aaaa", "ffff")):
            (self.p.runs / (at + name)).mkdir(parents=True)
            ledger.write_record(self.p.runs / (at + name), {"run_id": at + name, "mode": "write", "state": "done",
                                                            "resumed_from": after and at + after})
        self.assertEqual(latereview._went_on(self.p, at + "bbbb")["run_id"], at + "aaaa")

    def test_no_fix_when_the_settings_of_the_repository_were_not_compared(self):
        got, _ = self.problems(repo_settings_not_compared=["x"])
        self.assertIn("not known whether the run changed settings", got["fix"])
        self.assertIn("return 2", (self.repo / "two.py").read_text(encoding="utf-8"))

    def test_no_fix_by_itself_where_the_project_only_allows_proposals_now(self):
        at = self.hub / "ccx"
        entry = {"name": "it", "path": str(self.repo), "aliases": []}

        def level(what):
            for name in ("projects.json", "autonomy.json"):
                (at / name).unlink(missing_ok=True)
            low = what == "no project here"
            (at / "tiers.toml").write_text("[review]\nlate = true\n" + '[autonomy]\nlevel = "L0"\n' * low, encoding="utf-8")
            if what == "the catalog cannot be read":
                (at / "projects.json").write_text('{"projects": [', encoding="utf-8")
            elif not low:
                (at / "projects.json").write_text(json.dumps({"projects": [entry]}), encoding="utf-8")
                (at / "autonomy.json").write_text("{" if what == "the levels cannot be read" else json.dumps(
                    {"projects": {"it": {"level": "L0"}}}), encoding="utf-8")
        for what, said in (("no project here", "autonomy level L0"), ("a project", "autonomy level L0"),
                           ("the catalog cannot be read", "cannot be read"), ("the levels cannot be read", "cannot be read")):
            with self.subTest(what):
                (at / "tiers.toml").write_text("[review]\nlate = true\n", encoding="utf-8")
                for name in ("projects.json", "autonomy.json"):
                    (at / name).unlink(missing_ok=True)
                with mock.patch.object(self, "quota", lambda *a, quota=self.quota: (quota(*a), level(what))):      # set while it waits
                    got, rec = self.problems()
                self.assertEqual((rec["review"]["verdict"], got["fix"][:12]), ("issues", "not started:"))
                self.assertIn(said, rec["fix_round_not_started"])
                self.assertIn("return 2", (self.repo / "two.py").read_text(encoding="utf-8"))
                self.assertEqual(_act(rec, None, time.time(), None)["what"], "a_late_issues")          # it is for the person
                self.assertIn(said, compact(rec, self.p.runs / rec["run_id"])["needs_lead"])
                self.assertEqual([r for r in map(self.rec, os.listdir(self.p.runs)) if r.get("resumed_from")], [])

    def test_no_fix_when_the_work_was_given_out_in_a_folder_that_only_allows_proposals_now(self):
        part = self.repo / "part"
        part.mkdir()
        (part / "a.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", "part")
        self.git("commit", "-qm", "a part")
        at = self.hub / "ccx"
        (at / "projects.json").write_text(json.dumps(
            {"projects": [{"name": "part", "path": str(part), "aliases": []}]}), encoding="utf-8")
        for resumed in (False, True):
            with self.subTest(resumed=resumed):
                (at / "autonomy.json").unlink(missing_ok=True)
                (at / "tiers.toml").write_text("[review]\n" + "late = true\n" * (not resumed), encoding="utf-8")
                self.quota("codex", 1.0)
                self.steps("codex", {"quota": True})
                self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}}, *[{"files": {"two.py": TWO + "# more\n"}}] * resumed,
                           {"files": {"two.py": "fixed = 1\n"}})
                rec = self.write("--worktree", "--cwd", str(part))[1]         # the worktree is of the whole repository
                self.assertEqual(rec["asked_in"], str(part.resolve()))
                piece = Request(to="claude", brief="x", cwd=Path(rec["cwd"]), merge_of=rec["run_id"])         # of a merge
                self.assertEqual(delegate._given_out_in(self.p, piece, piece.cwd, None), {"asked_in": rec["asked_in"]})
                if resumed:                                  # `late` was switched on only now
                    (at / "tiers.toml").write_text("[review]\nlate = true\n", encoding="utf-8")
                    rec = self.rec(self.j("resume", rec["run_id"], "one more line")["run_id"])
                self.assertTrue(owed.is_owed(rec), rec["review"])
                (at / "autonomy.json").write_text('{"projects": {"part": {"level": "L0"}}}', encoding="utf-8")
                self.quota("codex", 0.1)
                self.says("codex", "issues")
                self.assertIn("autonomy level L0", self.pay(rec["run_id"])[0]["fix"])
                self.assertIn("return 2", (Path(rec["cwd"]) / "two.py").read_text(encoding="utf-8"))

    def test_no_fix_when_the_level_is_lowered_at_the_last_moment(self):
        _, rec = self.one_vendor(more=({"files": {"two.py": "fixed = 1\n"}},))
        rid, note = rec["run_id"], owed.read(self.p, rec["run_id"])

        def looked(*_):
            (self.hub / "ccx" / "tiers.toml").write_text('[autonomy]\nlevel = "L0"\n', encoding="utf-8")
        found = latereview._settle(self.p, rid, {"verdict": "issues", "issues": ["[must] x"], "by": "codex:x"}, "review_issues")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(latereview, "_why_no_fix", looked):
            got = latereview._fix(self.p, load_config(self.p), found, note)
        self.assertIn("autonomy level L0", got)
        self.assertIn("autonomy level L0", self.rec(rid)["fix_round_not_started"])
        self.assertIn("return 2", (self.repo / "two.py").read_text(encoding="utf-8"))

    def test_a_note_that_cannot_be_read_is_made_anew_from_the_record(self):
        for broken in ("{", "[]"):
            with self.subTest(broken):
                _, rec = self.one_vendor()
                rid, note = rec["run_id"], owed.read(self.p, rec["run_id"])
                owed.file_of(self.p, rid).write_text(broken, encoding="utf-8")
                self.quota("codex", 1.0)
                self.assertIn("used up", self.pay(rid)[0]["why"])
                now = owed.read(self.p, rid)
                self.assertEqual([now[k] for k in ("run_id", "cwd", "tree")], [note[k] for k in ("run_id", "cwd", "tree")])
                self.assertEqual((owed.restore(self.p), "making" in now), (0, False))
                self.quota("codex", 0.1)
                self.assertEqual(self.pay(rid), [{"run_id": rid, "review": "pass"}])

    def test_restore_does_not_write_over_a_note_written_since_it_looked(self):
        _, rec = self.one_vendor()
        note = owed.read(self.p, rec["run_id"])
        with mock.patch.object(owed, "ids", return_value=[]):             # the run ended right after the look into the folder
            self.assertEqual(owed.restore(self.p), 0)
        self.assertEqual(owed.read(self.p, rec["run_id"]), note)
        owed.drop(self.p, rec["run_id"])
        self.assertEqual((owed.restore(self.p), owed.read(self.p, rec["run_id"])["tree"]), (1, note["tree"]))

    def test_cut_off_right_after_the_review_the_person_is_told(self):
        _, rec = self.one_vendor()
        self.j("verify", rec["run_id"], "--ok", "1")
        latereview._settle(self.p, rec["run_id"], {"verdict": "issues", "issues": ["[must] x"], "by": "codex:x"}, "review_issues")
        now = self.rec(rec["run_id"])
        self.assertEqual(_act(now, None, time.time(), None)["why"][0], "w_late_issues_accepted")
        self.assertEqual(self.pay(), [])

    def test_a_stop_after_the_verdict_and_before_the_fix(self):
        _, rec = self.one_vendor(more=({"files": {"two.py": "fixed = 1\n"}},))
        rid, me = rec["run_id"], {"ccx_pid": os.getpid(), "host": socket.gethostname()}
        note = owed.read(self.p, rid)
        found = {"verdict": "issues", "issues": ["[must] x"], "by": "codex:x"}

        def looked(*_):                                       # `ccx owed` or a page looks, then the stop comes after the last of the ordinary checks
            self.assertEqual(owed.owing(self.p), [])
            self.assertTrue(owed.ask_to_stop(self.p, rid))
        with mock.patch.dict(os.environ, self.env), owed.making(self.p, rid, me, note), \
                mock.patch.object(latereview, "_why_no_fix", looked):
            got = latereview._fix(self.p, load_config(self.p), latereview._settle(self.p, rid, found, "review_issues"), note)
        self.assertIn("it was stopped", got)
        self.assertIn("return 2", (self.repo / "two.py").read_text(encoding="utf-8"))
        self.assertIn("it was stopped", self.rec(rid)["fix_round_not_started"])
        self.assertFalse(owed.ask_to_stop(self.p, rid))       # nobody is at it any more

    def test_a_stop_says_what_became_of_the_work(self):
        _, rec = self.one_vendor()
        rid, me = rec["run_id"], {"ccx_pid": os.getpid(), "host": socket.gethostname()}

        def said(rows=(), **one):
            one = {"run_id": rid, "stopped": False, "why": "not running: nothing to stop", **one}
            with owed.making(self.p, rid, me, {}), mock.patch.object(stop, "_stop_members", return_value=list(rows)), \
                    mock.patch.object(stop, "_single", return_value=one):
                return stop.stop_for_cli(self.p, rid, 0)
        queue = {"run_id": "q-" + "0" * 32, "stopped": True}                # one that this run had started
        out = said([queue])
        self.assertEqual((out["children"], out["requested"], "had_ended" in out), ([queue], True, False))
        self.assertIn("is as it was", out["why"])
        out = said(status="stop_unknown", why="processes it started are still running: 7")
        self.assertEqual((out["stopped"], out["why"]), (False, "processes it started are still running: 7"))
        self.assertNotIn("requested", out)
        latereview._settle(self.p, rid, {"verdict": "issues", "issues": ["[must] x"], "by": "codex:x"}, "review_issues")
        self.assertIs(said()["had_ended"], True)
        fix = {**self.rec(rid), "run_id": rid[:15] + "-zzzz", "resumed_from": rid, "review_of": rid, "review_round": 1}
        (self.p.runs / fix["run_id"]).mkdir()
        ledger.write_record(self.p.runs / fix["run_id"], fix)
        out = said()
        self.assertEqual((out["stopped"], out["fix_run"]), (False, fix["run_id"]))       # it was through: files did change
        self.assertNotIn("as it was", out["why"])
        out = said([{"run_id": fix["run_id"], "stopped": True}])
        self.assertEqual((out["run_id"], out["stopped"], out["followed_from"]), (fix["run_id"], True, rid))

    def test_a_note_that_cannot_be_deleted_just_then_holds_nothing_up(self):
        self.steps("codex", {"quota": True})
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}})
        _, it = self.queued()
        rid = it()["run"]
        note, unlink = owed.file_of(self.p, rid), Path.unlink

        def in_use(path, *a, **kw):
            if path == note:
                raise PermissionError("in use")
            unlink(path, *a, **kw)
        with mock.patch.object(Path, "unlink", in_use):
            with mock.patch.object(ledger, "append_event", side_effect=OSError(28, "No space left on device")):
                latereview._settle(self.p, rid, {"verdict": "pass", "by": "codex:x", "independent": True, "usd_unknown": 1}, None)
            self.assertEqual((owed.owing(self.p), note.exists()), ([], True))       # nor the next look
        self.assertEqual((it()["status"], it()["cost_unknown"], self.rec(rid)["review"]["usd_unknown"]), ("done", True, 1))
        self.assertEqual((owed.owing(self.p), owed.read(self.p, rid)), ([], {}))

    def test_a_pause_of_everything_is_no_failure_of_the_review(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)
        self.ccx("stop", "--all")
        self.assertIn("paused", self.pay()[0]["why"])
        self.assertEqual(owed.read(self.p, rec["run_id"])["tries"], 0)
        self.j("stop", "--lift", "--yes")
        self.assertEqual(self.pay()[0]["review"], "pass")

    def queued(self, *more):
        """One piece of the queue, in a worktree of its own: (its id, a look at it)."""
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nlate = true\nmode = "on"\n', encoding="utf-8")
        i = self.j("q", "--cwd", str(self.repo), "add", "one", "--brief", "write one.py and two.py", "--minutes", "5", "--mode",
                   "write", "--to", "codex", "--check", "python -c 1", *more)["id"]
        self.ccx("q", "--cwd", str(self.repo), "run")
        return i, lambda: wq.load(self.repo)["items"][i]

    def accept_all(self):
        return [x["id"] for x in json.loads(self.ccx("q", "--cwd", str(self.repo), "accept", "--all-ready").stdout)["accepted"]]

    def test_a_piece_of_the_queue_is_not_done_before_its_review(self):
        self.steps("codex", *[{"quota": True}] * 3)
        self.steps("claude", *[{"files": {"one.py": ONE, "two.py": TWO}}] * 3)
        self.j("q", "--cwd", str(self.repo), "add", "other", "--brief", "write one.py and two.py too", "--minutes", "5",
               "--mode", "write", "--to", "codex", "--check", "python -c 1")       # with two at once each has its worktree
        i, it = self.queued()
        self.assertEqual((it()["status"], bool(it()["worktree"])), ("unverified", True), it())
        self.assertEqual(self.accept_all(), [])
        self.quota("codex", 0.1)
        self.assertEqual({x["review"] for x in self.pay()}, {"pass"})
        self.assertEqual(it()["status"], "done")
        self.assertIn(i, self.accept_all())

    def test_a_piece_accepted_before_its_review_found_problems_does_not_go_in(self):
        self.two_places()
        self.steps("codex", *[{"quota": True}] * 3)
        self.steps("claude", *[{"files": {"one.py": ONE, "two.py": TWO}}] * 3)
        i, it = self.queued()
        self.j("q", "--cwd", str(self.repo), "done", i, "--ok", "1")
        self.assertTrue(wq.awaiting_merge(it()), it())
        self.quota("codex", 0.1)
        self.says("codex", *["issues"] * 4)
        self.pay()
        rid = it()["run"]
        self.assertEqual(self.shown(rid), "rework")
        self.assertRegex(self.ccx("q", "--cwd", str(self.repo), "ls").stdout, rf"{i} .*its later review found issues: ccx resume")
        with mock.patch.dict(os.environ, self.env, clear=True):
            rd = Reader(self.p)
            piece = ui._queue_pieces(rd, self.repo, wq.load(self.repo), {rid: self.rec(rid)}, {}, time.time())
        self.assertEqual(next(x["act"]["what"] for x in piece if x["qid"] == i), "a_late_issues")
        refused = self.ccx("q", "--cwd", str(self.repo), "accept", i)
        self.assertIn("its later review found issues", refused.stdout + refused.stderr)
        self.assertNotIn(i, self.accept_all())
        self.j("verify", rid, "--ok", "1", "--note", "seen")
        self.assertNotEqual(self.shown(rid), "rework")
        self.assertEqual([x["id"] for x in self.j("q", "--cwd", str(self.repo), "accept", i)["accepted"]], [i])

    def shown(self, rid):
        """Its state in the workbench."""
        entries = workbench.collect(Reader(self.p), self.repo, None)[1]
        return next(e.row["status"] for e in entries.values() if e.row["run_id"] == rid)

    def fixed_piece(self):
        i, it = self.queued()
        first, cost = it()["run"], it()["cost_usd"]
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass")
        self.assertIn("fixed in run ", self.pay()[0]["fix"])
        self.assertNotEqual(it()["run"], first)
        old, new = self.rec(first), self.rec(it()["run"])
        self.assertAlmostEqual(it()["cost_usd"], cost + sum(_spent(r) for r in (old, new)) - sum(
            a.get("ae_usd") or 0 for a in old["attempts"]), 5)
        fix = self.rec(it()["run"])
        self.assertEqual((fix["resumed_from"], self.pay()), (first, []))
        return i, it, fix

    def test_a_question_in_the_fix_of_a_piece_under_a_yes_goes_to_the_person(self):
        """Not to a stronger model first, which is told to finish and would guess (#2053)."""
        plan = Path(self.tmp.name) / "answers.json"
        self.env["FAKE_LIST"] = str(plan)
        plan.write_text(json.dumps({"<one>": [
            {"status": "done", "summary": "written", "write": {"one.py": ONE, "two.py": TWO}},
            {"status": "blocked", "summary": "stuck", "open_questions": ["Which currency?"]},
            {"status": "done", "summary": "guessed", "write": {"one.py": ONE + "# euro\n"}}]}), encoding="utf-8")
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nlate = true\nmode = "on"\n', encoding="utf-8")
        q = ("q", "--cwd", str(self.repo))
        i = self.j(*q, "add", "one", "--brief", "write <one>", "--mode", "write", "--to", "claude", "--check", "python -c 1")["id"]
        self.ccx(*q, "nod")
        self.quota("codex", 1.0)
        self.ccx(*q, "run")
        self.assertTrue(owed.is_owed(self.rec(wq.load(self.repo)["items"][i]["run"])))
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass")
        self.assertIn("did not fix it", self.pay()[0]["fix"])
        self.assertEqual(len(plan.with_name("answers.json.one").read_text(encoding="utf-8").splitlines()), 2)

    def test_one_yes_to_a_list_is_no_review(self):
        """`ccx q nod`: a piece nobody has reviewed yet is not done, and what waits on it does not start."""
        self.steps("codex", {"quota": True})
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}})
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nlate = true\nmode = "on"\n', encoding="utf-8")
        q = ("q", "--cwd", str(self.repo))
        one = self.j(*q, "add", "one", "--brief", "write one.py and two.py", "--mode", "write", "--to", "codex", "--check", "python -c 1")["id"]
        two = self.j(*q, "add", "two", "--brief", "look", "--mode", "read", "--to", "claude", "--dep", one)["id"]
        self.ccx(*q, "nod")

        def look():
            items = wq.load(self.repo)["items"]
            return items[one]["status"], items[two]["status"], nod.due(self.p, self.repo, load_config(self.p))
        self.ccx(*q, "run")
        self.assertEqual(look()[:2], ("unverified", "todo"))
        self.assertTrue(owed.is_owed(self.rec(wq.load(self.repo)["items"][one]["run"])))
        self.assertNotEqual(look()[2]["next"], "now")
        self.ccx(*q, "nod")                                   # said once more: still no review
        self.ccx(*q, "run")
        self.assertEqual(look()[:2], ("unverified", "todo"))
        self.assertIn(one, look()[2]["ids"])                  # it is not in the second yes, and still named
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "pass")
        self.assertEqual((look()[0], look()[2]["next"]), ("done", "now"))

    def ask_a_runner_to_stop(self, root):
        """It has not ended by then, nor noted it. The command waits for no lock of the list."""
        self.busy = stop.queue_runner(self.p, "q-" + "a" * 32, root)
        self.busy.__enter__()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch("ccx.queue._lock", side_effect=AssertionError):
            self.assertEqual(stop.stop_for_cli(self.p, "q-" + "a" * 32, 0.1)["status"], "stop_unknown")

    def test_a_stop_is_noted_however_the_runner_ends(self):
        self.j("q", "--cwd", str(self.repo), "add", "one", "--brief", "look", "--mode", "read")
        self.j("q", "--cwd", str(self.repo), "nod")
        files = lambda: len(list((self.p.state / "queue-runs").iterdir()))
        away = self.repo.with_name("away")
        for held, left in (("lock", 2), ("folder", 2), (None, 0)):       # its list cannot be written then: the request stays
            self.ask_a_runner_to_stop(self.repo)
            if held == "folder":
                self.repo.rename(away)
                self.addCleanup(lambda: away.exists() and away.rename(self.repo))
            with mock.patch("ccx.queue._lock", side_effect=PermissionError) if held == "lock" else contextlib.nullcontext():
                self.assertFalse(self.busy.__exit__(KeyboardInterrupt, KeyboardInterrupt(), None))
            if held == "folder":
                self.assertFalse(self.repo.exists())
                away.rename(self.repo)
            self.assertEqual((files(), bool(wq.load(self.repo)["meta"].get("stopped"))), (left, not held))

    def test_a_stop_is_not_lost_with_a_runner_that_was_killed(self):
        self.steps("claude", {"files": {"one.py": ONE}})
        i = self.j("q", "--cwd", str(self.repo), "add", "one", "--brief", "write one.py", "--mode", "write", "--to", "claude")["id"]
        self.j("q", "--cwd", str(self.repo), "nod")
        self.ask_a_runner_to_stop(self.repo)                             # and never comes to note it
        known = self.p.state / "queue-runs" / ("q-" + "a" * 32 + ".json")
        status = lambda: wq.load(self.repo)["items"][i]["status"]
        for alive in (True, False):                                      # through with the list, but its process is still there
            if not alive:
                self.j("q", "--cwd", str(self.repo), "nod")
                self.ask_a_runner_to_stop(self.repo)
                gone = subprocess.Popen([sys.executable, "-c", ""])
                gone.wait()
                known.write_text(json.dumps({**json.loads(known.read_text(encoding="utf-8")), "pid": gone.pid}), encoding="utf-8")
            self.ccx("q", "--cwd", str(self.repo), "run")
            self.assertEqual((status(), nod.due(self.p, self.repo, load_config(self.p))["why"], known.exists()), ("todo", "look", False), alive)
        self.j("q", "--cwd", str(self.repo), "nod")                      # the old request does not stop the new yes
        self.ccx("q", "--cwd", str(self.repo), "run")
        self.assertNotEqual(status(), "todo")

    def test_no_fix_where_the_person_said_no_more(self):
        """Its list was stopped, or a budget is used up: the problems go to the person."""
        def stopped(root):
            self.j("q", "--cwd", str(root), "add", "later", "--brief", "look", "--mode", "read")
            self.j("q", "--cwd", str(root), "nod")
            nod.stopped(root)
        def asked(root):
            """A list without a yes, and its runner is still busy when the late review comes."""
            self.ask_a_runner_to_stop(root)

        def lost(root):
            with mock.patch.dict(os.environ, self.env, clear=True):
                queuecopy.file_for(self.p, root).unlink()
        for say, now, more in (("list was stopped", stopped, ()), ("list was stopped", asked, ()), ("does not show the piece", lost, ()), ("budget of its piece", lambda root: None, ("--budget", "0.0001")),
                               ("budget of its list", lambda root: self.ccx("q", "--cwd", str(root), "budget", "0.000001"), ())):
            with self.subTest(say=say):
                self.tearDown()
                self.setUp()
                self.steps("codex", {"quota": True})
                self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}}, {"files": {"two.py": "fixed = 1\n"}})
                _, it = self.queued(*more)
                first = it()["run"]
                now(self.repo)
                self.quota("codex", 0.1)
                self.says("codex", "issues", "pass")
                self.assertIn(say, self.pay_begun()[0]["fix"])
                if now is stopped:
                    self.assertEqual(nod.due(self.p, self.repo, load_config(self.p))["why"], "look")       # not "done": one piece is not
                self.assertEqual((self.repo / "two.py").read_text(encoding="utf-8"), TWO)
                if now is not lost:
                    self.assertEqual((it()["run"], it()["status"]), (first, "unverified"))

    def test_a_stop_counts_until_the_list_is_given_out_again(self):
        self.steps("claude", {"files": {"one.py": ONE}})
        self.j("q", "--cwd", str(self.repo), "add", "one", "--brief", "write one.py", "--mode", "write", "--to", "claude")
        is_stopped = lambda: wq.load(self.repo)["meta"].get("stopped")
        with mock.patch.dict(os.environ, self.env, clear=True):
            nod.stopped(self.repo)
            self.assertTrue(is_stopped())
            nod.give(self.repo)
            self.assertFalse(is_stopped())
            nod.stopped(self.repo)
        self.ccx("q", "--cwd", str(self.repo), "run")
        self.assertTrue(is_stopped())                                    # its yes was stopped: that waits for a new one
        self.j("q", "--cwd", str(self.repo), "nod", "--off")
        self.ccx("stop", "--all")
        self.ccx("q", "--cwd", str(self.repo), "run")
        self.assertTrue(is_stopped())                                    # nothing may start: it was not given out
        self.ccx("stop", "--lift", "--yes")
        self.ccx("q", "--cwd", str(self.repo), "run")
        self.assertFalse(is_stopped())

    def test_no_fix_after_a_stop_for_a_piece_that_was_gone_on_with(self):
        """`ccx resume` of its run: the item still names the first run."""
        self.steps("codex", *[{"quota": True}] * 2)
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}}, {"files": {"two.py": TWO + "# more\n"}}, {"files": {"two.py": "fixed = 1\n"}})
        _, it = self.queued()
        self.ccx("resume", it()["run"], "go on")
        second = next(d.name for d in self.p.runs.iterdir() if self.rec(d.name).get("resumed_from") == it()["run"])
        nod.stopped(self.repo)
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass")
        self.assertIn("list was stopped", self.pay_begun(second)[0]["fix"])
        self.assertEqual((self.repo / "two.py").read_text(encoding="utf-8"), TWO + "# more\n")

    def test_no_fix_after_a_stop_of_a_list_in_a_subfolder(self):
        """Two writers at once: each has a worktree of the whole repository, which does not say where the list is."""
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "x.py").write_text("x = 1\n", encoding="utf-8")
        self.git("add", "sub")
        self.git("commit", "-q", "-m", "sub")
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nlate = true\nmode = "on"\n', encoding="utf-8")
        self.steps("codex", *[{"quota": True}] * 3)
        self.steps("claude", *[{"files": {"one.py": ONE, "two.py": TWO}}] * 2, *[{"files": {"two.py": "fixed = 1\n"}}] * 2)
        for name in ("one", "other"):
            self.j("q", "--cwd", str(sub), "add", name, "--brief", f"write one.py and two.py {name}", "--minutes", "5",
                   "--mode", "write", "--to", "codex", "--check", "python -c 1")
        self.ccx("q", "--cwd", str(sub), "run")
        run = wq.load(sub)["items"]["q1"]["run"]
        self.assertNotEqual(self.rec(run)["cwd"], str(sub))
        nod.stopped(sub)
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass")
        self.assertIn("list was stopped", self.pay_begun(run)[0]["fix"])

    def two_places(self):
        """With two pieces at once each has its worktree."""
        self.j("q", "--cwd", str(self.repo), "add", "other", "--brief", "write one.py and two.py too", "--minutes", "5",
               "--mode", "write", "--to", "codex", "--check", "python -c 1")

    def test_a_piece_whose_late_problems_were_fixed_is_done(self):
        self.steps("codex", {"quota": True})
        self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}}, {"files": {"two.py": TWO + "# fixed\n"}})
        i, it, _ = self.fixed_piece()
        self.assertEqual(it()["status"], "done")

    def test_a_piece_whose_fix_broke_off_still_says_what_was_found(self):
        self.two_places()
        self.steps("codex", *[{"quota": True}] * 2)
        self.steps("claude", *[{"files": {"one.py": ONE, "two.py": TWO}}] * 2,
                   *[{"files": {"two.py": "half = 1\n"}, "status": "blocked"}] * 2)
        i, it = self.queued()
        first = it()["run"]
        self.quota("codex", 0.1)
        self.says("codex", "issues", "issues", "issues", "issues")
        self.assertIn("did not fix it", self.pay(first)[0]["fix"])
        self.assertEqual((it()["run"], it()["status"]), (first, "unverified"))
        r = self.ccx("q", "--cwd", str(self.repo), "accept", i)
        self.assertIn("review found issues", r.stdout + r.stderr)

    def test_a_piece_in_a_worktree_goes_in_with_its_fix(self):
        self.two_places()
        self.steps("codex", *[{"quota": True}] * 2)
        self.steps("claude", *[{"files": {"one.py": ONE, "two.py": TWO}}] * 2, *[{"files": {"two.py": TWO + "# fixed\n"}}] * 2)
        i, it = self.queued()
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass", "issues", "pass")
        self.assertEqual({x["fix"][:12] for x in self.pay()}, {"fixed in run"})
        self.assertEqual((it()["status"], bool(it()["worktree"])), ("done", True))
        self.assertIn("# fixed", self.git("show", f"{it()['branch']}:two.py"))
        self.assertIn(i, self.accept_all())

    def test_the_fix_of_what_two_reviewed_for_each_other_stays_the_persons_to_take(self):
        self.two_places()
        self.steps("codex", *[{"files": {"one.py": ONE}, "quota": True}] * 2)
        self.steps("claude", *[{"files": {"two.py": TWO}}] * 2, *[{"files": {"two.py": TWO + "# fixed\n"}}] * 2)
        i, it = self.queued()
        self.assertTrue(it()["worktree"])
        self.quota("codex", 0.1)
        self.says("codex", "issues", "pass", "issues", "pass")
        self.pay()
        self.pay()                                            # when the fix waits for its own
        fix = self.rec(it()["run"])
        self.assertEqual((fix["review_round"], assessment.review_status(fix)), (1, "mutual"), (fix["review"], fix.get("review_skip")))
        self.assertEqual((it()["status"], self.accept_all()), ("unverified", []))

    def test_a_piece_two_reviewed_for_each_other_goes_in_on_the_persons_word_only(self):
        self.steps("codex", {"files": {"one.py": ONE}, "quota": True})
        self.steps("claude", {"files": {"two.py": TWO}})
        i, it = self.queued()
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        self.assertEqual((it()["status"], self.accept_all()), ("unverified", []))
        self.assertEqual([x["id"] for x in self.j("q", "--cwd", str(self.repo), "accept", i)["accepted"]], [i])

    def under_a_yes(self, *codex, claude=(), check="python -c 1", beside=False):
        """`after` waits for `one`; the person says yes to the list and it runs. -> (id of one, of after, a look at a piece). `beside`: with a
        third at once, that does the same, so each has a copy of its own."""
        (self.hub / "ccx" / "tiers.toml").write_text('[review]\nlate = true\nmode = "on"\n', encoding="utf-8")
        self.steps("codex", *codex)
        self.steps("claude", *claude)
        one, after = (self.j("q", "--cwd", str(self.repo), "add", name, "--brief", f"write {name}.py", "--minutes", "5", "--mode", "write", "--to", "codex",
                             *(("--check", check) if check else ()), *more)["id"] for name, more in (("one", ()), ("after", ("--dep", "q1"))))
        if beside:
            self.two_places()
        self.j("q", "--cwd", str(self.repo), "nod")
        self.run_list()
        return one, after, lambda i: wq.load(self.repo)["items"][i]

    def run_list(self, *args):
        return self.ccx("q", "--cwd", str(self.repo), "run", *args).stdout

    def line(self, i):
        return next(x for x in self.ccx("q", "--cwd", str(self.repo), "ls").stdout.splitlines() if x.startswith(f"{i} "))

    HALVES = ({"files": {"one.py": ONE}, "quota": True}, {"files": {"three.py": "three = 3\n"}})
    BOTH = (HALVES[0], *HALVES)

    def test_under_a_yes_a_piece_two_reviewed_for_each_other_is_done_and_the_next_goes_on_from_it(self):
        one, after, it = self.under_a_yes(*self.BOTH, claude=[{"files": {"two.py": TWO}}] * 2, beside=True)
        self.assertEqual((it(one)["status"], it(after)["status"]), ("unverified", "todo"))
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        self.assertEqual({(x["who"], "def two" in x["prompt"]) for x in self.reviews()}, {("claude", False), ("codex", True)})     # none its own
        self.assertEqual(it(one)["status"], "done")
        self.assertIn(assessment.EACH_OTHER, self.line(one))
        out = self.run_list()
        self.assertEqual((it(after)["status"], [b["id"] for b in it(after)["built_on"]]), ("done", [one]), out)
        self.assertFalse((self.repo / "one.py").exists())                   # nothing lands by itself
        got = json.loads(self.ccx("q", "--cwd", str(self.repo), "accept", "--all-ready").stdout)["accepted"]
        self.assertEqual({x["id"]: x.get("reviewed") for x in got}, {one: assessment.EACH_OTHER, after: None, "q3": assessment.EACH_OTHER})
        self.assertTrue(all((self.repo / f).exists() for f in ("one.py", "two.py", "three.py")))

    def test_not_when_the_yes_was_taken_back_stopped_or_each_is_to_be_accepted_first_or_nothing_checked_it(self):
        def gate():
            wq.set_meta(self.repo, "nod", lambda q: {**q["meta"]["nod"], "gate": True})
        for name, change, check in (("back", lambda: nod.end(self.repo), "python -c 1"), ("stopped", lambda: nod.stopped(self.repo), "python -c 1"),
                                    ("gate", gate, "python -c 1"), ("another brief", lambda: wq.update(self.repo, "q1", brief="another"), "python -c 1"),
                                    ("no check", lambda: None, None)):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                one, after, it = self.under_a_yes(*self.HALVES, claude=({"files": {"two.py": TWO}},), check=check)
                change()
                self.quota("codex", 0.1)
                self.assertEqual((self.pay_begun if name == "stopped" else self.pay)()[0]["review"], "reviewed by each other")
                self.assertEqual((it(one)["status"], self.accept_all()), ("unverified", []))
                self.assertIn(assessment.EACH_OTHER, self.line(one))

    def test_under_a_yes_a_fix_counts_once_it_was_reviewed_too(self):
        for beside in (True, False):                                   # in a copy: the fix is reviewed alone. In the folder: the whole anew
            for says, done in ((("issues", "pass"), "done"), (("issues", "issues"), "unverified")):
                with self.subTest(beside=beside, says=says):
                    self.tearDown()
                    self.setUp()
                    n = 1 + beside
                    one, _, it = self.under_a_yes(*[self.HALVES[0]] * n, claude=[{"files": {"two.py": TWO}}] * n + [{"files": {"two.py": TWO + "# fixed\n"}}] * n,
                                                  beside=beside)
                    first = it(one)["run"]
                    self.quota("codex", 0.1)
                    self.says("codex", *says * n)
                    self.pay()
                    if beside or done == "done":
                        self.assertNotEqual(it(one)["run"], first)
                    if not beside:
                        self.assertEqual(it(one)["status"], "unverified")            # nobody saw the fix yet
                        self.pay()
                    rec = self.rec(it(one)["run"])
                    self.assertEqual(it(one)["status"], done, rec["review"])
                    if done == "done":
                        self.assertEqual([(x["wrote"], x["by"].split(":")[0], x["verdict"], x.get("fixed_in")) for x in rec["review"]["parts"]],
                                         [("codex", "claude", "pass", None), ("claude", "codex", "issues", rec["run_id"]), ("claude", "codex", "pass", None)]
                                         if beside else [("codex", "claude", "pass", None), ("claude", "codex", "pass", None)])
                        self.assertEqual(self.accept_all(), [one, "q3"] if beside else [])

    def test_the_parts_of_a_fix_are_named_only_when_all_are_known(self):
        first = {"mutual": True, "verdict": "issues", "all_of_it": True, "parts": [{"wrote": "codex", "by": "claude:x", "verdict": "issues", "run_id": "a"}]}
        rec = {"run_id": "f", "written": [{"agent": "claude", "vendor": "anthropic"}]}
        passed = {"verdict": "pass", "by": "codex:x", "run_id": "b"}
        both = {"verdict": "pass", "mutual": True, "independent": False, "parts": [
            {"wrote": "claude", "by": "codex:x", "verdict": "pass", "run_id": "c"}, {"wrote": "codex", "by": "claude:x", "verdict": "pass", "run_id": "d"}]}

        def runs(rec, first, review):
            return [x["run_id"] for x in latereview._parts_with_fix(rec, first, review)]
        self.assertEqual((runs(rec, first, passed), runs(rec, first, both)), (["a", "b"], ["a", "c", "d"]))
        merged = {**both, "parts": latereview._parts_with_fix(rec, first, both)}
        self.assertEqual(runs(rec, first, merged), ["a", "c", "d"])                     # not twice
        for name, args in (("own vendor", (rec, first, {**passed, "independent": False})), ("not all seen", (rec, first, {**passed, "status": "partial"})),
                           ("no writer", ({"run_id": "f"}, first, passed)), ("first not all seen", (rec, {**first, "status": "partial"}, passed)),
                           ("an older record", (rec, {"mutual": True, "verdict": "issues"}, passed)), ("fix has no parts", (rec, first, {**both, "parts": None})),
                           ("work before it", (rec, {**first, "all_of_it": None}, passed)), ("its reviewer wrote the fix", ({**rec, "review_void": "x"}, first, passed))):
            self.assertEqual(runs(*args), [], name)
        for damaged in ({"written": ["x"]}, {"written": 3}):           # it stays one by each other, never an independent one
            got = latereview._as_the_whole(self.p, {**rec, **damaged, "first_review": first}, passed)
            self.assertEqual((assessment.review_status({"review": got}), assessment.each_by_another({"review": got})), ("mutual", False))

    def test_which_reviews_by_each_other_count(self):
        def part(wrote="codex", by="claude:x", **kw):
            return {"wrote": wrote, "by": by, "verdict": "pass", "run_id": "r", **kw}

        def counts(*parts, rec=(), **review):
            return assessment.each_by_another({"review": {"verdict": "pass", "mutual": True, "independent": False, "all_of_it": True, "parts": list(parts),
                                                          **review}, **dict(rec)})
        good = part(), part("claude", "codex:x")
        self.assertTrue(counts(*good) and counts(part()) and counts(part(verdict="issues", fixed_in="f"), part("claude", "codex:x")))
        for name, got in {"its own half": counts(part(), part("claude")), "problems left": counts(part(verdict="issues"), good[1]), "no parts": counts(), "more before it": counts(*good, all_of_it=None),
                          "not all seen": counts(*good, status="partial"), "found something": counts(*good, issues=["x"]), "unclear": counts(part(verdict="unclear")),
                          "work before it": counts(*good, rec={"files_before": {"files": ["a.py"]}}), "not known": counts(*good, rec={"files_before_error": "x"}),
                          "damaged": counts(None, "x", 3), "who": counts(part(by=None)), "one company": counts(*good, mutual=False)}.items():
            self.assertFalse(got, name)
        self.assertFalse(any(map(assessment.each_by_another, (None, {}, {"review": None}, {"review": {"verdict": "pass", "independent": True}}))))

    def committed_there(self, i):
        """What ccx did after each run of a piece up to 0.6, and still does when it does not know yet that it goes on: a commit in its copy."""
        self.assertTrue(lanes.commit_block(self.rec(wq.load(self.repo)["items"][i]["run"])))

    def begun(self, *codex, claude=(), commit=False):
        """A piece in a copy of its own that every company left in the middle, with zero.py there; then those are back and it goes on."""
        started = {"files": {"zero.py": "zero = 0\n"}, "quota": True}
        one, after, it = self.under_a_yes(started, started, *[{"files": {"one.py": ONE}, **x} for x in codex or ({}, {})],
                                          claude=[{"quota": True}] * 2 + [*claude], beside=True)
        self.assertEqual((it(one)["status"], (Path(it(one)["worktree"]) / "zero.py").exists()), ("todo", True))
        for i in (one, "q3") if commit else ():
            self.committed_there(i)
        return one, after, it

    def test_a_piece_that_met_a_limit_is_reviewed_as_a_whole_once_it_went_on(self):
        """ccx commits it only when it does not go on by itself: then the review begins where the piece began."""
        one, after, it = self.begun(claude=[{"files": {"two.py": TWO}, "quota": True}] * 2)
        first, where, base = it(one)["run"], Path(it(one)["worktree"]), self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.git("-C", str(where), "log", "--format=%ae", f"{base}..HEAD").strip(), "")
        self.quota("codex", 0.1)
        self.quota("claude", 0.1)
        self.run_list()
        self.assertEqual((self.rec(it(one)["run"])["resumed_from"], Path(it(one)["worktree"])), (first, where))
        self.quota("claude", 0.1)
        self.pay()
        rec = self.rec(it(one)["run"])
        self.assertTrue(any("+zero" in x["prompt"] for x in self.reviews()))
        self.assertEqual((it(one)["status"], rec["files_before"]), ("done", {}), rec["review"])
        self.assertEqual(self.git("-C", str(where), "log", "--format=%ae", f"{base}..HEAD").strip(), "ccx@localhost")
        self.assertIn(one, self.accept_all())
        self.assertTrue((self.repo / "zero.py").exists())

    def test_under_a_yes_what_an_earlier_run_of_the_piece_left_has_to_be_reviewed_too(self):
        """Where ccx did commit in between, the review of the next run does not see what the first wrote."""
        one, after, it = self.begun(claude=[{"files": {"two.py": TWO}, "quota": True}] * 2, commit=True)
        first = it(one)["run"]
        self.quota("codex", 0.1)
        self.quota("claude", 0.1)
        self.run_list()
        self.assertNotEqual(it(one)["run"], first)
        self.quota("claude", 0.1)
        self.pay()
        rec = self.rec(it(one)["run"])
        self.assertEqual((assessment.review_status(rec), [x["wrote"] for x in rec["review"]["parts"]]), ("mutual", ["claude", "codex"]))
        self.assertFalse(any("+zero" in x["prompt"] for x in self.reviews()))
        self.assertNotIn("all_of_it", rec["review"])
        self.assertEqual((it(one)["status"], self.accept_all()), ("unverified", []))
        self.assertNotIn(assessment.EACH_OTHER, self.line(one))
        self.run_list()
        self.assertEqual(it(after)["status"], "todo")

    def test_a_pass_of_the_last_part_alone_is_no_review_of_the_piece(self):
        """One company did all that came after a commit of ccx, or after somebody was at the copy, and another passed that."""
        def committed(rec, where):
            self.assertTrue(lanes.commit_block(rec))

        def as_somebody_else(rec, where):
            with mock.patch.dict(os.environ, {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid"}):
                committed(rec, where)

        def cut_off(rec, where):                # its ccx was gone: how it left the files was never written down
            undo = self.p.runs / rec["run_id"] / "undo.json"
            undo.write_text(json.dumps({k: v for k, v in json.loads(undo.read_text(encoding="utf-8")).items() if k != "after"}), encoding="utf-8")
            committed(rec, where)

        def touched(rec, where):
            (where / "note.txt").write_text("somebody looked\n", encoding="utf-8")
        for between, late in ((committed, False), (committed, True), (as_somebody_else, False), (cut_off, False), (touched, False), (touched, True)):
            with self.subTest(between=between.__name__, late=late):
                self.tearDown()
                self.setUp()
                one, after, it = self.begun(claude=[{"files": {"two.py": TWO}}] * 2)
                first = it(one)["run"]
                for i in (one, "q3"):
                    between(self.rec(it(i)["run"]), Path(it(i)["worktree"]))
                self.quota("claude", 0.1)
                if not late:
                    self.quota("codex", 0.1)
                self.run_list()
                if late:
                    self.assertEqual(it(one)["status"], "unverified")
                    self.quota("codex", 0.1)
                    self.pay()
                rec = self.rec(it(one)["run"])
                self.assertEqual((rec["review"]["verdict"], assessment.review_status(rec)), ("pass", "part"), rec["review"])
                self.assertEqual((rec["files_before"]["run"], rec["files_before"]["files"]), (first, ["zero.py"]))
                self.assertEqual((it(one)["status"], self.accept_all()), ("unverified", []))
                self.assertIn(f"nobody reviewed what run {first} changed before: zero.py", self.line(one))
                self.run_list()
                self.assertEqual(it(after)["status"], "todo")
                got = json.loads(self.ccx("q", "--cwd", str(self.repo), "accept", one).stdout)["accepted"]       # the person's word takes it
                self.assertIn("nobody reviewed what run", got[0]["not_reviewed"])
                self.assertTrue((self.repo / "zero.py").exists())

    def test_a_piece_that_asked_goes_on_uncommitted_under_a_yes_and_its_first_half_is_named_without_one(self):
        """Without a yes a piece that is not finished ends there and ccx commits it; what is done after that is reviewed alone."""
        for yes in (True, False):
            with self.subTest(yes=yes):
                self.tearDown()
                self.setUp()
                half, rest = {"files": {"zero.py": "zero = 0\n"}, "status": "partial"}, {"files": {"one.py": ONE}}      # the fake asks for X then
                j = self.j
                with mock.patch.object(self, "j", side_effect=lambda *a, **kw: None if a[-1] == "nod" and not yes else j(*a, **kw)):
                    self.quota("claude", 1.0)
                    one, _, it = self.under_a_yes(half, half, rest, rest, beside=True)
                first, where = it(one)["run"], Path(it(one)["worktree"])
                self.assertEqual((it(one)["status"], self.git("-C", str(where), "status", "--porcelain") != ""), ("todo", True) if yes else ("blocked", False))
                self.quota("claude", 0.1)
                self.quota("codex", 0.1)
                if yes:
                    for i in (one, "q3"):
                        self.j("q", "--cwd", str(self.repo), "decide", f"{i}.1", "--answer", "X")
                    self.run_list()
                    self.assertEqual((it(one)["status"], Path(it(one)["worktree"]), self.rec(it(one)["run"])["files_before"]), ("done", where, {}))
                    self.assertTrue(any("+zero" in x["prompt"] and "+def one" in x["prompt"] for x in self.reviews()))
                    self.assertIn(one, self.accept_all())
                else:
                    out = json.loads(self.ccx("resume", first, "do the rest").stdout)
                    self.assertEqual((out["assessment"]["review"], out["files_before"]["files"]), ("part", ["zero.py"]))
                    self.assertEqual(self.accept_all(), [])

    def test_a_half_that_is_left_behind_is_on_its_branch(self):
        """It does not go on in its copy after all: what ccx had not committed for that is committed before it begins anew, or is given up."""
        for given_up, touched in ((False, False), (True, False), (False, True)):
            with self.subTest(given_up=given_up, touched=touched):
                self.tearDown()
                self.setUp()
                one, _, it = self.begun(claude=[{"files": {"two.py": TWO}}] * 2)
                where = Path(it(one)["worktree"])
                self.assertNotEqual(self.git("-C", str(where), "status", "--porcelain"), "")
                if touched:
                    (where / "note.txt").write_text("mine\n", encoding="utf-8")
                self.quota("codex", 0.1)
                self.quota("claude", 0.1)
                if given_up:
                    wq.update(self.repo, one, failures=2)
                    with mock.patch.object(workqueue, "run", side_effect=OSError("refused")), mock.patch.dict(os.environ, self.env):
                        workqueue._one(it(one), self.repo, "claude", self.p, load_config(self.p))
                    self.assertEqual((it(one)["status"], Path(it(one)["worktree"])), ("failed", where))
                else:
                    wq.update(self.repo, one, resume=False)
                    self.run_list()
                    self.assertNotEqual(Path(it(one)["worktree"]), where)
                self.assertEqual(self.git("-C", str(where), "status", "--porcelain") == "", not touched)         # not what somebody else has there
                self.assertEqual("zero.py" in self.git("-C", str(where), "show", "--stat", "HEAD"), not touched)

    def test_what_a_review_saw_before_is_not_held_against_the_next_run(self):
        """Also one that found problems saw the work. After ccx's commit, or after somebody was at the copy, the rest is all that was left."""
        for seen, commit, want in (("pass", True, "passed"), ("issues", True, "passed"), ("pass", False, "part"), (None, True, "part")):
            with self.subTest(seen=seen, commit=commit):
                self.tearDown()
                self.setUp()
                one, _, it = self.begun(claude=[{"files": {"two.py": TWO}}] * 2, commit=commit)
                first = self.rec(it(one)["run"])
                if seen:
                    ledger.write_record(self.p.runs / first["run_id"], {**first, "review": {"verdict": seen, "by": "claude:x", "independent": True}})
                if not commit:
                    (Path(it(one)["worktree"]) / "note.txt").write_text("somebody looked\n", encoding="utf-8")
                self.quota("codex", 0.1)
                self.quota("claude", 0.1)
                self.run_list()
                rec = self.rec(it(one)["run"])
                self.assertEqual((assessment.review_status({**rec, "open_before": None}), rec["review"]["verdict"]), (want, "pass"), rec["files_before"])
                if seen == "pass":
                    self.assertEqual((it(one)["status"], "nobody reviewed" in self.line(one), one in self.accept_all()), ("done", False, True))

    def test_what_ccx_committed_only_after_the_next_run_is_still_named(self):
        """Somebody committed a file of their own in the copy in between: that is no word for what the AI had left there."""
        one, _, it = self.begun(claude=[{"files": {"two.py": TWO}}] * 2 + [{"files": {"three.py": "three = 3\n"}}])
        first, where = it(one)["run"], Path(it(one)["worktree"])
        (where / "note.txt").write_text("mine\n", encoding="utf-8")
        for args in (("add", "note.txt"), ("commit", "-q", "-m", "mine")):
            self.git("-C", str(where), *args)
        self.quota("codex", 0.1)
        self.quota("claude", 0.1)
        self.run_list()
        second = it(one)["run"]
        self.assertEqual((it(one)["status"], self.git("-C", str(where), "log", "-1", "--format=%ae").strip()), ("unverified", "ccx@localhost"))
        out = json.loads(self.ccx("resume", second, "do a little more").stdout)
        self.assertEqual((out["assessment"]["review"], out["files_before"]["run"], out["files_before"]["files"]), ("part", first, ["zero.py"]), out)

    def test_under_a_yes_what_a_try_before_left_in_the_folder_has_to_be_reviewed_too(self):
        """A piece that is begun anew: in the project folder what the last try wrote is still there, a new copy is without it."""
        started = {"files": {"zero.py": "zero = 0\n"}, "quota": True}
        for beside in (False, True):
            with self.subTest(beside=beside):
                self.tearDown()
                self.setUp()
                n = 1 + beside
                one, _, it = self.under_a_yes(*[started] * n, *[self.HALVES[0]] * n, claude=[{"quota": True}] * n + [{"files": {"two.py": TWO}}] * n, beside=beside)
                self.assertEqual(it(one)["status"], "todo")
                for i in (one, "q3")[:n]:                                   # as when that one left no conversation to go on in
                    wq.update(self.repo, i, resume=False)
                self.quota("codex", 0.1)
                self.quota("claude", 0.1)
                self.run_list()
                rec = self.rec(it(one)["run"])
                self.assertEqual((len(rec["written"]), rec.get("resumed_from"), bool((rec["route"] or {}).get("again_of"))), (2, None, True), it(one))
                self.assertEqual((Path(rec["cwd"]) / "zero.py").exists(), not beside)
                self.quota("codex", 0.1)
                self.pay()
                self.assertEqual(it(one)["status"], "done" if beside else "unverified", self.rec(it(one)["run"])["review"])

    def test_whether_all_that_the_runs_before_did_was_reviewed(self):
        good = {"verdict": "pass", "independent": True}
        each = {"verdict": "pass", "mutual": True, "independent": False, "all_of_it": True, "parts": [{"wrote": "codex", "by": "claude:x", "verdict": "pass", "run_id": "r"}]}
        names = [f"2026010{n}-000000-aaaa" for n in range(1, 5)]

        def seen(*runs):
            """`runs`: the oldest first, each (does it go on from exactly what the one before left?, what its record says)."""
            shutil.rmtree(self.p.runs, ignore_errors=True)
            first = None
            for i, (joined, rec) in enumerate(runs):
                (self.p.runs / names[i]).mkdir(parents=True)
                first = first if joined else names[i]
                ledger.write_record(self.p.runs / names[i], {"run_id": names[i], "mode": "write", "state": "finished", "ok": True, "kind": "ok", "result": {"status": "done"},
                                                             "attempts": [{"agent": "codex"}], "resumed_from": names[i - 1] if i else None, "ts": i, **rec})
                (self.p.runs / names[i] / "undo.json").write_text(json.dumps({"tree": "t", **({"chain_from": first} if joined else {})}), encoding="utf-8")
            return latereview._all_of_it(self.p, self.rec(names[len(runs) - 1]))
        nobody, now = (False, {}), (False, {"review": each})
        for name, runs, want in (
                ("alone", [now], True), ("one that nobody reviewed, in this review", [nobody, (True, {})], True), ("and not in it", [nobody, now], False),
                ("reviewed", [(False, {"review": good}), now], True), ("by its own vendor", [(False, {"review": {**good, "independent": False}}), now], False),
                ("problems", [(False, {"review": {"verdict": "issues"}}), now], False), ("each other", [(False, {"review": each}), now], True),
                ("each other, not all", [(False, {"review": {**each, "all_of_it": None}}), now], False), ("accepted", [(False, {"verdict": {"ok": True}}), now], True),
                ("turned down", [(False, {"review": good, "verdict": {"ok": False}}), now], False), ("only looked", [(False, {"mode": "read"}), now], True),
                ("further back", [nobody, (False, {"review": good}), now], False), ("further back, in that review", [nobody, (True, {"review": good}), now], True),
                ("further back, all reviewed", [(False, {"review": good}), (False, {"mode": "read"}), (True, {})], True)):
            self.assertEqual(seen(*runs), want, name)
        said = self.p.runs / names[0]
        for name, anew, before, want in (("begun anew here", {}, {}, False), ("in a new copy", {"cwd": "/copy"}, {}, True), ("it had changed nothing", {}, {"no_changes": True}, True)):
            seen((False, {"cwd": "/here", **before}), (False, {"review": each, "cwd": "/here", "resumed_from": None, "route": {"again_of": names[0]}, **anew}))
            self.assertEqual(latereview._all_of_it(self.p, self.rec(names[1])), want, name)
        seen(nobody, now)
        shutil.rmtree(said)
        self.assertFalse(latereview._all_of_it(self.p, self.rec(names[1])))        # its record is gone

    def test_what_was_done_before_the_yes_was_taken_back_stays_done(self):
        for beside in (True, False):
            with self.subTest(beside=beside):
                self.tearDown()
                self.setUp()
                one, after, it = self.under_a_yes(*(self.BOTH if beside else self.HALVES), claude=[{"files": {"two.py": TWO}}] * (1 + beside), beside=beside)
                self.quota("codex", 0.1)
                self.pay()
                self.j("q", "--cwd", str(self.repo), "nod", "--off")
                self.run_list()
                self.assertEqual(it(one)["status"], "done")
                self.assertEqual(it(after)["status"], "todo" if beside else "done")      # in the project folder it is there already
                self.assertEqual(self.accept_all(), [one, "q3"] if beside else [])

    def test_a_restart_that_finds_the_piece_reviewed_already_writes_it_down_as_done(self):
        one, after, it = self.under_a_yes(*self.HALVES, claude=({"files": {"two.py": TWO}},))
        run = it(one)["run"]
        self.quota("codex", 0.1)
        self.pay()
        for yes in (True, False):
            wq.update(self.repo, one, status="doing", live=run)
            if not yes:
                nod.end(self.repo)
            out = self.ccx("q", "--cwd", str(self.repo), "resume").stdout
            self.assertEqual(it(one)["status"], "done" if yes else "unverified", out)

    def paying(self):
        return subprocess.Popen([sys.executable, str(self.ccx_entrypoint), "owed", "--run"], env=self.env,
                                stdout=subprocess.PIPE, text=True, cwd=self.repo)

    def test_stopping_the_fix_does_not_say_the_files_are_as_they_were(self):
        _, rec = self.one_vendor(more=({"files": {"two.py": "half = 1\n"}, "hang": True},))
        self.quota("codex", 0.1)
        self.says("codex", "issues")
        paying = self.paying()
        try:
            end = time.monotonic() + 40
            while "half" not in (self.repo / "two.py").read_text(encoding="utf-8") and time.monotonic() < end:
                time.sleep(0.1)
            out = self.j("stop", rec["run_id"])
            said = json.loads(paying.communicate(timeout=30)[0])["reviewed"][0]
        finally:
            paying.kill()
            paying.wait()
            paying.stdout.close()
        self.assertEqual((out["stopped"], out["followed_from"]), (True, rec["run_id"]))
        self.assertNotIn("as it was", out["why"])
        self.assertEqual(said["fix"], f"run {out['run_id']} did not fix it")

    def fix_after(self, *says, steps, args=("--no-worktree",), first=None):
        """A late review finds problems and the agent has its round of fixes: that run."""
        self.quota("codex", 1.0)
        _, rec = self.one_vendor(more=steps, args=args)
        if first:
            first(rec)
        self.quota("codex", 0.1)
        self.says("codex", "issues", *says)
        self.pay(rec["run_id"])
        return next(r for r in map(self.rec, os.listdir(self.p.runs)) if r.get("review_of") == rec["run_id"])

    def unfinished(self):
        return [u["id"] for u in closing.preview(self.repo, self.p)["unfinished"] if u["kind"] == "run"]

    def test_a_fix_that_did_not_succeed_leaves_the_project_unfinished(self):
        half = {"files": {"two.py": "half = 1\n"}}
        check = """python -c "assert 'half' not in open('two.py').read()" """.strip()
        for how, steps, says, args, answer in (
                ("quota", [{**half, "quota": True}], (), (), ("--ok", "0")),
                ("the review says no again", [half], ("issues",), (), ("--dismiss",)),
                ("the check fails", [half], (), ("--check", check), ("--ok", "1")),
                ("blocked", [{**half, "status": "blocked"}] * 2, (), (), ("--ok", "1"))):        # it is asked twice
            with self.subTest(how):
                fix = self.fix_after(*says, steps=steps, args=("--no-worktree", *args))
                self.assertEqual(self.unfinished(), [fix["run_id"]])
                self.j("verify", fix["run_id"], *answer)
                self.assertEqual(self.unfinished(), [])

    def test_a_fix_that_succeeded_is_not_named(self):
        self.fix_after(steps=[{"files": {"two.py": TWO + "# fixed\n"}}])
        self.assertEqual(self.unfinished(), [])

    def test_merged_before_its_review_and_the_fix_changed_nothing_the_worktree_stays(self):
        def merge(rec):
            at = ["git", "-C", rec["cwd"]]
            subprocess.run([*at, "add", "one.py", "two.py"], check=True)
            subprocess.run([*at, "commit", "-qm", "by hand"], check=True)
            self.git("update-ref", "refs/heads/main", subprocess.check_output([*at, "rev-parse", "HEAD"], text=True).strip())
        fix = self.fix_after(steps=[{}], args=("--worktree",), first=merge)
        self.assertEqual(fix["kind"], "no_changes")
        self.assertEqual(self.unfinished(), [fix["run_id"]])
        kept = guardrails.prune_project(self.repo, self.p, apply=True, prune_worktrees=True,
                                        leave=closing.needed(self.repo, self.p)[0])["worktrees"]["kept"]
        self.assertEqual([x["reason"] for x in kept], ["unfinished"])

    def test_stopping_the_review_leaves_the_work_as_it_is(self):
        self.there("gemini")
        self.quota("gemini", 1.0)
        _, rec = self.one_vendor()
        rid = rec["run_id"]
        for agent in ("codex", "gemini"):
            self.quota(agent, 0.1)
            self.says(agent, "hang")
        paying = self.paying()
        try:
            end = time.monotonic() + 40
            while not self.reviews() and time.monotonic() < end:
                time.sleep(0.1)
            self.assertIs(self.j("owed")["not_reviewed_yet"][0]["being_reviewed"], True)
            self.assertEqual(Jobs._state(self.rec(rid), False), "not reviewed yet")
            self.assertIs(self.j("stop", rid)["stopped"], True)
            said = json.loads(paying.communicate(timeout=30)[0])["reviewed"][0]
        finally:
            paying.kill()
            paying.wait()
            paying.stdout.close()
        self.assertIn("its review was stopped", said["why"])
        now = self.rec(rid)
        self.assertTrue(owed.is_owed(now))
        self.assertEqual((now["state"], now["kind"], len(self.reviews())), (rec["state"], rec["kind"], 1))   # and no other one
        self.assertFalse((self.p.runs / rid / "stop.request").exists())
        self.assertFalse(owed.being_made(self.p, rid))
        self.j("owed", "--due")                              # not by itself again
        self.assertEqual(len(self.reviews()), 1)
        self.assertEqual(self.pay()[0]["review"], "pass")

    def test_the_background_look(self):
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)
        self.env.pop(latereview.OFF)
        self.j("owed")                                       # looking starts nothing
        self.assertEqual(self.reviews(), [])
        self.ccx("agents")
        end = time.monotonic() + 60
        while owed.ids(self.p) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual(self.rec(rec["run_id"])["review"]["verdict"], "pass")
        self.assertEqual(len(self.reviews()), 1)


    def test_the_background_look_is_no_part_of_the_job_beside_it(self):
        """The command that asked for it goes on with work of its own: here this process."""
        _, rec = self.one_vendor()
        self.quota("codex", 0.1)
        rid = time.strftime("%Y%m%d-%H%M%S-long")
        (self.p.runs / rid).mkdir()
        me = {"pid": os.getpid(), "start": runners.proc_start(os.getpid()), "host": socket.gethostname(), "clock": runners.clock_base()}
        (self.p.runs / rid / "run.json").write_text(json.dumps({
            "run_id": rid, "state": "running", "host": me["host"], "started_by": me, "ccx_pid": me["pid"], "ccx_start": me["start"],
            "cwd": self.tmp.name, "ts": time.time()}), encoding="utf-8")
        env = {k: v for k, v in self.env.items() if k != latereview.OFF}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(latereview.kick(self.p))
        end = time.monotonic() + 60
        while owed.ids(self.p) and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual(self.rec(rec["run_id"])["review"]["verdict"], "pass", self.rec(rec["run_id"])["review"])
        with mock.patch.dict(os.environ, {**env, nested.CHECK: str(self.p.hub)}, clear=True):          # a check asks for none
            self.assertTrue(latereview.agent_around(self.p))


def test_no_demo_starts_a_real_review(tmp_path, monkeypatch):
    """A demo promises that nothing real is touched: a review that is owed waits for the next ordinary command."""
    from ccx import cli, demo, ui
    from ccx.config import Paths
    kicked = []
    monkeypatch.setattr("ccx.latereview.kick", lambda p: kicked.append(p))
    monkeypatch.setattr("ccx.owed.ids", lambda p: ["r1"])
    for args in (["demo"], ["ui", "--demo"], ["ui", "--chat", "--demo"]):
        assert cli._with_late_reviews(cli.parse(args), lambda: 0) == 0 and kicked == [], args
    assert cli._with_late_reviews(cli.parse(["ui", "--chat"]), lambda: 0) == 0 and len(kicked) == 2
    kicked.clear()
    # the page looks again every half a minute while it is open
    clock = [1_000_000.0]
    monkeypatch.setattr("ccx.ui.time.time", lambda: clock[0])

    def watched(p, **kw):
        srv, turns = ui.UI(p, idle_s=30, **kw), iter([5] * 9)
        srv.httpd.server_close()
        srv.beat(clock[0])

        def wait(_):
            clock[0] += next(turns, 15)                         # then nobody looks at it any more
            srv.beat(clock[0]) if turns.__length_hint__() else None
            return False
        srv._done, srv.httpd.shutdown = mock.Mock(wait=wait), lambda: None
        srv._watch()
        return len(kicked)
    p = Paths(tmp_path / "hub")
    assert watched(p, chat=True, made_up=True) == 0 and watched(demo.build(tmp_path / "demo")) == 0
    assert watched(p, chat=True) >= 1


class TestTwoCompaniesWroteIt(Late):
    def bring_back(self, *agents):
        time.sleep(0.01)
        for agent in agents:
            self.quota(agent, 0.1)

    def test_a_third_one_with_quota_reviews_the_whole(self):
        self.there("gemini")
        _, rec = self.two_vendors()
        self.assertEqual([x["who"] for x in self.reviews()], ["gemini"])
        self.assertIn("def one", self.reviews()[0]["prompt"])
        self.assertIn("def two", self.reviews()[0]["prompt"])
        self.assertEqual(assessment.review_status(rec), "passed")

    def test_two_legs_of_one_job_are_reviewed_once_as_one(self):
        self.says("codex", "pass")
        self.steps("claude", {"files": {"one.py": ONE}})
        self.quota("codex", 1.0)
        first = self.write(to="claude")[1]
        self.assertTrue(owed.is_owed(first), first["review"])
        self.steps("codex", {"files": {"two.py": TWO}})
        self.quota("codex", 0.1)
        self.quota("claude", 1.0)
        out = self.j("run", "--after", first["run_id"], "--to", "codex", "--review", "on", "write two.py")
        second = self.rec(out["run_id"])
        self.assertEqual((second["went_on_from"]["run"], owed.is_owed(second)), (first["run_id"], True), second["review"])
        self.quota("claude", 0.1)
        got = [*self.pay(), *self.pay()]                                 # the first is told by the review of the second
        self.assertEqual({x["run_id"]: x["review"] for x in got},
                         {r["run_id"]: "reviewed by each other" for r in (first, second)}, got)
        self.assertEqual(sorted(x["who"] for x in self.reviews()), ["claude", "codex"])      # each part once

    def test_a_leg_that_was_reviewed_at_once_does_not_hide_who_wrote_it(self):
        for between in (None, "read"):
            with self.subTest(between):
                for f in ("one.py", "two.py"):
                    (self.repo / f).unlink(missing_ok=True)
                self.quota("codex", 0.1)
                self.quota("claude", 0.1)
                self.says("codex", "pass")
                self.steps("claude", {"files": {"one.py": ONE}}, {})
                first = last = self.write("--new", to="claude")[1]
                self.assertEqual(first["review"]["verdict"], "pass")
                self.assertEqual([x["agent"] for x in first["written"]], ["claude"])
                if between:                                              # one that only looked has no part in it
                    last = self.rec(self.j("run", "--after", first["run_id"], "--to", "claude", "--mode", "read", "look")["run_id"])
                self.steps("codex", {"files": {"two.py": TWO}})
                self.quota("claude", 1.0)
                second = self.rec(self.j("run", "--after", last["run_id"], "--to", "codex", "--mode", "write", "--review", "on",
                                         "write two.py")["run_id"])
                self.assertTrue(owed.is_owed(second), second["review"])
                self.assertEqual([(x["agent"], x["from"] is None) for x in second["written"]], [("claude", True), ("codex", False)])
                self.quota("claude", 0.1)
                self.assertEqual(self.pay(), [{"run_id": second["run_id"], "review": "reviewed by each other"}])

    def test_the_run_before_is_found_past_one_that_only_read(self):
        def run(rid, before=None, mode="write", **kw):
            (self.p.runs / rid).mkdir(parents=True)
            ledger.write_record(self.p.runs / rid, {"run_id": rid, "mode": mode, "resumed_from": before, **kw})
            (self.p.runs / rid / "undo.json").write_text(json.dumps({"chain_from": "a"} if before else {}), encoding="utf-8")
        a, b, c = (f"20260101-00000{i}-aaaa" for i in range(3))
        run(a)
        run(b, a, "read")
        self.assertIsNone(latereview._went_on(self.p, a, whole=True))
        run(c, b)
        self.assertEqual(latereview._went_on(self.p, a, whole=True)["run_id"], c)

    def on_top_of(self, cut_off=False, edit=True):
        """What Codex's run goes on from: Claude's, reviewed at once; then somebody else edits its new file."""
        for f in ("one.py", "two.py"):
            (self.repo / f).unlink(missing_ok=True)
        self.quota("codex", 0.1)
        self.quota("claude", 0.1)
        self.says("codex", "pass")
        self.steps("claude", {"files": {"one.py": ONE}})
        first = self.write("--new", to="claude")[1]
        if cut_off:                                                      # as `recover` closes a run whose process is gone
            run = self.p.runs / first["run_id"]
            for name, keys in (("undo.json", ("after",)), ("run.json", ("written", "written_end"))):
                kept = json.loads((run / name).read_text(encoding="utf-8"))
                (run / name).write_text(json.dumps({k: v for k, v in kept.items() if k not in keys}), encoding="utf-8")
        if edit:
            (self.repo / "one.py").write_text(ONE + "# somebody else's\n", encoding="utf-8")
        self.steps("codex", {"files": {"two.py": TWO}})
        self.quota("claude", 1.0)
        second = self.rec(self.j("run", "--after", first["run_id"], "--to", "codex", "--review", "on", "write two.py")["run_id"])
        snap = json.loads((self.p.runs / second["run_id"] / "undo.json").read_text(encoding="utf-8"))
        self.assertEqual("chain_from" in snap, cut_off or not edit)          # else it is a work of its own, by Codex alone
        self.assertTrue(owed.is_owed(second), second["review"])
        return second["written"]

    def test_who_wrote_what_is_not_guessed_when_somebody_edited_in_between(self):
        self.assertEqual(len(self.on_top_of(edit=False)), 2)
        self.assertEqual([x["agent"] for x in self.on_top_of()], ["codex"])
        self.assertIsNone(self.on_top_of(cut_off=True))
        self.assertIsNone(self.on_top_of(cut_off=True, edit=False))

    def test_nor_when_the_same_company_goes_on_after_the_edit(self):
        _, rec = self.two_vendors()
        self.assertEqual(len(rec["written"]), 2)
        (self.repo / "two.py").write_text(TWO + "# somebody else's\n", encoding="utf-8")
        self.steps("claude", {"files": {"three.py": "three = 3\n"}})
        later = self.rec(self.j("resume", rec["run_id"], "--review", "on", "write three.py too")["run_id"])
        self.assertEqual((owed.is_owed(later), [x["agent"] for x in later["written"]]), (True, ["claude"]))       # its own part alone

    def test_nor_when_somebody_edits_while_it_is_reviewed(self):
        rec = {"run_id": "a", "written_end": "as the agent left it", "attempts": [{"agent": "codex", "vendor": "openai", "ok": True}]}
        for seen in ("as the agent left it", "edited", None):
            now = {**rec}
            with mock.patch("ccx.workspace.full_tree", return_value=seen):
                owed.keep(self.p, now, self.repo)
            self.assertEqual(bool(now.get("written")), seen == rec["written_end"], seen)

    def test_a_record_that_is_gone_is_no_part_of_the_next_one(self):
        rec = {"run_id": "b", "prior_writers": ["claude"], "prior_writer_vendors": {"claude": ["anthropic"]}, "began_tree": "t",
               "attempts": [{"agent": "codex", "vendor": "openai", "ok": True, "handover_tree": "t"}]}
        self.assertIsNone(owed.parts(self.p, rec, None, "end"))
        with mock.patch("ccx.workspace.run_snapshot", return_value={"chain_from": "a"}):
            for who, known in (("anthropic", True), ("openai", False)):  # the writer it knows of is in no part
                before = {"run_id": "a", "mode": "write", "written_end": "t",
                          "written": [{"agent": "x", "vendor": who, "from": None, "to": "t"}]}
                self.assertEqual(bool(owed.parts(self.p, rec, before, "end")), known)

    def test_what_a_review_found_is_told_apart_from_the_task(self):
        for rid, more in (("a", {"review_round": 1, "resumed_from": "0"}), ("b", {"resumed_from": "a"})):
            (self.p.runs / rid).mkdir(parents=True)
            (self.p.runs / rid / "follow-up.md").write_text(f"words of {rid}", encoding="utf-8")
            ledger.write_record(self.p.runs / rid, {"run_id": rid, "mode": "write", **more})
        said = delegate.since_then(self.p, self.rec("b"))
        self.assertIn(delegate.FOUND + "\nwords of a", said)
        self.assertIn("Asked after that:\nwords of b", said)

    def test_nobody_here_can_ever_review_it_and_it_says_so(self):
        _, rec = self.two_vendors()
        f = self.p.runs / rec["run_id"] / "run.json"
        f.write_text(json.dumps({**rec, "written": None}), encoding="utf-8")        # a hand-over that could not be read
        self.quota("codex", 0.1)
        self.assertIn("is not known here", self.pay()[0]["why"])
        rec = self.rec(rec["run_id"])
        self.assertIn("nobody here can review it", owed.left_to_you(rec))
        self.assertNotIn("ccx reviews it by itself", compact(rec)["needs_lead"])
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as t:     # each names the other: nobody comes back
            t.write('[review.by]\ncodex = "claude:sonnet:high"\nclaude = "codex:gpt-5.4:high"\n')
        self.pay()
        self.assertIn("nobody here can review it", owed.left_to_you(self.rec(rec["run_id"])))
        with open(self.hub / "ccx" / "tiers.toml", "a", encoding="utf-8") as t:     # one that lacks its key just here may
            t.write('gemini = "deepseek:deepseek-chat:high"\n')
        self.pay()
        self.assertEqual(owed.left_to_you(self.rec(rec["run_id"])), "")

    def test_ignored_files_do_not_keep_the_two_from_it(self):
        self.ignoring("*.log", {"run.log": "x"})
        _, rec = self.two_vendors()
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other", rec["written"])

    def test_the_one_that_wrote_nothing_reviews_what_the_other_wrote(self):
        self.ignoring("*.log", {"run.log": "x"})                          # so ccx cannot tell that Codex did nothing at all
        _, rec = self.one_vendor()
        self.assertEqual(len(rec["written"] or []), 2)
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other", self.rec(rec["run_id"])["review"])
        self.assertEqual([(x["who"], "+def two" in x["prompt"], "another reviewer" in x["prompt"]) for x in self.reviews()],
                         [("codex", True, False)])
        self.assertEqual(self.rec(rec["run_id"])["review"]["note"], latereview.ALONE_NOTE)

    def test_a_large_file_that_nobody_touched_is_no_change(self):
        """It has no hash to tell by, only its size and time."""
        (self.repo / "big.csv").write_bytes(b"1,2\n" * 300_000)
        self.ignoring("*.log", {"run.log": "x"})
        _, rec = self.one_vendor()
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other", self.rec(rec["run_id"])["review"])
        self.assertNotIn("Not in the diff", self.reviews()[0]["prompt"])

    def test_a_large_file_that_changed_is_shown_and_a_repository_that_was_there_is_no_matter(self):
        (self.repo / "big.csv").write_bytes(b"1,2\n" * 300_000)
        (self.repo / "other").mkdir()
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.repo / "other", check=True)
        self.quota("codex", 1.0)
        self.steps("claude", {"files": {"one.py": ONE, "big.csv": "gone"}})
        _, rec = self.write("--no-worktree", to="claude")
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "pass", self.rec(rec["run_id"])["review"])
        prompt = self.reviews()[0]["prompt"]
        self.assertIn("+++ b/big.csv", prompt)
        self.assertNotIn("Not in the diff", prompt)

    def test_a_new_repository_in_the_folder_cannot_be_shown_and_is_doubt(self):
        self.quota("codex", 1.0)
        self.steps("claude", {"files": {"one.py": ONE}, "git": self.new_repository("lib")})
        _, rec = self.write("--no-worktree", to="claude")
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], IN_DOUBT)
        self.assertIn("Not in the diff above: `lib` (", self.reviews()[0]["prompt"])
        now = self.rec(rec["run_id"])
        self.assertEqual((assessment.review_status(now), owed.is_owed(now)), ("unknown", False))
        self.assertIn("only named to it: `lib`", now["review"]["notes"][0])

    def test_what_happened_above_the_folder_is_named_and_a_large_file_that_is_gone_is_shown(self):
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "in.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", "sub")
        self.git("commit", "-q", "-m", "sub")
        (self.repo / "note.txt").write_text("mine", encoding="utf-8")
        (self.repo / "same.txt").write_text("mine", encoding="utf-8")
        (sub / "big.csv").write_bytes(b"1,2\n" * 300_000)
        self.quota("codex", 1.0)
        self.steps("claude", {"files": {"in.py": "a = 2\n", "../old.py": "old = 2\n", "../note.txt": "changed", "../new.py": ONE, "big.csv": None}})
        _, rec = self.write("--no-worktree", "--cwd", str(sub), to="claude")
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "pass", self.rec(rec["run_id"])["review"])      # it did not name them as its own
        said = self.reviews()[0]["prompt"].split("Not in the diff above: ")[1].split(" (paths")[0]
        self.assertEqual(sorted(said.split(", ")), ["`new.py`", "`note.txt`"])
        self.assertIn("--- a/sub/big.csv\n+++ /dev/null", self.reviews()[0]["prompt"])
        self.assertIn("+old = 2", self.reviews()[0]["prompt"])          # tracked by git: the reviewer has its text

    def test_files_beside_the_folder_go_by_what_the_run_said_it_changed(self):
        """Its own are shown, as in a review made at once. One that it did not name may be another session's: only named, and no
        reason for doubt when the run gave its list."""
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "in.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", "sub")
        self.git("commit", "-q", "-m", "sub")
        for said, shown, review in ((["in.py", "../new.py"], True, "pass"), (["in.py"], False, "pass"), (None, False, IN_DOUBT)):
            with self.subTest(said=said):
                (self.repo / "new.py").unlink(missing_ok=True)
                self.git("checkout", "-q", "--", "sub")
                self.quota("codex", 1.0)
                self.steps("claude", {"files": {"in.py": "a = 2\n", "../new.py": ONE}})
                rid = self.write("--no-worktree", "--cwd", str(sub), to="claude")[1]["run_id"]
                f = self.p.runs / rid / "run.json"
                rec = json.loads(f.read_text(encoding="utf-8"))
                f.write_text(json.dumps({**rec, "result": {**rec["result"], "files_changed": said}}), encoding="utf-8")
                before = len(self.reviews())
                self.bring_back("codex")
                self.assertEqual(self.pay(rid)[0]["review"], review)
                prompt = self.reviews()[before]["prompt"]
                self.assertEqual(("+def one" in prompt, "Not in the diff above: `new.py` (" in prompt), (shown, not shown))
                self.assertEqual("only named to it: `new.py`" in str(self.rec(rid)["review"].get("notes")), not shown)

    def test_what_only_the_second_one_changed_outside_the_folder_is_not_the_first_ones(self):
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "in.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", "sub")
        self.git("commit", "-q", "-m", "sub")
        (self.repo / "note.txt").write_text("mine", encoding="utf-8")
        self.ignoring("*.log", {"run.log": "x"})                          # so ccx cannot tell that Codex did nothing at all
        self.steps("codex", {"quota": True})
        self.steps("claude", {"files": {"in.py": "a = 2\n", "../note.txt": "changed"}})
        _, rec = self.write("--no-worktree", "--cwd", str(sub))
        self.assertEqual(len(rec["written"] or []), 2)
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], IN_DOUBT, self.rec(rec["run_id"])["review"])       # nobody knows what the first one says it did
        self.assertEqual([("+changed" in x["prompt"], "Not in the diff above: `note.txt` (" in x["prompt"], "+a = 2" in x["prompt"])
                          for x in self.reviews()], [(False, True, True)])       # it may be another session's: its text goes to nobody

    def beside_the_folder(self, said, files, git=(), cwd=None):
        """(what came of the late review, its prompt) of a run in `sub` that made `files` and says it changed `said`."""
        sub = self.repo / "sub"
        sub.mkdir(exist_ok=True)
        (sub / "in.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", "sub")
        self.git("commit", "-q", "--allow-empty", "-m", "sub")
        self.quota("codex", 1.0)
        self.steps("claude", {"files": {"in.py": "a = 2\n", **files}, "git": list(git)})
        rid = self.write("--no-worktree", "--cwd", str(cwd or sub), to="claude")[1]["run_id"]
        f = self.p.runs / rid / "run.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**rec, "result": {**rec["result"], "files_changed": said}}), encoding="utf-8")
        self.bring_back("codex")
        return rid, lambda: (self.pay(rid)[0]["review"], self.reviews()[-1]["prompt"])

    @staticmethod
    def new_repository(at):
        return [["init", "-q", at], ["-C", at, "commit", "-q", "--allow-empty", "-m", "x"]]

    def test_a_repository_beside_the_folder_that_it_names_is_doubt(self):
        for said in ("../vendor/x", "../vendor/x/a.py", str(self.repo / "vendor" / "x" / "a.py")):
            with self.subTest(said=said):
                shutil.rmtree(self.repo / "vendor", ignore_errors=True)
                _, look = self.beside_the_folder(["in.py", said], {}, self.new_repository("../vendor/x"))
                review, prompt = look()
                self.assertEqual((review, "Not in the diff above: `vendor/x` (" in prompt), (IN_DOUBT, True))
        _, look = self.beside_the_folder(["../old.py", "../lib/old.py"], {"../old.py": "old = 2\n"}, self.new_repository("../lib"))
        self.assertEqual(look()[0], IN_DOUBT)                             # one of the same name was shown

    def two_wrote(self, first, second, said=None):
        """The prompts of the reviews of what two companies wrote in `sub`, one after the other, and what came of them."""
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "in.py").write_text("a = 1\n", encoding="utf-8")
        self.git("add", "sub")
        self.git("commit", "-q", "-m", "sub")
        self.steps("codex", {"files": {"one.py": ONE, **first}, "quota": True})
        self.steps("claude", {"files": {"two.py": TWO, **second}})
        rec = self.write("--no-worktree", "--cwd", str(sub))[1]
        self.assertEqual(len(rec["written"] or []), 2)
        f = self.p.runs / rec["run_id"] / "run.json"
        f.write_text(json.dumps({**rec, "result": {**rec["result"], "files_changed": said}}), encoding="utf-8")
        self.bring_back("codex")
        got = self.pay(rec["run_id"])[0]
        return [x["prompt"] for x in self.reviews()], got["review"]

    def test_a_key_that_got_another_name_between_two_parts_is_shown_to_nobody(self):
        key = "TOKEN=not-a-real-one-1234567890\n"
        prompts, _ = self.two_wrote({"../.env": key}, {"../.env": None, "settings.txt": key})
        self.assertEqual([("not-a-real-one" in x, ".env" in x) for x in prompts], [(False, True), (False, True)])

    def test_the_second_part_has_what_the_run_named_beside_its_folder_and_no_other(self):
        prompts, review = self.two_wrote({"../a.txt": "from the first"}, {"../own.py": "own = 1\n", "../a.txt": "from the second", "../b.txt": "new in the second"},
                                         ["../own.py"])
        self.assertEqual([("+own = 1" in x, "+from the" in x, "+new in the" in x) for x in prompts], [(False, False, False), (True, False, False)])
        self.assertIn("`a.txt`, `b.txt` (", prompts[1])
        self.assertEqual(review, IN_DOUBT)

    def test_a_file_beside_the_folder_that_is_in_git_at_the_end_is_shown(self):
        """As in a review made at once: git's own diff has it then."""
        _, look = self.beside_the_folder(["in.py"], {"../new.py": ONE}, [["add", "../new.py"]])
        review, prompt = look()
        self.assertEqual((review, "+def one" in prompt, "Not in the diff" in prompt), ("pass", True, False))

    def test_names_written_through_a_link_to_the_folder_are_known(self):
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "link"
            try:
                link.symlink_to(self.repo, target_is_directory=True)
            except OSError:
                self.skipTest("no links here")
            (self.repo / "sub").mkdir()
            _, look = self.beside_the_folder(["in.py", str(link / "new.py")], {"../new.py": ONE}, cwd=link / "sub")
            review, prompt = look()
        self.assertEqual((review, "+def one" in prompt), ("pass", True))

    def test_a_name_that_cannot_be_told_any_more_is_doubt(self):
        """`new.py` may be the one in its folder, which is gone, or the one beside it."""
        rid, look = self.beside_the_folder(["in.py", "new.py"], {"../new.py": ONE})
        shutil.rmtree(self.repo / "sub")
        review, prompt = look()
        self.assertEqual((review, "+def one" in prompt, "Not in the diff above: `new.py` (" in prompt), (IN_DOUBT, False, True), self.rec(rid)["review"])

    def forced(self, tree, name, *without):
        """`tree` as if the agent had added this ignored file with `git add -f`."""
        with tempfile.TemporaryDirectory() as d:
            env = {**self.env, "GIT_INDEX_FILE": str(Path(d) / "index")}
            for args in (["read-tree", tree], ["add", "-f", name], *(["rm", "-q", "--cached", x, "--ignore-unmatch"] for x in without)):
                subprocess.run(["git", *args], cwd=self.repo, env=env, check=True)
            return subprocess.run(["git", "write-tree"], cwd=self.repo, env=env, check=True, capture_output=True, text=True).stdout.strip()

    def test_the_reviewer_is_told_what_the_diff_does_not_show(self):
        self.ignoring("gen.py", {"gen.py": ONE})
        for whole in (True, False):
            with self.subTest(whole=whole):
                self.quota("claude", 0.1)
                self.quota("codex", 0.1)
                for f in ("one.py", "two.py"):
                    (self.repo / f).unlink(missing_ok=True)
                if whole:                                                 # Codex had no hand in it
                    self.quota("codex", 1.0)
                    self.steps("claude", {"files": {"one.py": ONE, "two.py": TWO}})
                rec = (self.write("--no-worktree", to="claude") if whole else self.two_vendors())[1]
                note = owed.read(self.p, rec["run_id"])
                owed.write(self.p, rec["run_id"], {**note, "tree": self.forced(note["tree"], "gen.py")})
                if not whole:
                    first, second = rec["written"]
                    tree = self.forced(first["to"], "gen.py")
                    f = self.p.runs / rec["run_id"] / "run.json"
                    f.write_text(json.dumps({**rec, "written": [
                        {**first, "to": tree}, {**second, "from": tree, "ignored": None}]}), encoding="utf-8")
                before = len(self.reviews())
                self.bring_back("codex")
                self.assertEqual(self.pay(rec["run_id"])[0]["review"], IN_DOUBT)
                told = ["Not in the diff above: `gen.py` (" in x["prompt"] for x in self.reviews()[before:]]
                self.assertEqual(told, [True] if whole else [True, False])       # the second part is shown in full
                self.assertIn("gen.py", self.reviews()[-1]["files"])

    def test_a_file_that_was_ignored_at_the_hand_over_is_nobodys_part(self):
        for rule, name in (("*.dat", "x.dat"), ("Data/", "Data/in/x.txt"), ("*.é b", "ü.é b")):
            with self.subTest(name):
                for f in ("one.py", "two.py"):
                    (self.repo / f).unlink(missing_ok=True)
                self.quota("codex", 0.1)
                self.quota("claude", 0.1)
                self.ignoring(rule, {})
                (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
                self.steps("codex", {"files": {"one.py": ONE, name: "Codex wrote this"}, "quota": True})
                self.steps("claude", {"files": {"two.py": TWO, ".gitignore": ""}})
                _, rec = self.write("--no-worktree")
                self.assertEqual(len(rec["written"]), 2)
                self.bring_back("codex")
                got = self.pay(rec["run_id"])
                self.assertIn("was ignored by git when one company took over", got[0]["why"])
                now = self.rec(rec["run_id"])
                self.assertEqual((self.reviews(), owed.is_owed(now), owed.left_to_you(now)), ([], True, latereview.NOBODY))
                self.assertGreater(owed.read(self.p, rec["run_id"])["next_try"], time.time())       # not every two minutes

    def test_a_part_that_cannot_be_shown_is_not_taken_for_none(self):
        self.ignoring("gen/", {})
        (self.repo / "gen").mkdir()
        self.steps("codex", {"files": {"gen/api.py": ONE}, "quota": True})
        self.steps("claude", {"files": {"two.py": TWO}})
        _, rec = self.write("--no-worktree")
        self.bring_back("codex")
        tree = self.forced(rec["written"][0]["to"], "gen/api.py", "two.py")
        first, second = rec["written"]
        f = self.p.runs / rec["run_id"] / "run.json"
        f.write_text(json.dumps({**rec, "written": [{**first, "to": tree}, {**second, "from": tree, "ignored": None}]}), encoding="utf-8")
        self.assertIn("gen/api.py may have changed in the part codex wrote and cannot be shown", self.pay(rec["run_id"])[0]["why"])
        self.assertEqual(self.reviews(), [])

    def ignoring(self, rule, files):
        (self.repo / ".gitignore").write_text(rule + "\n", encoding="utf-8")
        self.git("add", ".gitignore")
        self.git("commit", "-q", "-m", "ignore " + rule)
        for name, text in files.items():
            (self.repo / name).write_text(text, encoding="utf-8")

    def test_a_note_that_breaks_between_the_two_reviews_loses_nothing(self):
        _, rec = self.two_vendors()
        rid, note, ask = rec["run_id"], owed.read(self.p, rec["run_id"]), latereview._ask
        self.bring_back("codex")

        def broken(*a):                                       # before the first is written down, and again before the second fails
            owed.file_of(self.p, rid).write_text("", encoding="utf-8")
            if self.reviews():
                raise RuntimeError("enough")
            return ask(*a)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(latereview, "_ask", broken):
            latereview.pay_all(self.p, load_config(self.p))
        now = owed.read(self.p, rid)
        self.assertEqual((len(self.reviews()), len(now["parts_done"]), now["tries"]), (1, 1, 1))
        self.assertEqual({k: now[k] for k in ("cwd", "tree", "git", "again")}, {k: note[k] for k in ("cwd", "tree", "git", "again")})
        self.assertTrue(note["again"])
        self.assertEqual(self.pay(rid)[0]["review"], "reviewed by each other")
        self.assertEqual(len(self.reviews()), 2)              # what was paid for is not made again

    def test_two_only_each_reviews_what_the_other_wrote(self):
        _, rec = self.two_vendors()
        self.assertTrue(owed.is_owed(rec), rec["review"])
        self.assertEqual([(x["agent"], bool(x["from"])) for x in rec["written"]], [("codex", False), ("claude", True)])
        self.assertEqual(self.pay()[0]["review"], "not reviewed yet")             # Codex is still out
        self.assertEqual(self.reviews(), [])
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        seen = {x["who"]: x["prompt"] for x in self.reviews()}
        self.assertEqual(sorted(seen), ["claude", "codex"])
        self.assertIn("+def one", seen["claude"])
        self.assertNotIn("+def two", seen["claude"])
        self.assertIn("+def two", seen["codex"])
        self.assertNotIn("+def one", seen["codex"])
        self.assertEqual(sorted(self.reviews()[0]["files"]), ["old.py", "one.py", "two.py"])
        now = self.rec(rec["run_id"])
        self.assertEqual(assessment.review_status(now), "mutual")
        self.assertNotEqual(assessment.review_shown(now["review"]), "pass")
        self.assertEqual([(x["wrote"], x["by"].split(":")[0]) for x in now["review"]["parts"]],
                         [("codex", "claude"), ("claude", "codex")])
        self.assertEqual(Jobs._state(now, False), "done")
        self.assertEqual(_act(now, None, time.time(), None)["why"][0], "w_mutual")
        self.assertEqual((self.pay(), owed.ids(self.p)), ([], []))

    def over_after_the_first_part(self, used, paid):
        _, rec = self.two_vendors()
        self.bring_back("codex")
        real = latereview._ask

        def then_over(*a, **k):
            got = real(*a, **k)
            self.quota("codex", used, paid=paid)
            self.quota("claude", used, paid=paid)
            return got
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(latereview, "_ask", then_over):
            self.assertEqual(latereview.pay_all(self.p, load_config(self.p))[0]["review"], "not reviewed yet")
        self.assertEqual((len(self.reviews()), owed.read(self.p, rec["run_id"]).get("tries", 0)), (1, 0))
        self.assertEqual(self.rec(rec["run_id"])["review"]["waiting_for"], ["codex"])

    def test_used_up_after_the_first_part_is_no_failed_try(self):
        self.over_after_the_first_part(1.0, False)

    def test_over_the_line_after_the_first_part_is_no_failed_try(self):
        self.over_after_the_first_part(0.9, True)
        self.quota("claude", 0.1)
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        self.assertEqual(len(self.reviews()), 2)                               # the first part was not made again

    def test_whom_it_waits_for_is_named_once(self):
        _, rec = self.two_vendors()
        self.quota("claude", 1.0)
        self.quota("codex", 1.0)
        shadow = {k: v for k, v in rec.items() if k != "review"}
        wrote = tuple(Writer(a, v) for a, v in (("codex", "openai"), ("antigravity", "google"), ("claude", "anthropic")))
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(review, "implementation_writers", return_value=wrote):
            review.review_run(Request(to="claude", brief="x", cwd=self.repo, review="on"), self.p, load_config(self.p), shadow,
                              self.repo, self.p.runs / rec["run_id"], run_agent=mock.Mock(side_effect=AssertionError))
        self.assertEqual(sorted(shadow["review"]["waiting_for"]), ["claude", "codex"])

    def test_that_a_reviewer_was_never_seen_with_an_account_is_still_said(self):
        real = review.reviewer_receipt
        _, rec = self.two_vendors()
        self.bring_back("codex")
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(
                review, "reviewer_receipt", lambda *a, **k: {**real(*a, **k), "reviewer_not_proven": "never seen"}):
            self.assertEqual(latereview.pay_all(self.p, load_config(self.p))[0]["review"], "reviewed by each other")
        now = self.rec(rec["run_id"])
        self.assertEqual(now["review"]["reviewer_not_proven"], "never seen")
        said = latereview._said_there(self.p, {**now, "verdict": None})                # taken over by the run before it
        self.assertEqual(said["reviewer_not_proven"], "never seen")

    def test_one_of_the_two_would_go_on_for_money(self):
        _, rec = self.two_vendors()
        cfg, shadow = load_config(self.p), {k: v for k, v in rec.items() if k != "review"}
        self.quota("codex", 0.9, paid=True)
        with mock.patch.dict(os.environ, self.env, clear=True):
            review.review_run(Request(to="claude", brief="x", cwd=self.repo, review="on"), self.p, cfg, shadow, self.repo,
                              self.p.runs / rec["run_id"], run_agent=mock.Mock(side_effect=AssertionError))
        self.assertEqual(shadow["review"]["waiting_for"], ["codex"])           # said at once, not only on the next look
        self.assertIn("until", shadow["review"])
        self.quota("codex", 0.9, paid=True)
        self.assertEqual(self.pay()[0]["review"], "not reviewed yet")
        now = self.rec(rec["run_id"])
        self.assertEqual((now["review"]["waiting_for"], owed.left_to_you(now)), (["codex"], ""))
        self.quota("codex", 0.1)
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")

    def test_an_automatic_merge_refuses_it(self):
        _, rec = self.two_vendors("--worktree", "--check", "python -c 1")
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        got = automerge._merge(self.p, rec["run_id"], {"level": "L2", "auto_merge": True, "project": str(self.repo)},
                               None, None, True)
        self.assertFalse(got["merged"])
        self.assertIn("each part was reviewed", json.dumps(got))

    def test_a_third_one_out_of_quota_does_not_stop_the_two(self):
        self.there("gemini")
        self.quota("gemini", 1.0)
        _, rec = self.two_vendors()
        self.assertTrue(owed.is_owed(rec), rec["review"])
        self.assertEqual(self.reviews(), [])
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")

    def test_a_third_one_that_is_back_first_reviews_the_whole(self):
        self.there("gemini")
        self.quota("gemini", 1.0)
        _, rec = self.two_vendors()
        self.bring_back("gemini")
        self.assertEqual(self.pay()[0]["review"], "pass")
        self.assertEqual([x["who"] for x in self.reviews()], ["gemini"])

    def test_who_wrote_what_is_not_guessed(self):
        _, rec = self.two_vendors()
        f = self.p.runs / rec["run_id"] / "run.json"
        rec["written"] = None                                # the border between the two was lost
        f.write_text(json.dumps(rec), encoding="utf-8")
        self.bring_back("codex")
        got = self.pay()[0]
        self.assertEqual(got["review"], "not reviewed yet")
        self.assertIn("which company wrote which part is not known", got["why"])
        self.assertEqual(self.reviews(), [])
        self.there("gemini")
        self.assertEqual(self.pay()[0]["review"], "pass")

    def test_the_half_that_is_done_is_not_made_twice(self):
        _, rec = self.two_vendors()
        self.bring_back("codex")
        self.says("codex", "quota")
        self.assertEqual(self.pay()[0]["review"], "not reviewed yet")
        self.assertEqual([x["who"] for x in self.reviews()], ["claude", "codex"])
        self.assertTrue(owed.is_owed(self.rec(rec["run_id"])))
        self.bring_back("codex")
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        self.assertEqual([x["who"] for x in self.reviews()], ["claude", "codex", "codex"])

    def test_a_half_that_was_paid_for_still_counts_when_a_third_one_reviews_the_whole(self):
        _, rec = self.two_vendors()
        self.bring_back("codex")
        self.says("codex", "quota")
        self.pay()
        half, = owed.read(self.p, rec["run_id"])["parts_done"].values()
        self.assertGreater(half["usd"], 0)
        self.quota("codex", 1.0)
        self.there("gemini")
        self.assertEqual(self.pay()[0]["review"], "pass")
        self.assertGreater(self.rec(rec["run_id"])["review"]["usd"], half["usd"])
        self.assertEqual([x["who"] for x in self.reviews()], ["claude", "codex", "gemini"])

    def test_problems_in_one_half_go_back_and_the_fix_is_reviewed_the_same_way(self):
        self.steps("codex", {"files": {"one.py": ONE}, "quota": True})
        self.steps("claude", {"files": {"two.py": TWO}}, {"files": {"two.py": TWO + "# fixed\n"}})
        _, rec = self.write("--no-worktree")
        self.bring_back("codex")
        self.says("codex", "issues", "pass")
        got = self.pay()[0]
        self.assertEqual(got["review"], "issues")
        fix = self.rec(got["fix"].split()[-1])
        self.assertTrue(owed.is_owed(fix), fix["review"])                         # again nobody without a hand in it
        self.assertEqual([x["agent"] for x in fix["written"]], ["codex", "claude"])
        self.assertEqual(self.pay()[0]["review"], "reviewed by each other")
        self.assertIn("# fixed", self.reviews()[-1]["prompt"])


if __name__ == "__main__":
    import unittest
    unittest.main()
