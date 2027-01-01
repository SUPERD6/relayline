"""`plan` and `start` of the one interface (ccx/apistart.py, ccx/apidoes.py) with fake AIs: nothing starts before `start`, what
starts is what was shown, and a request sent twice starts one job."""
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from ccx import apiread, apispec, apistart, config, folders, ledger, modules, projects, quota, viewdata
from ccx.api import Caller
from ccx.commands.ui import _opened_in
from ccx.config import Paths
from ccx.lang import table
from _api_answers import answer_faults
from test_adapters import FAKES, AdapterEnv
from test_api_reads import Api
from test_modules import on, plugin, put

SPEC = apispec.load()
ME, LINE = Caller("person"), Caller("line")


NO_RECORD = tuple(words["api_no_record_yet"].replace("{job}", "") for words in table().values())
AWAITED = tuple(viewdata.BackgroundStart(None, 0, False).title(lang) for lang in table())


def recorded(call, seconds=60):
    """The answer of `call`, asked again with the same request while a job that it started has no record yet, as that answer says to
    (a busy machine may take longer than the call waits). Every other answer is given back at once."""
    until, began = time.monotonic() + seconds, False
    while True:
        answer = call()
        error = answer.get("error") or {}
        code, said = error.get("code"), error.get("say", "")
        began = code == "unsure" and said.endswith(NO_RECORD) or began and code == "unreadable" and said in AWAITED
        if not began or time.monotonic() > until:
            return answer
        time.sleep(0.2)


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
        return viewdata.project_key(viewdata.shown_project(Path(folder)))

    def ask(self, name, caller=ME, **args):
        answer = recorded(lambda: self.api.call(name, args, caller))
        self.assertEqual(answer_faults(SPEC, name, answer), [])
        self.assertTrue(answer["ok"], answer)
        return answer["data"]

    def no(self, code, name, caller=ME, **args):
        answer = self.api.call(name, args, caller)
        self.assertEqual(answer_faults(SPEC, name, answer), [])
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


class TestRecorded(unittest.TestCase):
    def asked(self, *answers, **how):
        """(the answer, how often it was asked)."""
        call = mock.Mock(side_effect=answers)
        return recorded(call, **how), call.call_count

    def test_only_a_job_without_a_record_yet_is_asked_for_again(self):
        ok = {"ok": True, "data": {}}
        for late, awaited in zip(NO_RECORD, AWAITED):
            late, awaited = ({"ok": False, "error": {"code": c, "say": s}} for c, s in (("unsure", "r1" + late), ("unreadable", awaited)))
            with self.subTest(late["error"]["say"]), mock.patch("time.sleep"):
                self.assertEqual(self.asked(late, awaited, awaited, ok), (ok, 4))
                self.assertEqual(self.asked(awaited, ok), (awaited, 1))             # nothing was started just now
                for code, say in (("unsure", "the store is in use"), ("cannot", late["error"]["say"]), ("unreadable", "a damaged record"),
                                  *(("unreadable", viewdata.BackgroundStart(None, 0, True).title(lang)) for lang in table())):      # its process is gone
                    other = {"ok": False, "error": {"code": code, "say": say}}
                    self.assertEqual(self.asked(other, ok), (other, 1))
                    self.assertEqual(self.asked(late, other, ok), (other, 2))
                self.assertEqual(self.asked(late, seconds=-1), (late, 1))           # not for ever


class TestPlan(Calls):
    def test_a_wish_becomes_the_line_and_starts_nothing(self):
        got = self.ask("plan", wish={"task": "修一下翻页少一条的毛病", "to": {"agent": "codex"}, "reviewer": {"agent": "claude"}}, lang="zh")
        plan = got["plan"]
        self.assertEqual((plan["by"]["agent"], plan["reviewer"]["agent"], plan["why"], plan["why_review"], plan["mode"], plan["project"]["id"]),
                         ("codex", "claude", "named", "named", "write", self.pid))
        self.assertEqual(plan["title"], "修一下翻页少一条的毛病")
        self.assertEqual((plan["cost"], plan["why_cost"], plan["can_undo"]), ({}, "too_few", "yes"))
        self.assertGreater(plan["until"], time.time() + 600)
        self.assertEqual(self.runs(), [])

    def test_a_named_one_costs_what_its_earlier_jobs_did(self):
        wish = {"task": "fix the pager in list.py", "to": {"agent": "claude", "model": "sonnet"}}
        self.p.ledger.parent.mkdir(parents=True, exist_ok=True)

        def ran(*costs, mode="write", rung="claude:sonnet:low", **more):
            with self.p.ledger.open("a", encoding="utf-8", newline="") as f:
                f.writelines(json.dumps({"run_id": f"r{x}", "mode": mode, "rungs": [rung], "ae_usd": x, "ts": 1.0, **more}) + "\n" for x in costs)
        ran(.1, .2, .3, .4)
        ran(9, mode="read"), ran(9, rung="claude:opus:low"), ran(9, label="eval-x"), ran(9, ae_unknown=1), ran(0), ran(9, label="review: x")
        ran(9, rungs=["claude:haiku:low", "claude:sonnet:low"])                  # two models worked: not what one costs
        plan = self.ask("plan", wish=wish)["plan"]
        self.assertEqual((plan["cost"], plan["why_cost"], "cost_unknown" in plan["notes"]), ({}, "too_few", True))
        ran(.5)
        plan = self.ask("plan", wish=wish)["plan"]
        self.assertEqual((plan["cost"], plan["why_cost"], plan["cost_low"], plan["cost_high"], plan["cost_runs"]), ({"usd": .3}, "earlier", .2, .4, 5))
        self.assertNotIn("cost_unknown", plan["notes"])
        ran(1, label=5)                                    # a damaged line costs the price, not the plan
        self.assertEqual(self.ask("plan", wish=wish)["plan"]["why_cost"], "too_few")

    def test_no_price_is_said_as_that(self):
        costs = apistart.Plans(apiread.Reads(self.p))._costs({"agent": "antigravity", "model": "gemini-x"}, "write", None)
        self.assertEqual(costs, {"cost": {}, "why_cost": "no_price"})

    def test_nobody_named(self):
        plan = self.ask("plan", wish={"task": "fix the pager in list.py"})["plan"]
        self.assertEqual((plan["why_review"], "check" in plan), ("no_check", False))
        self.assertNotEqual(plan["reviewer"]["agent"], plan["by"]["agent"])
        read = self.ask("plan", wish={"task": "what does list.py do?"})["plan"]
        self.assertEqual((read["mode"], read["why"], read["why_review"], "reviewer" in read), ("read", "read", "read", False))

    def test_what_checks_it_is_said_as_it_is(self):
        """Without a check ccx tests nothing, and has a small change reviewed too, up to so many a day."""
        wish = {"task": "fix the pager in list.py"}
        plan = self.ask("plan", wish={**wish, "check": "fine"})["plan"]
        self.assertEqual((plan["check"], plan["why_review"]), ("fine", "if_big"))
        ledger.append_event(self.p, {"type": "weak_review", "ts": time.time()})
        self.settings("[review]\nweak_daily = 2\n")
        self.assertEqual(self.ask("plan", wish=wish)["plan"]["why_review"], "no_check")
        self.settings("[review]\nweak_daily = 1\n")
        self.assertEqual(self.ask("plan", wish=wish)["plan"]["why_review"], "if_big")
        self.settings("[review]\nweak = false\n")
        self.assertEqual(self.ask("plan", wish=wish)["plan"]["why_review"], "if_big")

    def settings(self, text=""):
        self.p.user_tiers.write_text(text, encoding="utf-8")
        self.api = Api(self.p)

    def with_antigravity(self):
        bin_ = mock.patch.dict(os.environ, {"CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")})
        bin_.start()
        self.addCleanup(bin_.stop)

    def test_out_of_quota_is_only_said_of_the_quota(self):
        self.with_antigravity()
        wish = {"task": "fix the pager in list.py", "to": {"agent": "antigravity"}}
        for more in ("", '[tiers.T4]\nantigravity = { model = "m4", effort = "default" }\n'):        # none, or not for every tier
            self.settings(more)
            plan = self.ask("plan", wish=wish)["plan"]
            self.assertEqual((plan["by"]["agent"], "quota_out" in plan["notes"]), ("antigravity", False))
        self.settings()
        quota.log_stop(self.p, "r", {"agent": "antigravity", "model": "default", "retry_after": time.time() + 3600}, {})
        self.assertIn("quota_out", self.ask("plan", wish=wish)["plan"]["notes"])
        row = next(x for x in self.ask("look")["agents"] if x["agent"] == "antigravity")
        self.assertEqual((row["usable"], "fix" in row), ("no", False))         # a model would not help

    def test_nobody_signed_in_is_said(self):
        with self.p.ledger.open("a", encoding="utf-8") as f:
            for who in ("codex", "claude"):
                f.write(json.dumps({"run_id": "r-" + who, "ts": time.time() - 1, "ok": False, "kind": "auth", "to": who,
                                    "rungs": [f"{who}:m:medium"], "ae_by_agent": {}}) + "\n")
        notes = self.ask("plan", wish={"task": "fix the pager in list.py"})["plan"]["notes"]
        self.assertEqual({"signed_out", "quota_out"} & set(notes), {"signed_out"})

    def test_a_reviewer_without_a_model(self):
        self.with_antigravity()
        wish = {"task": "fix the pager in list.py", "to": {"agent": "codex"}, "reviewer": {"agent": "antigravity"}}
        for more in ("", '[tiers.T4]\nantigravity = { model = "m4", effort = "default" }\n'):        # it reviews with the one of T1
            self.settings(more)
            self.assertRegex(self.no("cannot", "plan", wish=wish, lang="zh"), "antigravity 没有审查用的型号：在 .*tiers.toml 的 T1 里")
            self.no("cannot", "plan", wish={**wish, "reviewer": {"agent": "antigravity", "effort": "high"}})
        self.p.user_tiers.write_text('[tiers.T1]\nantigravity = { model = "m1", effort = "default" }\n', encoding="utf-8")
        self.assertEqual(self.ask("plan", wish=wish)["plan"]["reviewer"]["model"], "m1")             # at once, as it was told
        self.settings()
        for more in ({"mode": "read"}, {"tell_first": True}, {"no_review": True}):                      # nobody reviews
            self.assertIn("plan", self.ask("plan", wish={**wish, **more}), more)
        got = self.ask("plan", wish={**wish, "to": {"agent": "antigravity"}})                          # asked first
        self.assertIn("ask", got)
        self.settings('[review]\nalso = ["antigravity:mm:high"]\n[security]\nallowed_models = ["codex:other", "antigravity:mm"]\n')
        self.assertNotIn("antigravity", self.no("cannot", "plan", wish=wish))      # it has one; the refusal is about codex

    def test_a_reviewer_with_an_effort_and_no_model(self):
        wish = {"task": "fix the pager in list.py", "to": {"agent": "codex"}}
        plain = self.ask("plan", wish={**wish, "reviewer": {"agent": "claude"}})["plan"]["reviewer"]
        got = self.ask("plan", wish={**wish, "reviewer": {"agent": "claude", "effort": "low"}})["plan"]["reviewer"]
        self.assertEqual(got, {**plain, "effort": "low"})
        self.settings('[security]\nallowed_models = ["claude:none", "codex:*"]\n')
        said = [self.no("cannot", "plan", wish={**wish, "reviewer": {"agent": "claude", **more}}) for more in ({}, {"effort": "low"})]
        self.assertEqual(said[0], said[1])                  # the reason, not how to write it

    def test_who_is_left_out_takes_no_part(self):
        first = self.ask("plan", wish={"task": "fix the pager in list.py"})["plan"]
        for who in (first["by"]["agent"], first["reviewer"]["agent"]):
            with self.subTest(who):
                plan = self.ask("plan", wish={"task": "fix the pager in list.py", "not_these": [who]})["plan"]
                self.assertNotIn(who, (plan["by"]["agent"], plan.get("reviewer", {}).get("agent")))

    def test_what_only_a_person_picks_is_not_picked(self):
        """A module nobody tried with a real account, turned on: named it does the work, else ccx says that nobody is left."""
        put(self.hub / "modules")
        self.env["CCX_DEMO_BIN"] = str(FAKES / "fake_acp.py")
        self.assertEqual(self.ccx("config", "set", "modules.on", "demo").returncode, 0)
        task = {"task": "fix the pager in list.py"}
        with mock.patch.dict(os.environ, {"CCX_DEMO_BIN": self.env["CCX_DEMO_BIN"]}), on(modules.check(plugin(), "demo", set(), "0.8.2")), \
                mock.patch.object(apistart, "NAMES", (*apistart.NAMES, "demo")), mock.patch.object(config, "DELEGATE_AGENTS", (*config.DELEGATE_AGENTS, "demo")):
            others = [x["agent"] for x in self.ask("look")["agents"] if x["agent"] != "demo"]
            self.assertIn("only when you name it", self.no("cannot", "plan", wish={**task, "not_these": others}))
            self.assertEqual(self.ask("plan", wish={**task, "to": {"agent": "demo"}})["plan"]["by"]["agent"], "demo")
            plan = self.ask("plan", wish={**task, "not_these": [x for x in others if x != "claude"]})["plan"]
            self.assertEqual((plan["by"]["agent"], plan["why"] == "only_one"), ("claude", False))          # demo could, too
            ask = self.ask("plan", wish={**task, "reviewer": {"agent": "claude"}, "not_these": [x for x in others if x != "claude"]})["ask"]
            self.assertIn("review:demo", [o["key"] for o in ask["options"]])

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
        task, ai = "fix the pager in list.py", Caller("ai", "claude", self.work)

        def keys(wish, caller=ME, **more):
            got = self.ask("plan", caller, wish={"task": task, **wish}, **more)
            self.assertNotIn("plan", got)
            self.assertTrue(all(o["say"] and "{" not in o["say"] for o in got["ask"]["options"]) and "{" not in got["ask"]["ask"])
            return [o["key"] for o in got["ask"]["options"]]

        def then(wish, picked):
            got = self.ask("plan", wish={"task": task, **wish}, picked=picked)
            return got["wish"], got.get("plan")
        gone = {"to": {"agent": "nobody"}}
        self.assertEqual((set(keys(gone)) >= {"do:codex", "do:claude", "any"}, keys(gone)[-1]), (True, "any"))
        self.assertEqual(then(gone, "do:claude")[1]["by"]["agent"], "claude")
        self.assertNotIn("to", then(gone, "any")[0])
        self.no("bad_request", "plan", wish={"task": task, **gone}, picked="do:nobody")
        self.no("bad_request", "plan", wish={"task": task}, picked="any")

        same = {"to": {"agent": "codex"}, "reviewer": {"agent": "codex"}}
        self.assertEqual((keys(same)[-1], "review:claude" in keys(same), "review:codex" in keys(same)), ("no_review", True, False))
        self.assertEqual(then(same, "review:claude")[1]["reviewer"]["agent"], "claude")
        self.assertEqual(then(same, "no_review")[1]["why_review"], "told_not_to")
        self.assertNotIn("no_review", keys(same, ai))                  # not an AI's to say
        self.no("bad_request", "plan", ai, wish={"task": task, **same}, picked="no_review")
        self.assertIn("plan", self.ask("plan", wish={"task": "what is this?", "mode": "read", **same}))

        model = {"to": {"agent": "claude", "model": "opuss"}}
        self.assertEqual((keys(model)[-1], "do:claude:opus" in keys(model)), ("as_typed", True))
        self.assertEqual(then(model, "do:claude:opus")[1]["by"]["model"], "opus")
        self.assertEqual(then(model, "as_typed")[1]["by"]["model"], "opuss")
        self.no("bad_request", "plan", wish={"task": task, "to": {"agent": "codex"}, "not_these": ["codex"]})
        self.no("bad_request", "plan", wish={"task": task, "reviewer": {"agent": "codex"}, "not_these": ["codex"]})
        both = {**model, "reviewer": {"agent": "claude"}}  # two questions, one after the other
        wish = then(both, "review:codex")[0]
        plan = self.ask("plan", wish=wish, picked="as_typed")["plan"]
        self.assertEqual((plan["by"]["model"], plan["reviewer"]["agent"]), ("opuss", "codex"))
        for who in ("codex", "claude"):                    # nobody is named to do it: not the one that is to review it
            plan = self.ask("plan", wish={"task": task, "reviewer": {"agent": who}})["plan"]
            self.assertNotEqual((plan["by"]["agent"], plan["reviewer"]["agent"]), (who, who))

    def test_which_project(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        pid = self.known(other, "Harbour")
        self.assertEqual(self.ask("plan", wish={"task": "fix the pager in Harbour"}, open=self.pid)["project"], pid)
        self.assertEqual(self.ask("plan", wish={"task": "fix the pager"}, open=self.pid)["project"], self.pid)
        self.assertEqual(self.ask("plan", wish={"task": "fix the pager in Harbour"}, project=self.pid)["project"], self.pid)
        got = self.ask("plan", wish={"task": "fix the pager"})
        self.assertEqual({o["key"] for o in got["ask"]["options"]}, {pid, self.pid})
        got = self.ask("plan", wish=got["wish"], picked=pid)
        self.assertEqual((got["project"], got["plan"]["can_undo"]), (pid, "no"))            # it is no git repository
        self.assertIn("no_undo", got["plan"]["notes"])
        for wish in (got["wish"], {**got["wish"], "reviewer": {"agent": "claude"}}):
            plan = self.ask("plan", wish=wish, picked=pid)["plan"]
            self.assertEqual(("reviewer" in plan, plan["why_review"]), (False, "no_git"))         # nobody could see what changed
        (other / "part").mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True)                             # and a folder in a repository is in git
        self.assertTrue(folders.in_git(other / "part"))
        self.assertNotEqual(self.ask("plan", wish=got["wish"], picked=pid)["plan"]["why_review"], "no_git")
        plan = self.ask("plan", wish={"task": "what is in the pager?"}, picked=pid)["plan"]
        self.assertEqual(plan["why_review"], "read")
        self.no("not_found", "plan", wish={"task": "fix the pager"}, project="p-000000")

    def folder(self, *names, mark="AGENTS.md"):
        d = Path(self.tmp.name).joinpath(*names)
        d.mkdir(parents=True)
        if mark:
            (d / mark).write_text("x", encoding="utf-8")
        return d

    def test_a_project_no_scan_has_seen_is_not_passed_over_for_the_open_one(self):
        beside = self.folder(self.work.parent.relative_to(self.tmp.name), "newproj")
        got = self.ask("plan", wish={"task": "把 newproj 的首页标题改成 hello"}, open=self.pid)
        self.assertEqual((got.get("project"), Path(got["plan"]["project"]["folder"]).name), (viewdata.project_key(beside.resolve()), "newproj"))
        self.assertIn(got["project"], [x["id"] for x in self.ask("look")["projects"]])           # from now on it can be picked
        self.assertEqual(self.ask("plan", wish={"task": "fix the pager"}, open=self.pid)["project"], self.pid)
        # both are named, or a folder that only may be one: asked, with the folder first
        self.known(self.folder("shop"), "Harbour")
        self.assertIn("ask", self.ask("plan", wish={"task": "copy the pager of newproj to Harbour"}, open=self.pid))
        roots = self.folder("roots", mark=None)
        self.folder("roots", "bakery", mark=None)
        self.folder("elsewhere", "pantry", mark=None)
        self.p.user_tiers.write_text(f"[projects]\nroots = [{json.dumps(str(roots))}]\n", encoding="utf-8")
        self.api = Api(self.p)
        for _ in range(2):
            got = self.ask("plan", wish={"task": "change the title of bakery"}, open=self.pid)
            self.assertEqual(got["ask"]["options"][0]["say"], "bakery")
        got = self.ask("plan", wish=got["wish"], picked=got["ask"]["options"][0]["key"], open=self.pid)
        self.assertEqual(got["plan"]["project"]["name"], "bakery")
        # made a moment ago beside a project, and still empty: asked about, with the open one to pick too; not one of long ago
        fresh, old = self.folder("site", mark=None), self.folder("attic", mark=None)
        os.utime(old, (1e9, 1e9))
        for i in range(7):
            self.known(self.folder(f"other{i}"), f"Other{i}")
        options = [x["say"] for x in self.ask("plan", wish={"task": "在 site 里做个网页"}, open=self.pid)["ask"]["options"]]
        self.assertEqual((options[0], self.work.name in options[:2], fresh.name), ("site", True, "site"))
        for word in ("attic", "pantry", "tests", "nowhere"):         # not under a root and no mark; never a project's name; not there
            self.assertEqual(self.ask("plan", wish={"task": f"change the title of {word}"}, open=self.pid)["project"], self.pid)

    def test_two_folders_with_one_name_are_told_apart(self):
        self.known(self.folder("client", "shop"), "shop")
        self.folder("shop")
        options = self.ask("plan", wish={"task": "fix the pager of shop"}, open=self.pid)["ask"]["options"]
        self.assertEqual({x["say"] for x in options[:2]}, {"client/shop", self.work.parent.name + "/shop"})
        for x in options[:2]:
            got = self.ask("plan", wish={"task": "fix the pager of shop"}, picked=x["key"])
            self.assertEqual(got["plan"]["project"]["name"], x["say"])
            self.assertEqual(self.ask("plan", wish={"task": f"fix the pager of {x['say']}"})["project"], x["key"])
        self.known(self.folder("elsewhere", "client", "shop"), "shop")
        names = [x["name"] for x in self.ask("look")["projects"] if x["name"].endswith("shop")]
        self.assertEqual(len(set(names)), 3, names)
        self.assertEqual({x["say"] for x in self.ask("plan", wish={"task": "fix the pager of shop"}, open=self.pid)["ask"]["options"][:3]}, set(names))

    def test_a_folder_that_was_left_out_or_is_a_worktree_is_no_new_project(self):
        secret = self.folder("roots", "secret")
        subprocess.run(["git", "worktree", "add", "-q", str(self.work.parent / "side")], cwd=self.work, check=True, capture_output=True)
        self.p.user_tiers.write_text(f"[projects]\nroots = [{json.dumps(str(secret.parent))}]\nexclude = [{json.dumps(str(secret))}]\n", encoding="utf-8")
        self.api = Api(self.p)
        for word in ("secret", "side"):
            self.assertEqual(self.ask("plan", wish={"task": f"change the title of {word}"}, open=self.pid)["project"], self.pid)

    def test_no_project_at_all(self):
        projects.save(self.p, {"projects": []})
        self.api = Api(self.p)
        for lang in ("en", "zh"):
            ask = self.ask("plan", wish={"task": "change the title"}, lang=lang)["ask"]
            self.assertEqual(ask["options"], [])
            self.assertIn("`ccx ui --project ", ask["yourself"])
        # the folder the page was opened in is one, and the work goes there
        self.api = Api(self.p, here=self.work)
        row, = self.ask("look")["projects"]
        self.assertEqual((row["id"], row["here"], row["git"]), (self.pid, True, True))
        self.assertEqual(self.ask("plan", wish={"task": "change the title"})["project"], self.pid)

    def test_where_the_page_was_opened(self):
        plain, home = self.folder("plain", mark=None), self.folder("home", mark=".git")
        inside = self.work / "deep"
        inside.mkdir()

        def opened(at, said=None):
            with mock.patch("ccx.commands.ui.Path.cwd", return_value=at), mock.patch("pathlib.Path.home", return_value=home):
                return _opened_in(said)
        self.assertEqual([opened(self.work), opened(inside), opened(plain), opened(home)], [self.work.resolve(), self.work.resolve(), None, None])
        self.assertEqual(opened(home, str(plain)), plain.resolve())          # --project says it is one

    def test_a_key_is_not_kept(self):
        key = "sk-ant-" + "a1B2" * 12
        self.no("secret", "plan", wish={"task": f"use {key} to call it"})
        self.assertNotIn(key.encode(), b"".join(f.read_bytes() for f in self.p.state.rglob("*") if f.is_file()))
        self.assertIn("plan", self.ask("plan", wish={"task": f"use {key} to call it"}, not_secret=True))
        ai = Caller("ai", "claude", self.work)
        self.no("secret", "plan", ai, wish={"task": f"use {key} to call it"}, not_secret=True)
        self.no("not_allowed", "plan", ai, wish={"task": "fix x", "no_review": True})

    def test_bad_wishes(self):
        for wish in ({"task": "x", "to": {"agent": "a b"}}, {"task": "x" * 30000}, {"task": "x", "check": "rm -rf ."}, {"task": " "}, {}):
            self.no("bad_request", "plan", wish=wish)
        self.no("bad_request", "plan", text="fix x")       # sentences are for who asks to make sense of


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
        with mock.patch("ccx.apistart.Starts.dry", lambda s, a, *_: real(s, a) | {"first_rung": "claude:opus:high"}):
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
