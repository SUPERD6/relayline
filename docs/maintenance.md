# Maintenance mode: picking ccx up again

English · [中文](maintenance.zh.md) · back to the [README](../README.md)

This page is for whoever comes back to ccx after a pause: a maintainer, a contributor, or a coding agent. It says
where the current state is written down, what is known to be wrong or unverified, which switches ship off and why,
and how to run an evaluation without fooling yourself.

## 1. Where to start

Read these in this order, and stop when you know enough for the task at hand:

| What | Where | Why |
|---|---|---|
| Rules for working in the repo | [AGENTS.md](../AGENTS.md) | tests before every commit, nothing personal, bilingual docs, one `changes/<PR>.md` per PR |
| Where things stand | [docs/STATUS.md](STATUS.md) (one page) | now, the next three items, how sure we are; older pages in [STATUS-archive.md](STATUS-archive.md) |
| What changed | [CHANGELOG.md](../CHANGELOG.md) and the notes in [changes/](../changes/) | `changes/*.md` are the PRs merged since the last release, not yet folded into the CHANGELOG |
| Why it is the way it is | [docs/DECISIONS.md](DECISIONS.md) | one row per real decision, newest first, with the evidence |
| What was measured | [docs/research/README.md](research/README.md) | one row per report: question, result, main limit |
| The previous session's notes | `.ccx/handoff.md` in your checkout, if it exists | local only, never in the repository |

Then run the tests once (`python -m pytest -q tests`); they never call a real agent CLI.

## 2. Known issues and unverified paths

The experimental ones are also marked where each feature is described. The full list is the "not verified" line
in [STATUS](STATUS.md).

| Issue | What is known | Where |
|---|---|---|
| Wall time | Historical hc1 (old code, 2026-10-29): median 61 s (self 21 s); 0.6.0 candidate hc2: 168 s. Cost and wall were higher; code and sandbox effects not isolated | [hc2](research/2026-11-04-hc2-holdout.md) |
| Cost and comparison scope | Historical hc1: $0.063 per success, about 30% below self (external tasks 15%); candidate hc2: $0.088 (clean), 28/30 overall, 25/27 clean. Self and built-in not rerun; historical savings do not describe the current version | [measured](measured.md) |
| Routing priors | The difficulty → model odds are uncalibrated beyond the evaluation tasks | [features](features.md) |
| Experimental: Gemini CLI | Adapter written from its docs, tested with a stand-in; never run for real; sub-agent only | [faq](faq.md) |
| Experimental: Antigravity CLI (`agy`) | Two ways to drive it, on its own flags (shipped) and over ACP; tested with stand-ins and, on Linux, with the real `agy` against a stand-in for the model; with an account, on Windows, read runs on its own flags (#613) and a few small write tasks; sub-agent only | [ACP](acp.md), [features](features.md) |
| Experimental: a real quota stop | Switched once for real: Antigravity to Claude, before any file was written; the rest is tested with stand-ins only | [features](features.md) |
| Experimental: macOS and Linux | CI only; every real run was on one Windows machine | [README](../README.md) |
| Experimental: using the Codex plugin's skills in a session | Install from GitHub ran for real (2026-11-28, codex-cli 0.164.0); a session using the skills needs login, not run | [install](install.md) |
| Experimental: `ccx intake` against real GitHub | Only against a stand-in `gh` | [intake](intake.md) |
| Not run live | `ccx say --now` in the Codex desktop app's window, the Codex rule from `ccx doctor --codex-rule`, the dsh app's own later writes after a queued archive, own sub-agent limits (F11), the `--review auto` trigger rate, a hook timeout in a real session, L2 auto-merge end to end | [STATUS](STATUS.md) |

Receipts: hc2 had 0/19 ordinary ok false positives (approximate 95% upper bound 15%), only 6 done, unable to prove below 2%; pre-#223 audit 8/209 = 3.8%, no sufficient post-#223 done-receipt retest. pg3b had zero ordinary ok (insufficient evidence); review passed all 29 self-checked receipts, including 15 hidden-test failures, so pass is not correctness. See [hc2](research/2026-11-04-hc2-holdout.md) and [pg3b](research/2026-11-03-pg3b-receipts.md).

## 3. Experimental switches: what ships off, and why

The defaults live in [config/tiers.toml](../config/tiers.toml); a person overrides any of them in
`<hub>/ccx/tiers.toml`. Only some keys can also be set with `ccx config set <section>.<key> <value>` (the last
column); the others are file-only, by design for `[subagent]` (no per-run flag). The rule for every one of them: it changes only after a before / after
measurement shows right answers do not drop, and the decision gets a row in [DECISIONS](DECISIONS.md).

| Key | Default | What turning it on does | Why it is off | `config set` |
|---|---|---|---|---|
| `check.sensitivity` | `"off"` | `"warn"` compares checks with the clean dispatch tree; `"escalate"` also advances an insensitive cheap first result to the requested rung ([details](check-baseline.md)) | engineering checks only; extra baseline time and real-model effects unmeasured | yes |
| `defaults.focused_retry` | `false` | after a failed `--check`, the retry continues the same session with the failing command and its output | "fix only what fails" narrows what the retry re-checks, so it cannot be argued that right answers never drop; waits for a measured round (the motive: in r6a the old-style retries took a median 389 s) | yes |
| `defaults.namecheck` | `"warn"` | `"fail"` makes an undefined name in changed code fail the run | `warn` had 0 false alarms offline; `fail` waits for its before / after (r6a ran the `ccx2nc` arm; its result is not published yet) | no (`ccx run --namecheck` per run) |
| `lanes.default` | `0` | `ccx batch` / `ccx q run` continue a few warm sessions instead of one per piece | about 40 % cheaper than a fresh session per piece, but slower and still dearer than one run ([warm lanes](research/2026-10-25-warm-lanes.md)); to be decided by a confirmation run | yes |
| `memory.by_kind` | `false` | start-up brings only preferences and constraints; briefs bring matching pitfalls and facts | to be decided by a confirmation run; the H11 trial that was to decide it was voided on 2026-10-26 | yes |
| `memory.start_scene` | `false` | start-up also brings the project's scene block | same as above | yes |
| `review.context` | `false` | the review brief also gets the code around the change | replay of round 5: about half the time and output, but caught the known bug 11 of 28 times instead of 19 | no |
| `review.must_needs_repro` | `false` | with ccx's check passed, a review `[must]` without a `repro:` becomes a `[should]` (`"downgrade"`) or is first settled by a stronger reviewer (`"confirm"`) | r5 10 tasks x 1 round (off / downgrade / confirm), plus a replay of the 27 recorded review_failed units and seeded real bugs | no |
| `review.fix_rereview` | `"full"` | `"focus"` re-reviews a fix against the first review's problems | timing decides it: a median 2.4 s saved against a 10 s bar (missed `[must]` 24 vs 21 of 33, one pass each, not told apart from noise) | no |
| `review.cache_ttl` | `""` | sets a Claude reviewer's prompt-cache lifetime (`"5m"` / `"1h"`) | not A/B-tested | no |
| `routing.small_self` | `false` | `ccx route` / `ccx propose` advise doing a task yourself instead of delegating it (`ccx run` unchanged): by `small_self_by = "files"` (default, the #200 rule) a task of at most `small_self_files` (1) source files; by `"cost"` (experimental) when doing it yourself (requests x your conversation, plus the files read) costs less than delegating's fixed cost on the lead's side (`small_self_overhead_usd`, $0.035 on a fresh Sonnet conversation, scaled to yours) | pg1: 82 % of a delegation's spend is on the lead's side, so the question is whether doing it yourself is dear; the file-count replay of r5 + hold-out lost no task (wall -14 %, cost +5 %); both rules need the hold-out round (self / ccx2 / ccx2+small_self) | yes |
| `escalate.on_self_checked` | `"review"` (**ships on; pg3b remeasured**) | a run whose check passed only on tests the sub-agent wrote or changed is always reviewed against the task text (`"rung"`: one stronger rung redoes it first; `"off"`: the label `ok_self_checked` only) | the exception to the rule above, decided in [DECISIONS](DECISIONS.md) 2026-10-31: the label is only a more honest class, and pg1 showed the old default let 18 of 18 such passes through; a review that finds problems can now end a run `review_failed` (exit 2) that used to exit 0. pg3b: review passed all 29 `ok_self_checked` receipts, including 15 hidden-test failures; pass is not correctness; ordinary ok count 0, insufficient evidence | yes |
| `lead.model_by_task` | `false` | a new lead conversation picks its model by task difficulty | thresholds are provisional until `scripts/eval/r5.py --lead-model auto` is compared with fixed models | yes |
| `subagent.codex_memories` | `true` | `false` turns Codex memories off for sub-agents | B3: changes only after the before / after against the person's daily setup ([plan](research/2026-10-30-b3-lean-switches-plan.md)) | no |
| `subagent.clean` | `false` | sub-agents start without the person's skills and user settings | same B3 measurement; may lose right answers that personal skills bring | no |
| `subagent.codex_lean_tools` | `false` | write runs on Codex lose web search, image generation and goals | same B3 measurement | no |
| `policy.picked` | `""` | pre-authorizes delegation by tier, without proposing first | a person's own choice, never a default | yes |
| `routing.default` | `"auto"` | experimental `self_first` permits delegation only with tight lead quota, large context, explicit assignment or independent parallel work; records the conditions in advice/receipts ([details](self-first.md)) | engineering checks only; not measured | yes |

Empty by design rather than experimental (set with `ccx config set`): `board.github` and `intake.github` (nothing
touches the network until you name a private repository of yours), `report.publish_dir`, `projects.roots`, `projects.exclude`.

## 4. How to run an evaluation

Evaluations spend real money and their numbers end up in the README, so the rules are strict.

1. **Write the plan first.** A new `docs/research/<date>-<name>-plan.md` (and `.zh.md`) with the question, arms,
   tasks, the decision rule and the budget, committed before the run. Deviations are written down afterwards, not
   hidden.
2. **Price it without running it.** `python scripts/eval/r5.py run ... --dry-run` prints the schedule and its cost.
3. **Use the clean room.** `scripts/eval/r5.py` builds every unit from zero (fresh repo copy, hub, agent homes, a
   settings file with the person's hooks and memory off; see `scripts/eval/preflight.py`) and refuses to start
   without it (`--force-unclean` overrides that, and the rows say so). Pin the commit you measure (`--pin-commit`).
4. **Keep the machine quiet.** While a timed run is going, don't run the full test suite or other heavy jobs on the
   same machine. Start it so that its log says when it ended, e.g. `python scripts/eval/r5.py run ... > run.log 2>&1;
   echo exit=$? >> run.log`.
5. **Summarize with the script, not by hand.** `python scripts/eval/r5.py summary --tag <tag>` counts clean rows
   only and pairs arms on shared units; `scripts/eval/r5_timeline.py` shows where the time went.
6. **Publish what you found, including what went against ccx.** A report in `docs/research/` with its limits, a row
   in [research/README.md](research/README.md), scrubbed data via `r5.py export docs/research/data/<file>.json`
   (check it for local paths: `tests/test_repo_hygiene.py` flags any drive path in that folder).

Examples (adapted from the script's own help):

```bash
python scripts/eval/r5.py run --taskset holdout --rounds 3 --arms ccx2 --tag ho4 --dry-run
python scripts/eval/r5.py run --rounds 2 --arms ccx2,builtin2 --tag r5d --budget 25
python scripts/eval/r5.py summary --taskset holdout
```

The hold-out tasks (`scripts/eval/tasks_holdout.py`) were kept apart for final claims. The file is in the public
repository, so they are no longer a hold-out set; a new claim needs new unseen tasks.

### Known structural limit: evaluation and development share one machine and one account

The evaluations of late October 2026 ran on the machine the development sessions use, under the same login and
quota. That is not a bug a flag can fix: it is how the work is set up. On 2026-10-30 one evaluation round (B3, its r5
half) failed to start four times, and the fifth start ran to the end (80 units, $10.01) but could not count:

1. **The checkout moved.** The run used a `git worktree` of the main repository. When the desktop app made a
   worktree for a new session, it switched the main checkout and removed the evaluation's worktree, so the run
   stopped after its first unit. Evaluation checkouts are now separate `git clone`s.
2. **The script was gone.** The start script lived in a session's notes folder. Archiving its parent session also
   archived that session and deleted the folder. Scripts a run needs now live in the project.
3. **The machine was busy.** Another project's test run, seen between units, stopped the run (the clean-room check).
4. **The quota ran out.** Started again with `--force-unclean`, the run shared one usage limit with the development
   sessions. Once the limit was reached, every unit failed in a second at $0 and was thrown away, and when the
   session that had started the run ended, the run died with it.
5. **The whole round was unclean.** At the fifth start another session was running tests. `--force-unclean` let the
   start check pass, so all 80 rows were marked not clean and the round was left out of its decision rule (see the
   [B3 report](research/2026-10-31-b3-lean-switches.md)).

What helps on one machine:

- the evaluation checkout is its own clone;
- scripts are kept in the repository;
- the log ends with `exit=` (step 4);
- `--wait-quiet <minutes>` (in `scripts/eval/r5.py` since #201): before the start checks and between units, wait up
  to that long for no other heavy process. A unit that still overlapped other work stays not clean, so it shows
  in the rows instead of hiding;
- don't start with `--force-unclean`: it only turns a busy start into a round that does not count.

None of these makes the numbers safe from other work on the same machine.

**The move:**

1. Run evaluations on a second machine or in a cloud session, with a login of its own, so their quota is separate.
2. Use a fresh clone at a pinned commit (`--pin-commit`), with nothing else running there.
3. Start the run from that machine's own shell, not from a development session.
4. Copy back only the results file, the log and the summary when it ends.

Until then, treat a round started next to other sessions as supplementary, as the B3 report does.

## 5. Releasing

1. `python scripts/collect_changes.py` previews the CHANGELOG entry from `changes/<PR>.md` and decision rows from
   `changes/<PR>.decision.md` for `docs/DECISIONS.md`; with `--version X.Y.Z --title "..." --apply` it writes both
   documents and removes the folded notes.
2. Bump the version in `ccx/__init__.py`, `pyproject.toml`, `.claude-plugin/plugin.json` and
   `.codex-plugin/plugin.json`, and the tag in the plugin commands of [install](install.md) (both languages); update
   [STATUS](STATUS.md) (one page, both languages); add
   the commands and options this release brings to `tests/data/cli_surface.json`.
3. Tag `vX.Y.Z`; the full CI matrix runs on tags. Publishing (GitHub release, PyPI) is the maintainer's decision.
   Check the website too: `.github/workflows/pages.yml` redeploys on every push to main that touches `site/`,
   `docs/assets/`, `scripts/build_site.py`, `ccx/` or `tests/fakes/` (the last two feed the sample dashboard at `/demo/`). Before announcing, confirm the latest `website` run succeeded
   (`gh run list --workflow pages.yml -L 1`) and that the live install command matches the README; if not, run the
   workflow once from the Actions tab.
4. PyPI, once the maintainer says yes (TestPyPI first; the package is `relayo`, the command `ccx`):
   - On the release tag (steps 2–3 done: a version number can be uploaded only once), with an empty `dist/`:
     `python -m pip install -U build twine`, then `python -m build` and `python -m twine check --strict dist/*`
     (CI's package job runs the same check).
   - Make an API token at https://test.pypi.org/manage/account/token/ (a TestPyPI account of its own, separate from
     pypi.org). Keep it out of the repository: in `~/.pypirc` (`%USERPROFILE%\.pypirc` on Windows) under
     `[testpypi]` with `username = __token__` and `password = <the token>`, or as `TWINE_USERNAME=__token__` and
     `TWINE_PASSWORD` in one shell only (PowerShell: `$env:TWINE_PASSWORD = "..."`). The first upload needs an
     account-wide token; afterwards replace it with one scoped to `relayo` and delete the wide one.
   - `python -m twine upload --repository testpypi dist/*`, then from a clean machine or venv:
     `pipx install --index-url https://test.pypi.org/simple/ relayo` (no dependencies, so no second index) and
     `ccx -h`.
   - The first release under the name `relayo` ([#1384](https://github.com/SUPERD6/relayo/issues/1384)): upload `relayo`
     before anything public tells people to install it, since the name is free for anyone until then. A last package under
     the old name must be the whole ccx, not a shell that only depends on `relayo`: pip installs `relayo` first and then
     removes the old package's files, which are the same ones, and `ccx` is gone (tried with pip 26.3, 2026-12-24).
   - pypi.org the same way with a pypi.org token and `--repository pypi` (or Trusted Publishing from GitHub Actions,
     which needs no stored token; that is a repository setting, the maintainer's call).

## 6. Post-release candidates (release-plan §13 / §14)

These are candidates, not a release date or authorization to run paid evaluations. The maintainer's local
`release-plan` §13 / §14 puts daily use first; its §11 batches and §9 / §10 supply the estimates below.
Dollar amounts are planning estimates, not measured spend or subscription charges. Register each new plan under
`docs/research/` before running it; an absent decision rule is a prerequisite, not permission to improvise one.

| Candidate | Prerequisites | Estimated cost | Where the decision rule lives |
|---|---|---|---|
| P0-10 external-repository benchmark | Pin the candidate; select new external issues and hidden repository tests; register the arms and use a quiet, separate clone | about $15 for one round | Local release-plan §9 / §11 defines scope; a dedicated public plan with a decision rule is still needed |
| P0-7 five large-task groups | Register tasks, independent pieces, hidden tests and merged-tree checks; freeze the five arms before running | about $12 in §11 (the earlier §2 / §8 estimates were $8–10, plus $4 in §10) | Local release-plan §2 (P0 additions) / §8 / §10: correctness, wall time, spend, conflicts, rework and lead turns; a dedicated rule for the final five arms is still needed |
| P0-13 discuss A/B | Register design tasks, with/without-discussion arms and independent judging; approve the paid run separately | about $2 | Local release-plan §9 states the question; a dedicated plan and correctness rule are still needed |
| P0-14 tier matrix | Pin save / balanced / fast settings; register the hold-out and large-task sets, arms and checks | about $10 | Local release-plan §10 / §11 names correctness, cost per success and wall time; register the matrix rule before running |
| B3 switch measurements | Freeze functionality and daily snapshots; check applied switches and clean paired rows, on a quiet machine | about $10; use the registration made before the run | [B3 registered plan](research/2026-10-30-b3-lean-switches-plan.md), including “Fewer runs”; retain Unknown / Fail in the [existing report](research/2026-10-31-b3-lean-switches.md) |
| P0-17 real quota-limit recovery | Wait for a natural limit; have another logged-in eligible vendor; capture the stop, reset, retry and receipt | $0 allocated in §13; actual retry/probe usage is unknown | Local release-plan §13 / §14 requires live recovery evidence; register the trial checklist first; fake-only checks and the probe cost target are not live validation |
