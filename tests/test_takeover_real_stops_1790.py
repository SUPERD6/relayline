"""#1790: what 256 real usage-limit stops looked like and the takeover notice missed: opened in a folder further up,
a brief-like first message, the limit hit again at once, a newer conversation in the same folder. And what must stay
silent around them. Synthetic session files only (an isolated CODEX_HOME, CLAUDE_CONFIG_DIR and hub)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

from test_takeover import (AFTER_CODEX, CSID, DONE_CLAUDE, DONE_CODEX, HOUR, QUOTA_CLAUDE, QUOTA_CODEX, SID, TOOL,
                           WORK, Base, claude_lines, codex_lines, started, tool)
from test_takeover_antigravity import CID, Base as AgyBase, result, step, user

S2 = "66666666-1d2b-4c3d-9e4f-001122334455"
S3 = "77777777-1d2b-4c3d-9e4f-001122334455"
STOPPED = "claude's session in this folder stopped mid-task"
OPEN = "claude's session in this folder is mid-task with no finish mark"
AWAY = "what it was working on when it stopped is elsewhere"
ABOVE = "opened in a folder further up"
NEWER = "There is a newer conversation here since"
TWO = "two pieces of work stopped mid-task here"
ESC = {"type": "user", "message": {"role": "user", "content": [
    {"type": "text", "text": "[Request interrupted by user]"}]}}


def edit(path, name="Edit"):
    key = "notebook_path" if name == "NotebookEdit" else "file_path"
    return [{"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "e1", "name": name, "input": {key: str(path)}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "e1", "content": "ok"}]}}]


def said(text, uuid):
    return {"type": "user", "uuid": uuid, "message": {"role": "user", "content": text}}


class Tree(Base):
    """up/ (where the person opens their tools) holding the repositories up/one and up/two and a plain folder."""

    def setUp(self):
        super().setUp()
        self.up = self.work.resolve() / "up"
        self.one, self.two, self.plain = self.up / "one", self.up / "two", self.up / "plain"
        for d in (self.one / "src", self.two, self.plain / "deep"):
            d.mkdir(parents=True)
        for d in (self.one, self.two):
            (d / ".git").mkdir()

    def at(self, folder, as_="codex", hook=None):
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "mem", "delta", "--as", as_], cwd=folder,
                           env=self.env, capture_output=True, text=True, encoding="utf-8",
                           input=json.dumps(hook) if hook else "")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def opened_up(self, *lines, cwd=None, ask="fix the parser", **kw):
        """A session opened in up/; `cwd`: the folder its records after the first name."""
        first, *rest = claude_lines(*lines, ask=ask)
        rest = [{"cwd": str(cwd), **x} for x in rest] if cwd else rest
        return self.claude([first, *rest], folder=self.up, **kw)


class TestOpenedFurtherUp(Tree):
    def test_work_in_this_project_is_offered_here(self):
        self.opened_up(*edit(self.one / "src" / "parser.py"), QUOTA_CLAUDE)
        out = self.at(self.one)
        self.assertIn(STOPPED, out)
        self.assertIn(ABOVE, out)
        self.assertIn(f"--from-transcript claude --session {CSID} --to codex --print", out)
        self.assertNotIn("claude's session", self.at(self.one))                  # once

    def test_from_a_folder_inside_the_project_too(self):
        self.opened_up(*edit(self.one / "README.md"), QUOTA_CLAUDE)
        self.assertIn(STOPPED, self.at(self.one / "src"))

    def test_the_other_project_is_told_nothing(self):
        self.opened_up(*edit(self.one / "src" / "parser.py"), QUOTA_CLAUDE)
        self.assertNotIn("claude's session", self.at(self.two))

    def test_commands_alone_count_where_they_last_ran(self):
        self.opened_up(*tool("Bash"), QUOTA_CLAUDE, cwd=self.one)
        self.assertNotIn("claude's session", self.at(self.two))
        self.assertIn(STOPPED, self.at(self.one))

    def test_where_it_stood_decides_before_the_files_it_changed(self):
        """A note written elsewhere on the way does not hide the project it was working in."""
        self.opened_up(*edit(self.up / "notes" / "log.md"), *edit(self.two / "a.py"), QUOTA_CLAUDE, cwd=self.one)
        self.assertNotIn("claude's session", self.at(self.two))
        self.assertIn(STOPPED, self.at(self.one))

    def test_standing_in_a_folder_inside_the_project(self):
        self.opened_up(*tool("Bash"), QUOTA_CLAUDE, cwd=self.one / "src")
        self.assertIn(STOPPED, self.at(self.one))

    def test_only_the_unfinished_turn_counts(self):
        """The turn before it changed project one and finished; the unfinished one is about project two."""
        self.opened_up(*edit(self.one / "a.py"), DONE_CLAUDE, said("now the other one", "u-2"),
                       *edit(self.two / "b.py"), QUOTA_CLAUDE)
        self.assertNotIn("claude's session", self.at(self.one))
        self.assertIn("now the other one", self.at(self.two))

    def test_naming_reading_or_finishing_is_nothing_to_take_over(self):
        read = tool("Read")
        read[0]["message"]["content"][1]["input"]["file_path"] = str(self.one / "a.py")
        for i, lines in enumerate(([*read, QUOTA_CLAUDE], [*edit(self.one / "a.py"), DONE_CLAUDE],
                                   [*edit(self.one / "a.py"), ESC], [*tool("Bash"), QUOTA_CLAUDE])):
            self.opened_up(*lines, ask=f"look at {self.one}")
            self.assertNotIn("claude's session", self.at(self.one), i)

    def test_a_folder_with_no_repository(self):
        self.opened_up(*edit(self.plain / "deep" / "notes.md"), QUOTA_CLAUDE)
        self.assertNotIn("claude's session", self.at(self.one))
        self.assertIn(STOPPED, self.at(self.plain))

    def test_a_worktree_inside_the_project_is_its_own(self):
        wt = self.one / ".wt" / "w1"
        wt.mkdir(parents=True)
        (wt / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        self.opened_up(*edit(wt / "a.py"), QUOTA_CLAUDE)
        self.assertNotIn("claude's session", self.at(self.one))
        self.assertIn(STOPPED, self.at(wt))

    def test_stopped_and_opened_again_further_up_names_the_project(self):
        """The usual way: both tools are opened in the folder further up. Offered, with what it was working on."""
        self.opened_up(*edit(self.one / "src" / "parser.py"), QUOTA_CLAUDE)
        out = self.at(self.up)
        self.assertIn(STOPPED, out)
        self.assertIn("it was working on: one.", out)
        self.assertNotIn(ABOVE, out)

    def test_so_does_the_same_tool(self):
        self.opened_up(*tool("Bash"), QUOTA_CLAUDE, cwd=self.two)
        out = self.at(self.up, "claude", hook={"source": "startup", "session_id": "new-conversation-0001"})
        self.assertIn("an earlier claude conversation in this folder", out)
        self.assertIn("it was working on: two.", out)

    def test_the_name_goes_all_the_way_to_the_folder_it_stood_in(self):
        """The first folder on the way ("plain") would not say which project."""
        self.opened_up(*tool("Bash"), QUOTA_CLAUDE, cwd=self.plain / "deep")
        self.assertIn(f"it was working on: {Path('plain', 'deep')}.", self.at(self.up))
        self.opened_up(*edit(self.plain / "deep" / "n.md"), *edit(self.plain / "m.md"), *edit(self.one / "src" / "x.py"),
                       *edit(self.one / "y.py"), QUOTA_CLAUDE, sid=S2)
        self.assertIn("it was working on: one, plain.", self.at(self.up))

    def in_one(self, *lines, cwd=None, **kw):
        first, *rest = claude_lines(*lines, **{k: kw.pop(k) for k in ("ask",) if k in kw})
        return self.claude([first, *({"cwd": str(cwd), **x} if cwd else x for x in rest)], folder=self.one, **kw)

    def read(self, path):
        return [{"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": str(path)}}]}}]

    def ran(self, command):
        return [{"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": command}}]}}]

    def test_opened_here_at_work_somewhere_else_says_where(self):
        for i, (lines, cwd) in enumerate((
                (tool("Bash"), self.two), (edit(self.two / "a.py"), None), (self.ran(f'cd "{self.two}" && make'), None))):
            self.in_one(*lines, QUOTA_CLAUDE, cwd=cwd, sid=(S2, S3, CSID)[i])
            self.assertIn(f"{AWAY}: {self.two};", self.at(self.one), i)

    def test_what_is_partly_here_or_not_a_project_is_not_somewhere_else(self):
        plan = self.up.parent / "home" / ".claude" / "plans" / "p.md"
        for i, lines in enumerate(([*edit(self.two / "a.py"), *edit(self.one / "b.py")],
                                   [*self.ran(f"cd {self.two} && make") * 3, *self.ran("make")],
                                   [*self.ran("make"), *self.ran(f"cd {self.two} && make") * 70],
                                   [*self.ran(f"cd {self.two} && make") * 3, *self.ran("cd src && make")],
                                   [*self.ran(f"cd {self.two} && make") * 3, *self.ran(f"cd {self.up} && ls")],
                                   self.ran(f"cd {self.two} && cp a.py {self.one}/"),
                                   self.ran(f"cd {self.two} && cp a.py ../one/"),
                                   self.ran(f"cd {self.two} && make; cd {self.one / 'src'} && make"),
                                   # read here, a note written into another folder
                                   [*self.read(self.one / "a.py"), *edit(self.two / "notes.md", "Write")],
                                   [*tool("Grep"), *edit(self.two / "notes.md", "Write")],
                                   [*self.ran(f"cd {self.two / 'not-there'} && make")], edit(plan),
                                   # work here by commands alone, and one note written into another folder
                                   [*self.ran("make") * 2, *edit(self.two / "notes.md", "Write"), *self.ran("make")])):
            self.in_one(*lines, QUOTA_CLAUDE, sid=f"{i}" + S2[1:])
            with mock.patch.dict(self.env, {"HOME": str(plan.parents[2]), "USERPROFILE": str(plan.parents[2])}):
                out = self.at(self.one)
            self.assertIn(STOPPED, out, i)
            self.assertNotIn(AWAY, out, i)

    def test_commands_and_temp_files_somewhere_else(self):
        """The shape of the one real session of this kind: it stood in its own folder all along, its files all went to
        the temp folder, and its commands all began with `cd` to another project."""
        temp = self.up.parent / "temp"
        temp.mkdir()
        self.in_one(*edit(temp / "note.md", "Write"), *self.ran(f"cd {self.two} && make") * 5, QUOTA_CLAUDE)
        with mock.patch.dict(self.env, {k: str(temp) for k in ("TMPDIR", "TEMP", "TMP")}):
            self.assertIn(f"{AWAY}: {self.two};", self.at(self.one))

    def test_a_worktree_of_this_project_in_the_temp_folder_is_this_project(self):
        temp, note = self.up.parent / "temp", edit(self.two / "notes.md", "Write")
        tree = temp / "tree"
        tree.mkdir(parents=True)
        (self.one / ".git" / "worktrees" / "tree").mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {self.one / '.git' / 'worktrees' / 'tree'}\n", encoding="utf-8")
        self.in_one(*self.ran(f"cd {tree} && make") * 3, *note, QUOTA_CLAUDE)
        with mock.patch.dict(self.env, {k: str(temp) for k in ("TMPDIR", "TEMP", "TMP")}):
            out = self.at(self.one)
        self.assertIn(STOPPED, out)
        self.assertNotIn(AWAY, out)

    def test_opened_in_a_hidden_folder_of_the_home(self):
        home = self.up.parent / "home"
        here = home / ".config" / "tool"
        (here / "src").mkdir(parents=True)
        self.claude(claude_lines(*({"cwd": str(here), **x} for x in (
            *self.read(here / "src" / "a.py"), *edit(self.two / "notes.md", "Write"), QUOTA_CLAUDE))), folder=here)
        with mock.patch.dict(self.env, {"HOME": str(home), "USERPROFILE": str(home)}):
            out = self.at(here)
        self.assertIn(STOPPED, out)
        self.assertNotIn(AWAY, out)

    def test_a_folder_that_may_not_be_looked_into_hides_no_work(self):
        from ccx import takeover as tk
        st = {**tk.blank(), "dirs": [str(self.two)], "base": str(self.one)}
        self.assertEqual(tk._away(st, self.one, time.monotonic() + 60), self.two)
        with mock.patch.object(Path, "is_dir", side_effect=PermissionError("no")), \
                mock.patch.object(tk.hooktimeout, "note") as note:
            self.assertIsNone(tk._away(st, self.one, time.monotonic() + 60))
        note.assert_called_once()

    def test_a_file_in_the_home_itself(self):
        home = self.up.parent / "home"
        home.mkdir()
        self.in_one(*self.read(home / ".gitconfig"), *self.ran(f"cd {self.two} && make"), QUOTA_CLAUDE)
        with mock.patch.dict(self.env, {"HOME": str(home), "USERPROFILE": str(home)}):
            self.assertIn(f"{AWAY}: {self.two};", self.at(self.one))

    def test_a_turn_read_only_in_part_is_never_called_somewhere_else(self):
        """Its request is far back, and what it changed here lies between the parts that are read."""
        far = [{**x, "pad": "x" * 7500} for x in self.ran("make") * 60]
        away = [{**x, "pad": "x" * 7500} for x in self.ran(f"cd {self.two} && make") * 60]
        self.in_one(*far[:20], *edit(self.one / "a.py"), *far, *away, QUOTA_CLAUDE)
        out = self.at(self.one)
        self.assertIn(STOPPED, out)
        self.assertNotIn(AWAY, out)

    def test_work_given_to_sub_agents_counts_as_here(self):
        self.in_one(*tool("Agent"), *tool("Task"), *edit(self.two / "brief.md", "Write"), QUOTA_CLAUDE)
        out = self.at(self.one)
        self.assertIn(STOPPED, out)
        self.assertNotIn(AWAY, out)

    def test_many_that_stopped_together(self):
        """One limit hits every window at once: the one that stood in this very folder is listed first, however the
        seconds fell, and what has no place is counted, with the command that lists all."""
        for i in range(3):
            d = self.plain / f"p{i}"
            d.mkdir()
            self.claude(claude_lines(*({"cwd": str(d), **x} for x in (*tool("Bash"), QUOTA_CLAUDE)), ask=f"below {i}"),
                        folder=self.plain, sid=f"{i}" + S2[1:], age=HOUR + 20 * i)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask="right here"), folder=self.plain, age=HOUR + 100)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask="long before"), folder=self.plain, sid=S3, age=9 * HOUR)
        out = self.at(self.plain)
        self.assertIn(TWO, out)
        self.assertLess(out.index("right here"), out.index("below 0"))
        self.assertIn("at least 2 more did not finish; to list them all: `ccx handoff --unfinished --to codex`", out)
        self.assertNotIn(NEWER, out)
        for _ in range(2):                                                       # read-only: the same every time
            r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--unfinished", "--to", "codex"],
                               cwd=self.plain, env=self.env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
            for x in ("in the last 72 h: 5 ", "1. claude", "right here", "below 2", "5. claude", "long before",
                      f"--session {S3} --to codex --print"):
                self.assertIn(x, r.stdout)
        out = self.at(self.plain)                                                 # and the rest come at the next start
        self.assertIn("below 1", out)
        self.assertNotIn(NEWER, out)

    def test_listing_nothing_and_leaving_out_the_conversation_that_asks(self):
        self.claude(claude_lines(*TOOL), folder=self.plain, age=1)                # being written: the one that asks
        def listed(**env):                                                        # noqa: E306
            r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--unfinished", "--to", "claude"],
                               cwd=self.plain, env={**self.env, **env}, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout
        self.assertIn("No unfinished work seen here", listed())
        self.assertIn("No unfinished work seen here", listed(CLAUDECODE="1", CLAUDE_CODE_SESSION_ID=CSID))
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE), folder=self.plain, age=HOUR, sid=S2)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE), folder=self.plain, age=HOUR)
        out = listed(CLAUDE_CODE_SESSION_ID=CSID)
        self.assertIn(S2, out)
        self.assertNotIn(CSID, out)
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--unfinished", "--to", "codex"],
                           cwd=self.plain, env={**self.env, "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": CSID},
                           capture_output=True, text=True, encoding="utf-8")
        self.assertIn(f"--session {S2} --to codex --print", r.stdout)              # asked from Claude, for Codex
        self.assertNotIn(CSID, r.stdout)

    def test_the_list_has_no_limit_on_how_many_files_it_looks_at(self):
        for i in range(45):                                                       # newer ones about other folders
            self.codex(codex_lines(*WORK, DONE_CODEX, cwd=str(self.one)), name=f"rollout-7-{i}.jsonl", age=60 + i)
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=str(self.two)), name="rollout-8.jsonl", age=HOUR)
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--unfinished", "--to", "claude"],
                           cwd=self.two, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertIn("1. codex", r.stdout, r.stderr)

    def test_the_list_takes_no_other_task(self):
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--unfinished", "--next", "x"],
                           cwd=self.two, env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertIn("--unfinished only lists", r.stdout + r.stderr)

    def test_a_worktree_of_this_project_is_not_somewhere_else(self):
        wt = self.up / "one-wt"
        (self.one / ".git" / "worktrees" / "one-wt").mkdir(parents=True)
        wt.mkdir()
        (wt / ".git").write_text(f"gitdir: {self.one / '.git' / 'worktrees' / 'one-wt'}\n", encoding="utf-8")
        self.in_one(*tool("Bash"), QUOTA_CLAUDE, cwd=wt)
        self.in_one(*edit(wt / "a.py"), *edit(self.two / "note.md"), QUOTA_CLAUDE, sid=S2)
        out = self.at(self.one)
        self.assertIn(TWO, out)
        self.assertNotIn(AWAY, out)

    def test_codex_one_look_somewhere_else_is_not_working_there(self):
        run = lambda d: {"type": "response_item", "payload": {                   # noqa: E731
            "type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["ls"], **d})}}
        there = {"workdir": str(self.two)}
        patch = {"command": ["apply_patch", "*** Begin Patch\n*** Update File: src/a.py\n"]}
        for sid, runs, away in ((S2, [{}, there], False), (S3, [there, there], True),
                                (SID, [there, there, patch], False)):
            meta, *rest = codex_lines({"type": "turn_context", "payload": {"cwd": str(self.one)}}, *map(run, runs),
                                      QUOTA_CODEX, cwd=str(self.one))
            meta["payload"]["id"] = sid
            self.codex([meta, *rest], name=f"rollout-6-{sid}.jsonl")
            out = self.at(self.one, "claude")
            self.assertIn("codex's session in this folder stopped mid-task", out)
            self.assertEqual(AWAY in out, away, runs)

    def test_places_go_first_to_what_stopped_at_work_here(self):
        self.in_one(*edit(self.one / "a.py"), QUOTA_CLAUDE, ask="the real one", sid=S2, age=9 * HOUR)
        self.in_one(*edit(self.two / "a.py"), QUOTA_CLAUDE, ask="elsewhere", sid=S3, age=3 * HOUR)
        self.in_one(*edit(self.one / "a.py"), ask="no mark, older", sid="8" + S2[1:], age=4 * HOUR)
        self.in_one(*edit(self.one / "a.py"), ask="no mark, newest", age=HOUR)
        out = self.at(self.one)
        self.assertLess(out.index("no mark, newest"), out.index("the real one"))
        self.assertNotIn("elsewhere", out)
        self.assertNotIn("no mark, older", out)
        out = self.at(self.one)                                                  # the places left over, next time
        self.assertLess(out.index("elsewhere"), out.index("no mark, older"))

    def test_opened_in_its_own_project_names_none(self):
        self.claude(claude_lines(*edit(self.one / "src" / "parser.py"), QUOTA_CLAUDE), folder=self.one)
        out = self.at(self.one)
        self.assertIn(STOPPED, out)
        self.assertNotIn("it was working on", out)

    def test_work_in_a_project_below_is_not_looked_for_from_further_up(self):
        self.claude(claude_lines(*edit(self.one / "a.py"), QUOTA_CLAUDE), folder=self.one)
        self.assertNotIn("claude's session", self.at(self.up))

    def test_the_read_command_finds_it_from_the_project(self):
        self.opened_up(*edit(self.one / "src" / "parser.py"), QUOTA_CLAUDE)
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--from-transcript", "claude",
                            "--session", CSID, "--to", "codex", "--print"], cwd=self.one, env=self.env,
                           capture_output=True, text=True, encoding="utf-8", input="")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("fix the parser", r.stdout)

    def test_codex_by_its_patch_and_by_its_working_folder(self):
        patch = {"type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "apply_patch",
            "input": f"*** Begin Patch\n*** Update File: {self.one / 'src' / 'a.py'}\n@@\n-a\n+b\n*** End Patch"}}
        shell = {"type": "response_item", "payload": {
            "type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["ls"],
                                                                               "workdir": str(self.two)})}}
        self.codex(codex_lines(patch, QUOTA_CODEX, cwd=str(self.up)))
        self.assertNotIn("codex's session", self.at(self.two, "claude"))
        self.assertIn("codex's session in this folder stopped mid-task", self.at(self.one, "claude"))
        meta, *rest = codex_lines(shell, QUOTA_CODEX, cwd=str(self.up))
        meta["payload"]["id"] = S2
        self.codex([meta, *rest], name=f"rollout-2-{S2}.jsonl")
        self.assertIn("codex's session in this folder stopped mid-task", self.at(self.two, "claude"))

    def test_codex_working_folders_do_not_add_up(self):
        run = lambda d: {"type": "response_item", "payload": {                   # noqa: E731
            "type": "function_call", "name": "shell", "arguments": json.dumps({"command": ["ls"], "workdir": d})}}
        for ctx in ([{"type": "turn_context", "payload": {"cwd": str(self.up)}}], []):
            meta, *rest = codex_lines(*ctx, run("one"), run("two"), QUOTA_CODEX, cwd=str(self.up))
            meta["payload"]["id"] = S3 if ctx else S2
            self.codex([meta, *rest], name=f"rollout-5-{meta['payload']['id']}.jsonl")
            self.assertNotIn("codex's session", self.at(self.one, "claude"))
            self.assertIn("codex's session in this folder stopped mid-task", self.at(self.two, "claude"))

    def test_above_ends_at_the_home_folder(self):
        from ccx import takeover as tk
        with mock.patch.object(Path, "home", return_value=self.up):
            self.assertEqual(tk.above([self.one / "src", self.one]), [self.up])
        home = self.up.parent / "home"
        with mock.patch.object(Path, "home", return_value=home):             # not below home: up to the top
            got = tk.above([self.one])
        self.assertEqual(got, [self.up])                                         # and never a folder holding the home
        with mock.patch.object(Path, "home", return_value=Path(self.up.anchor) / "no-such" / "home"):
            self.assertEqual(tk.above([self.one])[:2], [self.up, self.up.parent])
            self.assertNotIn(Path(self.up.anchor), tk.above([self.one]))

    def test_a_busy_folder_further_up_does_not_crowd_this_one_out(self):
        self.claude(claude_lines(*edit(self.one / "a.py"), QUOTA_CLAUDE), folder=self.one, age=3 * HOUR)
        for i in range(25):
            self.opened_up(*TOOL, DONE_CLAUDE, sid=f"99999999-1d2b-4c3d-9e4f-0000000000{i:02d}", age=60 + i)
        self.assertIn(STOPPED, self.at(self.one))


class TestBriefLikeFirstMessage(Base):
    def test_a_pasted_brief_is_the_persons_own_session(self):
        for i, ask in enumerate(("# 任务\n把解析器修好", "你是这个项目的主统筹，接着做", "Task:\nfix the parser",
                                 "Background (from the session that started this one): fix the parser")):
            self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask=ask, uuid=f"u-{i}"))
            self.assertIn(STOPPED, self.delta("codex"), ask)

    def test_only_a_mark_leaves_it_out(self):
        for name in ("cli", "claude-desktop", "claude-vscode", "remote_projects"):
            self.claude([{**x, "entrypoint": name} for x in claude_lines(*TOOL, QUOTA_CLAUDE, uuid=name)])
            self.assertIn(STOPPED, self.delta("codex"), name)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask="/plan [ccx sub-task] look at it"))
        self.assertNotIn("claude's session", self.delta("codex"))
        for name in ("sdk-cli", "sdk-ts", "sdk-py"):
            self.claude([{**x, "entrypoint": name} for x in claude_lines(*TOOL, QUOTA_CLAUDE, uuid=name)])
            self.assertNotIn("claude's session", self.delta("codex"), name)

    def test_every_prompt_ccx_sends_first_carries_its_mark(self):
        from ccx import prompts, takeover as tk
        for text in (prompts.PROMPT, prompts.PROMPT_SLIM):
            self.assertTrue(tk.started_by_ccx(text), text[:80])
        self.assertFalse(tk.started_by_ccx("why does it say [ccx sub-task] here?"))


class TestLimitHitAgainAtOnce(Base):
    AGAIN = [said("still there? go on with it please", "u-2"), QUOTA_CLAUDE]

    def test_the_unfinished_turn_before_is_offered_and_quoted(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, *self.AGAIN))
        out = self.delta("codex")
        self.assertIn(STOPPED, out)
        self.assertIn("fix the parser and add tests", out)
        self.assertNotIn("still there?", out)

    def test_many_tries_are_one_stop(self):
        f = self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        self.assertIn(STOPPED, self.delta("codex"))
        self._append(f, [x for i in range(9) for x in (said("continue", f"u-{i + 2}"), QUOTA_CLAUDE)])
        self.assertNotIn("claude's session", self.delta("codex"))                # already told
        self._append(f, [said("now go on", "u-20"), *TOOL, QUOTA_CLAUDE])
        self.assertIn("now go on", self.delta("codex"))                          # worked on and stopped again

    def test_the_handoff_shows_what_was_asked_not_the_tries(self):
        self.claude(claude_lines(*TOOL, DONE_CLAUDE, said("now port the lexer", "u-2"), *TOOL, QUOTA_CLAUDE,
                                 *[x for i in range(9) for x in (said("continue", f"u-{i + 3}"), QUOTA_CLAUDE)]))
        r = self.ccx("handoff", "--from-transcript", "claude", "--session", CSID, "--to", "codex", "--print")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        recent = r.stdout.partition("## The person's recent messages")[2].partition("\n## ")[0]
        self.assertEqual(recent.split("\n")[1:4],
                         ["- fix the parser and add tests", "- now port the lexer", "- continue"], recent)

    def test_tries_that_fill_the_tail(self):
        long = "x" * 9000
        tries = [x for i in range(40) for x in (said(f"continue {long}", f"u-{i + 2}"), QUOTA_CLAUDE)]
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, *tries))
        out = self.delta("codex")
        self.assertIn(STOPPED, out)
        self.assertIn("fix the parser and add tests", out)

    def test_no_reply_at_all_yet(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, self.AGAIN[0]))
        out = self.delta("codex")
        self.assertIn(OPEN, out)
        self.assertIn("fix the parser and add tests", out)

    def test_finished_or_stopped_by_the_person_in_between_ends_it(self):
        for i, end in enumerate((DONE_CLAUDE, ESC)):
            self.claude(claude_lines(*TOOL, end, *self.AGAIN, uuid=f"a-{i}"))
            self.assertNotIn("claude's session", self.delta("codex"), end)

    def test_answered_after_the_stop_ends_it(self):
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, said("never mind, what is left?", "u-2"), DONE_CLAUDE,
                                 said("ok", "u-3"), QUOTA_CLAUDE))
        self.assertNotIn("claude's session", self.delta("codex"))

    def test_the_very_first_message_hitting_the_limit_is_nothing(self):
        self.claude(claude_lines(QUOTA_CLAUDE, *self.AGAIN))
        self.assertNotIn("claude's session", self.delta("codex"))

    def test_codex_too(self):
        ask = {"type": "event_msg", "payload": {"type": "user_message", "message": "go on please"}}
        again = [started("turn-2"), ask,
                 {**QUOTA_CODEX, "payload": {**QUOTA_CODEX["payload"], "turn_id": "turn-2"}}, *AFTER_CODEX]
        self.codex(codex_lines(*WORK, QUOTA_CODEX, *again, cwd=self.cwd))
        out = self.delta("claude")
        self.assertIn("codex's session in this folder stopped mid-task", out)
        self.assertIn("fix the parser and add tests", out)
        meta, *rest = codex_lines(*WORK, DONE_CODEX, *again, cwd=self.cwd)
        meta["payload"]["id"] = S3                                               # another session: not "already told"
        self.codex([meta, *rest], name=f"rollout-3-{S3}.jsonl")
        self.assertNotIn("codex's session", self.delta("claude"))

    LONG = [x for i in range(160) for x in tool("Read", f"r{i}")]                # filled out below to 2.4 MB

    def long_turn(self, *work, ask="port the lexer"):
        pad = [{**x, "pad": "x" * 7500} for x in self.LONG]
        return claude_lines(*TOOL, DONE_CLAUDE) + claude_lines(*work, *pad, QUOTA_CLAUDE, ask=ask, uuid="long")

    def test_a_very_long_unfinished_turn_is_quoted_and_told_once_however_often_it_is_tried_again(self):
        far = [{**x, "pad": "x" * 7500} for x in self.LONG[:40]]                 # work 300 KB after the request
        for i, work in enumerate((TOOL, [*far, *TOOL])):
            f = self.claude(self.long_turn(*work), sid=(S2, S3)[i])
            self._append(f, [said("continue", "u-2"), QUOTA_CLAUDE])
            out = self.delta("codex")
            self.assertIn(STOPPED, out)
            self.assertIn("port the lexer", out)
            for n in range(3, 6):
                self._append(f, [said("continue", f"u-{n}"), QUOTA_CLAUDE])
                self.assertNotIn("claude's session", self.delta("codex"))

    def test_a_request_with_a_picture_is_quoted_and_told_once(self):
        pic = "x" * 300_000                                                      # one line, longer than what is read
        picture = lambda t, u: {**said(t, u), "message": {"role": "user", "content": [    # noqa: E731
            {"type": "image", "source": {"type": "base64", "data": pic}}, {"type": "text", "text": t}]}}
        for sid, gap in ((S2, []), (S3, [{**x, "pad": "x" * 7500} for x in self.LONG[:40]])):
            f = self.claude([picture("make it look like this", "p-1"), *TOOL, *gap, QUOTA_CLAUDE], sid=sid)
            self.assertIn("make it look like this", self.delta("codex"))
            self._append(f, [{"type": "system", "subtype": "note"}])             # the file grows: still the same turn
            self.assertNotIn("claude's session", self.delta("codex"))
            for n in range(2):
                self._append(f, [said("continue", f"u-{n}"), QUOTA_CLAUDE])
                self.assertNotIn("claude's session", self.delta("codex"))
            self._append(f, [DONE_CLAUDE, picture("and now this one", "p-2"), *TOOL, *gap, QUOTA_CLAUDE,
                             said("continue", "u-9"), QUOTA_CLAUDE])
            self.assertIn("and now this one", self.delta("codex"))               # another turn is told

    def test_codex_a_request_with_a_picture(self):
        meta, start, *rest = codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd)
        shown = {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_image", "image_url": "x" * 300_000}]}}
        view = {"type": "response_item", "payload": {"type": "function_call", "name": "view_image",
                                                     "arguments": json.dumps({"path": "x" * 3000})}}
        self.codex([meta, start, shown, *rest[:-1], *[view] * 100, rest[-1]])    # the picture and words are far back
        out = self.delta("claude")
        self.assertIn("codex's session in this folder stopped mid-task", out)
        self.assertIn("fix the parser and add tests", out)

    def test_codex_a_word_put_in_midway_does_not_make_it_another_turn(self):
        view = {"type": "response_item", "payload": {"type": "function_call", "name": "view_image",
                                                     "arguments": json.dumps({"path": "x" * 3000})}}
        word = {"type": "event_msg", "payload": {"type": "user_message", "message": "keep it short"}}
        f = self.codex(codex_lines(*WORK, *[view] * 100, word, *WORK, cwd=self.cwd), age=HOUR)
        self.assertIn("codex's session in this folder is mid-task", self.delta("claude"))
        self._append(f, [QUOTA_CODEX])
        self.assertNotIn("codex's session", self.delta("claude"))

    def test_a_slash_command_that_hits_the_limit_after_a_finished_turn_is_nothing(self):
        command = said("<command-name>/review</command-name><command-args></command-args>", "u-2")
        f = self.claude(claude_lines(*TOOL, DONE_CLAUDE) + [command, QUOTA_CLAUDE])
        self.assertNotIn("claude's session", self.delta("codex"))
        self._append(f, [{**command, "uuid": "u-3"}, QUOTA_CLAUDE, QUOTA_CLAUDE])
        self.assertNotIn("claude's session", self.delta("codex"))
        self._append(f, [*TOOL, QUOTA_CLAUDE])                                   # one that got to work and was cut off
        self.assertIn(STOPPED, self.delta("codex"))

    def test_words_right_before_the_stop_are_not_a_finish(self):
        woken = said("<task-notification>agent 1 is done</task-notification>", "u-2")
        broke = {**QUOTA_CLAUDE, "error": "server_error", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "API Error: the response above may be incomplete"}]}}
        for sid, end in ((S2, [DONE_CLAUDE, broke]), (S3, [DONE_CLAUDE, woken, QUOTA_CLAUDE])):
            self.claude(claude_lines(*TOOL, *end), sid=sid)             # broke off mid-reply; woken, then cut off
            self.assertIn(STOPPED, self.delta("codex"), end)

    def test_reopening_a_cut_off_session_does_not_finish_it(self):
        note = {"type": "assistant", "message": {"role": "assistant", "model": "<synthetic>", "content": [
            {"type": "text", "text": "No response requested."}]}}
        f = self.claude(claude_lines(*TOOL, note))
        self.assertIn("claude's session in this folder is mid-task", self.delta("codex"))
        self._append(f, [said("continue", "u-2"), QUOTA_CLAUDE])
        self.assertNotIn("claude's session", self.delta("codex"))

    def test_what_waited_on_the_person_long_ago_and_was_reopened(self):
        ask = {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "AskUserQuestion", "input": {}}]}}
        f = self.claude(self.long_turn(*TOOL)[:-1] + [ask, said("continue", "u-2"), QUOTA_CLAUDE])
        self.assertIn("port the lexer", self.delta("codex"))
        self._append(f, [said("continue", "u-3"), QUOTA_CLAUDE])
        self.assertNotIn("claude's session", self.delta("codex"))

    def test_only_the_retry_is_in_reach_after_a_huge_result(self):
        self.claude(claude_lines(*TOOL, {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "x" * 300_000}]}}) + [said("continue", "u-2")], age=HOUR)
        self.assertIn("claude's session in this folder is mid-task", self.delta("codex"))

    def test_a_long_turn_told_before_it_was_tried_again_stays_told(self):
        f = self.claude(self.long_turn(*TOOL))
        self.assertIn("port the lexer", self.delta("codex"))
        self._append(f, [said("continue", "u-2"), QUOTA_CLAUDE])
        self.assertNotIn("claude's session", self.delta("codex"))

    def test_a_long_turn_that_only_read_is_nothing_even_before_a_retry(self):
        f = self.claude(self.long_turn())
        self._append(f, [said("continue", "u-2"), QUOTA_CLAUDE])
        self.assertNotIn("claude's session", self.delta("codex"))

    def test_codex_a_long_turn_and_turns_begun_by_a_message_alone(self):
        view = {"type": "response_item", "payload": {"type": "function_call", "name": "view_image",
                                                     "arguments": json.dumps({"path": "x" * 3000})}}
        ask = lambda t: {"type": "event_msg", "payload": {"type": "user_message", "message": t}}   # noqa: E731
        stop = {**QUOTA_CODEX, "payload": {**QUOTA_CODEX["payload"], "turn_id": None}}
        for pad in (0, 900):                                                     # short, and 2.7 MB
            meta, *rest = codex_lines(*WORK, *[view] * pad, stop, ask("go on please"), stop, cwd=self.cwd)
            meta["payload"]["id"] = f"019a0000-0000-7000-8000-{pad:012d}"
            f = self.codex([meta, *rest], name=f"rollout-4-{pad}.jsonl")
            out = self.delta("claude")
            self.assertIn("codex's session in this folder stopped mid-task", out, pad)
            self.assertIn("fix the parser and add tests", out)
            self._append(f, [ask("and now?"), stop])
            self.assertNotIn("codex's session", self.delta("claude"), pad)

    def test_codex_what_the_person_may_have_stopped_stays_ask_first(self):
        esc = {"type": "event_msg", "payload": {"type": "turn_aborted", "turn_id": "turn-1", "reason": "interrupted"}}
        self.codex(codex_lines(*WORK, esc, started("turn-2"), {"type": "event_msg", "payload": {
            "type": "user_message", "message": "something else"}}, QUOTA_CODEX, cwd=self.cwd))
        out = self.delta("claude")
        self.assertIn("codex's session in this folder is mid-task with no finish mark", out)
        self.assertIn("the person stopped it or its window was closed", out)

    def test_codex_closed_while_it_waited_on_the_person(self):
        q = {"type": "response_item", "payload": {"type": "function_call", "name": "request_user_input",
                                                  "arguments": "{}"}}
        esc = {"type": "event_msg", "payload": {"type": "turn_aborted", "turn_id": "turn-1", "reason": "interrupted"}}
        self.codex(codex_lines(*WORK, q, esc, cwd=self.cwd))
        self.assertNotIn("codex's session", self.delta("claude"))


class TestMoreThanOneConversation(Base):
    def old(self, *tail, age=3 * HOUR):
        return self.claude(claude_lines(*TOOL, *tail, ask="the older one: port the lexer"), age=age, sid=S2)

    def test_an_older_stop_behind_a_finished_one_is_offered_with_a_word_of_care(self):
        self.old(QUOTA_CLAUDE)
        self.claude(claude_lines(*TOOL, DONE_CLAUDE), age=HOUR)
        out = self.delta("codex")
        self.assertIn(STOPPED, out)
        self.assertIn("the older one: port the lexer", out)
        self.assertIn(NEWER, out)
        self.assertNotIn(TWO, out)

    def test_no_word_of_care_without_a_newer_one(self):
        self.claude(claude_lines(*TOOL, DONE_CLAUDE), age=9 * HOUR, sid=S2)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE))
        self.assertNotIn(NEWER, self.delta("codex"))

    def test_two_stops_are_listed_once_for_the_person_to_pick(self):
        self.old(QUOTA_CLAUDE)
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd), age=HOUR)
        out = self.start_claude()
        self.assertIn(TWO, out)
        self.assertLess(out.index("1. codex"), out.index("2. claude"))           # newest first
        self.assertIn("do not choose for them", out)
        for sid, name in ((SID, "codex"), (S2, "claude")):
            self.assertIn(f"`ccx handoff --from-transcript {name} --session {sid} --to claude --print`", out)
        self.assertNotIn("mid-task", self.start_claude())                         # both marked as shown

    def start_claude(self):
        return self.delta("claude", hook={"source": "startup", "session_id": "new-conversation-0001"})

    def test_three_stops_two_now_the_third_next_time(self):
        self.old(QUOTA_CLAUDE)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask="the second"), age=2 * HOUR, sid=S3)
        self.claude(claude_lines(*TOOL, QUOTA_CLAUDE, ask="the newest"), age=HOUR)
        first, second = self.delta("codex"), self.delta("codex")
        self.assertIn("the newest", first)
        self.assertIn("the second", first)
        self.assertNotIn("the older one", first)
        self.assertIn("Older ones may be unfinished too; to list them all: `ccx handoff --unfinished", first)
        self.assertIn("the older one", second)
        self.assertNotIn(TWO, second)
        self.assertNotIn("mid-task", self.delta("codex"))

    def test_an_older_one_with_no_stop_mark_counts_only_when_long_quiet(self):
        self.claude(claude_lines(*TOOL, DONE_CLAUDE), age=60)
        self.old(age=20 * 60)                                                    # another window may still be at it
        self.assertNotIn("claude's session", self.delta("codex"))
        self.old(age=40 * 60)
        self.assertIn(OPEN, self.delta("codex"))

    def test_which_of_two_was_taken_is_not_guessed(self):
        from ccx import takeover as tk
        from ccx.config import paths
        self.old(QUOTA_CLAUDE)
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd), age=HOUR)
        self.start_claude()
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNone(tk.took_over_from(paths(), "claude", "new-conversation-0001"))

    def test_a_damaged_file_or_reader_hides_only_itself(self):
        from ccx.agents import takeover_claude as cl
        from ccx import takeover as tk
        from ccx.config import paths
        self.claude([{**claude_lines()[0], "cwd": "bad\0folder"}, *TOOL], cwd=False, age=60, sid=S3)
        self.old(QUOTA_CLAUDE)
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd), age=HOUR)
        real = cl.READER

        def breaks(*a):
            yield from real.find(*a)
            raise OSError("the store went away")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(cl, "READER", tk.Reader(breaks, real.read)):
            out = tk.notice("dsh", [self.work.resolve()], paths(), hook={}, deadline=time.monotonic() + 30)
        self.assertIn("1. codex", out)
        self.assertIn("2. claude", out)

    def test_out_of_time_with_one_found_offers_it_and_says_the_rest_was_not_looked_at(self):
        from ccx import takeover as tk
        from ccx.config import paths
        self.codex(codex_lines(*WORK, QUOTA_CODEX, cwd=self.cwd), age=HOUR)
        self.old(QUOTA_CLAUDE)
        real = tk.readers

        def slow(me, own=False):
            def late(*a):
                raise tk.Late()
                yield
            return [(n, r if n == "codex" else tk.Reader(find=late, read=r.read))
                    for n, r in sorted(real(me, own), key=lambda x: x[0] != "codex")]
        with mock.patch.dict(os.environ, self.env), mock.patch.object(tk, "readers", slow):
            out = tk.notice("claude", [self.work.resolve()], paths(),
                            hook={"source": "startup", "session_id": "new-conversation-0001"},
                            deadline=time.monotonic() + 30)
        self.assertIn("codex's session in this folder stopped mid-task", out)
        self.assertIn("did not finish checking", out)


class TestAntigravity(AgyBase):
    def setUp(self):
        super().setUp()
        self.up = self.work.resolve() / "up"
        self.one = self.up / "one"
        (self.one / ".git").mkdir(parents=True)

    def at(self, folder):
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "mem", "delta", "--as", "claude"], cwd=folder,
                           env=self.env, capture_output=True, text=True, encoding="utf-8",
                           input=json.dumps({"source": "startup", "session_id": "s-new"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_opened_further_up_by_the_files_it_changed(self):
        self.conversation(user("fix it"), step(("edit_file", {"Path": str(self.one / "a.py")})), result(),
                          folder=self.up)
        self.assertIn("antigravity's session in this folder is mid-task", self.at(self.one))
        r = subprocess.run([sys.executable, str(self.ccx_entrypoint), "handoff", "--from-transcript", "antigravity",
                            "--session", CID, "--to", "claude", "--print"], cwd=self.one, env=self.env,
                           capture_output=True, text=True, encoding="utf-8", input="")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("fix it", r.stdout)

    def test_another_message_that_got_no_work_done(self):
        self.conversation(user("add a delimiter"), step(("edit_file", {"Path": "a.py"})), result(), user("go on?", 5),
                          result(6, error="usage limit reached"))
        out = self.at(self.work)
        self.assertIn("antigravity's session in this folder is mid-task", out)
        self.assertIn("add a delimiter", out)

    def test_a_very_long_turn_before_a_retry(self):
        pad = [x for i in range(500) for x in (step(("read_file", {"Path": "x" * 2500}), i=i), result(i))]
        self.conversation(user("add a delimiter"), step(("edit_file", {"Path": "a.py"})), *pad, user("go on?", 5))
        self.assertIn("add a delimiter", self.at(self.work))

    def test_a_long_brief_from_ccx_is_left_out(self):
        self.conversation(user("[ccx sub-task] look " + "x" * 100_000), step(("edit_file", {"Path": "a.py"})))
        self.assertNotIn("antigravity's session", self.at(self.work))

    def test_a_request_with_a_long_paste(self):
        self.conversation(user("add a delimiter " + "x" * 300_000), step(("edit_file", {"Path": "a.py"})),
                          user("go on?", 5))
        self.assertIn("add a delimiter", self.at(self.work))

    def test_ccx_plan_runs_are_left_out(self):
        self.conversation(user("/plan [ccx sub-task] look"), step(("run_command", {"CommandLine": "ls"})), result())
        self.assertNotIn("antigravity's session", self.at(self.work))

    def test_a_pasted_brief_is_the_persons_own(self):
        self.conversation(user("# Task\nadd a delimiter"), step(("edit_file", {"Path": "a.py"})), result())
        self.assertIn("antigravity's session in this folder is mid-task", self.at(self.work))
