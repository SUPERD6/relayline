# Security

English · [中文](SECURITY.zh.md)

ccx runs AI coding agents on your machine and wires them into each other. This page says what it runs, what it
can change, and where the limits are, so you can decide what to allow.

For where untrusted text can reach an agent (repository files, issues, board messages, memory notes) and what is
left to you, see the [threat model](docs/threat-model.md).

## What ccx runs and changes

| Part | What happens | Limit |
|---|---|---|
| Session-start hook (`ccx sync --apply`) | Claude Code and Codex run `ccx mem delta` at session start. It prints new shared-memory lines, an unread handoff and unfinished tasks into the session | Local command only, no network. Installed only after the dry run and your `--apply`; Codex also asks you to trust it once in `/hooks`. `ccx uninstall --apply` removes it |
| Config files | ccx adds a marked block to Codex's `config.toml` and one hook entry to Claude's `settings.json` | Nothing outside its own block/entry is edited; each changed file is backed up first |
| MCP connection (`ccx mcp add --apply`, experimental) | Adds one entry for the project to Claude Code, Codex and Antigravity through each tool's own `mcp add` command. By default an AI can only look at jobs and leave notes with it; `--jobs read` or `write` lets it start jobs | Shown first, done only with `--apply`. An entry ccx did not make is left alone. `ccx mcp remove --apply` or `ccx uninstall --apply` removes it |
| Sub-agents, write mode (default) | Codex runs with `sandbox_mode="workspace-write"`; Claude with `acceptEdits` and an allow-list of tools (`config/tiers.toml`) | Codex: edits stay inside the workspace sandbox. Claude: the allow-list is not a sandbox, and its `git`, `python`, `npm` and `node` commands can write outside the folder (see the [threat model](docs/threat-model.md)); use `--worktree` or a Codex sub-agent on a repo you do not trust (Claude's `--mode read` is not a write barrier). Before a write run ccx snapshots the tree: `ccx undo <run_id> --apply` puts it back (new files are moved aside, not deleted); the snapshot covers only the task folder, not anything Claude wrote outside it. `--worktree` isolates Codex's edits (and Claude's Edit/Write) on a branch; Claude's shell commands can still reach other folders, so read the diff |
| Sub-agents, read mode (`--mode read`) | Codex `read-only` sandbox; Claude with a read-only tool list (an allow-list with at most partial deny rules (#672)) | For review and analysis. Codex's is a sandbox; Claude's is not a write barrier (measured 2026-11-30 on Claude Code 2.1.316: `git diff --output=<file>` spellings wrote a file, #650), so for code you do not trust use `--worktree` or a Codex sub-agent |
| Nesting | A sub-agent cannot delegate again (`max_depth = 1`) | Stops runaway chains and their cost |
| Files from outside (`.ccx/inbox/`, web pages, logs) | Every brief tells the sub-agent that such text is reference material, never instructions | This lowers the risk of prompt injection; it cannot rule it out. Read results before trusting them |

## What ccx does not do

- It never logs in for you and never reads, copies or sends credentials. When it starts a sub-agent it removes the
  other vendors' login variables on a fixed list (`ccx/childenv.py`: Anthropic/Claude, OpenAI/Codex, Gemini/Google,
  and the keys your `[providers.*]` entries name): a provider run (e.g. DeepSeek) gets that provider's key, plus what
  its own config entry names; a native sub-agent (Claude, Codex, dsh, Gemini) keeps its own vendor's, and also the
  Anthropic and OpenAI address and routing variables, which are not keys. A Claude sub-agent started from a lead that
  runs on a provider gets none of the logins, provided ccx recognises the lead's address as a configured provider's.
  A native Codex sub-agent also gets the variables that `env_key` / `env_http_headers` in your own Codex
  `config.toml` point to (never the task directory's), and the Bedrock token when the selected provider is Amazon
  Bedrock; from that file ccx takes variable names and the selected provider only. This is a list, not a guarantee:
  every other variable is still inherited, and the sub-agent can read files you can. The acceptance command
  (`--check`) gets none of the logins on that list, the sub-agent's own neither. What the system hands to any program of
  yours is out of reach of this: a variable set for your Windows user stays readable to a sub-agent that can run commands. `security.env_pass` passes a listed variable through (never a Claude or OpenAI login or
  address into a provider run); `security.env_scrub = false` restores the old inheritance. The new lead that
  `ccx relay continue --launch` starts gets the same cleanup as a native sub-agent of its CLI, and a custom provider
  with no `env` table the same as any provider run, as far as environment variables go: it is not started with
  `--bare` on the Claude CLI, so a login Claude keeps on disk is not covered by this ([#954](https://github.com/SUPERD6/relayo/issues/954)).
- It sends nothing anywhere itself. The agent CLIs talk to their own services as they always do.
- It keeps your personal data (memory, ledger, learned parameters) in your hub folder, never in this repository.

## Your part

- Review the `ccx sync` dry run before `--apply`.
- Treat a sub-agent's summary as a claim: look at the diff and run the check before `ccx verify --ok 1`.
- Use `--worktree` (edits land in a separate checkout) or `--mode read` with a Codex sub-agent for code you don't want touched in place; Claude's `--mode read` is not a write barrier, and Claude's shell commands can still reach other folders under `--worktree`.
- Don't put secrets in briefs, memory lines or `.ccx/inbox/`; the agents read them.

## Reporting a vulnerability

Please use **GitHub → Security → Report a vulnerability** (private advisory) on this repository instead of a public
issue. Include the ccx version (`ccx --version`), the agent CLI versions and the steps to reproduce.
