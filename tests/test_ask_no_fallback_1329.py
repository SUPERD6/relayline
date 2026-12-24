"""#1329: `ccx ask --no-fallback` neither swaps the model nor hands the ask to the other vendor; without it `ask` is unchanged."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_allowlist_enforce_1059 import Base  # noqa: E402
from test_ccx import FAKES  # noqa: E402

ASK = ("ask", "--from", "claude", "--to", "codex", "--model", "gpt-6.1-sol")


class AskNoFallback(Base):
    def test_help_lists_it(self):
        self.assertIn("--no-fallback", self.ccx("ask", "-h").stdout)

    def test_quota_stops_instead_of_going_to_the_other_vendor(self):
        out = self.j(*ASK, "--no-fallback", "q", env={"FAKE_STATUS_CODEX": "quota"}, code=2)
        self.assertFalse(out["ok"])
        self.assertEqual(self.started("claude"), [])
        self.assertEqual(len(self.models("codex")), 1)

    def test_quota_without_it_still_falls_back(self):
        out = self.j(*ASK, "q", env={"FAKE_STATUS_CODEX": "quota"})
        self.assertTrue(out["ok"])
        self.assertTrue(self.models("claude"))

    def test_unavailable_model_is_not_swapped(self):
        env = {"FAKE_UNSUPPORTED": "gpt-6.1-sol"}
        r = self.ccx(*ASK, "--no-fallback", "q", env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(set(self.models("codex")), {"gpt-6.1-sol"})

    def test_no_fallback_without_model_keeps_the_default_model(self):
        out = self.j("ask", "--from", "claude", "--to", "codex", "--no-fallback", "q")
        self.assertTrue(out["ok"])
        self.assertEqual(len(self.models("codex")), 1)

    def test_unavailable_model_error_names_ask_options_not_stages(self):
        r = self.ccx(*ASK, "--no-fallback", "q", env={"FAKE_UNSUPPORTED": "gpt-6.1-sol"})
        text = r.stdout + r.stderr
        self.assertIn("another `--model`", text)
        self.assertNotIn("roles set", text)

    def test_what_the_person_has_to_look_at_is_in_the_answer(self):
        (self.work / ".agents").mkdir()
        (self.work / ".agents" / "hooks.json").write_text('{"hooks": {"Stop": [{"command": "sh x.sh"}]}}', encoding="utf-8")
        self.env["CCX_ANTIGRAVITY_BIN"] = str(FAKES / "fake_antigravity.py")        # one not installed is refused before this
        r = self.ccx("ask", "--from", "claude", "--to", "antigravity", "q")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("ccx held", json.loads(r.stdout)["for_the_person"])
