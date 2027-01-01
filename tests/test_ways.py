"""H8/H9: `ccx way` picks how to work by risk (fake CLIs only) and learns who is right the first time per kind."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import ledger, ways  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402

FAKES = Path(__file__).resolve().parent / "fakes"


class WayEnv(Env):
    def setUp(self):
        super().setUp()
        self.env["CCX_GEMINI_BIN"] = str(FAKES / "fake_gemini.py")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True)
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run([*g, "add", "a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "init"], cwd=self.work, check=True)

    def j(self, *args, env=None, code=0):
        r = self.ccx(*args, "--cwd", str(self.work), env={**self.env, **(env or {})})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def prompts(self, agent=None):
        return [c["prompt"] for c in self.calls() if c.get("prompt") and (agent is None or c["agent"] == agent)]


class TestWays(WayEnv):
    def test_low_is_one_agent(self):
        out = self.j("way", "--with", "codex,claude", "change x to 2", env={"FAKE_WRITE": "a.py=x = 2\n"})
        self.assertEqual((out["way"], out["state"]), ("solo", "done"))
        self.assertEqual([s["step"] for s in out["steps"]], ["build"])

    def test_an_acceptance_that_did_not_see_all_of_it_says_so(self):
        out = self.j("way", "--risk", "visible", "--with", "codex,claude", "change x to 2",
                     env={"FAKE_WRITE_CODEX": "a.py=x = 2 #" + "y" * 15000, "FAKE_REVIEW": "pass", "FAKE_NOT_OPENED": "NOT OPENED: a.py"})
        got = out["acceptance"]
        self.assertEqual((got["verdict"], got["status"], got["not_opened"]), ("pass", "not all seen", ["a.py"]))
        self.assertIn("did not open these", got["notes"][0])

    def test_visible_plans_builds_and_accepts_with_one_fix(self):
        out = self.j("way", "--risk", "visible", "--with", "codex,claude", "change x to 2",
                     env={"FAKE_WRITE": "a.py=x = 2\n", "FAKE_REVIEW": "issues,pass"})
        self.assertEqual(out["way"], "plan_build")
        self.assertEqual(out["roles"], {"builder": "codex", "planner": "claude"})
        self.assertEqual([s["step"] for s in out["steps"]], ["plan", "build", "accept", "fix", "accept"])
        self.assertEqual(out["acceptance"]["verdict"], "pass")
        build_prompt = next(x for x in self.prompts("codex") if "change x to 2" in x)
        self.assertIn("## Plan from claude", build_prompt)
        self.assertIn("[step] add helper in util.py", build_prompt)
        accept = [x for x in self.prompts("claude") if "[ccx review" in x]
        self.assertIn("## The plan it was given", accept[0])
        self.assertNotIn("Existing tests edited", accept[0])
        # the fix is a follow-up of the first build: H9 counts that piece as rework
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["review_of"], out["steps"][1]["run_id"])

    def test_a_test_by_the_projects_own_rule_that_is_gone_is_named_to_who_accepts(self):
        (self.work / "pytest.ini").write_text("[pytest]\npython_files = check_*.py\n", encoding="utf-8")
        (self.work / "check_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*g, "add", "pytest.ini", "check_a.py"], cwd=self.work, check=True)
        subprocess.run([*g, "commit", "-qm", "tests"], cwd=self.work, check=True)
        self.j("way", "--risk", "visible", "--with", "codex,claude", "change x to 2",
               env={"FAKE_WRITE_CODEX": "a.py=x = 2\n", "FAKE_DELETE": "check_a.py", "FAKE_REVIEW": "pass"})
        self.assertIn("Existing tests edited: check_a.py", next(x for x in self.prompts("claude") if "[ccx review" in x))

    def test_critical_needs_yes_then_two_versions_and_a_pick(self):
        r = self.ccx("way", "--risk", "critical", "--with", "codex,claude,gemini", "--cwd", str(self.work), "x")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--yes", r.stdout)
        dry = self.j("way", "--risk", "critical", "--with", "codex,claude,gemini", "--dry-run", "x")
        self.assertTrue(dry["needs_yes"])
        self.assertEqual(dry["roles"], {"builder": "codex", "second": "claude", "judge": "gemini"})
        out = self.j("way", "--risk", "critical", "--with", "codex,claude,gemini", "--yes", "change x to 2",
                     env={"FAKE_WRITE": "a.py=x = 2\n"})
        self.assertEqual(out["way"], "two_versions")
        self.assertEqual(out["pick"]["slot"], "B")
        rec = self.hub / "ccx" / "runs" / out["versions"]["A"]["run_id"] / "run.json"
        self.assertTrue(json.loads(rec.read_text(encoding="utf-8"))["route"]["careful"])
        self.assertEqual(out["run_id"], out["versions"]["B"]["run_id"])
        self.assertIn(".ccx-worktrees", out["versions"]["A"]["worktree"].replace("\\", "/"))
        pick = next(x for x in self.prompts("gemini") if ": pick]" in x)
        self.assertIn("## Version A (codex)", pick)


def _run(p, rid, to, kind="code", **extra):
    d = p.runs / rid
    d.mkdir(parents=True, exist_ok=True)
    rec = {"run_id": rid, "to": to, "mode": "write", "state": "done", "route": {"kind": kind}, "ts": time.time(),
           "attempts": [], **extra}
    (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")


class TestGitWaitsForAPerson(unittest.TestCase):
    """#1656: a step whose run was held ends the way: nothing after it, no verdict, no pick."""

    def go(self, choice, at, kind="env"):
        with tempfile.TemporaryDirectory() as t:
            ran = []

            def runner(**kw):
                label = kw.get("label") or ""
                name = ("accept" if label.startswith("review:") else label.rsplit(":", 1)[-1]
                        if label.endswith((":plan", ":pick")) else "build")
                ran.append(name)
                held = len(ran) == at
                summary = {"accept": "REVIEW: pass", "pick": "PICK: A"}.get(name, "done")
                return {"run_id": f"r{len(ran)}", "to": kw["to"], "cwd": t, "ok": not held, "attempts": [],
                        "kind": kind if held else "ok",
                        "result": {"status": "done", "summary": summary, "open_questions": ["[step] a"]},
                        **({"git_config_changed": ["core.pager"], "git_held": ["core.pager"]} if held else {})}
            return ways.run(Paths(Path(t) / "hub"), "task", choice, cwd=Path(t), runner=runner, yes=True), ran

    def test_every_step(self):
        plan = {"way": "plan_build", "roles": {"builder": "codex", "planner": "claude"}}
        two = {"way": "two_versions", "roles": {"builder": "codex", "second": "claude", "judge": "gemini"}}
        for choice, steps in ((plan, ["plan", "build", "accept"]), (two, ["build", "build", "pick"])):
            for at in (1, 2, 3):
                with self.subTest(way=choice["way"], at=at):
                    out, ran = self.go(choice, at)
                    self.assertEqual(ran, steps[:at])
                    self.assertEqual((out["state"], out["git_held"]), ("failed", ["core.pager"]))
                    self.assertIn("ccx held --kind git --ok", out["needs_lead"])
                    if choice is two:
                        self.assertIsNone(out["pick"]["slot"])
                        self.assertIn("core.pager", out["pick"]["why"])
                        self.assertNotIn("merge the picked", out["next"])
                        self.assertNotIn("run_id", out)
        for at in (1, 2, 3):                    # `ccx stop` came as well: still no git command is suggested
            out, _ = self.go(two, at, "user_stopped")
            self.assertEqual((out["state"], out["git_held"], out["pick"]["slot"]), ("stopped", ["core.pager"], None))
            self.assertIn("needs_lead", out["next"])
            self.assertNotIn("git worktree", out["next"])


class TestFixNotStarted(unittest.TestCase):
    def test_the_build_and_what_the_planner_found_stay(self):
        import tempfile
        from ccx import diskroom, ways
        from ccx.config import LimitWrong
        from ccx.delegate import SessionBusy
        from ccx.plan import DayUsedUp, NoRungLeft
        for why in (diskroom.DiskFull("not started: 60 MB more"), DayUsedUp("not started: nothing left today"),
                    NoRungLeft("not started: its plan goes on for money"), SessionBusy("run bld is over, but its agent itself still runs"),
                    LimitWrong("[run] max_usd must be 0")):
            with self.subTest(why=type(why).__name__), tempfile.TemporaryDirectory() as t:
                def runner(**kw):
                    if kw.get("resume_run"):
                        raise why
                    return {"run_id": "acc" if kw["mode"] == "read" else "bld", "to": kw["to"], "cwd": t,
                            "ok": True, "attempts": [], "kind": "ok", "session_id": "s",
                            "result": {"status": "done", "summary": "REVIEW: issues", "open_questions": ["[must] a.py:1 wrong"]}}
                out = ways.run(Paths(Path(t) / "hub"), "task", {"way": "plan_build", "roles": {"builder": "codex", "planner": "claude"}},
                               cwd=Path(t), runner=runner, yes=True)
                self.assertEqual((out["state"], out["run_id"], out["acceptance"]["verdict"]), ("failed", "bld", "issues"), out)
                self.assertIn(str(why), out["error"])
                self.assertEqual(out["next"], "ccx resume bld --brief-file FILE")


class TestLaterStepNotStarted(unittest.TestCase):
    """No space, or no budget or quota left, after a step that worked: what it did is told."""
    def go(self, way, at, error=None, **roles):
        import tempfile
        from ccx import ways
        from ccx.plan import NoRungLeft
        ran = []
        with tempfile.TemporaryDirectory() as t:
            def runner(**kw):
                ran.append(kw["to"])
                if len(ran) == at:
                    raise (error or NoRungLeft)("not started: no money")
                return {"run_id": f"r{len(ran)}", "to": kw["to"], "cwd": t, "ok": True, "attempts": [], "kind": "ok",
                        "result": {"status": "done", "summary": "REVIEW: pass", "open_questions": []}}
            return ways.run(Paths(Path(t) / "hub"), "task", {"way": way, "roles": roles}, cwd=Path(t), runner=runner, yes=True)

    def test_plan_and_build(self):
        roles = {"builder": "codex", "planner": "claude"}
        out = self.go("plan_build", 2, **roles)
        self.assertEqual((out["state"], [x["run_id"] for x in out["steps"]]), ("failed", ["r1", None]))
        self.assertIn("the build step (codex): not started: no money", out["error"])
        self.assertIn("plan", out)
        from ccx.config import LimitWrong                     # a cap in the settings made wrong meanwhile
        self.assertEqual(self.go("plan_build", 2, LimitWrong, **roles)["error"], out["error"])
        with self.assertRaises(LimitWrong):                   # nothing was done yet: the setting is the answer
            self.go("plan_build", 1, LimitWrong, **roles)
        out = self.go("plan_build", 3, **roles)
        self.assertEqual((out["state"], out["run_id"], out["acceptance"]["verdict"], out["acceptance"]["error"]),
                         ("done", "r2", "not-run", "not started: no money"))

    def test_two_versions(self):
        roles = {"builder": "codex", "second": "claude", "judge": "gemini"}
        out = self.go("two_versions", 2, **roles)
        self.assertEqual((out["pick"]["slot"], out["run_id"], list(out["versions"])), ("A", "r1", ["A"]))
        self.assertIn("B was not started: not started: no money", out["pick"]["why"])
        out = self.go("two_versions", 3, **roles)
        self.assertEqual((out["state"], out["pick"]["slot"], out["pick"]["why"], list(out["versions"])),
                         ("failed", None, "not started: no money", ["A", "B"]))
        self.assertIn("compare the worktrees", out["next"])

    def test_a_plain_answer_of_the_judge_picks_nothing(self):          # #2177
        def runner(**kw):
            judge = kw["label"].endswith(":pick")
            return {"run_id": kw["to"], "to": kw["to"], "ok": True, "attempts": [], "kind": "ok", **({"plain_reply": True} if judge else {}),
                    "result": {"status": "partial" if judge else "done", "summary": "PICK: A because it is short", "open_questions": []}}
        with tempfile.TemporaryDirectory() as t:
            out = ways.run(Paths(Path(t) / "hub"), "task", {"way": "two_versions", "roles": {
                "builder": "codex", "second": "claude", "judge": "demo"}}, cwd=Path(t), runner=runner, yes=True)
        self.assertIsNone(out["pick"]["slot"])
        self.assertIn("PICK: A because", out["pick"]["why"])
        self.assertIn("compare the worktrees", out["next"])

    def test_the_first_one_is_refused_as_before(self):
        from ccx.plan import NoRungLeft
        with self.assertRaises(NoRungLeft):
            self.go("plan_build", 1, builder="codex", planner="claude")


class TestTrack(unittest.TestCase):
    def test_first_right_and_rework(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            p = Paths(Path(t))
            p.runs.mkdir(parents=True, exist_ok=True)
            _run(p, "a1", "codex")                                   # right first time
            _run(p, "a2", "codex")                                   # needed a follow-up
            _run(p, "a3", "codex", resumed_from="a2")
            _run(p, "a4", "codex")                                   # judged wrong
            _run(p, "a5", "codex")                                   # never judged: not counted
            _run(p, "b1", "claude", kind="read")
            _run(p, "r1", "claude", label="review:a1", ephemeral=True)  # internal: not a piece
            for rid, ok in (("a1", True), ("a3", True), ("a4", False), ("b1", True)):
                ledger.append_event(p, {"type": "verify", "run_id": rid, "ok": ok, "ts": time.time()})
            tr = ways.track(p)
            c = tr["code"]["codex"]
            self.assertEqual((c["pieces"], c["judged"]), (4, 3))
            self.assertAlmostEqual(c["first_right"], 1 / 3, places=3)
            self.assertAlmostEqual(c["rework"], 2 / 3, places=3)
            self.assertFalse(c["enough"])
            self.assertEqual(tr["read"]["claude"]["first_right"], 1.0)
            self.assertNotIn("r1", [x["run_id"] for x in ways.pieces(p)])

    def test_a_piece_another_agent_carried_on_is_one(self):
        from ccx import accuracy
        with tempfile.TemporaryDirectory() as td:
            p = Paths(Path(td))
            def went(rid, to, sid, ok=None, **more):
                _run(p, rid, to, **more)
                ledger.append_event(p, {"run_id": rid, "to": to, "sessions": [sid], "session_id": sid, "ts": time.time()})
                if ok is not None:
                    ledger.append_event(p, {"type": "verify", "run_id": rid, "ok": ok})
            on = {"kind": "code", "p": 0.9, "carried_on": {"from": "claude", "session": "s1"}}
            went("20260101-000001-a", "claude", "s1", False, route={"kind": "code", "p": 0.9})
            went("20260101-000002-b", "codex", "s2", True, route=on)
            went("20260101-000003-c", "codex", "s3", True, route={**on, "carried_on": {"session": "the-person's"}})
            a, c = sorted(ways.pieces(p), key=lambda x: x["run_id"])
            self.assertEqual((a["agent"], a["ok"], a["follow_ups"], a["first_right"]), ("claude", True, 1, False))
            self.assertEqual((c["run_id"][-1], c["first_right"]), ("c", True))         # not from a run of ccx's: its own
            got = accuracy.calibration([a], time.time())["this"]
            self.assertEqual((got["n"], got["brier"]), (1, 0.81))

    def test_a_damaged_row_does_not_stop_it(self):
        with tempfile.TemporaryDirectory() as td:
            p = Paths(Path(td))
            ledger.append_event(p, {"run_id": "20260101-000000-z", "to": "codex", "sessions": 5, "ts": time.time()})
            _run(p, "20260101-000001-a", "codex", route={"kind": "code", "carried_on": {"session": "s1"}})
            self.assertEqual(len(ways.pieces(p)), 1)

    def test_an_answer_to_a_message_is_no_follow_up(self):
        with tempfile.TemporaryDirectory() as td:
            p = Paths(Path(td))
            route = {"kind": "code", "p": 0.9}
            _run(p, "20260101-000001-a", "codex", route=route)
            ledger.append_event(p, {"type": "verify", "run_id": "20260101-000001-a", "ok": True})
            _run(p, "20260101-000002-b", "codex", route=route, resumed_from="20260101-000001-a", resume_chain=0)
            a, = ways.pieces(p)
            self.assertEqual((a["follow_ups"], a["first_right"]), (0, True))
            _run(p, "20260101-000003-c", "codex", route=route, resumed_from="20260101-000002-b", resume_chain=1)
            self.assertEqual([x["follow_ups"] for x in ways.pieces(p)], [1])      # work that went on after it is one

    def test_a_new_task_in_a_resumed_session_is_its_own_piece(self):
        """`continued`: another task in the same session. Its verdict was given to the task before it as well."""
        from ccx import accuracy
        with tempfile.TemporaryDirectory() as td:
            p = Paths(Path(td))
            route = {"kind": "code", "p": 0.9}
            _run(p, "20260101-000001-a", "codex", route=route)
            _run(p, "20260101-000002-b", "codex", route=route, resumed_from="20260101-000001-a", continued=True)
            ledger.append_event(p, {"type": "verify", "run_id": "20260101-000002-b", "ok": False})
            self.assertEqual({x["run_id"][-1]: x["judged"] for x in ways.pieces(p)}, {"a": False, "b": True})
            _run(p, "20260101-000003-c", "codex", route=route, resumed_from="20260101-000002-b", ok=False)      # b's fix
            _run(p, "20260101-000004-d", "codex", route=route, resumed_from="20260101-000003-c")                # and its
            ledger.append_event(p, {"type": "verify", "run_id": "20260101-000004-d", "ok": True})
            a, b = sorted(ways.pieces(p), key=lambda x: x["run_id"])
            self.assertEqual((a["judged"], a["follow_ups"]), (False, 0))
            self.assertEqual((b["judged"], b["ok"], b["follow_ups"], b["first_right"]), (True, True, 2, False))
            # right in the end, not by what routing picked for it at first, which was judged wrong
            got = accuracy.calibration(ways.pieces(p), time.time())["this"]
            self.assertEqual((got["n"], got["brier"]), (1, 0.81))
            ledger.append_event(p, {"type": "verify", "run_id": "20260101-000002-b", "ok": True})      # it was, and was added to
            self.assertEqual(accuracy.calibration(ways.pieces(p), time.time())["this"]["brier"], 0.01)

    def test_tiers_apart_and_evals_left_out(self):
        # H9: a cheap tier's misses are seen apart from the strong one's; evaluation runs don't count by default
        import tempfile
        rung = lambda r: [{"rung": r}]  # noqa: E731
        with tempfile.TemporaryDirectory() as t:
            p = Paths(Path(t))
            p.runs.mkdir(parents=True, exist_ok=True)
            _run(p, "c1", "codex", attempts=rung("codex:luna:low"))
            _run(p, "c2", "codex", attempts=[{"rung": "codex:luna:low"}, {"rung": "codex:gpt-6:high"}])
            _run(p, "c3", "codex", attempts=rung("codex:gpt-6:high"))
            _run(p, "e1", "codex", label="eval-7c:r1:x", attempts=rung("codex:luna:low"))
            _run(p, "e2", "codex", route={"kind": "code", "no_ab": True}, attempts=rung("codex:luna:low"))
            for rid, ok in (("c1", False), ("c2", True), ("c3", True), ("e1", False), ("e2", False)):
                ledger.append_event(p, {"type": "verify", "run_id": rid, "ok": ok, "ts": time.time()})
            c = ways.track(p)["code"]["codex"]
            self.assertEqual((c["judged"], c["first_right"]), (3, round(2 / 3, 3)))
            self.assertEqual({k: (v["judged"], v["first_right"]) for k, v in c["tiers"].items()},
                             {"luna:low": (1, 0.0), "gpt-6:high": (2, 1.0)})      # the tier that finished it
            c = ways.track(p, include_evals=True)["code"]["codex"]
            self.assertEqual((c["judged"], c["tiers"]["luna:low"]["judged"]), (5, 3))

    def test_choose_uses_the_record(self):
        good = {"judged": 10, "first_right": 0.9, "rework": 0.1, "enough": True}
        weak = {"judged": 10, "first_right": 0.3, "rework": 0.6, "enough": True}
        c = ways.choose("low", "code", {"code": {"codex": weak, "claude": good}}, ["codex", "claude"])
        self.assertEqual((c["way"], c["roles"]["builder"]), ("solo", "claude"))       # the better one builds
        c = ways.choose("low", "code", {"code": {"codex": weak, "claude": weak}}, ["codex", "claude"])
        self.assertEqual(c["way"], "plan_build")                                       # weak builder gets a planner
        self.assertEqual(c["roles"]["planner"], "claude")
        few = {"judged": 2, "first_right": 1.0, "rework": 0.0, "enough": False}
        c = ways.choose("low", "code", {"code": {"claude": few}}, ["codex", "claude"])
        self.assertEqual(c["roles"]["builder"], "codex")                               # too few: order stays
        c = ways.choose("visible", "code", {}, ["codex"])
        self.assertEqual(c["way"], "solo")                                             # one vendor only


if __name__ == "__main__":
    unittest.main()
