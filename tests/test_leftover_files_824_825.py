"""#824: no empty cursor files, `.ccx/seen/` ignores itself. #825: a StopFailure hook firing again for the same session
updates its packet instead of writing a new one. Fake CLIs only; every directory is a temporary one."""
import json
import os
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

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

    def cap(self, evidence=UNCONFIRMED, context=None, session="s825", source="claude"):
        return relay_state.capture(self.work, source, session, dict(evidence), context or {},
                                   merge_window=relay_state.MERGE_WINDOW_SECONDS)

    def packets(self):
        return [p for p in self.folder.glob("*.json")
                if not p.name.startswith("context-") and ".notification" not in p.name and ".continue-" not in p.name]

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))


class TestPacketMerge825(RelayBase):
    def test_a_repeat_updates_the_same_packet(self):
        first, p1 = self.cap(context={"goal": "G", "progress": "P", "next_step": "N"})
        second, p2 = self.cap(context={"goal": "G"})
        self.assertEqual((first, p1["id"]), (second, p2["id"]))
        self.assertEqual(len(self.packets()), 1)
        saved = self.read(first)
        self.assertEqual((saved["repeats"], saved["goal"]), (2, "G"))
        self.assertEqual(saved["first_captured_at"], p1["captured_at"])

    def test_one_interruption_gives_one_packet_without_repeats_field(self):
        path, packet = self.cap()
        self.assertEqual(len(self.packets()), 1)
        self.assertNotIn("repeats", self.read(path))

    def test_fuller_old_packet_is_not_overwritten_by_unknown(self):
        path, _ = self.cap(context={"goal": "G", "progress": "P", "next_step": "N"})
        self.cap(context={})
        saved = self.read(path)
        self.assertEqual((saved["goal"], saved["progress"], saved["next_step"]), ("G", "P", "N"))

    def test_new_content_replaces_unknown(self):
        path, _ = self.cap()
        self.cap(context={"goal": "later goal"})
        self.assertEqual(self.read(path)["goal"], "later goal")

    def test_a_failed_snapshot_does_not_replace_a_good_one(self):
        path, p1 = self.cap(context={"goal": "G"})
        with mock.patch.object(relay_state, "snapshot", return_value=dict(BAD_GIT)):
            self.cap()
        saved = self.read(path)
        self.assertEqual(saved["git"]["head"], p1["git"]["head"])
        self.assertNotIn("snapshot_status", saved["git"])

    def test_confirmed_quota_is_not_lowered_by_an_unconfirmed_repeat(self):
        path, _ = self.cap(CONFIRMED, {"goal": "G"})
        before = self.read(path)["captured_at"]
        self.cap(UNCONFIRMED)
        saved = self.read(path)
        self.assertEqual((saved["state"], saved["quota_signal"]["kind"], saved["captured_at"]),
                         ("quota_stopped", "quota", before))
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
        again, _ = self.cap()
        self.assertNotEqual(again, path)

    def test_another_head_or_session_or_unknown_session_gets_its_own_packet(self):
        path, _ = self.cap()
        self.assertNotEqual(self.cap(session="other")[0], path)
        self.assertNotEqual(self.cap(session="Unknown")[0], path)
        self.assertNotEqual(self.cap(session="Unknown")[0], self.cap(session="Unknown")[0])
        (self.work / "tracked.txt").write_text("changed\n", encoding="utf-8")
        git(self.work, "commit", "-q", "-am", "second")
        self.assertNotEqual(self.cap()[0], path)

    def test_a_packet_of_a_manual_capture_is_not_merged_into(self):
        path, _ = self.cap({"kind": "unknown", "source": "manual"}, {"goal": "G"})
        self.assertNotEqual(self.cap()[0], path)

    def test_a_held_lock_costs_a_duplicate_never_a_packet(self):
        path, _ = self.cap()
        (self.folder / ".capture.lock").write_text("", encoding="utf-8")
        with mock.patch.object(relay_state, "_LOCK_WAIT", 0.1):
            again, _ = self.cap()
        self.assertNotEqual(again, path)
        self.assertEqual(len(self.packets()), 2)
        self.assertTrue((self.folder / ".capture.lock").exists())      # not ours: not removed

    def test_a_stale_lock_is_taken_over(self):
        path, _ = self.cap()
        lock = self.folder / ".capture.lock"
        lock.write_text("", encoding="utf-8")
        old = time.time() - 600
        os.utime(lock, (old, old))
        again, _ = self.cap()
        self.assertEqual(again, path)
        self.assertFalse(lock.exists())

    def test_without_claude_the_same_applies(self):
        path, _ = self.cap(source="codex", context={"goal": "G"})
        again, _ = self.cap(source="codex")
        self.assertEqual(again, path)
        self.assertNotEqual(self.cap(source="claude")[0], path)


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

    def test_the_relay_folder_ignores_its_own_lock_and_packets(self):
        self.hook()
        self.assertEqual(git(self.work, "status", "--porcelain", "--untracked-files=all").strip(), "")


if __name__ == "__main__":
    unittest.main()
