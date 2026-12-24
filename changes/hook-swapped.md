- A link in place of a git hook, or of the hooks folder, counts as a change during a run, also when the text there is the
  same, and so does a link that leads elsewhere now. When a folder among the project's own files that `core.hooksPath`
  names becomes a link, the hooks in it are named, not the folder.
