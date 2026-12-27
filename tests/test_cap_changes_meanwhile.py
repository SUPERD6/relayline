"""A spending cap that somebody lowers after a line with `--max-usd` was looked at, and before the piece starts, stays: that line was
let through as one that raises nothing. Fake CLIs only."""
import subprocess
import time

import pytest

from ccx import cli, listwake, onlyperson, queue
from ccx.agents import all_adapters
from ccx.commands import common, list_on
from ccx.config import paths
from test_ccx import FAKES


@pytest.fixture
def root(tmp_path, monkeypatch):
    for var in ["CCX_LEAD", *(k for ad in all_adapters() for k in ad.lead_env)]:         # the person types
        monkeypatch.delenv(var, raising=False)
    for name in ("codex", "claude"):
        monkeypatch.setenv(f"CCX_{name.upper()}_BIN", str(FAKES / f"fake_{name}.py"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls"))
    root = tmp_path / "demo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    monkeypatch.chdir(root)
    return root


def add(root, cap=10, line=()):
    assert cli.main(["q", "add", "one", "--brief", "one", "--to", "codex", "--mode", "read"]) == 0
    queue.update(root, "q1", max_usd=cap, **({"status": "failed", "failures": 1} if "--retry" in line else {}))


def meanwhile(monkeypatch, name, then):
    """Another window does `then` just after this one has looked."""
    looked = getattr(onlyperson, name)

    def look(a):
        said = looked(a)
        then()
        return said
    monkeypatch.setattr(onlyperson, name, look)


def calls(root):
    f = root.parent / "calls"
    return f.read_text(encoding="utf-8").count("\n") if f.exists() else 0


LINES = [["q", "run", "--once"], ["q", "run"], ["q", "resume"], ["q", "run", "--retry", "q1", "--force", "--reason", "again"]]


@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("typed", ["8", "0"])
def test_the_lower_cap_stays_and_nothing_starts(root, monkeypatch, capsys, line, typed):
    add(root, 10 if typed == "8" else 0, line)
    meanwhile(monkeypatch, "_lifts", lambda: queue.update(root, "q1", max_usd=5))
    cli.main([*line, "--max-usd", typed])
    it = queue.load(root)["items"]["q1"]
    assert (it["max_usd"], it["status"], calls(root)) == (5, "failed" if "--retry" in line else "todo", 0)
    assert "its spending cap is lower now" in capsys.readouterr().out


@pytest.mark.parametrize("line", LINES)
def test_what_the_person_agreed_to_is_done(root, monkeypatch, line):
    """More than it had: that was said (and asked, where the window is on), so a cap lowered meanwhile does not hold it back."""
    add(root, 5, line)
    meanwhile(monkeypatch, "_lifts", lambda: queue.update(root, "q1", max_usd=3))
    cli.main([*line, "--max-usd", "8"])
    assert queue.load(root)["items"]["q1"]["max_usd"] == 8 and calls(root)


@pytest.mark.parametrize("line", LINES)
def test_a_cap_that_is_as_it_was_is_no_reason(root, line):
    add(root, line=line)
    cli.main([*line, "--max-usd", "8"])
    assert queue.load(root)["items"]["q1"]["max_usd"] == 8 and calls(root)


@pytest.mark.parametrize("typed, was, now, kept", [("8", 10, 5, 5), ("0", 0, 5, 5), ("8", 5, 3, 8), ("8", 10, 10, 8)])
@pytest.mark.parametrize("line", [["q", "run"], ["q", "run", "--once"]])
def test_the_half_in_the_background_goes_by_what_was_looked_at_here(root, monkeypatch, line, typed, was, now, kept):
    add(root, was)
    begun = []
    monkeypatch.setattr(common, "detach", lambda args, log, env, **k: begun.append((args, env)))
    line = [*line, "--max-usd", typed]
    monkeypatch.setattr("sys.argv", ["ccx", *line, "--bg"])
    assert cli.main([*line, "--bg"]) == 0
    queue.update(root, "q1", max_usd=now)                       # before that half has looked
    for k, v in begun[0][1].items():
        monkeypatch.setenv(k, v)
    cli.main(line)
    assert (queue.load(root)["items"]["q1"]["max_usd"], bool(calls(root))) == (kept, kept == 8)


@pytest.mark.parametrize("was, now, kept", [(10, 5, 5), (10, 10, 8)])
def test_a_list_that_goes_on_by_itself_holds_to_it_too(root, monkeypatch, capsys, was, now, kept):
    add(root)
    queue.update(root, "q1", max_usd=None)                      # then it is the usual one
    assert cli.main(["config", "set", "run.max_usd", str(was)]) == cli.main(["q", "nod"]) == 0
    with monkeypatch.context() as m:
        meanwhile(m, "_lifts", lambda: cli.main(["config", "set", "run.max_usd", str(now)]))
        if kept == 8:
            m.setattr("ccx.commands.workqueue._one", lambda it, *a, **k: {"id": it["id"], "status": "todo", "skipped": "later"})
        cli.main(["q", "run", "--max-usd", "8"])
    assert not calls(root)
    e, begun = listwake.begun(paths(), root), []
    monkeypatch.setattr(common, "detach", lambda args, log, env, **k: begun.append((args, env)))
    list_on.start(paths(), root, e, {"at": time.time(), "why": "news", "n": 1, "said": e["said"]})
    [(args, env)] = begun
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    capsys.readouterr()
    cli.main(args)
    assert ("its spending cap is lower now" in capsys.readouterr().out) is (kept == 5)
    assert (queue.load(root)["items"]["q1"].get("max_usd") or 5, bool(calls(root))) == (kept, kept == 8)


def test_the_parts_of_a_piece_keep_the_lower_one_too(root, monkeypatch):
    add(root)
    assert queue.add_split(root, queue.load(root)["items"]["q1"], [{"title": x, "brief": x, "deps": []} for x in "ab"]) == ["q2", "q3"]
    queue.update(root, "q1", cap_of=10, cap_of_at=time.time())
    meanwhile(monkeypatch, "_lifts", lambda: queue.update(root, "q1", cap_of=5, cap_of_at=time.time()))
    cli.main(["q", "run", "--once", "--max-usd", "8"])
    q = queue.load(root)
    assert (q["items"]["q1"]["cap_of"], queue.shared_cap(q, q["items"]["q2"], None)) == (5, 5)
