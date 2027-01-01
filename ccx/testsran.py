"""Did the tests of an acceptance command that passed really run (#2314)? Three answers: they ran, they did not, or nothing shows
it. Only the first is a passed check; the other two wait for somebody to look (assessment.check_status: "unconfirmed").

It goes by what the command printed. What a shell makes of `&&`, `|` or a redirect is not worked out here: a report that is not in
the output is not known, and not known is never a pass. (What the tested code prints can look like a report: docs/check-counts.md.) A command that does not say it runs tests (a build, a linter, `python
check.py`) is taken at its exit code, unless all it printed is a report of no test.
And a report that says a test failed is no pass either, whatever the exit code: `pytest -q | tail -5` ends with tail's 0."""
from __future__ import annotations

import re
from typing import NamedTuple

from .coverage import ONLY_LISTS, drop_redirects, parts_of, asked, only_tests
from .testrules import is_test_file

NOTE = "its pass says nothing about the work: give the check a command that runs the tests"
NOTE_UNKNOWN = ("nobody can tell from it whether the tests ran: look at the work and say so, or give the check a command that "
                "prints its result (no -qq, no redirect to a file)")
NOTE_FAILED = ("something in the command hides the exit code of the tests, such as `| tail`, `|| true` or `; echo done`: look at the "
               "failure, and give the check the test command alone, or `set -o pipefail` before a pipe. Or a second try of the tests "
               "passed: then look at the first")
NOT_SEEN = "the output of the acceptance command does not show that any test ran"


class Answer(NamedTuple):
    ran: str                          # "yes", "no", "unknown"; "" when the command does not say it runs tests
    why: str = ""                     # for "no" and "unknown"


# ---- does it say it runs tests? -----------------------------------------------------------------------------------
_RUNNERS = {"pytest", "py.test", "unittest", "nose2", "nosetests", "tox", "nox", "jest", "vitest", "mocha", "jasmine", "karma", "ava",
            "playwright", "cypress", "rspec", "phpunit", "pest", "ctest", "bats", "prove", "gotestsum", "nextest"}
# these run tests when one of their targets is called so: `make test`, `./gradlew clean test`
_TARGETS = {"make", "gmake", "just", "task", "rake", "mvn", "mvnw", "gradle", "gradlew", "sbt", "bazel", "nx", "turbo", "lein", "xcodebuild"}
_CHECK_IS_TEST = {"make", "gmake", "gradle", "gradlew"}            # where the target `check` runs the tests
# and these when what they are told to do is: the first word after them that is not one of _BETWEEN. `cargo test`, `npm run test:unit`,
# not `npm run lint tests` or `ng build --configuration test`. Behind the name of a workspace it may be any word
_TOLD = {"npm", "pnpm", "yarn", "bun", "deno", "cargo", "go", "dotnet", "rails", "swift", "flutter", "dart", "mix", "composer", "ng",
         "react-scripts", "zig", "hatch", "manage.py", "artisan", "django-admin", "django", "pdm", "pixi", "poe", "uv", "poetry", "stack",
         "cabal", "moon", "lerna"}
_BETWEEN = {"run", "run-script", "task", "exec", "watch", "miri", "llvm-cov", "hack", "env"}
_SPACES = {"workspace", "workspaces", "foreach", "recursive"}
_WORD = re.compile(r"(?!(?:lint|format|fmt|type-?check):)(?:[\w.:-]*[:_-])?tests?(?:[:_-](?!prepare)[\w:-]*)?", re.I)
_TASK = re.compile(r"(?!\S*(?:assemble|compile|process|package|lint)[A-Z])(?:\S*:)?(?:test(?!Classes)[A-Z]\w*|\w+Tests?|connected\w*Check)")  # Gradle: `:app:testDebugUnitTest`
_VALUE_NEXT = {"-C", "--prefix", "--cwd", "--dir", "-f", "--file", "-p", "--project", "-w", "--workspace", "--filter", "-F", "--bin",
               "--group", "--with", "--extra", "--python", "--loglevel", "--package", "--resolver", "--environment"}
# they only start the command that comes after them (and `uv run`); the first one is told a time before that
_STARTS = {"timeout", "gtimeout", "nice", "nohup", "stdbuf", "sudo", "xvfb-run", "npx", "bunx", "pnpx", "uvx"}
_RUN_IT = {"uv", "poetry", "pdm", "pipenv", "hatch", "pixi", "rye", "bundle"}
_SCRIPTS = {"python", "python3", "py", "node", "bash", "sh", "zsh", "dash", "ruby", "perl", "php", "pwsh", "powershell", "tsx", "ts-node"}
_SHELLS = {"bash", "sh", "zsh", "dash", "cmd", "pwsh", "powershell"}
_NO_FILE = {"-m", "-c", "-e", "--check", "--eval"}                # what comes after one of these is not a script that is run
_NAMED = re.compile(r"(?:^|[_.-])tests?(?=[_.-]|$)", re.I)
# what these are told is no test run, whatever it is called
_NO_RUN = {"pip", "pip3", "grep", "rg", "findstr", "echo", "printf", "cat", "type", "ls", "dir", "which", "where", "command", "git", "sed",
           "awk", "rm", "del", "cp", "mv", "mkdir", "touch", "test", "[", "[[", "export", "set", "cd", "pushd", "head", "tail",
           "tee", "apt", "apt-get", "brew", "source", "."}
_GETS = {"install", "add", "remove", "uninstall", "ci"}             # said to one of these, right after its name
_GETTERS = {"npm", "pnpm", "yarn", "bun", "pip", "pip3", "uv", "poetry", "pdm", "pixi", "conda", "gem", "cargo", "composer", "dotnet", "tool"}
_BEFORE = {"(", "{", "!", "if", "then", "do", "else", "elif", "while", "until", "time", "call", "exec", "nice", "env"}


def _name(tok: str) -> str:
    return re.sub(r"\.(?:exe|cmd|bat|ps1)$", "", tok.strip("()").rsplit("/", 1)[-1].lower())


def _script(tok: str) -> bool:
    """A program or script called like a test: test_x.py, ./run-tests, tests/run.sh."""
    base = tok.rsplit("/", 1)[-1]
    return ("/" in tok or "." in base) and bool(_NAMED.search(base) or is_test_file(tok))


def _words(toks: list[str]) -> list[str]:
    """Without the options, and without what belongs to one of them."""
    return [t for before, t in zip(["", *toks], toks) if not t.startswith("-") and before not in _VALUE_NEXT]


def _started(toks: list[str]) -> list[str]:
    """The command that `timeout 60`, `uv run` and the like start, [] when there is none of them."""
    name, rest = _name(toks[0]), toks[1:]
    if name in _RUN_IT:
        if not (rest := rest[next((i + 1 for i, t in enumerate(rest) if t in ("run", "exec")), len(rest)):]):
            return []
    elif name not in _STARTS:
        return []
    while rest and rest[0].startswith("-"):
        rest = rest[2 if rest[0] in _VALUE_NEXT or name == "timeout" and rest[0] in ("-k", "-s") else 1:]
    return rest[1:] if name.endswith("timeout") else rest


def bare(toks: list[str]) -> list[str]:
    """The command itself: without brackets, `X=1`, `env`, `time`, and what only starts it."""
    toks = [x for t in toks if (x := t.strip("()"))]
    while toks:
        if toks[0] in _BEFORE or re.match(r"\w+=", toks[0]):
            env, toks = toks[0] in ("env", "nice", "time"), toks[1:]
            while env and toks and toks[0].startswith("-"):
                toks = toks[2 if toks[0] in ("-u", "--unset", "-C", "--chdir", "-n") else 1:]
        elif got := _started(toks):
            toks = got
        else:
            break
    return toks


def _runs_tests(toks: list[str]) -> bool:
    toks = [x for t in drop_redirects(toks) if (x := t.strip("()"))]
    while toks and (toks[0] in _BEFORE or re.match(r"\w+=", toks[0])):
        toks = toks[1:]
    if not toks or _name(toks[0]) in _NO_RUN:
        return False
    if _name(toks[0]) == "find":
        return any(_runs_tests(toks[i + 1:]) for i, t in enumerate(toks) if t in ("-exec", "-execdir"))
    if (sh := next((i for i, t in enumerate(toks) if _name(t) in _SHELLS), None)) is not None and (         # `docker exec x sh -c "..."` too
            at := next((i for i, t in enumerate(toks) if i > sh and re.fullmatch(r"-\w*c|/c|-Command", t, re.I)), 0)):
        return named(" ".join(toks[at + 1:]))
    if _script(toks[0]) or (then := _started(toks)) and _runs_tests(then):
        return True
    words = _words(toks)
    if any(w in _GETS and (_name(words[i]) in _GETTERS or words[i - 1:i] == ["workspace"]) for i, w in enumerate(words[1:])):
        # `npm install jest`, `yarn workspace web add jest`, not `cargo test add`
        return False
    for i, t in enumerate(toks):
        name, rest = _name(t), toks[i + 1:]
        if name in _RUNNERS or name == "node" and "--test" in rest:
            return True
        if name in _TARGETS and any(_WORD.fullmatch(w) or w == "check" and name in _CHECK_IS_TEST
                                    or name in ("gradle", "gradlew") and (w.endswith(":check") or _TASK.fullmatch(w)) for w in _words(rest)):
            return True
        if name in _TOLD:
            told = [w for w in _words(rest) if not w.startswith("+") and w not in _BETWEEN and not (name == "zig" and w == "build")]
            if any(_WORD.fullmatch(w) for w in (told if _SPACES & set(told[:1]) else told[:1])) or name in ("npm", "pnpm") and told[:1] == ["t"]:
                return True
        if name in _SCRIPTS or re.fullmatch(r"python\d[\d.]*", name):
            first = next((x for before, x in zip([t, *rest], rest) if before not in ("-X", "-W")
                          and (not x.startswith("-") or x in _NO_FILE)), "-")
            if not first.startswith("-") and _script(first):
                return True
    return False


def named(cmd: str) -> bool:
    """Does one of its simple commands say that it runs tests?"""
    return any(_runs_tests(toks) for toks in parts_of(cmd))


# ---- what does its output say? ------------------------------------------------------------------------------------
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_LONG = 1000                                                    # no line of a report is longer; a longer one is not looked at
# the last line of a pytest run: "=== 3 passed, 1 skipped in 0.12s ===", bare with -q
_BY = r"^(?:[^\s:]{1,80}(?:[: ][\w:-]{1,80})?: ?|\S{1,80} +\| ?)?"         # `web:test: `, `app-1  | `: whose line it is, when several run at once
_PYTEST = re.compile(_BY + r"(?:=+ )?(?:no tests (?:ran|collected)|\d+(?:/\d+)? tests? collected|[1-9]\d* (?:passed|failed|skipped|deselected|"
                     r"xfailed|xpassed|errors?))(?:, [^\n]*?| \([^\n]*?)? in \d[\d.]*s\b[^\n]*$", re.M)
_PYTEST_RAN = re.compile(r"\b[1-9]\d* (?:passed|failed|xfailed|xpassed|errors?)\b")
# its line of marks, one a test, which is all that -qq leaves. Not there with -s, so what a test prints cannot look like it
_MARKS = re.compile(r"^(?:\S+ )?s*[.xXFE][.sxXFE]* +\[ *(?:\d+%|\d+/\d+)\]$|^[^\s:]+::[^\n]* (?:PASSED|FAILED|XFAIL|XPASS)\b[^\n]*\[ *\d+%\]$", re.M)
_UNITTEST = re.compile(_BY + r"Ran (\d+) tests? in [^\n]*\n(?:[^\n]*\n)?" + _BY[1:] + r"(?:OK|FAILED|NO TESTS RAN)\b(?:[^\n]*\bskipped=(\d+))?", re.M)
# how other runners end their report: the number that ran, and after it the number of those that were skipped, where it is part of the first
_REPORTS = [re.compile(_BY + x, re.M) for x in (
    r" *Tests:? +(?:\d+ [a-z]+(?:, | \| ))*([1-9]\d*) (?:passed|failed)\b",                      # jest, vitest, pest
    r" *([1-9]\d*) (?:passing|failing)\b",                                                       # mocha, cypress
    r" *([1-9]\d*) (?:passed|flaky) \(",                                                         # playwright
    r" *([1-9]\d*) tests? passed$",                                                              # ava
    r" *([1-9]\d*) pass$",                                                                       # bun
    r"ok \| ([1-9]\d*) passed",                                                                  # deno
    r"test result: \w+\. (?:0 passed; )?([1-9]\d*) (?:passed|failed)",                           # cargo test
    r" *Summary \[[^\n]*\] +\d+(?:/\d+)? tests? run: ([1-9]\d*) passed",                         # cargo nextest
    r"(\d+) examples?, \d+ failures?(?:, (\d+) pending)?",                                       # rspec
    r"(\d+) specs?, \d+ failures?(?:, (\d+) pending)?",                                          # jasmine
    r"(\d+) (?:runs|tests), \d+ assertions, \d+ failures, \d+ errors(?:, \d+ pendings, \d+ omissions)?(?:, (\d+) skips)?",   # ruby
    r"OK \(([1-9]\d*) tests?, ", r"Tests: (\d+), Assertions: \d+(?:[^\n]*Skipped: (\d+))?",      # phpunit
    r" *\d+/\d+ Test +#\d+: [^\n]* Passed +()[\d.]+ sec",                                        # ctest
    r"Files=\d+, Tests=([1-9]\d*)",                                                              # prove
    r"\t? *Executed (\d+) tests?, with (?:(\d+) tests? skipped and )?",                          # swift
    r"\d\d:\d\d \+([1-9]\d*)(?: ~\d+)?(?: -\d+)?: ",                                             # dart, flutter
    r"\[  PASSED  \] ([1-9]\d*) tests?",                                                         # googletest
    r"(?:\d+ (?:doctests?|propert(?:y|ies)), )*(\d+) tests?, \d+ failures?(?:, (\d+) (?:skipped|excluded))?(?:, (\d+) skipped)?",                            # mix, bats
    r"(?:[1-9]\d* properties, )?([1-9]\d*) doctests?, ",                                         # mix
    r"Ran ([1-9]\d*) tests containing \d+ assertions",                                          # lein
    r"\d+ of \d+ test suites? \(([1-9]\d*) of \d+ test cases?\) passed",                         # cabal
    r"DONE (\d+) tests?(?:, (\d+) skipped)?[^\n]* in \d",                                       # gotestsum
    r"All tests passed \([^\n]* in ([1-9]\d*) test cases?\)", r"\[doctest\] test cases: +\d+ \| +([1-9]\d*) passed",    # Catch2, doctest
    r"([1-9]\d*) passed; \d+ skipped; \d+ failed\.",                                            # zig
    r" +Passed: ([1-9]\d*)$",                                                                    # dotnet
    r"[^\w\n]*Test run with ([1-9]\d*) tests? (?:in \d+ suites? )?passed",   # swift
    r"All ([1-9]\d*) tests passed",                                                              # zig
    r"\[info\] Tests: succeeded ([1-9]\d*)", r"\[info\] Passed: Total (\d+), Failed \d+, Errors \d+, Passed \d+(?:, Skipped (\d+))?",     # sbt
    r"Executed ([1-9]\d*) out of \d+ tests?: ", r"//\S+ +(?:\(cached\) )?PASSED()\b",            # bazel
)] + [re.compile(x, re.M) for x in (
    r"Tests run: (\d+), Failures: \d+, Errors: \d+, Skipped: (\d+)",                             # maven
    r" > [^\n>]+ (?:PASSED|FAILED)()$",                                                          # gradle, when told to say so
    r"\bFailed: +\d+, Passed: +([1-9]\d*), ",                                                    # dotnet
    r"Executed ([1-9]\d*) of \d+\b[^\n]*(?:SUCCESS|\bsecs)",                                     # karma
    r'^\{[^\n]*"Action":"(?:pass|fail)"[^\n]*"Test":()"',                                        # go test -json
)]
_TAP = re.compile(_BY + r"ok \d+\b(?![^\n]*# *(?:skip|todo))(?: -)? *([^\n]*)$", re.M | re.I)
_TAP_PASS = re.compile(_BY + r"(?:#|ℹ) pass +([1-9]\d*)$", re.M)                                 # node, tape
_A_FILE = re.compile(r"\S+\.[cm]?[jt]sx?")                      # node counts a file that has no test in it as one that passed
_NODE_FILE = re.compile(_BY + r"(?:ok \d+ - |✔ )\S+\.[cm]?[jt]sx?(?: \([^\n]*\))?$", re.M)
_GO = re.compile(_BY + r"ok\s+\S+\s+(?:\(cached\)|[\d.]+s)(?![^\n]*no tests to run)", re.M)
_GO_LOUD, _GO_RAN = re.compile(r"^=== RUN ", re.M), re.compile(r"^ *--- (?:PASS|FAIL): ", re.M)


def _more(m: re.Match) -> bool:
    ran, *skipped = m.groups()
    return not ran or int(ran) > sum(int(x or 0) for x in skipped)


def _one_ran(text: str) -> bool:
    """Does a report in it say that at least one test ran?"""
    if any(_PYTEST_RAN.search(x) for x in _PYTEST.findall(text)) or _MARKS.search(text) or any(map(_more, _UNITTEST.finditer(text))):
        return True
    if any(_more(m) for x in _REPORTS for m in x.finditer(text)):
        return True
    if passed := _TAP_PASS.findall(text):
        return sum(map(int, passed)) > len(_NODE_FILE.findall(text))
    if any(not _A_FILE.fullmatch(what) for what in _TAP.findall(text)):
        return True
    return bool(_GO.search(text) and (_GO_RAN.search(text) or not _GO_LOUD.search(text)))


_FAILED = re.compile(_BY + r"(?P<said>" + "|".join((
    r"(?:=+ )?(?:\d+ [a-z]+, )*[1-9]\d* (?:failed|errors?)(?:, [^\n]*?| \([^\n]*?)? in \d[\d.]*s\b",            # pytest
    r"(?:FAILED|ERROR) \S+\.\w+::\S", r"!+ Interrupted: [1-9]\d* errors? during collection",       # what its -qq leaves
    r"(?:\S+ )?(?=[.sxX]*[FE])[.sxXFE]+ +\[ *(?:\d+%|\d+/\d+)\]$", r"[^\s:]+::[^\n]* (?:FAILED|ERROR) +\[ *(?:\d+%|\d+/\d+)\]$",
    r"FAILED \([a-z ]+=\d",                                                                      # unittest
    r" *Tests:? +(?:\d+ [a-z]+(?:, | \| ))*[1-9]\d* failed\b", r" *[1-9]\d* failing$",           # jest, vitest; mocha
    r" *Test (?:Suites|Files):? +(?:\d+ [a-z]+(?:, | \| ))*[1-9]\d* failed\b", r" *Errors +[1-9]\d* errors?$",  # a file that did not load
    r" *--- FAIL: ", r"(?<![^\n])FAIL$", r"test result: FAILED\.", r"not ok \d+\b(?![^\n]*# *(?i:skip|todo))",         # go (its last line too), cargo, TAP
    r"(?:#|\u2139) (?:fail|cancelled) +[1-9]", r"(?:\d+ (?:examples?|specs?|(?:doc)?tests?|propert(?:y|ies)), )+[1-9]\d* failures?\b",   # node; rspec, jasmine, bats, mix
    r"\d+ examples?, \d+ failures?,[^\n]* [1-9]\d* errors? occurred",                            # rspec
    r"(?:\[ERROR\] +)?Tests run: \d+, Failures: (?:[1-9]|0, Errors: [1-9])", r"[1-9]\d* tests? completed, [1-9]\d* failed\b",   # maven, gradle
    r"[^\n>]+(?: > [^\n>]+)+ FAILED$",                                                                # gradle, when told to say so
    r"(?:Failed! +- )?Failed: +[1-9]\d*, Passed: ", r" +Failed: [1-9]\d*$", r"\[  FAILED  \] [1-9]",             # dotnet, googletest
    r" +[1-9]\d* failed$", r" *[1-9]\d* errors? (?:was|were) not a part of any test", r" *[1-9]\d* tests? failed$", r" *[1-9]\d* fail$", r"FAILED \| \d+ passed",    # playwright, ava, bun, deno
    r"FAIL\t\S+", r"DONE \d+ tests?,[^\n]* [1-9]\d* (?:failure|error)s?\b", r'\{[^\n]*"Action":"fail"',       # go (a package), gotestsum, go test -json
    r" *Summary \[[^\n]*\] +\d+(?:/\d+)? tests? run: [^\n]*\b[1-9]\d* (?:(?:exec )?failed|timed out)\b",                # cargo nextest
    r"\d+ (?:runs|tests), \d+ assertions, (?:[1-9]|\d+ failures, [1-9])",                       # ruby
    r"Tests: \d+, Assertions: \d+, (?:Errors|Failures): [1-9]",                                 # phpunit
    r"\d+% tests passed, [1-9]\d* tests failed", r"Result: FAIL$",                              # ctest, prove
    r"\t? *Executed \d+ tests?, with (?:\d+ tests? skipped and )?[1-9]\d* failures?\b", r"[^\w\n]*Test run with \d+ tests? [^\n]*\bfailed\b",   # swift
    r"\d\d:\d\d \+\d+(?: ~\d+)? -[1-9]\d*: ",                                                   # dart, flutter
    r"\[info\] Tests: succeeded \d+, failed [1-9]", r"\[error\] (?:Failed|Error): Total \d+, ", r"\[\w+\] \*\*\* [1-9]\d* \w+ (?:FAILED|ABORTED) \*\*\*",            # sbt
    r"[^\n]*\bExecuted \d+ of \d+ \([1-9]\d* FAILED\)", r"//\S+ +(?:FAILED (?:in|TO BUILD)|TIMEOUT in)\b", r"Executed \d+ out of \d+ tests?: [^\n]*\b[1-9]\d* fails?\b",                     # karma, bazel
    r"[1-9]\d* failures, \d+ errors\.", r"0 failures, [1-9]\d* errors\.",                          # lein
    r"(?P<some>\d+) of (?!(?P=some) )\d+ test suites? \(", r"\d+ passed; \d+ skipped; [1-9]\d* failed\.",         # cabal, zig
    r"(?:\[doctest\] )?test cases: +\d+ \|(?: +\d+ passed \|)? +[1-9]\d* failed\b(?! as expected)",  # doctest, Catch2
)) + ")", re.M)

def one_failed(text: object) -> bool:
    """Does a report in it say that a test failed? Of a runner that is not known here: no."""
    return bool(_FAILED.search(_seen(str(text or ""))))


def _none(text: str) -> list[str]:
    """The reports of pytest and unittest in it that say no test ran."""
    return [*(x.strip("= ")[:80] for x in _PYTEST.findall(text) if not _PYTEST_RAN.search(x)),
            *("0 tests" for m in _UNITTEST.finditer(text) if m[1] == "0")]


def _last_only(cmd: str, out: str, err: str) -> str:
    """For one plain run of pytest or unittest: its own report, without what the tests printed before it or beside it."""
    own = any(_name(t) == "unittest" for toks in parts_of(cmd) for t in toks)
    for stream in (err, out) if own else (out, err):                    # where it writes its report comes first
        if found := [*(_UNITTEST if own else _PYTEST).finditer(stream)]:
            return found[-1][0] + stream[found[-1].end():].split("\n")[0]          # to the end of its line
    return f"{out}\n{err}"


def _seen(text: str) -> str:
    """Without colours, and without a line too long to be one of a report."""
    return "\n".join(x for x in _ANSI.sub("", text).splitlines() if len(x) <= _LONG)


def answer(cmd: str, out: str = "", err: str = "") -> Answer:
    """See the module docstring. `out`, `err`: all that the command, which passed, printed."""
    out, err = _seen(out), _seen(err)
    tests, a = only_tests(cmd), asked(cmd)
    if a.lists and not a.runs:
        if tests:
            return Answer("no", ONLY_LISTS)
        return Answer("yes") if _one_ran(f"{out}\n{err}") else Answer("unknown", "the tests that the acceptance command names are only listed")
    text = _last_only(cmd, out, err) if tests and (a.runs, a.lists) == (1, 0) else f"{out}\n{err}"
    if _one_ran(text):
        return Answer("yes")
    none = _none(text)
    if tests and none and len(none) >= a.runs + a.lists:
        return Answer("no", f"the acceptance command ran no test ({none[-1]})")
    if none or named(cmd):
        return Answer("unknown", NOT_SEEN + (f" ({none[-1]})" if none else ""))
    return Answer("")


def _failed_anyway(cmd: str, out: str, err: str) -> str:
    """What a report in the output of a command that passed says of tests that failed, "" when none does. Of one plain run of
    pytest or unittest only its own report counts, as in `answer`; `! pytest` alone passes because a test fails."""
    from .transcript import without_keys
    runs = [toks for toks in parts_of(cmd) if _runs_tests(toks)]
    if runs and all([t for x in toks if (t := x.strip("()"))][:1] == ["!"] for toks in runs):
        return ""
    out, err, a = _seen(out), _seen(err), asked(cmd)
    text = _last_only(cmd, out, err) if only_tests(cmd) and (a.runs, a.lists) == (1, 0) else f"{out}\n{err}"
    found = _FAILED.search(text)
    return without_keys(text[found.start("said"):].split("\n", 1)[0]).strip("= ")[:80] if found else ""


def hides_a_failure(check: dict) -> bool:
    """Did this check end well although its report says that a test failed?"""
    return check.get("passed") is True and check.get("note") == NOTE_FAILED


def looked_at(cmd: str, out: str, err: str) -> dict:
    """What the record of a check that passed keeps of the answer: {} when tests ran or it does not say it runs any. `none_ran` or
    `unconfirmed` is why (assessment.not_seen_to_run reads them), `weak` the same for whoever only looks at that."""
    if failed := _failed_anyway(cmd, out, err):
        why = f"its report says that a test failed ({failed}), though the command ended with exit code 0"
        return {"unconfirmed": why, "weak": why, "note": NOTE_FAILED}
    said = answer(cmd, out, err)
    if said.ran not in ("no", "unknown"):
        return {}
    return {"none_ran" if said.ran == "no" else "unconfirmed": said.why, "weak": said.why, "note": NOTE if said.ran == "no" else NOTE_UNKNOWN}
