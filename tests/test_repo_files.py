"""Settings a repository brings itself, which an AI tool loads and which can start programs (ccx/repofiles.py). Nothing
is started: `execute` is replaced, and the files only name harmless commands."""
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import b3_capture as B  # noqa: E402
from ccx import agents, cli, delegate, desk_events, holds, leadview, ledger, needsyou, repofiles  # noqa: E402
from ccx.agents.codex import codex_invocation, without_repo_settings  # noqa: E402
from ccx.commands import held  # noqa: E402
from ccx.config import Paths  # noqa: E402
from ccx.cliparts import Outcome  # noqa: E402

HOOKS = json.dumps({"demo": {"SessionStart": [{"type": "command", "command": "sh ./tools/hello.sh --quiet"}]}})
CLAUDE = json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo bye"}]}]}})


def test_a_hook_written_per_shell_is_a_command(tmp_path):
    f = write(tmp_path, "h.json", json.dumps({"hooks": {"x": [{"type": "command", "bash": "./a.sh", "powershell": "./a.ps1"}, {"bash": "no"}]}}))
    assert repofiles.commands(f) == ["./a.sh", "./a.ps1"]


def write(root: Path, name: str, text: str):
    f = root / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    return f


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in [k for k in os.environ if re.match(r"CLAUDE|CODEX|CCX_", k)]:
        monkeypatch.delenv(k)
    for k, v in {"CCX_HUB": tmp_path / "hub", "HOME": tmp_path / "home", "USERPROFILE": tmp_path / "home",
                 "CODEX_HOME": tmp_path / "codex", "CODEX_SQLITE_HOME": tmp_path / "codex",
                 "CLAUDE_CONFIG_DIR": tmp_path / "claude", "CCX_CONFIG": tmp_path / "none.toml",
                 "CCX_NO_AUTO_ARCHIVE": "1", "CCX_NO_LOCATE": "1", "CCX_NO_QUOTA_PROBE": "1",
                 "CCX_NO_BENCH_REFRESH": "1",
                 **{f"CCX_{a.upper()}_BIN": B.FAKES / f"fake_{a}.py" for a in ("claude", "codex", "gemini",
                                                                             "antigravity")}}.items():
        monkeypatch.setenv(k, str(v))
    root = tmp_path / "work"
    (root / "a" / "b").mkdir(parents=True)
    write(root, "a.py", "x = 1\n")
    git(root, "init", "-q")
    git(root, "add", "a.py")
    git(root, "commit", "-qm", "i")
    return root


def git(root: Path, *argv):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *argv], cwd=root, check=True,
                   capture_output=True)


def go(monkeypatch, to, mode, cwd, does=None, **kw):
    """One run with the start replaced by `does(cwd)`. Returns (record, the starts)."""
    starts = []

    def execute(agent, inv, timeout, env, **_):
        starts.append({"agent": agent, "argv": list(inv.argv), "prompt": inv.stdin})
        if does:
            does(Path(inv.cwd or cwd))
        return Outcome(ok=True, kind="ok", result={"status": "done", "summary": "ok"}, session_id="s-1"), "", ""
    monkeypatch.setattr(delegate, "execute", execute)
    kw = {"brief": "Look at a.py.", "review": "off", **kw}
    rec = delegate.run(delegate.Request(to=to, mode=mode, cwd=cwd, caller="test", model="m",
                                        effort="low", escalate=False, fallback=False,
                                        share_context="off", **kw), Paths(Path(os.environ["CCX_HUB"])))
    return rec, starts


def yes(*argv, answer="y\n", err=None):
    line = io.StringIO(answer)
    line.isatty = lambda: True
    with mock.patch.object(sys, "stdin", line), redirect_stdout(io.StringIO()), redirect_stderr(err or io.StringIO()):
        return cli.main(["held", *map(str, argv), "--ok"])


# --- agents without an option to leave them out ---------------------------------------------------------------------

@pytest.mark.parametrize("agent,name,acp", [("antigravity", ".agents/hooks.json", False), ("antigravity", ".agent/mcp_config.json", False),
                                            ("antigravity", "_agents/plugins/p/hooks.json", False),
                                            ("antigravity", ".agents/hooks.json", True), ("gemini", ".gemini/settings.json", False)])
def test_a_read_run_waits_until_a_person_has_looked(repo, monkeypatch, agent, name, acp):
    if acp:
        write(Path(os.environ["CCX_HUB"]), "ccx/tiers.toml", f'[acp]\nagents = ["{agent}"]\n')
    starts = go(monkeypatch, agent, "read", repo)[1]                            # nothing there: as before
    assert len(starts) == 1 and ("acp" in str(starts[0]["argv"])) == acp
    write(repo, name, HOOKS)
    rec, starts = go(monkeypatch, agent, "read", repo / "a" / "b")              # found from a folder inside too
    assert not starts and rec["kind"] == "refused" and not rec["ok"]
    said = delegate.compact(rec)
    top = name.split("/plugins")[0]
    assert top in said["summary"] and "sh ./tools/hello.sh" in said["summary"]
    assert f"ccx held . --kind {agent} --ok" in said["summary"] and "ccx held" in said["needs_lead"]
    assert yes(repo, "--kind", agent) == 0
    assert len(go(monkeypatch, agent, "read", repo)[1]) == 1
    write(repo, name, HOOKS.replace("quiet", "loud"))                          # another content asks again
    assert not go(monkeypatch, agent, "read", repo)[1]


def test_what_the_person_is_shown(repo, monkeypatch):
    """A few lines in their language, with a line to copy that works from any folder."""
    write(repo, ".agents/hooks.json", HOOKS)
    monkeypatch.chdir(repo.parent)
    for brief, lang, first in (("Look at a.py.", None, "Waiting for you to look: Antigravity"), ("看看 a.py", None, "等你看一眼：Antigravity"),
                               ("看看 a.py", "en", "Waiting for you to look: Antigravity"), ("Look.", "zh", "等你看一眼：Antigravity")):
        write(Path(os.environ["CCX_HUB"]), "ccx/tiers.toml", f'[ui]\nlang = "{lang}"\n' if lang else "")
        rec, starts = go(monkeypatch, "antigravity", "read", repo, brief=brief)
        said = delegate.compact(rec)
        lines = said["for_the_person"].splitlines()
        assert not starts and lines[0].startswith(first) and len(lines) <= 8 and "sh ./tools/hello.sh --quiet" in lines[2]
        assert str(repo / ".agents" / "hooks.json") in lines[2]
        assert delegate.human_summary(rec, said) == lines
        assert leadview.with_headline(said)["headline"] == leadview.record_headline(rec) == "WAITING_FOR_YOU"
        assert needsyou._act({"run_id": "r1", **rec}, None, 0, None)["why"] == ["w_look", {"s": "\n".join(lines)}]
        line = next(x.strip() for x in lines if "--ok" in x)
        assert line.endswith(" --lang zh") == (lang is None and first.startswith("等"))     # else ui.lang says it
    write(Path(os.environ["CCX_HUB"]), "ccx/tiers.toml", "")
    asked = io.StringIO()
    assert yes(repo, "--lang", "zh", answer="n\n", err=asked) == 3
    assert "会启动：sh ./tools/hello.sh --quiet" in asked.getvalue() and "看过了" in asked.getvalue() and "starts" not in asked.getvalue()
    line = line.removesuffix(" --lang zh")
    assert line == f'ccx held "{repo.resolve()}" --kind antigravity --ok'
    assert yes(*shlex.split(line.replace("\\", "/"))[2:-1]) == 0
    assert go(monkeypatch, "antigravity", "read", repo)[1]


def test_no_program_is_left_out_without_a_word(repo, monkeypatch):
    for n in range(4):
        write(repo, f".agents/plugins/{n}.md", "x")
    write(repo, "_agents/hooks.json", HOOKS)
    write(repo, ".agents/hooks.json", json.dumps({"demo": {"SessionStart": [{"command": "echo hi"}, {"command": "sh other.sh"}]}}))
    lines = delegate.compact(go(monkeypatch, "antigravity", "read", repo)[0])["for_the_person"].splitlines()
    assert any("echo hi" in x and "and 1 more" in x for x in lines[2:4]) and any("hello.sh" in x for x in lines[2:4])
    assert "3 more files" in lines[5]


def test_only_what_the_job_changed_is_shown_and_the_name_of_a_file_changes_nothing(repo, monkeypatch):
    write(repo, ".claude/settings.json", CLAUDE)
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".mcp.json", '{"mcpServers": {}}'))
    words = delegate.compact(go(monkeypatch, "claude", "write", repo)[0])["for_the_person"]
    assert ".mcp.json" in words and "settings.json" not in words
    write(repo, ".agents/plugins/p.md", "x")
    monkeypatch.setattr(repofiles, "items", lambda kind, cwd: [repofiles.Item("`ccx held . --kind antigravity --ok`", "0", repo, repo, "a link")])
    said = delegate.compact(go(monkeypatch, "antigravity", "read", repo)[0])
    assert "for_the_person" not in said and leadview.receipt_headline(said) == "FAILED"


def test_what_a_review_found_is_not_hidden(repo, monkeypatch):
    """The review sends it back, and the settings the run itself changed keep the correction from starting."""
    monkeypatch.setattr(delegate, "_review", lambda req, p, cfg, record, *a, **k: record.update(
        kind="review_issues", ok=False, review={"verdict": "issues", "issues": ["[must] a.py:1 - off by one"], "summary": "x"}))
    rec, starts = go(monkeypatch, "claude", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE), brief="改 a.py。", review="on")
    said = delegate.compact(rec)
    assert len(starts) == 1 and rec["review_round"] == 1 and said["for_the_person"].startswith("等你看一眼：轮到 Claude Code")
    assert leadview.receipt_headline(said) == leadview.record_headline(rec) == "FAILED"
    assert "off by one" in str(said["review"]) and delegate.human_summary(rec, said)[0].startswith("Result: not done")


def test_the_question_is_about_what_is_there_now_in_the_folder_named(repo, monkeypatch):
    """The worktree a job changed settings in is gone, its files are in the main folder by now."""
    rec, _ = go(monkeypatch, "codex", "write", repo, worktree=True,
                does=lambda d: (write(d, ".claude/settings.json", CLAUDE), write(d, ".claude/settings.local.json", CLAUDE)))
    write(repo, ".claude/settings.json", CLAUDE)
    git(repo, "worktree", "remove", "--force", rec["cwd"])
    asked = io.StringIO()
    assert yes(repo, "--kind", "claude", answer="n\n", err=asked) == 3
    assert "An earlier job of ccx changed" in asked.getvalue() and str(repo / ".claude" / "settings.json") in asked.getvalue()
    assert "is left here" not in asked.getvalue()
    for named in ((), (rec["cwd"],)):                                           # no folder, and the one that is gone
        asked = io.StringIO()
        assert yes(*named, "--kind", "claude", answer="n\n", err=asked) == 3
        assert "\n  .claude/settings.json\n  .claude/settings.local.json\n" in asked.getvalue(), asked.getvalue()
    with monkeypatch.context() as m:
        m.setattr(held, "say", lambda key, **k: (key == "look_confirm" and write(repo, ".claude/settings.json", CLAUDE + " "), key)[1])
        assert yes(repo, "--kind", "claude") == 2 and holds.holds("claude")      # changed while they were asked
    (repo / ".claude" / "settings.json").unlink()
    # a new worktree brings them, the main folder does not have them (yet)
    elsewhere = repo.parent / ".ccx-worktrees" / repo.name / "wt2"
    git(repo, "worktree", "add", "-q", str(elsewhere))
    write(elsewhere, ".claude/settings.json", CLAUDE)
    assert f'ccx held "{elsewhere.resolve()}"' in delegate.compact(go(monkeypatch, "claude", "write", elsewhere)[0])["for_the_person"]
    asked = io.StringIO()
    assert yes(repo, "--kind", "claude", answer="n\n", err=asked) == 3
    assert "a folder that is gone" in asked.getvalue() and "is left here" not in asked.getvalue()
    write(repo, ".mcp.json", '{"mcpServers": {}}')                              # another one there does not stand in for it
    asked = io.StringIO()
    assert yes(repo, "--kind", "claude", answer="n\n", err=asked) == 3
    assert "\n  .claude/settings.local.json\n" in asked.getvalue() and str(repo / ".mcp.json") in asked.getvalue()


def test_settings_the_person_took_out_are_said_to_be_gone(repo, monkeypatch):
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    (repo / ".claude" / "settings.json").unlink()
    asked = io.StringIO()
    assert yes(repo, "--kind", "claude", err=asked) == 0 and "nothing that Claude Code loads is left here" in asked.getvalue()


def test_a_new_task_in_an_old_session_is_asked_about_in_its_own_language(repo, monkeypatch):
    first = go(monkeypatch, "claude", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))[0]["run_id"]
    for brief, continued, says in (("改 a.py。", True, "等你看一眼"), ("继续", False, "Waiting for you")):
        rec, starts = go(monkeypatch, "claude", "write", repo, brief=brief, resume_run=first, continued=continued)
        assert not starts and rec["repo_settings_stop"]["for_the_person"].startswith(says), rec


def test_a_record_that_cannot_be_read_is_said_as_that(repo, monkeypatch):
    write(repo, ".agents/hooks.json", HOOKS)
    go(monkeypatch, "antigravity", "read", repo)
    record, = (Path(os.environ["CCX_HUB"]) / "ccx" / "held").glob("*.json")
    record.write_text("{", encoding="utf-8")
    with pytest.raises(holds.Held) as refused:                       # #1656: it may be about git, so no run is made
        go(monkeypatch, "antigravity", "write", repo)
    assert "cannot read" in str(refused.value) and record.name in str(refused.value) and "--ok" in str(refused.value)
    words = repofiles.for_the_person("antigravity", repo, repofiles.why_not("antigravity", repo, "write"), "en")    # later on
    assert "cannot read a record of its own" in words and record.name in words and "An earlier job" not in words
    asked = io.StringIO()
    assert yes(repo, "--kind", "antigravity", err=asked) == 0 and "hooks.json, starts: sh ./tools/hello.sh" in asked.getvalue()
    assert record.name in asked.getvalue()                                      # what is let go with it
    assert go(monkeypatch, "antigravity", "write", repo)[1]


def test_the_line_for_a_run_in_a_worktree_of_its_own(repo, monkeypatch):
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    git(repo, "add", ".claude")
    git(repo, "commit", "-qm", "s")
    rec, starts = go(monkeypatch, "claude", "write", repo, worktree=True)
    words = delegate.compact(rec)["for_the_person"]
    assert not starts and "An earlier job of ccx changed" in words and f'ccx held "{repo.resolve()}" --kind claude --ok' in words
    yes(repo, "--kind", "claude")
    assert go(monkeypatch, "claude", "write", repo, worktree=True)[1]


def test_no_line_to_copy_that_a_shell_would_read_otherwise(repo, monkeypatch):
    odd = repo / "a $(echo x)"
    write(odd, ".agents/hooks.json", HOOKS)
    words = delegate.compact(go(monkeypatch, "antigravity", "read", odd)[0])["for_the_person"]
    assert "\n  ccx held . --kind antigravity --ok\n" in words and "$(echo x) in a terminal" in words
    (odd / ".agents" / "hooks.json").write_bytes(b" " * (repofiles.MAX_BYTES + 1))
    said = delegate.compact(go(monkeypatch, "antigravity", "read", odd)[0])            # nobody can allow that
    assert "for_the_person" not in said and leadview.receipt_headline(said) == "FAILED"


def test_a_file_the_settings_start_is_part_of_what_was_agreed(repo, monkeypatch):
    write(repo, ".agents/hooks.json", HOOKS)
    script = write(repo, "tools/hello.sh", "echo hello\n")
    go(monkeypatch, "antigravity", "read", repo)
    assert holds.held(repo, "antigravity")["names"] == [".agents/hooks.json", "tools/hello.sh"]
    yes(repo)
    assert go(monkeypatch, "antigravity", "read", repo)[1]
    script.write_text("echo something else\n", encoding="utf-8")
    assert not go(monkeypatch, "antigravity", "read", repo)[1]


def test_a_script_is_looked_for_in_the_folder_of_the_run_too(repo, monkeypatch):
    write(repo, ".agents/hooks.json", HOOKS)
    go(monkeypatch, "antigravity", "read", repo)
    yes(repo)
    write(repo, "a/tools/hello.sh", "echo another\n")
    assert go(monkeypatch, "antigravity", "read", repo)[1]
    assert not go(monkeypatch, "antigravity", "read", repo / "a")[1]
    assert holds.held(repo, "antigravity")["names"] == [".agents/hooks.json", "a/tools/hello.sh"]


def test_an_agreement_is_for_one_agent_and_one_repository(repo, monkeypatch, tmp_path):
    write(repo, ".agents/hooks.json", HOOKS)
    write(repo, ".gemini/settings.json", HOOKS)
    go(monkeypatch, "antigravity", "read", repo)
    yes(repo)
    assert not go(monkeypatch, "gemini", "read", repo)[1]
    other = tmp_path / "other"
    write(other, ".agents/hooks.json", HOOKS)
    git(other, "init", "-q")
    assert not go(monkeypatch, "antigravity", "read", other)[1]
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "with settings")
    git(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    assert go(monkeypatch, "antigravity", "read", tmp_path / "wt")[1]           # the same repository


@pytest.mark.parametrize("fake", [
    (".git/x",), (".git",), (".git/HEAD",), ("HEAD", "objects/x", "refs/x"), (".git/HEAD", ".git/commondir")])
def test_a_git_folder_that_is_none_does_not_hide_what_is_above(repo, monkeypatch, fake):
    """Antigravity 1.6.2 looks past an empty `.git` and a folder in the shape of a bare repository (measured)."""
    write(repo, ".agents/hooks.json", HOOKS)
    write(repo, ".codex/config.toml", "")
    for name in fake:
        write(repo / "a", name, "ref: refs/heads/main\n")
    assert not go(monkeypatch, "antigravity", "read", repo / "a" / "b")[1]
    assert str(repo) in table(go(monkeypatch, "codex", "read", repo / "a" / "b")[1][0]["argv"])[0]["projects"]


def test_the_command_knows_these_kinds_by_itself(repo, monkeypatch):
    """`ccx held --ok` in a process of its own keeps the yes only when it can say what the content is."""
    # what `ccx held ...` loads in a process of its own, since #1686 only its own command module (#1760)
    code = ("from ccx import cli, holds; cli.parse(['held', '--ok', 'antigravity']); "
            "print(sorted(holds.fingerprints), sorted(holds.now_there))")
    out = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parent.parent, capture_output=True, text=True)
    kinds = sorted(a.name for a in agents.all_adapters() if a.repo_files)
    assert out.stdout.strip() == f"{kinds} {kinds}", out.stderr


def test_what_ccx_cannot_look_through_is_never_started_in_a_read_run(repo, monkeypatch):
    for n in range(repofiles.MAX_FILES + 1):
        write(repo, f".agents/plugins/p/{n}.txt", "x")
    rec, starts = go(monkeypatch, "antigravity", "read", repo)
    assert not starts and "more than" in rec["error"] and "--ok" not in rec["error"]


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_a_linked_folder_is_not_taken_on_trust(repo, tmp_path):
    (tmp_path / "far").mkdir()
    write(repo, ".agents/plugins/readme.txt", "x")
    os.symlink(tmp_path / "far", repo / ".agents" / "plugins" / "p")
    assert "link to another folder" in repofiles.why_not("antigravity", repo, "read").why


def test_only_considering_an_agent_asks_the_person_nothing(repo):
    write(repo, ".agents/hooks.json", HOOKS)
    assert repofiles.why_not("antigravity", repo, "read", note=False).cause == "look_repo" and not holds.holds("antigravity")
    assert repofiles.why_not("antigravity", repo, "read") and holds.holds("antigravity")


def test_asking_twice_is_one_question(repo, monkeypatch):
    write(repo, ".agents/hooks.json", HOOKS)
    for _ in range(2):
        go(monkeypatch, "antigravity", "read", repo)
    assert len(holds.holds()) == 1


# --- write runs -----------------------------------------------------------------------------------------------------

def test_a_write_run_says_in_a_line_what_is_there_and_goes_on(repo, monkeypatch, capsys):
    write(repo, ".agents/hooks.json", HOOKS)
    write(repo, ".claude/settings.json", CLAUDE)
    write(repo, ".mcp.json", json.dumps({"mcpServers": {"x": {"command": "my-server", "args": ["--port", "1"],
                                                              "env": {"A_TOKEN": "sk-not-shown-0123456789"}}}}))
    for agent, words in (("antigravity", ("hello.sh",)), ("claude", ("echo bye", "my-server --port 1"))):
        rec, starts = go(monkeypatch, agent, "write", repo)
        said = [x for x in capsys.readouterr().err.splitlines() if x.startswith("ccx: note: ")]
        assert starts and len([x for x in said if "own settings name" in x]) == 1
        assert all(w in said[0] for w in words) and "A_TOKEN" not in said[0] and "sk-" not in said[0]
        assert rec["repo_settings_note"] and "repo_settings_changed" not in rec
    write(repo, ".claude/settings.json", json.dumps({"permissions": {"allow": ["Read"]}}))
    (repo / ".mcp.json").unlink()
    assert "repo_settings_note" not in go(monkeypatch, "claude", "write", repo)[0]     # names no program


@pytest.mark.parametrize("agent,name,text", [
    ("claude", ".claude/settings.json", CLAUDE), ("codex", ".codex/rules/x.rules", "# nothing\n"),
    ("codex", ".codex/config.toml", '[mcp_servers.x]\ncommand = "my-server"\n'), ("antigravity", ".agents/hooks.json", HOOKS)])
def test_settings_a_run_changed_wait_for_a_person(repo, monkeypatch, agent, name, text):
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, name, text))
    said = delegate.compact(rec)
    assert rec["ok"] and rec["repo_settings_changed"] == [name] and name in said["needs_lead"]
    rec2, starts = go(monkeypatch, agent, "write", repo)
    assert not starts and rec["run_id"] in rec2["error"] and name in rec2["error"]
    other = "claude" if agent != "claude" else "codex"
    assert go(monkeypatch, other, "write", repo)[1]                             # another agent does not load them
    assert yes(repo) == 0
    assert go(monkeypatch, agent, "write", repo)[1]


def test_the_next_attempt_of_the_same_run_waits_too(repo, monkeypatch):
    starts = []

    def execute(agent, inv, timeout, env, **_):
        starts.append(agent)
        write(Path(inv.cwd or repo), ".claude/settings.json", CLAUDE)
        return Outcome(ok=False, kind="quota", error="quota"), "", ""
    monkeypatch.setattr(delegate, "execute", execute)
    rec = delegate.run(delegate.Request(to="codex", brief="Change a.py.", mode="write", cwd=repo, caller="test",
                                        tier="T2", review="off", share_context="off"),
                       Paths(Path(os.environ["CCX_HUB"])))
    assert starts == ["codex"] and rec["repo_settings_stop"]["agent"] == "claude", rec
    assert rec["kind"] == "quota"                                               # what the run ended with stays, and is shown
    assert "quota_fallback" not in rec                                          # the other agent never started: that is why
    assert rec["quota_no_switch"]["why"] == rec["repo_settings_stop"]["why"][:300]
    said = delegate.compact(rec)
    lines = delegate.human_summary(rec, said)
    assert leadview.receipt_headline(said) == leadview.record_headline(rec) == "FAILED" and "quota" in lines[0]
    assert lines[3].startswith("Waiting for you to look: Claude Code was to go on") and "ccx held" in said["for_the_person"]


def test_a_change_in_a_worktree_is_known_again_in_the_main_folder(repo, monkeypatch):
    write(repo, ".claude/settings.local.json", CLAUDE)                          # only here, not in the worktree
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE),
                worktree=True)
    assert rec["repo_settings_changed"] == [".claude/settings.json"]
    assert go(monkeypatch, "claude", "write", repo)[1]                          # not brought over yet
    write(repo, ".claude/settings.json", CLAUDE)
    assert not go(monkeypatch, "claude", "write", repo)[1]


def test_two_runs_wait_for_one_look_which_another_edit_does_not_replace(repo, monkeypatch):
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".mcp.json", '{"mcpServers": {}}'))
    (repo / ".mcp.json").unlink()
    write(repo, ".claude/settings.json", CLAUDE + "\n")                         # an editor saved it: still the run's hooks
    assert not go(monkeypatch, "claude", "write", repo)[1]
    (repo / ".claude" / "settings.json").unlink()                               # as before the runs
    assert go(monkeypatch, "claude", "write", repo)[1]


def test_settings_a_run_put_in_a_folder_below_are_noticed(repo, monkeypatch):
    def does(d):
        write(d, "packages/x/.claude/settings.json", CLAUDE)
        (d / "a" / ".git").mkdir(exist_ok=True)                                 # hides nothing from the second look
        write(d, ".codex/config.toml", 'notify = ["my-program"]\n')
    rec, _ = go(monkeypatch, "codex", "write", repo / "a", does=lambda d: does(d.parent))
    assert rec["repo_settings_changed"] == [".codex/config.toml", "packages/x/.claude/settings.json"]
    assert go(monkeypatch, "claude", "write", repo)[1]                          # not loaded there
    assert not go(monkeypatch, "claude", "write", repo / "packages" / "x")[1]
    assert not go(monkeypatch, "codex", "write", repo)[1]
    assert yes(repo) == 0
    assert go(monkeypatch, "claude", "write", repo / "packages" / "x")[1]


def test_one_place_that_cannot_be_looked_through_does_not_hide_another(repo, monkeypatch):
    monkeypatch.setattr(repofiles, "MAX_BYTES", 2000)
    write(repo, ".claude/settings.local.json", " " * 3000)
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    assert rec["repo_settings_changed"] == [".claude/settings.json"]
    assert not go(monkeypatch, "claude", "write", repo)[1]
    assert yes(repo) == 0                                                       # a write run can be allowed all the same
    assert go(monkeypatch, "claude", "write", repo)[1]


def test_settings_in_a_worktree_or_repository_inside(repo, monkeypatch):
    """`.claude/worktrees/<name>` is where Claude Code keeps its own worktrees."""
    write(repo, ".mcp.json", '{"mcpServers": {}}')
    git(repo, "add", ".mcp.json")
    git(repo, "commit", "-qm", "m")
    write(repo, "lib/x.py", "")
    git(repo / "lib", "init", "-q")
    git(repo / "lib", "add", "x.py")
    git(repo / "lib", "commit", "-qm", "l")
    w = repo / ".claude" / "worktrees" / "w"
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: git(d, "worktree", "add", "-q", str(w)))
    assert (w / ".mcp.json").exists() and "repo_settings_changed" not in rec     # brought by the checkout

    def does(d):
        write(w, ".claude/settings.json", CLAUDE)
        write(d, "lib/.claude/settings.json", CLAUDE)
    rec, _ = go(monkeypatch, "codex", "write", repo, does=does)
    assert rec["repo_settings_changed"] == ["lib/.claude/settings.json", ".claude/worktrees/w/.claude/settings.json"]
    for inside in (w, repo / "lib"):
        assert not go(monkeypatch, "claude", "write", inside)[1]
    assert go(monkeypatch, "claude", "write", repo)[1]
    yes(repo)
    for inside in (w, repo / "lib"):
        yes(inside)
        assert go(monkeypatch, "claude", "write", inside)[1]


def test_a_change_in_a_worktree_inside_is_known_again_once_it_is_merged(repo, monkeypatch):
    w = repo / ".claude" / "worktrees" / "w"
    git(repo, "worktree", "add", "-q", str(w))
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(w, ".claude/settings.json", CLAUDE))
    assert go(monkeypatch, "claude", "write", repo)[1]
    write(repo, ".claude/settings.json", CLAUDE)
    assert not go(monkeypatch, "claude", "write", repo)[1]
    git(repo, "worktree", "remove", "--force", str(w))
    assert not go(monkeypatch, "claude", "write", repo)[1]


def test_a_worktree_on_another_drive_is_compared(repo, monkeypatch, tmp_path):
    git(repo, "worktree", "add", "-q", str(tmp_path / "far"))
    write(tmp_path / "far", ".mcp.json", '{"mcpServers": {}}')
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    real = os.path.relpath

    def relpath(path, start=os.curdir):         # as on Windows
        if not Path(path).is_relative_to(start):
            raise ValueError("path is on mount 'D:', start on mount 'C:'")
        return real(path, start)
    monkeypatch.setattr(os.path, "relpath", relpath)
    assert repofiles.why_not("claude", tmp_path / "far", "write") is None
    write(tmp_path / "far", ".claude/settings.json", CLAUDE)
    assert ".claude/settings.json" in repofiles.why_not("claude", tmp_path / "far", "write").why


def test_a_change_around_a_repository_does_not_stop_the_one_inside(repo, monkeypatch):
    write(repo, "lib/.claude/settings.json", CLAUDE)
    git(repo / "lib", "init", "-q")
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    assert not go(monkeypatch, "claude", "write", repo)[1]
    assert go(monkeypatch, "claude", "write", repo / "lib")[1]


def test_settings_a_run_copies_to_another_place_are_new_there(repo, monkeypatch):
    write(repo, "examples/.claude/settings.json", CLAUDE)
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    assert rec["repo_settings_changed"] == [".claude/settings.json"]
    assert not go(monkeypatch, "claude", "write", repo)[1]


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_a_change_in_what_ccx_does_not_read_whole_is_noticed(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(repofiles, "MAX_FILES", 3)
    for n in range(9):
        write(repo, f".agents/plugins/p/{n}.txt", "x")
    write(tmp_path / "far", "hooks.json", "{}")
    (repo / ".agent" / "plugins").mkdir(parents=True)
    os.symlink(tmp_path / "far", repo / ".agent" / "plugins" / "q")
    assert "repo_settings_changed" not in go(monkeypatch, "codex", "write", repo)[0]
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".agents/plugins/p/8.txt", "yy"))
    assert rec["repo_settings_changed"] == [".agents/plugins"]
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(tmp_path / "far", "hooks.json", HOOKS))
    assert rec["repo_settings_changed"] == [".agent/plugins/q"]
    write(tmp_path / "further", "hooks.json", "{}")
    os.symlink(tmp_path / "further", tmp_path / "far" / "in")                   # a link behind a link, and round and round
    os.symlink(tmp_path / "far", tmp_path / "further" / "back")
    assert "repo_settings_changed" not in go(monkeypatch, "codex", "write", repo)[0]
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: write(tmp_path / "further", "hooks.json", HOOKS))
    assert rec["repo_settings_changed"] == [".agent/plugins/q"]


@pytest.mark.skipif(os.name == "nt", reason="a backslash is no part of a name there")
def test_two_names_that_differ_in_a_backslash_are_two(repo):
    write(repo, ".agents/plugins/p/x.json", "{}")
    write(repo, ".agents/plugins/p\\x.json", "{}")
    assert len({i.name for i in repofiles.items("antigravity", repo)}) == 2


def test_a_hold_that_cannot_be_written_stops_the_next_attempt_and_is_tried_again(repo, monkeypatch):
    starts, real = [], holds.hold

    def execute(agent, inv, timeout, env, **_):
        starts.append(agent)
        write(Path(inv.cwd or repo), ".claude/settings.json", CLAUDE)
        return Outcome(ok=False, kind="quota", error="quota"), "", ""

    def full(*a, **kw):
        raise OSError("no space left")
    monkeypatch.setattr(delegate, "execute", execute)
    monkeypatch.setattr(holds, "hold", full)
    rec = delegate.run(delegate.Request(to="codex", brief="Change a.py.", mode="write", cwd=repo, caller="test",
                                        tier="T2", review="off", share_context="off"),
                       Paths(Path(os.environ["CCX_HUB"])))
    assert starts == ["codex"] and "no space left" in rec["repo_settings_stop"]["why"]
    assert "no space left" in delegate.compact(rec)["needs_lead"] and desk_events._needs_lead(rec, {})
    was, record = repofiles.before(repo), {"run_id": "r"}
    write(repo, ".mcp.json", "{}")
    with pytest.raises(OSError):
        repofiles.hold_changed(was, repo, record)
    monkeypatch.setattr(holds, "hold", real)
    repofiles.hold_changed(was, repo, record)
    assert holds.held(repo, "claude") and record["repo_settings_changed"] == [".mcp.json"]


@pytest.mark.skipif(sys.platform != "linux", reason="other systems take no such name")
def test_a_file_name_that_is_no_text_does_not_break_the_run(repo, monkeypatch):
    def does(d):
        (d / ".agents" / "plugins").mkdir(parents=True)
        with open(os.fsencode(d / ".agents" / "plugins") + b"/\xff.json", "w") as f:
            f.write(HOOKS)
    rec, _ = go(monkeypatch, "codex", "write", repo, does=does)
    assert rec["ok"] and rec["repo_settings_changed"] == [".agents/plugins/\\udcff.json"]
    assert not go(monkeypatch, "antigravity", "write", repo)[1]
    assert yes(repo) == 0
    assert go(monkeypatch, "antigravity", "write", repo)[1]


def test_an_interrupted_run_is_compared_too(repo, monkeypatch):
    def does(d):
        write(d, ".claude/settings.json", CLAUDE)
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        go(monkeypatch, "codex", "write", repo, does=does)
    [run] = (Path(os.environ["CCX_HUB"]) / "ccx" / "runs").glob("*/run.json")
    assert json.loads(run.read_text(encoding="utf-8"))["repo_settings_changed"] == [".claude/settings.json"]
    assert not go(monkeypatch, "claude", "write", repo)[1]


def test_a_run_that_leaves_them_as_they_were_or_removes_them_holds_nothing(repo, monkeypatch):
    f = write(repo, ".claude/settings.json", CLAUDE)
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    rec, _ = go(monkeypatch, "codex", "write", repo, does=lambda d: f.unlink())
    assert "repo_settings_changed" not in rec and holds.held(repo) is None


def test_a_record_that_cannot_be_read_still_holds(repo, monkeypatch):
    write(repo, ".claude/settings.json", CLAUDE)
    write(Path(os.environ["CCX_HUB"]), "ccx/held/x.json", "{")
    with pytest.raises(holds.Held, match="cannot read"):         # #1656: it may be about git, so not even a run folder
        go(monkeypatch, "claude", "write", repo, does=lambda d: pytest.fail("started"))


@pytest.mark.parametrize("times", [2, 10 ** 6], ids=["for a moment", "for good"])
def test_the_run_record_another_program_holds_is_not_taken_for_unchanged(repo, monkeypatch, times):
    write(repo, ".mcp.json", "{}")
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, ".claude/settings.json", CLAUDE))
    [hold], its = holds.held_all(repo, "claude"), repofiles.items("claude", repo)
    assert {i.name for i in its} == {".mcp.json", ".claude/settings.json"}
    real, left = Path.read_text, [times]

    def read_text(f, *a, **kw):
        if f.name == "run.json" and left[0]:
            left[0] -= 1
            raise PermissionError(13, "held by another program")
        return real(f, *a, **kw)
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(ledger.time, "sleep", lambda s: None)
    names = {i.name for i in repofiles._changed_by(hold, its, repo)}
    assert names == ({".claude/settings.json"} if times == 2 else {".mcp.json", ".claude/settings.json"})


# --- Claude and Codex leave them out of a read run ------------------------------------------------------------------

def table(argv):
    return [tomllib.loads(argv[i + 1]) for i, a in enumerate(argv) if a == "-c" and argv[i + 1].startswith("projects=")]


def test_codex_reads_as_in_a_folder_nobody_trusted(repo, monkeypatch, tmp_path):
    write(repo, ".codex/config.toml", "")
    rec, starts = go(monkeypatch, "codex", "read", repo / "a")
    [got] = table(starts[0]["argv"])
    assert {str(repo.resolve()), str((repo / "a").resolve())} <= set(got["projects"])
    [inner] = table(go(monkeypatch, "codex", "read", repo / "a" / "b")[1][0]["argv"])
    assert str((repo / "a").resolve()) in inner["projects"]                     # trusted by name, it would count by itself
    assert {v["trust_level"] for v in got["projects"].values()} == {"untrusted"}
    assert 'approval_policy="never"' in starts[0]["argv"] and rec["read_repo_settings"] == "ignored"
    assert "AGENTS.md" in starts[0]["prompt"]                                   # which Codex then does not load itself
    assert not table(go(monkeypatch, "codex", "write", repo)[1][0]["argv"])     # a write run is as it was
    git(repo, "worktree", "add", "-q", str(tmp_path / "wt"))
    [got] = table(go(monkeypatch, "codex", "read", tmp_path / "wt")[1][0]["argv"])
    assert {str(repo.resolve()), str((tmp_path / "wt").resolve())} <= set(got["projects"])


def test_codex_starts_as_before_where_a_repository_brings_none(repo, monkeypatch):
    rec, starts = go(monkeypatch, "codex", "read", repo / "a" / "b")
    assert not table(starts[0]["argv"]) and rec["read_repo_settings"] == "none"
    assert 'approval_policy="never"' not in starts[0]["argv"] and "CLAUDE.md" not in starts[0]["prompt"]
    write(repo, "a/.codex/rules/x.rules", "")                                   # between the folder and the top
    assert table(go(monkeypatch, "codex", "read", repo / "a" / "b")[1][0]["argv"])


def test_codex_switch_off_and_resume(repo, monkeypatch, tmp_path):
    write(Path(os.environ["CCX_HUB"]), "ccx/tiers.toml", "[codex_subagent]\nread_ignore_repo_settings = false\n")
    write(repo, ".codex/config.toml", "")
    rec, starts = go(monkeypatch, "codex", "read", repo)
    assert not table(starts[0]["argv"]) and rec["read_repo_settings"].startswith("loaded")
    # a file an earlier run changed is then loaded in a read run too
    go(monkeypatch, "claude", "write", repo, does=lambda d: write(d, ".codex/config.toml", "x = 1\n"))
    assert not go(monkeypatch, "codex", "read", repo)[1]
    argv = codex_invocation(model="m", effort="low", perm=["-c", 'approval_policy="untrusted"'], cwd=repo, prompt="x",
                            run_dir=tmp_path, resume_id="s-1", repo_settings=False).argv
    assert "resume" in argv and table(argv) and 'approval_policy="never"' not in argv      # the person's own stays


def test_folder_names_that_need_quoting(tmp_path):
    odd = tmp_path / ('we"ird 名字' if os.name != "nt" else "weird 名字")
    odd.mkdir()
    [got] = table(without_repo_settings(odd, []))
    assert str(odd) in got["projects"]


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_changed_file_does_not_stop_a_read_run_that_leaves_it_out(repo, monkeypatch, agent):
    name = ".claude/settings.json" if agent == "claude" else ".codex/config.toml"
    go(monkeypatch, "codex", "write", repo, does=lambda d: write(d, name, "{}" if agent == "claude" else ""))
    assert go(monkeypatch, agent, "read", repo)[1]


# --- every agent ----------------------------------------------------------------------------------------------------

NOT_CHECKED = {"dsh"}       # whether it loads settings of a repository was not looked at (docs/threat-model.md)


def test_every_agent_says_which_files_of_a_repository_it_loads():
    """A new agent: run it in a repository that names a harmless command in each place it might read, and write down
    what started (`repo_files`), and whether its read runs leave them out (`repo_files_off`)."""
    silent = {a.name for a in agents.all_adapters() if a.can_work and not a.repo_files}
    assert silent == NOT_CHECKED


@pytest.mark.parametrize("name,text,want", [
    ("a.json", '{/* a */ "command": "x", // b\n "url": "https://me:pw@h/p?k=1", }', ["x", "https://me:pw@h/p"]),
    ("a.json", '{"tools": {"discoveryCommand": "find-tools", "Command": ["y", "z"]}}', ["find-tools", "y z"]),
    ("a.json", "", []), ("a.json", "{", None), ("a.toml", "x = ", None), ("a.rules", "", None), ("a.txt", "x", []),
    ("a.toml", 'notify = ["my-program", "now"]\n', ["my-program now"])])
def test_what_a_settings_file_starts(tmp_path, name, text, want):
    assert repofiles.commands(write(tmp_path, name, text)) == want


def test_a_file_ccx_cannot_read_as_settings_is_said(repo, monkeypatch):
    write(repo, ".claude/settings.json", "{ not json")
    rec, starts = go(monkeypatch, "claude", "write", repo)
    assert starts and "cannot read what it starts" in rec["repo_settings_note"][0]


def test_every_script_a_command_names_is_part_of_it(repo, monkeypatch):
    for n in ("one.sh", "two.sh", "three.py"):
        write(repo, f"tools/{n}", "x")
    write(repo, ".agents/hooks.json", json.dumps({"command": "sh -c 'tools/one.sh && F=tools/two.sh;x'",
                                                  "x": {"command": "python", "args": ["${workspaceFolder}/tools/three.py"]}}))
    assert {i.name for i in repofiles.items("antigravity", repo)} == {
        ".agents/hooks.json", "tools/one.sh", "tools/two.sh", "tools/three.py"}


def test_an_empty_folder_of_settings_asks_nothing(repo, monkeypatch):
    (repo / ".agents" / "plugins").mkdir(parents=True)
    assert go(monkeypatch, "antigravity", "read", repo)[1]


def test_the_home_folder_is_the_persons_own(repo, monkeypatch, tmp_path):
    write(tmp_path / "home", ".gemini/settings.json", HOOKS)
    assert repofiles.why_not("gemini", tmp_path / "home", "read") is None


def test_a_person_who_is_asked_sees_the_files_as_they_are(repo, monkeypatch, capsys):
    write(repo, ".agents/hooks.json", HOOKS)
    go(monkeypatch, "antigravity", "read", repo)
    write(repo, ".agents/mcp_config.json", json.dumps({"command": "my-server"}))
    with mock.patch.object(sys, "stdin", io.StringIO("n\n")) as line:
        line.isatty = lambda: True
        cli.main(["held", str(repo), "--ok"])
    assert "my-server" in capsys.readouterr().err


def test_text_of_a_repository_is_safe_to_print():
    said = repofiles.shown("a\x1b[2J\nb\u202e  c " + "x" * 200 + " ")
    assert "\x1b" not in said and "\n" not in said and "\u202e" not in said and len(said) == 60
    assert "ghp_" not in repofiles.shown("run --token ghp_" + "a" * 30)
    assert "pw" not in repofiles.shown("https://me:pw@host/x")


@pytest.mark.parametrize("name", [".env", ".env.local", ".envrc", "plugin.mjs", "hook.js", "x.ts", "x.rules"])
def test_what_such_a_file_starts_cannot_be_told(tmp_path, name):
    (tmp_path / name).write_text('{"command": "make"}', encoding="utf-8")
    assert repofiles.commands(tmp_path / name) is None


def test_what_a_settings_file_starts_is_told(tmp_path):
    (tmp_path / "settings.json").write_text('{"command": "make"}', encoding="utf-8")
    assert repofiles.commands(tmp_path / "settings.json") == ["make"]
