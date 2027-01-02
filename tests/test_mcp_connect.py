"""`ccx mcp add | status | remove`: with stand-ins for the AI tools' own `mcp` commands and the real server behind them."""
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from ccx import agents, mcp_connect as mc, sync
from ccx.config import Paths

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "tests" / "fakes" / "fake_mcp_client.py"
MINE = 'model = "m"\n\n[mcp_servers.mine]\ncommand = "foo"\n'


class Home:
    """One person's machine: three AI tools, a hub and a project, all in a temporary folder."""
    def __init__(self, tmp, monkeypatch):
        self.tmp, self.project = tmp, tmp / "My Project"
        for d in ("bin", "claude", "codex", "agy", "hub", "My Project/sub"):
            (tmp / d).mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=self.project, check=True)
        (tmp / "codex" / "config.toml").write_text(MINE, encoding="utf-8")
        for k in [k for k in os.environ if k.startswith("CCX_")]:
            monkeypatch.delenv(k)
        env = {"CCX_HUB": tmp / "hub", "CLAUDE_CONFIG_DIR": tmp / "claude", "CODEX_HOME": tmp / "codex",
               "CODEX_SQLITE_HOME": tmp / "codex",
               "CCX_AGY_HOME": tmp / "agy", "PYTHONUTF8": "1", "CCX_NO_LOCATE": "1"}
        for tool, var in (("claude", "CLAUDE"), ("codex", "CODEX"), ("agy", "ANTIGRAVITY")):
            env[f"CCX_{var}_BIN"] = shutil.copy(FAKE, tmp / "bin" / f"{tool}.py")
        for k, v in env.items():
            monkeypatch.setenv(k, str(v))
        self.p = Paths(tmp / "hub")

    def ccx(self, *args, cwd=None, code=0):
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), *map(str, args)], cwd=cwd or self.project, text=True,
                           capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
        assert r.returncode == code, r.stdout + r.stderr
        return r.stdout + r.stderr

    def calls(self):
        f = self.tmp / "bin" / "calls.jsonl"
        return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def codex(self):
        return tomllib.loads((self.tmp / "codex" / "config.toml").read_text(encoding="utf-8"))["mcp_servers"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path.resolve(), monkeypatch)


def test_the_preview_says_what_would_change_and_changes_nothing(home):
    out = home.ccx("mcp", "add")
    assert "nothing changed" in out and out.count("[dry-run]") == 3 and "--jobs look: see the jobs" in out
    assert str(home.tmp / "codex" / "config.toml") in out                  # the person sees which file it is
    assert not home.calls() and not (home.tmp / "hub" / "ccx").exists()


def test_connect_look_and_undo(home):
    out = home.ccx("mcp", "add", "--apply")
    assert out.count("works, 2 tools (ccx_note, ccx_show), --jobs look") == 3, out
    did = home.calls()
    assert [c[:3] for c in did] == [["codex", "mcp", "add"], ["claude", "mcp", "add-json"], ["agy", "mcp", "add"]]
    # from a folder inside the project it is the same connection; again changes nothing
    again = home.ccx("mcp", "add", "--apply", cwd=home.project / "sub")
    assert "Nothing had to be changed" in again and home.calls() == did
    assert home.ccx("mcp", "status").count("works") == 3
    assert "WARN" not in home.ccx("mcp", "remove") and home.calls() == did             # a preview
    home.ccx("mcp", "remove", "--apply")
    assert (home.tmp / "codex" / "config.toml").read_text(encoding="utf-8") == MINE
    assert home.ccx("mcp", "status").count("not connected") == 3
    assert "nothing to remove" in home.ccx("mcp", "remove", "--apply")
    assert (home.tmp / "hub" / "ccx" / "mcp" / "receipts.sqlite3").exists()            # ccx's own records stay


def test_a_level_is_raised_on_request_and_kept_after_that(home):
    home.ccx("mcp", "add", "--only", "codex,claude", "--apply")
    out = home.ccx("mcp", "add", "--only", "codex,claude", "--jobs", "write", "--check", "tests=python -m pytest -q \"a b\"",
                   "--max-usd", "1.5", "--apply")
    assert out.count("works, 4 tools") == 2 and "Antigravity" not in out
    assert "nothing to change" in home.ccx("mcp", "add", "--only", "codex,claude")
    for agent, wait in (("codex", 50), ("claude", 600)):          # the long wait only where the tool needs nothing for it
        [e] = mc.ours(home.p, agent)
        assert (e.options.jobs, e.options.max_usd, e.options.wait_limit) == ("write", 1.5, wait)
        assert e.options.check == [("tests", 'python -m pytest -q "a b"')] and not e.options.rules_ok
    # lowered again: the check and the cap stay
    home.ccx("mcp", "add", "--only", "codex", "--jobs", "look", "--apply")
    assert mc.ours(home.p, "codex")[0].options.max_usd == 1.5


def test_what_the_person_added_by_hand_is_kept_or_named(home):
    home.ccx("mcp", "add", "--only", "codex", "--jobs", "write", "--apply")
    f = home.tmp / "codex" / "config.toml"
    f.write_text(f.read_text(encoding="utf-8").replace('"--wait-limit", "50"]', '"--wait-limit", "600", "--tasks", "--rules-ok"]\n'
                                                                                 'tool_timeout_sec = 660'), encoding="utf-8")
    was = f.read_text(encoding="utf-8")
    assert "660" in was and "nothing to change" in home.ccx("mcp", "add", "--only", "codex")
    out = home.ccx("mcp", "add", "--only", "codex", "--max-usd", "1", "--apply", code=1)
    assert "tool_timeout_sec" in out and "left alone" in out and f.read_text(encoding="utf-8") == was
    out = home.ccx("mcp", "add", "--only", "codex", "--max-usd", "1", "--jobs", "write", "--apply")
    assert "tool_timeout_sec" in out and "--tasks --rules-ok" in out
    [e] = mc.ours(home.p, "codex")
    assert e.options.rules_ok and e.options.tasks and e.options.wait_limit == 50              # a long wait would now run into Codex's own limit


def test_an_entry_that_is_not_ccxs_is_left_alone(home):
    f = home.tmp / "claude" / ".claude.json"
    f.write_text(json.dumps({"projects": {str(home.project): {"mcpServers": {"ccx": {"command": "mine", "args": []}}}}}))
    was = f.read_text()
    out = home.ccx("mcp", "add", "--only", "claude", "--apply", code=1)
    assert "ccx did not make" in out and f.read_text() == was
    assert "nothing to remove" in home.ccx("mcp", "remove", "--only", "claude", "--apply") and f.read_text() == was
    f.write_text("{ not json")
    assert "not valid JSON" in home.ccx("mcp", "add", "--only", "claude", "--apply", code=1)
    assert f.read_text() == "{ not json"


def test_two_projects_do_not_touch_each_other(home):
    other = home.tmp / "elsewhere" / "My Project"
    other.mkdir(parents=True)
    home.ccx("mcp", "add", "--apply")
    home.ccx("mcp", "add", "--jobs", "read", "--project", other, "--apply")
    assert len(home.codex()) == 3 and "1 other project connected" in home.ccx("mcp", "status")
    home.ccx("mcp", "remove", "--apply")
    assert home.ccx("mcp", "status", "--project", other).count("works, 4 tools") == 3
    assert "ccx mcp:" in home.ccx("mcp", "remove", "--all", "--project", other, code=1)
    home.ccx("mcp", "remove", "--all", "--apply")
    assert list(home.codex()) == ["mine"]


def test_uninstall_takes_the_connections_out_too(home):
    home.ccx("mcp", "add", "--apply")
    out = home.ccx("uninstall")
    assert out.count("remove the MCP server") == 3 and len(home.codex()) == 2 and "goes with it" not in out
    home.ccx("uninstall", "--apply")
    assert list(home.codex()) == ["mine"] and not any(mc.ours(home.p, a) for a in mc.clients())
    assert "nothing to remove" in home.ccx("uninstall")


@pytest.mark.parametrize("edit", ("none", "--wait-limit 300", "--max-usd 7", "--check tests=pytest -q", "the program my-python", "something --jobs"))
def test_uninstall_names_what_was_changed_by_hand(home, edit):
    """In the file of Claude Code, which ccx makes no copies of."""
    home.ccx("mcp", "add", "--only", "claude", "--apply")
    f = home.tmp / "claude" / ".claude.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    entry = next(iter(data["projects"].values()))["mcpServers"]["ccx"]
    option, _, value = edit.partition(" ")
    if option in entry["args"]:
        entry["args"][entry["args"].index(option) + 1] = value
    elif option == "something":
        entry["args"][entry["args"].index(value) + 1] = "write"
    elif option == "the":
        entry["command"] = "my-python"
    elif value:
        entry["args"] += [option, value]
    f.write_text(json.dumps(data), encoding="utf-8")
    out = home.ccx("uninstall")
    assert ("goes with it" in out) is (edit != "none") and (edit == "none" or f"goes with it: {edit if option != 'something' else 'something in it that is not as ccx noted it, unless an older ccx wrote it'}\n" in out), out


def test_status_tells_a_broken_connection(home):
    home.ccx("mcp", "add", "--only", "codex", "--apply")
    f = home.tmp / "codex" / "config.toml"
    good = f.read_text(encoding="utf-8")
    f.write_text(good.replace(json.dumps(sys.executable), json.dumps(str(home.tmp / "gone"))), encoding="utf-8")
    assert "does not start" in home.ccx("mcp", "status", code=1)
    out = home.ccx("mcp", "add", "--only", "codex", "--apply")             # the same command repairs it
    assert "change the MCP server" in out and "works, 2 tools" in out
    f.write_text(good, encoding="utf-8")
    (home.tmp / "hub" / "ccx" / "mcp" / "receipts.sqlite3").unlink()
    out = home.ccx("mcp", "status", code=1)
    assert "it ended at once: ccx-handoff" in out and "`ccx mcp add --apply` makes them anew" in out
    out = home.ccx("mcp", "add", "--only", "codex")                        # a restored hub: the entry is there, the records not
    assert "records of this project anew" in out and "dry run" in out and "connected already" not in out
    out = home.ccx("mcp", "add", "--only", "codex", "--apply")             # and this
    assert out.count("records of this project anew") == 1 and "works, 2 tools" in out and "change the MCP server" not in out
    assert "Nothing had to be changed" in home.ccx("mcp", "add", "--only", "codex", "--apply")


@pytest.mark.parametrize("tool", ["claude", "codex", "antigravity"])
def test_a_change_the_tool_refuses_leaves_the_old_connection(home, tool):
    home.ccx("mcp", "add", "--only", tool, "--apply")
    f = home.tmp / "codex" / "config.toml"                               # a time limit set by hand is not lost either
    f.write_text(f.read_text(encoding="utf-8").replace("\ncommand =", "\ntool_timeout_sec = 700\ncommand ="), encoding="utf-8")
    was = mc.clients()[tool].entries()
    (home.tmp / "bin" / "fail").write_text("add")
    out = home.ccx("mcp", "add", "--only", tool, "--jobs", "write", "--apply", code=1)
    assert "the change failed: `" in out and "Traceback" not in out and mc.clients()[tool].entries() == was


def test_when_the_old_connection_is_lost_as_well_it_says_so(home):
    home.ccx("mcp", "add", "--only", "claude", "--apply")
    (home.tmp / "bin" / "fail").write_text("add\nadd")
    assert "The old connection is gone as well" in home.ccx("mcp", "add", "--only", "claude", "--jobs", "read", "--apply", code=1)
    assert "works, 4 tools" in home.ccx("mcp", "add", "--only", "claude", "--jobs", "read", "--apply")


@pytest.mark.parametrize("command", [("mcp", "remove"), ("uninstall",)])
def test_one_that_does_not_let_go_does_not_stop_the_rest(home, command):
    home.ccx("sync", "--only", "memory", "--apply")
    home.ccx("mcp", "add", "--apply")
    note = home.tmp / "claude" / "CLAUDE.md"
    assert "ccx:begin" in note.read_text(encoding="utf-8")
    (home.tmp / "bin" / "fail").write_text("claude remove")
    out = home.ccx(*command, "--apply", code=1)
    assert "is still in" in out and out.count("remove the MCP server") == 2 and "Traceback" not in out
    assert (note.exists() and "ccx:begin" in note.read_text(encoding="utf-8")) == (command != ("uninstall",))
    assert [a for a in mc.clients() if mc.ours(home.p, a)] == ["claude"]
    home.ccx(*command, "--apply")
    assert not mc.ours(home.p, "claude")


def test_the_entry_of_a_project_that_is_gone_is_no_failure(home):
    home.ccx("mcp", "add", "--only", "claude", "--apply")
    other = home.tmp / "other"
    home.project.rename(home.tmp / "moved")
    other.mkdir()
    for command in (("mcp", "remove", "--all"), ("uninstall",)):
        out = home.ccx(*command, "--apply", cwd=other)
        assert "is not there" in out and "run this again" in out and "WARN" not in out
    assert not [c for c in home.calls() if "remove" in c]


def test_a_connection_that_was_switched_off_is_not_switched_on_in_silence(home):
    home.ccx("mcp", "add", "--only", "antigravity", "--apply")
    f = home.tmp / "agy" / "config" / "mcp_config.json"
    f.write_text(f.read_text(encoding="utf-8").replace('"disabled": false', '"disabled": true'), encoding="utf-8")
    assert "switched off" in home.ccx("mcp", "status", code=1)
    was = f.read_text(encoding="utf-8")
    f.write_text(was.replace(json.dumps(sys.executable), '"/gone/python"'), encoding="utf-8")        # as after an upgrade
    out = home.ccx("mcp", "add", "--only", "antigravity", "--apply", code=1)
    assert "is switched off there" in out and "left alone" in out and '"/gone/python"' in f.read_text(encoding="utf-8")
    out = home.ccx("mcp", "add", "--only", "antigravity", "--jobs", "read", "--apply")
    assert "that is undone" in out and "works, 4 tools" in out and "Undo: " in out


def test_what_the_person_allows_in_it_stays(home):
    home.ccx("mcp", "add", "--only", "codex", "--jobs", "write", "--apply")
    f = home.tmp / "codex" / "config.toml"
    f.write_text(f.read_text(encoding="utf-8").replace("\ncommand =", '\nenabled_tools = ["ccx_show"]\ncommand =').replace(
        json.dumps(sys.executable), '"/gone/python"'), encoding="utf-8")
    was = f.read_text(encoding="utf-8")
    assert "enabled_tools" in home.ccx("mcp", "add", "--only", "codex", "--apply", code=1) and f.read_text(encoding="utf-8") == was


def test_an_empty_only_is_not_all_of_them(home):
    for verb in ("add", "remove", "status"):
        assert "names nobody" in home.ccx("mcp", verb, "--only", "", code=2)


def test_a_server_named_ccx_for_every_folder_is_not_covered_up(home):
    f = home.tmp / "claude" / ".claude.json"
    f.write_text(json.dumps({"mcpServers": {"ccx": {"command": "mine", "args": []}}}), encoding="utf-8")
    assert "did not make here; left alone" in home.ccx("mcp", "add", "--only", "claude", "--apply", code=1)
    assert not home.calls()


def test_not_from_inside_a_job_nor_from_a_copy_that_goes_away(home, monkeypatch):
    monkeypatch.setenv("CCX_DEPTH", "1")
    assert "only the person" in home.ccx("mcp", "add", "--jobs", "write", "--apply", code=2) and not home.calls()
    assert "doing a job" in home.ccx("mcp", "config", "cursor", code=1)
    for path in ("/h/.cache/uv/archive-v0/x/lib/python3.13/site-packages/ccx", "/h/.cache/pipx/ab12/lib/site-packages/ccx",
                 "/tmp/mycache/archive-v0/x/lib/python3.13/site-packages/ccx",          # UV_CACHE_DIR
                 "/h/.claude/plugins/cache/relayline/relayline/0.8.2/ccx"):
        assert mc.passing_copy(Path(path)), path
    for path in ("/h/.local/share/uv/tools/relayline/lib/python3.13/site-packages/ccx",
                 "/h/.local/share/pipx/venvs/relayline/lib/python3.13/site-packages/ccx", "/h/src/relayline/ccx"):
        assert mc.passing_copy(Path(path)) is None, path


def test_a_folder_too_wide_for_one_project_is_refused(home):
    (home.tmp / "plain").mkdir()
    assert "too wide" in home.ccx("mcp", "add", "--project", home.tmp, "--apply", code=1)
    assert "not a folder" in home.ccx("mcp", "add", "--project", home.tmp / "nowhere", code=1)
    for verb in ("add", "status", "remove"):
        assert "it can: " in home.ccx("mcp", verb, "--only", "gemini", code=1)
    assert not home.calls()


def test_a_worktree_connects_its_main_checkout(home):
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "x"], cwd=home.project, check=True)
    subprocess.run([*g, "worktree", "add", "-q", str(home.tmp / "wt")], cwd=home.project, check=True)
    out = home.ccx("mcp", "add", "--apply", cwd=home.tmp / "wt")
    assert f"project: {home.project}" in out and "is a git worktree of" in out
    assert home.ccx("mcp", "status", cwd=home.project / "sub").count("works, 2 tools") == 3


def test_the_shared_registry_never_takes_up_a_connection(home):
    """It names the tool that connects (`--actor codex`), so `ccx sync` must not give it to Claude Code."""
    home.ccx("mcp", "add", "--only", "codex", "--apply")
    plan = sync.Plan(apply=False)
    sync.import_codex_mcp(home.p, plan)
    assert len(plan.actions) == 1 and plan.actions[0].endswith(": mine")


def test_every_tool_that_can_wait_long_can_be_connected():
    assert set(mc.clients()) == {a.name for a in agents.all_adapters() if a.long_wait is not None}


@pytest.mark.parametrize("name", ["My Project", "项目", "2048", "a" * 60, "x_y.z"])
def test_the_name_in_the_entry_is_one_the_server_takes(name, tmp_path):
    import re
    from ccx.handoff_store import NAME
    room = mc.room_of(tmp_path / name)
    assert re.fullmatch(NAME, room) and room != mc.room_of(tmp_path / "b" / name)


def test_another_program_gets_an_entry_to_paste_that_works(home):
    def config(*args, code=0):
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "mcp", "config", *args], cwd=home.project, text=True,
                           capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
        assert r.returncode == code, r.stdout + r.stderr
        return r.stdout, r.stderr
    room = f"ccx-{mc.room_of(home.project)}"
    out, said = config("cursor")
    entry = json.loads(out)["mcpServers"][room]                            # stdout is the entry and nothing else
    assert ".cursor/mcp.json" in said and "works, 2 tools (ccx_note, ccx_show), --jobs look" in said
    assert mc.try_entry(entry, home.tmp)[0] == mc.LOOK                     # from any folder
    out, said = config("vscode", "--jobs", "write", "--check", "tests=python -m pytest -q")
    vs = json.loads(out)["mcpServers"][room]
    assert vs["type"] == "stdio" and vs["tools"] == ["*"] and "tests=python -m pytest -q" in vs["args"] and "works, 4 tools" in said
    oc = json.loads(config("opencode")[0])["mcp"][room]
    assert mc.try_entry({"command": oc["command"][0], "args": oc["command"][1:], "env": oc["environment"]}, home.tmp)[0] == mc.LOOK
    assert "the MCP settings of my-app" in config("my-app")[1]
    assert "ccx mcp add --only codex" in config("codex", code=1)[1] and "cannot be a name" in config("My App", code=1)[1]
    assert "are taken" in config("ccx", code=1)[1]
    assert not home.calls() and mc.try_entry(entry, home.tmp)[0] == mc.LOOK  # the ones let in before stay


def test_sync_says_nothing_about_the_connection_of_codex_and_copies_it_nowhere(home):
    home.ccx("mcp", "add", "--only", "codex", "--apply")
    said = home.ccx("sync", "--only", "mcp")
    assert "NOT copied" not in said and "import MCP servers from Codex" in said and ": mine" in said and mc.room_of(home.project) not in said


def test_claude_codes_old_settings_file_is_the_one_it_uses(home):
    (home.tmp / "claude" / ".config.json").write_text("{}", encoding="utf-8")
    assert "Claude Code: works, 2 tools" in home.ccx("mcp", "add", "--only", "claude", "--apply")
    assert not (home.tmp / "claude" / ".claude.json").exists()
    home.ccx("mcp", "remove", "--only", "claude", "--apply")
    assert not mc.ours(home.p, "claude")


def test_one_its_command_said_it_added_and_that_is_not_there_is_a_fault(home):
    (home.tmp / "bin" / "fail").write_text("lost")
    out = home.ccx("mcp", "add", "--only", "codex", "--apply", code=1)
    assert "said it was added" in out and "Open a new conversation" not in out


def test_claude_code_may_file_the_entry_under_another_folder(home):
    """A worktree of a bare repository: under the repository (Claude Code 2.1.358, 2026-12-31)."""
    home.ccx("mcp", "add", "--only", "claude", "--apply")
    f = home.tmp / "claude" / ".claude.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    [entry] = d["projects"].values()                     # its key has forward slashes on Windows
    f.write_text(json.dumps({"projects": {str(home.tmp): entry}}), encoding="utf-8")
    assert "works, 2 tools" in home.ccx("mcp", "status", "--only", "claude")
    assert "nothing to change" in home.ccx("mcp", "add", "--only", "claude")


def test_a_damaged_entry_is_said_and_written_anew(home):
    home.ccx("mcp", "add", "--only", "codex", "--apply")
    f = home.tmp / "codex" / "config.toml"
    good = f.read_text(encoding="utf-8")
    command = f"command = {json.dumps(sys.executable)}"
    assert command in good
    for bad in ("command = 3", f"{command}\nenv = 3"):
        f.write_text(good.split("[mcp_servers.ccx")[0] + "[mcp_servers.ccx" + good.split("[mcp_servers.ccx")[1].replace(command, bad), encoding="utf-8")
        out = home.ccx("mcp", "status", "--only", "codex", code=1)
        assert "damaged" in out and "Traceback" not in out, bad
        assert "works, 2 tools" in home.ccx("mcp", "add", "--only", "codex", "--apply")


def test_a_mark_in_front_of_the_settings_and_comments_of_the_person(home):
    f = home.tmp / "codex" / "config.toml"
    f.write_text("\ufeff" + MINE, encoding="utf-8")
    assert "works, 2 tools" in home.ccx("mcp", "add", "--only", "codex", "--apply")
    text = f.read_text(encoding="utf-8-sig")
    f.write_text(text.replace("[mcp_servers.ccx", "# why I have this\n[mcp_servers.ccx"), encoding="utf-8")
    (home.tmp / "bin" / "comments").write_text("")                         # the stand-in drops them, as the real one does
    home.ccx("mcp", "add", "--only", "codex", "--jobs", "read", "--apply")
    assert "# why I have this\n\n[mcp_servers.ccx" in f.read_text(encoding="utf-8")


def test_the_line_to_undo_names_what_was_named(home):
    other = home.tmp / "elsewhere"
    other.mkdir()
    out = home.ccx("mcp", "add", "--only", "codex", "--project", other, "--apply")
    line = next(x for x in out.splitlines() if x.startswith("Undo: "))
    assert "--only codex" in line and "--project" in line and str(other) in line


def test_a_worktree_is_no_word_in_the_printed_entry(home):
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*g, "commit", "-q", "--allow-empty", "-m", "x"], cwd=home.project, check=True)
    subprocess.run([*g, "worktree", "add", "-q", str(home.tmp / "wt")], cwd=home.project, check=True)
    r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "mcp", "config", "cursor"], cwd=home.tmp / "wt", text=True,
                       capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
    assert json.loads(r.stdout) and "is a git worktree of" in r.stderr


def test_a_mistyped_program_is_named_and_not_left_out_in_silence(home, monkeypatch):
    """#1586: a path that is not there counts as not installed; the others are connected, and the variable to correct is said."""
    home.ccx("mcp", "add", "--only", "codex", "--apply")
    monkeypatch.setenv("CCX_CODEX_BIN", str(home.tmp / "bin" / "codx.py"))
    said = "correct CCX_CODEX_BIN or unset it"
    for more in ((), ("--apply",)):
        out = home.ccx("mcp", "add", *more, code=1 if more else 0)
        assert f"WARN Codex is not found ({said}" in out and "; nothing was changed there" in out and "Open a new conversation" not in out, out
    assert mc.ours(home.p, "claude") and mc.ours(home.p, "antigravity")
    assert said in home.ccx("mcp", "add", "--only", "codex", "--apply", code=1)
    assert said in home.ccx("mcp", "remove", "--only", "codex", "--apply", code=1)
    assert mc.ours(home.p, "codex")                                 # its entry stays
    monkeypatch.setenv("CCX_CODEX_BIN", str(home.tmp / "bin" / "codex.py"))
    home.ccx("mcp", "remove", "--only", "codex", "--apply")
    for var in ("CODEX", "CLAUDE", "ANTIGRAVITY"):
        monkeypatch.setenv(f"CCX_{var}_BIN", str(home.tmp / "bin" / "gone"))
    assert "Codex: not connected, not found (" + said in home.ccx("mcp", "status")
    out = home.ccx("mcp", "add", "--apply", code=1)
    assert all(f"correct CCX_{var}_BIN" in out for var in ("CODEX", "CLAUDE", "ANTIGRAVITY"))
    monkeypatch.setenv("CCX_CODEX_BIN", "none")                     # hidden on purpose: nothing to say about it
    assert "CODEX_BIN" not in home.ccx("mcp", "add", "--apply", code=1)
