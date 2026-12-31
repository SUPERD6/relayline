"""Whether a reviewer had all of a change before it. A brief holds the first `[review] max_diff_chars` characters of the diff, and
the beginning of a long new file: what is not in it is named to the reviewer, who opens it and says so. A pass by one who does not
say that is no clear one (assessment.review_status)."""
from __future__ import annotations

import re

from pathlib import Path

from .changed import KEY_FILE, NOT_GIVEN, ONLY_ADDED, inside
from .printed import file_name

MOST = 100                                   # names in a brief; of more than these nobody can say that all were opened
SECTION = re.compile(r"diff --git |--- (?=[^\n]*\n\+\+\+ )")
CUT = re.compile(r"\n\\ ccx: only the first \d+ (?:characters )?of \d+ \w+ are shown here")          # changed.cut_note
UNSEEN = re.compile(rf"\n(?:Binary files (?![^\n]* and /dev/null differ)[^\n]* differ|[-+]Subproject commit [0-9a-f]{{40,}}(?:-dirty)?|\\ ccx: [^\n]*{re.escape(NOT_GIVEN)})(?=\n|\Z)")
KEY = re.compile(rf"--- [^\n]*\n\+\+\+ [^\n]*\n(?:{re.escape(ONLY_ADDED)})?(?:-|\\ ){re.escape(KEY_FILE)}")      # changed.key_file_notes: at its place, not in a text
GONE = re.compile(r"(?m)^(?:deleted file mode |\+\+\+ /dev/null$)")
SAID = re.compile(r"(?im)(?:^|(?<=[.,;。，；])[ \t]*)[ \t*_`>-]*(?:\[note\] *)?[*_`]*NOT[ _]OPENED[*_`]*[ \t]*[:：][ \t*_`]*(.*?)[ \t*_`.。]*$")
NONE = re.compile(r"(?i)(?:none|nothing|no files?|无|没有)[*_`]*(?:[ \t]*(?:[(（,，;；—–]|-+ )(.*))?")         # "none of the tests" is some
BUT = re.compile(r"(?i)\b(?:but|except\w*|besides|apart|other|only|not|could|un(?!der|til|i[foqt])\w+|skip\w*)\b|n't|除|但|只|没|未|不")
NAMED = ("\nNot whole in what is shown here: {files}{where}. They are part of the change. Open each and judge it as well"
         "{gone}.")
WHERE = " (paths from the top of the repository, which is `{top}` from the folder you are in)"
DELETED = "; of one marked as deleted there is nothing to open: judge whether it may go"
ASK = ("\nBecause not all of the change is shown here, end summary with a line of its own: `NOT OPENED: none` when you opened and "
       "read every file named as not whole that is still there, else `NOT OPENED: ` and the names of those you did not.")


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
    """The files of the change of which a brief with this limit does not hold all, or whose text no diff gives. One that looks as if
    it held a key is none: nobody is to open it. `focus`: see review.brief; its `seen`: the reviewer before had the rest."""
    if focus and len(diff) > limit:
        if focus.get("seen"):
            return not_whole(focus.get("delta") or "", limit)
        limit = 0
    out = [name for name, end, text in sections(diff)
           if not KEY.match(text) and (end > limit and len(diff) > limit or CUT.search(text) or UNSEEN.search(text))]
    return [*dict.fromkeys(out)]


def named(files: list[str], diff: str = "", cwd: Path | None = None) -> str:
    """What a brief says of `files`. `diff`: the whole change, for which of them are gone; `cwd`: where its reader is at work."""
    if not files:
        return ""
    gone = {name for name, _, text in sections(diff) if GONE.search(text.split("\n@@ ", 1)[0])}
    more = f" and {len(files) - MOST} more" if len(files) > MOST else ""
    here = inside(cwd) if cwd else ""
    return NAMED.format(files=", ".join(f"`{file_name(f)}`" + (" (deleted)" if f in gone else "") for f in files[:MOST]) + more,
                        where=WHERE.format(top="../" * here.count("/")) if here else "", gone=DELETED if gone.intersection(files) else "")


def _none(word: str, files: list[str]) -> bool:
    m = NONE.fullmatch(word.strip())
    return bool(m) and not (m[1] and (BUT.search(m[1]) or any(f.rsplit("/", 1)[-1] in m[1] for f in files)))


def is_word(item: str) -> bool:
    """Is this item of an answer only the line that ASK asks for?"""
    return bool(SAID.fullmatch(item.strip()))


def settle(review: dict, files: list[str], result: dict | None) -> None:
    """Into `review`, what its reviewer did not have before it: `not_opened` ([]: it says that it opened all of `files`)."""
    if not files or review.get("verdict") == "not-run":
        return
    said = SAID.findall("\n".join(map(str, [(result or {}).get("summary") or "", *((result or {}).get("open_questions") or [])])))
    none = bool(said) and all(_none(x, files) for x in said)
    if none and len(files) <= MOST:
        review["not_opened"] = []
        return
    left = [f for f in files if any(f in x for x in said)] or files
    review["not_opened"] = left
    names = ", ".join(map(file_name, left[:20])) + (f" and {len(left) - 20} more" if len(left) > 20 else "")
    how = (f"more than {MOST} files, so not each was named to the reviewer:" if none else
           "the reviewer says it did not open these" if said and left is not files else "the reviewer did not say that it opened these")
    review["notes"] = [f"[ccx] {how}, which were not whole in what it was shown: {names}", *(review.get("notes") or [])]
    review["status"] = "not all seen"
