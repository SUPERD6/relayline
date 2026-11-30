#!/usr/bin/env python3
"""Manual-trigger relay demo (#622): build a tiny Git repo with a failing check and print the commands to hand it
from one vendor to the other. Standard library only; works on Windows, macOS and Linux.

    python scripts/demo/relay_manual_demo.py setup [DIR]      # build the repo, print the commands
    python scripts/demo/relay_manual_demo.py ledger DIR       # show the relay_usage ledger rows afterwards

This is a MANUAL trigger: nobody hit a usage limit. The script only builds the stage; it starts no model.
It uses its own hub and config (CCX_HUB / CCX_CONFIG inside DIR), so your real ~/.ccx is not touched. The CLIs'
own login (CLAUDE_CONFIG_DIR / CODEX_HOME) is left alone: the demo never reads or writes credentials.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOAL = "Fix calc.add so that python check_calc.py passes (add must return a + b)"
PROGRESS = "Found it: add() in calc.py subtracts. Not fixed yet. sub() is correct, do not touch it."
NEXT_STEP = "Edit calc.add, then run python check_calc.py"
CHECK = "python check_calc.py"

CALC = "def add(a, b):\n    return a - b          # BUG: should be a + b\n\n\ndef sub(a, b):\n    return a - b\n"
CHECK_PY = (
    "from calc import add, sub\n\n"
    "assert add(2, 3) == 5, f\"add(2, 3) = {add(2, 3)}, expected 5\"\n"
    "assert sub(5, 3) == 2, f\"sub(5, 3) = {sub(5, 3)}, expected 2\"\n"
    "print(\"check ok\")\n"
)
NOTES = "Old lead's notes: the bug is in calc.add; sub is fine.\n"


def _git(repo: Path, *args: str) -> None:
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()}")


def build_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    for name, text in (("calc.py", CALC), ("check_calc.py", CHECK_PY), (".gitignore", ".ccx/\n__pycache__/\n")):
        (repo / name).write_text(text, encoding="utf-8", newline="")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "demo@example.invalid")
    _git(repo, "config", "user.name", "relay demo")
    _git(repo, "add", "calc.py", "check_calc.py", ".gitignore")
    _git(repo, "commit", "-q", "-m", "initial: add() is wrong on purpose")
    # the old lead's unfinished state: one untracked note, so the packet has real workspace evidence
    (repo / "OLD_LEAD_NOTES.md").write_text(NOTES, encoding="utf-8", newline="")


def demo_env(root: Path) -> dict[str, str]:
    """Only the hub and the config are redirected; the CLIs' own login is not."""
    return {"CCX_HUB": str(root / "hub"), "CCX_CONFIG": str(root / "user-config.toml")}


def ccx_argv(*args: str) -> list[str]:
    return ["python", str(ROOT / "ccx.py"), *args]


def enable_relay(root: Path) -> None:
    (root / "hub").mkdir(parents=True, exist_ok=True)
    r = subprocess.run(ccx_argv("config", "set", "relay.enabled", "true"), capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, **demo_env(root)})
    if r.returncode != 0:
        raise RuntimeError("ccx config set relay.enabled true failed: " + r.stderr + r.stdout)


def commands(root: Path, source: str = "claude") -> dict:
    """The commands to type, as argv lists (placeholder PACKET_ID: it is printed by `capture`)."""
    repo = root / "repo"
    target = "codex" if source == "claude" else "claude"
    cap = ["relay", "capture", "--cwd", str(repo), "--source", source, "--goal", GOAL, "--progress", PROGRESS,
           "--next-step", NEXT_STEP, "--check", CHECK]
    cont = ["relay", "continue", "PACKET_ID", "--cwd", str(repo), "--to", target, "--budget-seconds", "300",
            "--old-stopped", "--check", CHECK]
    return {"source": source, "target": target, "check_fails_first": ["python", "check_calc.py"],
            "capture": cap, "preview": cont, "launch": cont + ["--launch"]}


def _quote(a: str) -> str:
    return f'"{a}"' if (" " in a or not a) else a


def render(argv: list[str]) -> str:
    return " ".join(_quote(a) for a in argv)


def cmd_setup(args: argparse.Namespace) -> int:
    root = Path(args.dir).resolve() if args.dir else Path(tempfile.mkdtemp(prefix="relay-demo-"))
    if (root / "repo").exists():
        print(f"error: {root / 'repo'} already exists; pass a new directory", file=sys.stderr)
        return 2
    root.mkdir(parents=True, exist_ok=True)
    build_repo(root / "repo")
    enable_relay(root)
    env = demo_env(root)
    c = commands(root, args.source)
    out = {"root": str(root), "repo": str(root / "repo"), "env": env, **c}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    print("MANUAL TRIGGER: nobody hit a usage limit. This is a demo, not a natural quota event.\n")
    print(f"Demo folder: {root}   direction: {c['source']} -> {c['target']}\n")
    print("0. Point this shell at the demo's own hub and config (your real ~/.ccx stays untouched):")
    print("   PowerShell:")
    for k, v in env.items():
        print(f'     $env:{k} = "{v}"')
    print("   bash / zsh:")
    for k, v in env.items():
        print(f'     export {k}="{v}"')
    print(f"1. The check fails on purpose (run it in {out['repo']}):\n   {render(c['check_fails_first'])}")
    print(f"2. Save the handoff packet as the old side ({c['source']}). Copy the packet id it prints:\n   "
          + render(ccx_argv(*c["capture"])))
    print("3. Preview what the new lead would be told (no model started; replace PACKET_ID):\n   "
          + render(ccx_argv(*c["preview"])))
    print(f"4. Really start {c['target']} on it (spends a little subscription quota):\n   "
          + render(ccx_argv(*c["launch"])))
    print(f"5. Afterwards, the ledger rows:\n   {render(['python', str(Path(__file__).resolve()), 'ledger', str(root)])}")
    print("\nFor the other direction run `setup --source codex` with a new directory: a packet is claimed once.")
    return 0


def cmd_ledger(args: argparse.Namespace) -> int:
    ledger = Path(args.dir).resolve() / "hub" / "ccx" / "ledger.jsonl"
    if not ledger.exists():
        print(f"no ledger at {ledger}", file=sys.stderr)
        return 1
    n = 0
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("type") == "relay_usage":
            n += 1
            print(json.dumps(row, ensure_ascii=False))
    if n == 0:
        print("no relay_usage rows yet (they are written when a --launch child ends)", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="build the demo repo and print the commands")
    s.add_argument("dir", nargs="?", help="new folder for the demo (default: a fresh temp folder)")
    s.add_argument("--source", choices=("claude", "codex"), default="claude",
                   help="which vendor is the OLD side (default claude, so the new lead is codex)")
    s.add_argument("--json", action="store_true", help="print the plan as JSON instead of text")
    s.set_defaults(func=cmd_setup)
    lg = sub.add_parser("ledger", help="print the relay_usage ledger rows of a demo folder")
    lg.add_argument("dir")
    lg.set_defaults(func=cmd_ledger)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
