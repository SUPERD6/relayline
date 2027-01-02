"""The plain git commands that would move a main branch of the project here are refused in a Claude sub-agent that may change files: a
PreToolUse hook, as readguard.py is for reading. It is told not to commit or push anyway; this is for the one that does it all the
same, and it is told why. Only a command written out is seen (`git commit`, `cd x && git merge y`): one that cannot be read, or is started by
another program, goes through. It is no wall; outside.py looks afterwards whether the branch moved.

Standard library only and no package imports: Claude Code starts this file directly with ccx's own interpreter."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import sys
from pathlib import Path

TIMEOUT_S = 10
MARKS = ";&|()\n<>"
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*\n)(?:.*?\n)??[ \t]*\2[ \t]*(?=\n|$)", re.S)
WITH_VALUE = ("-c", "--config-env", "--exec-path", "--namespace", "--super-prefix")       # git's own options before the command
# on a main branch each of these moves it; the options that only end or show something do not
MOVES = {"commit": ("--dry-run",), "merge": ("--abort", "--quit"), "cherry-pick": ("--abort", "--quit"), "revert": ("--abort", "--quit"),
         "rebase": ("--abort", "--quit", "--show-current-patch", "--edit-todo"), "am": ("--abort", "--quit", "--show-current-patch")}
WHY = ("this would change {branch}, a main branch of this project. What goes in there is for the person to decide: leave your changes "
       "uncommitted, as they are, and say in your result what should be done with them")


def _commands(text: str) -> list[list[str] | str]:
    """The simple commands in it, as words, with "(" and ")" around those of a shell of its own; [] when it cannot be split."""
    lex = shlex.shlex(HEREDOC.sub(r"\3", text.replace("\\\n", " ")), posix=True, punctuation_chars=MARKS)
    lex.whitespace, lex.commenters, lex.whitespace_split = " \t\r", "", True
    out, now, comment, to_file = [], [], False, False
    try:
        for word in lex:
            if not word.strip(MARKS) and word:
                comment = comment and "\n" not in word
                if to_file := not comment and word[-1] in "<>&" and bool({"<", ">"} & set(word)):      # the next word is a file, or a number
                    now = now[:-1] if now and now[-1].isdigit() else now
                    continue
                out.append(now)
                out += [x for x in word if x in "()"]
                now = []
            elif word.startswith("#") or comment:
                comment = True
            elif to_file:
                to_file = False
            else:
                now.append(word)
    except ValueError:
        return []
    return [x for x in (*out, now) if x]


def _repo(at: Path) -> tuple[str, str, Path] | None:
    """(the git folder its worktrees share, the branch that is checked out or "", its top folder) of the repository around `at`, read from
    its files."""
    for top in (at, *at.parents):
        own = top / ".git"
        if own.is_file():
            own = top / own.read_text(encoding="utf-8", errors="surrogateescape").partition("gitdir:")[2].strip()
        if (own / "HEAD").is_file():
            link = own / "commondir"
            common = own / link.read_text(encoding="utf-8", errors="surrogateescape").strip() if link.is_file() else own
            head = (own / "HEAD").read_text(encoding="utf-8", errors="surrogateescape").strip()
            return os.path.realpath(common), head.removeprefix("ref: refs/heads/") if head.startswith("ref: refs/heads/") else "", top
    return None


def _begun(args: list[str], short: str, *long: str) -> str | None:
    """The branch that `git checkout -b` or `git switch -c` begins."""
    for x, then in zip(args, [*args[1:], None]):
        if m := re.fullmatch(rf"-[A-Za-z]*?[{short}](.*)", x, re.S):
            return m[1] or then
        if x.partition("=")[0] in long:
            return x.partition("=")[2] or then
    return None


def _named(sub: str, args: list[str]) -> list[str]:
    """The branches the command itself names as the ones it moves."""
    if sub == "update-ref" and "-m" in args[:-1]:
        args = [x for i, x in enumerate(args) if "-m" not in args[max(i - 1, 0):i + 1]]
    plain = [x for x in args if not x.startswith("-")]
    short = "".join(x[1:] for x in args if re.fullmatch(r"-[A-Za-z]+", x))
    if sub == "branch":
        if set(short) & set("dDmM") or {"--delete", "--move"} & set(args):
            return plain if len(plain) != 1 or set(short) & set("dD") or "--delete" in args else [*plain, "HEAD"]       # one name: for this branch
        return plain[:1] if "f" in short or "--force" in args else plain[-1:] if "C" in short else []
    if sub == "update-ref":
        return [plain[0]] if plain else []
    if sub in ("checkout", "switch"):
        return [name] if (name := _begun(args, "BC", "--force-create")) else []
    if sub == "fetch" or sub == "push" and plain[:1] == ["."]:
        return [x.rpartition(":")[2] for x in plain[1:] if sub == "push" or ":" in x]
    return []


def _resets(args: list[str], at: Path) -> bool:
    """Does `git reset` move the branch, and not only what is staged?"""
    to = next((x for x in args if not x.startswith("-") or x == "--"), "--")
    return to not in ("--", "HEAD", "@") and not (at / to).exists()


def _pulls(args: list[str], on: str) -> bool:
    """Does `git pull` bring in another branch than the one of this name?"""
    plain = [x for x in args if not x.startswith("-")]
    return any(x.lstrip("+").partition(":")[0].removeprefix("refs/heads/") != on for x in plain[1:]) or plain[:1] == ["."]


def _is_branch(repo: str, name: str) -> bool:
    packed = Path(repo, "packed-refs")
    return Path(repo, "refs", "heads", name).is_file() or packed.is_file() and \
        f" refs/heads/{name}" in packed.read_text(encoding="utf-8", errors="surrogateescape").splitlines()


def _after(args: list[str], on: str, repo: str, at: Path) -> str:
    """The branch that is checked out after this `git checkout` or `git switch`; "": none, or it cannot be told."""
    if name := _begun(args, "bBcC", "--create", "--force-create", "--orphan"):
        return name
    plain = [x for x in args if not x.startswith("-") or x == "-"]
    if "--" in args or len(plain) > 1 or not plain and not {"-d", "--detach"} & set(args):
        return on                               # files
    if {"-d", "--detach"} & set(args) or plain == ["-"]:
        return ""
    if _is_branch(repo, plain[0]):
        return plain[0]
    return on if (at / plain[0]).exists() else ""


def _into(at: Path | None, to: str) -> Path | None:
    """The folder after `cd to`; None when it cannot be told, or is not there yet."""
    if at is None or "$" in to or "`" in to:
        return None
    if os.name == "nt" and (m := re.match(r"/([A-Za-z])(/.*|$)", to)):       # as Git Bash writes it
        to = f"{m[1]}:{m[2] or '/'}"
    at = at / os.path.expanduser(to)
    return at if at.is_dir() else None


def refuses(text: str, at: Path, repos: list[str], mains: list[str]) -> str | None:
    """Why `text`, given in the folder `at`, is not run; None: nothing in it that can be seen moves a main branch of `repos`."""
    here: Path | None = at
    outer: list[Path | None] = []
    now_on: dict[Path, str] = {}                    # what an earlier command in it checked out there
    for words in _commands(text):
        if words == "(":
            outer.append(here)
            continue
        if words == ")":
            here = outer.pop() if outer else here
            continue
        while words and (re.fullmatch(r"\w+=.*", words[0], re.S) or words[0] in ("command", "env", "time", "sudo", "then", "do", "else", "{", "!", "if")):
            words = words[1:]
        if not words:
            continue
        if words[0] in ("cd", "pushd", "Set-Location"):
            to = next((x for x in words[1:] if not x.startswith("-")), None)
            here = _into(here, to) if to else None
            continue
        if re.split(r"[\\/]", words[0])[-1].lower() not in ("git", "git.exe"):
            continue
        place, rest = here, words[1:]
        while rest and rest[0].startswith("-"):
            if rest[0] == "-C" and rest[1:]:
                place, rest = _into(place, rest[1]), rest[2:]
            elif rest[0].startswith(("--git-dir", "--work-tree")):
                place, rest = None, []
            else:
                rest = rest[2 if rest[0] in WITH_VALUE else 1:]
        if rest and rest[0] in ("init", "clone"):                   # a repository that is not there yet
            here = None
        if not rest or not place or not (found := _repo(Path(os.path.realpath(place)))) or found[0] not in repos:
            continue
        sub, args, on = rest[0], rest[1:], now_on.get(found[2], found[1])
        told = [x.removeprefix("refs/heads/") for x in _named(sub, args)]
        if sub in MOVES and not set(MOVES[sub]) & set(args) or sub == "reset" and _resets(args, place) or \
                sub == "pull" and _pulls(args, on) or "HEAD" in told:
            told.append(on)
        for branch in told:
            if any(fnmatch.fnmatchcase(branch, x) for x in mains):
                return WHY.format(branch=branch)
        if sub in ("checkout", "switch"):
            now_on[found[2]] = _after(args, on, found[0], place)
    return None


def hook_settings(repos: list[Path], mains: list[str]) -> dict:
    """The `hooks` block for a Claude sub-agent's --settings. A hook that fails lets the command through."""
    args = ["-I", str(Path(__file__).resolve()), json.dumps({"repos": [os.path.realpath(x) for x in repos], "mains": mains})]
    return {"PreToolUse": [{"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": sys.executable, "args": args, "timeout": TIMEOUT_S}]}]}


def main(argv: list[str]) -> int:
    """The tool call as JSON on stdin; exit 2 with the reason on stderr refuses it."""
    try:
        of, call = json.loads(argv[0]), json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        said = call["tool_input"]["command"]
        why = refuses(said.replace("\\", "/") if call.get("tool_name") == "PowerShell" else said, Path(call.get("cwd") or os.getcwd()), of["repos"], of["mains"])
    except Exception:  # noqa: BLE001 — what cannot be read is judged by the permission rules alone
        return 0
    if why:
        sys.stderr.write(f"ccx refused this command: {why}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
