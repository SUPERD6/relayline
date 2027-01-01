"""What ccx keeps in mind to be quicker changes no answer: the settings it parsed, what git said of a config file, whether an
acceptance command is weak, the short lines of the page. And `scripts/perf.py`, which measures it, makes up a past that
ccx reads as its own."""
import itertools
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from ccx import apijobs, config, gitconfig, ledger  # noqa: E402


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
