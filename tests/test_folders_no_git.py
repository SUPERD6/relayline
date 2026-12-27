"""`[snapshots] no_git`: in a folder that is not in git a write run starts from a copy of the folder, which `ccx undo` goes by;
without the copy it does not start. Real git, the real command line, a fake sub-agent, temp folders."""
import contextlib
import errno
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import cli, delegate, diskroom, folders, grant_actions, grant_dispatch, grants, holds, keptgit, plan, snapshots as sn, ui, workspace as ws  # noqa: E402
from ccx.commands import delegation  # noqa: E402
from ccx.config import Paths  # noqa: E402
from test_ccx import FAKES, Env  # noqa: E402

FAKE = b"TOKEN=not-a-real-one\n"
FILES = {"a.py": b"print(1)\n", "sub/\xe4\xb8\xad\xe6\x96\x87 \xe5\x90\x8d.txt".encode("latin1").decode("utf-8"): b"one\r\ntwo\n",
         "pic.bin": bytes(range(256)) * 20, "empty.txt": b"", ".gitignore": b"ignored.txt\n", "ignored.txt": b"kept too\n",
         ".gitattributes": b"*.txt text eol=crlf\n*.py filter=lfs\n"}
# the sub-agent: does what $DO says in the folder, then answers as the fake Codex does
AGENT = f"""import os, runpy, sys
if "exec" in sys.argv and "[ccx review" not in " ".join(sys.argv):
    open(os.environ["WAS_CALLED"], "a").write("x")
    exec(os.environ.get("DO", ""))
sys.path.insert(0, r"{FAKES}")
sys.argv[0] = r"{FAKES / 'fake_codex.py'}"
runpy.run_path(sys.argv[0], run_name="__main__")
"""
EDITS = """
open("a.py", "wb").write(b"broken\\n"); os.remove("pic.bin"); open("new.py", "w").write("n")
os.makedirs("deep/er"); open("deep/er/x.txt", "w").write("n"); open("ignored.txt", "w").write("changed")
os.rename("empty.txt", "moved.txt")
"""


def everything(top):
    return {f.relative_to(top).as_posix(): f.read_bytes() if f.is_file() else None for f in Path(top).rglob("*")
            if ".ccx" not in f.relative_to(top).parts}


class Home(Env):
    def runTest(self):
        pass

    def put(self, files):
        for name, data in files.items():
            f = self.work / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)

    def run_it(self, do="", *args, env=None, path=None):
        e = {"DO": do, "WAS_CALLED": str(self.called), "CCX_CODEX_BIN": str(self.agent), **(env or {})}
        r = self.ccx(*(args or ("run", "--to", "codex", "--mode", "write", "--no-escalate", "do it")), env=e)
        try:
            return json.loads(r.stdout), r
        except ValueError:
            return None, r

    @property
    def runs(self):
        return Paths(self.hub).runs

    def store(self):
        return [d for d in (Paths(self.hub).state / "folders").glob("*") if not d.name.startswith("new-")]

    def git(self, *args):
        return subprocess.run(["git", "--git-dir", str(self.store()[0]), *args], capture_output=True).stdout

    def objects(self):
        ids = [x.split()[0] for x in self.git("cat-file", "--batch-all-objects", "--batch-check").decode().splitlines()]
        return [self.git("cat-file", "-p", x) for x in ids]

    def undo(self, run, *args):
        r = self.ccx("undo", run, *(args or ("--apply",)))
        return r.stdout + r.stderr


@pytest.fixture
def home(tmp_path):
    e = Home()
    e.setUp()
    e.called, e.agent, e.config = tmp_path / "called", tmp_path / "agent.py", Paths(e.hub).user_tiers
    e.config.parent.mkdir(parents=True, exist_ok=True)
    e.agent.write_text(AGENT, encoding="utf-8")
    e.config.write_text("[snapshots]\nno_git = true\n", encoding="utf-8")
    e.put(FILES)
    yield e
    e.tearDown()


def test_undo_puts_the_folder_back(home):
    before = everything(home.work)
    rec, r = home.run_it(EDITS)
    assert rec and rec["ok"], r.stdout + r.stderr
    assert "copies" not in rec, rec
    assert everything(home.work) != before
    said = home.undo(rec["run_id"])
    now = everything(home.work)
    assert {k: v for k, v in now.items() if v is not None} == {k: v for k, v in before.items() if v is not None}, said
    assert not (home.work / ".git").exists()


def test_nothing_is_put_in_the_folder(home):
    before = everything(home.work)
    rec, r = home.run_it("")
    assert rec["ok"], r.stderr
    assert everything(home.work) == before


@pytest.mark.parametrize("config", ["", "[snapshots]\nno_git = false\n"])
def test_off_makes_no_file_and_no_copy(home, config):
    home.config.write_text(config, encoding="utf-8")
    rec, r = home.run_it(EDITS)
    assert rec["ok"] and "copies" not in rec, r.stderr
    d = home.runs / rec["run_id"]
    assert not (d / "undo.json").exists() and not (Paths(home.hub).state / "folders").exists()
    assert "undo snapshot" in home.undo(rec["run_id"])


@pytest.mark.parametrize("mine", [True, False])
def test_the_switches_are_the_persons_not_the_projects(home, mine):
    """A file in the project the work is in changes neither `[snapshots]` switch."""
    home.config.write_text(f"[snapshots]\nno_git = {str(mine).lower()}\nend = false\n", encoding="utf-8")
    theirs = f"[snapshots]\nno_git = {str(not mine).lower()}\nend = true\n".encode()
    names = [home.config.name, Paths(home.hub).settings.name]
    home.put({f"{d}{n}": theirs for d in ("", ".ccx/", "ccx/", "config/") for n in names})
    rec, r = home.run_it("open('a.py','w').write('1')")
    assert rec and rec["ok"], r.stdout + r.stderr
    kinds = [json.loads(x) for x in (home.runs / rec["run_id"] / "events.jsonl").read_text(encoding="utf-8").splitlines()] if mine else []
    assert bool(home.store()) is mine and not [x for x in kinds if (x.get("data") or {}).get("when") == "end"], kinds


def test_a_read_run_makes_no_copy_and_runs_when_none_could_be_made(home):
    home.put({"big/" + str(i): b"x" for i in range(5)})
    Paths(home.hub).state.mkdir(parents=True, exist_ok=True)
    (Paths(home.hub).state / "folders").write_text("a file in its place", encoding="utf-8")
    rec, r = home.run_it("", "run", "--to", "codex", "--mode", "read", "--no-escalate", "look")
    assert rec["ok"], r.stderr
    assert home.called.exists()


def test_a_git_project_is_as_before(home):
    subprocess.run(["git", "init", "-q"], cwd=home.work, check=True)
    (home.work / ".gitattributes").unlink()         # git-lfs, where it is installed, puts its hooks in
    rec, r = home.run_it(EDITS)
    assert rec["ok"], r.stdout + r.stderr
    assert not (Paths(home.hub).state / "folders").exists()
    assert "store" not in json.loads((home.runs / rec["run_id"] / "undo.json").read_text(encoding="utf-8"))


# ---- no copy, no run ----
def refused(home, said, *args, before=None, env=None):
    before = before or everything(home.work)
    rec, r = home.run_it(EDITS, *args, env=env)
    text = r.stdout + r.stderr
    assert r.returncode != 0 and not home.called.exists(), text
    assert said in text and "--no-copy" in text and os.path.realpath(home.work) in text.replace("\\\\", "\\"), text
    assert "Traceback" not in text, text
    assert everything(home.work) == before
    assert not list(home.runs.glob("*/undo.json"))
    return text


def in_process(home, *patches):
    """The run in this process, for what cannot be brought about from outside."""
    import contextlib
    import io
    out, err = io.StringIO(), io.StringIO()
    old, was = Path.cwd(), dict(os.environ)
    os.environ.clear()
    os.environ.update({**home.env, "DO": EDITS, "WAS_CALLED": str(home.called), "CCX_CODEX_BIN": str(home.agent)})
    os.chdir(home.work)
    try:
        with contextlib.ExitStack() as s, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for x in patches:
                s.enter_context(x)
            try:
                code = cli.main(["run", "--to", "codex", "--mode", "write", "--no-escalate", "do it"])
            except SystemExit as e:
                code = e.code
            except KeyboardInterrupt:
                code = 130
    finally:
        os.chdir(old), os.environ.clear(), os.environ.update(was)
    return code, out.getvalue() + err.getvalue()


@pytest.mark.parametrize("where", ["write-tree", "mkdir", "undo.json"])
def test_disk_full(home, where):
    before = everything(home.work)
    full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    if where == "mkdir":
        patch = mock.patch.object(folders, "_store", side_effect=full)
    elif where == "undo.json":
        patch = mock.patch.object(ws, "keep_snapshot", side_effect=full)
    else:
        patch = mock.patch.object(folders, "_whole", side_effect=sn.Failed("git write-tree: No space left on device"))
    code, text = in_process(home, patch)
    assert code and not home.called.exists(), text
    assert "disk is full" in text and "--no-copy" in text and "Traceback" not in text, text
    assert everything(home.work) == before and not list(home.runs.glob("*/undo.json"))


def test_git_is_not_installed(home):
    gone = mock.Mock(side_effect=FileNotFoundError(errno.ENOENT, "not found", "git"))
    code, text = in_process(home, mock.patch.object(folders, "git_exe", gone))
    assert code and not home.called.exists() and "git is not installed" in text and "--no-copy" in text, text


@pytest.mark.parametrize("name, limit", [("FILES_MAX", 3), ("BYTES_MAX", 2000)])
def test_the_folder_is_too_large(home, name, limit):
    code, text = in_process(home, mock.patch.object(sn, name, limit))
    assert code and not home.called.exists() and "over" in text and "--no-copy" in text, text


def test_a_file_where_the_copies_go(home):
    Paths(home.hub).state.mkdir(parents=True, exist_ok=True)
    (Paths(home.hub).state / "folders").write_text("mine", encoding="utf-8")
    refused(home, "folders")


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="root writes everywhere")
def test_the_place_for_the_copies_is_read_only(home):
    d = Paths(home.hub).state / "folders"
    d.mkdir(parents=True)
    d.chmod(0o500)
    try:
        refused(home, "ermission")
    finally:
        d.chmod(0o700)


RUN = ("run", "--to", "codex", "--mode", "write", "--no-escalate")


def a_yes(home, kind, argv):
    """A one-time yes to this command, as a person gives it on the page or to a proposal -> its id."""
    p, a = Paths(home.hub), cli.parse(list(argv))
    if kind == "cli_dispatch":
        op, guard = delegation.dispatch_op(a, home.work, executor="codex", mode="write", brief="do it"), grants.cli_guard(p)
    else:
        op, guard = grant_dispatch.operation(p, a), grant_actions.guard(p)
    gid = guard.draft(**op, strength="recorded" if kind == "cli_dispatch" else "verified")["id"]
    if kind == "cli_dispatch":
        guard.record(gid, "test:issued")
    else:
        guard.approve(gid, type("Person", (), {"name": "test:person", "__call__": lambda self, said: grants.VERIFIED})())
    return gid


@pytest.mark.parametrize("kind", ["cli_dispatch", "cli_dispatch in the background", "write_mode", "resume"])
def test_a_yes_is_not_spent_when_there_is_no_copy(home, monkeypatch, kind):
    """The folder could not be copied, nothing started: the same yes is good for the next try (#1971)."""
    monkeypatch.setenv("CCX_CODEX_BIN", str(home.agent))
    for k, v in home.env.items():
        monkeypatch.setenv(k, v)
    argv = (*RUN, "do it")
    if kind == "resume":
        argv = ("resume", home.run_it("open('a.py','w').write('agent')")[0]["run_id"], "go on")
        home.put({"a.py": b"mine, later\n"})                       # so it needs a copy of its own
        home.called.unlink()
    kind, _, back = kind.partition(" in the ")
    with contextlib.chdir(home.work):                              # and out again: Windows deletes no folder somebody is in
        gid = a_yes(home, kind, argv)
    folder, aside = Paths(home.hub).state / "folders", Paths(home.hub).state / "aside"

    def state():
        return grants.read_rows(grants.ledger_path(Paths(home.hub)))[gid]["state"]

    def all_runs():
        return {d.name for d in home.runs.glob("*")}
    was, runs, with_yes = state(), all_runs(), (argv[0], "--grant", gid, *argv[1:])
    if folder.exists():
        folder.rename(aside)
    folder.write_text("mine", encoding="utf-8")
    if back:
        rid = home.run_it(EDITS, *with_yes, "--bg")[0]["run_id"]
        said = home.ccx("show", rid, "--wait", "30").stdout                     # ends at once, with why
        runs = {*runs, rid}
    else:
        r = home.run_it(EDITS, *with_yes)[1]
        said = r.stdout + r.stderr
        assert r.returncode, said
    assert not home.called.exists() and "--no-copy" in said and "was not used" in said, said
    assert state() == was and all_runs() == runs
    folder.unlink()
    if aside.exists():
        aside.rename(folder)
    before = everything(home.work)
    rec, r = home.run_it(EDITS, *with_yes)
    assert rec and rec["ok"] and home.called.exists() and state() == "done", r.stdout + r.stderr
    assert not list(folder.glob("*/runs/look-*"))
    home.undo(rec["run_id"])
    assert {k: v for k, v in everything(home.work).items() if v is not None} == {k: v for k, v in before.items() if v is not None}
    called = home.called.read_text()
    home.run_it(EDITS, *with_yes)
    assert home.called.read_text() == called, "once"


@pytest.mark.parametrize("name, limit", [("FILES_MAX", 3), ("BYTES_MAX", 2000)])
def test_a_look_says_what_the_copy_would(home, name, limit):
    """Too large is known without copying: nothing of the folder is in the store, and a look that is content leaves nothing."""
    p, cfg = Paths(home.hub), {"snapshots": {"no_git": True}}
    folders.before_a_yes(p, cfg, "write", False, home.work)
    with mock.patch.object(sn, name, limit), pytest.raises(folders.NoCopy, match="over"):
        folders.before_a_yes(p, cfg, "write", False, home.work)
    folders.before_a_yes(p, cfg, "write", True, home.work), folders.before_a_yes(p, cfg, "read", False, home.work)
    assert not home.objects() and not list(home.store()[0].glob("runs/*")) and not (home.store()[0] / "index").exists()


def test_no_copy_is_said_first_and_undo_says_why(home):
    (Paths(home.hub).state).mkdir(parents=True, exist_ok=True)
    (Paths(home.hub).state / "folders").write_text("mine", encoding="utf-8")
    rec, r = home.run_it(EDITS, "run", "--to", "codex", "--mode", "write", "--no-escalate", "--no-copy", "do it")
    assert rec["ok"] and home.called.exists(), r.stdout + r.stderr
    assert "退不回去" in rec["copies"]["no_copy"]
    now = everything(home.work)
    said = home.undo(rec["run_id"])
    assert "--no-copy" in said and "Traceback" not in said, said
    assert everything(home.work) == now
    # what goes on from it keeps that
    more, r = home.run_it("", "resume", rec["run_id"], "and more")
    assert more and "no_copy" in more["copies"], r.stdout + r.stderr


def test_in_the_background_the_refusal_is_the_answer(home):
    Paths(home.hub).state.mkdir(parents=True, exist_ok=True)
    (Paths(home.hub).state / "folders").write_text("mine", encoding="utf-8")
    before = everything(home.work)
    rec, r = home.run_it(EDITS, "run", "--to", "codex", "--mode", "write", "--no-escalate", "--bg", "do it")
    r = home.ccx("show", rec["run_id"], "--wait", "60")
    assert "--no-copy" in r.stdout and "refused" in r.stdout, r.stdout + r.stderr
    assert not home.called.exists() and everything(home.work) == before


def test_killed_half_way_then_again(home):
    before = everything(home.work)
    code, text = in_process(home, mock.patch.object(ws, "keep_snapshot", side_effect=KeyboardInterrupt))
    assert not home.called.exists()
    half = [d.name for d in home.runs.iterdir()] if home.runs.exists() else []
    for run in half:
        assert "Traceback" not in home.undo(run)
        assert everything(home.work) == before
    leftover = home.store()[0].parent / "new-left"
    (leftover / "objects").mkdir(parents=True)
    (home.store()[0] / "index").write_bytes(b"cut off")
    rec, r = home.run_it(EDITS)
    assert rec and rec["ok"], r.stdout + r.stderr
    home.undo(rec["run_id"])
    assert {k: v for k, v in everything(home.work).items() if v is not None} == {k: v for k, v in before.items() if v is not None}


# ---- a few files without a copy ----
def test_files_that_are_only_named(home):
    home.put({"exact.bin": b"a" * sn.BIG_BYTES, "big.bin": b"b" * (sn.BIG_BYTES + 1), "big2.bin": b"c" * (sn.BIG_BYTES + 1),
              ".env": FAKE, "readable.txt": FAKE})
    subprocess.run(["git", "init", "-q", "inner"], cwd=home.work, check=True)
    home.put({"inner/x.txt": b"in another project\n"})
    before = everything(home.work)
    rec, r = home.run_it("open('exact.bin','w').write('1'); open('big.bin','w').write('2'); open('a.py','w').write('3')")
    assert rec["ok"], r.stderr
    line = [x for x in r.stderr.splitlines() if "no copy is kept of" in x]
    assert len(line) == 1 and all(n in line[0] for n in ("big.bin", "big2.bin", ".env", "inner")), r.stderr
    assert "exact.bin" not in line[0]
    assert "big.bin" in rec["copies"]["cannot_undo"] and "big2" not in rec["copies"]["cannot_undo"], rec["copies"]
    assert ".env" not in rec["copies"]["cannot_undo"]
    names = home.git("ls-tree", "-r", "--name-only", f"refs/ccx/{rec['run_id']}").decode()
    assert "exact.bin" in names and "readable.txt" in names and ".env" not in names and "inner" not in names
    assert home.objects().count(FAKE) == 1, "readable.txt has the text too: it is there once, so it could be found"
    said = home.undo(rec["run_id"])
    now = everything(home.work)
    assert now["exact.bin"] == before["exact.bin"] and now["a.py"] == before["a.py"], said
    assert now["big.bin"] == b"2" and now[".env"] == FAKE
    assert "big.bin" in json.loads(said)["cannot_undo"], said


def test_a_key_file_is_nowhere_in_the_copies(home):
    home.put({".env": FAKE})
    rec, r = home.run_it("open('.env','a').write('MORE=1')")
    assert rec["ok"] and ".env" in rec["copies"]["cannot_undo"], r.stderr
    home.undo(rec["run_id"])
    assert home.objects() and not any(b"not-a-real-one" in x for x in home.objects())


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads everything")
def test_a_file_that_cannot_be_read_is_named(home):
    home.put({"locked.txt": b"x"})
    (home.work / "locked.txt").chmod(0)
    rec, r = home.run_it("")
    assert rec["ok"] and "locked.txt" in r.stderr, r.stderr


# ---- runs that follow each other ----
def test_a_follow_up_is_undone_with_the_first_or_alone(home):
    before = everything(home.work)
    one, r = home.run_it("open('a.py','w').write('1')")
    two, r2 = home.run_it("open('a.py','w').write('2'); open('b.py','w').write('2')", "resume", one["run_id"], "more")
    assert two["ok"], r2.stdout + r2.stderr
    said = home.undo(two["run_id"])
    now = everything(home.work)
    assert now["a.py"] == before["a.py"] and "b.py" not in now, said


def test_one_after_a_run_that_was_killed_keeps_no_more_than_that_one(home):
    home.put({".env": FAKE, "big.bin": b"b" * (sn.BIG_BYTES + 1)})
    one, _ = home.run_it("open('a.py','w').write('1')")
    f = home.runs / one["run_id"] / "undo.json"
    snap = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps({k: v for k, v in snap.items() if k != "after" and not k.startswith("end_")}), encoding="utf-8")
    two, r = home.run_it("", "resume", one["run_id"], "why so?")
    assert two and two["ok"], r.stdout + r.stderr
    kept = json.loads((home.runs / two["run_id"] / "undo.json").read_text(encoding="utf-8"))
    assert kept["chain_from"] == one["run_id"] and "began_as" in kept
    assert not any(b"not-a-real-one" in x or len(x) > sn.BIG_BYTES for x in home.objects())


def test_the_persons_edit_after_the_run_is_theirs(home):
    one, _ = home.run_it("open('a.py','w').write('agent')")
    home.put({"a.py": b"mine, later\n"})
    said = home.undo(one["run_id"])
    assert (home.work / "a.py").read_bytes() == b"mine, later\n", said
    two, r = home.run_it("open('a.py','w').write('agent again')")
    home.undo(two["run_id"])
    assert (home.work / "a.py").read_bytes() == b"mine, later\n"


def test_a_follow_up_that_was_turned_down_changes_nothing_of_the_undo(home, monkeypatch):
    one, _ = home.run_it("open('a.py','w').write('agent'); open('c.py','w').write('agent')")
    for k, v in home.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(delegate, "first_plan", mock.Mock(side_effect=plan.DayUsedUp("no money left today")))
    with pytest.raises(plan.DayUsedUp):                             # its copy is made by then
        delegate.run(delegate.Request(brief="more", to="codex", mode="write", cwd=home.work, resume_run=one["run_id"]), Paths(home.hub))
    assert len(list(home.runs.iterdir())) == 2
    home.put({"a.py": b"mine", "d.py": b"mine"})
    said, now = home.undo(one["run_id"]), everything(home.work)
    assert "changed_since" in said and "also reverts" not in said, said
    assert now["c.py"] == b"agent" and now["a.py"] == now["d.py"] == b"mine", said
    home.put({"a.py": b"agent"})
    said, now = home.undo(one["run_id"]), everything(home.work)
    assert "c.py" not in now and now["a.py"] == FILES["a.py"] and now["d.py"] == b"mine", said


def test_the_check_the_pages_and_an_approval_see_the_run(home):
    before = everything(home.work)
    rec, r = home.run_it(EDITS, "run", "--to", "codex", "--mode", "write", "--no-escalate", "--check",
                         f'"{sys.executable}" -c "import os; assert os.path.exists(\'new.py\')"', "do it")
    assert rec["ok"], r.stdout + r.stderr
    p = Paths(home.hub)
    card = ui.judge(p, rec["run_id"])
    seen = {c["path"]: c["status"] for c in card["changed"]}
    assert seen["a.py"] == "M" and seen["pic.bin"] == "D" and seen["new.py"] == "?" and "broken" in card["diff"], card
    op = {"kind": "undo", "project": str(home.work), "payload": {"run_id": rec["run_id"]}}
    was = grant_actions._prepare(p, op)
    assert was["tree"] and not was["preview"].get("refused")
    home.put({"a.py": b"changed since the yes\n"})
    assert grant_actions._prepare(p, op)["tree"] != was["tree"]
    home.put({"a.py": b"broken\n"})
    home.undo(rec["run_id"])
    now = everything(home.work)
    assert all(now.get(k) == v for k, v in before.items())


def test_the_queue_stops_and_the_piece_is_not_failed(home):
    Paths(home.hub).state.mkdir(parents=True, exist_ok=True)
    (Paths(home.hub).state / "folders").write_text("mine", encoding="utf-8")
    for t in ("first", "second"):
        assert home.run_it("", "q", "add", t, "--to", "codex", "--mode", "write")[1].returncode == 0
    out, r = home.run_it(EDITS, "q", "run", "--max", "2")
    assert "no copy" in json.dumps(out) and "--no-copy" in r.stdout and not home.called.exists(), r.stdout + r.stderr
    assert "failed" not in home.ccx("q", "list").stdout


def test_ccx_s_own_files_in_the_folder_are_left_alone(home):
    """A run in the home folder, which holds the hub."""
    import shutil
    inside = home.work / "my [hub] 1"
    shutil.copytree(home.hub, inside)
    home.hub, home.env["CCX_HUB"] = inside, str(inside)
    rec, r = home.run_it("open('a.py','w').write('2'); open('new.py','w').write('2')")
    assert rec["ok"], r.stdout + r.stderr
    assert "hub" not in home.git("ls-tree", "-r", "--name-only", f"refs/ccx/{rec['run_id']}").decode()
    said = home.undo(rec["run_id"])
    assert (home.work / "a.py").read_bytes() == FILES["a.py"] and not (home.work / "new.py").exists(), said
    assert (home.runs / rec["run_id"] / "run.json").is_file(), said


def test_an_approval_takes_no_key_in(home):
    home.put({".env": FAKE, "big.bin": b"b" * (sn.BIG_BYTES + 1)})
    rec, r = home.run_it("open('a.py','w').write('2')")
    op = {"kind": "undo", "project": str(home.work), "payload": {"run_id": rec["run_id"]}}
    was = grant_actions._prepare(Paths(home.hub), op)
    assert not any(FAKE in x or len(x) > sn.BIG_BYTES for x in home.objects())
    home.put({".env": b"MORE=1\n"})
    assert grant_actions._prepare(Paths(home.hub), op)["tree"] != was["tree"]


def test_a_file_that_grew_too_large_is_put_back_and_its_text_not_taken_in(home):
    rec, r = home.run_it(f"open('a.py','wb').write(b'x' * {sn.BIG_BYTES + 1}); open('pic.bin','wb').write(b'2')")
    assert rec["ok"], r.stderr
    two, r = home.run_it("", "resume", rec["run_id"], "more")
    assert two["ok"] and json.loads((home.runs / two["run_id"] / "undo.json").read_text("utf-8"))["chain_from"], r.stderr
    assert max(map(len, home.objects())) < sn.BIG_BYTES
    assert {"path": "a.py", "status": "M"} in ui.judge(Paths(home.hub), two["run_id"])["changed"]
    said = home.undo(two["run_id"])
    now = everything(home.work)
    assert now["a.py"] == FILES["a.py"] and now["pic.bin"] == FILES["pic.bin"], said


def test_a_file_that_grew_too_large_and_that_the_person_then_changed_is_theirs(home):
    rec, r = home.run_it(f"open('a.py','wb').write(b'x' * {sn.BIG_BYTES + 1}); open('pic.bin','wb').write(b'2')")
    with (home.work / "a.py").open("ab") as f:
        f.write(b"mine")
    said, now = home.undo(rec["run_id"]), everything(home.work)
    assert now["a.py"].endswith(b"mine") and "changed_since" in said and now["pic.bin"] == b"2", said


@pytest.mark.skipif(os.name == "nt", reason="a link may need rights there")
def test_a_folder_that_became_a_link(home):
    home.put({"latest/x.txt": b"1", "latest/y.txt": b"1", "v2/x.txt": b"two"})
    rec, r = home.run_it("import shutil; shutil.rmtree('latest'); os.symlink('v2', 'latest'); open('a.py','w').write('2')")
    assert rec["ok"], r.stderr
    home.put({"pic.bin": b"mine", "mine.txt": b"mine"})
    now = everything(home.work)
    assert "latest" in home.undo(rec["run_id"]) and everything(home.work) == now, "a link is in the way: said, not undone"
    two, r = home.run_it("open('v2/x.txt','w').write('3')")
    assert two and two["ok"], r.stdout + r.stderr
    home.undo(two["run_id"])
    assert (home.work / "v2" / "x.txt").read_bytes() == b"two"
    (home.work / "latest").unlink()
    said = home.undo(rec["run_id"])
    assert (home.work / "latest" / "x.txt").read_bytes() == b"1" and (home.work / "a.py").read_bytes() == FILES["a.py"], said
    assert (home.work / "pic.bin").read_bytes() == b"mine" and (home.work / "mine.txt").exists(), said


def test_three_runs_at_once_in_one_folder(home):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(3) as ex:
        got = list(ex.map(lambda i: home.run_it(
            f"open('new{i}.txt','w').write('{i}')", "run", "--to", "codex", "--mode", "write", "--no-escalate", f"piece {i}"),
            range(3)))
    assert all(rec and rec.get("ok") for rec, _ in got), [r.stdout + r.stderr for _, r in got]
    for rec, _ in got:                              # each has a copy that can be read whole
        assert set(home.git("ls-tree", "-r", "--name-only", f"refs/ccx/{rec['run_id']}").decode().split()) >= {"a.py", "pic.bin"}


def test_an_ignored_key_is_named_in_a_follow_up_too(home):
    home.put({".env": FAKE, ".gitignore": b".env\n"})
    one, r = home.run_it("")
    assert ".env" in r.stderr
    two, r = home.run_it("open('.env','a').write('MORE=1')", "resume", one["run_id"], "more")
    assert ".env" in r.stderr and ".env" in two["copies"]["cannot_undo"], r.stderr


def test_after_an_edit_in_between_the_undo_of_the_first_run_says_what_came_later(home):
    one, _ = home.run_it("open('a.py','w').write('1')")
    home.put({"pic.bin": b"mine"})
    two, r = home.run_it("open('a.py','w').write('2')", "resume", one["run_id"], "more")
    assert json.loads((home.runs / two["run_id"] / "undo.json").read_text("utf-8")).get("chain_broken")
    said = home.undo(one["run_id"])
    assert two["run_id"] in said and (home.work / "a.py").read_bytes() == b"2", said
    home.undo(two["run_id"]), home.undo(one["run_id"])
    assert (home.work / "a.py").read_bytes() == FILES["a.py"] and (home.work / "pic.bin").read_bytes() == b"mine"


@pytest.mark.parametrize("lost", ["objects/[0-9a-f]*/*", "refs/ccx/*"])
def test_a_copy_that_cannot_be_read_undoes_nothing(home, lost):
    rec, _ = home.run_it(EDITS)
    now = everything(home.work)
    for f in home.store()[0].glob(lost):
        f.chmod(0o600), f.unlink()
    said = home.undo(rec["run_id"])
    assert "nothing was changed" in said and "Traceback" not in said and everything(home.work) == now, said


@pytest.mark.parametrize("which", [0, 1, 2])
def test_an_undo_says_what_it_does_not_put_back_whichever_run_of_the_chain_did_it(home, which):
    home.put({".env": FAKE})
    p, runs = Paths(home.hub), []
    for i, do in enumerate(("open('a.py','w').write('1')", "open('a.py','w').write('2'); open('.env','a').write('MORE=1')",
                            "open('a.py','w').write('3')")):
        rec, r = home.run_it(do, "resume", runs[-1], "and this") if runs else home.run_it(do)
        assert rec and rec["ok"], r.stdout + r.stderr
        runs.append(rec["run_id"])
    look = ws.undo(p, runs[which])
    assert look["restore"] == ["a.py"] and ".env" in look["cannot_undo"], look
    said = json.loads(home.undo(runs[which]))
    assert said["applied"] and ".env" in said["cannot_undo"], said
    assert (home.work / "a.py").read_bytes() == FILES["a.py"]


@pytest.mark.parametrize("ignored", [False, True])
def test_an_undo_names_a_key_file_that_came_between_two_runs(home, ignored):
    if ignored:
        home.put({".gitignore": b".env\n"})
    first, _ = home.run_it("open('a.py','w').write('1')")
    home.put({".env": FAKE})
    second, _ = home.run_it("open('a.py','w').write('2'); open('.env','a').write('MORE=1')", "resume", first["run_id"], "more")
    for rec in (second, first):
        said = ws.undo(Paths(home.hub), rec["run_id"])
        assert said["restore"] == ["a.py"] and ".env (" in said["cannot_undo"], said


def test_only_a_file_without_a_copy_was_changed(home):
    home.put({".env": FAKE, "same.env": FAKE})
    rec, r = home.run_it("open('.env','a').write('MORE=1')")
    with pytest.raises(LookupError, match="no copy was kept"):
        ui.undo_preview(Paths(home.hub), rec["run_id"])
    said = json.loads(home.undo(rec["run_id"]))
    assert ".env" in said["nothing_to_undo"] and "same.env" not in said["nothing_to_undo"], said


def test_the_page_names_what_stays(home):
    home.put({".env": FAKE})
    rec, r = home.run_it("open('.env','a').write('MORE=1'); open('a.py','w').write('2')")
    page = ui.undo_preview(Paths(home.hub), rec["run_id"])
    assert page["restore"] == ["a.py"] and ".env" in page["cannot_undo"], page


@pytest.mark.parametrize("rows", [3, [1], [{"path": 1}], [{"why": "secret_name"}],
                                  [{"path": "a", "why": [], "size": 1, "mtime_ns": 1}]])
def test_an_undo_with_an_odd_note_of_what_was_left_out(home, rows):
    rec, _ = home.run_it(EDITS)
    f = home.runs / rec["run_id"] / "events.jsonl"
    lines = [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()]
    for x in lines:
        if x["kind"] == "snapshot":
            x["data"]["not_saved"] = rows
    f.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    said = json.loads(home.undo(rec["run_id"]))
    assert said["applied"] and "cannot be read" in said["not_checked"], said
    assert (home.work / "a.py").read_bytes() == FILES["a.py"]


def test_the_folder_is_gone(home, tmp_path):
    rec, _ = home.run_it(EDITS)
    ws.undo(Paths(home.hub), rec["run_id"])         # a look first leaves the index there
    home.work.rename(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="not there any more"):
        ws.undo(Paths(home.hub), rec["run_id"], apply=True)
    home.work.mkdir()


def test_an_undo_of_a_folder_that_waits_for_a_person_says_that(home):
    rec, _ = home.run_it(EDITS)
    held = holds.Held("held: look at its git settings")
    with mock.patch.object(keptgit, "git_exe", side_effect=held), pytest.raises(holds.Held):
        ws.undo(Paths(home.hub), rec["run_id"], apply=True)
    assert not list(home.store()[0].glob("runs/*/index*"))


def test_what_to_do_about_it_is_not_cut_off_in_a_batch():
    from ccx.commands.delegation import _why
    said = "not started: " + "x" * 400 + " `--no-copy` starts it"
    assert _why(folders.NoCopy(said)) == said and len(_why(ValueError(said))) == 300


def test_no_room_for_the_copy(home):
    home.config.write_text("[snapshots]\nno_git = true\n[run]\nmin_free_mb = 0\n", encoding="utf-8")   # that look is an earlier one
    usage = mock.Mock(free=folders.ROOM + 100)
    code, text = in_process(home, mock.patch.object(folders.shutil, "disk_usage", return_value=usage))
    assert code and not home.called.exists() and "disk is full" in text and "MB free" in text, text
    assert not list(home.store()[0].glob("runs/*")) and not home.objects()


def test_a_copy_that_fails_leaves_nothing_of_itself(home):
    real = sn.Git.line

    def full(g, *args, **k):
        if args[0] == "write-tree":
            raise sn.Failed("git write-tree failed: No space left on device")
        return real(g, *args, **k)
    code, text = in_process(home, mock.patch.object(sn.Git, "line", full))
    assert code and "disk is full" in text, text
    assert not list(home.store()[0].glob("runs/*")) and not home.objects()


def test_started_from_the_hook_of_another_project(home, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    (other / "theirs.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "theirs.txt"], cwd=other, check=True)
    index = (other / ".git" / "index").read_bytes()
    env = {"GIT_DIR": str(other / ".git"), "GIT_INDEX_FILE": str(other / ".git" / "index"), "GIT_PREFIX": "",
           "GIT_WORK_TREE": str(other)}
    with mock.patch.dict(os.environ, env):
        p, d = Paths(home.hub), Paths(home.hub).runs / "20261201-000000-aaaa"
        d.mkdir(parents=True)
        cfg = {"snapshots": {"no_git": True}}
        first = folders.begin(p, cfg, mock.Mock(mode="write", no_copy=False), d, home.work, None)
        home.put({"a.py": b"2"})
        ws.mark_run_end(d, home.work)
        (d / "run.json").write_text(json.dumps({"run_id": d.name, "state": "finished", "mode": "write"}), encoding="utf-8")
        assert folders.finish(p, d, home.work, False, first) == {}
        ws.undo(p, d.name, apply=True)
    assert (home.work / "a.py").read_bytes() == FILES["a.py"]
    assert (other / ".git" / "index").read_bytes() == index and sorted(x.name for x in other.iterdir()) == [".git", "theirs.txt"]


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="root looks everywhere")
def test_a_folder_nobody_can_look_into_is_named_and_left_alone(home):
    home.put({"shut/x.txt": b"theirs"})
    (home.work / "shut").chmod(0)
    try:
        rec, r = home.run_it("open('a.py','w').write('2')")
        assert rec["ok"] and "shut/ (could not be read)" in r.stderr, r.stderr
    finally:
        (home.work / "shut").chmod(0o700)
    said = home.undo(rec["run_id"])
    assert (home.work / "shut" / "x.txt").exists() and (home.work / "a.py").read_bytes() == FILES["a.py"], said


def test_a_run_in_the_hub_itself(home):
    home.config.unlink()
    settings = Paths(home.hub).settings
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("[snapshots]\nno_git = true\n", encoding="utf-8")
    home.work = home.hub
    home.put({"my notes.md": b"1"})
    rec, r = home.run_it("open('my notes.md','w').write('2')")
    assert rec["ok"], r.stdout + r.stderr
    said = home.undo(rec["run_id"])
    assert (home.hub / "my notes.md").read_bytes() == b"1" and (home.runs / rec["run_id"] / "run.json").is_file(), said
    home.work = Paths(home.hub).state
    home.called.unlink()
    rec, r = home.run_it("open('x','w').write('2')")
    assert not home.called.exists() and "own records" in r.stdout, r.stdout


@pytest.mark.parametrize("one", [True, False])
def test_the_copies_know_whether_case_counts(home, monkeypatch, one):
    monkeypatch.setattr(folders, "_case_is_one", lambda top: one)
    store = folders._store(Paths(home.hub), home.work)
    assert subprocess.run(["git", "--git-dir", str(store), "config", "core.ignorecase"], capture_output=True,
                          text=True).stdout.strip() == str(one).lower()


def test_whether_case_counts_is_asked_of_the_folder_s_own_disk(tmp_path):
    (tmp_path / "Probe").mkdir()
    assert folders._case_is_one(tmp_path / "Probe") == (tmp_path / "pROBE").exists()


def test_a_file_that_is_a_folder_the_next_time(home):
    home.run_it("")
    (home.work / "a.py").unlink()
    home.put({"a.py/in.txt": b"1"})
    before = everything(home.work)
    rec, r = home.run_it("open('a.py/in.txt','w').write('2')")
    assert rec["ok"], r.stderr
    home.undo(rec["run_id"])
    assert everything(home.work) == before


def test_the_persons_own_git_settings_do_not_reach_the_copies(home, tmp_path):
    conf = tmp_path / "gitconfig"
    conf.write_text("[core]\n\tautocrlf = true\n\texcludesFile = " + str(tmp_path / "ign").replace("\\", "/")
                    + "\n[commit]\n\tgpgSign = true\n", encoding="utf-8")
    (tmp_path / "ign").write_text("*.py\n", encoding="utf-8")
    before = everything(home.work)
    env = {"GIT_CONFIG_GLOBAL": str(conf)}
    rec, r = home.run_it("open('a.py','w').write('2')", env=env)
    assert rec["ok"], r.stderr
    home.env.update(env)
    home.undo(rec["run_id"])
    assert everything(home.work) == before


def test_the_small_files_are_packed(home):
    p = Paths(home.hub)
    with mock.patch.object(folders, "LOOSE_MAX", 3):
        rec, r = home.run_it("open('a.py','w').write('2')")
        store = home.store()[0]
        assert folders._tidy(p, store, home.work) > 0
    assert list((store / "objects" / "pack").glob("*.pack"))
    home.undo(rec["run_id"])
    assert (home.work / "a.py").read_bytes() == FILES["a.py"]


def test_kept_changes_nothing_for_a_run_in_git():
    for snap in ({"repo": "x"}, None):
        with keptgit.kept(snap):
            assert not keptgit.active() and keptgit.env_of(os.environ) == dict(os.environ)


def test_not_started_is_what_the_queue_and_the_command_line_know():
    assert issubclass(folders.NoCopy, diskroom.NotStarted) and issubclass(diskroom.DiskFull, diskroom.NotStarted)
    assert not issubclass(folders.NoCopy, diskroom.DiskFull)
