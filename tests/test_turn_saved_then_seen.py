"""A turn cut off at its time limit loses nothing it had read, and nothing is said turn after turn (#2018)."""
import json
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ccx import ROOT, Env  # noqa: E402
from test_incremental_hook import DeltaBase  # noqa: E402

from ccx import board, context_share, hookbudget, hooktimeout, jsonfile, memory, project, wake  # noqa: E402
from ccx.config import Paths  # noqa: E402

MESSAGE, NOTE, DOCUMENT, NOTICE = "a message for claude", "a note of codex", "a new line in the document", "run x ended"


def cut_in(module: str, name: str, before: bool = False) -> str:
    """The hook stands still in `name`: once its real work is done, or `before` it. The file `stood-still` proves it."""
    return (f"import os, time\nfrom pathlib import Path\nimport ccx.{module} as m\nreal = m.{name}\n"
            f"def still(*a, **k):\n    {'pass' if before else 'real(*a, **k)'}\n"
            f"    (Path(os.environ['CCX_HUB']) / 'stood-still').touch()\n    time.sleep(60)\nm.{name} = still\n")


class TestTurn(Env):
    def setUp(self):
        super().setUp()
        project.init(self.work)
        self.document = self.work / ".ccx" / "context.md"
        self.document.write_text("first line\n", encoding="utf-8")
        board.post(self.work, "codex", "claude", "an old message")
        self.turn()                                             # the conversation's first turn: everything is seen
        self.assertEqual(self.turn(), "")
        board.post(self.work, "codex", "claude", MESSAGE)
        memory.add(project.ProjectPaths(self.work), NOTE, "codex")
        self.document.write_text(f"first line\n{DOCUMENT}\n", encoding="utf-8")
        folder = wake._dir(Paths(self.hub))
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "r.json").write_text(json.dumps({"ts": time.time(), "lead": "claude", "lead_session": "s1",
                                                   "line": NOTICE}), encoding="utf-8")

    def turn(self, patch: str = "", limit: str = "0") -> str:
        support = self.work.parent / "support"
        support.mkdir(exist_ok=True)
        (support / "sitecustomize.py").write_text(f"import sys\nsys.path.insert(0, {str(ROOT)!r})\n{patch}",
                                                  encoding="utf-8")
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "turn", "--as", "claude"], cwd=self.work,
                           env={**self.env, "PYTHONPATH": str(support), "CCX_HOOK_TIMEOUT_S": limit},
                           input=json.dumps({"session_id": "s1", "cwd": str(self.work), "prompt": "go on"}),
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def said(self, out: str) -> list[str]:
        return [x for x in (NOTICE, MESSAGE, NOTE, DOCUMENT) if x in out]

    def test_everything_is_said_once(self):
        self.assertEqual(self.said(self.turn()), [NOTICE, MESSAGE, NOTE, DOCUMENT])
        self.assertEqual(self.turn(), "")

    def test_cut_off_anywhere_the_rest_comes_next_time_and_then_no_more(self):
        for module, name, now, part in (("board", "read", [NOTICE], "board messages"),
                                        ("project", "delta_text", [NOTICE, MESSAGE], "project notes"),
                                        ("board", "context_changes", [NOTICE, MESSAGE, NOTE], "shared document")):
            with self.subTest(name):
                self.assertEqual(self.said(self.turn(cut_in(module, name), "5")), now)
                self.assertTrue((self.hub / "stood-still").exists())
                log = (self.hub / "ccx" / "hook-timeouts.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertEqual(json.loads(log[-1])["left_out"][0], part)
                self.assertEqual(self.said(self.turn()), [x for x in (NOTICE, MESSAGE, NOTE, DOCUMENT) if x not in now])
                self.assertEqual(self.turn(), "")
            (self.hub / "stood-still").unlink()
            self.setUp_again()

    def setUp_again(self):
        self.tearDown()
        self.setUp()

    def test_a_notice_said_but_not_removed_yet_is_said_once_more(self):
        self.assertEqual(self.said(self.turn(cut_in("wake", "_rm", before=True), "5")), [NOTICE])
        self.assertTrue((self.hub / "stood-still").exists())
        self.assertIn(NOTICE, self.turn())
        self.assertEqual(self.turn(), "")

    def test_what_cannot_be_marked_is_not_said_every_turn(self):
        held = ("import ccx.board as b, ccx.memory as m, ccx.wake as w\n"
                "def busy(*a):\n    raise m.Busy('held')\n"
                "b._read_up_to = m._seen_up_to = busy\nw._rm = lambda f: False\n"
                "def full(root):\n    raise OSError('disk full')\nb._seen_dir = full\n")
        for _ in range(2):
            out = self.turn(held)
            self.assertEqual(self.said(out), [])
            self.assertIn(board.BUSY_LINE, out)
        steps = {r["step"] for r in hooktimeout.recent_errors(Paths(self.hub))}
        self.assertLessEqual({"board messages", "project notes", "shared document"}, steps)
        self.assertEqual(self.said(self.turn()), [NOTICE, MESSAGE, NOTE, DOCUMENT])      # it can again: said, once
        self.assertEqual(self.turn(), "")

    def test_files_that_cannot_be_replaced_cost_only_their_own_lines(self):
        refuse = ("import os\nreal = os.replace\ndef refused(a, b, **k):\n"
                  "    if os.path.basename(b) in ('board.cursors.json', 'cursors.json', 'board.humans.json'):\n"
                  "        raise PermissionError(13, 'in use')\n    return real(a, b, **k)\nos.replace = refused\n")
        out = self.turn(refuse)
        self.assertEqual(self.said(out), [NOTICE, DOCUMENT])
        self.assertIn("could not be shown (PermissionError)", out)
        out = self.turn(refuse, "4")                                # all three waited for, within a limit
        self.assertEqual(self.said(out), [])
        self.assertIn("could not be shown (PermissionError)", out)
        self.assertEqual(self.said(self.turn()), [MESSAGE, NOTE])
        self.assertEqual(self.turn(), "")

    def test_in_a_hook_marks_that_are_refused_give_up_before_the_limit(self):
        """Each waited up to 3 s: the turn was cut off with the text out and the mark not made, every time."""
        now = [0.0]                                             # a clock of its own: no machine is too slow for this

        def sleep(seconds):
            now[0] += seconds
        notes, later = project.ProjectPaths(self.work), []
        with mock.patch("os.replace", side_effect=PermissionError(13, "in use")), \
                mock.patch("time.sleep", sleep), mock.patch("time.monotonic", lambda: now[0]), \
                hookbudget.using(hookbudget.Budget(1, clock=lambda: now[0])):       # 1 s: the shortest limit there is
            board.read(self.work, "claude:s1", later=later)
            memory.delta(notes, "claude", later=later)
            board.context_changes(self.work, "claude:s1", later=later)
            later.append(lambda: context_share._save_cursor(self.work / ".ccx" / "seen" / "others.x.json", {}, must=True))
            self.assertEqual(len(later), 4)
            for mark in later:
                with self.assertRaises(PermissionError):
                    mark()
                hookbudget.check()                              # still time to take it back
        self.assertGreater(now[0], 0.5)

    def test_a_cursor_file_of_another_shape_counts_as_nothing_read(self):
        f = self.work / ".ccx" / "board.cursors.json"
        for damaged in ("[]", '{"claude": null, "claude:s1": "x"}'):
            f.write_text(damaged, encoding="utf-8")
            self.assertIn(MESSAGE, [e["text"] for e in board.read(self.work, "claude:s1")])
            self.assertEqual(board.read(self.work, "claude:s1"), [])

    def test_nothing_unread_says_nothing_even_when_the_cursor_cannot_be_written(self):
        board.read(self.work, "claude:s1")
        board.post(self.work, "codex", "deepseek", "for somebody else")
        with mock.patch.object(board, "atomic_json", side_effect=OSError(28, "disk full")):
            self.assertNotIn("ccx board", board.turn_text(self.work, "claude:s1"))

    def test_a_document_mark_that_fails_keeps_the_copy_it_had(self):
        later: list = []
        board.context_changes(self.work, "claude:s1", later=later)
        copy = self.work / ".ccx" / "seen" / "context.claude.md"
        with mock.patch("os.replace", side_effect=OSError(28, "disk full")), self.assertRaises(OSError):
            later[0]()
        self.assertEqual(copy.read_text(encoding="utf-8"), "first line\n")

    def test_what_was_taken_back_is_not_printed_by_a_cut_later_on(self):
        refused = "import ccx.board as b\ndef no(*a):\n    raise OSError('disk full')\nb._read_up_to = no\n"
        self.assertEqual(self.said(self.turn(refused + cut_in("project", "delta_text", before=True), "5")), [NOTICE])
        self.assertTrue((self.hub / "stood-still").exists())
        self.assertEqual(self.said(self.turn()), [MESSAGE, NOTE, DOCUMENT])

    def test_the_log_of_a_cut_names_a_piece_that_was_taken_back(self):
        budget = hookbudget.Budget(0)
        with hookbudget.using(budget), mock.patch.object(memory, "_seen_up_to", side_effect=OSError(28, "disk full")), \
                mock.patch.object(board, "context_changes", side_effect=hookbudget.Exhausted):
            hookbudget.plan("board messages", "project notes", "shared document")
            with self.assertRaises(hookbudget.Exhausted):
                board.turn_text(self.work, "claude:s1", save=hookbudget.checkpoint)
        self.assertEqual(budget.left_out(), ["project notes", "shared document"])

    def test_without_a_limit_a_refused_file_is_waited_for_as_outside_a_hook(self):
        """The upkeep behind a start runs without one: giving up early there would only lose its work."""
        now, f = [0.0], self.work / "x.json"

        def sleep(seconds):
            now[0] += seconds
        with mock.patch("os.replace", side_effect=PermissionError(13, "in use")), mock.patch("time.sleep", sleep), \
                mock.patch("time.monotonic", lambda: now[0]), \
                hooktimeout.recording("start", Paths(self.hub)), self.assertRaises(PermissionError):
            jsonfile.atomic_json(f, {})
        self.assertGreater(now[0], 2.5)

    def test_my_own_notes_on_a_full_disk_do_not_fail_the_reader(self):
        notes = project.ProjectPaths(self.work)
        memory.delta(notes, "claude")
        memory.add(notes, "my own", "claude")
        with mock.patch("ccx.tailread.save_json", side_effect=OSError(28, "disk full")):
            self.assertEqual(memory.delta(notes, "claude", later=[]), [])

    def test_nothing_for_this_reader_is_marked_at_once(self):
        later: list = []
        board.read(self.work, "claude:s1")
        board.post(self.work, "codex", "deepseek", "for somebody else")
        self.assertEqual(board.read(self.work, "claude:s1", later=later), [])
        memory.add(project.ProjectPaths(self.work), "my own", "claude")
        project.delta_text(self.work, "claude")
        memory.add(project.ProjectPaths(self.work), "my own again", "claude")
        self.assertEqual(project.delta_text(self.work, "claude", later=later), "")
        self.assertEqual(later, [])                             # no second lock for a turn with nothing to say

    def test_the_mark_of_the_board_never_goes_back(self):
        first, second = [], []
        self.assertEqual(len(board.read(self.work, "claude:s1", later=first)), 1)
        board.post(self.work, "codex", "claude", "one more")
        self.assertEqual(len(board.read(self.work, "claude:s1", later=second)), 2)
        for mark in second + first:
            mark()
        self.assertEqual(board.read(self.work, "claude:s1"), [])


class TestTheOtherTools(DeltaBase):
    def test_what_they_did_is_marked_only_by_the_step_left_for_later(self):
        self.add(self.line("UserMessage", "请把接口改成新的做法，不要再用旧的"))
        said = []
        for _ in range(2):                                      # the first turn was cut off: its step never ran
            later: list = []
            said.append(context_share.turn_delta(self.p, self.root, "claude:x", later=later))
            self.assertEqual(len(later), 1)
        self.assertIn("person asked", said[1])
        later[0]()
        self.assertEqual(context_share.turn_delta(self.p, self.root, "claude:x", later=later), "")

    def test_what_they_did_is_not_said_when_it_cannot_be_marked(self):
        from ccx.commands import board as turn
        self.add(self.line("UserMessage", "请把接口改成新的做法，不要再用旧的"))
        data = {"session_id": "x", "cwd": str(self.root)}
        with mock.patch.object(turn, "paths", return_value=self.p):
            with mock.patch.object(context_share, "atomic_json", side_effect=OSError(28, "disk full")):
                self.assertNotIn("person asked", turn.turn_output("claude", data, 10 ** 9))
            self.assertIn("person asked", turn.turn_output("claude", data, 10 ** 9))
            self.assertNotIn("person asked", turn.turn_output("claude", data, 10 ** 9))

    def test_the_turn_runs_that_step_after_saving(self):
        from ccx.commands import board as turn
        order = []

        def delta(p, root, reader, later):
            later.append(lambda: order.append("marked"))
            return "what they did"
        with mock.patch.object(context_share, "turn_delta", delta), \
                mock.patch("ccx.hookbudget.checkpoint", lambda text, then=None: (
                    order.append("saved") if "what they did" in text else None, then and then())), \
                mock.patch.object(turn, "paths", return_value=self.p):
            turn.turn_output("claude", {"session_id": "x", "cwd": str(self.root)}, 10 ** 9)
        self.assertEqual(order[:2], ["saved", "marked"])
        self.assertEqual(order.count("marked"), 1)
