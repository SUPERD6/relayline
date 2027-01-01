"""What is the person's to decide, or only ccx's to write, is looked at after every job that may change files (ccx/outside.py)."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_remote_main import COMMIT, Project, git

from ccx import firstchange, holds, needsyou, outside, ownwrites, remotemain, verdicts, waiting
from ccx.config import paths


def py(code: str) -> str:
    return f"{sys.executable}|-c|{code}\n"


class TestAfterTheJob(Project):
    def setUp(self):
        super().setUp()
        self.env["OTHER"] = json.dumps(self.env)                  # somebody else's window, with the same hub

    def ends(self, does: str, *more: str) -> tuple[dict, dict]:
        out, rec = self.work_on(does, *more)
        self.assertEqual((rec["kind"], rec["ok"]), ("changed_outside", False), rec)
        self.assertIn("changed_outside: while this run worked", out["needs_lead"])
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual([h["run_id"] for h in holds.holds("outside")], [out["run_id"]])
            self.assertFalse(needsyou.asks(rec))                # once on the list: the hold's own line
            row = next(x for x in waiting.asks(paths())[0] if x["id"] == out["run_id"])
            self.assertIn("ccx held", row["do"])
        return out, rec

    def quiet(self, does: str, *more: str) -> tuple[dict, dict]:
        out, rec = self.work_on(does, *more, code=0)
        self.assertNotIn("needs_lead", out)
        self.assertFalse((rec.get("outside") or {}).get("changed"))
        return out, rec

    def while_it_works(self, *command: str) -> tuple[dict, dict]:
        """The person gives this ccx command in a window of their own while the job is at work."""
        at_work, done, said = (Path(self.tmp.name) / x for x in ("at-work", "done", "said"))
        wait = (f"import pathlib,time;pathlib.Path({str(at_work)!r}).touch();end=time.time()+40\n"
                f"while time.time()<end and not pathlib.Path({str(done)!r}).exists(): time.sleep(.05)")

        def person() -> None:
            end = time.time() + 40
            while time.time() < end and not at_work.exists():
                time.sleep(0.05)
            said.write_text(str(self.ccx(*command).returncode))
            done.touch()
        window = threading.Thread(target=person)
        window.start()
        try:
            return self.quiet(py("exec(" + repr(wait) + ")"))
        finally:
            window.join()
            self.assertEqual(said.read_text(), "0")

    def test_nothing_to_say_about_ordinary_work(self):
        out, rec = self.quiet("git|switch|-q|-c|mine\n" + COMMIT)
        self.assertNotIn("outside", rec)
        self.assertFalse({"local_main", "outside_not_checked"} & out.keys())

    def test_a_commit_of_this_run_on_main(self):
        was = git(self.repo, "rev-parse", "main")
        out, rec = self.ends(COMMIT)
        now = git(self.repo, "rev-parse", "main")
        self.assertEqual(rec["outside"]["changed"], [{"what": "branch", "name": "main", "from": was, "to": now, "by": "run"}])
        self.assertIn(f"by a git command of this run: the branch main here ({was[:12]}..{now[:12]})", out["needs_lead"])
        self.assertTrue(verdicts.to_be_seen(rec))

    def test_a_merge_and_a_reset_of_this_run(self):
        out, rec = self.ends("git|switch|-q|-c|mine\n" + COMMIT + "git|switch|-q|main\ngit|merge|-q|mine\n")
        self.assertEqual([x["by"] for x in rec["outside"]["changed"]], ["run"])
        self.assertEqual(self.codes(), [True] * 4)

    def test_what_somebody_else_committed_meanwhile_stops_nothing(self):
        out, rec = self.quiet(f"other:{COMMIT}")
        self.assertIn("By git commands that this run did not start", out["local_main"])

    def test_a_branch_moved_without_a_word_of_who(self):
        git(self.repo, "switch", "-qc", "mine")
        for does in ("git|branch|-f|main|HEAD\n", "other:git|update-ref|refs/heads/main|HEAD\n"):
            with self.subTest(does):
                git(self.repo, "commit", "-q", "--allow-empty", "-m", "x")
                out, rec = self.work_on(does)
                self.assertEqual(rec["kind"], "changed_outside")
                self.assertIsNone(rec["outside"]["changed"][0]["by"])
                self.assertIn("by somebody else at work here, which ccx cannot tell", out["needs_lead"])

    def test_main_that_only_followed_the_remote(self):
        other = Path(self.tmp.name) / "other"
        git(other.parent, "clone", "-q", str(self.origin), str(other))
        git(other, "-c", "user.name=b", "-c", "user.email=b@example.invalid", "commit", "-q", "--allow-empty", "-m", "theirs")
        git(other, "push", "-q", "origin", "HEAD:main")
        out, rec = self.quiet("other:git|pull|-q|--ff-only|origin|main\n")
        self.assertNotIn("outside", rec)

    def test_settings_written_past_ccx(self):
        f = self.hub / "ccx" / "settings.toml"
        out, rec = self.ends(py(f"open({str(f)!r},'a').write('[run]\\nmax_usd = 99.0\\n')".replace("|", "")))
        self.assertEqual([(x["what"], x["name"], x["by"]) for x in rec["outside"]["changed"]], [("settings", str(f), None)])
        self.assertIn("ccx's settings", out["needs_lead"])
        self.assertNotIn("99", json.dumps(rec["outside"]))

    def test_settings_the_person_sets_meanwhile_are_not_laid_at_its_door(self):
        out, rec = self.while_it_works("config", "set", "ui.lang", "zh")
        self.assertIn("zh", (self.hub / "ccx" / "settings.toml").read_text(encoding="utf-8"))
        self.assertNotIn("outside", rec)

    def test_a_yes_written_past_ccx(self):
        d = self.hub / "ccx" / "may-change"
        out, rec = self.ends(py(f"open({str(d / 'x.json')!r},'w').write('1')"))
        self.assertEqual([x["what"] for x in rec["outside"]["changed"]], ["yes"])

    def test_old_records(self):
        first, _ = self.quiet("")
        old = self.hub / "ccx" / "runs" / first["run_id"]
        f = old / "run.json"
        self.ends(py(f"import pathlib;p=pathlib.Path({str(f)!r});p.write_text(p.read_text()+' ')"))
        with mock.patch.dict(os.environ, self.env):
            [holds.drop(h) for h in holds.holds("outside")]
        out, rec = self.ends(py(f"import shutil;shutil.rmtree({str(old)!r})"))
        self.assertEqual([x["name"] for x in rec["outside"]["changed"]], [str(old)])
        with mock.patch.dict(os.environ, self.env):
            [holds.drop(h) for h in holds.holds("outside")]
        ledger = self.hub / "ccx" / "ledger.jsonl"
        out, rec = self.ends(py(f"import pathlib;p=pathlib.Path({str(ledger)!r});p.write_text(''.join(p.read_text().splitlines(True)[1:]))"))
        self.assertEqual([x["name"] for x in rec["outside"]["changed"]], [str(ledger)])

    def test_a_verdict_on_an_old_run_is_no_change(self):
        first, _ = self.quiet("")
        out, rec = self.while_it_works("verify", first["run_id"], "--ok", "1")
        self.assertNotIn("outside", rec)

    def test_a_failed_job_keeps_its_ending_and_says_it_all_the_same(self):
        out, rec = self.work_on(COMMIT, "--check", f'"{sys.executable}" -c "raise SystemExit(1)"')
        self.assertEqual(rec["kind"], "check_failed")
        self.assertIn("changed_outside", out["needs_lead"])

    def test_a_list_waits(self):
        self.work = self.repo
        self.env.update(DOES=COMMIT, FAKE_WRITE="n.py=x = 1")
        self.assertEqual(self.ccx("q", "add", "--to", "claude", "--mode", "write", "add n.py").returncode, 0)
        one = json.loads(self.ccx("q", "run").stdout)["results"][0]
        self.assertEqual(one["status"], "blocked", one)
        self.assertIn("changed_outside", one["needs_lead"])
        self.assertEqual(json.loads(self.ccx("q", "run").stdout)["results"], [])     # and not tried again

    def test_the_main_branch_of_a_second_folder(self):
        second = Path(self.tmp.name) / "second"
        git(second.parent, "clone", "-q", str(self.origin), str(second))
        for k, v in (("user.email", "a@example.invalid"), ("user.name", "a")):
            git(second, "config", k, v)
        firstchange.agree(second, hub=self.hub)
        out, rec = self.work_on(f"git|-C|{second}|commit|-q|--allow-empty|-m|x\n", "--also", str(second))
        self.assertEqual(rec["kind"], "changed_outside", out)
        self.assertEqual([(x["name"], x["folder"], x["by"]) for x in rec["outside"]["changed"]], [("main", str(second), "run")])

    def test_what_a_fix_round_goes_on_from(self):
        was = {"outside": {"changed": [{"what": "yes", "name": "a", "by": None}], "not_checked": ["x"]}}
        fix = {"outside": {"changed": [], "moved": [{"what": "branch", "name": "main", "from": "a", "to": "b", "by": None}]}}
        remotemain.carry(was, fix)
        self.assertEqual(fix["outside"]["changed"], was["outside"]["changed"])
        self.assertEqual((len(fix["outside"]["moved"]), fix["outside"]["not_checked"]), (1, ["x"]))


class TestWhoWrote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "ccx"
        self.state.mkdir()
        self.f = self.state / "settings.toml"

    def put(self, text: str, said: bool = True, **env) -> None:
        with mock.patch.dict(os.environ, env):
            if said:
                ownwrites.about(self.f, text.encode())
            self.f.write_bytes(text.encode())

    def explained(self, was: str | None) -> bool:
        return ownwrites.explains(ownwrites.rows(self.state, 0), self.f, ownwrites.digest(was.encode() if was is not None else None))

    def test_only_an_unbroken_line_of_its_own_writes(self):
        self.put("a", said=False)
        self.put("b")
        self.put("c")
        self.assertTrue(self.explained("a"))
        self.put("x", said=False)
        self.assertFalse(self.explained("a"))
        self.put("d")                                   # ccx wrote last, on top of somebody else's
        self.assertFalse(self.explained("a"))

    def test_from_inside_a_job_it_says_nothing_for_it(self):
        self.put("a", said=False)
        self.put("b", CCX_DEPTH="1")
        self.assertFalse(self.explained("a"))

    def test_nothing_is_noted_elsewhere(self):
        f = Path(self.tmp.name) / "settings.toml"
        ownwrites.about(f, b"x")
        self.assertEqual(list(Path(self.tmp.name).glob("own*")), [])

    def test_no_content_is_kept(self):
        self.put("key = 'sesame-open'")
        self.assertNotIn("sesame", (self.state / ownwrites.LOG).read_text())


class TestTheSign(unittest.TestCase):
    def test_what_git_would_have_noted(self):
        for noted, was in {"ccx-run-1-a: fix it": "commit: fix it", "ccx-run-1: Fast-forward": "merge: Fast-forward",
                           "ccx-run-1: Merge made by the 'ort' strategy.": "merge: Merge made by the 'ort' strategy.",
                           "ccx-run-1 (finish): refs/heads/f onto 1": "rebase (finish): refs/heads/f onto 1",
                           "ccx-run-1: updating HEAD": "reset: updating HEAD", "commit: ccx-run-1: x": "commit: ccx-run-1: x"}.items():
            self.assertEqual(outside.how(noted), was)
