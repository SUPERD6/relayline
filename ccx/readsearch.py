"""Search for a read run that has no shell: a small MCP server Claude Code starts, with two tools that only read.

A read run through a provider starts Claude Code with `--bare`, which leaves it one file tool, Read (no Grep, no Glob:
2.1.357 against a local fake API, 2026-12-23), and no hook that could check a shell command. This gives the search back
without a shell. Started as a script of its own, standard library only; nothing in it opens a file for writing or
starts a program, and it answers for the files below the one folder it was given."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
import time
from pathlib import Path

SERVER = "ccx_read"
SKIPPED = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache"}
MOST_FILES, MOST_HITS, MOST_CHARS, MOST_LINE = 500, 200, 30_000, 300
BIGGEST, SECONDS = 2_000_000, 20
TOOLS = [
    {"name": "search", "description": "Search the text of the project's files with a Python regular expression. Answers "
     "path:line: text. `glob` limits it to matching paths (*.py, src/*), `path` to one folder or file.",
     "inputSchema": {"type": "object", "properties": {
         "pattern": {"type": "string"}, "glob": {"type": "string"}, "path": {"type": "string"},
         "ignore_case": {"type": "boolean"}}, "required": ["pattern"]}},
    {"name": "files", "description": "List the project's files whose path matches `glob` (*.py, src/*, *test*); all of "
     "them without it. `path` limits it to one folder.",
     "inputSchema": {"type": "object", "properties": {"glob": {"type": "string"}, "path": {"type": "string"}}}},
]


def names() -> list[str]:
    """The tools as Claude Code's permission rules call them."""
    return [f"mcp__{SERVER}__{t['name']}" for t in TOOLS]


def write_config(folder: Path, root: Path) -> Path:
    """The `--mcp-config` file that starts this server for `root`, kept in the run's own folder."""
    f = folder / "ccx-search.json"
    f.write_text(json.dumps({"mcpServers": {SERVER: {"command": sys.executable, "args": [
        "-I", "-X", "utf8", str(Path(__file__).resolve()), str(root)]}}}), encoding="utf-8", newline="")
    return f


def is_own(arg: str) -> bool:
    return arg.replace("\\", "/").endswith("/ccx-search.json")


def _below(root: Path, given: str | None) -> Path:
    path = (root / (given or ".")).resolve()
    if path != root and root not in path.parents:
        raise ValueError("path is outside the project")
    if not path.exists():
        raise ValueError(f"no such file or folder: {given}")
    return path


def _walk(root: Path, start: Path, glob: str | None):
    """(path as shown, file) below `start`; links that lead out of the project are left out."""
    if start.is_file():
        found = iter([start])
    else:
        found = (Path(d) / f for d, inside in _folders(start) for f in inside)
    for f in found:
        shown = f.relative_to(root).as_posix()
        if glob and not (fnmatch.fnmatch(shown, glob) or fnmatch.fnmatch(f.name, glob)
                         or fnmatch.fnmatch(shown, glob.replace("**/", ""))):
            continue
        if f.is_symlink() and root not in f.resolve().parents:
            continue
        yield shown, f


def _folders(start: Path):
    for d, dirs, files in os.walk(start):                   # does not follow links to folders
        dirs[:] = sorted(x for x in dirs if x not in SKIPPED)
        yield d, sorted(files)


def files(root: Path, args: dict) -> str:
    out = []
    for shown, _ in _walk(root, _below(root, args.get("path")), args.get("glob")):
        if len(out) == MOST_FILES:
            out.append(f"[only the first {MOST_FILES} are listed; narrow it with glob or path]")
            break
        out.append(shown)
    return "\n".join(out) or "no file matches"


def search(root: Path, args: dict) -> str:
    want = re.compile(str(args["pattern"]), re.IGNORECASE if args.get("ignore_case") else 0)
    out, size, end = [], 0, time.monotonic() + SECONDS
    for shown, f in _walk(root, _below(root, args.get("path")), args.get("glob")):
        if time.monotonic() > end:
            out.append(f"[stopped after {SECONDS} s; narrow it with glob or path]")
            break
        try:
            if not f.is_file() or f.stat().st_size > BIGGEST:
                continue
            raw = f.read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:8000]:
            continue
        for n, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
            if want.search(line):
                out.append(f"{shown}:{n}: {line.strip()[:MOST_LINE]}")
                size += len(out[-1])
                if len(out) >= MOST_HITS or size > MOST_CHARS:
                    return "\n".join(out) + "\n[there may be more; narrow it with pattern, glob or path]"
    return "\n".join(out) or "nothing found"


def answer(root: Path, msg: dict) -> dict | None:
    """The reply to one JSON-RPC message; None for a notification."""
    rid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if rid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": SERVER, "version": "1"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        do = {"search": search, "files": files}.get(params.get("name"))
        try:
            if do is None:
                raise ValueError(f"no such tool: {params.get('name')}")
            text, bad = do(root, params.get("arguments") or {}), False
        except (ValueError, KeyError, TypeError, AttributeError, OSError, re.error) as e:
            text, bad = f"{type(e).__name__}: {e}", True
        result = {"content": [{"type": "text", "text": text}], "isError": bad}
    else:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict) and (reply := answer(root, msg)) is not None:
            sys.stdout.buffer.write(json.dumps(reply).encode("ascii") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
