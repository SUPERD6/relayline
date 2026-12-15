- `ccx verify --sweep` requires a passing check run by ccx. A worker reporting a failure in its free-text
  verification field no longer gets a probable positive verdict, teaches a success or closes its session
  on that text alone. Historical verdicts and manual decisions are unchanged. Refs #1134.
