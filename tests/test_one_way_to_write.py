"""One way to write a JSON file (ccx/jsonfile.py): in one step, so that a killed process, a full disk or a power cut
leaves the file before or the file after, and never half of one; and one way to read it, which tells a file that cannot
be read from one that is not there."""
from __future__ import annotations

import ast
import errno
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccx import jsonfile

ROOT = Path(__file__).resolve().parents[1]

# Writes a whole JSON file by itself, and may: it is not a file ccx goes by later. `file::function`: what it is.
OTHERS = {
    "agents/claude.py::put_settings": "a settings file for one Claude Code run",
    "agents/codex.py::no_subagent_catalog": "a model list for Codex, under a name made from what is in it",
    "archive.py::_dsh_write": "DeepSeek's own file, written the way it writes it",
    "check_artifacts.py::save": "what a check printed, for the reader of a review",
    "commands/workqueue.py::_claim": "a lock: the file is made or it is not (O_EXCL)",
    "deny_marks.py::remember": "made or not (mode x), taken away again when it cannot be written whole",
    "demo.py::_claude_session": "a made-up session log, line by line, in the same folder",
    "demo.py::_run": "the made-up runs of the page's demo, in its throwaway folder",
    "demo.py::build": "the same demo's catalog",
    "hooktimeout.py::note": "a line of a log, which starts anew when it is full",
    "ledger.py::_claim": "a lock: the file is made or it is not (O_EXCL)",
    "modeltable.py::_change": "the person's picks, written as the settings are (settings._write_settings): in one step, a link stays a link",
    "packs.py::pack": "the list inside a zip, which is made under a name of its own, read back and then put in place",
    "practice_ai.py::main": "the stand-in AI of `ccx practice`, in its throwaway folder",
    "readsearch.py::write_config": "a server list for one run",
    "relay.py::_launch": "a lock: the file is made or it is not (O_EXCL)",
    "relay_lock.py::acquire": "a lock: the file is made or it is not (O_EXCL)",
    "runners.py::bind_receipt": "the form of the answer, for one run",
    **{f"sync.py::{x}": "another tool's own settings, put in place in one step with a copy kept, its line ends and rights as "
                        "they were (sync._write)" for x in ("drop_antigravity_hook", "import_codex_mcp",
                                                            "sync_antigravity_hook", "sync_hooks", "uninstall")},
    "ui.py::_chat_words_argv": "the text of one question to an AI",
    "ui.py::seed_run_visibility": "the made-up runs of the page's demo",
    "walk.py::_drive": "the job for the browser this very call starts",
    "walk_drive.py::write": "runs on its own next to the browser, without ccx",
}


def _json_text(node, named=()) -> bool:
    """Is a JSON document made in this expression, or one of `named` (variables that hold one) used in it?"""
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in ("dumps", "_dumps")
               or isinstance(n, ast.Name) and n.id in named for n in ast.walk(node))


def _is_json(node, named) -> bool:
    """Is this the text of a JSON document itself, and not something made with the help of one?"""
    if isinstance(node, ast.BinOp):
        return _is_json(node.left, named) or _is_json(node.right, named)
    if isinstance(node, ast.Call) and _called(node) not in ("dumps", "_dumps"):
        return isinstance(node.func, ast.Attribute) and _is_json(node.func.value, named)
    return _json_text(node, named)


def _called(c: ast.Call) -> str:
    return getattr(c.func, "attr", getattr(c.func, "id", ""))


def _whole_files(tree) -> set[str]:
    """The functions that write a whole JSON file: one given to `write_text`, `write_bytes`, `write` or a function named
    `write...` / `_write...`, or `json.dump` into one. A line added to a log is something else: `write` with text put
    after it (a line's end), or a function that opens to add."""
    found = set()
    for f in ast.walk(tree):
        if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        inner = {id(x) for g in ast.walk(f) if g is not f and isinstance(g, (ast.FunctionDef, ast.AsyncFunctionDef))
                 for x in ast.walk(g)}
        named = {t.id for a in ast.walk(f) if isinstance(a, ast.Assign) and _is_json(a.value, ()) for t in a.targets
                 if isinstance(t, ast.Name)}
        calls = [c for c in ast.walk(f) if isinstance(c, ast.Call)]
        modes = {str(a.value)[:1] for c in calls if _called(c) in ("open", "fdopen")          # open(name, mode), name.open(mode)
                 for a in [*c.args[isinstance(c.func, ast.Name) or _called(c) == "fdopen":][:1],
                           *(k.value for k in c.keywords if k.arg == "mode")] if isinstance(a, ast.Constant)}
        adds = "a" in modes or any(_called(c) == "open_append" for c in calls)
        for c in ast.walk(f):
            if id(c) in inner or not isinstance(c, ast.Call):
                continue
            name = _called(c)
            whole = [a for a in c.args if _json_text(a, named)]
            line = adds or name == "write" and not modes & {"w", "x"} and any(isinstance(a, ast.BinOp) and _json_text(a.left, named) for a in whole)
            if (whole and (name in ("write_text", "write_bytes") or name.lstrip("_").startswith("write") and not line)
                    or name == "dump" and getattr(getattr(c.func, "value", None), "id", "") == "json"):
                found.add(f.name)
    return found


def test_a_json_file_is_written_through_jsonfile_only():
    now = {f"{f.relative_to(ROOT / 'ccx').as_posix()}::{name}" for f in sorted((ROOT / "ccx").rglob("*.py"))
           if f.name != "jsonfile.py" for name in _whole_files(ast.parse(f.read_text(encoding="utf-8")))}
    assert len(now) > 5, "the check read almost nothing of ccx/"
    assert not sorted(now - OTHERS.keys()), (
        "these write a whole JSON file by themselves: use jsonfile.atomic_json (`cache=True` for what ccx can work out "
        "again). Only a file that ccx does not go by later belongs in OTHERS, with what it is")
    assert not sorted(OTHERS.keys() - now), "these do so no longer: take them off the list"


@pytest.mark.parametrize("text, found", [
    ("f.write_text(json.dumps(x))", True), ("t = json.dumps(x)\n    f.write_text(t + 'x')", True),
    ("fh.write(json.dumps(x))", True), ("_write(f, json.dumps(x, indent=1) + '\\n')", True), ("t = json.dumps(x)\n    _write(f, t)", True),
    ("with f.open('a') as out:\n        out.write(json.dumps(x))", False), ("n = name(json.dumps(x))\n    _write(n, x)", False),
    ("with open(f, 'w') as out:\n        out.write(json.dumps(x) + '\\n')", True),
    ("with open('a.json', 'w') as out:\n        out.write(json.dumps(x))", True),
    ("with f.open('x') as out:\n        out.write(json.dumps(x) + '\\n')", True),
    ("with f.open(mode='w') as out:\n        out.write(json.dumps(x) + '\\n')", True), ("json.dump(x, f)", True), ("f.write_bytes(_dumps(x).encode())", True),
    ("f.write_text('hello')", False), ("log.write(json.dumps(x) + '\\n')", False), ("atomic_json(f, x)", False)])
def test_what_the_check_sees(text, found):
    assert _whole_files(ast.parse(f"def go():\n    {text}\n")) == ({"go"} if found else set())


WRITER = """
import sys
from pathlib import Path
from ccx.jsonfile import atomic_json
n = 0
while True:
    n += 1
    atomic_json(Path(sys.argv[1]), {"who": sys.argv[2], "n": n, "rows": [sys.argv[2]] * 20000})
    print(n, flush=True)
"""


def _writer(f: Path, who: str):
    return subprocess.Popen([sys.executable, "-c", WRITER, str(f), who], cwd=ROOT, stdout=subprocess.PIPE, text=True)


def _whole(f: Path) -> dict:
    d, why = jsonfile.read_json(f)
    assert not why and d["rows"] == [d["who"]] * 20000
    return d


def test_killed_in_the_middle_of_writing_it_is_whole(tmp_path):
    f = tmp_path / "a.json"
    for i in range(5):
        w = _writer(f, "a")
        try:
            w.stdout.readline()                  # one is there: from now on there is always one
            time.sleep(0.013 * i)
        finally:
            w.kill()
            w.wait()
            w.stdout.close()
        assert _whole(f)["n"] >= 1


def test_two_processes_write_it_at_the_same_time(tmp_path):
    f = tmp_path / "a.json"
    both = [_writer(f, x) for x in "ab"]
    try:
        for w in both:
            w.stdout.readline()
        for _ in range(100):
            _whole(f)
        assert [w.poll() for w in both] == [None, None]          # neither failed over the other one or over the reader
    finally:
        for w in both:
            w.kill()
            w.wait()
            w.stdout.close()


@pytest.mark.parametrize("cache", [False, True])
def test_a_full_disk_leaves_the_file_as_it_was(tmp_path, monkeypatch, cache):
    f = tmp_path / "here" / "a.json"
    jsonfile.atomic_json(f, {"n": 1})
    real = Path.open

    def full(self, *a, **kw):
        out = real(self, *a, **kw)
        return _Full(out) if self.name.endswith(".tmp") else out
    monkeypatch.setattr(Path, "open", full)
    with pytest.raises(OSError):
        jsonfile.atomic_json(f, {"n": 2}, cache=cache)
    monkeypatch.undo()
    assert jsonfile.read_json(f) == ({"n": 1}, "") and os.listdir(f.parent) == ["a.json"]


class _Full:
    def __init__(self, f):
        self.f = f

    def write(self, text):
        self.f.write(text[:3])
        raise OSError(errno.ENOSPC, "No space left on device")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()


def test_only_what_can_be_done_without_is_not_waited_for(tmp_path, monkeypatch):
    waited, real = [], os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (waited.append(fd), real(fd)))
    jsonfile.atomic_json(tmp_path / "a.json", {}, cache=True)
    assert not waited
    jsonfile.atomic_json(tmp_path / "a.json", {})
    assert len(waited) == 1


@pytest.mark.parametrize("number, written", [(errno.EINVAL, True), (errno.EIO, False)])
def test_a_disk_that_cannot_be_waited_for_is_written_all_the_same(tmp_path, monkeypatch, number, written):
    """Some network and user-made file systems have no fsync; a failing disk is something else."""
    f = tmp_path / "here" / "a.json"
    jsonfile.atomic_json(f, {"n": 1})

    def no(fd):
        raise OSError(number, "fsync")
    monkeypatch.setattr(os, "fsync", no)
    if written:
        jsonfile.atomic_json(f, {"n": 2})
    else:
        with pytest.raises(OSError):
            jsonfile.atomic_json(f, {"n": 2})
    assert jsonfile.read_json(f) == ({"n": 2 if written else 1}, "") and os.listdir(f.parent) == ["a.json"]


def test_what_is_written_is_read_back(tmp_path):
    f = tmp_path / "new" / "a.json"
    for value in ({"名字": "桌面"}, {"a file name that is no text": "\udcff"}):
        for cache in (False, True):
            jsonfile.atomic_json(f, value, cache=cache)
            assert jsonfile.read_json(f) == (value, "")
            assert f.read_bytes().endswith(b"\n") and b"\r" not in f.read_bytes()


def test_not_there_is_not_the_same_as_cannot_be_read(tmp_path):
    f = tmp_path / "a.json"
    assert jsonfile.read_json(f) == (None, "")
    for bad in (b"", b'{"half', b"\xff\xfe", b"[" * 200000, b"[1]"):
        f.write_bytes(bad)
        value, why = jsonfile.read_json(f)
        assert value is None and why, bad[:20]
    assert jsonfile.read_json(f, list) == ([1], "")
    f.write_bytes(b"\xef\xbb\xbf" + json.dumps({"n": 1}).encode())      # an editor's byte order mark
    assert jsonfile.read_json(f) == ({"n": 1}, "")
    f.unlink()
    f.mkdir()
    assert jsonfile.read_json(f)[1]


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a right there")
def test_a_link_that_leads_nowhere_cannot_be_read(tmp_path):
    (tmp_path / "a.json").symlink_to(tmp_path / "gone")
    assert "link" in jsonfile.read_json(tmp_path / "a.json")[1]


def test_one_that_is_open_in_a_reader_is_written_all_the_same(tmp_path):
    """Windows refuses to replace it for that moment."""
    import threading
    f = tmp_path / "a.json"
    jsonfile.atomic_json(f, {"n": 1})
    with f.open(encoding="utf-8") as reader:
        threading.Timer(0.3, reader.close).start()
        jsonfile.atomic_json(f, {"n": 2})
    assert jsonfile.read_json(f) == ({"n": 2}, "")


def test_a_start_clears_what_a_killed_write_left(tmp_path):
    from ccx.config import Paths
    from ccx.statefiles import clear_left
    p = Paths(tmp_path)
    old, young, other = (p.state / x for x in ("a.json." + "0" * 32 + ".tmp", "ways/b.json." + "1" * 32 + ".tmp", "mine.tmp"))
    theirs = p.state / "agent-home" / ("t.json." + "2" * 32 + ".tmp")
    for f in (old, young, other, theirs, p.state / "resources" / old.name, p.state / "ways" / "w-1" / "trees" / old.name,
              p.runs / "r1" / old.name):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{", encoding="utf-8")
        if f is not young:
            os.utime(f, (time.time() - 2 * jsonfile.LEFT_S,) * 2)
    clear_left(p)
    assert sorted(f.name for f in p.state.rglob("*.tmp")) == sorted([young.name, other.name, theirs.name])
    assert not list(p.runs.rglob("*.tmp"))


def test_doctor_names_the_files_that_cannot_be_read(tmp_path):
    from ccx.config import Paths
    from ccx import statefiles
    p = Paths(tmp_path)
    for f in (p.state / "trial.json", p.state / "resources" / "a.json", p.runs / "r1" / "run.json", p.runs / "r1" / "undo.json"):
        jsonfile.atomic_json(f, {"n": 1})
    for f in (p.state / "agent-home" / "t.json", p.state / "ability.json"):       # another program's; made again by the next command
        f.parent.mkdir(exist_ok=True)
        f.write_text('{"half', encoding="utf-8")
    assert statefiles.row(p) == ("ok", "4 looked at, each can be read")
    jsonfile.atomic_json(p.state / "ways" / "w-1" / "pipeline.json", {})
    assert statefiles.row(p)[1].startswith("5 looked at")
    for f in (p.state / "resources" / "a.json", p.runs / "r1" / "undo.json"):
        f.write_text('{"half', encoding="utf-8")
    state, said = statefiles.row(p)
    assert state == "WARN" and said.startswith("2 cannot be read") and "a.json" in said and "undo.json" in said
