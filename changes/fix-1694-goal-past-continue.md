- `ccx handoff --from-transcript` no longer gives "continue" as the goal (#1694). When the session's first message only
  asks to go on, the goal is the first message that says more; when every message only says that, it is taken from
  the session it continued, as the takeover mark in the hub records (up to three steps back), or the handoff says
  plainly that the goal is not in this session.
