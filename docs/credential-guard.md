# Credential directory guard (experimental)

English · [中文](credential-guard.zh.md) · [Threat model](threat-model.md)

Enable with `ccx config set security.credential_guard true`. It is **off by default**;
existing commands, options, sandbox defaults, JSON meanings and verdicts are retained.
Append directories with `ccx config set security.credential_dirs "path-one;path-two"`.
Relative entries use the task's original working directory. This is an engineering
check, not measured protection against a hostile agent.

The guard runs before ordinary `ccx run` delegated attempts, including its resume,
fallback and reviewer paths. The separate `ccx relay` direct-Popen launcher does
**not** use this guard. Do not assume relay has these rules.

Only credential targets are denied: `.credentials.json` and `auth*` in default
and configured Claude homes; `auth*` (including `auth.json`) and root `*.sqlite*`
databases/sidecars in default and configured Codex homes, and the same `*.sqlite*`
in the database folder `CODEX_SQLITE_HOME` names when it is set; the entire project
`.ccx/eval-codex-home`; and explicitly configured extra directories. Of other sign-ins, those that are on the
computer when the run starts: `~/.claude.json` (also in `CLAUDE_CONFIG_DIR`), Gemini CLI's `~/.gemini/oauth_creds*` and
`~/.gemini/.env`, git's `~/.git-credentials` and `git/credentials`, GitHub CLI's `hosts.yml`,
and `~/.ssh/id_*`, public keys included (not for Codex on Windows, where the deny would stay on your key and ssh is
strict about who is named on it; not tried). Sign-ins kept in the system's keyring are no files and are not covered;
name any other file or folder yourself in `security.credential_dirs` (denied on Windows too, ssh keys included).
A `git push`, `gh` or `ssh` in the job that needs one of these files then fails, on Windows in later Codex sandbox
sessions too (below). Skills,
`projects/*/memory`, tool-results and other home contents are not blanket-denied.
Original and child homes are both included. Relative environment home paths use
the original task cwd or worker cwd, respectively, never ccx's process cwd.
`resolve(strict=False)` adds canonical aliases alongside original spellings. It
queries filesystem metadata (not pure string manipulation) to follow links,
junctions and supported Windows short names; no file content or directory listing
is read. Resolution failures retain the original spelling; alias coverage is not
guaranteed. Tests use temporary paths and a deterministic alias resolver stand-in.

Claude receives additive `permissions.deny` Read rules for the sensitive targets
and Bash command-pattern denies for recognizable path spellings.
Existing settings and denies are preserved. Inline settings are required when
enabled; uninspectable settings and permission bypass are refused before launch.
User configuration files are not edited. Read rules also cover recognized file
commands, but arbitrary Python/Node programs, recursive searches from a parent,
`cd ~ && cat .claude/.credentials.json`, path aliases and MCP can bypass tool rules (ccx's own search for provider read runs keeps the named files out).
On Windows, Bash rules include drive-letter/backslash, Git Bash `/c/...` and
`//c/...` forms, plus lowercase and uppercase whole-path spellings. Bash wildcard
rules are **case sensitive**; arbitrary mixed-case spellings remain a bypass. Read
paths use Claude's documented `//c/...` drive normalization; this is not a claim
that every tool matcher is case insensitive. A warning precedes launch. Use external
OS isolation when these paths must be inaccessible to every process.

Codex (since #289) runs under a **permission profile** instead of its legacy sandbox mode: ccx replaces its
own `-c sandbox_mode="read-only"` / `"workspace-write"` with `-c default_permissions="ccx-credential-guard-<run>"` and
an inline `-c permissions.ccx-credential-guard-<run>={extends=":read-only"|":workspace", filesystem={<target>="deny", ...}}`
for the same targets as Claude (but for ssh keys on Windows, above), plus `--ignore-rules`: execpolicy `allow` rules run commands outside the sandbox, where the deny does not apply (this also drops `forbidden` rules for the run). ccx's own `write_reach` arguments go too: this
profile writes in the task's folder and the temporary folder and says `network={enabled=false}`, or `true` for `write_reach = "network"`. `<run>` is new in every run. Nothing is written to the user's Codex config; `exec resume` gets the same arguments.
Launch is refused (configuration error, no attempt) when the arguments cannot be inspected or would defeat the
profile: `--sandbox`/`-s`, `--dangerously-bypass-approvals-and-sandbox`, `--approve-for-me`, `-p/--profile`,
`--full-auto`, `--yolo` (also as `--flag=value` or glued `-sVALUE`), `sandbox_mode="danger-full-access"`, an existing
`default_permissions`/`permissions*`/`profile`/`profiles*`/`sandbox_workspace_write` override, a whole `-c windows=`
table, a `--config=` spelling, an unparseable or oddly typed Codex config file, a protected path containing
`[ ] ? { }` (Codex reads those as glob syntax), or, on Windows, any sandbox other than **elevated** (unelevated,
unset or anything else; `windows.sandbox` from the last `-c`, else the last config file that sets it). With the guard
on, a Claude-to-Codex fallback on such a machine therefore stops the run with exit 3 instead of running unguarded. Measured (below): the unelevated
sandbox refuses to start any thread with deny-read entries, and the **elevated** sandbox enforces them by adding
`CodexSandboxUsers:(DENY)(R)` ACEs to the matching files and directories. **Those ACEs stay after the run** and
apply to every later Codex sandbox command on the machine (other projects, your own Codex sessions, runs with the
guard switched off); they affect only Codex's sandbox accounts, not you or the Codex process itself.
`ccx config set security.credential_guard false` takes them back: the first time it names a path, ccx writes down (in its
hub, paths only) which files Windows showed such an entry on already; those are left alone and listed, and so are the
files it changed, could not change or did not find. An entry you add yourself after that first time counts as ccx's. Of a
folder it takes the folder's own entry, which its files inherit. A Codex job still running can bring entries back, and a
drive can be away: run the command again then. To know the
files, ccx lists on Windows the names a pattern stands for; if that is more than 200 when it is first named, the run is
refused before Codex starts (name the folder instead). Editing the settings file by hand takes nothing
back. For entries from before ccx wrote this down, and any other: `icacls <path> /remove:d CodexSandboxUsers`. Taking
back was tried on a Windows computer after `codex sandbox` (0.177.3) had marked made-up files: its entries were gone, the
one from before stayed. The tests use a stand-in for `icacls`, and on Windows also the real one with the group `Guests`.
A whole `ccx run` followed by switching off was not tried. **Only files that are there when the run starts are named to Codex**, so that
nothing is made in the place of a missing one (for a pattern, the folder it starts from has to be there); **The
deny is on the files as they were at the start. A sign-in file that a program replaces with a new one while the job runs
is not covered from then on, nor is one that first appears then**, also where a pattern names it. `codex login`,
`git credential-store` and Claude Code (`~/.claude.json`, `claude mcp add`) replaced the file when they saved; `gh config
set -h <host>` wrote into the same `hosts.yml`; other commands were not looked at. A **folder** named in
`security.credential_dirs` also covers what is made or replaced inside it. **On Windows it does not cover a file moved in
from outside the folder**: the file keeps the permissions it had, and a later run does not add the entry either; on Linux
such a file was covered. The default list names no whole folders:
`~/.codex`, `~/.claude` and `~/.gemini` also hold skills, rules and programs that jobs use, and the other files are in
your home folder or beside settings. So name a folder only if it holds nothing a job needs, and do not count on the
guard for a file that is renewed during long jobs. All of this was seen with made-up files on 2026-12-23, on Linux (codex-cli
0.178.0) and on a real Windows computer (0.177.3); which commands replace the file was looked at on Linux only. Claude's
rules go by name, so a replaced file stays covered; of the other sign-ins above, one that first appears during the run
is not, unless a pattern names it and its folder was there at the start. An entry of `security.credential_dirs` that is not
there is named in the warning. Codex's permission profiles are **beta**. Not covered: MCP servers, Codex's in-process tools (for
example image viewing), and reads by the Codex process itself. Codex docs say a `sandbox_mode` in any loaded config
file selects the legacy sandbox instead of a profile; codex-cli 0.164.0 still applied the `-c` profile when checked,
so ccx does not refuse but records `config_sets_sandbox_mode: true` and says so in the warning. Config files checked, in Codex's layering
order (later wins): `CODEX_HOME/config.toml` (unless `--ignore-user-config`), then `.codex/config.toml` from the repository
root down to the task directory (read even if Codex would not trust the project; that can only add refusals). Managed (`requirements`) config is not inspected. On Linux, `codex sandbox` of
codex-cli 0.178.0 with these entries refused to read made-up files in place of the other sign-ins above and still read an
ordinary file (2026-12-23); a whole `ccx run` there, and macOS (Seatbelt per Codex docs), were **not** run.

Codex records `credential_guard: {status: "Unknown", mechanism: "codex-permission-profile", rules_added: true,
execpolicy_rules: "ignored"}`, plus `windows_sandbox: "elevated"` on Windows. Off Windows the warning says ccx did
not measure enforcement there (a whole `ccx run`; for Linux see above). Other adapters emit a warning **before launch**
and add `{status: "Unknown", mechanism: "unverified"}`; their sandbox arguments are preserved.
Claude records `status: "Unknown"` and `mechanism: "claude-permissions-deny"`: injected rules do not prove isolation.
`rules_added` means only that rules were injected into the launch settings.
Observed refusals are counted after each attempt: Codex `access_denied_commands` = shell commands that exited non-zero
with an access-denied message (`Access is denied`, `Permission denied`, `Operation not permitted`, ...); Claude
`refused_tool_calls` = the CLI's own `permission_denials` count (the same number as the attempt's existing
`permission_denials`). Both count refusals **whatever caused them** (the
guard, the sandbox, the allow-list): they are not attributed to the guard alone, and a read through a non-shell tool
is not seen. The top-level values are run totals. No credential contents or protected path list is added to the
record or warning.
CLI authentication and startup configuration loading are outside tool-level denies.

When enabled, each `attempts[n].credential_guard` preserves that attempt's launch
evidence, including attempts stopped by capacity fallback. Top-level `credential_guard`
keeps the weakest status across the run's attempts (`Fail`, then `Unknown`, then `Pass`),
with an `attempts` summary containing zero-based `n`, agent, model and guard evidence.
At equal status, `unverified` is weaker than injected rules. Its existing mechanism
and `rules_added` fields describe that weakest attempt, not the whole run; summaries
retain the others. For individual launch evidence, use `attempts[].credential_guard`.
Claude and Codex both report `Unknown`; injected rules or profiles do not imply `Pass`.
Launch warnings also appear in the run's `credential_guard_warnings` list with zero-based `attempt`,
agent and message. Compact `run`/`show` receipts include the aggregate and warnings.
With the lead's `line` preference, guard warnings or a non-`Pass` guard status keep
the full receipt visible. Direct line consumers also retain both guard fields.
Interrupted attempts retain their guard evidence when recovered. With the switch off,
none of these fields are added and existing receipt output is unchanged.

Generated Claude settings are limited to 22,000 characters; the complete quoted
command is limited to 30,000 UTF-16 units, below Windows's 32,767-unit ceiling.
Excessive rules/settings fail before launch, without truncating away protection.
Invalid guard configuration uses the existing configuration-error exit (3) and a
finished `error` record, not an interrupted/killed attempt; no CLI attempt is begun.

## CLI evidence (2026-11-05, Codex updated 2026-11-16)

- 2026-11-16 (#289): `codex-cli 0.164.0` on Windows 11. `codex exec --help` has `-c key=value`, `-p/--profile`
  (a config-file layer), `--sandbox`, `--ignore-user-config`; `codex sandbox --help` has `-P/--permission-profile`.
  [Official Codex permissions](https://learn.chatgpt.com/docs/permissions) (beta): `[permissions.<name>]` with
  `extends` and `filesystem` entries `read`/`write`/`deny`, selected by `default_permissions`; deny also blocks reads;
  globs supported; profiles do not compose with `sandbox_mode`; Windows `unelevated` refuses policies it cannot enforce.
- Measured with fake files only (`FAKE-TOKEN-FOR-TEST`), no model call: `codex sandbox -c permissions.g={...} -P g -- cmd /c type <file>`
  on the elevated backend refused denied files, a denied directory, absolute `auth*` / `*.sqlite*` globs and a
  `:workspace_roots` glob ("Access is denied."), left other files readable, and accepted missing paths; `icacls`
  then showed persistent `CodexSandboxUsers:(DENY)(R)` ACEs. The same on the unelevated backend failed every command
  ("Restricted read-only access requires the elevated Windows sandbox backend").
- Measured `codex exec` with the exact `-c default_permissions=... -c permissions.ccx-credential-guard={...}` arguments:
  unelevated home -> the thread did not start ("windows unelevated restricted-token sandbox cannot enforce deny-read
  restrictions directly; refusing to run unsandboxed"), no tokens spent; with the guard off the same task printed
  the fake token. A scratch home whose config also set `sandbox_mode = "danger-full-access"` gave the same refusal,
  i.e. the `-c` profile still applied.
- `ccx run --to codex` (scratch hub, eval home, fake `.env`): guard off -> the summary was `FAKE-TOKEN-FOR-TEST`;
  guard on -> refused before launch (exit 3, unelevated sandbox), no attempt. **Not measured:** a full `ccx run`
  on the elevated sandbox (the only elevated, logged-in home was the user's own, which was left untouched).
- [Official Claude permissions](https://code.claude.com/docs/en/permissions)
  document deny precedence, absolute `//` Read patterns (Windows drive normalization),
  Bash `*` wildcards anywhere in a command pattern (including `Bash(*...*)`) and
  the arbitrary-program limitation. Checked official docs 2026-11-05; adapter baseline:
  Claude Code 2.1.309; no real Claude/model invocation was performed for this change.

Tests use temporary stand-in homes and `tests/fakes` only. They check path
construction, settings preservation, the Codex profile arguments and refusals, warnings,
refusal counts and the `ccx run` launch wiring from outside the repository. They do not
establish real CLI or OS enforcement; the measurements above do, for the stated version and platform only.
