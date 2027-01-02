"""What ccx keeps in mind to be quicker changes no answer: the settings it parsed, what git said of a config file, whether an
acceptance command is weak, the short lines of the page. And `scripts/perf.py`, which measures it, makes up a past that
ccx reads as its own."""
import gc
import itertools
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from ccx import apijobs, config, context_share, gitconfig, ledger, nested, readscope, sessionguard  # noqa: E402
from ccx.jsonfile import atomic_json  # noqa: E402


def test_the_same_toml_is_parsed_once_and_each_reader_gets_its_own(monkeypatch):
    asked = []
    real = config.tomllib.loads
    monkeypatch.setattr(config.tomllib, "loads", lambda text: asked.append(text) or real(text))
    text = "[a]\nb = [1, 2]  # only here\n"
    first = config.parsed_toml(text)
    first["a"]["b"].append(3)
    assert config.parsed_toml(text.encode()) == {"a": {"b": [1, 2]}}
    assert config.parsed_toml(text + "c = 1\n") == {"a": {"b": [1, 2], "c": 1}}
    assert len(asked) == 2
    for _ in range(2):                                  # a mistake is told each time
        with pytest.raises(config.tomllib.TOMLDecodeError):
            config.parsed_toml("[a")


def test_settings_changed_meanwhile_are_seen(tmp_path):
    p = config.Paths(tmp_path)
    p.settings.parent.mkdir(parents=True, exist_ok=True)
    for n in (3, 4):
        p.settings.write_text(f"[run]\nmax_usd = {n}\n", encoding="utf-8")
        assert config.load_config(p)["run"]["max_usd"] == n


@pytest.fixture
def git_calls(monkeypatch):
    calls, real = [], subprocess.run
    monkeypatch.setattr(gitconfig.subprocess, "run", lambda argv, **k: calls.append(argv) or real(argv, **k))
    monkeypatch.setattr(gitconfig, "_SAID", {})
    return calls


def test_git_is_asked_once_about_a_config_file_that_stays_as_it_is(tmp_path, git_calls):
    f = tmp_path / "config"
    f.write_bytes(b"[user]\n\tname = a\n[core]\n\tbare\n")
    first = gitconfig._read(f)
    assert first == {"user.name": ["\na"], "core.bare": [""]}
    first["user.name"].append("changed by its reader")
    assert gitconfig._read(f) == {"user.name": ["\na"], "core.bare": [""]}
    assert len(git_calls) == 1
    f.write_bytes(b"[user]\n\tname = b\n[core]\n\tbare\n")            # as long as before
    assert gitconfig._read(f)["user.name"] == ["\nb"]
    f.unlink()
    assert gitconfig._read(f) == {}


def test_git_is_asked_each_time_when_the_config_includes_another_file(tmp_path, git_calls):
    f, other = tmp_path / "config", tmp_path / "other"
    f.write_bytes(b"[Include]\n\tpath = other\n")
    for name in (b"a", b"b"):
        other.write_bytes(b"[user]\n\tname = " + name + b"\n")
        assert gitconfig._read(f)["user.name"] == ["\n" + name.decode()]


@pytest.mark.skipif(not Path("/proc/self/cwd").exists(), reason="Linux")
def test_git_is_asked_each_time_where_a_link_leads_every_program_elsewhere(tmp_path, git_calls, monkeypatch):
    """As the hooks are (test_git_hooks_hold_1674): `/proc/self/cwd` is another folder for ccx than for git."""
    monkeypatch.chdir(tmp_path)
    plain, f = tmp_path / "plain", tmp_path / "config"
    plain.write_bytes(b"[user]\n\tname = a\n")
    assert gitconfig._read(plain) == {"user.name": ["\na"]}
    f.symlink_to("/proc/self/cwd/plain")
    assert gitconfig._read(f) is None and len(git_calls) == 2
    f.unlink()
    f.symlink_to(plain)
    assert gitconfig._read(f) == {"user.name": ["\na"]} and len(git_calls) == 2


def test_a_large_config_is_left_to_git(tmp_path, git_calls, monkeypatch):
    monkeypatch.setattr(gitconfig, "HOOK_BYTES", 10)
    monkeypatch.setattr(gitconfig, "_bytes", lambda path: pytest.fail("read"))
    f = tmp_path / "config"
    f.write_bytes(b"[user]\n\tname = a\n")
    assert gitconfig._read(f) == gitconfig._read(f) == {"user.name": ["\na"]} and len(git_calls) == 2


def test_a_config_that_says_it_is_empty_is_left_to_git(tmp_path, git_calls, monkeypatch):
    """Files that the system makes up say so, whatever is in them; one of them never ends."""
    monkeypatch.setattr(gitconfig, "_bytes", lambda path: pytest.fail("read"))
    (tmp_path / "config").touch()
    assert gitconfig._read(tmp_path / "config") == {} and len(git_calls) == 1


def test_a_config_git_cannot_read_is_asked_about_again(tmp_path, git_calls):
    f = tmp_path / "config"
    f.write_bytes(b"[user\n")
    assert [gitconfig._read(f), gitconfig._read(f)] == [None, None]
    assert len(git_calls) == 2


def _made_up(rng, p):
    """Runs with and without a check in their row, some with one in run.json only, judged or not, twice or probably."""
    rows, right = [], rng.choice([.5, .85])
    for i in range(rng.randrange(1, 14)):
        rid, cwd, cmd = f"r{i}", rng.choice(["/t/a", "/t/b"]), rng.choice(["pytest -q", "make test"])
        row, check = {"run_id": rid, "cwd": cwd}, {"cmd": cmd, "passed": rng.random() < .8}
        where = rng.randrange(4)
        if where == 0:
            row["check"] = {**check, "key": ledger.check_key(cmd, cwd)[0]}
        elif where == 1:
            row["check"] = check
        (p.runs / rid).mkdir(parents=True)
        (p.runs / rid / "run.json").write_text(json.dumps({"run_id": rid, **({"check": check} if where == 2 else {})}), encoding="utf-8")
        rows.append(row)
        rows += [{"type": "verify", "run_id": rid, "ok": rng.random() < right, "soft": rng.random() < .2} for _ in range(rng.randrange(3))]
    return rows


def test_a_weak_check_is_the_one_check_trust_calls_weak(tmp_path):
    rng, weak = random.Random(7), 0
    for n in range(300):
        p = config.Paths(tmp_path / str(n))
        rows = _made_up(rng, p)
        for cmd, cwd in itertools.product(["pytest -q", "make  test"], ["/t/a", "/t/b"]):
            whole = ledger.check_trust(rows, p).get(ledger.check_key(cmd, cwd)[0])
            want = whole if whole and whole["weak"] else None
            assert ledger.weak_check(rows, p, cmd, cwd) == want
            weak += want is not None
    assert weak > 20


def test_no_old_record_of_right_work_is_read_while_few_were_judged_wrong(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "load_run", lambda *a: pytest.fail("read"))
    check, rows = {"cmd": "pytest -q", "passed": True}, [{"run_id": "a", "cwd": "/t/a"}, {"type": "verify", "run_id": "a", "ok": True}]
    assert ledger.weak_check(rows, config.Paths(tmp_path), "pytest -q", "/t/a") is None
    for n in range(5):                                  # one of five wrong is not yet too many
        rows += [{"run_id": f"b{n}", "cwd": "/t/a", "check": check}, {"type": "verify", "run_id": f"b{n}", "ok": n > 0}]
    assert ledger.weak_check(rows, config.Paths(tmp_path), "pytest -q", "/t/a") is None


def test_a_line_of_the_page_is_the_same_the_second_time():
    key = "sk-" + "a1B2" * 10
    for text in (f"use {key} here\nand there", "x" * 3000, "", None, "commit " + "0123456789abcdef" * 2 + "01234567"):
        for size, commits in itertools.product((80, 12), (False, True)):
            assert apijobs.line(text, size, commits) == apijobs.line(text, size, commits) == apijobs._line(str(text or ""), size, commits)
    assert key not in apijobs.line(f"use {key} here", 80)


def test_the_past_that_the_measurement_makes_up_is_read_by_ccx(tmp_path, monkeypatch):
    import perf
    monkeypatch.setattr(perf.tempfile, "mkdtemp", lambda prefix, dir: str((tmp_path / prefix).mkdir() or tmp_path / prefix))
    p = perf.Place("t", Path(__file__).resolve().parents[1], 6)
    runs = [r for r in perf.rowsof(p) if r["run_id"] < perf.time.strftime("%Y%m%d")]
    assert len(runs) == 6 and len({r["run_id"] for r in runs}) == 6 and len({r["cwd"] for r in runs}) == 2
    wrote = [r for r in runs if r["mode"] == "write"]
    assert {r["label"] for r in runs if r["label"]} == {f"review:{r['run_id']}" for r in wrote}
    for r in runs:
        assert json.loads((p.hub / "ccx" / "runs" / r["run_id"] / "run.json").read_text(encoding="utf-8"))["run_id"] == r["run_id"]
    shown = json.loads(p.ccx("show", wrote[0]["run_id"]).out)
    assert shown["assessment"]["decision"] == "accepted" and shown["assessment"]["review"] == "passed"


@pytest.fixture
def hub(tmp_path):
    p = config.Paths(tmp_path)
    p.runs.mkdir(parents=True)
    p.ledger.parent.mkdir(parents=True, exist_ok=True)
    return p


def test_sessions_asked_for_by_name_are_as_when_all_are_read(hub):
    """What is left out may only be other sessions, and damaged records of runs that gave no sign of life."""
    rng, sids = random.Random(11), [f"0000000{n}-aaaa" for n in range(6)]
    for n in range(160):
        d = hub.runs / f"r{n:03}"
        d.mkdir()
        text = json.dumps({"state": rng.choice(["running", "finished"]), "session_id": rng.choice([*sids, None]),
                           "attempts": [{"session_id": rng.choice(sids)}]})
        if (how := rng.randrange(8)) < 7:
            (d / "run.json").write_text(text[:-9] if how == 0 else text, encoding="utf-8")
        if rng.random() < .7:
            (d / "beat").touch()
            if rng.random() < .8:
                os.utime(d / "beat", (1e9, 1e9))
    busy, unsure, quiet = sessionguard.running_sessions(hub)
    assert busy and unsure and quiet
    for few in (sids[:1], sids[2:4], ["none-of-them"]):
        some, doubt, rest = sessionguard.running_sessions(hub, of=set(few))
        assert some & set(few) == busy & set(few) and doubt == unsure and set(rest) <= set(quiet)
    assert sessionguard.running_sessions(hub, of={"a b"}) == (busy, unsure, quiet)      # no plain name: all are read


def test_rows_read_again_are_those_in_the_ledger(hub, monkeypatch):
    asked, real = [], ledger.read_row
    monkeypatch.setattr(ledger, "read_row", lambda line: asked.append(line) or real(line))

    def rows():
        asked.clear()
        got = ledger.written(hub)
        assert got == [r for line in ledger._all_lines(hub) if (r := real(line)) is not None]
        return len(asked)
    assert rows() == 0
    line = '{"run_id": "%s"}\n'
    hub.ledger.write_text(line % "a" + "damaged\n" + line % "b", encoding="utf-8")
    assert (rows(), rows()) == (3, 0)
    with open(hub.ledger, "a", encoding="utf-8") as f:
        f.write((line % "c")[:-3])                      # still being written
    assert rows() == 1
    with open(hub.ledger, "a", encoding="utf-8") as f:
        f.write((line % "c")[-3:])
    assert rows() == 4
    hub.ledger.write_text(line % "x" + line % "b", encoding="utf-8")                  # put in order by somebody
    assert rows() == 2


def test_rows_handed_out_twice_are_as_written_after_their_use(hub):
    rows = _made_up(random.Random(5), hub)
    hub.ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    for cmd in {r["check"]["cmd"] for r in rows if (r.get("check") or {}).get("cmd")}:
        ledger.weak_check(ledger.written(hub), hub, cmd, None)
    context_share._sub_sessions(hub)
    assert ledger.written(hub) is ledger.written(hub)
    assert ledger.written(hub) == [json.loads(json.dumps(r)) for r in rows]


def test_a_job_that_runs_again_is_seen(hub, monkeypatch):
    name, read = time.strftime("%Y%m%d-%H%M%S-abcd"), []
    (hub.runs / name).mkdir()
    real = ledger.read_record
    monkeypatch.setattr(ledger, "read_record", lambda f: read.append(f) or real(f))
    for state in ("finished", "running", "stopped", "running", "stopped"):           # the last ones are of one length
        atomic_json(hub.runs / name / "run.json", {"run_id": name, "state": state})
        read.clear()
        for _ in range(2):
            assert [r["run_id"] for r in nested.look(hub)[0]] == [name] * (state == "running")
        assert len(read) == 1 + (state == "running")    # one that is over: not again
    (hub.runs / name / "run.json").write_text("{", encoding="utf-8")
    assert nested.look(hub) == ([], [f"the record of job {name}"])
    atomic_json(hub.runs / name / "run.json", {"run_id": name, "state": "finished"})
    assert nested.look(hub) == ([], []) and list(nested._over) == [name]
    (hub.runs / name / "run.json").unlink()
    assert nested.look(hub) == ([], []) and not nested._over            # gone: not kept in mind either


def test_a_record_that_is_being_replaced_is_waited_for(hub, monkeypatch):
    """Windows refuses to say anything of a file while another takes its place; read_record then tries again."""
    name, real, no = time.strftime("%Y%m%d-%H%M%S-abcd"), os.stat, []
    (hub.runs / name).mkdir()
    atomic_json(hub.runs / name / "run.json", {"run_id": name, "state": "running"})

    def stat(f, *a, **k):
        if str(f).endswith("run.json") and not no:
            no.append(f)
            raise PermissionError(13, "in use")
        return real(f, *a, **k)
    monkeypatch.setattr(nested.os, "stat", stat)
    assert [r["run_id"] for r in nested.look(hub)[0]] == [name] and no


def test_python_looks_for_rubbish_again_after_the_records_are_read():
    assert gc.isenabled()
    with pytest.raises(KeyError), readscope.gathering():
        with readscope.gathering():
            assert not gc.isenabled()
        assert not gc.isenabled()
        raise KeyError
    assert gc.isenabled()
    gc.disable()
    try:
        with readscope.gathering():
            pass
        assert not gc.isenabled()                       # off before: it stays so
    finally:
        gc.enable()


def test_it_does_so_too_when_two_read_at_once(monkeypatch):
    """The second asked whether it was on while the first was at it, and switched it off after the first had switched
    it on again: it stayed off for good."""
    asked, left = threading.Event(), threading.Event()

    def disable():
        if threading.current_thread() is second:
            asked.set()
            left.wait(5)
        gc.disable()

    def read():
        with readscope.gathering():
            pass
    second = threading.Thread(target=read)
    monkeypatch.setattr(readscope, "gc", SimpleNamespace(isenabled=gc.isenabled, enable=gc.enable, disable=disable))
    with readscope.gathering():
        second.start()
        asked.wait(.3)
    left.set()
    second.join()
    try:
        assert gc.isenabled()
    finally:
        gc.enable()
