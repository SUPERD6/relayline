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


# Measured on Windows 11 (10.0.26200), Python 3.11, with a copy of npm's cmd-shim template (#728): an argument of
# 7986 characters still ran, 7987 made cmd.exe stop with "The input line is too long." (the expanded line inside the
# batch file reached 8191), and 8100 gave "The command line is too long." Neither message carries a ccx marker, so
# they used to be taken for a model failure. 7500 leaves about 690 characters for the shim's own
# `"node.exe" ".../cli.js"` prefix, which is longer in a real npm shim than in the probe. A direct entry has the
# CreateProcess limit (32767) instead and is not checked.
CMD_LINE_MAX = 7500


def delayed_expansion_on() -> bool:
    """True when cmd.exe starts with delayed expansion on by default: `DelayedExpansion` = 1 under HKCU (first) or
    HKLM `Software\\Microsoft\\Command Processor`. Read-only; False off Windows or when unreadable. Not covered: an
    `AutoRun` command that switches it on, or a parent that passes `/v:on` (#729)."""
    try:
        import winreg
    except ImportError:
        return False
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Command Processor", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                v, _ = winreg.QueryValueEx(k, "DelayedExpansion")
        except OSError:
            continue
        return v in (1, "1")
    return False


def through_shim(argv: list[str]) -> bool:
    """True when argv starts a .cmd/.bat shim that has no direct entry, so the run really goes through cmd.exe."""
    if not argv or Path(argv[0]).suffix.lower() not in (".cmd", ".bat"):
        return False
    try:
        direct_argv(argv)
    except ValueError:
        return True
    return False


def cmd_line_len(argv: list[str]) -> int:
    import subprocess
    # cmd.exe counts UTF-16 units: a character outside the BMP (an emoji) is 2, not 1
    return len(subprocess.list2cmdline(argv).encode("utf-16-le")) // 2


def launch_argv(argv: list[str]) -> list[str]:
    """argv for starting an agent CLI (#713). Straight to the real entry when one is found (`direct_argv`). A .cmd/.bat
    shim with no direct entry still runs as before, UNLESS an argument holds a character cmd.exe would re-interpret
    (`& | % ^ < >` or a line break; also `!` while cmd's delayed expansion is on, #729): then ValueError, naming the
    variable. Also ValueError when the command line is over `CMD_LINE_MAX` (#728). Never touches non-shim argv."""
    try:
        return direct_argv(argv)
    except ValueError:
        meta = _CMD_META | ({"!"} if delayed_expansion_on() else set())
        shim = Path(argv[0]).stem.upper()
        if any(set(a) & meta for a in argv):          # argv[0] too: a shim path with `&` is cut there
            raise ValueError(f"{Path(argv[0]).name} is only reachable through a batch shim (.cmd/.bat) and an argument "
                             "(for example a project path or the JSON text) holds a character cmd.exe would reinterpret "
                             f"(& | % ^ < >, and ! when delayed expansion is on); set CCX_{shim}_BIN to the native "
                             "executable (.exe); it points at the shim now") from None
        n = cmd_line_len(argv)
        if n > CMD_LINE_MAX:
            raise ValueError(f"{Path(argv[0]).name} is only reachable through a batch shim (.cmd/.bat), and cmd.exe "
                             f"stops a command line at about 8100 characters (the command line is too long): this one "
                             f"is {n}, the safe limit is {CMD_LINE_MAX}; set CCX_{shim}_BIN to the native executable "
                             "(.exe); it points at the shim now") from None
        return argv
