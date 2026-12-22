- `ccx handoff --from-transcript` no longer gives "continue" as the goal (#1694). When the session's first message only
  asks to go on ("continue", "please continue", "接着做", "好的，继续"), the goal is taken from the session it
  continued, as the takeover mark in the hub records (up to three steps back), with this session's own first request
  beyond that; without a mark, the first message that says more; and when that session is known but cannot be read,
  or there is nothing else, the handoff says plainly that the goal is not in this session and points at it.
