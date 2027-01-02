# A failed check: is the real error in what the sub-agent is told? (2027-01-01)

English · [中文](2027-01-01-check-errors.zh.md) · [all reports](README.md)

When ccx's own `--check` fails, the next attempt is told what went wrong. Until now that was the last 400 characters
of the output, and the end of a test run is usually a list of names, totals or skipped tests. This measures how often
those characters held the real error, and what changes with the lines that look like errors put in front of them
(`ccx/checkerrors.py`).

## How it was measured

Job logs of failed CI runs, pytest's from this repository and node's from
[agent-board](https://github.com/WenyuChiou/agent-board), replayed by
[`scripts/research/check_errors_replay.py`](../../scripts/research/check_errors_replay.py). No model was called.
The truth is read from the whole log: the first `E` line of each failed pytest test, and for node's test runner the
first line of `error:` of each `not ok`. A log counts when the text a retry is told holds the first 48 characters of
at least one of them.

- **First set**: 251 pytest logs and 8 node logs from before 2026-12-22. The rules were written while looking at it.
- **Second set**: 455 pytest logs and 16 node logs from 2026-12-23 to 2027-01-01, fetched after the pytest rules were
  written.

The job ids are in [data/check-errors-jobs.csv](data/check-errors-jobs.csv).

## What came out

What a retry is told, pytest:

| | First set (251) | Second set (455) |
|---|---|---|
| the last 400 characters: a real error is in it | 155 | 83 |
| the same, lines cut at 80 columns as outside CI | 84 | 15 |
| with the error lines in front (either width) | 251 | 455 |
| mean share of the failed tests whose error is in it | 0.57 → 0.93 | 0.16 → 0.90 |
| median length in characters | 400 → 664 | 400 → 690 |

Node's test runner: 0 of 8 → 8 of 8 in the first set, 0 of 16 → 16 of 16 in the second. Its rules were written while
looking at both.

On the second set the first version of the rules showed a real error in 445 of 455. In the other ten, a traceback
printed before the tests began took the room. Errors of a failed test now come first. That change was made after
seeing those ten logs, so **455 of 455 is not an out-of-sample result; 445 of 455 is.**

## What this does not say

- It says the error is in the text, not that a model uses it. No sub-agent was run, so fewer retries or lower cost is
  **not measured**.
- Nearly all of it is one repository's pytest output. go, cargo, jest, tsc and Java forms are covered by made-up
  examples in `tests/test_check_errors.py` only. A script that reports failures in words of its own is not
  recognised, and then only the end is shown, as before.
- CI logs mix standard output and error as they come; `--check` puts the error output after the rest.
- A failed check adds up to about 400 characters to the prompt. A check that passed adds nothing, unless its report says that a test failed.
