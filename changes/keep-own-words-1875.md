- Fix: a full or failing disk could lose words the person wrote (#1875). `ccx mem compact` rewrites the shared snapshot
  in place, so that hard links to it keep working, and a write cut short left it without its end. ccx now puts a whole
  copy next to the file first (`<name>.ccx-before`), writes the part that needs new space before it changes an old
  byte, puts the old text back when a write fails, and names the copy when even that fails. The same goes for
  `ccx mem add --supersedes` (the note is saved, the old line comes out at the next compact), `ccx board --init` (the project's
  `AGENTS.md`, whose line endings also stay as they are now), `ccx roles set`, `ccx init` and `ccx autonomy set`.
