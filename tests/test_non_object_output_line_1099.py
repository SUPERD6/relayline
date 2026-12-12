"""#1099: a line of sub-agent output that is valid JSON but not an object (`[]`, `3`, `null`, `"x"`, `true`) made
`_first_session_id` (runners) and the whole-output fallback of `parse_claude` call `.get` on a non-dict and raise
AttributeError, which failed the whole run. Such a line now counts as "not an event" and is skipped.
Fake data only; no real CLI."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from ccx.runners import _first_session_id  # first: ccx.runners and ccx.agents import each other
from ccx.agents.claude import parse_claude
from ccx.agents.codex import parse_codex
from ccx.agents.dsh import parse_dsh
from ccx.agents.gemini import parse_gemini

NON_OBJECT = ["[]", "3", "null", '"x"', "true", "[1, 2]", "1.5"]


def first_sid(agent: str, lines: list[str]):
    """What the run loop does: ask each line in turn until one gives a session id."""
    for ln in lines:
        sid = _first_session_id(agent, ln.strip())
        if sid:
            return sid
    return None


class TestFirstSessionId(unittest.TestCase):
    def test_non_object_line_gives_none(self):
        for agent in ("codex", "claude", "dsh", "gemini"):
            for ln in NON_OBJECT:
                with self.subTest(agent=agent, line=ln):
                    self.assertIsNone(_first_session_id(agent, ln))

    def test_session_id_still_found_between_non_object_lines(self):
        good = {"claude": json.dumps({"type": "system", "session_id": "S1"}),
                "codex": json.dumps({"type": "thread.started", "thread_id": "T1"})}
        want = {"claude": "S1", "codex": "T1"}
        for agent, line in good.items():
            lines = NON_OBJECT + [line] + NON_OBJECT
            with self.subTest(agent=agent):
                self.assertEqual(first_sid(agent, lines), want[agent])
                self.assertEqual(first_sid(agent, [line]), want[agent])


class TestParseClaudeFallback(unittest.TestCase):
    def test_whole_output_that_is_not_an_object_does_not_raise(self):
        for text in NON_OBJECT:
            with self.subTest(text=text):
                out = parse_claude(text, "", 0)
                self.assertFalse(out.ok)
                self.assertIsNone(out.session_id)

    def test_list_without_a_line_starting_with_a_brace_does_not_raise(self):
        # no line starts with `{`, so the per-line loop takes nothing and the whole-output fallback runs
        for text in ("[\n  1,\n  2\n]\n", '[{"session_id":"S"}]'):
            with self.subTest(text=text):
                out = parse_claude(text, "", 0)
                self.assertFalse(out.ok)
                self.assertIsNone(out.session_id)

    def test_same_result_as_without_the_junk_lines(self):
        ok = json.dumps({"type": "result", "session_id": "S1", "result": json.dumps({"ok": True}),
                         "usage": {"input_tokens": 3, "output_tokens": 4}})
        clean = parse_claude(ok + "\n", "", 0)
        for ln in NON_OBJECT:
            with self.subTest(line=ln):
                mixed = parse_claude(ln + "\n" + ok + "\n" + ln + "\n", "", 0)
                self.assertEqual((mixed.ok, mixed.session_id, mixed.usage, mixed.result),
                                 (clean.ok, clean.session_id, clean.usage, clean.result))
        self.assertTrue(clean.ok)


FAKES = Path(__file__).resolve().parent / "fakes"
# a stand-in CLI: prints two valid-JSON-but-not-object lines, then becomes the real fake (same argv, stdin, stdout)
WRAPPER = (
    "import subprocess, sys\n"
    "print('[]', flush=True)\n"
    "print('null', flush=True)\n"
    "sys.exit(subprocess.run([sys.executable, sys.argv[1]] + sys.argv[2:]).returncode)\n"
)


class TestRealRunLoop(unittest.TestCase):
    """The real read loop of `runners.execute` (not a copy of it) with a fake CLI that prints junk lines first."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.wrapper = self.root / "junk_first_1099.py"
        self.wrapper.write_text(WRAPPER, encoding="utf-8", newline="")

    def run_cli(self, agent, fake, args, junk):
        from ccx.runners import Invocation, execute
        argv = [sys.executable] + ([str(self.wrapper), str(FAKES / fake)] if junk else [str(FAKES / fake)]) + args
        seen = []
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
        env["FAKE_STATUS"] = "done"
        oc, _so, _ = execute(agent, Invocation(argv=argv, stdin="do the task", cwd=self.root), 60, env,
                             on_session=seen.append)
        return oc, seen

    def check(self, agent, fake, args):
        clean, clean_seen = self.run_cli(agent, fake, args, junk=False)
        junky, junky_seen = self.run_cli(agent, fake, args, junk=True)
        self.assertTrue(clean.ok, clean.error)
        self.assertTrue(junky.ok, junky.error)
        self.assertEqual(len(junky_seen), 1)
        self.assertEqual(junky_seen, [junky.session_id])
        self.assertTrue(junky.session_id)
        self.assertEqual((junky.result, junky.raw_text, junky.usage), (clean.result, clean.raw_text, clean.usage))

    def test_claude_run_goes_on_after_non_object_lines(self):
        self.check("claude", "fake_claude.py", ["-p", "--output-format", "stream-json", "--verbose"])

    def test_codex_run_goes_on_after_non_object_lines(self):
        self.check("codex", "fake_codex.py", ["exec", "--json"])


class TestOtherAdaptersAlreadySafe(unittest.TestCase):
    """They only parse lines that start with `{`, which can only decode to an object; guard that it stays so."""

    def test_codex_dsh_gemini_skip_non_object_lines(self):
        junk = "\n".join(NON_OBJECT) + "\n"
        for fn in (parse_codex, parse_dsh, parse_gemini):
            with self.subTest(fn=fn.__name__):
                out = fn(junk, "", 0, None)
                self.assertFalse(out.ok)


if __name__ == "__main__":
    unittest.main()
