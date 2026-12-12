"""#1099: a line of sub-agent output that is valid JSON but not an object (`[]`, `3`, `null`, `"x"`, `true`) made
`_first_session_id` (runners) and the whole-output fallback of `parse_claude` call `.get` on a non-dict and raise
AttributeError, which failed the whole run. Such a line now counts as "not an event" and is skipped.
Fake data only; no real CLI."""
import json
import unittest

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

    def test_pretty_printed_list_does_not_raise(self):
        out = parse_claude('[\n  {"session_id": "S"}\n]\n', "", 0)
        self.assertFalse(out.ok)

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
