- Fixed: the chat page (`ccx ui --chat`) keeps what was written and not sent when it is loaded again: the text, what was picked, a half-written
  answer and the files already added, in the same tab. What was refused as a key is not kept (#2074).
- Changed: the plan says when a job was asked for in the same words in that project within a day (`same_running` or `same_done` in `notes`, and
  `same_as`), and the chat page asks whether to look at that one or do it once more. A plan does not start (`changed`) when
  another job of the same words has begun since it was shown (#2075).
- Fixed: on the Chinese page the common refusals, and why a job broke off, are in Chinese, and in neither language is a person told to call an MCP
  tool. What has no sentence of its own is shown as it is and called ccx's own words (#2076).
