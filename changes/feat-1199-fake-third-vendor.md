- A made-up third tool proves a new agent CLI needs only its adapter file and one name in `config.DELEGATE_AGENTS`
  (#1199, step 3): `tests/test_third_vendor.py` registers `ccx/agents/_template.py` that way, with no other change to
  ccx, and checks that it takes work and its usage reaches the receipt, reviews Codex's work when only the two are
  installed, is listed by `ccx agents` with what it cannot do, is used when a role names it, and is picked by
  `--to auto` only when no tool whose quota ccx reads is installed.
- `tests/test_vendor_literals.py` fails when a line of `ccx/` (outside `ccx/agents/`) compares with a tool's name or
  lists two tool names side by side and is not in `tests/data/vendor_literals_allow.toml`, which gives each such line
  a kind and a reason; an entry whose line is gone fails too, so the list only shrinks. The 166 lines there today are
  listed as they are (58 of them marked for step 4, which reads each tool's own sessions).
- `ccx doctor` no longer fails for a missing Claude Code or Codex while another installed tool can take work (only
  Gemini CLI, or only one of the two): the row says it is optional and not needed. With nothing installed it fails as
  before; with both installed its output is unchanged.
- Which tool a bare model name belongs to (`--model` without `--to`) is read from the tiers columns of every
  subscription tool, not three spelled out. A name in two vendors' columns is still nobody's; in two tools of one
  vendor (Gemini CLI and Antigravity CLI) the one added first keeps it. Nothing changes for the shipped table.
- `ccx turn --as` offers the tools whose adapter says they can lead, plus `deepseek` for dsh: the same four choices as
  before.
- CONTRIBUTING (both languages) says which capability fields decide what ccx does with a new tool and which tests to
  run to call it wired in.
