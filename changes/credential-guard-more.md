- **`security.credential_guard` (experimental, off) covers more sign-in files.** Besides Claude Code's and Codex's:
  those of Gemini CLI, git, GitHub CLI and ssh, and `~/.claude.json`, where they exist. Not ssh keys for Codex on
  Windows.
- With the guard on, a Codex job is told only of files that are there, so nothing is made in the place of a missing one.
- `ccx config set security.credential_guard false` now also takes away the entries that Codex left on files on Windows
  because of the guard. Entries that were there before are left alone and listed.
- With the guard on, a Codex run on Windows is refused when a pattern stands for more than 200 files the first time it
  is named; name the folder instead.
- The docs and the warning now say that for Codex the deny holds for the files as they were when the job started, not for
  one made or replaced meanwhile. Naming the whole folder in `security.credential_dirs` covers what is made or replaced inside
  it, but on Windows not a file moved in from outside the folder.
