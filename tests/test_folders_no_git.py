"""`[snapshots] no_git`: in a folder that is not in git a write run starts from a copy of the folder, which `ccx undo` goes by;
without the copy it does not start. Real git, the real command line, a fake sub-agent, temp folders."""
import errno
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from ccx import cli, diskroom, folders, grant_actions, keptgit, snapshots as sn, ui, workspace as ws  # noqa: E402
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
    assert said in text and "--no-copy" in text and str(home.work) in text, text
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
    real = folders.exe_path

    def gone(name):
        if name == "git":
            raise FileNotFoundError(errno.ENOENT, "not found", "git")
        return real(name)
    code, text = in_process(home, mock.patch.object(folders, "exe_path", gone))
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
    ids = [x.split()[0] for x in home.git("cat-file", "--batch-all-objects", "--batch-check").decode().splitlines()]
    texts = [home.git("cat-file", "-p", x) for x in ids]
    assert texts.count(FAKE) == 1, "readable.txt has the text too: it is there once, so it could be found"
    said = home.undo(rec["run_id"])
    now = everything(home.work)
    assert now["exact.bin"] == before["exact.bin"] and now["a.py"] == before["a.py"], said
    assert now["big.bin"] == b"2" and now[".env"] == FAKE


def test_a_key_file_is_nowhere_in_the_copies(home):
    home.put({".env": FAKE})
    rec, r = home.run_it("open('.env','a').write('MORE=1')")
    assert rec["ok"] and ".env" in rec["copies"]["cannot_undo"], r.stderr
    home.undo(rec["run_id"])
    ids = [x.split()[0] for x in home.git("cat-file", "--batch-all-objects", "--batch-check").decode().splitlines()]
    assert ids and not any(b"not-a-real-one" in home.git("cat-file", "-p", x) for x in ids)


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


def test_the_persons_edit_after_the_run_is_theirs(home):
    one, _ = home.run_it("open('a.py','w').write('agent')")
    home.put({"a.py": b"mine, later\n"})
    said = home.undo(one["run_id"])
    assert (home.work / "a.py").read_bytes() == b"mine, later\n", said
    two, r = home.run_it("open('a.py','w').write('agent again')")
    home.undo(two["run_id"])
    assert (home.work / "a.py").read_bytes() == b"mine, later\n"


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
    assert was["tree"] and was["index"] and not was["preview"].get("refused")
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
    with keptgit.kept({"repo": "x"}):
        assert keptgit.env() == {}
    with keptgit.kept(None):
        assert keptgit.env() == {}


def test_not_started_is_what_the_queue_and_the_command_line_know():
    assert issubclass(folders.NoCopy, diskroom.NotStarted) and issubclass(diskroom.DiskFull, diskroom.NotStarted)
    assert not issubclass(folders.NoCopy, diskroom.DiskFull)
