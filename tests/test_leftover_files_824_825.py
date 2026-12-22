"""#824: no empty cursor files, `.ccx/seen/` ignores itself. #825: a StopFailure hook firing again for the same session
updates its packet instead of writing a new one. Fake CLIs only; every directory is a temporary one."""
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import pytest
from test_ccx import Env
from test_incremental_hook import DeltaBase
from ccx import context_share as cs
from ccx import relay_state

UNCONFIRMED = {"kind": "rate_limit_unconfirmed", "source": "StopFailure"}
CONFIRMED = {"kind": "quota", "source": "StopFailure", "usage_confirmed": True}
BAD_GIT = {"head": "Unknown", "uncommitted": [], "diffstat": "", "staged_diffstat": "", "snapshot_status": "Unknown"}


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout


class TestSeenFolder824(DeltaBase):
    def seen_files(self):
        folder = self.root / ".ccx" / "seen"
        return sorted(p.name for p in folder.glob("others.*")) if folder.exists() else []

    def test_nothing_to_remember_leaves_no_file(self):
        self.rollout.unlink()                     # no other tool has a session here
        self.assertEqual(cs.turn_delta(self.p, self.root, "claude:x"), "")
        self.assertEqual(self.seen_files(), [])
        self.assertFalse((self.root / ".ccx" / "seen").exists())

    def test_a_cursor_with_content_is_written_with_its_own_ignore(self):
        self.add(self.line("UserMessage", "请把接口改成新的做法，不要再用旧的"))
        self.assertIn("person asked", cs.turn_delta(self.p, self.root, "claude:x"))
        self.assertEqual(self.seen_files(), ["others.claude_x.json"])
        self.assertEqual((self.root / ".ccx" / "seen" / ".gitignore").read_text(encoding="utf-8"), "*\n")

    def test_git_status_stays_clean_in_a_repo_that_does_not_ignore_ccx(self):
        git(self.root, "init", "-q")
        self.add(self.line("UserMessage", "请把接口改成新的做法，不要再用旧的"))
        cs.turn_delta(self.p, self.root, "claude:x")
        self.assertEqual(self.seen_files(), ["others.claude_x.json"])
        self.assertEqual(git(self.root, "status", "--porcelain", "--untracked-files=all").strip(), "")

    def test_an_unchanged_cursor_is_not_rewritten(self):
        self.add(self.line("UserMessage", "请把接口改成新的做法，不要再用旧的"))
        cs.turn_delta(self.p, self.root, "claude:x")
        with mock.patch.object(cs.tailread, "write_json") as write:
            self.assertEqual(cs.turn_delta(self.p, self.root, "claude:x"), "")
        write.assert_not_called()


class TestBoardSeen824(Env):
    def test_the_context_copy_folder_ignores_itself(self):
        from ccx import board
        root = self.work
        git(root, "init", "-q")
        (root / ".ccx").mkdir()
        (root / ".ccx" / "context.md").write_text("one\n", encoding="utf-8")
        board.context_changes(root, "claude:x")
        self.assertTrue((root / ".ccx" / "seen" / "context.claude.md").exists())
        self.assertEqual((root / ".ccx" / "seen" / ".gitignore").read_text(encoding="utf-8"), "*\n")
        self.assertEqual(git(root, "status", "--porcelain", "--untracked-files=all").strip(), "?? .ccx/context.md")


class RelayBase(Env):
    def setUp(self):
        super().setUp()
        git(self.work, "init", "-q")
        git(self.work, "config", "user.email", "test@example.invalid")
        git(self.work, "config", "user.name", "Test")
        (self.work / "tracked.txt").write_text("initial\n", encoding="utf-8")
        git(self.work, "add", ".")
        git(self.work, "commit", "-q", "-m", "initial")
        self.folder = relay_state.storage(self.work)
        # the merge window runs on the clock, so the packets' stamps are recent ones that differ from each other
        self.T1, self.T2, self.T3 = (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - s)) for s in (300, 200, 100))

    def cap(self, evidence=UNCONFIRMED, context=None, session="s825", source="claude", at=None, hook=True):
        window = relay_state.MERGE_WINDOW_SECONDS if hook else None
        with mock.patch.object(relay_state, "utc_now", return_value=at or relay_state.utc_now()):
            return relay_state.capture(self.work, source, session, dict(evidence), context or {}, merge_window=window)

    def cap_bad_git(self, **kw):
        with mock.patch.object(relay_state, "snapshot", return_value=dict(BAD_GIT)):
            return self.cap(**kw)

    def packets(self):
        return [p for p in self.folder.glob("*.json")
                if not p.name.startswith("context-") and ".notification" not in p.name and ".continue-" not in p.name]

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))


class TestPacketMerge825(RelayBase):
    def test_a_repeat_updates_the_same_packet(self):
        first, p1 = self.cap(context={"goal": "G", "progress": "P", "next_step": "N"}, at=self.T1)
        second, p2 = self.cap(context={"goal": "G"}, at=self.T2)
        self.assertEqual((first, p1["id"]), (second, p2["id"]))
        self.assertEqual(len(self.packets()), 1)
        saved = self.read(first)
        self.assertEqual((saved["repeats"], saved["goal"], saved["progress"]), (2, "G", "P"))
        self.assertEqual((saved["first_captured_at"], saved["last_seen_at"], saved["captured_at"]), (self.T1, self.T2, self.T2))

    def test_one_interruption_gives_one_packet_without_repeat_fields(self):
        path, packet = self.cap()
        self.assertEqual(len(self.packets()), 1)
        saved = self.read(path)
        self.assertNotIn("repeats", saved)
        self.assertNotIn("last_seen_at", saved)
        self.assertTrue(saved["by_hook"])

    def test_fuller_old_packet_is_not_overwritten_by_unknown(self):
        path, _ = self.cap(context={"goal": "G", "progress": "P", "next_step": "N"})
        self.cap(context={})
        saved = self.read(path)
        self.assertEqual((saved["goal"], saved["progress"], saved["next_step"]), ("G", "P", "N"))

    def test_new_content_replaces_unknown(self):
        path, _ = self.cap()
        self.cap(context={"goal": "later goal"})
        self.assertEqual(self.read(path)["goal"], "later goal")

    def test_a_failed_snapshot_changes_neither_git_nor_captured_at(self):
        path, p1 = self.cap(context={"goal": "G"}, at=self.T1)
        before = self.read(path)
        again, _ = self.cap_bad_git(at=self.T2)
        self.assertEqual(again, path)
        saved = self.read(path)
        self.assertEqual((saved["git"], saved["captured_at"], saved["goal"]), (before["git"], self.T1, "G"))
        self.assertEqual((saved["repeats"], saved["last_seen_at"]), (2, self.T2))
        self.assertEqual(len(self.packets()), 1)

    def test_an_incomplete_old_packet_and_an_incomplete_new_one_stay_two(self):
        path, _ = self.cap_bad_git()
        self.assertNotEqual(self.cap_bad_git()[0], path)
        self.assertEqual(len(self.packets()), 2)

    def test_a_complete_new_snapshot_replaces_an_incomplete_old_one(self):
        path, _ = self.cap_bad_git(at=self.T1)
        again, _ = self.cap(at=self.T2)
        self.assertEqual(again, path)
        saved = self.read(path)
        self.assertEqual((saved["captured_at"], saved["git"]["head"] != "Unknown"), (self.T2, True))

    def test_an_incomplete_snapshot_with_news_gets_its_own_packet(self):
        path, _ = self.cap(UNCONFIRMED, {"goal": "G"})
        self.assertNotEqual(self.cap_bad_git(context={"progress": "new text"})[0], path)           # new text
        self.assertNotEqual(self.cap_bad_git(evidence=CONFIRMED)[0], path)                         # new confirmation

    def test_captured_at_always_belongs_to_the_git_part(self):
        path, _ = self.cap(at=self.T1)
        self.cap(at=self.T2)
        self.cap_bad_git(at=self.T3)
        saved = self.read(path)
        self.assertEqual((saved["captured_at"], saved["last_seen_at"], saved["repeats"]), (self.T2, self.T3, 3))
        self.assertEqual(saved["first_captured_at"], self.T1)

    def test_confirmed_quota_is_kept_by_an_unconfirmed_repeat(self):
        path, _ = self.cap(CONFIRMED, {"goal": "G"}, at=self.T1)
        self.cap(UNCONFIRMED, at=self.T2)
        saved = self.read(path)
        self.assertEqual((saved["state"], saved["quota_signal"]["kind"], saved["captured_at"]), ("quota_stopped", "quota", self.T2))
        self.cap_bad_git(evidence=UNCONFIRMED, at=self.T3)
        self.assertEqual(self.read(path)["quota_signal"]["kind"], "quota")
        self.assertEqual(len(self.packets()), 1)

    def test_a_confirmed_repeat_upgrades_an_unconfirmed_packet(self):
        path, p1 = self.cap(UNCONFIRMED, {"goal": "G"})
        self.cap(CONFIRMED)
        saved = self.read(path)
        self.assertEqual((saved["state"], saved["quota_signal"]["kind"]), ("quota_stopped", "quota"))
        self.assertIn(p1["id"], saved["continue_command"])
        self.assertIn("--old-stopped", saved["continue_command"])

    def test_a_packet_used_by_continue_is_left_alone(self):
        for marker in (".launch-lock", ".continue-abc.json"):
            with self.subTest(marker=marker):
                path, packet = self.cap(session="used" + marker)
                (self.folder / (packet["id"] + marker)).write_text("{}", encoding="utf-8")
                again, other = self.cap(session="used" + marker)
                self.assertNotEqual(again, path)
                self.assertNotIn("repeats", self.read(path))
                self.assertNotEqual(other["id"], packet["id"])

    def test_an_old_packet_is_not_merged(self):
        path, packet = self.cap()
        packet["captured_at"] = "2026-01-01T00:00:00Z"
        relay_state.atomic_json(path, packet)
        old = time.time() - 7200
        os.utime(path, (old, old))
        self.assertNotEqual(self.cap()[0], path)

    def test_another_head_or_session_or_unknown_session_gets_its_own_packet(self):
        path, _ = self.cap()
        self.assertNotEqual(self.cap(session="other")[0], path)
        self.assertNotEqual(self.cap(session="Unknown")[0], path)
        self.assertNotEqual(self.cap(session="Unknown")[0], self.cap(session="Unknown")[0])
        (self.work / "tracked.txt").write_text("changed\n", encoding="utf-8")
        git(self.work, "commit", "-q", "-am", "second")
        self.assertNotEqual(self.cap()[0], path)

    def test_a_manual_packet_is_never_merged_into_even_with_a_stopfailure_signal(self):
        inherited = {**UNCONFIRMED, "inherited_from": "abc"}       # what inherit_unconfirmed gives a manual capture
        path, _ = self.cap(inherited, {"goal": "G"}, hook=False)
        self.assertNotIn("by_hook", self.read(path))
        self.assertNotEqual(self.cap()[0], path)
        self.assertNotIn("repeats", self.read(path))

    def test_a_packet_from_before_the_hook_field_is_not_merged_into(self):
        path, packet = self.cap()
        packet.pop("by_hook")
        relay_state.atomic_json(path, packet)
        self.assertNotEqual(self.cap()[0], path)

    def test_a_held_lock_costs_a_duplicate_never_a_packet(self):
        from ccx import oslock
        path, _ = self.cap()
        holder = oslock.take(self.folder / ".capture.lock", 1, RuntimeError)
        try:
            with mock.patch.object(relay_state, "LOCK_WAIT", 0.1):
                again, _ = self.cap()
        finally:
            oslock.let_go(holder)
        self.assertNotEqual(again, path)
        self.assertEqual(len(self.packets()), 2)

    def test_the_lock_is_free_again_afterwards(self):
        from ccx import oslock
        self.cap()
        oslock.let_go(oslock.take(self.folder / ".capture.lock", 0.1, RuntimeError))

    def test_a_failed_replace_writes_a_packet_of_its_own_and_leaves_no_temp_file(self):
        """Windows refuses to replace a file another process has open. The same failure on any system: os.replace
        raises PermissionError for the old packet's path, however long the retry waits."""
        from ccx import ledger
        path, _ = self.cap(context={"goal": "G"}, at=self.T1)
        before = path.read_bytes()
        real = os.replace

        def refuse(src, dst):
            if Path(dst) == path:
                raise PermissionError("in use")
            return real(src, dst)
        with mock.patch.object(os, "replace", side_effect=refuse), mock.patch.object(ledger.time, "sleep"):
            again, other = self.cap(at=self.T2)
        self.assertNotEqual(again, path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(self.packets()), 2)
        self.assertEqual([p.name for p in self.folder.glob("*.tmp")], [])

    @unittest.skipUnless(os.name == "nt", "a reader keeping a file from being replaced is Windows behaviour")
    def test_an_open_reader_does_not_stop_the_update_on_windows(self):
        import threading
        path, _ = self.cap(context={"goal": "G"}, at=self.T1)
        reader = open(path, "rb")
        threading.Timer(0.4, reader.close).start()
        again, _ = self.cap(at=self.T2)
        self.assertEqual(again, path)
        self.assertEqual(self.read(path)["repeats"], 2)

    @unittest.skipUnless(os.name == "nt", "a reader keeping a file from being replaced is Windows behaviour")
    def test_a_reader_that_stays_open_on_windows_costs_a_duplicate_only(self):
        from ccx import ledger
        path, _ = self.cap(context={"goal": "G"}, at=self.T1)
        with open(path, "rb"), mock.patch.object(ledger.time, "sleep"):
            again, _ = self.cap(at=self.T2)
        self.assertNotEqual(again, path)
        self.assertEqual(len(self.packets()), 2)

    @pytest.mark.serial
    def test_the_hook_gives_up_on_a_busy_packet_within_about_a_second_and_a_half(self):
        path, _ = self.cap(context={"goal": "G"}, at=self.T1)
        real, seen = os.replace, []

        def refuse(src, dst):
            if Path(dst) == path:
                raise PermissionError("in use")
            return real(src, dst)
        began = time.monotonic()
        with mock.patch.object(os, "replace", side_effect=refuse):
            again, _ = relay_state.capture(self.work, "claude", "s825", dict(UNCONFIRMED), {}, merge_window=1800,
                                           after=lambda p, k, until: seen.append(until))
        self.assertNotEqual(again, path)
        self.assertLess(time.monotonic() - began, 2.8)           # the default 3 s retry of one replace alone is more
        self.assertEqual(len(seen), 1)
        self.assertIsNotNone(seen[0])                             # the notification write shares the same deadline

    def test_continue_still_launches_when_only_the_counters_changed(self):
        from ccx import relay
        path, packet = self.cap(context={"goal": "G"}, at=self.T1)
        stale = self.read(path)
        self.cap_bad_git(at=self.T2)                                 # a failed snapshot moves only repeats and last_seen_at
        self.assertEqual(self.read(path)["repeats"], 2)
        with mock.patch.object(relay, "known_writers", return_value={"known_live_writers": []}), \
                mock.patch.object(relay, "_child_env", return_value=({}, {})), \
                mock.patch.object(relay.childenv, "check"), \
                mock.patch.object(relay.subprocess, "Popen", side_effect=RuntimeError("stop here")):
            with self.assertRaises(RuntimeError):                    # got as far as starting the child: not refused
                relay._launch(self.work, packet["id"], "codex", 5, path, stale, {}, "prompt", ["x"], {})

    def test_without_claude_the_same_applies(self):
        path, _ = self.cap(source="codex", context={"goal": "G"})
        again, _ = self.cap(source="codex")
        self.assertEqual(again, path)
        self.assertNotEqual(self.cap(source="claude")[0], path)

    def test_continue_refuses_a_packet_a_hook_changed_after_it_was_read(self):
        from ccx import relay
        path, packet = self.cap(context={"goal": "G"}, at=self.T1)
        stale = self.read(path)
        self.cap(at=self.T2)                                              # the hook updates the packet
        with mock.patch.object(relay, "known_writers", return_value={"known_live_writers": []}), \
                mock.patch.object(relay, "_child_env", return_value=({}, {})), \
                mock.patch.object(relay.childenv, "check"):
            with self.assertRaises(ValueError) as caught:
                relay._launch(self.work, packet["id"], "codex", 5, path, stale, {}, "prompt", ["x"], {})
        self.assertIn("updated", str(caught.exception))
        self.assertFalse(path.with_suffix(".launch-lock").exists())


class TestHookProcesses825(RelayBase):
    def hook(self, session="hook825"):
        event = {"hook_event_name": "StopFailure", "error": "rate_limit", "session_id": session, "cwd": str(self.work)}
        r = self.ccx("relay", "capture", "--hook", stdin=json.dumps(event))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return json.loads(r.stdout)["relay"]

    def setUp(self):
        super().setUp()
        r = self.ccx("config", "set", "relay.enabled", "true")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def notifications(self):
        return list(self.folder.glob("*.notification.json"))

    def test_one_interruption_one_packet_one_notice(self):
        notice = self.hook()
        self.assertEqual(len(self.packets()), 1)
        self.assertEqual([p.name for p in self.notifications()], [notice["packet"] + ".notification.json"])

    def test_repeated_hooks_keep_one_packet_and_one_notice(self):
        ids = {self.hook()["packet"] for _ in range(3)}
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(self.packets()), 1)
        self.assertEqual(len(self.notifications()), 1)
        self.assertEqual(self.read(self.packets()[0])["repeats"], 3)

    def test_hooks_started_together_lose_nothing_and_write_one_packet(self):
        with ThreadPoolExecutor(6) as pool:
            notices = list(pool.map(lambda _: self.hook("together"), range(6)))
        self.assertEqual(len({n["packet"] for n in notices}), 1)
        self.assertEqual(len(self.packets()), 1)
        self.assertEqual(len(self.notifications()), 1)
        saved = self.read(self.packets()[0])          # parses: nothing half written
        self.assertEqual(saved["repeats"], 6)
        self.assertEqual(json.loads(self.notifications()[0].read_text(encoding="utf-8"))["packet"], saved["id"])

    def test_a_manual_capture_between_two_hooks_is_left_alone(self):
        """The commonest path: the manual packet inherits the StopFailure signal, so it looks like the hook's."""
        first = self.hook("mixed")["packet"]
        r = self.ccx("relay", "capture", "--goal", "by hand", "--session-id", "mixed")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        manual = json.loads(r.stdout)["packet"]
        self.assertNotEqual(manual, first)
        self.assertEqual(self.hook("mixed")["packet"], first)
        self.assertEqual(len(self.packets()), 2)
        self.assertNotIn("repeats", self.read(self.folder / (manual + ".json")))
        self.assertEqual(self.read(self.folder / (first + ".json"))["repeats"], 2)

    def test_the_relay_folder_ignores_its_own_lock_and_packets(self):
        self.hook()
        self.assertEqual(git(self.work, "status", "--porcelain", "--untracked-files=all").strip(), "")


if __name__ == "__main__":
    unittest.main()
