"""#609: the Antigravity CLI (`agy`) adapter, experimental, against tests/fakes/fake_antigravity.py only."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_ccx import FAKES, Env

from ccx.agents import antigravity, get, installed, others

SLUG = "gemini-4-hydrogen-medium"


def stream(*events) -> str:
    return "".join(json.dumps(e) + "\n" for e in events)


def result(**more) -> dict:
    return {"event": "result", "result": {"conversation_id": "c1", "status": "SUCCESS", "response": "", **more}}


DONE = {"status": "done", "summary": "ok"}


class TestParse(unittest.TestCase):
    def test_structured_output_wins_and_cache_is_not_part_of_input(self):
        out = antigravity.parse_antigravity(stream(result(
            response="not the answer", structured_output=DONE,
            usage={"input_tokens": 278, "output_tokens": 582, "thinking_tokens": 551, "cache_read_tokens": 30214})),
            "", 0)
        self.assertTrue(out.ok, out.error)
        self.assertEqual((out.result, out.session_id), (DONE, "c1"))
        self.assertEqual((out.usage["input_tokens"], out.usage["cached_input_tokens"], out.usage["output_tokens"]),
                         (278, 30214, 582))                    # thinking is already in output_tokens

    def test_json_in_response_when_no_structured_output(self):
        out = antigravity.parse_antigravity(stream(result(response=f"```json\n{json.dumps(DONE)}\n```")), "", 0)
        self.assertTrue(out.ok, out.error)
        self.assertEqual(out.result, DONE)

    def test_json_from_a_message_in_the_middle_is_not_the_result(self):
        step = {"event": "step_update", "step_update": {"conversation_id": "c1", "step_type": "agent_response",
                                                        "text_delta": json.dumps(DONE)}}
        out = antigravity.parse_antigravity(stream(step, result()), "", 0)
        self.assertEqual((out.ok, out.result, out.raw_text), (False, None, json.dumps(DONE)))

    def test_every_status_but_success_fails_even_with_exit_0(self):
        for status in ("ERROR", "CANCELED", "INTERRUPTED", "INVALID", "WAITING", "RUNNING"):
            out = antigravity.parse_antigravity(stream(result(status=status, structured_output=DONE)), "", 0)
            self.assertFalse(out.ok, status)
            self.assertEqual(out.error, f"status {status}")

    def test_no_result_json_is_not_read_as_a_login_problem(self):
        # stderr carries permission notices; a successful status with an unreadable answer is just an error
        out = antigravity.parse_antigravity(stream(result(response="looks fine")),
                                            "denied: curl https://example.invalid/login", 0)
        self.assertFalse(out.ok)
        self.assertEqual((out.kind, out.auth_problem), ("error", False))

    def test_not_signed_in(self):
        out = antigravity.parse_antigravity("", "Error: authentication required. Run `agy` once to sign in.\n", 1)
        self.assertFalse(out.ok)
        self.assertEqual((out.kind, out.auth_problem, out.session_id), ("auth", True, None))

    def test_unknown_model_as_one_envelope(self):
        # the headless page's example of --output-format json: no "event" key, an empty conversation id
        envelope = {"conversation_id": "", "status": "ERROR", "response": "",
                    "error": 'invalid model selection (--model "x" --effort ""): model x is not recognized'}
        out = antigravity.parse_antigravity(json.dumps(envelope) + "\n", "", 1)
        self.assertEqual((out.ok, out.kind, out.session_id), (False, "model", None))

    def test_agy_error_line_is_the_message_when_there_is_no_result(self):
        out = antigravity.parse_antigravity("", "progress\nAGY_ERROR: 429 too many requests\nmore\n", 3)
        self.assertEqual(out.kind, "quota")
        self.assertIn("AGY_ERROR", out.error)

    def test_killed_run_keeps_the_conversation_and_the_steps_usage(self):
        usage = {"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 50}
        step = {"event": "step_update", "step_update": {"conversation_id": "c9", "step_type": "agent_response",
                                                        "state": "DONE", "text_delta": "part", "usage": usage}}
        out = antigravity.parse_antigravity(
            stream({"event": "init", "conversation_id": "c9"}, step, step) + '{"event":"res', "", -1)
        self.assertEqual((out.ok, out.session_id, out.raw_text), (False, "c9", "partpart"))
        self.assertEqual((out.usage["input_tokens"], out.usage["cached_input_tokens"], out.usage["output_tokens"]),
                         (200, 100, 20))

    def test_junk_lines_are_skipped(self):
        junk = 'warning: x\n[]\n3\nnull\n{"event":"step_update","step_update":[]}\n{"event":"result","result":1}\n{'
        out = antigravity.parse_antigravity(junk + "\n" + stream(result(structured_output=DONE)), "", 0)
        self.assertTrue(out.ok, out.error)


class TestBuild(unittest.TestCase):
    def build(self, model=SLUG, effort="medium", resume=None):
        with mock.patch.dict(os.environ, {"CCX_ANTIGRAVITY_BIN": str(FAKES / "fake_antigravity.py")}), \
                tempfile.TemporaryDirectory() as d:
            return antigravity.ADAPTER.build(model=model, effort=effort, perm=["--mode", "plan"], cwd=Path(d),
                                             prompt="第一行\nline two", run_dir=Path(d), resume_id=resume)

    def test_prompt_is_one_stdin_line_never_an_argument(self):
        inv = self.build()
        self.assertEqual(inv.stdin.count("\n"), 1)
        msg = json.loads(inv.stdin)
        self.assertEqual(msg["event"], "user")
        self.assertIn("第一行\nline two", msg["message"]["content"])
        self.assertIn("JSON schema", msg["message"]["content"])
        self.assertNotIn("line two", " ".join(inv.argv))
        self.assertNotIn("-p", inv.argv)
        self.assertNotIn("--conversation", inv.argv)

    def test_effort(self):
        self.assertNotIn("--effort", self.build().argv)                # the slug says -medium already
        inv = self.build(model="some-model", effort="high")
        self.assertEqual(inv.argv[inv.argv.index("--effort") + 1], "high")
        self.assertNotIn("--effort", self.build(model="some-model", effort="default").argv)

    def test_resume(self):
        inv = self.build(resume="abc")
        self.assertEqual(inv.argv[inv.argv.index("--conversation") + 1], "abc")


class TestFindingTheCli(unittest.TestCase):
    def test_only_agy_is_looked_for_never_an_antigravity_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            ide = Path(d) / ("antigravity.cmd" if os.name == "nt" else "antigravity")
            ide.write_text("", encoding="utf-8")
            os.chmod(ide, 0o755)
            env = {"PATH": d, "CCX_NO_LOCATE": "1"}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CCX_ANTIGRAVITY_BIN", None)
                self.assertIsNone(antigravity.locate_agy())
                with self.assertRaisesRegex(FileNotFoundError, "agy"):
                    antigravity.agy_argv()
                agy = Path(d) / ("agy.exe" if os.name == "nt" else "agy")
                agy.write_text("", encoding="utf-8")
                os.chmod(agy, 0o755)
                self.assertEqual(Path(antigravity.locate_agy()).name.lower(), agy.name)

    def test_the_installers_folder_when_agy_is_not_on_path(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "empty").mkdir()
            agy = Path(d) / ("agy/bin/agy.exe" if os.name == "nt" else ".local/bin/agy")
            agy.parent.mkdir(parents=True)
            agy.write_text("", encoding="utf-8")
            os.chmod(agy, 0o755)
            env = {"PATH": str(Path(d) / "empty"), "LOCALAPPDATA": d, "HOME": d, "USERPROFILE": d}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CCX_NO_LOCATE", None)
                self.assertEqual(Path(antigravity.locate_agy()), agy)

    def test_not_installed_means_not_picked(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"PATH": d, "CCX_NO_LOCATE": "1"}):
            os.environ.pop("CCX_ANTIGRAVITY_BIN", None)
            self.assertNotIn("antigravity", installed())
            self.assertNotIn("antigravity", others("codex", {}))

    def test_experimental_and_not_a_lead(self):
        ad = get("antigravity")
        self.assertEqual((ad.support, ad.vendor, ad.can_lead, ad.can_work, ad.can_resume),
                         ("community", "google", False, True, True))
        self.assertIn("experimental", ad.permissions)
        self.assertIsNone(ad.login_argv)


class AgyEnv(Env):
    """A Codex lead with antigravity as the sub-agent, in a git checkout."""

    def setUp(self):
        super().setUp()
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")
        for args in (("init", "-q"), ("config", "user.name", "test"), ("config", "user.email", "t@example.com")):
            self.git(*args)
        (self.work / ".gitignore").write_text(".ccx/\n__pycache__/\n", encoding="utf-8")
        (self.work / "check.py").write_text(
            "from pathlib import Path\nassert Path('agy.txt').read_text().strip() == 'ok'\n", encoding="utf-8")
        self.git("add", "--", ".gitignore", "check.py")
        self.git("commit", "-qm", "base")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout.strip()

    def delegate(self, *args, mode="write", status="done", code=0, model=SLUG, env=None):
        r = self.ccx("run", "--from", "codex", "--to", "antigravity", "--model", model, "--mode", mode,
                     "--review", "off", "--no-fallback", "--no-ab", *args, "make agy.txt",
                     env={"FAKE_STATUS_ANTIGRAVITY": status, **(env or {})})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        rec = json.loads((self.hub / "ccx" / "runs" / out["run_id"] / "run.json").read_text(encoding="utf-8"))
        return out, rec

    def agy_calls(self):
        return [c for c in self.calls() if c["agent"] == "antigravity"]


class TestCodexLead(AgyEnv):
    def test_write_task_checked_and_accepted(self):
        out, rec = self.delegate("--check", "python check.py")
        self.assertEqual((out["agent"], out["status"], out["ok"]), ("antigravity", "done", True))
        self.assertTrue(rec["check"]["passed"])
        self.assertEqual((out["tokens"]["input"], out["tokens"]["cached"], out["tokens"]["output"]), (3000, 6000, 300))
        argv = self.agy_calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("--mode") + 1], "auto")
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertEqual(rec["session_id"][:4], "agy-")
        r = self.ccx("verify", out["run_id"], "--ok", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_write_in_a_worktree_comes_back(self):
        out, _ = self.delegate("--check", "python check.py", "--worktree")
        self.assertTrue(out["ok"], out)
        self.assertNotEqual(Path(self.agy_calls()[-1]["cwd"]).resolve(), self.work.resolve())

    def test_read_only_review(self):
        out, rec = self.delegate(mode="read")
        self.assertEqual((out["status"], out["ok"]), ("done", True))
        argv = self.agy_calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        self.assertIn("--sandbox", argv)
        self.assertFalse((self.work / "agy.txt").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_independent_review_of_codex_work(self):
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            f'[review]\nby = {{ codex = "antigravity:{SLUG}:default" }}\nalso = []\n', encoding="utf-8")
        r = self.ccx("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write", "--review", "on",
                     "--no-ab", "--no-fallback", "edit", env={"FAKE_WRITE": "a.py=x = 1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["review"]["verdict"], out["review"]["by"].split(":")[0]), ("pass", "antigravity"))
        self.assertIn("plan", self.agy_calls()[-1]["argv"])

    def test_resume_uses_the_conversation_id(self):
        out, rec = self.delegate()
        r = self.ccx("resume", out["run_id"], "one more thing")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        argv = self.agy_calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("--conversation") + 1], rec["session_id"])
        self.assertEqual(json.loads(r.stdout)["agent"], "antigravity")

    def test_denied_but_exit_0_is_not_done(self):
        out, rec = self.delegate(status="denied", code=2)           # claims agy.txt, wrote nothing
        self.assertEqual((out["ok"], rec["kind"], rec["no_changes"]), (False, "no_changes", True))
        out, rec = self.delegate("--check", "python check.py", "--no-escalate", status="denied")
        self.assertEqual((out["kind"], rec["check"]["passed"]), ("check_failed", False))

    def test_partly_done(self):
        out, _ = self.delegate("--check", "python check.py", "--no-escalate", status="partial")
        self.assertEqual((out["status"], out["kind"], out["files_changed"]), ("partial", "check_failed", ["half.txt"]))

    def test_answer_that_is_not_the_schema(self):
        out, rec = self.delegate("--no-escalate", status="bad_schema", code=2)
        self.assertEqual((out["ok"], rec["attempts"][-1]["kind"]), (False, "error"))

    def test_failures_keep_their_kind(self):
        for status, kind in (("no_login", "auth"), ("quota", "quota"), ("bad_model", "model")):
            out, rec = self.delegate("--no-escalate", status=status, code=2)
            self.assertFalse(out["ok"], status)
            self.assertEqual(rec["attempts"][-1]["kind"], kind, status)

    def test_timeout_is_resumable(self):
        self.assertEqual(self.ccx("config", "set", "defaults.timeout_sec", "3").returncode, 0)
        out, rec = self.delegate("--no-escalate", status="timeout", code=2)
        self.assertEqual(rec["attempts"][-1]["kind"], "timeout")
        self.assertEqual(rec["session_id"][:4], "agy-")
        r = self.ccx("resume", out["run_id"], "go on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(rec["session_id"], self.agy_calls()[-1]["argv"])

    def test_without_a_model_it_says_what_is_missing(self):
        r = self.ccx("run", "--from", "codex", "--to", "antigravity", "--tier", "T2", "x")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no antigravity model configured", r.stdout + r.stderr)
        self.assertEqual(self.agy_calls(), [])


if __name__ == "__main__":
    unittest.main()
