"""Avoid cmd.exe's lossy JSON/empty-argument forwarding for semantic isolation."""
from __future__ import annotations

from pathlib import Path
import shutil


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
    for parts in (("@anthropic-ai", "claude-code", "cli.js"), ("@openai", "codex", "bin", "codex.js")):
        entry = shim.parent.joinpath("node_modules", *parts)
        if entry.is_file() and runtime:
            return [runtime, str(entry), *argv[1:]]
    raise ValueError("this CLI is only reachable through a batch shim (.cmd/.bat), and cmd.exe would interpret "
                     "quotes, &, | and %VAR% in the text; need a native executable or a known npm entry")
