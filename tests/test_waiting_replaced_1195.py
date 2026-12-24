"""#1195: the session-start count leaves out a run that a later, judged run of the same work replaced."""
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import needsyou, ui, workbench  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_ui import put_run  # noqa: E402

STOPPED = {"kind": "quota", "ok": False, "result": None, "mode": "read"}


class Base(Env):
    def setUp(self):
        super().setUp()
        self.p = Paths(self.hub)
        (self.work / ".git").mkdir()
        self.n = 0

    def put(self, rid, cwd=None, **kw):
        self.n += 1                                              # each run is later than the one before
        kw.setdefault("ts", time.time() - 3600 + self.n)
        return put_run(self.hub, rid, cwd or self.work, **kw)

    def patch(self, rid, **fields):
        """Write fields into run.json as they are: put() would turn a cwd of None or 3 back into a usable one."""
        f = self.p.runs / rid / "run.json"
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **fields}), encoding="utf-8")

    def judge(self, rid, ok=True):
        """Both receipts, as `ccx verify` leaves them."""
        self.patch(rid, verdict={"ok": ok, "soft": False})
        with self.p.ledger.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "verify", "run_id": rid, "ok": ok}) + "\n")

    def waiting(self):
        return needsyou.waiting(self.p)                                # a new reader, as a session start has

    def workbench_waiting(self):
        index, _ = workbench.collect(ui.Reader(self.p, keep_last=False), None, 7)
        return sum(t["status"] in workbench.ATTENTION for t in index["tasks"])


class TestReplaced(Base):
    def test_stopped_then_resumed_and_accepted(self):
        self.put("a", **STOPPED)
        self.assertEqual(self.waiting(), 1)
        self.put("b", resumed_from="a", resume_chain=1, mode="read")
        self.judge("b")
        self.assertEqual(self.waiting(), 0)
        self.assertEqual(self.workbench_waiting(), 0)

    def test_real_ccx_verify_rejecting_the_redo(self):
        self.put("a", **STOPPED)
        self.put("b", resumed_from="a", resume_chain=1)
        r = self.ccx("verify", "b", "--ok", "0", "--reason", "wrong", "--note", "no")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.waiting(), 0)

    def test_same_task_step_redone_in_a_worktree(self):
        self.put("a", task="t", step=1, **STOPPED)
        self.put("b", self.work / ".ccx" / "worktrees" / "b", task="t", step=1)
        self.judge("b")
        self.assertEqual(self.waiting(), 0)

    def test_a_whole_chain_and_a_review_fix_round(self):
        self.put("a", **STOPPED)
        self.put("b", resumed_from="a", resume_chain=1, kind="review_failed")
        self.put("c", review_of="b", resumed_from="b", resume_chain=2)
        self.assertEqual(self.waiting(), 3)                      # the last one has no conclusion yet
        self.judge("c")
        self.assertEqual(self.waiting(), 0)
        self.assertEqual(self.workbench_waiting(), 0)


class TestStillWaiting(Base):
    def test_redo_without_a_conclusion(self):
        self.put("a", **STOPPED)
        self.put("b", resumed_from="a", resume_chain=1)
        self.assertEqual(self.waiting(), 2)                      # as before: the redo is not judged
        self.put("c", resumed_from="b", resume_chain=2, state="running")
        self.assertEqual(self.waiting(), 2)

    def test_redo_still_running(self):
        self.put("a", **STOPPED)
        self.put("b", resumed_from="a", resume_chain=1, state="running")
        self.assertEqual(self.waiting(), 1)

    def test_only_a_probable_verdict_on_the_redo(self):
        self.put("a", **STOPPED)
        self.put("b", resumed_from="a", resume_chain=1, verdict={"ok": True, "soft": True})
        self.assertEqual(self.waiting(), 1)

    def test_two_receipts_that_disagree(self):
        self.put("a", **STOPPED)
        self.put("b", resumed_from="a", resume_chain=1, verdict={"ok": True})
        self.p.ledger.write_text(json.dumps({"type": "verify", "run_id": "b", "ok": False}) + "\n",
                                 encoding="utf-8")
        self.assertEqual(self.waiting(), 1)

    def test_unrelated_pieces(self):
        other = self.work.parent / "other"
        (other / ".git").mkdir(parents=True)
        self.put("a", task="t", step=1, **STOPPED)
        for rid, cwd, kw in (("b", self.work, {"task": "t", "step": 2}),            # another step
                             ("c", other, {"task": "t", "step": 1}),                # another project
                             ("d", self.work, {"brief": "Add a parser"}),           # only the same words
                             ("e", self.work, {"resumed_from": "a", "continued": True}),      # a new task
                             ("f", self.work, {"resumed_from": "a", "resume_chain": 0})):     # a board answer
            self.put(rid, cwd, **kw)
            self.judge(rid)
        self.assertEqual(self.waiting(), 1)

    def test_an_earlier_accepted_run_does_not_hide_a_later_stop(self):
        self.put("a", task="t", step=1)
        self.judge("a")
        self.put("b", task="t", step=1, **STOPPED)
        self.assertEqual(self.waiting(), 1)

    def test_a_redo_the_workbench_does_not_show(self):
        for n, kw in enumerate(({"dismissed": True}, {"label": "eval-x"}, {"ephemeral": True})):
            self.put(f"a{n}", **STOPPED)
            self.put(f"b{n}", resumed_from=f"a{n}", resume_chain=1, **kw)
            self.judge(f"b{n}")
        self.assertEqual(self.waiting(), 3)

    def test_two_ends_that_cannot_be_ordered(self):
        self.put("a", **STOPPED)
        ts = time.time() - 60
        self.put("b", resumed_from="a", resume_chain=1, ts=ts, **STOPPED)
        self.put("c", resumed_from="a", resume_chain=1, ts=ts)
        self.judge("c")
        self.assertEqual(self.waiting(), 2)

    def test_two_ends_one_with_a_damaged_time(self):
        self.put("a", **STOPPED)
        for rid, kw in (("b", {}), ("c", {"ts": "yesterday"})):
            self.put(rid, resumed_from="a", resume_chain=1, **kw)
            self.judge(rid)
        self.assertEqual(self.waiting(), 1)


class TestDamagedRecords(Base):
    def test_damaged_records_do_not_raise_or_hide_anything(self):
        self.put("a", task="t", step=1, **STOPPED)
        self.put("good", resumed_from="a", resume_chain=1)
        self.judge("good")
        self.put("keep", **STOPPED)
        for n, kw in enumerate(({"resumed_from": ["keep"]}, {"resumed_from": 7}, {"review_of": {"x": 1}},
                                {"task": "t"}, {"step": 1}, {"resumed_from": "nobody"},
                                {"task": ["t"], "step": {"n": 1}})):
            self.put(f"x{n}", **kw)
            self.judge(f"x{n}")
        # judged "redos" of "keep" whose record cannot be placed: no usable folder, or an id that is not its folder's
        for rid, fields in (("nocwd", {"cwd": None}), ("numcwd", {"cwd": 3}), ("relcwd", {"cwd": "relative"}),
                            ("copy", {"run_id": "else"})):
            self.put(rid, resumed_from="keep", resume_chain=1)
            self.judge(rid)
            self.patch(rid, **fields)
        (self.p.runs / "torn").mkdir()
        (self.p.runs / "torn" / "run.json").write_text('{"run_id": "torn", "resumed_from": "ke', encoding="utf-8")
        (self.p.runs / "list").mkdir()
        (self.p.runs / "list" / "run.json").write_text("[]", encoding="utf-8")
        # "a" is replaced; "keep" goes only if a damaged record could be read as its judged redo
        self.assertEqual(self.waiting(), 1)


if __name__ == "__main__":
    unittest.main()
