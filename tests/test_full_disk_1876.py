"""#1876: the hub's disk fills up. The sub-agent's answer is not lost, the receipt names the full disk, and nothing is
checked, retried or handed to another agent on it. A fake CLI and a made-up full disk: nothing real is filled."""
import builtins
import contextlib
import errno
import io
import json
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_ccx import FAKES, Env  # noqa: E402

from ccx import cli, delegate, diskroom, ledger, metering, recover  # noqa: E402
from ccx.config import paths  # noqa: E402

ANSWER = "the answer nobody may lose"


class Disk:
    """The hub's disk, once `full`: a run's own room can be written only after it was given back, and not taken again.
    `room` False: there is none in it either (another program took it at once). As on a real one, a file can still be
    made (or emptied); what is refused is what goes in it."""

    def __init__(self, hub: Path):
        self.hub, self.full, self.room, self.refused = os.path.realpath(hub), False, True, []

    def _check(self, path):
        try:
            f = Path(os.fspath(path))
        except TypeError:                                     # a file descriptor
            return
        if not self.full or not os.path.realpath(f).startswith(self.hub) or f.name == diskroom.MARK:
            return
        held = f.name == diskroom.FILE or any(Path(self.hub).glob(f"ccx/runs/*/{diskroom.FILE}"))
        if held or not self.room:
            self.refused.append(f.name)
            return OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(f))

    @contextlib.contextmanager
    def mounted(self):
        real, real_os, real_fdopen = builtins.open, os.open, os.fdopen

        def opened(path, mode="r", *a, **k):
            f = real(path, mode, *a, **k)
            if set(mode) & set("wax+") and (refused := self._check(path)):
                f.close()
                raise refused
            return f

        def os_opened(path, flags, *a, **k):
            fd = real_os(path, flags, *a, **k)
            if flags & (os.O_WRONLY | os.O_RDWR) and not str(path).endswith(".lock") and (refused := self._check(path)):
                os.close(fd)
                raise refused
            return fd

        def fdopened(fd, mode="r", *a, **k):          # what a claim is written with
            if "w" in mode and self.full and not self.room:
                os.close(fd)
                raise OSError(errno.ENOSPC, "full")
            return real_fdopen(fd, mode, *a, **k)
        # it takes `dir_fd` where the real one does: ccx asks that once, and keeps the answer, before it looks at other programs
        there = os.supports_dir_fd | ({os_opened} if real_os in os.supports_dir_fd else set())
        with mock.patch.object(builtins, "open", opened), mock.patch.object(io, "open", opened), \
                mock.patch.object(os, "open", os_opened), mock.patch.object(os, "fdopen", fdopened), \
                mock.patch.object(os, "supports_dir_fd", there):
            yield


class TestFullDisk(Env):
    def setUp(self):
        super().setUp()
        for k in [k for k in os.environ if k not in self.env]:
            del os.environ[k]
        os.environ.update(self.env, FAKE_SUMMARY=ANSWER, FAKE_WRITE="b.py=y = 1\n")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "a.py"], ["commit", "-qm", "init"]):
            subprocess.run([*g, *args], cwd=self.work, check=True)
        self.disk = Disk(self.hub)

    def ccx_here(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        here = os.getcwd()
        os.chdir(self.work)
        try:
            with redirect_stdout(out), redirect_stderr(err), self.disk.mounted():
                rc = cli.main(list(argv))
        finally:
            os.chdir(here)
        self.err = err.getvalue()
        return rc, json.loads(out.getvalue())

    def go(self, *more, fills=None, mode="write"):
        """`ccx run`; the disk is full from the moment `fills` (a function of delegate's) is called."""
        patch = contextlib.nullcontext()
        if fills:
            real = getattr(delegate, fills)

            def filling(*a, **k):
                self.disk.full = True
                return real(*a, **k)
            patch = mock.patch.object(delegate, fills, filling)
        with patch:
            return self.ccx_here("run", "--from", "user", "--to", "claude", "--mode", mode, "--review", "off", *more,
                                 "write b.py")

    def calls(self):
        lines = self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []
        return [c for c in map(json.loads, lines) if c.get("prompt")]

    def rows(self):
        f = self.hub / "ccx" / "ledger.jsonl"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []

    def leftovers(self):
        return [f.name for f in self.hub.glob(f"ccx/runs/*/{diskroom.FILE}")]

    def test_it_fills_up_while_the_sub_agent_works(self):
        rc, out = self.go("--check", f'"{sys.executable}" -c "open(\'checked\', \'w\')"', fills="execute")
        self.assertEqual((rc, out["kind"], out["ok"], out["summary"]), (2, "env", False, ANSWER), out)
        self.assertIn("disk", out["needs_lead"])
        for part in ("its own answer is in the summary", "the files it wrote are where it left them", "nothing checked it",
                     f"ccx resume {out['run_id']} --env-fixed"):
            self.assertIn(part, out["hint"])
        self.assertIn("1 new untracked file", out["diffstat"])
        self.assertTrue(self.disk.refused)                            # the record could not be written on the way
        self.assertFalse((self.work / "checked").exists())
        self.assertEqual((len(self.calls()), len(self.rows()), self.leftovers()), (1, 1, []))
        rec = ledger.load_run(paths(), out["run_id"])
        self.assertEqual((rec["state"], rec["result"]["summary"], rec["attempts"][-1]["kind"]), ("finished", ANSWER, "env"))
        rc, seen = self.ccx_here("show", out["run_id"])
        self.assertEqual((seen["summary"], seen["kind"]), (ANSWER, "env"))

    def test_with_space_again_it_goes_on_and_is_checked(self):
        rid = self.go(fills="execute")[1]["run_id"]
        self.disk.full = False
        rc, out = self.ccx_here("resume", rid, "--env-fixed", "go on")
        self.assertEqual((rc, out["ok"]), (0, True), out)

    def test_no_room_before_it_starts(self):
        self.disk.full = True
        rc, out = self.go()
        self.assertEqual((rc, out["ok"]), (3, False), out)
        self.assertIn("full", out["error"])
        self.assertIn("run ", out["error"])
        self.assertEqual((self.calls(), self.rows(), self.leftovers()), ([], [], []))
        self.assertFalse((self.work / "b.py").exists())

    def test_the_room_cannot_be_taken(self):
        full = types.SimpleNamespace(urandom=mock.Mock(side_effect=OSError(errno.ENOSPC, "full")))
        with mock.patch.object(diskroom, "os", full):
            rc, out = self.go()
        self.assertEqual((rc, self.calls()), (3, []))
        self.assertIn("not started, this run sent nothing", out["error"])

    def test_even_the_room_is_gone(self):
        """The answer is printed and said to be all there is; a later look closes the run and names the full disk."""
        self.disk.room = False
        rc, out = self.go(fills="execute")
        self.assertEqual((rc, out["summary"], out["kind"]), (2, ANSWER, "env"), out)
        self.assertIn("could not be written down", out["not_saved"])
        self.assertIn("could not be written down", self.err)
        self.assertIn("its own answer is in the summary", out["hint"])
        self.assertIsNone(out.get("cost_usd"), out)
        self.disk.full = False
        d = paths().runs / out["run_id"]
        self.assertTrue(diskroom.marked(d))
        rec = json.loads((d / "run.json").read_text(encoding="utf-8"))
        rec["ccx_pid"], rec["host"] = None, "gone"
        (d / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.assertEqual(list(d.glob("final.*")), [])                 # an empty claim would keep everybody out
        recover.sweep(paths(), now=time.time() + 10 * 86400)
        self.assertIn("the disk was full when it ended", ledger.load_run(paths(), out["run_id"])["error"])

    def test_a_stop_of_its_own_keeps_its_name(self):
        """Out of quota on a full disk: a quota stop, and nobody else is started on that disk."""
        os.environ["FAKE_STATUS"] = "quota"
        rc, out = self.go(fills="execute")
        self.assertEqual((out["kind"], len(self.calls())), ("quota", 1), out)
        self.assertIn("free some space", out["disk_full"])

    def test_only_its_last_record_is_missing(self):
        """What came of it was decided (checked, passed): that stands."""
        rc, out = self.go("--check", f'"{sys.executable}" -c "pass"')
        self.assertEqual((rc, "disk_full" in out), (0, False))
        self.disk.room, os.environ["FAKE_WRITE"] = False, "c.py=z = 1\n"
        real = ledger.claim_final

        def claimed(*a):
            got = real(*a)
            self.disk.full = True
            return got
        with mock.patch.object(ledger, "claim_final", claimed):
            rc, out = self.go("--check", f'"{sys.executable}" -c "pass"')
        self.assertEqual((rc, out["ok"], out["summary"]), (0, True, ANSWER), out)
        self.assertIn("could not be written down", out["not_saved"])
        self.assertIn("free some space", out["disk_full"])

    def test_a_read_run_that_answered_stays_ok(self):
        os.environ.pop("FAKE_WRITE")
        rc, out = self.go(fills="execute", mode="read")
        self.assertEqual((rc, out["ok"], out["summary"]), (0, True, ANSWER), out)
        self.assertIn("free some space", out["disk_full"])

    def test_it_fills_up_before_the_sub_agent_is_started(self):
        """One of the files made for it (its receipt's schema, say): it never ran, and ccx was not interrupted."""
        with mock.patch.object(delegate, "execute", side_effect=OSError(errno.ENOSPC, "full")):
            rc, out = self.go()
        self.assertEqual((rc, out["kind"], ledger.load_run(paths(), out["run_id"])["attempts"]), (2, "env", []), out)
        self.assertIn("no sub-agent was started", out["hint"])

    def test_it_was_running_and_its_answer_never_came(self):
        def cut(*a, on_start, **k):
            on_start(os.getpid())
            raise OSError(errno.ENOSPC, "full")
        with mock.patch.object(delegate, "execute", cut):
            out = self.go()[1]
        att, = ledger.load_run(paths(), out["run_id"])["attempts"]
        self.assertEqual((out["kind"], att["kind"], metering.cost_unknown(att)), ("env", "env", True))
        self.assertIn("its answer never came", out["hint"])

    def test_the_answer_before_the_attempt_that_could_not_start_stands(self):
        """Its check failed, a stronger model was to go on, and the disk was full before that one started."""
        real, n = delegate.execute, []

        def second(*a, **k):
            n.append(1)
            if len(n) == 2:
                raise OSError(errno.ENOSPC, "full")
            return real(*a, **k)
        with mock.patch.object(delegate, "execute", second):
            out = self.go("--check", f'"{sys.executable}" -c "raise SystemExit(1)"')[1]
        atts = ledger.load_run(paths(), out["run_id"])["attempts"]
        self.assertEqual((len(n), out["summary"], [a["kind"] for a in atts]), (2, ANSWER, ["check_failed"]), out)

    def test_a_fix_round_after_a_quota_move_meets_it_before_its_first_attempt(self):
        """It carries the first round's `quota_fallback` and has no attempt of its own."""
        beat = delegate._Beat()
        run_dir = paths().runs / "20260101-000000-aaaa"
        run_dir.mkdir(parents=True)
        beat.room = diskroom.Room(run_dir)
        beat.record = {"run_id": run_dir.name, "attempts": [], "cwd": str(self.work), "mode": "read", "to": "codex",
                       "tier": "T2", "state": "running", "quota_fallback": {"from": "claude", "to": "codex"}}
        rec = delegate._full_disk_end(paths(), beat, OSError(errno.ENOSPC, "full"))
        self.assertEqual((rec["kind"], rec["state"], len(self.rows())), ("env", "finished", 1))

    def test_what_was_decided_stands_when_the_claim_meets_it(self):
        real, n = ledger.claim_final, []

        def claim(*a):
            n.append(1)
            if len(n) == 1:
                raise OSError(errno.ENOSPC, "full")
            return real(*a)
        with mock.patch.object(ledger, "claim_final", claim):
            out = self.go("--no-escalate", "--check", f'"{sys.executable}" -c "raise SystemExit(1)"')[1]
        self.assertEqual((out["kind"], out["summary"], len(self.rows())), ("check_failed", ANSWER, 1), out)
        self.assertIn("free some space", out["disk_full"])

    def test_a_check_that_filled_the_disk_says_nothing_of_the_work(self):
        real = delegate.Checks.__call__

        def failing(checks, *a, **k):
            self.disk.full, self.disk.room = True, True
            with mock.patch("ccx.check_baseline.save_logs"):
                return {**real(checks, *a, **k), "passed": False, "exit": 1}
        for more in ([], ["--no-escalate"]):
            self.disk.full = False
            os.environ["FAKE_WRITE"] = f"c{len(more)}.py=y = 1\n"
            with mock.patch.object(delegate.Checks, "__call__", failing), \
                    mock.patch.object(delegate.learn, "record_outcomes") as learned:
                rc, out = self.go("--check", f'"{sys.executable}" -c "pass"', *more)
            self.assertEqual((rc, out["kind"], out["summary"]), (2, "env", ANSWER), out)
            self.assertIn("are not complete", out["hint"])
            learned.assert_not_called()

    def test_nobody_went_on_after_a_quota_stop(self):
        """Another agent was chosen; the disk is full before it starts."""
        os.environ["FAKE_STATUS_CLAUDE"] = "quota"
        real, n = delegate._Heartbeat, []

        def beat(*a, **k):
            n.append(1)
            if len(n) == 2:
                raise OSError(errno.ENOSPC, "full")
            return real(*a, **k)
        with mock.patch.object(delegate, "_Heartbeat", beat):
            out = self.go()[1]
        rec = ledger.load_run(paths(), out["run_id"])
        self.assertEqual((len(n), [a["agent"] for a in rec["attempts"]]), (2, ["claude"]))
        self.assertNotIn("quota_fallback", rec)
        self.assertEqual(rec["quota_no_switch"]["from"], "claude")
        self.assertEqual((rec["to"], rec["session_id"]), ("claude", rec["attempts"][0]["session_id"]))
        self.assertTrue(rec["session_id"])
        os.environ.pop("FAKE_STATUS_CLAUDE")
        out = self.ccx_here("resume", out["run_id"], "go on")[1]
        self.assertEqual((out["ok"], out["agent"], "--resume" in self.calls()[-1]["argv"]), (True, "claude", True), out)

    def test_nobody_took_over_after_a_crash(self):
        """The same for an agent whose program ended without a result."""
        os.environ["FAKE_STATUS_CLAUDE"] = "vanish"
        real, n = delegate._Heartbeat, []

        def beat(*a, **k):
            n.append(k or a)
            if a[-1] != "claude":
                raise OSError(errno.ENOSPC, "full")
            return real(*a, **k)
        self.assertEqual(self.ccx("config", "set", "defaults.crash_fallback", "true").returncode, 0)
        with mock.patch.object(delegate, "_Heartbeat", beat):
            out = self.go()[1]
        rec = ledger.load_run(paths(), out["run_id"])
        self.assertEqual((rec["to"], rec["takeover"]["to"]), ("claude", None), rec["takeover"])
        self.assertIn("space", rec["takeover"]["not_switched"])
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\ncrash_fallback = true\n" + "".join(
            f'[tiers.{t}]\nantigravity = {{ model = "m-high", effort = "default" }}\n' for t in ("T1", "T2", "T3", "T4")), encoding="utf-8")
        os.environ.update(FAKE_STATUS_CODEX="vanish", CCX_ANTIGRAVITY_BIN=str(FAKES / "fake_antigravity.py"))

        def third(*a, **k):
            if a[-1] == "antigravity":
                raise OSError(errno.ENOSPC, "full")
            return real(*a, **k)
        with mock.patch.object(delegate, "_Heartbeat", third):
            out = self.go()[1]
        rec = ledger.load_run(paths(), out["run_id"])
        self.assertEqual(list(dict.fromkeys(a["agent"] for a in rec["attempts"])), ["claude", "codex"], rec["attempts"])
        self.assertEqual((rec["to"], rec["takeover"]["from"], rec["takeover"]["to"]), ("codex", "claude", "codex"))    # this one did happen
        self.assertEqual((rec["takeover"]["then"]["from"], rec["takeover"]["then"]["to"]), ("codex", None))

    def test_the_fix_round_s_receipt_is_given(self):
        os.environ.update(FAKE_REVIEW="issues,pass", FAKE_WRITE="b.py=y = 1\n")
        real, seen = delegate._write_record, []

        def write(run_dir, record, *a):
            if record.get("first_review"):
                seen.append(record["run_id"])
                raise OSError(errno.ENOSPC, "full")
            return real(run_dir, record, *a)
        with mock.patch.object(delegate, "_write_record", write):
            out = self.ccx_here("run", "--from", "user", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode",
                                "write", "--review", "on", "write b.py")[1]
        self.assertEqual(seen, [out["run_id"]], out)

    def test_a_review_still_running_is_stopped(self):
        """It began beside the check, which met the full disk."""
        stopped = []

        def going(*a, **k):
            t = threading.Thread(target=lambda: time.sleep(1))
            t.start()
            return {"thread": t, "cancel": threading.Event(), "shadow": {}, "run_id": "r"}
        with mock.patch.object(delegate, "_start_review", going), \
                mock.patch.object(delegate, "_finish_review", lambda bg, rec, p, keep: stopped.append(keep)), \
                mock.patch.object(delegate.Checks, "__call__", side_effect=OSError(errno.ENOSPC, "full")):
            out = self.ccx_here("run", "--from", "user", "--to", "claude", "--mode", "write", "--review", "on", "--check",
                                f'"{sys.executable}" -c "pass"', "write b.py")[1]
        self.assertEqual((out["kind"], stopped), ("env", [False]), out)

    def test_the_queue_stops_and_the_piece_is_not_failed(self):
        for t in ("first", "second"):
            self.assertEqual(self.ccx_here("q", "add", t, "--to", "claude")[0], 0)
        with mock.patch.object(diskroom.Room, "take", return_value=False):
            out = self.ccx_here("q", "run", "--max", "2")[1]
        self.assertIn("disk full", json.dumps(out))
        from ccx import queue
        self.assertEqual({it["status"] for it in queue.load(self.work)["items"].values()}, {"todo"}, out)
        self.assertEqual(self.calls(), [])

    def test_a_batch_gives_the_other_receipts(self):
        real, n = diskroom.Room.take, []

        def take(room):
            n.append(room.dir)
            return real(room) if room.dir == n[0] else False
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": x, "brief": f"look at {x}", "mode": "read", "to": "claude", "tier": "T2"} for x in "ab"]}),
                        encoding="utf-8")
        with mock.patch.object(diskroom.Room, "take", take):
            rc, out = self.ccx_here("batch", str(plan), "--from", "user", "--force")
        self.assertEqual((rc, sorted(r["ok"] for r in out["results"])), (2, [False, True]), out)
        self.assertIn("this run sent nothing", next(r["skipped"] for r in out["results"] if not r["ok"]))

    def test_the_end_of_a_long_text_is_kept(self):
        real, seen = Path.write_text, []

        def write_text(path, text, *a, **k):
            seen.append(len(text))
            if len(text) > diskroom.ROOM:
                raise OSError(errno.ENOSPC, "full")
            return real(path, text, *a, **k)
        f = self.hub / "events.0.log"
        with mock.patch.object(Path, "write_text", write_text):
            delegate._EventLog(f).finish("".join(f"line {i}\n" for i in range(100_000)))
        kept = f.read_text(encoding="utf-8").splitlines()
        self.assertEqual((kept[-1], kept[0].startswith("line "), len(seen)), ("line 99999", True, 2))

    def test_the_undo_record_is_replaced_in_one_step(self):
        from ccx.workspace import keep_snapshot
        keep_snapshot(self.hub, {"head": "one"})
        self.disk.full = self.disk.room = False
        self.disk.full = True
        with self.disk.mounted(), self.assertRaises(OSError):
            keep_snapshot(self.hub, {"head": "two"})
        self.assertEqual(json.loads((self.hub / "undo.json").read_text(encoding="utf-8")), {"head": "one"})

    def test_room_left_by_a_run_that_never_got_a_record(self):
        d = paths().runs / (time.strftime("%Y%m%d") + "-000000-aaaa")
        d.mkdir(parents=True)
        self.assertTrue(diskroom.Room(d).take())
        recover.sweep(paths())
        self.assertTrue((d / diskroom.FILE).exists())                 # its ccx may still be preparing it
        recover.sweep(paths(), now=time.time() + 90000)
        self.assertFalse((d / diskroom.FILE).exists())

    def test_any_other_write_error_is_not_taken_for_it(self):
        with mock.patch.object(delegate, "_left_unchanged", side_effect=OSError(errno.EIO, "broken")):
            with self.assertRaises(OSError):
                self.go()
        self.assertEqual(self.leftovers(), [])

    def test_a_command_that_meets_it_elsewhere_says_so(self):
        with mock.patch.object(cli, "_say_left_outside", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            rc, out = self.ccx_here("stats")
        self.assertEqual(rc, 3)
        self.assertIn("a disk is full", out["error"])


if __name__ == "__main__":
    unittest.main()
