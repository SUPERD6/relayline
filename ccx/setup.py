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
import os
import sys
from pathlib import Path

from . import printed
from .config import hub_dir, keep_hub_words, paths, user_config_file
from .plugintag import (PLUGIN_COMMANDS, plugin_commands, plugin_manual, plugin_pin_note,  # noqa: F401
                        plugin_switch_manual, release_tag, tag_problem, unpinned_reason)     # (moved there, #1589)
from .agents import bin_argv, find_bin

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
    from .pickable import auto_pool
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
    """The suggested first delegation, and what the first one that writes will ask. For a tool that ships no model while the
    tiers table gives it none and that cannot run on the account's own, also the line saying how to give one: the command
    alone would stop at "no model"."""
    from .agents import has_model, model_hint, own_model
    from .config import load_config
    to = first_target(agents)
    out = [indent + first_command(to)]
    try:
        cfg = load_config(paths())
    except (OSError, ValueError):
        cfg = {}
    if not has_model(to, cfg) and not own_model(to) and model_hint(to):
        out.append(f"{indent}first give {to} a model{model_hint(to)}")
    out.append(indent + "it only reads. Before a job that may change files in a project, ccx asks you, once for each project: in your terminal, "
                        "or with a line for you to type when an AI started it")
    return out


def checked_agents() -> list:
    """The adapters setup's first step lists: every tool that takes sub-tasks and is installed, and the ones ccx
    works with as shipped (a subscription and a model of its own) when they are not, so the person sees them; and one the
    person named a program for that is not there."""
    from .agents import all_adapters, wrong_bin
    return [ad for ad in all_adapters()
            if ad.can_work and (find_bin(ad.name) or wrong_bin(ad.name) or not (ad.pay_per_token or ad.needs_tier_model))]


def found_line(found: list[str]) -> str:
    """The end of setup in plain words: which tools are here, which are not, and what works with these (#1586)."""
    from .agents import get
    lacks = [ad.display() + ("" if ad.support == "official" else " (optional)") for ad in checked_agents() if ad.name not in found]
    out = "Found: " + ", ".join(get(a).display() for a in found) + "."
    if lacks:
        out += " Not found: " + ", ".join(lacks) + "."
    if len({get(a).vendor for a in found}) == 1:
        out += (f" With this alone ccx gives work to {' or '.join(get(a).display() for a in found)}, checks it and keeps the record. A review by "
                "another company's AI, and going on elsewhere when this one's quota is used up, need a second tool.")
    return out


class Wizard:
    def __init__(self, yes: bool, interactive: bool, quick: bool = False):
        # quick: the one-question path already said yes to the recommended steps; ask() then answers them
        self.yes, self.interactive, self.quick = yes, interactive, quick

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def say_optional(self) -> None:
        from .sync import _is_link, agy_skill_link, agy_skill_state
        state, offer = agy_skill_state(paths())
        if state == "info" and not _is_link(agy_skill_link()):
            self.say("  Optional, " + offer)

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
    from .agents import can_ask, cli_version, get
    from .childenv import for_questions
    from .osproc import ask
    cmd = get(agent).login_argv            # its login-status command; None: ccx can't tell
    if not cmd or not can_ask(agent, cli_version(agent) if get(agent).asks_since else None):
        return None
    try:
        r = ask([*bin_argv(agent), *cmd], timeout=30, env=for_questions(agent))
    except (OSError, subprocess.SubprocessError):
        return None
    out = (r.stdout or "") + (r.stderr or "")
    try:
        return bool(json.loads(r.stdout).get("loggedIn"))
    except (json.JSONDecodeError, AttributeError):
        if "not logged in" in out.lower():
            return False
        return {0: True, 1: False}.get(r.returncode)       # another exit code is no answer (as available.login_answer)


def _install_plugin(agent: str) -> tuple[str, str]:
    """-> (error, note). Install pinned to this version's tag; if that fails (no such tag on GitHub, or a relayline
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
                    f"was before. To pin it, remove it first ({agent} plugin marketplace remove relayline), then "
                    "run the commands above") if soft else ""
    err2, _ = _run_plugin_cmds(agent, plain)
    if err2:
        return err2, ""
    return "", (f"not pinned to {tag} ({err}); installed from the default branch. To pin it, remove the relayline "
                f"marketplace first ({agent} plugin marketplace remove relayline), then run the commands above")


def _run_plugin_cmds(agent: str, cmds: list[list[str]]) -> tuple[str, str]:
    """Run the install commands of one tool; -> (error, soft). error is "" on success, else the reason. Only the last
    command decides: an already added marketplace may refuse the first one and the plugin still installs; that
    refusal comes back as `soft` (a pinned add refused over an unpinned marketplace must not pass as pinned)."""
    import subprocess
    from .childenv import for_questions
    from .runners import group_flags, kill_tree
    first = ""
    for i, cmd in enumerate(cmds):
        try:
            proc = subprocess.Popen([*bin_argv(agent), *cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                    env=for_questions(agent), **group_flags())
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
    """Optional, `--advanced` only: install the relayline plugin where `claude` / `codex` is on PATH. It goes over the
    network (git clone from GitHub), so it is never part of the one-question path or --yes. Any failure only prints
    the command to run by hand; setup goes on (wiring with `ccx sync` needs nothing from the marketplace)."""
    from .agents import get
    from .sync import plugin_tools
    have = plugin_tools()
    todo = [a for a in PLUGIN_COMMANDS if a in agents and a not in have]
    for a in agents:
        if a not in PLUGIN_COMMANDS:
            w.say(f"  {get(a).display()}: the relayline plugin is not supported there")
    for a in PLUGIN_COMMANDS:
        if a in have:
            w.say(f"  {a}: the relayline plugin is already enabled")
            note = plugin_pin_note(a)
            if note:
                w.say("  " + note.replace("\n", "\n  "))
    if todo and (why := unpinned_reason()):
        w.say(f"  the plugin will not be pinned to a tag: {why}")
    if not todo:
        return
    w.say("  The relayline plugin (skills, and in Claude Code the hooks) can also come from the plugin marketplace:")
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
    from . import memory
    try:
        _offer_suggestions(w, p)
    except memory.Busy:
        w.say("  Memory is busy. Saved suggestions wait in `ccx mem suggestions --all`.")


def _offer_suggestions(w: Wizard, p) -> None:
    from . import memsuggest, sessions
    added: list[dict] = []
    for agent, f in recent_sessions():
        try:
            d = sessions.read(agent, f)
            candidates = memsuggest.gather(d, f)
        except Exception:  # noqa: BLE001 — one odd session file must not stop setup
            continue
        # All sessions share the store. Stop this step on failure and keep private text out of diagnostics.
        try:
            added += memsuggest.add(p, candidates)
        except (OSError, UnicodeEncodeError):
            w.say("  could not write mem-suggestions.json. Check storage and permissions, then try again.")
            return
        except (ValueError, KeyError, TypeError, AttributeError):
            # load wraps read errors in ValueError. Malformed records can also fail during deduplication.
            w.say("  could not read mem-suggestions.json. File left unchanged. Fix or move it, then try again.")
            return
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
    w.say("  Keep working when quota runs out (experimental; one real case so far: a handed-off job that had not written any file yet).")
    w.say("  Share memory and context between Claude Code and Codex.")
    w.say("  Keep one ledger across tools (API-equivalent costs; subscriptions use quota).")

    w.step(1, "Check the tools")
    from .agents import UNAVAILABLE_SAYS, get, get_it, leads, unavailable, wrong_bin
    listed = checked_agents()
    agents = [ad.name for ad in listed if find_bin(ad.name)]
    logged_out: list[str] = []
    for ad in listed:
        a = ad.name
        if a not in agents:
            w.say(f"  {a:7s} not {'found' if wrong_bin(a) else 'installed'}{'' if ad.support == 'official' else ' (optional)'} → to use it, {get_it(a)}")
            continue
        ok = _login_ok(a)
        if ok is False:
            logged_out.append(a)
        w.say(f"  {a:7s} installed, " + {True: "logged in", False: f"NOT logged in → run: {login_hint(a)}",
                                         None: "login unknown" + ("" if ad.login_argv else ": ccx has no way to check it, "
                                                                  "its first run will tell")}[ok])
    if not agents:
        names = " nor ".join(get(a).display() for a in leads() if get(a).support == "official")
        w.say(f"\n  Neither {names} is installed. Follow one of the lines above (one tool is enough to start), then run `ccx setup` again.")
        w.say("  Until then ccx has nobody to give work to; `ccx demo` shows what it does with made-up projects. Nothing was changed.")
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
                 "have; health check. Every changed file is backed up, `ccx uninstall --apply` takes it out again)?",
                 default=True):
            w.quick = True
        elif w.interactive:                  # a real no; input ended (EOF) falls through to the printed plan
            w.say("  Nothing was changed. For the step-by-step questions: ccx setup --advanced")
            return 0

    w.step(2, "Your hub (personal folder for memory, skills, MCP and the ledger)")
    if not hub:
        keep_hub_words()                     # else the default hub would be written into the file in place of yours
    already = user_config_file().exists() and not hub
    where = Path(hub or (str(hub_dir()) if already else w.text("Where should it live?", str(hub_dir())))).expanduser()
    w.say(f"  hub: {where}" + ("  (already set; `ccx setup --hub <path>` to change)" if already else ""))
    # $CCX_HUB is for this shell: set up as asked, but not made the hub of every later one unless it is named
    lent = not hub and bool(os.environ.get("CCX_HUB")) and where == hub_dir()
    if lent:
        w.say(f'  From CCX_HUB: it is not saved as your hub, but what is wired into the tools (`ccx sync --apply`) names it all the '
              f'same: the memory block, links to skills of this hub, its MCP servers. To save this one: ccx setup --hub {printed.folder(where)}')
    if hub and _replaces(where):
        w.say(f"  this replaces the hub set before ({_replaces(where)}); nothing in it is moved or deleted")
    if not already:
        w.say("  Already have a shared AGENTS.md or your own sync script? Stop here and use "
              "`ccx init --hub … --snapshot … --external-sync …` instead.")

    if not w.yes and not w.interactive:
        return _plan_only(w, where, agents, logged_out, lent)
    if (w.yes or w.quick) and hub and _replaces(where):
        # --yes (and the recommended-settings answer) answers every question, so it would switch hubs unasked (as a walkthrough's temp hub once did)
        w.say(f'  Stopped: --yes does not switch hubs. To switch: ccx init --hub {printed.folder(where)} --force, then ccx setup.')
        return 1

    w.step(3, "Create the hub skeleton (only adds files, never changes existing ones)")
    if not w.ask(f"Create/update ccx files in {where}?", default=True):
        w.say("  Stopped. Nothing was changed.")
        return 0
    with contextlib.redirect_stdout(io.StringIO()):
        info = init_hub(None if lent else str(where), force=True)    # asked above (not --yes), the line before says what it replaces
    w.say(f"  done: hub {info['hub']}")

    both = all(a in agents for a in leads() if get(a).support == "official")     # Claude Code and Codex
    w.step(4, f"Wire {'both tools' if both else 'the installed tools'} (session-start hook, skills, MCP)")
    if advanced and not w.yes:          # --yes never downloads; the one-question path never asks
        install_plugins(w, agents)
    p = paths()
    plan = sync_all(p, apply=False, parts=["skills", "memory", "hooks", "mcp", "command"])
    if not plan.actions:
        w.say("  nothing to change — already wired")
    for x in plan.actions:
        w.say("  - " + x.replace("[dry-run] ", ""))
    for x in plan.warnings:
        w.say("  ! " + x)
    applied = False
    if plan.actions and w.ask("Make these changes? (each changed file is backed up first)"):
        with contextlib.redirect_stdout(io.StringIO()):
            done = sync_all(p, apply=True, parts=["skills", "memory", "hooks", "mcp", "command"])
        applied = True
        for x in done.warnings:
            if x not in plan.warnings:
                w.say("  ! " + x)
        w.say("  done")
    elif plan.actions:
        w.say("  skipped — run `ccx sync --apply` later (`ccx uninstall --apply` takes it out again)")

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
            got = json.loads(buf.getvalue())
            for r in got["selftest"]:
                w.say(f"  {r['agent']:7s} {'ok' if r['ok'] else 'FAILED'}  {r.get('model') or r.get('error', '')}")
            if got.get("left_out"):
                w.say(f"  not tried: {', '.join(got['left_out'])} ({got['hint']})")
        except (json.JSONDecodeError, KeyError):
            w.say(buf.getvalue())
    if advanced and not w.yes:
        ask_paid(w, agents)
    _finish(w, agents, logged_out)
    return 0


def _plugged() -> set[str]:
    from .sync import plugin_tools
    return plugin_tools()


def _login_todo(logged_out: list[str]) -> list[str]:
    return [f"log in to {a}: {login_hint(a)}" for a in logged_out]


def _paid_unseen(agents: list[str]) -> tuple[dict, list]:
    """(settings, the installed tools of which nothing says whether they go on for real money past the plan)."""
    from .available import paid_state
    from .config import load_config
    p = paths()
    cfg = load_config(p)
    states = {a: paid_state(p, cfg, a) for a in agents}
    return cfg, [a for a, st in states.items() if st and st["source"] == "assumed" and not st["agreed"]]


def ask_paid(w: Wizard, agents: list[str]) -> None:
    """What ccx cannot read the person looks at once; until then it counts as on (ccx/overflow.py)."""
    from types import SimpleNamespace

    from . import onlyperson, overflow
    from .agents import get
    from .lang import say
    from .settings import set_setting
    cfg, unseen = _paid_unseen(agents)
    said = {}
    for a in unseen:
        word = w.text(say("setup_paid_ask", paths(), agent=get(a).display(), where=get(a).paid_where), "").strip().lower()
        if word in ("on", "off"):
            said[a] = word
    if not said:
        return
    value = ";".join(f"{k}={v}" for k, v in {**overflow.said(cfg), **said}.items())

    def write(row) -> int:
        set_setting(paths(), row.key, row.value)
        return 0
    # as `ccx config set` typed in a terminal: the same rules for who may, who is told and who is asked
    row = SimpleNamespace(cmd="config", config_cmd="set", key=overflow.KEY, value=value)
    onlyperson.through(row, ["config", "set", row.key, row.value], write)


def paid_todo(agents: list[str]) -> list[str]:
    """The same as lines to read, for the paths that do not ask."""
    from . import overflow
    from .agents import get
    from .lang import say
    cfg, unseen = _paid_unseen(agents)
    if not unseen:
        return []
    said = {**overflow.said(cfg), **dict.fromkeys(unseen, "on/off")}     # not a value: copied as it is, it is refused
    items = ";".join(f"{k}={v}" for k, v in said.items())
    p = paths()
    return [say("setup_paid_look", p), *[f"  {get(a).display()}: {get(a).paid_where}" for a in unseen],
            "  " + say("setup_paid_tell", p, command=f'ccx config set {overflow.KEY} "{items}"'), "  " + say("setup_paid_until", p)]


def _finish(w: Wizard, agents: list[str], logged_out: list[str]) -> None:
    """Blocking items first (a CLI not logged in: the first delegation would fail), then the first delegation."""
    w.say("\n" + found_line(agents))
    w.say_optional()
    todo = _login_todo(logged_out)
    if todo:
        w.say("\nBefore your first delegation:")
        for i, t in enumerate(todo, 1):
            w.say(f"  {i}. {t}")
    if look := paid_todo(agents):
        w.say("\n" + "\n".join(look))
    w.say("\nYour first delegation (from a project folder containing README.md, inside Claude Code or Codex, or a terminal):")
    for line in first_lines(agents, "  "):
        w.say(line)
    w.say("Inspect it with ccx show <run_id>, then record your verdict: ccx verify <run_id> --ok 1 (correct) or --ok 0 (wrong)")


def restore(pack: str, yes: bool = False, hub: str | None = None, advanced: bool = False) -> int:
    """`ccx setup --restore PACK` (docs/backup.md): show what would be put back, and do it on a yes."""
    from . import backup, onlyperson
    from .lang import say
    from .restored import left_for_you, plain
    if hub or advanced:
        raise ValueError("--restore goes with --yes only: it puts the data into the hub this computer already uses")
    keep_hub_words()
    p, path = paths(), Path(pack).expanduser().resolve()
    w = Wizard(yes, sys.stdin.isatty())
    gives = backup.brings(p, path)
    made = gives["made"]
    from .doctor import HUB_FORMAT
    if type(gives["format"]) is int and gives["format"] > HUB_FORMAT:
        raise ValueError(f"{path.name} is from a newer ccx, whose data this one does not know: install that version first")
    names = [r["name"] for r in made["files"]]
    there = sum((p.hub / n).exists() for n in names)
    w.say(f"{path.name}: ccx's data of {made['made_at']}, {len(names)} files, from ccx {made['about'].get('ccx')}")
    w.say(f"  into {p.hub}: {there} files there are replaced (kept aside, and in a backup of their own)")
    w.say("  Only from a backup of your own. What in it can start programs on this computer:")
    for what, some in (("skills", gives["skills"]), ("MCP servers", gives["servers"]), ("settings that change", gives["settings"]),
                       ("the command that links skills", [gives["command"]] if gives["command"] else [])):
        if some:
            w.say(f"    {what}: " + plain(", ".join(some[:12]) + (f" and {len(some) - 12} more" if len(some) > 12 else "")))
    if not w.ask("Put it back?"):
        w.say("  Nothing was changed.")
        return onlyperson.LOOKED
    got = backup.restore(p, path, onlyperson.a_yes)
    w.say(f"  done: {got['restored']} files" + (f"; {got['ledger_rows_kept']} later rows of the ledger kept" if got["ledger_rows_kept"] else ""))
    if got["aside"]:
        w.say(f"  what was there: {got['aside']}")
    if got["later"]:
        w.say(f"  copies of what had changed meanwhile, or of a rewriting once cut off: {got['later']}")
    if got["notes_changed"]:
        w.say(f"  notes added since then are only there: {', '.join(got['notes_changed'])}")
    out = [ad.name for ad in checked_agents() if find_bin(ad.name) and _login_ok(ad.name) is False]
    w.say("  " + say("back_head", p))
    for i, t in enumerate(left_for_you(p, got, {a: login_hint(a) for a in out}), 1):
        w.say(f"    {i}. {t}")
    return 0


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


def _plan_only(w: Wizard, where: Path, agents: list[str], logged_out: list[str], lent: bool = False) -> int:
    """Not on a terminal and no --yes (e.g. a Claude Code or Codex Bash tool): show every remaining step as the exact
    command, change nothing. Before, it stopped at step 3 and showed nothing of steps 4-7."""
    w.say("\n  Not on a terminal, so setup changes nothing here. The remaining steps as commands (run them yourself,")
    w.say("  or let your agent run them; `ccx setup` in a terminal of your own asks before each change instead):")
    steps = [*_login_todo(logged_out),
             'create the hub skeleton (only adds files): ccx init' + ("" if lent else f' --hub {printed.folder(where)}' + _force(where)),
             "preview the wiring (session-start hook, skills, MCP): ccx sync",
             "make those changes (each changed file is backed up; `ccx uninstall --apply` takes them out): ccx sync --apply",
             "health check: ccx doctor",
             *[f"optional, downloads from GitHub (the plugin brings skills, and in Claude Code the hooks; MCP stays with ccx sync): {line}"
               for a in PLUGIN_COMMANDS if a in agents and a not in _plugged() for line in plugin_manual(a)]]
    for i, t in enumerate(steps, 1):
        w.say(f"    {i}. {t}")
    for line in paid_todo(agents):
        w.say("  " + line)
    w.say("  " + found_line(agents))
    w.say_optional()
    w.say("  Then your first delegation:")
    for line in first_lines(agents, "    "):
        w.say(line)
    w.say("  Or accept every step at once: ccx setup --yes" + ("" if lent else f' --hub {printed.folder(where)}'))
    w.say("  Nothing was changed.")
    return 0
