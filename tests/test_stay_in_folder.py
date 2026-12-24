"""[claude_subagent] stay_in_folder: what a Claude sub-agent is started with. What Claude Code then lets through was
measured with a real one and a stand-in model (docs/advanced.md); no CLI is started here."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import b3_capture as B  # noqa: E402

import ccx.runners  # noqa: E402,F401  (as in test_read_deny_write_734.py: enter as the product does)
from ccx import delegate, stayin  # noqa: E402
from ccx.agents import claude_start  # noqa: E402

ON = "[claude_subagent]\nstay_in_folder = true\n"
NEW = (2, 1, 355)


@pytest.fixture(autouse=True)
def claude_2_1_355(monkeypatch):
    monkeypatch.delenv("CCX_CLAUDE_SETTINGS", raising=False)
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.355 (Claude Code)")


def start(mode="write", extra=ON, **kw):
    got = B.capture("claude", mode, tiers_extra=extra, **kw)
    return got["argv"]


def value(argv, flag):
    assert argv.count(flag) == 1
    return argv[argv.index(flag) + 1]


def rules(argv):
    return stayin._split(value(argv, "--allowed-tools"))


def narrowed(*perm, cfg=None, files=()):
    perm = list(perm)
    stayin.narrow(perm, cfg or {}, list(files))
    return perm


@pytest.mark.parametrize("mode", ["read", "write"])
def test_on_only_the_bare_file_tools_go_and_writes_outside_are_blocked(mode):
    off, on = start(mode, ""), start(mode)
    assert stayin.BARE & set(rules(off)) and not stayin.BARE & set(rules(on))
    assert [x for x in rules(off) if x not in stayin.BARE] == [x for x in rules(on) if not x.startswith("Read(")]
    assert value(on, "--tools") == value(off, "--tools")              # they still have the tools, for the folder
    was, now = json.loads(value(off, "--settings")), json.loads(value(on, "--settings"))
    assert "permissions" not in was and now.pop("permissions") == {"blockWritesOutsideWorkingDirectories": True}
    assert now.keys() == was.keys()
    assert value(on, "--permission-mode") == value(off, "--permission-mode")
    assert [x for x in off if x == "--disallowed-tools"] == [x for x in on if x == "--disallowed-tools"]
    if mode == "read":
        assert value(on, "--disallowed-tools") == value(off, "--disallowed-tools")


def test_off_is_the_default_and_codex_is_not_touched():
    assert not stayin.wanted({})
    stayin.check({})
    argv = B.capture("codex", "write", tiers_extra=ON)["argv"]
    assert not {"--add-dir", "--allowed-tools", "--settings"} & set(argv)


def test_what_ccx_itself_tells_the_sub_agent_to_read_can_be_read(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "c"))
    got = value(narrowed("--allowed-tools", "Read", files=[tmp_path / "hub" / "MEMORY.md"]), "--allowed-tools")
    assert got.count("Read(//") == 2 and "/hub/MEMORY.md)" in got and "/c/skills/**)" in got
    assert any(x.endswith("/MEMORY.md)") for x in rules(start())) and any("guidance.md)" in x for x in rules(start()))


def test_a_folder_becomes_claudes_rule_or_is_refused(tmp_path):
    for path, rule in (("/srv/my notes/", "Read(//srv/my notes/**)"), ("D:/shared", "Read(//d/shared/**)"), ("D:/", "Read(//d/**)"),
                       ("/a(b)", ""), ("/a[1]", ""), ("/a*", ""), ("//server/share", "")):
        assert stayin._rule(path) == rule, path
    assert stayin.also_read({"claude_subagent": {"also_read": [str(tmp_path)]}}) == [stayin._rule(str(tmp_path))]
    for bad in ("shared", str(tmp_path / "a(b)")):
        with pytest.raises(ValueError, match="also_read.*full path"):
            stayin.also_read({"claude_subagent": {"also_read": [bad]}})
    with pytest.raises(ValueError, match="list of folders"):
        stayin.also_read({"claude_subagent": {"also_read": "D:/x"}})


@pytest.mark.parametrize("wrong, says", [(ON + 'also_read = ["shared"]\n', "also_read"),
                                         (ON.replace("true", '"true"'), "true or false"), (ON.replace("true", "1"), "true or false")])
def test_a_setting_it_cannot_take_starts_nothing_and_leaves_nothing(monkeypatch, wrong, says):
    made = []
    monkeypatch.setattr(delegate.ledger, "new_run_id", lambda *a, **k: made.append(a))
    with pytest.raises(ValueError, match=says):
        start(extra=wrong)
    assert made == []


def test_every_way_the_tools_can_be_written(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "(c)"))      # no rule can hold that name: none is added
    kept = "Bash(git log:*) Read(//d/x/**) mcp__a__Read ReadMcp Bash(grep -rn Read  src) Bash(echo (Write) Read)"
    assert narrowed("--allowed-tools", f"Read,Write Edit(*) Grep(**) Read() Glob( * ) {kept}") == ["--allowed-tools", kept]
    assert narrowed("--allowedTools=Read Bash(ls:*)", "--bare") == ["--bare", "--allowed-tools", "Bash(ls:*)"]
    assert narrowed("--allowed-tools", "Bash(ls:*)", "Read", "Write", "--x", "1", "--allowedTools", "Edit", "Bash(git:*)") == \
        ["--x", "1", "--allowed-tools", "Bash(ls:*) Bash(git:*)"]
    assert narrowed("--allowed-tools", "Read") == [] == narrowed()
    # Claude Code does not count brackets: here it sees a bare Read and Write
    assert narrowed("--allowed-tools", 'Bash(grep "(" x) Read Bash(echo (a) Write b)') == ["--allowed-tools", 'Bash(grep "(" x) Bash(echo (a) b)']


def test_the_acceptance_command_stays_as_it_is_written():
    check = "grep -rn Read  src"
    assert f"Bash({check})" in rules(start(req_kw={"check": check}))


def a_repository(git):
    for d in ("objects", "refs"):
        (git / d).mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


def test_a_task_in_a_part_of_the_repository_may_use_the_rest_of_it(tmp_path, monkeypatch):
    assert "--add-dir" not in start(git_init=True)
    part = tmp_path / "home" / "part"
    part.mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    assert stayin.top_of(part) is None                                   # git passes over an empty one
    a_repository(tmp_path / ".git")
    between = tmp_path / "home" / ".claude" / "settings.json"
    between.parent.mkdir()
    between.write_text(json.dumps(allows("Read")), encoding="utf-8")     # a folder between the task's and the top
    assert "the repository's Claude settings allow more" in stayin.start([], {}, part, [])[0]
    between.replace(part / "x")
    above = tmp_path.parent / ".claude"                                  # above the top: not this repository's
    above.mkdir()
    (part / "x").replace(above / "settings.json")
    assert stayin.start([], {}, part, [])[0] == "on"
    (above / "settings.json").unlink()
    above.rmdir()
    more = stayin.start([], {}, part, [])[1]
    assert more == {"stay_in": (tmp_path.resolve(),)}
    from ccx.agents.claude import claude_invocation
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(Path(__file__).parent / "fakes" / "fake_claude.py"))   # CI has no claude
    argv = claude_invocation(model="m", effort="low", perm=[], cwd=part, prompt="x", run_dir=tmp_path, **more).argv
    assert value(argv, "--add-dir") == str(tmp_path.resolve()) and argv[argv.index("--add-dir") + 2].startswith("--")
    for home in (tmp_path, tmp_path / "home"):                          # a home folder kept in git, or one under it
        monkeypatch.setattr(Path, "home", lambda home=home: home)
        assert stayin.start([], {}, part, [])[1] == {"stay_in": ()}
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "other")
    a_repository(part / ".git")                                         # its own top
    assert stayin.top_of(part.resolve()) is None


def test_the_record_says_what_is_not_held():
    assert stayin.holds([], NEW) == "on"
    assert "2.1.314, this is 2.1.300" in stayin.holds([], (2, 1, 300)) and "unknown version" in stayin.holds([], None)
    for perm in (["--dangerously-skip-permissions"], ["--permission-mode", "bypassPermissions"], ["--permission-mode=bypassPermissions"],
                 ["--permission-mode", "auto"], ["--settings", '{"permissions": {"defaultMode": "bypassPermissions"}}']):
        assert stayin.holds(perm, NEW).startswith(("partly: it does not hold reading", "off: it does not hold reading")), perm
    assert stayin.holds(["--dangerously-skip-permissions"], (2, 1, 300)).startswith("off: ")
    assert stayin.holds(["--output-format", "auto"], NEW) == "on"
    assert "--settings themselves" in stayin.holds(["--settings", "{}"], None) and "partly" in stayin.holds(["--settings=x.json"], NEW)


def test_a_run_says_and_records_what_is_not_held(monkeypatch, capsys):
    from ccx.leadview import ATTENTION, receipt_notes
    seen, inside, receipts = [], [], []
    real = delegate._write_record
    monkeypatch.setattr(delegate, "_write_record", lambda d, rec, *a, **k: (
        seen.append(rec.get("stay_in_folder")), inside.append(rec.get("stay_in_folder_inside")), receipts.append(delegate.compact(rec))
        if rec.get("state") == "finished" else None, real(d, rec, *a, **k))[3])
    start()
    assert seen[-1] == "on" and len(inside[-1]) == 1 and "stay_in_folder" not in capsys.readouterr().err
    assert "stay_in_folder" not in receipts[-1]
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.300 (Claude Code)")
    start()
    assert receipts[-1]["stay_in_folder"] == seen[-1] and "stay_in_folder" in ATTENTION        # the lead reads it too
    assert "stay_in_folder is partly" in " ".join(receipt_notes(receipts[-1]))
    assert "this is 2.1.300" in seen[-1] and capsys.readouterr().err.count("stay_in_folder is partly: it does not hold writing") == 1
    got = B.capture("codex", "write", tiers_extra=ON, results=[{"_kind": "quota"}], req_kw={"fallback": True})    # then Claude
    assert len(got["attempts_argv"]) == 2 and "--allowed-tools" in got["attempts_argv"][1]
    assert capsys.readouterr().err.count("stay_in_folder is partly: it does not hold writing") == 1
    got = B.capture("claude", "write", tiers_extra=ON, results=[{"_kind": "quota"}], req_kw={"fallback": True})   # then Codex
    assert len(got["attempts_argv"]) == 2 and "--allowed-tools" not in got["attempts_argv"][1]
    assert seen[-1] == "off: codex went on, and this setting is only for Claude" and inside[-1] is None
    assert capsys.readouterr().err.count("stay_in_folder is off: codex went on") == 1


def allows(*rules, **more):
    return {"permissions": {"allow": list(rules), **more}}


@pytest.mark.parametrize("data, said", [
    (allows("Read"), "allow Read"), (allows("Bash(ls)", "Grep(*)", "Read(~/x)"), "allow Grep(*), Read(~/x)"),
    (allows("Read(//srv/**)"), "allow Read(//srv/**)"), (allows("Edit(../x)"), "allow Edit(../x)"), (allows("Read( //srv/x)"), "allow Read( //srv/x)"), (allows("Read(D:/x)"), "allow Read(D:/x)"),
    (allows(additionalDirectories=["/srv"]), "count /srv as inside"), (allows(defaultMode="bypassPermissions"), "set the mode bypassPermissions"),
    (allows("Bash(git:*)", "Read(src/**)", "Read(./a)", 3, defaultMode="acceptEdits"), None), ({"permissions": {"allow": "Read"}}, None),
    ([], None), ({}, None)])
def test_what_other_settings_open_is_said(tmp_path, monkeypatch, data, said):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "c"))
    repo = tmp_path / "repo"
    for d in (tmp_path / "c", repo / ".claude"):
        d.mkdir(parents=True)
    said_of_repo = said and re.sub(r"allow .*", "allow more than the folder", said.replace("count /srv", "count other folders"))
    told = lambda **kw: stayin.start([], {}, repo, [], **kw)[0]  # noqa: E731
    assert told() == "on"
    monkeypatch.setenv("CCX_CLAUDE_SETTINGS", json.dumps(data) if isinstance(data, dict) else "{}")
    assert told() == (f"partly: it does not hold what is opened elsewhere: CCX_CLAUDE_SETTINGS {said}" if said else "on")
    monkeypatch.delenv("CCX_CLAUDE_SETTINGS")
    for file, who, words in ((tmp_path / "c" / "settings.json", "your Claude settings", said),
                             (repo / ".claude" / "settings.local.json", "the repository's Claude settings", said_of_repo)):
        file.write_text("// a comment\n" + json.dumps(data), encoding="utf-8")
        assert told() == (f"partly: it does not hold what is opened elsewhere: {who} {words}" if words else "on")
        file.write_text("{", encoding="utf-8")
        assert told().endswith(f"{who} could not be read")
        assert told(repo_settings=False) == ("on" if who == stayin.REPO else told())
        file.write_text("", encoding="utf-8")
        assert told() == "on"
        file.unlink()


def test_words_out_of_a_file_are_said_in_one_plain_line():
    odd = "Read(//a\nccx: warning: x\x1b[31m\u202e\ud800)"
    for who in (stayin.OWN, "CCX_CLAUDE_SETTINGS", stayin.REPO):
        for data in (allows(odd), allows(additionalDirectories=[odd])):
            said, = stayin.opened_by([], [(who, data)])
            assert said.isprintable() and said.encode() and ("ccx" in said) == (who != stayin.REPO)
    assert stayin.opened_by([], [(stayin.REPO, {"hooks": {"PreToolUse": []}})]) == [f"{stayin.REPO} have hooks, which can approve a tool"]
    assert stayin.opened_by([], [(stayin.OWN, {"hooks": {"PreToolUse": []}})]) == []


def test_settings_whose_permissions_are_no_table_do_not_stop_the_start(monkeypatch):
    monkeypatch.setenv("CCX_CLAUDE_SETTINGS", '{"permissions": ["Read"]}')
    assert json.loads(value(start(), "--settings"))["permissions"] == {"blockWritesOutsideWorkingDirectories": True}


def test_what_the_permissions_themselves_open_is_said(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    said = stayin.opened_by(["--add-dir", "/srv", "--allowed-tools", "Read", "Read(//srv/**) Bash(cat:*)", "--x"], [])
    assert said == ["your permissions add folders with --add-dir", "your permissions allow Read(//srv/**)"]
    assert stayin.opened_by(["--permission-mode", "dontAsk"], [(stayin.OWN, allows(defaultMode="auto"))]) == []


def test_a_repositorys_settings_count_only_where_claude_loads_them(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(stayin, "start", lambda perm, cfg, cwd, files, repo: seen.append(repo) or ("on", {"stay_in": ()}))
    start("write"), start("read"), start("read", ON + "read_ignore_repo_settings = false\n")
    monkeypatch.setattr(claude_start, "_claude_version", lambda: "2.1.315 (Claude Code)")      # leaving them out was not measured
    start("read")
    assert seen == [True, False, True, True]


def test_the_projects_context_file_above_the_folder_can_be_read(monkeypatch, tmp_path):
    monkeypatch.setattr(delegate, "_project_context", lambda cwd: tmp_path / ".ccx" / "context.md")
    assert any(x.endswith("/.ccx/context.md)") for x in rules(start()))
