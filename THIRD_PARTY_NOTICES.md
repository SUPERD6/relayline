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
| Worker reports carry both task and dispatch IDs so a stale retry cannot complete the wrong dispatch (worker contract) | [docs/site/content/docs/cli/orchestration.mdx](https://github.com/stablyai/orca/blob/6cbfdd4/docs/site/content/docs/cli/orchestration.mdx) | ccx/prompts.py, ccx/delegate.py, ccx/verdicts.py, ccx/commands/workqueue.py | idea only |
| Settle a worker result only against its own dispatch | [src/cli/orchestration/workers/orchestration-worker-settlement.ts](https://github.com/stablyai/orca/blob/6cbfdd4/src/cli/orchestration/workers/orchestration-worker-settlement.ts) | ccx/commands/workqueue.py | idea only |
