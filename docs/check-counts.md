# When a check counts as passed

English · [中文](check-counts.zh.md)

A `--check` command that ends with exit code 0 has one of these results:

| What ccx sees | Result | What happens |
| --- | --- | --- |
| Its output reports at least one test that ran, and none that failed | passed | as always: nothing more to do |
| Its output reports that no test ran (none found, all skipped, only listed) | `unconfirmed` | not counted: somebody looks at the work |
| It says that it runs tests, and its output shows neither | `unconfirmed` | not counted: somebody looks at the work |
| Its output reports a test that failed, as in `pytest -q \| tail -5`, which ends with the exit code of `tail` | `unconfirmed` | not counted, also when a review passed the work: somebody looks at the failure |

A command that does not say it runs tests (a build, a linter, `python check.py`) is still taken at its exit code;
only a report of a failed test, or one of `pytest` or `unittest` that no test ran, is seen there too.
A command says so by its words: a known runner (`pytest`, `jest`, `go test`, `npm run test:unit`, `make test`, `make check`,
...), or a script that is named like a test or lies in a folder of tests.

`unconfirmed` is not a failure. The exit code of the check stays 0, the work is kept, and it is not done again. It is the same
everywhere: `ccx run`, a queue, `ccx q accept` (the joint check on the merged tree), an automatic merge, the pages and MCP.
Two things stay as they were. An automatic merge still wants a check that counts; a verdict does not stand in for one. And with
`dispatch.cheap_first` (off by default) a cheap attempt whose check does not count is followed by one of a stronger model.

## What to do

- Look at the work. When it is right, `ccx verify <run> --ok 1` says so, and it goes on like any accepted work. Or an
  independent review that passed the whole change is enough, unless the check reports a failed test.
- When the check reports a failed test, no review makes up for it: look at the failure, then `ccx verify <run> --ok 1`, or have it
  put right. Until then the work is called `UNVERIFIED`, its piece of a queue is `unverified`, and what builds on it does not start.
- When the check that `ccx q accept` runs after the merge reports a failed test, and the check of the run itself did not, nobody
  has seen that failure yet: an earlier review or naming the piece is not enough. Look, then `ccx verify <run> --ok 1`.
  A yes that you gave before the merge still lets it in, with "joint check does not count" in the note: read that line.
- A piece of a queue that is `unverified`, on a branch: `ccx q accept <id>` alone is enough, as naming it says that you looked. This
  holds without `--check`; a check that you give there has to count, and so has the check of a piece that was done before, and
  of all that `--all-ready` lands.
- Or let the check show its tests. These usually help:

| Command | Why it is not seen | What shows it |
| --- | --- | --- |
| `gradle test` | prints nothing about tests when they pass | `testLogging { events "passed" }` in the build file |
| `mvn -q test` | `-q` leaves the report out | `mvn test` |
| `pytest -qq -s` | `-qq` leaves the last line out, `-s` the line of marks | `pytest -q` |
| `pytest -q > log.txt` | the report goes into the file | without the redirect, or `\| tee log.txt` with `pipefail` |
| `pytest -q \| tail -5`, `... \|\| true`, `...; echo done`, with a test that failed | the exit code is that of `tail`, `true` or `echo` | the test command alone, or `set -o pipefail` before a pipe |
| `python test_x.py`, `make test` | the script prints nothing when it is content | let it print the report of its runner |
| `python -m unittest` with as many skipped as run | the last line cannot tell which of them ran | run fewer skipped ones, or use `pytest` |

## Limits

- ccx goes by the output. It does not work out what a shell makes of `&&`, `|` or a redirect.
- What the tested program prints can look like a report of tests, and is then taken for one.
- A test command that ccx does not know as one is taken at its exit code, as before.
- `go test` without `-v` prints `ok` for a package whose tests were all skipped. That still passes.
- When several test commands run in one check, one of them that ran a test is enough, and one that reports a failed test is
  too much: a command that tries its tests a second time (`npm test || npm test`, `gotestsum --rerun-fails`) is `unconfirmed`
  when the first try failed. `! pytest ...`, which passes because a test fails, is left alone; the same thing said another way
  (`pytest ...; test $? -eq 1`) is not recognised.
- A failed test is seen in the reports of the runners that ccx knows. With `| tail -1` and the like, the line that says so may be cut off.
  So it may with `pytest -qq --continue-on-collection-errors`, for a file that could not be read.
