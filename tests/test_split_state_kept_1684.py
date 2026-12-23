"""#1684 (#1548): what task-split learned is not thrown away when its state file is damaged: `record` starts again from
the priors, but the damaged file is kept beside the new one and named. One that cannot be read is not written over."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SPLIT = Path(__file__).resolve().parent.parent / "skills" / "task-split" / "scripts" / "split_plan.py"
RUNG = "codex:gpt-6.1-sol:medium"
DAMAGED = {
    "cut off": b'{"ln_h50": {"a:b:c"',
    "empty": b"",
    "not utf-8": b'{"ln_h50": {"a:b:\xff": 3.0}, "n": {}}',
    "a list": b"[1, 2]",
    "learned times of another kind": b'{"ln_h50": [], "n": {}}',
    "a time that is text": json.dumps({"ln_h50": {RUNG: "3"}, "n": {RUNG: 1}}).encode(),
    "a time out of reach": json.dumps({"ln_h50": {RUNG: 1e6}, "n": {RUNG: 1}}).encode(),
    "a count that is null": json.dumps({"ln_h50": {RUNG: 3.0}, "n": {RUNG: None}}).encode(),
    "nested too deep": b"[" * 200_000,
}


def split(home, *args):
    return subprocess.run([sys.executable, str(SPLIT), *args], capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "TASK_SPLIT_HOME": str(home)}, timeout=60)


def record(home):
    return split(home, "record", "--rung", RUNG, "--minutes", "30", "--ok", "1")


@pytest.mark.parametrize("content", DAMAGED.values(), ids=DAMAGED)
def test_a_damaged_state_file_is_kept_before_it_is_replaced(tmp_path, content):
    f = tmp_path / "state.json"
    f.write_bytes(content)
    r = record(tmp_path)
    assert r.returncode == 0, r.stderr
    [kept] = tmp_path.glob("state.json.bad-*")
    assert kept.read_bytes() == content
    assert kept.name in r.stderr and "Traceback" not in r.stderr
    assert json.loads(f.read_text(encoding="utf-8"))["n"] == {RUNG: 1}
    r = record(tmp_path)                                   # a sound file again: nothing more is set aside
    assert "bad-" not in r.stderr and len(list(tmp_path.glob("state.json.bad-*"))) == 1
    assert json.loads(f.read_text(encoding="utf-8"))["n"] == {RUNG: 2}


def test_looking_at_a_damaged_file_says_so_and_leaves_it(tmp_path):
    f = tmp_path / "state.json"
    f.write_bytes(DAMAGED["cut off"])
    r = split(tmp_path, "show")
    assert r.returncode == 0 and "damaged" in r.stderr
    assert [x.name for x in tmp_path.glob("state*")] == ["state.json"] and f.read_bytes() == DAMAGED["cut off"]


def test_two_damaged_files_in_one_second_are_both_kept(tmp_path):
    f = tmp_path / "state.json"
    for content in (DAMAGED["cut off"], DAMAGED["a list"]):
        f.write_bytes(content)
        assert record(tmp_path).returncode == 0
    assert sorted(x.read_bytes() for x in tmp_path.glob("state.json.bad-*")) == sorted(
        [DAMAGED["cut off"], DAMAGED["a list"]])


def test_what_was_learned_and_fields_not_known_here_stay(tmp_path):
    f = tmp_path / "state.json"
    f.write_text(json.dumps({"ln_h50": {"a:b:c": 3.0}, "n": {"a:b:c": 4}, "later": {"x": 1}}), encoding="utf-8")
    assert record(tmp_path).returncode == 0
    got = json.loads(f.read_text(encoding="utf-8"))
    assert got["ln_h50"]["a:b:c"] == 3.0 and got["n"] == {"a:b:c": 4, RUNG: 1} and got["later"] == {"x": 1}


def loaded(tmp_path, monkeypatch):
    import importlib.util
    monkeypatch.setenv("TASK_SPLIT_HOME", str(tmp_path))
    spec = importlib.util.spec_from_file_location("split_kept", SPLIT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_file_put_there_after_the_damaged_one_was_read_is_kept_too(tmp_path, monkeypatch):
    mod = loaded(tmp_path, monkeypatch)
    f = tmp_path / "state.json"
    f.write_bytes(DAMAGED["cut off"])
    whole = json.dumps({"ln_h50": {"a:b:c": 3.0}, "n": {"a:b:c": 4}}).encode()
    real = mod.horizon

    def an_older_copy_writes_now(rung):
        f.write_bytes(whole)
        return real(rung)

    monkeypatch.setattr(mod, "horizon", an_older_copy_writes_now)
    mod.record(RUNG, 30, True)
    assert [x.read_bytes() for x in tmp_path.glob("state.json.bad-*")] == [whole]


def test_a_file_that_cannot_be_moved_aside_is_not_written_over(tmp_path, monkeypatch):
    mod = loaded(tmp_path, monkeypatch)
    f = tmp_path / "state.json"
    f.write_bytes(DAMAGED["cut off"])

    def refused(*_a, **_k):
        raise PermissionError("in use")

    monkeypatch.setattr(mod.os, "replace", refused)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        mod.record(RUNG, 30, True)
    assert f.read_bytes() == DAMAGED["cut off"]
    assert [x.name for x in tmp_path.glob("state*")] == ["state.json"]
