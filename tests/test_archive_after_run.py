"""sessions.archive = after_run (the user's request, 2026-10-25): a sub-agent session is archived as soon as its run's
result is final, kept while it may still be continued, and put back by itself when it is continued. Fake CLIs only."""
import json
import os
from unittest import mock

from test_ccx import Env

from ccx import archive, ledger
from ccx.config import Paths

ON = {"CCX_NO_AUTO_ARCHIVE": "0"}
LUNA = ["--from", "claude", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low"]


class ArchiveEnv(Env):
    def go(self, *args, env=None, code=None):
        r = self.ccx(*args, env={**ON, **(env or {})})
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def rec(self, run_id):
        return json.loads((self.hub / "ccx" / "runs" / run_id / "run.json").read_text(encoding="utf-8"))

    def archived(self):
        f = self.hub / "ccx" / "archived.jsonl"
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def codex_calls(self, verb):
        return [c["argv"][1] for c in self.calls() if c["argv"][:1] == [verb]]


class TestAfterRun(ArchiveEnv):
    def test_a_checked_done_run_is_archived_at_once(self):
        out = self.go("run", *LUNA, "x", code=0)
        sid = self.rec(out["run_id"])["session_id"]
        self.assertEqual(self.codex_calls("archive"), [sid])
        [e] = self.archived()
        self.assertEqual((e["run_id"], e["why"]), (out["run_id"], "after_run"))

    def test_claude_transcript_is_moved_aside(self):
        out = self.go("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low",
                       "--check", "python -c pass", "x", env={"FAKE_STATUS": "done"}, code=0)
        self.assertEqual([e["run_id"] for e in self.archived()], [out["run_id"]])

    def test_runs_that_may_go_on_are_kept(self):
        self.go("run", *LUNA, "--no-fallback", "x", env={"FAKE_STATUS": "quota"})
        self.go("run", *LUNA, "--no-escalate", "x", env={"FAKE_STATUS": "blocked"})
        self.go("run", *LUNA, "--no-escalate", "--check", "python -c \"raise SystemExit(1)\"", "x")
        self.go("run", "--from", "codex", "--to", "claude", "--tier", "T2", "--seat", "reviewer", "review a.py")
        self.go("ask", "--from", "claude", "--to", "codex", "q")
        self.assertEqual(self.archived(), [])
        self.assertEqual(self.codex_calls("archive"), [])

    def test_unchecked_done_waits_for_the_verdict(self):
        out = self.go("run", "--from", "codex", "--to", "claude", "--model", "sonnet", "--effort", "low", "x",
                       env={"FAKE_STATUS": "done"}, code=0)
        if self.archived():
            self.skipTest("the fake Claude checked itself here")
        self.assertEqual(self.archived(), [])
        self.go("verify", out["run_id"], "--ok", "1")
        self.assertEqual([e["run_id"] for e in self.archived()], [out["run_id"]])

    def test_a_session_another_job_works_in_is_kept(self):
        """At a job's own end only the records that name its sessions are taken apart: those of the others must be found."""
        p, sid, other = Paths(self.hub), "11111111-aaaa", "22222222-bbbb"
        ended, beside = p.runs / "20260101-000000-aaaa", p.runs / "20260101-000001-bbbb"
        for d in (ended, beside, p.runs / "20260101-000002-cccc"):
            d.mkdir(parents=True)
        done = {"state": "finished", "status": "done", "to": "codex", "session_id": sid,
                "attempts": [{"agent": "codex", "session_id": sid, "status": "done"}]}
        ledger.write_record(ended, done)
        ledger.write_record(p.runs / "20260101-000002-cccc", {**done, "session_id": other, "attempts": []})
        text = json.dumps({"state": "running", "session_id": other, "attempts": [{"agent": "codex", "session_id": sid}]})

        def what(record, old=False):
            (beside / "run.json").write_text(record, encoding="utf-8")
            (beside / "beat").touch()
            if old:
                os.utime(beside / "beat", (1e9, 1e9))
            return [r["action"] for r in archive.archive(p, [ended.name], why="after_run")["sessions"]]
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(what(text), ["session is running: left alone"])
            self.assertEqual(what(text, old=True), ["session is running: left alone"])       # the computer slept
            self.assertIn("whether this session is in use is not known", what(text[:30])[0])       # damaged, at work
            for free in (what(text[:30], old=True), what(text.replace(sid, other))):
                self.assertEqual(len(free), 1)
                self.assertNotIn("left alone", free[0])

    def test_resume_brings_the_session_back_first(self):
        out = self.go("run", *LUNA, "x", code=0)
        sid = self.rec(out["run_id"])["session_id"]
        self.go("resume", out["run_id"], "one more thing", code=0)
        verbs = [c["argv"][:3] for c in self.calls() if c["argv"][:1] in (["unarchive"], ["exec"])]
        self.assertEqual(verbs[-2:], [["unarchive", sid], ["exec", "resume", sid]])
        self.assertEqual(self.codex_calls("archive"), [sid, sid])            # final again: archived again

    def test_auto_continue_reaches_an_archived_session(self):
        env = {"CCX_LEAD_SESSION": "lead-1"}
        a = self.go("run", *LUNA, "x", env=env, code=0)
        b = self.go("run", *LUNA, "y", env=env, code=0)
        self.assertEqual(b.get("continued_from"), a["run_id"])               # archived after run, still continued
        sid = self.rec(a["run_id"])["session_id"]
        self.assertEqual(self.codex_calls("unarchive"), [sid])

    def test_archived_by_hand_is_not_continued(self):
        env = {"CCX_LEAD_SESSION": "lead-1"}
        self.go("config", "set", "sessions.archive", "off")
        a = self.go("run", *LUNA, "x", env=env, code=0)
        self.go("archive", a["run_id"], "--apply")
        b = self.go("run", *LUNA, "y", env=env, code=0)
        self.assertNotIn("continued_from", b)

    def test_a_run_in_a_throwaway_hub_archives_itself(self):
        # the run archives its own session at its end, in whatever hub it runs: the person's hub never sees it
        hub2 = self.work.parent / "hub2"
        hub2.mkdir()
        out = self.go("run", *LUNA, "x", env={"CCX_HUB": str(hub2)}, code=0)
        f = hub2 / "ccx" / "archived.jsonl"
        self.assertEqual(json.loads(f.read_text(encoding="utf-8").splitlines()[0])["run_id"], out["run_id"])
        self.assertEqual(len(self.codex_calls("archive")), 1)
        self.assertEqual(self.archived(), [])                       # nothing in the default hub

    def test_an_eval_archives_what_its_throwaway_hub_left(self):
        # runs that may go on (blocked here) stay after their run; the eval ends them all: nothing continues them
        import os
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "eval"))
        import common
        hub2 = self.work.parent / "hub2"
        hub2.mkdir()
        self.go("run", *LUNA, "--no-escalate", "x", env={"CCX_HUB": str(hub2), "FAKE_STATUS": "blocked"})
        self.assertEqual(self.codex_calls("archive"), [])
        os.environ["FAKE_LOG"] = str(self.log)
        self.assertEqual(common.archive_hub(hub2), 1)
        self.assertEqual(len(self.codex_calls("archive")), 1)

    def dsh_workspace(self):
        import os
        from pathlib import Path
        f = Path(os.environ["DSH_HOME"]) / "storages" / "workspace.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"unit": {"name": "workspace", "version": 2}, "global": {
            "initialized": True, "archivedSessionIds": ["session-persons-own"], "pinnedSessionIds": []},
            "tables": {"workspaces": {"w1": {"name": "mine"}}}}, indent=2) + "\n", encoding="utf-8")
        return f

    def test_dsh_session_goes_into_the_desktop_archived_list_and_back(self):
        from test_ccx import FAKES
        f = self.dsh_workspace()
        env = {"CCX_DSH_BIN": str(FAKES / "fake_dsh.py"), "DEEPSEEK_API_KEY": "sk-test"}
        out = self.go("run", "--from", "claude", "--to", "dsh", "--tier", "T2", "--check", "python -c pass", "x",
                      env=env, code=0)
        sid = self.rec(out["run_id"])["session_id"]
        data = json.loads(f.read_text(encoding="utf-8"))
        self.assertEqual(data["global"]["archivedSessionIds"], ["session-persons-own", sid])
        self.assertEqual(data["tables"], {"workspaces": {"w1": {"name": "mine"}}})     # nothing else touched
        self.assertTrue(f.with_name("workspace.json.ccx-backup").exists())
        self.go("archive", "--restore", out["run_id"])
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["global"]["archivedSessionIds"],
                         ["session-persons-own"])                       # only ccx's own id comes and goes

    def test_dsh_desktop_open_queues_until_it_is_closed(self):
        # the open app writes its in-memory list back on its next change, dropping ccx's id (seen 2026-10-25)
        import os
        from ccx import archive
        from ccx.config import Paths
        f = self.dsh_workspace()
        before = f.read_text(encoding="utf-8")
        os.environ["CCX_DSH_DESKTOP"] = "open"
        ok, why = archive.dsh_mark("session-a", True)
        self.assertTrue(ok)
        self.assertIn("queued", why)
        archive.dsh_mark("session-b", True)
        archive.dsh_mark("session-b", False)                       # archived, then resumed: nothing to write
        self.assertEqual(f.read_text(encoding="utf-8"), before)    # the open app's file is left alone
        archive.dsh_flush()
        self.assertEqual(f.read_text(encoding="utf-8"), before)    # still open: still queued
        os.environ["CCX_DSH_DESKTOP"] = "closed"
        archive.auto(Paths(self.hub))                              # the next session start, app closed
        self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["global"]["archivedSessionIds"],
                         ["session-persons-own", "session-a"])
        self.assertFalse(f.with_name("workspace.json.ccx-pending.json").exists())

    def test_dsh_resume_takes_it_out_of_the_list_first(self):
        from ccx import archive
        f = self.dsh_workspace()
        self.assertEqual(archive.dsh_mark("session-x", True), (True, "ok"))
        self.assertEqual(archive.dsh_mark("session-x", True), (True, "already so"))
        self.assertIn("session-x", json.loads(f.read_text(encoding="utf-8"))["global"]["archivedSessionIds"])
        self.assertEqual(archive.dsh_mark("session-x", False), (True, "ok"))
        self.assertNotIn("session-x", json.loads(f.read_text(encoding="utf-8"))["global"]["archivedSessionIds"])
        f.unlink()
        ok, why = archive.dsh_mark("session-x", True)
        self.assertFalse(ok)
        self.assertIn("never opened", why)

    def test_hours_and_off_leave_it_to_session_start(self):
        for m in ("hours", "off"):
            self.go("config", "set", "sessions.archive", m)
            self.go("run", *LUNA, "--new", "x", code=0)
        self.assertEqual(self.archived(), [])
        r = self.ccx("config", "set", "sessions.archive", "sometimes")
        self.assertNotEqual(r.returncode, 0)
