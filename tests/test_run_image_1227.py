"""#2178. Generate every attachment here. The only CLIs that may see them are the fakes."""
import base64
import json
import os
import struct
import zlib
from pathlib import Path
from unittest import mock

import pytest

from test_adapters import AdapterEnv

from ccx import delegate, images, queue, same_task
from ccx.cli import parse
from ccx.commands.delegation import _image_files, dispatch_op


def png(pixel=b"\x23\x45\x67"):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" + pixel)) + chunk(b"IEND", b""))


READ = ("--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read")


def attached(call):
    args = call["argv"]
    return [args[i + 1] for i, opt in enumerate(args) if opt == "--image"]


class TestImageInput(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.shot = self.work / "shot.png"
        self.shot.write_bytes(png())

    def refused(self, *args, why="--image"):
        count = len(self.calls())
        result = self.ccx(*args)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(why, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(len(self.calls()), count)

    def test_each_turn_sends_only_its_explicit_files(self):
        folder = self.work / "project"
        folder.mkdir()
        a, b = folder / "one shot.png", folder / "二.PNG"
        a.write_bytes(png())
        b.write_bytes(png(b"\0\1\2"))
        echo = "data:image/png;base64," + base64.b64encode(png()).decode()
        out = self.j("run", *READ, "--cwd", "project", "--image", a.name, "--image", str(b), "Describe both",
                     env={"FAKE_ERROR_EVENT": echo, "FAKE_SUMMARY": "The answer " + echo})
        self.assertNotIn(echo, out["summary"])
        self.assertIn("The answer", out["summary"])
        rid = out["run_id"]
        rec = self.rec(rid)
        self.assertEqual(rec["images"], [a.name, b.name])
        self.assertEqual(out["image_input"]["count"], 2)
        first = self.calls()[-1]
        self.assertEqual(attached(first), [str(a.resolve()), str(b.resolve())])
        self.assertNotIn(a.name, first["prompt"])
        self.assertEqual(first["argv"][-1], "-")
        self.assertIn('sandbox_mode="read-only"', first["argv"])
        self.assertIn("multi_agent", first["argv"])
        self.assertNotIn("--add-dir", first["argv"])
        self.j("resume", rid, "--image", b.name, "Read it again")
        second = self.calls()[-1]
        self.assertEqual(second["argv"][:3], ["exec", "resume", rec["session_id"]])
        self.assertEqual(attached(second), [str(b.resolve())])
        for f in (self.hub / "ccx" / "runs").rglob("*"):
            if f.is_file():
                saved = f.read_bytes()
                for picture in (a, b):
                    self.assertNotIn(picture.read_bytes(), saved, f)
                    self.assertNotIn(base64.b64encode(picture.read_bytes()), saved, f)

    def test_same_session_retry_sends_it_again(self):
        out = self.j("run", *READ, "--image", self.shot.name, "Inspect", env={"FAKE_STATUS": "blocked_then_done"})
        self.assertEqual(out["status"], "done")
        first, again = self.calls()
        self.assertEqual(again["argv"][:2], ["exec", "resume"])
        self.assertEqual(attached(first), [str(self.shot.resolve())])
        self.assertEqual(attached(again), attached(first))

    def test_changed_file_stops_write_retry(self):
        out = self.j("run", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "off",
                     "--image", self.shot.name, "Fix the button", code=2,
                     env={"FAKE_STATUS": "blocked_then_done", "FAKE_WRITE": "shot.png=different"})
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("--image", self.rec(out["run_id"])["error"])
        self.assertIn("changed", self.rec(out["run_id"])["error"])

    def test_quota_does_not_switch_or_offer_a_relay(self):
        out = self.j("run", *READ, "--image", self.shot.name, "Inspect", code=2, env={"FAKE_STATUS_CODEX": "quota"})
        rec = self.rec(out["run_id"])
        self.assertEqual([c["agent"] for c in self.calls()], ["codex"])
        self.assertTrue(rec["no_fallback"])
        self.assertIn("--image", json.dumps(rec["quota_no_switch"]))
        self.assertNotIn("relay", rec)

    def test_never_share_through_implicit_reuse_or_handoff(self):
        self.env["CCX_LEAD_SESSION"] = "synthetic-lead"
        self.j("run", *READ, "Read the code")
        rid = self.j("run", *READ, "--image", self.shot.name, "See the button")["run_id"]
        self.refused("resume", rid, "Continue")
        self.refused("run", "--after", rid, "--to", "claude", "Finish")
        sid = self.rec(rid)["session_id"]
        self.refused("run", "--to", "claude", "--carry-on", f"codex:{sid}", "--old-stopped", "Finish")
        self.j("run", *READ, "Unrelated")
        self.assertEqual([attached(c) for c in self.calls()], [[], [str(self.shot.resolve())], []])
        self.assertTrue(all("resume" not in c["argv"] for c in self.calls()))

    def test_no_start_on_bad_file_or_unsupported_route(self):
        self.refused("run", *READ, "--image", "missing.png", "Check", why="cannot be read")
        self.refused("run", "--to", "claude", "--image", self.shot.name, "Check", why="--to codex")
        self.refused("run", "--provider", "deepseek", "--image", self.shot.name, "Check", why="--provider")
        self.refused("run", *READ, "--image", self.shot.name, "--bg", "Check", why="--bg")
        self.refused("run", "--to", "codex", "--mode", "write", "--image", self.shot.name, "Fix", why="review")
        self.refused("run", *READ, "--image", self.shot.name, "--review", "on", "Check", why="review")
        out = self.j("run", *READ, "--dry-run", "--image", self.shot.name, "Inspect")
        self.assertEqual(out["image_input"]["channel"], "codex --image")
        self.assertEqual(self.calls(), [])

    def test_resume_checks_the_real_owner_and_root(self):
        rid = self.j("run", "--to", "claude", "--mode", "read", "--tier", "T2", "Inspect")["run_id"]
        self.refused("resume", rid, "--image", self.shot.name, "Again", why="Codex session")
        sub = self.work / "project"
        sub.mkdir()
        rid = self.j("run", *READ, "--cwd", str(sub), "Read")["run_id"]
        self.refused("resume", rid, "--image", str(self.shot), "Inspect", why="inside")
        (sub / "detail.png").write_bytes(png())
        self.j("resume", rid, "--image", "detail.png", "Inspect")
        self.assertEqual(attached(self.calls()[-1]), [str((sub / "detail.png").resolve())])
        self.refused("resume", rid, "Text follow-up using the earlier id")

    def test_plans_fail_before_adding_or_starting_even_the_first_piece(self):
        plan = self.work / "plan.json"
        plan.write_text(json.dumps({"tasks": [{"id": "a", "brief": "Read first", "mode": "read", "to": "codex"},
                                             {"id": "b", "brief": "Read second", "images": ["shot.png"]}]}),
                        encoding="utf-8")
        self.refused("q", "add", "--plan", str(plan), why="image inputs")
        self.assertFalse(queue.load(self.work)["items"])
        self.refused("batch", str(plan), why="image inputs")


def test_check_local_files_and_recheck_the_same_content(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    shot = root / "image.png"
    outside = tmp_path / "outside.png"
    outside.write_bytes(png())
    for name in (str(outside), "../outside.png", "a,b.png", ".ccx/image.png", "https://example.org/p.png"):
        with pytest.raises(ValueError, match="inside"):
            images.check(root, [name])
    with pytest.raises(ValueError, match="at most 4"):
        images.check(root, [shot.name] * 5)
    (root / "dir.png").mkdir()
    with pytest.raises(ValueError, match="regular file"):
        images.check(root, ["dir.png"])
    shot.hardlink_to(outside)
    with pytest.raises(ValueError, match="links"):
        images.check(root, [shot.name])
    shot.unlink()
    try:
        shot.symlink_to(outside)
    except OSError:
        if os.name != "nt":
            raise
    else:
        with pytest.raises(ValueError, match="links"):
            images.check(root, [shot.name])
        shot.unlink()
    shot.write_bytes(png())
    with mock.patch.object(Path, "open", side_effect=PermissionError("denied")):
        with pytest.raises(ValueError, match="cannot be read"):
            images.check(root, [shot.name])
    files = images.check(root, [shot.name])
    shot.write_bytes(png(b"\x21\x22\x23"))
    assert "changed" in images.before_launch(files, root, "codex", None, {"attempts": []})


def test_only_bounded_png_files(tmp_path):
    picture = tmp_path / "wrong.jpg"
    picture.write_bytes(png())
    with pytest.raises(ValueError, match="png"):
        images.check(tmp_path, [picture.name])
    for raw in (b"", b"unrelated", png()[:33], png() + b"more", png(b"\x00"), b"X" * (5 * 1024**2 + 1)):
        (tmp_path / "shot.png").write_bytes(raw)
        with pytest.raises(ValueError, match="--image"):
            images.check(tmp_path, ["shot.png"])


def test_duplicate_suppression_distinguishes_the_picture(tmp_path):
    def key(*args):
        a = parse(["run", *READ, "--cwd", str(tmp_path), *args, "Inspect"])
        a._image_files = _image_files(a)
        op = dispatch_op(a, tmp_path, brief="Inspect")
        return same_task.key(a, "Inspect"), op["payload"].get("images")

    shot = tmp_path / "x.png"
    shot.write_bytes(png())
    first = key("--image", shot.name)
    assert first == key("--image", str(shot))
    assert first != key()
    shot.write_bytes(png(b"\x01\x02\x03"))
    changed = key("--image", shot.name)
    assert first[0] != changed[0]
    assert first[1] != changed[1]


def test_sends_no_text_only_packet_even_when_relay_is_available(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(png())
    req = delegate.Request(to="codex", brief="Review", images=images.check(tmp_path, [shot.name]))
    with mock.patch("ccx.relay.capture_from_run", return_value=None) as capture:
        delegate._quota_relay(req, tmp_path, "session", "", {}, {}, tmp_path)
        capture.assert_not_called()
        req.images = ()
        delegate._quota_relay(req, tmp_path, "session", "", {}, {}, tmp_path)
        capture.assert_called_once()
