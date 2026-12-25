"""What `ccx setup --restore` leaves for the person to do (docs/backup.md): the list it ends with, in the language of `ui.lang`.

A pack holds ccx's own data only. The files that a setting names (the hub's own sync script, a rules file kept by hand,
the program of an MCP server) belong to the person, so on another computer they are named here when they are not there."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import Paths, load_config
from .lang import current, say
from .osproc import which

SCRIPT = re.compile(r"\.(?:pyw?|sh|bash|zsh|ps1|bat|cmd|exe|[cm]?[jt]s|rb|pl|lua|jar|toml|json|ya?ml)$", re.I)
FULL = re.compile(r"~|/|[a-z]:[\\/]", re.I)             # of either system: the pack may be from the other one
WORD = re.compile(r"""(?:"[^"]*"|'[^']*'|[^\s"'&|;<>()])+""")
WHY = ("key", "big", "twice", "unread", "outside")      # of backup.WHY, without the links: these are one line


def plain(text: str) -> str:
    """Of a pack, for the terminal: no control characters."""
    return "".join(c if c.isprintable() else "?" for c in text)


def there(name: str, at: Path = Path()) -> bool:
    try:
        return (at / Path(name).expanduser()).exists()
    except (OSError, ValueError, RuntimeError):         # closed to this user, no path here, or the home of somebody unknown
        return False


def _can_look(word: str) -> bool:
    """Not with a variable or a pattern in it, and not on another computer (nobody is asked over the network)."""
    return not (word.startswith(("//", "\\\\")) or "://" in word or re.search(r"[$%*?`]", word))


def _path_in(word: str, full: bool = False) -> str | None:
    """The path that a word of a command names (of `--config=x.toml` the part behind the sign), or None."""
    word = word if FULL.match(word) else word.rpartition("=")[2]
    if (not word.strip("/") or word.startswith(("-", "@")) or not _can_look(word)
            or re.fullmatch(r"/\w+", word) and not there(word)):        # `/c` of cmd
        return None
    return word if FULL.match(word) or not full and (re.search(r"[\\/]", word) or SCRIPT.search(word)) else None


def missing(command: str, at: Path) -> list[str]:
    """The files that the shell command, started in `at`, names and that are not there. What it writes to is not one."""
    out, before = [], ""
    for raw in WORD.findall(re.sub(r"""\d?>>?\s*(?:"[^"]*"|[^\s&|;]+)""", " ", command)):
        word = os.path.expandvars(re.sub(r"[\"']", "", raw))
        if before in ("-c", "/c", "-lc", "-command"):   # a command of its own: `bash -c "..."`, `cmd /c ...`
            out += missing(word, at)
        elif before in ("cd", "pushd"):
            if word.lower() == "/d":
                continue
            if _can_look(word) and there(word, at):
                at /= Path(word).expanduser()
            elif _can_look(word):
                out.append(word)
        elif before != "-m" and (path := _path_in(word)):
            if not there(path, at) and not which(str(at / path) if re.search(r"[\\/]", path) else path):
                out.append(path)
        before = word.lower()
    return list(dict.fromkeys(out))


def _servers(p: Paths) -> list[str]:
    """The MCP servers that name a file by its whole path which is not on this computer: `name (file, file)`."""
    from .sync import load_registry
    try:
        servers = load_registry(p)["servers"].items()
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    out = []
    for name, s in servers:
        words = [s.get("command"), *(s.get("args") if isinstance(s.get("args"), list) else ())] if isinstance(s, dict) else ()
        paths = [x for w in words if isinstance(w, str) and (x := _path_in(os.path.expandvars(w), full=True)) and not there(x)]
        if paths:
            out.append(f"{name} ({', '.join(dict.fromkeys(paths))})")
    return out


def left_for_you(p: Paths, got: dict, logged_out: dict[str, str]) -> list[str]:
    """The lines after a restore. got: what backup.restore said; logged_out: {agent: how to log in}."""
    from .settings import SETTINGS
    lang = current(p)

    def line(key: str, **params) -> str:
        return say("back_" + key, lang=lang, **params)

    def said(value, nothing: str = "unset") -> str:
        return line(nothing) if value is None else plain(json.dumps(value, ensure_ascii=False, default=str))

    links = [plain(x["name"]) for x in got["fill_in"] if x["why"] == "link"]
    todo = [line("not_in", why=line("why_" + x["why"]) if x["why"] in WHY else plain(str(x["why"])), name=plain(x["name"]))
            for x in got["fill_in"] if x["why"] != "link"]
    if links:
        todo.append(line("links", names=", ".join(links)))
    roots = projects.get("roots") if isinstance(projects := load_config(p).get("projects"), dict) else None
    todo += [line("root", folder=plain(r)) for r in (roots if isinstance(roots, list) else ()) if isinstance(r, str) and not there(r)]
    todo += [line("login", agent=a, how=how) for a, how in logged_out.items()]
    todo += [line("held", change=line("set_it" if key in SETTINGS else "by_hand", setting=key), setting=plain(key), was=said(was))
             for key, was in got["yes_not_taken"]]
    for key, v, was in got["came"]:
        if key in SETTINGS:
            todo.append(line("came_set", before=line("no_file" if got["unread"] else "not_set_here"), shipped=said(was, "none"),
                             setting=plain(key), now=said(v)))
        else:
            before = line("was_unset" if was is None else "was_here", was=said(was)) + (line("as_far") if got["unread"] else "")
            todo.append(line("came", before=before, setting=plain(key), now=said(v)))
    todo += [line("unread", file=f, aside=got["aside"]) for f in got["unread"]]
    todo += [line("elsewhere", setting=key, was=said(was)) for key, was in got["elsewhere"]]
    todo.append(line("grants"))
    if p.snapshot_external and not p.memory_index.exists():
        todo.append(line("rules", file=plain(str(p.memory_index))))
    if servers := _servers(p):
        todo.append(line("servers", file=plain(p.layout["mcp"]), names=plain("; ".join(servers))))
    if (command := p.layout["external_sync"]) and (files := missing(command, p.hub)):
        todo.append(line("command", files=plain(", ".join(files)), hub=str(p.hub), command=plain(command)))
    return [*todo, line("sync")]
