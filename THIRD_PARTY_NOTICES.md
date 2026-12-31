# Third-party notices

ccx borrows from the projects below. Each section has the project's license, then what was taken and where it went.

## stablyai/orca

```text
MIT License

Copyright (c) 2026 Lovecast Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

| what was borrowed | orca file @ commit 6cbfdd4 | ccx file | copied or idea only |
| --- | --- | --- | --- |
| Report a stop only on confirmed process exit, else stop_unknown; abandon without killing | [docs/site/content/docs/cli/orchestration.mdx](https://github.com/stablyai/orca/blob/6cbfdd4/docs/site/content/docs/cli/orchestration.mdx) | ccx/stop.py, ccx/commands/delegation.py | idea only |
| Require exit evidence for each worker in a hub-wide or parent stop and report unconfirmed stops individually | [docs/site/content/docs/cli/orchestration.mdx, When a worker ends](https://github.com/stablyai/orca/blob/6cbfdd4/docs/site/content/docs/cli/orchestration.mdx#when-a-worker-ends) | ccx/stop.py | idea only |
| Worker reports carry both task and dispatch IDs; a result settles only against its own dispatch, so a stale retry cannot complete the wrong one | [docs/site/content/docs/cli/orchestration.mdx](https://github.com/stablyai/orca/blob/6cbfdd4/docs/site/content/docs/cli/orchestration.mdx), [src/cli/orchestration/workers/orchestration-worker-settlement.ts](https://github.com/stablyai/orca/blob/6cbfdd4/src/cli/orchestration/workers/orchestration-worker-settlement.ts) | ccx/prompts.py, ccx/delegate.py, ccx/verdicts.py, ccx/commands/workqueue.py, ccx/queueruns.py | idea only |
| Dispatch circuit breaker: stop dispatching after 3 failures (the constant 3; ccx also fences manual retries) | [src/main/runtime/orchestration/db/dispatch-context/dispatch-circuit-breaker.ts](https://github.com/stablyai/orca/blob/6cbfdd4/src/main/runtime/orchestration/db/dispatch-context/dispatch-circuit-breaker.ts) | config/tiers.toml, ccx/queue.py, ccx/commands/workqueue.py, ccx/queuerules.py | copied constant, ccx logic |
| The first answer is kept. Repeating it succeeds and a different answer fails with `answer_conflict`. | [docs/site/content/docs/cli/orchestration.mdx](https://github.com/stablyai/orca/blob/6cbfdd4/docs/site/content/docs/cli/orchestration.mdx) | ccx/decisions.py | copied rule, ccx logic |
| A new worktree gets the git-ignored files the project names in `.worktreeinclude`; key-like files and links to dependency folders are ccx's own rules | [docs/site/content/docs/model/worktrees.mdx](https://github.com/stablyai/orca/blob/9e9a5b2d/docs/site/content/docs/model/worktrees.mdx) | ccx/worktree_files.py | idea only |

## agent-board (MIT)

Source: https://github.com/WenyuChiou/agent-board at commit a7d779e71cd2c526c2480936a9e8dd4106d86c3a. Ideas only; no code was copied.

```text
MIT License

Copyright (c) 2026 Wenyu Chiou

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

| what was borrowed | agent-board file | ccx file | copied or idea only |
| --- | --- | --- | --- |
| Run the same tests at the merge base and on the branch to show that they detect the change | `scripts/fail-first.mjs` | `scripts/fail_first.py` | idea only, no code copied |

## Enderfga/claw-orchestrator (MIT)

Source: https://github.com/Enderfga/claw-orchestrator at commit c4e04dd. Ideas only; no code was copied.

```text
MIT License

Copyright (c) 2026 enderfga

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

| what was borrowed | claw-orchestrator file | ccx file | copied or idea only |
| --- | --- | --- | --- |
| Which sentences each vendor's CLI uses when an account is out of allowance, which limits are not the account's, and that agy gives the reset as a span | `src/usage-limit.ts` | `ccx/cliparts.py`, `ccx/quota_signals.py` | list of vendor wordings, ccx's own matching |
