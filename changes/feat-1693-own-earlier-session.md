- A new conversation is now also told when an earlier conversation of the same tool in this folder stopped mid-task
  (#1693), not only another tool's. The conversation now starting is left out by the id in the start hook's input,
  so this needs that id: a run without hook input, `resume` and `compact` look only at other tools, as before.
