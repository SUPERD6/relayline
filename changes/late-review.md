- Late review (experimental, off: `review.late`). Work that is due an independent review when no other company's agent
  has quota left is marked "not reviewed yet" instead of being reviewed by the company that wrote it. `ccx owed` lists
  such work and why it waits. ccx reviews it by itself, in the background, at the next command, session start or open
  `ccx ui` once somebody can; `ccx owed --run` does it now. Problems go back to the agent that wrote the change for its
  one round of fixes, or to you when the files were changed or the work was accepted meanwhile. Until then the change,
  the record, the session and the worktree are kept, and neither `ccx autonomy` nor `ccx q accept --all-ready` merges it.
- With `review.late` on, a change two companies wrote one after the other, with no third one to review it, is
  "reviewed by each other": each reviews the part the other wrote. That never counts as an independent review, and an
  automatic merge refuses it. When it is not known who wrote what, ccx does not guess: the work stays "not reviewed yet".
- The MCP tools for jobs have one more state at the end of the list, `not reviewed yet`; it appears only with
  `review.late` on. Tested with stand-in agents only.
