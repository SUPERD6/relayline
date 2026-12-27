# Install and commands

English · [中文](install.zh.md) · back to the [README](../README.md)

## Install ccx, step by step

For a person, and for an AI that installs it for one. It takes about five minutes. Each step says what to type, what you
should see and what to do if you don't. Everything after this section is reference.

**If you are an AI installing this for someone:** steps 1 to 4 only add a program and a folder of ccx's own. Show the person
the list of step 4 and wait for their yes before step 5; ask again before step 7, which also writes settings outside the
project. Leave logging in to them, never ask for a key, and leave the line of step 9 to them. If `ccx setup` asks you a question in step 2, answer `n`. Do not use `ccx setup --yes`: it says yes to every step for them,
and ends with a small real job for each AI, which uses some of their quota.

**0. What you need.** Python 3.11 or later, git, and Claude Code or Codex, logged in. Most of what ccx does needs two AI
tools of different companies. ccx uses the logins these tools have; it wants no account or key of its own.

```bash
python --version
```

You should see 3.11 or higher. If `python` is not found, try `python3 --version`.
If it is older or missing: install a newer one from [python.org](https://www.python.org/downloads/) or with your system's package manager.

**1. Install the program.**
Look first whether it is already here under its old name, `relayline`: installed next to it, the old one would go on running.
[How to tell, and what to do then](#from-relayline). Never had it? Go on here.

```bash
pipx install relayo
ccx --version
```

You should see `ccx` and a number.
If `pipx` is not found: `uv tool install relayo` does the same, or [a virtual environment](#install).
If `ccx` is not found: run `pipx ensurepath` and open a new terminal.
Step 7 and the first part of `ccx demo` need a version later than 0.8.2. Until it is out, get them with
`pipx install --force git+https://github.com/SUPERD6/relayo` (with uv: `uv tool install --force git+https://github.com/SUPERD6/relayo`; with pip: `python -m pip install --force-reinstall git+https://github.com/SUPERD6/relayo`, in a virtual environment with the `python` of that environment). It calls itself 0.8.2 too; you have it when `ccx mcp -h` prints a help text.

**2. Look what this machine needs.** In a terminal the command asks one question. Yes means steps 3 to 6 are done for you at once. One part of that you may not
want: MCP servers you have in Codex are added to Claude Code too, for all your projects (step 4 has the details). If you would rather see every change first,
answer `n` and do steps 3 to 6 yourself.

```bash
ccx setup
```

After a yes you should see the changes and the health check; go on with step 7. Where there is no terminal to ask in,
as is usual when an AI runs it, it asks nothing and changes nothing: you should see the steps for this machine and at the end `Nothing was changed.`
If it says `NOT logged in`: open that tool and log in yourself, then run it again.

**3. Make ccx's own folder.**

```bash
ccx init
```

It only adds files, in `~/.ccx-hub` (another place: `ccx init --hub FOLDER`): shared memory, skills and the record of every job. You should see a few lines with `"hub"` and the folder.
If it says `this machine already uses another hub`: keep that one, and go on.

**4. See what would change outside it.**

```bash
ccx sync
```

You should see lines that begin with `[dry-run]`, each with the file it is about, and at the end `(dry run`: nothing is
changed yet. What would change:

- links to the ccx skills, and a short block in the settings and instruction files of the AI tools you have, so that they know ccx;
- **MCP servers you have in Codex already.** ccx puts them on a list in its folder and adds them to Claude Code for all your projects, so that both tools have the same
  ones. Only the command and its arguments are copied, so a key written among the arguments goes along; what is under `env`,
  time limits and limits on which tools may be used do not. The list shows this as `import MCP servers from Codex` and `register registry servers missing from claude/codex`. To leave
  your MCP servers as they are, add `--only skills,memory,hooks` to this command and to the one in step 5.

If a line names a file you want left alone, stop here: `ccx run` works without this.

**5. After the person's yes, make those changes.**

```bash
ccx sync --apply
```

You should see the same lines without `[dry-run]`; in place of the last one, a line for each MCP server that was added, or none. ccx keeps a copy of each
file it writes itself beside it, with `.ccx-backup-` and the date in its name. MCP servers are added by the tools' own commands (`claude mcp add-json`,
`codex mcp add`), without a copy.

**6. Check it.**

```bash
ccx doctor
```

You should see `ok` or `info` in most lines. `WARN` can wait. `FAIL` comes with what to do, and the end lists it in order.
Then open a new conversation in your AI tool: one that is already open does not know ccx yet. Codex asks once whether you trust
the new hooks (`/hooks`).

**7. Optional, experimental: connect a project over MCP.** The AI you talk to then has ccx's tools as tools of its own. In the
folder of your project:

```bash
ccx mcp add
ccx mcp add --apply
```

The first line shows what would change, the second does it and then looks whether it works. You should see
`works, 2 tools (ccx_note, ccx_show)` for each AI tool you have. They only look at jobs and leave notes. To let the AI
give out jobs as well, which use the quota of the AI that does them:

```bash
ccx mcp add --jobs write --check "tests=python -m pytest -q" --apply
```

You should see `works, 4 tools`. This is for one project; do it again in the next one. If it says `but` and a reason:
`ccx mcp status` looks again, and [the guide](mcp-jobs.md#connect-it) explains the options.

**8. Give out a first job.** In a git project that has a `README.md`, say to your AI "let Codex summarise the README", or type:

```bash
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try"
```

With only Claude Code, say or write `claude` in place of `codex`. You should see a few lines of JSON with `"ok": true` and the summary. It changes no file and uses a
little quota of the AI that does it.

<a id="first-change"></a>
**9. The first job that changes files: ccx asks you once.** An AI is about to edit files in this project, so ccx wants a yes from you, the
person, first. After a yes it does not ask again for that project. Jobs that only read are not asked about. A project where ccx already did jobs that may
change files, before it had this question, is not either.

- You type `ccx run` in a terminal: it asks right there, `May AIs change it from now on?` Answer `y` and the job goes on. Anything else, and nothing starts; it asks again next time.
- Your AI types it for you: the job does not start. You should see `held:` and a line like this one, with your folder in it:

```bash
ccx held "FOLDER" --kind first --ok
```

Type it in a terminal window of your own and answer `y`; an AI cannot say yes for you. You should see `send the job again`: the job does not start by itself, have it
given out again. Lost the line? `ccx now` shows it for three days.
In a folder that is not a git project the yes also covers the folders in it, but not a git project in it, which is asked about on its own; for your home folder, a whole drive
or the folder for temporary files it covers only that folder itself.

<a id="take-it-out"></a>
**Take it out again.**

```bash
ccx uninstall
ccx uninstall --apply
pipx uninstall relayo
```

The first line only shows what would be removed, the second removes it from the settings of your AI tools, the MCP connections of
all projects included; the third removes the program. If it says `WARN` and that a server is still in a file, run it again before the third line; if that does not help, close the tool and
delete the entry of that name in that file by hand. (Installed with uv: `uv tool uninstall relayo` in place of the third line; with pip: `python -m pip uninstall relayo`; in a virtual environment: delete its folder.)
A `note:` names an entry of a project folder that is not there now. If that folder comes back, run the second line again before the third.
**Your records stay.** ccx deletes none of them. Both `ccx uninstall` commands end with a list of what is left on your machine, as far as ccx knows, where it is and how to remove it:

- `~/.ccx-hub`: the record of every job, with the copies `ccx undo` needs, the shared memory, the skills and the list of MCP servers kept there, the settings of ccx. Take out
  what you want to keep, then delete the folder; it cannot be brought back. (You put it elsewhere, or keep other things in it? Then go by what the command prints.)
  `~/.ccx/config.toml` only says where that folder is.
- `.ccx` folders in your projects (notes, hand-offs), and copies and `ccx/` branches of a project that ccx made for jobs, maybe with work you have not taken over yet.
- the `.ccx-backup-` copies of your settings, and files that ccx had to create, now empty.
- the plugin, if you installed it: `claude plugin remove relayo@relayo` and `claude plugin marketplace remove relayo`; for Codex the same two with `codex`.

MCP servers of yours that step 5 gave to the other tool go too, if they are as ccx added them. One you changed since, or that an older ccx added, stays, and a `WARN` line names it
(`claude mcp remove -s user NAME` takes it out). One marked `(codex)` in that line is your own original: leave that one. Links to skills that an older
ccx made stay too and are named in a `WARN`; remove them before the third line, they lead nowhere after it.

## Windows source ZIP stops partway through extraction

If the extractor reports a missing file deep under `scripts/eval/`, the full path may be too long for that
extractor. Keep the original trusted ZIP and the partial copy. Extract the ZIP again into a **new, short, empty**
folder near the drive root. Allow room for the folder name inside the ZIP. No system settings need to change.

Open PowerShell in the extracted folder containing `ccx.py`. This read-only check looks for the entry point,
the package and a deep file that was missing in [#1444](https://github.com/SUPERD6/relayo/issues/1444).

```powershell
$files = @(
    'ccx.py'
    'ccx/__init__.py'
    'scripts/eval/round2_bc/cronlite/tasks/r2b-cronlite-4/hidden/tests/test_flapping_and_calendars.py'
)
Get-Item -LiteralPath $files -ErrorAction Stop | Select-Object -ExpandProperty Name
```

Expect three names. The last should be `test_flapping_and_calendars.py`. This is a spot check for this
revision. If a file is missing, check the folder and ZIP version before running setup. If extraction reported
any errors, wait for a clean extraction before running setup, even if all three files are present.
This check does not apply to a wheel installation.

## Credential-free installed-wheel walkthrough

From a clone, run `python scripts/walkthrough.py --installed-wheel --allow-download`.
It builds a wheel with `pip wheel`, installs that wheel into a fresh virtual environment, and runs the installed
`ccx` entry point from a temporary project outside the checkout: setup preview/apply, doctor, demo/UI exports,
the README's first delegation and its receipt. It uses only `tests/fakes` CLIs, isolated tool homes and an
environment allowlist; it forwards no credentials and calls no real models. A failed wheel build/install fails
the check without a source fallback. Logs and `result.json` stay in the printed temporary directory.

Downloads require explicit `--allow-download`; for offline use supply
`--wheelhouse <folder>` containing setuptools>=77 and wheel instead. With neither flag the script stays offline.
Without `--installed-wheel`, the existing editable-install walkthrough remains unchanged.
CI's package job runs the wheel walkthrough on its OS matrix; a separate Ubuntu job runs it on Python 3.11
for every PR. Linux and macOS checks use fake CLIs, not real agents; macOS evidence is CI only.
These are **engineering checks**, not measured quota recovery, savings or speed improvements.
`ccx setup` opens with the same three points as the README: experimental quota continuity, shared memory/context,
and a cross-tool ledger; its wiring and opt-in selftest remain unchanged.

### Newcomer walkthrough on Linux and macOS (CI)

`python scripts/ci/walkthrough.py --allow-download` (or `--wheelhouse <folder>`) does what a new user does, from a
clone and with stand-in CLIs, and times every step: build the wheel, install it (not editable) into a clean venv,
check that `claude`/`codex` on PATH are the executable stand-ins from `tests/fakes`, `ccx setup` (preview, then the
default path with no terminal) under a fresh HOME, `ccx doctor`, then the **README's own first `ccx run ... --check`**
(read from README.md) in a small git repository, and finally that the receipt (`run.json`, check passed) and a ledger
row exist. The workflow `.github/workflows/walkthrough.yml` runs it on ubuntu and macOS, Python 3.11 and 3.13, by hand,
on a push to main, weekly, and on a pull request that touches setup, sync, doctor, `pyproject.toml`, README, the walkthrough,
the fake CLIs or the workflow itself; minutes per step land in the job summary. A step known to fail for a product
reason is shown as "Known issue" with its issue number, not skipped.

It does **not** prove real `claude`/`codex` logins, quota or model behaviour, plugin installation from GitHub, or
anything on Windows (the tests job covers Windows); the human walkthrough stays [#555](https://github.com/SUPERD6/relayo/issues/555).
It adds to, and does not replace, `scripts/walkthrough.py` above.

## Install

**Requirements:**
- Python 3.11+ (standard library only).
- `codex` and `claude` CLIs, both logged in. `dsh` (DeepSeek Harness) optional; `gemini` optional and only as a
  sub-agent (adapter written from its docs, not run for real).

**Without a clone** (the skills and config ship inside the package):

```bash
pipx install relayo
ccx setup        # guided: one question (recommended settings); --advanced asks every step
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try"
```

To use the latest code that has not been released yet: `pipx install git+https://github.com/SUPERD6/relayo`.

The last line is your first delegation (the same one README and `ccx setup` suggest). Run it from a project folder containing `README.md` (a git repository for the README's `--check` version); in an empty folder it has nothing to read. Step by step instead of
`ccx setup`: `ccx init --hub <your hub path>`, `ccx sync`, `ccx sync --apply`, `ccx doctor`. The hub is one folder
of your own for shared memory, skills and the record of every run. Once this machine has a hub, `ccx init --hub`
with another folder stops and shows the one in use; add `--force` to switch (the old hub's files stay where they
are). The same goes for a `--snapshot` / `--external-sync` that would replace a different `layout.toml`.

No pipx? A virtual environment of its own does the same:

```bash
python3 -m venv ~/.relayo
~/.relayo/bin/python -m pip install relayo
```

```powershell
python -m venv "$env:USERPROFILE\.relayo"; & "$env:USERPROFILE\.relayo\Scripts\python.exe" -m pip install relayo
```

Then run `ccx` from that environment's `bin` (Windows: `Scripts`) folder, or link just `ccx` into a folder on your
PATH (putting the whole folder on PATH also puts its `python` and `pip` first).

**From the plugin marketplace** (the repository is its own marketplace, `relayo`):

```bash
claude plugin install relayo --marketplace SUPERD6/relayo#v0.8.2     # Claude Code 2.1.275+, one step
# older Claude Code: claude plugin marketplace add SUPERD6/relayo#v0.8.2
# then: claude plugin install relayo@relayo
codex plugin marketplace add SUPERD6/relayo@v0.8.2   # Codex 0.164
codex plugin add relayo@relayo
```

`#v0.8.2` / `@v0.8.2` fixes the marketplace to the git tag of that release, so the plugin stays on the code you
installed instead of following the default branch ([#686](https://github.com/SUPERD6/relayo/issues/686)); use the
tag of the version you want. Drop it to follow the default branch (unreleased commits included).
`ccx setup --advanced` fills in the tag of the installed ccx by itself.

<a id="from-relayline"></a>
**Installed it as relayline?** The project was called `relayline` before the rename
([#1384](https://github.com/SUPERD6/relayo/issues/1384)). The `ccx` command, your hub, your settings and every record
stay as they are, and nothing has to be done at once. When you do move, move ccx first, then the plugin: a ccx up to 0.8.2
does not know the plugin under its new name and adds its own hooks next to the plugin's.

**How to tell:** `pipx list` or `uv tool list` names `relayline`. Installed with pip, `python -m pip show relayline` does, run with the
Python it was installed with (often the one in `~/.relayline`). A ccx later than 0.8.2 also tells you in `ccx doctor`. That
`ccx --version` answers does not show it: the plugin and an installed `relayo` answer too. If you find it, do the point below that
fits instead of steps 1 to 5, then go on with step 6. If you don't, go back to step 1.

- **ccx installed with pipx, in this order:** `pipx uninstall relayline`, `pipx install --force relayo`,
  `ccx sync` (lists what it would change, see step 4; an AI shows the person the list and waits for a yes), `ccx sync --apply`,
  then trust the hook again in Codex (`/hooks`). The last two are needed: the hooks and skill links ccx
  wrote point into the old package's folder, which pipx deletes. `--force` is for the case that `relayo` is already there:
  the `ccx` command goes with `relayline`, and a plain install would not bring it back. What you pasted yourself from
  `ccx doctor --codex-rule` or `mcp_handoff.py config` ([MCP jobs](mcp-jobs.md)) names that folder too: print it again, and run
  `ccx mcp add --apply` again in the projects you connected. Installed with uv: the same with `uv tool` in place of `pipx`.
- **ccx installed with pip** (a virtual environment such as `~/.relayline` too), with that environment's Python:
  `python -m pip uninstall relayline`, then `python -m pip install relayo`; the environment stays where it is, whatever its
  name, so the hooks go on working. Both packages hold the same files, so uninstalling `relayline` after installing
  `relayo` takes `ccx` away with it. If that happened: `python -m pip uninstall relayline relayo`, then
  `python -m pip install relayo`.
- **ccx from a clone** goes on working after `git pull`, whatever name it was installed under; leave the clone's folder where
  it is, the hooks and skill links point into it. To have pipx show the new name, in this order:
  `pipx uninstall relayline`, the install script again, `ccx sync` and `ccx sync --apply` as above, then trust the hook again in Codex, and run
  `ccx mcp add --apply` again in the projects you connected.
- **The plugin in Claude Code** goes on working. Not pinned to a tag, it also goes on updating (the marketplace keeps an
  entry under the old name) and its skills are then called `relayo:...`; pinned, it stays on its tag. To move it:
  `claude plugin marketplace remove relayline` (this uninstalls the plugin and deletes its saved options and data), then
  the install command above.
- **The plugin in Codex** goes on working, but not pinned it no longer updates: Codex refuses a marketplace whose name
  changed. To move it: `codex plugin remove relayline@relayline`, `codex plugin marketplace remove relayline`, then the two
  commands above.

What was run: Claude Code 2.1.358 and codex-cli 0.180.0, not logged in, Linux, isolated home, a local git repository in
GitHub's place, pip 26.3, pipx 1.22.0, uv 0.11.32, 2026-12-24. Not run: Windows, macOS, a logged-in session.

The records below are from before the rename, so their commands say `relayline`.

**Checked 2026-11-28 (T2-3, [#543](https://github.com/SUPERD6/relayo/issues/543))**, both installs run for real from
GitHub, in an isolated home (temporary `HOME`/`USERPROFILE`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`; no login, no
credentials, your own config untouched), Claude Code 2.1.316 and codex-cli 0.164.0, Windows 11:

| Step | Result |
|---|---|
| `claude plugin install relayline --marketplace SUPERD6/relayline --json` | Works, non-interactive, no login and no `-y` needed: `relayline@relayline 0.8.0`, scope user, enabled. |
| `codex plugin marketplace add SUPERD6/relayline` | Works: adds the marketplace (git clone of the repository). It reads the same `.claude-plugin/marketplace.json`. |
| `codex plugin add relayline@relayline` | Works: `installed, enabled`, version 0.8.0, the five skills are in Codex's plugin cache. |
| Codex or Claude Code then *using* the skills in a session | Needs login, not run. |

- **Pinning a tag, checked 2026-11-30 ([#686](https://github.com/SUPERD6/relayo/issues/686))**, run for real from
  GitHub in an isolated home, Claude Code 2.1.316 and codex-cli 0.172.0 (the Codex flags were also read in `--help`;
  the Claude Code forms are in its docs, "Plugin commands reference"):
  - `claude plugin install relayline --marketplace "SUPERD6/relayline#v0.8.2" --json` works: `known_marketplaces.json`
    records `"ref": "v0.8.2"` and `installed_plugins.json` records the `gitCommitSha` of the tag's commit.
    `owner/repo@ref` is also accepted by `marketplace add` (docs; not run here).
  - `codex plugin marketplace add SUPERD6/relayline@v0.8.2` works (`--ref v0.8.2` is the long form, `--help`); its
    `config.toml` records `ref = "v0.8.2"`, and `codex plugin add relayline@relayline` then installs version 0.8.2.
  - A tag that does not exist fails cleanly in both (non-zero exit, nothing added).
  - **An earlier unpinned `relayline` marketplace blocks a pinned add** in both tools (Codex: "already added from a
    different source; remove it before adding this source"; Claude Code: "its source doesn't match its
    extraKnownMarketplaces entry"). To move to a tag, run `claude plugin marketplace remove relayline` /
    `codex plugin marketplace remove relayline`, then add again with the tag.
  - **`ccx setup` falls back:** it installs pinned to `v<ccx version>` when that is a plain release number. If the tag
    is not on GitHub (a version not released yet), or an unpinned marketplace is already there, it says so ("not
    pinned to vX (reason)") and installs from the default branch (or keeps the existing marketplace). A dev or
    pre-release, `.post` or local (`+local`) version (`0.9.0.dev1`, `0.9.0rc1`, `0.8.2.post1`, `0.8.2+local`) is never
    pinned, and neither is a ccx running from a source checkout (a `.git` next to the package: its version number is
    the last release while the code is newer); setup says why. A release therefore needs the tag `v<version>` pushed to
    GitHub (before PyPI), or the plugin installs unpinned. The note on a refused pinned add states only the fact
    ("the pinned marketplace add was refused: <message>"): adding the same tag again is not refused (Claude Code and
    Codex both answer "already added", exit 0, checked), so a refusal means another source is there.
  - **What `./` does:** the marketplace entry `"source": "./"` means the plugin is the marketplace repository itself.
    When the marketplace comes from git (as here), Claude Code copies the plugin into
    `~/.claude/plugins/cache/relayline/relayline/<version>/` (seen: `.../0.8.2`) and `${CLAUDE_PLUGIN_ROOT}` points
    there. The version comes from `plugin.json` first (a version written there keeps users on the cached copy until
    it changes), and the previous version directory is removed 14 days after an update or uninstall (Claude Code docs,
    "Plugin loading reference", read 2026-11-30; the cleanup was not waited for). Only a marketplace added from a
    local path loads the plugin in place, without a copy. Codex copies it to
    `$CODEX_HOME/plugins/cache/relayline/relayline/<version>/` (seen: `.../0.8.2`).
  - **Moving a pinned plugin to a newer tag (checked 2026-11-30 with `v0.8.1` to `v0.8.2`, Claude Code 2.1.316,
    codex-cli 0.172.0):** `claude plugin update relayline` answers "already at the latest version (0.8.1)" and
    `codex plugin marketplace upgrade relayline` keeps `ref = "v0.8.1"`: an update stays on the pinned tag. Adding the
    newer tag without removing first is refused (see above). What works:
    - Claude Code, 2 commands: `claude plugin marketplace remove relayline` (this also uninstalls the plugin, and
      deletes its saved options and data), then `claude plugin install relayline --marketplace SUPERD6/relayline#v0.8.2`.
      Afterwards `claude plugin list` shows 0.8.2, enabled, and `ccx doctor` shows no `plugin version` warning.
    - Codex, 3 commands: `codex plugin marketplace remove relayline` (the plugin stays enabled in `config.toml`, its
      marketplace is gone, so `plugin add` fails until it is back), `codex plugin marketplace add
      SUPERD6/relayline@v0.8.2`, `codex plugin add relayline@relayline`. Afterwards the plugin cache holds 0.8.2 and
      `config.toml` says `ref = "v0.8.2"`.
    - Between the first and the second Codex command the plugin is enabled but its marketplace record is gone;
      `ccx setup` and a `plugin marketplace` row in `ccx doctor` say so and print the two commands that finish it
      (Claude Code has no such state: its remove uninstalls the plugin too, checked). Only a marketplace that comes
      from `SUPERD6/relayline` is advised on: one merely named `relayline` from a fork or a local path is left alone, and
      a ref that is not a release tag (a branch) gets no "update stays" claim. `ccx doctor` suggests a tag to move to
      only when this ccx matches a release tag (not a dev, pre-release, `.post` or local version, not a source checkout).
    - A source checkout is a `.git` (directory, or the file of a worktree) right above the `ccx` package; the copies the
      tools keep in their plugin cache are not one although Codex's carries a `.git` (checked: Claude Code's cache copy has
      none, Codex's has).
    - `ccx setup --advanced` on an already enabled plugin changes nothing, but prints these commands when the
      marketplace is pinned to another tag, and an optional "pin it" note when it follows the default branch;
      `ccx doctor`'s `plugin version` warning gives the same remove + add commands for a pinned plugin (and keeps
      `plugin update` for an unpinned one). ccx removes nothing for you.
- **Can `ccx setup` install the plugin for you?** Yes, as an optional step of `ccx setup --advanced` ([#592](https://github.com/SUPERD6/relayo/issues/592)):
  where `claude` / `codex` is on PATH and the plugin is not enabled yet, it shows the commands above and runs them
  only after a yes (default no; it downloads from GitHub, needs no login). The one-question default path and `--yes`
  never do it, and without a terminal `ccx setup` only lists the commands. If a command fails, setup prints the
  command to run by hand and goes on with the `ccx sync` wiring; it needs nothing from the marketplace. The
  arguments were checked against `claude plugin install --help` (Claude Code 2.1.316) and `codex plugin add --help` /
  `codex plugin marketplace add --help` (codex-cli 0.164.0); the tests use fake CLIs, the real install was not run
  by this change. Where the plugin is enabled, `ccx sync` steps aside (see "No double wiring" below).
- **Windows and a deep `CODEX_HOME`:** Codex clones the repository under `<CODEX_HOME>/.tmp/marketplaces/.staging/...`
  and a fresh clone has no long-path support. With a long `CODEX_HOME` (we hit it at about 200 characters of
  prefix) `marketplace add` fails with `Filename too long` after the clone (the repository's deepest file is 96
  characters, measured with `git ls-files`). The default `%USERPROFILE%\.codex` is fine (about 85 characters of prefix). If you see that
  error, shorten `CODEX_HOME` or run `git config --global core.longpaths true`, then add again.
- **Windows and `.cmd` shims:** where ccx passes JSON or free text as an argument (`ccx sync` registering MCP servers,
  `ccx send`), it will not give it to a `.cmd` shim, because cmd.exe would re-interpret `&`, `|`, `%` and quotes. The
  standard npm layout (a `.exe` next to the shim, or `node_modules/@anthropic-ai/claude-code/cli.js` /
  `@openai/codex/bin/codex.js` next to it) is found by itself. With a non-standard layout the command stops with an
  error naming the variable: set `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` to the native executable.
  `ccx run` is the main path, so it is more lenient: with only a `.cmd` shim it still runs, and refuses only when an
  argument (a project path for `-C`, say) contains `&`, `|`, `%`, `^`, `<`, `>` or a line break (the shim's own path included), again naming the variable. It also refuses a command line over 7500 characters (cmd.exe stops at about 8100; on
  that path ccx writes a long `--settings` to a file sooner), and an argument holding `!` only while cmd's delayed
  expansion is on in the registry. The way out is the
  same: set `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` to the native executable (`.exe`), not to the `.cmd` shim. A refused run
  ends as an environment problem (`kind: env`): it does not move up to another model or agent.
- Codex prints a harmless warning about PATH aliases when `CODEX_HOME` is under the system temporary folder.

- **Claude Code** gets the five skills (as `relayo:agent-delegate`, `relayo:task-routing`, `relayo:task-split`,
  `relayo:task-checkpoint`, `relayo:project-manager`) and ccx's two hooks: the start-of-session shared-memory
  delta and the per-turn board / shared-document line. The hooks run the copy of ccx inside the plugin (`bin/ccx`, through `sh`; on Windows that is
  the Git Bash Claude Code uses for hooks), so they need Python 3.11+ but no separate install. Before `ccx init` they
  print nothing.
- **Codex** gets the five skills only. Its hooks stay with `ccx sync` (plugin hooks in Codex must be trusted by
  hand and are not offered here).
- **DeepSeek Harness (`dsh`)** has no plugin marketplace or skill install yet (its README, read 2026-10-25); `ccx sync`
  writes its lead instructions as before when `dsh` is on PATH. A `dsh` found only inside the installed desktop
  app is not connected by default; sync mentions it once as optional (put it on PATH, then `ccx sync` again).
- **Still install ccx itself** (`pipx install relayo`, then `ccx init` or
  `ccx setup`) to delegate from a terminal or from Codex. `ccx doctor` says so when the plugin is enabled but ccx is
  not installed on its own.
- **Two copies, two versions:** the plugin tracks the repository's default branch unless you added it pinned to a tag
  (the commands above; `ccx setup` pins it to its own version when that tag exists), while
  `pipx install relayo` gives the PyPI release, so the two can differ. The hooks and Claude Code's Bash tool run the
  plugin's copy; your terminal and Codex run the pipx one; both write the same hub. `ccx doctor` shows a `plugin version`
  warning when they differ, from either side (run from the terminal it reads the plugin's copy; run from Claude Code's
  Bash tool, which is the plugin copy, it runs `ccx --version` on the standalone ccx found on PATH, and says so if
  there is none): update both together (`pipx upgrade relayo` and `claude plugin update relayo`; the
  `update` subcommand is listed by `claude plugin --help` in Claude Code 2.1.316). The check compares version numbers
  only: it cannot see unreleased commits on the default branch that keep the same number; a plugin pinned to
  the tag does not have that gap ([#686](https://github.com/SUPERD6/relayo/issues/686), left over from [#661](https://github.com/SUPERD6/relayo/issues/661)).
- **No double wiring:** where the plugin is enabled, `ccx sync` leaves the Claude hooks and the five skills to it and
  takes out the copies it wrote earlier (`ccx:` hooks in `settings.json`, links in the tools' `skills/` folders);
  Codex's hook block stays. `ccx doctor` warns if a hook is still there twice.

**From a clone** (to develop, or to let `git pull` upgrade the skills linked into your hub):

```powershell
git clone https://github.com/SUPERD6/relayo
cd relayo
.\install.ps1 -Hub <your hub path>      # Windows; macOS/Linux (experimental, CI only): ./install.sh <hub path>
```

**The install script:**
- Runs `pipx install --editable .` if pipx is there, so `ccx` is on your PATH. Otherwise it tells you to add `bin/`
  to PATH.
- Runs `ccx init`, which only creates files and never changes existing ones. When this machine already uses another
  hub, it stops there and shows that hub; to switch, run it again with `-Force` (`./install.sh <hub path> --force`).
- Runs `ccx doctor`, which checks CLIs, logins and wiring and reports Unknown when unsure. Rows about ccx's own
  workings (routing prior, tier policy, hub layout, ...) show only when something is wrong there, or with `--verbose`.

**Then** run the guided first run, `ccx setup` (it explains each step and asks before changing anything), or do it
step by step:

```powershell
ccx sync            # dry run: lists every change, touches nothing
ccx sync --apply    # apply; each changed file is backed up as *.ccx-backup-YYYYMMDD
ccx selftest        # one tiny real task per installed agent on its cheapest model: login, parsing, start-up cost
```

Finally, open `/hooks` in Codex once and trust the "ccx: shared memory delta" hook.

**Already have a shared setup?** For example, one AGENTS.md both tools read and your own sync script. Plug it in:

```powershell
ccx init --hub <path> --snapshot AGENTS.md --external-sync "<your sync command>"
```

ccx then never edits the tools' instruction files, and leaves skills and MCP to your script. On a machine that
already has another hub, or a `layout.toml` with other values, it stops and says so; add `--force` to replace them.

## Commands

```text
ccx run "task" --from claude --files 3 --coupling cross --clarity goal   # routed by the rubric (recommended)
ccx run "task" --model gpt-6.1-sol --effort high                         # explicit model and effort
ccx run "task" --tier T2                                                 # fixed tier
     [--mode read] [--check "pytest -q tests/test_x.py"] [--kind code|read|research|write] [--minutes 60]
     [--review auto|on|off] [--reviewer AGENT[:MODEL[:EFFORT]]] [--risk visible] [--seat reviewer] [--worktree] [--task <id> --step <n>] [--no-subagents] [--no-fallback] [--force] [--bg [--wait 540]]
ccx quota [--probe]                   # each subscription window projected to its reset (what routing prices quota at)
ccx bench [refresh]                   # the public benchmark data routing uses, its age and credits
ccx run "task" --to gemini --tier T2                         # Gemini CLI as the sub-agent
ccx run "task" --to deepseek       # DeepSeek flash through Claude Code (key in DEEPSEEK_API_KEY), effort by difficulty
ccx run "task" --provider deepseek-codex     # the same model through Codex (a model provider set with -c, key from env)
ccx run "task" --to dsh --tier T2            # DeepSeek's own agent, DeepSeek Harness (headless profile)
ccx run "task" --provider glm                # smaller APIs through Claude Code: kimi, glm, qwen, openrouter (key needed)
ccx verify <run_id> --ok 1|0 [--note "..."]   # the lead's verdict: calibrates routing/splitting, closes the checkpoint step
ccx resume <run_id> "follow-up"       # same sub-session; also how an interrupted run continues
ccx run "task" ... --bg --wait 540     # detached, then waits in the same call: the final result, or (not done by
                                      # then) exactly the --bg output; the id goes to stderr at once.
                                      # `ccx resume ... --bg [--wait N]` likewise
ccx stop <run_id>                     # include child runs, or use runner.run_id from ccx q ls --long for a queue
ccx stop --all                        # pause this hub and stop active delegations and queues (experimental)
ccx stop --lift                       # confirm in a terminal or pass --yes (person only)
                                      # (during the check or review it starts nothing more and ends when that step ends)
ccx task status | resume <task>       # long tasks: one command continues the interrupted step (hands off on quota)
ccx handoff --by claude --to codex "what's done / decided / next" [--next "task 5" ...]   # switch leads; longer: --file FILE
ccx lead                                     # what each turn of your lead conversations re-reads and costs
ccx lead --breakdown | --cache | --suggest   # each re-read part / where the cache broke / a model for the lead itself
ccx sum -- python -m pytest -q               # run a command, show the lead only what matters (tests: failures); full output in .ccx/sum/
ccx fresh [--launch]                         # move a long conversation to a fresh one of the same tool, handoff from its file
ccx propose --lead claude:opus:high --minutes 30 "…"  # before offering to delegate: estimate, one line to say, recorded (--no ID, --stats)
ccx trial start | stop | report              # a week-long comparison: half the delegable tasks done by the lead, half delegated
ccx trial tag --arm native --session ID      # count a conversation that used Claude Code's own helpers / a workflow as a third half
ccx agents                                   # each agent CLI: vendor, what it can do, tested version, official or community
ccx way "brief" --risk low|visible|critical  # the risk picks the way: one agent / plan-build-accept / two versions (--yes)
                                             # visible: measured, not recommended (about 39x the spend, measured on clearly
                                             # specified medium tasks only); use ccx run --review on
ccx way --stats [--include-evals]           # per kind of work and tier: who is right the first time, how often rework
                                             # also first_right_strict (leaves out pieces whose first run itself failed, was
                                             # blocked, had ok false or failed its acceptance check, and pieces whose run had an
                                             # earlier attempt with ok false or a failed acceptance check, not for quota, login,
                                             # environment or timeout) and first_right_dropped (how many that took away); first_right
                                             # and the other numbers are unchanged
ccx discuss "question" [--dry-run]           # 2-3 vendors talk a costly decision through: propose, find faults, judge
ccx verify <run_id> --ok 0 --reason wrong     # your verdict (unjudged runs get a probable one after 12 h)
ccx verify --sample 5                        # spot-check 5 probable verdicts of this week: ok / wrong
ccx verify --list                            # JSON: finished runs with no verdict, last 7 days (read-only)
ccx verify --list --days 30 --project my-repo --state done  # filter pending runs; --days 0 = all history
ccx handoff --from-transcript codex --to claude   # the old lead can't write it (quota out): built from its session file
                                                  # (by code; a format the code can't read goes to a routed sub-agent, --no-model to skip)
ccx undo <run_id> [--apply] [--wrong]   # put back what a write run changed (new files moved aside); --wrong: also judge it wrong
ccx ask "question"                    # quick read-only second opinion from the other agent, low effort
                                      # [--model M [--effort E]] names the model, checked against security.allowed_models
                                      # [--no-fallback] hard pin: no model swap, no other vendor; stops with an error instead
ccx archive                           # preview finished sub-sessions. By default they are archived once results are final.
                                      # sessions.archive = after_run | hours | off
ccx archive --apply                   # archive them or retry failed archives
                                      # Shared Claude archives must be readable. Put missing copies back before retrying.
                                      # Reuse and restore know the saved file by its size and first and last 64 KB, so an archive
                                      # copied to another disk or back from a backup still restores. Damage only in the middle
                                      # of a larger file is not noticed. A file that is cut off or another one is refused: keep
                                      # it and return the original to the archive path. An entry of an older version has only the
                                      # file ID until the next clean-up. If only a copy is left for such an entry and
                                      # nothing is at the original path, copy it there and run --restore, which then keeps the
                                      # archived copy as a .bak file. Never copy it over a newer conversation there.
                                      # A file back at the live path blocks reuse, even if identical. Check both copies,
                                      # move the live file aside and retry --apply to keep the existing archive.
                                      # For a new archive, move any different file at the archive path aside first.
                                      # Claude archives and restores normally move the same file without a lasting backup.
                                      # On Linux and macOS, ccx prefers exclusive rename and can fall back to a hard link.
                                      # If neither operation can safely publish the file, ccx stops and keeps the source.
                                      # Copies are checked before publication. After a move, ccx checks it can read the file.
ccx archive --restore <run>           # retry a partial restore with the same run. Sessions archived later stay archived.
                                      # While a restore needs a retry, startup protects all sessions in that request.
                                      # It can still retry unrelated sessions in a run that shares a protected session.
                                      # Successfully resuming one session allows later cleanup even if others stay archived.
                                      # Resume matches both the tool and the session id, even if another tool uses the same id.
                                      # If Claude files conflict, check both, move the live one aside and retry --restore.
                                      # If ccx uses a link, copies a file or finds a matching file, check the original for late
                                      # writes. It stays as <id>.jsonl.*.bak beside the source, under projects on archive
                                      # or ccx-archive on restore. The command reports the path. Later moves leave it intact.
                                      # If a backup move or rollback fails, check the reported paths. Move any conflict
                                      # aside and put the original back at the source path before retrying.
                                      # If DSH's workspace.json disappears after an archive attempt, all runs sharing
                                      # that session wait for the file. Retry --apply for archives or --restore <run>
                                      # for the run whose restore failed.
                                      # Sessions that never used the desktop still need no archive when the file is absent.
ccx batch plan.json                   # independent tasks in parallel; parallel writers get separate worktrees
                                      # (with uncommitted changes they share the folder: commit first);
                                      # `deps` / `depends_on` are NOT read (output: deps_ignored): use `ccx q add --plan`
                                      # (`ccx q add --plan` does not keep per-task cwd / tier / model / effort / review, and warns)
ccx q add "title" --brief "..." [--dep q1] [--check CMD] [--minutes 30] [--budget 1]   # the project's work queue
ccx q run | resume | tree | done q3 --ok 1   # run every ready piece in parallel; a piece too big splits itself
ccx q add --plan plan.json            # a whole plan: {"tasks": ...} or task-split's {"pieces": ...} (depends_on, files)
ccx q add ... --request-id KEY        # not sure an earlier `q add` arrived? ask again with the same KEY: what is already
                                      # queued is returned (failed or done too: it is not run again), not added twice;
                                      # the same KEY for other work, or for a changed plan file, is refused
ccx q run --gate                      # dependents start only after your yes (`ccx verify RUN --ok 1` or `ccx q done
                                      # <id> --ok 1`; default off); parallel
                                      # writers get worktrees (clean checkout only), and what waits on one waits for
                                      # your merge + verdict; a piece whose dependency failed is marked dep_blocked
                                      # retry in a result means the next q run tries again. Before manual takeover,
                                      # wait for the runner to stop and use ccx q done ID --ok 0 (judges it wrong).
                                      # --retry cannot restore a parked piece. Finish it and use ccx q done ID --ok 1.
ccx q run --retry ID --force --reason "what changed"  # unparked, at the limit; also bypasses routing.mode=off and self_first
ccx q ls [--long]                     # one line a piece: id, state, agent, seconds, $ (a worktree piece not landed
                                      # yet shows `unmerged` with `next: read its changes, ccx verify RUN --ok 1,
                                      # then ccx q accept qN`, or `next: ccx q accept qN` once judged; an unfinished attempt
                                      # that left changes on a worktree branch shows that branch and how to go on,
                                      # and `q run` lists it under `unfinished`, not `unmerged`); --long = the full JSON
ccx q accept q1 q2 | --all-ready [--check CMD] [--dry-run]   # land worktree pieces: merge in dependency order,
                                      # joint check after each merge, take that merge back if it fails or if somebody
                                      # switched the project or committed meanwhile (then not accepted, also when the
                                      # check passed; features.md, Safety); refuses
                                      # unfinished / no_changes pieces and stops a piece at a conflict; an unverified
                                      # piece lands only when you name it, --all-ready leaves it out and lists it;
                                      # never pushes, never into main without --into-protected (the person's yes);
                                      # refuses a run you rejected (verify --ok 0); stops the batch when a rollback
                                      # fails or the check leaves edits in tracked files; merges the branch the
                                      # worktree has checked out, refuses a detached / moved one (features.md, Safety)
ccx route --files 3 --coupling cross ... [--lead claude:opus:high --ctx-files log.txt]  # recommendation; + self vs delegate
ccx plan size --minutes 240 --rung codex:gpt-6.1-sol:medium # how many pieces for a big task (task-split)
ccx show <run_id> [--full]            # compact result by default
ccx show <run_id> --wait [SECONDS]    # block until it (and a review fix round) is done, default 540 s; then the
                                      # same result as ccx run, else status=running: call it again
ccx stats [--summary]                 # per agent × tier; --summary: spend first, then a labelled saving estimate, cache share
ccx report [--days 30] [--publish]    # offline one-file dashboard; --publish commits it to your private repo
ccx report --daily [DAY] [--tz +08:00]     # one Markdown page for a day of real use (default today): delegations, right/failed/unverified, spend, wall clock, quota events, runs you marked wrong; read-only, written to <hub>/ccx/daily/DAY.md
ccx report --daily [DAY] --real-use   # add relay-check receipts, re-judged runs and the running count of comparable real delegations toward 20 (#541)
ccx report --daily [DAY] --quota-events [--quota-workspace DIR] [--quota-split DAY]   # add the quota-event section (decision 3 of the eval-rule decisions): events since 2026-11-19, verdict per event, summary
ccx ui [--project DIR] [--no-open] [--export FILE]   # live page on 127.0.0.1 (never calls a model; writes only yes/no on suggested notes)
ccx demo [--no-open] [--keep] [--export FILE]       # the same page on made-up data in a temp folder: no account, offline
ccx config set ui.lang zh            # language of ccx ui and of the lines ccx writes into conversations
ccx config set defaults.tradeoff 0.3  # the save <-> fast knob: save / balanced / fast, or 0..1
ccx config set routing.mode off      # delegate no work: do it yourself; ccx ask / discuss / run --mode read (a
                                     # cross-vendor review), mem, board as before; run / batch / q run / q resume /
                                     # way refuse without --force (auto = as shipped)
ccx ab done <id> --ok 1               # close an A/B sample (sampling is off by default); its ledger row keeps the run's size signals
ccx say --to codex --now "msg"   # message a live Codex desktop / interactive session (Codex only: a Claude Code
                                 # session, terminal or desktop app, has no way in for an outside message;
                                 # follow up a Claude sub-agent with ccx resume <run_id>)
                                 # also: ccx send --list | --thread <id> "msg" to pick the conversation yourself
                                 # say --now goes on the board, wrapped as a board message (data; machine-turn limit
                                 # for agents); send pushes the text as is. In the Codex desktop app say --now is
                                 # experimental (not verified): use send to reach a desktop app window
ccx say --to codex|claude|deepseek|all "msg"   # the board: open sessions in this project see it on their next turn
ccx board [--thread T] / ccx reply <id> "msg"  # read what is new for you / answer one (docs/board.md); longer: --file FILE, also on say
ccx peek codex|claude|deepseek        # shared work context: what another tool's open session here has been doing
ccx run --context auto|on|off ...     # attach the lead's recent work to a delegated task (auto: write tasks only)
ccx config set board.github owner/repo   # optional: mirror the board to a PRIVATE repo of yours (ccx board --sync)
ccx skills find pdf table             # search the shared skill library before writing a new skill
ccx skills install [--replace] [--apply]   # link this repo's skills into the hub (dry run first), so `git pull` upgrades them
ccx improve add <skill> "concrete problem" --fix "what to change"   # not recommended: file a GitHub issue instead
ccx mem add "one sentence" --by claude    # shared memory
ccx mem delta --as codex                  # the other side's new lines (the hook runs this)
ccx mem compact                           # fold the journal into the snapshot
ccx mem search gradle signing             # best notes first (BM25); --all-words: only notes with every word
ccx mem add "..." --kind pitfall          # preference|constraint|fact|pitfall|event; `ccx mem kinds --list`
ccx mem compact --by project              # one short block per project in memory/scenes.md
ccx ctx add "…" | show                    # project background file (create it with ccx project init)
ccx config set projects.roots "DIR;DIR" ; ccx projects scan   # catalog of your projects (hub, this machine only);
                                        # a root may be a link: the project is found by its real folder too
ccx config set projects.exclude "DIR;DIR"      # leave these out (absolute paths); temp folders are skipped anyway
ccx projects | projects show <name>      # list them / one: path, summary, rules to read first, recent work
ccx where "the desk pet"                # which project a sentence is about: one clear pick, else the candidates and why
                                         # a linked worktree is listed under its repository; two clones of one remote stay two, marked `same_repo_as`; a deleted folder is skipped
ccx run --project "the desk pet" "brief"   # delegate into it (its rules first; approval rules quoted, then --rules-ok)
                                         # counts as a manager's dispatch: a very small task is turned back, also when a person names --to (not with --model, --provider or a --tier above T0 too)
                                         # --force gets past the size check and other routing advice, not past the autonomy level (L1: --approved before edits; L0: proposes)
ccx autonomy --project desk-pet            # how much the manager does without asking: L0 / L1 (default) / L2
ccx project init | status | compact | prune [--apply] ; ccx inbox "note" --file mail.eml   # project layer (not recommended: `ccx ctx init`, use `project init`; `ccx inbox`, give the session the file's path)
ccx sync [--apply] [--only skills,memory,hooks,mcp] ; ccx doctor ; ccx uninstall [--apply]
```

**Storage & start-up context guardrails (`#1500`):** at session start, `pending_handoff` lists the newest handoff plus at most **5** older unseen one-liners (`HANDOFF_OLDER_MAX = 5`), omitting earlier ones with a count line while advancing the seen cursor, so those omitted files will not re-flood the next session start. They were only counted, not shown, so `prune` leaves them where they are (receipts excepted: what one says is also in the entry of the handoff it answers). `ccx project prune` is read-only **dry-run by default** (`--cwd` works either before or after `prune`); with `--apply`, it archives only already-seen handoffs beyond `--keep-handoffs` (default `50`, always keeping the newest baton, every unseen handoff, and those whose reader has not really got them: only counted at a start, asked for an acknowledgement (`--target-session`, or a wake notice to a tool that can show one, by `--wake` or `handoff.auto_wake`) and not answered, answered `blocked`, or never marked `read`; `kept` gives the reason, the `handoff_id` and who it waits for, and `kept_note` how to let one go; what starts before this version only counted is known only while `.ccx/handoff.receipts.json` still lists it as `delivered`) to `.ccx/archives/handoffs/`, archives `.ccx/reports/` files older than `--keep-reports-days` (default `30`) to `.ccx/archives/reports/`, keeps hub `runs/` report-only (`--keep-runs-days`, default `30`, never deletes ledger records), and removes only clean, merged, unlocked, inactive `ccx/*` (or detached) linked worktrees without `--force` (skipping symlinks/junctions, nested worktrees, active or starting runs, in-progress git operations, and non-`ccx/` user branches). A worktree that holds files git ignores (a `.env`, say) stays too, named under `ignored`, since removing it would delete the only copy; only what a tool makes again (`node_modules`, `__pycache__`, a virtual environment with nothing else in it, a tagged cache folder and the like) goes with it. The same for one with tracked files git was told not to look at (`assume-unchanged`, `skip-worktree`), named under `hidden`. Handoffs and reports that are in git are archived all the same, and listed under `tracked_by_git`, as `git status` then shows them as deleted.

**Controlled handoff wake & receipt state (`#1499`):** `ccx handoff` tracks four distinct states in `.ccx/handoff.receipts.json` — `delivered`, `read`, `accepted`, and `blocked` (reading or session-start display moves state at most to `read`, never `accepted`, and never downgrades `accepted`/`blocked`). Directed wake is **off by default** (`ccx config set handoff.auto_wake true`, default `false`, never starts a background daemon); opt in with `--wake [--target-session ID]` or `handoff.auto_wake = true` to leave a project-scoped `UserPromptSubmit` hook notice for the target client/session (shown on that session's next turn, expires after 24 h per `ccx/wake.py`, and does not push into an idle window; omitting `--target-session` matches the first next turn of the target client in this project, while same-vendor handoffs require a distinct `--target-session` to avoid waking the sender; broadcast `--to any` and tools without hook support degrade visibly as pending). Passing `--handoff-id ID` makes identical redelivery idempotent and rejects conflicting sender/target/content/session reuse. Confirm with `ccx handoff --ack ID --by AGENT --state read|accepted|blocked [--step ...] [--reason ...] [--write-receipt]` and inspect with `ccx handoff --receipt-status [--handoff-id ID]`; receipts always record `transfer_lead: false`, never overwrite `.ccx/handoff.md`, never trigger wake loops, and cannot themselves be acknowledged.

`verify --list` is an engineering-checked, read-only pending list (`{"pending": [...]}`), newest first.
It excludes running, ephemeral, dismissed, already judged (including probable verdicts), internal and evaluation runs;
`--include-evals` includes internal/evaluation runs but still excludes dismissed runs. `--days` uses the run's
timestamp and defaults to 7; 0 includes all history. When that window hides matching unjudged runs, the JSON adds
`older` (how many), `oldest` (the earliest date) and a `note` saying so; without hidden runs the output is unchanged. `--project` matches an exact project folder name or path,
and `--state` matches the result status (for example `done`, `partial`, `blocked`, `failed`). These filters also
work with `--sample N`; its existing `sample` JSON and interactive ok/wrong/skip behavior remain unchanged.
Worktree runs are grouped under their main repository using the same project resolution as the UI.
A folder-name selector includes all projects with that name; use a full project path to disambiguate.
On Windows, both folder-name and full-path comparisons ignore case. Missing or invalid working paths do not match.
`--list` refuses a run id, `--ok` or `--dismiss` alongside it, so listing cannot silently discard a verdict.
Run records use the ledger's retrying reader. The JSON includes `unreadable` (0 when all records were read),
and a note when records could not be read. This count covers all scanned records; their filter membership is unknown.
