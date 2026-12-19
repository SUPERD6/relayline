"""`ccx setup`: a guided first run — check, hub, init, sync (preview, then apply on a yes), doctor, notes from your
recent sessions (L6, each one only on a yes), selftest.

Every change is previewed first and made only on a yes (the one recommended-settings question, or each step with --advanced). Not on a terminal and no --yes (an agent running it, a pipe): it
shows the whole plan as the commands to run and changes nothing.
Default path on a terminal: ONE question ("accept the recommended setup?"); `--advanced` keeps the step-by-step
questions (hub location, each change, notes from sessions, selftest). `--yes` is unchanged.
Goal: a new user delegates for the first time within five minutes."""
from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

from .config import hub_dir, paths, user_config_file
from .runners import bin_argv, find_bin

STEPS = 7
COLD_DAYS = 7          # L6: how far back the first run looks for preferences and pitfalls
COLD_FILES = 20        # newest session files read, at most
COLD_ASK = 10          # suggestions asked about one by one; the rest wait in `ccx mem suggestions`
# The first delegation README, docs/install and setup all suggest: long enough to be delegated (a three-word summary
# scored T0 and was refused as do-it-yourself in the 2026-10-29 new-user walkthrough), a summary, so the cheapest
# rung; read-only.
FIRST_TASK = ("Summarise README.md in three lines for a new user: what this project does, how to install it, "
              "and the first command to try")


def first_command(to: str = "codex") -> str:
    return f'ccx run --to {to} --mode read "{FIRST_TASK}"'


def login_hint(agent: str) -> str:
    """How to log in to `agent`, from its adapter (login_how), as setup has always written it."""
    from .agents import get
    return get(agent).login_hint("setup")


def first_target(agents: list[str]) -> str:
    """Whom the suggested first delegation goes to: who `--to auto` picks among the installed tools (Codex, else
    Claude Code, as before), else the first installed tool that ccx has a model for, else codex (#1199)."""
    from .agents import has_model
    from .commands.common import auto_pool
    from .config import load_config
    try:
        cfg = load_config(paths())
    except (OSError, ValueError):
        cfg = {}
    pool = auto_pool(cfg)[0]
    if pool and pool[0] in agents:
        return pool[0]
    return next((a for a in agents if has_model(a, cfg)), agents[0] if agents else "codex")


def first_lines(agents: list[str], indent: str) -> list[str]:
    """The suggested first delegation, and, for a tool that ships no model while the tiers table gives it none
    (Antigravity), the line saying how to give one: the command alone would stop at "no model"."""
    from .agents import has_model, model_hint
    from .config import load_config
    to = first_target(agents)
    out = [indent + first_command(to)]
    try:
        cfg = load_config(paths())
    except (OSError, ValueError):
        cfg = {}
    if not has_model(to, cfg) and model_hint(to):
        out.append(f"{indent}first give {to} a model{model_hint(to)}")
    return out


def checked_agents() -> list:
    """The adapters setup's first step lists: every tool that takes sub-tasks and is installed, and the ones ccx
    works with as shipped (a subscription and a model of its own) when they are not, so the person sees them."""
    from .agents import all_adapters
    return [ad for ad in all_adapters()
            if ad.can_work and (find_bin(ad.name) or not (ad.pay_per_token or ad.needs_tier_model))]


class Wizard:
    def __init__(self, yes: bool, interactive: bool, quick: bool = False):
        # quick: the one-question path already said yes to the recommended steps; ask() then answers them
        self.yes, self.interactive, self.quick = yes, interactive, quick

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def step(self, n: int, title: str) -> None:
        self.say(f"\n[{n}/{STEPS}] {title}")

    def ask(self, question: str, default: bool = False) -> bool:
        if self.yes:
            self.say(f"  {question} yes (--yes)")
            return True
        if self.quick:
            self.say(f"  {question} yes (recommended)")
            return True
        if not self.interactive:
            self.say(f"  {question} (skipped: not on a terminal; run `ccx setup` yourself, or add --yes)")
            return False
        hint = "Y/n" if default else "y/N"
        try:
            ans = input(f"  {question} [{hint}] ").strip().lower()
        except EOFError:                     # input ended (e.g. Windows NUL looks like a terminal)
            self.interactive = False
            self.say("\n  (no answer: input ended) — treated as no")
            return False
        return default if not ans else ans in ("y", "yes", "是", "好")

    def text(self, question: str, default: str) -> str:
        if self.yes or self.quick or not self.interactive:
            return default
        try:
            ans = input(f"  {question} [{default}] ").strip()
        except EOFError:
            self.interactive = False
            self.say("")
            return default
        return ans or default


def _login_ok(agent: str) -> bool | None:
    import subprocess
    from .agents import get
    cmd = get(agent).login_argv            # its login-status command; None: ccx can't tell
    if not cmd:
        return None
    try:
        r = subprocess.run([*bin_argv(agent), *cmd], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    out = (r.stdout or "") + (r.stderr or "")
    try:
        return bool(json.loads(r.stdout).get("loggedIn"))
    except (json.JSONDecodeError, AttributeError):
        return r.returncode == 0 and "not logged in" not in out.lower()


PLUGIN_SOURCE = "SUPERD6/relayo"     # the repository is its own marketplace (.claude-plugin/marketplace.json)
# The install commands, checked against `claude plugin install --help` (Claude Code 2.1.316) and
# `codex plugin add|marketplace add --help` (codex-cli 0.164.0 / 0.172.0). Needs the network; no login, no credentials.
# This is the unpinned form (the repository's default branch): the fallback when the release tag is not there.
PLUGIN_COMMANDS = {
    "claude": [["plugin", "install", "relayo", "--marketplace", PLUGIN_SOURCE, "--json"]],
    "codex": [["plugin", "marketplace", "add", PLUGIN_SOURCE], ["plugin", "add", "relayo@relayo"]],
}
# How each tool pins a marketplace to a git ref (checked for real, #686): Claude Code takes `owner/repo#ref` (or `@ref`)
# in `marketplace add` and in `install --marketplace`; Codex takes `owner/repo@ref` (or `--ref`). Both record the ref.
_PIN_SEP = {"claude": "#", "codex": "@"}


def _in_plugin_cache(path: Path) -> bool:
    """True for a copy the tools put in their plugin cache (`.../plugins/cache/...`): Codex's copy even carries a `.git`
    (checked 2026-11-30, #686), but it is a tagged release, not a working checkout."""
    parts = [x.lower() for x in path.parts]
    return any(a == "plugins" and b == "cache" for a, b in zip(parts, parts[1:]))


def _in_source_checkout(pkg_dir: Path | None = None) -> bool:
    """True when this ccx runs from a git checkout (editable install): its __version__ is then the last release number
    while the code is newer, so pinning the plugin to that tag would install an older plugin than the code. A `.git`
    (directory, or file in a worktree) right above the package counts, unless the package sits in a tool's plugin
    cache. `pkg_dir` is for tests."""
    pkg = (pkg_dir or Path(__file__).resolve().parent).resolve()
    return (pkg.parent / ".git").exists() and not _in_plugin_cache(pkg)


def tag_problem(version: str, checkout: bool = False) -> str | None:
    """Why ccx `version` has no release tag to pin the plugin to, or None when `v<version>` is one. Shared with doctor."""
    import re
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return f"ccx {version} is not a plain release number (dev, pre-release, .post or local build): it has no tag"
    if checkout:
        return f"this ccx runs from a source checkout, whose code can be newer than its version number {version}"
    return None


def unpinned_reason() -> str | None:
    """Why the plugin cannot be pinned to this ccx's tag, or None when it can."""
    from . import __version__
    return tag_problem(__version__, _in_source_checkout())


def release_tag() -> str | None:
    """`v<version>` for a plain release number (0.8.2) installed as a package, the tag the release flow pushes; None
    for a dev, pre-release, `.post`, local (`+local`) version or a source checkout (see `unpinned_reason`)."""
    from . import __version__
    return None if unpinned_reason() else f"v{__version__}"


def plugin_commands(agent: str, pinned: bool = True, tag: str | None = None) -> list[list[str]]:
    """The install commands of one tool; with `pinned` (the default) and a release version, the marketplace is fixed to
    the git tag of this ccx version (or to `tag`, when given) instead of following the default branch."""
    tag = (tag or release_tag()) if pinned else None
    if not tag:
        return [list(c) for c in PLUGIN_COMMANDS[agent]]
    pin = PLUGIN_SOURCE + _PIN_SEP[agent] + tag
    return [[pin if c == PLUGIN_SOURCE else c for c in cmd] for cmd in PLUGIN_COMMANDS[agent]]


def plugin_manual(agent: str, tag: str | None = None) -> list[str]:
    """The commands to run by hand, one per line (no `&&`: Windows PowerShell 5.1 has none); --json is for ccx's own use."""
    return [f"{agent} " + " ".join(c for c in cmd if c != "--json") for cmd in plugin_commands(agent, tag=tag)]


def plugin_switch_manual(agent: str, tag: str | None, old: str | None = None) -> list[str]:
    """Moving an installed plugin to another tag (checked 2026-11-30, #686): both tools refuse to add the relayo
    marketplace again from another source, and `plugin update` stays on the pinned tag, so the marketplace is removed
    first. Claude Code: removing it also uninstalls the plugin (and its saved options and data), the install brings it
    back, 2 commands. Codex: removal keeps the plugin enabled in config.toml, add + plugin add bring it back, 3.
    `old`: the name it was installed under, when that is the one before the rename (#1384, relayline): its marketplace
    goes, and in Codex its plugin entry too (`codex plugin remove`, codex-cli 0.177.3), since the new plugin has another
    name and would leave the old one enabled. `tag` None: the unpinned commands."""
    from .sync import PLUGIN
    name = old or PLUGIN
    first = [f"codex plugin remove {name}@{name}"] if agent == "codex" and name != PLUGIN else []
    return [*first, f"{agent} plugin marketplace remove {name}",
            *(plugin_manual(agent, tag=tag) if tag else [f"{agent} " + " ".join(c for c in cmd if c != "--json")
                                                       for cmd in plugin_commands(agent, pinned=False)])]


_RELEASE_REF = r"v\d+\.\d+\.\d+"


def plugin_pin_note(agent: str, pins: dict | None = None) -> str | None:
    """For a plugin that is already enabled: where it stands against this ccx (None = nothing to say, or unreadable).
    Marketplace record gone (Codex, half a switch): the commands that finish it. Pinned to another tag: how to move it.
    Not pinned: it follows the default branch, how to pin it (optional)."""
    import re
    from . import __version__
    from .sync import PLUGIN, plugin_pins
    pin = (plugin_pins() if pins is None else pins).get(agent)
    if not pin:
        return None
    name = pin.get("name") or PLUGIN
    if pin.get("missing"):
        first = [f"codex plugin remove {name}@{name}"] if name != PLUGIN else []
        return "\n".join([f"{agent}: the {name} plugin is enabled but its marketplace record is gone (a `{agent} "
                           f"plugin marketplace remove {name}` not followed by the add?), so it cannot be updated "
                           "until the marketplace is added again. To finish, in order:",
                           *[f"    {c}" for c in [*first, *plugin_manual(agent)]]])
    tag = release_tag()
    if name != PLUGIN:
        # installed before the rename (#1384): it keeps working from the old marketplace (GitHub redirects the old
        # repository name), but updates come only under the new name
        return "\n".join([f"{agent}: the plugin is installed under its old name {name}; the project is now {PLUGIN}. "
                           f"To move it to {PLUGIN}, in order:",
                           *[f"    {c}" for c in plugin_switch_manual(agent, tag, old=name)]])
    if not tag or pin.get("ref") == tag:
        return None
    ver = f" (version {pin['version']})" if pin.get("version") else ""
    steps = {"claude": "removing the marketplace also uninstalls the plugin and its saved data, the install brings it "
                       "back: 2 commands", "codex": "removing the marketplace keeps the plugin enabled, then add and "
                                                    "plugin add bring it back: 3 commands"}[agent]
    ref = pin.get("ref")
    if ref and re.fullmatch(_RELEASE_REF, ref):
        head = (f"{agent}: the plugin is pinned to {ref}{ver}, this ccx is {__version__}; `plugin update` stays "
                f"on {ref}. To move it to {tag} ({steps}), in order:")
    elif ref:
        head = (f"{agent}: the plugin is pinned to {ref}{ver}, which is not a release tag, this ccx is {__version__}. "
                f"To move it to {tag} ({steps}), in order:")
    else:
        head = (f"{agent}: the plugin follows the repository's default branch{ver}, not a tag. Optional: to pin it to "
                f"{tag} ({steps}), in order:")
    return "\n".join([head, *[f"    {c}" for c in plugin_switch_manual(agent, tag)]])


def _install_plugin(agent: str) -> tuple[str, str]:
    """-> (error, note). Install pinned to this version's tag; if that fails (no such tag on GitHub, or a relayo
    marketplace added earlier without a tag, which both tools refuse to re-add from another source), run the unpinned
    commands once and say so in `note`. error is "" on success."""
    pinned, plain = plugin_commands(agent), plugin_commands(agent, pinned=False)
    err, soft = _run_plugin_cmds(agent, pinned)
    if pinned == plain or err.startswith("timed out"):
        return err, ""
    tag = release_tag()
    if not err:
        # the plugin installed, but the pinned marketplace add was refused: the marketplace stays as it was (whatever
        # it was: unpinned, or another tag). Only the fact is stated; a same-source repeat is not refused (checked).
        return "", (f"not pinned to {tag} (the pinned marketplace add was refused: {soft}); the marketplace is as it "
                    f"was before. To pin it, remove it first ({agent} plugin marketplace remove relayo), then "
                    "run the commands above") if soft else ""
    err2, _ = _run_plugin_cmds(agent, plain)
    if err2:
        return err2, ""
    return "", (f"not pinned to {tag} ({err}); installed from the default branch. To pin it, remove the relayo "
                f"marketplace first ({agent} plugin marketplace remove relayo), then run the commands above")


def _run_plugin_cmds(agent: str, cmds: list[list[str]]) -> tuple[str, str]:
    """Run the install commands of one tool; -> (error, soft). error is "" on success, else the reason. Only the last
    command decides: an already added marketplace may refuse the first one and the plugin still installs; that
    refusal comes back as `soft` (a pinned add refused over an unpinned marketplace must not pass as pinned)."""
    import subprocess
    from .runners import group_flags, kill_tree
    first = ""
    for i, cmd in enumerate(cmds):
        try:
            proc = subprocess.Popen([*bin_argv(agent), *cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                    **group_flags())
            try:
                out, err = proc.communicate(timeout=300)
            except subprocess.TimeoutExpired:
                kill_tree(proc.pid)             # a .cmd shim's children keep the pipes open otherwise
                proc.kill()
                proc.communicate()
                return "timed out after 300 s", ""
        except (OSError, subprocess.SubprocessError) as e:
            return str(e), ""
        if proc.returncode != 0:
            msg = ((err or out or "").strip().splitlines() or [f"exit {proc.returncode}"])[-1]
            if i == len(cmds) - 1:
                return (f"{first}; then: {msg}" if first else msg), ""
            first = msg
    return "", first


def install_plugins(w: "Wizard", agents: list[str]) -> None:
    """Optional, `--advanced` only: install the relayo plugin where `claude` / `codex` is on PATH. It goes over the
    network (git clone from GitHub), so it is never part of the one-question path or --yes. Any failure only prints
    the command to run by hand; setup goes on (wiring with `ccx sync` needs nothing from the marketplace)."""
    from .sync import plugin_tools
    have = plugin_tools()
    todo = [a for a in ("claude", "codex") if a in agents and a not in have]
    for a in ("claude", "codex"):
        if a in have:
            w.say(f"  {a}: the relayo plugin is already enabled")
            note = plugin_pin_note(a)
            if note:
                w.say("  " + note.replace("\n", "\n  "))
    if todo and (why := unpinned_reason()):
        w.say(f"  the plugin will not be pinned to a tag: {why}")
    if not todo:
        return
    w.say("  The relayo plugin (skills, and in Claude Code the hooks) can also come from the plugin marketplace:")
    for a in todo:
        for line in plugin_manual(a):
            w.say(f"    {line}")
    if not w.ask("Install the plugin with these commands? (downloads from GitHub; no login needed)"):
        w.say("  skipped — run the commands above yourself any time")
        return
    for a in todo:
        w.say(f"  {a}: installing the plugin (downloads from GitHub, may take a minute)...")
        err, note = _install_plugin(a)
        if err:
            w.say(f"  {a}: plugin install failed ({err}). Setup goes on with `ccx sync` wiring; to try by hand, in order:")
            for line in plugin_manual(a):
                w.say(f"    {line}")
        else:
            w.say(f"  {a}: plugin installed")
            if note:
                w.say(f"    note: {note}")


def recent_sessions(days: float = COLD_DAYS, limit: int = COLD_FILES, now: float | None = None) -> list[tuple[str, Path]]:
    """The person's own recent sessions of every tool whose adapter lists them (not ccx sub-runs, not sub-agents),
    newest first (#1199: each tool's own reader, in the order of the list of agents)."""
    import time
    from . import sessions
    from .agents import NAMES
    since = (time.time() if now is None else now) - days * 86400
    found: list[tuple[float, str, Path]] = []
    for agent in sorted(NAMES):
        found += [(mt, agent, f) for mt, f in sessions.recent(agent, since)]
    found.sort(key=lambda x: -x[0])
    return [(agent, f) for _, agent, f in found[:limit]]


def cold_start(w: Wizard, p) -> None:
    """L6: on a new hub, offer the preferences and pitfalls ccx's rules (memsuggest, no model) find in the last few
    days of sessions; each one goes to shared memory only on a yes, through `ccx mem accept`'s own path."""
    from . import sessions
    from .agents import get
    readable = sorted(sessions.readable())       # the tools whose own sessions ccx reads (#1199) ...
    readable = [a for a in readable if find_bin(a)] or readable      # ... and that are installed here
    if w.yes or w.quick or not w.interactive:
        w.say("  skipped (asks one by one, so only on a terminal); later: `ccx mem suggest --from-transcript "
              f"{'|'.join(readable)}`, then `ccx mem suggestions`")
        return
    if not w.ask(f"Look through your {' / '.join(get(a).display() for a in readable)} sessions of the last "
                 f"{COLD_DAYS} days for preferences and pitfalls worth keeping? (read only; rules, no model)",
                 default=True):
        return
    from . import memsuggest
    added: list[dict] = []
    for agent, f in recent_sessions():
        try:
            d = sessions.read(agent, f)
            added += memsuggest.add(p, memsuggest.gather(d, f))
        except Exception:  # noqa: BLE001 — one odd session file must not stop setup
            continue
    if not added:
        w.say("  nothing found — fine; ccx suggests notes again when work is handed over")
        return
    order = {"preference": 0, "decision": 1, "pitfall": 2}
    added.sort(key=lambda i: (i.get("by") != "user", order.get(i.get("kind"), 3)))
    w.say(f"  {len(added)} candidate(s); each is written to shared memory only if you say yes:")
    kept = 0
    for it in added[:COLD_ASK]:
        w.say(f"  #{it['id']} ({it['kind']}): {it['text']}")
        if w.ask("Keep it?"):
            memsuggest.decide(p, it["id"], True)
            kept += 1
        elif w.interactive:
            memsuggest.decide(p, it["id"], False)
        else:
            break                         # input ended: the rest stay waiting, not rejected
    rest = len(added) - min(len(added), COLD_ASK)
    w.say(f"  kept {kept}" + (f"; {rest} more wait in `ccx mem suggestions --all`" if rest else ""))


def run(yes: bool = False, hub: str | None = None, advanced: bool = False) -> int:
    from .commands.install import init_hub
    from .sync import sync_all
    w = Wizard(yes, sys.stdin.isatty())
    w.say("ccx setup — every change is shown first and only made after you say yes.")
    w.say("  Keep working when quota runs out (experimental; real quota recovery is not verified).")
    w.say("  Share memory and context between Claude Code and Codex.")
    w.say("  Keep one ledger across tools (API-equivalent costs; subscriptions use quota).")

    w.step(1, "Check the tools")
    from .agents import UNAVAILABLE_SAYS, get, leads, unavailable
    listed = checked_agents()
    agents = [ad.name for ad in listed if find_bin(ad.name)]
    logged_out: list[str] = []
    for ad in listed:
        a = ad.name
        if a not in agents:
            w.say(f"  {a:7s} not installed")
            continue
        ok = _login_ok(a)
        if ok is False:
            logged_out.append(a)
        w.say(f"  {a:7s} installed, " + {True: "logged in", False: f"NOT logged in → run: {login_hint(a)}",
                                         None: "login unknown"}[ok])
    if not agents:
        names = " nor ".join(get(a).display() for a in leads() if get(a).support == "official")
        w.say(f"  Neither {names} is installed. Install one or both, then run `ccx setup` again.")
        return 2
    if not any(get(a).can_lead for a in agents):
        # #1199: one tool that cannot lead (Gemini CLI alone) still delegates from a terminal; say what it lacks
        w.say("  None of these can lead (" + ", ".join(get(a).display() for a in leads()) + " can): run ccx from a "
              "terminal and give the work with --to. What does not work with only these:")
        for a in agents:
            w.say(f"    {get(a).display()}: " + "; ".join(UNAVAILABLE_SAYS[k] for k in unavailable(a)))

    if not w.yes and not advanced and w.interactive:
        # the one question of the default path; everything below then takes the recommended answer
        if w.ask("Set up with the recommended settings (the hub already set, or the default one; wire the tools you "
                 "have; health check. Every changed file is backed up, `ccx uninstall` removes it again)?",
                 default=True):
            w.quick = True
        elif w.interactive:                  # a real no; input ended (EOF) falls through to the printed plan
            w.say("  Nothing was changed. For the step-by-step questions: ccx setup --advanced")
            return 0

    w.step(2, "Your hub (personal folder for memory, skills, MCP and the ledger)")
    already = user_config_file().exists() and not hub
    where = Path(hub or (str(hub_dir()) if already else w.text("Where should it live?", str(hub_dir())))).expanduser()
    w.say(f"  hub: {where}" + ("  (already set; `ccx setup --hub <path>` to change)" if already else ""))
    if hub and _replaces(where):
        w.say(f"  this replaces the hub set before ({_replaces(where)}); nothing in it is moved or deleted")
    if not already:
        w.say("  Already have a shared AGENTS.md or your own sync script? Stop here and use "
              "`ccx init --hub … --snapshot … --external-sync …` instead.")

    if not w.yes and not w.interactive:
        return _plan_only(w, where, agents, logged_out)
    if (w.yes or w.quick) and hub and _replaces(where):
        # --yes (and the recommended-settings answer) answers every question, so it would switch hubs unasked (as a walkthrough's temp hub once did)
        w.say(f'  Stopped: --yes does not switch hubs. To switch: ccx init --hub "{where}" --force, then ccx setup.')
        return 1

    w.step(3, "Create the hub skeleton (only adds files, never changes existing ones)")
    if not w.ask(f"Create/update ccx files in {where}?", default=True):
        w.say("  Stopped. Nothing was changed.")
        return 0
    with contextlib.redirect_stdout(io.StringIO()):
        info = init_hub(str(where), force=True)    # asked above (not --yes), the line before says what it replaces
    w.say(f"  done: hub {info['hub']}")

    both = all(a in agents for a in leads() if get(a).support == "official")     # Claude Code and Codex
    w.step(4, f"Wire {'both tools' if both else 'the installed tools'} (session-start hook, skills, MCP)")
    if advanced and not w.yes:          # --yes never downloads; the one-question path never asks
        install_plugins(w, agents)
    p = paths()
    plan = sync_all(p, apply=False, parts=["skills", "memory", "hooks", "mcp"])
    if not plan.actions:
        w.say("  nothing to change — already wired")
    for x in plan.actions:
        w.say("  - " + x.replace("[dry-run] ", ""))
    for x in plan.warnings:
        w.say("  ! " + x)
    applied = False
    if plan.actions and w.ask("Make these changes? (each changed file is backed up first)"):
        with contextlib.redirect_stdout(io.StringIO()):
            sync_all(p, apply=True, parts=["skills", "memory", "hooks", "mcp"])
        applied = True
        w.say("  done")
    elif plan.actions:
        w.say("  skipped — run `ccx sync --apply` later (`ccx uninstall` removes it again)")

    w.step(5, "Health check")
    from .doctor import doctor
    doctor(p)
    if applied and "codex" in agents:
        w.say("  Codex: open Codex once and trust the hook in /hooks (\"ccx: shared memory delta\").")

    w.step(6, "Notes from your recent sessions (optional)")
    cold_start(w, p)

    w.step(7, "Try it")
    if logged_out:
        # it would only fail (and costs a little where it gets through): log in first, then `ccx selftest`
        w.say(f"  skipped: {', '.join(logged_out)} not logged in. Log in first, then run `ccx selftest`")
    elif w.quick:
        w.say("  skipped (costs a little): run `ccx selftest` when you want a real check")
    elif w.ask("Run one tiny real task per installed agent (cheapest model, a few cents at most)?"):
        from types import SimpleNamespace
        from .commands.install import cmd_selftest
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_selftest(SimpleNamespace(agents=None, provider=None))
        try:
            for r in json.loads(buf.getvalue())["selftest"]:
                w.say(f"  {r['agent']:7s} {'ok' if r['ok'] else 'FAILED'}  {r.get('model') or r.get('error', '')}")
        except (json.JSONDecodeError, KeyError):
            w.say(buf.getvalue())
    _finish(w, agents, logged_out)
    return 0


def _plugged() -> set[str]:
    from .sync import plugin_tools
    return plugin_tools()


def _login_todo(logged_out: list[str]) -> list[str]:
    return [f"log in to {a}: {login_hint(a)}" for a in logged_out]


def _finish(w: Wizard, agents: list[str], logged_out: list[str]) -> None:
    """Blocking items first (a CLI not logged in: the first delegation would fail), then the first delegation."""
    todo = _login_todo(logged_out)
    if todo:
        w.say("\nBefore your first delegation:")
        for i, t in enumerate(todo, 1):
            w.say(f"  {i}. {t}")
    w.say("\nYour first delegation (from a project folder containing README.md, inside Claude Code or Codex, or a terminal):")
    for line in first_lines(agents, "  "):
        w.say(line)
    w.say("Inspect it with ccx show <run_id>, then record your verdict: ccx verify <run_id> --ok 1 (correct) or --ok 0 (wrong)")


def _replaces(where: Path) -> str | None:
    """What `where` replaces in ~/.ccx/config.toml: the other hub it names, "a config.toml that does not parse", or
    None (nothing, or the same hub). `ccx init --hub` stops on either without --force."""
    from .commands.install import _saved_hub, _same
    try:
        old = _saved_hub()
    except ValueError:
        return "a config.toml that does not parse"
    return str(old) if old and not _same(old, where.expanduser().resolve()) else None


def _force(where: Path) -> str:
    """` --force` when `where` replaces something (_replaces): the printed `ccx init` step then works as printed."""
    return " --force" if _replaces(where) else ""


def _plan_only(w: Wizard, where: Path, agents: list[str], logged_out: list[str]) -> int:
    """Not on a terminal and no --yes (e.g. a Claude Code or Codex Bash tool): show every remaining step as the exact
    command, change nothing. Before, it stopped at step 3 and showed nothing of steps 4-7."""
    w.say("\n  Not on a terminal, so setup changes nothing here. The remaining steps as commands (run them yourself,")
    w.say("  or let your agent run them; `ccx setup` in a terminal of your own asks before each change instead):")
    steps = [*_login_todo(logged_out),
             f'create the hub skeleton (only adds files): ccx init --hub "{where}"' + _force(where),
             "preview the wiring (session-start hook, skills, MCP): ccx sync",
             "make those changes (each changed file is backed up; `ccx uninstall` removes them): ccx sync --apply",
             "health check: ccx doctor",
             *[f"optional, downloads from GitHub (the plugin brings skills, and in Claude Code the hooks; MCP stays with ccx sync): {line}"
               for a in ("claude", "codex") if a in agents and a not in _plugged() for line in plugin_manual(a)]]
    for i, t in enumerate(steps, 1):
        w.say(f"    {i}. {t}")
    w.say("  Then your first delegation:")
    for line in first_lines(agents, "    "):
        w.say(line)
    w.say(f'  Or accept every step at once: ccx setup --yes --hub "{where}"')
    w.say("  Nothing was changed.")
    return 0
