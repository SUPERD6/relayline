"""#1200: "分工做" end to end with fake CLIs — a three-piece split plan goes from the split table through
`ccx q add --plan`, `ccx q run`, `ccx q accept` to every piece landed and judged. Cases: all succeed, one fails,
two pieces edit the same file, only one vendor installed. Never a real CLI."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import ROOT  # noqa: E402
from test_queue_pipeline import QEnv  # noqa: E402

SPLIT = ROOT / "skills" / "task-split" / "scripts" / "split_plan.py"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def has(name: str) -> dict:
    """A check that passes when the file is there (a plan's check runs no command unless check.plan_commands lists
    it: ccx/plan_check.py)."""
    return {"file_exists": name}


def piece(pid: str, out: str, *, to=None, deps=(), files=None, fail=False, by=None) -> dict:
    """One piece of the plan; its brief tells the fake CLI what to write (tests/fakes/fake_marks.py)."""
    p = {"id": pid, "title": f"make {out}", "minutes": 20, "mode": "write",
         "brief": f"Create {out}. WRITE[{out}={pid} done]" + (" FAILPIECE" if fail else ""),
         "files": files or [out], "check": has(out)}
    if to:
        p["to"] = to
    if deps:
        p["depends_on"] = list(deps)
    if by:
        p["by"] = by
    return p


class SplitEnv(QEnv):
    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        (self.work / "README.md").write_text("project\n", encoding="utf-8")   # no .gitignore: the plan file must not
        self.git("add", "README.md")                                         # make the folder look dirty by itself
        self.git("commit", "-qm", "base")
        self.git("checkout", "-q", "-b", "work")        # main/master are protected: accept lands on a work branch

    def tearDown(self):
        wts = [l[9:] for l in self.git("worktree", "list", "--porcelain").splitlines() if l.startswith("worktree ")]
        for wt in wts[1:]:
            subprocess.run(["git", "worktree", "remove", "--force", wt], cwd=self.work, capture_output=True)
        super().tearDown()

    def git(self, *args):
        r = subprocess.run([*GIT, *args], cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip()

    def plan_file(self, plan: dict) -> Path:
        """Where project-manager section 7 keeps the split plan: under .ccx/, which a clean-folder check skips, so
        parallel writers still get a worktree each (review M1: a plan.json in the folder made it look dirty)."""
        f = self.work / ".ccx" / "split-plan.json"
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(plan), encoding="utf-8")
        return f

    def plan(self, plan, code=0):
        return self.q("add", "--plan", str(self.plan_file(plan)), code=code)

    def table(self, plan: dict, lang="en") -> str:
        f = self.plan_file(plan)
        r = subprocess.run([sys.executable, str(SPLIT), "check", str(f), "--lanes", "3", "--table", lang],
                           capture_output=True, text=True, encoding="utf-8",
                           env={**self.env, "TASK_SPLIT_HOME": str(self.work.parent / "ts")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def dispatch(self, plan: dict, env=None) -> dict:
        """What the skill does after the table: queue the plan, run what is ready."""
        ids = self.plan(plan)["ids"]
        self.ran = self.q("run", "--max", "3", env=env)
        return ids

    def uninstall_claude(self):
        """Claude not installed, the same on every OS: no CCX_CLAUDE_BIN, no locating it elsewhere, and no PATH folder
        that holds a `claude` (a bare name in CCX_CLAUDE_BIN counts as installed outside Windows)."""
        self.env.pop("CCX_CLAUDE_BIN", None)
        self.env["CCX_NO_LOCATE"] = "1"
        names = ("claude", "claude.cmd", "claude.exe", "claude.bat", "claude.ps1")
        self.env["PATH"] = os.pathsep.join(d for d in self.env.get("PATH", "").split(os.pathsep)
                                           if d and not any(os.path.exists(os.path.join(d, n)) for n in names))

    def agents(self) -> dict:
        return {i: it.get("agent") for i, it in self.items().items()}


class TestThreePieces(SplitEnv):
    def plan3(self, **kw):
        return {"title": "three pieces", "pieces": [
            piece("api", "api.txt", to="codex", by="person"),
            piece("ui", "ui.txt", to="claude", by="person", fail=kw.get("ui_fails", False)),
            piece("docs", "docs.txt", deps=("api", "ui"), by="route")]}

    def test_all_succeed_from_table_to_every_piece_landed(self):
        plan = self.plan3()
        # "最后互相审": a read piece by the other vendor after the piece it reviews (project-manager section 7)
        plan["pieces"].append({"id": "rev", "title": "review api", "minutes": 10, "mode": "read", "to": "claude",
                               "depends_on": ["api"], "files": [], "by": "person",
                               "brief": "Review the change made for api against its task; list must-fix items."})
        t = self.table(plan)
        self.assertIn("| Wave | Piece | What | Who (picked by) | Waits on | Files | Done when | Est. cost |", t)
        self.assertIn("| 1 | api | make api.txt | codex (you) |", t)
        self.assertIn("| 2 | docs | make docs.txt | routed when it starts (route) | api, ui |", t)
        self.assertIn("At most 2 at once", t)
        self.assertEqual(self.git("status", "--porcelain", "--", ":!.ccx"), "")   # the plan file left no trace
        ids = self.dispatch(plan)
        self.assertNotIn("shared_folder", self.ran)            # parallel writers each got a worktree
        first = {r["id"]: r for r in self.ran["results"]}
        self.assertEqual(set(first), {ids["api"], ids["ui"]})            # docs waits for both
        self.assertTrue(all(r["status"] == "done" and r.get("worktree") for r in first.values()), first)
        self.assertEqual(self.agents()[ids["api"]], "codex")                # the person's pick is kept
        self.assertEqual(self.agents()[ids["ui"]], "claude")
        landed = self.q("accept", "--all-ready")
        self.assertEqual({x["id"] for x in landed["accepted"]}, {ids["api"], ids["ui"]})
        last = self.q("run", "--max", "3")
        self.assertEqual({r["id"] for r in last["results"]}, {ids["docs"], ids["rev"]})
        self.assertEqual(self.agents()[ids["rev"]], "claude")             # the other vendor reviews codex's piece
        items = self.items()
        self.assertEqual({items[i]["status"] for i in ids.values()}, {"done"})
        for name in ("api.txt", "ui.txt", "docs.txt"):
            self.assertTrue((self.work / name).exists(), name)

    def test_one_piece_fails_the_rest_lands_and_its_dependent_waits(self):
        ids = self.dispatch(self.plan3(ui_fails=True))
        res = {r["id"]: r for r in self.ran["results"]}
        self.assertEqual(res[ids["api"]]["status"], "done")
        self.assertNotEqual(res[ids["ui"]]["status"], "done")
        landed = self.q("accept", "--all-ready")
        self.assertEqual([x["id"] for x in landed["accepted"]], [ids["api"]])
        again = self.q("run", "--max", "3")
        self.assertEqual(again["results"], [])                           # docs never starts on a failed input
        self.assertEqual(self.items()[ids["docs"]]["status"], "dep_blocked")
        self.q("done", ids["ui"], "--ok", "0", "--note", "gave up; the lead does it")
        self.assertEqual(self.items()[ids["ui"]]["status"], "failed")
        self.assertTrue((self.work / "api.txt").exists())
        self.assertFalse((self.work / "ui.txt").exists())


class TestLandingWithoutAPassedCheck(SplitEnv):
    """project-manager section 7, step 10 and "a piece failed" (#1203 review, rounds 1 and 2): a worktree piece with
    no check lands by explicit `q accept`; a piece that failed writing nothing and was finished by
    `ccx resume` lands once the resumed work is committed in its worktree, then `q done --ok 1` and `q accept`."""

    def test_unchecked_piece_and_resumed_piece_both_land(self):
        plan = {"title": "landing", "pieces": [
            {"id": "plain", "title": "make plain.txt", "minutes": 20, "files": ["plain.txt"], "to": "codex",
             "brief": "Create plain.txt. WRITE[plain.txt=plain done]"},                 # no check
            {"id": "fix", "title": "make fix.txt", "minutes": 20, "files": ["fix.txt"], "to": "claude",
             "brief": "Create fix.txt. FAILONCE", "check": has("fix.txt")},
            {"id": "skip", "title": "make skip.txt", "minutes": 20, "files": ["skip.txt"], "to": "claude",
             "brief": "Create skip.txt. FAILONCE", "check": has("skip.txt")},       # resumed but not committed, below
            piece("after", "after.txt", deps=("fix",), to="codex"),
            piece("reader", "reader.txt", deps=("plain",), to="codex")]}
        # #1337: one failure is final here, so the lead's manual resume below is the only retry (not the queue's)
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            "[defaults]\nqueue_failure_limit = 1\n", encoding="utf-8", newline="")
        r = self.ccx("config", "set", "review.mode", "off")             # no review either: nothing vouches for plain
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ids = self.dispatch(plan)
        res = {r["id"]: r for r in self.ran["results"]}
        self.assertEqual(res[ids["plain"]]["status"], "unverified")
        self.assertNotEqual(res[ids["fix"]]["status"], "done")
        items = self.items()
        self.assertTrue(items[ids["plain"]].get("worktree") and items[ids["fix"]].get("worktree"), items)

        self.assertNotIn(ids["reader"], self.q("ls", "--long")["ready"])
        self.assertEqual(self.q("accept", "--all-ready")["accepted"], [])
        landed = self.q("accept", ids["plain"])
        self.assertEqual([x["id"] for x in landed["accepted"]], [ids["plain"]])
        self.assertEqual((self.work / "plain.txt").read_text(encoding="utf-8"), "plain done")
        self.assertEqual(self.q("ls", "--long")["ready"], [ids["reader"]])
        self.assertEqual([x["id"] for x in self.q("run")["results"]], [ids["reader"]])

        # the failed piece: resume it with what was missing; the queue does not see the resume
        run, wt = items[ids["fix"]]["run"], Path(items[ids["fix"]]["worktree"])
        self.assertFalse((wt / "fix.txt").exists())                     # the first round wrote nothing
        r = self.ccx("resume", run, "WRITE[fix.txt=fixed]")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((wt / "fix.txt").exists())
        self.assertNotEqual(self.items()[ids["fix"]]["status"], "done")
        # commit the resumed work in its worktree (commit_state.next), then done and at once accept
        for args in (["add", "fix.txt"], ["commit", "-qm", "resumed fix"]):
            subprocess.run([*GIT, *args], cwd=wt, check=True, capture_output=True)
        self.q("done", ids["fix"], "--ok", "1", "--note", "resumed once; read the diff")
        landed = self.q("accept", ids["fix"])
        self.assertEqual([x["id"] for x in landed["accepted"]], [ids["fix"]], landed)
        self.assertEqual((self.work / "fix.txt").read_text(encoding="utf-8"), "fixed")
        last = self.q("run", "--max", "3")
        self.assertEqual([x["id"] for x in last["results"]], [ids["after"]])
        self.assertTrue((self.work / "fix.txt").exists())

        # resumed but not committed: the accept still sees the work and lands it, not "already accepted" (#1221)
        run, wt = self.items()[ids["skip"]]["run"], Path(self.items()[ids["skip"]]["worktree"])
        self.assertFalse((wt / "skip.txt").exists())
        r = self.ccx("resume", run, "WRITE[skip.txt=skipped]")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.q("done", ids["skip"], "--ok", "1", "--note", "resumed, not committed")
        landed = self.q("accept", ids["skip"])
        self.assertEqual([x["id"] for x in landed["accepted"]], [ids["skip"]], landed)
        self.assertEqual((self.work / "skip.txt").read_text(encoding="utf-8"), "skipped")

    def test_default_limit_manual_takeover_lands_once_and_releases_dependent(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(          # else a stronger one ends on the same error, and that is it
            "[defaults]\nauto_escalate = false\n", encoding="utf-8")
        plan = {"title": "manual takeover", "pieces": [
            piece("parallel", "parallel.txt", to="codex"),  # concurrent writers get separate worktrees
            {"id": "fix", "title": "make fix.txt", "minutes": 20, "files": ["fix.txt"], "to": "claude",
             "brief": "Create fix.txt. FAILONCE", "check": has("fix.txt")},
            piece("after", "after.txt", deps=("fix",), to="codex")]}
        ids = self.dispatch(plan)
        fix, after = ids["fix"], ids["after"]
        attempt = next(r for r in self.ran["results"] if r["id"] == fix)
        self.assertEqual((attempt["status"], attempt["retry"]), ("failed", "next q run (failure 1 of 3)"))
        self.assertEqual(self.ran["dep_blocked"], {after: [fix]})
        self.assertEqual(self.q("ls", "--long")["ready"], [fix])
        self.q("done", fix, "--ok", "0", "--note", "taking over")
        self.assertEqual(self.q("run")["results"], [])
        self.assertIs(self.items()[fix]["verdict"], False)
        wt = Path(attempt["worktree"])
        resumed = self.ccx("resume", attempt["run"], "WRITE[fix.txt=fixed]")
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual((wt / "fix.txt").read_text(encoding="utf-8"), "fixed")
        for args in (["add", "fix.txt"], ["commit", "-qm", "resumed fix"]):
            subprocess.run([*GIT, *args], cwd=wt, check=True, capture_output=True)
        self.q("done", fix, "--ok", "1", "--note", "checked resumed fix")
        landed = self.q("accept", fix)
        self.assertEqual([x["id"] for x in landed["accepted"]], [fix])
        self.assertEqual((self.work / "fix.txt").read_text(encoding="utf-8"), "fixed")
        last = self.q("run")
        self.assertEqual([(r["id"], r["status"]) for r in last["results"]], [(after, "done")])
        self.assertEqual(self.items()[fix]["run"], attempt["run"])
        self.assertEqual((self.work / "after.txt").read_text(encoding="utf-8"), "after done")


class TestSameFile(SplitEnv):
    def test_two_pieces_on_one_file_run_one_after_the_other(self):
        plan = {"title": "same file", "pieces": [
            piece("a", "a.txt", files=["shared.txt", "a.txt"]),
            piece("b", "b.txt", files=["shared.txt", "b.txt"]),
            piece("c", "c.txt", deps=("a", "b"))]}
        t = self.table(plan, "zh")
        self.assertIn("a 和 b 都改 shared.txt：先后跑，不同时跑。", t)
        self.assertIn("同一时间最多 1 块", t)
        ids = self.dispatch(plan)
        self.assertEqual({it["status"] for it in self.items().values()}, {"done"}, self.ran)
        # the queue's own event log: b started only after a had finished, and c after both (never side by side)
        evs = [json.loads(l) for l in (self.work / ".ccx" / "queue" / "queue.jsonl").read_text(
            encoding="utf-8").splitlines()]

        def at(i, status):
            return next(n for n, e in enumerate(evs) if e.get("id") == ids[i] and e.get("status") == status)
        self.assertLess(at("a", "done"), at("b", "doing"))
        self.assertLess(at("b", "done"), at("c", "doing"))
        self.assertTrue(all(not r.get("worktree") for r in self.ran["results"]))    # one at a time: in the project


class TestOneVendor(SplitEnv):
    def test_only_codex_installed_every_piece_goes_to_codex(self):
        plan = {"title": "one vendor", "pieces": [
            piece("api", "api.txt"), piece("ui", "ui.txt"), piece("docs", "docs.txt", deps=("api", "ui"))]}
        self.assertIn("routed when it starts", self.table(plan))
        both = self.j("route", "--minutes", "20", "--mode", "write", "make api.txt")
        self.assertTrue(both["rung"].startswith("claude:"), both["rung"])    # with both installed: claude here
        self.uninstall_claude()
        one = self.j("route", "--minutes", "20", "--mode", "write", "make api.txt")
        self.assertNotIn("claude", one["quota_routing"]["candidates"])        # not installed: left out, no error
        self.assertTrue(one["rung"].startswith("codex:"), one["rung"])
        ids = self.dispatch(plan)
        self.assertEqual({r["status"] for r in self.ran["results"]}, {"done"}, self.ran)
        self.q("accept", "--all-ready")
        self.q("run", "--max", "3")
        self.assertEqual(set(self.agents().values()), {"codex"})
        self.assertEqual({it["status"] for it in self.items().values()}, {"done"})
        self.assertTrue(all((self.work / n).exists() for n in ("api.txt", "ui.txt", "docs.txt")))
        self.assertEqual(set(ids), {"api", "ui", "docs"})


class TestNoClaude(SplitEnv):
    def test_codex_and_gemini_only_with_a_saved_review_preference(self):
        """No Claude installed: Codex builds, Gemini CLI reviews because the person once said "以后审查都用 gemini"
        (recorded with `ccx roles set`), and a saved UI preference for the missing Claude falls through to routing."""
        self.uninstall_claude()
        self.j("roles", "set", "review", "gemini:auto")
        self.j("roles", "set", "ui", "claude:auto", "--project")
        roles = {r["name"]: r["agent"] for r in self.j("roles")["roles"]}
        self.assertEqual(roles, {"review": "gemini", "ui": "claude"})
        rows = {r["agent"]: r for r in self.j("agents")["agents"]}
        self.assertFalse(rows["claude"]["installed"])                # the saved UI pick cannot be used ...
        self.assertTrue(rows["codex"]["installed"] and rows["codex"]["can_work"])
        self.assertTrue(rows["gemini"]["installed"] and rows["gemini"]["can_work"])
        ui = self.j("route", "--minutes", "20", "--mode", "write", "make ui.txt")
        self.assertTrue(ui["rung"].startswith("codex:"), ui["rung"])  # ... so routing among the installed ones takes it
        plan = {"title": "no claude", "pieces": [
            piece("api", "api.txt", to="codex", by="route"),
            piece("ui", "ui.txt", to="codex", by="route"),
            {"id": "rev", "title": "review api and ui", "minutes": 10, "mode": "read", "to": "gemini", "by": "role",
             "depends_on": ["api", "ui"], "files": [],
             "brief": "Review the changes made for api and ui against their tasks; list must-fix items."}]}
        t = self.table(plan)
        self.assertIn("| 2 | rev | review api and ui | gemini (your saved preference) | api, ui |", t)
        ids = self.dispatch(plan)
        self.assertEqual({r["id"] for r in self.ran["results"]}, {ids["api"], ids["ui"]})
        self.q("accept", "--all-ready")
        last = self.q("run", "--max", "3")
        self.assertEqual([r["id"] for r in last["results"]], [ids["rev"]])
        self.assertEqual(self.agents(), {ids["api"]: "codex", ids["ui"]: "codex", ids["rev"]: "gemini"})
        self.assertEqual({it["status"] for it in self.items().values()}, {"done"})
        self.assertFalse(any(c["agent"] == "claude" for c in self.calls()))
