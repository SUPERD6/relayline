"""What `ccx undo` has to tell about single files before it touches any, and what it writes back itself. Of the
files that git tracks it makes the text, and of the others the copy from before the run (ccx/snapshots.py) has it."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from . import keptgit, lineends, notkept, swap, without
from .gitpaths import _readable, remove_tree, unquoted
from .keyfiles import is_key
from .osproc import git_exe
from .runners import real_objects
from .untracked import behind_link, blobs, marks_of, undo_path

NO_FILTER = (b"unspecified", b"unset")
_UNKNOWN = object()
EMPTY = (b"e69de29bb2d1d6434b8b29ae775ad8c2e48c5391", b"473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813")      # no text in it


def _git(repo: Path, *args: str, data: bytes = b"") -> bytes:
    return subprocess.run([git_exe(repo), "-c", "core.quotepath=off", "--literal-pathspecs", *args], cwd=repo, input=data,
                          capture_output=True, env=real_objects(), check=True).stdout


def far(repo: Path) -> Path:
    """The folder in the spelling in which Windows takes paths of any length."""
    if os.name != "nt" or str(repo).startswith("\\\\"):
        return repo
    return Path("\\\\?\\" + str(repo.absolute()))


def beside(repo: Path, base: str, names: list[str], untracked: list[str]) -> list[str]:
    """The files that an undo or an accept, killed as it changed them, left with a file beside them (ccx/swap.py). `names`: files that
    may be gone for that, `untracked`: what lies about now."""
    top, left = far(repo), {n for n in untracked if swap.LEFT.fullmatch(Path(n).name)}
    out = [n for n in names if os.path.lexists(swap.aside(top / n))]
    if left:
        folders = {Path(n).parent for n in left}
        with suppress(OSError, subprocess.CalledProcessError):
            for said in (["ls-files", "-z", "--full-name"], ["ls-tree", "-r", "-z", "--name-only", "--full-tree", base]):
                names = [*names, *map(os.fsdecode, _git(repo, *said).split(b"\0"))]
        out += [n for n in names if n and Path(n).parent in folders and swap.aside(Path(n)).as_posix() in left]
    outside = behind_link(repo, out) if out else ()
    return [n for n in dict.fromkeys(out) if n not in outside]


def recover(repo: Path, names: list[str], clean: bool) -> bool:
    """Whether one of these (of `beside`) is where it belongs again. `clean`: what lies beside one that is there goes, when git
    has that text too. The project's lock is held."""
    top, moved = far(repo), False
    for n in names:
        with suppress(OSError):
            if os.path.lexists(top / n):
                if not clean:
                    continue
                old = swap.aside(top / n)
                text = os.fsencode(os.readlink(old)) if old.is_symlink() else old.read_bytes()
                had = not text or any(_has(repo, x) for x in {text, text.replace(b"\r\n", b"\n")})
                swap.recover(top, {n: (swap.print_of(old),) if had else ()}, strict=False)
            else:
                swap.recover(top, {n: ()}, strict=False)
            moved = True
    return moved


def _has(repo: Path, text: bytes) -> bool:
    """Whether git keeps this text, so that it is no loss."""
    try:
        return _git(repo, "cat-file", "-t", _git(repo, "hash-object", "--stdin", data=text).decode().strip()).strip() == b"blob"
    except subprocess.CalledProcessError:
        return False


# ---- files the run made ----

def stamps(repo: Path, names: list[str], read: dict) -> dict[str, list[int]]:
    """{name: [size, write time]} of these untracked files that are not in `read`, which has what was in the others."""
    out = {}
    for n in map(unquoted, filter(_readable, names)):
        if n not in read and not n.endswith("/") and not n.startswith(".ccx/"):
            with suppress(OSError, ValueError):
                st = os.lstat(undo_path(repo / n))
                out[n] = [st.st_size, st.st_mtime_ns]
    return out


def big_blobs(repo: Path, names: list[str], read: dict) -> dict[str, str]:
    """{name: git's id of its text} of these untracked files that are not in `read`, however long they are; without those that cannot
    be read. A link has that of where it points."""
    rest = [n for n in map(unquoted, filter(_readable, names)) if n not in read and not n.endswith("/") and not n.startswith(".ccx/")]
    out, plain = {}, []
    if rest:
        digest = hashlib.sha1 if len(_git(repo, "hash-object", "--stdin", data=b"").strip()) == 40 else hashlib.sha256
    for n in rest:
        with suppress(OSError, ValueError, subprocess.CalledProcessError):
            f = undo_path(repo / n)
            if f.is_symlink():
                text = os.fsencode(os.readlink(f))
                out[n] = digest(b"blob %d\0%s" % (len(text), text)).hexdigest()
            elif n.startswith('"') or "\n" in n or "\r" in n:                       # git takes one name a line there
                out[n] = _git(repo, "hash-object", "--", n).decode("ascii").strip()
            else:
                plain.append(n)
    while plain:                                    # git stops at the first one that it cannot read
        got = blobs(repo, plain, every=True)
        out |= got
        plain = [n for n in plain if n not in got][1:]
    return out


def exact(repo: Path, read: dict[str, str]) -> dict[str, str] | None:
    """{name: the id of its bytes} of those of `read` ({name: git's id of its text}) where the two differ: git takes other line
    ends for the same text. None when one of them cannot be read any more."""
    got = blobs(repo, [*read], exact=True)
    return {n: x for n, x in got.items() if x != read[n]} if len(got) == len(read) else None


def written_since(repo: Path, names: list[str], ends: list[dict], in_git: bool = False) -> list[str]:
    """Those of these files, which the run made and git did not track when it ended, that somebody wrote in since. `ends`: the
    undo.json of the runs that ended last. `in_git`: git tracks them now, and may have written them with other line ends itself."""
    was = [(e.get("end_blobs") or {}, e.get("end_ts")) for e in ends]
    now = blobs(repo, [n for n in names if any(n in b for b, _ in was)])
    bytes_now = {} if in_git else blobs(repo, [*now], exact=True)
    out = []
    for n in names:
        if n.endswith("/"):                         # a repository of its own, which undo never moves
            continue
        known = [b[n] for b, _ in was if n in b]
        if known:
            by_bytes = [e["end_raw"].get(n, e["end_blobs"][n]) for e in ends if n in (e.get("end_blobs") or {}) and isinstance(e.get("end_raw"), dict)]
            if now.get(n) not in known or not in_git and len(by_bytes) == len(known) and bytes_now.get(n) not in by_bytes:
                out.append(n)
            continue
        # too big to be read then, one too many, or a link: by its size and time; a run of an older ccx has only the time it ended
        known, ended = [s[n] for e in ends if n in (s := e.get("end_stamps") or {})], [ts for _, ts in was if isinstance(ts, (int, float))]
        try:
            st = os.lstat(undo_path(repo / n))
            if [st.st_size, st.st_mtime_ns] not in known if known else ended and st.st_mtime > max(ended):
                out.append(n)
        except OSError:
            continue
    return out


# ---- files that were there before the run, which git does not track ----

def keep_ends(repo: Path, run_dir: Path, snap: dict) -> dict:
    """{end_texts: {name: git's id of its text}} of the untracked files that the run, which ends now, changed: git keeps what it left
    there, so that a later change can be told from it (`Join`); end_texts_tree: a tree of them all, by which ccx/snapshots.py keeps them
    from being cleaned up. Only where the files were copied at its start; never of one that may hold a key."""
    if not (notkept.copies(run_dir)[0] or {}).get("tree"):
        return {}
    ended = snap["end_marks"]
    changed = [n for n, mark in snap["untracked_marks"].items() if mark is not None and ended.get(n) not in (None, mark) and not is_key(unquoted(n))]
    try:
        own = without.own_way(repo, [unquoted(n) for n in changed])          # a filter may be there to keep the text out of git
        kept = blobs(repo, [n for n in changed if unquoted(n) not in own], keep=True)
    except (OSError, subprocess.CalledProcessError):
        return {}
    rows = "".join(f"100644 blob {x}\t{i}\n" for i, x in enumerate(sorted({*kept.values()})))
    try:
        return {"end_texts": kept, **({"end_texts_tree": _git(repo, "mktree", data=rows.encode()).decode().strip()} if kept else {})}
    except subprocess.CalledProcessError:           # then git may clean them up in some weeks, and undo refuses where it needs them
        return {"end_texts": kept}


def touched(repo: Path, rounds: list[tuple[Path, dict]]) -> tuple[dict[str, tuple[Path, str | list]], list[str], dict[str, tuple]]:
    """Of the files that were untracked when these runs began (first to last, all undone together): ({name: (the folder of the
    run that found it as it is to be again, its mark then)} of those that they changed or deleted, those that somebody else
    changed after that or in between, {name: (the first of these, git's id of what the last run left there, its mark then)} of those
    that were changed only after that)."""
    start, end, clash, texts = {}, {}, set(), {}
    for run_dir, snap in rounds:
        marks, ended = snap.get("untracked_marks"), snap.get("end_marks")
        for raw, mark in marks.items() if isinstance(marks, dict) else ():
            if mark is None or not _readable(raw) or (n := unquoted(raw)).startswith(".ccx/"):
                continue
            left = ended.get(raw) if isinstance(ended, dict) else _UNKNOWN
            if n in start:
                if mark not in (start[n][1], end[n]):
                    clash.add(n)
            elif left != mark:
                start[n] = (run_dir, mark)
            if n in start:
                end[n] = left
                if left not in (_UNKNOWN, mark):
                    texts[n] = (snap.get("end_texts") or {}).get(n)
    now = marks_of(repo, {n: mark for n, (_, mark) in start.items()})
    ours = {n: x for n, x in start.items() if now.get(n) != x[1]}
    late = sorted(n for n in ours if n in clash or end[n] is not _UNKNOWN and end[n] != now.get(n))
    return ({n: x for n, x in ours.items() if n not in clash and end[n] in (_UNKNOWN, now.get(n))}, late,
            {n: (ours[n], texts[n], end[n]) for n in late if n not in clash and texts.get(n)})


def _rows(repo: Path, tree: str, names: list[str]) -> dict[str, tuple[bytes, bytes]]:
    """{name: (its mode, git's id of its text)} in this tree."""
    out, those = {}, set(names)
    # a command line on Windows has room for 32,767 characters; of very many files all at once is quicker
    for part in [names[i:i + 100] for i in range(0, len(names), 100)] if len(names) <= 1000 else [[]]:
        for row in _git(repo, "ls-tree", "-r", "-z", "--full-tree", tree, "--", *part).split(b"\0"):
            said, _, name = row.partition(b"\t")
            if name and (part or os.fsdecode(name) in those):
                mode, _, blob = said.split()
                out[os.fsdecode(name)] = (mode, blob)
    return out


PASSING = ".merge_file_"                                    # what git calls them


def _away(f: Path, check) -> None:
    """As `swap.put`, it waits for a program that looks at the file (Windows)."""
    for i in range(60):
        check()
        try:
            return f.unlink()
        except PermissionError:
            if i == 59:
                raise
            time.sleep(0.05)


def written(repo: Path, base: str, names: list[str], work: Path, check) -> dict[str, tuple[str, Path]]:
    """These files of `base` as a checkout would write them, made in `work` and nowhere else: {name: (its print, the new file)}. Without
    links and repositories inside this one, which only a checkout can put there."""
    rows = {n: x for n, x in _rows(repo, base, names).items() if x[0] in (b"100644", b"100755")} if names else {}
    if not rows:
        return {}
    env = real_objects({**os.environ, "GIT_INDEX_FILE": str(work / "index")})

    def git(*args: str, data: bytes = b"") -> bytes:
        return subprocess.run([git_exe(repo), *args], cwd=repo, input=data, capture_output=True, env=env, check=True).stdout
    index = repo / os.fsdecode(_git(repo, "rev-parse", "--git-path", "index").rstrip(b"\r\n"))
    if index.is_file():                                     # what .gitattributes says is read from there where the file is gone
        shutil.copyfile(index, work / "index")
    said = [b"0 %s\t%s\0" % (b"0" * len(blob), os.fsencode(n)) for n, (_, blob) in rows.items()]
    said += [b"%s %s 0\t%s\0" % (mode, blob, os.fsencode(n)) for n, (mode, blob) in rows.items()]
    top, out = far(repo), {}

    before = {*top.glob(PASSING + "*")}
    try:
        git("update-index", "-z", "--replace", "--index-info", data=b"".join(said))
        # git's own way to have a file as a checkout writes it, with the filters of the project, under a passing name at its top
        check()
        made = git("checkout-index", "--temp", "-z", "--stdin", data=b"".join(os.fsencode(n) + b"\0" for n in rows))
        check()
        (work / "plain").touch()
        usual = stat.S_IMODE((work / "plain").stat().st_mode)
        for i, row in enumerate(x for x in made.split(b"\0") if x):
            passing, _, name = row.partition(b"\t")
            n, new, from_git = os.fsdecode(name), work / f"git-{i}", top / os.fsdecode(passing)
            if n not in rows or from_git.parent != top or not from_git.name.startswith(PASSING) or not stat.S_ISREG(os.lstat(from_git).st_mode):
                raise swap.Cannot(f"git could not make these files as they were: {n}")             # an older git gives no name then, and says nothing
            shutil.copyfile(from_git, new)
            _away(from_git, check)
            if os.name != "nt":
                os.chmod(new, usual | ((usual & 0o444) >> 2 if rows[n][0] == b"100755" else 0))
            out[n] = (swap.print_of(new), new)
    except BaseException as e:
        check()  # only the original checkout's directory can be compared to 'before'
        for x in {*top.glob(PASSING + "*")} - before:       # git may have stopped before it named them
            with suppress(OSError):
                _away(x, check)
        if isinstance(e, subprocess.CalledProcessError):
            raise swap.Cannot(f"git could not make these files as they were: {(e.stderr or b'').decode('utf-8', 'replace').strip() or f'exit {e.returncode}'}") from None
        raise
    if lost := [n for n in rows if n not in out]:
        raise swap.Cannot(f"git could not make these files as they were: {swap.few(lost)}")
    return out


def _rows_if(repo: Path, tree: str | None, names: list[str]) -> dict[str, tuple[bytes, bytes]] | None:
    """The same, None when there is no such tree (any more)."""
    try:
        return _rows(repo, tree, names) if tree else None
    except (OSError, subprocess.CalledProcessError):
        return None


def staged_before(repo: Path, base: str, start: str | None, names: list[str]) -> dict[str, str]:
    """{name: its entry in the index as the run began} where that was another version than the file itself had."""
    if not names or not start or start == base:
        return {}
    was, files = _rows(repo, start, names), _rows(repo, base, names)
    return {n: _entry(x) for n, x in was.items() if n in files and x != files[n] and b"160000" not in (x[0], files[n][0])}


def staged_at(repo: Path, start: str, names: list[str]) -> dict[str, str]:
    """{name: its entry in the index} when that was as this tree has it."""
    return {n: _entry(x) for n, x in _rows(repo, start, names).items()} if names else {}


def _entry(row: tuple[bytes, bytes]) -> str:
    return os.fsdecode(b"%s %s 0" % row)


def staged_in(repo: Path, snap: dict) -> list[str]:
    """The files that this run gave another entry in the index, as far as that can be told."""
    if not snap.get("index_began") or not snap.get("end_index"):
        return []
    try:
        said = _git(repo, "diff-tree", "-r", "-z", "--name-only", "--no-renames", snap["index_began"], snap["end_index"])
    except (OSError, subprocess.CalledProcessError):                               # git has cleaned it up
        return []
    return [os.fsdecode(n) for n in said.split(b"\0") if n]


def end_trees(runs: list[dict]) -> list[str | None]:
    """The tree of the files as each of these left them; of one that was cut off, as the one that went on from it found them."""
    return [isinstance(a := s.get("after"), dict) and a.get("tree") or then.get("found") for s, then in zip(runs, [*runs[1:], {}])]


def staged_by_runs(repo: Path, runs: list[dict], index) -> dict[str, tuple[str, str | None]]:
    """{name: (its entry in the index before that, the tree of the files as the round before that left them)} of those that these
    `runs` (their undo.json, first to last) gave another one, which is there still. What somebody staged between two of them is not
    theirs, and it is as far back as this goes; no tree: before all of them, or that cannot be told. `index(names)`: {name: its entries} now."""
    names = {n for snap in runs for n in staged_in(repo, snap)}
    now = {n: x[0] for n, x in (index(sorted(names)) or {}).items() if len(x) == 1 and not x[0].startswith("160000")} if names else {}
    rounds = [([_rows_if(repo, snap.get(k), sorted(now)) for k in ("index_began", "end_index")], tree)
              for snap, tree in reversed([*zip(runs, end_trees(runs))])] if now else []
    out = {}
    for n, entry in now.items():
        at, tree = entry, None
        for (was, left), ended in rounds:
            if was is None or left is None or at != (_entry(left[n]) if n in left else ""):          # somebody's own from here on
                tree = ended
                break
            at = _entry(was[n]) if n in was else ""
        if at and at != entry:
            out[n] = (at, tree)
    return out


def with_work_in(repo: Path, base: str, held: dict[str, tuple[str, str | None]]) -> list[str]:
    """Those of these (from `staged_by_runs`) that the runs had changed when somebody staged them: their work may be in that version."""
    was, out = _rows(repo, base, sorted(held)) if held else {}, []
    for tree in {x for _, x in held.values() if x}:
        those = [n for n, x in held.items() if x[1] == tree and n in was]
        rows = _rows_if(repo, tree, those)                                         # None: git has cleaned it up, so it may be
        out += [n for n in those if rows is None or rows.get(n, was[n]) != was[n]]
    return sorted(out)


def as_left(rounds: list[dict], ours: dict[str, tuple]) -> dict[str, tuple]:
    """What `Join` has to know (the last of `touched`) of files in `ours`, which are as the last run left them."""
    out = {}
    for snap in rounds:
        marks = {unquoted(raw): mark for raw, mark in (snap.get("end_marks") or {}).items() if _readable(raw)}
        out |= {n: (ours[n], text, marks[n]) for n, text in (snap.get("end_texts") or {}).items() if n in ours and text and n in marks}
    return out


def only_staged(repo: Path, base: str, names: list[str], trees: list[str | None], runs: list[dict], held: dict[str, tuple[str, str | None]],
                index_tree) -> list[str]:
    """Those of which the index holds a version that nothing else has, or did until one of these `runs` staged the file again (`held`, from
    `staged_by_runs`): not the file as it is now, not any of these trees, and no run put it there. `index_tree()`: a tree of the index."""
    entries, left = b"", {}
    for i in range(0, len(names), 100):
        entries += _git(repo, "ls-files", "-s", "-z", "--full-name", "--", *names[i:i + 100])
    for row in entries.split(b"\0"):
        said, _, name = row.partition(b"\t")
        if name and said[:6] != b"160000" and said.endswith(b" 0"):
            mode, blob, _ = (os.fsencode(held[n][0]) if (n := os.fsdecode(name)) in held else said).split()
            left[n] = (mode, blob)
    if empty := [n for n, x in left.items() if x[1] in EMPTY and n not in held]:           # `git add -N` says so of a file, and stages nothing
        there = _rows(repo, tree, empty) if (tree := index_tree()) else {}
        left = {n: x for n, x in left.items() if n not in empty or n in there or not tree}
    left = dict(_only_there(repo, {*left.items()}, [base, *trees], runs))
    now, was = (blobs(repo, sorted(left)), _rows_if(repo, base, sorted(left)) or {}) if left else ({}, {})
    # who may run it counts for a file that was there before; where the disk does not have that, another than it had then
    sees = bool(left) and os.name != "nt" and _git(repo, "config", "--type=bool", "--default=true", "core.fileMode").strip() == b"true"
    may_run = {n: _runs(repo / n) if sees else row[0] == b"100755" for n, row in was.items()}
    return sorted(n for n, x in left.items() if now.get(n, "").encode() != x[1] or may_run.get(n, x[0] == b"100755") != (x[0] == b"100755"))


def _runs(f: Path) -> bool:
    try:
        return bool(os.lstat(undo_path(f)).st_mode & 0o100) and not f.is_symlink()
    except OSError:
        return False


def _only_there(repo: Path, left: set[tuple], trees: list[str | None], runs: list[dict]) -> set[tuple]:
    """Of these versions, (name, its entry in the index), those that none of these trees has, and none of these `runs` put there."""
    for tree in dict.fromkeys(t for t in trees if t):
        if left and (has := _rows_if(repo, tree, sorted({n for n, _ in left}))):
            left = {(n, x) for n, x in left if has.get(n) != x}
    for snap in (s for s in runs if left and not s.get("cut_off")):
        was, then = (_rows_if(repo, snap.get(k), sorted({n for n, _ in left})) for k in ("index_began", "end_index"))
        if was is not None and then is not None:    # else nobody can tell who staged it
            left = {(n, x) for n, x in left if was.get(n) == then.get(n) or then.get(n) != x}
    return left


def replaced(repo: Path, runs: list[dict], others: list[dict], names: set[str], trees: list[str | None], kept) -> dict[str, list[str]]:
    """{name: git's ids} of the versions that somebody had staged and nothing else has, when one of these `runs` (first to last), or for
    these `names` one of the `others`, staged the file again: not in `trees`, and not what the index is to have (`kept(names)`: {name: its entry}).
    One that is `taken_back` said so then."""
    those, runs, had = len(runs), [*runs, *others], []
    ids = list(dict.fromkeys(x for s in runs for k in ("index_began", "end_index") if (x := s.get(k))))
    said = _git(repo, "cat-file", "--batch-check=%(objectname)", data="".join(f"{x}^{{tree}}\n" for x in ids).encode()).decode().splitlines() if ids else []
    tree = dict(zip(ids, said))
    for i, snap in enumerate(runs):
        if not snap.get("taken_back") and tree.get(snap.get("index_began")) != tree.get(snap.get("end_index")):           # else it staged nothing
            again = sorted(n for n in staged_in(repo, snap) if i < those or n in names)
            had += (_rows_if(repo, snap["index_began"], again) or {}).items() if again else []
    to_be = kept(sorted({n for n, _ in had})) if had else {}
    lost, out = _only_there(repo, {(n, x) for n, x in had if x[0] != b"160000" and to_be.get(n) != _entry(x)}, trees, runs), {}
    for n, x in dict.fromkeys(had):
        if (n, x) in lost:
            out.setdefault(n, []).append(os.fsdecode(x[1]))
    return dict(sorted(out.items()))


def _where(repo: Path, ours: dict[str, tuple[Path, str | list]]) -> dict[str, tuple[bytes, bytes]]:
    """{name: (its mode, git's id of its text)} in the copy that the run it is to be had from made at its start."""
    out, by_run = {}, {}
    for n, (run_dir, _) in ours.items():
        by_run.setdefault(run_dir, []).append(n)
    for run_dir, names in by_run.items():
        first = notkept.copies(run_dir)[0] or {}
        if not first.get("tree"):
            continue
        try:
            rows = _rows(repo, first["tree"], names)
            said = _git(repo, "check-attr", "-z", "--stdin", "filter", data=b"".join(os.fsencode(n) + b"\0" for n in rows)).split(b"\0")
            own = {os.fsdecode(n) for n, x in zip(said[::3], said[2::3]) if x not in NO_FILTER}       # not its text then
            exact = _rows(repo, first["exact"], list(rows)) if first.get("exact") else {}
        except subprocess.CalledProcessError:       # git has cleaned up
            continue
        out |= {n: (mode, exact.get(n, (mode, blob))[1]) for n, (mode, blob) in rows.items() if n not in own}
    return out


def fetch(repo: Path, ours: dict[str, tuple[Path, str | list]], to: Path | None = None) -> tuple[dict[str, str], list[str]]:
    """({name: what ccx/swap.py calls its text}, those that cannot be had) of these files as they were; put into the folder `to`
    under their number in `ours`. None is said to be had before its text was compared with the mark from the start."""
    where, got, buf = _where(repo, ours), {}, 1 << 20
    order = [n for n in ours if n in where]
    if not order:
        return {}, list(ours)
    number = {n: i for i, n in enumerate(ours)}
    with tempfile.TemporaryFile() as ask:
        ask.write(b"".join(where[n][1] + b"\n" for n in order))
        ask.seek(0)
        with subprocess.Popen([git_exe(repo), "cat-file", "--batch"], cwd=repo, stdin=ask, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=real_objects()) as git:
            for n in order:
                head = git.stdout.readline().split()
                if len(head) != 3:                  # "<id> missing"
                    continue
                mode, mark, left, sha, link = where[n][0], ours[n][1], int(head[2]), hashlib.sha256(), b""
                size, target = left, None if to is None else to / str(number[n])
                with open(target if target and mode != b"120000" else os.devnull, "wb") as f:
                    while left:
                        part = git.stdout.read(min(buf, left))
                        if not part:
                            raise OSError("git stopped while it read a file")
                        left -= len(part)
                        sha.update(part)
                        f.write(part)
                        link += part if mode == b"120000" else b""
                git.stdout.read(1)
                said = f"{'link' if mode == b'120000' else 'sha256'} {sha.hexdigest()}"
                if mark != said and not (isinstance(mark, list) and mode != b"120000" and mark[0] == size):
                    continue
                if mode == b"120000":
                    got[n] = "link " + os.fsdecode(link)
                    if target:
                        os.symlink(os.fsdecode(link), target)
                    continue
                got[n] = sha.hexdigest() + ("+x" if os.name != "nt" and mode == b"100755" else "")
                if target:
                    _mode(target, repo / n, mode == b"100755")
                    if isinstance(mark, list):      # an earlier run knows it by that time
                        os.utime(target, ns=(mark[1], mark[1]))
    return got, [n for n in ours if n not in got]


def _mode(new: Path, old: Path, runs: bool) -> None:
    """Who may read it is as the file that is there now has it; whether it can be run, as it was."""
    try:
        mode = stat.S_IMODE(os.lstat(undo_path(old)).st_mode) & ~0o111 if not old.is_symlink() else 0o644
    except OSError:
        mode = stat.S_IMODE(new.stat().st_mode) & ~0o111
    os.chmod(new, mode | ((mode & 0o444) >> 2 if runs else 0))


# ---- files that somebody changed again after the run ----

class Join:
    """The files as they would be without what these runs did in them, where the later changes are in other lines (ccx/without.py)."""

    def __init__(self, repo: Path, base: str, ends: list[dict] | None, runs: list[dict], began: Path, start: str | None, loose: dict[str, tuple],
                 held: dict[str, tuple[str, str | None]]):
        """`ends`: how the last runs left the files; `runs`: the undo.json of all of them, the last one last; `began`: the run that began it; `start`: names the
        index then; `loose`: those that git did not track, from `touched`; `held`: those that somebody had staged before one of the runs
        did it again, from `staged_by_runs`: that version is the one that counts."""
        self.repo, self.base, self.began, self.start, self.loose, self.held = repo, base, began, start, loose, held
        self.end, self.sizes = ends[-1] if ends else {}, {}
        for said in runs:
            self.sizes |= {n: mark[0] for n, mark in (said.get("wrote") or {}).items() if mark}

    def each(self, names: list[str]) -> tuple[dict[str, tuple[str, bytes, str, str | None]], set[str]]:
        """({name: (its print now, the text it is to have, the print of that, its new entry in the index)}, those from which it is
        out already). A name in neither: it does not fit, or that cannot be told."""
        out, already = {}, set()
        with suppress(OSError, ValueError, KeyError, subprocess.CalledProcessError):
            names = self._plain(names)
            before = _where(self.repo, {n: self.loose[n][0] for n in names if n in self.loose})
            tracked = [n for n in names if n not in self.loose and n not in (self.end.get("big") or {})]
            before |= _rows(self.repo, self.base, tracked)
            left = {n: (before[n][0], os.fsencode(self.loose[n][1])) for n in names if n in self.loose and n in before}
            left |= _rows(self.repo, str(self.end["tree"]), tracked) if tracked else {}
            index = self._entries(names)
            began = _rows(self.repo, self.start, names) if self.start else {}
            was = lineends.were(self.repo, self.base, tracked, self.began)
            staged_on = {tree: _rows_if(self.repo, tree, names) for tree in {x for n, (_, x) in self.held.items() if x and n in names}}
            for n in names:
                if n in before and n in left:
                    tree = self.held[n][1] if n in self.held else None
                    if tree and staged_on[tree] is None:           # git has cleaned it up: what is the runs' in that version cannot be told
                        continue
                    then = staged_on[tree].get(n) if tree else None
                    got = self._one(n, before[n], left[n], index.get(n), began.get(n), was.get(n), then)
                    if got:
                        out[n] = got
                    elif got is not None:
                        already.add(n)
        return out, already

    def _plain(self, names: list[str]) -> list[str]:
        """Without those that git or a program of the project's reads or merges in a way of its own."""
        own = without.own_way(self.repo, names, not keptgit.active())
        outside = behind_link(self.repo, names)
        return [n for n in names if n not in own and n not in outside and (at := swap.print_of(far(self.repo) / n)) and not at.startswith("link ")]

    def _entries(self, names: list[str]) -> dict[str, list[str]]:
        out = {}
        for i in range(0, len(names), 100):
            for row in _git(self.repo, "ls-files", "-s", "-z", "--full-name", "--", *names[i:i + 100]).split(b"\0"):
                said, _, name = row.partition(b"\t")
                if name:
                    out.setdefault(os.fsdecode(name), []).append(said.decode("ascii"))
        return out

    def _text(self, blob: bytes | str) -> bytes:
        return _git(self.repo, "cat-file", "blob", os.fsdecode(blob))

    def _one(self, n: str, before: tuple, left: tuple, entry: list[str] | None, began: tuple | None, was: bytes | None,
             then: tuple | None) -> tuple | None:
        """() when it is out already, None when it does not fit. `then`: how the runs had left it when somebody staged it (`held`)."""
        if not {before[0], left[0]} <= {b"100644", b"100755"}:
            return None
        with (far(self.repo) / n).open("rb") as h:
            if (st := os.fstat(h.fileno())).st_size > without.BYTES_MAX:
                return None
            now, runs = h.read(), os.name != "nt" and bool(st.st_mode & 0o100)
        end, start = self._text(left[1]), self._text(before[1])
        if n in self.loose:                         # was what git has of it kept at the right moment?
            if not _is(start, self.loose[n][0][1]) or not _is(end, self.loose[n][2]):
                return None
            text = without.join(end, now, start)
        elif keptgit.active():
            text = without.join(end, now, start)
        else:
            if was is None and b"\r\n" in now and b"\r\n" not in start:         # nobody noted its line ends: they were as they are now
                if without.ends_of(now) != b"\r\n":
                    return None
                was = without.crlf(start)
            text = without.join(end, now, start if was is None else was, self.sizes.get(n))
        if text is None:
            return None
        row = None
        if entry:
            mode, blob, stage = (self.held[n][0] if n in self.held else entry[0]).split()
            if len(entry) > 1 or stage != "0" or mode not in ("100644", "100755"):
                return None
            to_mode = os.fsdecode(before[0]) if n not in self.loose and os.fsencode(mode) == (then or left)[0] and not (began and began[0] == left[0]) else mode
            if began and began[1] != before[1] and os.fsencode(blob) == left[1]:        # the run staged it over what was staged
                to_mode, blob = map(os.fsdecode, began)
            elif os.fsencode(blob) not in (before[1], began[1] if began else None):
                if then and then[0] not in (b"100644", b"100755"):
                    return None
                was_in = self._text(blob)
                if (to := without.join(self._text(then[1]) if then else end, was_in, start)) is None:
                    return None
                if to != was_in:
                    blob = _git(self.repo, "hash-object", "-w", "--stdin", data=to).decode("ascii").strip()
            row = row if (row := f"{to_mode} {blob} 0") != entry[0] else None
        to_run = runs if os.name == "nt" or n in self.loose or runs != (left[0] == b"100755") else before[0] == b"100755"
        said = [hashlib.sha256(x).hexdigest() + ("+x" if r else "") for x, r in ((now, runs), (text, to_run))]
        return (said[0], text, said[1], row) if said[0] != said[1] or row else ()


def _is(text: bytes, mark: str | list) -> bool:
    """Is this the file that had this mark (ccx/untracked.py)?"""
    return mark == f"sha256 {hashlib.sha256(text).hexdigest()}" if isinstance(mark, str) else isinstance(mark, list) and mark[0] == len(text)


class Back:
    """The files that undo writes back, all or none, each looked at as it is moved out of the way; git does the rest after that."""

    def __init__(self, repo: Path, ours: dict[str, tuple[Path, str | list]], joined: dict[str, tuple], work: Path, copies: Path,
                 base: str, tracked: list[str], check):
        """`tracked`: those that are to be as in `base`."""
        self.repo, self.copies, self.done = repo, copies, False
        clear(work)
        work.mkdir()
        got, lost = fetch(repo, ours, work)
        if lost:
            raise swap.Cannot(f"the copies of these files from before the run cannot be read any more: {swap.few(lost)}")
        self.moves = [(n, swap.print_of(far(repo) / n) or None, far(copies) / n, got[n], work / str(i)) for i, n in enumerate(ours)]
        for i, (n, (was, text, to, _)) in enumerate(joined.items(), len(ours)):
            (new := work / str(i)).write_bytes(text)
            _mode(new, repo / n, to.endswith("+x"))
            self.moves.append((n, was, far(copies) / n, to, new))
        self.git_has = written(repo, base, tracked, work, check)
        self.moves += [(n, swap.print_of(far(repo) / n) or None, far(copies) / n, to, new) for n, (to, new) in self.git_has.items()]

    def do(self) -> None:
        self.done = True                            # or some of it: each is looked at before it goes back
        try:
            swap.swap(far(self.repo), self.moves, f"in {self.copies}")
        except swap.Cannot:
            self.done = False
            raise

    def saved_since(self) -> list[str]:
        """What somebody saved right after it was written. It stays as they have it, whatever happens to the others."""
        saved = [n for n, _, _, to, _ in self.moves if self.done and not swap.same_text(swap.print_of(far(self.repo) / n), to)]
        self.moves = [m for m in self.moves if m[0] not in saved]
        return saved


def clear(work: Path) -> None:
    """Away with the folder that `Back` wrote its files in; on Windows one that is read-only goes too."""
    if os.path.lexists(work):
        remove_tree(work)


# ---- all or nothing ----

class Stop(Exception):
    """An undo cannot go on; the words say why. `names`: {what the answer calls them: files}."""

    def __init__(self, why: str, **names):
        super().__init__(why)
        self.names = names


class Steps:
    """How everything was just before undo wrote anything, but for the files of `Back`; `back` makes it so again."""

    def __init__(self, repo: Path, base: str, copies: Path, tracked: list[str], unstage: list[str], index, loose: Back,
                 joined: dict[str, str], as_in_base: list[str]):
        """`tracked`: what is to be as in `base`, `unstage`: what goes out of the index; `index()`: {name: its entries} now;
        `joined`: {name: the new entry of a file of `Join`}; `as_in_base`: those of `tracked` whose entry is to be so too."""
        self.repo, self.base, self.copies, self.index, self.loose = repo, base, copies, index, loose
        self.was = {n: swap.print_of(far(repo) / n) or None for n in tracked if n not in loose.git_has}
        self.to = {n: b"%s %s 0" % row for n, row in _rows(repo, base, tracked).items()}       # their entries after a checkout
        self.entries, self.unstage, self.moved, self.joined = index(), unstage, [], joined
        if self.entries is not None:
            self.joined = {**{n: x for n in as_in_base if n in loose.git_has and self.entries.get(n) != [x := os.fsdecode(self.to[n])]}, **joined}
        self.git_wrote = self.unstaged = False                     # or was about to
        self.again: dict[str, str] = {}                            # what `lineends.put_back` wrote after that

    def join_index(self) -> None:
        if self.joined:
            try:
                self._write_index({n: [x] for n, x in self.joined.items()})
            except subprocess.CalledProcessError as e:
                raise Stop(f"git update-index failed: {e.stderr.decode('utf-8', 'replace').strip()}") from None

    def _write_index(self, rows: dict[str, list[str]]) -> None:
        size = max((len(x.split()[1]) for each in (self.entries or rows).values() for x in each), default=40)
        said = [f"0 {'0' * size}\t{n}\0" for n in rows]                 # all of them out first: `d` cannot come in beside `d/a`
        said += [f"{e}\t{n}\0" for n, entries in rows.items() for e in entries]
        data = b"".join(map(os.fsencode, said))
        swap.check()  # both join_index and the rollback of an earlier update
        _git(self.repo, "update-index", "-z", "--replace", "--index-info", data=data)

    def back(self, move, check=lambda: None) -> list[str]:
        """-> what is not as it was; what somebody else changed meanwhile stays as they have it. `move(from, to)`: for the new
        files, which were moved aside. `check()` stops even rollback if another checkout has taken over."""
        left, repo, copies = [], far(self.repo), far(self.copies)
        for n in self.moved:
            check()
            try:
                if os.path.lexists(undo_path(self.copies / n)):        # else it did not get that far
                    move(self.copies / n, self.repo / n)
            except OSError:
                left.append(n)
        for n, was in self.was.items() if self.git_wrote else ():
            f = repo / n
            try:
                if (now := swap.print_of(f) or None) == was:
                    continue
                if os.path.lexists(f) and not (n in self.again and swap.same_text(now, self.again[n])) and not self._gits(n):
                    left.append(n)
                elif was is None:
                    check()
                    swap.remove(repo, f, now)
                elif swap.print_of(copies / n) == was:
                    check()
                    swap.place(copies / n, f, now)
                else:
                    left.append(n)
            except (OSError, swap.Cannot):
                left.append(n)
        if self.loose.done:
            files = [(n, was, old, self._wrote(n, to), new) for n, was, old, to, new in self.loose.moves]
            check()
            left += swap.put_back(repo, files)
        return left if self._index_back(check) else [*left, "the git index"]

    def _wrote(self, n: str, to: str | None) -> str | None:
        """What undo wrote there last, `to` or that with other line ends."""
        with suppress(OSError):                             # in use: `swap.put_back` says so
            if n in self.again and swap.same_text(swap.print_of(far(self.repo) / n), self.again[n]):
                return self.again[n]
        return to

    def _gits(self, n: str) -> bool:
        """Is what is there what git wrote?"""
        try:
            mode, blob, _ = self.to[n].split()
            f = far(self.repo) / n
            if mode == b"120000" or f.is_symlink():
                return mode == b"120000" and f.is_symlink() and os.fsencode(os.readlink(f)) == _git(self.repo, "cat-file", "blob", blob.decode())
            return _git(self.repo, "hash-object", "--", n).strip() == blob               # also a link where there are none (Windows)
        except (KeyError, OSError, subprocess.CalledProcessError):
            return False

    def _index_back(self, check) -> bool:
        def ours() -> list[str] | None:
            """The entries that are as undo made them, and were not so before."""
            now = self.index()
            made = {**{n: [os.fsdecode(x)] for n, x in self.to.items()}, **{n: [x] for n, x in self.joined.items()}, **dict.fromkeys(out)}
            return None if now is None else [n for n, x in made.items() if now.get(n) != self.entries.get(n) and now.get(n) == x]
        if not self.git_wrote:
            return True
        above = {up.as_posix() for n in self.to for up in Path(n).parents}       # the checkout of `d/a` takes `d` out by itself
        out = [n for n in self.unstage if self.unstaged or n in above or any(up.as_posix() in self.to for up in Path(n).parents)]
        if self.entries is None or (names := ours()) is None:
            return False
        if not names:
            return True
        check()
        try:
            self._write_index({n: self.entries.get(n) or [] for n in names})
        except (OSError, subprocess.CalledProcessError):
            return False
        return ours() == []
