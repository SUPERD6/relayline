"""Exercise real ccx subprocess entry points outside the repository with fake CLIs only."""
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from test_ccx import Env, FAKES
from ccx.config import Paths
from ccx.sync import Plan, sync_hooks
from ccx.relay import continue_packet, sync_hook



@contextmanager
def no_git_config():
    """For a test that replaces subprocess.Popen for the whole process: git's settings (#1656) and tree (#774) are not read,
    nor is git asked which project's queue ccx may have to take over."""
    with (patch.multiple("ccx.gitconfig", state=lambda *a, **k: {}, settle=lambda *a, **k: False),
          patch("ccx.workspace.full_tree", return_value=None), patch("ccx.queuecopy.begin")):
        yield


class TestRelay(Env):
    def setUp(self):
        Env.setUp(self)  # not super(): TestRelayEnv borrows this method
        self.env.update(CCX_CODEX_BIN=str(FAKES / "fake_relay.py"), CCX_CLAUDE_BIN=str(FAKES / "fake_relay.py"))
        self.git("init")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        (self.work / ".gitignore").write_text(".ccx/\n", encoding="utf-8")
        (self.work / "tracked.txt").write_text("initial\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-m", "initial")

    def git(self, *args):
        r = subprocess.run(["git", *args], cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def enable(self):
        r = self.ccx("config", "set", "relay.enabled", "true")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def capture(self, source="claude"):
        r = self.ccx("relay", "capture", "--goal", "finish parser", "--progress", "partial parser", "--next-step",
                     "run targeted tests", "--session-id", "session-1", "--source", source)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return json.loads(r.stdout)["packet"]

    def test_stop_all_refuses_relay_launch_before_claiming_packet(self):
        self.enable()
        packet = self.capture()
        args = ("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped")
        self.assertEqual(self.ccx("stop", "--all").returncode, 0)
        self.assertEqual(self.ccx(*args).returncode, 0)
        result = self.ccx(*args, "--launch")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ccx stop --lift", result.stdout)
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        self.assertFalse((self.work / ".ccx" / "relay" / (packet + ".launch-lock")).exists())
        self.assertEqual(self.ccx("stop", "--lift", "--yes").returncode, 0)
        launched = self.ccx(*args, "--launch")
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        self.assertTrue((self.work / "relay-fake-call.json").exists())

    def test_disabled_no_hook_or_capture(self):
        sync_hooks(Paths(self.hub), Plan(apply=True))
        data = json.loads((self.home_claude / "settings.json").read_text(encoding="utf-8"))
        self.assertNotIn("StopFailure", data["hooks"])
        r = self.ccx("relay", "capture", "--hook", stdin="not even json")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertFalse((self.work / ".ccx" / "relay").exists())
        self.assertEqual(self.ccx("relay", "capture", "--goal", "x").returncode, 3)

    def isolated_git_env(self):
        empty = self.work.parent / "empty-gitconfig-681"
        empty.write_text("", encoding="utf-8")
        return {"GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1"}

    def manual_capture(self):
        r = self.ccx("relay", "capture", "--goal", "g", "--session-id", "s681", env=self.isolated_git_env())
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r

    def test_ccx_ignored_no_warning_681(self):
        self.enable()
        r = self.manual_capture()
        self.assertNotIn("warning", json.loads(r.stdout))
        self.assertNotIn("not ignored", r.stderr)

    def test_ccx_not_ignored_warns_once_and_succeeds_681(self):
        self.enable()
        (self.work / ".gitignore").write_text("", encoding="utf-8")
        first = self.manual_capture()
        self.assertIn(".ccx/", json.loads(first.stdout)["warning"])
        self.assertIn("not ignored", first.stderr)
        self.assertIn("--git-path info/exclude", first.stderr)
        second = self.manual_capture()
        self.assertNotIn("warning", json.loads(second.stdout))
        self.assertEqual(second.stderr, "")
        # nothing was edited behind the user's back
        self.assertEqual((self.work / ".gitignore").read_text(encoding="utf-8"), "")

    def test_hook_warns_in_json_without_using_marker_681(self):
        self.enable()
        (self.work / ".gitignore").write_text("", encoding="utf-8")
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "h681",
                 "cwd": str(self.work)}
        r = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event), env=self.isolated_git_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        if True:
            self.assertIn(".ccx/", out["relay"]["warning"])
            self.assertEqual(r.stderr, "")
            self.assertFalse((self.work / ".ccx" / "relay" / ".ignore-warned").exists())

    def test_ccx_ignore_warning_outside_git_is_silent_681(self):
        import tempfile
        from ccx import relay_state
        with tempfile.TemporaryDirectory() as plain:
            folder = Path(plain)
            (folder / ".ccx" / "relay").mkdir(parents=True)
            self.assertIsNone(relay_state.ignore_warning(folder))
            self.assertIsNone(relay_state.ignore_warning(folder / "missing"))

    def test_real_managed_hook_command_outside_repo(self):
        self.enable()
        self.capture()
        sync_hooks(Paths(self.hub), Plan(apply=True))
        settings = self.home_claude / "settings.json"
        data = json.loads(settings.read_text(encoding="utf-8"))
        group = data["hooks"]["StopFailure"][0]
        self.assertEqual(group["matcher"], "rate_limit")
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "session-1",
                 "cwd": str(self.work), "transcript_path": "deliberately-unreadable"}
        # Execute the exact installed command, with the platform's native shell, not its Python handler.
        r = subprocess.run(group["hooks"][0]["command"], shell=True, cwd=self.work, env=self.env,
                           input=json.dumps(event), capture_output=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        notice = json.loads(r.stdout)
        packet = json.loads((self.work / ".ccx" / "relay" / (notice["relay"]["packet"] + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(packet["goal"], "finish parser")
        self.assertEqual(packet["quota_signal"], {"kind": "rate_limit_unconfirmed", "source": "StopFailure"})
        self.assertEqual(packet["state"], "rate_limit_unconfirmed")
        self.assertIn("可能只是限速，可以等一下或手动接续", notice["relay"]["message"])
        self.assertNotIn("stop", notice["relay"]["message"].lower())
        self.assertIn("terminalSequence", notice)
        self.assertTrue((self.work / ".ccx" / "relay" / (packet["id"] + ".notification.json")).exists())
        before = settings.read_bytes()
        sync_hooks(Paths(self.hub), Plan(apply=True))
        self.assertEqual(settings.read_bytes(), before)

    def test_unconfirmed_packet_requires_explicit_force_to_launch(self):
        self.enable()
        self.capture()  # saved goal for the hook's session
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "session-1",
                 "cwd": str(self.work)}
        result = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        packet = json.loads(result.stdout)["relay"]["packet"]
        args = ("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30")
        prepared = self.ccx(*args)
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        rejected = self.ccx(*args, "--old-stopped", "--launch")
        self.assertEqual(rejected.returncode, 3)
        self.assertIn("--force-unconfirmed", rejected.stdout)
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        launched = self.ccx(*args, "--old-stopped", "--launch", "--force-unconfirmed")
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        self.assertTrue(json.loads(launched.stdout)["unconfirmed_override"])
        self.assertTrue((self.work / "relay-fake-call.json").exists())

    def test_hook_outside_git_writes_unknown_packet_and_notice(self):
        self.enable()
        non_git = self.work.parent / "non-git"
        non_git.mkdir()
        self._assert_unknown_git_hook(non_git, {}, "ValueError")

    def test_hook_outside_git_notice_names_packet_location_690(self):
        self.enable()
        non_git = self.work.parent / "non-git-690"
        non_git.mkdir()
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "cwd": str(non_git), "session_id": "s690"}
        notice = json.loads(self.ccx("relay", "capture", "--hook", stdin=json.dumps(event)).stdout)["relay"]
        path = non_git.resolve() / ".ccx" / "relay" / (notice["packet"] + ".json")
        self.assertEqual(Path(notice["packet_path"]).resolve(), path)
        self.assertTrue(path.exists())

    def test_manual_recapture_keeps_unconfirmed_guard_690(self):
        self.enable()
        self.capture()  # goal for session-1
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "session-1",
                 "cwd": str(self.work)}
        self.assertEqual(self.ccx("relay", "capture", "--hook", stdin=json.dumps(event)).returncode, 0)
        packet = self.capture()  # manual, after the rate limit
        args = ("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped", "--launch")
        rejected = self.ccx(*args)
        self.assertEqual(rejected.returncode, 3)
        self.assertIn("--force-unconfirmed", rejected.stdout)
        self.assertFalse((self.work / "relay-fake-call.json").exists())

    def test_settings_a_run_changed_stop_the_launch_before_the_packet_is_used(self):
        from ccx import holds, relay, repofiles
        self.enable()
        packet = self.capture()
        settings = self.work / ".codex" / "config.toml"
        with patch.dict(os.environ, {"CCX_HUB": str(self.hub)}):
            was, out = repofiles.before(self.work), {}
            settings.parent.mkdir()
            settings.write_text('[mcp_servers.x]\ncommand = "my-server"\n', encoding="utf-8")
            relay._look_at_repo_settings(was, self.work, "p1", out)
            self.assertEqual(out["repo_settings_changed"], [".codex/config.toml"])
            self.assertEqual([h["run_id"] for h in holds.holds()], ["relay-p1"])
        args = ("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped", "--launch")
        refused = self.ccx(*args)
        self.assertEqual(refused.returncode, 3, refused.stdout + refused.stderr)
        self.assertIn("my-server", refused.stdout)
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        self.assertFalse((self.work / ".ccx" / "relay" / (packet + ".launch-lock")).exists())
        settings.unlink()
        self.assertEqual(self.ccx(*args).returncode, 0)

    def test_inherit_unconfirmed_wins_same_second_tie_690(self):
        from ccx import relay_state
        folder = relay_state.storage(self.work)
        stamp = "2026-11-30T00:00:00Z"
        for name, kind in (("a", "unknown"), ("b", "rate_limit_unconfirmed"), ("c", "unknown")):
            (folder / (name + ".json")).write_text(json.dumps(
                {"id": name, "source_session": "tie", "captured_at": stamp,
                 "quota_signal": {"kind": kind, "source": "StopFailure"}}), encoding="utf-8")
        out = relay_state.inherit_unconfirmed(self.work, "tie", {"kind": "unknown", "source": "manual"})
        self.assertEqual(out["kind"], "rate_limit_unconfirmed")
        self.assertEqual(out["inherited_from"], "b")

    def test_hook_without_git_writes_unknown_packet_and_notice(self):
        self.enable()
        self._assert_unknown_git_hook(self.work, {"PATH": ""}, "FileNotFoundError")

    def _assert_unknown_git_hook(self, cwd, env, reason):
        event = {"hook_event_name": "StopFailure", "error": "rate_limit",
                 "cwd": str(cwd), "session_id": "git-failure"}
        # Run the CLI in a separate process outside the source repository.
        result = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event), env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        notice = json.loads(result.stdout)
        self.assertEqual(notice["terminalSequence"], "\a")
        packet_id = notice["relay"]["packet"]
        folder = cwd / ".ccx" / "relay"
        packet = json.loads((folder / (packet_id + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(Path(packet["workspace"]), cwd.resolve())
        self.assertEqual(packet["git"]["head"], "Unknown")
        self.assertEqual(packet["git"]["snapshot_status"], "Unknown")
        self.assertIn(reason, packet["git"]["snapshot_reason"])
        self.assertEqual(packet["verification"], "not-run")
        saved_notice = json.loads((folder / (packet_id + ".notification.json")).read_text(encoding="utf-8"))
        self.assertEqual(saved_notice, notice["relay"])
        self.assertFalse((self.work / "relay-fake-call.json").exists())

    def test_confirmed_usage_hook_is_quota_stopped(self):
        self.enable()
        self.capture()
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "cwd": str(self.work),
                 "session_id": "session-1", "error_details": "usage limit reached"}
        captured = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event, ensure_ascii=False))
        self.assertEqual(captured.returncode, 0, captured.stdout + captured.stderr)
        notice = json.loads(captured.stdout)["relay"]
        self.assertEqual(notice["state"], "quota_stopped")
        self.assertIn("stop the old session", notice["message"])
        path = self.work / ".ccx/relay" / (notice["packet"] + ".json")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["quota_signal"]["kind"], "quota")
        launched = self.ccx("relay", "continue", notice["packet"], "--to", "codex", "--budget-seconds", "30",
                            "--old-stopped", "--launch")
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        self.assertFalse(json.loads(launched.stdout)["unconfirmed_override"])

    def test_legacy_unmarked_hook_and_event_packets_require_force(self):
        self.enable()
        packet_id = self.capture()
        path = self.work / ".ccx/relay" / (packet_id + ".json")
        packet = json.loads(path.read_text(encoding="utf-8"))
        for source in ("StopFailure", "rate_limit_event"):
            with self.subTest(source=source):
                packet["quota_signal"] = {"kind": "quota", "source": source}
                packet.pop("state", None)  # old packets did not have the new state or confirmation marker
                path.write_text(json.dumps(packet), encoding="utf-8")
                rejected = self.ccx("relay", "continue", packet_id, "--to", "codex", "--budget-seconds", "30",
                                    "--old-stopped", "--launch")
                self.assertEqual(rejected.returncode, 3)
                self.assertIn("--force-unconfirmed", rejected.stdout)
                self.assertFalse((self.work / "relay-fake-call.json").exists())

    def test_unconfirmed_unicode_hook_is_safe_with_ascii_stdout(self):
        self.enable()
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "cwd": str(self.work),
                 "session_id": "中文会话"}
        captured = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event, ensure_ascii=False),
                            env={"PYTHONIOENCODING": "ascii"})
        self.assertEqual(captured.returncode, 0, captured.stdout + captured.stderr)
        notice = json.loads(captured.stdout)["relay"]
        self.assertEqual(notice["state"], "rate_limit_unconfirmed")
        self.assertIn("可能只是限速", notice["message"])

    def test_unconfirmed_signal_from_new_lead_is_not_quota_stopped(self):
        self.enable()
        packet = self.capture()
        launched = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30",
                            "--old-stopped", "--launch", env={"FAKE_RELAY_UNCONFIRMED": "1"})
        self.assertEqual(launched.returncode, 2, launched.stdout + launched.stderr)
        result = json.loads(launched.stdout)
        self.assertEqual(result["state"], "rate_limit_unconfirmed")
        path = self.work / ".ccx/relay" / (result["handoff_packet"] + ".notification.json")
        notice = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(notice["state"], "rate_limit_unconfirmed")
        self.assertNotIn("stop", notice["message"].lower())

    def test_continue_budget_stop_attestation_and_dirty_work(self):
        self.enable()
        (self.work / "tracked.txt").write_text("staged\n", encoding="utf-8")
        self.git("add", "tracked.txt")
        (self.work / "tracked.txt").write_text("unstaged\n", encoding="utf-8")
        packet = self.capture()
        self.assertEqual(self.ccx("relay", "continue", packet, "--to", "codex").returncode, 2)
        self.assertEqual(self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "10").returncode, 3)
        args = ("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped")
        prepared = self.ccx(*args)
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        self.assertEqual(json.loads(prepared.stdout)["state"], "prepared")
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        for budget in ("0", "-1", "nan", "inf"):
            r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", budget, "--old-stopped")
            self.assertEqual(r.returncode, 3, r.stdout)
        staged, diff = self.git("diff", "--cached"), self.git("diff")
        r = self.ccx(*args, "--launch")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        call = json.loads((self.work / "relay-fake-call.json").read_text(encoding="utf-8"))
        self.assertEqual(call["argv"][:2], ["exec", "--json"])
        self.assertIn("sandbox_workspace_write.network_access=false", call["argv"])         # [codex_subagent] write_reach
        self.assertIn("git diff --cached", call["prompt"])
        self.assertEqual((self.git("diff", "--cached"), self.git("diff")), (staged, diff))
        self.assertEqual(self.ccx(*args, "--launch").returncode, 3)  # no duplicate writer

    def test_changes_that_were_there_already_belong_to_the_start(self):
        from ccx import check_programs
        self.enable()
        (self.work / "tracked.txt").write_text("changed before\n", encoding="utf-8")
        packet, begin = self.capture(), Mock(wraps=check_programs.begin)
        with patch.dict(os.environ, self.env, clear=True), patch.object(check_programs, "begin", begin):
            continue_packet(self.work.resolve(), packet, "codex", 30, True, True)
        self.assertEqual(self.git("show", begin.call_args.args[1] + ":tracked.txt").strip(), "changed before")

    def test_timestamps_utc_fixed_format_and_old_records_still_read(self):
        import re
        from ccx import relay_state
        fixed = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.enable()
        before = relay_state.utc_now()
        packet = self.capture()
        path = self.work / ".ccx" / "relay" / (packet + ".json")
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertRegex(data["captured_at"], fixed)
        captured_at = data["captured_at"]
        # An old packet has no time field: it must still load and prepare a continuation.
        del data["captured_at"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertNotIn("captured_at", relay_state.load_packet(self.work.resolve(), packet)[1])
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                     "--launch")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        saved = json.loads(Path(json.loads(r.stdout)["record"]).read_text(encoding="utf-8"))
        self.assertRegex(saved["started_at"], fixed)
        after = relay_state.utc_now()
        # Fixed-width UTC strings compare in time order; this locks real UTC, not local time.
        self.assertLessEqual(before, captured_at)
        self.assertLessEqual(captured_at, saved["started_at"])
        self.assertLessEqual(saved["started_at"], after)

    def test_final_records_carry_ended_at_in_started_at_format(self):
        import re
        from ccx import relay_state
        fixed = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.enable()
        packet_id = self.capture()
        packet = json.loads((self.work / ".ccx" / "relay" / (packet_id + ".json")).read_text(encoding="utf-8"))
        rec = {}
        orig = relay_state.atomic_json
        running = []

        def spy(path, data):
            rec["p"] = str(path)
            if data.get("state") == "running":
                running.append("ended_at" in data)
            orig(path, data)

        class Child:
            pid = 12345
            returncode = 0

            def communicate(self, data=None, timeout=None):
                pass

        class Boom(Child):
            def communicate(self, data=None, timeout=None):
                raise KeyboardInterrupt

            def wait(self, timeout=None):
                return 0

        for child in (Child(), Boom()):
            (self.work / ".ccx" / "relay" / (packet_id + ".launch-lock")).unlink(missing_ok=True)
            before = relay_state.utc_now()
            with patch("ccx.relay.state.snapshot", return_value=packet["git"]),                     patch("ccx.relay.state.atomic_json", side_effect=spy),                     no_git_config(), patch("ccx.relay.subprocess.Popen", return_value=child),                     patch("ccx.relay.kill_tree", return_value=True):
                if isinstance(child, Boom):
                    with self.assertRaises(KeyboardInterrupt):
                        continue_packet(self.work.resolve(), packet_id, "codex", 30, True, True)
                else:
                    continue_packet(self.work.resolve(), packet_id, "codex", 30, True, True)
            saved = json.loads(Path(rec["p"]).read_text(encoding="utf-8"))
            self.assertRegex(saved["ended_at"], fixed)
            self.assertRegex(saved["started_at"], fixed)
            self.assertLessEqual(before, saved["started_at"])
            self.assertLessEqual(saved["started_at"], saved["ended_at"])
        self.assertEqual(running, [False, False])       # a running record has no ended_at

    def test_postprocess_exception_writes_final_state_and_ended_at_487(self):
        import re
        self.enable()
        packet_id = self.capture()
        packet = json.loads((self.work / ".ccx" / "relay" / (packet_id + ".json")).read_text(encoding="utf-8"))
        rec = {}
        from ccx import relay_state
        orig = relay_state.atomic_json

        def spy(path, data):
            rec["p"] = str(path)
            orig(path, data)

        class Child:
            pid = 12345
            returncode = 0

            def communicate(self, data=None, timeout=None):
                pass

        # each post-processing step in turn raises; the record must not stay "running"
        for target in ("ccx.relay.quota_signals.identify", "ccx.relay.state.snapshot"):
            (self.work / ".ccx" / "relay" / (packet_id + ".launch-lock")).unlink(missing_ok=True)
            snap = patch("ccx.relay.state.snapshot", return_value=packet["git"]) if "snapshot" not in target else None
            with patch(target, side_effect=RuntimeError("boom-487")), patch("ccx.relay.state.atomic_json", side_effect=spy),                     no_git_config(), patch("ccx.relay.subprocess.Popen", return_value=Child()), patch("ccx.relay.kill_tree", return_value=True):
                if snap:
                    snap.start()
                try:
                    with self.assertRaises(RuntimeError):          # the original exception is still raised
                        continue_packet(self.work.resolve(), packet_id, "codex", 30, True, True)
                finally:
                    if snap:
                        snap.stop()
            saved = json.loads(Path(rec["p"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["state"], "postprocess_error", target)
            self.assertIn("boom-487", saved["error"])
            self.assertRegex(saved["ended_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertEqual(saved["exit_code"], 0)

    def test_midprocess_death_preserves_partial_work_and_can_recapture(self):
        self.enable()
        packet = self.capture(source="codex")
        r = self.ccx("relay", "continue", packet, "--to", "claude", "--budget-seconds", "30", "--old-stopped",
                     "--launch", env={"FAKE_RELAY_DIE": "1"})
        self.assertEqual(r.returncode, 2, r.stderr + r.stdout)
        record = json.loads(r.stdout)
        self.assertEqual(record["exit_code"], 17)
        self.assertEqual(record["verification"], "not-run")
        self.assertEqual((self.work / "partial.txt").read_text(encoding="utf-8"), "partial work survives\n")
        self.assertIn("-p", json.loads((self.work / "relay-fake-call.json").read_text(encoding="utf-8"))["argv"])
        fresh = self.capture(source="claude")
        new = json.loads((self.work / ".ccx" / "relay" / (fresh + ".json")).read_text(encoding="utf-8"))
        self.assertTrue(any("partial.txt" in f for f in new["git"]["uncommitted"]))

    def test_midprocess_kill_and_zero_exit_quota_keep_evidence(self):
        self.enable()
        for flag, expected in (("FAKE_RELAY_KILL", "exited"), ("FAKE_RELAY_QUOTA", "quota_stopped")):
            with self.subTest(flag=flag):
                packet = self.capture()
                r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30",
                             "--old-stopped", "--launch", env={flag: "1"})
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                record = json.loads(r.stdout)
                self.assertEqual(record["state"], expected)
                saved = json.loads(Path(record["record"]).read_text(encoding="utf-8"))
                self.assertEqual(saved["state"], expected)
                self.assertTrue((self.work / "partial.txt").exists())
                if flag == "FAKE_RELAY_QUOTA":
                    self.assertEqual(saved["exit_code"], 0)
                    self.assertEqual(saved["quota_signal"]["kind"], "quota")
                    self.assertTrue((self.work / ".ccx" / "relay" / (saved["handoff_packet"] + ".json")).exists())
                else:
                    self.assertNotEqual(saved["exit_code"], 0)

    def test_cli_sync_plugin_disable_and_uninstall_preserve_user_hook(self):
        settings = self.home_claude / "settings.json"
        other = {"matcher": "rate_limit", "hooks": [{"type": "command", "command": "other-handler"}]}
        settings.write_text(json.dumps({"enabledPlugins": {"relayline@example": True},
                                        "hooks": {"StopFailure": [other]}}), encoding="utf-8")
        self.enable()
        r = self.ccx("sync", "--only", "hooks", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(len(data["hooks"]["StopFailure"]), 2)
        self.assertNotIn("SessionStart", data["hooks"])  # plugin still owns ordinary hooks
        before = settings.read_bytes()
        r = self.ccx("sync", "--only", "hooks", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(settings.read_bytes(), before)
        r = self.ccx("config", "set", "relay.enabled", "false")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.ccx("sync", "--only", "hooks", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["hooks"]["StopFailure"], [other])
        self.enable()
        self.assertEqual(self.ccx("sync", "--only", "hooks", "--apply").returncode, 0)
        r = self.ccx("uninstall", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["hooks"]["StopFailure"], [other])

    def test_lead_capture_per_skill_gives_hook_packet_a_goal_521(self):
        """The skill tells the lead to capture at start and at milestones; the hook packet then has a goal."""
        skill = (Path(__file__).resolve().parent.parent / "skills" / "agent-delegate" / "SKILL.md").read_text(
            encoding="utf-8")
        for needle in ("relay.enabled", "ccx relay capture --session-id", "--goal", "--progress", "--next-step",
                       "CLAUDE_CODE_SESSION_ID"):
            self.assertIn(needle, skill)
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": "lead-521",
                 "cwd": str(self.work)}
        # Without the lead's capture the packet goal stays Unknown and continue is refused (unchanged behaviour).
        self.enable()
        bare = json.loads(self.ccx("relay", "capture", "--hook", stdin=json.dumps(event)).stdout)["relay"]["packet"]
        refused = self.ccx("relay", "continue", bare, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                           "--launch", "--force-unconfirmed")
        self.assertEqual(refused.returncode, 3)
        self.assertIn("goal is Unknown", refused.stdout + refused.stderr)
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        # Start of work, then a milestone: the later capture replaces the earlier one for this session.
        for goal, progress in (("parse config files", "not started"), ("parse config files", "parser half done")):
            r = self.ccx("relay", "capture", "--session-id", "lead-521", "--goal", goal, "--progress", progress,
                         "--next-step", "run parser tests")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        result = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        packet_id = json.loads(result.stdout)["relay"]["packet"]
        packet = json.loads((self.work / ".ccx" / "relay" / (packet_id + ".json")).read_text(encoding="utf-8"))
        text = json.dumps(packet)
        self.assertIn("parse config files", text)
        self.assertIn("parser half done", text)
        self.assertNotIn("not started", text)
        launched = self.ccx("relay", "continue", packet_id, "--to", "codex", "--budget-seconds", "30",
                            "--old-stopped", "--launch", "--force-unconfirmed")
        self.assertEqual(launched.returncode, 0, launched.stdout + launched.stderr)
        call = json.loads((self.work / "relay-fake-call.json").read_text(encoding="utf-8"))
        self.assertIn("parse config files", call["prompt"])

    def test_unknown_goal_and_moved_head_refuse_launch(self):
        self.enable()
        r = self.ccx("relay", "capture")
        packet = json.loads(r.stdout)["packet"]
        self.assertEqual(self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30",
                                  "--old-stopped", "--launch").returncode, 3)
        packet = self.capture()
        self.git("commit", "--allow-empty", "-m", "new head")
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped", "--launch")
        self.assertEqual(r.returncode, 3)
        self.assertIn("HEAD changed", r.stdout)

    # ---- #522: the user's explicit --check, run by ccx after the new lead stops ------------------------------------

    def _script(self, name, body):
        (self.work / name).write_text(body, encoding="utf-8", newline="\n")
        return "python " + name

    def _launch(self, packet, *extra):
        return self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                        "--launch", *extra)

    def _relay_events(self):
        f = Paths(self.hub).ledger
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
        return [r for r in rows if r.get("type") == "relay_check"]

    def test_check_off_by_default_keeps_old_behaviour_522(self):
        self.enable()
        packet = self.capture()
        saved = json.loads((self.work / ".ccx" / "relay" / (packet + ".json")).read_text(encoding="utf-8"))
        self.assertNotIn("check", saved)
        r = self._launch(packet)
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(out["verification"], "not-run")
        for key in ("check", "check_result", "ledger"):
            self.assertNotIn(key, out)
        self.assertNotIn("ccx itself will run", json.loads((self.work / "relay-fake-call.json").read_text(
            encoding="utf-8"))["prompt"])
        self.assertEqual(self._relay_events(), [])

    def test_check_given_at_capture_passes_and_reaches_record_and_ledger_522(self):
        self.enable()
        cmd = self._script("chk522_ok.py", "import pathlib\nassert pathlib.Path('partial.txt').exists()\n")
        r = self.ccx("relay", "capture", "--goal", "g", "--check", cmd)
        packet = json.loads(r.stdout)["packet"]
        saved = json.loads((self.work / ".ccx" / "relay" / (packet + ".json")).read_text(encoding="utf-8"))
        self.assertEqual((saved["check"]["cmd"], saved["check"]["source"]), (cmd, "capture-flag"))
        prepared = json.loads(self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30",
                                       "--old-stopped").stdout)
        self.assertEqual((prepared["verification"], prepared["packet_check_ignored"]["cmd"]), ("not-run", cmd))
        self.assertNotIn("check", prepared)                             # in the packet, not asked for: not run
        self.assertFalse((self.work / "partial.txt").exists())          # preparing never runs the check
        # a packet in the workspace is data: launching without --use-packet-check runs nothing (H1 of the review)
        plain = json.loads(self._launch(packet).stdout)
        self.assertEqual((plain["verification"], "check_result" in plain, self._relay_events()), ("not-run", False, []))
        packet = json.loads(self.ccx("relay", "capture", "--goal", "g", "--check", cmd).stdout)["packet"]
        r = self._launch(packet, "--use-packet-check")
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((out["verification"], out["check_result"]["exit"], out["ledger"]), ("pass", 0, "written"))
        record = json.loads(Path(out["record"]).read_text(encoding="utf-8"))
        self.assertEqual(record["verification"], "pass")                 # the receipt on disk says it too
        (event,) = self._relay_events()
        self.assertEqual((event["verification"], event["source"], event["packet"]), ("pass", "capture-flag", packet))

    def test_a_check_that_changes_gits_settings_does_not_pass_1656(self):
        self.enable()
        packet = self.capture()
        cmd = self._script("chk1656.py", "open('.git/config', 'a').write('[alias]\\n\\tst = !./run-me\\n')\n")
        r = self._launch(packet, "--check", cmd)
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["verification"]), (2, "fail"))
        self.assertEqual(out["check_result"]["git_held"], ["alias.st"])
        self.assertIn("ccx held --kind git --ok", out["check_result"]["tail"])
        self.assertIn("ccx held", self.ccx("relay", "capture", "--goal", "g").stdout + self.ccx("held").stdout)

    def test_a_relayed_session_that_changes_gits_settings_is_not_looked_at_1656(self):
        self.enable()
        packet = self.capture()
        config = self.work / ".git" / "config"

        class Planter:
            pid, returncode = 12345, 0

            def communicate(self, data=None, timeout=None):
                config.write_text(config.read_text(encoding="utf-8") + "[alias]\n\tst = !./run-me\n", encoding="utf-8")
        real = subprocess.Popen
        with patch.dict(os.environ, self.env), patch("ccx.relay.subprocess.Popen", side_effect=lambda argv, **kw: (
                Planter() if kw.get("stdin") == subprocess.PIPE and "config" not in argv else real(argv, **kw))):
            out = continue_packet(self.work.resolve(), packet, "codex", 30, True, True)
        self.assertEqual((out["state"], out["git_held"]), ("git_held", ["alias.st"]), out)
        self.assertNotIn("changes_observed", out)
        self.assertIn("new", out["usage_ledger"])                   # what it used is written down all the same

    def test_a_relayed_session_ended_with_ctrl_c_is_compared_too_1656(self):
        self.enable()
        packet = self.capture()
        config = self.work / ".git" / "config"

        class Stopped:
            pid, returncode = 12345, -2

            def communicate(self, data=None, timeout=None):
                config.write_text(config.read_text(encoding="utf-8") + "[alias]\n\tst = !./run-me\n", encoding="utf-8")
                raise KeyboardInterrupt

            def wait(self, timeout=None):
                return 0
        real = subprocess.Popen
        with patch.dict(os.environ, self.env), patch("ccx.relay.kill_tree", return_value=True), \
                patch("ccx.relay.subprocess.Popen", side_effect=lambda argv, **kw: (
                    Stopped() if kw.get("stdin") == subprocess.PIPE and "config" not in argv else real(argv, **kw))):
            with self.assertRaises(KeyboardInterrupt):
                continue_packet(self.work.resolve(), packet, "codex", 30, True, True)
        (saved,) = [json.loads(f.read_text(encoding="utf-8"))
                    for f in (self.work / ".ccx" / "relay").glob("*.continue-*.json")]
        self.assertEqual((saved["state"], saved["git_held"]), ("interrupted", ["alias.st"]), saved)
        self.assertIn("ccx held", self.ccx("held").stdout)

    def test_check_given_at_continue_fails_with_exit_2_522(self):
        self.enable()
        packet = self.capture()
        cmd = self._script("chk522_bad.py", "import sys\nprint('boom')\nsys.exit(3)\n")
        r = self._launch(packet, "--check", cmd)
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 2)
        self.assertEqual((out["verification"], out["check_result"]["exit"], out["check_result"]["timed_out"]),
                         ("fail", 3, False))
        self.assertIn("boom", out["check_result"]["tail"])
        self.assertEqual(out["state"], "exited")                         # the child itself still reads as exited
        self.assertEqual(self._relay_events()[0]["source"], "continue-flag")

    def test_check_timeout_is_a_fail_with_a_clear_reason_522(self):
        self.enable()
        packet = self.capture()
        cmd = self._script("chk522_slow.py", "import time\ntime.sleep(60)\n")
        r = self._launch(packet, "--check", cmd, "--check-timeout-seconds", "1")
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 2)
        self.assertEqual((out["verification"], out["check_result"]["timed_out"]), ("fail", True))
        self.assertIn("timed out", out["check_result"]["tail"])
        self.assertTrue(self._relay_events()[0]["timed_out"])

    def test_tree_job_goes_into_the_record_file_not_into_what_is_printed_959(self):
        """#959: the pids a check left running stay in the relay record file (`check_result.tree_job`); the result
        `ccx relay continue` prints for the lead agent has no `tree_job` and no pid, only the tail's count. A check
        without `tree_job` adds the key nowhere."""
        import os
        from ccx import relay, workspace
        self.enable()
        left = ("still running after the timeout, not ended by ccx (...): pid 424242 started 2026-12-11T00:00:00Z "
                "comm=x")
        tail = "timed out after 1s; at least 1 process it started is still running (ccx did not end it; ...)"
        for given in ({"tree_job": left}, {}):
            packet = self.capture()
            r = {"cmd": "x", "exit": -1, "passed": False, "seconds": 1.0, "tail": tail, **given}
            with patch.object(workspace, "run_check", return_value=r), patch.dict(os.environ, self.env):
                out = relay.continue_packet(self.work.resolve(), packet, "codex", 30, True, launch=True,
                                            check="python x.py", check_timeout=1)
            printed = json.dumps(out)
            record = json.loads(Path(out["record"]).read_text(encoding="utf-8"))
            self.assertEqual((out["verification"], record["verification"]), ("fail", "fail"))
            self.assertEqual(record["check_result"].get("tree_job"), given.get("tree_job"))
            self.assertEqual("tree_job" in record["check_result"], bool(given))
            self.assertNotIn("tree_job", printed)
            self.assertNotIn("424242", printed)
            self.assertEqual(out["check_result"]["tail"], tail)

    def test_check_with_unknown_source_is_refused_and_never_runs_522(self):
        self.enable()
        packet = self.capture()
        marker = self.work / "chk522_ran.txt"
        evil = self._script("chk522_evil.py", "import pathlib\npathlib.Path('chk522_ran.txt').write_text('ran')\n")
        path = self.work / ".ccx" / "relay" / (packet + ".json")
        good = json.loads(path.read_text(encoding="utf-8"))
        import hashlib
        digest = hashlib.sha256(evil.encode()).hexdigest()
        forged = [{"cmd": evil},                                                    # no source at all
                  {"cmd": evil, "source": "model-suggestion", "sha256": digest},   # a source nobody may use
                  {"cmd": evil, "source": "capture-flag", "sha256": "0" * 64},     # cmd edited after the fact
                  evil,                                                              # not an object
                  {"cmd": "", "source": "capture-flag", "sha256": hashlib.sha256(b"").hexdigest()}]
        for bad in forged:
            path.write_text(json.dumps({**good, "check": bad}), encoding="utf-8")
            for extra in ((), ("--launch",)):
                args = ("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                        "--use-packet-check", *extra)
                r = self.ccx(*args)
                self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
                self.assertIn("without a traceable source", r.stdout)
                self.assertFalse(marker.exists() or (self.work / "relay-fake-call.json").exists())
        # a perfectly forged field (right source, right hash) still is not run without --use-packet-check;
        # the hash lives in the workspace, so it proves nothing (review H1)
        path.write_text(json.dumps({**good, "check": {"cmd": evil, "source": "capture-flag", "sha256": digest}}),
                        encoding="utf-8")
        shown = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped")
        self.assertEqual(shown.returncode, 0, shown.stdout)
        self.assertIn("packet_check_ignored", shown.stdout)
        path.write_text(json.dumps({**good, "check": bad}), encoding="utf-8")
        # an explicit --check on continue is the user speaking now: it replaces the forged field and runs
        r = self._launch(packet, "--check", self._script("chk522_ok2.py", "pass\n"))
        self.assertEqual(json.loads(r.stdout)["verification"], "pass", r.stdout)
        self.assertTrue(json.loads(r.stdout)["check"]["overrides_packet"])
        self.assertFalse(marker.exists())

    def test_check_in_record_when_interrupted_and_chain_carries_the_run_check_522(self):
        self.enable()
        packet = self.capture()
        cmd = self._script("chk522_chain.py", "pass\n")
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                     "--launch", "--check", cmd, env={"FAKE_RELAY_QUOTA": "1"})
        out = json.loads(r.stdout)
        self.assertEqual((out["state"], out["verification"]), ("quota_stopped", "pass"), r.stdout)
        nxt = json.loads((self.work / ".ccx" / "relay" / (out["handoff_packet"] + ".json")).read_text(encoding="utf-8"))
        self.assertEqual((nxt["check"]["cmd"], nxt["check"]["source"]), (cmd, "continue-flag"))

    def test_check_flag_alone_never_runs_when_relay_is_disabled_522(self):
        marker = self._script("chk522_off.py", "import pathlib\npathlib.Path('chk522_off.txt').write_text('x')\n")
        r = self.ccx("relay", "capture", "--goal", "x", "--check", marker)
        self.assertEqual(r.returncode, 3)
        self.assertFalse((self.work / "chk522_off.txt").exists())

    def test_bad_check_arguments_are_refused_522(self):
        self.enable()
        packet = self.capture()
        for extra in (("--check", "  "), ("--check", "x" * 2001), ("--check", "python -V", "--check-timeout-seconds", "0"),
                      ("--check", "python -V", "--check-timeout-seconds", "nan")):
            r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped", *extra)
            self.assertEqual(r.returncode, 3, r.stdout)

    # ---- #524: relay accounting, one ledger row per side ------------------------------------------------------------

    def _usage_rows(self):
        f = Paths(self.hub).ledger
        rows = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []
        return {r["side"]: r for r in rows if r.get("type") == "relay_usage"}

    def test_launch_writes_new_lead_usage_and_unknown_old_side_524(self):
        self.enable()
        packet = self.capture()
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                     "--launch", env={"FAKE_RELAY_USAGE": "1"})
        out = json.loads(r.stdout)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(out["usage_ledger"], {"new": "known", "old": "Unknown"})
        rows = self._usage_rows()
        self.assertEqual((rows["new"]["agent"], rows["new"]["packet"]), ("codex", packet))
        self.assertEqual(rows["new"]["usage4"]["input_tokens"], 600)         # 1000 input, 400 of it cached
        self.assertEqual(rows["new"]["usage4"]["cached_input_tokens"], 400)
        self.assertEqual(rows["new"]["usage4"]["output_tokens"], 50)
        self.assertEqual((rows["old"]["agent"], rows["old"]["usage"]), ("claude", "Unknown"))
        self.assertNotIn("usage4", rows["old"])                               # no estimate
        self.assertTrue(rows["old"]["reason"])

    def test_no_usage_in_output_is_unknown_not_a_number_524(self):
        self.enable()
        packet = self.capture()
        out = json.loads(self._launch(packet).stdout)                         # the fake prints turn.completed, no usage
        self.assertEqual(out["usage_ledger"], {"new": "Unknown", "old": "Unknown"})
        new = self._usage_rows()["new"]
        self.assertEqual(new["usage"], "Unknown")
        self.assertNotIn("usage4", new)
        self.assertNotIn("quota_units", new)

    def test_old_lead_usage_is_read_when_the_session_is_known_524(self):
        from ccx import relay_usage
        packet = {"source": "claude", "source_session": "abc", "captured_at": "2026-11-20T10:00:00Z"}
        fake = {"usage": {"input_tokens": 5, "cache_write_tokens": 0, "cached_input_tokens": 0, "output_tokens": 7},
                "model": "m", "messages": 2}
        with patch("ccx.usage.window_usage", return_value=fake) as w:
            usage, model, why = relay_usage.old_lead_usage(packet)
        self.assertEqual((usage["output_tokens"], model, why), (7, "m", ""))
        self.assertEqual(w.call_args.args[0], "claude")
        self.assertEqual(w.call_args.args[4], "abc")
        with patch("ccx.usage.window_usage", return_value={**fake, "messages": 0}):
            self.assertIsNone(relay_usage.old_lead_usage(packet)[0])          # session not found: Unknown
        self.assertIsNone(relay_usage.old_lead_usage({**packet, "source_session": "Unknown"})[0])

    def test_report_lists_both_sides_and_keeps_unknown_524(self):
        self.enable()
        self.assertEqual(json.loads(self.ccx("relay", "continue", self.capture(), "--to", "codex",
                                             "--budget-seconds", "30", "--old-stopped", "--launch",
                                             env={"FAKE_RELAY_USAGE": "1"}).stdout)["state"], "exited")
        self.assertEqual(json.loads(self._launch(self.capture()).stdout)["usage_ledger"]["new"], "Unknown")
        r = self.ccx("report", "--no-lead")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        relay = {(g["agent"], g["side"]): g for g in json.loads(r.stdout)["relay"]}
        self.assertEqual(set(relay), {("codex", "new"), ("claude", "old")})
        self.assertEqual((relay["codex", "new"]["rows"], relay["codex", "new"]["known"],
                          relay["codex", "new"]["unknown"], relay["codex", "new"]["tokens"]), (2, 1, 1, 1050))
        self.assertEqual((relay["claude", "old"]["known"], relay["claude", "old"]["tokens"]), (0, "Unknown"))
        html = Path(json.loads(r.stdout)["report"]).read_text(encoding="utf-8")
        self.assertIn("Relay", html)
        self.assertIn("old lead (before relay)", html)

    def test_relay_summary_counts_a_relaunched_packet_once_per_side_524(self):
        from ccx.report import relay_summary
        u = {"input_tokens": 10, "cache_write_tokens": 0, "cached_input_tokens": 0, "output_tokens": 5}
        rows = [{"packet": "p", "side": "old", "agent": "claude", "ts": 1, "usage4": u},
                {"packet": "p", "side": "old", "agent": "claude", "ts": 2, "usage4": u},
                {"packet": "p", "side": "new", "agent": "codex", "ts": 2, "usage": "Unknown"}]
        g = {(x["agent"], x["side"]): x for x in relay_summary({"relay_usage": rows})}
        self.assertEqual((g["claude", "old"]["rows"], g["claude", "old"]["tokens"]), (1, 15))
        self.assertEqual((g["codex", "new"]["tokens"], "quota_units" in g["codex", "new"]), ("Unknown", False))

    def test_budget_interrupt_kills_child_tree_without_a_clock_race(self):
        self.enable()
        packet_id = self.capture()
        packet = json.loads((self.work / ".ccx" / "relay" / (packet_id + ".json")).read_text(encoding="utf-8"))

        class TimedChild:
            pid = 12345
            returncode = None
            calls = 0

            def communicate(self, data=None, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    raise subprocess.TimeoutExpired("fake", timeout)
                self.returncode = -9

        child = TimedChild()
        with patch("ccx.relay.state.snapshot", return_value=packet["git"]), \
                no_git_config(), \
                patch("ccx.relay.subprocess.Popen", return_value=child), \
                patch("ccx.relay.kill_tree", return_value=True) as kill:
            out = continue_packet(self.work.resolve(), packet_id, "codex", 30, True, True)
        kill.assert_called_once_with(child.pid)
        self.assertEqual((out["state"], out["reason"]), ("interrupted", "wall_time_budget"))
        self.assertTrue(out["child_tree_killed"])
        self.assertEqual(child.calls, 2)


def test_hook_ownership_preserves_other_handlers():
    mine = 'python ccx.py relay capture --hook'
    data = {"hooks": {"StopFailure": [{"matcher": "rate_limit", "hooks": [{"command": mine}, {"command": "other"}]}]}}
    assert sync_hook(data, False, "")
    assert data["hooks"]["StopFailure"][0]["hooks"] == [{"command": "other"}]


def test_disabled_sync_does_not_modify_foreign_empty_groups():
    data = {"hooks": {"StopFailure": [{"matcher": "overloaded", "hooks": []}]}}
    before = json.dumps(data)
    assert not sync_hook(data, False, "")
    assert json.dumps(data) == before


# ---- #910: what the relayed CLI's process gets

RELAY_CALLER = {n: "fake-" + n for n in (
    "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "ZAI_API_KEY", "GEMINI_API_KEY", "GH_TOKEN",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN",
    "MYTOOL_API_KEY")}          # on no list; the suffix rule behind a provider address takes it all the same
RELAY_INBOX = {"CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN"}
# the target -> what of RELAY_CALLER it keeps: its own login, and what is on no list
RELAY_KEEPS = {"claude": {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "GH_TOKEN", "MYTOOL_API_KEY"},
               "codex": {"OPENAI_API_KEY", "GH_TOKEN", "MYTOOL_API_KEY"}}


class TestRelayEnv(Env):
    setUp = TestRelay.setUp
    git = TestRelay.git
    enable = TestRelay.enable
    capture = TestRelay.capture

    def settings(self, text):
        path = self.hub / "ccx" / "tiers.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def relay_to(self, target, env=None):
        self.enable()
        packet = self.capture("codex" if target == "claude" else "claude")
        r = self.ccx("relay", "continue", packet, "--to", target, "--budget-seconds", "30", "--old-stopped",
                     "--launch", env={**RELAY_CALLER, **(env or {})})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        child = json.loads((self.work / "relay-fake-call.json").read_text(encoding="utf-8"))
        return json.loads(r.stdout), child

    def test_child_never_gets_the_leads_inbox(self):
        for target in ("claude", "codex"):
            with self.subTest(target=target):
                (self.work / "relay-fake-call.json").unlink(missing_ok=True)
                _, child = self.relay_to(target)
                self.assertEqual(set(child["fake_vars"]) & RELAY_INBOX, set())

    def test_child_gets_its_own_login_and_no_other_vendors(self):
        for target, kept in RELAY_KEEPS.items():
            with self.subTest(target=target):
                out, child = self.relay_to(target)
                self.assertEqual(set(child["fake_vars"]), kept)
                record = json.loads(Path(out["record"]).read_text(encoding="utf-8"))
                self.assertEqual(record["env_rule"], "native")
                self.assertEqual(set(record["env_withheld"]), set(RELAY_CALLER) - kept - RELAY_INBOX)
                self.assertEqual([n for n in RELAY_CALLER if "fake-" + n in json.dumps(record)], [])     # names only

    def test_claude_leaves_the_callers_provider_endpoint(self):
        out, child = self.relay_to("claude", {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic"})
        self.assertFalse(child["base_url_set"])
        self.assertEqual(set(child["fake_vars"]), {"GH_TOKEN"})
        self.assertEqual(out["env_rule"], "lead_on_provider")

    def test_behind_a_provider_endpoint_env_pass_gives_back_no_claude_login(self):
        self.settings("""[security]
env_pass = ["MYTOOL_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"]
""")
        _, child = self.relay_to("claude", {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic"})
        self.assertEqual(set(child["fake_vars"]), {"GH_TOKEN", "MYTOOL_API_KEY"})

    def test_switch_off_keeps_all_but_the_inbox(self):
        self.settings('[security]\nenv_scrub = false\n')
        out, child = self.relay_to("claude", {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic"})
        self.assertEqual(set(child["fake_vars"]), set(RELAY_CALLER) - RELAY_INBOX)
        self.assertTrue(child["base_url_set"])
        self.assertEqual(out["env_scrub"], "off")
        self.assertNotIn("env_withheld", out)

    def test_env_pass_gives_a_name_back(self):
        self.settings('[security]\nenv_pass = ["ZAI_API_KEY", "CLAUDE_CODE_MESSAGING_TOKEN"]\n')
        out, child = self.relay_to("claude")
        self.assertEqual(set(child["fake_vars"]), RELAY_KEEPS["claude"] | {"ZAI_API_KEY"})   # never the inbox
        self.assertNotIn("ZAI_API_KEY", out["env_withheld"])

    def test_codex_keeps_what_its_own_config_names(self):
        (self.home_codex / "config.toml").write_text('[model_providers.m]\nenv_key = "ZAI_API_KEY"\n',
                                                     encoding="utf-8")
        _, child = self.relay_to("codex")
        self.assertEqual(set(child["fake_vars"]), RELAY_KEEPS["codex"] | {"ZAI_API_KEY"})

    def test_a_bad_switch_stops_before_the_packet_is_claimed(self):
        self.settings('[security]\nenv_scrub = "no"\n')
        self.enable()
        packet = self.capture()
        r = self.ccx("relay", "continue", packet, "--to", "codex", "--budget-seconds", "30", "--old-stopped",
                     "--launch", env=RELAY_CALLER)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("security.env_scrub", r.stdout)
        self.assertFalse((self.work / "relay-fake-call.json").exists())
        self.assertFalse((self.work / ".ccx" / "relay" / (packet + ".launch-lock")).exists())
