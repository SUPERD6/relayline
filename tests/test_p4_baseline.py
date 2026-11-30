"""The baseline comparison's two arms, self and ccxroute (#629). Fake CLIs only: no paid request, no real Claude/Codex,
no credential read. The token variable is only ever named."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_eval_preflight import machine  # noqa: F401  (fixture: a person's machine with sentinels)
from test_p4_long_session import fake_engine  # noqa: F401
from test_p4_round2 import _r2_engine, task_file

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))
sys.path.insert(0, str(ROOT))
import baseline_arms as BL
import p4_long_session as P
import preflight as PF
from ccx import lead_slim

FAKE = ROOT / "tests" / "fakes" / "p4_baseline_lead.py"
TOOLS = "Read,Grep,Glob,Edit,Write,Bash"
TASK = {"id": "t", "repo": "fake", "commit": "1" * 40, "brief": "Add feature one.", "tests": ["tests/test_new.py"],
        "code": ["pkg/mod.py"]}
RULE = lead_slim.route_map_guidance({"lead": {"route_map": True}})
SECRET = "sk-test-NOT-A-REAL-TOKEN-0000"       # a made-up value: it must never appear in any output
FLAGS = ["--claude-isolation", "ccx-home", "--neutral-prompt", "--episode-size", "1", "--lead-budget", "1.5",
         "--child-budget", "1.0", "--max-invalid-rows", "3", "--budget", "10"]


def run_script(args, tmp_path, token=True):
    env = {**os.environ, "CCX_NO_QUOTA_PROBE": "1", "CCX_CLAUDE_BIN": str(FAKE)}
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = SECRET
    return subprocess.run([sys.executable, str(Path(P.__file__).resolve()), "--dry-run",
                           "--out", str(tmp_path / "results.jsonl"), *args],
                          cwd=tmp_path, capture_output=True, encoding="utf-8", errors="replace", env=env)


def baseline_dry(tmp_path, *extra, flags=FLAGS, split="r2b"):
    if split == "r2b":
        f, sha = task_file(tmp_path, 3)
        split_args = ["--split", "r2b", "--tasks-file", str(f), "--tasks-sha256", sha]
    else:                       # a non-round-2 split keeps no default for --max-invalid-rows
        split_args = ["--split", split]
    return run_script([*split_args, "--arms", "self,ccxroute", *flags, *extra], tmp_path)


def unit(tmp_path, arm):
    return PF.Unit(f"1-1-{arm}", tmp_path, tmp_path / f"repo-{arm}", tmp_path / f"hub-{arm}", **BL.unit_kwargs(arm))


# ------------------------------------------------------------------ the homes

def test_self_home_is_empty_and_ccxroute_home_is_ccxs_install_with_the_route_rule(tmp_path):
    homes = {}
    for arm in BL.ARMS:
        home, hub = BL.render_home(arm, tmp_path / arm)
        homes[arm] = (home, hub)
    home, hub = homes["self"]
    assert list(home.iterdir()) == [] and BL.ccx_trace(home) == []           # no CLAUDE.md, hooks, skills, MCP, trace
    assert not (hub / "ccx" / "settings.toml").exists()                      # self's hub is left as it is
    home, hub = homes["ccxroute"]
    assert sorted(p.name for p in home.iterdir()) == ["CLAUDE.md", "settings.json", "skills"]
    md = (home / "CLAUDE.md").read_text(encoding="utf-8")
    assert md.count(RULE) == 1 and "Task split rule (v0)" in md              # the rule's own text, once
    assert (hub / "ccx" / "settings.toml").read_text(encoding="utf-8") == "[lead]\nroute_map = true\n"
    snap = BL.snapshot_home(home, hub)
    assert snap["mcp_entries"] == [] and snap["skills"] == PF.ccx_skill_names()
    assert "agent-delegate" in snap["skills"] and snap["ccx_trace"]          # ccx is there, by design
    data = json.loads((home / "settings.json").read_text(encoding="utf-8"))
    assert sorted(data["hooks"]) == ["SessionStart", "UserPromptSubmit"]


def test_ccx_turn_output_carries_the_rule_for_ccxroute_and_not_for_self(tmp_path):
    out = {}
    for arm in BL.ARMS:
        _, hub = BL.render_home(arm, tmp_path / arm)
        env = {**os.environ, "CCX_HUB": str(hub), "CCX_NO_LOCATE": "1", "CCX_NO_QUOTA_PROBE": "1"}
        r = subprocess.run([sys.executable, str(ROOT / "ccx.py"), "turn", "--as", "claude"], cwd=tmp_path, env=env,
                           input=json.dumps({"cwd": str(tmp_path)}), capture_output=True, encoding="utf-8",
                           errors="replace", timeout=60)
        assert r.returncode == 0, r.stdout + r.stderr
        out[arm] = r.stdout
    assert out["ccxroute"].count(RULE) == 1 and RULE not in out["self"]


def test_prepare_builds_the_two_homes_and_the_same_lead_settings(machine, tmp_path):  # noqa: F811
    units, envs = {}, {}
    for arm in BL.ARMS:
        u = PF.Unit(key=f"1-t-{arm}", work=machine["work"], repo=machine["repo"], hub=machine["work"] / f"h-{arm}",
                    codex_home=machine["codex"], **BL.unit_kwargs(arm))
        (u.hub / "ccx").mkdir(parents=True)
        BL.configure_hub(u.hub, arm)
        envs[arm] = PF.prepare(u)
        units[arm] = u
    s, r = units["self"], units["ccxroute"]
    assert s.claude == "config-dir" and r.claude == "ccx-home"
    assert list(s.claude_dir.iterdir()) == []                                # nothing: not CLAUDE.md, settings or skills
    assert "ccx" not in json.dumps(sorted(str(p) for p in s.claude_dir.rglob("*"))).lower()
    assert sorted(p.name for p in r.claude_dir.iterdir()) == ["CLAUDE.md", "settings.json", "skills"]
    for arm in BL.ARMS:                                                      # the login is by name, a folder each
        assert envs[arm]["CLAUDE_CONFIG_DIR"] == str(units[arm].claude_dir)
    # one lead command line shape: user,project,local and a lead settings file (hooks not disabled), in both
    fs, fr = PF.lead_flags(s), PF.lead_flags(r)
    assert fs[:3] == fr[:3] == ["--setting-sources", "user,project,local", "--settings"]
    ls = json.loads(s.lead_settings_file.read_text(encoding="utf-8"))
    lr = json.loads(r.lead_settings_file.read_text(encoding="utf-8"))
    assert sorted(ls) == sorted(lr) and "disableAllHooks" not in ls and "disableAllHooks" not in lr
    assert ls["autoMemoryEnabled"] is lr["autoMemoryEnabled"] is False
    assert ls["claudeMdExcludes"] == lr["claudeMdExcludes"] and ls["claudeMdExcludes"]   # the user's CLAUDE.md and rules
    # the fresh homes see none of the person's things; the audit of an empty stream is clean for both
    assert PF.audit(s, "")["clean"] and PF.audit(r, "")["clean"]


def test_audit_of_the_self_lead_allows_bundled_skills_only(machine):  # noqa: F811
    u = PF.Unit(key="1-t-self", work=machine["work"], repo=machine["repo"], hub=machine["work"] / "h-self",
                codex_home=machine["codex"], **BL.unit_kwargs("self"))

    def init(skills):
        return json.dumps({"type": "system", "subtype": "init", "model": "m", "mcp_servers": [], "skills": skills,
                           "slash_commands": [], "output_style": "default", "agents": [], "plugins": []})
    ok = PF.audit(u, init(["update-config", "simplify"]))
    assert ok["clean"] and ok["init"]["bundled_skills"] == ["simplify", "update-config"]
    assert not PF.audit(u, init(["agent-delegate"]))["clean"]                # a ccx skill in self is a problem
    hook = json.dumps({"type": "system", "subtype": "hook_started", "hook_name": "SessionStart:startup"})
    assert "hook ran: SessionStart:startup" in PF.audit(u, hook)["problems"]  # and no hook runs there
    old = PF.Unit(key="1-t-self", work=machine["work"], repo=machine["repo"], hub=machine["work"] / "h-self",
                  codex_home=machine["codex"], claude="ccx-home")
    assert not PF.audit(old, init(["simplify"]))["clean"]                    # a lead not marked skill_lead: unchanged


# ------------------------------------------------------------------ prompt and command line

def test_neutral_prompt_is_the_common_text_plus_the_brief_and_identical_for_both_arms():
    one = P.prompt(TASK, "self", 1.0, neutral=True)
    two = P.prompt(TASK, "ccxroute", 1.0, neutral=True)
    assert one == two and TASK["brief"] in one and one.endswith(TASK["brief"])
    for sentence in ("Do all implementation", "Do not edit code yourself", "Delegate", "DONE:", "ccx"):
        assert sentence not in one
    src = {**TASK, "src_layout": True, "pythonpath": "src"}
    assert P.prompt(src, "self", 1.0, neutral=True) == P.prompt(src, "ccxroute", 1.0, neutral=True)


def test_existing_prompts_are_unchanged():
    common = ("The repository has been reset to a different historical parent for this task. "
              "Earlier code changes are intentionally absent; conversation context is preserved. "
              "Implement only the request below. Do not fetch history or packages, commit, or inspect other "
              "sessions, grading files, or evaluation artifacts. Run relevant existing tests, using "
              "python -m pytest -q -o addopts= with PYTHONPATH=. . Do not change existing tests.\n\n"
              + TASK["brief"] + "\n\n")
    assert P.prompt(TASK, "self", 1.0) == (common + "Do all implementation and checking yourself. Do not use Agent, "
                                           "ccx, or another model/CLI." + "\nFinish with one line DONE: <summary>.")
    long = P.prompt(TASK, "ccxlong", 1.0, Path("/x/p4_receipt.py"))
    assert long.startswith(common + "Do not edit code yourself. Delegate the request verbatim to Codex")
    assert long.endswith("\nFinish with one line DONE: <summary>.")
    assert P.prompt(TASK, "self", 1.0, neutral=False) == P.prompt(TASK, "self", 1.0)


def test_both_arms_get_one_lead_command_line_with_skills_and_a_session_file(monkeypatch, tmp_path):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKE))
    argvs = {arm: P.lead_argv(unit(tmp_path, arm), "sid-" + arm, 1, 1.5, baseline=True) for arm in BL.ARMS}
    norm = {arm: BL.normalized_argv(v) for arm, v in argvs.items()}
    assert norm["self"] == norm["ccxroute"] and BL.argv_sha256(argvs["self"]) == BL.argv_sha256(argvs["ccxroute"])
    assert argvs["self"] != argvs["ccxroute"]                                # only the settings path and session id
    for argv in argvs.values():
        assert "--disable-slash-commands" not in argv and "--no-session-persistence" not in argv
        assert "--strict-mcp-config" in argv and "--session-id" in argv
        tools, allowed = argv[argv.index("--tools") + 1], argv[argv.index("--allowed-tools") + 1]
        assert "Skill" in tools.split(",") and "Skill" in allowed.split()
        assert "Agent" not in tools.split(",") and "--agents" not in argv
        assert argv[argv.index("--max-budget-usd") + 1] == "1.5"
        assert argv[argv.index("--setting-sources") + 1] == "user,project,local"
    assert argvs["self"][argvs["self"].index("--tools") + 1] == TOOLS + ",Skill"


def test_the_existing_lead_command_line_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("CCX_CLAUDE_BIN", str(FAKE))
    legacy = PF.Unit("1-1-self", tmp_path, tmp_path / "r", tmp_path / "h")
    argv = P.lead_argv(legacy, "sid", 1, 1.5)
    assert "--disable-slash-commands" in argv and "Skill" not in argv[argv.index("--tools") + 1]
    assert argv[argv.index("--setting-sources") + 1] == "project,local"
    assert argv == P.lead_argv(legacy, "sid", 1, 1.5, baseline=False)
    with pytest.raises(ValueError):
        BL.lead_argv(["claude", "--tools", "Read", "--allowed-tools", "Read", "--disable-slash-commands",
                      "--no-session-persistence"])


# ------------------------------------------------------------------ options: new, opt-in, and strict

def test_new_options_default_off_and_the_default_arms_are_unchanged():
    a = P.parser().parse_args(["--dry-run"])
    assert a.claude_isolation == "flags" and a.neutral_prompt is False and a.arms == "self,ccxlong"
    assert P.ARMS == ("self", "ccxlong") and BL.ARMS == ("self", "ccxroute")
    P.resolve_options(a)
    BL.validate(a, ("self", "ccxlong"))                                      # nothing asked: nothing refused
    assert BL.in_baseline(a) is False


@pytest.mark.parametrize("drop,message", [
    (["--neutral-prompt"], "--neutral-prompt is required"),
    (["--claude-isolation", "ccx-home"], "--claude-isolation ccx-home is required"),
    (["--max-invalid-rows", "3"], "--max-invalid-rows 3 is required"),
])
def test_baseline_arms_refuse_a_missing_piece(tmp_path, drop, message):
    flags = list(FLAGS)
    for item in drop:
        flags.remove(item)
    r = baseline_dry(tmp_path, flags=flags, split="dev" if "--max-invalid-rows" in drop else "r2b")
    assert r.returncode != 0 and message in r.stderr and "no model called" in r.stderr


def test_baseline_arms_refuse_other_caps_sizes_and_arm_mixes(tmp_path):
    for flag, value, message in (("--child-budget", "1.5", "--lead-budget 1.5 --child-budget 1"),
                                 ("--lead-budget", "0.5", "--lead-budget 1.5 --child-budget 1"),
                                 ("--episode-size", "3", "--episode-size 1 is required")):
        flags = list(FLAGS)
        flags[flags.index(flag) + 1] = value
        r = baseline_dry(tmp_path, flags=flags)
        assert r.returncode != 0 and message in r.stderr, (flag, r.stderr)
    f, sha = task_file(tmp_path, 3)
    for arms in ("ccxroute", "self,ccxroute,ccxlong"):
        r = run_script(["--split", "r2b", "--tasks-file", str(f), "--tasks-sha256", sha, "--arms", arms, *FLAGS],
                       tmp_path)
        assert r.returncode != 0, arms
    r = run_script(["--split", "r2b", "--tasks-file", str(f), "--tasks-sha256", sha, "--budget", "10",
                    "--neutral-prompt"], tmp_path)
    assert r.returncode != 0 and "--neutral-prompt applies to the baseline arms" in r.stderr


def test_dry_run_prints_the_context_rule_argv_hashes_caps_and_never_a_token(tmp_path):
    r = baseline_dry(tmp_path)
    assert r.returncode == 0, r.stderr
    assert SECRET not in r.stdout and SECRET not in r.stderr and "OAUTH" in r.stdout    # the name only
    plan = json.loads(r.stdout)
    b = plan["baseline"]
    assert b["arms"] == ["self", "ccxroute"] and b["episode_size"] == 1 and b["max_invalid_rows"] == 3
    assert b["home"]["self"]["files"] == [] and b["home"]["self"]["ccx_trace"] == []
    assert b["home"]["self"]["claude_isolation"] == "config-dir" and b["home"]["ccxroute"]["claude_isolation"] == "ccx-home"
    route = b["home"]["ccxroute"]
    assert {f["path"] for f in route["files"]} >= {"CLAUDE.md", "settings.json", "skills/agent-delegate/SKILL.md"}
    assert all(len(f["sha256"]) == 64 for f in route["files"]) and route["mcp_entries"] == []
    assert "agent-delegate" in route["skills"]
    md = next(f for f in route["files"] if f["path"] == "CLAUDE.md")
    assert md["hub_path_normalized"] is True and "sha256_raw" not in md       # the temporary folder name is not printed
    assert b["route_map_rule"] == RULE and b["route_map_rule_in_ccxroute_claude_md"] is True
    assert b["PROVEN_CELLS"] == [list(c) for c in lead_slim.PROVEN_CELLS]
    assert b["lead_argv_identical"] is True and b["lead_argv"]["self"] == b["lead_argv"]["ccxroute"]
    assert "--disable-slash-commands" not in b["lead_argv"]["self"] and "--strict-mcp-config" in b["lead_argv"]["self"]
    assert BL.SETTINGS_PLACEHOLDER in b["lead_argv"]["self"]
    assert b["prompt_identical"] is True and b["prompt_sha256"]["self"] == b["prompt_sha256"]["ccxroute"]
    assert len(b["prompt_sha256"]["self"]) == 3 and all(len(v) == 64 for v in b["prompt_sha256"]["self"].values())
    assert b["caps"]["self"] == {"lead_usd": 1.5, "child_usd": 0.0, "reservation_usd": 1.5}
    assert b["caps"]["ccxroute"] == {"lead_usd": 1.5, "child_usd": 1.0, "reservation_usd": 2.5}
    assert b["login"]["set"] is True and b["login"]["env"] == "CLAUDE_CODE_OAUTH_TOKEN"
    assert b["mcp"] and b["runtime_checks"]
    assert plan["budget_envelope"]["max_task_reservation_usd"] == 2.5
    assert {u["arm"] for u in plan["units"]} == {"self", "ccxroute"} and len({u["episode"] for u in plan["units"]}) == 3
    assert plan["estimate"]["by_arm"].keys() == {"self", "ccxroute"}
    assert plan["claude_isolation"] == "ccx-home"
    again = baseline_dry(tmp_path)
    assert json.loads(again.stdout)["baseline"] == b                         # deterministic: the same hashes twice
    nologin = run_script(["--split", "r2b", "--tasks-file", str(task_file(tmp_path, 3)[0]), "--tasks-sha256",
                          task_file(tmp_path, 3)[1], "--arms", "self,ccxroute", *FLAGS], tmp_path, token=False)
    assert nologin.returncode == 0 and json.loads(nologin.stdout)["baseline"]["login"]["set"] is False


def test_a_default_dry_run_has_no_baseline_block(tmp_path):
    r = run_script(["--split", "dev", "--budget", "10"], tmp_path, token=False)
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    assert "baseline" not in plan and plan["claude_isolation"] == "flags" and plan["arms"] == ["self", "ccxlong"]


# ------------------------------------------------------------------ what a row records

def stream(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


def msg(mid, usage, content=(), parent=None):
    ev = {"type": "assistant", "message": {"id": mid, "usage": usage, "content": list(content)}}
    if parent:
        ev["parent_tool_use_id"] = parent
    return ev


def test_request_usage_splits_new_input_cache_read_and_cache_write_per_request():
    text = stream(msg("a", {"input_tokens": 1, "cache_read_input_tokens": 2, "cache_creation_input_tokens": 3,
                           "output_tokens": 4}),
                  msg("sub", {"input_tokens": 90, "output_tokens": 90}, parent="t"),            # a sub-agent: not the lead's
                  msg("b", {"input_tokens": 5, "cache_read_input_tokens": 6, "output_tokens": 7}),
                  msg("b", {"input_tokens": 5, "cache_read_input_tokens": 60, "cache_creation_input_tokens": 8,
                            "output_tokens": 7}))                                                  # same id: the last wins
    assert BL.request_usage(text) == [
        {"input_tokens": 1, "cache_read_tokens": 2, "cache_write_tokens": 3, "output_tokens": 4},
        {"input_tokens": 5, "cache_read_tokens": 60, "cache_write_tokens": 8, "output_tokens": 7}]
    assert BL.request_usage("") == [] and BL.request_usage("not json\n") == []
    # the existing telemetry keeps its own shape (the sums per request), unchanged
    tel = P.telemetry(text)
    assert tel["context_tokens"] == [6, 73] and tel["context_first"] == 6


def test_ccx_calls_count_the_sub_command_word_only():
    def bash(cmd):
        return {"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": cmd}}
    text = stream(msg("a", {}, [bash('python "/x/ccx.py" mem delta --as claude'), bash("ls -la"),
                                bash('ccx run --to codex "do the SECRET thing"'), bash("python -m ccx peek codex")]),
                  msg("b", {}, [bash('python "/x/p4_receipt.py" run --to codex "x"'),
                                {"type": "tool_use", "id": "r", "name": "Read", "input": {"file_path": "ccx run"}}]),
                  msg("sub", {}, [bash("ccx run again")], parent="t"))
    calls = BL.ccx_calls(text)
    assert calls == {"total": 4, "by_subcommand": {"mem": 1, "peek": 1, "run": 2}}
    assert "SECRET" not in json.dumps(calls)                                  # no argument text is kept


def row_for(arm, skills, home=None, ccx_usd=0.0, run_ids=()):
    init = {"type": "system", "subtype": "init", "skills": skills}
    home = home if home is not None else {"files": [], "skills": [], "mcp_entries": [], "ccx_trace": []}
    return BL.row_facts(arm, stream(init, msg("a", {"input_tokens": 1})), home, ["claude", "--settings", "f"],
                        {"ccx_usd": ccx_usd, "ccx_run_ids": list(run_ids)}, 0.0 if arm == "self" else 1.0)


def test_row_facts_mark_a_row_that_is_not_what_its_arm_says():
    names = PF.ccx_skill_names()
    assert row_for("ccxroute", ["simplify", *names])["invalid"] is None
    assert row_for("ccxroute", ["relayline:" + n for n in names])["ccx_skills_listed"] is True    # plugin prefix ok
    assert row_for("ccxroute", ["simplify"])["invalid"] == "ccxroute_skills_not_listed"
    assert row_for("ccxroute", names[:1])["invalid"] == "ccxroute_skills_not_listed"
    assert row_for("self", ["simplify", "update-config"])["invalid"] is None
    leak = row_for("self", ["simplify", names[0]])
    assert leak["invalid"] == "self_has_ccx_skills" and leak["ccx_skills_in_self"] == [names[0]]
    dirty = {"files": [{"path": "CLAUDE.md"}], "skills": [], "mcp_entries": [], "ccx_trace": ["CLAUDE.md"]}
    assert row_for("self", [], dirty)["invalid"] == "self_home_not_empty"
    mcp = {"files": [], "skills": [], "mcp_entries": ["settings.json"], "ccx_trace": []}
    assert row_for("ccxroute", names, mcp)["invalid"] == "baseline_home_has_mcp_entry"
    none = BL.row_facts("ccxroute", stream(msg("a", {})), {"files": [], "skills": [], "mcp_entries": [], "ccx_trace": []},
                        ["claude"], {}, 1.0)
    assert none["init_skills"] is None and none["invalid"] == "ccxroute_skills_not_listed"   # unknown is not valid
    over = row_for("ccxroute", names, ccx_usd=1.2, run_ids=["r1"])
    assert over["child_over_allowance"] is True and over["dispatches"] == 1
    assert P.invalid_reason({"cost_complete": True, "baseline": {"invalid": "self_has_ccx_skills"}}) == "self_has_ccx_skills"
    assert P.invalid_reason({"cost_complete": True}) is None                 # a row without the block: as before


# ------------------------------------------------------------------ a run with the fake lead

def baseline_engine(fake_engine, monkeypatch, tmp_path, route_skills=None, n=2):  # noqa: F811
    a, ts, log = _r2_engine(fake_engine, monkeypatch, tmp_path, lambda hub: [])
    monkeypatch.setattr(P.r5.r3, "lead_argv", lambda *x, **k: [
        sys.executable, str(FAKE), "--model", "sonnet", "--tools", TOOLS, "--allowed-tools", TOOLS.replace(",", " "),
        "--strict-mcp-config", "--disable-slash-commands"])
    a.lead_budget, a.child_budget, a.self_lead_budget = 1.5, 1.0, None
    a.claude_isolation, a.neutral_prompt, a.baseline, a.arms = "ccx-home", True, True, "self,ccxroute"
    monkeypatch.setenv("P4_FAKE_ROUTE_SKILLS", json.dumps(PF.ccx_skill_names() if route_skills is None else route_skills))
    monkeypatch.setenv("P4_FAKE_CCX_CALL", "1")
    return a, ts[:n], log


def test_a_fake_run_of_both_arms_records_per_request_tokens_calls_and_one_prompt_and_argv(
        fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path)
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 0
    entries = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    by = {arm: [e for e in entries if e["arm"] == arm] for arm in BL.ARMS}
    assert len(by["self"]) == len(by["ccxroute"]) == 2
    assert {e["prompt"] for e in by["self"]} == {e["prompt"] for e in by["ccxroute"]}     # one prompt, both arms
    for e in entries:
        assert "Do all implementation" not in e["prompt"] and "Delegate" not in e["prompt"]
        assert "--disable-slash-commands" not in e["argv"] and "--no-session-persistence" not in e["argv"]
        assert "Skill" in e["argv"][e["argv"].index("--tools") + 1].split(",")
        assert "Skill" in e["argv"][e["argv"].index("--allowed-tools") + 1].split()
    argvs = {arm: {tuple(BL.normalized_argv(e["argv"])) for e in v} for arm, v in by.items()}
    assert len(argvs["self"]) == 1 and argvs["self"] == argvs["ccxroute"]
    rows = P.read_jsonl(a.out)
    assert len(rows) == 4
    for row in rows:
        arm, b = row["arm"], row["baseline"]
        assert row["claude_isolation"] == ("config-dir" if arm == "self" else "ccx-home")
        assert b["request_tokens"] == [
            {"input_tokens": 10, "cache_read_tokens": 0, "cache_write_tokens": 300, "output_tokens": 5},
            {"input_tokens": 3, "cache_read_tokens": 300, "cache_write_tokens": 40, "output_tokens": 9}]
        assert b["ccx_calls"] == ({"total": 1, "by_subcommand": {"mem": 1}} if arm == "ccxroute"
                                  else {"total": 0, "by_subcommand": {}})
        assert b["dispatches"] == 0 and b["invalid"] is None and row["invalid_reason"] is None
        assert len(b["lead_argv_sha256"]) == 64      # the log holds argv without the interpreter, so only equality below
        assert row["lead_allowance_usd"] == 1.5 and row["reservation_usd"] == (1.5 if arm == "self" else 2.5)
        assert row["child_allowance_usd"] == (0.0 if arm == "self" else 1.0)
        assert row["context_tokens"] == [310, 343] and row["cache_read_tokens"] == 300   # the existing fields: unchanged
    assert {r["baseline"]["lead_argv_sha256"] for r in rows} == {rows[0]["baseline"]["lead_argv_sha256"]}
    assert all(r["baseline"]["ccx_skills_listed"] is True for r in rows if r["arm"] == "ccxroute")
    assert all(r["baseline"]["ccx_skills_in_self"] == [] for r in rows if r["arm"] == "self")
    # each arm's hub: only ccxroute's carries lead.route_map
    for ep in (1, 2):
        assert (a.work / f"hub-1-{ep}-ccxroute" / "ccx" / "settings.toml").read_text(encoding="utf-8") == (
            "[lead]\nroute_map = true\n")
        assert not (a.work / f"hub-1-{ep}-self" / "ccx" / "settings.toml").exists()


def test_a_fake_run_marks_a_ccxroute_lead_that_did_not_see_ccxs_skills_as_invalid(
        fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, route_skills=[])
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 0
    rows = P.read_jsonl(a.out)
    assert {r["invalid_reason"] for r in rows if r["arm"] == "ccxroute"} == {"ccxroute_skills_not_listed"}
    assert {r["invalid_reason"] for r in rows if r["arm"] == "self"} == {None}


def test_invalid_baseline_rows_past_three_stop_the_run(fake_engine, monkeypatch, tmp_path):  # noqa: F811
    a, ts, log = baseline_engine(fake_engine, monkeypatch, tmp_path, route_skills=[], n=6)
    assert P.run_experiment(a, ts, P.schedule(ts, 1, BL.ARMS, 1)) == 2
    rows = P.read_jsonl(a.out)
    bad = [r for r in rows if r["invalid_reason"] == "ccxroute_skills_not_listed"]
    assert len(bad) == 4 and len(rows) < 12                                   # stopped on the fourth, not at the budget
    event = [json.loads(x) for x in a.out.with_suffix(".events.jsonl").read_text(encoding="utf-8").splitlines()][-1]
    assert event["reason"] == "baseline_invalid_over_limit" and event["baseline_invalid_rows"] == 4


def test_a_default_fake_run_has_no_baseline_block_and_keeps_the_legacy_command(fake_engine, tmp_path):  # noqa: F811
    a, ts, log = fake_engine
    assert P.run_experiment(a, ts, P.schedule(ts)) == 0
    rows = P.read_jsonl(a.out)
    assert rows and all("baseline" not in r for r in rows)
    assert all(r["claude_isolation"] == "flags" for r in rows)
