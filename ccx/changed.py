"""What a run changed since its undo snapshot: the changed names and the diff text, and what the diff says about test
files. Reads only. The review, the checks' coverage and the name check all go by this one answer."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .gitpaths import _known, z_names
from .runners import exe_path, real_objects, without_launcher_vars
from .untracked import _behind_link, untracked_changed

UNTRACKED_READ_CHARS = 4000     # changes() puts at most this much of a new untracked file into the diff
CODE_SUFFIXES = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".rb", ".php",
                 ".cs", ".c", ".cc", ".cpp", ".h", ".hpp", ".swift", ".scala")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


# Stands for the old text of a file git did not track before the run. In a source file it is a removed line that names
# an assert, so that an existing test counts as edited and as the sub-agent's own yardstick (edited_tests,
# coverage.rewritten_tests); in any other (a cache, a log under tests/) a note, which counts as no change to a test.
OLD_TEXT_UNKNOWN = ("(ccx: git did not track this file before the run, so its old text, any assert in it included, is "
                    "not known; lines marked + are the whole file as it is now)")


def _old_unknown(name: str) -> str:
    return ("-" if name.lower().endswith(CODE_SUFFIXES) else "\\ ") + OLD_TEXT_UNKNOWN + "\n"


def old_text_unknown(name: str, diff: str) -> bool:
    """Whether changes() says of this file that its text before the run is not known."""
    return f"\n+++ b/{name}\n{_old_unknown(name)}" in diff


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
        r = subprocess.run([exe_path("git"), *args], cwd=cwd, capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                           env=real_objects(without_launcher_vars(os.environ), attrs))
        if r.returncode == 0:
            return r.stdout
        _told(failed, args, r.stderr)
    except (OSError, subprocess.TimeoutExpired) as e:
        _told(failed, args, type(e).__name__)
    return ""


def diff_base(cwd: Path, snap: dict) -> str:
    """What the run's tracked changes are diffed against: the snapshot's base. With no commit at the start there is
    no HEAD to give git (#1232): the tree the snapshot kept of the tracked files, else (a record without one,
    `ccx namecheck` by hand) the empty tree, so that every tracked file counts rather than none."""
    base = snap["base"]
    if base != "HEAD" or (snap.get("head") != "HEAD" and _git(cwd, "rev-parse", "-q", "--verify", "HEAD")):
        return base
    return snap.get("start_tree") or _git(cwd, "hash-object", "-t", "tree", "--stdin").strip()


def changes(cwd: Path, snap: dict | None, failed: list[str] | None = None, *,
            names_only: bool = False) -> tuple[list[str], str]:
    """(changed paths, diff text) since the undo snapshot: tracked edits, files that are new since then, and files git
    did not track before the run that are not as they were (#1558; their old text is not known). The
    diff goes by the .gitattributes of the snapshot. What git could not give is missing from both, and `failed` gets
    why: a caller that must tell "not read" from "nothing changed" passes a list. `names_only`: no diff is made and no
    file is read for its text (a marked one still is, to see whether it changed); the text is ""."""
    if not snap:
        return [], ""
    base = diff_base(cwd, snap)
    # paths as git has them from the repo root (like the snapshot's untracked list), unquoted: with core.quotepath
    # on (git's default) a non-ASCII name came back as "sub/ä..." and matched no file
    # (#979, #980) names are read with -z, so none is trimmed or cut at a U+2028 / U+0085, and compared with the
    # snapshot's list by their real names: an older snapshot holds non-ASCII ones C-quoted

    def listed(*args: str, failed: list[str] | None) -> list[str]:
        """Names git lists with -z: the same 30 s limit, launcher variables and "no names on any failure" as _git."""
        try:
            r = subprocess.run([exe_path("git"), "-c", "core.quotepath=off", args[0], "-z", *args[1:]], cwd=cwd,
                               capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                               env=real_objects(without_launcher_vars(os.environ)))
        except (OSError, subprocess.TimeoutExpired) as e:
            _told(failed, args, type(e).__name__)
            return []
        if r.returncode != 0:
            _told(failed, args, r.stderr.decode("utf-8", "replace"))
        return z_names(r.stdout) if r.returncode == 0 else []

    q = ("-c", "core.quotepath=off")
    names = [n for n in listed("diff", "--name-only", base, failed=failed) if not n.startswith(".ccx/")]
    diff = "" if names_only else _git(cwd, *q, "diff", base, "--", ".", ":(exclude).ccx", attrs=base, failed=failed)
    before = _known(snap.get("untracked"))

    def text_now(n: str) -> str:
        f, note = Path(snap["repo"]) / n, ""
        try:
            if _behind_link(Path(snap["repo"]), [n]):       # git lists files behind a Windows junction
                return "\\ ccx: its folder is a link, so its text is not given here\n"
            if f.is_symlink():                     # what git would show; never the text of a file outside
                return f"+{os.readlink(f)}\n"
            if f.exists() and not f.is_file():     # a pipe in a file's place: opening it would wait for a writer
                return "\\ ccx: not a regular file now, so its text is not given here\n"
            with open(f, encoding="utf-8", errors="replace") as h:
                body = h.read(UNTRACKED_READ_CHARS + 1)
                if len(body) > UNTRACKED_READ_CHARS:
                    size = os.fstat(h.fileno()).st_size
                    note = (cut_note(size, UNTRACKED_READ_CHARS, "bytes") if size > 1 << 20 else
                            cut_note(len(body) + len(h.read()), UNTRACKED_READ_CHARS))
        except OSError:
            body = ""
        return "".join(f"+{ln}\n" for ln in body[:UNTRACKED_READ_CHARS].splitlines()) + note

    for n in listed("ls-files", "--others", "--exclude-standard", "--full-name", failed=failed):
        if n not in before and not n.startswith(".ccx/"):
            names.append(n)
            if not names_only:
                diff += f"\n--- /dev/null\n+++ b/{n}\n" + text_now(n)
    if old := untracked_changed(snap):
        # as with new files, only those in the run's folder: another one may be someone else's work, unrelated
        inside = _git(cwd, "rev-parse", "--show-prefix", failed=(unsure := [])).rstrip("\n")
        if unsure:
            old = {}
            if failed is not None:
                failed += unsure
        for n, how in old.items():
            if n.startswith(inside):
                names.append(n)
                if not names_only:
                    diff += (f"\n--- a/{n}\n+++ {'/dev/null' if how == 'gone' else 'b/' + n}\n" + _old_unknown(n)
                             + ("" if how == "gone" else text_now(n)))
    return names, diff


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


def edited_tests(diff: str) -> list[str]:
    """Test files that existed before the run and lost or changed lines (a diff line starting with `-`), deleted
    ones included; new test files and pure additions to old ones are fine. Round 5: a builder rewrote an existing
    regression test's assertion to fit its misreading of the task, and the passing check then proved nothing."""
    out: list[str] = []
    old = None
    for ln in diff.splitlines():
        if ln.startswith("--- "):
            old = ln[4:].strip()
            old = None if old == "/dev/null" else old[2:] if old.startswith("a/") else old
        elif ln.startswith("+++ "):
            continue
        elif old and ln.startswith("-") and is_test_file(old) and old not in out:
            out.append(old)
    return out
