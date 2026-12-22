- **A takeover goes to an AI that can take work now.** With `defaults.crash_fallback` on, who goes on after an agent
  stopped dead is picked from the same answer as `ccx agents --now`: one that is logged out or out of quota is not
  started, one with little or unknown quota only when none with quota left can go on, and price decides only among
  equals. The result says what was known about the one chosen (`takeover.chosen`), or about each when nobody could go on.
  A quota stop outside a fix round still switches as before. Tested with fake CLIs only.
- **An AI connected over MCP can ask who can take work now**: `ccx_show` with `part: agents` (no model is asked).
