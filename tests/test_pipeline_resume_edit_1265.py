"""#1265: a stage stopped in its run, the files edited by hand, then `ccx resume w-... --yes`. The continued run often
changes nothing more (the stage had done its work before the stop). Each run of a write stage is written down from
the tree it started on to the one it left: what changed in a run is the stage's, what changed between two of its runs
was done by hand (neither the stage's nor a reason to fail), and a run whose end was never written down (its ccx
killed) leaves changes nobody can tell apart: the pipeline goes on, and says to look at them.

| stopped stage     | done before the stop  | hand edit             | continued run | result                                    |
|-------------------|-----------------------|-----------------------|---------------|-------------------------------------------|
| build             | a.py                  | notes.txt             | no_changes    | done; a.py its own, notes.txt by hand     |
| build             | a.py                  | none                  | no_changes    | done                                      |
| build             | nothing               | notes.txt             | no_changes    | failed (kind no_changes), as before       |
| build, failed     | nothing (no_changes)  | notes.txt             | no_changes    | failed: the hand edit is not its work     |
| build, twice      | a.py, then nothing    | notes.txt, then b.txt | no_changes    | done; only a.py its own                   |
| build             | a.py                  | a.py too              | no_changes    | done; says undo leaves a.py as it is       |
| build, ccx killed | a.py                  | none                  | no_changes    | done; a.py "cannot be told apart": look   |
| build, ccx killed | nothing               | none                  | no_changes    | failed, as before                         |
| build (fix)       | a.py                  | notes.txt             | no_changes    | done                                      |
| review            | (build done)          | notes.txt             | review again  | the review is told notes.txt is by hand   |
| docs              | README.md             | notes.txt             | no_changes    | done; notes.txt not the docs stage's      |
| build (fake CLIs) | a.py                  | notes.txt             | real resume   | done; the review sees the build's diff    |
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_pipeline_resume_917 import StopResume, Unit, stopped  # noqa: E402


def write(path: Path, text: str):
    path.write_text(text, encoding="utf-8")


def nothing(rec):
    rec.update(kind="no_changes", no_changes=True)            # ok stays as the run said (delegate.py)


def killed(rec):
    """Its ccx was killed mid-run: the record says it was cut off, the pipeline never wrote down how it ended."""
    rec.update(ok=False, kind="interrupted", state="stopped")
    return KeyboardInterrupt()


class TheTable(Unit):
    def cut_then(self, stage, did, *, edit="notes.txt", kinds=("plan", "build", "review"), **kw):
        """`stage` stops in its first run after `did()` ran; the person edits `edit` (when given); its continued run
        changes nothing more."""
        def act(n, rec, req):
            if n == 1:
                did()
                stopped(rec)
            else:
                nothing(rec)
        self.act[stage] = act
        out = self.go(kinds, **kw)
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", stage), out.get("why"))
        if edit:
            write(self.cwd / edit, "by hand\n")
        return self.resume(out["pipeline"], yes=bool(edit))

    def row(self, out, stage):
        return [s for s in out["stages"] if s["stage"] == stage][-1]

    def test_build_that_had_done_its_work_and_a_hand_edit(self):
        out = self.cut_then("build", lambda: write(self.cwd / "a.py", "x = 2\n"))
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertEqual((row["stage_changed"], row["hand_edits"]), (["a.py"], ["notes.txt"]))
        self.assertEqual(row["this_run"], "changed nothing more")
        self.assertEqual(self.asked[1:3], [("build", None), ("build", "build-1")])

    def test_the_run_record_stays_as_it_was(self):
        out = self.cut_then("build", lambda: write(self.cwd / "a.py", "x = 2\n"))
        rid = self.row(out, "build")["run_id"]
        rec = json.loads((self.p.runs / rid / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["kind"], "no_changes")              # a fact about that run: not rewritten

    def test_build_that_had_done_its_work_no_hand_edit(self):
        out = self.cut_then("build", lambda: write(self.cwd / "a.py", "x = 2\n"), edit="")
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertNotIn("hand_edits", self.row(out, "build"))

    def test_build_that_had_done_nothing_still_fails(self):
        out = self.cut_then("build", lambda: None)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out)
        self.assertIn("no_changes", out["why"])
        self.assertNotIn("stage_changed", self.row(out, "build"))

    def test_failed_with_nothing_then_a_hand_edit_is_not_its_work(self):
        self.act["build"] = lambda n, rec, req: nothing(rec)
        out = self.go()
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))
        write(self.cwd / "notes.txt", "by hand\n")
        out = self.resume(out["pipeline"], yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))
        self.assertIn("no_changes", out["why"])
        self.assertEqual(self.row(out, "build")["hand_edits"], ["notes.txt"])

    def test_stopped_twice_each_time_a_hand_edit(self):
        def act(n, rec, req):
            if n == 1:
                write(self.cwd / "a.py", "x = 2\n")
            if n < 3:
                stopped(rec)
            else:
                nothing(rec)
        self.act["build"] = act
        out = self.go()
        wid = out["pipeline"]
        write(self.cwd / "notes.txt", "by hand\n")
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("stopped", "build"), out.get("why"))
        write(self.cwd / "b.txt", "by hand too\n")
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        # the edit made after the first stop is not the stage's (the old record's stop tree held it)
        self.assertNotIn("notes.txt", row.get("stage_changed") or row.get("changed_before_stop") or [])
        self.assertEqual((row["stage_changed"], row["hand_edits"]), (["a.py"], ["b.txt", "notes.txt"]))

    # ---- second review (fff83ac3): "nobody can tell" only for a run that started and whose end ccx did not see

    def test_a_run_that_never_started_leaves_no_unclear(self):
        def act(n, rec, req):
            if n == 1:
                stopped(rec)
            elif n == 2:
                raise ValueError("refused: allowed_models")      # before its run.json: it never started
            else:
                nothing(rec)
        self.act["build"] = act
        wid = self.go()["pipeline"]
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))
        self.assertIn("could not start", out["why"])
        write(self.cwd / "notes.txt", "by hand\n")
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))
        row = self.row(out, "build")
        self.assertNotIn("unclear", row)
        self.assertEqual(row["hand_edits"], ["notes.txt"])

    def test_an_error_after_it_started_still_records_how_it_left_the_tree(self):
        def act(n, rec, req):
            if n == 1:
                write(self.cwd / "a.py", "x = 2\n")
                return OSError("the pipe broke")                 # after its run.json: it had started
            nothing(rec)
        self.act["build"] = act
        out = self.go()
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))
        write(self.cwd / "notes.txt", "by hand\n")
        out = self.resume(out["pipeline"], yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertNotIn("unclear", row)
        self.assertEqual((row["stage_changed"], row["hand_edits"]), (["a.py"], ["notes.txt"]))

    def test_a_run_that_ended_unrecorded_uses_its_end_snapshot(self):
        from ccx import workspace

        def act(n, rec, req):
            if n == 1:
                write(self.cwd / "a.py", "x = 2\n")
                d = self.p.runs / req["run_id"]
                d.mkdir(parents=True, exist_ok=True)
                (d / "undo.json").write_text(json.dumps({"after": workspace.tree_state(self.cwd)}), encoding="utf-8")
                return KeyboardInterrupt()                       # it ended; its ccx did not get to write that down
        self.act["build"] = act
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next(self.folder("x").parent.iterdir()).name
        write(self.cwd / "notes.txt", "by hand\n")
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertNotIn("unclear", row)
        self.assertEqual(row["hand_edits"], ["notes.txt"])
        self.assertNotIn("look_at", out)

    def test_changed_then_put_back_by_hand_is_not_its_work(self):
        self.act["build"] = lambda n, rec, req: (write(self.cwd / "a.py", "x = 2\n"), stopped(rec)) if n == 1 \
            else nothing(rec)
        wid = self.go()["pipeline"]
        write(self.cwd / "a.py", "x = 1\n")                     # put back as it was
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))

    def test_the_review_diff_leaves_out_files_only_edited_by_hand(self):
        self.act["build"] = lambda n, rec, req: (write(self.cwd / "a.py", "x = 2\n"), stopped(rec)) if n == 1 \
            else nothing(rec)
        wid = self.go()["pipeline"]
        write(self.cwd / "notes[1].txt", "HANDTEXT\n")           # a name with a wildcard in it
        write(self.cwd / "test_hand.py", "HANDTEST = 1\n")
        write(self.cwd / "a.py", "x = 2\nHANDA = 1\n")
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        brief = [b for s, b in self.briefs if s == "review"][-1]
        self.assertNotIn("HANDTEXT", brief)
        self.assertNotIn("HANDTEST", brief)
        self.assertIn("+x = 2", brief)
        self.assertIn("HANDA", brief)                            # edited by both: in the diff, and said
        about = brief.split("## About this change")[1].split("## Answer")[0]
        self.assertIn("notes[1].txt", about)
        self.assertIn("test_hand.py", about)
        self.assertIn("a.py", about)
        self.assertNotIn("test_hand.py", brief.split("## About this change")[0])

    def test_the_docs_stage_that_had_done_its_work_is_not_nothing_to_change(self):
        out = self.cut_then("docs", lambda: write(self.cwd / "README.md", "x is 2"), kinds=("build", "docs"))
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "docs")
        self.assertNotEqual(row["headline"], "NOTHING_TO_CHANGE")
        self.assertNotIn("nothing_to_change", row)

    def test_look_at_is_said_once_per_stage(self):
        def act(n, rec, req):
            if n == 1:
                write(self.cwd / "a.py", "x = 2\n")
                return killed(rec)
            nothing(rec)
            if n == 2:
                rec["result"]["status"] = rec["status"] = "blocked"
        self.act["build"] = act
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next(self.folder("x").parent.iterdir()).name
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertEqual(len(out["look_at"]), 1, out["look_at"])

    # ---- third review (dc698404)

    def test_the_review_diff_in_a_subfolder_keeps_the_builders_files_outside_it(self):
        from ccx import pipeline
        sub = self.cwd / "sub"
        sub.mkdir()
        write(sub / "s.py", "s = 1\n")
        self.git("add", "sub/s.py")
        self.git("commit", "-qm", "sub")
        self.act["build"] = lambda n, rec, req: (write(self.cwd / "outside.py", "OUTSIDE = 1\n"), stopped(rec)) \
            if n == 1 else nothing(rec)
        lineup = pipeline.Lineup("t", sub, "claude", tuple(
            pipeline.Seat(k, m, "T2", "test", "codex", "gpt-6.1-sol", "low")
            for k, m in (("build", "write"), ("review", "read"))), (), ())
        wid = pipeline.run(self.p, {}, lineup, "change x", runner=self.runner)["pipeline"]
        write(self.cwd / "hand.txt", "HANDROOT\n")
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        brief = [b for s, b in self.briefs if s == "review"][-1]
        self.assertIn("OUTSIDE = 1", brief)
        self.assertNotIn("HANDROOT", brief)

    def test_thousands_of_hand_edited_files(self):
        self.act["build"] = lambda n, rec, req: (write(self.cwd / "a.py", "x = 2\n"), stopped(rec)) if n == 1 \
            else nothing(rec)
        wid = self.go()["pipeline"]
        d = self.cwd / "many_hand_edited_files_with_a_rather_long_folder_name"
        d.mkdir()
        for i in range(1500):
            write(d / f"hand_edited_file_number_{i:05}.txt", "HANDMANY\n")
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        brief = [b for s, b in self.briefs if s == "review"][-1]
        self.assertIn("+x = 2", brief)
        self.assertNotIn("HANDMANY", brief)
        self.assertNotIn("no longer has", brief)

    def test_a_diff_prefix_setting_does_not_let_hand_edits_back_in(self):
        for name, value in (("diff.noprefix", "true"), ("diff.srcPrefix", "x/")):
            with self.subTest(setting=name):
                from ccx import pipeline, workspace
                before = workspace.full_tree(self.cwd)
                write(self.cwd / "a.py", "x = 2\n")
                write(self.cwd / "hand.txt", "HANDPREFIX\n")
                after = workspace.full_tree(self.cwd)
                self.git("config", name, value)
                text = pipeline._tree_diff(self.cwd, before, after, ["hand.txt"])
                self.assertIn("+x = 2", text)
                self.assertNotIn("HANDPREFIX", text)
                write(self.cwd / "a.py", "x = 1\n")
                (self.cwd / "hand.txt").unlink()
                self.git("config", "--unset-all", name)

    def test_undo_note_only_for_a_file_that_still_differs(self):
        def act(n, rec, req):
            if n == 1:
                write(self.cwd / "a.py", "x = 2\n")
                write(self.cwd / "b.py", "y = 2\n")
                stopped(rec)
            else:
                nothing(rec)
        self.act["build"] = act
        wid = self.go()["pipeline"]
        write(self.cwd / "a.py", "x = 1\n")                     # put back by hand
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertEqual(row["stage_changed"], ["b.py"])
        self.assertNotIn("undo_note", row)

    def test_a_long_file_name_is_cut(self):
        from ccx import pipeline
        got = pipeline._few(["d/" + "x" * 300])
        self.assertLessEqual(len(got[0]), 121)
        self.assertTrue(got[0].endswith("…"))

    def test_the_same_file_edited_by_both(self):
        out = self.cut_then("build", lambda: write(self.cwd / "a.py", "x = 2\n"), edit="a.py")
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertEqual((row["stage_changed"], row["hand_edits"]), (["a.py"], ["a.py"]))
        self.assertIn("a.py", row["undo_note"])
        self.assertIn("also edited by hand", row["undo_note"])

    def test_ccx_killed_after_its_work(self):
        def act(n, rec, req):
            if n == 1:
                write(self.cwd / "a.py", "x = 2\n")
                return killed(rec)
            nothing(rec)
        self.act["build"] = act
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next(self.folder("x").parent.iterdir()).name
        out = self.resume(wid, yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertEqual(row["unclear"], ["a.py"])
        self.assertNotIn("stage_changed", row)
        self.assertTrue(any("a.py" in x and "cannot be told apart" in x for x in out["look_at"]), out)
        self.assertIn("look", out["summary"])

    def test_ccx_killed_having_done_nothing_still_fails(self):
        def act(n, rec, req):
            if n == 1:
                return killed(rec)
            nothing(rec)
        self.act["build"] = act
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        wid = next(self.folder("x").parent.iterdir()).name
        out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out.get("why"))

    def test_the_fix_round(self):
        def review(n, rec, req):
            if n == 1:
                rec["result"].update(summary="REVIEW: issues", open_questions=["[must] fix it"])
        self.act["review"] = review
        self.act["build"] = lambda n, rec, req: write(self.cwd / "a.py", "x = 2\n")
        out = self.cut_then("build (fix)", lambda: write(self.cwd / "a.py", "x = 3\n"))
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build (fix)")
        self.assertEqual((row["stage_changed"], row["hand_edits"]), (["a.py"], ["notes.txt"]))
        again = [b for s, b in self.briefs if s == "review (again)"][-1]
        self.assertIn("notes.txt", again.split("## Answer")[0])
        self.assertIn("by hand", again)

    def test_a_hand_edit_while_the_review_was_stopped_is_named_to_it(self):
        self.act["build"] = lambda n, rec, req: write(self.cwd / "a.py", "x = 2\n")
        self.act["review"] = lambda n, rec, req: stopped(rec) if n == 1 else None
        out = self.go()
        write(self.cwd / "notes.txt", "by hand\n")
        out = self.resume(out["pipeline"], yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        brief = [b for s, b in self.briefs if s == "review"][-1]
        self.assertIn("notes.txt", brief)
        self.assertIn("by hand", brief)

    def test_many_hand_edited_files_are_cut_and_kept_whole_in_the_record(self):
        def edits():
            for i in range(30):
                write(self.cwd / f"n{i:02}\x01.txt" if i == 0 else self.cwd / f"n{i:02}.txt", "x\n")
        self.act["build"] = lambda n, rec, req: (write(self.cwd / "a.py", "x = 2\n"), stopped(rec)) if n == 1 \
            else nothing(rec)
        self.act["review"] = lambda n, rec, req: None
        out = self.go()
        try:
            edits()
        except OSError:                          # a name the file system does not take: one without it
            write(self.cwd / "n00.txt", "x\n")
            for i in range(1, 30):
                write(self.cwd / f"n{i:02}.txt", "x\n")
        out = self.resume(out["pipeline"], yes=True)
        self.assertEqual(out["state"], "done", out.get("why"))
        row = self.row(out, "build")
        self.assertEqual(len(row["hand_edits"]), 21)
        self.assertIn("and 10 more", row["hand_edits"][-1])
        self.assertFalse(any("\x01" in x for x in row["hand_edits"]))
        full = self.doc(out["pipeline"])["progress"]["parts"]["build"]["hand"]
        self.assertEqual(len(full), 30)
        brief = [b for s, b in self.briefs if s == "review"][-1]
        self.assertIn("and 10 more", brief)
        self.assertNotIn("\x01", brief)

    def test_the_docs_stage(self):
        out = self.cut_then("docs", lambda: write(self.cwd / "README.md", "x is 2"), kinds=("build", "docs"))
        self.assertEqual(out["state"], "done", out.get("why"))
        self.assertNotIn("outside_paths", self.row(out, "docs"))


class WithTheFakeCLIs(StopResume):
    def test_build_stopped_after_its_work_hand_edit_yes(self):
        wid = self.stop_at("build", "e1")
        write(self.work / "notes.txt", "by hand")
        ask = self.cli("resume", wid, code=1)
        self.assertTrue(ask["needs_yes"], ask)
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["state"], "done", out.get("why"))
        build = [s for s in out["stages"] if s["stage"] == "build"][-1]
        self.assertEqual((build["stage_changed"], build["hand_edits"]), (["a.py"], ["notes.txt"]))
        review = [x for x in self.prompts("claude") if "[ccx review" in x][-1]
        self.assertIn("+x = 2", review)                         # the build's change, not an empty one
        self.assertIn("notes.txt", review)
        self.assertIn("by hand", review)
        rid = build["run_id"]
        rec = json.loads((self.hub / "ccx" / "runs" / rid / "run.json").read_text(encoding="utf-8")) \
            if (self.hub / "ccx" / "runs" / rid / "run.json").exists() else None
        if rec is not None:
            self.assertEqual(rec.get("kind"), "no_changes")      # the run's record says what that run did
        for cmd in out["undo"]:                                  # the receipt's undo puts the build back
            self.cli(*cmd.split()[1:])
        self.assertEqual((self.work / "a.py").read_text(encoding="utf-8"), "x = 1\n")

    def test_the_same_file_edited_by_hand_undo_leaves_it(self):
        wid = self.stop_at("build", "e2")
        write(self.work / "a.py", "x = 2\ny = 'by hand'\n")
        out = self.cli("resume", wid, "--yes")
        self.assertEqual(out["state"], "done", out.get("why"))
        build = [s for s in out["stages"] if s["stage"] == "build"][-1]
        self.assertIn("a.py", build["undo_note"])
        blocked = []
        for cmd in out["undo"]:
            blocked.append(self.cli(*cmd.split()[1:-1]).get("apply_blocked", ""))      # the preview first, as the note says
            self.cli(*cmd.split()[1:], code=2 if blocked[-1] else 0)
        self.assertIn("a.py", " ".join(blocked))
        self.assertIn("by hand", (self.work / "a.py").read_text(encoding="utf-8"))   # as the note says: left
