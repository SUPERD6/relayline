- A subscription that goes on for real money once its plan is used up (Claude's extra usage, Codex's credits, Antigravity's
  AI credits) gets no new work while less than a fifth of its quota is left (`quota.avoid_above`), unless you agree: automatic picks,
  take-overs and reviews go to another tool, a run that names it starts nothing and says how to agree. ccx reads the switch from
  the tools' own output and settings (never a key or a login file); what it cannot read counts as on until you looked:
  `ccx config set quota.paid_overflow "claude=off"`. `ccx setup` says where to look, `ccx agents --now` shows each tool's state,
  and a receipt says when a run may have cost real money. With `[review] late` the review such a tool would give is waited for. With the switch off
  nothing changes. Fake CLIs only.
