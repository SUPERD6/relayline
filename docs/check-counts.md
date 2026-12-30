# When a check counts as passed

English · [中文](check-counts.zh.md)

A `--check` command that ends with exit code 0 has one of three results:

| What ccx sees | Result | What happens |
| --- | --- | --- |
| Its output reports at least one test that ran | passed | as always: nothing more to do |
| Its output reports that no test ran (none found, all skipped, only listed) | `unconfirmed` | not counted: somebody looks at the work |
| It says that it runs tests, and its output shows neither | `unconfirmed` | not counted: somebody looks at the work |

A command that does not say it runs tests (a build, a linter, `python check.py`) is still taken at its exit code.
A command says so by its words: a known runner (`pytest`, `jest`, `go test`, `npm run test:unit`, `make test`, `make check`,
...), or a script that is named like a test or lies in a folder of tests.

`unconfirmed` is not a failure. The exit code of the check stays 0, the work is kept, and it is not done again. It is the same
everywhere: `ccx run`, a queue, `ccx q accept` (the joint check on the merged tree), an automatic merge, the pages and MCP.

## What to do

- Look at the work. When it is right, `ccx verify <run> --ok 1` says so, and it goes on like any accepted work. For a piece on a
  branch, `ccx q accept <id>` after that. Or an independent review that passed the whole change is enough.
- Or let the check show its tests. These usually help:

| Command | Why it is not seen | What shows it |
| --- | --- | --- |
| `gradle test` | prints nothing about tests when they pass | `testLogging { events "passed" }` in the build file |
| `mvn -q test` | `-q` leaves the report out | `mvn test` |
| `pytest -qq -s` | `-qq` leaves the last line out, `-s` the line of marks | `pytest -q` |
| `pytest -q > log.txt` | the report goes into the file | without the redirect, or `\| tee log.txt` with `pipefail` |
| `python test_x.py`, `make test` | the script prints nothing when it is content | let it print the report of its runner |
| `python -m unittest` with as many skipped as run | the last line cannot tell which of them ran | run fewer skipped ones, or use `pytest` |

## Limits

- ccx goes by the output. It does not work out what a shell makes of `&&`, `|` or a redirect.
- `go test` without `-v` prints `ok` for a package whose tests were all skipped. That still passes.
- When several test commands run in one check, one of them that ran a test is enough.
