- `ccx setup`, `ccx doctor`, `ccx agents --now` and a refused `ccx run` look for a tool in one way and give one line to
  follow for each official one that is missing: its maker's install command for this system and the page it is from, and
  `CCX_CLAUDE_BIN` / `CCX_CODEX_BIN` for a program ccx did not find. ccx installs nothing. A variable that names a program that
  is not there (or names a folder) now counts as not installed, and the line says what to correct, for the optional tools too:
  before, setup called the tool installed, doctor could not start it and a run stopped halfway. `--to auto` says so when
  it leaves a tool out for that (#1586).
- `ccx setup` ends with which tools were found, which were not, and what works with these. One tool is enough to start,
  and with none it says so, changes nothing and still ends with 2. Gemini CLI is marked optional, and a login ccx has no
  way to check is told apart from one that gave no clear answer. The installation page (EN + ZH) says what to do when Windows does
  not find `ccx`, and has one PowerShell line that needs neither pipx nor PATH (#1586).
- `ccx doctor` no longer sends you to `ccx sync` for a skill of a tool that has neither a program nor a folder here (#1585), and a `tiers.toml` or
  `settings.toml` that is not valid TOML gets a row that names the file and the place, with the other rows still shown,
  worked out without it (#2151).
- `ccx resume RUN --reviewer claude more` (also `--model` and the other options that take one free word) is refused with exit 2 on
  Python 3.13 too, as on 3.11 and 3.12: `more` may be the option's second word. Quote the brief or put it first (#2163).
- `ccx reply 1 --from deepseek "hi there"` works on Python 3.11 and 3.12 too, not only with the text first; so does a text
  that starts with `- `, a lone `-` (stdin) and words after `--`, there and for `ccx resume` (#1851, #2163).
