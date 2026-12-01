"""Avoid cmd.exe's lossy JSON/empty-argument forwarding for semantic isolation."""
from __future__ import annotations

from pathlib import Path

from .runners import which


_NPM_ENTRIES = {"claude": ("@anthropic-ai", "claude-code", "cli.js"),
                "codex": ("@openai", "codex", "bin", "codex.js")}


def direct_argv(argv: list[str]) -> list[str]:
    """Resolve known npm layout without executing/reading a batch shim. Unknown layouts fail closed."""
    if not argv or Path(argv[0]).suffix.lower() not in (".cmd", ".bat"):
        return argv
    first = argv[0]
    if not any(c in first for c in "/\\:"):          # a bare shim name: PATH decides, never the current directory (#727)
        first = which(first) or first
    shim = Path(first).resolve()
    native = shim.with_suffix(".exe")
    if native.is_file():
        return [str(native), *argv[1:]]
    node = shim.parent / "node.exe"
    runtime = str(node) if node.is_file() else which("node")
    if runtime and Path(runtime).suffix.lower() != ".exe":   # node.cmd/.bat on PATH would put the text back into cmd.exe
        runtime = None
    parts = _NPM_ENTRIES.get(shim.stem.lower())     # the entry must belong to this shim, not just exist next to it
    if parts:
        entry = shim.parent.joinpath("node_modules", *parts)
        if entry.is_file() and runtime:
            return [runtime, str(entry), *argv[1:]]
    raise ValueError("this CLI is only reachable through a batch shim (.cmd/.bat), and cmd.exe would interpret "
                     "quotes, &, | and %VAR% in the text; need a native executable or a known npm entry (e.g. set " + f"CCX_{shim.stem.upper()}_BIN to the native executable)")


_CMD_META = set("&|%^<>\r\n")


def launch_argv(argv: list[str]) -> list[str]:
    """argv for starting an agent CLI (#713). Straight to the real entry when one is found (`direct_argv`). A .cmd/.bat
    shim with no direct entry still runs as before, UNLESS an argument holds a character cmd.exe would re-interpret
    (`& | % ^ < >` or a line break): then ValueError, naming the variable. Never touches non-shim argv."""
    try:
        return direct_argv(argv)
    except ValueError:
        if not any(set(a) & _CMD_META for a in argv):     # argv[0] too: a shim path with `&` is cut there
            return argv
        shim = Path(argv[0]).stem.upper()
        raise ValueError(f"{Path(argv[0]).name} is only reachable through a batch shim (.cmd/.bat) and an argument "
                         "(for example a project path or the JSON text) holds a character cmd.exe would reinterpret "
                         f"(& | % ^ < >); set CCX_{shim}_BIN to the native executable (.exe); it points at the shim now") from None
