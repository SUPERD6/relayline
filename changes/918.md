- Security (default on, `[security] env_scrub`): a native Claude, Codex, dsh or Gemini sub-agent, a fallback from a
  provider included, is now started without the other vendors' login variables on the fixed list (`ccx/childenv.py`);
  it keeps its own vendor's, and the Anthropic / OpenAI address and routing variables. Native Codex also keeps what
  `env_key` / `env_http_headers` of your own Codex `config.toml` (never the task directory's) or its command line
  point to, and the Bedrock token when the selected provider is Amazon Bedrock. New `[security] env_pass` (`ccx config
  set security.env_pass "A;B"`, replaces the whole list) passes names on; a provider run, and Claude under a provider
  lead, never get a Claude or OpenAI login or address that way. A task or MCP server in a sub-agent that needs another
  vendor's key now needs it there. run.json attempts gain `env_rule` and, when the Codex config could not be used,
  `env_note`; the receipt of a run that did not finish prints the `env_pass` command for Gemini and provider keys.
  `ccx config set security.env_scrub false` restores the old inheritance. Checked with fake CLIs and fake values only
  (#909).
