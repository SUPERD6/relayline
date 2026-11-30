"""Avoid cmd.exe's lossy JSON/empty-argument forwarding for semantic isolation."""
from __future__ import annotations

from pathlib import Path
import shutil


_NPM_ENTRIES = {"claude": ("@anthropic-ai", "claude-code", "cli.js"),
                "codex": ("@openai", "codex", "bin", "codex.js")}


def direct_argv(argv: list[str]) -> list[str]:
    """Resolve known npm layout without executing/reading a batch shim. Unknown layouts fail closed."""
    if not argv or Path(argv[0]).suffix.lower() not in (".cmd", ".bat"):
        return argv
    shim = Path(argv[0]).resolve()
    native = shim.with_suffix(".exe")
    if native.is_file():
        return [str(native), *argv[1:]]
    node = shim.parent / "node.exe"
    runtime = str(node) if node.is_file() else shutil.which("node")
    if runtime and Path(runtime).suffix.lower() != ".exe":   # node.cmd/.bat on PATH would put the text back into cmd.exe
        runtime = None
    parts = _NPM_ENTRIES.get(shim.stem.lower())     # the entry must belong to this shim, not just exist next to it
    if parts:
        entry = shim.parent.joinpath("node_modules", *parts)
        if entry.is_file() and runtime:
            return [runtime, str(entry), *argv[1:]]
    raise ValueError("this CLI is only reachable through a batch shim (.cmd/.bat), and cmd.exe would interpret "
                     "quotes, &, | and %VAR% in the text; need a native executable or a known npm entry (e.g. set " + f"CCX_{shim.stem.upper()}_BIN to the native executable)")
