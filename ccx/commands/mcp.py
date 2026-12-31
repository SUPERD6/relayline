"""`ccx mcp`: connect the AI tools to the MCP job tools with one command, look whether it works, undo it."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import printed
from ..config import paths


def _only(text: str) -> list[str]:
    if not (names := list(dict.fromkeys(x.strip() for x in text.split(",") if x.strip()))):
        raise argparse.ArgumentTypeError("names nobody")          # an empty variable in a script is not "all of them"
    return names


def _check(text: str) -> tuple[str, str]:
    from ..mcp_handoff import named_check
    return named_check(text)


def _tell(plan) -> None:
    for x in plan.actions:
        print(x)
    for w in plan.warnings:
        print("WARN", w)
    for n in plan.notes:
        print("note:", n)


def cmd_mcp(a) -> int:
    from .. import mcp_connect as mc
    from ..agents.mcp_entries import GOES_IN
    p = paths()
    try:
        every = getattr(a, "all", False)
        if every and a.project:
            raise mc.Refused("--all and --project: name one of them")
        project, note = (None, None) if every else mc.project_of(a.project)
        if note:
            print(note, file=sys.stderr if a.mcp_cmd == "config" else sys.stdout)
        if a.mcp_cmd == "config":
            entry, works = mc.by_hand(p, project, a.name, jobs=a.jobs, checks=a.check, max_usd=a.max_usd)
            print(json.dumps(entry, ensure_ascii=False, indent=2))
            level = a.jobs or "look"
            where = GOES_IN.get(a.name) or f"the MCP settings of {a.name}"
            print(f"\nPut this into {where}; when there are servers already, add this one beside them. ccx changed nothing "
                  f"there.\nproject: {project}\n--jobs {level}: {mc.LEVELS[level]}\nstarted once: {works}",
                  file=sys.stderr)
            return 0
        if a.mcp_cmd == "status":
            lines, fine = mc.status(p, project, a.only)
            print(f"project: {project}", *lines, sep="\n")
            return 0 if fine else 1
        if a.mcp_cmd == "remove":
            plan = mc.remove(p, project, a.only, apply=a.apply)
            _tell(plan)
            if not (plan.actions or plan.warnings or plan.notes):
                print("nothing to remove")
            elif plan.actions and not a.apply:
                print("\n(dry run: nothing changed. Add --apply to do it)")
            elif plan.actions and not plan.warnings:
                print(f"\nDone. ccx's own records stay in {p.state}. Conversations that are open keep the tools until you "
                      "restart them.")
            return 1 if a.apply and plan.warnings else 0
        plan = mc.add(p, project, a.only, jobs=a.jobs, checks=a.check, max_usd=a.max_usd, apply=a.apply)
        print(f"project: {project}")
        _tell(plan)
        if not a.apply:
            if plan.actions:
                print(*(f"--jobs {x}: {mc.LEVELS[x]}" for x in mc.LEVELS if x in plan.levels),
                      f"ccx's own records go to {mc.state_dir(p)}",
                      "\n(dry run: nothing changed. Add --apply to do it)", sep="\n")
            else:
                print("nothing to change" + ("" if plan.warnings else ": connected already. `ccx mcp status` looks whether it works"))
            return 1 if plan.warnings and not plan.actions else 0
        lines, fine = mc.status(p, project, a.only or mc.chosen(None), written=plan.wrote)
        print("\nlooked whether it works:", *lines, sep="\n")
        if fine and not plan.warnings:
            print("\nOpen a new conversation in this folder to see the tools (one that is open does not get them)."
                  if plan.actions else "\nNothing had to be changed.")
            print("Undo: ccx mcp remove --apply" + (f" --only {','.join(a.only)}" if a.only else "")
                  + (f" --project {printed.folder(project)}" if a.project else ""))
        return 0 if fine and not plan.warnings else 1
    except mc.Refused as e:
        print(f"ccx mcp: {e}", file=sys.stderr)
        return 1


def register(sub) -> None:
    m = sub.add_parser("mcp", help="connect Claude Code, Codex and Antigravity to ccx's MCP tools for this project, check "
                                   "it, undo it (dry run unless --apply)",
                       formatter_class=argparse.RawDescriptionHelpFormatter,
                       description="Connect the AI tools on this machine to ccx's MCP tools, for one project at a time.\n"
                                   "ccx runs each tool's own command (`claude mcp add-json`, `codex mcp add`, `agy mcp add`)\n"
                                   "and never edits their settings files. Guide: docs/mcp-jobs.md")
    ms = m.add_subparsers(dest="mcp_cmd", required=True)
    one = "the project's folder (default: the one you are in)"
    who = "only these, separated by commas: claude, codex, antigravity (default: all that are installed)"
    x = ms.add_parser("add", help="connect this project (dry run unless --apply), then look whether it works; the same "
                                  "command again changes nothing")
    x.add_argument("--apply", action="store_true", help="do it")
    c = ms.add_parser("config", help="print the entry for another program that speaks MCP (Cursor, VS Code, your own ...), to "
                                     "paste into its settings; started once to see whether it works")
    c.add_argument("name", help="that program: cursor, vscode, gemini, qwen, opencode, claude-desktop, or a name of your own such as my-app")
    for y in (x, c):
        y.add_argument("--jobs", choices=("look", "read", "write"),
                       help="look (default): see jobs, leave notes; read: also start jobs that change no files; write: also "
                            "jobs that change files" + (". Without it a connection keeps its level" if y is x else ""))
        y.add_argument("--check", action="append", type=_check, default=[], metavar="NAME=COMMAND",
                       help="an acceptance check a job may name (repeatable" + ("; replaces the ones the connection has)" if y is x else ")"))
        y.add_argument("--max-usd", type=float, help="spending cap of one job (default: ccx's own run.max_usd; 2 while that is 0)")
    s = ms.add_parser("status", help="start each connection of this project and look which tools it offers (no model is asked)")
    r = ms.add_parser("remove", help="take ccx's entries out again (dry run unless --apply); nothing else is touched")
    r.add_argument("--all", action="store_true", help="of every project")
    r.add_argument("--apply", action="store_true", help="do it")
    for y in (x, s, r, c):
        y.add_argument("--project", type=Path, help=one)
        if y is not c:
            y.add_argument("--only", type=_only, help=who)
        y.set_defaults(fn=cmd_mcp)
