"""`ccx batch --merge` (ccx/merge.py, B3 item 5): small independent write pieces become one run; each piece keeps its
own check, result line and `undo --piece`. Opt-in: without the flag `ccx batch` behaves as before. Fakes only."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import diskroom, events, folders, merge, pieces  # noqa: E402
from ccx.plan import DayUsedUp, NoRungLeft  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.delegate import Request, SessionBusy  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402

FAIL = 'python -c "import sys; sys.exit(1)"'
PASS = 'python -c "import sys; sys.exit(0)"'


def req(label, to="codex", tier="T1", mode="write", cwd=".", **kw):
    return Request(to=to, brief=f"do {label}", tier=tier, mode=mode, cwd=Path(cwd), label=label, **kw)


M2 = {"minutes": 2}


class TestGrouping:
    def test_same_key_without_shared_paths_merges_up_to_the_limits(self):
        items = [(req(f"p{i}"), {"id": f"p{i}", "minutes": 2}) for i in range(7)]
        assert merge.groups(items, {}) == [[0, 1, 2, 3, 4], [5, 6]]           # max_pieces 5
        cfg = {"merge": {"max_pieces": 10, "total_minutes": 6}}
        assert merge.groups(items, cfg) == [[0, 1, 2], [3, 4, 5], [6]]        # 2 + 2 + 2 <= 6

    def test_what_keeps_pieces_apart(self):
        a, b = req("a"), req("b")
        assert merge.groups([(a, {"paths": ["x.py"], **M2}), (b, {"paths": ["./x.py", "y.py"], **M2})], {}) == [[0], [1]]
        assert merge.groups([(a, {"paths": ["x"], **M2}), (b, {"paths": ["x/"], **M2})], {}) == [[0], [1]]
        assert merge.groups([(a, {"paths": ["x.py"], **M2}), (b, {"paths": ["z.py"], **M2})], {}) == [[0, 1]]
        assert merge.groups([(a, M2), (b, {"paths": ["z.py"], **M2})], {}) == [[0, 1]]        # undeclared: may merge
        for other in (req("b", to="claude"), req("b", tier="T2"), req("b", cwd="elsewhere"), req("b", worktree=True),
                      req("b", namecheck="fail")):
            assert merge.groups([(a, M2), (other, M2)], {}) == [[0], [1]]
        assert merge.groups([(req("a", mode="read"), M2), (req("b", mode="read"), M2)], {}) == [[0], [1]]  # write only
        assert merge.groups([(a, {"minutes": 12}), (b, M2)], {}) == [[0], [1]]          # too big a piece
        assert merge.groups([(a, {}), (b, M2)], {}) == [[0], [1]]                        # no estimate: may be big
        assert merge.groups([(a, {"minutes": "x"}), (b, M2)], {}) == [[0], [1]]
        assert merge.groups([(req("a", task="t", step=1), M2), (b, M2)], {}) == [[0], [1]]   # checkpoint steps
        # a later piece that fits an earlier open group joins it; order inside stays the plan's
        assert merge.groups([(a, M2), (req("c", to="claude"), M2), (b, M2)], {}) == [[0, 2], [1]]

    def test_settings_and_choice(self):
        s = merge.settings({"merge": {"default": "yes", "max_pieces": 0, "piece_minutes": "3", "total_minutes": None}})
        assert (s["default"], s["max_pieces"], s["piece_minutes"], s["total_minutes"]) == (False, 1, 3.0, 15.0)
        on, lanes = {"merge": {"default": True}}, {"lanes": {"default": 2}}
        assert merge.choose(None, None, {}) == (False, None)
        assert merge.choose(None, None, on) == (True, None)
        assert merge.choose(0, None, on) == (False, None)
        assert merge.choose(1, None, {}) == (True, None)
        assert merge.choose(1, None, lanes) == (True, None)                 # the flag beats lanes' config default
        assert merge.choose(None, 1, on) == (False, None)                   # --lanes beats merge's config default
        assert merge.choose(None, None, {**on, **lanes}) == (False, None)   # both from config: lanes, no error
        assert merge.choose(1, 1, {})[1] and not merge.choose(1, 1, {})[0]  # both on the command line: an error


class TestMergedRequest:
    def test_brief_and_settings(self):
        reqs = [req("a", check="pytest -q tests/test_a.py", review="off", risk="low", budget_usd=0.5),
                req("b", review="auto", risk="visible", budget_usd=0.25)]
        tasks = [{"id": "a", "paths": ["a.py", "tests/test_a.py"]}, {"id": "b"}]
        m = merge.merged_request(reqs, tasks)
        assert m.label == "merge:a+b" and m.check is None and m.escalate is False and m.allow_subagents is False
        assert (m.review, m.risk, m.route, m.budget_usd, m.finish_note) == ("auto", "visible", None, None, merge.FINISH)
        b = m.brief
        assert b.index("Piece 1 of 2 - id: a (files: a.py, tests/test_a.py)") < b.index("Piece 2 of 2 - id: b")
        assert "Check for this piece: `pytest -q tests/test_a.py`" in b
        assert "never failed or blocked because one piece" in merge.FINISH

    def test_ids_labels_and_eval_prefix(self):
        assert merge.piece_ids([req(""), req(""), req("x"), req("x")]) == ["#1", "#2", "x", "x#4"]
        rs = [req("eval-a", route={"no_ab": True, "b": 3.0}), req("eval-b")]
        m = merge.merged_request(rs, [{}, {}])
        assert m.label == "eval-merge:eval-a+eval-b" and m.route == {"no_ab": True}

    def test_self_reported_lines_as_models_write_them(self):
        s = ("- [a] done: added it\n**[b]** FAILED: could not\n1. `[c]`: partial - half\n[d] — 完成\n"
             "[e]：失败 · [f] done\nnotes")
        assert merge.self_reported(s) == {"a": "done", "b": "failed", "c": "partial", "d": "done", "e": "failed",
                                          "f": "done"}
        assert merge.self_reported(None) == {}
        # the per-piece lines come first; a later note that names another piece does not override it
        assert merge.self_reported("- [b] done: x\n- [a] done: note [b] failed earlier, now fine") == \
            {"b": "done", "a": "done"}
        assert merge.self_reported("[a] donee") == {}

    def test_piece_files_and_restrict(self):
        assert merge.restrict(["a.py", "pkg/x.py", "pkg2/y.py", "b.py", "文.py"],
                              ["pkg", "./b.py", "文.py"]) == ["pkg/x.py", "b.py", "文.py"]
        # #1039: the names are real ones already (git -z); a name with literal double quotes is not unquoted again
        assert merge.restrict(['"a.py"', "a.py"], ['"a.py"']) == ['"a.py"']
        assert merge.restrict(['"a.py"', "a.py"], ["a.py"]) == ["a.py"]
        rec = {"run_id": "r", "pieces": [{"id": "a", "paths": ["a.py"]}, {"id": "b", "paths": None}]}
        assert merge.piece_files(rec, "a") == ["a.py"]
        for bad, why in (("b", "declared no paths"), ("zz", "no piece")):
            try:
                merge.piece_files(rec, bad)
            except ValueError as e:
                assert why in str(e)
            else:
                raise AssertionError(bad)
        try:
            merge.piece_files({"run_id": "r"}, "a")
        except ValueError as e:
            assert "not a merged run" in str(e)


class TestBatchMerge(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.env["FAKE_TOUCH"] = "1"
        # a plan's check runs only a listed command (ccx/plan_check.py); these hold ';', so not `ccx config set`
        tiers = Paths(self.hub).user_tiers
        tiers.parent.mkdir(parents=True, exist_ok=True)
        tiers.write_text(f"[check]\nplan_commands = [{json.dumps(PASS)}, {json.dumps(FAIL)}]\n", encoding="utf-8")

    def batch(self, tasks, *flags, code=None, env=None):
        f = self.work / "plan.json"
        f.write_text(json.dumps({"tasks": tasks}), encoding="utf-8")
        r = self.ccx("batch", str(f), "--from", "claude", *flags, env=env)
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout), r

    def pieces(self, n, **extra):
        return [{"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "write", "review": "off", "minutes": 2,
                 "brief": f"write piece {i}", "cwd": str(self.work), **extra} for i in range(n)]

    def execs(self):
        return [c for c in self.calls() if c["agent"] == "codex" and c["argv"][:1] == ["exec"]]

    def rows(self):
        from ccx import ledger
        from ccx.config import Paths
        return ledger.rows(Paths(self.hub))

    def test_a_piece_s_receipt_has_no_empty_field(self):
        """As the whole receipt of `ccx run`; `output.lead full` has them all."""
        subprocess.run(["git", "init", "-q"], cwd=self.work, check=True, capture_output=True)
        empty = {"git_pending", "rung_why", "open_questions", "next_step", "requested_agent"}
        for flags in ((), ("--lanes", "1"), ("--merge",)):
            out, _ = self.batch(self.pieces(2, again=True, worktree=False), *flags)
            for r in out["results"]:
                self.assertFalse(empty & r.keys(), flags)
                self.assertEqual(r["agent"], "codex")
        every, _ = self.batch(self.pieces(1, again=True, worktree=False), env={"CCX_LEAD_VIEW": "full"})
        self.assertLessEqual(empty, every["results"][0].keys())

    def test_off_by_default_is_as_before(self):
        out, _ = self.batch(self.pieces(3), code=0)
        self.assertNotIn("merged", out)
        self.assertEqual(len({r["run_id"] for r in out["results"]}), 3)
        self.assertEqual(len(self.execs()), 3)
        self.assertTrue(all("merged_run" not in r for r in out["results"]))
        self.assertTrue(all("merged pieces" not in c["prompt"] for c in self.execs()))
        out, _ = self.batch(self.pieces(2), "--no-merge", code=0, env={"CCX_HUB": str(self.hub)})
        self.assertNotIn("merged", out)

    def test_merge_runs_three_pieces_as_one_and_reports_each(self):
        self.env["FAKE_SUMMARY"] = "[p0] done: x\n[p1] done: y\n[p2] done: z"
        tasks = self.pieces(3, check=PASS)
        tasks[2].pop("check")                                                  # judged by its own line
        out, _ = self.batch(tasks, "--merge", code=0)
        res = out["results"]
        self.assertEqual([r["label"] for r in res], ["p0", "p1", "p2"])
        self.assertEqual(len({r["run_id"] for r in res}), 1)
        self.assertEqual(len(self.execs()), 1)                              # one session for the three
        self.assertTrue(all(r["ok"] and r["merged_run"] == res[0]["run_id"] for r in res), res)
        self.assertEqual(res[0]["merged_with"], ["p0", "p1", "p2"])
        self.assertTrue(res[0]["check"]["passed"] and "check" not in res[2])
        self.assertEqual(out["merged"][0]["pieces"], ["p0", "p1", "p2"])
        c = self.execs()[0]
        self.assertIn("Piece 1 of 3 - id: p0", c["prompt"])
        self.assertIn("never failed or blocked because one piece", c["prompt"])   # the merged Finish text
        self.assertNotIn("run the full set once at the end", c["prompt"])        # not the usual SELFCHECK
        self.assertIn("multi_agent", c["argv"])                              # no sub-agents of its own
        rec = self.rec(res[0]["run_id"])
        self.assertEqual([x["id"] for x in rec["pieces"]], ["p0", "p1", "p2"])
        self.assertEqual(rec["label"], "merge:p0+p1+p2")
        runs = [r for r in self.rows() if not r.get("type")]
        self.assertEqual(len(runs), 1)                                        # one ledger row
        ev = [r for r in self.rows() if r.get("type") == "merge"]
        self.assertEqual([x["state"] for x in ev[0]["pieces"]], ["done", "done", "done"])

    def test_failed_piece_gets_one_follow_up_then_its_own_run_never_the_whole_batch(self):
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.work, check=True)
        tasks = self.pieces(3, check=PASS)
        tasks[1]["check"] = FAIL
        out, r = self.batch(tasks, "--merge")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        res = out["results"]
        self.assertTrue(res[0]["ok"] and res[2]["ok"])
        self.assertFalse(res[1]["ok"])
        self.assertTrue(res[1]["spun_off"])
        self.assertNotEqual(res[1]["run_id"], res[0]["run_id"])              # a run of its own
        ex = self.execs()
        self.assertEqual(ex[1]["argv"][:2], ["exec", "resume"])             # one follow-up in the same session
        failed_part = ex[1]["prompt"].split("These are not done:")[1].split("Fix only")[0]
        self.assertIn("[p1]", failed_part)
        self.assertNotIn("[p0]", failed_part)
        self.assertNotEqual(ex[2]["argv"][:2], ["exec", "resume"])          # then the piece on its own, fresh
        rec = self.rec(res[0]["run_id"])
        self.assertEqual(len(rec["attempts"]), 1)                            # the merged run did not escalate
        self.assertEqual(rec["merged"]["spun_off"], {"p1": res[1]["run_id"]})
        merged, own = (json.loads((self.hub / "ccx" / "runs" / x["run_id"] / "undo.json").read_text(encoding="utf-8"))
                       for x in (rec, res[1]))
        self.assertEqual(own["chain_start"]["base"], merged["base"])         # #774: where the piece's work began
        # the follow-up and the spun-off run point back at the merged run, in run.json and in the ledger
        rows = {x["run_id"]: x for x in self.rows() if not x.get("type")}
        fix = rec["merged"]["fix_run"]
        self.assertEqual(rows[fix]["merge_of"], res[0]["run_id"])
        self.assertEqual(rows[res[1]["run_id"]]["merge_of"], res[0]["run_id"])
        self.assertNotIn("merge_of", rows[res[0]["run_id"]])

    def counted(self, name, passes):
        """A check that passes only the times listed, counted from 1."""
        (self.work / name).write_text(f"import pathlib, sys\nf = pathlib.Path({name + '.n'!r})\nn = int(f.read_text()) + 1 if f.exists() else 1\n"
                                      f"f.write_text(str(n))\nsys.exit(n not in {passes!r})\n", encoding="utf-8")
        cmd = f"python {name}"
        tiers = Paths(self.hub).user_tiers
        tiers.write_text(tiers.read_text(encoding="utf-8").replace("plan_commands = [", f"plan_commands = [{json.dumps(cmd)}, "), encoding="utf-8")
        return cmd

    def test_what_a_run_of_its_own_did_is_checked_again_after_the_next_one(self):
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=self.work, check=True)
        for broken in (True, False):
            with self.subTest(broken=broken):
                tasks = self.pieces(3, check=PASS)
                # after the merged run, after the follow-up, after its own run, and once more after the run of p2
                tasks[1]["check"] = self.counted(f"one{broken}.py", [3] if broken else [3, 4])
                tasks[2]["check"] = self.counted(f"two{broken}.py", [3])
                out, r = self.batch(tasks, "--merge")
                res = out["results"]
                self.assertTrue(all(x["spun_off"] for x in res[1:]), res)
                self.assertEqual([x["ok"] for x in res], [True, not broken, True])
                self.assertEqual(r.returncode, 2 if broken else 0, r.stdout)
                self.assertEqual(res[1]["check"]["passed"], not broken)
                own = self.rec(res[1]["run_id"])
                self.assertEqual((own["check"]["passed"], own.get("kind")), (not broken, "check_failed" if broken else "ok"))
                self.assertEqual(res[1].get("kind") == "check_failed", broken)
                self.assertEqual((self.work / f"two{broken}.py.n").read_text(), "3")        # nothing ran after that one

    def test_overall_blocked_does_not_redo_pieces_whose_checks_passed(self):
        out, _ = self.batch(self.pieces(3, check=PASS), "--merge", code=0, env={"FAKE_STATUS": "blocked"})
        self.assertTrue(all(r["ok"] for r in out["results"]), out)
        self.assertEqual(len(self.execs()), 1)                               # no follow-up, nothing spun off

    def test_a_stop_starts_nothing_more(self):
        out, r = self.batch(self.pieces(2, check=FAIL), "--merge", env={"FAKE_STATUS": "auth"})
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(self.execs()), 1)
        self.assertTrue(all(x["piece_state"] == "not_run" and "resume" in x["hint"] for x in out["results"]), out)

    def test_pieces_without_ids_stay_apart(self):
        tasks = self.pieces(2, check=FAIL)
        for t in tasks:
            t.pop("id")
        out, _ = self.batch(tasks, "--merge")
        res = out["results"]
        self.assertEqual([r["label"] for r in res], ["#1", "#2"])
        self.assertEqual(len({r["run_id"] for r in res}), 2)                # each its own spun-off run, none lost
        self.assertTrue(all(r.get("spun_off") for r in res))

    def test_a_piece_without_check_or_line_is_unconfirmed_not_redone(self):
        self.env["FAKE_SUMMARY"] = "[p0] done: x"
        out, r = self.batch(self.pieces(2), "--merge")
        self.assertEqual(r.returncode, 2)
        res = out["results"]
        self.assertTrue(res[0]["ok"])
        self.assertEqual((res[1]["ok"], res[1]["kind"]), (False, "unconfirmed"))
        self.assertNotIn("spun_off", res[1])
        self.assertEqual(len(self.execs()), 2)                               # asked once in the follow-up, no rerun

    def test_pieces_that_do_not_fit_run_alone_beside_the_merged_group(self):
        tasks = self.pieces(3, check=PASS) + [{"id": "big", "to": "codex", "tier": "T1", "mode": "write",
                                               "review": "off", "minutes": 30, "brief": "big", "cwd": str(self.work)}]
        out, _ = self.batch(tasks, "--merge", code=0)
        res = {r["label"] if "label" in r else "big": r for r in out["results"]}
        self.assertEqual(len(self.execs()), 2)
        self.assertNotIn("merged_run", res["big"])
        self.assertEqual(len(out["merged"]), 1)

    def test_merge_and_lanes_on_the_command_line_do_not_mix(self):
        out, r = self.batch(self.pieces(2), "--merge", "--lanes", "1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("lanes", json.dumps(out))

    def test_a_folder_that_two_pieces_declared(self):
        """In a record of before they were asked to say which: written `src/` by one and `src` by the other."""
        rec = {"run_id": "r", "pieces": [{"id": "p0", "paths": ["src/"]}, {"id": "p1", "paths": ["src"]}, {"id": "p2", "paths": ["a"]}]}
        for x in ("p0", "p1"):
            with self.assertRaisesRegex(ValueError, "undo the whole run"):
                merge.piece_files(rec, x)
        self.assertEqual(merge.piece_files(rec, "p2"), ["a"])

    def test_a_folder_of_one_piece_with_a_file_of_another_in_it(self):
        """`src/` is p0's, `src/b.txt` is p1's: the closest one that was declared has it, in the undo and in the results."""
        (self.work / "src").mkdir()
        for name in "ab":
            (self.work / f"src/{name}.txt").write_text("old", encoding="utf-8")
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        self.env.pop("FAKE_TOUCH")
        self.env["FAKE_WRITE"] = "src/a.txt=new a;src/b.txt=new b;src/c.txt=new c"
        self.env["FAKE_FILES_CHANGED"] = "src/a.txt;src/b.txt"
        self.env["FAKE_SUMMARY"] = "[p0] done: a\n[p1] done: b"
        tasks = self.pieces(2, worktree=False)
        tasks[0]["paths"], tasks[1]["paths"] = ["src/"], ["src/b.txt"]
        res = self.batch(tasks, "--merge", code=0)[0]["results"]
        self.assertEqual([x["files_changed"] for x in res], [["src/a.txt"], ["src/b.txt"]])
        run_id = res[0]["run_id"]
        shown = {x: json.loads(self.ccx("undo", run_id, "--piece", x).stdout) for x in ("p0", "p1")}
        self.assertEqual({x: (y["restore"], y["move_aside"]) for x, y in shown.items()},
                         {"p0": (["src/a.txt"], ["src/c.txt"]), "p1": (["src/b.txt"], [])})
        self.assertTrue(json.loads(self.ccx("undo", run_id, "--piece", "p0", "--apply").stdout)["applied"])
        self.assertEqual([(self.work / f"src/{x}.txt").exists() and (self.work / f"src/{x}.txt").read_text() for x in "abc"], ["old", "new b", False])

    def test_a_path_spelled_another_way_is_the_same_file(self):
        rec = {"run_id": "r", "pieces": [{"id": "p0", "paths": ["src"]}, {"id": "p1", "paths": ["src/./b.txt"]}, {"id": "p2", "paths": ["./src//c.txt", "src/x/../d.txt"]}]}
        names = ["src/a.txt", "src/b.txt", "src/c.txt", "src/d.txt"]
        got = {x: merge.restrict(names, merge.piece_files(rec, x), pieces.of_others(rec, x)) for x in ("p0", "p1", "p2")}
        self.assertEqual(got, {"p0": names[:1], "p1": names[1:2], "p2": names[2:]})
        rec["pieces"][0]["paths"] = ["src//b.txt"]
        with self.assertRaisesRegex(ValueError, "undo the whole run"):
            merge.piece_files(rec, "p0")
        self.assertEqual(merge.restrict(["b.txt"], ["../b.txt", ""], []), [])            # outside of the project, or nothing

    def test_a_file_nobody_named_goes_to_its_piece_from_a_subfolder_too(self):
        top, pkg = self.work, self.work / "pkg"
        pkg.mkdir()
        for name in ("a.txt", "b.txt", "c.txt"):
            (pkg / name).write_text("old", encoding="utf-8")
        for args in (["init", "-q"], ["add", "pkg"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
            subprocess.run(["git", *args], cwd=top, check=True, capture_output=True)
        self.env.pop("FAKE_TOUCH")
        self.env.update(FAKE_WRITE="a.txt=new;b.txt=new;c.txt=new", FAKE_SUMMARY="[p0] done: a\n[p1] done: b")
        tasks = self.pieces(2)
        tasks[0]["paths"], tasks[1]["paths"] = ["a.txt"], ["b.txt"]
        for t in tasks:
            t.update(worktree=False, cwd=str(pkg))
        out, _ = self.batch(tasks, "--merge", code=0)
        self.assertEqual([r.get("changed_not_said") for r in out["results"]], [["pkg/a.txt"], ["pkg/b.txt"]])
        self.assertEqual(out["merged"][0]["unattributed"], ["a.py", "pkg/c.txt"])
        self.assertNotIn("changed_not_said_more", out["merged"][0])
        for t in tasks:                                          # more than are named: how many is said of the whole run
            t["again"] = True
        self.env["FAKE_WRITE"] = ";".join(f"{x}.txt=newer" for x in ("a", "b", *(f"c{n}" for n in range(35))))
        out, _ = self.batch(tasks, "--merge", code=0)
        self.assertEqual([(r.get("changed_not_said"), r.get("changed_not_said_more")) for r in out["results"]], [(["pkg/a.txt"], None), (["pkg/b.txt"], None)])
        self.assertGreater(out["merged"][0]["changed_not_said_more"], 0)

    def test_undo_piece_restores_only_that_pieces_paths(self):
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                                     "-m", "init"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        (self.work / "a.txt").write_text("old a", encoding="utf-8")
        (self.work / "b.txt").write_text("old b", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=self.work, check=True, capture_output=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"], cwd=self.work,
                       check=True, capture_output=True)
        self.env.pop("FAKE_TOUCH")
        self.env["FAKE_WRITE"] = "a.txt=new a;b.txt=new b"
        self.env["FAKE_SUMMARY"] = "[p0] done: a\n[p1] done: b"
        tasks = self.pieces(2)
        tasks[0]["paths"], tasks[1]["paths"] = ["a.txt"], ["b.txt"]
        for t in tasks:
            t["worktree"] = False                          # in the project folder: undo works on it
        out, _ = self.batch(tasks, "--merge", code=0)
        run_id = out["results"][0]["run_id"]
        self.assertEqual(out["results"][0]["files_changed"], [])        # fake reports a.py: outside both pieces
        self.assertEqual(out["merged"][0]["unattributed"], ["a.py"])
        self.assertEqual([r.get("changed_not_said") for r in out["results"]], [["a.txt"], ["b.txt"]])        # each piece its own
        dry = json.loads(self.ccx("undo", run_id, "--piece", "p0").stdout)
        self.assertEqual((dry["restore"], dry["piece"]), (["a.txt"], "p0"))
        done = json.loads(self.ccx("undo", run_id, "--piece", "p0", "--apply").stdout)
        told = [r["data"].get("piece") for r in events.read(Paths(self.hub).runs / run_id)[0] if r["kind"] == "undo"]
        self.assertEqual(told, ["p0"])
        self.assertTrue(done["applied"])
        self.assertEqual((self.work / "a.txt").read_text(encoding="utf-8"), "old a")
        self.assertEqual((self.work / "b.txt").read_text(encoding="utf-8"), "new b")
        self.assertFalse((self.hub / "ccx" / "runs" / run_id / "undone.json").exists())   # the run itself stands
        r = self.ccx("undo", run_id, "--piece", "p0", "--wrong", "--apply")
        self.assertNotEqual(r.returncode, 0)                                  # a verdict is per run, not per piece


class _Fake:
    """merge.finish with fake runs and checks: kind / summary of each run, and check results in order."""

    def __init__(self, monkeypatch, checks, runs):
        import ccx.delegate as d
        import ccx.ledger as led
        import ccx.workspace as ws
        self.checks, self.runs, self.started, self.records = list(checks), list(runs), [], {}
        monkeypatch.setattr(ws, "run_check", lambda cmd, cwd, timeout=900, **k: self._check(cmd))
        begun = ws.run_snapshot                       # these runs took none, and most tests here have no hub to look in
        monkeypatch.setattr(ws, "run_snapshot", lambda p, *a, **k: begun(p, *a, **k) if hasattr(p, "runs") else None)
        monkeypatch.setattr(d, "run", self._run)
        monkeypatch.setattr(led, "load_run", lambda p, rid: dict(self.records.get(rid, {"run_id": rid})))
        monkeypatch.setattr(led, "write_record", lambda path, rec: None)
        monkeypatch.setattr(led, "append_event", lambda p, ev: self.records.setdefault("events", []).append(ev))

    def _check(self, cmd):
        ok = self.checks.pop(0)
        return {"cmd": cmd, "passed": bool(ok), "exit": 0 if ok else 1, "tail": "boom", **(ok if isinstance(ok, dict) else {})}

    def _run(self, r, p):
        kind, summary = self.runs.pop(0)
        rid = f"R{len(self.started) + 1}"
        self.started.append((rid, r))
        return rec(rid, kind, summary)


def rec(rid, kind=None, summary="", ok=True, result=True):
    return {"run_id": rid, "to": "codex", "tier": "T1", "cwd": ".", "session_id": "s", "kind": kind, "ok": ok,
            "state": "finished", "attempts": [{"model": "m", "effort": "low", "usage": {}}],
            "result": {"status": "done", "summary": summary} if result else None}


CFG = {"defaults": {}}


def _finish(monkeypatch, rec0, reqs, checks=(), runs=()):
    fake = _Fake(monkeypatch, checks, runs)
    out = merge.finish(rec0, reqs, [{} for _ in reqs], Path("."), CFG)
    return out, fake


@pytest.mark.parametrize("mode", ["warn", "escalate"])
def test_review_fix_reuses_original_snapshot_for_passing_sensitivity_piece(tmp_path, monkeypatch, mode):
    from ccx import check_baseline, config
    fake = _Fake(monkeypatch, checks=[True], runs=[])
    original = {"status": "ready", "head": "original"}
    first = rec("first")
    first["check_baseline_start"] = original
    fake.records["first"] = first
    fixed = rec("fixed")
    fixed.update(review_of="first", check_baseline_start={"status": "Unknown", "reason": "fix tree is dirty"})
    seen = []
    def before(start, *args):
        seen.append(start)
        return {"status": "Fail", "seconds": 0.25, "check": {"exit": 1, "failed_cases": ["t::requirement"]}}
    monkeypatch.setattr(check_baseline, "run_baseline", before)
    kept = {}
    monkeypatch.setattr("ccx.ledger.write_record", lambda d, r: kept.update({d.name: r.get("checks_of")}))
    out = merge.finish(fixed, [req("a", check="acceptance")], [{}], config.Paths(tmp_path),
                       {"defaults": {}, "check": {"baseline": "off", "sensitivity": mode}})
    assert seen == [original]
    assert out["results"][0]["check"]["sensitivity"] == "sensitive"
    assert not fake.started and len(fixed["check_baselines"]) == 1
    assert kept == {"fixed": None, "first": "fixed"}                # whose checks they are: happened.py tells them once


def test_a_review_turning_down_the_whole_diff_holds_for_every_piece(monkeypatch):
    out, fake = _finish(monkeypatch, rec("M", "review_issues"), [req("a", check="c"), req("b", check="c")],
                        checks=[True, True])
    assert [(r["ok"], r["kind"]) for r in out["results"]] == [(False, "review_issues")] * 2
    assert fake.started == [] and out["merged"]["held"] == "review_issues"


def test_late_stop_file_prevents_spinning_off_a_partial_piece(monkeypatch, tmp_path):
    p = Paths(tmp_path)
    writer = rec("M", "ok", "[a] partial: missing A\n[b] done: B")
    writer.update(plain_reply=True, session_id=None, review={"verdict": "not-run"})
    (p.runs / "M").mkdir(parents=True)
    (p.runs / "M" / "stop.request").touch()  # after the writer's final record
    fake = _Fake(monkeypatch, [], [(None, "[a] done: A")])
    out = merge.finish(writer, [req("a"), req("b")], [{}, {}], p, CFG)
    assert not fake.started
    assert out["merged"]["stopped"] == "user_stopped" and out["merged"]["stopped_run"] == "M"


def test_stop_in_the_shared_retry_prevents_a_separate_run(monkeypatch, tmp_path):
    import ccx.delegate as delegate
    writer = rec("M", "ok", "[a] partial: missing A\n[b] done: B")
    writer["plain_reply"] = True
    fake = _Fake(monkeypatch, [], [("ok", "[a] partial: still missing A"), ("ok", "[a] done: A")])

    def stopped(req, p):
        return dict(fake._run(req, p), plain_reply=True, stop_requested=True, review={"verdict": "not-run"})

    monkeypatch.setattr(delegate, "run", stopped)
    out = merge.finish(writer, [req("a"), req("b")], [{}, {}], Paths(tmp_path), CFG)
    assert [r.resume_run for _, r in fake.started] == ["M"]
    assert out["merged"]["stopped"] == "user_stopped" and out["merged"]["stopped_run"] == "R1"


def test_a_follow_up_that_stops_reports_its_own_kind_and_run(monkeypatch):
    out, fake = _finish(monkeypatch, rec("M", None, "[a] done: x"), [req("a", check="c"), req("b", check="c")],
                        checks=[True, False, False, True], runs=[("quota", "")])
    res = out["results"]
    assert res[0]["ok"] and not res[1]["ok"]
    assert (res[1]["piece_state"], res[1]["kind"]) == ("not_run", "quota")
    assert "ccx resume R1" in res[1]["hint"] and out["merged"]["stopped_run"] == "R1"
    assert len(fake.started) == 1                                   # nothing spun off after the stop


def test_a_piece_reported_failed_stays_failed_when_the_follow_up_does_not_mention_it(monkeypatch):
    out, fake = _finish(monkeypatch, rec("M", None, "[a] done: x\n[b] failed: no"), [req("a"), req("b")],
                        runs=[(None, "[c] done"), (None, "")])
    assert out["results"][1].get("spun_off") is True                # still failed: a run of its own
    assert [r.resume_run for _, r in fake.started] == ["M", None]      # the follow-up, then b on its own
    assert fake.started[1][1].label == "b"


@pytest.mark.parametrize("held", [False, True])
def test_what_passed_before_git_was_held_is_not_done(monkeypatch, held):
    """The run of its own of the last piece had git's settings changed: nothing runs there now, so what the first one's check said before that is not said again."""
    fake = _Fake(monkeypatch, [False] * 4 + [True], [(None, "")] * 3)
    usual, kept = fake._run, {}

    def run(r, p):
        out = usual(r, p)
        out.update({} if r.resume_run else {"check": {"cmd": "c", "passed": True, "exit": 0}})
        out.update({"git_held": ["core.hooksPath"], "ok": False, "kind": "env"} if held and r.label == "b" else {})
        fake.records[out["run_id"]] = dict(out)
        return out
    monkeypatch.setattr("ccx.delegate.run", run)
    monkeypatch.setattr("ccx.ledger.write_record", lambda d, r: kept.update({d.name: r}))
    monkeypatch.setattr(Path, "runs", Path("runs"), raising=False)
    out = merge.finish(rec("M", None, ""), [req("a", check="c"), req("b", check="c")], [{}, {}], Path("."), CFG)
    a, b = out["results"]
    assert (a["spun_off"], a["ok"], b["ok"]) == (True, not held, not held)
    assert len(fake.checks) == (1 if held else 0)                        # none ran after that
    if held:
        assert a["kind"] == "env" and "not checked again" in a["check_not_run"] and not a.get("check")
        assert "check" not in kept["R2"] and "not checked again" in kept["R2"]["check_not_run"]
        assert [x["ok"] for x in fake.records["events"][-1]["pieces"]] == [False, False]


def test_no_network_in_a_piece_done_again_starts_no_other(monkeypatch):
    fake = _Fake(monkeypatch, [False] * 6, [(None, ""), ("env", "")])
    usual = fake._run
    monkeypatch.setattr("ccx.delegate.run", lambda r, p: {**usual(r, p), **({} if r.resume_run else {"offline": "no network"})})
    reqs = [req("a", check="c"), req("b", check="c")]
    out = merge.finish(rec("M", None, ""), reqs, [{}, {}], Path("."), CFG)
    assert [rid for rid, _ in fake.started] == ["R1", "R2"] and out["offline"] == "R2"


@pytest.mark.parametrize("why", [diskroom.DiskFull("not started: 60 MB more must be free"), folders.NoCopy("not started: 60 MB more ... no copy"),
                                 DayUsedUp("not started: 60 MB more ... today"),
                                 NoRungLeft("not started: 60 MB more ... its plan goes on for money"),
                                 SessionBusy("60 MB more ... run M is over, but its agent itself still runs")])
@pytest.mark.parametrize("nth", [1, 2])                             # the follow-up; a piece on its own
def test_no_space_or_money_for_a_later_run_keeps_what_is_done(monkeypatch, nth, why):
    fake = _Fake(monkeypatch, [False] * 9, [(None, "")] * 3)
    usual, asked = fake._run, []

    def run(r, p):
        asked.append(r)
        if len(asked) >= nth:
            raise why
        return usual(r, p)
    monkeypatch.setattr("ccx.delegate.run", run)
    reqs = [req("a"), req("b", check="c"), req("c", check="c"), req("d")]     # d: not a word of it
    out = merge.finish(rec("M", None, "[a] done: x"), reqs, [{}] * len(reqs), Path("."), CFG)
    done, *rest = out["results"]
    assert (len(asked), done["ok"], out["merged"]["run_id"]) == (nth, True, "M")
    assert all(not x["ok"] and x["merged_run"] == "M" for x in rest)
    assert ["60 MB more" in x["hint"] for x in rest] == [True, True, nth == 1]        # d was asked for once, and never redone


@pytest.mark.parametrize("who", ["the merged run", "the follow-up"])
def test_nothing_more_starts_while_the_agent_before_it_still_runs(monkeypatch, who):
    """#2148: the follow-up, and the runs of their own after it, would edit the same files as that one."""
    from ccx.runners import proc_start
    monkeypatch.setattr("ccx.outlived.WAIT_S", 0.3)
    on = {"agent_running": [{"pid": os.getpid(), "name": "codex", "started": "", "start": proc_start(os.getpid())}]}
    fake = _Fake(monkeypatch, checks=[False] * 4, runs=[(None, "")] * 3)
    if who == "the follow-up":
        usual = fake._run
        monkeypatch.setattr("ccx.delegate.run", lambda r, p: {**usual(r, p), **(on if len(fake.started) == 1 else {})})
    first = rec("M", None, "[a] done: x\n[b] done: x")
    reqs = [req("a", check="c"), req("b", check="d")]
    out = merge.finish(first | (on if who == "the merged run" else {}), reqs, [{}] * 2, Path("."), CFG)
    assert [rid for rid, _ in fake.started] == (["R1"] if who == "the follow-up" else [])
    assert all(not x["ok"] and f"codex ({os.getpid()})" in x["hint"] for x in out["results"]), out["results"]


@pytest.mark.parametrize("stopped", [False, True])
def test_an_agent_that_is_just_ending_is_waited_for(monkeypatch, tmp_path, stopped):
    said, fake = ["it still runs"] * 2, _Fake(monkeypatch, checks=[False, True, True], runs=[(None, "")])
    first = rec("M", None, "[a] done: x")

    def look(record):
        if stopped:                                             # asked for while ccx waits: that is what the answer says
            first["stop_requested"] = True
            return "it still runs"
        return said.pop() if said else None
    monkeypatch.setattr("ccx.outlived.itself_since", look)
    monkeypatch.setattr("ccx.outlived.WAIT_S", 0.3 if stopped else 30)
    out = merge.finish(first, [req("a", check="c")], [{}], tmp_path, CFG)
    assert (len(fake.started), out["results"][0]["ok"], out["results"][0].get("kind")) == ((0, False, "user_stopped") if stopped else (1, True, None))
    assert not stopped or "it still runs" in out["results"][0]["hint"]


def test_a_check_that_passed_is_run_again_after_later_runs(monkeypatch):
    out, fake = _finish(monkeypatch, rec("M", None, ""), [req("a", check="c"), req("b", check="c")],
                        checks=[True, False, True, False, True], runs=[(None, "")])
    # a: passed, then after the follow-up (which fixed b) its check fails: the last result counts
    assert out["results"][0]["ok"] is False and out["results"][0]["check"]["passed"] is False


NOTHING = {"none_ran": "it only lists tests", "weak": "it only lists tests", "note": "says nothing"}


@pytest.mark.parametrize("why", [NOTHING, {"program_from_task_dir": "check.sh"}])
def test_a_check_that_shows_nothing_does_not_make_a_piece_done(monkeypatch, why):
    M = rec("M", None, "[a] done: x\n[b] done: x")
    out, fake = _finish(monkeypatch, M, [req("a", check="c"), req("b", check="d")], checks=[why, True])
    a, b = out["results"]
    assert (a["ok"], a["piece_state"], a["kind"], a["status"], b["ok"]) == (False, "unverified", "unverified", "unverified", True)
    assert "is not counted" in a["hint"] and "ccx show M" in a["hint"] and why.items() <= a["check"].items()
    assert fake.started == []                                       # the work is not done again for it
    assert [x["state"] for x in fake.records["events"][0]["pieces"]] == ["unverified", "done"]
    out, _ = _finish(monkeypatch, {**M, "review": {"verdict": "pass", "independent": True}}, [req("a", check="c")], checks=[why])
    assert out["results"][0]["ok"] and out["results"][0]["check"].items() >= why.items()           # as in a queue: a review saw all of it


@pytest.mark.parametrize("word", ["partial", "failed"])
def test_after_a_check_that_shows_nothing_its_own_word_counts(monkeypatch, word):
    M = {**rec("M", None, f"[a] {word}: x\n[b] done: x"), "review": {"verdict": "pass", "independent": True}}
    out, fake = _finish(monkeypatch, M, [req("a", check="c"), req("b", check="d")], checks=[NOTHING, True, NOTHING, NOTHING, True],
                        runs=[(None, f"[a] {word}: still"), (None, "")])
    assert fake.started and not (out["results"][0]["ok"] and not out["results"][0].get("spun_off")), out["results"][0]


def test_a_follow_up_that_did_the_rest_takes_that_word_back(monkeypatch):
    M = rec("M", None, "[a] partial: x\n[b] failed: x")
    out, fake = _finish(monkeypatch, M, [req("a", check="c"), req("b", check="d")], checks=[NOTHING, False, NOTHING, True, NOTHING, True],
                        runs=[(None, "[a] done: the rest\n[b] done: x")])
    a, _ = out["results"]
    assert len(fake.started) == 1 and a["piece_state"] == "unverified", out["results"]
    brief = fake.started[0][1].brief
    assert "[a] you reported it as partial; its check `c` passed" in brief and "[b] `d` failed (exit" in brief



def test_the_follow_up_is_told_the_lines_that_say_what_went_wrong(monkeypatch):
    from ccx import checkerrors, testsran
    errors = [{"said": "E   assert 1 == 2"}]
    hidden = {"note": testsran.NOTE_FAILED, "unconfirmed": "its report says that a test failed (1 failed)", "errors": errors}
    M = rec("M", None, "[a] partial: x\n[b] done: x")
    _, fake = _finish(monkeypatch, M, [req("a", check="c"), req("b", check="d")],
                      checks=[hidden, {"passed": False, "exit": 1, "errors": errors}, True, True, True, True], runs=[(None, "[a] done: x\n[b] done: x")])
    a, b = fake.started[0][1].brief.split("- [b] ")
    for told, first in ((a, "its check `c` does not count: its report says that a test failed (1 failed)"), (b, "`d` failed (exit 1)")):
        assert f"{first}. {checkerrors.LABEL}:\n" in told and "E   assert 1 == 2" in told and "boom" in told, told


def test_nor_when_it_is_run_again_or_did_the_piece_on_its_own(monkeypatch):
    fake = _Fake(monkeypatch, [NOTHING, False, False, True], [(None, "")] * 2)
    usual = fake._run
    monkeypatch.setattr("ccx.delegate.run", lambda r, p: usual(r, p) | ({} if r.resume_run else {"mode": "write", "check": {"cmd": "c", "passed": True, "exit": 0, **NOTHING}}))
    out = merge.finish(rec("M"), [req("a", check="c"), req("b", check="d")], [{}, {}], Path("."), CFG)
    a, b = out["results"]
    assert (a["ok"], a["piece_state"]) == (True, "done") and len(fake.started) == 2        # its last check ran tests
    assert (b["ok"], b["kind"], b["spun_off"]) == (False, "unverified", True) and "ccx show R2" in b["hint"]


def test_nor_when_only_the_last_look_at_a_piece_ran_no_test(monkeypatch):
    fake = _Fake(monkeypatch, [False, False, False, False, NOTHING], [(None, "")] * 3)
    usual = fake._run
    monkeypatch.setattr("ccx.delegate.run", lambda r, p: usual(r, p) | ({} if r.resume_run else {"mode": "write", "check": {"cmd": "c", "passed": True, "exit": 0}}))
    out = merge.finish(rec("M"), [req("a", check="c"), req("b", check="d")], [{}, {}], Path("."), CFG)
    a, b = out["results"]
    assert (a["ok"], a["kind"], a["spun_off"]) == (False, "unverified", True) and b["ok"]


def test_a_run_without_a_result_leaves_unchecked_pieces_not_run(monkeypatch):
    out, fake = _finish(monkeypatch, rec("M", "error", ok=False, result=False), [req("a"), req("b")])
    assert [r["piece_state"] for r in out["results"]] == ["not_run", "not_run"] and fake.started == []


def test_a_piece_done_again_on_its_own_goes_on_when_its_named_reviewer_is_gone(monkeypatch):
    out, fake = _finish(monkeypatch, rec("M", None, "[a] done: x\n[b] failed: no"),
                        [req("a", reviewer="claude"), req("b", reviewer="claude")], runs=[(None, "[b] failed: no"), (None, "")])
    assert out["results"][1]["spun_off"] is True
    again = fake.started[1][1]
    assert (again.reviewer, again.reviewer_kept) == ("claude", True)      # its review says so; the batch is not lost
