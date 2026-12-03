- `ccx undo` no longer counts files under `.ccx/` as new files: the copies it makes, the files it moves aside, their
  `*.ccx-tmp` names and ccx's own notes are not picked up and moved into nested folders by a later undo (the same
  `.ccx/` rule `diffstat` and the other run checks already use). Docs: do not run `ccx undo --apply` on one run twice at
  the same time (#871). Nothing was removed.
