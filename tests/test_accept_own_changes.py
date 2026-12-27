"""`ccx q accept` lands a piece only when what changes in the project is what the piece's own diff shows: the history of
its branch may go another way (a sync, a rebase, a resolved conflict), the other files of the project stay as they are.
Git in temp folders; the runs are played by their records (undo.json, as ccx writes it) and git steps in the worktree."""
import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from ccx import accept as acc, autonomy, grant_actions, landed, lanes, queue as wq, workspace
from ccx.config import Paths, load_config
from ccx.workspace import chain_snapshot, mark_run_end, undo_snapshot
from test_queue_accept import AcceptEnv, GIT, git


def line(folder, n, text):
    f = Path(folder) / "doc.txt"
    rows = f.read_text(encoding="utf-8").splitlines()
    rows[n - 1] = text
    f.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="")


def save(folder, msg="work"):
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", msg)


def merge(wt, line5=None, commit=True):
    """Merge the project's branch into the worktree; line 5 of doc.txt settled as `line5` when both sides changed it."""
    subprocess.run([*GIT, "merge", "-q", "--no-ff", "--no-commit", "work"], cwd=wt, capture_output=True)
    if line5:
        git(wt, "checkout", "--theirs", "doc.txt")
        line(wt, 5, line5)
        git(wt, "add", "doc.txt")
    if commit:
        save(wt, "merge work")


def merge_and_edit(wt):
    """Take up the project's commits, then edit the files that came with them."""
    merge(wt)
    (Path(wt) / "other.txt").unlink()
    line(wt, 25, "line 25")
    save(wt)


class OwnEnv(AcceptEnv):
    """The piece changes line 5 of doc.txt and adds piece.txt; meanwhile the project gets other.txt and line 25 of
    doc.txt (and line 5 too with `clash`)."""

    def setUp(self):
        super().setUp()
        self.repo()
        for k, v in (("user.name", "t"), ("user.email", "t@t"), ("core.autocrlf", "false")):
            git(self.work, "config", k, v)
        (self.work / "doc.txt").write_text("".join(f"line {n}\n" for n in range(1, 31)), encoding="utf-8", newline="")
        save(self.work, "doc")
        git(self.work, "branch", "side")
        (self.work / "second.txt").write_text("2\n", encoding="utf-8")
        save(self.work, "second")
        self.p = Paths(self.hub)

    def theirs(self, clash=False):
        (self.work / "other.txt").write_text("other\n", encoding="utf-8")
        line(self.work, 25, "theirs 25")
        if clash:
            line(self.work, 5, "theirs 5")
        save(self.work, "the project goes on")

    def play(self, run_id, wt, steps, snap, commit=True, **rec):
        """One run in `wt`: its start record, its steps, its end record, and ccx's commit of what it left."""
        d = self.p.runs / run_id
        d.mkdir(parents=True, exist_ok=True)
        rec = {"run_id": run_id, "cwd": str(wt), "mode": "write", "to": "codex", "ok": True, "kind": "ok",
               "state": "finished", "check": {"cmd": "x", "passed": True}, **rec}
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        (d / "undo.json").write_text(json.dumps(snap), encoding="utf-8")
        if steps:
            steps(wt)
        mark_run_end(d, Path(wt))
        if commit:                     # the queue does this after its own runs, `ccx resume` does not
            lanes.commit_block(rec)

    def one(self, steps=None, clash=False, own=True):
        """-> (the piece's id, its worktree). `steps`: what the run does after its own changes and after the project
        moved on."""
        q = self.piece("one", {})
        wt = self.item(q)["worktree"]

        def run(wt):
            if own:
                line(wt, 5, "piece 5")
                (Path(wt) / "piece.txt").write_text("piece\n", encoding="utf-8")
            self.theirs(clash)
            if steps:
                steps(wt)
        self.play(self.item(q)["run"], wt, run, undo_snapshot(Path(wt)))
        return q, wt

    def resume(self, q, steps, name="r2"):
        """`ccx resume` of the piece's run by the lead: the queue item goes on naming the first run."""
        it = self.item(q)
        rid = f"{it['run']}-{name}"
        rec = {"run_id": rid, "resumed_from": it["run"]}
        snap = chain_snapshot(self.p, rec, Path(it["worktree"]), it["run"])
        self.play(rid, it["worktree"], steps, snap, commit=False, resumed_from=it["run"])

    def another(self, q, how, steps, after=None, **run):
        """A second queue item whose run went on in the worktree of `q` (from its run `after`): "resumed", or
        "continued" with a new task."""
        first, wt = self.item(q), self.item(q)["worktree"]
        q2, r2 = wq.add(self.work, "two", "two")["id"], f"{first['run']}-two"
        rec = {"resumed_from": after or first["run"], "continued": how == "continued"}
        snap = (undo_snapshot(Path(wt)) if how == "continued" else
                chain_snapshot(self.p, {"run_id": r2, **rec}, Path(wt), first["run"]))
        if getattr(self, "began", False):                  # as ccx writes it since it notes how a run found the files
            snap["began"] = workspace.files_id(Path(wt))
            snap.pop("base")
        self.play(r2, wt, steps, snap, **{**rec, **run})
        wq.update(self.work, q2, status="done", run=r2, agent="codex", worktree=wt, branch=first["branch"], verdict=None)
        return q2

    def item(self, q):
        return wq.load(self.work)["items"][q]

    def take(self, q, **kw):
        with mock.patch.object(acc, "run_check", return_value={"cmd": "x", "exit": 0, "passed": True, "seconds": 0.1,
                                                               "tail": ""}):
            return acc.accept(self.p, load_config(self.p), self.work, [q], **kw)

    def doc(self, n):
        return (self.work / "doc.txt").read_text(encoding="utf-8").splitlines()[n - 1]

    def lands(self, q, line5="piece 5", line25="theirs 25"):
        dry, _ = self.take(q, dry_run=True)
        self.assertTrue(dry.get("plan"), dry)
        out, code = self.take(q)
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q]), out)
        self.assertEqual((self.doc(5), self.doc(25)), (line5, line25))
        self.assertTrue((self.work / "other.txt").exists() and (self.work / "piece.txt").exists())
        return out

    def stops(self, q, *words, dry=True):
        before = git(self.work, "rev-parse", "HEAD")
        for kw in ([{"dry_run": True}] if dry else []) + [{}]:
            out, code = self.take(q, **kw)
            self.assertEqual((code, out.get("accepted"), out.get("plan")), (2, None if kw else [], None), out)
            why = out["refused"][0]["why"]
            for w in (*words, f"`ccx q done {q} --ok 1`"):
                self.assertIn(w, why)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), before)
        self.assertEqual(git(self.work, "status", "--porcelain", "-uno"), "")
        self.assertIsNone(self.item(q).get("verdict"))
        return why


class TestTheRunsOwnHistory(OwnEnv):
    def test_plain_and_self_committed_pieces_land(self):
        for n, steps in enumerate((None, save)):
            with self.subTest(n):
                q, _ = self.one(steps)
                self.lands(q)
                self.tearDown()
                self.setUp()

    def test_a_clean_sync_or_rebase_lands(self):
        for how in ("merge", "rebase"):
            with self.subTest(how):
                def steps(wt):
                    save(wt)
                    git(wt, how, "-q", "work")
                q, _ = self.one(steps)
                self.lands(q)
                self.tearDown()
                self.setUp()

    def test_a_line_taken_in_by_a_clean_sync_and_changed_again_by_the_project_lands(self):
        q, _ = self.one(lambda wt: (save(wt), git(wt, "merge", "-q", "work")))
        line(self.work, 25, "theirs again 25")
        save(self.work, "the project goes on")
        self.lands(q, line25="theirs again 25")

    def test_files_of_the_project_edited_after_a_sync_are_named(self):
        q, _ = self.one(lambda wt: (save(wt), merge_and_edit(wt)))
        why = self.stops(q, "doc.txt, other.txt", "does not show", "in its worktree and accept it again")
        self.assertNotIn("settled", why)

    def test_a_verdict_given_before_does_not_skip_the_comparison(self):
        q, _ = self.one(lambda wt: (save(wt), merge_and_edit(wt)))
        wq.update(self.work, q, verdict=True)
        out, code = self.take(q)
        self.assertEqual((code, out["accepted"]), (2, []))
        self.assertTrue((self.work / "other.txt").exists())

    def test_every_common_ancestor_counts(self):
        """A branch from before the piece started, which the project took in as well: two common ancestors then."""
        git(self.work, "checkout", "-q", "side")
        (self.work / "side.txt").write_text("side\n", encoding="utf-8")
        save(self.work, "side")
        git(self.work, "checkout", "-q", "work")

        def steps(wt):
            save(wt)
            git(self.work, "merge", "-q", "--no-ff", "-m", "side in", "side")
            git(wt, "merge", "-q", "--no-ff", "-m", "sync", "side")
            (Path(wt) / "side.txt").unlink()
        q, _ = self.one(steps)
        self.stops(q, "side.txt")

    def test_a_file_both_sides_changed_and_the_run_settled_is_refused(self):
        def committed(wt):
            save(wt)
            merge(wt, line5="piece 5")

        def left_open(wt):
            save(wt)
            merge(wt, line5="piece 5", commit=False)

        def synced_then_went_on(wt):
            save(wt)
            git(wt, "merge", "-q", "work")
            line(wt, 25, "piece 25")
        for steps, clash in ((committed, True), (left_open, True), (synced_then_went_on, False)):
            with self.subTest(steps.__name__):
                q, _ = self.one(steps, clash)
                why = self.stops(q, "left a merge unfinished" if steps is left_open else "its run already settled",
                                 "doc.txt")
                self.assertNotIn("accept it again", why)              # only a merge by hand helps here
                self.tearDown()
                self.setUp()

    def test_without_a_start_record_it_is_refused(self):
        q, _ = self.one()
        (self.p.runs / self.item(q)["run"] / "undo.json").unlink()
        self.stops(q, "no record of where its work started")


class TestSettledByTheLead(OwnEnv):
    def test_the_conflict_the_lead_resolved_lands(self):
        for how in ("committed", "left open", "rebased"):
            with self.subTest(how):
                q, wt = self.one(clash=True)
                out, _ = self.take(q)
                self.assertEqual(out["conflict"][0]["conflicts"], ["doc.txt"])
                self.assertIn("yourself", out["conflict_next"])
                if how == "rebased":
                    subprocess.run([*GIT, "rebase", "-q", "work"], cwd=wt, capture_output=True)
                    git(wt, "checkout", "--ours", "doc.txt")             # in a rebase: what it goes on top of
                    line(wt, 5, "both 5")
                    git(wt, "add", "-A")
                    git(wt, "-c", "core.editor=true", "rebase", "--continue")
                else:
                    merge(wt, line5="both 5", commit=how == "committed")
                if how == "left open":                                   # ccx commits it, and asks to accept again
                    self.assertIn("2 parents", self.take(q)[0]["failed"][0]["why"])
                self.lands(q, line5="both 5")
                self.tearDown()
                self.setUp()

    def test_left_open_by_the_lead_after_a_run_that_committed_itself(self):
        q, wt = self.one(save, clash=True)
        self.assertTrue(self.take(q)[0].get("conflict"))
        merge(wt, line5="both 5", commit=False)
        self.assertIn("2 parents", self.take(q)[0]["failed"][0]["why"])
        self.lands(q, line5="both 5")

    def without_merge_note(self, q, how):
        f = self.p.runs / self.item(q)["run"] / "undo.json"
        snap = json.loads(f.read_text(encoding="utf-8"))
        snap.pop("merging") if how == "missing" else snap.update(merging=None)
        f.write_text(json.dumps(snap), encoding="utf-8")

    def test_an_end_record_without_the_merge_entry(self):
        for how in ("missing", "unknown"):
            with self.subTest(how):
                q, wt = self.one(clash=True)
                self.without_merge_note(q, how)
                merge(wt, line5="both 5")
                why = self.stops(q, "no record of whether it left a merge unfinished", "doc.txt")
                self.assertNotIn("already settled", why)
                self.tearDown()
                self.setUp()
                q, wt = self.one()
                self.without_merge_note(q, how)
                merge(wt)
                self.lands(q)
                self.tearDown()
                self.setUp()

    def test_the_merge_entry_when_git_cannot_say(self):
        q, wt = self.one()
        d = self.p.runs / self.item(q)["run"]
        real = workspace._git
        with mock.patch.object(workspace, "_git", lambda cwd, *a: (128, "") if "MERGE_HEAD" in a else real(cwd, *a)):
            mark_run_end(d, Path(wt))
        self.assertIsNone(json.loads((d / "undo.json").read_text(encoding="utf-8"))["merging"])
        mark_run_end(d, Path(wt))
        self.assertIs(json.loads((d / "undo.json").read_text(encoding="utf-8"))["merging"], False)

    def test_a_run_without_an_end_record_is_named(self):
        q, wt = self.one(clash=True)
        run = self.item(q)["run"]
        f = self.p.runs / run / "undo.json"
        snap = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({k: v for k, v in snap.items() if k != "after"}), encoding="utf-8")
        merge(wt, line5="both 5")
        self.assertNotIn("already settled", self.stops(q, f"run {run} has no record of how it ended", "doc.txt"))

    def test_a_resume_after_the_lead_resolved_it_lands(self):
        q, wt = self.one(clash=True)
        merge(wt, line5="both 5")
        self.resume(q, lambda wt: line(wt, 6, "fixed 6"))
        self.lands(q, line5="both 5")
        self.assertEqual(self.doc(6), "fixed 6")

    def test_the_lead_goes_on_after_a_clean_sync(self):
        q, wt = self.one()
        git(wt, "merge", "-q", "work")
        line(wt, 25, "lead 25")
        self.lands(q, line25="lead 25")

    def test_files_of_the_project_edited_by_the_lead_are_named_too(self):
        q, wt = self.one()
        merge_and_edit(wt)
        self.stops(q, "doc.txt, other.txt")

    def test_put_right_in_the_worktree_it_lands(self):
        q, wt = self.one(lambda wt: (save(wt), merge_and_edit(wt)))
        self.stops(q, "other.txt")
        git(wt, "checkout", "work", "--", "other.txt")
        line(wt, 25, "theirs 25")
        self.lands(q)

    def test_merged_by_hand_and_a_verdict_settles_it(self):
        q, wt = self.one(lambda wt: (save(wt), merge(wt, line5="both 5")), clash=True)
        why = self.stops(q, "its run already settled")
        self.assertIn(f"merge --no-ff --no-commit ccx/{self.item(q)['run']}`", why)
        git(self.work, "merge", "--no-ff", "--no-commit", f"ccx/{self.item(q)['run']}")
        git(self.work, "commit", "-qm", "by hand")
        wq.update(self.work, q, verdict=True)
        self.assertIn("already accepted", self.take(q)[0]["refused"][0]["why"])


class TestConflictNames(OwnEnv):
    def test_the_names_in_the_text_are_shown_names_and_the_field_has_the_real_ones(self):
        names = ["doc.txt", "src/a_b-1.py", "\u6587\u6863.md", "x;y&z$w.txt", "two\nlines.txt"]
        q, _ = self.one()
        with mock.patch.object(autonomy, "merge_branch", return_value={
                "merged": False, "prev": None, "head": None, "conflicts": names, "error": "conflict"}):
            row = self.take(q)[0]["conflict"][0]
        self.assertEqual(row["conflicts"], names)
        self.assertIn("conflict in doc.txt, src/a_b-1.py, \u6587\u6863.md, x?y?z?w.txt, two?lines.txt with what", row["why"])


class TestSettledByAResume(OwnEnv):
    def settle(self, commit):
        q, wt = self.one(clash=True)
        self.assertTrue(self.take(q)[0].get("conflict"))
        self.resume(q, lambda wt: merge(wt, line5="piece 5", commit=commit))
        return q, wt

    def test_committed_by_the_resume(self):
        q, _ = self.settle(commit=True)
        self.stops(q, "its run already settled", "doc.txt")

    def test_left_open_by_the_resume(self):
        """ccx commits the open merge at the first accept, which says so and fails."""
        q, _ = self.settle(commit=False)
        self.assertIn("2 parents", self.take(q)[0]["failed"][0]["why"])
        why = self.stops(q, "left a merge unfinished", "doc.txt")
        self.assertNotIn("already settled", why)

    def test_left_open_with_the_conflict_not_marked_resolved(self):
        q, wt = self.one(clash=True)

        def steps(wt):
            subprocess.run([*GIT, "merge", "-q", "work"], cwd=wt, capture_output=True)
            text = git(wt, "show", "work:doc.txt")
            (Path(wt) / "doc.txt").write_text(text + "\n", encoding="utf-8", newline="")
            line(wt, 5, "piece 5")
        self.resume(q, steps)
        self.take(q)
        self.stops(q, "left a merge unfinished", "doc.txt")

    def test_left_open_by_the_resume_and_committed_by_the_lead(self):
        q, wt = self.settle(commit=False)
        git(wt, "commit", "-q", "--no-edit")
        self.stops(q, "left a merge unfinished", "doc.txt")

    def test_found_among_many_later_runs(self):
        q, _ = self.settle(commit=True)
        for n in range(90):
            d = self.p.runs / f"20991231-{n:06d}-x"
            d.mkdir()
            (d / "run.json").write_text(json.dumps({"run_id": d.name, "mode": "write", "cwd": str(self.work)}),
                                        encoding="utf-8")
        self.stops(q, "its run already settled")

    def test_a_record_that_cannot_be_read_is_no_yes(self):
        q, _ = self.settle(commit=True)
        (self.p.runs / f"{self.item(q)['run']}-r2" / "run.json").write_text("{", encoding="utf-8")
        self.stops(q, "cannot read the record of every run")


class TestOnceMerged(OwnEnv):
    """ccx merged the branch once, and the project changed the same line of it since: the next work in that worktree
    goes on from what was merged."""

    def next_one(self, how):
        q, wt = self.one(save)
        self.lands(q)
        line(self.work, 5, "theirs again 5")
        save(self.work, "the project changes the same line")
        return self.another(q, how, lambda wt: line(wt, 15, "second 15"))

    def test_the_next_piece_of_the_worktree_lands(self):
        self.lands(self.next_one("continued"), line5="theirs again 5")
        self.assertEqual(self.doc(15), "second 15")

    def test_work_that_changes_back_what_was_merged_lands(self):
        q, wt = self.one(save)
        self.lands(q)

        def steps(wt):
            line(wt, 5, "line 5")
            (Path(wt) / "piece.txt").unlink()
        out, code = self.take(self.another(q, "resumed", steps))
        self.assertEqual((code, len(out["accepted"])), (0, 1), out)
        self.assertEqual((self.doc(5), self.doc(25), (self.work / "piece.txt").exists()), ("line 5", "theirs 25", False))

    def test_a_resume_of_the_merged_run_lands(self):
        self.lands(self.next_one("resumed"), line5="theirs again 5")
        self.assertEqual(self.doc(15), "second 15")

    def test_a_resume_again_after_a_second_merge_lands(self):
        q2 = self.next_one("resumed")
        self.lands(q2, line5="theirs again 5")
        wt, r2 = self.item(q2)["worktree"], self.item(q2)["run"]
        line(self.work, 15, "theirs 15")
        save(self.work, "the project changes that line too")
        q3, r3 = wq.add(self.work, "three", "three")["id"], f"{r2}-three"
        rec = {"run_id": r3, "resumed_from": r2}
        self.play(r3, wt, lambda wt: line(wt, 10, "third 10"), chain_snapshot(self.p, rec, Path(wt), r2),
                  resumed_from=r2)
        wq.update(self.work, q3, status="done", run=r3, agent="codex", worktree=wt, branch=self.item(q2)["branch"],
                  verdict=None)
        self.lands(q3, line5="theirs again 5")
        self.assertEqual((self.doc(10), self.doc(15)), ("third 10", "theirs 15"))

    def test_a_line_of_the_project_edited_after_that_merge_is_refused(self):
        """The merged branch had line 25 from a sync, and a resume edited it."""
        q, wt = self.one(lambda wt: (save(wt), git(wt, "merge", "-q", "work")))
        first = self.item(q)
        self.lands(q)
        line(self.work, 5, "theirs again 5")
        save(self.work, "the project changes the piece's line")
        q2, r2 = wq.add(self.work, "two", "two")["id"], f"{first['run']}-two"
        rec = {"run_id": r2, "resumed_from": first["run"]}
        self.play(r2, wt, lambda wt: line(wt, 25, "line 25"), chain_snapshot(self.p, rec, Path(wt), first["run"]),
                  resumed_from=first["run"])
        wq.update(self.work, q2, status="done", run=r2, agent="codex", worktree=wt, branch=first["branch"], verdict=None)
        self.stops(q2, "doc.txt")


class TestTakenOutAgain(OwnEnv):
    """A part of the piece was merged before and reverted since: accept names its files and says what to do first."""

    def part(self, how="merge", steps=None):
        """The piece, merged by hand."""
        q, wt = self.one(steps)
        b = self.item(q)["branch"]
        if how == "fast-forward":
            git(wt, "merge", "-q", "--no-edit", "work")
            git(self.work, "merge", "-q", "--ff-only", b)
        else:
            git(self.work, "merge", "-q", "--no-ff", "-m", "by hand", b)
        return q, wt

    def revert(self, *how):
        git(self.work, "revert", "--no-edit", *how, "HEAD")

    def more(self, q):
        self.resume(q, lambda wt: (Path(wt) / "more.txt").write_text("more\n", encoding="utf-8"))

    def test_reverted_and_resumed_is_refused(self):
        for how in ("merge", "fast-forward"):
            with self.subTest(how):
                q, _ = self.part(how)
                self.revert("-m", "1" if how == "merge" else "2")
                self.more(q)
                self.stops(q, "piece.txt", "revert")
                self.assertFalse((self.work / "more.txt").exists())
                self.tearDown()
                self.setUp()

    def test_merged_by_ccx_and_reverted_is_refused(self):
        q, wt = self.one(save)
        self.lands(q)
        self.revert("-m", "1")
        q2 = self.another(q, "resumed", lambda wt: line(wt, 15, "second 15"))
        self.stops(q2, "piece.txt", "revert")

    def test_the_project_merged_into_the_worktree_after_the_revert_is_refused(self):
        for more in (False, True):
            with self.subTest(more=more):
                q, wt = self.part()
                self.revert("-m", "1")
                git(wt, "merge", "-q", "--no-edit", "work")
                if more:
                    self.more(q)
                self.stops(q, "piece.txt", "revert")
                self.tearDown()
                self.setUp()

    def test_the_revert_reverted_lands(self):
        q, _ = self.part()
        self.revert("-m", "1")
        self.more(q)
        self.revert()
        self.lands(q)
        self.assertTrue((self.work / "more.txt").exists())

    def test_made_again_in_the_worktree_lands(self):
        q, wt = self.part()
        self.revert("-m", "1")
        git(wt, "merge", "-q", "--no-edit", "work")
        line(wt, 5, "piece 5")
        (Path(wt) / "piece.txt").write_text("piece\n", encoding="utf-8")
        self.lands(q)

    def test_not_reverted_and_the_same_file_changed_by_others_lands(self):
        for n in (5, 6, 20):
            with self.subTest(line=n):
                q, _ = self.part()
                line(self.work, n, "others")
                save(self.work, "another piece")
                self.more(q)
                self.lands(q, line5="others" if n == 5 else "piece 5")
                self.assertEqual(self.doc(n), "others")
                self.tearDown()
                self.setUp()

    def test_the_project_has_the_same_change_already_lands(self):
        q, wt = self.one()
        git(self.work, "cherry-pick", self.item(q)["branch"])
        self.more(q)
        self.lands(q)
        self.tearDown()
        self.setUp()
        q, wt = self.one(clash=True, steps=lambda wt: line(wt, 5, "theirs 5"))
        merge(wt)
        self.lands(q, line5="theirs 5")

    def test_a_file_the_lead_left_out_while_resolving_lands(self):
        q, wt = self.one(clash=True)
        self.assertTrue(self.take(q)[0].get("conflict"))
        merge(wt, line5="both 5", commit=False)
        git(wt, "rm", "-q", "-f", "piece.txt")
        save(wt, "merge work")
        out, code = self.take(q)
        self.assertEqual((code, len(out["accepted"])), (0, 1), out)
        self.assertEqual((self.doc(5), (self.work / "piece.txt").exists()), ("both 5", False))

    def test_a_commit_of_the_project_that_was_synced_and_reverted_there_lands(self):
        def steps(wt):
            (self.work / "third.txt").write_text("3\n", encoding="utf-8")
            save(self.work, "third")
            save(wt)
            git(wt, "merge", "-q", "work")
            self.revert()
        q, _ = self.one(steps)
        self.lands(q)
        self.assertFalse((self.work / "third.txt").exists())

    def test_a_part_taken_out_by_a_later_piece_is_refused_too(self):
        """It reads like a revert of that part: the lead lands the rest by hand."""
        q, _ = self.part()
        git(self.work, "rm", "-q", "piece.txt")
        save(self.work, "another piece does without it")
        self.more(q)
        self.assertNotIn("doc.txt", self.stops(q, "piece.txt", "revert"))

    def test_a_git_without_merge_tree_does_not_let_it_through(self):
        q, _ = self.part()
        self.revert("-m", "1")
        self.more(q)
        with mock.patch.object(autonomy, "_git", lambda cwd, *a, real=autonomy._git, **kw: (
                (128, "fatal: no") if "merge-tree" in a else real(cwd, *a, **kw))):
            self.stops(q, "git cannot compare")

    def test_the_next_piece_of_the_worktree_lands_without_the_reverted_one(self):
        q, wt = self.part()
        self.revert("-m", "1")
        q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("more\n", encoding="utf-8"))
        out, code = self.take(q2)
        self.assertEqual((code, len(out["accepted"])), (0, 1), out)
        self.assertEqual(((self.work / "more.txt").exists(), (self.work / "piece.txt").exists()), (True, False))


class TestTwoPiecesInOneWorktree(OwnEnv):
    """Warm lanes: the second piece's branch has the first one's commits too."""

    def two(self, verdict=None, resumed=False):
        q, _ = self.one()
        f = self.p.runs / self.item(q)["run"] / "run.json"
        if verdict is not None:
            rec = json.loads(f.read_text(encoding="utf-8"))
            f.write_text(json.dumps({**rec, "verdict": {"ok": verdict}}), encoding="utf-8")
        if resumed:
            self.resume(q, lambda wt: (Path(wt) / "fix.txt").write_text("1\n", encoding="utf-8"))
            save(self.item(q)["worktree"])
        return q, self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"),
                               after=f"{self.item(q)['run']}-r2" if resumed else None)

    def test_the_first_one_not_accepted_or_rejected(self):
        for verdict in (None, False):
            with self.subTest(verdict=verdict):
                q, q2 = self.two(verdict)
                why = self.stops(q2, f"run {self.item(q)['run']}", "same worktree", dry=verdict is False)
                self.assertNotIn("settled", why)
                self.tearDown()
                self.setUp()

    def test_the_first_one_comes_in_without_the_one_after_it(self):
        """What the second piece did there is in no commit, in the one ccx made when it failed, or in one of its own."""
        def more(wt):
            (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8")
            line(wt, 7, "second 7")
        for how in ("committed", "not committed", "by itself", "began"):
            with self.subTest(how=how):
                self.began = how == "began"
                q, wt = self.one()
                q2 = self.another(q, "continued", lambda wt: (more(wt), how == "by itself" and save(wt)), commit=how != "not committed", ok=False, kind="check_failed")
                wq.update(self.work, q2, status="failed")
                before, tree = git(wt, "rev-parse", "HEAD"), git(wt, "status", "--porcelain")
                run = self.item(q2)["run"]
                self.assertEqual(self.take(q, dry_run=True)[0]["plan"][0]["not_with_it"], run)
                self.assertEqual(self.lands(q)["accepted"][0]["not_with_it"], run)
                self.assertEqual((self.doc(7), (self.work / "more.txt").exists()), ("line 7", False))
                self.assertEqual((git(wt, "rev-parse", "HEAD"), git(wt, "status", "--porcelain")), (before, tree))
                self.assertIsNone(self.item(q2).get("merged"))
                self.assertIn("failed", self.take(q2)[0]["refused"][0]["why"])
                wq.update(self.work, q2, status="done")                    # sent back and right by now, say
                f = self.p.runs / run / "run.json"
                f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "ok": True, "kind": "ok"}), encoding="utf-8")
                self.lands(q2)
                self.assertEqual((self.doc(7), (self.work / "more.txt").exists()), ("second 7", True))
                self.tearDown()
                self.setUp()

    def test_what_cannot_be_told_apart_waits_for_a_word_of_the_person(self):
        for how in ("worked on again", "not committed before"):
            with self.subTest(how=how):
                q, wt = self.one()
                if how == "not committed before":
                    (Path(wt) / "late.txt").write_text("1\n", encoding="utf-8")
                q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"))
                if how == "worked on again":
                    self.resume(q, lambda wt: (Path(wt) / "fix.txt").write_text("1\n", encoding="utf-8"), "zz")
                run = self.item(q2)["run"]
                why = self.stops(q, f"run {run} worked in the same worktree", f"ccx verify {run} --ok 1")
                self.assertIn("again after that" if how == "worked on again" else "not there as a commit of its own", why)
                f = self.p.runs / run / "run.json"
                f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "verdict": {"ok": True}}), encoding="utf-8")
                self.lands(q)
                self.assertTrue((self.work / "more.txt").exists())
                self.tearDown()
                self.setUp()

    def test_one_after_it_was_right_and_the_next_is_not_looked_at(self):
        """Not to be told apart, and the word for the second piece says nothing about the third."""
        q, wt = self.one()
        q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"), verdict={"ok": True})
        self.resume(q, lambda wt: (Path(wt) / "fix.txt").write_text("1\n", encoding="utf-8"), "zz")
        q3 = self.another(q2, "continued", lambda wt: (Path(wt) / "third.txt").write_text("3\n", encoding="utf-8"))
        self.assertGreater(self.item(q3)["run"], self.item(q2)["run"])
        self.stops(q, f"run {self.item(q3)['run']} worked in the same worktree")

    def test_the_first_one_is_worked_on_again_after_the_second(self):
        """That is the first one's, though the second went on from it: it stays out of the second."""
        q, q2 = self.two(True)
        self.resume(q, lambda wt: (Path(wt) / "fix.txt").write_text("1\n", encoding="utf-8"), "zz")
        self.assertEqual(self.lands(q2)["accepted"][0]["not_with_it"], f"{self.item(q)['run']}-zz")
        self.assertEqual([(self.work / x).exists() for x in ("more.txt", "fix.txt")], [True, False])

    def test_out_of_the_project_again_without_the_one_after_it(self):
        self.began = True
        q, _ = self.one()
        f = self.p.runs / self.item(q)["run"] / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "ts": time.time() - 9}), encoding="utf-8")
        q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"), ts=time.time() - 5)
        self.lands(q)
        self.assertNotIn("in_project", landed.look(self.p, self.item(q2)["run"])[0] or {})
        out = landed.undo(self.p, self.item(q)["run"], apply=True)
        self.assertEqual((out.get("applied"), (self.work / "piece.txt").exists()), (True, False), out)
        self.assertEqual((self.doc(25), (Path(self.item(q)["worktree"]) / "more.txt").exists()), ("theirs 25", True))

    def test_whose_the_later_run_is_cannot_be_told(self):
        """The record of the run that it went on from is gone, or its own is of an older ccx that did not say how it found the files."""
        for how in ("gone", "older"):
            with self.subTest(how=how):
                q, wt = self.one(save)                        # it committed its work itself, so the next one goes on from the very same files
                q2 = self.another(q, "resumed", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"))
                run = self.item(q2)["run"]
                if how == "gone":
                    f = self.p.runs / run / "run.json"
                    f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "resumed_from": "20200101-000000-x"}), encoding="utf-8")
                self.stops(q, f"run {run} worked in the same worktree")
                self.tearDown()
                self.setUp()

    def test_gone_on_with_many_times(self):
        """Its own runs, however many: none of them is another piece's."""
        q, wt = self.one()
        last = self.item(q)["run"]
        for n in range(23):
            rid = f"{self.item(q)['run']}-r{n:02}"
            d = self.p.runs / rid
            d.mkdir()
            (d / "run.json").write_text(json.dumps({"run_id": rid, "resumed_from": last, "cwd": str(wt), "mode": "write", "to": "codex", "ok": True, "kind": "ok",
                                                    "state": "finished"}), encoding="utf-8")
            last = rid
        self.assertEqual(acc.own_end(self.p, self.work, self.item(q)), (None, None, None))

    def test_the_record_of_the_one_after_it_is_gone(self):
        """A copy of ccx's folder that was not put back whole, say. What it did there is not the first one's."""
        for gone in ("run.json", "all of it", "a later round's", "all of it, and it is in no queue"):
            with self.subTest(gone=gone):
                self.began = True
                q, _ = self.one()
                q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"), ok=False, kind="check_failed")
                wq.update(self.work, q2, status="failed")
                d = self.p.runs / self.item(q2)["run"]
                if gone == "a later round's":
                    wq.update(self.work, q2, latest_run=(d := d.with_name(d.name + "x")).name)
                else:
                    (d / "run.json").unlink()
                if gone == "all of it":
                    shutil.rmtree(d)
                elif gone.endswith("no queue"):
                    wq.update(self.work, q2, run=None)
                out, code = self.take(q)
                self.assertEqual((code, out["accepted"], (self.work / "more.txt").exists()), (2, [], False), out)
                self.assertIn(f"record of run {d.name} is gone" if gone in ("all of it", "a later round's") else "cannot read the record", out["refused"][0]["why"])
                self.tearDown()
                self.setUp()

    def test_the_one_after_it_is_in_and_its_record_is_gone(self):
        self.began = True
        q, _ = self.one()
        q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n", encoding="utf-8"))
        shutil.rmtree(self.p.runs / self.item(q2)["run"])
        wq.update(self.work, q2, verdict=True)
        self.assertEqual([x["id"] for x in self.take(q)[0]["accepted"]], [q])

    def test_a_permission_given_beforehand(self):
        q, q2 = self.two()
        op = {"kind": "merge", "project": str(self.work), "payload": {"ids": [q], "check": "x"}}
        with self.assertRaisesRegex(ValueError, "accept it yourself"):
            grant_actions._prepare(self.p, op)
        self.assertIn(q2, grant_actions._prepare(self.p, {**op, "payload": {"ids": [q2], "check": "x"}})["pieces"])

    def test_a_record_that_cannot_be_read(self):
        q, _ = self.two()
        d = self.p.runs / f"{self.item(q)['run']}-x"
        d.mkdir()
        (d / "run.json").write_text("{", encoding="utf-8")
        out, code = self.take(q)
        self.assertEqual(code, 2)
        self.assertIn("damaged run.json", out["refused"][0]["why"])

    def test_the_first_one_verified_or_both_together(self):
        for resumed in (False, True):
            with self.subTest(resumed=resumed):
                q, q2 = self.two(True, resumed)
                self.lands(q2)
                self.tearDown()
                self.setUp()
        self.tearDown()
        self.setUp()
        q, q2 = self.two()
        with mock.patch.object(acc, "run_check", return_value={"cmd": "x", "exit": 0, "passed": True, "seconds": 0.1,
                                                               "tail": ""}):
            out, code = acc.accept(self.p, load_config(self.p), self.work, [q, q2])
        self.assertEqual((code, [x["id"] for x in out["accepted"]]), (0, [q, q2]), out)

    def test_the_first_one_judged_on_its_later_run(self):
        """`ccx q resume` points the queue item at the new run, and the verdict goes there."""
        for later, earlier in (({"ok": True}, None), ({"ok": False}, None), ({"ok": True, "soft": True}, {"ok": True})):
            with self.subTest(later=later, earlier=earlier):
                q, wt = self.one()
                first = self.item(q)["run"]
                self.resume(q, lambda wt: (Path(wt) / "fix.txt").write_text("1\n", encoding="utf-8"))
                save(wt)
                r2 = f"{first}-r2"
                for run, v in ((r2, later), (first, earlier)):
                    f = self.p.runs / run / "run.json"
                    if v:
                        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "verdict": v}),
                                     encoding="utf-8")
                wq.update(self.work, q, run=r2)
                q2 = self.another(q, "continued", lambda wt: (Path(wt) / "more.txt").write_text("2\n",
                                                                                               encoding="utf-8"),
                                  after=r2)
                if later["ok"]:
                    self.lands(q2)
                else:
                    self.stops(q2, f"run {r2}", "same worktree")
                self.tearDown()
                self.setUp()


class TestWhatWasMerged(OwnEnv):
    def test_a_merge_that_is_not_what_was_computed_is_taken_back(self):
        q, _ = self.one(clash=True)
        git(self.work, "config", "branch.work.mergeOptions", "-X ours")
        before = git(self.work, "rev-parse", "HEAD")
        out, code = self.take(q)
        self.assertEqual((code, out["accepted"], git(self.work, "rev-parse", "HEAD")), (2, [], before), out)
        self.assertIn("not what git computed", out["rolled_back"][0]["why"])
        self.assertEqual((self.doc(5), (self.work / "piece.txt").exists()), ("theirs 5", False))


class TestGitCannotSay(OwnEnv):
    def failing(self, *words):
        real = autonomy._git

        def fake(cwd, *args, **kw):
            return (128, "fatal: no") if all(w in args for w in words) else real(cwd, *args, **kw)
        return mock.patch.object(autonomy, "_git", fake)

    def test_a_diff_that_fails_is_a_refusal(self):
        q, _ = self.one(lambda wt: (save(wt), merge_and_edit(wt)))
        with self.failing("diff-tree", "--name-only"):
            self.stops(q, "git cannot compare")

    def test_a_git_without_merge_tree(self):
        """What the lead did goes through as before; a sync inside the run is the lead's to look at."""
        with self.failing("merge-tree"):
            q, wt = self.one(clash=True)
            merge(wt, line5="both 5")
            self.lands(q, line5="both 5")
        self.tearDown()
        self.setUp()
        with self.failing("merge-tree"):
            q, _ = self.one(lambda wt: (save(wt), git(wt, "merge", "-q", "work")))
            self.stops(q, "git cannot compare", "2.38")

    def test_no_common_ancestor_answer_is_a_refusal(self):
        q, _ = self.one()
        with self.failing("merge-base", "--all"):
            self.stops(q, "git cannot compare")


class TestSwitchBack(OwnEnv):
    """The command to switch the worktree back names only a branch ccx made for this work."""

    def off(self, branch, noted):
        q, wt = self.one()
        git(wt, "checkout", "-q", "-b", branch)
        if noted:
            wq.update(self.work, q, branch=branch)              # the run ended there
        out, code = self.take(q)
        self.assertEqual(code, 2)
        return q, out["refused"][0]["why"]

    def test_back_to_the_runs_own_branch(self):
        q, why = self.off("elsewhere", noted=False)
        self.assertIn(f"switch {self.item(q)['branch']}`) and accept again", why)

    def test_no_command_when_the_run_ended_on_another_branch(self):
        for name in ("ccx/mine", "ccx/a;b"):
            with self.subTest(name):
                q, why = self.off(name, noted=True)
                self.assertNotIn("switch", why)
                self.assertNotIn("a;b", why)
                self.assertIn(f"merge it by hand and `ccx q done {q} --ok 1`; look first that its commits", why)
                self.tearDown()
                self.setUp()


if __name__ == "__main__":
    unittest.main()
