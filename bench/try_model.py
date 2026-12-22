#!/usr/bin/env python3
"""Is a new model as good as the one it would replace? Both do the same five small tasks through `ccx run`, one try
each, and each task's own hidden tests decide.

    python bench/try_model.py --to codex --model gpt-7-sol --for gpt-6.1-sol              # what it would do and cost
    python bench/try_model.py --to codex --model gpt-7-sol --for gpt-6.1-sol --budget 4   # do it: SPENDS QUOTA

It uses the ccx of this checkout with your own hub and logins: a model your security.allowed_models lacks is refused.
Its runs carry the label eval-try:..., so they do not count as your work and a pick by difficulty learns nothing from
them. Nothing is put in use: the last line says which command would. The tasks (tasks/) are old commits of this
repository, so the clone needs its full history."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "bench" / "runs"                              # git-ignored
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "eval"), str(ROOT / "bench")]
import run as bench  # noqa: E402  (bench/run.py)
from ccx import learn  # noqa: E402
from ccx.config import paths  # noqa: E402

# median $ the published rows spent on gpt-6-luna low (bench/results: `direct`, and `ccx_usd` of hc1's ccx2)
TASKS = {"batch-review-risk": 0.015, "waiting-evals": 0.011, "codex-hook-text": 0.017, "doctor-codex-sandbox": 0.019,
         "undo-not-verdict": 0.020}
LUNA_INPUT = 0.1           # its $ per million input tokens: another model's estimate is scaled by its own price


def estimate(p, agent: str, model: str) -> float | None:
    """$ the five tasks would roughly cost on `model`; None when no price is known for it."""
    price = learn.price_usd(p, agent, model, {"input_tokens": 1_000_000})
    return None if price is None else sum(TASKS.values()) * price / LUNA_INPUT


def attempt(r5, a, model: str, task: dict, work: Path) -> dict:
    """One model on one task, in a fresh copy of the repository. "ok": the hidden tests' answer, None when the run says
    nothing about the model (quota, login, a model the tool refuses, ...)."""
    repo = work / "repo"
    r5.make_repo(task, repo, work)
    argv = [sys.executable, str(ROOT / "ccx.py"), "run", "--to", a.to, "--model", model, "--effort", a.effort,
            "--mode", "write", "--new", "--no-ab", "--force", "--review", "off", "--context", "off", "--no-escalate",
            "--no-fallback", "--label", f"eval-try:{model}:{task['id']}", task["brief"]]
    t0 = time.monotonic()
    p = subprocess.run(argv, cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace")
    row = {"tag": "try", "arm": f"{a.to} {model} {a.effort}", "task": task["id"], "ok": None,
           "wall_s": round(time.monotonic() - t0, 1)}
    try:
        got = json.loads(p.stdout)
    except ValueError:
        return {**row, "why": (p.stderr or p.stdout).strip()[-300:] or f"ccx run ended with {p.returncode}"}
    row.update(run_id=got.get("run_id"), usd=got.get("cost_usd"), why=got.get("error") or got.get("kind"))
    if not got.get("run_id") or got.get("kind") in (*learn.NOT_ABILITY, "env"):
        return row
    return {**row, "ok": r5.score(repo, task, work)["ok"]}


def advice(rows: list[dict], a) -> str:
    right = {m: sum(r["ok"] is True for r in rows if r["model"] == m) for m in (a.model, a.old)}
    if sum(r["ok"] is not None for r in rows) < 2 * len(TASKS):
        return "Not every task was done by both, so this says nothing about which is better."
    if right[a.model] < right[a.old]:
        return f"{a.model} got fewer right: stay with {a.old}."
    return (f"{a.model} did no worse on these five (they are few and small: this finds a model that does not work, not "
            f"which of two good ones is better). Put it in use: ccx models use {a.model} --for {a.old} --agent {a.to}; "
            f"undo: ccx models back --agent {a.to}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", required=True, metavar="AGENT", help="codex, claude, antigravity, ...")
    ap.add_argument("--model", required=True, help="the new one")
    ap.add_argument("--for", dest="old", required=True, metavar="OLD", help="the one it would replace")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--budget", type=float, metavar="USD",
                    help="really run it, and start no further task once this much is spent. Without it: only the plan")
    a = ap.parse_args(argv)
    if a.model == a.old:
        ap.error("--model and --for are the same model")
    cost = {m: estimate(paths(), a.to, m) for m in (a.model, a.old)}
    print(f"{2 * len(TASKS)} runs, one after the other: " + ", ".join(TASKS))
    for m, usd in cost.items():
        print(f"  {a.to} {m} {a.effort}: " + (f"roughly ${usd:.2f}" if usd is not None else "no price known") +
              " at list price" * (usd is not None))
    print("Scaled from runs of gpt-6-luna low; a higher effort costs more. On a subscription it is quota, not money.")
    if a.budget is None:
        print("Nothing ran. Add --budget USD to run it.")
        return 0
    import r5
    rows, out = [], OUT / f"try-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ccx-try-", ignore_cleanup_errors=True) as tmp:
        # neither one always goes first
        for name, m in [(n, m) for i, n in enumerate(TASKS) for m in ((a.old, a.model) if i % 2 else (a.model, a.old))]:
            spent = sum(r.get("usd") or 0 for r in rows)
            if spent >= a.budget:
                print(f"stopped: ${spent:.2f} spent")
                break
            r = {**attempt(r5, a, m, r5.by_id(name), Path(tmp)), "model": m}
            rows.append(r)
            with open(out, "a", encoding="utf-8", newline="") as fh:
                fh.write(json.dumps(r) + "\n")
            print(f"  {name}, {m}: " + {True: "right", False: "wrong", None: f"not counted ({r.get('why')})"}[r["ok"]],
                  flush=True)
            if r["ok"] is None:             # no quota, no login, a name the tool refuses: the next would end the same
                print("stopped: the run above says nothing about the model")
                break
    print(f"\n{bench.table([r for r in rows if r['ok'] is not None])}\n\nrows: {out}\n{advice(rows, a)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
