"""Log files with one JSON record per line that several ccx processes read and write at the same time: appending,
reading past a damaged line, writing back, and replacing a file another program has open."""
from __future__ import annotations

import errno
import json
import os
import re
import time
from pathlib import Path


def append_separator(path: Path) -> str:
    """Return the missing record separator without writing it (#987, #1446). Hold the log lock through the append."""
    try:
        with open(path, "rb") as f:
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                return "" if f.read(1) == b"\n" else "\n"
    except FileNotFoundError:
        pass
    return ""


def open_append(path: Path):
    """Append on a new line under the caller's lock. Keep even a cut-off last record byte-for-byte."""
    separator = append_separator(path)
    f = open(path, "a", encoding="utf-8")
    if separator:
        f.write(separator)
    return f


_BAD_BYTE = re.compile("[\udc80-\udcff]")      # what `surrogateescape` makes of a byte that is not UTF-8
_HALF = re.compile("[\ud800-\udfff]")


def read_log_text(path: Path) -> str:
    """A JSON-lines log as text (#997). A byte that is not UTF-8 (a last line cut in the middle of a multi-byte
    character, a bad disk block) must not make the whole file unreadable: it comes back as a lone surrogate, which
    `loads_line` refuses, so only that line is a damaged record. The text writes back to the same bytes with
    `write_log_text`. Raises OSError as `read_text` does. Never print or store a line before `loads_line` took it."""
    return path.read_text(encoding="utf-8", errors="surrogateescape")


def write_log_text(path: Path, text: str) -> None:
    """The counterpart of `read_log_text`: lines it handed out go back to the file as the bytes they were read from."""
    path.write_text(text, encoding="utf-8", errors="surrogateescape")


def log_lines(text: str) -> list[str]:
    """The lines of a JSON-lines log, cut at "\\n" and nowhere else (#1002). `str.splitlines()` also cuts at U+2028,
    U+2029, U+0085 and a few control characters, and `json.dumps(ensure_ascii=False)` writes the first three as they
    are: a record with one of them in its text was read as two halves, neither of them JSON. `read_log_text` reads in
    text mode, which already turns "\\r\\n" into "\\n"; a "\\r" before the "\\n" of text handed in some other way is
    dropped here as a safeguard only; a "\\r" in the middle of a line stays (JSON escapes it, so a record has none). Blank lines are kept as empty strings, as `splitlines`
    gave them; the last, empty piece after a final "\\n" is not a line."""
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def loads_line(line: str):
    """`json.loads` for one line of `read_log_text`. A line with a byte that was not UTF-8 is damaged even when the
    rest parses (that byte could sit inside a string), so it raises `json.JSONDecodeError` like any damaged line:
    callers skip it as they skip other damaged lines, and no surrogate reaches print, JSON output or another file.
    A line nested so deep that `json.loads` runs out of recursion (RecursionError, not a ValueError) is damaged too
    (#1033): it raises `json.JSONDecodeError` as well, without the line's text."""
    if _BAD_BYTE.search(line):
        raise json.JSONDecodeError("not valid UTF-8", "", 0)
    try:
        return json.loads(line)
    except RecursionError:
        raise json.JSONDecodeError("nested too deep", "", 0) from None
    except json.JSONDecodeError:
        raise
    except ValueError:
        # An integer with more than `sys.get_int_max_str_digits()` digits (4300 by default, Python 3.11+) is a plain
        # ValueError, not a JSONDecodeError, and most callers catch only the latter (#1087): the line is damaged too.
        raise json.JSONDecodeError("number too long", "", 0) from None


def collect_lines(lines, collect) -> int:
    """Pass each decoded log record to collect and return the number of damaged lines.

    collect returns False for a bad shape, even if it kept usable parts of the record.
    I/O errors propagate so the caller can distinguish a failed read from an empty log.
    """
    bad = 0
    for line in lines:
        try:
            record = loads_line(line)
        except ValueError:
            bad += 1
            continue
        if not collect(record):
            bad += 1
    return bad


# What reading a record of a form this ccx does not know raises: a field that is a list where a table was, a word where a
# number was, no field at all. Caught around one record, never around a whole file (#1026).
WRONG_FORM = (AttributeError, TypeError, ValueError, LookupError, OverflowError, RecursionError)


def _mended(value):
    """The same with every text and name in it as `text_or_none` gives it."""
    if isinstance(value, dict):
        return {text_or_none(k): _mended(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mended(v) for v in value]
    return text_or_none(value) if isinstance(value, str) else value


def read_records(lines, take, odd: set | None = None) -> int:
    """`take` each record of a session file or a CLI's output; -> how many lines could not be read (#1026, #1037).

    Such a line is no JSON (cut off, damaged), nested too deep, no table, or has a field in a form `take` does not know. It
    costs what it says itself, never the lines around it; what `take` had from it before stays. A blank line is none. Say
    the number to whoever reads the result: something is missing from it. `odd` collects where those lines are, for a file that is
    gone through twice."""
    odd = set() if odd is None else odd
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise TypeError("not a table")
            take(_mended(record) if "\\ud" in line or "\\uD" in line else record)
        except WRONG_FORM:
            odd.add(i)
    return len(odd)


def read_log(text: str, take) -> int:
    """`read_records` of a session file's text, cut at \\n only: U+2028 etc. inside a text stay in it (#1016). A last line without
    its end does not count when it cannot be read: a conversation that is looked at is mostly still going on."""
    lines = log_lines(text)
    read_records(lines, take, odd := set())
    return len(odd - {len(lines) - 1} if not text.endswith("\n") else odd)


def take_each(items, take) -> None:
    """`take` each piece of one record (the blocks of a message). A piece of a form it does not know does not cost the pieces
    after it, only then is the error raised: the line counts as one that was not read in full."""
    wrong = None
    for item in items:
        try:
            take(item)
        except WRONG_FORM as e:
            wrong = wrong or e
    if wrong:
        raise wrong


def text_or_none(value):
    """`value` when it is a text or null, else TypeError: a list or a number taken for a text fails much later, somewhere else.
    Half of a character (an emoji cut in two: JSON can write it, no file can hold it) becomes a question mark or the like."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{type(value).__name__} where a text was")
    return value if not _HALF.search(value) else value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def to_disk(f) -> None:
    """What was written to the open file `f` is on the disk now, a power cut included. OSError when it may not be (a full
    or failing disk). A file system that has no such call is not waited for. (After an input/output error the next call
    may succeed all the same on Linux; ccx cannot see that.)"""
    f.flush()
    try:
        os.fsync(f.fileno())
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, getattr(errno, "ENOTSUP", None)):
            raise


def replace(tmp: Path, dst: Path, *, check=None) -> None:
    """os.replace that waits up to 3 s for a reader. Windows refuses to replace a file another process has open for
    reading (`ccx stop` / `ccx show` / the ui polling it) for that moment. Lost there, a run's final state stayed
    `running` (CI, PR #37) and a background discussion's state write failed (CI, PR #67). When replacing a checked
    snapshot, check it again before each attempt, including after waiting."""
    for i in range(60):
        try:
            if check is not None:
                check()
            os.replace(tmp, dst)
            return
        except PermissionError:
            if i == 59:
                raise
            time.sleep(0.05)
