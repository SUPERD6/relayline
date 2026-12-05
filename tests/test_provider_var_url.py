"""A provider whose endpoint is written as "$VAR" in [providers] (qwen: $DASHSCOPE_ANTHROPIC_BASE_URL) is told
apart like one with a literal address: the lead is recorded as that provider, and a native Claude sub-agent gets
neither its endpoint nor its key (#908). Fake CLIs and fake values only."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import runners  # noqa: E402,F401  (imported first: ccx.agents alone hits an import cycle)
from ccx.commands.common import lead_identity  # noqa: E402
from ccx.config import load_config, provider_has_url  # noqa: E402
from ccx.delegate import _child_env  # noqa: E402
from test_ccx import Env  # noqa: E402

URL = "https://fake-qwen.invalid/apps/anthropic"
VAR = "DASHSCOPE_ANTHROPIC_BASE_URL"


def lead_env(**extra):
    return {"CLAUDECODE": "1", "ANTHROPIC_BASE_URL": URL, "ANTHROPIC_API_KEY": "fake-qwen-lead-key", VAR: URL, **extra}


class TestIdentity(unittest.TestCase):
    def test_the_shipped_qwen_address_is_a_variable(self):
        # the premise of this file: if the config changes, these tests need another provider
        self.assertEqual(load_config()["providers"]["qwen"]["env"]["ANTHROPIC_BASE_URL"], "$" + VAR)

    def test_qwen_behind_claude_code(self):
        # expanded from the env that was passed in, not from this process's
        with mock.patch.dict(os.environ):
            os.environ.pop(VAR, None)
            self.assertEqual(lead_identity(lead_env(), load_config()), "qwen")
            self.assertEqual(lead_identity(lead_env(ANTHROPIC_BASE_URL=URL + "/"), load_config()), "qwen")
            self.assertEqual(lead_identity(lead_env(**{VAR: URL + "/"}), load_config()), "qwen")

    def test_unset_or_empty_variable_matches_nothing(self):
        for value in (None, "", "/"):
            env = lead_env()
            if value is None:
                del env[VAR]
            else:
                env[VAR] = value
            with self.subTest(value=value):
                self.assertEqual(lead_identity(env, load_config()), "claude")
                # an address that is empty once its slash is stripped must not match the empty expansion
                self.assertEqual(lead_identity({**env, "ANTHROPIC_BASE_URL": "/"}, load_config()), "claude")


class TestNameCase(unittest.TestCase):
    def test_name_ignores_case_on_windows_only(self):
        # dict(os.environ) has upper-case names on Windows, while os.environ (what provider_env reads) ignores case
        pv = {"env": {"ANTHROPIC_BASE_URL": "$fake_Url_908"}}
        env = {"FAKE_URL_908": URL}
        for name, found in (("nt", True), ("posix", False)):
            with self.subTest(os_name=name), mock.patch("os.name", name):
                self.assertEqual(provider_has_url(pv, URL, env), found)
                self.assertTrue(provider_has_url(pv, URL, {"fake_Url_908": URL}))     # as written: either way


class TestChildEnv(unittest.TestCase):
    def child(self, **env):
        with mock.patch.dict(os.environ, env):
            return _child_env("claude", "fake-908")

    def test_native_claude_gets_neither_endpoint_nor_key(self):
        env = self.child(**lead_env())
        # .get, not assertNotIn on env: a failure would print this machine's whole environment into the log
        self.assertIsNone(env.get("ANTHROPIC_BASE_URL"))
        self.assertIsNone(env.get("ANTHROPIC_API_KEY"))

    def test_empty_variable_leaves_an_unknown_endpoint_alone(self):
        env = self.child(**lead_env(ANTHROPIC_BASE_URL="/", **{VAR: ""}))
        self.assertEqual(env.get("ANTHROPIC_BASE_URL"), "/")
        self.assertEqual(env.get("ANTHROPIC_API_KEY"), "fake-qwen-lead-key")


class TestQwenLeadRuns(Env):
    def test_qwen_lead_and_claude_works_on_its_own_login(self):
        r = self.ccx("run", "--to", "claude", "--tier", "T1", "--mode", "read", "--no-ab", "look at a.py",
                     env={**self.env, **lead_env(DASHSCOPE_API_KEY="fake-qwen-provider-key")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        run_id = json.loads(r.stdout)["run_id"]
        rows = [json.loads(x) for x in (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(next(x for x in rows if x.get("run_id") == run_id)["caller"], "qwen")
        call = [c for c in self.calls() if c.get("agent") == "claude"][-1]
        self.assertIsNone(call["base_url"])
        self.assertIsNone(call["api_key"])
        self.assertEqual(call["credential_vars"], [])     # no key or endpoint variable at all, not just the two above


if __name__ == "__main__":
    unittest.main()
