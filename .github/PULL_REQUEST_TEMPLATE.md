## What and why

<!-- What changes, and the problem it solves. Link the issue if there is one. -->

Fixes # <!-- one line for each issue this PR fully fixes; `Refs #` if not fully; delete if there is none. For a line of an umbrella issue: `Refs #` and name the line, never Fixes -->

Review tier: <!-- light, medium or heavy: docs/engineering-standards.md, "Review tiers" -->

## How it was tested

- [ ] `python -m pytest -q tests` passes
- [ ] nothing unused left behind (test output, one-off scripts, unlinked pages or images, dead or duplicate code)
- [ ] new or changed behaviour has a test
- [ ] against a real CLI (say which version and what you ran), or: not run against a real CLI
- [ ] no personal data added (local paths, e-mail addresses, machine names; screenshots looked at)
- [ ] no command or option removed, except by the four steps in CONTRIBUTING ("Keep the core"); if one changed: what was kept and how it was checked

## Not covered / open

<!-- Anything you could not test or are unsure about. -->

## Docs

- [ ] `changes/<PR number>.md` added; decision rows, if any, in `changes/<PR>.decision.md` (not CHANGELOG.md or docs/STATUS.md; see changes/README.md)
- [ ] English and Chinese docs both updated where they changed
