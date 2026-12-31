"""Work that goes on by itself (ccx/standby.py, ccx/alarm.py, ccx/commands/go_on.py): after a usage limit, a restart, a
power cut. Fake CLIs and a made-up Task Scheduler: nothing is registered on the computer the tests run on, none sleeps."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from test_available import claude_quota  # noqa: E402
from test_ccx import Env  # noqa: E402
from test_modules import put  # noqa: E402

from ccx import alarm, awake, cli, doctor, events, folderhold, latereview, lead, ledger, needsyou, netlook, oslock, overflow, owed, standby, stop, sync, unattended, waitlist, wake  # noqa: E402
from ccx.api import Api, Caller  # noqa: E402
# discuss takes `detach` from common when it is loaded: loaded while a test has replaced it, it would keep the replacement
from ccx.commands import common, discuss, go_on  # noqa: E402, F401
from ccx.config import paths  # noqa: E402

HOUR = 3600.0


class Scheduler:
    """Windows' one: what is registered for the hub. `entry`: at sign-in and at a time; `waker`: wakes it at a time."""

    def __init__(self):
        self.entry, self.waker, self.puts, self.refuses = None, None, [], None

    def put(self, hub, args, at, wake=False):
        if self.refuses:
            raise OSError(self.refuses)
        self.puts.append((at, wake))
        setattr(self, "waker" if wake else "entry", {"at": at, "args": args})

    def there(self, hub, wake=False):
        return (self.waker if wake else self.entry) is not None

    def drop(self, hub, wake=None):
        if wake is not True:
            self.entry = None
        if wake is not False:
            self.waker = None
        return True

    def none(self):
        return self.entry is self.waker is None


class Ended:
    """A `ccx resume` that ran here instead of in a process of its own."""

    def poll(self):
        return 0


class Alarmed(Env):
    def setUp(self):
        super().setUp()
        for k in [k for k in os.environ if k not in self.env]:
            del os.environ[k]
        os.environ.update(self.env, CCX_NO_NET_LOOK="1", FAKE_RESETS=str(int(time.time() + 5 * HOUR)))
        os.environ.pop("CCX_NO_ALARM", None)
        self.windows, self.mains = Scheduler(), True
        for where, name, value in (
                (alarm, "here", lambda: True), (alarm, "put", self.windows.put), (alarm, "there", self.windows.there),
                (alarm, "drop", self.windows.drop), (standby, "HERE", True), (standby, "trial_hub", lambda p: False),
                (awake, "on_mains", lambda: self.mains), (common, "detach", self.detach),
                # up all the time, however lately the computer that runs this was started; `boots` says otherwise
                (standby, "clock_base", lambda now=time.time(): now - 99 * HOUR), (standby, "_last_shutdown", lambda: 0.0)):
            patch = mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        (self.hub / "ccx").mkdir(exist_ok=True)
        self.git("init", "-q")
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        self.git("add", "a.py")
        self.git("commit", "-qm", "init")
        self.old(self.work / ".git" / "logs" / "HEAD", self.work / "a.py")
        self.p, self.resumed, self.refused = paths(), [], None
        self.ccx("config", "set", "run.go_on", "true")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.work, check=True)

    @staticmethod
    def old(*files, ago=2 * HOUR):
        for f in files:
            os.utime(f, (time.time() - ago,) * 2)

    def ccx(self, *argv):
        out, here = io.StringIO(), os.getcwd()
        os.chdir(self.work)
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()) as err:
                rc = cli.main(list(argv))
        finally:
            os.chdir(here)
        self.err = err.getvalue()
        return rc, json.loads(out.getvalue()) if out.getvalue().startswith("{") else out.getvalue()

    def detach(self, args, log, env, cwd=None, lone=False):
        self.resumed.append(args)
        with mock.patch.dict(os.environ, env), mock.patch.object(lead, "_handed_on", env[lead.BEHIND]):
            try:
                self.ccx(*args)
            except (Exception, SystemExit) as e:          # as a process that fails
                self.refused = repr(e)
        return Ended()

    def stopped(self, *more, status="quota"):
        """A run that its usage limit stopped."""
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE=status):
            got = self.ccx("run", "--from", "codex", "--to", "claude", "--mode", "write", "--no-fallback", "--review", "off",
                           *more, "add b.py")[1]
        self.assertIn("run_id", got, self.err)
        return got["run_id"], got

    def rings(self, status="done"):
        """The alarm rings after the limit is back."""
        for rid, e in self.waits().items():
            self.wait_for(rid, time.time() - 60)
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE=status):
            go_on.main(str(self.hub))
        error = self.p.state / "go-on-error.txt"
        self.assertFalse(error.exists() and error.read_text(encoding="utf-8"))

    def waits(self):
        return waitlist.listed(self.p)

    def wait_for(self, rid, at):
        f = self.p.state / "go-on.json"
        got = json.loads(f.read_text(encoding="utf-8"))
        got["runs"][rid]["at"] = at
        f.write_text(json.dumps(got), encoding="utf-8")

    def rec(self, rid):
        return ledger.load_run(self.p, rid)

    def last(self):
        self.assertIsNone(self.refused)
        return max((self.rec(f.parent.name) for f in self.p.runs.glob("*/run.json")), key=lambda r: r["ts"])

    def boots(self, up=HOUR, down=99 * HOUR):
        now = time.time()
        return mock.patch.multiple(standby, clock_base=lambda: now - up, _last_shutdown=lambda: now - down)


class GoesOn(Alarmed):
    # ------------------------------------------------------------ a usage limit
    def test_a_run_its_limit_stopped_goes_on_when_the_limit_is_back(self):
        rid, got = self.stopped()
        at = int(os.environ["FAKE_RESETS"]) + standby.MARGIN_S
        self.assertEqual((self.windows.entry["at"], self.windows.waker["at"]), (None, at))
        self.assertIn("by itself at " + time.strftime("%Y-%m-%d %H:%M", time.localtime(at)), got["go_on"])
        self.assertEqual(self.windows.puts[0], (None, False), "while it worked: at sign-in only")
        self.rings()
        new = self.last()
        self.assertEqual((new["resumed_from"], new["ok"], new["went_on"]["why"], new["went_on"]["n"]), (rid, True, "quota", 1))
        self.assertEqual(new["session_id"], self.rec(rid)["session_id"])
        self.assertIn("started by itself at ", self.ccx("show", new["run_id"])[1]["recap"])
        self.assertIn("started by itself at ", self.ccx("show", new["run_id"])[1]["went_on"])
        self.assertEqual(new["started_by"]["who"], "ccx")
        self.assertTrue(self.windows.none(), "nothing is left behind")
        self.assertFalse((self.p.state / "go-on.json").exists())

    def test_what_the_person_held_it_to_stays(self):
        """Through every time it goes on by itself."""
        held = {"allow_subagents": False, "subagents": "off", "budget_usd": 1.5, "escalate": False, "share_context": "off"}
        self.stopped("--no-subagents", "--budget", "1.5", "--no-escalate", "--context", "off", "--mcp")
        for status in ("quota", "done"):
            self.rings(status)
            new = self.last()
            self.assertEqual((new.get("held_to"), new["mcp_asked"], new["no_fallback"]), (held, True, True))
        self.assertEqual(new["went_on"]["n"], 2)

    def test_what_it_was_held_to_stays_when_it_starts_over(self):
        """The computer went down before it had a conversation: only then would it be given the lead's work to read."""
        held = {"subagents": "2", "share_context": "off"}
        self.cut(session_id=None, held_to=held)
        with self.boots(), mock.patch("ccx.context_share.for_run", return_value=("what the lead did", {})):
            go_on.main(str(self.hub))
        new = self.last()
        self.assertEqual((new["held_to"], new["went_on"]["n"]), (held, 1))
        self.assertFalse((self.p.runs / new["run_id"] / "shared-context.md").exists())

    def test_what_nobody_asked_for_is_not_given(self):
        self.stopped()
        self.rings()
        self.assertEqual((self.last()["went_on"]["n"], self.last()["mcp_asked"], self.last().get("held_to")), (1, False, None))

    def test_manual_resumes_keep_subagents_off(self):
        rid, _ = self.stopped("--no-subagents", status="done")
        for _ in range(2):
            rid = self.ccx("resume", rid, "go on")[1]["run_id"]
            argv = self.calls()[-1]["argv"]
            self.assertNotIn("Agent", argv[argv.index("--tools") + 1].split(","))
            self.assertNotIn("went_on", self.rec(rid))

    def test_manual_resumes_keep_the_number_of_subagents(self):
        rid = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "write", "--tier", "T2", "--review", "off",
                       "--subagents", "3", "write b.py")[1]["run_id"]
        for _ in range(2):
            rid = self.ccx("resume", rid, "go on")[1]["run_id"]
            self.assertIn("agents.max_concurrent_threads_per_session=3", self.calls()[-1]["argv"])

    def test_a_ban_added_in_the_same_session_is_actually_said(self):
        rid = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "write", "--tier", "T2", "--review", "off",
                       "--parallel", "write b.py")[1]["run_id"]
        for flags in (["--no-subagents"], []):
            rid = self.ccx("resume", rid, *flags, "go on")[1]["run_id"]
            self.assertEqual(self.rec(rid)["subagent_tools"], "told only")
            self.assertIn("do not start sub-agents of your own", self.calls()[-1]["prompt"])
        self.ccx("resume", rid, "--subagents", "2", "继续")
        last = self.calls()[-1]
        self.assertIn("agents.max_concurrent_threads_per_session=2", last["argv"])
        self.assertIn("继续", last["prompt"])
        self.assertIn("your own sub-agents are fine when this task asks for them", last["prompt"])
        self.assertIn("do not hand this task on to another agent CLI", last["prompt"])

    def test_lifting_a_ban_survives_a_stop_before_the_first_attempt(self):
        rid = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "write", "--tier", "T2", "--review", "off",
                       "--no-subagents", "write b.py")[1]["run_id"]
        real = ledger.new_run_id

        def stopped(p, *a, **k):
            new = real(p, *a, **k)
            (p.runs / new).mkdir(parents=True, exist_ok=True)
            (p.runs / new / "stop.request").write_text("stop", encoding="utf-8")
            return new

        with mock.patch.object(ledger, "new_run_id", stopped):
            held = self.ccx("resume", rid, "--subagents", "2", "finish b.py")[1]["run_id"]
        self.assertTrue(ledger.never_sent(self.rec(held)))
        self.ccx("resume", held, "go on")
        last = self.calls()[-1]
        self.assertIn("finish b.py", last["prompt"])
        self.assertIn("agents.max_concurrent_threads_per_session=2", last["argv"])
        self.assertIn("your own sub-agents are fine when this task asks for them", last["prompt"])
        self.assertNotIn("do not start sub-agents of your own", last["prompt"])

    def test_a_limit_named_last_holds_for_the_whole_job(self):
        rid = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "write", "--tier", "T2", "--review", "off",
                       "--subagents", "2", "write b.py")[1]["run_id"]
        other = self.ccx("resume", rid, "--no-subagents", "test the change")[1]["run_id"]
        self.assertIn("do not start sub-agents of your own", self.calls()[-1]["prompt"])
        again = self.ccx("resume", rid, "finish b.py")[1]["run_id"]          # whichever of its runs is named
        self.assertEqual(self.rec(again)["session_id"], self.rec(other)["session_id"])
        self.assertIn("do not start sub-agents of your own", self.calls()[-1]["prompt"])
        self.assertEqual(self.rec(again)["held_to"], {"allow_subagents": False, "subagents": "off"})
        self.ccx("resume", other, "--subagents", "2", "finish b.py")
        self.ccx("resume", rid, "go on")
        last = self.calls()[-1]
        self.assertIn("agents.max_concurrent_threads_per_session=2", last["argv"])
        self.assertNotIn("do not start sub-agents of your own", last["prompt"])     # the session was told so the last time

    def test_a_limit_added_later_is_lifted_only_by_name(self):
        rid, _ = self.stopped(status="done")
        self.assertEqual(self.rec(rid).get("held_to"), None)
        held = lambda *say: self.rec(self.ccx("resume", rid, *say, "go on")[1]["run_id"]).get("held_to")      # noqa: E731
        want = {"escalate": False, "share_context": "off"}
        self.assertEqual([held("--no-escalate", "--context", "off"), held()], [want] * 2)
        self.assertEqual([held("--auto-escalate"), held()], [{"share_context": "off"}] * 2)
        self.assertEqual([held("--context", "auto"), held()], [None] * 2)

    def test_a_record_that_cannot_be_read_frees_no_session_from_its_ban(self):
        for say in ([], ["--subagents", "3"]):
            rid = self.ccx("run", "--from", "claude", "--to", "codex", "--mode", "write", "--tier", "T2", "--review", "off",
                           "--new", *say, "write b.py")[1]["run_id"]
            f = self.p.runs / self.ccx("resume", rid, "--no-subagents", "test the change")[1]["run_id"] / "run.json"
            whole = f.read_bytes()
            f.write_bytes(b"{")
            new = self.ccx("resume", rid, "go on")[1]["run_id"]
            last = self.calls()[-1]["prompt"]
            self.assertIn("do not hand this task on to another agent CLI", last)
            self.assertNotIn("your own sub-agents are fine", last)
            self.assertNotIn("These replace", last)
            self.assertEqual(self.rec(new)["limits_named"], [])                 # nobody lifted it there
            f.write_bytes(whole)
            new = self.ccx("resume", new, "go on")[1]["run_id"]
            self.assertIs(self.rec(new)["held_to"]["allow_subagents"], False)   # it can be read again

    def test_the_count_of_the_queue_is_no_word_of_a_person(self):
        rid, _ = self.stopped(status="done")
        f = Path(self.p.runs / rid / "run.json")
        for left in (0, 1):
            f.write_text(json.dumps({**self.rec(rid), "held_to": {"escalate": left}}), encoding="utf-8")
            new = self.ccx("resume", rid, "go on")[1]["run_id"]
            self.assertIsNone(self.rec(new).get("held_to"))

    def test_manual_resume_does_not_climb_after_a_failure(self):
        rid, _ = self.stopped("--no-escalate", status="done")
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="blocked"):
            new = self.ccx("resume", rid, "go on")[1]["run_id"]
        self.assertEqual(len(self.rec(new)["attempts"]), 1)

    def test_manual_restart_keeps_the_leads_work_out(self):
        rid, _ = self.stopped("--context", "off", status="done")
        self.went_down(rid, session_id=None)
        with mock.patch("ccx.context_share.for_run", return_value=("what the lead did", {})) as share:
            new = self.ccx("resume", rid, "go on")[1]["run_id"]
        share.assert_not_called()
        self.assertEqual(self.rec(new)["held_to"]["share_context"], "off")

    def test_manual_resumes_keep_the_budget_last_named_even_when_zero(self):
        rid, _ = self.stopped("--budget", "1.5", status="done")
        for flags, budget in (([], 1.5), (["--budget", "0"], 0), ([], 0)):
            rid = self.ccx("resume", rid, *flags, "go on")[1]["run_id"]
            self.assertEqual(self.rec(rid)["budget_usd"], budget)

    def test_a_manual_change_holds_when_resumed_again(self):
        self.p.user_tiers.parent.mkdir(parents=True, exist_ok=True)
        self.p.user_tiers.write_text("[defaults]\nmax_depth = 2\n", encoding="utf-8")
        rid, _ = self.stopped("--no-subagents", "--no-escalate", "--context", "off", "--budget", "1.5", status="done")
        self.went_down(rid, session_id=None)
        with mock.patch("ccx.context_share.for_run", return_value=("what the lead did", {})):
            rid = self.ccx("resume", rid, "--subagents", "2", "--auto-escalate", "--context", "on", "go on")[1]["run_id"]
        self.assertIn("what the lead did", self.calls()[-1]["prompt"])
        self.assertIn("one more level", self.calls()[-1]["prompt"])
        argv = self.calls()[-1]["argv"]
        self.assertIn("Agent", argv[argv.index("--tools") + 1].split(","))
        self.assertNotIn("subagent_plan", self.rec(rid))  # Claude has the Agent switch but no numeric CLI limit
        rid = self.ccx("resume", rid, "go on")[1]["run_id"]
        self.assertEqual(self.rec(rid)["held_to"], {"subagents": "2", "budget_usd": 1.5})
        self.assertTrue(self.rec(rid)["no_fallback"])
        rid = self.ccx("resume", rid, "--no-subagents", "--no-escalate", "--context", "off", "go on")[1]["run_id"]
        self.assertIn("do not hand this task on to another agent CLI", self.calls()[-1]["prompt"])
        rid = self.ccx("resume", rid, "--subagents", "auto", "go on")[1]["run_id"]
        self.assertIn("one more level", self.calls()[-1]["prompt"])
        argv = self.calls()[-1]["argv"]
        self.assertIn("Agent", argv[argv.index("--tools") + 1].split(","))
        self.assertEqual(self.rec(rid)["held_to"], {"escalate": False, "share_context": "off", "budget_usd": 1.5})

    def test_a_tool_that_meanwhile_no_longer_keeps_to_reading_does_not_go_on(self):
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="quota"):
            got = self.ccx("run", "--from", "codex", "--to", "claude", "--mode", "read", "--no-fallback", "--force",
                           "look at a.py")[1]
        with mock.patch("ccx.agents.found_broken", lambda row, agent: "readonly"):
            self.assertIn(got["run_id"], self.waits())
            self.rings()
        self.assertEqual((self.last()["run_id"], self.waits(), self.windows.none()), (got["run_id"], {}, True))
        self.assertEqual(len(self.resumed), 1)
        self.assertIn("was refused", self.rec(got["run_id"])["go_on"]["why"])

    def test_with_too_little_room_it_waits(self):
        rid, _ = self.stopped()
        temp = Path(tempfile.gettempdir())
        with mock.patch("ccx.diskroom.free_mb", lambda folder: 1.0 if folder == temp else None):    # the last it looks at
            self.rings()
        self.assertEqual((self.resumed, self.last()["run_id"]), ([], rid))
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.rings()
        self.assertEqual(self.last()["resumed_from"], rid)

    def test_the_list_of_what_waits_for_the_person(self):
        rid, _ = self.stopped()
        act = needsyou._act(self.rec(rid), None, time.time(), None)
        self.assertEqual((act["why"][0], needsyou.waiting(self.p)), ("w_goes_on", 0), "nothing to do for them")
        act = needsyou._act(self.rec(rid), None, time.time() + 9 * HOUR, None)
        self.assertEqual(act["why"][0], "w_quota", "it did not go on after all")
        self.rings(status="blocked")
        act = needsyou._act(self.last(), None, time.time(), None)
        self.assertEqual((act["went_on"][0], act["went_on"][1]["times"]), ("w_went_on", 1))
        words = json.loads((Path(needsyou.__file__).parent / "ui_static" / "strings.json").read_text(encoding="utf-8"))
        for lang in ("zh", "en"):
            self.assertTrue({"w_goes_on", "w_went_on"} <= words[lang].keys())

    def test_before_its_time_nothing_starts_and_the_alarm_is_set_again(self):
        self.stopped()
        n = len(self.windows.puts)
        go_on.main(str(self.hub))
        self.assertEqual((self.resumed, len(self.windows.puts)), ([], n + 2))
        self.assertEqual(self.windows.waker["at"], int(os.environ["FAKE_RESETS"]) + standby.MARGIN_S)

    def test_it_goes_on_again_after_the_next_limit_but_not_for_ever(self):
        self.stopped()
        for n in (1, 2, 3):
            self.rings(status="quota")
            self.assertEqual(self.last()["went_on"]["n"], n)
        self.assertEqual(self.waits(), {})
        self.assertIsNone(self.windows.entry)
        self.assertIn("got nowhere", self.last()["go_on"]["why"])
        self.assertIn("for the 3. time", self.ccx("show", self.last()["run_id"])[1]["went_on"])

    def test_what_a_person_settled_meanwhile_is_left_alone(self):
        for name, does in (("stopped", lambda rid: self.ccx("stop", rid)),
                           ("judged", lambda rid: self.ccx("verify", rid, "--ok", "0", "--reason", "wrong")),
                           ("dismissed", lambda rid: self.ccx("verify", rid, "--dismiss")),
                           ("undone", lambda rid: self.ccx("undo", rid, "--apply")),
                           ("switched off and on", lambda rid: [self.ccx("config", "set", "run.go_on", x) for x in
                                                                ("false", "true")]),
                           ("resumed", lambda rid: self.ccx("resume", rid, "go on")),
                           ("all stopped", lambda rid: self.ccx("stop", "--all"))):
            with self.subTest(name):
                rid, _ = self.stopped()
                self.assertIn(rid, self.waits())
                self.assertIn("goes_on", needsyou._act(self.rec(rid), None, time.time(), None)["why"][0])
                does(rid)
                self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True), "at once")
                if name != "resumed":
                    self.assertIsNone(self.rec(rid)["go_on"]["at"], "nor does its receipt say so any more")

    def test_stop_says_that_it_will_not_go_on(self):
        rid, _ = self.stopped()
        rc, got = self.ccx("stop", rid)
        self.assertEqual((rc, got["stopped"]), (0, True))
        self.assertIn("will not go on by itself", got["why"])
        said = json.loads((self.p.runs / rid / "stop.request").read_text(encoding="utf-8"))
        rows = [r for r in events.read(self.p.runs / rid)[0] if r["kind"] == "stop"]
        self.assertEqual(([r["who"] for r in rows], bool(rows[0]["data"]["ts"])), ([said["who"]], True))
        self.ccx("stop", rid)
        self.assertEqual(json.loads((self.p.runs / rid / "stop.request").read_text(encoding="utf-8")), said, "the first one counts")

    def test_files_somebody_changed_meanwhile_keep_it_from_going_on(self):
        rid, _ = self.stopped()
        self.old(self.p.runs / rid / "final.lock", self.p.runs / rid / "run.json", ago=HOUR)
        (self.work / "mine.txt").write_text("mine", encoding="utf-8")
        self.rings()
        self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True))
        self.assertIn("mine.txt was changed", self.rec(rid)["go_on"]["why"])

    def test_another_branch_checked_out_at_the_same_commit_keeps_it_from_going_on(self):
        rid, _ = self.stopped()
        self.git("checkout", "-q", "-b", "mine")
        self.old(self.p.runs / rid / "final.lock", self.p.runs / rid / "run.json", ago=HOUR)
        self.rings()
        self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True))
        self.assertIn("branch mine is checked out", self.rec(rid)["go_on"]["why"])

    def test_without_git_it_goes_on_with_and_without_a_copy(self):
        for on in ("false", "true"):
            with self.subTest(no_git=on), tempfile.TemporaryDirectory() as d:
                self.ccx("config", "set", "snapshots.no_git", on)
                (Path(d) / "a.py").write_text("x = 1\n", encoding="utf-8")
                rid, _ = self.stopped("--cwd", d)
                self.assertEqual(self.rec(rid)["cwd"], str(Path(d).resolve()))
                self.assertIsNone(standby._changed(self.p, rid, Path(d), time.time()))
                self.ccx("stop", rid)

    def test_the_cap_of_the_job_holds_with_nobody_there(self):
        rid, _ = self.stopped("--max-usd", "0.01")
        rec = self.rec(rid)
        rec["attempts"][-1].update(usd=0.5, ae_usd=0.5)
        ledger.write_record(self.p.runs / rid, rec)
        calls = len(self.calls())
        self.rings()
        self.assertEqual((len(self.resumed), len(self.calls())), (1, calls), "tried once, and no AI was started")
        self.assertIn("refused", self.rec(rid)["go_on"]["why"])
        self.assertIsNone(self.windows.entry)

    def two_tried(self, codex="quota", *more, how=("--tier", "T2")):
        """Claude's limit stopped it, and Codex went on, whose own words name no time."""
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="quota", FAKE_STATUS_CODEX=codex):
            got = self.ccx("run", "--from", "user", "--to", "claude", *how, "--mode", "write", "--review", "off", *more, "add b.py")[1]
        self.assertEqual(self.agents(got["run_id"]), ["claude", "codex"])
        return got["run_id"]

    def agents(self, rid):
        return [a["agent"] for a in self.rec(rid)["attempts"]]

    def test_when_every_vendor_is_out_it_goes_on_with_the_first_that_is_back(self):
        """Each has one turn, then the job waits; after the wait each has one again. It stays one job with one cap."""
        rid = self.two_tried("quota", "--max-usd", "5")
        self.assertEqual(self.windows.waker["at"], int(os.environ["FAKE_RESETS"]) + standby.MARGIN_S)
        rec = self.rec(rid)
        for a, usd in zip(rec["attempts"], (0.5, 0.25)):
            a.update(usd=usd, ae_usd=usd)
        ledger.write_record(self.p.runs / rid, rec)
        for f in self.p.state.glob("quota*"):                   # Claude's is back
            f.unlink()
        with mock.patch.dict(os.environ, FAKE_STATUS_CODEX="quota"):
            self.rings()
        new = self.last()
        self.assertEqual((new["resumed_from"], self.agents(new["run_id"]), new["ok"]), (rid, ["codex", "claude"], True))
        self.assertAlmostEqual(new["cap_chain"]["usd"], 0.75)
        self.assertEqual((new["max_usd_cap"], self.waits()), (5, {}))

    def test_it_goes_back_to_the_model_it_began_with_however_often_it_waits(self):
        """And not to a stronger one than the last one's each time, or to none when no model of the first is as strong."""
        for how in (("--model", "sonnet", "--effort", "high"), ("--model", "opus", "--effort", "max"), ("--tier", "T3"),
                    ("--b", "4"), ("--b", "9")):
            with self.subTest(how):
                rid = self.two_tried(how=how)
                began, other = (a["rung"] for a in self.rec(rid)["attempts"])
                for last in ("quota", "done"):
                    for f in self.p.state.glob("quota*"):
                        f.unlink()
                    with mock.patch.dict(os.environ, FAKE_STATUS_CODEX="quota"):
                        self.rings(last)
                    new = self.last()
                    # the second time it is Claude's conversation that goes on
                    self.assertEqual([a["rung"] for a in new["attempts"]], [other, began] if new["went_on"]["n"] == 1 else [began])
                self.assertTrue(new["ok"])

    def test_nobody_weaker_than_the_model_it_climbed_to_goes_on_in_a_later_run(self):
        rid = self.two_tried()
        began = self.rec(rid)["attempts"][0]["rung"]
        for f in self.p.state.glob("quota*"):
            f.unlink()
        with mock.patch.dict(os.environ, FAKE_STATUS_CODEX="blocked"):
            self.rings()
        climbed = self.last()
        weak, strong = climbed["attempts"]
        self.assertEqual((weak["agent"], strong["agent"], weak["rung"] == strong["rung"]), ("codex", "codex", False))
        self.went_down(climbed["run_id"])
        with self.boots(), mock.patch.dict(os.environ, FAKE_STATUS_CODEX="quota", FAKE_STATUS_CLAUDE="done"):
            go_on.main(str(self.hub))
        new = self.last()
        self.assertEqual((self.agents(new["run_id"]), new["attempts"][0]["rung"]), (["codex", "claude"], strong["rung"]))
        self.assertEqual(new["as_able_as"], {k: strong[k] for k in ("agent", "model", "effort")})
        self.assertNotEqual(new["attempts"][1]["rung"], began)

    def test_one_refused_before_it_had_a_conversation_does_not_end_the_job(self):
        with mock.patch.dict(os.environ, FAKE_NO_THREAD="1"):
            rid = self.two_tried()
        self.assertIsNone(self.rec(rid).get("session_id"))
        for f in self.p.state.glob("quota*"):
            f.unlink()
        self.rings()
        self.assertEqual((self.last()["resumed_from"], self.last()["ok"]), (rid, True))

    def test_what_was_asked_since_is_not_lost_when_it_starts_over(self):
        """The last one was refused before it had a conversation, and its run was a follow-up: nobody is there to say it again."""
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="done"):
            first = self.ccx("run", "--from", "user", "--to", "claude", "--tier", "T2", "--mode", "write", "--review", "off", "add b.py")[1]
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="quota", FAKE_STATUS_CODEX="quota", FAKE_NO_THREAD="1"):
            rid = self.ccx("resume", first["run_id"], "and also c.py")[1]["run_id"]
        self.assertEqual((self.agents(rid), self.rec(rid).get("session_id")), (["claude", "codex"], None))
        for f in self.p.state.glob("quota*"):
            f.unlink()
        self.rings()
        new = self.last()
        self.assertEqual((new["resumed_from"], new["ok"]), (rid, True))
        for words in ("add b.py", "and also c.py", "stopped in the middle"):
            self.assertEqual(self.calls()[-1]["prompt"].count(words), 1)

    def test_a_job_whose_cap_two_vendors_used_up_is_not_started_again(self):
        rid = self.two_tried("quota", "--max-usd", "0.7")
        rec = self.rec(rid)
        for a, usd in zip(rec["attempts"], (0.5, 0.25)):
            a.update(usd=usd, ae_usd=usd)
        ledger.write_record(self.p.runs / rid, rec)
        calls = len(self.calls())
        self.rings()
        self.assertEqual((len(self.calls()), self.waits()), (calls, {}))
        self.assertIn("refused", self.rec(rid)["go_on"]["why"])

    def test_after_a_power_cut_nobody_has_a_second_turn(self):
        """The computer went down while Codex was at work: that is no wait for a limit, so Claude had its turn."""
        rid = self.went_down(self.two_tried("done"))
        for f in self.p.state.glob("quota*"):
            f.unlink()
        with self.boots(), mock.patch.dict(os.environ, FAKE_STATUS_CODEX="quota", FAKE_STATUS_CLAUDE="done"):
            go_on.main(str(self.hub))
        new = self.last()
        self.assertEqual((new["went_on"]["why"], self.agents(new["run_id"]), new["kind"]), ("restart", ["codex"], "quota"))
        self.assertIn("claude: out of quota", new["quota_no_switch"]["why"])
        self.assertEqual((new["requested_agent"], new["quota_fallback"]["to"]), ("claude", "codex"), "told as one job")

    def test_a_project_that_asks_each_time_is_asked(self):
        rid, _ = self.stopped()
        (self.work / ".ccx").mkdir(exist_ok=True)
        (self.work / ".ccx" / "autonomy.toml").write_text('level = "L0"\n', encoding="utf-8")
        self.old(self.work / ".ccx" / "autonomy.toml")
        self.rings()
        self.assertEqual((self.resumed, self.waits()), ([], {}))
        self.assertIn("L0", self.rec(rid)["go_on"]["why"])

    def test_on_battery_nothing_goes_on_and_nothing_wakes_the_computer(self):
        self.mains = False
        self.stopped()
        self.assertIsNone(self.windows.waker)
        self.rings()
        self.assertEqual((self.resumed, self.windows.waker, len(self.waits())), ([], None, 1))
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)
        self.mains = True
        self.rings()
        self.assertEqual((len(self.resumed), self.windows.none()), (1, True))

    def test_windows_refusing_the_alarm_is_said(self):
        self.windows.refuses = "Windows refused the alarm: access is denied"
        _, got = self.stopped()
        self.assertEqual(got["go_on"], "not by itself: Windows refused the alarm: access is denied")
        self.assertEqual(self.waits(), {})

    def test_a_limit_with_no_time_given_is_said(self):
        with mock.patch.dict(os.environ, FAKE_RESETS="-5"):
            _, got = self.stopped()
        self.assertIn("did not say when", got["go_on"])
        self.assertIsNone(self.windows.entry)

    def test_a_run_inside_another_one_leaves_its_entry_alone(self):
        rid, _ = self.stopped()
        with mock.patch.dict(os.environ, CCX_PARENT_RUN=rid):
            self.stopped()
        self.assertEqual(list(self.waits()), [rid])
        self.assertIsNotNone(self.windows.entry)

    def test_one_that_waits_a_little_longer_does_not_hold_up_the_next_alarm(self):
        self.mains = False
        first, _ = self.stopped()
        self.rings()
        self.mains = True
        self.stopped()
        self.assertEqual(self.waits()[first]["quiet"], True)
        self.assertEqual(self.windows.entry["at"], self.waits()[first]["at"], "nor does it hide the time to wake up")
        self.assertEqual(self.windows.waker["at"], int(os.environ["FAKE_RESETS"]) + standby.MARGIN_S)

    # ------------------------------------------------------------ between the alarm and the start
    def meanwhile(self, does):
        """`does` happens while ccx waits for the network."""
        with mock.patch.object(netlook, "offline", lambda *a: does()):
            self.rings()
        self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True))

    def test_what_happens_after_the_alarm_rang_counts_too(self):
        for does in (lambda: self.ccx("stop", rid), lambda: self.ccx("verify", rid, "--ok", "1"),
                     lambda: self.ccx("config", "set", "run.go_on", "false") and None,
                     lambda: (self.work / "b.py").write_text("mine", encoding="utf-8") and None,
                     lambda: self.ccx("config", "set", "autonomy.level", "L0") and None):
            self.ccx("config", "set", "run.go_on", "true")
            rid, _ = self.stopped()
            with self.subTest():
                self.meanwhile(lambda: does() and None)

    def test_unplugged_or_somebody_at_work_after_the_wait_for_the_network(self):
        def unplugged():
            self.mains = False
        for does in (unplugged, lambda: busy.append("somebody")):
            self.mains, busy = True, []
            self.stopped()
            with self.subTest(), mock.patch.object(netlook, "offline", lambda *a: does()), \
                    mock.patch.object(folderhold, "at_work", lambda *a: busy[0] if busy else None):
                self.rings()
                self.assertEqual((self.resumed, len(self.waits()), self.windows.waker), ([], 1, None))
            self.ccx("stop", "--all")
            self.ccx("stop", "--lift", "--yes")

    def test_a_tool_that_would_go_on_for_money_waits_for_its_reset(self):
        """Also where the person agreed to that money: with nobody there it is not spent."""
        for said in "", "claude=ok":
            with self.subTest(said):
                self.ccx("config", "set", "quota.paid_overflow", said)
                rid, _ = self.stopped()
                claude_quota(0.95, resets_in_h=30, window="seven_day", minutes=10080, age_min=0, paid=True)
                self.rings()
                self.assertEqual((self.resumed, len(self.waits()), self.windows.waker), ([], 1, None))
                self.assertNotIn(overflow.ALONE, os.environ)
                claude_quota(0.95, resets_in_h=-0.01, window="seven_day", minutes=10080, age_min=0, paid=True)
                self.rings()
                self.assertEqual((len(self.resumed), self.waits()), (1, {}))
                self.resumed.clear()

    def test_so_it_does_when_only_the_new_run_finds_out(self):
        """It reads the quota anew before it starts; the last reading may be hours old."""
        rid, _ = self.stopped()
        f = self.p.state / "go-on.json"
        got = json.loads(f.read_text(encoding="utf-8"))
        got["runs"][rid]["idle"] = standby.TRIES - 1        # that is no try which got nowhere
        f.write_text(json.dumps(got), encoding="utf-8")
        real = self.detach

        def reads_it_anew(*a, **k):
            claude_quota(0.95, resets_in_h=30, window="seven_day", minutes=10080, age_min=0, paid=True)
            return real(*a, **k)
        with mock.patch.object(common, "detach", reads_it_anew):
            self.rings()
        self.assertEqual((len(self.resumed), len(self.waits()), self.last()["run_id"]), (1, 1, rid))
        self.assertGreater(self.waits()[rid]["at"], time.time() + go_on.AGAIN_S - 60)
        claude_quota(0.95, resets_in_h=-0.01, window="seven_day", minutes=10080, age_min=0, paid=True)
        self.rings()
        self.assertEqual((len(self.resumed), self.waits(), self.last()["resumed_from"]), (2, {}, rid))

    def test_the_alarm_knows_the_modules_of_its_own_ccx_folder(self):
        """Which are billed per token, say: also where CCX_HUB was set in one window only."""
        put(self.hub / "modules")
        self.ccx("config", "set", "modules.on", "demo")
        code = ("import runpy, sys\nsys.argv = ['x', sys.argv[1]]\ntry:\n    runpy.run_path(%r, run_name='__main__')\n"
                "except SystemExit:\n    pass\nfrom ccx import config\nprint([*config.MODULES])" % go_on.__file__)
        env = {k: v for k, v in os.environ.items() if k != "CCX_HUB"}
        got = subprocess.run([sys.executable, "-c", code, str(self.hub)], env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(got.stdout.strip(), "['demo']", got.stderr)

    def test_a_stop_on_the_page_calls_it_off(self):
        for n, which in enumerate(("job", "project", "all")):
            with self.subTest(which):
                rid, _ = self.stopped()
                self.assertEqual(list(self.waits()), [rid])
                api = Api(self.p)
                [row] = [j for j in api.call("look", {"trial": True}, Caller("person"))["data"]["jobs"] if j["id"] == rid]
                what = {"job": rid, "project": row["project"], "all": True}[which]
                ask = {"trial": True, which: what, "request_id": f"s{n}"}
                for _ in range(2):                          # the same request again says the same
                    self.assertEqual(api.call("stop", ask, Caller("person"))["data"], {"stopped": [rid], "stopping": [], "failed": []})
                self.assertEqual((self.waits(), stop.dispatch_mark(self.p).exists()), ({}, False))
                self.rings()
                self.assertEqual(self.resumed, [])

    def test_a_stop_on_the_page_reaches_what_goes_on_right_now(self):
        rid, _ = self.stopped()
        said = []

        def starting(args, log, env):
            run = self.p.runs / env["CCX_RUN_ID"]
            run.mkdir(exist_ok=True)
            said.append((run.name, Api(self.p).call("stop", {"trial": True, "job": rid, "request_id": "s"}, Caller("person"))["data"]))
            return Ended()
        with mock.patch.object(common, "detach", starting):
            self.rings()
        [(new, got)] = said
        self.assertEqual(got["stopped"], [])                # it has no record yet: nobody can say that it stopped
        self.assertTrue(got["stopping"] == [rid] or got["failed"][0]["yourself"] == f"ccx stop {new}", got)

    def test_a_stop_sent_again_is_about_the_wait_of_then(self):
        rid, _ = self.stopped()
        ask = {"trial": True, "all": True, "request_id": "s"}
        api = Api(self.p)
        self.assertEqual(api.call("stop", ask, Caller("person"))["data"]["stopped"], [rid])
        later, _ = self.stopped()
        self.assertEqual(api.call("stop", ask, Caller("person"))["data"]["stopped"], [rid])
        self.assertEqual(list(self.waits()), [later])

    def test_stopped_or_judged_while_the_files_are_compared(self):
        real = standby._changed
        for argv, busy in ((("stop",), False), (("verify", "--ok", "1"), False), (("verify", "--ok", "1"), True)):
            rid, _ = self.stopped()
            said, n = [], []

            def slow(*a):
                n.append(1)
                if len(n) == 2:                                 # right before the start
                    said.append(self.ccx(argv[0], rid, *argv[1:]))
                return real(*a)
            with self.subTest(argv, busy=busy), mock.patch.object(standby, "_changed", slow), \
                    mock.patch.object(waitlist, "settled", (lambda *a, **k: None) if busy else waitlist.settled):
                self.rings()
                self.assertEqual((said[0][0], self.resumed, self.waits(), self.windows.none()), (0, [], {}, True))

    def test_what_is_wrong_with_one_does_not_hold_up_the_others(self):
        for of_a_cut in (False, True):
            self.ccx("config", "set", "run.go_on", "false")
            self.ccx("config", "set", "run.go_on", "true")
            bad, real, self.resumed = self.cut() if of_a_cut else self.stopped()[0], standby._not_any_more, []
            f = self.p.state / "go-on.json"
            kept = json.loads(f.read_text(encoding="utf-8"))["runs"]
            good, _ = self.stopped()
            got = json.loads(f.read_text(encoding="utf-8"))
            got["runs"] = {**kept, **got["runs"]}
            f.write_text(json.dumps(got), encoding="utf-8")

            def look(p, cfg, rec, *a):
                if rec["run_id"] == bad:
                    raise PermissionError("locked")
                return real(p, cfg, rec, *a)
            with self.subTest(cut=of_a_cut), mock.patch.object(standby, "_not_any_more", look), self.boots():
                for n in (1, 2, 3):
                    for rid in self.waits():
                        self.wait_for(rid, time.time() - 60)
                    go_on.main(str(self.hub))
                    self.assertEqual([a[1] for a in self.resumed], [good])
                    self.assertEqual({r: e["errors"] for r, e in self.waits().items()}, {bad: n} if n < 3 else {})
                self.assertTrue(self.windows.none())
                self.assertIn("ccx failed at it", self.rec(bad)["go_on"]["why"])
            (self.p.state / "go-on-error.txt").unlink()

    def test_ccx_failing_leaves_what_is_at_work_and_what_is_not_due_alone(self):
        waits, _ = self.stopped()
        at = self.waits()[waits]["at"]
        works, _ = self.stopped()
        ledger.write_record(self.p.runs / works, {**self.rec(works), "state": "running"})
        self.wait_for(works, None)
        with mock.patch.object(go_on, "go", mock.Mock(side_effect=RuntimeError("broken"))):
            for _ in range(3):
                go_on.main(str(self.hub))
        self.assertEqual((self.waits()[waits]["at"], self.waits()[works]), (at, {"at": None, "idle": 0}))
        self.assertEqual((self.windows.entry["at"], self.windows.waker["at"]), (None, at))

    def test_a_record_that_cannot_be_read_for_a_moment_keeps_its_time(self):
        rid, _ = self.stopped()
        real, at = ledger.load_run, time.time() + 600           # sooner than ccx would look again
        no = mock.patch.object(ledger, "load_run", mock.Mock(side_effect=PermissionError("in use")))
        for kept in (at, None):
            self.wait_for(rid, kept)
            with self.subTest(kept), no:
                go_on.go(self.p)
                error = self.p.state / "go-on-error.txt"
                self.assertEqual(error.exists(), kept is None, "before its time it is not even looked at")
                standby.stumbled(self.p, time.time() + go_on.AGAIN_S, [rid] if kept else [])
            self.assertEqual((self.waits()[rid]["at"], self.waits()[rid].get("quiet")), (kept, None))
        self.assertIn("PermissionError", error.read_text(encoding="utf-8"))
        self.assertEqual(self.resumed, [])
        with no:
            standby.stumbled(self.p, time.time() + go_on.AGAIN_S, [rid])
        self.assertNotIn(rid, self.waits(), "the third time")
        self.assertIs(ledger.load_run, real)

    def test_a_stop_while_the_run_is_being_closed_holds(self):
        """It has ended, and ccx has not yet written down that it goes on."""
        real = standby.Watch._settle
        for argv, listed in ((("stop", "RUN"), True), (("stop", "RUN"), False), (("stop", "RUN", "--abandon"), False),
                             (("verify", "RUN", "--ok", "1"), True), (("verify", "RUN", "--dismiss"), True), (("stop", "--all"), True)):
            said = []

            def settle(watch, rec, cfg):
                if not listed:                                  # switched on only while it worked
                    waitlist.clear(self.p)
                said.append(self.ccx(*(rec["run_id"] if x == "RUN" else x for x in argv)))
                real(watch, rec, cfg)
            with self.subTest(argv, listed=listed), mock.patch.object(standby.Watch, "_settle", settle):
                rid, got = self.stopped()
                self.assertEqual((said[0][0], self.waits(), self.windows.none()), (0 if listed else 2, {}, True))
                self.assertIn("called off", got["go_on"])

    def test_a_stop_says_both_that_it_was_over_and_what_it_had_started(self):      # #2037
        rid, _ = self.stopped()
        with mock.patch("ccx.runners.still_at_work", return_value=([(77, "node", "")], True)):
            code, said = self.ccx("stop", rid)
        self.assertEqual((code, said["stopped"], self.waits()), (2, False, {}))
        self.assertIn("It will not go on by itself any more. The sub-agent has ended, but 1 program(s)", said["why"])
        rid, _ = self.stopped()
        with mock.patch("ccx.runners.still_at_work", return_value=([(77, "node", "")], True)), \
                mock.patch("ccx.stop.not_by_itself", return_value={rid: {"new": "r-2"}}):
            _, said = self.ccx("stop", rid)
        self.assertIn("right now: ccx stop r-2. The sub-agent has ended", said["why"])

    def test_what_cannot_be_looked_up_when_it_ends_is_said_and_not_kept(self):
        real = standby.Watch._settle

        def settle(watch, rec, cfg):
            with mock.patch.object(ledger, "read_verdicts", mock.Mock(side_effect=PermissionError("in use"))):
                real(watch, rec, cfg)
        with mock.patch.object(standby.Watch, "_settle", settle):
            _, got = self.stopped()
        self.assertIn("in use", got["go_on"])
        self.assertEqual((self.waits(), self.windows.none()), ({}, True))

    def test_stopped_while_the_limit_hit_does_not_wait(self):
        real = standby.Watch._settle

        def settle(watch, rec, cfg):
            (self.p.runs / rec["run_id"] / "stop.request").write_text("{}", encoding="utf-8")
            real(watch, rec, cfg)
        with mock.patch.object(standby.Watch, "_settle", settle):
            _, got = self.stopped()
        self.assertIn("it was called off", got["go_on"])
        self.assertTrue(self.windows.none())

    def test_called_off_before_its_record_says_when(self):
        rid, _ = self.stopped()
        waitlist.clear(self.p, rid)
        said = {"at": time.time() + HOUR}
        waitlist.put(self.p, rid, said)
        self.assertEqual((said["at"], self.rec(rid)["go_on"]["why"]), (None, "it was called off"))

    def test_a_list_that_cannot_be_read_is_not_taken_for_an_empty_one(self):
        rid, _ = self.stopped()
        with mock.patch.object(waitlist.time, "sleep"), \
                mock.patch.object(waitlist.json, "loads", mock.Mock(side_effect=PermissionError("in use"))):
            self.assertRaises(PermissionError, waitlist.read, self.p)
        self.assertIn(rid, self.waits())

    def test_a_start_that_fails_is_not_taken_for_a_run(self):
        rid, _ = self.stopped()
        with mock.patch.object(common, "detach", mock.Mock(side_effect=OSError("no"))):
            self.wait_for(rid, time.time() - 60)
            go_on.main(str(self.hub))
        self.assertEqual(self.waits()[rid]["errors"], 1)
        self.assertEqual(self.ccx("stop", rid)[1]["stopped"], True)

    def test_two_folders_of_one_repository_go_on_one_after_the_other(self):
        at_work, most = [], []

        class Works:
            def __init__(self, new):
                at_work.append(new)
                most.append(len(at_work))
                self.new, self.left = new, 2

            def poll(self):
                self.left -= 1
                if not self.left:
                    at_work.remove(self.new)
                return None if self.left else 0
        (self.work / "sub").mkdir()
        for cwd in (".", "sub"):
            self.stopped("--cwd", str(self.work / cwd))
        with mock.patch.object(common, "detach", lambda a, log, env: Works(env["CCX_RUN_ID"])):
            self.rings()
        self.assertEqual(most, [1, 1])

    def test_a_run_over_before_ccx_looked_a_second_time_is_on_the_list_too(self):
        """Its record is written between two looks, and it is over before the second: a fast computer, a short run."""
        real, before = standby.Watch._begin, []

        def begin(watch):
            before.append(watch.beat.record)
            over = watch.over.wait
            watch.over.wait = lambda t: over(60)
            real(watch)
        with mock.patch.object(standby.Watch, "_begin", begin):
            self.stopped()
        self.assertEqual((before, self.windows.puts.count((None, False))), ([None], 2), "as it worked, and as it stopped")

    def test_a_drive_that_is_not_there_yet_is_waited_for(self):
        rid, _ = self.stopped()
        rec = self.rec(rid)
        ledger.write_record(self.p.runs / rid, {**rec, "cwd": str(Path("/not there").resolve() / "x")})
        real = os.path.exists
        with mock.patch.object(standby.os.path, "exists", lambda f: str(f) != Path("/").resolve().anchor and real(f)):
            self.rings()
        self.assertEqual((self.resumed, [*self.waits()]), ([], [rid]))
        self.rings()
        self.assertEqual(self.waits(), {}, "the drive is there, the folder is not")
        self.assertIn("is not there", self.rec(rid)["go_on"]["why"])

    def test_a_limit_that_is_back_too_late_for_an_alarm_is_said_at_once(self):
        with mock.patch.dict(os.environ, FAKE_RESETS=str(int(time.time() + 9 * 86400))):
            _, got = self.stopped()
        self.assertIn("more than a week", got["go_on"])
        self.assertTrue(self.windows.none())

    def test_work_that_may_be_reviewed_for_money_does_not_go_on(self):
        rid, _ = self.stopped()
        rec, cfg = {**self.rec(rid), "review_mode": "auto"}, standby.load_config(self.p)
        self.assertIsNone(standby.paid(rec, cfg), "as shipped nothing is")
        self.assertIn("dsh", standby.paid({**rec, "reviewer": "dsh:x:high"}, cfg))
        cfg["review"] = {**cfg["review"], "also": ["dsh:x:high"]}
        self.assertIn("dsh", standby.paid(rec, cfg))
        self.assertIsNone(standby.paid({**rec, "review_mode": "off"}, cfg))

    def test_a_verdict_of_something_else_asks_windows_nothing(self):
        """It may be under the queue's lock, which others take over after ten seconds."""
        self.stopped()
        other = self.cut(label="q:t1")
        self.stopped()
        self.mains = False                                      # the alarm would be set anew
        with mock.patch.object(alarm, "put", mock.Mock(side_effect=AssertionError)):
            self.ccx("verify", other, "--ok", "1")

    def test_nobody_loses_what_somebody_else_writes_in_the_record(self):
        rid, _ = self.stopped()
        with ledger.verdict_lock(self.p, rid):                  # `ccx verify` is at it
            rec = self.rec(rid)
            t = threading.Thread(target=waitlist.tell, args=(self.p, rid, "why"))
            t.start()
            t.join(0.3)
            ledger.write_record(self.p.runs / rid, {**rec, "verdict": {"ok": True}})
        t.join()
        self.assertEqual((self.rec(rid)["verdict"]["ok"], self.rec(rid)["go_on"]["why"]), (True, "why"))

    def test_a_stop_while_it_starts_says_which_run_to_stop(self):
        rid, _ = self.stopped()
        said = []

        def starting(args, log, env):
            said.append((env["CCX_RUN_ID"], *self.ccx("stop", rid)))
            return Ended()
        with mock.patch.object(common, "detach", starting):
            self.rings()
        new, rc, got = said[0]
        self.assertEqual((rc, got["stopped"]), (2, False))
        self.assertIn(f"ccx stop {new}", got["why"])

        def fails(args, log, env):                              # it has started, and ccx fails right after
            standby.stumbled(self.p, time.time() + go_on.AGAIN_S)
            return starting(args, log, env)
        rid, _ = self.stopped()
        with mock.patch.object(common, "detach", fails):
            self.rings()
        self.assertIn(f"ccx stop {said[1][0]}", said[1][2]["why"])

    def test_the_conversation_that_gave_the_work_hears_of_the_end(self):
        with mock.patch.dict(os.environ, CCX_LEAD_SESSION="the-lead"):
            self.stopped()
        told = []
        with mock.patch.object(wake, "notify", lambda p, cfg, rid, line, lead, session, cwd: told.append((lead, session, cwd))):
            self.rings()
        self.assertEqual(told, [("codex", "the-lead", self.last()["cwd"])])

    # ------------------------------------------------------------ the folder
    def test_the_folder_must_be_as_the_run_left_it(self):
        """By what is in the files, not by their times: a file put back, deleted, or changed with its old time."""
        def back(f):
            f.write_text("x = 1\n", encoding="utf-8")

        def quietly(f):
            f.write_text("x = 3\n", encoding="utf-8")
        for name, does in (("put back", back), ("deleted", Path.unlink), ("changed", quietly)):
            for f in (self.work / "a.py", self.work / "new.py"):
                with self.subTest(name, file=f.name):
                    back(self.work / "a.py")
                    left = "x = 2\n"
                    f.write_text(left, encoding="utf-8")
                    rid, _ = self.stopped()
                    self.old(f)
                    self.assertIsNone(standby._changed(self.p, rid, self.work, time.time() - 60))
                    does(f)
                    if f.exists():
                        self.old(f)
                    self.assertTrue(standby._changed(self.p, rid, self.work, time.time() - 60))
                    self.ccx("stop", rid)
                    f.unlink(missing_ok=True)

    def test_a_new_file_too_long_to_compare_is_told_by_its_time(self):
        (self.work / "big.bin").write_bytes(b"x" * 99)
        with mock.patch("ccx.untracked.MARK_HASH_TOTAL", 50):
            rid, _ = self.stopped()
            self.old(self.work / "big.bin")
            self.assertIsNone(standby._changed(self.p, rid, self.work, time.time() - 60))
            (self.work / "big.bin").write_bytes(b"y" * 99)
            self.assertEqual(standby._changed(self.p, rid, self.work, time.time() - 60), "big.bin was changed")

    def test_after_a_power_cut_the_times_tell(self):
        rid = self.cut()
        (self.p.runs / rid / "undo.json").unlink(missing_ok=True)
        self.assertIsNone(standby._changed(self.p, rid, self.work, time.time() - HOUR))
        self.git("checkout", "--", "a.py")
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")            # as in git, and yet somebody wrote it
        self.assertEqual(standby._changed(self.p, rid, self.work, time.time() - HOUR), "a.py was changed")
        (self.work / "a.py").unlink()
        self.assertIn("deleted in", standby._changed(self.p, rid, self.work, time.time() - HOUR))

    # ------------------------------------------------------------ when something fails
    def test_ccx_failing_at_it_does_not_go_on_for_ever(self):
        first, _ = self.stopped()
        self.wait_for(first, time.time() - 60)
        later, _ = self.stopped()
        at = self.waits()[later]["at"]
        with mock.patch.object(go_on, "go", mock.Mock(side_effect=RuntimeError("broken"))):
            for n in (1, 2):
                go_on.main(str(self.hub))
                self.assertAlmostEqual(self.waits()[first]["at"], time.time() + go_on.AGAIN_S, delta=30)
                self.assertEqual((self.waits()[later]["at"], self.waits()[first]["errors"]), (at, n), "the other one keeps its time")
                self.wait_for(first, time.time() - 60)
            go_on.main(str(self.hub))
        self.assertEqual(list(self.waits()), [later])
        self.assertIn("ccx failed at it 3 times", self.rec(first)["go_on"]["why"])

    def test_a_list_that_cannot_be_written_does_not_keep_a_stop_from_stopping(self):
        rid, _ = self.stopped()
        self.stopped()
        with mock.patch.object(waitlist, "atomic_json", mock.Mock(side_effect=OSError("disk full"))):
            rc, got = self.ccx("stop", rid)
        self.assertEqual(rc, 2)
        self.assertIn("disk full", got["go_on"])
        with mock.patch.object(waitlist, "lock", mock.Mock(side_effect=oslock.Busy("at work"))):
            rc, got = self.ccx("stop", "--all")
        self.assertEqual((rc, stop.dispatch_mark(self.p).exists()), (2, True))
        self.rings()
        self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True))

    def test_closed_by_somebody_else_its_record_stands(self):
        """`ccx stop --abandon`, or a sweep, closed it while its own ccx was at work."""
        rid, _ = self.stopped()
        rec = self.rec(rid)
        (self.p.runs / rid / "final.lock").write_text(json.dumps({"by": "stop", "pid": 1}), encoding="utf-8")
        now = {k: v for k, v in rec.items() if k != "go_on"} | {"state": "abandoned", "kind": "abandoned"}
        ledger.write_record(self.p.runs / rid, now)
        watch = standby.Watch(self.p, mock.Mock(record=dict(rec)))
        watch.end()
        self.assertEqual((self.rec(rid), self.waits(), self.windows.none()), (now, {}, True))

    def test_switched_while_a_run_works(self):
        rid, _ = self.stopped()
        beat = mock.Mock(record=self.rec(rid))
        self.ccx("config", "set", "run.go_on", "false")
        watch = standby.Watch(self.p, beat)
        self.ccx("config", "set", "run.go_on", "true")
        other, _ = self.stopped()
        watch.end()
        self.assertEqual({*self.waits()}, {rid, other}, "on by then: it waits as well, and the other one still does")
        watch = standby.Watch(self.p, beat)
        self.ccx("config", "set", "run.go_on", "false")
        self.ccx("config", "set", "run.go_on", "true")
        watch.end()
        self.assertEqual([*self.waits()], [rid], "off and on again: as it is when it ends")
        watch = standby.Watch(self.p, beat)
        self.ccx("config", "set", "run.go_on", "false")
        watch.end()
        self.assertEqual((self.waits(), self.windows.none()), ({}, True))

    def test_a_run_whose_ccx_ended_before_it_could_say_so_gets_its_time(self):
        rid, _ = self.stopped()
        self.wait_for(rid, None)
        go_on.main(str(self.hub))
        self.assertEqual(self.waits()[rid]["at"], int(os.environ["FAKE_RESETS"]) + standby.MARGIN_S)
        self.assertEqual(self.windows.waker["at"], self.waits()[rid]["at"])

    # ------------------------------------------------------------ the switch
    def test_off_as_shipped_and_off_removes_the_alarm_at_once(self):
        self.stopped()
        self.assertIsNotNone(self.windows.entry)
        self.ccx("config", "set", "run.go_on", "false")
        self.assertEqual((self.windows.entry, self.waits()), (None, {}))
        n = len(self.windows.puts)
        _, got = self.stopped()
        self.assertEqual((len(self.windows.puts), "go_on" in got), (n, False))
        (self.p.state / "settings.toml").unlink(missing_ok=True)
        self.assertFalse(standby.on(self.p, standby.load_config(self.p)))

    def test_uninstall_and_doctor_know_the_alarm(self):
        self.assertEqual(doctor.go_on_row(self.p)[0], "ok")
        self.stopped()
        self.assertIn(alarm.name(self.hub), doctor.go_on_row(self.p)[1])
        self.windows.entry = None                       # somebody deleted it
        self.assertEqual(doctor.go_on_row(self.p)[0], "WARN")
        self.assertTrue(any("alarm" in a for a in sync.uninstall(self.p, apply=True).actions))
        self.assertFalse(waitlist.left(self.p))

    def test_a_trial_hub_registers_nothing(self):
        with mock.patch.object(standby, "trial_hub", lambda p: True):
            self.stopped()
        self.assertEqual(self.windows.puts, [])

    # ------------------------------------------------------------ the computer went down
    def cut(self, **more):
        """A run the power cut ended two hours ago; the computer is up again since one."""
        return self.went_down(self.stopped(status="done")[0], **more)

    def went_down(self, rid, **more):
        rec = {**self.rec(rid), "state": "finished", "kind": "interrupted", "ok": False, "result": None, **more}
        rec.pop("verdict", None)
        ledger.write_record(self.p.runs / rid, rec)
        with contextlib.suppress(FileNotFoundError):
            (self.p.runs / rid / "final.lock").unlink()
        (self.p.runs / rid / "final.lock").write_text("{}", encoding="utf-8")
        (self.p.runs / rid / "beat").write_text("x", encoding="utf-8")
        self.old(self.p.runs / rid / "beat", self.work, *[f for f in self.work.glob("*") if f.is_file()])
        (self.p.state / "go-on.json").write_text(json.dumps({"fmt": 1, "runs": {rid: {"at": None, "idle": 0}},
                                                             "set": {"at": None, "wake": True, "made": 0}}), encoding="utf-8")
        return rid

    def test_after_a_power_cut_the_run_goes_on_at_sign_in(self):
        rid = self.cut()
        with self.boots():
            go_on.main(str(self.hub))
        new = self.last()
        self.assertEqual((new["resumed_from"], new["went_on"]["why"], new["ok"]), (rid, "restart", True))
        self.assertIsNone(self.windows.entry)

    def test_it_goes_on_although_the_computer_went_down_once_more_before(self):
        rid = self.cut()
        self.mains = False
        with self.boots():
            go_on.main(str(self.hub))
        self.assertEqual((self.resumed, len(self.waits())), ([], 1))
        self.wait_for(rid, time.time() - 5)
        self.mains = True
        with self.boots(up=-60):                                # after its record was closed
            go_on.main(str(self.hub))
        self.assertEqual(self.last()["resumed_from"], rid)

    def test_a_run_whose_window_was_closed_does_not_come_back(self):
        rid = self.cut()
        with self.boots(up=30 * HOUR):                          # the computer was up all the time
            go_on.main(str(self.hub))
        self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True))
        self.assertNotIn("go_on", self.rec(rid))

    def test_a_run_that_takes_the_computer_down_each_time_is_given_up(self):
        rid = self.cut()
        with mock.patch.object(common, "detach", lambda *a: mock.Mock(poll=lambda: None)), self.boots(), \
                mock.patch.object(go_on, "time", mock.Mock(wraps=time, **{"sleep.side_effect": KeyboardInterrupt})):
            for n in (1, 2, 3):
                with self.assertRaises(KeyboardInterrupt):      # the power goes just after it started
                    go_on.main(str(self.hub))
                self.assertEqual(self.waits()[rid]["idle"], n)
            go_on.main(str(self.hub))
        self.assertIn("got nowhere", self.rec(rid)["go_on"]["why"])
        self.assertEqual(self.waits(), {})

    def test_work_that_only_waits_for_its_review_is_done(self):
        """[review] late (ccx/latereview.py): its reviewer is at a limit, not the work. Also when the power went just then."""
        self.ccx("config", "set", "review.late", "true")
        with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="done", FAKE_STATUS_CODEX="quota", FAKE_WRITE="b.py=b = 1",
                             CCX_NO_LATE_REVIEW="1"):
            got = self.ccx("run", "--from", "user", "--to", "claude", "--mode", "write", "--review", "on", "--no-worktree", "add b.py")[1]
            rec = self.rec(got["run_id"])
            self.assertTrue(owed.is_owed(rec), rec["review"])
            self.assertEqual((self.waits(), self.windows.none(), rec.get("go_on")), ({}, True, None))
            as_it_ended = {k: rec.get(k) for k in ("state", "kind", "ok", "result")}
            for what, again in (as_it_ended, []), ({"review": None}, [1]):          # the second: cut off before its review
                self.went_down(rec["run_id"], **what)
                with self.subTest(what), self.boots():
                    go_on.main(str(self.hub))
                    self.assertEqual((self.waits(), self.windows.none(), [1 for _ in self.resumed]), ({}, True, again))

    def test_a_review_that_comes_later_waits_for_the_run_that_goes_on_with_the_work(self):
        self.ccx("config", "set", "review.late", "true")
        with mock.patch.dict(os.environ, FAKE_WRITE="b.py=b = 1", CCX_NO_LATE_REVIEW="1"):
            with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="done", FAKE_STATUS_CODEX="quota"):
                first = self.ccx("run", "--from", "user", "--to", "claude", "--mode", "write", "--review", "on", "--no-worktree",
                                 "add b.py")[1]["run_id"]
            with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="quota"):
                then = self.ccx("resume", first, "and c.py")[1]["run_id"]
            self.assertEqual(set(self.waits()), {then})
            with mock.patch.object(waitlist, "listed", lambda p: {then: {"at": None}}):          # its window was closed
                with mock.patch.object(standby, "cut_at", lambda d: 1.0), self.assertRaises(latereview.NotNow):    # the power
                    latereview._said_there(self.p, self.rec(then))
                self.assertNotIn("took this work on", str(self.ccx("owed", "--run", first)[1]["reviewed"][0]))
            self.assertIn(f"run {then} took this work on", self.ccx("owed", "--run", first)[1]["reviewed"][0]["why"])
            self.assertTrue(owed.is_owed(self.rec(first)))
            self.rings()
            self.assertEqual(self.last()["resumed_from"], then)
            self.assertIn(f"run {self.last()['run_id']} went on with this work", self.ccx("owed", "--run", first)[1]["reviewed"][0]["why"])

    def test_its_review_goes_by_the_task_and_not_by_the_words_that_started_it_again(self):
        def reviewed():
            return {r["run_id"] for r in map(self.rec, os.listdir(self.p.runs)) if str(r.get("label")).startswith("review:")}
        for starts_over, unread in (False, False), (True, False), (False, True):
            with self.subTest(starts_over=starts_over, unread=unread):
                rid, _ = self.stopped("--review", "on")
                with mock.patch.dict(os.environ, FAKE_STATUS_CLAUDE="quota"):
                    more = self.ccx("resume", rid, "and name it exactly c.py")[1]["run_id"]
                self.assertEqual(set(self.waits()), {more})
                self.rings("quota")                             # once in vain: those words are ccx's as well
                (more,) = self.waits()
                if starts_over:
                    ledger.write_record(self.p.runs / more, {**self.rec(more), "session_id": None})
                if unread:
                    (self.p.runs / rid / "brief.md").unlink()
                before = reviewed()
                with mock.patch.dict(os.environ, FAKE_WRITE=f"b.py=b = {len(before)}"):
                    self.rings()
                (its,) = reviewed() - before
                said = (self.p.runs / its / "brief.md").read_text(encoding="utf-8").split("## The task it was given")[1]
                self.assertEqual("add b.py" in said, not unread, said[:900])
                self.assertEqual(("and name it exactly c.py" in said, "Go on with this task" in said, "cannot be read" in said),
                                 (True, False, unread))

    def test_a_fix_round_after_it_is_reviewed_against_the_same_task(self):
        from ccx.delegate import fix_request
        from ccx.request import Request
        from ccx.review_task import find_task
        req = Request(to="claude", brief="Go on with this task ...", whole_task="add b.py\n\nAsked after that:\nc.py")
        fix = fix_request(req, {"run_id": "r1", "review": {"issues": ["[must] x"]}})
        self.assertEqual(find_task(self.p, fix), (req.whole_task, None))

    def test_what_waits_for_an_answer_or_a_yes_is_not_touched(self):
        """A piece of a queue has the queue's own states; ccx's own runs and those billed per token do not come back either."""
        for more in ({"label": "q:t1"}, {"label": "review:x"}, {"parent_run": "x"}, {"provider": "deepseek"}, {"to": "dsh"},
                     {"attempts": [{"agent": "dsh"}, {"agent": "claude"}]},
                     {"ephemeral": True}, {"pipeline": "w-1"}):
            self.cut(**more)
            with self.subTest(more), self.boots():
                go_on.main(str(self.hub))
                self.assertEqual((self.resumed, self.waits(), self.windows.none()), ([], {}, True))

    def test_one_folder_one_run_at_a_time(self):
        self.cut()
        with self.boots(), mock.patch.object(go_on, "_not_now", lambda *_: "somebody is at work there"):
            go_on.main(str(self.hub))
        self.assertEqual((self.resumed, len(self.waits())), ([], 1))
        self.assertAlmostEqual(self.windows.entry["at"], time.time() + go_on.AGAIN_S, delta=30)


@pytest.mark.parametrize("beat, closed, up, down, cut", [
    (120, 50, 60, 900, 60),             # a power cut: no shutdown since the last sign of life
    (120, 50, 60, 119, 119),            # Windows Update restarted it
    (120, 50, 900, 119, 119),           # shut down and started with fast startup: its clock went on
    (120, 50, 900, 800, None),          # it was up all the time: the window was closed
    (300, 50, 60, 100, None),           # its window was closed, and later the computer was shut down
    (120, 110, 60, 900, None),          # closed before the computer went down
    (None, 50, 60, 900, None)])         # no sign of life at all
def test_when_the_computer_went_down(tmp_path, beat, closed, up, down, cut):
    now = time.time()
    for name, ago in (("beat", beat), ("final.lock", closed)):
        if ago:
            (tmp_path / name).write_text("", encoding="utf-8")
            os.utime(tmp_path / name, (now - ago * 60,) * 2)
    with mock.patch.multiple(standby, clock_base=lambda: now - up * 60, _last_shutdown=lambda: now - down * 60):
        got = standby.cut_at(tmp_path)
    assert got == (None if cut is None else now - cut * 60)


def test_the_first_limit_that_is_back_counts():
    now = time.time()
    rec = {"kind": "quota", "ts": now - 60, "quota_stop": {"resets_at": now + 5 * HOUR}, "quota_no_switch": {"resets_at": now + HOUR}}
    assert standby.back_at(rec)[0] == now + HOUR + standby.MARGIN_S
    assert standby.back_at({**rec, "quota_no_switch": {"resets_at": now + 9 * HOUR}})[0] == now + 5 * HOUR + standby.MARGIN_S
    rec["quota_stop"]["resets_at"] = now - HOUR                     # over before it began: no time at all
    assert standby.back_at(rec)[0] == now + HOUR + standby.MARGIN_S
    assert standby.back_at({**rec, "quota_no_switch": {}})[0] is None


def test_a_folder_without_git_is_looked_through(tmp_path):
    (tmp_path / "a.txt").write_text("", encoding="utf-8")
    assert standby.touched(tmp_path, time.time() - 100) == "a.txt was changed"
    (tmp_path / "a.txt").unlink()
    assert standby.touched(tmp_path, time.time() - 100) == f"something was created or deleted in {tmp_path.name}"
    assert standby.touched(tmp_path, time.time() + 100) is None


def test_the_entry_says_what_windows_has_to_do():
    now = 1_800_000_000.0
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}

    def read(at, wake=False):
        text = alarm.entry(["C:\\a & b\\pythonw.exe", "C:\\x y\\go_on.py", "D:\\hub"], "PC\\A & B", at, wake, now)
        return ElementTree.fromstring(text.split("?>", 1)[1])
    task = read(now + 7200, True)
    assert task.findtext(".//t:TimeTrigger/t:StartBoundary", None, ns) == "2027-01-15T10:00:00Z"
    assert task.find(".//t:LogonTrigger", ns) is None and task.findtext(".//t:Principal/t:UserId", None, ns) == "PC\\A & B"
    assert task.findtext(".//t:WakeToRun", None, ns) == "true" and task.findtext(".//t:RunLevel", None, ns) == "LeastPrivilege"
    assert task.findtext(".//t:Arguments", None, ns) == '"C:\\x y\\go_on.py" D:\\hub'
    assert read(now - 50, True).findtext(".//t:StartBoundary", None, ns) == "2027-01-15T08:01:00Z", "never in the past"
    for at in (None, now + 50):
        task = read(at)
        assert task.findtext(".//t:LogonTrigger/t:UserId", None, ns) == "PC\\A & B"
        assert (task.find(".//t:TimeTrigger", ns) is None) == (at is None)
        assert task.findtext(".//t:WakeToRun", None, ns) == "false"


def test_nothing_of_it_reaches_what_a_run_starts(monkeypatch):
    from ccx.runners import without_launcher_vars
    monkeypatch.setenv(unattended.WENT_ON, json.dumps({"at": 1, "why": "quota", "n": 1}))
    assert unattended.WENT_ON not in without_launcher_vars(os.environ)
    assert unattended.came() == {"went_on": {"at": 1, "why": "quota", "n": 1}} and unattended.came() == {}


def test_kept_awake_while_it_works(monkeypatch):
    until, seen = threading.Event(), []

    class Holder:
        def __init__(self, argv, **_):
            seen.append(argv)

        def terminate(self):
            seen.append("let go")

        def wait(self):
            pass
    if os.name != "nt":
        monkeypatch.setattr(awake.sys, "platform", "darwin")
        monkeypatch.setattr(awake.subprocess, "Popen", Holder)
    t = threading.Thread(target=awake.keep, args=(until,))
    t.start()
    until.wait(0.2)
    assert t.is_alive()
    until.set()
    t.join(10)
    assert not t.is_alive()
    assert os.name == "nt" or (seen[0][:3] == ["/usr/bin/caffeinate", "-s", "-w"] and seen[1] == "let go")


@unittest.skipUnless(os.name == "nt", "Windows")
def test_windows_answers():
    assert 0 < standby._last_shutdown() < time.time()
    assert awake.on_mains() in (True, False)
    assert "\\" in alarm._user()
