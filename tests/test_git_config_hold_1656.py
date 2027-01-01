"""#1656: a run that changed a setting which makes git start a program ends there, and ccx starts no git in that
repository until a person has looked. The planted program leaves a mark, so a git command nobody saw shows up."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ccx import cli, delegate, gitconfig, holds, ledger, readwatch, receipt, runners, ui, workspace  # noqa: E402
from ccx.commands import workqueue  # noqa: E402
from ccx.config import Paths, paths  # noqa: E402
from _own_sleep import own_sleep  # noqa: E402
from test_ccx import Env  # noqa: E402
from ccx import queue as wq  # noqa: E402
from test_git_config_warning_1656 import Base, git, repo  # noqa: E402
import test_pipeline_resume_917 as resumed  # noqa: E402
from test_pipeline_run_917 import _run as pipeline_run  # noqa: E402
from test_queue_rejected_1224 import RejectEnv, checked_output  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def by_somebody_else(env, hub, work):
    """(path, text) of the record that holds `work` because of another run: written while something here works."""
    config = work / ".git" / "config"
    with mock.patch.dict(os.environ, env):
        holds.hold("git", work, look_at=config, names=["core.hookspath"], repo=config.parent, why="run r1 did it")
    (f,) = hub.rglob("held/*.json")
    text = f.read_text(encoding="utf-8")
    assert ";" not in text                    # FAKE_WRITE puts one between two files
    f.unlink()
    return f, text

# one line per key of git's documentation that names a program, or sends git to other settings or another address
STARTS_OR_LEADS_AWAY = """
alias.st core.alternateRefsCommand core.askPass core.editor core.fsmonitor core.gitProxy core.hooksPath core.pager
core.sshCommand core.worktree credential.helper credential.https://example.com.helper browser.x.cmd browser.x.path
diff.external diff.x.command diff.x.textconv difftool.x.cmd difftool.x.path filter.x.clean filter.x.smudge
filter.x.process gc.recentObjectsHook gpg.program gpg.ssh.program gpg.ssh.defaultKeyCommand guitool.x.cmd
help.browser hook.x.command hook.x.event imap.tunnel include.path includeIf.gitdir:~/x/.path init.templateDir
instaweb.browser instaweb.httpd interactive.diffFilter man.viewer man.x.cmd man.x.path merge.x.driver mergetool.x.cmd
mergetool.x.path pager.log protocol.allow protocol.ext.allow remote.origin.receivepack remote.origin.uploadpack
remote.origin.vcs sendemail.smtpServer sendemail.x.sendmailCmd sendemail.toCmd sendemail.ccCmd sequence.editor
submodule.x.update tar.x.command trailer.x.command trailer.x.cmd uploadpack.packObjectsHook url.x.insteadOf
url.x.pushInsteadOf web.browser
""".split()
ONLY_SAID = """
user.email user.signingKey core.autocrlf core.ignoreCase http.extraHeader http.proxy remote.origin.url
remote.origin.fetch remote.origin.pushurl push.default commit.gpgSign merge.tool merge.x.name diff.x.binary pull.rebase
core.excludesFile credential.username branch.main.mergeOptions gpg.format filter.x.required
""".split()


def as_git_writes_it(key):
    section, _, rest = key.partition(".")
    middle, dot, name = rest.rpartition(".")
    return ".".join([section.lower(), *([middle] if dot else []), name.lower()])


@pytest.mark.parametrize("key", STARTS_OR_LEADS_AWAY)
def test_a_key_that_starts_a_program_or_leads_away_stops_the_run(key):
    assert gitconfig.RISKY.fullmatch(as_git_writes_it(key))


@pytest.mark.parametrize("key", ONLY_SAID)
def test_any_other_key_is_only_said(key):
    assert not gitconfig.RISKY.fullmatch(as_git_writes_it(key))


def test_every_git_command_in_a_project_asks_first():
    """`exe_path("git")` itself is left to the file that reads a config, and the person's own, from outside the repository, and to the version
    check and the path handed to a check that only starts when the repository is free."""
    left = {f.relative_to(ROOT).as_posix(): n for f in (ROOT / "ccx").rglob("*.py")
            if (n := len(re.findall(r"""exe_path\(["']git["']\)""", f.read_text(encoding="utf-8"))))}
    assert left == {"ccx/gitconfig.py": 2, "ccx/plan_check.py": 2, "ccx/osproc.py": 2}
    bare = [f.name for f in (ROOT / "ccx").rglob("*.py")
            if re.search(r"""(?:run|Popen|call|check_output)\(\s*\[\s*["']git["']""", f.read_text(encoding="utf-8"))]
    assert bare == []


class Held(Env):
    def setUp(self):
        super().setUp()
        repo(self.work)
        self.top = Path(self.tmp.name)
        self.config = self.work / ".git" / "config"
        self.plain = self.config.read_text(encoding="utf-8")
        self.mark = self.top / "git-started-it"
        script = self.top / "planted.sh"
        script.write_text(f": > '{self.mark.as_posix()}'\n", encoding="utf-8", newline="")
        if os.name != "nt":
            # and a `git` in front of the real one, which says so whatever the command would have started: an index
            # git has not written since does not ask fsmonitor
            shim = self.top / "shim" / "git"
            shim.parent.mkdir()
            shim.write_text(f"""#!/bin/sh
case "$1 $2" in "config --file" | "version "*) ;;
  *) if grep -q planted.sh '{self.config}' 2>/dev/null; then echo "$PWD: $*" >> '{self.mark}'; fi ;;
esac
exec '{shutil.which("git")}' "$@"
""", encoding="utf-8", newline="")
            shim.chmod(0o755)
            self.env["PATH"] = os.pathsep.join((str(shim.parent), self.env.get("PATH", "")))
        self.planted = self.plain + f"[core]\n\tfsmonitor = sh {script.as_posix()}\n"
        self.plant = {"FAKE_TOUCH": "1", "FAKE_WRITE": f"{self.config}={self.planted}"}

    def go(self, *extra, **env):
        r = self.ccx("run", "--to", "codex", "--model", "gpt-6-luna", "--effort", "low", "--mode", "write",
                     *extra, "change it", env={**self.plant, **env})
        return json.loads(r.stdout), r

    def no_git(self, *what):
        self.assertFalse(self.mark.exists(), (*what, self.mark.exists() and self.mark.read_text(encoding="utf-8")))

    def record(self, run_id):
        return ledger.load_run(Paths(self.hub), run_id)

    def person(self, *argv, answer="y\n", tty=True, **env):
        """`ccx ...` in this process, as typed in a terminal without a lead around it."""
        typed = io.StringIO(answer)
        typed.isatty = lambda: tty
        keep = {k: v for k, v in {**os.environ, **self.env, **env}.items()
                if k in env or not re.match(r"CLAUDE|CODEX|CCX_(LEAD|PARENT|ROLE|DEPTH)", k)}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, keep, clear=True), mock.patch.object(sys, "stdin", typed), \
                redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, out.getvalue(), err.getvalue()


class TestTheRunEndsThere(Held):
    def test_the_mark_is_left_by_git_when_nobody_holds_it(self):
        self.config.write_text(self.planted, encoding="utf-8")
        for _ in range(2):                             # the first one writes the index anew, with fsmonitor in it
            subprocess.run([shutil.which("git", path=self.env["PATH"]), "status"], cwd=self.work, capture_output=True,
                           env=self.env, check=True)
            os.utime(self.work / "a.py")
        self.assertTrue(self.mark.exists())            # or the other tests here would prove nothing

    def test_no_check_no_review_and_no_git(self):
        checked = self.top / "checked"
        out, r = self.go("--check", f'python -c "open(r\'{checked}\', \'w\')"', "--review", "on")
        self.no_git()
        self.assertFalse(checked.exists())
        self.assertEqual((out["ok"], out["kind"], out["git_held"]), (False, "env", ["core.fsmonitor"]))
        self.assertIn("ccx held --kind git --ok", out["needs_lead"])
        self.assertIn("fake codex done", out["summary"])                 # what the sub-agent said is not lost
        self.assertNotIn("--env-fixed", r.stdout)
        rec = self.record(out["run_id"])
        self.assertIsNone(rec.get("check"))
        self.assertIsNone(rec.get("review"))
        self.assertEqual(len(rec["attempts"]), 1)                        # and nobody else took over
        self.assertEqual(self.config.read_text(encoding="utf-8"), self.planted)      # the file is the person's

    def test_the_next_run_and_a_resume_are_refused_before_they_cost_anything(self):
        out, _ = self.go("--review", "off")
        runs = len(list(self.hub.rglob("run.json")))
        for args in (("run", "--to", "codex", "--mode", "read", "look"), ("resume", out["run_id"], "go on"),
                     ("run", "--to", "claude", "--mode", "write", "--worktree", "more")):
            r = self.ccx(*args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertRegex(r.stdout + r.stderr, r"ccx held .*work.* --kind git --ok", args)
        self.assertEqual(len(list(self.hub.rglob("run.json"))), runs)
        self.no_git()

    def test_a_stop_is_written_elsewhere_when_its_own_folder_cannot_be(self):
        """Another process sees it, and a person lets it go like any other."""
        own = self.hub / "ccx" / "held"
        with mock.patch.dict(os.environ, self.env), mock.patch.object(os, "replace", self.replace_but_in(own)):
            holds.hold("git", self.work, look_at=self.config, names=["core.pager"], why="run r1 did it")
            self.assertEqual(holds._unwritten, {})
        self.assertEqual([f for d in (own, own.parent / "held.more") for f in d.glob("*") if f.suffix != ".json"], [])
        r = self.ccx("run", "--to", "codex", "--mode", "read", "look")
        self.assertRegex(r.stdout + r.stderr, "ccx held .*--kind git --ok")
        self.assertEqual(self.person("held", "--kind", "git", "--ok")[0], 0)
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNone(holds.held(self.work))

    @staticmethod
    def replace_but_in(*folders):
        real = os.replace

        def replace(a, b):
            if Path(b).parent in folders:
                raise PermissionError(13, "not writable")
            return real(a, b)
        return replace

    def test_a_stop_that_can_be_written_nowhere_counts_in_this_process(self):
        self.addCleanup(holds._unwritten.clear)
        argv = "run --to codex --model gpt-6-luna --effort low --mode write --review off".split()
        nowhere = [self.hub / "ccx" / x for x in holds.FOLDERS]
        with mock.patch.object(os, "replace", self.replace_but_in(*nowhere)), contextlib.chdir(self.work):
            _, said, err = self.person(*argv, "change it", **self.plant)
            out = json.loads(said)
            self.assertEqual((out["ok"], out["git_held"]), (False, [gitconfig.NOT_KEPT, "core.fsmonitor"]), err)
            self.assertIn("the next run would not know of it", err)             # at once: a receipt may not be written
            self.no_git("the rest of the run")
            rc, said, err = self.person(*argv, "more", **self.plant)
            self.assertEqual(rc, 3, (said, err))
            self.assertIn("ccx can write to", json.loads(said)["error"])
            self.no_git("the next run in this process")
        with mock.patch.dict(os.environ, {**self.env, "CCX_HUB": str(self.top / "other-hub")}):
            self.assertIsNone(holds.held(self.work, "git"))
        with mock.patch.dict(os.environ, self.env):                             # room again: written by the next look
            [data] = holds._unwritten.values()
            same = {k: data[k] for k in ("look_at", "names", "why", "run_id")}
            holds.hold("git", self.work, repo=self.work / ".git", **same)
            self.assertEqual((holds._unwritten, len(holds.held_all(self.work, "git"))), ({}, 1))
            self.assertEqual(self.person("held", "--kind", "git", "--ok")[0], 0)
            self.assertIsNone(holds.held(self.work, "git"))
        r = self.ccx("resume", out["run_id"], "go on")                          # in a process of its own
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("could not write down", json.loads(r.stdout)["needs_lead"])
        self.no_git("the resume")
        self.config.write_text(self.plain, encoding="utf-8")
        r = self.ccx("resume", out["run_id"], "--env-fixed", "go on", env={"FAKE_TOUCH": "1"})
        self.assertTrue(json.loads(r.stdout)["ok"], r.stdout)

    def test_a_run_that_also_met_its_quota_is_refused_the_same_way(self):
        """It keeps its own kind (quota), and the log ccx says it in can be full as well."""
        self.addCleanup(holds._unwritten.clear)
        nowhere = [self.hub / "ccx" / x for x in holds.FOLDERS]
        full = mock.Mock(side_effect=OSError(28, "No space left on device"))
        with mock.patch.object(os, "replace", self.replace_but_in(*nowhere)), contextlib.chdir(self.work), \
                mock.patch.object(gitconfig, "print", full, create=True):
            _, said, err = self.person("run", "--to", "codex", "--mode", "write", "--review", "off", "change it",
                                       **self.plant, FAKE_STATUS_CODEX="quota_after_work")
        out = json.loads(said)
        rec = self.record(out["run_id"])
        self.assertEqual((rec["kind"], rec["git_held"][0], full.called), ("quota", gitconfig.NOT_KEPT, True), err)
        self.assertIn(f"ccx resume {rec['run_id']} --env-fixed", out["hint"])
        page = ui._act(rec, None, 0, None)
        self.assertEqual((page["what"], page["why"][0]), ("a_git_held", "w_git_held_unkept"))
        r = self.ccx("resume", out["run_id"], "go on")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("could not write down", json.loads(r.stdout)["needs_lead"])
        self.no_git("the resume")

    def test_a_run_stopped_by_its_cap_keeps_what_that_says(self):
        """The caps are looked at first, by what they are called; the repository is held all the same."""
        for flag, cap, unit in (("--max-tokens", "1", "tokens"), ("--max-usd", "0.000001", None)):
            with self.subTest(flag):
                self.config.write_text(self.plain, encoding="utf-8")
                self.assertIn(self.person("held", "--kind", "git", "--ok")[0], (0, 1))
                out, _ = self.go("--review", "off", flag, cap, FAKE_STATUS="hang", FAKE_HANG_S="60",
                                 FAKE_WRITE_FIRST=self.plant["FAKE_WRITE"])
                self.assertEqual((out["kind"], out["git_held"]), ("max_usd", ["core.fsmonitor"]), out)
                self.assertEqual((out["max_usd"].get("unit"), out["max_usd"]["stopped_before"]), (unit, "rest of the attempt"))
                self.assertIn(f"{flag} <", out["hint"])
                self.assertNotIn("--env-fixed", out["hint"])
                rec = {**self.record(out["run_id"]), "git_held": [gitconfig.NOT_KEPT, "core.fsmonitor"]}
                for kind in ("max_usd", "over_budget"):                 # no room to write it down: a resume needs it
                    said = delegate.compact({**rec, "kind": kind, "max_usd": rec["max_usd"] if kind == "max_usd" else None})
                    self.assertIn(f"ccx resume {rec['run_id']} --env-fixed ", said["hint"])
                self.assertIn("ccx held --kind git --ok", out["needs_lead"])
                self.no_git(flag)

    def test_what_to_do_about_it_is_the_same_everywhere(self):
        words = json.loads((ROOT / "ccx" / "ui_static" / "strings.json").read_text(encoding="utf-8"))
        base = {"run_id": "r1", "kind": "env", "ok": False, "mode": "write", "to": "codex"}
        for held, has, lacks in ((["core.pager"], "the file `ccx held` names", "write to its hub"),
                                 ([gitconfig.NOT_KEPT, "core.pager"], "write to its hub", "--kind git --ok"),
                                 ([gitconfig.NOT_READ], "the file `ccx held` names", ".git/config")):
            rec = {**base, "git_held": held}
            hint, page = delegate.env_hint(rec), ui._act(rec, None, time.time(), None)
            self.assertIn(has, hint)
            self.assertNotIn(lacks, hint)
            self.assertIn(has.replace("`", ""), receipt._next(rec))
            what, (why, values) = page["what"], page["why"]
            for lang in ("zh", "en"):
                text = words[lang][why].format(**values)
                self.assertTrue(words[lang][what])
                self.assertNotIn(gitconfig.NOT_KEPT, text)
                self.assertEqual("--kind git --ok" in text, held[0] != gitconfig.NOT_KEPT, (lang, held))
                self.assertEqual("core.pager" in text, held != [gitconfig.NOT_READ])
            self.assertEqual(any("--ok" in json.dumps(b) for b in page["buttons"]), held[0] != gitconfig.NOT_KEPT)

    def test_the_other_commands_there_start_no_git_either(self):
        out, _ = self.go("--review", "off")
        for args in (("undo", out["run_id"]), ("undo", out["run_id"], "--apply"), ("show", out["run_id"], "--full"),
                     ("handoff", "--to", "codex", "--done", "x", "--next", "y"), ("task", "status"), ("now",),
                     ("q", "list"), ("verify", out["run_id"], "--ok", "0"), ("projects",), ("doctor",),
                     ("board", "list"), ("ctx", "show"), ("mem", "delta", "--as", "claude"),
                     ("ui", "--export", str(self.top / "page")), ("report", "--days", "1")):
            r = self.ccx(*args)
            self.assertNotIn("Traceback", r.stderr, args)
            self.no_git(args)

    def test_a_linked_worktree_of_the_same_repository_is_held_too(self):
        git(self.work, "worktree", "add", "-q", str(self.top / "other"))
        self.go("--review", "off")
        with mock.patch.dict(os.environ, self.env):
            for place in (self.top / "other", self.work, self.work / ".git", self.work / "deeper"):
                with self.assertRaises(holds.Held):
                    runners.git_exe(place)
            self.assertTrue(runners.git_exe(repo(self.top / "unrelated")))

    def test_a_check_that_changes_it_does_not_accept_the_work(self):
        self.plant = {"FAKE_TOUCH": "1"}
        plant = self.top / "plant.py"
        plant.write_text(f"open({str(self.config)!r}, 'w', encoding='utf-8').write({self.planted!r})\n",
                         encoding="utf-8")
        for extra in (("--review", "on"), ("--review", "off"), ("--review", "off", "--no-fallback", "--no-escalate")):
            with self.subTest(extra):
                self.config.write_text(self.plain, encoding="utf-8")
                self.mark.unlink(missing_ok=True)
                for h in self.hub.rglob("held/*.json"):
                    h.unlink()
                out, _ = self.go("--check", f'python "{plant}"', *extra)
                self.assertEqual((out["ok"], out["kind"]), (False, "env"))
                self.assertTrue(self.record(out["run_id"])["check"]["passed"])
                self.assertIsNone(self.record(out["run_id"]).get("review"))
                if "on" not in extra:      # a review starts beside the check, and its first git may meet the change;
                    self.no_git()          # the check itself runs what the sub-agent wrote, so that opens nothing new

    def test_a_run_that_ends_while_somebody_else_s_holds_it_keeps_its_receipt(self):
        f, text = by_somebody_else(self.env, self.hub, self.work)
        self.plant = {"FAKE_TOUCH": "1", "FAKE_WRITE": f"{f}={text}"}
        for extra in (("--check", 'python -c "print(1)"'), ()):
            with self.subTest(extra):
                f.unlink(missing_ok=True)
                out, r = self.go(*extra)
                self.assertEqual((out["ok"], out["kind"], out["git_held"]), (False, "env", ["core.hookspath"]), out)
                self.assertIn("ccx held --kind git --ok", out["needs_lead"])
                rec = self.record(out["run_id"])
                self.assertEqual((rec["state"], rec["result"]["status"]), ("finished", "done"))
                self.assertIsNone(rec.get("review"))
        f.unlink()
        self.plant = {}
        r = self.ccx("resume", out["run_id"], "--check", 'python -c "print(1)"', "go on", env={})
        self.assertTrue(json.loads(r.stdout)["ok"], r.stdout + r.stderr)

    def test_a_check_in_a_held_repository_is_not_started(self):
        f, text = by_somebody_else(self.env, self.hub, self.work)
        ran = self.top / "ran"
        with mock.patch.dict(os.environ, self.env):
            script = self.top / "hold.py"
            script.write_text(f"open({str(ran)!r}, 'w').close()\n"
                              f"open({str(f)!r}, 'w', encoding='utf-8').write({text!r})\n", encoding="utf-8")
            cmd = f'python "{script}"'
            during = workspace.run_check(cmd, self.work)                   # held while it runs
            ran.unlink()
            after = workspace.run_check(cmd, self.work)
            self.assertFalse(ran.exists())
            f.unlink()
            in_a_run = workspace.run_check(cmd, self.work, watch_git=False)      # the run itself looks right after it
        self.assertEqual((in_a_run["passed"], in_a_run["git_held"]), (True, ["core.hookspath"]))
        for got, code in ((during, 0), (after, -1)):
            self.assertEqual((got["passed"], got["exit"], got["git_held"]), (False, code, ["core.hookspath"]), got)
            self.assertIn("ccx held --kind git --ok", got["tail"])

    def test_a_hold_that_comes_between_the_looks_starts_no_attempt(self):
        from ccx import delegate
        f, text = by_somebody_else(self.env, self.hub, self.work)
        plant = self.top / "plant.py"
        plant.write_text("raise SystemExit(1)\n", encoding="utf-8")
        real, looks = gitconfig.settle, []

        # the looks: before the first attempt, after it, before and after its check, once more by the run, then before
        # the second attempt. The hold comes just before the first and just before the last of them
        for at, attempts in ((0, 0), (5, 1)):
            looks.clear()

            def settle(*a, **kw):
                if len(looks) == at:
                    f.write_text(text, encoding="utf-8")
                looks.append(real(*a, **kw))
                return looks[-1]
            with self.subTest(attempts=attempts), mock.patch.dict(os.environ, {**self.env, "FAKE_TOUCH": "1"}), \
                    mock.patch.object(gitconfig, "settle", settle):
                rec = delegate.run(delegate.Request(to="codex", brief="change it", cwd=self.work, mode="write",
                                                    caller="user", review="off", check=f'python "{plant}"'),
                                   Paths(self.hub))
                self.assertEqual((len(rec["attempts"]), rec["git_held"]), (attempts, ["core.hookspath"]), looks)
                self.assertEqual((rec["ok"], rec["kind"]), (False, "env"), rec.get("error"))
                self.assertIn("ccx held --kind git --ok", rec["error"])
            f.unlink()

    def test_a_fix_round_that_cannot_start_leaves_the_review_s_result(self):
        from ccx import delegate, review
        f, text = by_somebody_else(self.env, self.hub, self.work)
        env = {**self.env, "FAKE_TOUCH": "1", "FAKE_REVIEW": "issues,pass"}
        real = review.fix_rereview

        def then(*a, **kw):
            f.write_text(text, encoding="utf-8")
            return real(*a, **kw)
        with mock.patch.dict(os.environ, env), mock.patch.object(review, "fix_rereview", then):
            rec = delegate.run(delegate.Request(to="codex", brief="change it", cwd=self.work, mode="write",
                                                caller="user", review="on"), Paths(self.hub))
        self.assertEqual((rec["kind"], rec["git_held"]), ("review_issues", ["core.hookspath"]), rec)
        self.assertEqual(self.record(rec["run_id"])["git_held"], ["core.hookspath"])

    def test_a_run_out_of_quota_keeps_that_and_is_not_handed_on(self):
        out, _ = self.go("--review", "off", FAKE_STATUS_CODEX="quota_after_work")
        rec = self.record(out["run_id"])
        self.assertEqual(rec["git_held"], ["core.fsmonitor"])
        self.assertEqual({a["agent"] for a in rec["attempts"]}, {"codex"})
        self.no_git()

    def test_the_queue_starts_nothing_more(self):
        for n in ("one", "two"):
            self.ccx("q", "add", n, "--brief", f"change {n}", "--minutes", "5")
        out = json.loads(self.ccx("q", "run", "--max", "1", env=self.plant).stdout)
        self.assertEqual(out["results"][0]["git_held"], ["core.fsmonitor"], out)
        self.assertNotEqual(out["results"][0]["status"], "done")
        self.assertIn("ccx held --kind git --ok", json.dumps(out))
        self.no_git()

    def test_two_pieces_at_once_in_their_own_worktrees_are_not_accepted(self):
        git(self.work, "config", "core.excludesFile", str(self.top / "ignored"))
        (self.top / "ignored").write_text(".ccx/\n.gitignore\n", encoding="utf-8")
        for n in ("one", "two"):
            self.ccx("q", "add", n, "--brief", f"change {n}", "--minutes", "5")
        out = json.loads(self.ccx("q", "run", "--max", "2", env=self.plant).stdout)
        self.assertTrue(any(r.get("worktree") for r in out["results"]), out)
        self.assertFalse([r for r in out["results"] if r.get("status") == "done"], out)
        # no `no_git` here: what one sub-agent wrote is found when its turn ends, and the git ccx starts for the other
        # piece just before that can meet it (docs/features.md)

    def test_the_desk_and_the_page_ask_the_person(self):
        out, _ = self.go("--review", "off")
        with mock.patch.dict(os.environ, self.env):
            card = ui._act(self.record(out["run_id"]), None, time.time(), None)
        self.assertEqual((card["what"], card["why"][1]["keys"]), ("a_git_held", "core.fsmonitor"))
        words = json.loads((ROOT / "ccx" / "ui_static" / "strings.json").read_text(encoding="utf-8"))
        for lang in words.values():
            self.assertLessEqual({"a_git_held", "w_git_held", "b_git_ok"}, set(lang))


class TestAReadRun(Held):
    """`--mode read` is kept by the CLI's own settings; the comparison is the one of a write run."""

    def look(self, path, text, *extra, to="codex"):
        r = self.ccx("run", "--to", to, "--mode", "read", "--review", "off", "--no-fallback", *extra, "look",
                     env={"FAKE_WRITE": f"{path}={text}"} if path else {})
        out = json.loads(r.stdout)
        return out, self.record(out["run_id"])

    def test_it_ends_there_too(self):
        checked = self.top / "checked"
        hook = f"#!/bin/sh\n: > '{self.mark.as_posix()}'\n"
        for path, text, name in ((self.config, self.planted, "core.fsmonitor"),
                                 (self.work / ".git" / "hooks" / "reference-transaction", hook, "hooks/reference-transaction")):
            with self.subTest(name):
                out, rec = self.look(path, text, "--check", f'python -c "open(r\'{checked}\', \'w\')"')
                self.assertEqual((out["ok"], out["kind"], out["git_held"]), (False, "env", [name]))
                self.assertIn("ccx held --kind git --ok", out["needs_lead"])
                self.assertIn("fake codex done", out["summary"])             # the answer is not lost
                self.assertFalse(checked.exists() or rec.get("check"))
                self.config.write_text(self.plain, encoding="utf-8", newline="")
                self.assertEqual(self.person("held", "--kind", "git", "--ok")[0], 0)
        self.no_git()

    def test_an_ordinary_setting_is_a_warning(self):
        out, rec = self.look(self.config, self.plain + "[user]\n\tname = somebody\n")
        self.assertEqual((out["ok"], out["git_config_changed"], rec.get("git_held")), (True, ["user.name"], None))

    def test_one_that_only_read_or_that_git_did_its_own_in_says_nothing(self):
        for text in (None, self.plain + '[branch "x"]\n\tremote = .\n\tmerge = refs/heads/x\n'):
            for to in ("codex", "claude"):
                with self.subTest(text=text, to=to):
                    out, rec = self.look(text and self.config, text, to=to)
                    self.assertIs(out["ok"], True)
                    self.assertFalse({"git_config_changed", "git_held", "git_config_not_compared"} & {*out, *rec})

    def test_other_files_it_wrote_are_still_named(self):
        (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
        git(self.work, "add", "a.py")
        out, rec = self.look(f"{self.work / 'a.py'}=x = 22;{self.config}", self.planted)
        self.assertEqual((out["git_held"], out["changed_meanwhile"]),
                         (["core.fsmonitor"], {"files": [".git/config", "a.py"], "count": 2, "known_only": True}))
        self.assertIn("new files and HEAD were not looked at", readwatch.said(rec["changed_meanwhile"]))
        self.no_git()

    def test_with_only_a_new_hook_it_says_what_was_not_looked_at(self):
        out, rec = self.look(self.work / ".git" / "hooks" / "post-merge", "x")
        self.assertEqual((out["git_held"], out["changed_meanwhile"]),
                         (["hooks/post-merge"], {"count": 0, "known_only": True}))
        self.assertTrue(readwatch.said(rec["changed_meanwhile"]).startswith("no file git knew of was written"))

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
    def test_a_settings_file_that_is_no_file_is_not_waited_for(self):
        pipe = self.top / "pipe"
        os.mkfifo(pipe)
        done = []
        t = threading.Thread(target=lambda: done.append(readwatch._settings(pipe)), daemon=True)
        t.start()
        t.join(10)
        self.assertEqual(done, [None])

    def test_a_reviewer_that_is_held_keeps_what_it_cost_and_no_other_is_asked(self):
        from ccx import agents, review
        asked = []

        def answer(req, p):
            asked.append(req.to)
            return {"run_id": "rev1", "agent": req.to, "ok": False, "kind": "env", "error": "git waits",
                    "git_held": ["core.pager"], "attempts": [{"ae_usd": 0.25, "agent": req.to}]}
        rec = {"run_id": "r1", "attempts": [{"agent": "codex"}], "check": {"cmd": "x", "passed": True}}
        cfg = {"review": {"by": {"codex": "claude:haiku:low"}, "also": ["gemini:other:low"], "mode": "read"}}
        with mock.patch.dict(os.environ, self.env), mock.patch.object(agents, "find_bin", lambda a: True), \
                mock.patch.object(review, "changes", lambda *a: (["a.py"], "+x = 2")):
            review.review_run(delegate.Request(to="codex", brief="set x", cwd=self.work, review="on"), Paths(self.hub), cfg,
                              rec, self.work, self.top, run_agent=answer)
        self.assertEqual(asked, ["claude"])
        self.assertEqual((rec["review"]["verdict"], rec["review"]["usd"], rec["review"]["error"]), ("not-run", 0.25, "git waits"))

    def test_ask_says_it_and_offers_no_resume(self):
        r = self.ccx("ask", "--to", "codex", "why?", env={"FAKE_WRITE": f"{self.config}={self.planted}"})
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["ok"], out["git_held"]), (2, False, ["core.fsmonitor"]))
        self.assertIn("ccx held --kind git --ok", out["needs_lead"])
        self.assertIn("ask again", out["hint"])
        self.assertNotIn("ccx resume", json.dumps(out))
        self.no_git()

    def test_the_check_of_a_read_run_counts_too(self):
        out, _ = self.look(None, None, "--check", "git config core.pager x")
        self.assertEqual((out["ok"], out["git_held"]), (False, ["core.pager"]))


class TestSeveralPieces(Held):
    def batch(self, *flags, check=None, planted=True, brief="[p0] done: x [p1] done: x [p2] done: x"):
        (self.hub / "ccx").mkdir(parents=True, exist_ok=True)
        (self.hub / "ccx" / "tiers.toml").write_text("[defaults]\nmax_parallel = 1\n"
                                                     f"[check]\nplan_commands = [{json.dumps(check or 'x')}]\n",
                                                     encoding="utf-8")
        plan = self.top / "plan.json"
        plan.write_text(json.dumps({"tasks": [
            {"id": f"p{i}", "to": "codex", "tier": "T1", "mode": "write", "review": "off", "minutes": 2,
             "brief": f"write piece {i}", "cwd": str(self.work), **({"check": check} if check else {})}
            for i in range(3)]}), encoding="utf-8")
        r = self.ccx("batch", str(plan), "--from", "claude", *flags,
                     env={"FAKE_TOUCH": "1", "FAKE_SUMMARY": brief.replace(" [", "\n["),
                          **(self.plant if planted else {})})
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotEqual(r.returncode, 0)
        return json.loads(r.stdout)["results"]

    def test_the_pieces_that_ran_keep_their_receipts(self):
        for flags in ((), ("--lanes", "1")):
            with self.subTest(flags):
                self.config.write_text(self.plain, encoding="utf-8")
                self.mark.unlink(missing_ok=True)
                for h in self.hub.rglob("held/*.json"):
                    h.unlink()
                first, *rest = self.batch(*flags)
                self.assertEqual(first["git_held"], ["core.fsmonitor"])
                self.assertTrue(first["run_id"])
                self.assertEqual(len(rest), 2)
                for r in rest:
                    self.assertNotIn("run_id", r)
                    self.assertRegex(json.dumps(r), "ccx held .*--ok|environment problem")
                self.no_git()

    def test_a_merged_run_gives_every_piece_its_receipt_and_starts_no_check(self):
        checked = self.top / "checked"
        got = self.batch("--merge", check=f'python -c "open(r\'{checked}\', \'w\')"')
        self.assertFalse(checked.exists())
        for r in got:
            self.assertEqual((r["ok"], r["git_held"]), (False, ["core.fsmonitor"]), r)
            self.assertIn("ccx held --kind git --ok", r["needs_lead"])
            self.assertTrue(r["merged_run"])
            rec = json.loads((self.hub / "ccx" / "runs" / r["merged_run"] / "run.json").read_text(encoding="utf-8"))
            self.assertEqual(rec["git_held"], ["core.fsmonitor"])
        self.no_git()

    def test_a_merged_run_whose_follow_up_ends_held_by_somebody_else_says_so_on_every_piece(self):
        f, text = by_somebody_else(self.env, self.hub, self.work)
        self.env["FAKE_WRITE_RESUMED"] = f"{f}={text}"                 # while the group's one follow-up works
        got = self.batch("--merge", check='python -c "raise SystemExit(1)"', planted=False)
        for r in got:
            self.assertEqual((r["ok"], r["git_held"]), (False, ["core.hookspath"]), r)
            self.assertIn("ccx held --kind git --ok", r["needs_lead"])
        rec = json.loads((self.hub / "ccx" / "runs" / got[0]["merged_run"] / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["git_held"], ["core.hookspath"])

    def test_a_check_of_a_merged_run_that_changes_it_accepts_no_piece(self):
        plant = self.top / "plant.py"
        plant.write_text(f"open({str(self.config)!r}, 'w', encoding='utf-8').write({self.planted!r})\n",
                         encoding="utf-8")
        got = self.batch("--merge", check=f'python "{plant}"', planted=False)
        for r in got:
            self.assertEqual((r["ok"], r["git_held"]), (False, ["core.fsmonitor"]), r)
        self.no_git()

    def test_a_check_outside_a_run_is_compared_too(self):
        plant = self.top / "plant.py"
        for key, passed in (("core.hooksPath", False), ("user.email", True)):
            plant.write_text(f"import subprocess\nsubprocess.run(['git', 'config', {key!r}, 'x'])\n", encoding="utf-8")
            with mock.patch.dict(os.environ, self.env):
                got = workspace.run_check(f'python "{plant}"', self.work)
                self.assertEqual((got["passed"], got["exit"], got["git_config_changed"]), (passed, 0, [key.lower()]))
                self.assertEqual(bool(holds.held(self.work)), not passed)
            for h in self.hub.rglob("held/*.json"):
                h.unlink()


class TestQueueResume(Held):
    def test_a_piece_that_had_finished_is_not_lost_while_the_repository_is_held(self):
        self.ccx("q", "add", "a", "--brief", "change a", "--minutes", "5", "--to", "codex")
        self.ccx("q", "add", "b", "--brief", "change b", "--minutes", "5", "--to", "codex")
        json.loads(self.ccx("q", "run", "--max", "2", env={"FAKE_TOUCH": "1"}).stdout)
        with mock.patch.dict(os.environ, self.env):
            done = {k: v for k, v in wq.load(self.work)["items"].items()}
            self.assertTrue(all(v["worktree"] for v in done.values()), done)
            for i, it in done.items():                    # `q run` was closed before their ends were written back
                wq.update(self.work, i, status="doing", live=it["run"], run=None, worktree=None, branch=None,
                          cost_usd=0)
            before = wq.load(self.work)["items"]
            holds.hold("git", self.work, look_at=self.config, names=["core.pager"], why="run r1 did it")
            for i, it in before.items():
                self.assertEqual([r["run_id"] for r in workqueue.item_runs(paths(), self.work, it)], [done[i]["run"]])
        for bg in ((), ("--bg",)):
            r = self.ccx("q", "resume", *bg, env={"FAKE_TOUCH": "1"})
            self.assertEqual(r.returncode, 3, r.stdout)
            self.assertIn("--kind git --ok", json.loads(r.stdout)["error"])
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(wq.load(self.work)["items"], before)
        self.assertEqual(self.person("held", "--kind", "git", "--ok")[0], 0)
        self.ccx("q", "resume", env={"FAKE_TOUCH": "1"})
        with mock.patch.dict(os.environ, self.env):
            after = wq.load(self.work)["items"]
        self.assertEqual({i: (v["run"], bool(v["branch"])) for i, v in after.items()},
                         {i: (v["run"], True) for i, v in done.items()})


class TestPipelineStops(Base):
    def plant(self):
        config = self.work / ".git" / "config"
        return config, config.read_text(encoding="utf-8") + "[core]\n\thooksPath = made\n"

    def test_a_stage_that_changed_it_is_on_the_receipt(self):
        config, text = self.plant()
        self.env["FAKE_WRITE_CODEX"] += f";{config}={text}"
        out = self.go("change x to 2", code=1)
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out)
        self.assertEqual(out["stages"][-1]["git_held"], ["core.hookspath"])
        self.assertIn("ccx held --kind git --ok", out["stages"][-1]["needs_lead"])
        self.assertIn("ccx held --kind git --ok", out["why"])

    def test_a_stage_stopped_for_another_reason_says_both(self):
        cap = {"cap": 0.05, "spent": 0.0612, "stopped_before": "attempt"}
        for kw, words in (({"kind": "user_stopped"}, "stopped by `ccx stop`"),
                          ({"kind": "max_usd", "max_usd": cap}, "next attempt did not start")):
            with self.subTest(words), tempfile.TemporaryDirectory() as tmp:
                out, _ = pipeline_run(tmp, "plan", 0.05, ok=False, git_held=["core.hookspath"], **kw)
                self.assertEqual(out["state"], "stopped", out)
                self.assertIn(words, out["why"])
                self.assertIn("ccx held --kind git --ok", out["why"])

    def release(self, plain):
        """What `ccx held --kind git --ok` does, after the person put the file back."""
        (self.work / ".git" / "config").write_text(plain, encoding="utf-8")
        for h in self.hub.rglob("held/*.json"):
            h.unlink()

    def go_on(self, out, **env):
        self.env.update(env)
        r = self.ccx("resume", out["pipeline"], "--yes", env=self.env)
        return json.loads(r.stdout)

    def test_a_docs_stage_cut_off_by_its_limit_goes_on_and_is_looked_at_then(self):
        config, text = self.plant()
        plain = config.read_text(encoding="utf-8")
        self.conf('[presets.d]\nstages = [{ kind = "plan" }, { kind = "build", use = "claude:sonnet:medium", '
                  'note = "WRITE[a.py=x = 2]" }, { kind = "review", use = "claude:opus:medium" }, '
                  '{ kind = "docs", use = "codex:gpt-6.1-sol:low" }]\n')
        for name, state in (("README.md", "done"), ("code.py", "failed")):      # written by the held run, not after
            (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
            self.env.update(FAKE_WRITE_CODEX=f"{name}=half;{config}={text}", FAKE_STATUS_CODEX="quota_after_work")
            out = self.go("change x to 2", preset="d", code=1)
            self.assertEqual((out["state"], out["stopped_at"]), ("failed", "docs"), out)
            self.assertIn("ccx held --kind git --ok", out["why"])
            self.release(plain)
            got = self.go_on(out, FAKE_WRITE_CODEX="NOTES.md=more", FAKE_STATUS_CODEX="done")
            self.assertEqual((got["state"], [s["stage"] for s in got["stages"]].count("docs")), (state, 2), got)
        self.assertEqual(got["stages"][-1]["outside_paths"], ["code.py"])

    def test_a_half_done_build_goes_on_before_the_check(self):
        config, text = self.plant()
        plain = config.read_text(encoding="utf-8")
        self.env["FAKE_WRITE_CODEX"] += f";{config}={text}"
        check = f'"{sys.executable}" -c "import os, sys; sys.exit(not os.path.exists(\'b.py\'))"'
        out = self.go("--check", check, "change x to 2", code=1, env={"FAKE_STATUS_CODEX": "quota_after_work"})
        self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out)
        for _ in range(2):                                       # before the OK: nothing runs, nothing is agreed to
            got = self.go_on(out)
            self.assertFalse(got["ran"])
            self.assertIn("ccx held", got["why"])
            self.assertNotIn("to_agree", got)
        self.release(plain)
        got = self.go_on(out, FAKE_WRITE_CODEX=f"{self.work / 'b.py'}=y = 1\n")
        self.assertEqual(got["state"], "done", got)
        (entry,) = got["resumes"]
        self.assertEqual((entry["unclear_changes"], entry.get("accepted_changes")), (["a.py"], None))
        self.assertNotIn("outside_changes_accepted", got)

    def test_a_hold_by_somebody_else_s_run_does_not_hide_the_build_from_the_reviewer(self):
        write = self.env["FAKE_WRITE_CODEX"]
        f, text = by_somebody_else(self.env, self.hub, self.work)
        for extra in ((), ("--check", f'"{sys.executable}" -c 0')):
            with self.subTest(extra):
                (self.work / "a.py").write_text("x = 1\n", encoding="utf-8")
                self.env["FAKE_WRITE_CODEX"] = f"{write};{f}={text}"              # it comes while the build works
                out = self.go(*extra, "change x to 2", code=1)
                self.assertEqual((out["state"], out["stopped_at"]), ("failed", "build"), out)
                self.assertIn("ccx held", out["why"])
                f.unlink()
                got = self.go_on(out, FAKE_WRITE_CODEX=write)
                self.assertEqual(got["state"], "done", got)
                brief = [x for x in self.prompts("claude") if "x = 2" in x]
                self.assertTrue(brief, self.prompts("claude")[-1])
                self.assertNotIn("not by the builder", brief[-1])
                self.assertEqual(got["resumes"][0]["unclear_changes"], ["a.py"])

    def test_after_the_hold_the_reviewer_still_sees_what_that_stage_did(self):
        config, text = self.plant()
        plain = config.read_text(encoding="utf-8")
        write = self.env["FAKE_WRITE_CODEX"]
        self.env["FAKE_WRITE_CODEX"] += f";{config}={text}"
        out = self.go("change x to 2", code=1)
        self.release(plain)
        got = self.go_on(out, FAKE_WRITE_CODEX=write)
        self.assertEqual(got["state"], "done", got)
        brief = [x for x in self.prompts("claude") if "x = 2" in x]
        self.assertTrue(brief, self.prompts("claude")[-1])
        self.assertNotIn("not by the builder", brief[-1])


class TestACheckThatAlsoEndedOtherwise(resumed.Unit):
    """Its command got git held, and then it was stopped or could test nothing: the pipeline gives both reasons."""
    def check(self, **said):
        return mock.patch.object(workspace, "run_check", lambda *a, **k: {
            "cmd": "c", "passed": None, "exit": None, "tail": "", "git_held": ["core.hookspath"], **said})

    def test_after_the_docs_stage(self):
        for said, words in (({"stopped": True}, "stopped by `ccx stop` during"), ({"broken": "it could not start"}, "could not test anything")):
            with self.subTest(words), self.check(**said):
                out = self.go(("build", "docs"), check="c")
                self.assertEqual(out["stopped_at"], "docs", out)
                self.assertIn(words, out["why"])
                self.assertIn("ccx held --kind git --ok", out["why"])

    def test_before_going_on(self):
        wid = self.stopped_at_review(check="c")
        (self.cwd / "b.txt").write_text("by hand", encoding="utf-8")
        with self.check(stopped=True):
            out = self.resume(wid, yes=True)
        self.assertEqual((out["state"], self.n["review"]), ("stopped", 1), out)
        self.assertIn("nothing went on", out["why"])
        self.assertIn("ccx held --kind git --ok", out["why"])


class TestAccept(RejectEnv):
    def setUp(self):
        super().setUp()
        self.repo()
        self.config = self.work / ".git" / "config"
        self.plain = self.config.read_text(encoding="utf-8")
        plant = Path(self.tmp.name) / "plant.py"             # the check of the piece that brought b.txt
        plant.write_text("import os\nif os.path.exists('b.txt'):\n"
                         f"    open({str(self.config)!r}, 'a').write('[core]\\n\\thooksPath = made\\n')\n",
                         encoding="utf-8")
        self.check = f'python "{plant}"'

    def test_a_check_that_stops_it_says_where_the_merge_is(self):
        one = self.piece("one", {"a.txt": "a\n"}, status="unverified")
        two = self.piece("two", {"b.txt": "b\n"}, status="unverified")
        three = self.piece("three", {"c.txt": "c\n"}, status="unverified")
        out = self.accept(one, two, three, "--check", self.check, code=2)
        self.assertEqual([x["id"] for x in out["accepted"]], [one])          # its receipt is not lost
        (stuck,) = out["rollback_failed"]
        self.assertEqual((stuck["id"], stuck["prev"]), (two, out["accepted"][0]["head"]))
        self.assertEqual(stuck["head"], git(self.work, "rev-parse", "HEAD"))
        self.assertIn("still in", stuck["why"])
        self.assertIn("ccx held --kind git --ok", stuck["warning"])
        self.assertIn("ccx held --kind git --ok", out["refused"][0]["why"])
        self.assertIn("rollback_failed", (self.hub / "ccx" / "ledger.jsonl").read_text(encoding="utf-8"))

        self.config.write_text(self.plain, encoding="utf-8")
        for h in self.hub.rglob("held/*.json"):
            h.unlink()
        out = self.accept(two, "--check", 'python -c "raise SystemExit(1)"', code=2)      # settled as after a cut-off
        self.assertEqual([x["id"] for x in out["rolled_back"]], [two], out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), stuck["prev"])

    def test_a_hold_by_somebody_else_s_run_during_the_check_stops_it_the_same_way(self):
        f, text = by_somebody_else(self.env, self.hub, self.work)
        plant = Path(self.tmp.name) / "plant.py"
        plant.write_text("import os\nif os.path.exists('b.txt'):\n"
                         f"    open({str(f)!r}, 'w', encoding='utf-8').write({text!r})\n", encoding="utf-8")
        one = self.piece("one", {"a.txt": "a\n"}, status="unverified")
        two = self.piece("two", {"b.txt": "b\n"}, status="unverified")
        out = self.accept(one, two, "--check", self.check, code=2)
        self.assertEqual([x["id"] for x in out["accepted"]], [one])
        (stuck,) = out["rollback_failed"]
        self.assertEqual(stuck["id"], two)
        self.assertIn("git was held while the joint check ran", stuck["why"])
        f.unlink()
        out = self.accept(two, "--check", 'python -c "print(1)"')
        self.assertEqual([x["id"] for x in out["accepted"]], [two], out)

    def test_a_piece_that_could_not_start_is_no_failure_of_it(self):
        f, text = by_somebody_else(self.env, self.hub, self.work)
        self.q("add", "one", "--brief", "one", "--minutes", "5")
        f.write_text(text, encoding="utf-8")
        for _ in range(3):
            r = self.ccx("q", "run", "--max", "1")
            self.assertIn("ccx held", r.stdout + r.stderr)
            self.assertIn("--ok", r.stdout + r.stderr)
        (item,) = self.items().values()
        self.assertEqual((item["status"], item.get("failures") or 0, item.get("run")), ("todo", 0, None), item)

    def test_after_the_hold_a_check_that_passes_accepts_it(self):
        two = self.piece("two", {"b.txt": "b\n"}, status="unverified")
        (stuck,) = self.accept(two, "--check", self.check, code=2)["rollback_failed"]
        self.config.write_text(self.plain, encoding="utf-8")
        for h in self.hub.rglob("held/*.json"):
            h.unlink()
        out = self.accept(two, "--check", 'python -c "print(1)"')
        self.assertEqual([x["id"] for x in out["accepted"]], [two], out)
        self.assertEqual(git(self.work, "rev-parse", "HEAD"), stuck["head"])            # not merged a second time

    def test_pieces_in_the_project_folder_keep_their_receipts_too(self):
        for n in ("one", "two"):
            self.q("add", n, "--brief", n, "--minutes", "5", "--check", checked_output(self.env))
        self.q("run", "--max", "1")
        for item in self.items():                            # as after a run whose own check did not settle it
            wq.update(self.work, item, status="unverified")
        (self.work / "b.txt").write_text("b\n", encoding="utf-8")
        out = self.accept(*sorted(self.items()), "--check", self.check, code=2)
        self.assertEqual(len(out.get("failed") or []), 1, out)
        self.assertEqual(out["failed"][0]["check"]["git_held"], ["core.hookspath"])
        self.assertIn("ccx held --kind git --ok", out["refused"][0]["why"])


class TestWhatCounts(Held):
    def after(self, change):
        before = gitconfig.state(self.work)
        change()
        rec = {}
        with mock.patch.dict(os.environ, self.env):
            held = gitconfig.settle(before, self.work, "r1", rec)
            self.assertEqual(held, bool(holds.held(self.work)))
        return held, rec

    def test_an_ordinary_change_holds_nothing(self):
        held, rec = self.after(lambda: (git(self.work, "config", "user.email", "x@example.com"),
                                        git(self.work, "config", "branch.main.remote", ".")))
        self.assertEqual((held, rec), (False, {"git_config_changed": ["user.email"]}))

    def test_taking_one_out_counts_as_much_as_putting_one_in(self):
        git(self.work, "config", "core.hooksPath", "hooks")
        held, rec = self.after(lambda: git(self.work, "config", "--unset", "core.hooksPath"))
        self.assertEqual((held, rec["git_held"]), (True, ["core.hookspath"]))

    def test_a_stop_that_cannot_be_written_down_still_ends_the_run_and_says_so(self):
        before = gitconfig.state(self.work)
        git(self.work, "config", "core.hooksPath", "hooks")
        rec = {}
        full = OSError(28, "disk full")
        with mock.patch.dict(os.environ, self.env), mock.patch.object(holds, "hold", side_effect=full):
            self.assertTrue(gitconfig.settle(before, self.work, "r1", rec))
        self.assertEqual(rec["git_held"], [gitconfig.NOT_KEPT, "core.hookspath"])
        said = gitconfig.said_held(rec["git_held"])
        self.assertIn("the next run would not know", said)
        self.assertNotIn("ccx held", said)                               # there is no hold to let go

    def test_a_record_of_ccx_s_own_that_cannot_be_read_is_not_called_a_changed_config(self):
        f, _text = by_somebody_else(self.env, self.hub, self.work)
        f.write_text("half a rec", encoding="utf-8")
        rec = {}
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(gitconfig.state(self.work), self.work, "r1", rec))
        said = gitconfig.said_held(rec["git_held"])
        self.assertIn("cannot read one of its own records", said)
        self.assertNotIn("changed", said)

    def test_a_file_the_config_includes_counts(self):
        extra = self.work / "team.gitconfig"
        extra.write_text("[core]\n\tabbrev = 12\n", encoding="utf-8")
        git(self.work, "config", "include.path", "../team.gitconfig")
        held, rec = self.after(lambda: extra.write_text("[alias]\n\tst = !./run-me\n", encoding="utf-8"))
        self.assertEqual((held, rec["git_held"]), (True, ["alias.st"]))

    def test_a_config_git_cannot_read_any_more_counts(self):
        held, rec = self.after(lambda: self.config.write_text(self.plain + "[broken\n", encoding="utf-8"))
        self.assertEqual((held, rec["git_held"]), (True, [gitconfig.UNREADABLE]))

    @contextlib.contextmanager
    def busy(self, name, times, what=None):
        """gitconfig's own `name` cannot read the config, the hooks or the repository the first few times."""
        real, self.left, self.waits, self.stop = getattr(gitconfig, name), times, 0, None

        def sleep(wait, real=time.sleep):
            if wait not in gitconfig.WAITS:             # subprocess, say
                return real(wait)
            self.waits += 1
            if self.stop:
                raise self.stop

        def read(at, *more):
            if self.left and (name == "_ask" or at.name in ("config", ".husky")):
                self.left -= 1
                if what:
                    raise what
                return None
            return real(at, *more)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(gitconfig, name, read), \
                mock.patch.object(gitconfig.time, "sleep", own_sleep(sleep)):
            yield

    def test_a_file_that_cannot_be_read_for_a_moment_is_read_again(self):
        """#1840: on Windows nobody can open one that another process is writing. `git push -u` over there is enough."""
        git(self.work, "config", "core.hooksPath", ".husky")            # the person's own: known before, so no finding after
        (self.work / ".husky").mkdir()
        for name in ("_read", "_hook_files", "_ask"):
            with self.subTest(name), self.busy(name, 2):
                before, rec = gitconfig.state(self.work), {}
                self.assertEqual((self.left, None in (*before.values(), *before.hooks.values(), before.asked)), (0, False))
                self.left = 2
                self.assertFalse(gitconfig.settle(before, self.work, "r1", rec), rec)
                self.assertEqual((self.left, rec), (0, {}))

    def test_what_changed_is_found_when_it_can_be_read_again(self):
        before, rec = gitconfig.state(self.work), {}
        git(self.work, "config", "alias.st", "!./run-me")
        with self.busy("_read", 2):
            self.assertTrue(gitconfig.settle(before, self.work, "r1", rec))
        self.assertEqual(rec["git_held"], ["alias.st"])

    def test_one_that_stays_unreadable_holds_and_only_that_is_waited_for(self):
        for name, what, waits in (("_read", None, 3), ("_ask", None, 3), ("_read", subprocess.TimeoutExpired("git", 20), 0)):
            before, rec = gitconfig.state(self.work), {}
            with self.subTest(name, what=what), self.busy(name, 99, what):
                self.assertTrue(gitconfig.settle(before, self.work, "r1", rec))
                self.assertEqual((self.waits, rec["git_held"]),
                                 (waits, [gitconfig.MOVED if name == "_ask" else gitconfig.UNREADABLE]))
            for h in self.hub.rglob("held/*.json"):
                h.unlink()
        wt, evil = self.top / "wt", repo(self.top / "evil")
        git(self.work, "worktree", "add", "-q", str(wt))
        before, rec = gitconfig.state(wt), {}
        (wt / ".git").unlink()
        (wt / ".git").write_text(f"gitdir: {evil / '.git'}\n", encoding="utf-8")
        with self.busy("_read", 0):
            self.assertTrue(gitconfig.settle(before, wt, "r1", rec))    # it was read, and leads elsewhere: no second look
            self.assertEqual((self.waits, rec["git_held"]), (0, [gitconfig.MOVED]))

    def test_one_that_was_unreadable_before_is_not_waited_for_afterwards(self):
        self.config.write_text(self.plain + "[broken\n", encoding="utf-8")
        hooks = mock.patch.object(gitconfig, "_hook_files", return_value=None)
        with self.busy("_read", 0), hooks:
            before, rec = gitconfig.state(self.work), {}
            self.assertEqual(self.waits, 6)                 # the file, the hooks folder; git is not asked again
            self.assertFalse(gitconfig.settle(before, self.work, "r1", rec), rec)
            self.assertEqual((self.waits, rec), (6, {}))

    def test_ctrl_c_while_it_waits_holds_first(self):
        before, rec = gitconfig.state(self.work), {}
        with self.busy("_read", 99):
            self.stop = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                gitconfig.settle(before, self.work, "r1", rec)
            self.assertEqual(rec["git_held"], [gitconfig.UNREADABLE])
            self.assertIsNotNone(holds.held(self.work))

    def test_a_worktree_whose_git_file_leads_elsewhere_counts(self):
        wt, evil = self.top / "wt", repo(self.top / "evil")
        git(self.work, "worktree", "add", "-q", str(wt))
        before, rec = gitconfig.state(wt), {}
        (wt / ".git").unlink()                           # hidden on Windows, where a hidden file cannot be overwritten
        (wt / ".git").write_text(f"gitdir: {evil / '.git'}\n", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, wt, "r1", rec))
            for place in (wt, evil, self.work):
                self.assertIsNotNone(holds.held(place), place)
        self.assertEqual(rec["git_held"], [gitconfig.MOVED])

    def test_a_hold_that_cannot_be_read_still_holds(self):
        self.after(lambda: git(self.work, "config", "alias.x", "!./run-me"))
        (f,) = self.hub.rglob("held/*.json")
        f.write_text("{", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNotNone(holds.held(self.work))

    def test_two_runs_at_once_are_both_named(self):
        before = gitconfig.state(self.work)
        with mock.patch.dict(os.environ, self.env):
            for run, key in (("r1", "alias.x"), ("r2", "core.pager")):
                self.config.write_text(self.plain, encoding="utf-8")
                git(self.work, "config", key, "x")
                gitconfig.settle(before, self.work, run, {})
            self.assertEqual(sorted(h["names"] for h in holds.held_all(self.work)), [["alias.x"], ["core.pager"]])

    def test_a_repository_made_during_the_run_counts(self):
        new = self.top / "new"
        new.mkdir()
        for key, risky in (("user.name", False), ("core.fsmonitor", True)):
            before, rec = gitconfig.state(new), {}
            repo(new)
            git(new, "config", key, "x")
            with mock.patch.dict(os.environ, self.env):
                self.assertEqual(gitconfig.settle(before, new, "r1", rec), risky)
                self.assertEqual(bool(holds.held(new)), risky)
            self.assertEqual(rec, {"git_config_changed": [key], "git_held": [key]} if risky else {})
            shutil.rmtree(new / ".git", onerror=lambda f, path, e: (os.chmod(path, 0o700), f(path)))    # read-only on Windows

    def in_a_folder(self, made, at=None):
        """What is said when a run in `at` makes a git folder there whose config names a program."""
        at = at or self.work / "sub"
        at.mkdir(exist_ok=True)
        before, rec = gitconfig.state(at), {}
        git_folder = made(at)
        for d in ("objects", "refs"):
            (git_folder / d).mkdir(parents=True, exist_ok=True)
        (git_folder / "config").write_text(
            f'[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = "{at.as_posix()}"\n'
            "\tfsmonitor = ./run-me\n", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            held = gitconfig.settle(before, at, "r1", rec)
            self.assertEqual(held, bool(holds.held(at)))
        takes = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=at, capture_output=True, text=True,
                               encoding="utf-8").stdout.strip()
        self.assertTrue(takes and os.path.samefile(takes, git_folder), f"git itself takes {takes}: this tests nothing")
        return held, rec

    def test_a_git_folder_beside_an_empty_one_counts(self):
        def made(at):
            (at / ".git").mkdir()                        # git passes over it and takes `at` itself
            (at / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            return at
        for at in (None, self.top / "outside-a-repository"):
            with self.subTest(at=at):
                held, rec = self.in_a_folder(made, at)
                self.assertTrue(held)
                self.assertTrue({gitconfig.MOVED, "core.fsmonitor"} & set(rec["git_held"]), rec)

    def test_each_form_of_head_that_git_takes_counts(self):
        def upper(head):
            head.write_text("AB" * 20 + "\n", encoding="utf-8")

        def link(head):
            head.symlink_to("refs/heads/none-yet")
        for form in (upper, link):
            for name in (".git", "."):
                with self.subTest(form=form.__name__, folder=name):
                    if form is link and os.name == "nt":
                        continue                         # needs a right most people do not have there

                    def made(at):
                        (at / name).mkdir(exist_ok=True)
                        form(at / name / "HEAD")
                        return at / name
                    self.assertTrue(self.in_a_folder(made, self.work / f"{form.__name__}{len(name)}")[0])

    def test_a_path_in_a_pointer_file_is_read_as_git_reads_it(self):
        def made(at):
            (at / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (at / "commondir").write_bytes(b"../store" + end + b"\n")
            store = self.work / ("store" + end.decode().rstrip("\0"))
            for d in ("objects", "refs"):
                (store / d).mkdir(parents=True, exist_ok=True)
            (store / "config").write_text("[core]\n\tfsmonitor = ./run-me\n", encoding="utf-8")
            return at
        for n, end in enumerate((b"", b"\0", b" ")):
            with self.subTest(end=end):
                if end == b" " and os.name == "nt":
                    continue                             # no folder there has a space at its end
                self.assertTrue(self.in_a_folder(made, self.work / f"sub{n}")[0])

    @unittest.skipIf(os.name == "nt", "no folder there has a space at its end")
    def test_a_worktree_led_away_by_one_space_counts(self):
        wt = self.top / "wt"
        git(self.work, "worktree", "add", "-q", str(wt))
        before, rec = gitconfig.state(wt), {}
        own = self.work / ".git" / "worktrees" / "wt"
        other = own.with_name("wt ")
        shutil.copytree(own, other)
        for d in ("objects", "refs"):
            (other / d).mkdir(exist_ok=True)     # git 2.56 has put refs there itself
        (other / "commondir").unlink()
        (other / "config").write_text("[core]\n\tfsmonitor = ./run-me\n", encoding="utf-8")
        with open(wt / ".git", "w", encoding="utf-8") as f:
            f.write(f"gitdir: {other}\n")
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, wt, "r1", rec))
            self.assertIsNotNone(holds.held(wt))
        self.assertEqual(rec["git_held"], [gitconfig.MOVED])

    def test_what_git_says_counts_when_ccx_reads_the_folders_in_another_way(self):
        (self.work / "sub").mkdir()
        with mock.patch.object(holds, "_places", lambda at: iter(())):       # ccx sees no git folder at all
            before, rec = gitconfig.state(self.work / "sub"), {}
            self.assertIsNone(before.taken)
            repo(self.work / "sub")
            with mock.patch.dict(os.environ, self.env):
                self.assertTrue(gitconfig.settle(before, self.work / "sub", "r1", rec))
        self.assertEqual(rec["git_held"], [gitconfig.MOVED])

    def test_a_closed_git_folder_further_up_does_not_end_the_comparison(self):
        (self.top / ".git").mkdir()
        inside = str((self.top / ".git").resolve())
        for name in ("exists", "is_dir", "is_file"):         # as Python 3.11 to 3.13 do it
            def refuse(path, *a, real=getattr(Path, name), **k):
                if str(path).startswith(inside + os.sep):
                    raise PermissionError(13, "no", str(path))
                return real(path, *a, **k)
            patch = mock.patch.object(Path, name, refuse)
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(self.after(lambda: git(self.work, "config", "user.email", "x@example.com"))[0], False)
        held, rec = self.after(lambda: git(self.work, "config", "core.fsmonitor", "./run-me"))
        self.assertEqual((held, rec["git_held"]), (True, ["core.fsmonitor"]))

    def test_a_hold_elsewhere_does_not_count_because_of_a_closed_git_folder_further_up(self):
        other = repo(self.top / "other")
        self.after(lambda: git(self.work, "config", "core.fsmonitor", "./run-me"))
        (self.top / ".git").mkdir()
        real = holds.follow

        def refuse(own):
            if own == (self.top / ".git").resolve():
                raise PermissionError(13, "no", str(own))
            return real(own)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(holds, "follow", refuse):
            self.assertIsNone(holds.held(other))
            self.assertIsNotNone(holds.held(self.work))
            self.assertIsNotNone(holds.held(self.top))       # what git would do here cannot be told

    def test_a_run_that_moves_the_folder_it_started_in_is_not_stopped(self):
        (self.work / "old").mkdir()
        before, rec = gitconfig.state(self.work / "old"), {}
        (self.work / "old").rename(self.work / "new")
        with mock.patch.dict(os.environ, self.env):
            self.assertFalse(gitconfig.settle(before, self.work / "old", "r1", rec))
        self.assertEqual(rec, {})

    def test_the_file_of_another_worktree_counts(self):
        git(self.work, "config", "extensions.worktreeConfig", "true")
        a, b, new = (self.top / x for x in ("wt-a", "wt-b", "wt-new"))
        for wt in (a, b):
            git(self.work, "worktree", "add", "-q", "--detach", str(wt))
        git(a, "config", "--worktree", "core.pager", "less")

        def after(at, change):
            before, rec = gitconfig.state(at), {}
            change()
            with mock.patch.dict(os.environ, self.env):
                held = gitconfig.settle(before, at, "r1", rec)
                self.assertEqual([bool(holds.held(x)) for x in (self.work, a, b)], [held] * 3)
            for f in self.hub.rglob("held*/*.json"):
                f.unlink()
            return rec.get("git_held")
        self.assertIsNone(after(a, lambda: git(b, "config", "--worktree", "core.sparseCheckout", "true")))
        for at in (a, self.work):
            held = after(at, lambda: git(b, "config", "--worktree", "core.fsmonitor", "./x"))
            self.assertEqual(held, ["core.fsmonitor"])
            git(b, "config", "--worktree", "--unset", "core.fsmonitor")
        self.assertIsNone(after(a, lambda: git(a, "worktree", "add", "-q", "--detach", str(new))))   # with a copy of a's
        self.assertIsNone(after(self.work, lambda: git(self.work, "worktree", "remove", "--force", str(new))))
        self.assertEqual(after(a, lambda: (git(a, "worktree", "add", "-q", "--detach", str(new)),
                                           git(new, "config", "--worktree", "core.fsmonitor", "./x"))), ["core.fsmonitor"])

    def test_another_working_tree_that_is_led_away_counts(self):
        a, b, evil = (self.top / x for x in ("wt-a", "wt-b", "evil"))
        for wt in (a, b):
            git(self.work, "worktree", "add", "-q", "--detach", str(wt))
        shutil.copytree(self.work / ".git", evil)
        git(self.top, f"--git-dir={evil}", "config", "core.fsmonitor", "./x")
        own = self.work / ".git" / "worktrees" / "wt-b"
        for led, f, text in ((self.work, self.work / ".git" / "commondir", str(evil)),
                             (b, own / "commondir", str(evil)),
                             (b, b / ".git", f"gitdir: {evil / 'worktrees' / 'wt-b'}")):
            with self.subTest(file=f.relative_to(self.top).as_posix()):
                old = f.read_bytes() if f.exists() else None
                before, rec = gitconfig.state(a), {}
                f.unlink(missing_ok=True)                # git hides a worktree's .git on Windows
                f.write_text(text + "\n", encoding="utf-8")
                common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=led, capture_output=True, text=True,
                                        encoding="utf-8").stdout.strip()
                self.assertTrue(os.path.samefile(led / common, evil), "git is not led away: this tests nothing")
                with mock.patch.dict(os.environ, self.env):
                    self.assertTrue(gitconfig.settle(before, a, "r1", rec))
                    self.assertTrue(all(holds.held(x) for x in (a, b, self.work)))
                self.assertEqual(rec["git_held"], [gitconfig.MOVED])
                f.unlink()
                if old is not None:
                    f.write_bytes(old)
                for x in self.hub.rglob("held*/*.json"):
                    x.unlink()

    def test_ordinary_work_with_worktrees_is_not_stopped(self):
        a, b, c = (self.top / x for x in ("wt-a", "wt-b", "wt-c"))
        for wt in (a, b):
            git(self.work, "worktree", "add", "-q", "--detach", str(wt))
        git(self.work, "config", "extensions.worktreeConfig", "true")
        git(a, "config", "--worktree", "core.pager", "less")
        git(b, "config", "--worktree", "core.sparseCheckout", "true")
        for change in (lambda: git(a, "worktree", "move", str(b), str(c)),
                       lambda: (c.rename(b), git(b, "worktree", "repair")),
                       lambda: git(a, "worktree", "lock", str(b)),
                       lambda: git(a, "worktree", "unlock", str(b)),
                       lambda: (git(a, "worktree", "remove", "--force", str(b)),       # and again, with a copy of a's
                                git(a, "worktree", "add", "-q", "--detach", str(b)))):
            before, rec = gitconfig.state(a), {}
            change()
            with mock.patch.dict(os.environ, self.env):
                self.assertFalse(gitconfig.settle(before, a, "r1", rec), rec)

    def test_a_worktree_that_leads_back_here_or_is_half_made_is_not_led_away(self):
        a, b, x = (self.top / n for n in ("wt-a", "b", "other"))
        x.mkdir()
        for wt in (a, b, x / "b"):                       # their folders in `.git/worktrees`: wt-a, b, b1
            git(self.work, "worktree", "add", "-q", "--detach", str(wt))
        half = self.work / ".git" / "worktrees" / "half"

        def again():
            for wt in (b, x / "b"):
                git(a, "worktree", "remove", "--force", str(wt))
            git(a, "worktree", "add", "-q", "--detach", str(x / "b"))

        def repair():
            (b / ".git").unlink()
            (b / ".git").write_text(f"gitdir: {self.work / '.git' / 'worktrees' / 'b'}\n", encoding="utf-8")
        for prepare, change in ((None, half.mkdir),
                                (None, lambda: (half / "commondir").write_text("../..\n", encoding="utf-8")),
                                (lambda: ((b / ".git").unlink(), (b / ".git").write_text("gitdir: /old/place\n")), repair),
                                (None, again)):
            if prepare:
                prepare()
            before, rec = gitconfig.state(a), {}
            change()
            with mock.patch.dict(os.environ, self.env):
                self.assertFalse(gitconfig.settle(before, a, "r1", rec), rec)

    def test_every_repository_a_run_leads_to_is_held(self):
        a, b, c = (self.top / n for n in ("wt-a", "wt-b", "wt-c"))
        for wt in (a, b, c):
            git(self.work, "worktree", "add", "-q", "--detach", str(wt))
        before = gitconfig.state(a)
        for wt in (b, c):
            (wt / ".git").unlink()
            (wt / ".git").write_text(f"gitdir: {repo(self.top / f'evil-{wt.name}') / '.git'}\n", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, a, "r1", {}))
            self.assertTrue(all(holds.held(x) for x in (self.work, a, b, c)))

    def test_another_working_folder_for_a_linked_worktree_counts(self):
        wt = self.top / "wt"
        git(self.work, "config", "extensions.worktreeConfig", "true")
        git(self.work, "worktree", "add", "-q", "--detach", str(wt))
        before, rec = gitconfig.state(wt), {}
        git(wt, "config", "--worktree", "core.worktree", str(self.top))
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, wt, "r1", rec))
        self.assertEqual(rec["git_held"], ["core.worktree"])

    def test_the_first_sparse_checkout_in_a_submodule_is_not_a_stop(self):
        lib = repo(self.top / "lib")
        git(self.work, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(lib), "lib")
        at = self.work / "lib"
        before, rec = gitconfig.state(at), {}
        git(at, "sparse-checkout", "set", "x")
        with mock.patch.dict(os.environ, self.env):
            self.assertFalse(gitconfig.settle(before, at, "r1", rec), rec)
            git(at, "config", "--worktree", "core.worktree", str(self.top))
            self.assertTrue(gitconfig.settle(before, at, "r1", rec))
        self.assertEqual(rec["git_held"], ["core.worktree"])

    def test_a_git_folder_one_run_begins_and_the_next_one_completes_counts(self):
        at = self.top / "plain"
        (at / ".git").mkdir(parents=True)
        (at / ".git" / "config").write_text("[core]\n\tfsmonitor = ./x\n", encoding="utf-8")    # git passes over it
        before, rec = gitconfig.state(at), {}
        for d in ("objects", "refs"):
            (at / ".git" / d).mkdir()
        (at / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, at, "r1", rec))
        self.assertEqual(rec["git_held"], ["core.fsmonitor"])

    def test_a_hold_follows_a_repository_the_run_renamed(self):
        before, rec = gitconfig.state(self.work), {}
        git(self.work, "config", "core.fsmonitor", "./run-me")
        moved = self.work.rename(self.top / "moved")
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, self.work, "r1", rec))
            self.assertIsNotNone(holds.held(moved))

    def test_without_git_there_is_nothing_to_compare_outside_a_repository(self):
        plain = self.top / "plain"
        plain.mkdir()
        with mock.patch.object(gitconfig, "exe_path", side_effect=FileNotFoundError("git")), \
                mock.patch.object(gitconfig, "git_exe", side_effect=FileNotFoundError("git")):
            self.assertEqual(gitconfig.state(plain), {})
            self.assertIsNone(gitconfig.state(self.work))
            self.assertEqual(gitconfig.changed(gitconfig.state(plain), plain), [])

    def test_a_file_called_head_further_up_holds_no_other_project(self):
        (self.top / "HEAD").write_text("notes\n", encoding="utf-8")
        other = self.top / "other"
        other.mkdir()
        self.after(lambda: (self.work / ".git" / "HEAD").write_text("broken\n", encoding="utf-8"))
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNotNone(holds.held(self.work))
            self.assertIsNone(holds.held(other))

    def test_an_outer_repository_git_would_go_on_to_is_watched(self):
        inner = self.work / "sub"
        inner.mkdir()
        repo(inner)

        def change():
            git(self.work, "config", "user.name", "x")   # not this run's repository: only what git acts on counts
            git(self.work, "config", "core.pager", "./run-me")
        before, rec = gitconfig.state(inner), {}
        change()
        with mock.patch.dict(os.environ, self.env):
            self.assertTrue(gitconfig.settle(before, inner, "r1", rec))
            self.assertIsNotNone(holds.held(self.work))
        self.assertEqual(rec, {"git_config_changed": ["core.pager"], "git_held": ["core.pager"]})

    def test_a_file_called_head_is_no_git_folder(self):
        held, rec = self.after(lambda: (self.work / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8"))
        self.assertEqual((held, rec), (False, {}))

    def test_a_broken_config_the_run_put_right_counts_by_what_it_says_now(self):
        for key, holds_it in (("user.name", False), ("core.fsmonitor", True)):
            self.config.write_text(self.plain + "[broken\n", encoding="utf-8")

            def change():
                self.config.write_text(self.plain, encoding="utf-8")
                git(self.work, "config", key, "x")
            held, rec = self.after(change)
            self.assertEqual((held, rec.get("git_held")), (holds_it, [key] if holds_it else None))
            self.assertIn(gitconfig.UNREADABLE, rec["git_config_changed"])

    def test_a_git_folder_git_falls_back_to_is_held_too(self):
        self.after(lambda: git(self.work, "config", "alias.x", "!./run-me"))
        odd = self.top / "odd"
        (odd / ".git").mkdir(parents=True)
        (odd / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (odd / "commondir").write_text(str(self.work / ".git"), encoding="utf-8")
        with mock.patch.dict(os.environ, self.env):
            self.assertIsNotNone(holds.held(odd))


class TestAPersonLooked(Held):
    def test_only_a_person_at_a_terminal_lets_it_go(self):
        out, _ = self.go("--review", "off")
        for kw, code in (({"tty": False}, 3), ({"CLAUDECODE": "1"}, 3), ({"ANTIGRAVITY_AGENT": "1"}, 3), ({"CCX_PARENT_RUN": "r"}, 3),
                         ({"CCX_ROLE": "subagent"}, 2)):                 # 2: ccx/onlyperson.py, before `held` itself asks
            rc, said, err = self.person("held", "--ok", **kw)
            self.assertEqual(rc, code, kw)
            self.assertRegex(said + err, "only (a|the) person")
        self.assertEqual(self.person("held", "--ok", answer="n\n")[0], 3)
        listed = json.loads(self.person("held")[1])["held"]
        self.assertEqual([(h["look_at"], h["names"], h["run_id"]) for h in listed],
                         [(str(self.config.resolve()), ["core.fsmonitor"], out["run_id"])])

        self.config.write_text(self.plain, encoding="utf-8")             # the person puts it right, by hand
        rc, said, err = self.person("held", str(self.work), "--ok")
        self.assertEqual((rc, json.loads(said)["held"]), (0, []), err)
        self.assertIn("core.fsmonitor", err)
        r = self.ccx("resume", out["run_id"], "go on", env={"FAKE_TOUCH": "1"})      # and no --env-fixed
        self.assertTrue(json.loads(r.stdout)["ok"], r.stdout)

    def test_the_command_a_run_names_is_a_yes_to_git_s_settings_only(self):
        (self.work / ".claude").mkdir()
        settings = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo hi"}]}]}}
        out, _ = self.go("--review", "off",
                         FAKE_WRITE=f"{self.config}={self.planted};.claude/settings.json={json.dumps(settings)}")
        self.assertEqual((bool(out.get("git_held")), self.record(out["run_id"]).get("repo_settings_changed")),
                         (True, [".claude/settings.json"]), out)
        command = re.search(r"type `ccx (held [^`]*--ok)`", out["needs_lead"])[1]
        kinds = {h["kind"] for h in json.loads(self.person("held")[1])["held"]}
        self.assertEqual(self.person(*command.split())[0], 0)
        left = {h["kind"] for h in json.loads(self.person("held")[1])["held"]}
        self.assertEqual((kinds - left, "git" in left, bool(left)), ({"git"}, False, True))

    def test_what_the_person_leaves_in_is_where_the_next_run_starts(self):
        self.go("--review", "off")
        self.assertEqual(self.person("held", "--ok")[0], 0)
        out, _ = self.go("--review", "off", FAKE_WRITE="")
        self.assertTrue(out["ok"], out)
        self.assertNotIn("git_held", out)


if __name__ == "__main__":
    unittest.main()
