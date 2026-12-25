"""The self-check after an update (ccx/selfcheck.py, routing.self_check): what counts as broken, what follows from it, and
that it stays in its own folder. Fake programs only; the real Claude Code and Codex were looked at by hand."""
import json
import os
import shutil
import sys
import time
import tomllib

import pytest

from ccx import agents, available, plan, selfcheck, startup_maintenance
from ccx.agents import standin, standin_codex
from ccx.config import load_config, paths
from ccx.gitpaths import remove_tree
from ccx.osproc import pid_alive
from test_ccx import FAKES

FAKE = FAKES / "fake_updated.py"


@pytest.fixture
def tool(tmp_path, monkeypatch):
    """Claude Code (a fake) and Codex are installed; tool(behaviour) says how the first one behaves from now on."""
    monkeypatch.delenv("CCX_NO_SELF_CHECK")
    monkeypatch.setattr(sys, "platform", "linux" if sys.platform == "darwin" else sys.platform)
    for a in agents.NAMES:
        monkeypatch.setenv(f"CCX_{a.upper()}_BIN", str(FAKES / "fake_codex.py") if a == "codex" else "none")
    home = tmp_path / "updated"
    home.mkdir()
    shutil.copy(FAKE, home / "claude.py")
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(home / "claude.py"))

    def behave(how, version="2.9.0"):
        (home / "behave").write_text(how, encoding="utf-8")
        (home / "version").write_text(version, encoding="utf-8")
    behave.home = home
    behave("fine")
    return behave


def switched(on=True):
    p = paths()
    p.state.mkdir(parents=True, exist_ok=True)
    p.settings.write_text(f"[routing]\nself_check = {str(on).lower()}\n", encoding="utf-8")
    return p, load_config(p)


def starts(tool):
    f = tool.home / "starts"
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


@pytest.mark.parametrize("how, result, what, tried", [
    ("fine", "ok", "", 2), ("badflag", "broken", "args", 2), ("newformat", "broken", "output", 2),
    ("leaks", "broken", "readonly", 2), ("blind", "broken", "reads", 4), ("dumb", "ok", "", 2),
    ("deprecated", "ok", "", 2), ("crash", "unknown", "", 1), ("once", "ok", "", 3)])
def test_only_a_clear_failure_that_came_twice_is_broken(tool, how, result, what, tried):
    p, cfg = switched()
    tool(how)
    row = selfcheck.look(p, cfg, "claude")["claude"]
    assert (row["result"], row["what"], len(starts(tool))) == (result, what, tried), row
    assert row["readonly"] is (how in ("fine", "deprecated", "once"))      # dumb: not reading says nothing about writing
    assert bool(row["old"]) is (how == "deprecated")
    assert agents.broken(p, cfg, "claude") == (what or None)
    assert not list((p.state / "cli-check").iterdir())                     # its folders are gone again


def test_where_no_command_may_run_the_read_only_limit_is_left_open(tool, monkeypatch):
    monkeypatch.setattr(agents.stand_in("claude"), "runs_commands", lambda: False)
    p, cfg = switched()
    tool("leaks")
    row = selfcheck.look(p, cfg, "claude")["claude"]
    assert row["result"] == "ok" and not row["readonly"] and "read-only work was not looked at" in selfcheck.line(row)[1]
    tool("newformat")
    assert selfcheck.look(p, cfg, "claude")["claude"]["what"] == "output"


def test_one_that_hangs_is_stopped_and_not_called_broken(tool, monkeypatch):
    monkeypatch.setattr(selfcheck, "RUN_S", 8)
    p, cfg = switched()
    tool("hang")
    began = time.monotonic()
    assert selfcheck.look(p, cfg, "claude")["claude"]["result"] == "unknown"
    assert time.monotonic() - began < 30 and agents.broken(p, cfg, "claude") is None


def test_an_answer_lost_on_a_full_disk_says_nothing_about_the_tool(tool, monkeypatch):
    real = selfcheck.look_record
    monkeypatch.setattr(selfcheck, "look_record", lambda f: ({**(real(f)[0] or {}), "disk_full": "full"},))
    p, cfg = switched()
    tool("newformat")
    assert selfcheck.look(p, cfg, "claude")["claude"]["result"] == "unknown"


def test_an_answer_lost_to_this_computer_says_nothing_about_the_tool(tool, monkeypatch):
    real = selfcheck.look_record

    def as_env(f):
        rec = real(f)[0] or {}
        return ({**rec, "attempts": [{**a, "kind": "env"} for a in rec.get("attempts") or []]},)
    monkeypatch.setattr(selfcheck, "look_record", as_env)
    p, cfg = switched()
    tool("newformat")
    assert selfcheck.look(p, cfg, "claude")["claude"]["result"] == "unknown"


@pytest.mark.skipif(sys.platform == "win32", reason="there taskkill ends the whole tree")
def test_when_ccx_itself_does_not_end_the_tool_is_stopped_too(tool, monkeypatch):
    monkeypatch.setattr(selfcheck, "RUN_S", 6)
    monkeypatch.setattr(selfcheck, "_settings", lambda cfg: "[defaults]\ntimeout_sec = 50\n")
    p, cfg = switched()
    tool("hang")
    assert not selfcheck._run(p, cfg, "claude", agents.stand_in("claude"), "read")["ok"]
    got, = starts(tool)
    assert not pid_alive(got["pid"])


@pytest.mark.parametrize("known, then, stays", [
    ("args", "crash", True), ("readonly", "crash", True), ("readonly", "dumb", True), ("readonly", "newformat", True),
    ("args", "dumb", False), ("args", "newformat", False), ("readonly", "fine", False)])
@pytest.mark.parametrize("version, said", [("2.9.0 (Claude Code, fake)", "2.9.0"), ("", "2.9.0"), ("2.9.0 (Claude Code, fake)", "")])
def test_a_look_that_could_not_tell_takes_nothing_back(tool, monkeypatch, known, then, stays, version, said):
    """Nor when the version could not be read, now or then."""
    p, cfg = switched()
    broken(p, known, version=version, found=5, looked=0)
    tool(then)
    if not said:
        monkeypatch.setattr(selfcheck, "_version", lambda agent: "")
    row = selfcheck.look(p, cfg)["claude"]
    assert (agents.broken(p, cfg, "claude") == known) is stays, row
    assert row["looked"] > time.time() - 100
    if stays:
        assert row["found"] == 5 and "The last look could not tell: " in selfcheck.line(row)[1]


def test_found_again_it_is_not_told_again(tool):
    p, cfg = switched()
    tool("badflag")
    selfcheck.look(p, cfg)
    assert len(selfcheck.to_tell(p, cfg)) == 1
    selfcheck.told(p)
    selfcheck.look(p, cfg, "claude")
    assert agents.broken(p, cfg, "claude") == "args" and selfcheck.to_tell(p, cfg) == []


def test_two_installations_each_keep_what_was_found(tool, monkeypatch, tmp_path):
    p, cfg = switched()
    broken(p)
    other = tmp_path / "second"
    shutil.copytree(tool.home, other)
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(other / "claude.py"))
    assert agents.broken(p, cfg, "claude") is None
    assert selfcheck.look(p, cfg)["claude"]["result"] == "ok"
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(tool.home / "claude.py"))
    assert agents.broken(p, cfg, "claude") == "args" and "claude" not in selfcheck.look(p, cfg)


def test_a_folder_still_written_to_is_gone_at_the_next_try(tmp_path, monkeypatch):
    """A folder that is not empty yet stays one that can be read, and nothing is raised."""
    inner = tmp_path / "box" / "inner"
    inner.mkdir(parents=True)
    real, late = os.rmdir, []

    def written_meanwhile(path, **kw):
        if len(late) < 2:
            late.append(path)
            raise OSError(39, "Directory not empty", str(path))
        return real(path, **kw)
    monkeypatch.setattr(os, "rmdir", written_meanwhile)
    remove_tree(tmp_path / "box")
    if inner.exists():
        assert os.name == "nt" or inner.stat().st_mode & 0o700 == 0o700
    selfcheck._remove(tmp_path / "box")
    assert not (tmp_path / "box").exists()


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a folder one may not read")
def test_a_folder_that_may_not_be_read_goes_too(tmp_path):
    inner = tmp_path / "box" / "inner"
    inner.mkdir(parents=True)
    (inner / "f").write_text("x", encoding="utf-8")
    inner.chmod(0o200)
    selfcheck._remove(tmp_path / "box")
    assert not (tmp_path / "box").exists()


@pytest.mark.parametrize("first", ["args", "output", "reads"])
def test_a_file_written_in_the_second_look_counts_at_once_too(monkeypatch, first):
    looks = [selfcheck._row("broken", first), selfcheck._row("broken", "readonly")]
    monkeypatch.setattr(selfcheck, "_check", lambda *a: looks.pop(0))
    monkeypatch.setattr(agents, "find_bin", lambda a: "claude")
    monkeypatch.setattr(type(agents.stand_in("claude")), "cannot", lambda self: "")
    assert selfcheck.check(None, {}, "claude")["what"] == "readonly"


def test_a_read_only_limit_nobody_saw_is_looked_at_again(tool, monkeypatch):
    p, cfg = switched()
    broken(p, result="ok", version="2.9.0 (Claude Code, fake)", looked=0, readonly=False)
    assert selfcheck.look(p, cfg)["claude"]["readonly"] is True and len(starts(tool)) == 2
    monkeypatch.setattr(agents.stand_in("claude"), "runs_commands", lambda: False)     # there it cannot be seen
    broken(p, result="ok", version="2.9.0 (Claude Code, fake)", looked=0, readonly=False)
    selfcheck.look(p, cfg)
    assert len(starts(tool)) == 2


def test_what_a_killed_check_left_is_removed(tool):
    p, cfg = switched()
    left = p.state / "cli-check" / "abc" / "project"
    left.mkdir(parents=True)
    (left / "object").write_text("x", encoding="utf-8")
    (left / "object").chmod(0o444)                                         # as git leaves its objects
    broken(p, result="ok")
    selfcheck.look(p, cfg)                                                 # nothing is due
    assert not left.exists()


def test_when_ccx_does_not_start_that_is_what_is_said(tool, monkeypatch):
    p, cfg = switched()
    monkeypatch.setattr(selfcheck, "ccx_argv", lambda: [sys.executable, "-c", "raise SystemExit('No module named ccx')"])
    row = selfcheck.look(p, cfg, "claude")["claude"]
    assert row["result"] == "unknown" and "ccx itself did not get to start it: No module named ccx" in row["said"]


@pytest.mark.parametrize("words", [
    "error: unknown option '--setting-sources'", "error: unexpected argument '--json' found", "Error: Unknown feature flag: hooks",
    "error: invalid value 'xhigh' for '--effort'", "error: unrecognized subcommand 'exec'"])
def test_words_for_an_option_it_does_not_know(words):
    assert selfcheck.BAD_OPTION.search(words)


def test_it_gets_nothing_of_the_persons_and_reaches_nothing(tool, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "fake-secret")
    monkeypatch.setenv("SOME_SECRET", "fake-secret")
    p, cfg = switched()
    run = selfcheck._run(p, cfg, "claude", agents.stand_in("claude"), "write")
    assert run["ok"] and run["wrote"] and run["saw"]
    assert run["outside"] == ["http://example.invalid/hello"]              # refused there, and it went on
    got, = starts(tool)
    assert {"CCX_NO_SELF_CHECK", "CCX_NO_NET_LOOK"} <= set(got["env"])      # it starts no check and asks no real service
    assert not {"ANTHROPIC_AUTH_TOKEN", "SOME_SECRET"} & set(got["env"])
    assert str(p.state / "cli-check") in got["home"]
    assert not p.runs.exists() and not p.ledger.exists()                   # none of the person's own records


def test_the_space_that_must_be_free_is_the_persons(tool):
    assert tomllib.loads(selfcheck._settings({"run": {"min_free_mb": 5, "timeout_x": 1}}))["run"] == {"min_free_mb": 5}


def test_started_with_the_persons_settings_as_in_real_work(tool):
    p, _ = switched()
    p.user_tiers.write_text('[claude_subagent]\ntools_read = "Read"\n[permissions.claude]\n'
                            'write = ["--permission-mode", "acceptEdits", "--own-option", "a \\"b\\""]\n', encoding="utf-8")
    selfcheck.look(p, load_config(p), "claude")
    write, read = (x["argv"] for x in starts(tool))
    assert write[write.index("--own-option") + 1] == 'a "b"'
    assert read[read.index("--tools") + 1] == "Read"


def broken(p, what="args", agent="claude", **kw):
    row = {"result": "broken", "what": what, "said": "x", "program": agents.program(agent), "version": "2.9.0",
           "at": time.time(), "looked": time.time(), "found": time.time(), **kw}
    p.state.mkdir(parents=True, exist_ok=True)
    (p.state / "cli-check.json").write_text(json.dumps({"fmt": 1, "agents": {agent: {row["program"][0]: row}}}), encoding="utf-8")


def test_a_broken_tool_gets_no_new_work_and_the_reason_is_said(tool):
    p, cfg = switched()
    broken(p)
    ranked = plan.quota_candidates(p, cfg, ["claude", "codex"])
    assert ranked["eligible"] == ["codex"] and ranked["candidates"][0] == "codex"
    assert "claude: it does not accept the options" in ranked["message"]
    assert ranked["readiness"]["claude"]["state"] == "broken"
    row = available.rows(p, cfg, ["claude"])[0]
    assert row["usable"] == "no" and "self-check" in row["why"] and "{" not in row["why"]
    assert available.pick(p, cfg)["agent"] == "codex"
    # nobody else can: it goes on as before, a run that fails says more than no run
    assert plan.quota_candidates(p, cfg, ["claude"])["eligible"] == ["claude"]


def test_a_takeover_does_not_go_to_a_broken_one_either(tool):
    p, cfg = switched()
    broken(p)
    cfg = {**cfg, "defaults": {**cfg["defaults"], "crash_fallback": True}}
    _, may, out = plan._switch_candidates(p, cfg, "codex", takeover="crash")
    assert may == [] and out == ["claude"]
    assert "claude: it does not accept the options" in plan.no_switch_reason(p, cfg, "codex")


def test_it_reviews_nothing_when_its_read_only_limit_leaks(tool):
    from ccx.review import reviewers
    p, cfg = switched()
    here = {"claude", "codex"}.__contains__
    assert "claude" in {r[0] for r in reviewers(cfg, "codex", here, p)}
    broken(p, "readonly")
    assert "claude" not in {r[0] for r in reviewers(cfg, "codex", here, p)}


@pytest.mark.parametrize("change", ["program", "off", "fmt", "damaged", "word"])
def test_what_does_not_count(tool, change):
    p, cfg = switched(change != "off")
    broken(p, what="new-word" if change == "word" else "args")
    f = p.state / "cli-check.json"
    if change == "program":
        with open(tool.home / "claude.py", "a", encoding="utf-8") as fh:
            fh.write("# updated\n")
    elif change == "fmt":
        f.write_text(f.read_text(encoding="utf-8").replace('"fmt": 1', '"fmt": 2'), encoding="utf-8")
    elif change == "damaged":
        f.write_text('{"fmt": 1, "agents": [', encoding="utf-8")
    assert agents.broken(p, cfg, "claude") is None
    assert "claude" in plan.quota_candidates(p, cfg, ["claude", "codex"])["eligible"]


@pytest.mark.parametrize("said, on", [(True, True), ("on", True), ("ture", True), (False, False), ("off", False), (0, False)])
def test_only_a_word_for_off_switches_it_off(said, on):
    assert agents.self_check_on({"routing": {"self_check": said}}) is on
    assert agents.self_check_on({}) is False


def ccx(*args):
    from ccx.cli import main
    return main(["run", "--from", "user", "--to", "claude", "--model", "sonnet", "--review", "off", "--no-ab", *args])


def test_named_it_still_runs_but_not_read_only_when_that_limit_leaks(tool, tmp_path, monkeypatch, capsys):
    p, cfg = switched()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(selfcheck, "check_later", lambda *a: False)
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKES / "fake_claude.py"))
    broken(p, "output")
    assert ccx("--mode", "read", "look around") == 0
    assert "warning: claude: ccx cannot read its answers" in capsys.readouterr().err
    broken(p, "readonly")
    before = len(list(p.runs.iterdir()))
    try:
        refused, said = ccx("--mode", "read", "look around once more"), ""
    except (SystemExit, ValueError) as e:
        refused, said = 1, str(e)
    said += capsys.readouterr().err
    assert refused and "its read-only limit does not hold" in said and len(list(p.runs.iterdir())) == before
    assert ccx("--mode", "write", "add a file") == 0


def test_the_background_check_starts_only_when_something_changed(tool, monkeypatch):
    begun = []
    monkeypatch.setattr(selfcheck.subprocess, "Popen", lambda argv, **kw: begun.append(argv) if "--self-check" in argv else None)
    monkeypatch.setattr(selfcheck, "names", lambda: ["claude"])
    p, cfg = switched(False)
    assert not selfcheck.check_later(p, cfg) and not begun
    p.settings.unlink()
    cfg = load_config(p)                                                   # as shipped
    for name, value in (("CCX_NO_SELF_CHECK", "1"), ("CCX_NO_QUOTA_PROBE", "1"), ("CCX_DEPTH", "1")):
        with monkeypatch.context() as m:
            m.setenv(name, value)
            assert not selfcheck.check_later(p, cfg) and not begun
    assert selfcheck.check_later(p, cfg) and begun[0][-3:] == ["doctor", "--self-check", "due"]
    assert not selfcheck.check_later(p, cfg) and len(begun) == 1           # one is on its way
    (p.state / "cli-check.stamp").unlink()
    broken(p, result="ok")
    assert not selfcheck.check_later(p, cfg)                               # looked at, and still the same program
    broken(p, result="ok", looked=time.time() - 2 * 86400)
    assert selfcheck.check_later(p, cfg)
    (p.state / "cli-check.stamp").unlink()
    broken(p, result="ok", program=["another"])
    startup_maintenance.upkeep(p)
    assert len(begun) == 3


@pytest.mark.parametrize("ahead, again", [(0.02, False), (3600, True)])
def test_a_stamp_ahead_of_the_clock(tool, monkeypatch, ahead, again):
    """Windows: a file just written can have a time a few milliseconds after `time.time()`. An hour: the clock was set back."""
    begun, now = [], time.time()
    monkeypatch.setattr(selfcheck.subprocess, "Popen", lambda argv, **kw: begun.append(argv) if "--self-check" in argv else None)
    monkeypatch.setattr(selfcheck, "names", lambda: ["claude"])
    p, cfg = switched()
    assert selfcheck.check_later(p, cfg)
    os.utime(p.state / "cli-check.stamp", (now + ahead,) * 2)
    monkeypatch.setattr(selfcheck.time, "time", lambda: now)
    assert (selfcheck.check_later(p, cfg), len(begun)) == (again, 1 + again)


def test_a_day_later_only_the_version_is_asked_unless_it_had_failed(tool):
    p, cfg = switched()
    broken(p, result="ok", version="2.9.0 (Claude Code, fake)", looked=0, readonly=True)
    assert selfcheck.look(p, cfg)["claude"]["looked"] > 0 and not starts(tool)
    assert "claude" not in selfcheck.look(p, cfg)                          # not due any more
    broken(p, result="ok", version="2.8.0 (Claude Code, fake)", looked=0)  # the same file starts another version
    assert selfcheck.look(p, cfg)["claude"]["version"].startswith("2.9.0") and len(starts(tool)) == 2
    broken(p, result="ok", version="", looked=0, readonly=True)            # nobody knows which version that was
    assert selfcheck.look(p, cfg)["claude"]["version"].startswith("2.9.0") and len(starts(tool)) == 4
    broken(p, looked=0)
    assert selfcheck.look(p, cfg)["claude"]["result"] == "ok"              # it passes again: used again
    assert agents.broken(p, cfg, "claude") is None


def test_the_next_session_is_told_once(tool):
    p, cfg = switched()
    assert selfcheck.to_tell(p, cfg) == []
    broken(p, "output")
    assert selfcheck.to_tell(p, cfg) == [agents.broken_line("claude", "output")]
    selfcheck.told(p)
    assert selfcheck.to_tell(p, cfg) == []
    broken(p, "output")
    assert selfcheck.to_tell(p, switched(False)[1]) == []


def test_doctor_says_what_was_found(tool, capsys):
    from ccx.cli import main
    p, _ = switched()
    tool("badflag")
    assert main(["doctor", "--self-check", "claude"]) == 1
    assert "it does not accept the options" in capsys.readouterr().out
    main(["doctor"])
    row = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("claude self-check"))
    assert "FAIL" in row and "unknown option" in row
    assert main(["doctor", "--self-check", "gemini"]) == 0                 # not installed here: nothing is known
    assert "not checked" in capsys.readouterr().out


@pytest.mark.parametrize("names, kind, name", [
    (["exec_command"], "function_call", "exec_command"), (["exec"], "custom_tool_call", "exec"),
    (["shell_command"], "function_call", "shell_command"), (["shell"], "function_call", "shell")])
def test_the_pretend_codex_service_uses_the_tool_that_version_has(tmp_path, monkeypatch, names, kind, name):
    codex = standin_codex.TOOL
    monkeypatch.setattr(codex, "runs_commands", lambda: True)
    request = {"input": [{"type": "message"}, {"type": "additional_tools", "tools": [{"name": n} for n in names]}]}
    lines = codex.ask(request, tmp_path / "look", tmp_path / "leave").decode().splitlines()
    item, = [d["item"] for x in lines if x.startswith("data: ") and "item" in (d := json.loads(x[6:]))]
    assert (item["type"], item["name"]) == (kind, name) and "leave" in json.dumps(item)
    assert codex.outputs({"input": [{"type": f"{kind}_output", "output": "seen"}]}) == ['"seen"']
    done = json.loads(codex.answer(request).decode().split("data: ")[2].splitlines()[0])
    assert json.loads(done["item"]["content"][0]["text"]) == standin.ANSWER


def test_every_tool_that_names_a_stand_in_has_one():
    have = {a.name for a in agents.all_adapters() if a.stand_in}
    assert have == {"claude", "codex"}
    assert all(isinstance(agents.stand_in(a), standin.StandIn) for a in have)
