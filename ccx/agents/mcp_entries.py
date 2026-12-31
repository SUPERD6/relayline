"""How each AI tool keeps the entry of an MCP server: where ccx reads it, and the tool's own commands that write it.

ccx never edits these settings files itself; it runs the tool's `mcp add` and `mcp remove`. Seen with the real programs on
Linux, without a login (2026-12-24): Claude Code 2.1.358, Codex 0.180.0, Antigravity 1.6.4. When the name
is taken, Codex and Antigravity write over the entry and Claude Code refuses (`replaces`), so only there is it removed first."""
from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..config import claude_home, codex_home


@dataclass(frozen=True)
class Client:
    per_project: bool                 # the entry belongs to one folder; False = every conversation of this person
    file: Callable[[], Path]          # its settings file, only ever read here
    read: Callable[[dict], list]      # that file's content -> [(folder or None, name, entry)]
    add: Callable[[str, dict], list]  # (name, entry) -> the arguments of its own command
    remove: Callable[[str], list]
    replaces: bool = True             # its `add` writes over an entry of that name; False = it refuses, remove first

    def entries(self) -> list[tuple[Path | None, str, dict]]:
        """Every MCP entry in its settings. Raises ValueError when the file is there and cannot be read."""
        f = self.file()
        try:
            text = f.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(f"{f} cannot be read ({type(e).__name__})") from e
        try:
            data = tomllib.loads(text) if f.suffix == ".toml" else json.loads(text or "{}")
        except ValueError as e:
            raise ValueError(f"{f} is not valid {f.suffix[1:].upper()}") from e
        return [(w, n, e) for w, n, e in self.read(data if isinstance(data, dict) else {}) if isinstance(e, dict)]


def _table(data: dict, key: str) -> dict:
    v = data.get(key)
    return v if isinstance(v, dict) else {}


def _pairs(flag: str, entry: dict) -> list[str]:
    return [x for k, v in (entry.get("env") or {}).items() for x in (flag, f"{k}={v}")]


def _claude_file() -> Path:
    """Next to its folder, or inside it when CLAUDE_CONFIG_DIR names one."""
    return (claude_home() if os.environ.get("CLAUDE_CONFIG_DIR") else Path.home()) / ".claude.json"


def _agy_file() -> Path:
    from .now_sessions import _agy_home
    return _agy_home() / "config" / "mcp_config.json"


CLAUDE = Client(
    per_project=True, file=_claude_file,        # `-s local`: this person's, for this folder; not in the repository
    # the ones for every folder too (None): one of the same name there would be covered up by ccx's
    read=lambda d: [(None, n, e) for n, e in _table(d, "mcpServers").items()] + [
                    (Path(where), n, e) for where, one in _table(d, "projects").items() if isinstance(one, dict)
                    for n, e in _table(one, "mcpServers").items()],
    add=lambda name, e: ["mcp", "add-json", "-s", "local", name, json.dumps(e, ensure_ascii=False)],
    remove=lambda name: ["mcp", "remove", "-s", "local", name], replaces=False)

CODEX = Client(
    per_project=False, file=lambda: codex_home() / "config.toml",
    read=lambda d: [(None, n, e) for n, e in _table(d, "mcp_servers").items()],
    add=lambda name, e: ["mcp", "add", name, *_pairs("--env", e), "--", e["command"], *e["args"]],
    remove=lambda name: ["mcp", "remove", name])

ANTIGRAVITY = Client(
    per_project=False, file=_agy_file,
    read=lambda d: [(None, n, e) for n, e in _table(d, "mcpServers").items()],
    add=lambda name, e: ["mcp", "add", *_pairs("-e", e), name, "--", e["command"], *e["args"]],
    remove=lambda name: ["mcp", "remove", name])

# Programs ccx connects by `ccx mcp config NAME`, which only prints: where their entry goes. From their own pages, 2026-12-31;
# OpenCode 1.19.6 and Qwen Code 0.35.1 were tried with an entry of this shape and a made-up model, the others were not.
GOES_IN = {
    "cursor": ".cursor/mcp.json in the project",
    "vscode": ".vscode/mcp.json in the project",
    "gemini": ".gemini/settings.json in the project",
    "qwen": ".qwen/settings.json in the project",
    "opencode": "opencode.json in the project",
    "claude-desktop": "claude_desktop_config.json (Settings > Developer > Edit Config)",
}


def printed(program: str, name: str, entry: dict) -> dict:
    """The entry in the form that program reads. `mcpServers` is what most take."""
    if program == "vscode":
        return {"servers": {name: {"type": "stdio", **entry}}}
    if program == "opencode":
        env = {"environment": entry["env"]} if entry.get("env") else {}
        return {"mcp": {name: {"type": "local", "command": [entry["command"], *entry["args"]], "enabled": True, **env}}}
    return {"mcpServers": {name: entry}}
