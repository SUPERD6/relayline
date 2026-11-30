# Gemini CLI and Antigravity as sub-agent and lead (2026-11-29)

English · [中文](2026-11-29-gemini-antigravity.zh.md)

Research only, nothing built. No CLI was installed, nothing was logged in, no credentials were touched: every fact
below comes from public documentation pages read on **2026-11-29** (all `antigravity.google/docs/...` and
`geminicli.com/docs/...` pages show no "last updated" date unless a date is quoted). Pages were read through a
fetching sub-agent, so quotes of field names are as the pages print them, but nothing here has run for real.
Follows [2026-10-25-gemini-lead.md](2026-10-25-gemini-lead.md), which listed five pieces for a Gemini lead.
"Unknown" means the pages read do not say.

## 1. Who each CLI is for now

| Question | Antigravity CLI (`agy`) | Gemini CLI (`gemini`) |
|---|---|---|
| Who can use it | All personal plans: Free, Google AI Plus, Pro (trial/paid), Ultra; Workspace accounts get a limited starter quota or need a Cloud project / Gemini Enterprise; Gemini API key via `modelProvider: gemini` + `GEMINI_API_KEY` (the plans page says BYOK / bring-your-own-endpoint is unsupported "for additional rate limits", the install page documents the key: possibly consistent, unclear). antigravity.google/docs/plans, /install, /workspace | Gemini Code Assist Standard/Enterprise and legacy paid API / Vertex keys. README: free individual access and Google AI Pro/Ultra (Google One) moved to Antigravity CLI on 2026-06-18; a Gemini API key is still listed. github.com/google-gemini/gemini-cli; every geminicli.com page carries the same banner. The `geminicli.com/plans` table still lists Free/Pro/Ultra: it contradicts the README, README taken as the newer word |
| Still maintained | New and moving (docs mention CLI v1.2+; example banner `1.2.14`; feature gates up to v1.5.7). No single current version printed: unknown | Yes, enterprise-focused: latest release v0.71.1 (2026-11-24), daily nightlies, commits on 2026-11-25. github.com/google-gemini/gemini-cli/releases |
| Source | Closed (from a news article in search results, no official page; weak) | Open source |
| Install | `curl -fsSL https://antigravity.google/cli/install.sh \| bash` / `irm https://antigravity.google/cli/install.ps1 \| iex` (docs/getting-started) | npm (not re-checked) |

For this user (a personal Gemini account), **only `agy` is a fit**; Gemini CLI would need an enterprise license or an API / Vertex key.
Free and Plus users get a weekly quota and few models (docs/models); in the model table Free and Plus get only Claude Sonnet/Opus 4.6, GPT-OSS-120b and Gemini 4 Hydrogen / 3.8 Flash, and
Claude 4.6, GPT-OSS-120b, Gemini 4 Argon and 3.8 Flash are **removed on 2026-11-30**, after which Free/Plus keep
only Gemini 4 Hydrogen; Claude 5.5 is Pro (paid, not trial) / Ultra.

## 2. Sub-agent needs (`ccx` runs one headless task and parses the JSON result)

| Need | Antigravity CLI (`agy`) | Gemini CLI vs adapter (0.65.0) |
|---|---|---|
| Headless call | `agy -p "<prompt>"` (`--print`, `--prompt`); answer on stdout, notices on stderr. docs/cli/headless | `gemini -p`: unchanged |
| Output | `--output-format text\|json\|stream-json`. `json`: one line `{conversation_id, status, response, error?, duration_seconds, num_turns, structured_output?, usage{input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens}}`. `status` is `SUCCESS/ERROR/CANCELED/INTERRUPTED/INVALID/WAITING/RUNNING`. `stream-json`: `init` → `step_update`* → `result` | `-o json\|stream-json`; event types `init, message, tool_use, tool_result, error, result` still listed; field names (`role`, `content`, `delta`, `stats.*`) are **not printed on the pages**, so whether the adapter's parser still matches is unknown. docs/cli/headless (2026-03-10) |
| Schema-checked final result | `--json-schema <string\|file\|type>` puts the result in `structured_output` | No schema flag (as before) |
| Model / effort | `--model <slug>` (`agy models` lists them; an unknown one exits 1, no silent fallback), `--effort low..max`, `--agent` | `-m` (aliases auto/pro/flash/flash-lite); no effort flag |
| Permissions | `--mode accept-edits\|auto\|plan` (docs say `--permission-mode` is wrong); `--dangerously-skip-permissions`; `--sandbox`. In `-p` with nothing pinned: `auto` where available, else `default`. **A tool call that needs approval is soft-denied: the run still exits 0** with a stderr notice (docs/cli/headless). The `-p` default above holds "since v1.5.7"; before that it is unstated, so pass `--mode` explicitly. `auto` also needs the terminal sandbox. `auto` needs v1.3.5+ (macOS/Linux) / v1.4.4+ (Windows) and is not offered to business/enterprise accounts. Allow lists: `permissions.allow` in `~/.gemini/antigravity-cli/settings.json`. docs/cli/headless, /cli/modes, /permissions | `--approval-mode default\|auto_edit\|yolo\|plan` |
| Work directory | **No `--cwd`**: the launch directory; `--add-dir` adds more | Same (`--include-directories`) |
| Resume | `--continue/-c` ("most recent conversation"; per directory is inferred, not stated) or `--conversation <id>`; **no flag to choose the id up front is listed** (inferred from the flag list) (the adapter relies on that for Gemini) | `--resume latest\|index\|uuid`; `--session-id` is **not in the CLI reference** (the adapter uses it): unknown whether it still works |
| Trust prompt | Not mentioned for `-p` except `trustedWorkspaces` in settings: unknown | `--skip-trust` still exists; env `GEMINI_CLI_TRUST_WORKSPACE=true`; untrusted workspace in headless throws if folder trust is on. docs/cli/trusted-folders (2026-04-23) |
| Exit codes | `-p` errors → non-zero with `"status":"ERROR"`; full table: unknown | 0, 1, 42 (input), 53 (turn limit) |
| Multi-turn in one process | `--input-format stream-json` (needs `--output-format stream-json`; `-p` is dropped in this mode), one `{"event":"user","message":{"content":..}}` per line | not checked |
| Built-in sub-agents | yes (`invoke_subagent`, `subagent_info` in events) | yes (extensions can ship sub-agents) |

## 3. Lead needs (hook, instructions, skills, MCP, transcripts)

| Need | Antigravity CLI / IDE / App | Gemini CLI |
|---|---|---|
| Session-start hook that adds context | **Yes.** `SessionStart` in `~/.gemini/config/hooks.json` (global) or `.agents/hooks.json` (workspace) or a plugin's `hooks.json`; stdout `{"injectSteps":[{"systemMessage":{"systemMessage":"..."}}]}`; fires once before the first model call. docs/hooks. Hooks in `~/.gemini/antigravity-cli/settings.json` are **not** loaded | **Yes.** `SessionStart`, `hookSpecificOutput.additionalContext` (prepended to the prompt non-interactively); config in `~/.gemini/settings.json`; timeout in ms. docs/hooks/reference (2026-04-10) |
| Per-turn hook | **Yes.** `PreInvocation` (input `invocationNum`, `lastUserInput`, ...; output `injectSteps`). Injected steps stay in the history, so inject only when the text changes | **Yes.** `BeforeAgent` (`additionalContext`) |
| Hook format | JSON stdin/stdout, camelCase; flat handler list for `SessionStart/PreInvocation/PostInvocation/Stop`; `timeout` in **seconds**, default 30; what a non-zero exit, a timeout or invalid JSON does: **unknown** (the hooks page only gives the 30 s default) | `hooks.<Event>[].hooks[]`, `type: "command"`, JSON; exit 2 blocks |
| Instruction file | `AGENTS.md` **or** `GEMINI.md`, in the launch folder and parents (not subfolders), `.agents/` too; global `~/.gemini/AGENTS.md`, `~/.gemini/GEMINI.md`, `~/.gemini/config/{AGENTS,GEMINI}.md`. 24,000 bytes per file. docs/rules | `GEMINI.md` by default, `~/.gemini/GEMINI.md`; `context.fileName` can add `AGENTS.md`. docs/cli/gemini-md (2026-06-18) |
| MCP config | `~/.gemini/config/mcp_config.json`, `<ws>/.agents/mcp_config.json`; root `mcpServers`; remote uses `serverUrl` (or `url`), Streamable HTTP only, no `httpUrl`/SSE; tools lazy-loaded. docs/mcp | `mcpServers` in `~/.gemini/settings.json` / `.gemini/settings.json`; `url` (SSE), `httpUrl`; `gemini mcp add`. docs/tools/mcp-server (2026-10-06) |
| Skills | `SKILL.md` folders (agentskills.io): `~/.gemini/config/skills/`, `<ws>/.agents/skills/`; CLI also `~/.gemini/skills/`, `~/.gemini/antigravity-cli/skills/`; `description` required. docs/skills | `~/.gemini/skills/` or `~/.agents/skills/`, `<ws>/.gemini/skills/` or `.agents/skills/`; `gemini skills ...`. docs/cli/skills (2026-04-30) |
| Plugin / extension | `plugin.json` (+ skills, MCP, agents, rules, hooks); `agy plugin install <name\|git url\|path>`; **`agy plugin import claude\|gemini`** reads `~/.claude/plugins/` and `~/.gemini/extensions/`; per-user path `~/.gemini/config/plugins/<name>/`. docs/plugins, /build-plugins | `gemini extensions install <git url>` (local path: not confirmed); manifest name and folder: unknown |
| Conversation records | `~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript.jsonl`; a last-conversation cache file was reported by one fetch but **not confirmed** on any page re-read: treat as unknown. Hooks get `transcriptPath`. **Line schema: unknown**; retention: unknown | `~/.gemini/tmp/<project_hash>/chats/`; format unknown (release notes hint at JSONL changes, unconfirmed); retention default 30d. docs/cli/session-management (2026-06-18) |
| Token usage per turn | `usage` in the `json` result and in `step_update`; in transcript: unknown | "per-model token usage" in the `result` event; shape unknown |
| Quota readable | Unknown (`/usage` slash command exists) | Not readable (as before) |

### The IDE and the desktop App
The three surfaces (App, CLI, IDE, plus extensions for VS Code, JetBrains, Zed and others) share
`~/.gemini/config/` (rules, skills, MCP, hooks, plugins) and `.agents/` in the workspace; the pages never say it in
one sentence, it follows from identical paths (docs/customization-discovery, /features, /overview; the IDE tabs of
/hooks, /mcp, /rules). So the wiring done for `agy` (hooks, instructions, MCP, skills) also reaches the IDE; **no
separate IDE integration is needed**, only a check. Per-surface data dirs differ (`antigravity`, `antigravity-cli`,
`antigravity-ide`), so transcripts of the IDE are somewhere else: unknown. The IDE does not support business
accounts (docs/workspace). IDE Workflows are marked deprecated, "a new workflows system is on the way", with manual steps to move to skills (docs/ide/workflows).

## 4. What this means for ccx

Fits well: `agy -p --output-format json --json-schema` gives a schema-checked result and token usage in one line;
`SessionStart`/`PreInvocation` map one to one onto what `ccx mem delta` and `ccx lead --hint` already do; instruction
file, skills (same `SKILL.md` format as ours) and MCP have documented, shared places.

Risks to design around:
1. **Soft-deny**: a write task in `accept-edits` that runs a command is denied but exits 0, so a worker can look
   finished. Needs `auto` / an allow list / `--dangerously-skip-permissions` inside ccx's isolated worktree, and a check
   that the files really changed (the result-checking layer already does this for other agents).
2. No way to choose the conversation id up front, so `ccx` must read `conversation_id` from the first result; a worker
   that dies at once is not resumable by id (the Gemini adapter avoids this with `--session-id`).
3. Windows (the maintainer's machine): `auto` needs v1.4.4+ and the Windows 11 24H2 sandbox; check on a real machine.
4. Google's docs are unclear in two places (BYOK; the Gemini CLI plans table still lists Free/Pro/Ultra against its own banner): do not rely on either.
5. Model catalogue churns (several models are removed on 2026-11-30): never hard-code a slug, use `agy models`.

## 5. Recommendation

**Wire up Antigravity CLI (`agy`) first; leave Gemini CLI as a small refresh.** The user's account is a personal one,
which Gemini CLI no longer serves. Order and sizes (each one issue, one PR):

| # | Piece | Size | Needs the real CLI? |
|---|---|---|---|
| A (#609) | `agy` sub-agent adapter (`ccx/agents/antigravity.py`, fakes, mode mapping, `--json-schema`, resume by `conversation_id`), marked experimental | M, about 1 day | No for code; yes to drop "experimental" |
| B (#610) | `agy` lead: `can_lead`, `SessionStart` + `PreInvocation` entries written by `ccx sync` into `~/.gemini/config/hooks.json`, hook-output JSON for `--as antigravity`, doctor check | S–M | No for code |
| C (#611) | Shared files: memory block in `~/.gemini/AGENTS.md`, skills into `~/.gemini/config/skills`, MCP into `~/.gemini/config/mcp_config.json` (`serverUrl` rules), optional plugin / `agy plugin import claude` path; reaches the IDE and App too | M | No for code |
| D (#612) | Reading `agy` conversations: `transcript.jsonl` reader for `lead_events`, `ccx fresh`, handoff, usage | M | **Yes**: the line schema is not documented |
| E (#613) | Real-machine check by the maintainer: install `agy`, log in, run A–D once, record versions, answer the unknowns above | S, maintainer only | Yes (install + login) |
| F (#614) | Gemini CLI 0.71 refresh: check the stream-json fields and `--session-id`, mark "enterprise / paid key only", optional lead hooks (`SessionStart` / `BeforeAgent`) | S–M | Optional |

Suggested order: A → B → C (D waits for a transcript sample from E) → E → D → F. Piece E can start after A to
unblock D early.

## Sources (all read 2026-11-29)
antigravity.google/docs/: `cli/headless`, `cli/reference`, `cli/modes`, `permissions`, `sandbox`, `hooks`, `mcp`,
`skills`, `plugins`, `build-plugins`, `rules`, `customization-discovery`, `settings`, `models`, `plans`, `install`,
`workspace`, `getting-started`, `overview`, `features`, `ide/workflows`. A few pages were cut at about 40k characters
and the rest of those came as a model summary (`permissions`, `settings`, `build-plugins`): facts taken only from the
cut part are the CLI-tab permission details, the settings file keys and the marketplace checklist.
geminicli.com: `plans`, `docs/cli/headless`, `cli/cli-reference`, `hooks`, `hooks/reference`, `cli/session-management`,
`extensions`, `cli/skills`, `tools/mcp-server`, `cli/gemini-md`, `cli/trusted-folders`; github.com/google-gemini/gemini-cli
(README, releases). Not read: Google's announcement blog post, pricing pages, `/docs/enterprise`.
