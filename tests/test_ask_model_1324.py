"""#1324: `ccx ask --model/--effort` pins the model like `ccx run --model`; without them `ask` is unchanged."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_allowlist_enforce_1059 import Base  # noqa: E402


class AskModel(Base):
    def test_model_is_pinned_and_still_read_only(self):
        out = self.j("ask", "--from", "claude", "--to", "codex", "--model", "gpt-pinned-x", "is it right?")
        self.assertEqual(out["model"], "gpt-pinned-x/low")
        self.assertEqual(self.models("codex"), ["gpt-pinned-x"])
        argv = self.calls()[-1]["argv"]
        self.assertIn('sandbox_mode="read-only"', argv)
        self.assertIn('model_reasoning_effort="low"', argv)

    def test_effort_with_model(self):
        self.j("ask", "--from", "claude", "--to", "codex", "--model", "gpt-pinned-x", "--effort", "high", "q")
        self.assertIn('model_reasoning_effort="high"', self.calls()[-1]["argv"])

    def test_effort_alone_is_said_and_ignored(self):
        r = self.ccx("ask", "--from", "claude", "--to", "codex", "--effort", "high", "q")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--effort is used only together with --model", r.stderr)
        self.assertIn('model_reasoning_effort="low"', self.calls()[-1]["argv"])

    def test_default_unchanged_without_model(self):
        self.j("ask", "--from", "claude", "q")
        self.assertNotIn("gpt-pinned-x", json.dumps(self.calls()[-1]["argv"]))

    def test_model_outside_allowlist_is_refused_and_not_started(self):
        self.allow("codex:gpt-ok")
        before = len(self.models("codex"))
        r = self.ccx("ask", "--from", "claude", "--to", "codex", "--model", "gpt-other", "q")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("security.allowed_models", r.stdout + r.stderr)
        self.assertEqual(len(self.models("codex")), before)

    def test_listed_model_runs(self):
        self.allow("codex:gpt-ok")
        out = self.j("ask", "--from", "claude", "--to", "codex", "--model", "gpt-ok", "q")
        self.assertEqual(out["model"], "gpt-ok/low")

    def test_no_same_vendor_note_when_model_picks_own_vendor(self):
        r = self.ccx("ask", "--from", "claude", "--model", "sonnet", "q")
        self.assertNotIn("same vendor as you", r.stdout + r.stderr)

    def test_refusal_names_model_option(self):
        self.allow("codex:gpt-ok")
        r = self.ccx("ask", "--from", "claude", "--to", "codex", "--model", "gpt-other", "q")
        self.assertIn("--model", r.stdout + r.stderr)
        self.assertNotIn("a model the caller or a role fixed", r.stdout + r.stderr)
