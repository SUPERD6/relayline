"""Work named for an agent whose program is not on this machine is refused before anything is written: no run stays
`running` with nobody working on it (#1658)."""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

import pytest

from ccx import runners
from test_adapters import AdapterEnv

GEMINI = ("run", "--from", "claude", "--to", "gemini", "--tier", "T2", "--mode", "read")
ON_CODEX = '[providers.deepseek]\nagent = "codex"\nargs = ["-c", \'model_provider="deepseek"\']\n'
KEY = {"DEEPSEEK_API_KEY": "sk-test"}


def git_only(folder):
    """A folder for PATH with git and nothing else: a real AI's program often sits beside git, and must not start."""
    git = Path(shutil.which("git"))
    if os.name == "nt":
        beside = [a for a in ("claude", "codex", "gemini") if shutil.which(a, path=str(git.parent))]
        if beside:
            raise unittest.SkipTest(f"{', '.join(beside)} is in git's own folder")
        return str(git.parent)
    folder.mkdir(exist_ok=True)
    if not (folder / "git").exists():
        (folder / "git").symlink_to(git)
    return str(folder)


class TestNotInstalled(AdapterEnv):
    def without(self, *agents):
        """The environment of a machine that has git, but none of these programs."""
        return {"PATH": git_only(Path(self.tmp.name) / "git-only"), **{f"CCX_{a.upper()}_BIN": "" for a in agents}}

    def records(self):
        return list((self.hub / "ccx" / "runs").glob("*/run.json"))

    def config(self, text):
        f = self.hub / "ccx" / "tiers.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    def refused(self, r, word):
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(word, json.loads(r.stdout)["error"])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.records(), [])
        runs = self.hub / "ccx" / "runs"
        self.assertEqual([d.name for d in runs.iterdir()] if runs.is_dir() else [], [])       # no empty folder either

    def test_no_record_is_left(self):
        self.refused(self.ccx(*GEMINI, "review x", env=self.without("gemini")), "gemini CLI not found on PATH")

    def test_a_provider_needs_the_program_it_runs_on(self):
        self.refused(self.ccx("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "x",
                              env={**KEY, **self.without("claude")}), "claude CLI not found on PATH")

    def test_in_the_background_the_record_is_closed_and_says_why(self):
        env = self.without("gemini")
        rid = json.loads(self.ccx(*GEMINI, "--bg", "review x", env=env).stdout)["run_id"]
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "show", rid, "--wait"], cwd=self.work,
                           env={**self.env, **env}, capture_output=True, encoding="utf-8", timeout=60)
        self.assertIn("gemini CLI not found on PATH", r.stdout)
        rec = self.rec(rid)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("finished", "refused", False))

    def test_a_resume_after_the_program_went_away(self):
        first = self.j(*GEMINI, "review x")["run_id"]
        r = self.ccx("resume", first, "one more thing", env=self.without("gemini"))
        self.assertIn("gemini CLI not found on PATH", json.loads(r.stdout)["error"])
        self.assertEqual([f.parent.name for f in self.records()], [first])

    FLASH = ("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "max", "x")

    def test_a_stronger_rung_that_is_not_here_is_passed_over(self):
        self.config(ON_CODEX)
        env = {**KEY, "FAKE_STATUS_CODEX": "blocked", **self.without("claude")}
        out = json.loads(self.ccx(*self.FLASH, env=env).stdout)
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["state"], out["status"]), ("finished", "blocked"), out)
        self.assertEqual([a["agent"] for a in rec["attempts"]], ["deepseek"])
        self.assertTrue(rec["rungs_not_installed"])
        self.assertTrue(all(x.startswith("claude:") for x in rec["rungs_not_installed"]), rec["rungs_not_installed"])

    def test_nothing_starts_when_only_such_a_rung_is_left(self):
        self.config(ON_CODEX + "daily_usd = 0.0\n")                       # the one asked for has no money left today
        r = self.ccx(*self.FLASH, env={**KEY, **self.without("claude")})
        said = json.loads(r.stdout)["error"]
        self.assertIn("daily budget", said)
        self.assertIn("claude CLI not found on PATH", said)
        self.assertEqual(self.calls(), [])
        self.assertEqual([json.loads(f.read_text(encoding="utf-8"))["state"] for f in self.records()
                          if json.loads(f.read_text(encoding="utf-8"))["state"] != "finished"], [])

    def test_a_task_of_a_batch_is_left_out_and_the_others_run(self):
        """And the exit code still says that not all of the plan ran."""
        f = Path(self.tmp.name) / "plan.json"
        f.write_text(json.dumps({"tasks": [
            {"id": "ok", "to": "codex", "tier": "T2", "mode": "read", "brief": "review a.py"},
            {"id": "no", "to": "gemini", "tier": "T2", "mode": "read", "brief": "review b.py"}]}), encoding="utf-8")
        for extra in ((), ("--lanes", "1"), ("--merge",)):
            with self.subTest(extra=extra):
                r = self.ccx("batch", str(f), "--from", "user", *extra, env=self.without("gemini"))
                out = json.loads(r.stdout)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertEqual([x["ok"] for x in out["results"]], [True])
                self.assertEqual([(x["id"], x["refused"]) for x in out["do_yourself"]], [("no", "not_installed")])
                self.assertIn("gemini CLI not found on PATH", out["do_yourself"][0]["advice"])

    def test_a_way_does_not_begin_when_a_later_step_cannot(self):
        self.refused(self.ccx("way", "--risk", "visible", "--with", "gemini,codex", "do x", env=self.without("gemini")),
                     "gemini CLI not found on PATH")

    def test_a_pre_authorised_proposal_is_not_used_up(self):
        self.j("config", "set", "policy.picked", "balanced")
        size = ("--minutes", "60", "--files", "4")
        prop = self.j("propose", *size, "--to", "codex", "--lead", "claude:opus:high", "--lead-ctx", "0",
                      "rework the parser")["proposal"]
        args = ("run", "--from", "claude", "--to", "codex", "--tradeoff", "save", "--proposal", prop, *size,
                "--kind", "code", "rework the parser")
        self.assertIn("codex CLI not found", self.ccx(*args, env=self.without("codex")).stdout)
        self.assertEqual(self.j(*args)["status"], "done")

    def test_a_yes_is_not_used_up(self):
        r = self.ccx(*GEMINI, "--autonomy", "L1", "--approved", "review x", env=self.without("gemini"))
        self.assertIn("gemini CLI not found", r.stdout)
        self.assertEqual(list(self.hub.rglob("grants.jsonl")), [])
        self.j(*GEMINI, "--autonomy", "L1", "--approved", "review x")
        self.assertEqual(len(list(self.hub.rglob("grants.jsonl"))), 1)        # where a used yes would be


def test_one_sentence_for_every_caller(monkeypatch):
    monkeypatch.delenv("CCX_GEMINI_BIN", raising=False)
    monkeypatch.setattr(runners, "path_bin", lambda agent: None)
    said = runners.missing("gemini")
    with pytest.raises(FileNotFoundError) as e:
        runners.bin_argv("gemini")
    assert said == str(e.value) and "CCX_GEMINI_BIN" in said
    monkeypatch.setenv("CCX_GEMINI_BIN", sys.executable)
    assert runners.missing("gemini") is None
