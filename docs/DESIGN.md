# Design (generic)

English · [中文](DESIGN.zh.md)

This document describes the **mechanism** only, with no personal paths or data. Your own hub is set at install time
with `ccx init --hub <path>`.

## Layers

| Layer | Contents | Where |
|---|---|---|
| tool | ccx code, default config, five skills (agent-delegate, task-routing, task-split, task-checkpoint, project-manager), tests | this repo |
| personal (hub) | your skills, MCP registry, personal memory, ledger, learned estimates, settings, improvement log | the folder given to `ccx init --hub` (default `~/.ccx-hub`) |
| project | background `context.md`, project journal, `inbox/`, resumable tasks `tasks/` | each project's `.ccx/` |

Rule: **mechanism belongs to the project, content belongs to the person.** Anyone who installs it gets the same
mechanism; the content stays on their own machine.

## Parts

1. **Delegation** (`ccx/delegate.py`, `ccx/runners.py`): runs another tool headless:
   - Codex: `codex exec --json`. On Windows, several CODEX_HOMEs on one machine share Codex's elevated sandbox
     accounts (their passwords are in each home's `.sandbox-secrets`): whichever home last ran the sandbox setup is
     the one that works (seen with codex-cli 0.164.0; the eval's per-unit homes use the unelevated sandbox for this);
   - Claude Code: `claude -p --output-format stream-json --verbose`;
   - Gemini CLI: `gemini -p -o stream-json`.
   - DeepSeek Harness: `dsh --profile headless --patch <run>/dsh.patch.yml --json -` (model in the patch, sandbox in
     `DSH_PERMISSION_MODE`).

   The sub-agent must answer in a JSON schema. The lead reads only that compact result; the full log stays on disk.
   - The session id is saved the moment it appears, so a crash or timeout can be continued with `ccx resume`.
   - Failures are classified ok / quota / auth / timeout / error:
     - quota or rate limit: one retry on the other agent, never on a weaker model than the one named for it (or standing in for that one), a resume included;
       when nobody goes on, `quota_no_switch` says why;
     - with `[defaults] crash_fallback` on (off by default until it has been tried with the real CLIs): the program ended
       with an error exit and no result, whatever reason it gave, and no rung of its own is left, so another vendor's
       agent goes on once from the files as they are (`takeover` in the result), picked among those that can take work now
       (`ccx/available.py`). Not while something it started still runs, never a tool of the vendor that reviewed the job
       (nobody at all when the review does not say who did it), and once a job, its fix round included (where it also
       covers a quota stop).
       Whoever goes on is sent the task plus the relay packet (`ccx/relaypack.py`: files changed per git, last check,
       last words; 4000 characters at most), also after a quota stop with the setting off;
     - `blocked` or `failed`: one rung up, in the same session.
   - A *provider* is the same tool pointed at another API (e.g. DeepSeek through Claude Code, or through Codex with a
     `-c model_providers.<id>` override). Keys come only from the environment.
   - DeepSeek is a vendor of its own, whichever route: `dsh`, `deepseek` and `deepseek-codex` all say vendor =
     deepseek, so review and fallback treat them as "another vendor" from Claude and Codex, and `ccx report` counts
     them as one DeepSeek stream.
   - Pay-per-token agents (providers and `dsh`) have a `daily_usd` cap; a model with no known price is refused, and
     they are never chosen as a quota fallback or reviewer unless pinned.
2. **Model choice** (task-routing skill, wired in by `ccx/learn.py`):
   - A 5-item rubric gives a difficulty b. The IRT formula P = 1/(1+e^(−1.2(θ−b))) gives each agent:model:effort's
     success probability.
   - Cost per success and a cascade rule choose the starting rung and the escalation path.
   - Each outcome updates θ Elo-style and corrects a per-rung cost factor from real spend.
   - The save ↔ fast knob k ∈ [0,1] sets the success target 0.70 + 0.20k.
3. **Splitting** (task-split skill):
   - Piece size sits at the 80% point of the METR time-horizon curve p(t) = 1/(1+(t/h50)^0.86).
   - Cut only where results can be checked. Start with 3–5 milestones and split further only on failure (ADaPT).
   - h50 is calibrated online from outcomes.
4. **Resume after interruption** (task-checkpoint skill):
   - State: `plan.json`, an append-only fsync'd `progress.jsonl`, and a heartbeat lock.
   - Code snapshots: `git stash create` refs under `refs/checkpoints/`, which never touch the branch.
   - `ccx run --task --step` records the start, the session id and the failure reason; `ccx verify` marks the step
     done.
5. **Incremental memory** (`ccx/memory.py`, `ccx/project.py`): a snapshot + an append-only journal + one cursor per
   agent.
   - A SessionStart hook prints only the other side's lines this side hasn't seen, plus unfinished tasks. If there is
     nothing new, it prints nothing.
   - A sub-agent (any tool) gets no delta; its brief carries up to 4 notes that share words with the task
     (`memory.for_brief`, ~300 tokens at most). No shared word, no note.
   - Each use (shown at a start, found by a search, put in a brief) is logged with who saw it and in which project;
     `ccx mem report --days 14` prints who wrote the notes that were used and who used them.
   - The project layer (`.ccx/`) works the same way. A file or email given to one side is archived by `ccx inbox` (now not recommended: give the session the file's path),
     and the other side reads one line about it.
6. **Sync** (`ccx/sync.py`):
   - Each skill is one real copy, linked into the other tool (junction on Windows, symlink elsewhere). MCP servers are
     registered through each tool's own CLI.
   - Every change is a dry run first and is backed up. `ccx uninstall` removes only what ccx added.
   - An existing shared setup is plugged in (external mode) rather than duplicated.
7. **Accounting and dashboard** (`ccx/ledger.py`, `ccx/usage.py`, `ccx/report.py`):
   - Tokens are normalized to 4 buckets (fresh, cache write, cache read, output) and priced into API-equivalent USD.
   - The lead's own usage is read from the tools' session logs, excluding sub-agent sessions.
   - Savings come two ways: a per-run estimate with a CI, and measured A/B samples (off by default).
   - `ccx report` writes an offline one-file dashboard; `--publish` commits it to a private repo.
8. **Reading compressed Codex sessions** (`ccx/zstdlines.py` decodes, `ccx/rolloutcache.py` caches; #904;
   experimental):
   - Who decodes: `usage.codex_events(compressed=True)`, which only `ccx report`, `ccx stats --summary`, the
     `ccx lead` list and `ccx trial report` ask for. Hooks, routing, A/B and relay accounting, verdicts and `ccx ui`
     keep the default `False`: they count nothing from a `.zst` file and start no decoder. Only files changed inside
     the window are decoded, never one next to its plain file, and a file named after a ccx sub-run's session is
     left out whole (a plain file is filtered line by line, so one holding a second session would differ).
   - One fold for both kinds of file (`usage.RolloutFolder`): each usage event carries the session and parent of the
     `session_meta` above it (one rollout can hold two); filtering by time and excluded sessions comes after, so one
     cached result serves every window. A compressed file with no `session_meta` (`no_meta`) or with records of
     another shape (`bad_record`) is not read.
   - Cache: `<hub>/ccx/codex-zst-usage/<sha1 of the path under sessions/>.json`, used while that path, the file's
     mtime and size, the fold version and the limits version all match. Numbers, session ids, model names and times
     only: no session text and no absolute path (the entry names its file by the path under `sessions/`). Written file by file with an atomic replace; a damaged entry or a hub that cannot be written means
     decoding again, never an error. A result never replaces a better one of the same file (ok > partial > fail).
     A file that ended in `file_timeout` or `crash` is tried again by each of the next two commands, and after three
     failures in a row once a day; `no_decoder`, `total_timeout` and `unreadable` are not written. Entries of deleted session files are left in place. Within
     one process a file is looked up once (`ccx trial report` reads usage once per delegated run).
   - A decoder that gives nothing at all (a Node too old for zstd) is as none: the commands print what they print
     without one, and the process does not try again. Each new command still starts that Node once to find out.
     Files cached from an earlier, working decoder are still counted (unlike `CCX_ZSTD_DECODER=none`, which reads no
     cache), and once anything compressed has been read, a file left unread is also reported to `trial report`, so a
     run whose lead file a later batch missed stays `unmeasured`.
     Results that do not match the files asked for, one each and in order, count the rest as not read.
   - What is not read in full (`partial` or `fail`) is still counted in `codex_compressed_unread`, and `trial report`
     leaves a run whose lead file is one of them `unmeasured`. More than 20 files or 200 MB to decode is announced on
     stderr.
   - The experimental Rust reader (#1415) is off by default. Build with `cargo build --release --locked` in `rs/`,
     set `usage.rust_reader_path` to the absolute path of the trusted `ccx-rollouts` executable and set
     `usage.rust_reader` to `on` with `ccx config set`. An empty path selects only the packaged binary, which is
     not shipped yet. Keep Node 22.15+ with zstd or Python 3.14+ available. The Rust program
     answers only for a file it read in full; for the rest (damaged, over a limit, ambiguous JSON or time) it says
     `defer`, and Python uses that fallback, which also names the damage. So it does for any remaining files after an
     invalid or interrupted reply, and for relative paths. Python writes the same cache. With a Node that does not
     start, intact files are still read by the Rust program. `CCX_ZSTD_DECODER=none` disables both readers.
     Known limit: its zstd library (ruzstd) checks a little less than zstd itself, for one that a single Huffman
     stream ends exactly where it should. Codex writes no checksum, so a damaged file that zstd refuses can, rarely,
     be read: 1 of 25,736 copies with one flipped bit. (zstd itself reads about a third of such copies of a file
     without a checksum, also with wrong content.) Intact files are not affected.
   - `iter_rollouts(paths, needles)` hands back one result per `rollout-*.jsonl.zst`, in order, holding only the lines
     that contain a needle; each status is `ok`, `partial` or `fail` with a reason. It is a generator: a caller that
     stops early closes it, and the `finally` ends the Node process tree it started (`runners.kill_tree`).
   - Route 1, Python >= 3.14 with `compression.zstd`: one file at a time, `ZstdFile.readline(limit)`. Route 2, any
     Node with zlib zstd (>= 22.15, found as `context_share._node` does): one process decodes a batch of files and
     streams back length-prefixed blocks (`@@data <i> <n>`, `@@end <i> ...`), so no line, whatever it contains, can
     be mistaken for protocol. `decoder_available()` starts nothing; `CCX_ZSTD_DECODER=none` makes it say "none".
   - Both routes treat several frames as one file, cut lines on `\n` only, keep lines
     with a needle, and filter again in Python so what comes out does not depend on Node's own filtering. A line
     longer than `max_line` is never read whole: it counts as a hit (`partial long_needle`) only when a needle is in
     its first 4 KB, otherwise it is dropped and counted. A zero-byte file is `ok` with no lines; a cut-off one is
     `partial truncated` with the whole lines read before the cut (how many differs between decoders); not zstd is
     `fail corrupt`; a file that cannot be opened is `fail unreadable`.
   - Where the routes differ: the Node route checks the single-file time and the size limit each time it feeds a piece
     of the file to a stream (a frame header, a block) and the total time in a watchdog thread that ends the
     process; matching lines past the size limit are not kept, so what is kept is capped by the limit. How much
     a stream decodes between two checks depends on its own buffer (about 16 KiB of compressed data waiting to be
     written, which a very repetitive file can expand to hundreds of MiB), not on one block, so memory in
     between is not bounded by this. The Python route checks both between lines. Node works on whatever
     chunks its streams give and sends blocks of at most 1 MiB; the Python route reads a line at a time. Only Node can crash, so only
     there a file without its `@@end` is tried once more alone in a new process (then `fail crash`) while the files
     after it go on in another process; output that never starts (first byte not `@@`, no Node zstd) is `no_decoder`.
     The Python route can only look at the clock between reads, so a single read that never returns is not stopped
     by the total time (Node's watchdog ends the process whatever it is doing). Which Node is safe (#904, found
     on CI): Node v22.23.5's zlib zstd stream, the one the Windows runner image ships, reads only the first frame
     of a file and does not report a cut-off input (probe: `scripts/probe_node_zstd.js`; two frames gave 5 of 12
     bytes, a cut frame gave no error), while v24.22.3 and v26.14.0 are right. So the Node script does not rely on
     the stream for either: it walks the frame format itself (frame header, block headers, checksum, skippable
     frames, never a search for the magic number, which can occur in data), gives each frame to a new stream, and
     calls a file `truncated` when it ends anywhere but between frames; bytes that are not a frame are `corrupt`,
     as on the Python route (Python 3.14.4 checked: a cut-off file raises `EOFError`, trailing bytes `ZstdError`,
     several frames read as one). It also runs a built-in check first (a two-frame sample, then a 16-byte frame with a checksum, whole, and again with the last byte flipped, which has to be reported as `corrupt`); a Node that fails it says
     `@@nozstd selfcheck`, is no decoder for the rest of the process, and `describe()` says why; the check
     has a 5 s limit. This is remembered in memory of the process that ran it only. `decoder_available()` and `describe()` start no
     process; `ccx doctor` (a separate process; the health check step of `ccx setup` calls it too) makes one trial start of
     Node with no files (`zstdlines.probe_node`, waits at most 8 s for an answer, only when Node would be used) so that its row says whether Node passes the check, and why not. A damaged frame whose checksum is wrong or whose block does not
     decode is `corrupt`; that was seen on Node v22.23.5, v24.22.3, v26.14.0 and Python 3.14.4 only (no evidence
     for 22.15-22.22, 23.x, 24.0-24.21, 25.x; the built-in check above is what keeps a Node that swallows it out).
     A frame without a checksum whose content was changed can still decode to other valid data; no decoder, on
     either route, can see that, and neither can ccx. The `zstd-node` CI job runs the
     decoder tests on Node 22, 24 and the runner image's Node.
     On the Node route the time a file waits for the caller to take the previous result counts toward its 300 s.
     The Node script avoids `"`, `%` and `!` because a `.cmd` shim passes it through cmd.exe (delayed expansion
     would change `!`); a changed script fails safe: no output, so `no_decoder`.
   - Internal limits (they decide which files get counted, so they are written down): 200 files per Node process,
     300 s per file, 15 minutes per call, 8 MB per line (first 4 KB looked at), at most 512 MB of kept lines per file (a cap on what is
     kept, not on memory). A
     result of `no_decoder` or `total_timeout` says something about this run, not about the file: a caller must not
     remember it. The other reasons are about the file and may be remembered together with its size and mtime.
   - dsh's own session files (`session.v4.jsonl.zstd`, `context_share.dsh_lines`, #994) are read by a smaller script
     (the limits above do not apply to it: no needles, no line cap, whole file in memory, 30 s in all) that also
     walks the frame format and decodes each frame on its own (`zlib.zstdDecompressSync` on one frame, so Node 22's
     one-frame stream is not involved), instead of cutting the file at every `28 b5 2f fd`, which can occur inside a
     frame. Only after something has gone wrong (bytes that are not a frame, a damaged header or block length, a
     frame that does not decode, a cut-off tail) does it look for the next magic number to go on from, so a half
     written frame followed by later appends costs that one frame, not the rest of the file; failures in a row count
     once (so the number is of damaged stretches, not of frames). If the damaged data happens to hold `28 b5 2f fd`,
     in rare cases it may be taken for a frame and decoded into invalid content (the old script did that at every
     such place); the count is then at least 1. What is left out is counted: `dsh_lines` returns a list with `.unreadable_frames`, `read_events` passes it
     on, `peek` and the shared-context meta show it as `unreadable_frames` (a number, no content). A Node without
     zlib zstd makes the script exit 3, so `dsh_lines` gives `None` (`peek` says no Node >= 22.15 was found). The count
     relies on Node reporting a damaged frame; this script has no self-check like `zstdlines`, and a frame without
     a checksum whose content was changed can decode to wrong data without being counted (the old script too). It
     does not use `zstdlines`, which keeps only lines with a needle and drops lines over 8 MB.

## The self-calibration loop

```
ccx run (rung chosen from the rubric) -> sub-agent works -> result into the ledger
   -> definite failure / success the sub-agent checked itself: recorded at once into task-routing (θ, cost factor)
      and task-split (h50)
   -> the lead's `ccx verify` is authoritative: it corrects a wrong provisional record and never double counts
   -> the next routing / splitting decision uses the updated numbers (one shared copy for both agents)
```

Prices older than 30 days trigger a warning; Gemini uses model aliases, so new releases need no config change.

## Acceptance

On your own machine:

| # | Check | How |
|---|---|---|
| A1 | health | `ccx doctor` is all ok, or says why not |
| A2 | Claude → Codex | `ccx selftest --agents codex`, then delegate one real small task from Claude Code |
| A3 | Codex → Claude | `ccx selftest --agents claude`, then delegate one real small task from Codex |
| A4 | memory increments only | `ccx mem add` on one side; a new session on the other side sees just that line |
| A5 | project layer shared | `ccx inbox "…" --file mail.eml` (not recommended: give the session the file's path); the other side's next session shows one line |
| A6 | skills on both sides | both tools list the same skill |
| A7 | MCP on both sides | both tools list the same MCP server |
| A8 | dashboard | `ccx report` shows lead/sub and Claude/Codex tokens and AE$ |
| A9 | resume | close the window during a `--task --step` run; `ccx resume` continues |
| A10 | quota fallback | point `--to` at a side that is out of quota; the run moves to the other side |
