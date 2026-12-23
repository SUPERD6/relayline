- The start notice about work that stopped mid-task now finds the stops people really have (#1790; replayed on one
  machine, none of its 256 real usage-limit stops had been offered):
  - a session opened in a folder further up counts in the project it was working in when it stopped, and names that
    project when the new tool is opened further up too;
  - a first message that reads like a task brief no longer makes it "another agent's session": only ccx's own header
    or Claude Code's mark of a headless run does;
  - sending "continue" and hitting the limit again at once no longer hides the unfinished turn before it;
  - older conversations in the folder count too; two stops are listed for the person to pick from, and a newer
    conversation that may have gone on with the work is mentioned.
- `ccx handoff --from-transcript claude|antigravity --session ID` finds that session whichever folder it was opened in;
  its "recent messages" show a row of "continue" once.
- Codex writes a turn cut off by closing its window the same way as one the person stopped: the notice now says so and
  asks, where it said nothing before.
