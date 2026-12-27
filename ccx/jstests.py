"""Which files a JavaScript test runner takes for tests, as far as its settings and the command say it in so many words: enough to
tell that a test which was given another name is perhaps not run any more (coverage.edited_here). Reads text and runs nothing, so
a pattern that the settings work out is not known: then every other name is one by which the test may be lost."""
from __future__ import annotations

import json
import re
import shlex
from collections.abc import Callable, Iterator
from pathlib import Path

from .testrules import js_settings

PACKAGES = {"npm", "pnpm", "yarn", "bun"}
RUNNERS = {"jest", "vitest", "mocha", "playwright", "cypress", "karma", "ava", "jasmine", "react-scripts", "node"}
IN = {"--prefix", "-C", "--cwd", "--dir"}             # of a package manager: the folder with the package.json
KEYS = re.compile(r"""\b(testMatch|testRegex|specPattern|include|spec|testPathIgnorePatterns|testIgnore|excludeSpecPattern|exclude|ignore)["']?\s*:[ \t]*""")
ELSE = re.compile(r"""(?:coverage|optimizeDeps)["']?\s*:\s*\{[^{}]*$""")         # an `include` in here picks no tests
TOKEN = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`|/(?![/*])(?:[^/\\\n]|\\.)+/[a-z]*|[\[\](){},;]|[\w$.]+""")
NOT = re.compile(r"(?i)ignore|exclude|invert")
SAID = re.compile(r"^(?:e2e\.|component\.|test\.)?(testMatch|testRegex|specPattern|include|spec)=(.+)")       # one setting, given in the command

Pattern = tuple[str, str]                             # ("glob", "regex" or "word", the text)


def _glob(p: str) -> str:
    """A glob as these runners read one (`**/?(*.)+(spec|test).[jt]s?(x)`), as a regular expression."""
    out, ends, i = "", [], 0
    p = re.sub(r"^(?:<rootDir>/|\./|/)+", "", p)
    while i < len(p):
        c, step = p[i], 1
        if p.startswith("**/", i):
            out, step = out + "(?:.*/)?", 3
        elif p.startswith("**", i):
            out, step = out + ".*", 2
        elif c in "?*+@!" and p[i + 1:i + 2] == "(":
            out, step = out + ("(?!(?:" if c == "!" else "(?:"), 2
            ends.append((")", {"!": "))[^/]*", "@": ")"}.get(c, ")" + c)))
        elif c == "{":
            out += "(?:"
            ends.append(("}", ")"))
        elif ends and c == ends[-1][0]:
            out += ends.pop()[1]
        elif ends and c == (",|"[ends[-1][0] == ")"]):
            out += "|"
        elif c == "[" and (end := p.find("]", i + 2)) > 0:
            out, step = out + "[" + p[i + 1:end].replace("\\", "").replace("!", "^", p[i + 1] == "!") + "]", end + 1 - i
        else:
            out += {"*": "[^/]*", "?": "[^/]"}.get(c) or re.escape(c)
        i += step
    return rf"(?:^|/){out}$"


def _slow(kind: str, p: str) -> bool:
    """A repeat of a repeat, as in `(a+)+`: such an expression may take for ever, so it is not tried."""
    text, open_, was = re.sub(r"\\.|\[[^\]]*\]", "x", _glob(p) if kind == "glob" else p), [False], False
    for i, c in enumerate(text):
        if c == "(":
            open_.append(False)
        elif c == ")":
            was = len(open_) > 1 and open_.pop()
            open_[-1] = open_[-1] or was
            if was and text[i + 1:i + 2] in ("*", "+", "{"):
                return True
        elif c in "*+{":
            open_[-1] = True
    return False


def _hits(patterns: list[Pattern], path: str) -> bool:
    for kind, p in patterns:
        try:
            if p.lower() in path.lower() if kind == "word" else not _slow(kind, p) and re.search(_glob(p) if kind == "glob" else p.replace("<rootDir>/", ""), path, re.I):
                return True
        except re.error:
            continue
    return False


def _values(text: str, at: int, plain: bool) -> list[Pattern] | None:
    """The patterns in the value that begins here: a string, a regular expression, a list of them. None: it is worked out."""
    out, depth = [], 0
    if plain:                                         # YAML: the rest of the line, or a list below it
        first, _, below = text[at:].partition("\n")
        rows = [first] if first.strip() else [x[1] for ln in below.split("\n") if (x := re.match(r"\s*-\s+(.*)", ln))]
        return [("glob", r.strip().strip("[]\"'")) for r in rows] or None
    for m in TOKEN.finditer(text, at):
        t = m[0]
        if t in "[(":
            depth += 1
        elif t in "])" and depth:
            depth -= 1
        elif t[0] in "\"'`" and "${" not in t:
            out.append(("glob", re.sub(r"\\(.)", r"\1", t[1:-1])))
        elif t[0] == "/":
            out.append(("regex", t[1:t.rindex("/")]))
        elif t != ",":
            return None
        if not depth:
            break
    return out or None


def _settings(folders: list[Path], more: list[Path]) -> Iterator[tuple[str, list[Pattern] | None, bool]]:
    """(key, its patterns, is it sure to be about tests) of each settings file in these folders, and of the files `more`."""
    files = list(more)
    for d in folders:
        try:
            files += [x for x in d.iterdir() if js_settings(x.name)]
        except OSError:
            continue
    for f in dict.fromkeys(files):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in KEYS.finditer(text):
            if m[1] in ("include", "exclude", "ignore", "spec") and ELSE.search(text, 0, m.start()):
                continue
            got = _values(text, m.end(), f.suffix in (".yml", ".yaml"))
            if m[1] in ("testRegex", "testPathIgnorePatterns"):
                got = got and [("regex", p) for _, p in got]
            if got and any(_slow(*x) for x in got):
                got = None
            yield m[1], got, m[1] in ("testMatch", "testRegex", "specPattern") or f.name.startswith(("vitest.", ".mocharc"))


def _scripts(folder: Path, top: Path) -> dict:
    for d in (folder, *folder.parents):
        try:
            found = json.loads((d / "package.json").read_text(encoding="utf-8-sig")).get("scripts")
            return found if isinstance(found, dict) else {}
        except (OSError, ValueError, AttributeError, RecursionError):
            if d == top:
                break
    return {}


def _runs(cmd: str, parts: Callable[[str], list[list[str]]], folder: Path, top: Path, left: int = 4) -> Iterator[tuple[Path, list[str]]]:
    """(the folder, the runner and its arguments) of each run of a test runner in this command, also by a script of package.json."""
    for toks in parts(cmd):
        if toks[0] == "cd" and len(toks) == 2:
            folder = folder / toks[1]
            continue
        at = next((i for i, t in enumerate(toks) if t.rsplit("/", 1)[-1].lower().removesuffix(".cmd") in RUNNERS | PACKAGES), None)
        if at is None:
            continue
        if toks[at].rsplit("/", 1)[-1].lower().removesuffix(".cmd") not in PACKAGES:
            yield folder, toks[at:]
            continue
        if toks[at:][:2] == ["bun", "test"]:                      # its own runner, whatever the scripts are
            yield folder, toks[at:]
            continue
        rest, here = toks[at + 1:], folder
        while rest and (rest[0].startswith("-") or rest[0] in ("run", "run-script")):
            opt = rest.pop(0)
            if opt in IN and rest:
                here = folder / rest.pop(0)
        if not rest:
            continue
        said = _scripts(here, top).get({"t": "test", "tst": "test"}.get(rest[0], rest[0]))
        if isinstance(said, str) and left:            # what follows the script's name goes to the last command in it
            for where, words in _runs(said, parts, here, top, left - 1):
                yield where, [*words, *rest[1:]]
        elif not isinstance(said, str):               # `yarn jest api`
            yield from _runs(shlex.join(rest), parts, here, top, left - 1) if left and rest[0] not in PACKAGES else ()


def _told(words: list[str]) -> tuple[list[tuple[str, bool]], list[str]]:
    """([(a word that may pick files, does it leave them out)], the settings files) of the arguments of a runner."""
    out, configs, opt = [], [], ""
    runner = words[0].rsplit("/", 1)[-1].lower()
    rest = [w for w in words[1:] if w != "--"]
    if rest and rest[0] in ("run", "watch", "test", "e2e", "start") and not runner.startswith(("jest", "mocha")):
        rest = rest[1:]
    for w in rest:
        name, eq, value = w.partition("=") if w.startswith("-") else (opt, "=", w)
        if eq and name in ("-c", "--config", "--config-file"):
            said = [m[2] for x in value.split(",") if (m := SAID.match(x))]
            out += [(x, False) for x in said]
            configs += [] if said else [value]
        elif eq and value and not value.isdigit():               # `--maxWorkers 2` picks no file
            out.append((value, bool(NOT.search(name))))
        opt = name if w.startswith("-") and not eq else opt if NOT.search(opt) else ""      # one that leaves out may be given several
    return out, configs


def lost(old: str, new: str, cmd: str, parts: Callable[[str], list[list[str]]], cwd: Path, repo: Path, called: bool) -> bool:
    """Is a test that was `old` (from the top of the repository) perhaps not run any more now that it is `new`? `called`: its old
    name is one of a test by itself; else it was one only if the settings or a pattern of the command say so."""
    keep, drop, configs = [], [], []                   # each a list of patterns that count together
    for folder, words in _runs(cmd, parts, cwd, repo):
        told, files = _told(words)
        configs += [folder / f for f in files]
        for w, out in told:
            # `parts` made each backslash a slash; a runner may read a word as a part of the name, a glob or a regular expression
            kinds = [("glob", w)] if re.search(r"[*?{\[]", w) else [("word", w)] if called or out else []
            kinds += [("regex", w.replace("/.", r"\."))] if re.search(r"/\.|[$^|]|\.[*+]", w) else []
            (drop if out else keep).extend([k] for k in kinds)
    above = [(repo / old).parent, *(repo / old).parent.parents]
    unknown = False
    for key, got, sure in _settings(above[:above.index(repo) + 1] if repo in above else above[:1], configs):
        if got is None:
            unknown = unknown or sure and not NOT.search(key)
        else:
            (drop if NOT.search(key) else keep).append(got)
    picked = [x for x in keep if _hits(x, old)]
    return (called and unknown or any(not _hits(x, new) for x in picked)
            or bool(called or picked) and any(_hits(x, new) and not _hits(x, old) for x in drop))
