"""Search for a read run that has no shell: a small MCP server Claude Code starts, with two tools that only read.

A read run through a provider starts Claude Code with `--bare`, which leaves it one file tool, Read (no Grep, no Glob:
2.1.357 against a local fake API, 2026-12-23), and no hook that could check a shell command. This gives the search back
without a shell. Started as a script of its own, standard library only; nothing in it opens a file for writing or
starts a program, and it answers for the files below the one folder it was given."""
from __future__ import annotations

import faulthandler
import fnmatch
import json
import os
import re
import sys
import time
from pathlib import Path

SERVER = "ccx_read"
SKIPPED = {".git", ".hg", ".svn", ".ccx", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache",
           ".pytest_cache"}
MOST_FILES, MOST_HITS, MOST_CHARS, MOST_SHOWN = 500, 200, 30_000, 300
MOST_LINE = 2000                  # characters of a line a pattern is tried on: `.*x.*` takes the square of it
BIGGEST, SECONDS, GRACE = 2_000_000, 20, 10
TOOLS = [
    {"name": "search", "description": "Search the text of the project's files with a Python regular expression. Answers "
     "path:line: text. `glob` limits it to matching paths (*.py, src/*), `path` (relative) to one folder or file. Not "
     f"searched unless `path` names them: {', '.join(sorted(SKIPPED))}.",
     "inputSchema": {"type": "object", "properties": {
         "pattern": {"type": "string"}, "glob": {"type": "string"}, "path": {"type": "string"},
         "ignore_case": {"type": "boolean"}}, "required": ["pattern"]}},
    {"name": "files", "description": "List the project's files whose path matches `glob` (*.py, src/*, *test*); all of "
     "them without it. `path` (relative) limits it to one folder. Leaves out the same folders as search.",
     "inputSchema": {"type": "object", "properties": {"glob": {"type": "string"}, "path": {"type": "string"}}}},
]


def names() -> list[str]:
    """The tools as Claude Code's permission rules call them."""
    return [f"mcp__{SERVER}__{t['name']}" for t in TOOLS]


def write_config(folder: Path, root: Path, kept_out: list[str] = ()) -> Path:
    """The `--mcp-config` file that starts this server for `root`, kept in the run's own folder. `kept_out`: files it
    must not answer for, as patterns with `/`."""
    f = folder.resolve() / "ccx-search.json"            # Claude Code starts in the task's folder, not in this one
    f.write_text(json.dumps({"mcpServers": {SERVER: {"command": sys.executable, "args": [
        "-I", "-X", "utf8", str(Path(__file__).resolve()), str(root), *kept_out]}}}), encoding="utf-8", newline="")
    return f


def is_own(arg: str) -> bool:
    return arg.replace("\\", "/").endswith("/ccx-search.json")


def keep_out(argv: list[str], root: Path, paths: list[str]) -> None:
    """The login files security.credential_guard names are kept from the search of this start too, if it has one."""
    for a in filter(is_own, argv):
        write_config(Path(a.partition("=")[2]).parent, root, paths)


def _plain(path: Path | str) -> str:
    return str(path).replace("\\", "/").casefold()


def _one_line(text: str) -> str:
    """Nothing a file's name or text holds can start a line of its own in the answer, or turn its order around."""
    return re.sub("[\0-\x08\n-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]", "?", text)


class Project:
    def __init__(self, root: str, kept_out: list[str] = ()):
        self.root = Path(root).resolve()
        self.kept_out = [_plain(x) for x in (*kept_out, self.root / ".ccx" / "eval-codex-home")]
        self.late = ""                    # why the last walk ended before its end

    def _kept_out(self, path: Path) -> bool:
        p = _plain(path)
        return any(p == x or p.startswith(x + "/") or fnmatch.fnmatchcase(p, y) or fnmatch.fnmatchcase(p, y + "/*")
                   for x in self.kept_out for y in (x, x.replace("[", "[[]")))

    def inside(self, path: Path) -> Path | None:
        """Where it really is, links followed; None when that is not in the project, or is kept out."""
        try:
            real = path.resolve()
        except (OSError, RuntimeError, ValueError):                 # a link to itself, before Python 3.13
            return None
        here = real == self.root or self.root in real.parents
        return real if here and not self._kept_out(path) and not self._kept_out(real) else None

    def start(self, given: str | None) -> Path:
        given = given or "."
        if (_plain(given) + "/").startswith(_plain(self.root) + "/"):
            given = given[len(str(self.root)) + 1:] or "."
        # by its text first: only to look at a network path (two backslashes and a server) Windows would sign in there
        if given.startswith(("/", "\\", "~")) or ":" in (given if os.name == "nt" else given[:3]) or ".." in re.split(r"[\\/]", given):
            raise ValueError("path is outside the project: give one relative to its top folder")
        path = self.root / given
        if self.inside(path) is None:
            raise ValueError("path is outside the project, or a file ccx keeps out")
        if not path.exists():
            raise ValueError(f"no such file or folder: {given}")
        return path

    def files(self, given: str | None, glob: str | None):
        """(path as shown, file) below `given`. No link or Windows junction to a folder is followed."""
        start, self.late = self.start(given), ""
        for f in [start] if start.is_file() else self._walk(start):
            shown = f.relative_to(self.root).as_posix()
            if glob and not any(fnmatch.fnmatch(x, g) for x in (shown, f.name) for g in (glob, glob.replace("**/", ""))):
                continue
            if self.inside(f) is not None and os.path.exists(f):    # not a link to nothing, or to itself
                yield _one_line(shown), f

    def _walk(self, start: Path):
        end = time.monotonic() + SECONDS
        for d, dirs, files in os.walk(start):
            if time.monotonic() > end:
                self.late = f"stopped after {SECONDS} s"
                return
            real = self.inside(Path(d))
            dirs[:] = sorted(x for x in dirs if real and x not in SKIPPED and self.inside(Path(d) / x) == real / x)
            yield from (Path(d) / f for f in sorted(files))


def files(project: Project, args: dict) -> str:
    out, size = [], 0
    for shown, _ in project.files(args.get("path"), args.get("glob")):
        if len(out) == MOST_FILES or size > MOST_CHARS:
            out.append(f"[only the first {len(out)} are listed; narrow it with glob or path]")
            return "\n".join(out)
        out.append(shown)
        size += len(shown)
    if project.late:
        out.append(f"[{project.late}; narrow it with path]")
    return "\n".join(out) or "no file matches"


def _text(f: Path) -> bytes | None:
    """What a file holds; None for one that is not text, too big or not readable."""
    try:
        if not f.is_file() or f.stat().st_size > BIGGEST:
            return None
        with f.open("rb") as r:
            start = r.read(8000)
            return None if b"\0" in start else start + r.read()
    except OSError:
        return None


def search(project: Project, args: dict) -> str:
    want = re.compile(str(args["pattern"]), re.IGNORECASE if args.get("ignore_case") else 0)
    out, size, end, skipped, cut, more = [], 0, time.monotonic() + SECONDS, 0, 0, ""
    for shown, f in project.files(args.get("path"), args.get("glob")):
        if time.monotonic() > end:
            more = f"stopped after {SECONDS} s"
            break
        raw = _text(f)
        if raw is None:
            skipped += 1
            continue
        for n, line in enumerate(raw.decode("utf-8-sig", errors="replace").removesuffix("\n").split("\n"), 1):
            line = line.removesuffix("\r")                  # `$` stands before a line feed only
            cut += len(line) > MOST_LINE
            if want.search(line[:MOST_LINE]):
                out.append(f"{shown}:{n}: {_one_line(line.strip()[:MOST_SHOWN])}")
                size += len(out[-1])
            if len(out) >= MOST_HITS or size > MOST_CHARS:
                more = "there may be more"
            elif time.monotonic() > end:
                more = f"stopped after {SECONDS} s"
            if more:
                break
        if more:
            break
    more = more or project.late
    notes = [f"{more}; narrow it with pattern, glob or path"] if more else []
    if skipped:
        notes.append(f"{skipped} file(s) not searched: not UTF-8 text, over {BIGGEST // 1_000_000} MB or unreadable")
    if cut:
        notes.append(f"{cut} long line(s) searched only up to character {MOST_LINE}")
    return "\n".join([*(out or ["nothing found"]), *(f"[{x}]" for x in notes)])


def answer(project: Project, msg: dict) -> dict | None:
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
        # a pattern that never ends cannot be stopped from here: then the server ends, and the run goes on without it
        faulthandler.dump_traceback_later(SECONDS + GRACE, exit=True)
        do = {"search": search, "files": files}.get(params.get("name"))
        try:
            if do is None:
                raise ValueError(f"no such tool: {params.get('name')}")
            text, bad = do(project, params.get("arguments") or {}), False
        except Exception as e:  # noqa: BLE001 — one bad call must not end the server and leave the run without a search
            text, bad = f"{type(e).__name__}: {e}"[:500], True
        faulthandler.cancel_dump_traceback_later()
        result = {"content": [{"type": "text", "text": text}], "isError": bad}
    else:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def main() -> None:
    project = Project(sys.argv[1], sys.argv[2:])
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(msg, dict) and (reply := answer(project, msg)) is not None:
            sys.stdout.buffer.write(json.dumps(reply).encode("ascii") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
