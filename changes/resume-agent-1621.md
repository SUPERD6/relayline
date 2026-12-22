- **A queue piece that goes on in its earlier session keeps that session's agent and model** (#1621). Routing runs again
  before such a piece starts; when it now preferred another agent, the old agent was given the other vendor's model
  (`claude` with `gpt-6-luna`). With `--lanes`, `warm` and `continued_from` are now said only of a piece that did go on in
  the lane's session, not of one that resumed its own or never started. Tested with fake CLIs only.
