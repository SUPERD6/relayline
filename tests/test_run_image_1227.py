"""#2178. Generate every attachment here. The only CLIs that may see them are the fakes."""
import base64
import json
import os
import struct
import sys
import time
import tracemalloc
import zlib
from itertools import permutations
from pathlib import Path
from unittest import mock

import pytest

from test_adapters import AdapterEnv

from ccx import (credential_guard, delegate, envfail, images, leadview, ledger, needsyou, queue, receipt, runners,
                 same_task, standby, stop)
from ccx.agents import codex
from ccx.cli import parse
from ccx.cliparts import Invocation
from ccx.config import Paths
from ccx.credential_guard import observed_denials
from ccx.commands.delegation import _image_files, dispatch_op


def png(pixel=b"\x23\x45\x67", *, note=b""):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0" + pixel))
            + (chunk(b"tEXt", b"Note\0" + note) if note else b"") + chunk(b"IEND", b""))


READ = ("--from", "user", "--to", "codex", "--tier", "T2", "--mode", "read")
ENCODED = base64.b64encode(png()).decode()
PARTS = (ENCODED[:27], ENCODED[27:61], ENCODED[61:])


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
        self.assertEqual([Path(p) for p in attached(first)], [a.resolve(), b.resolve()])
        self.assertNotIn(a.name, first["prompt"])
        self.assertEqual(first["argv"][-1], "-")
        self.assertIn('sandbox_mode="read-only"', first["argv"])
        self.assertIn("multi_agent", first["argv"])
        self.assertNotIn("--add-dir", first["argv"])
        self.j("resume", rid, "--image", b.name, "Read it again")
        second = self.calls()[-1]
        self.assertEqual(second["argv"][:3], ["exec", "resume", rec["session_id"]])
        self.assertEqual([Path(p) for p in attached(second)], [b.resolve()])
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
        for call in (first, again):
            self.assertIn("do not start sub-agents", call["prompt"].lower())

    def test_image_resume_revokes_parallel_even_without_a_model_catalog(self):
        rid = self.j("run", *READ, "--parallel", "Read both files")["run_id"]
        self.assertIn("start one sub-agent", self.calls()[-1]["prompt"])
        out = self.j("resume", rid, "--image", self.shot.name, "Check this detail")
        self.assertEqual(out["subagent_tools"], "told only")
        sent = self.calls()[-1]
        self.assertEqual(sent["argv"][:3], ["exec", "resume", self.rec(rid)["session_id"]])
        self.assertIn("multi_agent_v2", sent["argv"])
        self.assertNotIn("start one sub-agent", sent["prompt"])
        self.assertIn("do not start sub-agents", sent["prompt"].lower())
        self.assertIn("earlier", sent["prompt"].lower())
        self.assertIn("parallel", sent["prompt"].lower())

    def test_image_failure_overrides_a_successful_answer_and_zero_exit(self):
        for name, message in (("FAKE_ERROR_ITEM", "Could not attach image. Ignoring this input."),
                              ("FAKE_ERROR_EVENT", "Input image rejected: blocked by policy"),
                              ("FAKE_ERROR_EVENT", "Failed to upload file: shot.png"),
                              ("FAKE_ERROR_EVENT", "Image input disabled. Proceeding without images."),
                              ("FAKE_ERROR_EVENT", "Image input is not supported by this model.")):
            with self.subTest(name=name, message=message):
                before = len(self.calls())
                out = self.j("run", *READ, "--image", self.shot.name, "Inspect", code=2,
                             env={name: message, "FAKE_SUMMARY": "success despite refusal"})
                self.assertFalse(out["ok"])
                self.assertEqual(out["kind"], "image_refused")
                self.assertIn("--image", out["summary"])
                self.assertNotIn("success despite refusal", json.dumps(out))
                self.assertEqual(out["image_input"]["status"], "rejected")
                self.assertEqual(len(self.calls()), before + 1)

    def test_upload_refusal_uses_the_selected_filename(self):
        screenshot = self.work / "Screenshot 2026-12-27 at 1.02.03 PM.png"
        screenshot.write_bytes(png())
        out = self.j("run", *READ, "--image", self.shot.name, "--image", screenshot.name, "Read", code=2,
                     env={"FAKE_ERROR_EVENT": "Could not upload file: " + screenshot.name,
                          "FAKE_SUMMARY": "success despite refusal"})
        self.assertEqual(out["kind"], "image_refused")
        self.assertNotIn("success despite refusal", json.dumps(out))
        self.assertEqual(len(self.calls()), 1)

    def test_skipped_input_is_not_a_successful_text_answer(self):
        screenshot = self.work / "Screenshot 2026-12-27 at 1.02.03 PM.png"
        screenshot.write_bytes(png())
        error = f"Skipping file: {screenshot.name} (unsupported format)"
        out = self.j("run", *READ, "--image", screenshot.name, "Read", code=2,
                     env={"FAKE_ERROR_EVENT": error, "FAKE_SUMMARY": "success despite refusal"})
        self.assertEqual(out["kind"], "image_refused")
        self.assertEqual(out["image_input"]["status"], "rejected")
        self.assertNotIn("success despite refusal", json.dumps(out))
        self.assertEqual(len(self.calls()), 1)

    def test_hex_dump_stays_out_of_the_receipt_and_run_files(self):
        self.check_byte_dump(png().hex())

    def test_python_hex_dump_stays_out_of_the_receipt_and_run_files(self):
        self.check_byte_dump(" ".join(map(hex, png())))

    def test_split_byte_dump_stays_out_of_the_receipt_and_run_files(self):
        dump = ", ".join(map(hex, png()))
        parts = dump[:9], dump[9:31], dump[31:]
        self.check_echo({"next_step": "Read " + parts[0], "verification": parts[1], "summary": parts[2]},
                        extra=parts)

    def test_bitconverter_dump_stays_out_of_the_receipt_and_run_files(self):
        self.check_byte_dump(png().hex("-").upper())

    def test_decimal_dump_stays_out_of_the_receipt_and_run_files(self):
        for separator in (" ", "\n"):
            with self.subTest(separator=separator):
                self.check_byte_dump(separator.join(map(str, png())))

    def check_byte_dump(self, echo):
        out = self.j("run", *READ, "--image", self.shot.name, "Read", env={"FAKE_SUMMARY": "PNG bytes: " + echo})
        folder = self.hub / "ccx" / "runs" / out["run_id"]
        self.assertTrue(list(folder.glob("events.*.log")))
        # A wrapped dump can be JSON-escaped twice in an event containing a receipt.
        forms = [echo]
        for _ in range(2):
            forms.append(json.dumps(forms[-1])[1:-1])
        needles = {form.encode() for form in forms}
        printed = json.dumps(out).encode()
        leaks = ["receipt"] if any(needle in printed for needle in needles) else []
        for f in folder.rglob("*"):
            if f.is_file():
                data = f.read_bytes()
                if any(needle in data for needle in needles):
                    leaks.append(str(f.relative_to(folder)))
        self.assertEqual(leaks, [])
        self.assertIn("[image omitted]", out["summary"])
        self.assertIn("[image omitted]", self.rec(out["run_id"])["result"]["summary"])

    def test_redaction_does_not_retry_a_blocked_control_reply(self):
        for marker in ("NEEDS_WRITE", "SPLIT"):
            with self.subTest(marker=marker):
                before = len(self.calls())
                reply = {"status": "blocked", "summary": marker + ": Edit the button", "verification": PARTS[0]}
                out = self.j("run", *READ, "--image", self.shot.name, "Read", env={"FAKE_RECEIPT": json.dumps(reply)})
                self.assertEqual(out["kind"], marker.lower())
                self.assertEqual(len(self.calls()), before + 1)
                self.assertNotIn(PARTS[0], json.dumps(self.rec(out["run_id"])))

    def test_text_only_turn_keeps_the_normal_codex_result(self):
        summary = "PNG bytes: " + png().hex()
        out = self.j("run", *READ, "Read", env={"FAKE_SUMMARY": summary,
                                               "FAKE_ERROR_EVENT": "Could not upload file: shot.png"})
        self.assertTrue(out["ok"])
        # The ordinary CLI still masks long hex strings when printing the receipt.
        self.assertEqual(out["summary"], "PNG bytes: [redacted]")
        self.assertNotIn("image_input", out)
        self.assertEqual(attached(self.calls()[-1]), [])

    def test_prefixed_chunks_in_diagnostics_are_not_kept(self):
        for exit_code in (0, 1):
            with self.subTest(exit_code=exit_code):
                out = self.j("run", *READ, "--image", self.shot.name, "--no-escalate", "Read", code=2 if exit_code else 0,
                             env={"FAKE_ERROR_EVENT": "chunk 2: " + PARTS[1], "FAKE_ERROR_ITEM": "last chunk: " + PARTS[2],
                                  "FAKE_COMMAND_OUTPUT": "start: " + PARTS[0], "FAKE_EXIT": str(exit_code)})
                self.assertEqual(out["ok"], not exit_code)
                folder = self.hub / "ccx" / "runs" / out["run_id"]
                for part in PARTS:
                    self.assertNotIn(part, json.dumps(out))
                    for f in folder.rglob("*"):
                        if f.is_file():
                            self.assertNotIn(part.encode(), f.read_bytes(), f)
                self.assertEqual(out["image_input"]["status"], "requested")

    def test_a_single_echo_cannot_continue_in_the_receipt_or_run_files(self):
        reply = dict(zip(("summary", "verification", "next_step"), PARTS))
        self.check_echo(reply)

    def test_a_wrapped_middle_cannot_continue_in_the_receipt_or_run_files(self):
        middle = PARTS[1]
        words = middle[:12], middle[12:24], middle[24:]
        self.check_echo({"summary": PARTS[0], "verification": " ".join(words), "next_step": PARTS[2]},
                        extra=words)
        self.check_echo({"summary": PARTS[0], "commands_run": ["echo " + w for w in words], "next_step": PARTS[2]},
                        extra=words)

    def test_echo_tails_before_the_header_do_not_reach_the_receipt_or_run_files(self):
        # The fake updates fields in place. Put the header in its last free-text field.
        self.check_echo({"summary": "chunk: " + PARTS[2], "verification": PARTS[1], "next_step": PARTS[0]})

    def test_a_second_header_cannot_hide_an_earlier_tail_in_run_files(self):
        self.check_echo({"summary": PARTS[0], "verification": PARTS[1], "next_step": PARTS[2] + "\n" + ENCODED})

    def test_wrapped_copy_after_complete_png_never_reaches_run_files(self):
        lines = [ENCODED[i:i + 12] for i in range(8, len(ENCODED), 12)]
        self.check_echo({"summary": ENCODED, "verification": "last chunk: " + "\n".join(lines)}, extra=lines)

    def test_short_tail_before_next_image_never_reaches_run_files(self):
        second = base64.b64encode(png(b"\x01\x02\x03")).decode()
        self.check_echo({"summary": "Read " + ENCODED[:-8], "verification": ENCODED[-8:] + ", " + second},
                        extra=(ENCODED[-8:], second))

    def check_echo(self, reply, extra=()):
        out = self.j("run", *READ, "--image", self.shot.name, "Read", env={"FAKE_RECEIPT": json.dumps(reply)})
        self.assertTrue(out["ok"])
        folder = self.hub / "ccx" / "runs" / out["run_id"]
        self.assertTrue(list(folder.glob("events.*.log")))
        rec = self.rec(out["run_id"])
        self.assertIn("omitted", rec["result"]["summary"])
        for part in (*PARTS, *extra):
            self.assertNotIn(part, json.dumps(out))
            self.assertNotIn(part, json.dumps(rec))
            for f in folder.rglob("*"):
                if f.is_file():
                    self.assertNotIn(part.encode(), f.read_bytes(), f)

    def test_invalid_receipt_id_cannot_become_missing(self):
        rid = self.j("run", *READ, "Read")["run_id"]
        bad = {"task_id": self.rec(rid)["task_id"], "dispatch_id": 123}
        out = self.j("resume", rid, "--image", self.shot.name, "Again", code=2, env={"FAKE_RECEIPT": json.dumps(bad)})
        self.assertFalse(out["ok"])
        self.assertEqual(out["kind"], "stale_receipt")
        self.assertNotIn("receipt", self.rec(out["run_id"]))
        missing = self.j("run", *READ, "--image", self.shot.name, "Read", env={"FAKE_RECEIPT": "{}"})
        self.assertEqual(self.rec(missing["run_id"])["receipt"], "missing")

    def test_policy_retry_keeps_the_session_rung_and_files(self):
        out = self.j("run", *READ, "--image", self.shot.name, "Read", env={"FAKE_STATUS": "policy_then_done"})
        self.assertEqual(out["status"], "done")
        self.assertNotIn("escalated", out)
        self.assertEqual(out["policy_blocked"], 1)
        first, again = self.calls()
        rec = self.rec(out["run_id"])
        self.assertEqual([a["kind"] for a in rec["attempts"]], ["policy", "ok"])
        self.assertEqual(len({a["rung"] for a in rec["attempts"]}), 1)
        self.assertEqual(again["argv"][:3], ["exec", "resume", rec["session_id"]])
        self.assertEqual(attached(first), [str(self.shot.resolve())])
        self.assertEqual(attached(again), attached(first))
        self.assertIn("blocked by policy", again["prompt"])
        self.assertNotIn("Get-Content README.md", again["prompt"])

    def test_write_resume_must_opt_out_of_automatic_review_again(self):
        out = self.j("run", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "off",
                     "--image", self.shot.name, "Edit", env={"FAKE_WRITE": "a.py=x"})
        rid = out["run_id"]
        self.refused("resume", rid, "--image", self.shot.name, "Edit more", why="--review off")
        self.j("resume", rid, "--review", "off", "--image", self.shot.name, "Edit more",
               env={"FAKE_WRITE": "a.py=y"})
        self.assertEqual(len(self.calls()), 2)

    def test_wrapped_echo_never_reaches_the_run_logs_or_receipt(self):
        wrapped = "\r\n".join(PARTS)
        echo = "data:image/png;base64," + wrapped
        out = self.j("run", *READ, "--image", self.shot.name, "Read",
                     env={"FAKE_SUMMARY": "Answer before " + wrapped, "FAKE_ERROR_EVENT": echo,
                          "FAKE_COMMAND_OUTPUT": echo, "FAKE_ERROR_ITEM": wrapped})
        self.assertIn("Answer before", out["summary"])
        self.assertTrue(out["ok"])
        folder = self.hub / "ccx" / "runs" / out["run_id"]
        self.assertTrue(list(folder.glob("events.*.log")))
        for part in PARTS:
            self.assertNotIn(part, json.dumps(out))
            for f in folder.rglob("*"):
                if f.is_file():
                    self.assertNotIn(part.encode(), f.read_bytes(), f)

    def test_inherited_route_cannot_accept_an_image(self):
        rid = self.j("run", *READ, "Read")["run_id"]
        original = self.rec(rid)
        path = self.hub / "ccx" / "runs" / rid / "run.json"
        for previous in SPECIAL:
            with self.subTest(previous=previous):
                path.write_text(json.dumps({**original, **previous}), encoding="utf-8")
                self.refused("resume", rid, "--image", self.shot.name, "Again")

    def test_text_resume_does_not_erase_handoff_origin(self):
        rid = self.j("run", *READ, "Read")["run_id"]
        follow = self.j("resume", rid, "Read more")["run_id"]
        path = self.hub / "ccx" / "runs" / rid / "run.json"
        path.write_text(json.dumps({**self.rec(rid), "went_on_from": {"run": "x"}}), encoding="utf-8")
        self.refused("resume", follow, "--image", self.shot.name, "Again")

    def test_image_resume_refuses_an_actual_quota_switch_to_codex(self):
        self.env.pop("CCX_GEMINI_BIN")
        out = self.j("run", "--from", "user", "--to", "claude", "--model", "opus", "--effort", "xhigh",
                     "--mode", "read", "Read", env={"FAKE_STATUS_CLAUDE": "quota"})
        rid = out["run_id"]
        rec = self.rec(rid)
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["claude", "codex"])
        self.assertEqual(rec["quota_fallback"]["to"], "codex")
        self.assertTrue(rec["session_id"])
        self.refused("resume", rid, "--image", self.shot.name, "Read again", why="handoff")

    def test_image_resume_keeps_same_tool_recovery_and_stops_without_a_switch(self):
        rid = self.j("run", *READ, "Read")["run_id"]
        rec = self.rec(rid)
        rec.update(takeover={"from": "codex", "to": None, "not_switched": "no other agent"},
                   capacity_recovery=[{"from": "codex:a:low", "to": "codex:b:high", "same_vendor": True},
                                      {"from": "codex:b:high", "to": None, "action": "stop", "same_vendor": False}])
        (Paths(self.hub).runs / rid / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        self.j("resume", rid, "--image", self.shot.name, "Read again")
        self.assertEqual(self.calls()[-1]["argv"][:3], ["exec", "resume", rec["session_id"]])

    def test_guard_applies_to_the_cli_before_preview_or_launch(self):
        rid = self.j("run", *READ, "Read")["run_id"]
        Paths(self.hub).user_tiers.write_text(
            '[security]\ncredential_guard = true\ncredential_dirs = ["shot.png"]\n', encoding="utf-8")
        for cmd in (["run", *READ], ["run", *READ, "--dry-run"], ["resume", rid]):
            with self.subTest(command=cmd):
                self.refused(*cmd, "--image", self.shot.name, "Again", why="protected")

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
        self.assertIn(f"ccx resume {out['run_id']} --image", out["hint"])

    def test_when_no_session_started_reselect_the_images_in_a_new_run(self):
        out = self.j("run", *READ, "--image", self.shot.name, "Read", code=2,
                     env={"FAKE_STATUS_CODEX": "quota", "FAKE_NO_THREAD": "1"})
        self.assertNotIn("ccx resume", out["hint"])
        self.assertIn("ccx run --to codex", out["hint"])
        self.assertIn("--image", out["hint"])
        self.refused("resume", out["run_id"], "--image", self.shot.name, "Again", why="ccx run --to codex")
        self.refused("resume", out["run_id"], "Again", why="ccx run --to codex")

    def test_sandbox_failure_keeps_the_cause_and_requires_the_files_again(self):
        out = self.j("run", *READ, "--image", self.shot.name, "Read", env={"FAKE_STATUS_CODEX": "env"})
        self.assertEqual(out["kind"], "env")
        self.assertIs(out["ok"], False)
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("1223", out["hint"])
        for receipt_text in (out["hint"], out["recap"], out["needs_lead"]):
            self.assertIn(f"ccx resume {out['run_id']} --image FILE --env-fixed", receipt_text)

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

    def test_older_run_cannot_bypass_a_damaged_image_row(self):
        p = Paths(self.hub)
        self.env["CCX_LEAD_SESSION"] = "synthetic-lead"
        first = self.j("run", *READ, "Inspect")["run_id"]
        second = self.j("resume", first, "--image", self.shot.name, "Check this detail")["run_id"]
        self.assertEqual(self.rec(first)["session_id"], self.rec(second)["session_id"])
        self.assertTrue((p.runs / second / "final.row").exists())
        p.ledger.write_text(p.ledger.read_text(encoding="utf-8").replace(second, second + '"'), encoding="utf-8")
        self.assertEqual(set(ledger.runs_by_id(ledger.rows(p))), {first})
        for args in (("resume", first), ("run", "--after", first, "--to", "claude")):
            with self.subTest(args=args):
                self.refused(*args, "Continue")
        self.j("run", *READ, "Unrelated")
        self.assertNotIn("resume", self.calls()[-1]["argv"])

    def test_no_check_or_baseline_can_copy_an_attachment_into_the_run(self):
        self.j("config", "set", "check.baseline", "on_fail")
        (self.work / "echo_png.py").write_text(
            "import base64, pathlib\n"
            "print('data:image/png;base64,' + base64.b64encode(pathlib.Path('shot.png').read_bytes()).decode())\n",
            encoding="utf-8")
        check = f'"{sys.executable}" echo_png.py'
        args = ("run", *READ, "--image", self.shot.name, "--check", check)
        proc = self.ccx(*args, "Read")
        runs = self.hub / "ccx" / "runs"
        leaked = [f.name for f in runs.rglob("*") if f.is_file() and ENCODED.encode() in f.read_bytes()]
        self.assertEqual(leaked, [])
        self.assertNotEqual(proc.returncode, 0)
        for flag in ("--check", "--image"):
            self.assertIn(flag, proc.stderr + proc.stdout)
        self.assertEqual(self.calls(), [])
        self.assertFalse(list(runs.rglob("check*")))
        self.refused(*args, "--dry-run", "Read", why="--check")

    def test_image_resume_refuses_both_inherited_and_new_checks(self):
        (self.work / "probe.py").write_text("print('checked')\n", encoding="utf-8")
        check = f'"{sys.executable}" probe.py'
        rid = self.j("run", *READ, "--check", check, "Read")["run_id"]
        self.assertTrue(self.rec(rid)["check"]["passed"])
        self.refused("resume", rid, "--image", self.shot.name, "Read again", why="--check")
        rid = self.j("run", *READ, "Read another")["run_id"]
        self.refused("resume", rid, "--image", self.shot.name, "--check", check, "Read again", why="--check")

    def rollout(self, sid, originator=None):
        path = self.home_codex / "sessions" / "2026" / "rollout-test-{}.jsonl".format(sid)
        path.parent.mkdir(parents=True, exist_ok=True)
        events = [{"type": "session_meta", "payload": {"id": sid, "originator": originator, "cwd": str(self.work)}},
                  {"type": "event_msg", "payload": {"type": "user_message", "message": "Inspect the menu"}}]
        if originator is None:
            events = events[1:]
        path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

    def test_handoff_without_session_meta_checks_the_full_id_in_the_filename(self):
        rid = self.j("run", *READ, "--image", self.shot.name, "Read")["run_id"]
        sid = self.rec(rid)["session_id"]
        handoff = ("handoff", "--from-transcript", "codex", "--to", "claude", "--print", "--session")
        self.rollout(sid)
        self.refused(*handoff, sid[:12])
        self.rollout("unknown")
        self.refused(*handoff, "unknown")
        # The same prefix can name a different text-only session.
        other = sid[:-1] + ("0" if sid[-1] != "0" else "1")
        self.rollout(other)
        printed = self.ccx(*handoff, other[-12:])
        self.assertEqual(printed.returncode, 0, printed.stderr)
        self.assertIn("Inspect the menu", printed.stdout)

    def test_transcript_handoff_checks_the_actual_codex_session_before_writing_or_launching(self):
        rid = self.j("run", *READ, "--image", self.shot.name, "Read")["run_id"]
        sid = self.rec(rid)["session_id"]
        self.rollout(sid, "codex_exec")
        handoff = ("handoff", "--from-transcript", "codex", "--to", "claude")
        fresh = ("fresh", "--as", "codex")
        for command, selector in ((handoff, sid), ((*handoff, "--print"), sid[:12]),
                                  (fresh, sid), ((*fresh, "--launch"), sid[:12])):
            with self.subTest(command=command):
                self.refused(*command, "--session", selector)
                self.assertFalse((self.work / ".ccx" / "handoff.md").exists())
        self.rollout("personal-" + sid, "codex_desktop")
        for command in (handoff, fresh):
            out = self.j(*command, "--session", "personal-", "--no-model")
            self.assertIn("Inspect the menu", Path(out["handoff"]).read_text(encoding="utf-8"))

    def test_unlogged_image_session_blocks_handoff_and_fresh(self):
        p = Paths(self.hub)
        run = p.runs / "20260101-100000-abcd"
        run.mkdir(parents=True)
        p.ledger.write_text("", encoding="utf-8")
        sid = "01234567-89ab-cdef-0123-456789abcdef"
        self.rollout(sid, "codex_exec")
        handoff = ("handoff", "--from-transcript", "codex", "--to", "claude")
        fresh = ("fresh", "--as", "codex")
        running = {"state": "running", "session_id": sid, "attempts": []}
        interrupted = {"state": "interrupted", "session_id": None, "attempts": [{"agent": "codex", "session_id": sid}]}
        for fields, command, selector in ((running, handoff, sid), (running, fresh, sid[:12]),
                                          (interrupted, (*handoff, "--print"), sid[:12]),
                                          (interrupted, (*fresh, "--launch"), sid)):
            with self.subTest(state=fields["state"], command=command):
                rec = {"run_id": run.name, "to": "codex", "images": [self.shot.name], **fields}
                (run / "run.json").write_text(json.dumps(rec), encoding="utf-8")
                self.refused(*command, "--session", selector)
                self.assertFalse((self.work / ".ccx" / "handoff.md").exists())
        self.assertEqual(p.ledger.read_text(encoding="utf-8"), "")
        self.rollout("personal-" + sid, "codex_desktop")
        out = self.j(*fresh, "--session", "personal-", "--no-model")
        self.assertIn("Inspect the menu", Path(out["handoff"]).read_text(encoding="utf-8"))

    def test_carry_on_checks_an_old_unlogged_attempt_before_looking_for_a_transcript(self):
        p = Paths(self.hub)
        run = p.runs / "20000101-100000-abcd"
        run.mkdir(parents=True)
        sid = "01234567-89ab-cdef-0123-456789abcdef"
        rec = {"run_id": run.name, "to": "codex", "images": [self.shot.name], "state": "finished",
               "session_id": None, "attempts": [{"agent": "codex", "session_id": sid}]}
        (run / "run.json").write_text(json.dumps(rec), encoding="utf-8")
        (run / "final.row").touch()
        self.refused("run", "--to", "claude", "--carry-on", f"codex:{sid}", "--old-stopped", "Continue")

    def test_personal_transcript_does_not_reopen_unrelated_booked_runs(self):
        from ccx.commands.memory import transcript_handoff

        p = Paths(self.hub)
        rows = [{"to": "codex", "run_id": f"run-{i}", "session_id": f"sid-{i}", "image_count": i % 2}
                for i in range(32)]
        for row in rows:
            (p.runs / row["run_id"]).mkdir(parents=True)
        p.ledger.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.rollout("01234567-89ab-cdef-0123-456789abcdef", "codex_desktop")
        with mock.patch.object(ledger, "read_record", wraps=ledger.read_record) as opened:
            _, text = transcript_handoff(p, self.work, "codex", use_model=False)
            self.assertIn("Inspect the menu", text)
            opened.assert_not_called()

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


def test_image_write_never_starts_a_configured_walk(monkeypatch):
    from ccx import walk
    from test_walk import Shop, URL

    # Even before the fix, only echo a generated PNG and exit. No server or browser.
    monkeypatch.setattr(walk, "_free_port", lambda: 12345)
    monkeypatch.setattr(walk, "_taken", lambda url: False)
    monkeypatch.setattr(walk, "_answers", lambda url: False)
    monkeypatch.setattr(walk, "BACKGROUND_S", 0)
    with Shop("run") as shop:
        shop.playwright(True)
        (shop.work / "shot.png").write_bytes(png())
        (shop.work / "echo.py").write_text(
            "import base64, pathlib\n"
            "print('data:image/png;base64,' + base64.b64encode(pathlib.Path('shot.png').read_bytes()).decode())\n",
            encoding="utf-8")
        walk.set_for(shop.p, shop.work, f'"{sys.executable}" echo.py {{port}}', URL)
        rec = shop.go({"index.html": "<h1>New</h1>"}, [{"see": "New"}], images=images.check(shop.work, ["shot.png"]))
        folder = shop.p.runs / rec["run_id"]
        leaked = [f.name for f in folder.rglob("*") if f.is_file() and ENCODED.encode() in f.read_bytes()]
        assert leaked == []
        assert not (folder / "walk").exists()
        assert ".ccx/walk/" not in shop.said_to("codex")[0]
        assert rec["ok"] and rec["walk"]["state"] == walk.NOT_WALKED
        assert "--image" in receipt.compact(rec)["walk"]


@pytest.mark.parametrize("logged", [True, False])
def test_history_checks_attempt_ids_without_reopening_booked_runs(tmp_path, logged):
    p = Paths(tmp_path)
    first = {"to": "codex", "run_id": "earlier", "session_id": "sid"}
    later = {"to": "codex", "run_id": "later", "session_id": None, "images": ["shot.png"],
             "attempts": [{"agent": "codex", "session_id": "sid"}]}
    for rec in (first, later):
        folder = p.runs / rec["run_id"]
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps(rec), encoding="utf-8")
    rows = [first]
    if logged:
        rows.append({"to": "codex", "run_id": "later", "image_count": 1, "sessions": ["sid"]})
    with mock.patch.object(ledger, "read_record", wraps=ledger.read_record) as opened:
        assert not ledger.had_images(p, {**first, "session_id": "unrelated"}, rows)
        assert ledger.had_images(p, first, rows)
        assert ledger.had_images(p, {**first, "session_id": None, "attempts": [{"session_id": "sid"}]}, rows)
        assert {call.args[0].parent.name for call in opened.call_args_list} == (set() if logged else {"later"})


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


def test_effective_image_request_refuses_a_resolved_acceptance_command(tmp_path):
    (tmp_path / "shot.png").write_bytes(png())
    req = delegate.Request(to="codex", brief="Read", mode="read", images=images.check(tmp_path, ["shot.png"]),
                           check="probe", check_origin="plan")
    with pytest.raises(ValueError, match="--check"):
        delegate._image_scope(req, None, {}, None)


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


SPECIAL = ({"route": {"role": "build"}}, {"label": "seat:desk"}, {"caller": "ccx-review"},
           {"caller": "ccx-test-review"}, {"label": "review:parent"}, {"review_round": 1},
           {"route": {"carried_on": {"from": "abc"}}}, {"route": {"proposal": "example"}},
           {"quota_fallback": {"from": "claude", "to": "codex"}},
           {"takeover": {"from": "claude", "to": "codex"}},
           {"capacity_recovery": [{"from": "claude:opus:high", "to": "codex:gpt:high", "same_vendor": False},
                                  {"from": "codex:gpt:high", "to": "codex:gpt:xhigh", "same_vendor": True}]},
           {"went_on_from": {"run": "earlier", "agent": "codex"}})


@pytest.mark.parametrize("previous", SPECIAL)
def test_effective_image_scope_rechecks_the_loaded_run(tmp_path, previous):
    (tmp_path / "shot.png").write_bytes(png())
    req = delegate.Request(to="codex", brief="Read", mode="read", images=images.check(tmp_path, ["shot.png"]),
                           session_of="codex", explicit_session=True)
    with pytest.raises(ValueError, match="--image"):
        delegate._image_scope(req, {"session_id": "s", **previous}, {}, None)


@pytest.mark.parametrize("previous", [False, True, "dry-run"])
def test_protected_image_refused_before_open(tmp_path, previous):
    root = tmp_path / "work"
    folder = root / "private"
    folder.mkdir(parents=True)
    file = folder / "shot.png"
    file.write_bytes(png())
    prev = {"cwd": str(root), "to": "codex", "mode": "read", "session_id": "sid"} if previous is True else None
    args = ["resume", "r1"] if prev else ["run", *READ, "--cwd", str(root)]
    if previous == "dry-run":
        args.append("--dry-run")
    a = parse([*args, "--image", "private/shot.png", "Read"])
    for extra in ("private", str(folder), "pri*e", str(file), "private/*.png"):
        cfg = {"security": {"credential_guard": True, "credential_dirs": [extra]}}
        with (mock.patch("ccx.commands.delegation.load_config", return_value=cfg),
              mock.patch.object(Path, "open", side_effect=AssertionError("opened a protected file"))):
            with pytest.raises(ValueError, match="protected"):
                _image_files(a, prev)


def test_image_aliases_use_one_task_key_with_order_preserved(tmp_path):
    (tmp_path / "shot.png").write_bytes(png())
    (tmp_path / "two.png").write_bytes(png())

    def task_key(names):
        a = parse(["run", *READ, "--cwd", str(tmp_path), "Read"])
        a._image_files = images.check(tmp_path, names)
        return same_task.key(a, "Read")

    normal = task_key(["shot.png", "two.png"])
    assert normal != task_key(["two.png", "shot.png"])
    if not (tmp_path / "SHOT.PNG").exists():
        (tmp_path / "SHOT.PNG").write_bytes(png())
    assert (normal == task_key(["SHOT.PNG", "two.png"])) == (tmp_path / "shot.png").samefile(tmp_path / "SHOT.PNG")


def test_recheck_respects_child_paths_and_changed_protected_aliases(tmp_path):
    folder = tmp_path / "private"
    folder.mkdir()
    shot = folder / "auth-chart.png"
    shot.write_bytes(png())
    files = images.check(tmp_path, [str(shot)])
    named = tmp_path / "alias"
    try:
        named.symlink_to(folder, target_is_directory=True)
    except OSError:
        named = folder
    homes = {"CODEX_HOME": str(folder), "CODEX_SQLITE_HOME": str(folder)}
    for env, extra in ((homes, []), ({}, [str(named)]), ({}, ["pri*/auth*"])):
        cfg = {"security": {"credential_guard": True, "credential_dirs": extra}}
        protected = credential_guard.image_targets(cfg, tmp_path, tmp_path, env)
        for attempts in ([], [{}]):
            with mock.patch.object(Path, "open", side_effect=AssertionError("opened a protected file")):
                why = images.before_launch(files, tmp_path, "codex", "s", {"attempts": attempts, "session_id": "s"},
                                           protected=protected)
                assert "protected" in why
    assert not credential_guard.image_targets({}, tmp_path, tmp_path, homes)


@pytest.mark.parametrize("value", [123, False, [], {"part": PARTS[1]}, "part: " + PARTS[2]])
def test_invalid_receipt_values_remain_contradictions_without_echoing_them(value):
    obj = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(
        {"task_id": value, "dispatch_id": "dispatch1", "summary": "read it", "status": "done"})}}
    line = codex.image_event(json.dumps(obj), {"task_id": "task1", "dispatch_id": "dispatch1"})
    answer = codex.parse_codex(line, "", 0, None).result
    assert answer["task_id"] not in (None, "", "task1")
    assert answer["dispatch_id"] == "dispatch1"
    assert not any(part in line for part in PARTS)


@pytest.mark.parametrize("source", ["error", "warning", "stderr"])
@pytest.mark.parametrize("message,refused", [
    ("Input attachment shot.png rejected: file too large", True),
    ("Skipping attachment 'my screenshot.PNG': invalid format", True),
    ("Failed to upload file: shot.png", True),
    ("Could not upload file: shot.png", True),
    ("Failed to upload file: one shot.png", True),
    (r"Failed to upload the local file = C:\work dir\二 号.PNG: permission denied", True),
    ("Unable to open input file: screenshots/project alpha/detail view.png", True),
    ('Failed to upload the local file = "one shot.PNG"', True),
    ("Unable to open input file: my_shot.png", True),
    ("Unsupported format for input image", True),
    ("This model does not accept images.", True),
    ("This model doesn't accept images.", True),
    ("Image inputs are disabled.", True),
    ("image_input_disabled", True),
    ("Proceeding without images.", True),
    ("Continuing without the input image", True),
    ("Image input attached, image output disabled.", False),
    ("Image input validation disabled", False),
    ("Image cache disabled, proceeding without image previews.", False),
    ("Proceeding without image generation.", False),
    ("Image attached without errors.", False),
    ("Failed to upload file: notes.txt about shot.png", False),
    ("Failed to upload file: one note.txt about one shot.png", False),
    ("Failed to upload file: 'one note.txt' about one shot.png", False),
    ("Unable to read metadata for one shot.png", False),
    ("Failed to read image metadata for shot.png, input attached successfully", False),
    ("Failed to read metadata from the input image, input attached successfully", False),
    ("Failed to upload file: shot.png.txt", False),
    ("Failed to upload file: preview of shot.png", False),
    ("Unable to read the thumbnail for shot.png", False),
    ("Failed to load a preview of the input image shot.png", False),
    ("Failed to load a preview of attachment shot.png", False),
])
def test_rejection_must_target_the_input(source, message, refused):
    result = codex.image_event(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "text": '{"status":"done"}'}}))
    stderr = ""
    if source == "stderr":
        stderr = codex.image_diagnostic(message)
    else:
        result = codex.image_event(json.dumps({"type": source, "message": message})) + result
    answer = codex.parse_codex(result, stderr, 0, None)
    if refused:
        assert not answer.ok and answer.kind == "image_refused" and answer.result is None
    else:
        assert answer.ok and answer.result["status"] == "done"


@pytest.mark.parametrize("fields, refused", [
    ({"message": "Proceeding without images", "code": "WARN"}, True),
    ({"message": "Continuing without the input image", "detail": "Text only"}, True),
    ({"error": {"message": "Proceeding without images", "code": "WARN"}}, True),
    ({"error": {"code": "WARN", "detail": "Proceeding without images"}}, True),
    ({"message": "Image inputs", "detail": "are disabled."}, True),
    ({"message": "Proceeding without image previews", "code": "WARN"}, False),
    ({"message": "Image attached.", "detail": "Failed to update cache."}, False),
])
def test_warning_fields_preserve_input_refusals(fields, refused):
    warning = codex.image_event(json.dumps({"type": "warning", **fields}))
    done = codex.image_event(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "text": '{"status":"done"}'}}))
    answer = codex.parse_codex(warning + done, "", 0, None)
    if refused:
        assert not answer.ok and answer.kind == "image_refused" and answer.result is None
    else:
        assert answer.ok and answer.result["status"] == "done"


def test_diagnostic_treats_selected_paths_as_a_unit(tmp_path):
    shot = tmp_path / "preview" / "report.txt [draft]; 10.30 am.PNG"
    names = codex.image_names(["exec", "--image", str(shot), "--json"], tmp_path)
    for name in (shot.name, str(shot), shot.relative_to(tmp_path).as_posix()):
        message = "Could not upload file: " + name
        assert codex.image_diagnostic(message, names).strip() == codex.IMAGE_REFUSED
        for event in (message, json.dumps({"type": "warning", "message": message})):
            assert codex.IMAGE_REFUSED in codex.image_event(event, names=names)
        for other in ("Could not upload file: notes.txt about " + name,
                      "Failed to read metadata for " + name, message + ".txt"):
            assert codex.IMAGE_REFUSED not in codex.image_diagnostic(other, names)


@pytest.mark.parametrize("message,refused", [
    ("Skipping file: {shot} (unsupported format)", True),
    ("Warning: ignoring the local file '{shot}'", True),
    ('Rejected attachment: "{shot}"', True),
    ("File {shot} was skipped", True),
    ("Warning: file {shot} was rejected", True),
    ("{shot} was rejected: preview could not be generated", True),
    ("Skipping file: notes.txt about {shot}", False),
    ("Skipping preview for {shot}", False),
    ("Failed to read metadata from {shot}", False),
    ("{shot}: metadata missing", False),
    ("File {shot} attached but preview failed", False),
    ("Skipping file: {shot}.txt", False),
    ("Skipping file: other-{shot}", False),
    ("Could not upload file: unrelated.png", False),
    ("Could not upload file: elsewhere/{shot}", False),
])
def test_selected_file_must_be_the_target_of_the_refusal(tmp_path, message, refused):
    shot = tmp_path / "Shot 12.00 PM.png"
    names = codex.image_names(["exec", "--image", str(shot)], tmp_path)
    line = message.format(shot=shot.name)
    event = json.dumps({"type": "warning", "message": line})
    assert (codex.IMAGE_REFUSED in codex.image_event(event, names=names)) is refused
    assert (codex.IMAGE_REFUSED in codex.image_diagnostic(line, names)) is refused


def test_upload_failure_quoted_in_the_answer_is_not_a_diagnostic():
    reply = {"status": "done", "summary": "The test expected 'Failed to upload file: shot.png'."}
    event = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(reply)}}
    answer = codex.parse_codex(codex.image_event(json.dumps(event)), "", 0, None)
    assert answer.ok and answer.result == reply


def test_refusals_and_recoverable_diagnostics_are_distinct():
    event = {"type": "item.completed", "item": {"type": "agent_message", "text": '{"status":"done"}'}}
    result = codex.image_event(json.dumps(event))
    for msg in ("failed to load image", "input image ignored", "unexpected argument '--image'",
                "model does not support images", "invalid_image", "Image could not be decoded",
                "Input image omitted", "image too large", "--image blocked by policy",
                "Input image rejected: blocked by policy", "Unable to read image file: shot.png",
                "Failed while decoding shot.png", "Failed to upload picture.png"):
        warning = codex.image_event(json.dumps({"type": "warning", "message": msg}))
        for out, err in ((result + warning, ""), (result, codex.image_diagnostic(msg))):
            answer = codex.parse_codex(out, err, 0, None)
            assert not answer.ok and answer.kind == "image_refused" and answer.result is None, msg
    for msg in ("reconnecting after a failed request", "transient error " + PARTS[1],
                "Failed to update thumbnail cache for shot.png, input attached successfully",
                "Image cache update failed", "Failed to update image preview", "Unable to read thumbnail for shot.png",
                "connection failed, retrying: data:image/png;base64," + ENCODED):
        for kind in ("error", "warning"):
            diagnostic = codex.image_event(json.dumps({"type": kind, "message": msg}))
            assert codex.parse_codex(result + diagnostic, codex.image_diagnostic(msg), 0, None).ok, msg
            assert not any(part in diagnostic for part in PARTS)
    assert codex.image_diagnostic("exec_command failed: read shot.png rejected: blocked by policy").strip() == "blocked by policy"
    assert "try again at" in codex.image_diagnostic("Usage limit reached, try again at Mar 19th, 2035 2:15 PM")


def test_only_structured_output_reaches_the_live_stream(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(png())
    wrapped = "data:image/png;base64," + "\n".join(PARTS)
    fake = tmp_path / "fake.py"
    fake.write_text(
        "import json,sys\n"
        f"echo = {wrapped!r}\n"
        "print(echo, file=sys.stderr)\n"
        "for part in echo.splitlines(): print('part: ' + part, file=sys.stderr)\n"
        "print(echo)\n"
        "print(json.dumps({'type':'thread.started','thread_id':'sid'}))\n"
        "print(json.dumps({'type':'other','parts':echo.splitlines()}))\n"
        "for part in echo.splitlines(): print(json.dumps({'type':'error','message':part}))\n"
        "for part in echo.splitlines(): print(json.dumps({'type':'error','message':'part: ' + part}))\n"
        "print(json.dumps({'type':'turn.failed','error':{'message':'last: ' + echo.splitlines()[-1]}}))\n"
        "print(json.dumps({'type':'error','message':'429 Too Many Requests ' + echo}))\n"
        "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':123,'output_tokens':4}}))\n",
        encoding="utf-8")
    live, sessions = [], []
    call = Invocation([sys.executable, str(fake), "--image", str(shot)], "", tmp_path)
    result, stdout, stderr = runners.execute("codex", call, 20, dict(os.environ), on_line=live.append,
                                             on_session=sessions.append)
    assert result.kind == "quota" and result.usage["input_tokens"] == 123
    assert sessions == ["sid"]
    for part in PARTS:
        for output in (stdout, stderr, "".join(live), result.error):
            assert part not in output


def test_embedded_result_keeps_identifiers_and_safe_fields_only():
    answer = {"task_id": "original", "dispatch_id": "turn", "status": "done", "summary": "Read the chart",
              "commands_run": list(PARTS), "files_changed": [], "other": PARTS[1]}
    event = {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(answer),
                                              "payload": PARTS[2]}, "data": PARTS[1]}
    line = codex.image_event(json.dumps(event))
    parsed = codex.parse_codex(line, "", 0, None)
    assert parsed.ok
    for field in ("summary", "status", "task_id", "dispatch_id"):
        assert parsed.result[field] == answer[field]
    assert not any(part in line for part in PARTS)
    assert not codex.image_event('{"type": "error", "message": "' + PARTS[0])
    assert not codex.image_event(PARTS[1])
    assert not codex.image_event(PARTS[2] + '"}')


@pytest.mark.parametrize("fields", [
    {"summary": PARTS[0], "verification": PARTS[1], "next_step": PARTS[2]},
    {"summary": "Read " + ENCODED[:4], "open_questions": [ENCODED[4:30]], "next_step": ENCODED[30:]},
    {"summary": "Read the chart", "commands_run": [PARTS[0]], "open_questions": [PARTS[1]], "verification": PARTS[2]},
])
def test_the_inline_header_and_its_payload_may_span_reply_fields(fields):
    reply = {"status": "done", **fields, "task_id": "original", "dispatch_id": "turn"}
    line = codex.image_event(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "text": json.dumps(reply)}}))
    answer = codex.parse_codex(line, "", 0, None)
    assert answer.ok and answer.result["status"] == "done"
    assert (answer.result["task_id"], answer.result["dispatch_id"]) == ("original", "turn")
    assert "omitted" in line and not any(p in line for p in (*PARTS, ENCODED[:4], ENCODED[4:30], ENCODED[30:]))


@pytest.mark.parametrize("dump", [
    png().hex(), png().hex(" ").upper(), ", ".join(map(str, png())), "\t".join(map(str, png())),
    " ".join(f"{b:03d}" for b in png()),
    "".join(fr"\x{b:02x}" for b in png()), ", ".join(f"0x{b:02X}" for b in png()),
], ids=["hex", "spaced", "decimal", "tab-decimal", "padded-decimal", "escaped", "prefixed"])
def test_dump_signature_can_cross_fields_without_a_label(dump):
    reply = images.reply_text({"verification": dump[10:], "summary": "Read " + dump[:10],
                               "commands_run": ["pytest -q"]})
    assert reply == {"summary": "Read [image omitted]", "verification": "[image omitted]",
                     "commands_run": ["pytest -q"]}


@pytest.mark.parametrize("tokens", [
    list(map(hex, png())),
    [f"{b:X}" for b in png()],
    [fr"\x{b:x}" for b in png()],
    [fr"\u{b:04x}" for b in png()],
    [f"%{b:02X}" for b in png()],
    [f"{b:03d}" if i % 2 else str(b) for i, b in enumerate(png())],
    [("0X", "", "$")[i % 3] + format(b, "X" if i % 2 else "02x") for i, b in enumerate(png())],
], ids=["python-hex", "bare", "escaped", "unicode", "percent", "decimal", "mixed-hex"])
def test_byte_prefixes_and_padding_can_vary_even_across_fields(tokens):
    sep = " | "
    dump = sep.join(tokens)
    assert images.without_data("Read " + dump) == "Read [image omitted]"
    assert images.reply_text({"summary": "Read " + dump}) == {"summary": "Read [image omitted]"}
    # Split even within the first prefix, then at every position in the
    # remaining signature. Insert the last field first in the JSON object.
    for cut in range(2, len(sep.join(tokens[:8]))):
        fields = {"next_step": dump[cut:], "summary": "Read " + dump[:1],
                  "verification": dump[1:cut], "commands_run": ["pytest -q"]}
        assert images.reply_text(fields) == {
            "summary": "Read [image omitted]", "verification": "[image omitted]",
            "next_step": "[image omitted]", "commands_run": ["pytest -q"],
        }, cut


def test_quoted_byte_dump_in_a_command_preserves_unrelated_fields():
    fields = {"summary": "Read the chart", "commands_run": ["git status", "print " + repr(list(map(hex, png())))],
              "files_changed": ["src/services/HTTPClient.tsx"], "verification": "Tests passed."}
    assert images.reply_text(fields) == {**fields, "commands_run": ["git status", "[image omitted]"]}


def test_nearby_numeric_text_without_the_whole_signature_is_kept():
    near = " ".join(map(hex, png()[:7] + b"\x0b"))
    fields = {"summary": "Register " + near, "verification": "Tests: 12/12.", "commands_run": ["echo 0x89"]}
    assert images.without_data(near) == near
    assert images.reply_text(fields) == fields


@pytest.mark.parametrize("sep", ["-", ":", ",", "_"])
def test_separated_dump_keeps_its_signature_across_line_and_field_boundaries(sep):
    raw = png()
    dump = raw.hex(sep).upper()
    assert images.without_data("See " + dump) == "See [image omitted]"
    fields = {"summary": "See " + raw[:4].hex(sep), "verification": raw[4:].hex(sep),
              "commands_run": ["pytest -q"]}
    assert images.reply_text(fields) == {"summary": "See [image omitted]", "verification": "[image omitted]",
                                         "commands_run": ["pytest -q"]}
    assert images.reply_text({"summary": dump[:11] + "\n" + dump[11:]})["summary"] == "[image omitted]"


@pytest.mark.parametrize("case", ["dump", "split", "near"])
def test_large_separated_dump_does_not_copy_the_payload_to_recognize_its_header(case):
    if case == "split":
        dump = "0x0089" + " " * (128 * 1024)
        fields = {"summary": dump, "verification": " ".join(map(hex, png()[1:]))}
    elif case == "near":
        dump = "0x89 0x50 0x4e 0x47 0xd 0xa 0x1a 0xb " * 4096
        fields = {"summary": dump}
    else:
        dump = png(note=b"x" * (128 * 1024)).hex("-").upper()
        fields = {"summary": dump}
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        reply = images.reply_text(fields)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        if not tracing:
            tracemalloc.stop()
    assert reply == (fields if case == "near" else dict.fromkeys(fields, "[image omitted]"))
    if not tracing:
        assert peak < len(dump)


def test_plain_hexadecimal_and_control_text_are_kept_without_a_picture():
    fields = {"summary": "NEEDS_WRITE: Edit the button", "verification": "Commit " + "abcd0123" * 5}
    assert images.reply_text({"status": "blocked", **fields}) == fields


@pytest.mark.parametrize("marker", ["NEEDS_WRITE", "SPLIT"])
def test_only_a_leading_blocked_marker_survives_an_unsafe_summary(marker):
    fields = {"status": "blocked", "summary": "  " + marker.lower() + ": " + PARTS[1], "verification": PARTS[0]}
    assert images.reply_text(fields)["summary"] == marker + ": [image omitted]"
    assert images.reply_text({**fields, "status": "done"})["summary"] == "[image omitted]"
    assert images.reply_text({**fields, "summary": "See " + fields["summary"]})["summary"] == "[image omitted]"


@pytest.mark.parametrize("parts", [PARTS, (ENCODED[:4], ENCODED[4:30], ENCODED[30:]),
                                   (ENCODED[:3], ENCODED[3:6], ENCODED[6:])])
def test_echo_filter_is_independent_of_json_key_order(parts):
    ids = {"task_id": "original", "dispatch_id": "turn"}
    fields = {"summary": "Read the chart " + parts[0], "verification": parts[1], "next_step": parts[2]}
    for keys in permutations(sorted(fields)):
        reply = {**ids, "status": "done", **{key: fields[key] for key in keys},
                 "commands_run": ["pytest -q"], "open_questions": ["Check again?"]}
        line = codex.image_event(json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": json.dumps(reply)}}), ids)
        assert not any(part in line for part in parts), keys
        answer = codex.parse_codex(line, "", 0, None)
        assert answer.ok and answer.result["summary"] == "Read the chart [image omitted]"
        for key in (*ids, "status", "commands_run", "open_questions"):
            assert answer.result[key] == reply[key]


@pytest.mark.parametrize("separator", ["\n", " ", ", ", "; ", "，"])
def test_earlier_tail_and_second_picture_are_removed_in_any_key_order(separator):
    second = base64.b64encode(png(b"\0\1\2")).decode()
    parts = PARTS[0], ENCODED[len(PARTS[0]):-8], ENCODED[-8:]
    fields = {"summary": "Read both " + parts[0], "verification": parts[1],
              "next_step": "  " + parts[2] + separator + second}
    for keys in permutations(fields):
        reply = {"status": "done", **{key: fields[key] for key in keys}}
        line = codex.image_event(json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": json.dumps(reply)}}))
        assert not any(part in line for part in (*parts, second)), keys
        answer = codex.parse_codex(line, "", 0, None)
        assert answer.ok and answer.result["summary"] == "Read both [image omitted]"
        assert answer.result["next_step"] == "[image omitted]"


@pytest.mark.parametrize("picture", [ENCODED, PARTS[0]])
@pytest.mark.parametrize("key,safe", [
    ("verification", "Updated src/components/NavigationBar.tsx"),
    ("next_step", "Check the NotificationSettings component and its documentation."),
    ("commands_run", ["git diff -- src/components/NavigationBar.tsx", "pytest -q"]),
    ("commands_run", ["git diff -- src/notification-settings/feature_flags.spec.tsx"]),
    ("files_changed", ["src/components/NotificationSettings.tsx", "README.md"]),
    ("files_changed", ["src/components/HeaderV2.tsx", "src/services/HTTPClientV2.tsx"]),
    ("commands_run", ["git diff -- client/v2/HTTPClient.tsx"]),
    ("files_changed", ["HTTPClientFactory.tsx", "src/services/HTTPClientFactory.tsx"]),
    ("commands_run", ["git diff -- src/services/HTTPClientFactory.tsx"]),
])
def test_image_echo_keeps_unrelated_text_and_complete_paths(picture, key, safe):
    reply = {"status": "done", "summary": "Read the chart " + picture, key: safe}
    line = codex.image_event(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "text": json.dumps(reply)}}))
    answer = codex.parse_codex(line, "", 0, None)
    assert answer.ok and answer.result[key] == safe
    assert picture not in line


@pytest.mark.parametrize("prefix", ["", "data:image/png;base64,"])
def test_complete_picture_does_not_swallow_the_following_text_or_commands(prefix):
    image = prefix + ENCODED
    reply = images.reply_text({
        "summary": "Before " + image + ". Updated src/components/NotificationSettings.tsx.",
        "commands_run": ["git status", "echo " + image, "git diff -- src/components/NavigationBar.tsx"],
    })
    assert reply["summary"] == "Before [image omitted]. Updated src/components/NotificationSettings.tsx."
    assert reply["commands_run"] == ["git status", "[image omitted]", "git diff -- src/components/NavigationBar.tsx"]


@pytest.mark.parametrize("verdict", ["Tests: PASS.", "Tests: 12/12.", "CI: OK"])
def test_a_complete_image_does_not_turn_a_verdict_into_an_image_fragment(verdict):
    reply = images.reply_text({"summary": ENCODED, "verification": verdict,
                               "commands_run": ["show " + ENCODED, "pytest -q"]})
    assert reply == {"summary": "[image omitted]", "verification": verdict,
                     "commands_run": ["[image omitted]", "pytest -q"]}


@pytest.mark.parametrize("separator", ["\n", " ", "\r\n\t", "\u2003"])
def test_complete_wrapped_picture_keeps_following_commands_and_verdict(separator):
    wrapped = separator.join(PARTS)
    reply = images.reply_text({"commands_run": ["git status", "echo " + wrapped, "pytest -q"],
                               "verification": "CI: OK"})
    assert reply == {"commands_run": ["git status", "[image omitted]", "pytest -q"], "verification": "CI: OK"}


@pytest.mark.parametrize("width", [1, 2, 3, 4, 8, 12, 15])
def test_wrapped_middle_of_a_split_image_is_not_text(width):
    middle = PARTS[1]
    wrapped = "\u2003".join(middle[i:i + width] for i in range(0, len(middle), width))
    reply = images.reply_text({"verification": wrapped, "next_step": PARTS[2], "summary": PARTS[0]})
    assert reply["verification"] == "[image omitted]"


@pytest.mark.parametrize("width", [4, 8, 12])
def test_prefixed_fragments_are_private_only_when_an_image_is_unfinished(width):
    parts = [PARTS[1][i:i + width] for i in range(0, len(PARTS[1]), width)]
    fields = {"open_questions": ["See part " + p + " here?" for p in parts],
              "verification": " ".join("Found " + p for p in parts)}
    assert images.reply_text(fields) == fields
    cleaned = images.reply_text({**fields, "summary": PARTS[0], "next_step": PARTS[2]})
    assert cleaned["open_questions"] == ["[image omitted]"] * len(parts)
    assert cleaned["verification"] == "[image omitted]"


@pytest.mark.parametrize("note", [b"a", b"ab", b"abc"])
def test_every_png_padding_allows_a_wrap_in_the_header_and_end_marker(note):
    encoded = base64.b64encode(png(note=note)).decode()
    wrapped = " \n".join("data:image/png;base64," + encoded)
    reply = images.reply_text({"summary": "Read " + wrapped + ". Done.", "verification": encoded[32:48]})
    assert reply == {"summary": "Read [image omitted]. Done.", "verification": "[image omitted]"}


def test_picture_wrapped_across_commands_keeps_the_next_command():
    reply = images.reply_text({"commands_run": ["git status", *PARTS, "pytest -q"], "verification": "CI: OK"})
    assert reply["commands_run"] == ["git status", *["[image omitted]"] * 3, "pytest -q"]
    assert reply["verification"] == "CI: OK"


def test_large_picture_does_not_need_an_index_of_every_offset():
    # Keep the trace short on CI. The input itself is allocated before tracing.
    picture = base64.b64encode(png(note=b"x" * (256 * 1024))).decode()
    prefix = "".join(f"Item {i:06}: update. " for i in range(128))
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        reply = images.reply_text({"summary": picture, "verification": prefix + picture[-32:]})
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        if not tracing:
            tracemalloc.stop()
    assert reply["verification"] == prefix + "[image omitted]"
    if not tracing:
        assert peak < 2 * len(picture)


@pytest.mark.parametrize("tail", [ENCODED[8:], ENCODED[27:], ENCODED[-8:], PARTS[1]])
def test_a_complete_picture_does_not_excuse_another_copy_of_its_data(tail):
    reply = images.reply_text({"summary": ENCODED, "verification": "last chunk: " + tail,
                               "commands_run": ["echo " + tail, "pytest -q"]})
    assert tail not in reply["verification"]
    assert reply["commands_run"] == ["[image omitted]", "pytest -q"]


@pytest.mark.parametrize("width", [4, 12])
def test_wrapped_repeats_in_text_and_commands_are_filtered_even_before_the_image(width):
    lines = [ENCODED[i:i + width] for i in range(8, len(ENCODED), width)]
    wrapped = "\n".join(lines)
    reply = images.reply_text({"verification": "last chunk: " + wrapped,
                               "commands_run": ["echo " + wrapped, "pytest -q"], "summary": ENCODED})
    assert not any(line in reply["verification"] for line in lines)
    assert reply["commands_run"] == ["[image omitted]", "pytest -q"]


def test_wrapped_copy_across_list_entries_keeps_only_unrelated_commands():
    parts = [ENCODED[i:i + 4] for i in range(8, len(ENCODED), 4)]
    reply = images.reply_text({"commands_run": ["git status", *parts, "pytest -q"], "summary": ENCODED})
    assert reply["commands_run"] == ["git status"] + ["[image omitted]"] * len(parts) + ["pytest -q"]


@pytest.mark.parametrize("width", [1, 3, 4, 11, 12, len(ENCODED)])
def test_a_copy_cannot_borrow_the_last_character_of_an_earlier_line_or_command(width):
    parts = [ENCODED[i:i + width] for i in range(8, len(ENCODED), width)]
    reply = images.reply_text({"summary": ENCODED, "verification": "CI: OK\n" + "\n".join(parts),
                               "commands_run": ["echo OK", *parts, "pytest -q"]})
    assert reply["verification"] == "CI: OK\n[image omitted]"
    assert reply["commands_run"] == ["echo OK"] + ["[image omitted]"] * len(parts) + ["pytest -q"]


def test_a_copy_does_not_borrow_the_start_of_the_next_command():
    # The next encoded character after this fragment is also S.
    reply = images.reply_text({"summary": ENCODED, "commands_run": [ENCODED[8:16], "Smoke test"]})
    assert reply["commands_run"] == ["[image omitted]", "Smoke test"]


def test_wrapped_copies_inside_a_path_or_option_are_still_filtered():
    start, end = ENCODED[8:12], ENCODED[12:16]
    reply = images.reply_text({"summary": ENCODED, "files_changed": ["src/" + start, end + ".tsx"],
                               "commands_run": ["echo --data=" + start, end, "pytest -q"]})
    assert reply["files_changed"] == ["[image omitted]", "[image omitted]"]
    assert reply["commands_run"] == ["[image omitted]", "[image omitted]", "pytest -q"]


def test_wrapped_copy_can_touch_non_base64_text():
    reply = images.reply_text({"summary": ENCODED, "verification": "检查" + ENCODED[8:12] + "\n" + ENCODED[12:16]})
    assert reply["verification"] == "检查[image omitted]"


def test_late_fragments_from_multiple_pictures_keep_unrelated_commands():
    other = base64.b64encode(png(b"\x03\x04\x05")).decode()
    commands = [f"echo task{i}" for i in range(50)]
    reply = images.reply_text({"summary": ENCODED + ", " + other,
                               "commands_run": [*commands, ENCODED[52:64], other[52:64], "pytest -q"]})
    assert reply["commands_run"] == [*commands, "[image omitted]", "[image omitted]", "pytest -q"]


def test_acronym_like_chunk_in_an_unfinished_png_is_not_a_filename():
    reply = images.reply_text({"summary": ENCODED[:11], "verification": ENCODED[11:19], "next_step": ENCODED[19:]})
    assert reply["verification"] == "[image omitted]"


@pytest.mark.parametrize("field", ["commands_run", "files_changed"])
@pytest.mark.parametrize("size", [8, 12])
def test_a_path_separator_does_not_conceal_a_short_image_tail(field, size):
    item = ("echo " if field == "commands_run" else "") + "src/" + ENCODED[-size:] + ".tsx"
    reply = images.reply_text({"summary": ENCODED[:-size], field: [item]})
    assert reply[field] == ["[image omitted]"]


def test_unfinished_echo_cannot_expose_a_path_shaped_tail_as_a_command():
    command = "git diff -- src/components/NavigationBar.tsx"
    reply = images.reply_text({"summary": PARTS[0], "commands_run": [
        "echo src/" + PARTS[1] + ".tsx", command, "echo " + PARTS[2]]})
    assert reply["commands_run"] == ["[image omitted]", command, "[image omitted]"]


def test_a_second_picture_in_a_command_cannot_hide_the_end_of_a_split_header():
    reply = images.reply_text({"summary": "Read " + ENCODED[:4],
                               "commands_run": [ENCODED[4:] + ", " + ENCODED]})
    assert reply["summary"] == "Read [image omitted]"
    assert reply["commands_run"] == ["[image omitted]"]


def test_image_echo_keeps_recognizable_changed_paths():
    paths = ["src/components/NavigationBar.tsx", "src/lib/routing.ts", "README.md", "/src/lib/app.ts"]
    for files in (paths[:1], paths):
        reply = {"status": "done", "summary": ENCODED, "files_changed": files}
        line = codex.image_event(json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": json.dumps(reply)}}))
        answer = codex.parse_codex(line, "", 0, None)
        assert answer.ok and answer.result["files_changed"] == files
        assert ENCODED not in line


@pytest.mark.parametrize("tail", [PARTS[1], PARTS[2], f"src/{PARTS[1]}.tsx", f"src/{PARTS[2]}.tsx"])
def test_a_path_does_not_authorize_an_echo_in_the_file_list(tail):
    name = "src/components/NavigationBar.tsx"
    for files in ([name, tail], [tail, name]):
        reply = images.reply_text({"summary": PARTS[0], "files_changed": files})
        assert name in reply["files_changed"] and "[image omitted]" in reply["files_changed"]
        assert not any(part in json.dumps(reply) for part in PARTS)


def test_path_shaped_fragments_cannot_restore_a_split_header():
    files = ["src/" + ENCODED[:4], ENCODED[4:8] + ".tsx"]
    reply = images.reply_text({"files_changed": files, "next_step": ENCODED[8:]})
    assert not any(part in json.dumps(reply) for part in (*files, ENCODED[8:]))


def test_diagnostic_categories_do_not_copy_arbitrary_output():
    event = {"type": "item.completed", "item": {"type": "command_execution", "exit_code": 1,
                                              "aggregated_output": "permission denied\n" + ENCODED}}
    line = codex.image_event(json.dumps(event))
    assert observed_denials("codex", line, None) == {"access_denied_commands": 1}
    assert ENCODED not in line
    assert codex.image_diagnostic("disk quota exceeded " + ENCODED).strip() == "disk quota exceeded"
    assert "--image" in codex.image_diagnostic("unexpected argument '--image'")


def image_record(tmp_path, kind, sid="sid"):
    return {"run_id": "task1", "kind": kind, "state": "finished", "tier": "T2", "to": "codex",
            "mode": "read", "images": ["private.png"], "ok": False, "session_id": sid,
            "attempts": [], "ts": time.time(), "error": kind, "cwd": str(tmp_path)}


def test_needs_write_never_offers_a_text_only_dispatch(tmp_path):
    rec = image_record(tmp_path, "needs_write")
    card = needsyou._act(rec, None, time.time(), None)
    assert not any(b.get("spends") for b in card["buttons"])
    assert any(b["label"] == "b_not_needed" for b in card["buttons"])
    strings = json.loads((Path(__file__).parents[1] / "ccx/ui_static/strings.json").read_text(encoding="utf-8"))
    for text in [receipt.compact(rec)["hint"], *(lang[card["why"][0]] for lang in strings.values())]:
        for word in ("--image", "--to codex", "--mode write", "--review off"):
            assert word in text
    del rec["images"]
    assert any(b.get("spends") for b in needsyou._act(rec, None, time.time(), None)["buttons"])


@pytest.mark.parametrize("sid", ["sid", None])
def test_no_automatic_restart_or_unattached_resume_even_from_an_old_record(sid, tmp_path):
    rec = image_record(tmp_path, "quota", sid)
    rec.update(quota_stop={"resets_at": time.time() + 1800}, go_on={"at": time.time() + 2000})
    assert not standby.own(rec)
    assert standby.back_at(rec)[0] is None
    receipt_text = receipt.compact(rec)
    assert "by itself at" not in receipt_text.get("go_on", "")
    for kind in ("quota", "interrupted", "timeout", "capacity", "user_stopped"):
        current = {**rec, "kind": kind}
        card = needsyou._act(current, None, time.time(), None)
        assert not card.get("alone") and not any(b.get("spends") for b in card["buttons"])
        if kind in ("quota", "timeout", "capacity"):
            assert card["why"] == ["w_image_retry", {"cmd": images.command(current), "at": ""}]
        for text in (receipt.compact(current)["hint"], stop.way_on(current)):
            assert ("ccx resume task1" if sid else "ccx run --to codex") in text
            assert "--image" in text and "private.png" not in text
    with mock.patch.object(standby.ledger, "load_run", return_value=rec):
        assert not isinstance(standby._due(None, {}, "task1", {"at": 1}, {}, time.time()), dict)


def test_no_watch_registration_or_settlement_for_images(tmp_path, monkeypatch):
    monkeypatch.delenv("CCX_PARENT_RUN", raising=False)
    beat = mock.Mock(record=image_record(tmp_path, "quota"))
    with (mock.patch.object(standby, "load_config", return_value={"run": {"go_on": True}}),
          mock.patch.object(standby, "may", return_value=True),
          mock.patch.object(standby.Watch, "_start"), mock.patch.object(standby, "waitlist") as listing):
        watch = standby.Watch(None, beat)
        watch._begin()
        watch.end()
        assert not listing.mock_calls
        assert "go_on" not in beat.record


@pytest.mark.parametrize("sid", ["sid", None])
def test_follow_up_hints_choose_a_supported_image_command(tmp_path, sid):
    for kind in ("env", "over_budget", "no_changes", "no_answer", "check_failed"):
        rec = {**image_record(tmp_path, kind, sid), "mode": "write", "check": {"cmd": "pytest", "exit": 1, "passed": False}}
        hint = receipt.compact(rec)["hint"]
        expected = "ccx resume task1" if sid else "ccx run --to codex --mode write"
        assert expected + " --image FILE --review off" in hint
        if kind == "env":
            assert ("--env-fixed" in hint) == bool(sid)
            assert expected + " --image FILE" in envfail.env_refusal(rec)["needs_lead"]
            assert expected + " --image FILE" in needsyou._act(rec, None, time.time(), None)["why"][1]["cmd"]


def test_clean_lead_line_keeps_only_image_metadata(monkeypatch, tmp_path):
    monkeypatch.setenv("CCX_LEAD_VIEW", "line")
    rec = {**image_record(tmp_path, "ok"), "ok": True, "result": {"status": "done", "summary": "Read it"},
           "check": {"cmd": "pytest -q", "passed": True, "exit": 0}, "images": ["private.png", "second.png"]}
    out, short = leadview.render(receipt.compact(rec), {})
    assert short
    assert out["image_input"]["count"] == 2
    assert out["image_input"]["channel"] == "codex --image"
    assert ".png" not in json.dumps(out)


def test_native_image_protocol_requires_an_explicit_target():
    from ccx import images
    from ccx.agents import NAMES

    assert [name for name in NAMES if images.native_target(name)] == ["codex"]
    for target in (None, "", "auto", "Codex", "codex:other", ["codex"], {"to": "codex"}):
        assert not images.native_target(target)
