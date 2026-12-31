"""What a run changed since its undo snapshot: the changed names and the diff text, and which names are test files
(what the diff does to the tests: testrules.py). Reads only. The review, the checks' coverage and the name check all
go by this one answer."""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

from .gitpaths import _known, _readable, unquoted, z_names
from .keyfiles import is_key
from .runners import git_exe, real_objects, without_launcher_vars
from .untracked import behind_link, blobs, left_as_it_was, untracked_changed

UNTRACKED_READ_CHARS = 4000     # changes() puts at most this much of a new untracked file into the diff
CODE_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".rb", ".php",
                 ".cs", ".c", ".cc", ".cpp", ".h", ".hpp", ".swift", ".scala")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


# Stands for the old text of a file git did not track before the run. In a source file it is a removed line that names
# an assert, so that an existing test counts as edited and as the sub-agent's own yardstick (testrules,
# coverage.rewritten_tests); in any other (a cache, a log under tests/) a note, which counts as no change to a test.
OLD_TEXT_UNKNOWN = ("(ccx: git did not track this file before the run, so its old text, any assert in it included, is "
                    "not known; lines marked + are the whole file as it is now)")


# Said of a file git did not track before the run, which the run has `git add`ed or committed as it was.
ONLY_ADDED = "\\ ccx: git did not track this file before the run, which only added it to git and left its text as it was\n"


# Stands for the text of a file that looks like it holds a key (keyfiles.py): a diff goes to another company's model.
KEY_FILE = ("ccx: going by its name, or the one it had, it may hold a key or a password, so only that it changed is said "
            "here, not how. Do not open it; say so if the person should look at it")
NOT_GIVEN = ", so its text is not given here"
_NEW_NAME = re.compile(r"^(?:rename|copy) to (.*)$", re.M)              # in the header of a file in git's diff
_KEY_LINES = re.compile(r"[-\\] ?" + re.escape(KEY_FILE) + r" \((\d+) lines changed\)$")


Pair = tuple[str | None, str | None]        # (name before, name now) of a changed file; None on the side where it is not there
_EMPTY = {"e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",                             # what git calls a file without text, by SHA-1
          "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813"}     # and by SHA-256
RAW = ("--raw", "--no-abbrev", "--no-relative")         # of `git diff -z`: what _raw reads


def _raw(said: bytes) -> dict[Pair, tuple[str, str]]:
    """{names: git's ids of the text before and of the text now} from what `git diff -z` with RAW printed; the id is zeros
    where git has not worked it out. A name that is not UTF-8 keeps its bytes, so that git finds the file by it; `plain`
    is how it is shown."""
    out: dict[Pair, tuple[str, str]] = {}
    parts = iter(said.decode("utf-8", "surrogateescape").split("\0"))
    for about in parts:
        if about.startswith(":"):
            _, _, was, now, how = about.split(" ")
            old = new = next(parts, "")
            if how[0] in "RC":
                new = next(parts, "")
            out[None if how[0] == "A" else old, None if how[0] == "D" else new] = was, now
    return out


def plain(name: str) -> str:
    """A name that kept its bytes so that git finds the file by it, as it is shown."""
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _key_files(files: dict[Pair, tuple[str, str]], held: Iterable[str] = ()) -> tuple[list[Pair], set[str]]:
    """(those of `files` that look like they hold a key, the ids of what such files held). A renamed one counts when
    either name does. So does what is now in a folder of such a file's name (git leaves both out together: left_out), and
    a file under any name with the very text that such a file had; `held`: more ids of such texts."""
    folders = tuple(f"{n}/" for pair in files for n in pair if n and is_key(n))
    keys = [pair for pair in files if any(n and (is_key(n) or n.startswith(folders)) for n in pair)]
    ids = {*held, *(files[pair][0] for pair in keys if pair[0] and is_key(pair[0]))} - _EMPTY
    return keys + [pair for pair in files if files[pair][1] in ids and pair not in keys], ids


def key_files(cwd: Path, before: str, after: str, snap: dict | None = None) -> list[Pair] | None:
    """The names of the files that look like they hold a key and differ between two trees; None: git could not say.
    `snap`: the undo snapshot, when what git did not track at the start is not in `before`."""
    said = _said(cwd, "diff", *RAW, "-M", before, after, failed=(why := []))
    held = _held(snap)
    for row in _said(cwd, "ls-tree", "-r", "--full-tree", before, failed=why).decode("utf-8", "surrogateescape").split("\0"):
        about, _, name = row.partition("\t")
        if name and is_key(name):
            held.append(about.split(" ")[2])
    return None if why else _key_files(_raw(said), held)[0]


def key_files_of(said: bytes, snap: dict | None = None) -> list[Pair]:
    """The same from what `git diff -z -M` with RAW printed, without what else `before` has."""
    return _key_files(_raw(said), _held(snap))[0]


def _held(snap: dict | None) -> list[str]:
    held = (snap or {}).get("key_blobs")
    return [x for x in held if isinstance(x, str)] if isinstance(held, list) else []


def left_out(files: list[Pair]) -> list[str]:
    """What to add to a `git diff ... --` so that it leaves the text of `files` out."""
    return [f":(top,exclude,literal){n}" for n in dict.fromkeys(n for pair in files for n in pair if n)]


def key_file_notes(files: list[Pair], lines: dict[str, int] | None = None, unknown=(), only_in_git=()) -> str:
    """What stands for `files`, before the rest of the diff: its end may be cut. One of a test that was there counts as
    an edited test (testrules.edited_tests), but not one of `unknown`, which git did not track (as _old_unknown).
    `lines`: how many lines changed, by either name (noted_lines reads it again). `only_in_git`: those the run did no more
    than add to git."""
    def side(letter: str, name: str | None) -> str:
        return f"{letter}/{plain(name)}" if name else "/dev/null"
    out = []
    for old, new in files:
        n = sum((lines or {}).get(x, 0) for x in {old, new} if x)
        mark = "-" if old and old not in unknown and is_test_file(old) else "\\ "
        out.append(f"\n--- {side('a', old)}\n+++ {side('b', new)}\n{ONLY_ADDED if new in only_in_git else ''}{mark}{KEY_FILE}{f' ({n} lines changed)' if n else ''}\n")
    return "".join(out)


def noted_lines(line: str) -> int:
    """How many changed lines this line of a diff stands for, when it is one of key_file_notes; else 0."""
    m = _KEY_LINES.match(line)
    return int(m.group(1)) if m else 0


def _old_unknown(name: str) -> str:
    return ("-" if name.lower().endswith(CODE_SUFFIXES) else "\\ ") + OLD_TEXT_UNKNOWN + "\n"


def old_text_unknown(name: str, diff: str) -> bool:
    """Whether changes() says of this file that its text before the run is not known."""
    return f"\n+++ b/{name}\n{_old_unknown(name)}" in diff


def only_added(name: str, diff: str) -> bool:
    """Whether changes() says of this file that the run only added it to git."""
    return f"\n+++ b/{name}\n{ONLY_ADDED}" in diff


def _was_there(diff: str, added: set[str], same: set[str]) -> str:
    """What git printed, in which each of `added` is a new file, though it was there before the run and git only did not
    track it (#1563): with what changes() says of one that is still not tracked. `same`: those with the text they had."""
    out = []
    for part in re.split(r"(?m)^(?=diff --git )", diff):
        top, at, hunks = part.partition("\n@@ ")
        first = top.split("\n", 1)[0].removeprefix("diff --git ")          # twice the name: the file was not there under another
        twice = first[len(first) // 2 + 1:]
        name = unquoted(twice) if _readable(twice) else twice
        name = name[2:]                                                    # without "b/", which changes() asks git for
        if name not in added:
            out.append(part)
            continue
        new = name in same
        kept = [ln for ln in top.rstrip("\n").split("\n") if not ln.startswith(("--- ", "+++ ") if new else ("--- ", "+++ ", "new file mode "))]
        out.append("\n".join(kept) + f"\n--- {'/dev/null' if new else f'a/{name}'}\n+++ b/{name}\n"
                   + (ONLY_ADDED if new else _old_unknown(name)) + (at[1:] + hunks))
    return "".join(out)


def cut_note(total: int, shown: int, unit: str = "characters") -> str:
    """The line after a text of `total` characters of which the first `shown` are given; "" when that is all of it.
    It starts with a backslash, like git's own "\\ No newline at end of file": no line of the change itself does."""
    first = f"{shown} of" if unit == "characters" else f"{shown} characters of"
    return (f"\\ ccx: only the first {first} {total} {unit} are shown here; open the file for the rest\n"
            if total > shown else "")


def _told(failed: list[str] | None, args: tuple, why: str) -> None:
    """Add why git gave nothing to `failed`: control characters in it become spaces, at most 150 characters."""
    from .printed import spaced
    if failed is not None:
        why = " ".join(spaced(why).split())[-150:] or "no answer"
        failed.append(f"git {args[2] if args[0] == '-c' else args[0]}: {why}")


def _git(cwd: Path, *args: str, attrs: str | None = None, failed: list[str] | None = None) -> str:
    """What git prints; "" on any failure, and then `failed` gets why."""
    try:
        r = subprocess.run([git_exe(cwd), *args], cwd=cwd, capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                           env=real_objects(without_launcher_vars(os.environ), attrs))
        if r.returncode == 0:
            return r.stdout
        _told(failed, args, r.stderr)
    except (OSError, subprocess.TimeoutExpired) as e:
        _told(failed, args, type(e).__name__)
    return ""


def _said(cwd: Path, *args: str, attrs: str | None = None, failed: list[str] | None) -> bytes:
    """What git prints with -z: the same 30 s limit, launcher variables and "nothing on any failure" as _git."""
    try:
        r = subprocess.run([git_exe(cwd), "-c", "core.quotepath=off", args[0], "-z", *args[1:]], cwd=cwd,
                           capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                           env=real_objects(without_launcher_vars(os.environ), attrs))
    except (OSError, subprocess.TimeoutExpired) as e:
        _told(failed, args, type(e).__name__)
        return b""
    if r.returncode != 0:
        _told(failed, args, r.stderr.decode("utf-8", "replace"))
    return r.stdout if r.returncode == 0 else b""


def diff_base(cwd: Path, snap: dict) -> str:
    """What the run's tracked changes are diffed against: the snapshot's base. With no commit at the start there is
    no HEAD to give git (#1232): the tree the snapshot kept of the tracked files, else (a record without one,
    `ccx namecheck` by hand) the empty tree, so that every tracked file counts rather than none."""
    base = snap["base"]
    if base != "HEAD" or (snap.get("head") != "HEAD" and _git(cwd, "rev-parse", "-q", "--verify", "HEAD")):
        return base
    return snap.get("start_tree") or _git(cwd, "hash-object", "-t", "tree", "--stdin").strip()


def inside(cwd: Path, failed: list[str] | None = None) -> str:
    """The run's folder, as git's names from the repository's top begin with it; "" when it is the top."""
    return _git(cwd, "rev-parse", "--show-prefix", failed=failed).rstrip("\n")


def beside(cwd: Path, snap: dict | None, failed: list[str] | None = None) -> list[str]:
    """The files outside the run's folder that git does not track and that are new or not as they were since the snapshot.
    `changes` leaves them out: another session may have made them, and what is in them goes to nobody then. `failed`: as there."""
    if not snap or not (here := inside(cwd, failed)):
        return []
    before, top = _known(snap.get("untracked")), Path(snap["repo"])
    new = z_names(_said(top, "ls-files", "--others", "--exclude-standard", "--full-name", failed=failed))
    return [n for n in dict.fromkeys([*(n for n in new if n not in before), *untracked_changed(snap)])
            if not n.startswith((here, ".ccx/"))]


def changes(cwd: Path, snap: dict | None, failed: list[str] | None = None, *,
            names_only: bool = False, also: Iterable[str] = (), only: Iterable[str] | None = None) -> tuple[list[str], str]:
    """(changed paths, diff text) since the undo snapshot: tracked edits, files that are new since then, and files git
    did not track before the run that are not as they were (#1558; their old text is not known, also when git tracks
    them now: #1563). The diff goes by the .gitattributes of the snapshot. Tracked files are those of the whole repository, untracked ones only
    those in the run's folder and `also` (some of what `beside` names). What git could not give is missing from both, and `failed` gets
    why: a caller that must tell "not read" from "nothing changed" passes a list. `names_only`: no diff is made and no
    file is read for its text (a marked one still is, to see whether it changed); the text is "". `only`: nothing is said
    of other files, which somebody else changed since; a renamed one counts by either name."""
    if not snap:
        return [], ""
    only = None if only is None else {plain(n) for n in only}

    def asked(*pair: str | None) -> bool:
        return only is None or any(n and plain(n) in only for n in pair)

    base = diff_base(cwd, snap)
    # paths as git has them from the repo root (like the snapshot's untracked list), unquoted: with core.quotepath
    # on (git's default) a non-ASCII name came back as "sub/ä..." and matched no file
    # (#979, #980) names are read with -z, so none is trimmed or cut at a U+2028 / U+0085, and compared with the
    # snapshot's list by their real names: an older snapshot holds non-ASCII ones C-quoted

    q = ("-c", "core.quotepath=off")
    tracked = _raw(_said(cwd, "diff", *RAW, base, failed=(why := [])))
    if why and failed is not None:
        failed += why
    inner = {pair for pair in tracked if all(n is None or n.startswith(".ccx/") for n in pair)}
    before, repo = _known(snap.get("untracked")), Path(snap["repo"])
    added = {(o, n) for o, n in tracked if n in before and o != n}        # there before the run, and git tracks it only since
    apart = ("--no-renames",) if any(o for o, _ in added) else ()         # and calls it another file's new name
    new = [n for n in z_names(_said(cwd, "ls-files", "--others", "--exclude-standard", "--full-name", failed=failed))
           if n not in before and not n.startswith(".ccx/")]
    old, keys, moved, also = untracked_changed(snap), [], set(), set(also)
    new += sorted(also - {*new, *old})
    same = left_as_it_was(snap, {n for _, n in added}) if added and not names_only else set()
    if not names_only:
        keys, held = _key_files({pair: ids for pair, ids in tracked.items() if pair not in inner}, _held(snap))
        if held:                                   # one that was only moved, by hand: git tells it of what is in its index
            there = [n for n in dict.fromkeys([*(n for _, n in tracked), *new, *old]) if n and plain(n) == n]
            moved = {n for n, x in blobs(repo, there).items() if x in held}
            keys += [pair for pair in tracked if pair[1] in moved and pair not in keys]
    if apart:                                          # after `keys`: only the pair tells that a key's text went into the new one
        tracked = _raw(_said(cwd, "diff", *RAW, *apart, base, failed=(why := [])))
        if why and failed is not None:
            failed += why
    if added:                                          # what the notes say of them: another file was not given this one's name
        keys = [x for o, n in keys for x in ([(o, n)] if (o, n) not in added else
                                             [*([(o, None)] if (o, None) in tracked else []), (None if n in same else n, n)])]
    names = [n for o, new_ in tracked if asked(o, new_) and not (n := plain(new_ or o)).startswith(".ccx/")]

    def text_now(n: str) -> str:
        f, note = repo / n, ""
        try:
            if behind_link(repo, [n]):       # git lists files behind a Windows junction
                return f"\\ ccx: its folder is a link{NOT_GIVEN}\n"
            if f.is_symlink():                     # what git would show; never the text of a file outside
                return f"+{os.readlink(f)}\n"
            if f.exists() and not f.is_file():     # a pipe in a file's place: opening it would wait for a writer
                return f"\\ ccx: not a regular file now{NOT_GIVEN}\n"
            with open(f, encoding="utf-8", errors="replace") as h:
                body = h.read(UNTRACKED_READ_CHARS + 1)
                if len(body) > UNTRACKED_READ_CHARS:
                    size = os.fstat(h.fileno()).st_size
                    note = (cut_note(size, UNTRACKED_READ_CHARS, "bytes") if size > 1 << 20 else
                            cut_note(len(body) + len(h.read()), UNTRACKED_READ_CHARS))
        except FileNotFoundError:                  # it went away since, or its name is no UTF-8 and cannot be given to others as it is
            return f"\\ ccx: no file is found by this name{NOT_GIVEN}\n"
        except OSError:
            return f"\\ ccx: it could not be read{NOT_GIVEN}\n"
        return "".join(f"+{ln}\n" for ln in body[:UNTRACKED_READ_CHARS].splitlines()) + note

    diff, rest, lines, unsure = "", "", {}, []
    if not names_only and not why:                 # without the names nobody can say whose text to leave out
        out, here = (":(top,exclude).ccx", *left_out(keys)), inside(cwd, failed)
        since = {plain(n) for _, n in added}

        def said_of(where: list[str]) -> str:
            def ask(*more: str) -> str:
                return _git(cwd, *q, "diff", "--no-relative", "--submodule=short", "--src-prefix=a/", "--dst-prefix=b/", *more,
                            base, "--", *where, *out, attrs=base, failed=failed)
            said = ask(*apart)
            if added and not apart and any((unquoted(x) if _readable(x) else x) in since for x in _NEW_NAME.findall(said)):
                said = ask("--no-renames")         # of this part alone git makes other pairs than of all
            return _was_there(said, since, {plain(n) for n in same}) if added else said

        def some(inside: bool) -> str:
            """Of the files asked for, those in the run's folder or the others; some at a time: a command line has an end."""
            text, where, size = "", [], 0
            for pair in tracked:
                if not asked(*pair) or any(n and plain(n).startswith(here) for n in pair) != inside:
                    continue
                where += [f":(top,literal){n}" for n in pair if n]
                size += sum(len(n) + 16 for n in pair if n)
                if size > 8000:
                    text, where, size = text + said_of(where), [], 0
            return text + (said_of(where) if where else "")

        diff = said_of(["."]) if only is None else some(True)
        if here:                                   # after the run's folder: who reads only the beginning reads that
            rest = said_of([":(top)", f":(top,exclude,literal){here}"]) if only is None else some(False)
    keys = [pair for pair in keys if asked(*pair)]
    if keys:
        said = _said(cwd, "diff", "--numstat", "--no-relative", "--no-renames", base, "--",
                     *(f":(top,literal){n}" for pair in keys for n in pair if n), attrs=base, failed=failed)
        for row in said.decode("utf-8", "surrogateescape").split("\0"):
            more, less, n = (row.split("\t", 2) + ["", ""])[:3]
            if more.isdigit() and less.isdigit():
                lines[n] = int(more) + int(less)
    for n in new:
        if not asked(n):
            continue
        names.append(n)
        if names_only:
            continue
        if is_key(n) or n in moved:
            keys.append((None, n))
            lines[n] = text_now(n).count("\n")
        else:
            diff += f"\n--- /dev/null\n+++ b/{n}\n" + text_now(n)
    if old:
        # as with new files, only those in the run's folder: another one may be someone else's work, unrelated
        here = inside(cwd, unsure)
        if unsure:
            old = {}
            if failed is not None:
                failed += unsure
        for n, how in old.items():
            if (n.startswith(here) or n in also) and asked(n):
                names.append(n)
                if names_only:
                    continue
                if is_key(n) or n in moved:
                    keys.append((n, None if how == "gone" else n))
                    lines[n] = 1 if how == "gone" else text_now(n).count("\n") + 1
                else:
                    diff += (f"\n--- a/{n}\n+++ {'/dev/null' if how == 'gone' else 'b/' + n}\n" + _old_unknown(n)
                             + ("" if how == "gone" else text_now(n)))
    return names, diff if names_only else key_file_notes(keys, lines, {*old, *(n for _, n in added)}, same) + diff + rest


def _norm(f: str) -> str:
    return f.replace("\\", "/").lstrip("./").lower()


def is_test_file(f: str) -> bool:
    f = _norm(f)
    name = f.rsplit("/", 1)[-1]
    return (bool(re.search(r"(^|/)(tests?|__tests__|spec)/", f)) or name.startswith("test_")
            or bool(re.search(r"(_test|\.test|\.spec|test)\.\w+$", name)))


def _per_file(diff: str) -> dict[str, list[int]]:
    """{path: new-side line numbers added or changed} from a unified diff."""
    out: dict[str, list[int]] = {}
    cur, n = None, 0
    for ln in diff.splitlines():
        if ln.startswith("+++ "):
            cur = ln[4:].strip()
            cur = None if cur == "/dev/null" else cur[2:] if cur.startswith("b/") else cur
            n = 0
            if cur:
                out.setdefault(cur, [])
        elif (m := _HUNK.match(ln)):
            n = int(m.group(1))
        elif cur and ln.startswith("+"):
            out[cur].append(n)
            n += 1
        elif cur and ln.startswith("-") and not ln.startswith("---"):
            out[cur].append(n)            # a removed line: the code around it changed
        elif cur and not ln.startswith("\\"):
            n += 1
    return out
