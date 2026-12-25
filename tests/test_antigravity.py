"""#609: the Antigravity CLI (`agy`) adapter, experimental, against tests/fakes/fake_antigravity.py only. The headless
way here, `[acp] agents = []`; over ACP: test_acp.py; what both must do: test_adapter_contract.py."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest
from test_ccx import FAKES, Env

from ccx import discuss, review
from ccx.agents import acp, antigravity, get, installed, others
from ccx.commands.common import auto_agents, installed_agents
from ccx.commands.ways import _candidates
from ccx.config import load_config, paths
from ccx.agents import bin_argv, find_bin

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
                mock.patch.object(acp, "enabled", return_value=False), tempfile.TemporaryDirectory() as d:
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
    def test_the_error_names_agy_and_a_launcher_is_not_used(self):
        with tempfile.TemporaryDirectory() as d:
            ide = Path(d) / ("antigravity.cmd" if os.name == "nt" else "antigravity")
            ide.write_text("", encoding="utf-8")
            os.chmod(ide, 0o755)
            env = {"PATH": d, "CCX_NO_LOCATE": "1"}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("CCX_ANTIGRAVITY_BIN", None)
                self.assertIsNone(find_bin("antigravity"))
                with self.assertRaisesRegex(FileNotFoundError, "^agy CLI"):
                    bin_argv("antigravity")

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
        self.assertEqual((ad.login_argv, ad.asks_since), (("login", "--status"), (1, 6, 1)))
        self.assertFalse(ad.quota_readable)         # `ccx agents --now` reads it; --to auto still does not pick by it


class OnPath(unittest.TestCase):
    """Real program lookup: a PATH holding only the named (empty) programs, and an empty home and hub."""

    def on_path(self, *names, rows=()):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        for folder in ("bin", "home", "hub/ccx"):
            (root / folder).mkdir(parents=True)
        for name in names:
            f = root / "bin" / (name + ".cmd" if os.name == "nt" else name)
            f.write_text("", encoding="utf-8")
            os.chmod(f, 0o755)
        if rows:
            (root / "hub" / "ccx" / "tiers.toml").write_text(
                "".join(f'[tiers.{t}]\nantigravity = {{ model = "{SLUG}", effort = "default" }}\n' for t in rows),
                encoding="utf-8")
        home = str(root / "home")
        patch = mock.patch.dict(os.environ, {
            "PATH": str(root / "bin"), "CCX_NO_LOCATE": "1", "CCX_HUB": str(root / "hub"), "HOME": home,
            "USERPROFILE": home, "CODEX_HOME": home, "CODEX_SQLITE_HOME": home, "CLAUDE_CONFIG_DIR": home})
        patch.start()
        self.addCleanup(patch.stop)
        for key in [k for k in os.environ if k.startswith("CCX_") and k.endswith("_BIN")]:
            del os.environ[key]                     # patch.stop puts them back
        return load_config(paths())

    def picks(self, cfg, caller, names):
        """What every path that chooses agents on its own answers, as agent names."""
        try:
            talk = discuss.participants(cfg, None)
        except ValueError:
            talk = []
        return {"others": others(caller, cfg), "way": _candidates(cfg, caller, None), "talk": talk,
                "review": [r[0] for r in review.reviewers(cfg, caller, lambda a: a in names)],
                "selftest": auto_agents(cfg, installed_agents(), tier="T1"),
                "auto": auto_agents(cfg, installed_agents())}


class TestOnlyAgyIsAgy(OnPath):
    def test_an_antigravity_launcher_alone_is_not_an_installed_cli(self):
        cfg = self.on_path("codex", "gemini", "antigravity")           # no Claude, no agy
        self.assertIsNone(find_bin("antigravity"))
        self.assertNotIn("antigravity", installed())
        self.assertEqual(others("codex", cfg), ["gemini"])

    def test_agy_on_path_is_found_whatever_else_is_there(self):
        self.on_path("codex", "agy", "antigravity")
        self.assertEqual(Path(find_bin("antigravity")).stem.lower(), "agy")


class TestNotPickedWithoutAModel(OnPath):
    def test_installed_but_no_model_configured(self):
        cfg = self.on_path("codex", "agy")                             # no Claude
        self.assertIn("antigravity", installed())                      # still shown as installed
        self.assertEqual(self.picks(cfg, "codex", ("codex", "antigravity")), {
            "others": [], "way": ["codex"], "talk": [], "review": [], "selftest": ["codex"], "auto": ["codex"]})

    def test_model_rows_make_it_a_candidate(self):
        cfg = self.on_path("codex", "agy", rows=("T1", "T2", "T3", "T4"))
        got = self.picks(cfg, "codex", ("codex", "antigravity"))
        self.assertEqual((got["others"], got["way"], got["talk"]),
                         (["antigravity"], ["antigravity", "codex"], ["codex", "antigravity"]))
        self.assertEqual(got["review"], ["antigravity"])

    def test_a_t1_row_alone_serves_review_and_selftest_only(self):
        cfg = self.on_path("codex", "agy", rows=("T1",))
        got = self.picks(cfg, "codex", ("codex", "antigravity"))
        self.assertEqual((got["review"], got["selftest"], got["way"]),
                         (["antigravity"], ["codex", "antigravity"], ["codex"]))


# What the four older agents got before #609 (recorded on main at 4334d9de), by (installed, caller):
# others, `ccx way` candidates, `ccx discuss` participants, reviewers
# `way` and `ccx selftest` had dsh too: since 2026-12-24 one billed per token works only when a person names it.
BEFORE = {
    ("codex claude gemini dsh", "codex"): ("claude gemini", "claude gemini codex", "codex claude gemini",
                                           "claude gemini claude"),
    ("codex claude gemini dsh", "claude"): ("codex gemini", "codex gemini claude", "codex claude gemini",
                                            "codex gemini codex"),
    ("codex claude", "codex"): ("claude", "claude codex", "codex claude", "claude claude"),
    ("codex claude", "user"): ("codex claude", "codex claude", "codex claude", "codex claude claude codex"),
    ("codex gemini", "codex"): ("gemini", "gemini codex", "codex gemini", "gemini"),
    ("codex gemini", "claude"): ("codex gemini", "codex gemini", "codex gemini", "codex gemini codex"),
    ("claude", "codex"): ("claude", "claude", "", "claude claude"),
}


class TestOlderAgentsUnchanged(OnPath):
    def test_same_picks_with_and_without_agy(self):
        for (names, caller), expected in BEFORE.items():
            names = names.split()
            for extra in ((), ("agy",), ("antigravity",)):
                with self.subTest(installed=names + list(extra), caller=caller):
                    cfg = self.on_path(*names, *extra)
                    got = self.picks(cfg, caller, [*names, "antigravity"])
                    self.assertEqual(tuple(" ".join(got[k]) for k in ("others", "way", "talk", "review")), expected)
                    self.assertEqual(got["selftest"], [n for n in names if n != "dsh"])
                    self.doCleanups()


class TestNothingInstalled(OnPath):
    def test_the_estimate_falls_back_to_the_same_agents_as_before(self):
        from ccx import learn
        from ccx.cli import parse
        from ccx.commands.delegation import _route
        self.on_path()
        hub = Path(os.environ["CCX_HUB"]) / "ccx"
        (hub / "tiers.toml").write_text('[quota]\nrouting = "off"\n', encoding="utf-8")
        with mock.patch.object(learn, "three_way", return_value=None) as seen:
            _route(parse(["route", "--lead", "codex:gpt-6.1-sol:high", "--b", "5", "implement parser"]))
        self.assertEqual(sorted(seen.call_args.args[3]), ["claude", "codex", "gemini"])       # dsh: billed per token, only named


class TestNamedStillRuns(Env):
    """Naming it is the person's choice: without a model it runs on the account's own, never picked that way."""

    def setUp(self):
        super().setUp()
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")

    def runs(self, *args):
        r = self.ccx(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("default", r.stdout)
        calls = [c for c in self.calls() if c["agent"] == "antigravity"]
        self.assertEqual(len(calls), 1)
        self.assertNotIn("--model", calls[0]["argv"])
        self.assertNotIn("--effort", calls[0]["argv"])

    def test_to_without_a_model(self):
        self.runs("run", "--from", "codex", "--to", "antigravity", "--tier", "T2", "--review", "off", "--mode", "read", "look")

    def test_ask_without_a_model(self):
        self.runs("ask", "--from", "codex", "--to", "antigravity", "look")

    def test_a_role_that_names_it(self):
        self.assertEqual(self.ccx("roles", "set", "build", "antigravity:auto").returncode, 0)
        self.runs("run", "--from", "codex", "--role", "build", "--tier", "T2", "--review", "off", "--mode", "read", "look")

    def test_selftest_that_names_it(self):
        self.runs("selftest", "--agents", "antigravity")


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

    def test_a_read_run_passes_the_plan_flags(self):
        # flags only: the fake writes nothing under plan, and ccx does not check whether a read run changed files
        out, rec = self.delegate(mode="read")
        self.assertEqual((out["status"], out["ok"]), ("done", True))
        argv = self.agy_calls()[-1]["argv"]
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        self.assertIn("--sandbox", argv)

    def test_a_read_run_is_told_to_run_no_command(self):
        # agy refuses every command in read mode and ends the run with an empty answer (real run, agy 1.6.1)
        from ccx import prompts
        out, _ = self.delegate(mode="read")
        prompt = self.agy_calls()[-1]["prompt"]
        self.assertIn("Permission: read-only: do not modify files; " + prompts.READ_ANTIGRAVITY + ". If ", prompt)
        self.assertIn(prompts.NEEDS_WRITE, prompt)              # the way to ask for edits stays
        self.assertIn(prompts.SELFCHECK_READ_ANTIGRAVITY, prompt)
        self.assertNotIn("find files, search text", prompt)         # agy starts with no such tool
        self.assertIn("you cannot do either here", prompt)
        for wrong in ("your shell tool works", "run the relevant tests", "List what you ran"):
            self.assertNotIn(wrong, prompt)
        saved = (self.hub / "ccx" / "runs" / out["run_id"] / "prompt.md").read_text(encoding="utf-8")
        self.assertIn(prompts.READ_ANTIGRAVITY, saved)          # the record shows what was sent

    def test_a_read_run_with_a_check_need_not_run_it(self):
        from ccx import prompts
        self.delegate("--check", "python -c pass", mode="read")
        prompt = self.agy_calls()[-1]["prompt"]
        self.assertIn(prompts.READ_ANTIGRAVITY, prompt)
        self.assertIn("you may skip it", prompt)

    def test_slim_prompt_asks_for_no_command_either(self):
        from ccx import prompts
        text = f"x\nPermission: {prompts.READ_PERMISSION}. If\n## Finish\n{prompts.SELFCHECK_SLIM}\nend"
        sent = prompts.for_antigravity_read(text)
        self.assertNotIn("tests or commands that exist", sent)
        self.assertTrue(sent.endswith(prompts.SELFCHECK_READ_ANTIGRAVITY + "\nend"), sent)
        self.assertEqual(prompts.for_antigravity_read("one more thing"), "one more thing")

    def test_codex_gets_the_common_text_when_antigravity_hits_its_quota(self):
        # Codex reads files only through its shell: Antigravity's "run no command" must not follow the run there
        from ccx import prompts
        (self.hub / "ccx").mkdir(exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text(
            f'[tiers.T2]\nantigravity = {{ model = "{SLUG}", effort = "default" }}\n', encoding="utf-8")
        r = self.ccx("run", "--from", "claude", "--to", "antigravity", "--tier", "T2", "--mode", "read", "--review",
                     "off", "--no-ab", "look at check.py", env={"FAKE_STATUS_ANTIGRAVITY": "quota"})
        sent = {c["agent"]: c["prompt"] for c in self.calls() if c.get("prompt")}
        self.assertEqual(set(sent), {"antigravity", "codex"}, r.stdout + r.stderr)
        self.assertIn(prompts.READ_ANTIGRAVITY, sent["antigravity"])
        self.assertIn("Permission: " + prompts.READ_PERMISSION, sent["codex"])
        self.assertIn(prompts.SELFCHECK, sent["codex"])
        self.assertNotIn(prompts.READ_ANTIGRAVITY, sent["codex"])

    def test_a_prompt_first_made_for_claude_or_codex_is_adapted(self):
        from ccx import prompts
        for first in ("codex", "claude"):
            with self.subTest(first=first):
                n = len(self.calls())
                r = self.ccx("run", "--from", "user", "--to", first, "--tier", "T2", "--mode", "read", "--review", "off",
                             "--no-ab", "look at check.py")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                common = next(c["prompt"] for c in self.calls()[n:] if c.get("prompt"))
                sent = prompts.for_antigravity_read(common)
                self.assertIn(prompts.READ_ANTIGRAVITY, sent)
                for wrong in ("your shell tool works", "--no-ext-diff", "run the relevant tests"):
                    self.assertNotIn(wrong, sent)

    def test_a_write_run_keeps_its_text(self):
        from ccx import prompts
        self.delegate("--check", "python check.py")
        prompt = self.agy_calls()[-1]["prompt"]
        self.assertIn("Permission: you may edit files in the workspace", prompt)
        self.assertNotIn(prompts.READ_ANTIGRAVITY, prompt)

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
        from ccx import prompts
        prompt = self.agy_calls()[-1]["prompt"]
        self.assertIn("Permission: read-only review: modify nothing; " + prompts.READ_ANTIGRAVITY, prompt)
        self.assertIn("rather than calling it missing", prompt)     # it cannot search, so "not seen" is no finding
        self.assertNotIn("your shell tool works", prompt)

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

    @pytest.mark.serial
    def test_timeout_is_resumable(self):
        self.assertEqual(self.ccx("config", "set", "defaults.timeout_sec", "3").returncode, 0)
        out, rec = self.delegate("--no-escalate", status="timeout", code=2)
        self.assertEqual(rec["attempts"][-1]["kind"], "timeout")
        self.assertEqual(rec["session_id"][:4], "agy-")
        r = self.ccx("resume", out["run_id"], "go on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(rec["session_id"], self.agy_calls()[-1]["argv"])

    def test_without_a_model_it_uses_the_accounts_own(self):
        r = self.ccx("run", "--from", "codex", "--to", "antigravity", "--tier", "T2", "--mode", "read", "--review", "off", "x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("--model", self.agy_calls()[-1]["argv"])


if __name__ == "__main__":
    unittest.main()
