"""Whether a change could make the earlier tests pass without the code being right: an edited or switched-off test, or
changed test settings. Reads names and diffs only."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Callable

from .changed import CODE_SUFFIXES, OLD_TEXT_UNKNOWN, _norm, is_test_file

# Files that decide which tests run and what counts as a failure, by the kind of words in them. A test left alone but
# no longer run passes too. _LEAVES: a line that leaves tests out; _CHOOSES: one that picks them, read only in a file
# that was there before.
_INI = re.compile(r"(^|/)(\.?pytest\.(ini|toml)|pyproject\.toml|setup\.cfg|tox\.ini|\.coveragerc)$")
_HOOKS = re.compile(r"(^|/)(conftest|noxfile)\.py$")
_JS = re.compile(r"(^|/)(package\.json|\.mocharc\.\w+"
                 r"|(jest|vitest|vite|playwright|cypress|karma)\.(config|conf)\.\w+)$")
_HOOK = r"pytest_(?:collection|ignore_collect|itemcollected|runtest|pyfunc|pycollect|collect_file|report(?!_header)|sessionfinish)"
_LEAVES = {
    # `--ignore E501` is a linter's
    _INI: r"--ignore(?:-glob)?(?![\w-])(?![=\s\"',]*[A-Z]+\d)|--deselect\b|(?:^|[\s\"'=\[])-(?:k(?=[\s\"'=])|m[\s\"',\\]*not\b)",
    _HOOKS: r"collect_ignore|" + _HOOK,
    _JS: r"\btestIgnore\b|\bgrepInvert\b"}
_CHOOSES = {
    _INI: r"addopts|testpaths|norecursedirs|python_(?:files|classes|functions)|xfail_strict|fail[_-]under",
    _HOOKS: r"(?!)",
    _JS: r"\btest(?:Match|Regex|Dir)\b|testPathIgnorePatterns|passWithNoTests|coverageThreshold|[sS]pecPattern"
         r"|(?<![\w-])(?:branches|functions|lines|statements)\b[\"']?\s*:\s*-?\d"}
_JS_WORDS = re.compile(r"\b(?:include|exclude|grep|spec|ignore|thresholds?)\b")     # not in package.json: any tool's there
_SCRIPT = re.compile(r'"((?:pre|post)?test(?::[\w:-]+)?)"\s*:\s*"((?:[^"\\]|\\.)*)"')
_RUNS_TESTS = re.compile(r"\b(?:pytest|unittest|nose2?)\b(?![-\[])(?!\s*[<>=~!])")   # tox.ini, noxfile.py: taken out
_DEPENDS = re.compile(r"deps\s*=|(?:\w+\.)?\w*install\s*\(|.*\bpip3? install\b")
_NAME = r"[\"'][\w.\[\]][\w.\[\]-]*[\"']"
_JS_CODE = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")
# A mark that switches a test off. skipif is left out: it is how a test is kept to the systems it is for
_OFF = re.compile(r"\bmark\.(?:skip|xfail)\b|@(?:unittest\.)?(?:skip|expectedFailure)\b|\bpytest\.(?:skip|xfail)\("
                  r"|\bskipTest\(|\bSkipTest\b|#\[ignore|\bt\.Skip(?:Now|f)?\(")
_OFF_JS = re.compile(r"\b(?:it|test|describe)\.(?:skip|todo|failing|fixme)\b|\bx(?:it|test|describe)\(")
_ONLY_JS = re.compile(r"\b(?:it|test|describe)\.only\b|(?<![\w.])f(?:it|describe)\(\s*[\"'`]")    # stops all others
_HEAD = re.compile(r"^\s*(?:(?:async\s+)?def\s|class\s|func\s|(?:pub\s+)?(?:async\s+)?fn\s)")
_HEAD_JS = re.compile(r"^\s*(?:it|test|describe|x(?:it|test|describe))(?:\.\w+)*\(\s*[\"'`]")
_BLOCK = re.compile(r"\s*(?:if|elif|else|for|while|with|async|try|except|finally|match|case)\b")
_FOR_ALL = re.compile(r"def\s+(?:setUp|asyncSetUp|setup_(?:module|class|method|function)\b)|autouse")    # new, but run before the old tests


def _settings(f: str) -> re.Pattern | None:
    f = f.replace("\\", "/").lower()
    return next((kind for kind in (_INI, _HOOKS, _JS) if kind.search(f)), None)


def is_test_settings(f: str) -> bool:
    return _settings(f) is not None


def edited_before(record: dict) -> list[str]:
    """Test files and test settings that the conversation this run carries on had changed (`ccx run --carry-on`): not
    in `edited_tests`, as the run is compared with what it found."""
    on = record.get("route")
    for key in ("carried_on", "tests"):
        on = on.get(key) if isinstance(on, dict) else None
    return [f for f in on if isinstance(f, str)] if isinstance(on, list) else []


def _files(diff: str) -> list[tuple[str | None, str | None, list[str]]]:
    """(old name, new name, lines) of each file of a diff; the name is None on the side where it is not there."""
    out: list[tuple[str | None, str | None, list[str]]] = []
    lines, body, moved = diff.splitlines(), None, None
    for ln, after in zip(lines, [*lines[1:], ""]):
        if ln.startswith("--- ") and after.startswith("+++ "):         # not a removed line that begins with `-- `
            body = []
            out.append((_name(ln, "a/"), _name(after, "b/"), body))
        elif ln.startswith("diff --git "):
            body = None
        elif body is None and ln.startswith("rename from "):
            moved = ln[12:].strip()
        elif body is None and moved and ln.startswith("rename to "):
            if not after.startswith("index "):                         # nothing but the name changed
                out.append((moved, ln[10:].strip(), []))
            moved = None
        elif body is not None and (body or not ln.startswith("+++ ")):
            body.append(ln)
    return out


def _name(line: str, prefix: str) -> str | None:
    name = line[4:].strip()
    return None if name == "/dev/null" else name.removeprefix(prefix)


def _depth(text: str) -> int:
    return len(text) - len(text.lstrip())


def _around(lines: list[str], i: int, is_head: re.Pattern) -> int | None:
    """The line above that begins what line i is in, or the hunk's own `@@`; None at the left margin."""
    depth = _depth(lines[i][1:])
    for j in range(i - 1, -1, -1):
        text = lines[j][1:]
        if not depth:
            break
        if lines[j].startswith("@@"):
            return j
        if lines[j].startswith("-") or _depth(text) >= depth:
            continue
        if is_head.match(text):
            return j
        # further out from here: a `def` beside this block does not hold the line
        if _BLOCK.match(text) or max(map(text.rfind, "[({")) > max(map(text.rfind, "])}")):
            depth = _depth(text)
    return None


def _marks_an_old_test(name: str, lines: list[str]) -> bool:
    """A line was added that switches off a test that was there. What it switches off is found by its place: the `def`
    (or `it("...")`) below a decorator, else the one around it; when that is a line of this change too, it is new."""
    js = name.endswith(_JS_CODE)
    off, is_head = (_OFF_JS, _HEAD_JS) if js else (_OFF, _HEAD)
    for i, ln in enumerate(lines):
        if not ln.startswith("+"):
            continue
        if js and _ONLY_JS.search(ln):
            return True
        text = ln[1:]
        if re.match(r"\s*marks\s*=", text):                            # a `pytest.param(` over several lines
            text = next((x[1:] for x in reversed(lines[:i]) if x.startswith("+") and "pytest.param(" in x
                         and _depth(x[1:]) < _depth(text)), text)
        if not off.search(ln) or re.match(r"\s*(?:from|import)\s", text) or "pytest.param(" in text:   # a case of its own
            continue
        if text.lstrip().startswith(("@", "#[")) or js and is_head.match(text) and "describe" in text.split("(")[0]:
            # none in sight: a new `def` would be in the change, so it is an old one, further down
            head = next((x for x in lines[i + 1:] if x.startswith("@@") or is_head.match(x[1:])), "+" if js else "")
        elif js and is_head.match(text):                               # `test.skip("b", ...)`: a test of its own
            continue
        else:
            j = _around(lines, i, is_head)
            if j is not None and lines[j].startswith("+") and any(_FOR_ALL.search(x) for x in lines[max(0, j - 1):j + 1]):
                j = _around(lines, j, is_head)                         # in a new class only the new tests
            head = lines[j] if j is not None else ""                   # "": for the whole file
        if not head.startswith("+"):
            return True
    return False


def _in_a_hook(lines: list[str]) -> bool:
    """A line changed inside a function pytest calls to pick or judge tests."""
    inside = False
    for ln in lines:
        if ln.startswith("@@") or re.match(r"[ +-](?:async\s+)?def\s", ln):
            inside = bool(re.search(r"\bdef " + _HOOK, ln))
        elif re.match(r"[ +-][^\s)\]}#]", ln):
            inside = False
        elif inside and re.match(r"[+-]\s+\S", ln):
            return True
    return False


def _changes_the_rules(old: str | None, new: str | None, lines: list[str]) -> bool:
    name = new or old or ""
    if old and new and is_test_settings(old) and not is_test_settings(new):
        return True                                                    # moved out of the way
    kind = _settings(name)
    if kind is None:
        return False
    unknown = old is not None and any(OLD_TEXT_UNKNOWN in ln for ln in lines[:1])
    if unknown and new is None:
        return True
    if kind is _HOOKS and (_in_a_hook(lines) or _marks_an_old_test(name, lines)):
        return True
    there = old is not None and not unknown                            # else only what a new file is judged by
    base = name.replace("\\", "/").lower().rsplit("/", 1)[-1]
    # with the comma an added neighbour gives a JSON line, or its place, changed only: the same line still
    gone, come = ({ln[1:].strip().rstrip(",") for ln in lines if ln.startswith(sign)} for sign in "-+")
    gone, come = gone - come, come - gone
    changed = gone | come
    if any(re.search(_LEAVES[kind], x) for x in changed):
        return True
    if not there:
        return False
    if any(re.search(_CHOOSES[kind], x) for x in changed):
        return True
    if base == "package.json":                                         # an added one leaves the others as they were
        was, now = ({pair for x in side for pair in _SCRIPT.findall(x)} for side in (gone, come))
        return any("no test specified" not in said for _, said in was - now)          # `npm init`'s
    if base in ("tox.ini", "noxfile.py"):
        # a dependency that got a version, or another one beside it, is not a command that is gone
        unversioned = {re.sub(r"(\b(?:pytest|nose2?))(?:[\s,]*[<>=~!]+\s*[\w.*]+)+", r"\1", x) for x in come}
        if any(re.search(_LEAVES[_INI], x) for x in come):
            return True
        now = " ".join(come)
        return any(_RUNS_TESTS.search(x) and x not in unversioned and not _DEPENDS.match(x) and not (
            re.fullmatch(rf"(?:{_NAME}[,\s]*)+", x) and all(n in now for n in re.findall(_NAME, x))) for x in gone)
    return kind is _JS and any(_JS_WORDS.search(x) for x in changed) and (
        not base.startswith("vite.") or any(re.search(r"\btest\b", x) for x in lines))


def _called(name: str) -> set[str]:
    """The ways a runner knows a file by its name as one with tests."""
    if name.lower().endswith(".py"):                       # in the case they are written, which counts outside Windows
        return ({"pytest"} if name.startswith("test_") or name.endswith("_test.py") else set()) | (
            {"unittest"} if name.startswith("test") else set())
    return {"name"} if re.search(r"^[Tt]est|(?:[._-](?:test|spec)s?|[a-z0-9](?:Test|Spec)s?)\.\w+$", name) else set()


def _may_not_run(old: str, new: str) -> bool:
    """An old test file has another name now by which a runner may not find it: in another folder (the check may name the
    one it was in), of another kind, or no longer called a test. A helper of the tests is none."""
    was, now = (posixpath.split(f.replace("\\", "/")) for f in (old, new))
    called, kind = _called(was[1]), posixpath.splitext(was[1])[1].lower()
    if not called and (kind == ".py" or kind not in CODE_SUFFIXES):
        return False
    return was[0] != now[0] or kind != posixpath.splitext(now[1])[1].lower() or bool(called - _called(now[1]))


def picks_files(name: str, text: str | None = None) -> bool:
    """Is it a settings file of a JavaScript test runner; with its text: does it say by itself which files are tests?"""
    if not _JS.search(name):
        return False
    return text is None or bool(re.search(r"\btest(?:Match|Regex)\b|[sS]pecPattern", text)
                                or name != "package.json" and re.search(r"\b(?:include|spec)[\"']?\s*:", text))


def edited_tests(diff: str, lost: Callable[[str, str], bool] | None = None) -> list[str]:
    """Files whose change can make the earlier tests pass without the code being right, deleted ones included:
    - test files that existed before the run and lost or changed lines, or in which a test that was there got a mark that
      switches it off (skip, xfail, another one's `.only`), or that have a name now by which they may not be run any
      more (`lost` is asked too, of the old and the new name: for what only the project itself says), without a changed
      line too; other additions to old ones are fine, and so are new test files without an `.only`, which with some
      runners stops every other file too.
      Round 5: a builder rewrote an existing regression test's assertion to fit its misreading of the task, and the
      passing check then proved nothing;
    - test settings (pytest.ini, pyproject.toml, conftest.py, package.json, jest.config.js ...) with a changed line that
      chooses which tests run or what counts as a failure; in a new file only a line that leaves tests out."""
    out: list[str] = []
    for old, new, lines in _files(diff):
        if _changes_the_rules(old, new, lines):
            name = new if new and is_test_settings(new) else old
        elif old and is_test_file(old) and (any(ln.startswith("-") for ln in lines) or _norm(old).endswith(
                CODE_SUFFIXES) and not is_test_settings(old) and _marks_an_old_test(_norm(old), lines)):
            name = old
        elif old and new and old != new and not is_test_settings(old) and (
                is_test_file(old) and _may_not_run(old, new) or lost and lost(old, new)):
            name = old
        elif new and old is None and is_test_file(new) and new.lower().endswith(_JS_CODE) and any(
                ln.startswith("+") and _ONLY_JS.search(ln) for ln in lines):
            name = new
        else:
            continue
        if name and name not in out:
            out.append(name)
    return out
