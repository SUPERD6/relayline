# Install and commands

English · [中文](install.zh.md) · back to the [README](../README.md)

## Windows source ZIP stops partway through extraction

If the extractor reports a missing file deep under `scripts/eval/`, the full path may be too long for that
extractor. Keep the original trusted ZIP and the partial copy. Extract the ZIP again into a **new, short, empty**
folder near the drive root. Allow room for the folder name inside the ZIP. No system settings need to change.

Open PowerShell in the extracted folder containing `ccx.py`. This read-only check looks for the entry point,
the package and the file with the longest path (extraction failed on a long path in
[#1444](https://github.com/SUPERD6/relayline/issues/1444)).

```powershell
$files = @(
    'ccx.py'
    'ccx/__init__.py'
    'docs/research/data/round2-bc/selection-env/top-pypi-packages-30-days.min.json'
)
Get-Item -LiteralPath $files -ErrorAction Stop | Select-Object -ExpandProperty Name
```

Expect three names. The last should be `top-pypi-packages-30-days.min.json`. This is a spot check for this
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
anything on Windows (the tests job covers Windows); the human walkthrough stays [#555](https://github.com/SUPERD6/relayline/issues/555).
It adds to, and does not replace, `scripts/walkthrough.py` above.

## Install

**Requirements:**
- Python 3.11+ (standard library only).
- `codex` or `claude`, logged in. One of them is enough to start; a review by another company's AI, and going on
  elsewhere when a quota is used up, need both. `dsh` (DeepSeek Harness) optional; `gemini` optional and only as a
  sub-agent (adapter written from its docs, not run for real).

`ccx setup`, `ccx doctor` and `ccx agents --now` show how to install the one that is missing. ccx only shows the command;
it never installs another company's tool. The commands, word for word from each maker's page (read 2026-12-31):

| Tool | Linux, macOS | Windows PowerShell |
|---|---|---|
| Claude Code ([page](https://code.claude.com/docs/en/setup)) | `curl -fsSL https://claude.ai/install.sh \| bash` | `irm https://claude.ai/install.ps1 \| iex` |
| Codex ([page](https://github.com/openai/codex)) | `curl -fsSL https://chatgpt.com/codex/install.sh \| sh` | `powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 \| iex"` |

**Without a clone** (the skills and config ship inside the package):

```bash
pipx install relayline
ccx setup        # guided: one question (recommended settings); --advanced asks every step
ccx run --to codex --mode read "Summarise README.md in three lines for a new user: what this project does, how to install it, and the first command to try"
```

To use the latest code that has not been released yet: `pipx install git+https://github.com/SUPERD6/relayline`.

The `ccx run` example is read-only. Run it from a project folder containing `README.md` (a git repository for the README's `--check` version).

<a id="first-edit-in-a-new-project"></a>

**First edit in a new project.** Before the first job that can change files, `ccx run` asks for your permission
and remembers your approval for this project. In your own terminal it asks `[y/N]` even with `--bg`, or uses Windows Hello
if enabled. If an AI or background script cannot get your confirmation, the job does not start. Check the
folder and, if you agree, type the displayed command in your own terminal, e.g. `ccx held "FOLDER" --kind first --ok`.
Answer `y` when prompted, then retry the original run. [FAQ](faq.md) explains how to find the command again.

**Protected branches.** Approving edits does not authorize the sub-agent to push to the remote main branch.
ccx tries to block ordinary `git push` commands to the project's remotes, but cannot prevent every push.
To merge a finished queue item's worktree branch into local `main`, review the changes, check out `main`,
then run `ccx q accept --into-protected q1` (experimental, replace `q1` with the item's ID).
This does not push. If you decide to update the remote, push it yourself.

To set up manually, run `ccx init --hub <your hub path>`, `ccx sync`, `ccx sync --apply`, `ccx doctor`. The hub is one folder
of your own for shared memory, skills and the record of every run. Once this machine has a hub, `ccx init --hub`
with another folder stops and shows the one in use; add `--force` to switch (the old hub's files stay where they
are). The same goes for a `--snapshot` / `--external-sync` that would replace a different `layout.toml`.

`ccx uninstall` only previews what would be removed. `ccx uninstall --apply` removes the listed integrations,
such as hooks and managed blocks. Your records stay: [step by step](#take-it-out-again).

No pipx? A virtual environment of its own does the same:

```bash
python3 -m venv ~/.relayline
~/.relayline/bin/python -m pip install relayline
```

```powershell
python -m venv "$env:USERPROFILE\.relayline"; & "$env:USERPROFILE\.relayline\Scripts\python.exe" -m pip install relayline
```

Neither pipx nor PATH, in one line of Windows PowerShell (5.1 and later):

```powershell
python -m pip install --user relayline; if ($?) { python -m ccx setup }
```

`python -m ccx` is `ccx` under another name: every command on this page works that way, and it needs no PATH entry.

**"ccx" is not recognized (or `claude`, `codex`, `gemini`), though it is installed.** The terminal does not know its folder yet.

1. Open a new terminal first: one that was open during the installation keeps its old PATH.
2. PowerShell: `Get-Command ccx` (cmd: `where.exe ccx`) shows what is found. Nothing for a ccx from pipx: run
   `pipx ensurepath` and open a new terminal. Meanwhile use `python -m ccx` (installed with pip), or `python ccx.py`
   in a checkout of this repository.
3. For `claude`, `codex` or `gemini` that ccx does not find (`Get-Command gemini` shows where it is), name the program itself: `$env:CCX_CLAUDE_BIN = "C:\full\path\claude.exe"`
   (`CCX_CODEX_BIN`, `CCX_GEMINI_BIN` for the others) for this terminal. Give the `.exe` or `.cmd` file, not the
   `.ps1` that PowerShell may show first. A variable that names a program that is not there counts as not
   installed, and `ccx setup` says so.

With a virtual environment of its own (above), run `ccx` from that environment's `bin` (Windows: `Scripts`) folder, or link just `ccx` into a folder on your
PATH (putting the whole folder on PATH also puts its `python` and `pip` first). On Linux and macOS:

```bash
mkdir -p ~/.local/bin && ln -s ~/.relayline/bin/ccx ~/.local/bin/ccx
```

To remove an installation made this way, run `ccx uninstall --apply` first, then delete the environment and the link (Linux and macOS):

```bash
rm -r ~/.relayline && rm ~/.local/bin/ccx
```

On Windows, delete the folder `%USERPROFILE%\.relayline`, and the `ccx.cmd` you made for it if there is one.

**Windows, with a `ccx.cmd` of your own on PATH:** PowerShell and cmd find it, Git Bash does not, and Claude Code runs
its commands in Git Bash. `ccx sync --apply` (part of `ccx setup`) then writes a small `ccx` beside it that starts the
same ccx; run it once if you installed earlier, and again when you change the `ccx.cmd` (it then rewrites that file, or
takes it away where it no longer fits). It reads the plain form only, one line such as
`"C:\path\python.exe" -X utf8 "C:\path\ccx.py" %*`, and says so when yours is another; `ccx.cmd` typed in full always
works in Git Bash. A file or folder that already has that name is left alone, `ccx doctor` says when Git Bash lacks it,
and `ccx uninstall --apply` removes it. The installs above, and the `bin/` folder of a clone, need none of this.

**From the plugin marketplace** (the repository is its own marketplace, `relayline`):

```bash
claude plugin install relayline --marketplace SUPERD6/relayline#v0.8.2     # Claude Code 2.1.275+, one step
# older Claude Code: claude plugin marketplace add SUPERD6/relayline#v0.8.2
# then: claude plugin install relayline@relayline
codex plugin marketplace add SUPERD6/relayline@v0.8.2   # Codex 0.164
codex plugin add relayline@relayline
```

`#v0.8.2` / `@v0.8.2` fixes the marketplace to the git tag of that release, so the plugin stays on the code you
installed instead of following the default branch ([#686](https://github.com/SUPERD6/relayline/issues/686)); use the
tag of the version you want. Drop it to follow the default branch (unreleased commits included).
`ccx setup --advanced` fills in the tag of the installed ccx by itself.

**Checked 2026-11-28 (T2-3, [#543](https://github.com/SUPERD6/relayline/issues/543))**, both installs run for real from
GitHub, in an isolated home (temporary `HOME`/`USERPROFILE`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`; no login, no
credentials, your own config untouched), Claude Code 2.1.316 and codex-cli 0.164.0, Windows 11:

| Step | Result |
|---|---|
| `claude plugin install relayline --marketplace SUPERD6/relayline --json` | Works, non-interactive, no login and no `-y` needed: `relayline@relayline 0.8.0`, scope user, enabled. |
| `codex plugin marketplace add SUPERD6/relayline` | Works: adds the marketplace (git clone of the repository). It reads the same `.claude-plugin/marketplace.json`. |
| `codex plugin add relayline@relayline` | Works: `installed, enabled`, version 0.8.0, the five skills are in Codex's plugin cache. |
| Codex or Claude Code then *using* the skills in a session | Needs login, not run. |

- **Pinning a tag, checked 2026-11-30 ([#686](https://github.com/SUPERD6/relayline/issues/686))**, run for real from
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
- **Can `ccx setup` install the plugin for you?** Yes, as an optional step of `ccx setup --advanced` ([#592](https://github.com/SUPERD6/relayline/issues/592)):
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

- **Claude Code** gets the five skills (as `relayline:agent-delegate`, `relayline:task-routing`, `relayline:task-split`,
  `relayline:task-checkpoint`, `relayline:project-manager`) and ccx's two hooks: the start-of-session shared-memory
  delta and the per-turn board / shared-document line. The hooks run the copy of ccx inside the plugin (`bin/ccx`, through `sh`; on Windows that is
  the Git Bash Claude Code uses for hooks), so they need Python 3.11+ but no separate install. Before `ccx init` they
  print nothing.
- **Codex** gets the five skills only. Its hooks stay with `ccx sync` (plugin hooks in Codex must be trusted by
  hand and are not offered here).
- **DeepSeek Harness (`dsh`)** has no plugin marketplace or skill install yet (its README, read 2026-10-25); `ccx sync`
  writes its lead instructions as before when `dsh` is on PATH. A `dsh` found only inside the installed desktop
  app is not connected by default; sync mentions it once as optional (put it on PATH, then `ccx sync` again).
- **Still install ccx itself** (`pipx install relayline`, then `ccx init` or
  `ccx setup`) to delegate from a terminal or from Codex. `ccx doctor` says so when the plugin is enabled but ccx is
  not installed on its own.
- **Two copies, two versions:** the plugin tracks the repository's default branch unless you added it pinned to a tag
  (the commands above; `ccx setup` pins it to its own version when that tag exists), while
  `pipx install relayline` gives the PyPI release, so the two can differ. The hooks and Claude Code's Bash tool run the
  plugin's copy; your terminal and Codex run the pipx one; both write the same hub. `ccx doctor` shows a `plugin version`
  warning when they differ, from either side (run from the terminal it reads the plugin's copy; run from Claude Code's
  Bash tool, which is the plugin copy, it runs `ccx --version` on the standalone ccx found on PATH, and says so if
  there is none): update both together (`pipx upgrade relayline` and `claude plugin update relayline`; the
  `update` subcommand is listed by `claude plugin --help` in Claude Code 2.1.316). The check compares version numbers
  only: it cannot see unreleased commits on the default branch that keep the same number; a plugin pinned to
  the tag does not have that gap ([#686](https://github.com/SUPERD6/relayline/issues/686), left over from [#661](https://github.com/SUPERD6/relayline/issues/661)).
- **No double wiring:** where the plugin is enabled, `ccx sync` leaves the Claude hooks and the five skills to it and
  takes out the copies it wrote earlier (`ccx:` hooks in `settings.json`, links in the tools' `skills/` folders);
  Codex's hook block stays. `ccx doctor` warns if a hook is still there twice.

<a id="give-work-out-from-antigravity"></a>

**Give work out from Antigravity** (experimental, only when you ask for it): with this on, "let Claude do it", said in
Antigravity, goes out through ccx, as it does in Claude Code and Codex.

```bash
ccx skills antigravity on             # shows what it would do
ccx skills antigravity on --apply     # links the agent-delegate skill into ~/.gemini/config/skills, where the app, agy and the IDE look
```

Then open a new conversation in Antigravity. In `agy`, `/skills` lists `agent-delegate` (`/skills reload` reads it in a conversation
that is open). On Windows it takes
`agy` 1.6.2 or later: before that it did not follow the kind of link ccx makes there ([its changelog](https://antigravity.google/changelog)).

- **Whether you are asked** before Antigravity runs a command, and before it runs one outside its sandbox (ccx has to: in there it
  cannot write its records or reach the other agent), depends on the permission mode you chose in Antigravity: some let it
  through without a question. To see each job before it goes out, choose one that asks, and allow it this once, not always.
- What ccx asks you yourself, such as the [first time AIs may change a project](#first-edit-in-a-new-project) or a higher limit for a
  job that is under way, you still type in a terminal of your own; the whole list: [what only you decide](threat-model.md#what-only-you-decide).
- The skill's description takes about 100 tokens of every turn in Antigravity.
- Off again: `ccx skills antigravity off --apply`; `ccx uninstall --apply` takes the link out too. A folder or link of that name that
  ccx did not make, or has no record of, is named and left.
- After ccx moved or was updated by a new install, run `ccx sync --apply` once, with the ccx of your terminal: the link then leads to
  that copy. `ccx doctor` says when it leads nowhere.

Tried with the real `agy` 1.6.7 on Linux, a stand-in for its model and a stand-in for Claude; not on Windows, nor in the desktop app
or the IDE. Where skills go: [Antigravity's own page](https://antigravity.google/docs/skills), read 2027-01-01.

**From a clone** (to develop, or to let `git pull` upgrade the skills linked into your hub):

```powershell
git clone https://github.com/SUPERD6/relayline
cd relayline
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
ccx selftest        # one tiny real task per installed agent (billed per token: only with --agents) on its cheapest model: login, parsing, start-up cost
```

Finally, open `/hooks` in Codex once and trust the "ccx: shared memory delta" hook.

**Already have a shared setup?** For example, one AGENTS.md both tools read and your own sync script. Plug it in:

```powershell
ccx init --hub <path> --snapshot AGENTS.md --external-sync "<your sync command>"
```

ccx then never edits the tools' instruction files, and leaves skills and MCP to your script. On a machine that
already has another hub, or a `layout.toml` with other values, it stops and says so; add `--force` to replace them.

### Take it out again

1. Let jobs and lists finish, or stop them, and close `ccx ui` and your open conversations with the AI tools. `ccx uninstall` shows what would go; nothing changes yet.
2. `ccx uninstall --apply` takes out what ccx put into your AI tools: hooks, marked blocks, skill links, MCP servers. Before ccx
   changes one of their settings files it makes a copy beside it. A copy is removed too when all it holds is in the file still or
   was written by ccx (the shared memory as it was then too), and so are a file ccx made that is empty then and its own folders with nothing in them. Where you wrote
   something inside ccx's own part, a copy with it stays and the list names it. What you added by hand to ccx's own entry
   (`ccx mcp add`) in a file ccx keeps no copies of, such as `~/.claude.json`, or changed there, goes with the entry; the preview says so.
3. It ends with a list of what is still there, each with where it is and how to remove it. These stay, because they are yours:

   | What | Where | Why it stays |
   |---|---|---|
   | The hub: the record of every job, what `ccx undo` needs, the shared memory, and the small files ccx keeps for itself beside them | `~/.ccx-hub`, unless you chose another | It cannot be made again |
   | Conversations of jobs Claude Code did, which ccx moved out of its list (`ccx archive`) | `~/.claude/ccx-archive` | They are yours. `ccx archive --restore` needs the hub and the program; the list says how to move one back by hand. Those of Codex jobs are in the archive of Codex itself |
   | The file that says where the hub is | `~/.ccx/config.toml` | Without it another hub is not found again |
   | A copy of a settings file that may hold something the file does not hold now, or that an older ccx made | beside them, `.ccx-backup-` and the date in the name | You may want something back from them |
   | If you use the DeepSeek app: its file as it was before ccx last changed it, and changes ccx could not write there | `~/.dsh/storages`, `.ccx-` in the name | You may want the first back; the second does nothing without ccx |
   | `.ccx` folders, working copies and `ccx/...` branches, where you used them | in and beside your projects | There may be work in them |

4. None of your records wanted? The list has one command that deletes the hub and the file that names it, made for the places on
   your machine: copy it from there (`ccx uninstall` shows the list again). It looks like this, here for someone called `you`:

   ```bash
   [ -d /home/you/.ccx-hub ] && rm -rf -- /home/you/.ccx-hub && rm -f -- /home/you/.ccx/config.toml
   ```

   ```powershell
   if (Test-Path "C:\Users\you\.ccx-hub") { cmd /c rmdir /s /q "C:\Users\you\.ccx-hub"; if (-not (Test-Path "C:\Users\you\.ccx-hub")) { del "C:\Users\you\.ccx\config.toml" } }
   ```

   This also deletes the shared memory, ccx's settings and its list of MCP servers, and none of it can be brought back. Where the
   hub also holds skills of your own or other things, is a link, or cannot be looked at, the list gives no such command and says
   what to look at. It gives none either for a name with unusual characters.
5. The program last: `pipx uninstall relayline`, or as the list says for the way you installed it.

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
                                      # (with uncommitted changes they share the folder and take turns: commit first);
                                      # `deps` / `depends_on` are NOT read (output: deps_ignored): use `ccx q add --plan`
                                      # (`ccx q add --plan` does not keep per-task cwd / tier / model / effort / review, and warns)
ccx q add "title" --brief "..." [--dep q1] [--check CMD] [--minutes 30] [--budget 1]   # the project's work queue
ccx q add "part" --parent 1           # 1 means q1. If an older version stored the parent as 1, repeating this
                                      # returns the pending piece unchanged. Use --again for another copy.
ccx q run | resume | tree | done q3 --ok 1   # run every ready piece in parallel; a piece too big splits itself
ccx q add --plan plan.json            # a whole plan: {"tasks": ...} or task-split's {"pieces": ...} (depends_on, files)
ccx q add ... --request-id KEY        # not sure an earlier `q add` arrived? ask again with the same KEY: what is already
                                      # queued is returned (failed or done too: it is not run again), not added twice;
                                      # the same KEY for other work, or for a changed plan file, is refused
ccx q add ... --again                 # the list has a piece that asks for the same, word for word, and is still to be done: without
                                      # this nothing is added and that one is named; with it the work is done once more
ccx q run --gate                      # dependents start only after your yes (`ccx verify RUN --ok 1` or `ccx q done
                                      # <id> --ok 1`; default off); parallel
                                      # writers get worktrees (clean checkout only), and what waits on one waits for
                                      # your merge + verdict; a piece whose dependency failed is marked dep_blocked
                                      # retry in a result means the next q run tries again. Before manual takeover,
                                      # wait for the runner to stop and use ccx q done ID --ok 0 (judges it wrong).
                                      # --retry cannot restore a parked piece. Finish it and use ccx q done ID --ok 1.
ccx q run --retry ID --force --reason "what changed"  # unparked, at the limit; also bypasses routing.mode=off and self_first
ccx q run --retry ID --if-run RUN     # only while RUN is still that piece's last run (the commands ccx suggests have it)
ccx q ls [--long]                     # one line a piece: id, state, agent, seconds, $ (a worktree piece not landed
                                      # yet shows `unmerged` with `next: read its changes, ccx verify RUN --ok 1,
                                      # then ccx q accept qN`, or `next: ccx q accept qN` once judged; an unfinished attempt
                                      # that left changes on a worktree branch shows that branch and how to go on,
                                      # and `q run` lists it under `unfinished`, not `unmerged`); --long = the full JSON
ccx q confirm [q2 ... | --all]        # what is in the project's queue file and was not written by ccx (`q ls` says so) does
                                      # nothing until you take it over: shows it and gives the command; --ok 0 sets it aside.
                                      # You deleted the queue file and want an empty queue: ccx q confirm deleted
ccx q accept q1 q2 | --all-ready [--check CMD] [--dry-run]   # land worktree pieces: merge in dependency order,
                                      # joint check after each merge, take that merge back if it fails or if somebody
                                      # switched the project or committed meanwhile (then not accepted, also when the
                                      # check passed; features.md, Safety); refuses
                                      # unfinished / no_changes pieces and stops a piece at a conflict; an unverified
                                      # piece, or one whose check misses its change, lands only when you name it: --all-ready lists it;
                                      # never pushes, never into main without --into-protected (the person's yes);
                                      # refuses a run you rejected (verify --ok 0); stops the batch when a rollback
                                      # fails or the check leaves edits in tracked files; merges the branch the
                                      # worktree has checked out, refuses a detached / moved one (features.md, Safety);
                                      # several at once: each check runs again on the final code when something landed
                                      # after it; `broken_together` (exit 2) names the pieces that do not go together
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
ccx ui [--project DIR] [--no-open]   # the chat page (experimental) on 127.0.0.1: say what you want done; a job starts when you click Start
ccx ui --overview [--export FILE]    # the overview: who works on what, what waits for you, quota, spend (never calls a model)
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
ccx skills antigravity on|off [--apply]    # experimental: the agent-delegate skill for Antigravity (see above)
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
                                         # a very small task goes out when --to names who does it; without --to it is turned back
                                         # --force gets past the size check and other routing advice, not past the autonomy level (L1: --approved before edits; L0: proposes)
ccx autonomy --project desk-pet            # how much the manager does without asking: L0 / L1 (default) / L2
ccx project init | status | compact | prune [--apply] ; ccx inbox "note" --file mail.eml   # project layer (not recommended: `ccx ctx init`, use `project init`; `ccx inbox`, give the session the file's path)
ccx sync [--apply] [--only skills,memory,hooks,mcp,command] ; ccx doctor ; ccx uninstall [--apply]
ccx mcp add | status | remove | config NAME   # connect the AI tools to this project over MCP (mcp-jobs.md)
```

**Storage & start-up context guardrails (`#1500`):** at session start, `pending_handoff` lists the newest handoff plus at most **5** older unseen one-liners (`HANDOFF_OLDER_MAX = 5`), omitting earlier ones with a count line while advancing the seen cursor, so those omitted files will not re-flood the next session start. They were only counted, not shown, so `prune` leaves them where they are (receipts excepted: what one says is usually also in the entry of the handoff it answers, and its own text is in the pack). `ccx project prune` is read-only **dry-run by default** (`--cwd` works either before or after `prune`); with `--apply`, it puts old files into one pack that can be opened again ([tidying up](tidy.md)): only already-seen handoffs beyond `--keep-handoffs` (default `50`, always keeping the newest baton, every unseen handoff, and those whose reader has not really got them: only counted at a start, asked for an acknowledgement (`--target-session`, or a wake notice to a tool that can show one, by `--wake` or `handoff.auto_wake`) and not answered, answered `blocked`, or never marked `read`; `kept` gives the reason, the `handoff_id` and who it waits for, and `kept_note` how to let one go; what starts before this version only counted is known only while `.ccx/handoff.receipts.json` still lists it as `delivered`), and `.ccx/reports/` files older than `--keep-reports-days` (default `30`). It keeps hub `runs/` report-only (`--keep-runs-days`, default `30`, never deletes ledger records; `--run-output` packs what old runs printed), and removes only clean, merged, unlocked, inactive `ccx/*` (or detached) linked worktrees without `--force` (skipping symlinks/junctions, nested worktrees, active or starting runs, in-progress git operations, and non-`ccx/` user branches). One that is not pushed, or that unfinished work needs, stays as well ([which ones](tidy.md)). A worktree that holds files git ignores (a `.env`, say) stays too, named under `ignored`, since removing it would delete the only copy; only what a tool makes again (`node_modules`, `__pycache__`, a virtual environment with nothing else at its top level, a tagged cache folder and the like) goes with it. The same for one with tracked files git was told not to look at (`assume-unchanged`, `skip-worktree`), named under `hidden`. Handoffs and reports that are in git are archived all the same, and listed under `tracked_by_git`, as `git status` then shows them as deleted.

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
