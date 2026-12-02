- Docs: `docs/threat-model*.md` now say when and why Claude read mode can still run a repo's git `filter.<name>.clean` /
  `.process` program (#765): only a folder received with its own `.git`, since `.git/config` is not cloned, and which
  allowed commands do and do not trigger it; ccx does not scan for drivers (maintainer's decision 2026-12-02, PR #792
  closed). Use Codex's read-only sandbox or the Read tool for such a folder. No code or option changed.
