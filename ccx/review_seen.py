"""Whether a reviewer had all of a change before it. A brief holds the first `[review] max_diff_chars` characters of the diff, and
the beginning of a long new file: what is not in it is named to the reviewer, who opens it and says so. A pass by one who does not
say that is no clear one (assessment.review_status)."""
from __future__ import annotations

import re

from .changed import KEY_FILE
from .printed import file_name

MOST = 100                                   # names in a brief; of more than these nobody can say that all were opened
SECTION = re.compile(r"diff --git |--- (?=[^\n]*\n\+\+\+ )")
CUT = re.compile(r"\n\\ ccx: only the first \d+ (?:characters )?of \d+ \w+ are shown here")          # changed.cut_note
SAID = re.compile(r"(?im)^[ \t*_`>-]*(?:\[note\] *)?[*_`]*NOT[ _]OPENED[*_`]*[ \t]*[:：][ \t*_`]*(.*?)[ \t*_`.。]*$")
NONE = re.compile(r"(?i)none|nothing|no files?|无|没有")          # and no more words: "none of the tests" is some
NAMED = ("\nNot whole in what is shown here: {files}. They are part of the change. Open each and judge it as well; one that is "
         "not there any more was deleted or renamed.")
ASK = ("\nBecause not all of the change is shown here, end summary with a line of its own: `NOT OPENED: none` when you opened and "
       "read every file named as not whole, else `NOT OPENED: ` and the names of those you did not.")


def sections(diff: str) -> list[tuple[str, int, str]]:
    """(name, where it ends, its text) of each file of a diff as changed.changes gives it."""
    starts, at, before = [], 0, ""
    for line in diff.split("\n"):
        # `---` begins one that git did not make, after an empty line; else it is of git's own header, or a line that was taken out
        if SECTION.match(diff, at) and (not before or line.startswith("diff --git ")):
            starts.append(at)
        at, before = at + len(line) + 1, line
    out = []
    for at, end in zip(starts, [*starts[1:], len(diff)]):
        text = diff[at:end]
        out.append((_name(text), end, text))
    return out


def _name(text: str) -> str:
    """The new name; of a deleted file the old one."""
    head = text.split("\n@@ ", 1)[0]
    for sign, side in (("+++ ", "b/"), ("--- ", "a/"), ("rename to ", ""), ("copy to ", "")):
        if (m := re.search(rf"(?m)^{re.escape(sign)}(.*)$", head)) and m[1].strip() != "/dev/null":
            return m[1].strip().removeprefix(side)
    first = head.split("\n", 1)[0].removeprefix("diff --git ")            # only its mode changed, or it is a binary one: twice the same name
    return first[len(first) // 2 + 1:].removeprefix("b/")


def not_whole(diff: str, limit: int, focus: dict | None = None) -> list[str]:
    """The files of the change of which a brief with this limit does not hold all. One that looks as if it held a key is none:
    nobody is to open it. `focus`: see review.brief; its `seen`: the reviewer before had the rest."""
    if focus and len(diff) > limit:
        if focus.get("seen"):
            return not_whole(focus.get("delta") or "", limit)
        limit = 0
    out = [name for name, end, text in sections(diff) if KEY_FILE not in text and (end > limit and len(diff) > limit or CUT.search(text))]
    return [*dict.fromkeys(out)]


def named(files: list[str]) -> str:
    if not files:
        return ""
    more = f" and {len(files) - MOST} more" if len(files) > MOST else ""
    return NAMED.format(files=", ".join(f"`{file_name(f)}`" for f in files[:MOST]) + more)


def is_word(item: str) -> bool:
    """Is this item of an answer only the line that ASK asks for?"""
    return bool(SAID.fullmatch(item.strip()))


def settle(review: dict, files: list[str], result: dict | None) -> None:
    """Into `review`, what its reviewer did not have before it: `not_opened` ([]: it says that it opened all of `files`)."""
    if not files or review.get("verdict") == "not-run":
        return
    said = SAID.findall("\n".join(map(str, [(result or {}).get("summary") or "", *((result or {}).get("open_questions") or [])])))
    if said and all(NONE.fullmatch(x.strip()) for x in said) and len(files) <= MOST:
        review["not_opened"] = []
        return
    left = [f for f in files if any(f in x for x in said)] or files
    review["not_opened"] = left
    names = ", ".join(map(file_name, left[:20])) + (f" and {len(left) - 20} more" if len(left) > 20 else "")
    how = "the reviewer says it did not open these" if said and left is not files else "the reviewer did not say that it opened these"
    review["notes"] = [f"[ccx] {how}, which were not whole in what it was shown: {names}", *(review.get("notes") or [])]
    review["status"] = "not all seen"
