"""Values from outside ccx (names of branches, threads, pieces and files; words an agent wrote) in the text ccx prints
for a person to copy into bash, cmd or Windows PowerShell. No one way of quoting means the same in all three for
every character, so a name is written as it is when it is ordinary, in double quotes when that keeps it whole in all
three, and otherwise not into the command at all. Only about what is printed: nothing here changes what ccx runs."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import TypeGuard

MASK = "?"


def plain_name(s: str) -> bool:
    """Can this branch name go into a command as it is: not empty, only ASCII letters and digits and `.`, `_`, `/`,
    `-`, and not starting with `-`."""
    return bool(s) and not s.startswith("-") and all((c.isascii() and c.isalnum()) or c in "._/-" for c in s)


def is_run_id(rid: object) -> TypeGuard[str]:
    """Could `rid` be a run's id: one plain name (`plain_name`), no path. Any other value in a record is not looked
    up and not taken for a branch."""
    return isinstance(rid, str) and plain_name(rid) and "/" not in rid and rid not in (".", "..")


def branch_run(name: str | None) -> str | None:
    """The run that ccx made this branch for: it is called `ccx/<run id>`, or what the person said (`--branch`) and then
    the run id. None: any other branch."""
    if end := re.search(r"[/-](\d{8}-\d{6}-[0-9a-f]{4})\Z", name or ""):        # first: --branch may start with ccx/ too
        return end[1]
    return name[4:] if (name or "").startswith("ccx/") else None


def made_branch(rec: dict, run_id: object) -> str:
    """The branch that ccx made for this run, as its record names it; one that names none of ccx's: `ccx/<run id>`."""
    noted = rec.get("branch")
    return noted if isinstance(noted, str) and branch_run(noted) else f"ccx/{run_id}"


_is_run_id = is_run_id          # the name most modules still take it by


def shown(name: str) -> str:
    """A branch name as prose beside a command shows it: a plain one (`plain_name`) as it is, else with each character
    other than `.`, `_`, `/`, `-` and what `str.isalnum` takes (letters and digits) as `?`. The text around it says
    where the exact name is."""
    if plain_name(name):
        return name
    return "".join(c if c.isalnum() or c in "._/-" else MASK for c in name) or MASK


def word(s: str) -> str | None:
    """A thread name or piece id as one argument of a command printed as plain text: as it is when it is only `.`, `_`,
    `-`, `/`, `:` and what `str.isalnum` takes (letters and digits; a name with combining marks is not); in double
    quotes when it has spaces or `#` besides those; else None, for which the caller writes a placeholder. None also
    for an empty value and one starting with `-`."""
    if not s or s.startswith("-"):
        return None
    if all(c.isalnum() or c in "._-/:" for c in s):
        return s
    if all(c.isalnum() or c in "._-/: #" for c in s):
        return f'"{s}"'
    return None


def folder(path, otherwise: str = "FOLDER") -> str:
    """A folder as one argument of a command: in double quotes, or `otherwise` when these do not keep it whole in
    all three shells; the text around the command says which folder it is."""
    s = str(path)
    drive = re.fullmatch(r"[A-Za-z]:\\", s)                   # the one folder with a backslash at its end that a person has
    if not s or s.startswith("-") or not s.isprintable() or re.search(r"[%&|<>^;]|\\\\|\\$", s) and not drive or inside_quotes(s) != s:
        return otherwise
    return '"' + s + "\\" * bool(drive) + '"'                 # one alone would take the closing quote along


def option(flag: str, value: str) -> str | None:
    """`flag value` for a command shown inside JSON, where a double quote would be printed with a backslash before it
    and the copy would not work: written bare, as `flag=value` when the value starts with `#`, else None (the caller
    writes a placeholder)."""
    if not value or value.startswith("-") or not all(c.isalnum() or c in "._-/:#" for c in value):
        return None
    return f"{flag}={value}" if value.startswith("#") else f"{flag} {value}"


# the other single quotation marks: a value with one of them goes in double quotes
SINGLE_MARKS = "".join(map(chr, (0x2018, 0x2019, 0x201A, 0x201B)))
# between double quotes, each of these is replaced by a look-alike
_STAND_INS = str.maketrans({**{c: "'" for c in ('"', "`", chr(0x201C), chr(0x201D), chr(0x201E))},
                            "$": chr(0xFF04), "!": chr(0xFF01)})


def inside_quotes(s: str) -> str:
    """`s` as it is written between double quotes: look-alikes for the characters above and for two or more `%`, and
    spaces for line breaks and other control characters. Returns `s` itself when there is none of these. For words a
    person or an agent reads; a name that must stay exact is not written when this changes it."""
    s = s.translate(_STAND_INS)
    if s.count("%") > 1:
        s = s.replace("%", chr(0xFF05))
    return spaced(s)


def one_word(s: str) -> str:
    """`inside_quotes` for one argument of a command: in one without a space, a few more characters have a look-alike."""
    s = inside_quotes(s)
    return s if re.search(r"\s", s) else s.translate({ord(c): ord(c) + 0xFEE0 for c in "&|<>^"})


def one_line(text, size: int) -> str:
    """Someone else's text as one line to print anywhere: no line breaks, terminal codes or marks that turn the reading
    direction, half characters as "?", cut to `size`."""
    s = spaced(str(text or "").encode("utf-8", "replace").decode("utf-8"))
    s = " ".join(re.sub("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", " ", s).split())
    return s if len(s) <= size else s[:size - 1] + "…"


# what colours a terminal's text, and the other codes it takes; the second also as JSON or a repr writes one
_CODES = r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Z]|\x1b[=>78cDEHMNOZ]|[\x0e\x0f]"
CODES, CODES_WRITTEN = re.compile(_CODES), re.compile(_CODES + r"|(?<!\\)\\++(?:u001b|u009b|x1b|x9b|033|e)(?:(?<=9b)|\[)[0-?]*[ -/]*[@-~]|(?<!\\)\\++(?:u001b|x1b|033|e)[()][0-9A-Z]|(?<!\\)\\++(?:u000|x0)[ef]", re.I)


def spaced(s: str) -> str:
    """`s` with line breaks and other control characters as spaces."""
    return "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in s)


def in_a_window(s: str) -> str:
    """`s` for the window that asks for the person's yes: ASCII, the common Chinese characters and their marks as they are,
    any other as `\\uXXXX`: some letters show as a blank, turn the reading direction or look like a separator. So is a
    backslash that stands before `uXXXX` itself: two different texts never look the same."""
    return re.sub(r"\\(?=u[0-9a-fA-F]{4})|[^ -~\u2026\u3001\u3002\u4e00-\u9fff\uff01\uff08\uff09\uff0c\uff1a\uff1b\uff1f]",
                  lambda m: f"\\u{ord(m[0]):04x}" if m[0] < "\x7f" else json.dumps(m[0])[1:-1], s)


def file_name(name, most: int = 200) -> str:
    """A file's name in the text of a brief: one line, without the backtick that would end a quotation, cut to `most`,
    before the word the cut would fall into: half a key would not be known as one."""
    s = spaced(str(name)).replace("`", "'")
    return s if len(s) <= most else re.sub(r"(?:(?<=[^\w.+=-])[\w.+=-]+|(?<=\.)[\w+=-]+)$", "", s[:most - 1]) + "…"
