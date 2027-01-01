"""What went wrong, from the long output of a failed check.

The end of the output often does not say it: pytest ends with a list of test names and of what it skipped, node with its
totals, go and cargo with the tests that passed. `errors` picks the lines that look like errors, each kind once, and
`said` puts them in front of the end. It is a guess from the lines' shape, so the end stays as long as it was, and the
prompts say what the text is, not that these lines are the cause.
Output grouped by error is an idea from arXiv 2612.11850; the rules are ccx's own. Measured on real logs in
docs/research/2027-01-01-check-errors.md."""
from __future__ import annotations

import re
from collections.abc import Callable

from .safely import as_list
from .transcript import redact_words

ROOM = 400                             # characters of picked lines at most, on top of the end
END = 400                              # the shortest end a prompt shows (a retry's): what is in it is not picked
LINE, SCAN = 240, 1000                 # characters of a line that are quoted / looked at (one line can be megabytes)
MARK = "\n[...]\n"
LABEL = "Lines of its output that look like errors, with what follows them (counts in brackets are ccx's), then its end"
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ERROR = re.compile(r"^\s{0,8}(?:Caused by: |Exception in thread \"[^\"]{0,80}\" |\[ERROR\] +)?[\w.]{0,100}(?:Error|Exception|Exit|Interrupt)(?:: | \[\w+\]:|:?$)"    # ends a traceback
                    r"|(?i:\berror(?:\[\w{1,20}\]| \w{1,12})?:)"                         # compilers, `error TS2322:`
                    r"|\bpanicked at\b|\bnot ok \d|^\s*●\s|undefined reference to|^\[ERROR\] +\S+:\[?\d+")                    # Maven: a test's place, a file's
_NO_ERROR = re.compile(r"^\s*(?:ok \d|[✔✓√] |PASS\b|--- PASS)|(?i:\berrors?(?: \w+)?: *(?:0|no|none)\W*$)")     # its name may say `error:`
_MEANT = re.compile(r"^\s*not ok \d.*# *(?:todo|skip)", re.I)     # known to fail
_CONSOLE, _CONSOLE_END = re.compile(r"^\s*● Console$"), re.compile(r"^\s*(?:● (?!Console$)|Test Suites:|(?:PASS|FAIL) )")      # jest: what it printed
_GO = re.compile(r"^\s+\w+_test\.go:\d+: ")                      # an error only when its test failed (_kinds)
_GO_FAIL = re.compile(r"^[ \t]*--- FAIL: (\S+)", re.M)
_GO_AT = re.compile(r"^\s*(?:=== (?:RUN|NAME|CONT)|--- [A-Z]+:)\s+(\S+)")
_TEST = re.compile(r"^_+ ([^ _].*[^ _]) _+$|^(?:FAIL|ERROR): (\w+ \(.+\).*)$|^---- (.+) stdout ----$"
                   r"|^\s*[✖●]\s+(?!\d+ problems?\b)(.+?)(?: \([\d.]+m?s\))?$")
_NO_TEST = re.compile(r"^=+( |$)|^\s*(?:ok\s|✔|✖|failures:|test result:)")               # no test's own lines
_PYTEST = re.compile(r"^=+ (?:(FAILURES|ERRORS)|.+) =+$")          # in its failures only the `E` lines are the error
_TAP = re.compile(r"^\s*not ok \d+ ?-? ?(.*)")       # node --test without a terminal; what follows, up to `...`, is set in
_PLACE = re.compile(r"^\S+:\d+: \w|^\s*location: '.+:\d+|^\s*File \".+\", line \d+|^\s*(?:at|-->) .+:\d+|^\s+\S+\.\w+:\d+: ")
_PYTEST_LIST = re.compile(r"(?:SUB)?(?:FAILED|ERROR)\b.*::")     # its closing list: the errors are quoted from above it
_COUNT = re.compile(r"\(\d+ more kinds\)")
_VARIES = re.compile(r"\b[0-9a-f]{7,}\b|\d+|'[^']*'|\"[^\"]*\"|`[^`]*`", re.I)


def _cut(text: str, n: int) -> str:
    """The first `n` characters. A secret that goes past them is masked first: half of it would not be known as one by
    whoever masks what is left. One that is whole is left to them."""
    if len(text) <= n:
        return text
    full = redact_words(text)
    return text[:n] if full.startswith(redact_words(text[:n])) else full[:n]


def _is_error(line: str, in_pytest: bool) -> bool:
    return line.startswith("E  ") or not in_pytest and not _PYTEST_LIST.match(line) and bool(_ERROR.search(line))


def _tap(lines: list[str], i: int) -> tuple[list[str], int]:
    """(the error's first lines, where the block ends) of the failed test at `i`. Its name when it has no more to say."""
    j = i + 1
    while j < len(lines) and (not lines[j] or lines[j].startswith("  ")) and lines[j].strip() != "...":
        j += 1
    at = next((k for k in range(i + 1, j) if lines[k].lstrip().startswith("error: ")), None)
    if at is None:
        return [lines[i]], j
    said = [x for x in lines[at:min(at + 8, j)] if x.strip() and not re.fullmatch(r"\s*error: [|>]-?", x)]
    return said[:4] or [lines[i]], j


def _kinds(text: str) -> list[dict]:
    """The kinds of error, those of a failed test first, else in the order they came: {test, place, said (the first one's
    first lines), also (first lines of others that read differently), n}. Two are one kind when only numbers, hashes and
    quoted text differ."""
    lines = [_cut(x.rstrip(), SCAN) for x in text.split("\n")]

    def goes_on(line: str) -> bool:                    # still the same error, one that pytest did not print
        return not (_GO.match(line) or _GO_AT.match(line) or _NO_TEST.match(line) or _is_error(line, in_pytest))
    failed_go = set(_GO_FAIL.findall(text))
    found: dict[str, dict] = {}
    test, go, in_pytest, i = "", "", False, 0
    while i < len(lines):
        line = lines[i]
        if section := _PYTEST.match(line):
            in_pytest = bool(section[1]) and "\nE  " in text        # --tb=native prints none
        if at := _GO_AT.match(line):
            go = at[1]
        if not line.startswith("E  ") and _NO_ERROR.search(line) or _MEANT.match(line) or _CONSOLE.match(line):
            end = (next((k for k in range(i + 1, len(lines)) if _CONSOLE_END.match(lines[k])), i + 1) if _CONSOLE.match(line)
                   else _tap(lines, i)[1] if _MEANT.match(line) else i + 1)
            test, i = "", end
            continue
        named = _TEST.match(line)
        if named and not (line.lstrip().startswith("●") and not any(_ERROR.search(x) for x in lines[i + 1:i + 5])):
            test, i = next(g for g in named.groups() if g), i + 1
            continue
        if _NO_TEST.match(line):
            test = ""
        in_go, tap = go in failed_go and bool(_GO.match(line)), _TAP.match(line)
        if not (in_go or tap or _is_error(line, in_pytest)):
            i += 1
            continue
        pytest = line.startswith("E  ")                # pytest marks every line of an error with E
        if tap:
            said, j = _tap(lines, i)
            test = tap[1] if said != [line] else ""
        else:
            said, j = [line], i + 1
            while (j < len(lines) and len(said) < 4 and not _TEST.match(lines[j])
                   and (lines[j].startswith("E") if pytest else j < i + 6 and goes_on(lines[j]))):
                if lines[j].removeprefix("E" if pytest else "").strip():
                    said.append(lines[j])
                j += 1
            while pytest and j < len(lines) and lines[j].startswith("E"):
                j += 1
        near = lines[j:j + 12] if pytest else [line, *lines[i + 1:i + 6], *reversed(lines[max(0, i - 8):i])]
        place = next((x.strip() for x in near if _PLACE.match(x)), "")
        kind = found.setdefault(_VARIES.sub("#", said[0].strip())[:120],
                                {"test": go if in_go else test, "place": "" if place in line else _cut(place, 160),
                                 "said": [_cut(x, LINE) for x in said], "also": [], "n": 0,
                                 "of_a_test": bool(pytest or in_go or test or tap)})
        kind["n"] += 1
        other = _cut(said[0], LINE)
        if kind["n"] > 1 and len(kind["also"]) < 5 and other not in (kind["said"][0], *kind["also"]):
            kind["also"].append(other)
        test, i = "", j                                # the next error is not surely this test's
    # a build or another program may print errors of its own before the tests begin: they are not why a test failed
    return sorted(found.values(), key=lambda k: not k["of_a_test"])


def plain(text) -> str:
    return _ANSI.sub("", str(text or "")).replace("\r\n", "\n").strip()


def errors(output: str, tail: str) -> list[dict]:
    """What to quote of a failed check's output in front of its end (`tail`, as recorded), at most ROOM characters: for
    each kind of error {said: its lines, at: its test and place}. [] when the end says as much or none is recognised."""
    end = plain(tail)[-END:]
    kinds = [k for k in _kinds(plain(output)) if k["said"][0] not in end]
    room, out = ROOM - 20, []                          # 20: "(n more kinds)"
    for k in kinds:
        head = _cut(k["test"], 160) + (f" ({k['n']} like this)" if k["n"] > 1 else "")
        full = {"at": "\n".join(filter(None, [head.strip(), k["place"]])), "said": "\n".join(k["said"])}
        less = {"at": "\n".join(filter(None, [_cut(head.strip(), 80), _cut(k["place"], 80)])), "said": "\n".join(_cut(x, 80) for x in k["said"][:3])}
        short = {"at": _cut(k["place"], 80), "said": _cut(k["said"][0], 160)}
        part = next((x for x in ((full, short) if out else (full, less, short)) if len(x["at"]) + len(x["said"]) < room), None)
        if not part:
            break
        out.append(part)
        room -= len(part["at"]) + len(part["said"]) + 2
    if left := len(kinds) - len(out):
        return [*out, {"at": "", "said": f"({left} more kinds)"}]
    for other in [x for k in kinds for x in k["also"]]:
        if len(other) < room and other not in end:
            out.append({"at": "", "said": other})
            room -= len(other) + 1
    return out


def front(check: dict, end: str) -> str:
    """The picked lines of a check's record as text, without those that `end`, the part shown next to them, has too
    (and then without the count of the rest, which may be in it as well)."""
    picked = [x for x in as_list(check.get("errors")) if isinstance(x, dict) and x.get("said")]
    new = [x for x in picked if str(x["said"]).split("\n")[0] not in end]
    if len(new) < len(picked):
        new = [x for x in new if not _COUNT.fullmatch(str(x["said"]))]
    return "\n".join("\n".join(filter(None, [str(x.get("at") or ""), str(x["said"])])) for x in new)


def said(check: dict, end: int, mask: Callable[[str], str] = str) -> tuple[str, str]:
    """(what the text is, the text) of a check's record for a prompt: the cases that are new since before the work when
    only those count, or the last `end` characters with the picked error lines in front. `mask` takes out what its
    reader is not to see, before anything is cut."""
    if check.get("retry_tail"):
        return "What is new since before the work", mask(str(check["retry_tail"]))[-end:]
    shown = mask(str(check.get("tail") or "")).strip()[-end:]
    if picked := front(check, plain(shown)):
        return LABEL, mask(picked) + MARK + shown
    return "The end of its output", shown
