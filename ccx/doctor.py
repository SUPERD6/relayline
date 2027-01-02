"""`ccx doctor`: say what works, what doesn't, and what is Unknown. No guessing."""
from __future__ import annotations

import heapq
import json
import re
import os
import sys
from contextlib import nullcontext, suppress

from . import memory, printed
from .available import ask_cli, login_line, remember  # noqa: F401 — login_line: imported from here before
from .config import LimitWrong, Paths, claude_home, codex_home, codex_write_reach, load_config, usual_cap, worktree_location
from .osproc import ask_text as _run
from .agents import bin_argv, find_bin
from .runners import which as runners_which
from .safely import as_dict
from .sync import BEGIN, PLUGIN, codex_hook_needs_call_operator, plugin_tools


def _absent(agent: str) -> str:
    """State of a wiring row that is not there: `missing` (sync adds it), or `skipped` when the tool is not installed:
    sync writes nothing for it (#691), so the summary must not send the person to `ccx sync` for it."""
    return "missing" if find_bin(agent) else "skipped"


def _wrong_bin(agent: str) -> str:
    from .agents import wrong_bin
    return f" (CCX_{agent.upper()}_BIN says {said}: no such program)" if (said := wrong_bin(agent)) else ""


HUB_FORMAT = 2   # bump when the hub's on-disk layout changes; `ccx init` migrates


def hub_format(p) -> int | OSError | None:
    """The format of the hub, as `hub_format_note` takes it; 1 when nothing says (before there was a number)."""
    import json
    try:
        return json.loads((p.state / "version.json").read_text(encoding="utf-8")).get("hub_format", 1)
    except FileNotFoundError:
        return 1
    except OSError as e:
        return e
    except (ValueError, AttributeError):
        return None


def hub_format_note(found) -> str:
    """What to do about a hub (<hub>/ccx/version.json) that is not in this ccx's format; an OSError: the file cannot be
    opened; None: it holds no format number."""
    if isinstance(found, OSError):
        return f"not known (<hub>/ccx/version.json cannot be opened: {found.strerror or found}): left as it is"
    if type(found) is not int:
        return ("not known (<hub>/ccx/version.json is damaged): left as it is. Delete that file and run `ccx init`, "
                "unless a newer ccx uses this hub: then upgrade this one")
    if found > HUB_FORMAT:
        return (f"{found}, from a newer ccx (this one knows {HUB_FORMAT}): left as it is. Upgrade this ccx "
                "(`pip install -U relayline`, or `git pull` in its checkout)")
    return f"{found} (this ccx writes {HUB_FORMAT}: run `ccx init` to migrate)"


def login_cmd(agent: str) -> str:
    """How to log in to `agent` (its adapter's login_how; setup says the same): a FAIL row and the summary name it.
    A name that is no adapter's is written as it is."""
    from .agents import NAMES, get
    return get(agent).login_hint() if agent in NAMES else agent


def auto_takers(p: Paths) -> tuple[list[str], dict[str, str]]:
    """(the names people read of the installed tools `--to auto` picks by itself, {an installed tool that takes work
    but is not picked by itself: how to use it}). The picking is pickable.auto_installed, the one auto_pool
    uses, so doctor never calls a machine ready that `--to auto` cannot use (#1199)."""
    from .agents import all_adapters, get, has_model, model_hint
    from .pickable import auto_installed
    try:
        cfg = load_config(p)
    except Exception:  # noqa: BLE001 — the tiers row already says the config is broken
        cfg = {}
    pool, rest = auto_installed(cfg)
    picked = pool or rest
    unpicked = {}
    for ad in all_adapters():
        if ad.name in picked or not ad.can_work or not find_bin(ad.name):
            continue
        if ad.pay_per_token:
            unpicked[ad.name] = (f"{ad.display()} is billed per token, so --to auto never picks it by itself: name it "
                                 f"(ccx run --to {ad.name} ...), or install a subscription tool")
        elif not has_model(ad.name, cfg):
            unpicked[ad.name] = (f"{ad.display()} has no model yet{model_hint(ad.name)}"
                                 + (f"; named (--to {ad.name}) it runs on the account's own" if ad.account_model else ""))
    return [get(a).display() for a in picked], unpicked


def summary_lines(rows: list[tuple[str, str, str]], needed: str | None = None) -> list[str]:
    """What to do, blocking items first: a missing official CLI (install it), a CLI that is not logged in (its login
    command), a hub that is not set up (`ccx init`), then the wiring `ccx sync` adds. A new user read only the last line, which named sync alone.
    `needed`: a tool that no other can stand in for (--codex-lead)."""
    from .agents import get_it
    todo, absent = [f"repair {name}: its row says what is wrong. Without it the limits you set there are gone too (spending, "
                     "which models may run), so do not just delete it" for name, state, _ in rows
                    if state == "FAIL" and name in ("tiers.toml", "settings.toml")], []
    for name, state, detail in rows:
        if state == "FAIL" and name.endswith(" CLI") and detail.startswith("not on PATH"):
            agent = name.split()[0]
            absent.append(agent)
    for agent in absent:
        it = f"the {agent} CLI" + (f" (one of the {len(absent)} is enough)" if len(absent) > 1 and not needed else "")
        todo.append(f"{get_it(agent, it)}; then run `ccx doctor` again")
    for name, state, detail in rows:
        if state == "WARN" and name.endswith(" for --to auto"):
            todo.append(f"or use what is installed: {detail}")
    for name, state, _ in rows:
        if state == "FAIL" and name.endswith(" login"):
            agent = name.split()[0]
            todo.append(f"log in to {agent}: run {login_cmd(agent)}")
    if any(state == "FAIL" and (name in ("hub", "memory snapshot")) for name, state, _ in rows):
        todo.append("set up the hub: run `ccx init` (or `ccx setup`)")
    if any(state == "missing" for _, state, _ in rows):
        todo.append("missing items: run `ccx sync` (dry run) then `ccx sync --apply`")
    if not todo:
        return []
    if len(todo) == 1 and todo[0].startswith("missing items"):
        return ["", todo[0] + "."]                 # the one line it always was
    return ["", "To do, in this order:"] + [f"  {i}. {t}" for i, t in enumerate(todo, 1)]

# how to start a Codex lead that can run `ccx run`, for that session alone: the same in config.toml would open the hub and
# the network to every Codex session (tried with codex-cli 0.180.0 and a stand-in model, Linux, 2026-12-24)
CODEX_LEAD_FIX = ('codex -s workspace-write --add-dir {hub} -c sandbox_workspace_write.network_access=true')
# on Windows that is not enough: workspace-write runs commands as a separate sandbox account (CodexSandboxOnline), and a
# Claude sub-agent started there refused every edit ("sensitive file") and saved no session, even with the hub and
# ~/.claude as writable roots and the network on (real runs, codex-cli 0.164 + Claude Code, 2026-10-24)
# A `[profiles.lead]` table in config.toml, as this said before, makes codex-cli 0.180.0 refuse `-p lead`.
CODEX_LEAD_FIX_WIN = ('on Windows, give lead sessions, and only those, full access: start the lead with '
                      '`codex -s danger-full-access`')


# Safer than full access, not yet checked on a real run: keep workspace-write and let only ccx's hand-out commands run
# outside the sandbox with a Codex rule (learn.chatgpt.com/docs/agent-configuration/rules, read 2026-10-25: "allow" =
# "Run the command outside the sandbox without prompting"; rules are experimental). The pattern is an exact argv prefix,
# so it names this copy of ccx exactly as the lead is told to call it (`codex execpolicy check` agrees, codex-cli 0.164).
LEAD_VERBS = ("run", "ask", "resume", "discuss")
FULL_ACCESS_NOTE = ("safety: in full access every command the lead runs has your rights, unsandboxed (files, network, "
                    "credentials). Safer, not yet checked on a real run: keep workspace-write and let only ccx out of "
                    "the sandbox with the rule `ccx doctor --codex-rule` prints")


def codex_lead_rule(argv: list[str] | None = None) -> str:
    """A ~/.codex/rules/ccx.rules entry that lets this copy of ccx hand work out from a sandboxed Codex lead."""
    from .config import ccx_argv
    pat = ", ".join(json.dumps(x) for x in (argv or ccx_argv())) + ", [" + ", ".join(json.dumps(v) for v in LEAD_VERBS) + "]"
    return ("prefix_rule(\n"
            f"    pattern = [{pat}],\n"
            '    decision = "allow",\n'
            '    justification = "ccx starts the sub-agent CLI as you, so it can edit files and keep its session",\n'
            ")\n")


def codex_rule_allows(rules_dir, argv: list[str] | None = None, check=None) -> bool:
    """Does a rule in ~/.codex/rules let `ccx run` out of the sandbox? Asked of Codex itself (`codex execpolicy
    check`), so the answer follows its own matching. `check(rules_file, argv) -> decision` for tests."""
    from pathlib import Path
    from .config import ccx_argv
    files = sorted(Path(rules_dir).glob("*.rules")) if Path(rules_dir).is_dir() else []
    if not files:
        return False
    cmd = [*(argv or ccx_argv()), "run", "--to", "claude", "x"]
    if check is None:
        def check(f, a):
            rc, out = _run([*bin_argv("codex"), "execpolicy", "check", "--rules", str(f), "--", *a])
            try:
                return json.loads(out).get("decision") if rc == 0 else None
            except ValueError:
                return None
    return any(check(f, cmd) == "allow" for f in files)


def codex_lead_sandbox(config_text: str, hub, windows: bool | None = None, rule: bool = False) -> tuple[str, str]:
    """Can a Codex lead run `ccx run`? ccx writes its run records into the hub, and the sub-agent CLI it starts needs
    the network. In Codex's workspace-write sandbox both are blocked unless configured: a real headless Codex lead
    got `[WinError 5] Access is denied` on the hub's runs folder (seven-cores check, 2026-10-24)."""
    import os
    import tomllib
    from pathlib import Path
    windows = os.name == "nt" if windows is None else windows
    try:
        cfg = tomllib.loads(config_text) if config_text else {}
    except tomllib.TOMLDecodeError as e:
        return "Unknown", f"config.toml does not parse: {e}"
    # not set: Codex picks read-only or workspace-write from the project's trust, so check as workspace-write
    mode = cfg.get("sandbox_mode") or "not set"
    if mode == "danger-full-access":
        return "ok", f"sandbox_mode = danger-full-access; {FULL_ACCESS_NOTE}"
    if rule and mode != "read-only":
        return "Unknown", (f"sandbox_mode = {mode} and a rule lets `ccx run` out of the sandbox: by Codex's docs that "
                           "should work, but it has not been checked on a real run (rules are experimental)")
    if windows:
        return "WARN", (f"sandbox_mode = {mode}: a Codex lead cannot hand work to Claude through `ccx run` in this "
                        f"sandbox on Windows (checked on real runs); {CODEX_LEAD_FIX_WIN}\nor, safer but not yet "
                        "checked on a real run: keep the sandbox and add the rule `ccx doctor --codex-rule` prints")
    fix = CODEX_LEAD_FIX.format(hub=printed.folder(Path(hub).as_posix()))
    if mode == "read-only":
        return "WARN", f"sandbox_mode = read-only: a Codex lead cannot run `ccx run`; start the lead with\n{fix}"
    ws = cfg.get("sandbox_workspace_write") or {}

    def norm(x) -> str:
        from .workspace import canonical
        return str(canonical(Path(x).expanduser())).rstrip("\\/").lower()
    roots = {norm(r) for r in ws.get("writable_roots") or []}
    hub_ok = any(norm(hub) == r or norm(hub).startswith(r + ("\\" if "\\" in r else "/")) for r in roots)
    missing = [w for w, ok in (("the hub is not a writable root", hub_ok),
                               ("network_access is off", ws.get("network_access") is True)) if not ok]
    if not missing:
        return "ok", (f"sandbox_mode = {mode}, hub writable, network on (not checked on a real run outside Windows). "
                      "config.toml opens this to every Codex session you start; to keep it to the lead, take it out there "
                      f"and start the lead with\n{fix}")
    return "WARN", (f"sandbox_mode = {mode} ({'; '.join(missing)}): a Codex lead's `ccx run` will fail, "
                    f"unless you start the lead with (not checked on a real run outside Windows):\n{fix}")


def version_drift(version_out: str, tested: str, official: bool) -> tuple[str, str] | None:
    """(state, detail) when the installed CLI's major.minor differs from the version the adapter's flags were checked
    against (I8), None when they match. Patch releases are taken as compatible."""
    import re
    got = re.search(r"(\d+)\.(\d+)", version_out or "")
    want = re.search(r"(\d+)\.(\d+)", tested or "")
    if not got or not want:
        return "Unknown", f"could not read a version from {(version_out or '').strip()[:60]!r}"
    if got.groups() == want.groups():
        return None
    have = got.group(0)
    if official:
        return "WARN", (f"installed {have}, flags checked against {tested}: run the release check (H15: a real "
                        "read, write and resume run on this version) before relying on it")
    return "WARN", (f"installed {have}, adapter written for {tested}: not verified on this version (community "
                    "adapter; flags or output may have changed)")


# Everything ccx relies on to see OpenAI's Claude Code plugin: the id its README installs, and the two Claude Code
# files (under CLAUDE_CONFIG_DIR, Claude Code's own, not a promised interface) that list it and switch it on.
# Source: github.com/openai/codex-plugin-cc v1.0.6, checked 2026-12-08 (issue #930).
CODEX_PLUGIN = "codex@openai-codex"
CODEX_PLUGIN_LIST = "plugins/installed_plugins.json"      # its "plugins" keys
CODEX_PLUGIN_SWITCH = "settings.json"                     # its "enabledPlugins"


def codex_plugin(home) -> tuple[str, str] | None:
    """(state, detail) when the official codex-plugin-cc is installed or enabled in Claude Code (J8), else None; an
    unreadable or differently shaped file counts as not there. The detail says what to use it for and what ccx is
    for (#930); WARN when ccx's own SessionStart hook is there twice, next to the plugin's hooks."""
    from pathlib import Path
    home = Path(home)

    def js(f: Path) -> dict:
        try:
            return as_dict(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}

    listed = js(home / CODEX_PLUGIN_LIST).get("plugins")       # an object keyed by id; a plain list of ids counts too
    installed = isinstance(listed, (dict, list)) and any(str(k).startswith(CODEX_PLUGIN) for k in listed)
    settings = js(home / CODEX_PLUGIN_SWITCH)
    enabled = as_dict(settings.get("enabledPlugins")).get(CODEX_PLUGIN)
    if not installed and not enabled:
        return None
    start = as_dict(settings.get("hooks")).get("SessionStart")
    ours = sum("mem delta" in json.dumps(g) for g in (start if isinstance(start, list) else []))
    detail = (f"OpenAI's codex-plugin-cc is {'enabled' if enabled else 'installed (not enabled)'}. With it on you can "
              "type /codex:review to review your current changes, or /codex:transfer to take this whole conversation "
              "into Codex; for a delegation that runs your --check, gives a receipt and is recorded, use "
              "`ccx run --to codex`. Claude may also hand work to Codex on its own with it, past ccx: that work is "
              "not in ccx's ledger. Using both together is not tested yet")
    if ours > 1:
        return "WARN", f"{detail}. ccx's SessionStart hook is there {ours} times: run `ccx sync --apply`"
    return "info", detail


def plugin_copy_versions(homes=None) -> dict[str, str]:
    """{path: version} of the ccx copies the relayline plugin put under the tools' plugin folders (#661): read from
    each copy's ccx/__init__.py, found through installed_plugins.json (installPath) or the plugin cache layout.
    Unreadable copies are left out; nothing here raises."""
    import re
    from pathlib import Path
    out: dict[str, str] = {}
    for home in (homes if homes is not None else (claude_home(), codex_home())):
        home = Path(home)
        roots: list[Path] = []
        try:
            data = json.loads((home / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
            for k, v in ((data.get("plugins") or {}) if isinstance(data, dict) else {}).items():
                if str(k).startswith("relayline"):
                    roots += [Path(e["installPath"]) for e in (v if isinstance(v, list) else [v])
                              if isinstance(e, dict) and e.get("installPath")]
        except (OSError, ValueError, AttributeError):
            pass
        if not roots:       # no installPath on record: use the cache layout (old version folders can linger there)
            try:       # keep only the newest folder per marketplace, so a stale old version does not count
                newest: dict[Path, Path] = {}
                for c in (home / "plugins" / "cache").glob("*/relayline/*"):
                    if c.parent not in newest or c.stat().st_mtime >= newest[c.parent].stat().st_mtime:
                        newest[c.parent] = c
                roots += list(newest.values())
            except OSError:
                pass
        for r in roots:
            try:
                m = re.search(r'__version__\s*=\s*"([^"]+)"', (r / "ccx" / "__init__.py").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if m:
                out[str(r.resolve())] = m.group(1)
    return out


def _inside(here: str, p: str) -> bool:
    """Path-boundary test: .../0.7.0 does not contain .../0.7.0-rc1/..."""
    root = os.path.normcase(os.path.realpath(p))
    try:
        return bool(here) and os.path.commonpath([here, root]) == root
    except ValueError:          # different drives
        return False


def standalone_ccx_version(copies: dict[str, str], which=None, run=None) -> str | None:
    """Version of the ccx on PATH that is not a plugin copy (the pipx one), from `ccx --version`; None when there is
    none or it cannot be read. Used when doctor itself runs from the plugin copy (Claude Code's Bash tool)."""
    found = (which or runners_which)("ccx")
    if not found:
        return None
    real = os.path.normcase(os.path.realpath(found))
    if any(_inside(real, p) for p in copies):
        return None
    rc, out = (run or _run)([found, "--version"], timeout=10)
    m = re.search(r"(\d[\w.+-]*)\s*$", out) if rc == 0 else None
    return m.group(1) if m else None


def plugin_update_hint(target: str, pins: dict | None = None, checkout: bool = False) -> str:
    """How to bring the plugin's copy to ccx `target`. A plugin pinned to a release tag (`pins[tool]["ref"]`, #686) does
    not move with `plugin update` (it stays on its tag; checked 2026-11-30), so for it the hint is: remove the marketplace,
    add it again with the new tag, the same commands `ccx setup` prints. When `target` has no release tag (dev,
    pre-release, `.post`, local build, or a source checkout: `checkout`), no tag to move to is suggested. A ref that is
    not a release tag (a branch) and no pin at all keep `plugin update`, as before."""
    pinned = {a: p for a, p in sorted((pins or {}).items()) if re.fullmatch(r"v\d+\.\d+\.\d+", str(p.get("ref") or ""))}
    if not pinned:
        return "Update both together (`pipx upgrade relayline` and `claude plugin update relayline`)"
    from .plugintag import plugin_switch_manual, tag_problem
    why = tag_problem(target, checkout)
    if why:
        return ("Update ccx with `pipx upgrade relayline`; " + "; ".join(
            f"the {a} plugin is pinned to {p['ref']}" for a, p in pinned.items())
            + f", and this ccx does not match a release tag ({why}), so no tag to move the plugin to is suggested")
    tag = f"v{target}"
    parts = [f"the {a} plugin is pinned to {p['ref']}, so `{a} plugin update` stays there; to move it to {tag} run, in "
             "order: " + ", then ".join(f"`{c}`" for c in plugin_switch_manual(a, tag)) for a, p in pinned.items()]
    if "claude" in pins and "claude" not in pinned:
        parts.append("for Claude Code: `claude plugin update relayline`")
    return "Update both together: `pipx upgrade relayline`, then " + "; ".join(parts)


def plugin_version_row(running: str, copies: dict[str, str], running_from: str = "",
                       standalone: str | None = None, pins: dict | None = None,
                       checkout: bool | None = None) -> tuple[str, str]:
    """(status, detail) for doctor's `plugin version` row. Two directions: run from the terminal copy it compares
    with the plugin's bundled copy; run from the plugin copy it compares with the standalone ccx (`standalone`, its
    version, or None when not found) and says so when it could not, instead of claiming the versions match."""
    here = os.path.normcase(os.path.realpath(running_from)) if running_from else ""
    if any(_inside(here, p) for p in copies):
        hint = plugin_update_hint(standalone or running, pins)       # the other ccx is what the plugin should match
        if standalone is None:
            return "ok", ("running from the plugin copy; no standalone ccx was found on PATH to compare with "
                          "(run `ccx doctor` from your terminal to check)")
        if standalone != running:
            return "WARN", (f"this is the plugin's bundled ccx {running}, the standalone ccx on PATH is {standalone}; "
                            "both write the same hub, hooks and Claude Code's Bash tool run this one, your terminal "
                            "and Codex the other, so they can behave differently. " + hint)
        return "ok", f"the plugin's bundled ccx and the standalone one are both {running}"
    other = {p: v for p, v in copies.items() if v != running}
    if checkout is None:
        from .plugintag import _in_source_checkout
        checkout = _in_source_checkout()
    hint = plugin_update_hint(running, pins, checkout)
    if other:
        return "WARN", (f"ccx {running} (this one) and the plugin's bundled copy "
                        + ", ".join(sorted(set(other.values()))) + " write the same hub: hooks and Claude Code's Bash "
                        "tool run the plugin copy, your terminal and Codex run this one, so they can behave "
                        "differently (copies are found in the plugin cache and may include an old folder). " + hint)
    return "ok", "the plugin's bundled ccx and this one are the same version (or none was found)"


def plugin_ccx(tools: list[str], which=None) -> tuple[str, str]:
    """The relayline plugin carries its own copy of ccx: its hooks and Claude Code's Bash tool run that one. A
    terminal, Codex as the lead and `ccx setup` need ccx installed too; say so when it isn't (the copy the plugin
    puts on the Bash tool's PATH doesn't count)."""
    found = (which or runners_which)("ccx")
    inside = found and any(os.path.normcase(str(h / "plugins")) in os.path.normcase(found)
                           for h in (claude_home(), codex_home()))
    where = "enabled in " + " and ".join(tools)
    if found and not inside:
        return "ok", f"{where}; ccx itself: {found}"
    return "WARN", (f"{where}, but ccx is not installed on its own: the plugin's hooks and skills run its bundled "
                    "copy inside the tool only. For your terminal and Codex: `pipx install relayline`, "
                    "then `ccx init`")


def routing_prior(p: Paths) -> tuple[str, str]:
    """Where routing's starting point comes from: the hand-set priors and, for rungs this hub has not learned yet,
    the built-in A/B head start (task-routing [observed])."""
    try:
        from . import learn
        tr = learn.module(p, "routing")
        pri, st = tr.load_priors(), tr.load_state()
    except Exception as e:  # noqa: BLE001
        return "WARN", f"task-routing not readable: {e}"[:120]
    head = f"priors.toml {pri.get('as_of', '?')}"
    from . import modeltable
    try:
        uses = modeltable.read(p).get("use") or {}
    except (OSError, ValueError) as e:
        return "WARN", f"replaced models are not applied: {e}"
    if stale := modeltable.not_followed(p, uses):
        return "WARN", (f"a pick by difficulty still names a replaced model ({', '.join(stale)}): the hub's task-routing "
                        "predates `ccx models` (update the checkout it links to, or `ccx skills install --replace --apply`), "
                        "or TASK_ROUTING_HOME points elsewhere")
    if uses:
        head += "; `ccx models use`: " + ", ".join(f"{a} {old} -> {new}" for a, olds in uses.items()
                                                   for old, new in olds.items())
    if not hasattr(tr, "observed_offsets"):
        return "ok", head + (" (the hub's task-routing predates the built-in A/B head start: update the checkout "
                             "it links to, or `ccx skills install`)")
    obs, learned = tr.observed_offsets(pri), st.get("offsets") or {}
    if not obs:
        return "ok", head
    parts = [f"{k} {v:+.2f}" + (" (learned here since)" if k in learned else "") for k, v in sorted(obs.items())]
    return "ok", (f"{head} + {pri['observed'].get('source', 'built-in outcomes')} at weight "
                  f"{pri['observed'].get('weight', 0.5)}: " + ", ".join(parts))


def tier_policy_check(p: Paths, cfg: dict | None = None) -> tuple[str, str]:
    """Can every tier be planned with the [policy.*] config (a bad entry makes `ccx propose` fall back to
    offer-first), and which tier, if any, the person picked (policy.picked pre-authorises its delegation)."""
    try:
        from . import learn
        cfg = cfg if cfg is not None else load_config(p)
        pol = cfg.get("policy") or {}
        raw = str(pol.get("picked") or "").strip().lower()      # read as routing reads it (picked_tier)
        tiers = ("save", "balanced", "fast", "cheapest")
        if raw and raw not in tiers:
            return "WARN", f"policy.picked = {raw!r} is not a tier ({', '.join(tiers)}): no tier is picked"
        for tier in tiers:
            for brief, minutes, files, ctx in (("x", 5, 1, 0), ("x", 20, 2, 10 ** 9), ("x", 60, 4, 0),
                                               ("x", None, 0, 0), ("resume after a crash", 60, 4, 0)):
                if learn.tier_plan(p, tier, brief, minutes, files, ctx, pol) is None:
                    return "ok", "the hub's task-routing predates tiers (no tier plan): offer-first everywhere"
    except Exception as e:  # noqa: BLE001 — shown, not raised: routing itself goes on without a tier plan
        return "WARN", (f"[policy.*] cannot be planned ({type(e).__name__}: {e}); "
                        "ccx propose falls back to offer-first")[:200]
    return "ok", (f"picked tier: {raw} (pre-authorises what it delegates; L0/L1 still ask)" if raw else
                  "no tier picked: offer first (policy.picked)")


def config_row(p: Paths) -> tuple[str, str]:
    """~/.ccx/config.toml (where the hub is) and <hub>/ccx/layout.toml: FAIL when one does not parse, or the hub it
    names is not there (ccx then starts no AI), WARN when a value holds a control character ("C:\\new" in double quotes)."""
    import tomllib
    from .config import has_control_chars, hub_unknown, toml_problem, user_config_file
    files = [f for f in (user_config_file(), p.hub / "ccx" / "layout.toml") if os.path.lexists(f)]
    warn = []
    for f in files:
        try:
            data = tomllib.loads(f.read_text(encoding="utf-8-sig" if f == user_config_file() else "utf-8"))
        except tomllib.TOMLDecodeError as e:
            return "FAIL", toml_problem(f, e)
        except (OSError, ValueError) as e:
            return "FAIL", f"{f}: {e}"
        bad = sorted(k for k, v in data.items() if has_control_chars(v))
        if bad:
            warn.append(f"{f}: {', '.join(bad)} holds a control character (a backslash escape in double quotes?); "
                        "write Windows paths with / or in single quotes")
    if why := hub_unknown():
        return "FAIL", "; ".join([why, *warn])
    if warn:
        return "WARN", "; ".join(warn)
    env = " (CCX_HUB is set)" if os.environ.get("CCX_HUB") else ""
    return "ok", f"hub {p.hub}{env}; " + (", ".join(str(f) for f in files) or "no config file (defaults)")


def go_on_row(p: Paths) -> tuple[str, str] | None:
    """What waits for the alarm (ccx/standby.py), and whether Windows has it. None: switched off, and nothing left."""
    from . import alarm, standby, waitlist
    waits, left = f"{len(waitlist.listed(p))} run(s) and {len(waitlist.lists(p))} queue(s)", waitlist.left(p)
    if not standby.on(p, load_config(p)):
        return ("WARN", "off, but its alarm is still in Windows: run `ccx config set run.go_on false`") if left else None
    if left and (alarm.there(p.hub) is False or left.get("wake") and alarm.there(p.hub, wake=True) is False):
        return "WARN", (f"{waits} wait, but Windows has no alarm for them: a queue goes on once a conversation begins or `ccx ui` is open, "
                        "or with `ccx q run`; a run with `ccx resume`")
    return "ok", f"{waits} at work or waiting" + (f", alarm {alarm.name(p.hub)}" if left else "")


def day_money_row(p: Paths) -> tuple[str, str] | None:
    """A limit of real money a day that is written wrong: nothing starts with the agents it holds. None: all are right."""
    from . import daymoney
    wrong = daymoney.wrong(load_config(p))
    return ("WARN", "; ".join(dict.fromkeys(wrong.values()))) if wrong else None


def job_caps_row(p: Paths) -> tuple[str, str] | None:
    """A cap of every job (`max_tokens`: of `ccx run` and `ccx resume`) that is written wrong: it stops them. None: both are right."""
    cfg, said = load_config(p), []
    for key, what in (("max_usd", "a queue or `ccx resume`"), ("max_tokens", "`ccx resume`")):
        try:
            usual_cap(cfg, key)
        except LimitWrong as e:
            said.append(f"{e}. Until then a new `ccx run` starts only with a --{key.replace('_', '-')} of its own, {what} not at all")
    return ("FAIL", "; ".join(said)) if said else None


def worktree_row(p: Paths) -> tuple[str, str]:
    """Placement for new worktrees; existing runs keep the cwd saved in their records."""
    from .workspace import SIBLING_WORKTREE_DIR
    try:
        location = worktree_location(load_config(p))
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return "FAIL", str(e)
    if location == "inside":
        return "ok", ("inside: <repo>/.ccx/worktrees/<run_id>, within the project folder; "
                      "ignore .ccx/ in .gitignore (ccx warns before creating one if it is not ignored)")
    if location != "sibling":
        return ("ok" if os.path.isdir(location) else "WARN",
                f"{location}: {SIBLING_WORKTREE_DIR}/<repo name>-<8 characters>/<run_id> in it"
                + ("" if os.path.isdir(location) else ". There is no such folder now: a run with --worktree is refused"))
    sibling = f"<repo parent>/{SIBLING_WORKTREE_DIR}/<repo name>/<run_id>"
    return "ok", (f"sibling: {sibling}, beside the repository "
                  "(default, keeps the existing directory layout)")


# Rows about ccx's own workings, not something a person acts on while they are fine: shown with --verbose, or when
# their state is not ok (then they say what to do). Walkthrough 2026-10-29: a new user asked what "routing prior"
# and "tier policy" meant and whether to do something about them.
INTERNAL_ROWS = ("python", "tiers.toml", "ccx config", "hub format", "hub layout", "routing prior", "tier policy",
                 "hook timeouts", "hook errors", "run events", "state files")


def events_row(p: Paths, last: int = 200) -> tuple[str, str]:
    """The events.jsonl of the last runs: one that is damaged is still read, one of a newer ccx is not added to."""
    from . import events
    bad = []
    with suppress(OSError):
        for d in heapq.nlargest(last, (x for x in p.runs.iterdir() if x.is_dir()), key=lambda x: x.name):
            try:
                why = events.trouble(d)
            except OSError as e:
                why = f"{type(e).__name__}: {e}"
            if why:
                bad.append(f"{d.name}: {why}")
    if not bad:
        return "ok", f"no damage in the last {last} runs"
    return "WARN", f"{'; '.join(bad[:3])}" + (f"; and {len(bad) - 3} more" if len(bad) > 3 else "")


def shown_rows(rows: list[tuple[str, str, str]], verbose: bool) -> list[tuple[str, str, str]]:
    return [r for r in rows if verbose or r[0] not in INTERNAL_ROWS or not str(r[1]).startswith("ok")]


def doctor(p: Paths, codex_lead: bool = False, verbose: bool = False) -> bool:
    """The table and what to do. codex_lead: the 'Codex as lead' row in full (else a WARN there is one info line).
    verbose: also the INTERNAL_ROWS that are ok. A settings file nobody can read gets a row, and the others are worked out
    without it (#2151)."""
    from .config import display_snapshot
    unread: list[Path] = []
    try:
        without = load_config(p, unread=unread)
    except (OSError, ValueError):
        without = None                         # not one of the two files a person writes: _doctor's own row says so
    with display_snapshot(p, without) if unread and without is not None else nullcontext():
        return _doctor(p, unread, codex_lead, verbose)


def _unreadable(f: Path) -> str:
    import tomllib
    from .config import toml_problem
    try:
        with open(f, "rb") as fh:
            tomllib.load(fh)
    except tomllib.TOMLDecodeError as e:
        return toml_problem(f, e)
    except (OSError, ValueError) as e:
        return f"{f} cannot be read: {e}"
    return f"{f} could not be read a moment ago"


def _doctor(p: Paths, unread: list[Path], codex_lead: bool, verbose: bool) -> bool:
    rows: list[tuple[str, str, str]] = []

    def add(name, state, detail=""):
        rows.append((name, state, detail))

    add("python", "ok" if sys.version_info >= (3, 11) else "FAIL", sys.version.split()[0])
    try:
        cfg = load_config(p)
        for broken in unread:
            add(broken.name, "FAIL", f"{_unreadable(broken)}. ccx starts no AI until it is repaired. The other rows are "
                                     "worked out without it: where they show a setting, it is not yours from this file")
        if p.user_tiers not in unread:
            add("tiers.toml", "ok")
        from . import takeover_run
        if bad := takeover_run.wrong(cfg):
            add("defaults.crash_fallback", "WARN", bad)
    except Exception as e:  # noqa: BLE001
        add("tiers.toml", "FAIL", str(e))
    add("ccx config", *config_row(p))
    from . import ledger, quota
    add("subscription quota", "info", quota.summary(p))
    try:                                   # an unreadable ledger file: no row, the other rows still print
        unreadable = ledger.unreadable_lines(p)
    except OSError:
        unreadable = 0
    if unreadable:
        add("ledger", "WARN", f"unreadable lines: {unreadable} (left unchanged)")
    side = len(ledger.side_stamp(p))           # #1679: rows kept aside while ledger.lock could not be had
    if side:
        add("ledger side files", "WARN",
            f"{side} row(s) in {ledger.side_dir(p)} not merged into the ledger yet (ccx reads them already); the next "
            f"ledger write merges them" + ("" if not (p.state / "ledger.lock").is_dir()
                                            else f"; {p.state / 'ledger.lock'} is a folder: remove it, or they never are"))
    from . import autonomy, grants, projects, statefiles
    if bad := projects.problem(p):
        add("projects", "WARN", bad)
    if bad := autonomy.problem(p):
        add("autonomy levels", "WARN", bad)
    if bad := grants.problem(p):
        add("grants", "WARN", bad)
    add("run events", *events_row(p))
    add("state files", *statefiles.row(p))
    add("worktree location", *worktree_row(p))
    try:                                   # a broken layout.toml: keep the table, skip the rows that read it
        lay = p.layout
    except ValueError as e:
        lay = None
        add("hub layout", "FAIL", str(e))

    from .agents import all_adapters, can_ask, get_it, program, self_checks, wrong_bin
    from .selfcheck import line as selfcheck_line
    workers, unpicked = auto_takers(p)
    # ccx needs one installed tool `--to auto` can pick by itself (#1199; the same question auto_pool asks). With none,
    # each official one is a FAIL to install, as before, and a tool that is installed but not picked by itself says
    # how to use it; with one, a missing official tool is optional like the rest, and the row says so. Codex as the
    # lead (--codex-lead) needs Codex itself.
    needed = "codex" if codex_lead else None
    for ad in all_adapters():
        agent, official = ad.name, ad.support == "official"
        if not find_bin(agent):
            if official and (not workers or agent == needed):   # expected when nothing else is picked by itself
                add(f"{agent} CLI", "FAIL", "not on PATH" + _wrong_bin(agent))
            elif official:
                add(f"{agent} CLI (optional)", "info", f"not on PATH{_wrong_bin(agent)}; not needed while "
                    f"{', '.join(workers)} can take the work. To use it too: {get_it(agent)}")
            elif wrong_bin(agent):
                add(f"{agent} CLI (optional)", "WARN", f"not found: {get_it(agent)}")
            continue
        got = ask_cli(agent, _run)                 # the tool's own answers, kept for routing and `ccx agents --now`
        remember(p, agent, got)
        rc, ver = got["rc"], got["version"]
        can = ", ".join(k for k, v in ad.capabilities().items() if v)
        add(f"{agent} CLI" + ("" if official else " (optional)"), "ok" if rc == 0 else ("FAIL" if official else "WARN"),
            f"{ver} (flags checked against {ad.tested_version}; {ad.support}; {ad.vendor}; {can})")
        if rc == 0 and (drift := version_drift(ver, ad.tested_version, official)):
            add(f"{agent} version", *drift)
        if checked := self_checks(p).get(agent):
            if checked.get("program") == program(agent):
                add(f"{agent} self-check", *selfcheck_line(checked))
            else:
                add(f"{agent} self-check", "info", f"it changed since; `ccx doctor --self-check {agent}` looks again")
        if ad.locate and find_bin(agent) == ad.locate():        # not on PATH: say where ccx found it
            add(f"{agent} location", "ok", f"{find_bin(agent)} (found from the installed app, not on PATH)")
        if not ad.login_argv or not can_ask(agent, ver):
            add(f"{agent} login", "Unknown", "ccx can't check this tool's login; its first run will tell")
        elif got["logged_in"] is False:
            add(f"{agent} login", "FAIL" if official else "WARN", f"{got['said']} -> run {login_cmd(agent)}")
        else:
            add(f"{agent} login", "ok" if got["logged_in"] else "Unknown", got["said"])
    if not workers:
        for agent, why in unpicked.items():         # installed, but --to auto does not pick it: how to use it
            add(f"{agent} for --to auto", "WARN", why)

    add("hub", "ok" if p.hub.exists() else "FAIL", str(p.hub))
    vf = p.state / "version.json"
    if vf.exists():
        hv = hub_format(p)
        add("hub format", "ok" if hv == HUB_FORMAT else "WARN", str(hv) if hv == HUB_FORMAT else hub_format_note(hv))
    from . import backup
    if lay is not None and (row := backup.status(p)):
        add("backup of ccx's data", *row)
    if lay is None:
        pass                               # the snapshot's path is in the layout: its FAIL row says why
    elif p.memory_index.exists():
        size = p.memory_index.stat().st_size
        if p.snapshot_external:
            # the user's own shared rules file: its size is theirs to decide; ccx only folds its journal into it
            add("memory snapshot", "ok", f"{size} bytes (external: your own file; ccx only appends its section)")
        else:
            add("memory snapshot", "ok" if size < 6000 else "WARN",
                f"{size} bytes" + (" (big: run `ccx mem compact` and trim)" if size >= 6000 else ""))
        n = len(memory.entries(p))
        add("memory journal", "ok" if n < 40 else "WARN",
            f"{n} entries" + (" (run `ccx mem compact`)" if n >= 40 else ""))
    else:
        add("memory snapshot", "FAIL", "run `ccx init`")

    if lay is not None:
        add("hub layout", "ok", f"snapshot={lay['snapshot']} ({lay['snapshot_mode']})"
            + (f", external sync: {lay['external_sync']}" if lay.get("external_sync") else ""))
    if unread:                             # its advice would write a setting over the one nobody can read
        add("goes on by itself", "Unknown", "a settings file cannot be read, so whether it is switched on is not known")
    elif row := go_on_row(p):
        add("goes on by itself", *row)
    if row := day_money_row(p):
        add("daily limits", *row)
    if row := job_caps_row(p):
        add("cap of a job", *row)
    add("routing prior", *routing_prior(p))
    add("tier policy", *tier_policy_check(p))
    if lay is None:
        pass
    elif lay["snapshot_mode"] == "external":
        add("snapshot wiring", "ok (external)", "the tools load the snapshot themselves; ccx writes no blocks")
    else:
        cm = claude_home() / "CLAUDE.md"
        am = codex_home() / "AGENTS.md"
        tag = BEGIN.format(id="memory")
        add("Claude memory block", "ok" if cm.exists() and tag in cm.read_text(encoding="utf-8") else _absent("claude"), str(cm))
        add("Codex memory block", "ok" if am.exists() and tag in am.read_text(encoding="utf-8") else _absent("codex"), str(am))

    sj = claude_home() / "settings.json"
    try:
        has = "mem delta" in json.dumps(json.loads(sj.read_text(encoding="utf-8"))["hooks"]["SessionStart"])
    except Exception:  # noqa: BLE001
        has = False
    plugged = plugin_tools()
    if "claude" in plugged:
        add("Claude SessionStart hook", "WARN" if has else "ok",
            "in settings.json AND in the relayline plugin, so it runs twice: `ccx sync --apply` takes ccx's copy out"
            if has else "from the relayline plugin")
    else:
        add("Claude SessionStart hook", "ok" if has else _absent("claude"), str(sj))
    if plugged:
        add("relayline plugin", *plugin_ccx(sorted(plugged)))
        from . import __version__ as running
        copies = plugin_copy_versions()
        from .sync import plugin_pins
        pins = plugin_pins()
        add("plugin version", *plugin_version_row(running, copies, __file__, standalone_ccx_version(copies), pins=pins))
        if pins.get("codex", {}).get("missing"):
            from .plugintag import plugin_pin_note
            add("plugin marketplace", "WARN", " ".join((plugin_pin_note("codex", pins) or "").split()))
    if (cp := codex_plugin(claude_home())):
        add("codex-plugin-cc", *cp)
    ct = codex_home() / "config.toml"
    has = ct.exists() and "ccx:begin hooks" in ct.read_text(encoding="utf-8")
    if has and os.name == "nt" and codex_hook_needs_call_operator(ct.read_text(encoding="utf-8")):
        add("Codex SessionStart hook", "WARN", "written before the Windows fix: Codex runs hooks through PowerShell and "
            "this command starts with a quoted path, so it runs nothing. Run `ccx sync --apply`, then trust the hooks "
            f"again in Codex with /hooks ({ct})")
    else:
        add("Codex SessionStart hook", "ok (trust once via /hooks)" if has else _absent("codex"), str(ct))
    from . import hooktimeout
    add("hook timeouts", *hooktimeout.doctor_row(p))
    add("hook errors", *hooktimeout.errors_row(p))
    from . import zstdlines
    add("zstd decoder", "info", zstdlines.doctor_line())   # which one would read compressed Codex sessions (#904)
    if find_bin("codex"):
        lead = codex_lead_row(p, ct)
        if lead[0] == "WARN" and not codex_lead:
            # only matters when Codex leads: one line here, the details (and the full-access advice) on request
            lead = ("info", "only matters if Codex leads (hands work to Claude): `ccx doctor --codex-lead` shows "
                    "whether its sandbox lets it and how to set it up")
        add("Codex as lead (sandbox)", *lead)
        from .agents.codex import own_write_args, reach_note
        try:
            reach = codex_write_reach(cfg := load_config(p))
            if own_write_args(cfg):
                add("Codex sub-agents (reach)", "info", f"write_reach = {reach}, but your own [permissions.codex] write in "
                    "tiers.toml comes after it and can open more")
            elif note := reach_note(reach):
                add("Codex sub-agents (reach)", "info", note)
        except ValueError as e:
            add("Codex sub-agents (reach)", "WARN", str(e))

    from . import bashname
    if found := bashname.row(p):
        add("ccx in Git Bash", *found)

    skill = "agent-delegate"
    for tool, d in (("claude", claude_home() / "skills"), ("codex", codex_home() / "skills")):
        if tool in plugged:
            add(f"{tool} has {skill}", "ok", f"from the relayline plugin ({PLUGIN}:{skill})")
        else:
            # as sync decides it: the tool's own folder alone is enough (its desktop app, an IDE plugin)
            state = "ok" if (d / skill / "SKILL.md").exists() else "missing" if d.parent.is_dir() else _absent(tool)
            add(f"{tool} has {skill}", state, str(d))

    from .sync import agy_skill_state
    state, detail = agy_skill_state(p)
    if state:
        add(f"antigravity has {skill}", state, detail)

    show = shown_rows(rows, verbose)
    w = max(len(r[0]) for r in show)
    for name, state, detail in show:
        print(f"{name.ljust(w)}  {state:<8} {detail}")
    if len(show) < len(rows):
        print(f"({len(rows) - len(show)} internal checks ok; `ccx doctor --verbose` shows them)")
    bad = [r for r in rows if r[1] in ("FAIL",)]
    for x in summary_lines(rows, needed):
        print(x)
    return not bad


def codex_lead_row(p: Paths, ct=None) -> tuple[str, str]:
    """The full 'Codex as lead (sandbox)' verdict (`ccx doctor --codex-lead`)."""
    ct = ct or codex_home() / "config.toml"
    return codex_lead_sandbox(ct.read_text(encoding="utf-8") if ct.exists() else "", p.hub,
                              rule=codex_rule_allows(codex_home() / "rules"))
