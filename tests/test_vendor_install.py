"""#1199 PR 2: login hints and status, what `ccx setup` and `ccx sync` write, and which variable says who leads come
from adapter fields, not from names in the core. With Claude Code and Codex both installed every line stays as it
was (tests/data/vendor_baseline_install.json, recorded before the change); other sets of tools get lines about the
tools they have. Fakes only; HOME is a temp folder, so no real tool home is read."""
import dataclasses
import json
import os

import pytest

from vendor_combo import INSTALL_BASELINE, install_snapshot, installed


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):          # gemini and antigravity keep their files under the home folder
        monkeypatch.setenv(var, str(home))
    for var in ("FAKE_CODEX_LOGIN", "FAKE_CLAUDE_AUTH", "FAKE_AGY_LOGIN"):
        monkeypatch.delenv(var, raising=False)


def test_both_installed_matches_the_install_baseline(tmp_path, monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    got = install_snapshot(tmp_path, monkeypatch)
    if os.environ.get("CCX_WRITE_VENDOR_BASELINE") == "1":
        INSTALL_BASELINE.parent.mkdir(parents=True, exist_ok=True)
        with open(INSTALL_BASELINE, "w", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps(got, ensure_ascii=False, indent=1) + "\n")
    want = json.loads(INSTALL_BASELINE.read_text(encoding="utf-8"))
    if os.environ.get("CCX_WRITE_VENDOR_BASELINE") != "1":
        meant(want)
    for key in want:
        assert got.get(key) == want[key], key
    assert got == want


def meant(want: dict) -> None:
    """The two changes PR 2 makes on purpose to what the recorded file says; every other line stays as recorded.
    1. `ccx agents` adds `unavailable` to a tool that lacks something (Claude Code's and Codex's rows: unchanged).
    2. With dsh running inside Codex (both variables set), a caller that is neither now gets dsh's conversation, the
       innermost, as lead_identity takes dsh for the lead there; it got Codex's before (order of an old dict)."""
    for row in want["agents"]["agents"]:
        extra = {"gemini": ["lead", "quota"], "dsh": ["quota"], "antigravity": ["lead", "quota"]}.get(row["agent"])
        if extra:
            keep = {k: v for k, v in row.items() if k != "daily_usd"}
            daily = {"daily_usd": row["daily_usd"]} if "daily_usd" in row else {}
            row.clear()
            row.update({**keep, "unavailable": extra, **daily})
    want["lead_session_id"]["codex+dsh"].update({"claude": "d", "user": "d", "None": "d"})


COMBOS = {
    "codex+gemini": ("codex", "gemini"),
    "claude+gemini": ("claude", "gemini"),
    "codex": ("codex",),
    "claude": ("claude",),
    "gemini": ("gemini",),
    "codex+antigravity": ("codex", "antigravity"),
}


@pytest.mark.parametrize("combo", list(COMBOS))
def test_setup_yes_finishes_with_any_tool_that_can_work(tmp_path, monkeypatch, combo):
    """Only Gemini CLI installed: `ccx setup --yes` stopped at step 1 with exit code 2. Now it goes on, says what
    that tool cannot do here, and suggests a first delegation to an installed tool."""
    have = COMBOS[combo]
    installed(monkeypatch, have)
    snap = install_snapshot(tmp_path, monkeypatch)
    rc, text = snap["setup_yes"]["rc"], snap["setup_yes"]["text"]
    assert rc == 0, text
    assert "needed for that direction" not in text           # it is not: the tools there are enough to start
    first = text.split("Your first delegation")[1]
    assert any(f"--to {a} " in first for a in have), first
    if not {"codex", "claude"} & set(have):
        assert "can't lead" in text and "--to " in text
    plan = snap["setup_plan"]["text"]
    assert any(f"--to {a} " in plan for a in have), plan


def test_setup_with_only_antigravity_says_to_give_it_a_model(tmp_path, monkeypatch):
    """It ships no model (needs_tier_model): the suggested first delegation alone would stop at "no model"."""
    installed(monkeypatch, ("antigravity",))
    snap = install_snapshot(tmp_path, monkeypatch)
    text = snap["setup_yes"]["text"]
    assert snap["setup_yes"]["rc"] == 0, text
    assert "ccx run --to antigravity " in text and "first give antigravity a model: add antigravity = " in text
    assert "Antigravity CLI (agy): can't lead" in text
    assert "first give antigravity a model" in snap["setup_plan"]["text"]


@pytest.mark.parametrize("combo", ["codex+gemini", "claude+gemini", "codex", "claude", "gemini"])
def test_sync_writes_nothing_into_a_tool_that_is_not_installed(tmp_path, monkeypatch, combo):
    """`ccx sync` linked the bundled skills into ~/.claude/skills and ~/.codex/skills whether or not the tool was
    there (#691 already kept memory and hooks out of a missing tool's folder)."""
    have = COMBOS[combo]
    installed(monkeypatch, have)
    plan = install_snapshot(tmp_path, monkeypatch)["sync_plan"]
    for tool, home in (("claude", "claude-home"), ("codex", "codex-home")):
        if tool not in have:
            assert not [x for x in plan["actions"] if f"<tmp>/{home}" in x.replace("\\", "/")], (tool, plan)


def test_antigravity_login_hint_names_its_own_command(tmp_path, monkeypatch):
    """`ccx doctor` told a signed-out Antigravity user to run `antigravity`, a program that does not exist; and it
    could not tell the login state at all. `agy login --status` answers it (exit 0 signed in, 1 not)."""
    installed(monkeypatch, ("codex", "antigravity"))
    monkeypatch.setenv("FAKE_AGY_LOGIN", "out")
    snap = install_snapshot(tmp_path, monkeypatch)
    rows = "\n".join(snap["doctor_logged_in"])
    assert "antigravity login" in rows and "FAIL" in rows.split("antigravity login")[1].splitlines()[0]
    assert "run `agy login`" in rows
    assert "run antigravity" not in rows and "`antigravity`" not in rows
    monkeypatch.setenv("FAKE_AGY_LOGIN", "in")
    (tmp_path / "again").mkdir()
    snap = install_snapshot(tmp_path / "again", monkeypatch)
    row = [x for x in snap["doctor_logged_in"] if "antigravity login" in x][0]
    assert " ok " in row, row


def test_setup_says_how_to_log_in_from_the_adapter(tmp_path, monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "Not logged in")
    text = install_snapshot(tmp_path, monkeypatch)["setup_yes"]["text"]
    assert "NOT logged in → run: codex login" in text
    assert "log in to codex: codex login" in text


def _swap(monkeypatch, name, **fields):
    """Make adapter `name` say `fields` (a frozen dataclass: a changed copy), as a new adapter would."""
    from ccx import agents
    real_get = agents.get
    changed = dataclasses.replace(real_get(name), **fields)
    monkeypatch.setattr(agents, "get", lambda n: changed if n == name else real_get(n))
    return changed


def test_the_lead_is_whoever_sets_its_lead_env(monkeypatch):
    """A tool that can lead and says which variable it sets for its commands is recognised, with no edit to
    lead_identity; checked from the end of the list, so the innermost of nested tools wins (dsh first, as before)."""
    from ccx.commands.common import lead_identity, lead_session_id
    _swap(monkeypatch, "gemini", can_lead=True, lead_env=("GEMINI_CLI_RUN",), session_env=("GEMINI_SESSION",))
    assert lead_identity({"GEMINI_CLI_RUN": "1"}, {}) == "gemini"
    assert lead_identity({"GEMINI_CLI_RUN": "1", "DSH_SESSION_ID": "d"}, {}) == "dsh"
    monkeypatch.setenv("GEMINI_SESSION", "g1")
    for var in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "DSH_SESSION_ID", "CCX_LEAD_SESSION"):
        monkeypatch.delenv(var, raising=False)
    assert lead_session_id("gemini") == "g1"


def test_login_files_and_login_env_come_from_the_adapter(tmp_path, monkeypatch):
    from ccx import agents
    from ccx.config import load_config, paths
    installed(monkeypatch, ("gemini", "dsh"))
    p = paths()
    cfg = load_config(p)
    home = agents.get("gemini").home()
    home.mkdir(parents=True, exist_ok=True)
    assert agents.readiness(p, cfg, ["gemini"])["gemini"]["logged_in"] is None
    (home / "oauth_creds.json").write_text("{}", encoding="utf-8")       # never read, only its presence counts
    assert agents.readiness(p, cfg, ["gemini"])["gemini"]["logged_in"] is True
    _swap(monkeypatch, "gemini", login_files=("signed-in.marker",))
    assert agents.readiness(p, cfg, ["gemini"])["gemini"]["logged_in"] is None
    (home / "signed-in.marker").write_text("", encoding="utf-8")
    assert agents.readiness(p, cfg, ["gemini"])["gemini"]["logged_in"] is True
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    assert agents.readiness(p, cfg, ["dsh"])["dsh"]["logged_in"] is True
    _swap(monkeypatch, "dsh", login_env=("OTHER_KEY",))
    assert agents.readiness(p, cfg, ["dsh"])["dsh"]["logged_in"] is None


def test_agents_lists_what_a_tool_cannot_do_here(tmp_path, monkeypatch):
    installed(monkeypatch, ("codex", "claude"))
    rows = {r["agent"]: r for r in install_snapshot(tmp_path, monkeypatch)["agents"]["agents"]}
    assert "unavailable" not in rows["claude"] and "unavailable" not in rows["codex"]
    assert set(rows["gemini"]["unavailable"]) == {"lead", "quota"}
    assert rows["dsh"]["unavailable"] == ["quota"]


def test_one_list_of_agents():
    """Adding a tool is one line in config.DELEGATE_AGENTS: agents.NAMES is that list, not a copy."""
    from ccx import agents, config
    assert agents.NAMES is config.DELEGATE_AGENTS


def test_every_adapter_has_a_label_and_login_fields_of_the_right_kind():
    from ccx import agents
    for ad in agents.all_adapters():
        assert ad.display() and ad.short_name() == ad.display().split()[0]
        for f in ("login_files", "login_env", "login_how", "lead_env", "session_env"):
            assert isinstance(getattr(ad, f), tuple), (ad.name, f)
        if ad.login_argv:
            assert ad.login_how, f"{ad.name}: a login-status command but no hint how to log in"
    ag = agents.get("antigravity")
    assert ag.login_argv == ("login", "--status") and ag.login_how == ("agy login",)
    assert ag.label == "Antigravity CLI (agy)" and ag.login_files == () and ag.lead_env == ()
