"""#1629: a verdict (or a merge) is written, then parents and dependents are updated under the queue lock again. When
that part cannot be done now, the command says so; it does not report the whole thing as failed."""
import contextlib
import io
import json
from unittest import mock

from ccx import cli, grant_dispatch
from ccx import queue as wq
from test_verdict_interrupted_1623 import VerdictEnv

ERRORS = (PermissionError("queue lock still busy"), RuntimeError("queue lock still busy"),      # Windows; elsewhere
          wq.QueueUnreadable("queue file still busy"))      # Windows: another program has the queue file itself open


class TestSettleBusy(VerdictEnv):
    def split(self, name, status="done"):
        """A piece that is the only part of a split one; one more waits on the split one."""
        whole = wq.add(self.work, f"whole {name}", "in parts")["id"]
        i = self.piece(f"part {name}", {f"{name}.txt": "a\n"}, status=status)
        wq.update(self.work, whole, status="split")
        wq._append(self.work, {"ev": "update", "id": i, "parent": whole})
        self.ccx("q", "add", "goes on from all of it", "--dep", whole, "--cwd", str(self.work))
        return i, whole

    def argv(self, name, i):
        here = ("--cwd", str(self.work))
        return {"verify": ["verify", wq.load(self.work)["items"][i]["run"], "--ok", "1", "--note", "read it"],
                "done": ["q", "done", i, "--ok", "1", "--note", "read it", *here],
                "accept": ["q", "accept", i, *here]}[name]

    def when_busy(self, argv, error):
        """Run it with a queue lock nobody gets once the piece's own verdict is in the queue."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(wq, "close_parents", side_effect=error), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def check(self, name, grant):
        for n, error in enumerate(ERRORS):
            with self.subTest(type(error).__name__):
                i, whole = self.split(f"{name}{n}", "unverified" if name == "verify" else "done")
                argv = self.argv(name, i)
                gid = self.issue(argv) if grant else None
                code, out, err = self.when_busy([*argv, "--grant", gid] if grant else argv, error)
                self.assertEqual((code, err), (0, ""), out)
                late = json.loads(out)["not_updated"]
                self.assertIn("still busy", late["why"])
                self.assertIn("ccx q run", late["next"])
                self.assertEqual(self.both(i), (True, True))
                if grant:
                    self.assertEqual(self.row(gid)["state"], "done")
                self.assertEqual(wq.load(self.work)["items"][whole]["status"], "split")
                self.ccx("q", "run", "--cwd", str(self.work))               # what the message promises
                items = wq.load(self.work)["items"]
                self.assertEqual(items[whole]["status"], "done")
                if name != "accept":            # its files are still on a branch: `q accept` comes first
                    continue
                self.assertTrue([x for x in items.values() if x["deps"] == [whole] and x.get("run")], "never started")

    def test_done(self):
        self.check("done", False)

    def test_done_with_a_grant(self):
        self.check("done", True)

    def test_verify(self):
        self.check("verify", False)

    def test_verify_with_a_grant(self):
        self.check("verify", True)

    def test_accept(self):
        self.check("accept", False)

    def test_accept_with_a_grant(self):
        self.check("accept", True)

    def test_nothing_to_say_when_it_could_be_written(self):
        i, whole = self.split("free")
        out = json.loads(self.ccx(*self.argv("done", i)).stdout)
        self.assertEqual((out["closed_parents"], out.get("not_updated")), ([whole], None))

    def test_the_lock_itself_stays_busy(self):
        i, whole = self.split("lock")
        wq.update(self.work, i, status="done", verdict=True)
        with mock.patch.object(wq, "_lock", side_effect=ERRORS[1]):
            out = wq.settle(self.work)
        self.assertEqual((out["closed_parents"], out["not_updated"]["why"]), ([], "queue lock still busy"))
        with mock.patch.object(wq, "propagate", side_effect=ERRORS[0]):         # only the second half failed
            out = wq.settle(self.work)
        self.assertEqual((out["closed_parents"], sorted(out)), ([whole], ["closed_parents", "not_updated"]))

    def test_a_nested_split_half_closed_says_what_was_closed(self):
        i, whole = self.split("inner")
        outer = wq.add(self.work, "outer", "in parts")["id"]
        wq.update(self.work, outer, status="split")
        wq._append(self.work, {"ev": "update", "id": whole, "parent": outer})
        real = wq.update

        def full(root, item, **fields):
            if item == outer:
                raise ERRORS[1]
            return real(root, item, **fields)
        with mock.patch.object(wq, "update", full):
            out = wq.settle(self.work)
        self.assertEqual((out["closed_parents"], "not_updated" in out), ([whole], True))
        self.assertEqual(wq.settle(self.work)["closed_parents"], [outer])

    def test_the_next_q_run_can_be_a_granted_one(self):
        """Nothing is ready until that run closes the split piece: its grant must not be refused for that."""
        i, _ = self.split("granted")
        wq.update(self.work, i, verdict=True)
        wq.set_budget(self.work, 5)
        preview = {}
        grant_dispatch.target(self.p, {"project": str(self.work), "executor": "q run", "payload": {}}, preview=preview)
        self.assertEqual(preview["ready_count"], 1)

    def test_a_part_judged_wrong(self):
        """The same promise when the answer was no: the whole piece fails and what waits on it says why it stands."""
        i, whole = self.split("no")
        code, out, _ = self.when_busy(["q", "done", i, "--ok", "0", "--note", "wrong", "--cwd", str(self.work)], ERRORS[0])
        self.assertEqual((code, "not_updated" in json.loads(out)), (0, True), out)
        said = json.loads(self.ccx("q", "run", "--cwd", str(self.work)).stdout)
        items = wq.load(self.work)["items"]
        self.assertEqual(items[whole]["status"], "failed")
        self.assertEqual(list(said["dep_blocked"].values()), [[whole]])

    def test_a_retried_part_still_completes_the_whole(self):
        whole = wq.add(self.work, "whole", "in parts")["id"]
        i = wq.add(self.work, "part", "look", parent=whole, status="failed")["id"]
        wq.update(self.work, whole, status="split")
        out = self.ccx("q", "run", "--retry", i, "--force", "--reason", "fixed", "--cwd", str(self.work),
                       env={"FAKE_TOUCH": "1"})
        items = wq.load(self.work)["items"]
        self.assertEqual((items[i]["status"], items[whole]["status"]), ("done", "done"), out.stdout + out.stderr)

    def test_a_failed_part_about_to_be_retried_does_not_fail_the_whole(self):
        i, whole = self.split("again")
        wq.update(self.work, i, status="failed")
        wq.close_parents(self.work, failed=False)
        self.assertEqual(wq.load(self.work)["items"][whole]["status"], "split")
        wq.close_parents(self.work)
        self.assertEqual(wq.load(self.work)["items"][whole]["status"], "failed")
