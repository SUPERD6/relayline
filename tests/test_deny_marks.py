"""What a guarded Codex run leaves on files on Windows, and taking it back. A stand-in for icacls, and the real one on
Windows with another group; only made-up files."""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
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


DENY, READ, INHERITED = (rf"PC\{deny_marks.GROUP}:{x}" for x in ("(DENY)(R)", "(RX)", "(I)(DENY)(R)"))


def fake(tmp_path, *names):
    out = []
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("FAKE", encoding="utf-8")
        out.append(str(tmp_path / name))
    return out


def said(removed, left=(), failed=(), not_there=()):
    return {"removed": sorted(removed), "left": list(left), "failed": list(failed), "not_there": list(not_there)}


def note(state):
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted((state / "credential-guard").glob("*.json"))]


def test_only_what_ccx_caused_is_taken_back(tmp_path, acl):
    key, own, a, b, old = fake(tmp_path, "key.json", "own.json", "db/x.sqlite", "db/y.txt", "db/old.sqlite")
    acl.entries[own], acl.entries[old] = [DENY], [DENY]                          # there before ccx
    state = tmp_path / "state"
    names = [Path(key).as_posix(), Path(own).as_posix(), f"{Path(a).parent.as_posix()}/*.sqlite*"]
    deny_marks.remember(state, names)
    wal, = fake(tmp_path, "db/x.sqlite-wal")               # made while the job ran
    acl.entries.update({f: [READ, DENY] for f in (key, a, wal)})
    deny_marks.remember(state, names)                      # the next job sees ccx's own entries: still ccx's
    assert deny_marks.take_back(state) == said([key, a, wal], left=sorted([own, old]))
    assert acl.entries == {key: [READ], a: [READ], wal: [READ], own: [DENY], old: [DENY]}
    assert not any(b in x for x in acl.asked)
    acl.entries[key] = [DENY]                              # a job that was still running
    assert deny_marks.take_back(state)["removed"] == [key]


def test_a_named_folder_keeps_what_its_files_had(tmp_path, acl):
    inside, plain = fake(tmp_path, "secrets/own.json", "secrets/deep/in.txt")
    folder = str(tmp_path / "secrets")
    acl.entries[inside] = [DENY]
    deny_marks.remember(tmp_path / "state", [Path(folder).as_posix()])
    acl.entries[folder], acl.entries[plain] = [DENY], [INHERITED]
    assert deny_marks.take_back(tmp_path / "state") == said([folder])
    assert acl.entries[inside] == [DENY] and acl.entries[folder] == []
    assert [x[1:] for x in acl.asked if len(x) > 1] == [("/remove:d", deny_marks.GROUP, "/Q")]     # nothing below it


def test_a_new_path_for_a_file_ccx_marked_does_not_make_it_somebody_elses(tmp_path, acl):
    key, own = fake(tmp_path, "s/key.json", "s/own.json")
    acl.entries[own] = [DENY]
    state, folder = tmp_path / "state", (tmp_path / "s").as_posix()
    deny_marks.remember(state, [Path(key).as_posix(), Path(own).as_posix()])
    acl.entries[key] = [DENY]
    deny_marks.remember(state, [f"{folder}/*.json"])        # named again later, by a pattern
    assert deny_marks.take_back(state) == said([key], left=[own])


def test_what_fails_is_listed_and_can_be_done_again(tmp_path, acl):
    key, gone = fake(tmp_path, "key.json", "gone.json")
    state = tmp_path / "state"
    deny_marks.remember(state, [Path(key).as_posix(), Path(gone).as_posix()])
    acl.entries[key] = [DENY]
    acl.stuck.add(key)
    os.unlink(gone)
    assert deny_marks.take_back(state) == said([], failed=[key], not_there=[Path(gone).as_posix()])
    acl.stuck.clear()
    assert deny_marks.take_back(state) == said([key], not_there=[Path(gone).as_posix()])
    (state / "credential-guard" / "0.json").write_text("{", encoding="utf-8")
    assert [Path(x).name for x in deny_marks.take_back(state)["failed"]] == ["0.json"]


def test_when_windows_does_not_say_the_file_is_left_alone(tmp_path, acl):
    key, = fake(tmp_path, "key.json")
    acl.dumb.add(key)
    deny_marks.remember(tmp_path / "state", [Path(key).as_posix()])
    acl.dumb.clear()
    acl.entries[key] = [DENY]
    assert deny_marks.take_back(tmp_path / "state") == said([], left=[key])
    assert acl.entries[key] == [DENY]


def test_jobs_that_start_together_all_start_and_the_first_note_stands(tmp_path, acl, monkeypatch):
    files = fake(tmp_path, *(f"k{i}.json" for i in range(20)))
    state, names = tmp_path / "state", [Path(f).as_posix() for f in files]
    with ThreadPoolExecutor(8) as pool:
        for job in [pool.submit(deny_marks.remember, state, names) for _ in range(8)]:
            job.result()
    assert sorted(x["path"] for x in note(state)) == sorted(names) and not any(x["had"] for x in note(state))
    late, = fake(tmp_path, "late.json")

    def first(path):                                       # the other job writes its note while this one looks
        monkeypatch.setattr(deny_marks, "marked", lambda f: False)
        deny_marks.remember(state, [Path(late).as_posix()])
        return True
    monkeypatch.setattr(deny_marks, "marked", first)
    deny_marks.remember(state, [Path(late).as_posix()])
    assert next(x for x in note(state) if x["path"].endswith("late.json"))["had"] == []


def test_a_pattern_for_very_many_files_is_refused(tmp_path, acl, monkeypatch):
    monkeypatch.setattr(deny_marks, "MOST", 3)
    fake(tmp_path, *(f"s/{i}.env" for i in range(4)))
    with pytest.raises(ValueError, match="name the folder"):
        deny_marks.remember(tmp_path / "state", [f"{tmp_path.as_posix()}/s/*.env"])
    assert not acl.asked and not note(tmp_path / "state")
    deny_marks.remember(tmp_path / "none", [f"{tmp_path.as_posix()}/s/x*"])
    assert deny_marks.take_back(tmp_path / "none") == said([], not_there=[f"{tmp_path.as_posix()}/s/x*"])
    deny_marks.remember(tmp_path / "state", [f"{tmp_path.as_posix()}/s", f"{tmp_path.as_posix()}/s/1*"])


def test_half_a_note_is_not_kept(tmp_path, acl, monkeypatch):
    key, = fake(tmp_path, "key.json")

    def full(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(deny_marks.json, "dump", full)
    with pytest.raises(OSError, match="disk full"):
        deny_marks.remember(tmp_path / "state", [Path(key).as_posix()])
    assert not note(tmp_path / "state")


def test_a_pattern_with_a_star_in_the_middle(tmp_path, acl):
    a, b, c = fake(tmp_path, "s/one/token", "s/.two/token", "s/one/deep/x.env")
    base = (tmp_path / "s").as_posix()
    assert deny_marks._files(f"{base}/*/token") == sorted([a, b])
    assert {a, b, c} <= set(deny_marks._files(f"{base}/**"))
    assert deny_marks._files(f"{base}/**/*.env") == [c]
    there = credential_guard._there
    assert there(Path(base, "*", "token")) and there(Path(base, "**", ".env")) and not there(Path(base, "no", "*", "x"))


@pytest.mark.parametrize("windows", [True, False])
def test_a_guarded_codex_run_writes_down_what_it_names(tmp_path, acl, monkeypatch, windows):
    from ccx.runners import Invocation
    monkeypatch.setattr(credential_guard, "IS_WINDOWS", windows)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    key, = fake(tmp_path, "key.json")
    argv = ["codex", "exec", "-c", 'sandbox_mode="read-only"', "-c", 'windows.sandbox="elevated"', "-"]
    cfg = {"security": {"credential_guard": True, "credential_dirs": [key]}}
    credential_guard.protect("codex", Invocation(argv, "", tmp_path), cfg, tmp_path, dict(os.environ), tmp_path / "state")
    assert ({"path": Path(key).resolve().as_posix(), "had": []} in note(tmp_path / "state")) is windows
    assert windows or not (tmp_path / "state").exists()


def test_switching_the_guard_off_takes_them_back(tmp_path, acl, capsys):
    key, = fake(tmp_path, "key.json")
    state = paths().state
    deny_marks.remember(state, [Path(key).as_posix()])
    acl.entries[key] = [DENY]

    def config(key, value):
        assert cmd_config(SimpleNamespace(config_cmd="set", key=key, value=value)) == 0
        return json.loads(capsys.readouterr().out)
    assert deny_marks.take_back(tmp_path / "never") == {}
    assert config("security.credential_guard", "true") == {"security.credential_guard": True}
    assert config("security.env_scrub", "false") == {"security.env_scrub": False} and acl.entries[key] == [DENY]
    off = config("security.credential_guard", "false")
    assert off["codex_deny_entries"] == said([key]) and "again" in off["next"]
    assert config("security.credential_guard", "false")["codex_deny_entries"] == said([])


@pytest.mark.skipif(os.name != "nt", reason="Windows permissions")
def test_with_the_real_icacls(tmp_path, monkeypatch):
    monkeypatch.setattr(deny_marks, "GROUP", "Guests")     # a group every Windows has; Codex's is there only with Codex
    key, own, inside = fake(tmp_path, "a key.json", "own.json", "secrets/deep/in.txt")
    folder = str(tmp_path / "secrets")

    def deny(f, right="(R)"):
        return subprocess.run(["icacls", f, "/deny", f"Guests:{right}"], capture_output=True).returncode

    def shown(f):
        return b"(DENY)" in subprocess.run(["icacls", f], capture_output=True).stdout
    if deny(own):
        pytest.skip("this Windows names the group otherwise")
    deny_marks.remember(tmp_path / "state", [Path(f).as_posix() for f in (key, own, folder)])
    assert not deny(key) and not deny(folder, "(OI)(CI)(R)")
    assert deny_marks.marked(key) and shown(inside) and deny_marks.marked(inside) is False       # only inherited
    assert deny_marks.take_back(tmp_path / "state") == said([key, folder], left=[own])
    assert not shown(key) and not shown(folder) and not shown(inside) and shown(own)
