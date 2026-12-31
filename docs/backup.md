# A backup before every upgrade, and moving to another computer

English · [中文](backup.zh.md)

The first command of another version of ccx packs ccx's own data into a zip file, before it does anything else:

```
<hub>/ccx/backups/ccx-20261224-091500-upgrade.zip
```

That takes well under a second, happens once per version (again when `pip` installs the same number anew), and needs nothing from you.
Where ccx runs from a checkout of its source, another commit counts as another version, but makes a pack at most once a day:
whoever works on ccx has many commits a day, and ccx never deletes a pack. Changes that are not committed do not count, and a
copy of the source without git (or with git's newer `reftable` storage) counts by its version number alone. pip replaces ccx without asking it, so the new
version's first command is the earliest moment there is. Session hooks, what ccx starts by
itself in the background (work it goes on with, late reviews), and sub-agents never pack; they leave it to the next ordinary command, so a hook of the new version may have added a row before that.

**What is in it:** the ledger, shared memory, settings, model tables, learned routing, the MCP registry and your skills.
**What is not:**

- the folders of the runs (`ccx/runs/`) and the copies of folders without git from before a run (`ccx/folders/`): large, and a new version does not rewrite them;
- **any file that seems to hold a key or a password.** The whole file stays out and is named; logins are not in the hub in
  the first place;
- what you had allowed (grants, a project's level, how a page is started for `ccx walk`, a test command you clicked in the chat page): an old backup must not bring back
  a yes you took back;
- what belongs to folders and conversations on this computer: which projects are closed, which conversations were put away
  (`ccx archive`), ccx's own copy of each work queue, which projects are connected over MCP and what was
  asked there (`ccx mcp add --apply` connects them again; for a
  program whose entry you pasted yourself, `ccx mcp config NAME`), and what waits for you, for a review or for a usage limit. On another
  computer a project that has a queue may ask you once whether the queue is yours (`ccx q confirm`);
- links (ccx's own skills are links), single files over 20 MB except the ledger and the memory journal, and the skills when
  they are over 20 MB together;
- **your own files that a setting only names:** the script that `external_sync` in `ccx/layout.toml` starts, the memory file
  you keep yourself (`snapshot` with `snapshot_mode = "external"`), the programs and scripts of your MCP servers. Without that
  script `ccx sync --apply` stops with an error before it connects anything.

What "seems to hold a key" means: the usual shapes of keys (`sk-...`, `ghp_...`, private key blocks) in any file; in
settings and the MCP registry also a value whose name says so (`api_key`, `password`, `Authorization`), one in an argument or
an address, and a long random string; in a skill's scripts a value given to such a name; and files named like one (`.env`,
`id_rsa`). `$MY_TOKEN`, `MY_API_KEY` or `~/.ssh/id_rsa`, which only say where the key is, are not one. **A password written into a note in plain
words is not recognized**, so treat a pack as private.

Only you can read a pack (on Windows: whoever may read the hub). ccx never deletes one. `ccx doctor` says how many there
are and what is not in the last one. If your hub is in a synced folder, so are its backups; git ignores them.

**When it cannot be made** (a full disk, say), ccx says so once, goes on, and tries again an hour later: versions so far
do not change the format of the data. One that does will not touch the data without a pack that has all of it, and says why.

Off: `ccx config set backup.before_upgrade false`.

## Putting it back

```
ccx setup --restore <pack>          # shows what would be replaced, asks, then does it
```

It shows first what in the pack can start programs here: the skills, the MCP servers, the settings that change.

1. It refuses while a run is at work, and a pack that is damaged, holds anything that does not belong, or is from a newer
   ccx whose data this one does not know.
2. What is there now goes into a pack of its own. If that fails, nothing is touched.
3. Each file of the pack takes the place of the one that is there, of which a copy goes to `backups/replaced-<time>/`. A
   file the pack does not have stays. If one cannot be replaced, all are put back; if the power goes in the middle, the
   next command of ccx finishes what was going on and says so. A file you or a tool changed in between is copied to
   `backups/replaced-<time>-later/` first; rows of the ledger go into the ledger
   (into that folder where there was no ledger before and the restore could not be finished).
4. The ledger keeps every row it has and gets those only the pack has, so what was spent stays counted, once. Notes are not
   merged: it says which file has the later ones, and where it is.
5. Fourteen settings let ccx do more by itself, go on for money, let an AI reach further or have its work looked at less:
   `autonomy.level`, `policy.picked`, `check.plan_commands`, `routing.auto_paid`, `relay.enabled`,
   `review.late`, `run.go_on`, `quota.paid_overflow`, `codex_subagent.mcp`, `claude_subagent.mcp`,
   `claude_subagent.read_project_notes`, `review.skip_when_clean`, `review.must_needs_repro`, `review.context`.
   They come back only as far as the pack and this computer both allow. The other ones only you change (limits on spending,
   `security.*`, `check.*`, who reviews and whether, and the like) stay as they are where you set them
   on this computer, and come back where you did not, or where the file with them is damaged; one that then has
   another value than ccx ships with is in the list at the end, with both values. Preferences (`defaults.tradeoff`,
   `lead.slim_context`, `hooks.*` and the like) come back as they were. It names each one it did not take. So it does
   with a folder for skills, MCP servers or notes that was outside the hub: that folder is not in the pack. One that was in
   a hidden folder of the hub (`.agents/skills`) is only taken where `ccx/layout.toml` says the same: say so there first,
   the whole pack is refused otherwise.
6. These can only be written by hand into `tiers.toml`. What an AI may do stays as it is in force on this computer or gets
   stricter, whether you wrote it here or it is what ccx ships with; it is written into `ccx/settings.toml`, which goes
   before `tiers.toml`, so change it there (without that line, `tiers.toml` or what ccx ships with counts again). The list at the end names each one that was not taken, with what the backup had:
   - `[permissions]` (the arguments that say what an AI may do), and what in `[autonomy]`, `[claude_subagent]` and
     `[codex_subagent]` has no `ccx config set`, stay as they are here: ccx cannot tell which of two command lines allows
     less. If you had made it stricter on the old computer, write that again on the new one.
   - `defaults.max_depth`, `defaults.namecheck` and the `mode`, `review` and `worktree` of `[roles.defaults]`: the stricter
     of the two, where no `mode` counts as `read`. The `check` command of a role stays as it is here.
   - `[providers]` and `[pay_per_token]`: how one that is here is started, where it sends the work and the prices you have
     stay as they are here; its list of models comes back. A variable of `env` that only the backup has is empty for it: take
     that line out if it is to have the one of your computer. One
     that is not here comes as it was, without `args`, unless these only say which server and key to use.

   The rest comes back, and the list names what you should look at: a provider this computer did not have, a price or a
   daily limit that was not set here, what a new role allows, `[presets]`, `[subagents]`. Nothing is put
   back where a permission, a provider or a role is a table and should be a value, or the other way round, in the pack or on
   this computer: it says which one. Nor while `[run] paid_daily_usd` on this computer is not valid: repair it first.
7. It ends with a list for you: which files were not in the pack and have to be filled in by you, whom to log in to
   again, which of your project folders are not on this computer, and which of your own files that the settings name are
   missing (it reads the paths it can see in a command: it may name one that the command only makes, and misses what is
   behind a variable, on a network share, or used by the script itself). The list is in the
   language of `ui.lang`.

To go back to an older ccx, install that version; the data can stay as it is, since the format has not changed.

## Another computer

1. Install ccx there and run `ccx setup`.
2. Copy the newest pack over, and your own files that the settings name (see above); the list of step 3 names the missing ones it can see.
3. `ccx setup --restore <pack>`, then go through the list it prints.

Where your tools are already connected to ccx, they see the restored memory and skills at once; new MCP servers and new
skills only after `ccx sync --apply`. The settings count at once, and they can name programs and web addresses: restore only
a backup of your own. On Linux and macOS a skill's script is no longer marked as a program (`chmod +x` it again).

Evidence: **engineering checks** only (made-up data on GitHub's Windows, Linux and macOS, 2026-12-24: a pack from each put
back on each; about 0.06 s for a ledger of 400 rows, 0.5 s for 20,000).
One real pack, which an update of ccx had made by itself, was put into an empty folder on the same Windows computer (2026-12-25, 2.1 s, every row of the ledger there).
**Unknown:** a real move between two computers.
