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
FULL = re.compile(r"~|[\\/]|[a-z]:[\\/]", re.I)       # of either system: the pack may be from the other one
QUOTED = r"\"[^\"]*\"|'[^']*'"
WORD = re.compile(rf"(?:{QUOTED}|[^\s\"'&|;<>()])+")
SHELL = re.compile(r"(?:.*[\\/])?(?:(?:ba|z|da|k)?sh|cmd|powershell|pwsh)(?:\.exe)?", re.I)
RUNS_CODE = re.compile(r"(?:.*[\\/])?(?:python|py|node|perl|ruby|php)[\d.]*w?(?:\.exe)?", re.I)
ITS_COMMAND = re.compile(r"-\w{0,3}c|-command|/[ck]", re.I)              # after a shell: the next word is a command
HOME_OF = re.compile(r"((?:--?[\w-]+=)?)(\$\w+|\$\{\w+\}|%\w+%)(?=[\\/])")
WHY = ("key", "big", "link", "twice", "unread", "outside")                # of backup.WHY


def plain(text: str) -> str:
    """Of a pack, for the terminal: no control characters."""
    return "".join(c if c.isprintable() else "?" for c in text)


def there(name: str, at: Path = Path()) -> bool:
    try:
        return (at / Path(name).expanduser()).exists()
    except (OSError, ValueError, RuntimeError):         # closed to this user, no path here, or the home of somebody unknown
        return False


def _found(name: str, at: Path = Path()) -> bool:
    """`there`, also for a program written without its `.exe`, as Windows starts it."""
    exts = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if os.name == "nt" else ()
    return any(there(name + x, at) for x in ("", *exts))


def _path_in(bare: str, full: bool = False) -> tuple[str, str] | None:
    """(the path that a word of a command names, how the list says it), or None. Of `--config=x.toml` it is the part
    behind the sign. Of the variables only the one a path begins with is filled in, and never shown so."""
    word = HOME_OF.sub(lambda m: m[1] + os.path.expandvars(m[2]), bare, count=1) if HOME_OF.match(bare) else bare
    word = word if FULL.match(word) else word.rpartition("=")[2]
    if (not word.strip("\\/") or word.startswith(("-", "@")) or re.search(r"[$%*?`]", word) or re.match(r"\w{2,}:", bare) or re.match(r"\w{2,}:", word)
            or word.replace("\\", "/").startswith("//")                 # on another computer: nobody is asked over the network
            or re.fullmatch(r"/\w+(?::\w+)?", word) and not there(word)):       # `/c` of cmd
        return None
    if not (FULL.match(word) or not full and (re.search(r"[\\/]", word) or SCRIPT.search(word))):
        return None
    return word, bare if "$" in bare or "%" in bare else word


def missing(command: str, at: Path | None) -> list[str]:
    """The files that the shell command, started in `at`, names and that are not there. What it writes to is not one.
    Where the command goes to a folder that is not known here (at: None), only whole paths are looked at."""
    out, before, shell = [], "", ""
    command = re.sub(r"""(\s/[ck]\s+)"(".*)"\s*$""", r"\1\2", command, flags=re.I)         # cmd /c ""a b.bat" c"
    for raw in WORD.findall(re.sub(rf"\d?>>?\s*(?:{QUOTED}|[^\s&|;]+)", " ", command)):
        bare = re.sub(QUOTED, lambda m: m[0][1:-1], raw)
        path = _path_in(bare)
        if ITS_COMMAND.fullmatch(before) and not (before in ("/c", "/k") and path and _one_path(path[0], at)):
            out += missing(bare, at) if shell else []           # the text after `python -c` is no command
        elif before in ("cd", "pushd"):
            if bare.lower() == "/d":
                continue
            path = _path_in(bare.rstrip("\\/") + "/")
            if path and at and not there(path[0], at):
                out.append(bare)
            at = at / Path(path[0]).expanduser() if path and at and there(path[0], at) else None
        elif before != "-m" and path and (at or FULL.match(path[0])) and not _found(path[0], at or Path()) and (
                re.search(r"[\\/]", path[0]) or not which(path[0])):
            out.append(path[1])
        shell = bare if SHELL.fullmatch(bare) else "" if RUNS_CODE.fullmatch(bare) else shell
        before = bare.lower()
    return list(dict.fromkeys(out))


def _one_path(text: str, at: Path | None) -> bool:
    """Is the text after `cmd /c` one path with spaces in it, not a program and what it is given?"""
    return bool(FULL.match(text) and SCRIPT.search(text)) and (_found(text) or not _found(text.split()[0]))


def _servers(p: Paths) -> list[str]:
    """The MCP servers that name a file by its whole path which is not on this computer: `name (file, file)`."""
    from .sync import load_registry
    try:
        servers = load_registry(p)["servers"].items()
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    out = []
    for name, s in servers:
        words = [s.get("command"), *(s.get("args") if isinstance(s.get("args"), list) else ())] if isinstance(s, dict) else [""]
        words = [w for w in words if isinstance(w, str)] or [""]
        if re.search(r"(?:^|[\\/])(?:docker|podman)(?:\.exe)?$", words[0]):
            words = words[:1]                                   # paths inside the container are among the others
        paths = []
        for before, w in zip(["", *words], words):
            if SHELL.fullmatch(words[0]) and ITS_COMMAND.fullmatch(before):
                paths += missing(f'{words[0]} {before} "{w}"' if before in ("/c", "/C") and '"' not in w else w, None)
            elif (x := _path_in(w, full=True)) and not _found(x[0]):
                paths.append(x[1])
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

    skills = tuple(Path(x).as_posix() + "/" for x in (p.layout["skills"], dict(got["elsewhere"]).get("layout.skills")) if x)
    links = [x["name"] for x in got["fill_in"] if x["why"] == "link" and x["name"].startswith(skills)]
    todo = [line("not_in", why=line("why_" + x["why"]) if x["why"] in WHY else plain(str(x["why"])), name=plain(x["name"]))
            for x in got["fill_in"] if x["name"] not in links]
    if links:
        todo.append(line("links", names=plain(", ".join(links))))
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
    if p.snapshot_external and not there(str(p.memory_index)) and "layout.snapshot" not in dict(got["elsewhere"]):
        todo.append(line("rules", file=plain(str(p.memory_index))))
    if servers := _servers(p):
        todo.append(line("servers", file=plain(p.layout["mcp"]), names=plain("; ".join(servers))))
    if isinstance(command := p.layout["external_sync"], str) and (files := missing(command, p.hub)):
        todo.append(line("command", files=plain(", ".join(files)), hub=str(p.hub), command=plain(command)))
    return [*todo, line("sync")]
