"""Values from outside ccx (names of branches, threads, pieces and files; words an agent wrote) in the text ccx prints
for a person to copy into bash, cmd or Windows PowerShell. No one way of quoting means the same in all three for
every character, so a name is written as it is when it is ordinary, in double quotes when that keeps it whole in all
three, and otherwise not into the command at all. Only about what is printed: nothing here changes what ccx runs."""
from __future__ import annotations

import unicodedata

MASK = "?"


def plain_name(s: str) -> bool:
    """Can this branch name go into a command as it is: not empty, only ASCII letters and digits and `.`, `_`, `/`,
    `-`, and not starting with `-`."""
    return bool(s) and not s.startswith("-") and all((c.isascii() and c.isalnum()) or c in "._/-" for c in s)


def shown(name: str) -> str:
    """A branch name as prose beside a command shows it: a plain one (`plain_name`) as it is, else with each character
    other than a letter or digit (of any script) or `.`, `_`, `/`, `-` as `?`. The text around it says where the
    exact name is."""
    if plain_name(name):
        return name
    return "".join(c if c.isalnum() or c in "._/-" else MASK for c in name) or MASK


def word(s: str) -> str | None:
    """A thread name or piece id as one argument of a printed command: as it is when it is only letters and digits
    (of any script) and `.`, `_`, `-`, `/`, `:`; in double quotes when it has spaces or `#` besides those; else None,
    for which the caller writes a placeholder. None also for an empty value and one starting with `-`."""
    if not s or s.startswith("-"):
        return None
    if all(c.isalnum() or c in "._-/:" for c in s):
        return s
    if all(c.isalnum() or c in "._-/: #" for c in s):
        return f'"{s}"'
    return None


# characters a shell acts on between double quotes (PowerShell also ends the string at a curly double quote),
# each with the one that stands in for it
_STAND_INS = str.maketrans({**{c: "'" for c in ('"', "`", chr(0x201C), chr(0x201D), chr(0x201E))},
                            "$": chr(0xFF04), "!": chr(0xFF01)})


def inside_quotes(s: str) -> str:
    """`s` as it can stand between double quotes in all three shells and still read the same to a person: the
    characters above stood in for, two or more `%` (cmd reads the text between as a variable's name) as full-width
    ones, and line breaks and other control characters as spaces. Returns `s` itself when there is none of these.
    For words a person or an agent reads; a name that must stay exact does not go in when this changes it."""
    s = s.translate(_STAND_INS)
    if s.count("%") > 1:
        s = s.replace("%", chr(0xFF05))
    return "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in s)
