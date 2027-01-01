"""ccx commands, one module per group; each has register(sub) for its parser part.

A module is imported when it is used (#1686): `ccx <command>` registers only the module that defines that command
(`BY_MODULE`, checked against what each module registers by tests/test_lean_imports_1686.py), and help, `advanced`,
`dev` or an unknown command build the whole parser from `MODULES`. Importing this package imports none of them."""
from __future__ import annotations

import importlib

# module -> the top-level commands its register(sub) adds, in the order the whole parser registers the modules
BY_MODULE = {
    "delegation": ("ab", "ask", "batch", "bench", "namecheck", "plan", "propose", "quota", "resume", "roles", "route",
                   "run", "send", "stop", "task", "verify"),
    "memory": ("ctx", "fresh", "handoff", "inbox", "mem", "project"),
    "install": ("doctor", "improve", "init", "selftest", "setup", "skills", "sync", "uninstall"),
    "records": ("agents", "archive", "config", "lead", "repair", "report", "show", "stats", "sum", "trial", "undo"),
    "workqueue": ("q",),
    "ui": ("demo", "notify", "now", "ui"),
    "discuss": ("discuss",),
    "ways": ("way",),
    "board": ("board", "peek", "reply", "say", "turn"),
    "projects": ("projects", "where"),
    "autonomy": ("autonomy",),
    "intake": ("intake",),
    "ability": ("ability",),
    "relay": ("relay",),
    "models": ("models",),
    "held": ("held",),
    "api": ("api",),
    "owed": ("owed",),
    "walk": ("walk",),
    "mcp": ("mcp",),
}
NAMES = tuple(BY_MODULE)
COMMANDS = {cmd: mod for mod, cmds in BY_MODULE.items() for cmd in cmds}


def module(name: str):
    """One command module, imported now."""
    if name not in BY_MODULE:
        raise AttributeError(name)
    return importlib.import_module(f"{__name__}.{name}")


def modules(names=NAMES) -> tuple:
    return tuple(module(n) for n in names)


def __getattr__(name: str):
    # `commands.MODULES` (every module, as before) and `commands.memory` etc. still work; they import on first use
    if name == "MODULES":
        return modules()
    if name in BY_MODULE:
        return module(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
