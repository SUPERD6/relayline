- A new conversation is now also told when an earlier conversation of the same tool in this folder stopped mid-task
  (#1693), not only another tool's. The conversation now starting is left out by the id in the start hook's input,
  so this needs that id: a run without hook input, `resume` and `compact` look only at other tools, as before. Its
  own unfinished turn counts only once quiet for 2 minutes and is worded as "an earlier conversation, maybe another
  window still open"; a later stop of that same turn is said again. A conversation reopened within 2 minutes of a
  crash is therefore not told (a usage-limit or error stop is, at once).
