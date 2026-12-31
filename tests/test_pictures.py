"""Pictures given with a task (`--image FILE`, #2178): whoever works on it is sent the picture itself, not only its name; the
record says who was. Fake CLIs only. That the real `codex` and `claude` pass them on is in the adapters' notes."""
import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import cli, grant_actions, grant_dispatch, onlyperson, pictures, same_task  # noqa: E402
from ccx.agents import codex as codex_agent  # noqa: E402
from ccx.cliparts import Invocation  # noqa: E402
import test_grants_cli_1358 as yes  # noqa: E402
from ccx.config import Paths, paths  # noqa: E402
from ccx.delegate import run  # noqa: E402
from ccx.request import Request  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402

PNG, GIF, JPG = b"\x89PNG\r\n\x1a\nred", b"GIF89ablue", b"\xff\xd8\xffgreen"
READ = ("run", "--from", "user", "--tier", "T2", "--mode", "read", "--review", "off")


def seen(call: dict) -> tuple[list[bytes], str]:
    """What the model gets: the pictures and the text."""
    files = [a.partition("=")[2] for a in call["argv"] if a.startswith("--image=")]
    return [Path(f).read_bytes() for f in files] + [base64.b64decode(x) for x in call.get("pictures", [])], call["prompt"]


class TestPictures(AdapterEnv):
    def setUp(self):
        super().setUp()
        self.png, self.gif, self.jpg = (self.work / x for x in ("屏幕 shot.png", "b.gif", "c.jpeg"))
        for f, data in ((self.png, PNG), (self.gif, GIF), (self.jpg, JPG)):
            f.write_bytes(data)

    def sent(self, agent=None):
        return [(c["agent"], *seen(c)) for c in self.calls() if agent in (None, c["agent"]) and c["prompt"]]

    def refused(self, *args, says):
        before = len(self.calls())
        r = self.ccx(*args)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(says, r.stdout + r.stderr)
        self.assertEqual(len(self.calls()), before)

    def test_codex_and_claude_get_the_picture_itself_and_the_record_says_so(self):
        for to in ("codex", "claude"):
            with self.subTest(to):
                out = self.j(*READ, "--to", to, "--image", str(self.png), "--image", str(self.jpg), "what is wrong here?")
                agent, data, text = self.sent()[-1]
                self.assertEqual((agent, data), (to, [PNG, JPG]))
                self.assertIn("what is wrong here?", text)
                self.assertIn("1. 屏幕 shot.png; 2. c.jpeg", text)
                self.assertEqual(out["pictures"], f"屏幕 shot.png, c.jpeg; sent to {to}")
                rec = self.rec(out["run_id"])
                self.assertEqual([x["name"] for x in rec["pictures"]], ["屏幕 shot.png", "c.jpeg"])
                self.assertEqual(rec["attempts"][0]["pictures"], ["屏幕 shot.png", "c.jpeg"])

    def test_a_job_without_one_is_started_as_before(self):
        out = self.j(*READ, "--to", "claude", "look")
        self.assertNotIn("--input-format", self.calls()[-1]["argv"])
        self.assertNotIn("pictures", {**out, **self.rec(out["run_id"])})

    def test_going_on_sends_only_the_new_one(self):
        for to in ("codex", "claude"):
            with self.subTest(to):
                first = self.j(*READ, "--to", to, "--image", str(self.png), "look")["run_id"]
                self.png.unlink()                                       # its copy is in the run's folder
                out = self.j("resume", first, "--image", str(self.gif), "and this one?")
                self.assertEqual(self.sent()[-1][:2], (to, [GIF]))
                self.assertEqual(out["pictures"], f"屏幕 shot.png, b.gif; sent to {to}")
                out = self.j("resume", out["run_id"], "sure?")
                self.assertEqual(self.sent()[-1][:2], (to, []))
                self.assertEqual(out["pictures"], "屏幕 shot.png, b.gif; in the conversation already")
                self.png.write_bytes(PNG)

    def test_a_stronger_try_in_the_same_conversation_is_not_sent_it_again(self):
        self.j(*READ, "--to", "codex", "--image", str(self.png), "look", env={"FAKE_STATUS": "blocked_then_done"})
        self.assertEqual([x[:2] for x in self.sent()], [("codex", [PNG]), ("codex", [])])

    def test_another_vendor_that_takes_over_gets_it_too(self):
        out = self.j(*READ, "--to", "codex", "--image", str(self.png), "look", env={"FAKE_STATUS_CODEX": "quota"})
        self.assertEqual([x[:2] for x in self.sent()], [("codex", [PNG]), ("claude", [PNG])])      # gemini is there, and is passed over
        self.assertEqual(out["pictures"], "屏幕 shot.png; sent to codex, claude")

    def test_one_that_cannot_be_given_any_is_not_started(self):
        for args in (READ, (*READ, "--bg")):
            self.refused(*args, "--to", "gemini", "--image", str(self.png), "look",
                         says="gemini cannot be given pictures through ccx, so nothing was started. codex, claude can")
        self.assertEqual(list(self.hub.glob("ccx/runs/*/run.json")), [])

    def test_a_job_handed_to_one_that_cannot_see_them_tells_it_so(self):
        first = self.j(*READ, "--to", "codex", "--image", str(self.png), "look")["run_id"]
        out = self.j(*READ, "--after", first, "--to", "gemini", "go on")
        agent, data, text = self.sent()[-1]
        self.assertEqual((agent, data), ("gemini", []))
        self.assertIn("pictures that you cannot be shown: 1. 屏幕 shot.png", text)
        self.assertEqual(out["pictures"], "屏幕 shot.png; gemini cannot be given pictures through ccx")
        self.assertEqual(self.rec(out["run_id"])["attempts"][-1]["pictures_not_shown"], "gemini cannot be given pictures through ccx")

    def test_so_it_is_told_only_once_and_the_receipt_does_not_say_it_has_them(self):
        first = self.j(*READ, "--to", "codex", "--image", str(self.png), "look")["run_id"]
        second = self.j(*READ, "--after", first, "--to", "gemini", "go on")["run_id"]
        out = self.j("resume", second, "and?")
        self.assertNotIn("cannot be shown", self.sent()[-1][2])
        self.assertEqual(out["pictures"], "屏幕 shot.png; gemini cannot be given pictures through ccx")
        out = self.j(*READ, "--after", out["run_id"], "--to", "claude", "look at it")
        self.assertEqual(self.sent()[-1][:2], ("claude", [PNG]))

    def test_the_same_question_about_another_picture_is_another_task(self):
        (same := self.work / "again").mkdir()
        (same / self.png.name).write_bytes(GIF)
        (copy := self.work / "copy.png").write_bytes(PNG)
        first, other, copied, none = (same_task.key(SimpleNamespace(cwd=str(self.work), image=x), "what is wrong here?")
                                      for x in ([str(self.png)], [str(same / self.png.name)], [str(copy)], None))
        self.assertEqual(first, copied)
        self.assertEqual(len({first, other, none}), 3)

    def test_one_whose_copy_is_gone_is_said_to_be_gone(self):
        first = self.j(*READ, "--to", "codex", "--image", str(self.png), "--image", str(self.gif), "look")["run_id"]
        (self.hub / "ccx" / "runs" / first / "pictures" / "1.png").write_bytes(PNG + b"changed")
        out = self.j(*READ, "--after", first, "--to", "claude", "go on")
        agent, data, text = self.sent()[-1]
        self.assertEqual((agent, data), ("claude", [GIF]))
        self.assertIn("no copy any more: 屏幕 shot.png", text)
        self.assertEqual(out["pictures"], "屏幕 shot.png (its copy is gone), b.gif; sent to claude")

    def test_a_program_that_does_not_start_was_sent_nothing(self):
        bad = self.work.parent / "bin.txt"                # there, so ccx takes it for the program, but nothing that can run
        bad.write_text("not a program", encoding="utf-8")
        out = json.loads(self.ccx(*READ, "--to", "codex", "--no-fallback", "--image", str(self.png), "look",
                                  env={"CCX_CODEX_BIN": str(bad)}).stdout)
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("pictures", "").endswith("; not sent"), out)         # said only when there was a try
        self.assertNotIn("sent to", out.get("pictures", ""))

    def test_a_step_begun_anew_has_them(self):
        first = self.j(*READ, "--to", "codex", "--image", str(self.png), "look")["run_id"]
        req = Request(to="claude", brief="again", mode="read", cwd=self.work, review="off", caller="user", route={"again_of": first})
        with mock.patch.dict(os.environ, self.env):
            run(req, Paths(self.hub))
        self.assertEqual(self.sent()[-1][:2], ("claude", [PNG]))

    def test_an_ai_picked_by_ccx_for_a_job_with_one_can_be_shown_it(self):
        rec, cfg = {"pictures": [{"name": "a.png"}]}, {}
        self.assertEqual(pictures.able_first(rec, ["gemini", "claude", "dsh", "codex"], cfg), ["claude", "codex", "gemini", "dsh"])
        self.assertEqual(pictures.able_first({}, ["gemini", "claude"], cfg), ["gemini", "claude"])

    def test_a_damaged_record_ends_nothing(self):
        for rec in ({"pictures": 7}, {"pictures": [7, {"name": 7}]}, {"pictures": [{"name": "a", "file": "\0"}], "attempts": 7},
                    {"pictures": [{"name": "a"}], "attempts": [7]}):
            self.assertIn(pictures.line({**rec}), (None, "a (its copy is gone)", "a"))
            pictures.of(Paths(self.hub), {**rec, "run_id": "20260101-000000-abcd"})

    def test_in_the_background(self):
        out = self.j(*READ, "--to", "claude", "--image", str(self.png), "--bg", "--wait", "60", "look")
        self.assertEqual((out["status"], self.sent()[-1][:2]), ("done", ("claude", [PNG])))

    def test_in_the_background_the_file_may_change_at_once(self):
        """A screenshot tool writes the same file again."""
        a = SimpleNamespace(image=[str(self.png)])
        p = Paths(self.hub)
        folder = p.runs / "20260101-000000-abcd"
        folder.mkdir(parents=True)
        pictures.leave(folder, pictures.named(a))
        self.png.write_bytes(PNG + b"later")
        with mock.patch.dict(os.environ, {"CCX_RUN_ID": folder.name}), mock.patch("ccx.pictures.paths", return_value=p):
            self.assertEqual([(x.name, x.data) for x in pictures.named(SimpleNamespace(image=a.image))], [(self.png.name, PNG)])
            (folder / "pictures" / "1.png").unlink()
            with self.assertRaisesRegex(ValueError, "cannot be read any more"):
                pictures.named(SimpleNamespace(image=a.image))
            (folder / "pictures" / "given.json").write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "were given cannot be read any more"):
                pictures.named(SimpleNamespace(image=a.image))

    def test_one_that_never_started_was_shown_nothing(self):
        first = self.j(*READ, "--to", "codex", "--image", str(self.png), "look")["run_id"]
        rows = self.rec(first)["pictures"]
        self.assertTrue(rows[0]["session"])
        self.assertEqual(pictures.line({"pictures": rows, "attempts": [{"agent": "claude"}]}), f"{self.png.name}; not sent")

    def test_one_given_again_takes_the_place_of_the_copy_that_is_gone(self):
        first = self.j(*READ, "--to", "claude", "--image", str(self.png), "look")["run_id"]
        (self.hub / "ccx" / "runs" / first / "pictures" / "1.png").unlink()
        out = self.j("resume", first, "--image", str(self.png), "look again")
        agent, data, text = self.sent()[-1]
        self.assertEqual((agent, data), ("claude", [PNG]))
        self.assertNotIn("no copy", text)
        self.assertEqual(out["pictures"], f"{self.png.name}; sent to claude")

    def test_a_new_task_in_the_conversation_of_the_last_one_takes_its_own(self):
        lead = {"CLAUDE_CODE_SESSION_ID": "11111111-1111-1111-1111-111111111111", "CLAUDECODE": "1"}
        args = ("run", "--from", "claude", "--to", "codex", "--tier", "T2", "--mode", "read", "--review", "off")
        first = self.j(*args, "--image", str(self.png), "look", env=lead)
        out = self.j(*args, "--image", str(self.gif), "another thing", env=lead)
        self.assertEqual(self.rec(out["run_id"])["session_id"], self.rec(first["run_id"])["session_id"])
        self.assertIn("resume", self.calls()[-1]["argv"])
        self.assertEqual(self.sent()[-1][:2], ("codex", [GIF]))

    def test_a_file_that_cannot_go_along_stops_it_before_anything_starts(self):
        (self.work / "notes.png").write_text("not a picture", encoding="utf-8")
        (self.work / "big.png").write_bytes(PNG + b"\0" * pictures.ONE_MAX)
        for name, says in (("notes.png", "not a picture that can be sent"), ("big.png", "larger than 5 MB"),
                           ("none.png", "(No such file or directory)"), (".", "not a file")):
            with self.subTest(name):
                self.refused(*READ, "--to", "codex", "--image", str(self.work / name), "--bg", "look", says=says)

    def test_a_job_that_claude_took_over_from_a_provider_takes_one(self):
        first = self.j(*READ, "--to", "claude", "look")["run_id"]
        f = self.hub / "ccx" / "runs" / first / "run.json"
        f.write_text(json.dumps({**self.rec(first), "provider": "deepseek"}), encoding="utf-8")
        self.j("resume", first, "--image", str(self.png), "--bg", "--wait", "60", "look")
        self.assertEqual(self.sent()[-1][:2], ("claude", [PNG]))

    def test_the_reviewer_sees_it(self):
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        out = self.j("run", "--from", "user", "--to", "codex", "--tier", "T2", "--mode", "write", "--no-worktree", "--review", "on",
                     "--image", str(self.png), "write a.py as in the picture", env={"FAKE_WRITE_CODEX": "a.py=x = 1", "FAKE_REVIEW": "issues,pass"})
        review = [x for x in self.sent("claude") if "[ccx review" in x[2]]
        self.assertEqual([x[1] for x in review], [[PNG], [PNG]], out)            # also after the round that put its findings right,
        self.assertEqual([x[1] for x in self.sent("codex")], [[PNG], []])       # which goes on in the conversation that has it


def test_a_yes_is_for_the_picture_it_was_given_for(tmp_path):
    """The same name with something else in it is another picture."""
    yes.l0()
    env, d, png = yes.run_env(tmp_path), yes.work(tmp_path), tmp_path / "a.png"
    png.write_bytes(PNG)
    yes.run_approved(env, d, "--image", str(png))
    op = next(iter(yes.dispatch_rows().values()))["op"]
    gid = yes.issue(op)
    png.write_bytes(PNG + b"other")
    _, out = yes.run_ccx(env, *yes.RUN, "--grant", gid, "--cwd", str(d), "--image", str(png), yes.TASK)
    yes.refused(out)
    assert len(yes.calls(tmp_path)) == 1
    png.write_bytes(PNG)
    code, out = yes.run_ccx(env, *yes.RUN, "--grant", gid, "--cwd", str(d), "--image", str(png), yes.TASK)
    assert (code, out["pictures"]) == (0, "a.png; sent to codex")


def test_the_person_is_shown_the_names_and_a_line_that_works_in_their_own_terminal(tmp_path, monkeypatch):
    (tmp_path / "a.png").write_bytes(PNG)
    monkeypatch.chdir(tmp_path)
    p, argv = paths(), ["run", "--to", "codex", "--mode", "read", "--image", "a.png", "look"]
    op = grant_dispatch.operation(p, cli.parse(argv))
    text = grant_actions.guard(p).draft(**op, strength="verified")["summary"]
    assert "with the pictures a.png" in text and "sha256" not in text
    line = onlyperson._request(cli.parse(argv), argv, "cap")["line"]
    assert "--image a.png" not in line and str(tmp_path.resolve() / "a.png") in line


def test_a_comma_in_its_path_is_said_not_passed_over():
    """codex splits the value at commas, does not find the halves and goes on without the picture."""
    inv = Invocation(["codex", "exec", "-"], "look", Path("."), None)
    inv.pictures = [Path("a,b") / "1.png"]
    with pytest.raises(ValueError, match="comma"):
        codex_agent.add_pictures(inv)


def test_each_once_and_no_more_than_goes_into_one_message(tmp_path):
    files = []
    for n in range(pictures.MOST + 1):
        files.append(tmp_path / f"{n}.png")
        files[-1].write_bytes(PNG + bytes([n]))
    assert len(pictures.read([*files[:2], files[0]])) == 2
    with pytest.raises(ValueError, match="at most 20"):
        pictures.read(files)
