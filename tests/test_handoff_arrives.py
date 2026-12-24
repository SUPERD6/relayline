"""What is said when a handoff is written, and what the one who goes on with it is asked to do first."""
import json
import time

import pytest

from ccx import board, handoff_receipt, memory, project, start_notice
from ccx.config import Paths
from ccx.handoff_files import FRESH_PROMPT, SAY_FIRST, arrival
from ccx.takeover_run import _arg
from test_takeover import CSID, Base, claude_lines

FILE = ".ccx/handoffs/x.md"
ASKED = "in one line how far it got and what is next"
NOTE = "a.py is done. Next: b.py."


class TestHandoff(Base):
    def handoff(self, *args):
        r = self.ccx("handoff", *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_nothing_to_paste_where_the_start_shows_it(self):
        for to in ("codex", "any"):
            out = self.handoff("--by", "claude", "--to", to, NOTE)
            self.assertNotIn("paste", out)
            self.assertRegex(out["reaches"], r'nothing to paste.* Only if .* says: "Read the handoff at \.ccx/handoffs/\S+, say in one')
        out = self.handoff("--by", "claude", "--to", "dsh", NOTE)
        self.assertNotIn("reaches", out)
        self.assertTrue(out["paste"].startswith("Read the handoff at .ccx/handoffs/"))

    def test_antigravity_by_whether_its_start_hook_has_run(self):
        self.assertIn("paste", self.handoff("--by", "claude", "--to", "antigravity", NOTE))
        start_notice._write_seen(Paths(self.hub), "antigravity", "c1")
        out = self.handoff("--by", "claude", "--to", "antigravity", NOTE)
        self.assertNotIn("paste", out)
        self.assertIn("an old conversation", out["reaches"])

    def test_the_start_and_the_page_ask_to_say_first_how_far_it_got(self):
        self.handoff("--by", "claude", "--to", "dsh", NOTE)
        own = self.delta("claude")
        self.assertIn(NOTE, own)
        self.assertNotIn(SAY_FIRST, own)
        self.assertIn(SAY_FIRST, self.delta("codex"))                         # not to it: "if you are taking this work over"
        self.handoff("--by", "claude", "--to", "codex", NOTE)
        said = self.delta("codex")
        self.assertLess(said.index(SAY_FIRST), said.index(NOTE))
        self.claude(claude_lines())
        r = self.ccx("handoff", "--from-transcript", "claude", "--session", CSID, "--to", "codex", "--print")
        self.assertTrue(r.stdout.startswith(SAY_FIRST))

    def test_a_receipt_hands_no_work_over(self):
        self.handoff("--by", "claude", "--to", "codex", "--handoff-id", "h1", NOTE)
        self.handoff("--by", "codex", "--to", "claude", "--ack", "h1", "--state", "accepted", "--write-receipt")
        self.assertNotIn(ASKED, project.handoff_line(self.work, "claude", advance=False))
        said = self.delta("claude")
        self.assertIn("lead authority is NOT transferred", said)
        self.assertNotIn(SAY_FIRST, said)

    def test_a_newer_receipt_does_not_hide_that_work_waits(self):
        self.handoff("--by", "codex", "--to", "claude", NOTE)
        self.handoff("--by", "claude", "--to", "codex", "--handoff-id", "h1", "Other work.")
        self.handoff("--by", "codex", "--to", "claude", "--ack", "h1", "--state", "accepted", "--write-receipt")
        self.assertRegex(project.handoff_line(self.work, "claude", advance=False),
                         rf"from codex waits in \S+ \(1 more, in .*: {NOTE} Read it .* {ASKED}")
        said = self.delta("claude")
        self.assertLess(said.index("# Handoff Receipt"), said.index("[older handoffs not seen yet]"))
        self.assertRegex(said, r"Before you go on with the work in \.ccx/handoffs/\S+-codex-to-claude\.md, say " + ASKED)

    def test_the_task_line_and_the_paste_line_agree(self):
        shown = "the session start shows this handoff"
        self.assertIn(shown, self.handoff("--by", "claude", "--to", "codex", "--next", "Write it.", NOTE)["next"])
        by_hand = self.handoff("--by", "claude", "--to", "dsh", "--next", "Write it.", NOTE)
        self.assertNotIn(shown, by_hand["next"])
        self.assertIn("paste the line in `paste`", by_hand["next"])


def test_a_new_conversation_of_the_same_tool_is_asked_too(tmp_path):
    project.init(tmp_path)
    project.handoff(tmp_path, "claude", "claude", NOTE)
    assert SAY_FIRST in project.pending_handoff(tmp_path, "claude", advance=False)
    assert ASKED in project.handoff_line(tmp_path, "claude", advance=False)


def test_the_line_on_handoffs_to_others_and_the_one_to_paste_ask_it(tmp_path):
    project.init(tmp_path)
    project.handoff(tmp_path, "claude", "dsh", NOTE)
    assert "say first " + ASKED in project.pending_handoff(tmp_path, "codex", advance=False, line_for_others=True)
    assert ASKED not in project.pending_handoff(tmp_path, "claude", advance=False, line_for_others=True)      # its own
    project.handoff(tmp_path, "codex", "dsh", "Older.")
    project.handoff(tmp_path, "claude", "dsh", NOTE)
    line = project.pending_handoff(tmp_path, "claude", advance=False, line_for_others=True)
    assert "; one, from codex: Older. (" in line and ASKED in line
    assert ASKED in FRESH_PROMPT and ASKED in handoff_receipt._wake_line("h1", "claude", FILE)


def test_the_one_line_start_asks_it_too(tmp_path):
    project.init(tmp_path)
    project.handoff(tmp_path, "claude", "codex", NOTE)
    assert "say first " + ASKED in project.handoff_line(tmp_path, "codex", advance=False)


def test_a_conversation_that_is_already_open_is_asked_too(tmp_path):
    project.init(tmp_path)
    project.handoff(tmp_path, "claude", "codex", NOTE)
    for i in range(5):
        memory.add(project.ProjectPaths(tmp_path), f"{i} " + "a long note " * 25, "claude", "note")
    assert ASKED not in project.delta_text(tmp_path, "antigravity", advance=False, in_a_turn=True)       # not to it
    assert ASKED not in project.delta_text(tmp_path, "codex", advance=False)            # its start shows the handoff
    shared = tmp_path / ".ccx" / "context.md"
    board.context_changes(tmp_path, "codex")
    shared.write_text(shared.read_text(encoding="utf-8") + ("long " * 40 + "\n") * 8, encoding="utf-8")
    said = board.turn_text(tmp_path, "codex")
    assert "more: .ccx/context.md" in said                                              # the end was cut
    assert "Only if the person wants you to go on with that work: read it first, and say " + ASKED in said


def test_the_hook_of_another_tool_says_nothing(tmp_path):
    p = Paths(tmp_path / "hub")
    assert not start_notice.has_run(p, "antigravity")
    p.state.mkdir(parents=True, exist_ok=True)
    start_notice._write_seen(p, "antigravity", "c1")
    assert start_notice.has_run(p, "antigravity") and not start_notice.has_run(p, "gemini")
    start_notice._seen_file(p).write_text(json.dumps({"antigravity:c1": time.time() - 61 * 86400}), encoding="utf-8")
    assert not start_notice.has_run(p, "antigravity")
    assert "paste" in arrival("gemini", FILE) and "paste" not in arrival("claude", FILE)


@pytest.mark.parametrize("word, given", [("C:/a b", "'C:/a b'"), ("C:/R&D", None), ("100% (new)", None), ("a | b", None), ("x > y", None),
                                         ("python -m pytest -q", "'python -m pytest -q'")])
def test_a_word_of_the_command_in_a_receipt(word, given):
    assert _arg(word) == given
