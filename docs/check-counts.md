# When a check counts as passed

English · [中文](check-counts.zh.md)

A `--check` command that ends with exit code 0 has one of these results:

| What ccx sees | Result | What happens |
| --- | --- | --- |
| Its output reports at least one test that ran, and none that failed | passed | as always: nothing more to do |
| Its output reports that no test ran (none found, all skipped, only listed) | `unconfirmed` | not counted: somebody looks at the work |
| It says that it runs tests, and its output shows neither | `unconfirmed` | not counted: somebody looks at the work |
| Its output reports a test that failed, as in `pytest -q \| tail -5`, which ends with the exit code of `tail` | `unconfirmed` | not counted: somebody looks at the failure |
| The run changed what the command itself runs (`check.py`), and it passes with the old version too | passed | as always |
| The same, and with the old version it does not pass | passed, but *not verified* | the person looks, [whoever reviewed it](#when-the-run-changed-the-check-itself) |
| The same, and it could not be run again with the old version | `unconfirmed` | not counted: somebody looks at the work |

A command that does not say it runs tests (a build, a linter, `python check.py` that the run left as it was) is still taken at its exit code;
only a report of a failed test, or one of `pytest` or `unittest` that no test ran, is seen there too.
A command says so by its words: a known runner (`pytest`, `jest`, `go test`, `npm run test:unit`, `make test`, `make check`,
...), or a script that is named like a test or lies in a folder of tests.

`unconfirmed` is not a failure. The exit code of the check stays 0, the work is kept, and it is not done again. It is the same
everywhere: `ccx run`, a queue, `ccx q accept` (the joint check on the merged tree), an automatic merge, the pages and MCP.
Two things stay as they were. An automatic merge still wants a check that counts; a verdict does not stand in for one. And with
`dispatch.cheap_first` (off by default) a cheap attempt whose check does not count is followed by one of a stronger model.

## When the run changed the check itself

`python check.py` passes when an AI rewrites `check.py` so that it always does. So when a run changed or deleted a file that was
there before and that the command runs, ccx puts that file back in a copy of the folder, leaves the rest of the change in, and runs
the command there once more. No AI is asked. `check.script_changed` in the record says which files (`files`), what came of it
(`before`: `passes`, `fails` or `unknown`) and why.

What counts as run by the command:

- a script that it names: `python check.py`, `bash tools/check.sh`, `python tools/export.py`. Only what is named or kept like a program
  is the work and not the check: `app.py`, `main.js` and the like, and a `.py` or `.js` below `src/` or `lib/`. A check of a script by
  that script alone (`python export.py`, when the task is to mend it) therefore needs your yes: the one who wrote it also wrote what judges it;
- the `scripts` in `package.json` for `npm test` (also pnpm, yarn, bun), the `Makefile` for `make`, and the files of `just`, `task`, `tox` and `nox`;
- what one of these, or a shell script, names or hands on to, one step further: `npm test` with `"test": "node tools/check.mjs"`,
  `make test` that runs `npm test` or `pytest`. A script or target that was not in the old file (`npm run typecheck`, when the task is to
  add it) is new and does not count. A `make` command that asks for an old target and a new one needs your yes;
- for `pytest`, what its settings say (`pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`) and `conftest.py`. New tests may
  need what the run added there, a fixture or a marker. So when it does not pass with the old settings, ccx runs it once more without the
  test files that the run added, and once more with the changed ones as they were: when one of these passes, that counts as passed. A test that
  was only moved or renamed, or that Git did not track, still has to pass. Test files are those named `test_*.py` or `*_test.py`. A command that picks a new
  test by its name (`test_new.py::test_x`, `-k`) needs your yes when that test needs the new settings.

With the old version it *does not pass* only when it does in such a copy with the new one: then the work is not verified and no review makes up
for it. The receipt says `UNVERIFIED` and `needs_lead: not_tested: ...` with the file, and every other place what it says of
[a check that misses the change](check-baseline.md#work-whose-check-misses-the-change). Look at that file. When the change to it is right,
`ccx verify <run> --ok 1`. When the task names the file (other than by quoting the command), the receipt says so: the change may be what you asked for. When the work goes on in
another run, it stays not verified until somebody says yes or the old script is back, also when the run that changed it was stopped
before its check, or had another one. It is no failure and is not
done again. When the command *could not be run* there (it names the folder by its full path, or the copy lacks what it needs),
a review that passed is enough: the reviewer is told which file was changed.

Not seen: a new script, also a new `conftest.py` or `pytest.ini`, a file that the script imports or reads, one that Git ignores, a package named by `npm -w` or `pnpm --filter`, settings of
jest and other runners, a folder without Git, and the check of `ccx relay`, which is on its way out.
Changed test files (`test_*.py`) keep their own rules. It costs one more run of the check when it passes with the old version,
and two when it does not, up to four with pytest's settings; nothing when no such file was changed.

## What to do

- Look at the work. When it is right, `ccx verify <run> --ok 1` says so, and it goes on like any accepted work. Or an
  independent review that passed the whole change is enough.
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
