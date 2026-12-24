"""`plan` and `start` of the one interface (ccx/apistart.py, ccx/apidoes.py) with fake AIs: nothing starts before `start`, what
starts is what was shown, and a request sent twice starts one job."""
import os
import subprocess
import time
from pathlib import Path
from unittest import mock

from ccx import apispec, ledger, projects
from ccx.api import Caller
from ccx.config import Paths
from test_adapters import AdapterEnv
from test_api_reads import Api

SPEC = apispec.load()
ME, LINE = Caller("person"), Caller("line")


class Calls(AdapterEnv):
    def setUp(self):
        super().setUp()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        self.p = Paths(self.hub)
        env = mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if isinstance(v, str)})
        env.start()
        self.addCleanup(env.stop)
        self.api = Api(self.p, {"fine": "exit 0"})
        self.pid = self.known(self.work)

    def known(self, folder, name=None, **more):
        """The folder as a project of the catalog; its id."""
        cat = projects.load(self.p) or {}
        cat.setdefault("projects", []).append({"name": name or Path(folder).name, "path": str(folder), "aliases": [], "last_active": time.time(), **more})
        projects.save(self.p, cat)
        from ccx import viewdata
        return viewdata._pid(viewdata.shown_project(Path(folder)))

    def ask(self, name, caller=ME, **args):
        answer = self.api.call(name, args, caller)
        self.assertEqual(apispec.answer_faults(SPEC, name, answer), [])
        self.assertTrue(answer["ok"], answer)
        return answer["data"]

    def no(self, code, name, caller=ME, **args):
        answer = self.api.call(name, args, caller)
        self.assertEqual(apispec.answer_faults(SPEC, name, answer), [])
        self.assertFalse(answer["ok"], answer)
        self.assertEqual(answer["error"]["code"], code, answer)
        return answer["error"]["say"]

    def ended(self, jid, caller=ME):
        until = time.time() + 60
        while time.time() < until:
            row = self.ask("job", caller, id=jid)["job"]
            if row["lane"] not in ("doing", "reviewing"):
                return row
            time.sleep(0.2)
        self.fail(f"still at work: {row}")

    def runs(self):
        return sorted(f.parent.name for f in ledger.record_files(self.p))


class TestPlan(Calls):
    def test_a_sentence_becomes_the_line_and_starts_nothing(self):
        got = self.ask("plan", text="让 Codex 修一下翻页少一条的毛病，Claude 审", lang="zh")
        plan = got["plan"]
        self.assertEqual((plan["by"]["agent"], plan["reviewer"]["agent"], plan["why"], plan["why_review"], plan["mode"], plan["project"]["id"]),
                         ("codex", "claude", "named", "named", "write", self.pid))
        self.assertEqual(plan["title"], "修一下翻页少一条的毛病")
        self.assertEqual((plan["cost"], plan["cost_from"], plan["can_undo"]), ({}, "unknown", "yes"))
        self.assertGreater(plan["until"], time.time() + 600)
        self.assertEqual(self.runs(), [])

    def test_nobody_named(self):
        plan = self.ask("plan", wish={"task": "fix the pager in list.py"})["plan"]          # no text needed
        self.assertEqual(plan["why_review"], "if_big")
        self.assertNotEqual(plan["reviewer"]["agent"], plan["by"]["agent"])
        self.assertTrue(plan["others"])
        read = self.ask("plan", wish={"task": "what does list.py do?"})["plan"]
        self.assertEqual((read["mode"], read["why"], read["why_review"], "reviewer" in read), ("read", "read", "read", False))

    def test_who_is_left_out_takes_no_part(self):
        first = self.ask("plan", wish={"task": "fix the pager in list.py"})["plan"]
        for who in (first["by"]["agent"], first["reviewer"]["agent"]):
            with self.subTest(who):
                plan = self.ask("plan", wish={"task": "fix the pager in list.py", "not_these": [who]})["plan"]
                self.assertNotIn(who, (plan["by"]["agent"], plan.get("reviewer", {}).get("agent"), *(x["agent"] for x in plan["others"])))

    def test_no_review_and_pace(self):
        plan = self.ask("plan", wish={"task": "fix the pager in list.py", "no_review": True, "pace": "best"})["plan"]
        self.assertEqual((plan["why_review"], "reviewer" in plan, plan["why"]), ("told_not_to", False, "big"))
        plan = self.ask("plan", wish={"task": "fix the pager in list.py", "to": {"agent": "claude", "model": "opus", "effort": "low"}})["plan"]
        self.assertEqual(plan["by"], {"agent": "claude", "model": "opus", "effort": "low"})
        plan = self.ask("plan", wish={"task": "fix the pager in list.py", "to": {"agent": "claude", "effort": "high"}})["plan"]
        self.assertEqual((plan["by"]["agent"], plan["by"]["effort"]), ("claude", "high"))

    def test_what_ccx_cannot_do_yet_is_said(self):
        plan = self.ask("plan", wish={"task": "rework sign-in and payment", "split": True, "tell_first": True})["plan"]
        self.assertEqual(plan["mode"], "read")
        self.assertLessEqual({"not_split", "says_first"}, set(plan["notes"]))

    def test_it_asks_back_and_takes_the_answer(self):
        got = self.ask("plan", text="让 Codex 做，让 Claude 做，修一下翻页", lang="zh")
        self.assertNotIn("plan", got)
        keys = [o["key"] for o in got["ask"]["options"]]
        self.assertEqual(keys, ["0/do:codex", "0/do:claude", "0/any"])
        self.assertTrue(all(o["say"] and "{" not in o["say"] for o in got["ask"]["options"]))
        after = self.ask("plan", text="让 Codex 做，让 Claude 做，修一下翻页", wish=got["wish"], picked="0/do:claude")
        self.assertEqual(after["plan"]["by"]["agent"], "claude")
        self.no("bad_request", "plan", text="x", wish=got["wish"], picked="0/do:nobody")

    def test_which_project(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        pid = self.known(other, "Harbour")
        self.assertEqual(self.ask("plan", text="fix the pager in Harbour", open=self.pid)["project"], pid)
        self.assertEqual(self.ask("plan", text="fix the pager", open=self.pid)["project"], self.pid)
        self.assertEqual(self.ask("plan", text="fix the pager in Harbour", project=self.pid)["project"], self.pid)
        got = self.ask("plan", text="fix the pager")
        self.assertEqual({o["key"] for o in got["ask"]["options"]}, {pid, self.pid})
        got = self.ask("plan", text="fix the pager", wish=got["wish"], picked=pid)
        self.assertEqual((got["project"], got["plan"]["can_undo"]), (pid, "no"))            # it is no git repository
        self.assertIn("no_undo", got["plan"]["notes"])
        self.no("not_found", "plan", text="fix the pager", project="p-000000")

    def test_a_key_is_not_kept(self):
        key = "sk-ant-" + "a1B2" * 12
        self.no("secret", "plan", text=f"use {key} to call it")
        self.assertNotIn(key.encode(), b"".join(f.read_bytes() for f in self.p.state.rglob("*") if f.is_file()))
        self.assertIn("plan", self.ask("plan", text=f"use {key} to call it", not_secret=True))
        ai = Caller("ai", "claude", self.work)
        self.no("secret", "plan", ai, text=f"use {key} to call it", not_secret=True)
        self.no("not_allowed", "plan", ai, wish={"task": "fix x", "no_review": True})

    def test_bad_wishes(self):
        for wish in ({"task": "x", "to": {"agent": "a b"}}, {"task": "x" * 30000}, {"task": "x", "check": "rm -rf ."}):
            self.no("bad_request", "plan", wish=wish)
        self.no("cannot", "plan", wish={"task": "fix x", "to": {"agent": "nobody"}})


class TestStart(Calls):
    def plan(self, caller=ME, **wish):
        return self.ask("plan", caller, wish={"task": "add x to a.py", "mode": "write", "to": {"agent": "codex"}, **wish})["plan"]

    def test_what_was_shown_starts_once(self):
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "a.py=x = 1"}):
            plan = self.plan(reviewer={"agent": "claude"}, check="fine")
            got = self.ask("start", plan=plan["id"], request_id="w 1/ü")
        job = got["done"]["job"]
        self.assertTrue(got["done"]["did"])
        again = self.ask("start", plan=plan["id"], request_id="w 1/ü")
        self.assertEqual(again["done"]["job"]["id"], job["id"])
        row = self.ended(job["id"])
        self.assertEqual((row["state"], row["by"], row["reviewer"]["agent"], row["asked_by"], row["title"]),
                         ("done", plan["by"], "claude", "page", "add x to a.py"))
        self.assertEqual(self.ask("job", request_id="w 1/ü")["job"]["id"], job["id"])
        self.assertEqual(self.ask("start", plan=plan["id"], request_id="w 1/ü")["done"]["job"]["state"], "done")
        self.no("bad_request", "start", plan="plan-other", request_id="w 1/ü")
        self.no("not_found", "job", LINE, request_id="w 1/ü")                 # another caller's number
        self.assertEqual((self.work / "a.py").read_text(), "x = 1")

    def test_a_plan_that_no_longer_holds(self):
        plan = self.plan()
        self.no("changed", "start", LINE, plan=plan["id"], request_id="1")               # it was shown to somebody else
        with mock.patch("ccx.apistart.VALID", -5):
            self.no("changed", "start", plan=plan["id"], request_id="2")
        real = __import__("ccx.apistart", fromlist=["Starts"]).Starts.dry
        with mock.patch("ccx.apistart.Starts.dry", lambda s, a: real(s, a) | {"first_rung": "claude:opus:high"}):
            self.assertIn("claude", self.no("changed", "start", plan=plan["id"], request_id="3"))
        self.assertEqual(self.runs(), [])

    def test_the_review_was_switched_off_meanwhile(self):
        wish = {"task": "fix the pager in list.py", "to": {"agent": "codex"}, "mode": "write"}
        plan = self.ask("plan", wish=wish)["plan"]
        self.assertIn("reviewer", plan)
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        with self.p.user_tiers.open("a", encoding="utf-8") as f:
            f.write('\n[review]\nmode = "off"\n')
        self.no("changed", "start", plan=plan["id"], request_id="1")
        self.assertEqual(self.ask("plan", wish=wish)["plan"]["why_review"], "told_not_to")

    def test_the_click_is_the_yes_a_careful_project_asks_for(self):
        cat = projects.load(self.p)
        (self.work / "AGENTS.md").write_text("Every change needs approval by the owner.\n", encoding="utf-8")
        cat["projects"][0]["approval_rules"] = ["Every change needs approval by the owner."]
        projects.save(self.p, cat)
        (self.work / ".ccx").mkdir()
        (self.work / ".ccx/autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
        plan = self.plan(LINE)
        with mock.patch.dict(os.environ, {"FAKE_WRITE": "a.py=x = 1"}):
            got = self.ask("start", LINE, plan=plan["id"], request_id="1")
        row = self.ended(got["done"]["job"]["id"], LINE)
        self.assertIn(row["state"], ("done", "said_done"), self.ask("job", LINE, id=row["id"]))
        self.assertEqual(row["asked_by"], "line")
