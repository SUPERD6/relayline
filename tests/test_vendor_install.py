"""#1199 PR 2: login hints and status, what `ccx setup` and `ccx sync` write, and which variable says who leads come
from adapter fields, not from names in the core. With Claude Code and Codex both installed every line stays as it
was (tests/data/vendor_baseline_install.json, recorded before the change); other sets of tools get lines about the
tools they have. Fakes only; HOME is a temp folder, so no real tool home is read."""
import dataclasses
import json
import os

import pytest

from ccx import setup
from vendor_combo import INSTALL_BASELINE, added_since, install_snapshot, installed, only_recorded


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE"):          # gemini and antigravity keep their files under the home folder
        monkeypatch.setenv(var, str(home))
    for var in ("FAKE_CODEX_LOGIN", "FAKE_CLAUDE_AUTH"):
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
    got = only_recorded(got, added_since(want))           # a tool added later is not in the recording (#1253)
    look = setup.paid_todo(["codex", "claude"])            # said since quota.paid_overflow came
    found = setup.found_line(["codex", "claude"])          # and which tools were found, in a line at the end (#1586)
    for key, lines in (("setup_yes", [*look, "", ""]), ("setup_plan", [*("  " + x for x in look), ""]),
                       ("setup_yes", [found, "", ""]), ("setup_plan", ["  " + found, ""])):
        assert got[key]["text"].count("\n".join(lines)) == 1, key
        got[key]["text"] = got[key]["text"].replace("\n".join(lines), "")
    from ccx.agents import get_it
    how = " (optional) → to use it, " + get_it("gemini")   # the same change: how to get one that is not there
    for key in ("setup_yes", "setup_plan"):
        assert got[key]["text"].count(how) == 1, key
        got[key]["text"] = got[key]["text"].replace(how, "")
    for key in want:
        assert got.get(key) == want[key], key
    assert got == want


def meant(want: dict) -> None:
    """The changes made on purpose to what the recorded file says (1 and 2: PR 2); every other line stays as recorded.
    1. `ccx agents` adds `unavailable` to a tool that lacks something (Claude Code's and Codex's rows: unchanged).
    2. With dsh running inside Codex or inside Claude Code (both tools' session variables set), a caller whose own
       variable is not set (user, None, or the other tool) now gets dsh's conversation, the innermost, whom
       lead_identity already takes for the lead there; before it got Codex's or Claude Code's (an old dict's order).
       A caller whose own variable is set gets that one, as before.
    3. Agents paid with one key share one `daily_usd`: `ccx agents` says with whom (ccx/daymoney.py)."""
    one_key = ["deepseek", "deepseek-codex", "dsh"]
    for row in want["agents"]["agents"]:
        extra = {"gemini": ["lead", "quota"], "dsh": ["quota"], "antigravity": ["lead", "quota"]}.get(row["agent"])
        if extra:
            keep = {k: v for k, v in row.items() if k != "daily_usd"}
            daily = {"daily_usd": row["daily_usd"]} if "daily_usd" in row else {}
            row.clear()
            row.update({**keep, "unavailable": extra, **daily})
        if row["agent"] in one_key:
            row["daily_usd_shared_with"] = [x for x in one_key if x != row["agent"]]
    want["lead_session_id"]["codex+dsh"].update({"claude": "d", "user": "d", "None": "d"})
    want["lead_session_id"]["claude+dsh"].update({"codex": "d", "user": "d", "None": "d"})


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
    assert "Wire both tools" not in text and "[4/7] Wire the installed tools" in text      # both: as before
    plan = snap["setup_plan"]["text"]
    assert any(f"--to {a} " in plan for a in have), plan


def test_setup_with_only_antigravity_asks_for_no_model(tmp_path, monkeypatch):
    """It ships no model, and the suggested first delegation runs all the same, on the account's own."""
    installed(monkeypatch, ("antigravity",))
    snap = install_snapshot(tmp_path, monkeypatch)
    text = snap["setup_yes"]["text"]
    assert snap["setup_yes"]["rc"] == 0, text
    assert "ccx run --to antigravity " in text and "first give" not in text       # the account's own model
    assert "Antigravity CLI (agy): can't lead" in text
    assert "ccx run --to antigravity " in snap["setup_plan"]["text"]


@pytest.mark.parametrize("combo", ["codex+gemini", "claude+gemini", "codex", "claude", "gemini"])
def test_sync_writes_nothing_into_a_tool_that_is_not_installed(tmp_path, monkeypatch, combo):
    """`ccx sync` linked the bundled skills into ~/.claude/skills and ~/.codex/skills whether or not the tool was
    there (#691 already kept memory and hooks out of a missing tool's folder). A tool never used here has neither
    its program nor its folder (conftest makes both folders: the absent one's is taken away)."""
    have = COMBOS[combo]
    installed(monkeypatch, have)
    for tool, home in (("claude", "claude-home"), ("codex", "codex-home")):
        if tool not in have:
            (tmp_path / home).rmdir()
    plan = install_snapshot(tmp_path, monkeypatch)["sync_plan"]
    for tool, home in (("claude", "claude-home"), ("codex", "codex-home")):
        if tool not in have:
            assert not [x for x in plan["actions"] if f"<tmp>/{home}" in x.replace("\\", "/")], (tool, plan)
            assert not (tmp_path / home).exists()


@pytest.mark.parametrize("tool,home,other", [("claude", "claude-home", "codex"), ("codex", "codex-home", "claude")])
def test_sync_still_links_skills_for_a_desktop_only_tool(tmp_path, monkeypatch, tool, home, other):
    """Claude Code used only from its desktop app or an IDE plugin has no `claude` on PATH but has its folder: the
    skills are linked there as before this PR (memory and hooks were not written for it before either, #691)."""
    installed(monkeypatch, (other,))
    assert (tmp_path / home).is_dir()                              # its folder, under the test's own home
    plan = install_snapshot(tmp_path, monkeypatch)["sync_plan"]
    links = [x for x in plan["actions"] if f"link skill agent-delegate: <tmp>/{home}/skills/" in x]
    assert links, plan
    assert f"(skip) memory: {tool} not installed" in plan["actions"]


def test_antigravity_login_is_unknown_and_never_names_a_missing_program(tmp_path, monkeypatch):
    """`ccx doctor` and `ccx setup` must not tell anyone to run `antigravity`, a program that does not exist (it is
    `agy`). ccx does not run `agy login --status` on a version older than the one it was seen on (the fake is 1.5.31): the
    login state shows Unknown, and nothing is started but `agy --version`."""
    from ccx import doctor
    ran = []
    real_run = doctor._run

    def run(argv, *a, **k):
        ran.append(list(argv))
        return real_run(argv, *a, **k)
    monkeypatch.setattr(doctor, "_run", run)
    installed(monkeypatch, ("codex", "antigravity"))
    snap = install_snapshot(tmp_path, monkeypatch)
    row = [x for x in snap["doctor_logged_in"] if "antigravity login" in x][0]
    assert "Unknown" in row, row
    assert not [a for a in ran if "fake_antigravity" in " ".join(a) and "--version" not in a], ran
    text = "\n".join(snap["doctor_logged_in"]) + snap["setup_yes"]["text"]
    assert "run antigravity" not in text and "`antigravity`" not in text
    assert "antigravity installed, login unknown" in snap["setup_yes"]["text"]
    from ccx import agents
    assert agents.get("antigravity").login_hint() == "`agy login`"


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


@pytest.mark.parametrize("combo", ["codex+gemini", "claude+gemini", "codex", "claude", "gemini", "codex+antigravity"])
def test_doctor_needs_one_tool_that_takes_work_not_both_official_ones(tmp_path, monkeypatch, combo):
    """#1199 step 3: `ccx doctor` failed for each official CLI that was not installed and told the person to install
    it, also when Gemini CLI or one official tool already takes the work. Now a missing official tool is optional
    while an installed one can take work; nothing installed fails as before (tests/test_audit_low_691.py)."""
    have = COMBOS[combo]
    installed(monkeypatch, have)
    rows = install_snapshot(tmp_path, monkeypatch)["doctor_logged_in"]
    for absent in (a for a in ("claude", "codex") if a not in have):
        row = [x for x in rows if x.startswith(f"{absent} CLI")]
        assert len(row) == 1 and "(optional)" in row[0] and "info" in row[0] and "FAIL" not in row[0], rows
        assert "not needed while" in row[0], row
    assert not [x for x in rows if "FAIL" in x or x.strip().startswith(("1. install", "2. install"))], rows


@pytest.mark.parametrize("only,says", [
    ("dsh", "name it (ccx run --to dsh ...)"),                       # billed per token: --to auto never picks it
    ("antigravity", "has no model yet: add antigravity = "),         # ships no model, the tiers table gives none
])
def test_doctor_is_not_ready_when_auto_would_pick_a_tool_that_is_not_there(tmp_path, monkeypatch, capsys, only, says):
    """#1253 review: doctor asked "is anything installed that can work" while `--to auto` asks "is anything installed
    it may pick by itself". With only dsh, or only Antigravity without a model, doctor said ready (exit 0) and
    `--to auto` went to the Codex that is not there. Now both ask pickable.auto_installed: the official tools
    fail as before, and the installed one says how to use it."""
    from ccx.commands.common import auto_pool
    from ccx.config import load_config, paths
    from ccx.doctor import doctor
    installed(monkeypatch, (only,))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake-key")
    assert auto_pool(load_config(paths()))[0] == ["codex", "claude"]        # what --to auto falls back to: not there
    assert doctor(paths()) is False
    out = capsys.readouterr().out
    lines = out.splitlines()
    for agent in ("claude", "codex"):
        assert any(x.startswith(f"{agent} CLI ") and "FAIL" in x for x in lines), out
    row = [x for x in lines if x.startswith(f"{only} for --to auto")]
    assert row and "WARN" in row[0] and says in row[0], out
    assert f"or use what is installed: " in out and says in out.split("To do, in this order:")[1]


def test_doctor_as_codex_lead_still_needs_codex(tmp_path, monkeypatch, capsys):
    """`ccx doctor --codex-lead` checks Codex as the lead: Claude Code taking the work does not make Codex optional."""
    from ccx.config import paths
    from ccx.doctor import doctor
    installed(monkeypatch, ("claude",))
    assert doctor(paths(), codex_lead=True) is False
    lines = capsys.readouterr().out.splitlines()
    assert any(x.startswith("codex CLI ") and "FAIL" in x and "not on PATH" in x for x in lines), lines
    doctor(paths())                                                   # not as the lead: optional, as above
    lines = capsys.readouterr().out.splitlines()
    assert any(x.startswith("codex CLI (optional)") and "info" in x for x in lines), lines


def test_doctor_with_nothing_installed_still_fails_each_official_tool(tmp_path, monkeypatch, capsys):
    from ccx.config import paths
    from ccx.doctor import doctor
    installed(monkeypatch, ())
    assert doctor(paths()) is False
    out = capsys.readouterr().out
    for agent in ("claude", "codex"):
        assert any(x.startswith(f"{agent} CLI") and "FAIL" in x and "not on PATH" in x for x in out.splitlines())
        assert f"install the {agent} CLI" in out


def test_a_model_name_is_whose_column_has_it_and_a_shared_one_needs_one_vendor():
    """tiermodels.agent_of reads every subscription tool's column, not three spelled out (#1199 step 3). A name in
    the columns of two vendors is nobody's (as before for Claude Code and Codex); in two tools of one vendor (Gemini
    CLI and Antigravity CLI run the same models) it is the one added first, so adding a tool takes no name away."""
    from ccx import agents, tiermodels
    from ccx.config import load_config, paths
    assert tiermodels.named()[:4] == ("codex", "claude", "gemini", "antigravity")    # a new tool comes after these
    assert tiermodels.named() == tuple(a.name for a in agents.all_adapters() if not a.pay_per_token)
    assert "dsh" not in tiermodels.named()                                          # billed per token
    cfg = load_config(paths())
    for model, agent in (("gpt-6-luna", "codex"), ("sonnet", "claude"), ("flash", "gemini"), ("pro", "gemini")):
        assert tiermodels.agent_of(cfg, model) == agent, model
    row = lambda **cols: {"tiers": {"T3": {a: {"model": m} for a, m in cols.items()}}}       # noqa: E731
    assert tiermodels.agent_of(row(claude="shared", codex="shared"), "shared") is None
    assert tiermodels.agent_of(row(gemini="g-pro", antigravity="g-pro"), "g-pro") == "gemini"
    assert tiermodels.agent_of(row(antigravity="g-pro"), "g-pro") == "antigravity"
    assert tiermodels.agent_of(row(gemini="m", claude="m"), "m") is None
    assert tiermodels.agent_of(row(dsh="deepseek-flash"), "deepseek-flash") is None       # dsh's column not read


def test_turn_as_offers_every_tool_that_can_lead_and_its_other_name(monkeypatch):
    """`ccx turn --as` listed claude, codex, deepseek, dsh by hand; now from can_lead and config.LEAD_ALIASES, the same
    four today (tests/data/cli_surface.json unchanged), and a tool whose adapter says it can lead is offered too."""
    from ccx import agents, cli
    from ccx.commands import board as cmd_board

    def choices():
        p = cli.build_parser()
        sub = next(a for a in p._actions if a.__class__.__name__ == "_SubParsersAction").choices["turn"]
        return next(a for a in sub._actions if "--as" in a.option_strings).choices
    assert choices() == ["claude", "codex", "deepseek", "dsh"]
    _swap(monkeypatch, "gemini", can_lead=True)
    assert cmd_board._lead_choices() == ["claude", "codex", "deepseek", "dsh", "gemini"]
    assert agents.leads() == ("codex", "claude", "gemini", "dsh")


def test_every_adapter_has_a_label_and_login_fields_of_the_right_kind():
    from ccx import agents
    for ad in agents.all_adapters():
        assert ad.display() and ad.short_name() == ad.display().split()[0]
        for f in ("login_files", "login_env", "login_how", "lead_env", "session_env"):
            assert isinstance(getattr(ad, f), tuple), (ad.name, f)
        if ad.login_argv:
            assert ad.login_how, f"{ad.name}: a login-status command but no hint how to log in"
    ag = agents.get("antigravity")
    assert ag.asks_since == (1, 6, 1) and ag.login_how == ("agy login",)   # an older one may open a browser instead
    assert ag.label == "Antigravity CLI (agy)" and ag.login_files == ()
    assert ag.lead_env == ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_CONVERSATION_ID") and not ag.can_lead
