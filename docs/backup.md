# A backup before every upgrade, and moving to another computer

English · [中文](backup.zh.md)

The first command of another version of ccx packs ccx's own data into a zip file, before it does anything else:

```
<hub>/ccx/backups/ccx-20261224-091500-upgrade.zip
```

That takes well under a second, happens once per version (again when `pip` installs the same number anew), and needs
nothing from you. pip replaces ccx without asking it, so the new version's first command is the earliest moment there is.
Session hooks and sub-agents never pack; they leave it to the next ordinary command.

**What is in it:** the ledger, shared memory, settings, model tables, learned routing, the MCP registry and your skills.
**What is not:**

- the folders of the runs (`ccx/runs/`): large, and a new version does not rewrite them;
- **any file that seems to hold a key or a password.** The whole file stays out and is named; logins are not in the hub in
  the first place;
- what you had allowed (grants, a project's level): an old backup must not bring back a yes you took back;
- links (ccx's own skills are links), single files over 20 MB, and the skills when they are over 20 MB together.

Only you can read a pack (on Windows: whoever may read the hub). ccx never deletes one. `ccx doctor` says how many there
are and what was left out because of a key. If your hub is in a synced folder, so are its backups; git ignores them.

**When it cannot be made** (a full disk, say), ccx says so once, goes on, and tries again an hour later: versions so far
do not change the format of the data. One that does will not touch the data without a pack, and says why.

Off: `ccx config set backup.before_upgrade false`.

## Putting it back

```
ccx setup --restore <pack>          # shows what would be replaced, asks, then does it
```

1. It refuses while a run is at work, and a pack that is damaged or holds anything that does not belong.
2. What is there now goes into a pack of its own. If that fails, nothing is touched.
3. Each file of the pack takes the place of the one that is there, which moves to `backups/replaced-<time>/`. A file the
   pack does not have stays. If one move fails, all are taken back.
4. Rows the ledger got since then are put back into it, so what was spent stays counted. Notes are not merged: it says
   which file has the later ones, and where it is.
5. It ends with a list for you: which files were not in the pack and have to be filled in by you, whom to log in to
   again, which of your project folders are not on this computer.

To go back to an older ccx, install that version; the data can stay as it is, since the format has not changed.

## Another computer

1. Install ccx there and run `ccx setup`.
2. Copy the newest pack over.
3. `ccx setup --restore <pack>`, then go through the list it prints.

Your tools get nothing from it until you run `ccx sync --apply`. The settings count at once, and they can name programs and
web addresses: restore only a backup of your own.

Evidence: **engineering checks** only (Linux, made-up data; about 0.06 s for a ledger of 400 rows, 0.5 s for 20,000).
**Unknown:** a real upgrade and a real move between two computers.
