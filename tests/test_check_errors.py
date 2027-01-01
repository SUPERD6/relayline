"""What a retry, a reviewer and a relay are told about a failed check: its errors, not just the end of its output."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ccx import checkerrors, relaypack, review  # noqa: E402
from ccx.workspace import run_check  # noqa: E402
from test_adapters import AdapterEnv  # noqa: E402


def pytest_log(kinds: int, same: int = 1) -> str:
    """The shape of a real pytest log: the errors first, then a closing list cut to the terminal's width."""
    out, names = ["=" * 30 + " FAILURES " + "=" * 30], []
    for k in range(kinds):
        for n in range(same):
            name = f"test_kind{k}_{n}"
            names.append(name)
            out += [f"{'_' * 20} {name} {'_' * 20}", "", f"    def {name}():", *["        prepare()"] * 12,
                    f">       assert total_{'abcdefghij'[k]}({n}) == {n + 1}",
                    f"E       assert {n} == {n + 1}", f"E        +  where {n} = total_{'abcdefghij'[k]}({n})", "",
                    f"tests/test_x.py:{40 + n}: AssertionError"]
            if k:                                  # another first line, so another kind
                out[-4] = f"E       KeyError: no total_{'abcdefghij'[k]}"
    out += ["=" * 25 + " short test summary info " + "=" * 25,
            *[f"FAILED tests/test_x.py::{n} - Asse..." for n in names], f"{len(names)} failed, 200 passed in 9.12s"]
    return "\n".join(out) + "\n"


def picked(log: str) -> str:
    """The picked lines alone."""
    tail = log[-800:]
    return checkerrors.front({"errors": checkerrors.errors(log, tail)}, log[-400:])


def told(log: str, end: int = 400) -> str:
    """What a prompt that shows the last `end` characters says of a check that ended with this output."""
    tail = log[-max(end, 800):]
    return checkerrors.said({"tail": tail, "errors": checkerrors.errors(log, tail)}, end)[1]


NODE = "\n".join(["✔ adds (0.4ms)"] * 5 + ["ℹ tests 41", "ℹ pass 40", "ℹ fail 1", "", "✖ failing tests:", "",
                 "test at test/sum.test.js:7:1", "✖ rounds down (1.2ms)",
                 "  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:", "", "  3 !== 2", "",
                 "      at TestContext.<anonymous> (/w/test/sum.test.js:8:10)"]
                 + [f"      at async Test.run (node:internal/test_runner/test:{n}:25)" for n in range(20)]
                 + ["    generatedMessage: true,", "    operator: 'strictEqual'", "  }"])
GO = "\n".join(["--- FAIL: TestSum (0.00s)", "    sum_test.go:9: got 3, want 2"]
               + [f"ok  \tw/pkg{n}\t0.01s" for n in range(60)] + ["FAIL"])
RUST = "\n".join(["running 60 tests"] + [f"test ok_{n} ... ok" for n in range(60)]
                 + ["---- rounds stdout ----", "thread 'rounds' panicked at src/lib.rs:9:5:",
                    "assertion `left == right` failed", "  left: 3", " right: 2", "", "failures:", "    rounds", ""]
                 + ["note: something long about how to run it again"] * 20)
JEST = "\n".join(["FAIL ./sum.test.js", "  ● Console", "", "    console.error", "      Error: printed by the test on purpose", "",
                  "      at log (sum.test.js:2:9)", "", "  ● sum › adds", "", "    expect(received).toBe(expected) // Object.is equality", "",
                  "    Error: expected 3, got 4", "", "      at Object.<anonymous> (sum.test.js:5:20)", ""]
                 + [f"PASS ./t{n}.test.js" for n in range(60)] + ["Tests:       1 failed, 60 passed, 61 total"])
JAVA = "\n".join(["Exception in thread \"main\" java.lang.IllegalStateException: no rows", "\tat app.Main.run(Main.java:12)",
                  "Caused by: java.io.IOException: disk is full", "[ERROR] /w/src/Calc.java:[4,7] cannot find symbol"]
                 + [f"[INFO] module {n} done" for n in range(60)])
TSC = "\n".join(["src/a.ts(4,7): error TS2322: Type 'string' is not assignable to type 'number'."]
                + [f"[build] step {n} of the bundle" for n in range(60)])


@pytest.mark.parametrize("log,want", [
    (pytest_log(1, same=9), ["assert 0 == 1", "where 0 = total_a(0)", "test_kind0_0", "tests/test_x.py:40",
                             "9 failed, 200 passed"]),
    (NODE, ["3 !== 2", "strictly equal", "rounds down", "sum.test.js:8:10"]),
    (GO, ["got 3, want 2", "TestSum"]),
    (RUST, ["left: 3", "right: 2", "src/lib.rs:9:5"]),
    (TSC, ["TS2322", "src/a.ts(4,7)"]),
    (JEST, ["expected 3, got 4", "sum › adds", "sum.test.js:5:20"]),
    (JAVA, ["no rows", "disk is full", "cannot find symbol"]),
], ids=["pytest", "node", "go", "rust", "tsc", "jest", "java"])
def test_the_error_is_quoted_within_the_limit(log, want):
    got = told(log)
    assert len(got) <= 400 + len(checkerrors.MARK) + checkerrors.ROOM
    assert [w for w in want if w not in got] == []
    assert want[0] not in log[-400:]                          # what the end alone did not say


def test_the_same_error_is_said_once_with_its_count():
    got = picked(pytest_log(1, same=30))
    assert "test_kind0_0 (30 like this)" in got and got.count("where") == 1
    assert "assert 1 == 2" in got                      # others that read differently, while there is room


def test_errors_that_do_not_fit_are_counted():
    got = picked(pytest_log(9))
    assert "more kinds)" in got and got.count("E       ") < 18


def test_never_over_the_room():
    for log in (pytest_log(9, same=4), NODE, GO, RUST, TSC, "x" * 5000, "Error: " + "y" * 5000, "\n" * 3000 + "a",
                "Error: " + "y" * 230 + "\n" + "z" * 900, "\n".join(f"{'x' * 90}{n}.ts: error: {'ab' * n}" for n in range(60))):
        assert len(picked(log)) <= checkerrors.ROOM


def test_unknown_output_is_left_to_the_tail():
    for plain in ("MISMATCH\n", "\n".join(f"line {n}" for n in range(900)), ""):
        assert checkerrors.errors(plain, plain[-800:]) == [] and told(plain) == plain.strip()[-400:]


def test_colour_codes_and_windows_line_ends_are_dropped():
    log = pytest_log(1, same=9).replace("E  ", "\x1b[1m\x1b[31mE  ").replace("\n", "\x1b[0m\r\n")
    got = picked(log)
    assert "assert 0 == 1" in got and "\x1b" not in got and "\r" not in got


CUSTOM = "Error count: 0\n" + "\n".join(f"comparing page {n}" for n in range(200)) + "\nMISMATCH page 7: 3 rows, not 2"


def test_what_was_printed_before_the_tests_does_not_push_the_error_out():
    beside = "".join(f"Traceback (most recent call last):\n  File \"/lib/shutil{n}.py\", line {n}, in _rmtree\nOSError: [Errno {n}] gone {'x' * n}\n"
                     for n in range(9))
    got = picked(beside + pytest_log(1, same=9))
    assert got.startswith("test_kind0_0 (9 like this)") and "assert 0 == 1" in got


TAP = "\n".join(["# Subtest: rounds down", "not ok 7 - rounds down", "  ---", "  duration_ms: 1.2", "  type: 'test'",
                 "  location: '/w/test/sum.test.js:8:1'", "  failureType: 'testCodeFailure'", "  error: |-",
                 "    Expected values to be strictly equal:", "    ", "    3 !== 2", "    ", "  code: 'ERR_ASSERTION'", "  stack: |-",
                 "    TypeError: from the stack (/w/test/sum.test.js:8:10)", "  ..."]
                + [f"ok {n} - adds\n  ---\n  duration_ms: 0.1\n  type: 'test'\n  ..." for n in range(8, 60)])


def test_a_failed_test_of_node_without_a_terminal():
    got = picked(TAP)
    assert got.startswith("rounds down\n") and "sum.test.js:8:1" in got
    assert "strictly equal" in got and "3 !== 2" in got and "duration_ms" not in got and "from the stack" not in got
    long = picked(TAP.replace("rounds down", "rounds down " + "and says so " * 30).replace("3 !== 2", "3 !== 2" + "." * 300))
    assert "strictly equal" in long and "3 !== 2" in long and len(long) <= checkerrors.ROOM
    assert picked("not ok 3 - bare\n" + "ok 4 - x\n" * 90) == "not ok 3 - bare"


@pytest.mark.parametrize("end", [400, 600, 800, 2000])
def test_what_was_shown_before_is_still_there(end):
    for log in (pytest_log(9, same=4), NODE, GO, RUST, TSC, CUSTOM):
        assert told(log, end).endswith(log[-end:].strip())


def test_a_line_the_end_has_is_not_repeated():
    log = pytest_log(2) + "." * 200
    assert "KeyError: no total_b" not in log[-400:] and "KeyError: no total_b" in log[-600:]
    assert told(log).count("E       KeyError: no total_b") == 1 == told(log, 600).count("E       KeyError: no total_b")
    assert told(log, 2000) == log[-2000:]                      # nothing left to add: as before


def test_a_count_is_not_left_alone():
    log = "\n".join(f"src/a.c:3:{n}: error: {w * 14}" for n, w in enumerate(["gh", "ij", "kl", "mn", "op", "qr", "st", "uv"])) + "\n" + "built\n" * 80
    assert "more kinds)" in told(log) and told(log, 2000) == log.strip()


def test_a_coloured_end_is_not_repeated_either(tmp_path):
    log = "x\n" * 900 + "\x1b[31merror: disk\x1b[0m is full\n"
    assert told(log).count("disk") == 1
    log += "-\n" * 230
    record = {"check": {"cmd": "c", "passed": False, "tail": log[-800:], "errors": checkerrors.errors(log, log[-800:])}}
    assert record["check"]["errors"] and relaypack.render(relaypack.build(None, record, tmp_path)).count("disk") == 1


def test_a_total_is_not_an_error_and_lint_lines_stay():
    lint = "\n".join([f"  {n}:5  error  'x{n}' is not defined  no-undef" for n in range(60)]
                     + ["", "✖ 60 problems (60 errors, 0 warnings)"])
    assert picked(lint) == ""         # the end, as before, shows lines of the list


@pytest.mark.parametrize("line", ["✔ shows error: when empty (0.4ms)", "  ✓ shows error: when empty (4 ms)", "ok 12 - rejects error: bad input",
                                  "Error count: 0", "errors: none", "0 errors", "not ok 3 - later # TODO\n  ---\n  error: not yet\n  ..."])
def test_what_passed_or_was_meant_to_fail_is_not_taken_for_an_error(line):
    assert picked(line + "\n" + "comparing a page\n" * 90) == ""


def test_a_failed_test_whose_name_has_a_hash_is_an_error():
    assert picked("not ok 1 - \\#skip moves on\n" + "comparing a page\n" * 90).startswith("not ok 1")


def test_what_jest_prints_of_the_console_is_not_the_failure():
    assert "on purpose" not in picked(JEST)


def test_go_lines_of_a_passing_test_are_not_quoted():
    log = "\n".join(["=== RUN   TestA", "    a_test.go:9: got 3, want 2", "--- FAIL: TestA (0.00s)", "=== RUN   TestB",
                     "    b_test.go:5: setting up", "--- PASS: TestB (0.00s)"]
                    + [f"--- PASS: Test{n} (0.00s)" for n in range(60)] + ["FAIL"])
    got = picked(log)
    assert got.startswith("TestA\n    a_test.go:9: got 3, want 2") and "setting up" not in got


def test_go_subtests_quote_the_one_that_failed():
    log = "\n".join(["=== RUN   TestSum", "=== RUN   TestSum/neg", "    sum_test.go:9: got 3, want 2",
                     "=== RUN   TestSum/zero", "    sum_test.go:12: setup ok", "--- FAIL: TestSum (0.00s)", "    --- FAIL: TestSum/neg (0.00s)",
                     "    --- PASS: TestSum/zero (0.00s)"] + [f"--- PASS: Test{n} (0.00s)" for n in range(60)])
    got = picked(log)
    assert got.startswith("TestSum/neg\n    sum_test.go:9: got 3, want 2") and "setup ok" not in got


def test_errors_right_after_each_other_are_all_counted():
    log = "\n".join([f"src/a.ts({n},7): error TS2304: Cannot find name 'x{n}'." for n in range(40)]
                    + ["src/b.ts(1,1): error TS1005: ';' expected."] + ["built"] * 200)
    got = picked(log)
    assert "(40 like this)" in got and "TS1005" in got


def test_code_shown_by_pytest_is_not_taken_for_the_error():
    log = pytest_log(1, same=9).replace("        prepare()", '        logger.error("x: error: y")\n    sys.exit(1)', 1)
    got = picked(log)
    assert got.startswith("test_kind0_0 (9 like this)") and "logger" not in got


def test_a_native_traceback_is_still_seen():
    log = "\n".join(["=== FAILURES ===", "___ test_a ___", "Traceback (most recent call last):",
                     '  File "t.py", line 3, in test_a', "AssertionError: assert 1 == 2"] + ["FAILED t.py::test_x"] * 90)
    assert "AssertionError: assert 1 == 2" in picked(log)


def test_a_fault_in_picking_leaves_the_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(checkerrors, "errors", lambda *a: 1 / 0)
    got = run_check(f'"{sys.executable}" -c "print(5); raise SystemExit(3)"', tmp_path)
    assert (got["exit"], got["tail"].strip()) == (3, "5") and "errors" not in got


def test_odd_lines_do_not_break_it():
    odd = "--- FAIL: " + " " * 1000 + "x\n    a_test.go:9: x\n" + "." * 900
    for text in (odd, "--- FAIL: \n" * 300, "=== RUN\n" * 300, "____ ____\n" * 300, "E\n" * 900, "\x00error:\n" * 300):
        assert isinstance(picked(text), str)


def test_a_name_is_only_put_on_its_own_error():
    log = "\n".join(["ERROR: test_x (t.T)", "------", "ValueError: bad", "", "error: something else entirely"]
                    + ["."] * 900)
    got = picked(log)
    assert got.startswith("test_x (t.T)\nValueError: bad") and got.count("test_x") == 1


@pytest.mark.parametrize("log", [
    lambda n: "a" * 300 * n, lambda n: "a.b" * 100 * n + "\nError: x", lambda n: ("w" * 300 + "\n") * n, lambda n: "'" * 200 * n,
    lambda n: "\n" * 30 * n + "x", lambda n: "".join(f"ERROR: test_{i} (a.b)\nerror: timeout\n" for i in range(10 * n)) + "." * 500,
    lambda n: "    a_test.go:1: x\n" * 10 * n, lambda n: "● Console\n" * 10 * n, lambda n: "not ok 1 - x # todo\n" * 5 * n],
    ids=["a_line", "dots", "lines", "quotes", "blank", "errors", "go", "jest", "tap"])
def test_a_huge_log_or_line_does_not_hold_a_run_up(log):
    """Four times as much takes about four times as long; sixteen times would be a pattern that goes back over what it read. In time
    of this process: a clock on the wall also counts what else the machine does."""
    def took(text):
        began = time.process_time()
        picked(text)
        return time.process_time() - began
    few, many = log(2_500), log(10_000)
    assert took(many) < 9 * took(few) + 0.2


def test_the_check_records_its_errors_and_keeps_its_tail(tmp_path):
    (tmp_path / "log.txt").write_text(pytest_log(1, same=30), encoding="utf-8")
    (tmp_path / "c.py").write_text("import sys\nprint(open('log.txt', encoding='utf-8').read())\n"
                                   "sys.exit(int(sys.argv[1]))\n", encoding="utf-8")
    failed = run_check(f'"{sys.executable}" c.py 1', tmp_path)
    assert "assert 0 == 1" in failed["errors"][0]["said"] and "assert 0 == 1" not in failed["tail"]
    assert "30 failed, 200 passed" in failed["tail"] and len(failed["tail"]) <= 800
    (tmp_path / "log.txt").write_text("E   ValueError: what a good run prints\n" + "ok\n" * 300 + "5 passed in 0.1s\n", encoding="utf-8")
    assert "errors" not in run_check(f'"{sys.executable}" c.py 0', tmp_path)


def test_one_that_hides_its_exit_code_is_shown_when_its_end_says_it_all(tmp_path):
    (tmp_path / "test_a.py").write_text("def test_a():\n    assert 1 == 2\n", encoding="utf-8")
    check = run_check(f'"{sys.executable}" -m pytest -q -p no:cacheprovider test_a.py || "{sys.executable}" -c "pass"', tmp_path)
    assert check["passed"] and check["unconfirmed"]
    from ccx.commands.records import _more
    assert "assert 1 == 2" in _more({}, {"run_id": "r1", "check": check})["check"]["tail"]
    assert "assert 1 == 2" in relaypack.render(relaypack.build(None, {"check": check, "attempts": []}, tmp_path))


def test_one_that_hides_its_exit_code_is_shown_with_its_errors(tmp_path):
    (tmp_path / "log.txt").write_text(pytest_log(1, same=30), encoding="utf-8")
    (tmp_path / "c.py").write_text("print(open('log.txt', encoding='utf-8').read())\n", encoding="utf-8")       # as `; echo done`
    check = run_check(f'"{sys.executable}" c.py', tmp_path)
    assert check["passed"] and check["unconfirmed"] and "assert 0 == 1" in check["errors"][0]["said"]
    from ccx.commands.records import _more
    assert "assert 0 == 1" in _more({}, {"run_id": "r1", "check": check})["check"]["errors"]
    assert "assert 0 == 1" in review.brief("r1", "task", "done", "+x", 9000, check, None)
    assert "assert 0 == 1" in relaypack.render(relaypack.build(None, {"check": check, "attempts": []}, tmp_path))


def test_what_looks_like_a_key_is_taken_out_before_a_line_is_cut(tmp_path):
    key = "ghp_" + "a1B2c3D4" * 5
    (tmp_path / "c.py").write_text(f"print('Error: ' + 'w' * {checkerrors.LINE - 20} + ' {key}')\nprint('.\\n' * 900)\nraise SystemExit(1)\n",
                                   encoding="utf-8")
    got = run_check(f'"{sys.executable}" c.py', tmp_path)
    assert got["errors"][0]["said"].startswith("Error: www") and "ghp_" not in str(got["errors"])


def shown_everywhere(check, tmp_path) -> str:
    from ccx.commands.records import _more
    from ccx.transcript import redact_words
    record = {"check": check, "attempts": []}
    return "\n".join([str(_more({}, {"run_id": "r1", **record})), review.brief("r1", "task", "done", "+x", 9000, check, None),
                      relaypack.render(relaypack.build(None, record, tmp_path)), redact_words(checkerrors.said(check, 4000)[1])])


@pytest.mark.parametrize("before", [30, 120, 200, 960])
def test_a_password_is_not_cut_in_half(tmp_path, before):
    secret = "S3cret" * 8
    for begin, end in (("postgres://svc:", "@db/x"), ('{"password": "', '"}')):
        log = f"Error: {'w' * before} {begin}{secret}{end}"
        for others in range(5):                            # the less room, the shorter a line is cut
            out = log + "\n" + "".join(f"a{'bcdef'[n]}.c:1: error: {'kind ' * 9}{'bcdef'[n]}\n" for n in range(others)) + ".\n" * 900
            check = {"cmd": "c", "exit": 1, "passed": False, "tail": out[-800:], "errors": checkerrors.errors(out, out[-800:])}
            assert check["errors"] and "S3cret" not in shown_everywhere(check, tmp_path), (begin, others)


def test_a_coloured_key_is_taken_out(tmp_path):
    key = "sk-proj-" + "AbCd1234EfGh5678IjKl"
    (tmp_path / "c.py").write_text(f"print('\\x1b[31mError: bad key \\x1b[33m{key}\\x1b[0m')\nprint('.\\n' * 900)\nraise SystemExit(1)\n",
                                   encoding="utf-8")
    got = run_check(f'"{sys.executable}" c.py', tmp_path)["errors"]
    assert "bad key" in str(got) and "AbCd1234" not in str(got)


def test_both_ends_of_a_very_long_output_are_looked_at(tmp_path):
    (tmp_path / "c.py").write_text("import sys\nlines = 'building\\n' * 200_000\n"
                                   "print('first.c:1:1: error: at the start')\nprint(lines)\nprint('last.c:1:1: error: near the end')\n"
                                   "print('.\\n' * 900)\nsys.exit(1)\n", encoding="utf-8")
    got = str(run_check(f'"{sys.executable}" c.py', tmp_path)["errors"])
    assert "at the start" in got and "near the end" in got


def test_a_record_that_is_not_as_expected_leaves_the_end():
    for odd in ("text", 5, [None, 3, {"at": "x"}], {"said": "x"}):
        assert checkerrors.said({"tail": "the end", "errors": odd}, 400) == ("The end of its output", "the end")
    assert "boom" in checkerrors.said({"tail": "the end", "errors": [{"at": 5, "said": "boom"}]}, 400)[1]


def test_whoever_asks_ccx_what_failed_is_told_too():
    from ccx.commands.records import _more
    key = "password=" + "hunter2hunter2"
    check = {"cmd": "pytest -q", "exit": 1, "passed": False, "tail": "30 failed",
             "errors": [{"at": "test_a", "said": f"E  assert 0 == 1 {key}"}]}
    got = _more({}, {"run_id": "r1", "check": check})["check"]
    assert got["tail"] == "30 failed" and got["errors"].startswith("test_a\nE  assert 0 == 1") and "hunter2" not in got["errors"]
    assert "errors" not in _more({}, {"run_id": "r1", "check": {**check, "errors": []}})["check"]


def test_the_replay_script_reads_a_job_log(tmp_path):
    from scripts.research import check_errors_replay as replay
    log = "##[endgroup]\n" + pytest_log(2, same=20) + "##[error]Process completed with exit code 1.\n"
    text = replay.failed_step("\n".join("2026-12-22T00:00:00.0000000Z " + x for x in log.split("\n")))
    assert replay.truth(text)[0] == "assert 0 == 1" and len(replay.truth(text)) == 40
    assert [(r[:3]) for r in replay.rows([text])[:3]] == [("last", 400, 0), ("errors", 400, 1), ("last", 600, 0)]


def test_said_prefers_new_cases_then_errors_then_the_end():
    check = {"tail": "the tail", "errors": [{"at": "", "said": "the errors"}], "retry_tail": "new: test_b"}
    assert checkerrors.said(check, 400) == ("What is new since before the work", "new: test_b")
    del check["retry_tail"]
    assert checkerrors.said(check, 400) == (checkerrors.LABEL, "the errors\n[...]\nthe tail")
    del check["errors"]                                      # a record from before, or a timeout
    assert checkerrors.said(check, 4) == ("The end of its output", "tail")
    assert checkerrors.said({"tail": None}, 4)[1] == ""


def test_the_reviewer_and_the_relay_get_the_errors(tmp_path):
    check = {"cmd": "pytest -q", "exit": 1, "passed": False, "tail": "30 failed",
             "errors": [{"at": "", "said": "E  assert 0 == 1"}]}
    text = review.brief("r1", "task", "done", "+x", 9000, check, None)
    assert checkerrors.LABEL + ":\n```\nE  assert 0 == 1\n[...]\n30 failed\n```" in text
    pack = relaypack.build(None, {"check": check, "attempts": []}, tmp_path)
    assert (pack["check"]["errors"], pack["check"]["tail"]) == ("E  assert 0 == 1", "30 failed")
    assert "\n| 30 failed\nLines earlier in its output that look like errors:\n| E  assert 0 == 1" in relaypack.render(pack)
    pack["changed"] = []
    pack |= {"task": "t" * 1500, "said": "bye", "next": "more"}
    tight = relaypack.render(pack, len(relaypack.render(pack)) + 59)
    assert "assert 0 == 1" in tight and "bye" not in tight                # the last words go first, what failed stays


class TestRetryIsToldTheError(AdapterEnv):
    def test_default_and_focused(self):
        log, runs = self.hub.parent / "check-log.txt", self.hub.parent / "check-runs.txt"
        log.write_text(pytest_log(1, same=30), encoding="utf-8")
        script = self.hub.parent / "check.py"
        script.write_text(f"import pathlib, sys\nruns = pathlib.Path({str(runs)!r})\nfirst = not runs.exists()\n"
                          f"runs.write_text('x')\nprint(pathlib.Path({str(log)!r}).read_text(encoding='utf-8'))\n"
                          "sys.exit(1 if first else 0)\n", encoding="utf-8")
        for focused in ("false", "true"):
            self.ccx("config", "set", "defaults.focused_retry", focused)
            out = self.j("run", "--from", "claude", "--to", "codex", "--tier", "T1", "--review", "off",
                         "--check", f'python "{script.as_posix()}"', "fix it")
            self.assertTrue(out["ok"])
            prompt = [c for c in self.calls() if c["agent"] == "codex"][-1]["prompt"]
            self.assertIn(checkerrors.LABEL, prompt)
            self.assertEqual("you said done, but" in prompt, focused == "false")
            self.assertIn("assert 0 == 1", prompt)
            self.assertIn("(30 like this)", prompt)
            runs.unlink()
