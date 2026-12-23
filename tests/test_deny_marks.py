"""What a guarded Codex run leaves on files on Windows, and taking it back. A stand-in for icacls, and the real one on
Windows with another group; only made-up files."""
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import ccx.delegate  # noqa: F401  (loads ccx.agents first)
from ccx import credential_guard, deny_marks
from ccx.commands.records import cmd_config
from ccx.config import paths


@pytest.fixture
def acl(monkeypatch):
    """{file: its entries}; `stuck` files refuse a change, `dumb` ones do not say."""
    entries, stuck, dumb, asked = {}, set(), set(), []

    def icacls(path, *more):
        asked.append((path, *more))
        if path in dumb:
            return SimpleNamespace(returncode=5, stdout=b"Access is denied.")
        if "/remove:d" in more and path not in stuck:
            entries[path] = [x for x in entries.get(path, []) if deny_marks.GROUP not in x or "(DENY)" not in x]
        lines = [f"{path} NT AUTHORITY\\SYSTEM:(F)", *entries.get(path, [])]
        return SimpleNamespace(returncode=0, stdout="\n".join(lines).encode())
    monkeypatch.setattr(deny_marks, "_icacls", icacls)
    return SimpleNamespace(entries=entries, stuck=stuck, dumb=dumb, asked=asked)


DENY, READ = rf"PC\{deny_marks.GROUP}:(DENY)(R)", rf"PC\{deny_marks.GROUP}:(RX)"


def fake(tmp_path, *names):
    out = []
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("FAKE", encoding="utf-8")
        out.append(tmp_path / name)
    return out


def test_only_what_ccx_caused_is_taken_back(tmp_path, acl):
    key, own, a, b = fake(tmp_path, "key.json", "own.json", "db/x.sqlite", "db/y.txt")
    acl.entries[own] = [DENY]                              # there before ccx
    state = tmp_path / "state"
    names = [key.as_posix(), own.as_posix(), f"{a.parent.as_posix()}/*.sqlite*"]
    deny_marks.remember(state, names)
    wal, = fake(tmp_path, "db/x.sqlite-wal")               # made while the job ran
    acl.entries.update({f: [READ, DENY] for f in (key, a, wal)})
    deny_marks.remember(state, names)                      # the next job sees ccx's own entries: still ccx's
    assert deny_marks.take_back(state) == {"removed": 3, "left": [str(own)], "failed": []}
    assert acl.entries == {key: [READ], a: [READ], wal: [READ], own: [DENY]}
    assert not any(b in x for x in acl.asked)
    assert deny_marks.take_back(state) == {}               # nothing written down any more


def test_what_fails_stays_written_down_and_a_missing_file_does_not(tmp_path, acl):
    key, gone = fake(tmp_path, "key.json", "gone.json")
    state = tmp_path / "state"
    deny_marks.remember(state, [key.as_posix(), gone.as_posix()])
    acl.entries[key] = [DENY]
    acl.stuck.add(key)
    gone.unlink()
    assert deny_marks.take_back(state) == {"removed": 0, "left": [], "failed": [str(key)]}
    acl.stuck.clear()
    assert deny_marks.take_back(state) == {"removed": 1, "left": [], "failed": []}


def test_when_windows_does_not_say_the_file_is_left_alone(tmp_path, acl):
    key, = fake(tmp_path, "key.json")
    acl.dumb.add(key)
    deny_marks.remember(tmp_path / "state", [key.as_posix()])
    acl.dumb.clear()
    acl.entries[key] = [DENY]
    assert deny_marks.take_back(tmp_path / "state") == {"removed": 0, "left": [str(key)], "failed": []}
    assert acl.entries[key] == [DENY]


def test_a_whole_folder_and_an_unreadable_note(tmp_path, acl):
    inside, = fake(tmp_path, "secrets/in.txt")
    state = tmp_path / "state"
    deny_marks.remember(state, [inside.parent.as_posix()])
    acl.entries[inside.parent] = [DENY]
    (state / "credential-guard" / "0.json").write_text("{", encoding="utf-8")
    got = deny_marks.take_back(state)
    assert got["removed"] == 1 and [Path(x).name for x in got["failed"]] == ["0.json"]
    assert (inside.parent, "/remove:d", deny_marks.GROUP, "/T", "/C", "/Q") in acl.asked


@pytest.mark.parametrize("windows", [True, False])
def test_a_guarded_codex_run_writes_down_what_it_names(tmp_path, acl, monkeypatch, windows):
    from ccx.runners import Invocation
    monkeypatch.setattr(credential_guard, "IS_WINDOWS", windows)
    key, = fake(tmp_path, "key.json")
    argv = ["codex", "exec", "-c", 'sandbox_mode="read-only"', "-c", 'windows.sandbox="elevated"', "-"]
    cfg = {"security": {"credential_guard": True, "credential_dirs": [str(key)]}}
    credential_guard.protect("codex", Invocation(argv, "", tmp_path), cfg, tmp_path, dict(os.environ), tmp_path / "state")
    notes = [json.loads(f.read_text(encoding="utf-8")) for f in (tmp_path / "state").rglob("*.json")]
    assert ({"path": key.resolve().as_posix(), "before": False} in notes) is windows
    assert windows or not notes


def test_switching_the_guard_off_takes_them_back(tmp_path, acl, capsys):
    key, = fake(tmp_path, "key.json")
    state = paths().state
    deny_marks.remember(state, [key.as_posix()])
    acl.entries[key] = [DENY]

    def config(key, value):
        assert cmd_config(SimpleNamespace(config_cmd="set", key=key, value=value)) == 0
        return json.loads(capsys.readouterr().out)
    assert config("security.credential_guard", "true") == {"security.credential_guard": True}
    assert config("security.env_scrub", "false") == {"security.env_scrub": False} and acl.entries[key] == [DENY]
    assert config("security.credential_guard", "false") == {
        "security.credential_guard": False, "codex_deny_entries": {"removed": 1, "left": [], "failed": []}}
    assert config("security.credential_guard", "false") == {"security.credential_guard": False}


@pytest.mark.skipif(os.name != "nt", reason="Windows permissions")
def test_with_the_real_icacls(tmp_path, monkeypatch):
    monkeypatch.setattr(deny_marks, "GROUP", "Guests")     # a group every Windows has; Codex's is there only with Codex
    key, own, inside = fake(tmp_path, "a key.json", "own.json", "secrets/deep/in.txt")
    deny = lambda f, right="(R)": subprocess.run(["icacls", str(f), "/deny", f"Guests:{right}"], capture_output=True)  # noqa: E731
    if deny(own).returncode:
        pytest.skip("this Windows names the group otherwise")
    deny_marks.remember(tmp_path / "state", [f.as_posix() for f in (key, own, tmp_path / "secrets")])
    deny(key)
    deny(tmp_path / "secrets", "(OI)(CI)(R)")
    assert deny_marks.marked(key) and deny_marks.marked(inside)
    assert deny_marks.take_back(tmp_path / "state") == {"removed": 2, "left": [str(own)], "failed": []}
    assert deny_marks.marked(key) is False and deny_marks.marked(inside) is False and deny_marks.marked(own)
