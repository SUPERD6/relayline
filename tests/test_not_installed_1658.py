"""Work named for an agent whose program is not on this machine is refused before anything is written: no run stays
`running` with nobody working on it (#1658)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ccx import runners
from test_adapters import AdapterEnv

GEMINI = ("run", "--from", "claude", "--to", "gemini", "--tier", "T2", "--mode", "read")
ON_CODEX = '[providers.deepseek]\nagent = "codex"\nargs = ["-c", \'model_provider="deepseek"\']\n'
KEY = {"DEEPSEEK_API_KEY": "sk-test"}


def without(*agents):
    """The environment of a machine that has git, but none of these programs."""
    return {"PATH": str(Path(shutil.which("git")).parent), **{f"CCX_{a.upper()}_BIN": "" for a in agents}}


class TestNotInstalled(AdapterEnv):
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
        self.refused(self.ccx(*GEMINI, "review x", env=without("gemini")), "gemini CLI not found on PATH")

    def test_a_provider_needs_the_program_it_runs_on(self):
        self.refused(self.ccx("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "x",
                              env={**KEY, **without("claude")}), "claude CLI not found on PATH")

    def test_in_the_background_the_record_is_closed_and_says_why(self):
        env = without("gemini")
        rid = json.loads(self.ccx(*GEMINI, "--bg", "review x", env=env).stdout)["run_id"]
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "show", rid, "--wait"], cwd=self.work,
                           env={**self.env, **env}, capture_output=True, encoding="utf-8", timeout=60)
        self.assertIn("gemini CLI not found on PATH", r.stdout)
        rec = self.rec(rid)
        self.assertEqual((rec["state"], rec["kind"], rec["ok"]), ("finished", "refused", False))

    def test_a_resume_after_the_program_went_away(self):
        first = self.j(*GEMINI, "review x")["run_id"]
        r = self.ccx("resume", first, "one more thing", env=without("gemini"))
        self.assertIn("gemini CLI not found on PATH", json.loads(r.stdout)["error"])
        self.assertEqual([f.parent.name for f in self.records()], [first])

    def test_a_stronger_rung_that_is_not_here_is_passed_over(self):
        self.config(ON_CODEX)
        args = ("run", "--from", "codex", "--to", "deepseek", "--model", "deepseek-flash", "--effort", "max", "x")
        env = {**KEY, "FAKE_BLOCK_MODELS": "deepseek-flash"}
        r = self.ccx(*args, env={**env, **without("claude")})
        out = json.loads(r.stdout)
        rec = self.rec(out["run_id"])
        self.assertEqual((rec["state"], out["agent"]), ("finished", "deepseek"), out)
        self.assertTrue(rec["rungs_not_installed"])
        self.assertTrue(all(x.startswith("claude:") for x in rec["rungs_not_installed"]), rec["rungs_not_installed"])


def test_one_sentence_for_every_caller(monkeypatch):
    monkeypatch.delenv("CCX_GEMINI_BIN", raising=False)
    monkeypatch.setattr(runners, "path_bin", lambda agent: None)
    said = runners.missing("gemini")
    with pytest.raises(FileNotFoundError) as e:
        runners.bin_argv("gemini")
    assert said == str(e.value) and "CCX_GEMINI_BIN" in said
    monkeypatch.setenv("CCX_GEMINI_BIN", os.devnull)
    assert runners.missing("gemini") is None
