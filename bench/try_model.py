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
import importlib.util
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
from ccx import allowlist, learn, ledger  # noqa: E402
from ccx.config import load_config, paths  # noqa: E402

# median $ the published rows spent on gpt-6-luna low (bench/results: `direct`, and `ccx_usd` of hc1's ccx2)
TASKS = {"batch-review-risk": 0.015, "waiting-evals": 0.011, "codex-hook-text": 0.017, "doctor-codex-sandbox": 0.019,
         "undo-not-verdict": 0.020}
LUNA_INPUT = 0.1           # its $ per million input tokens: another model's estimate is scaled by its own price


def estimate(p, agent: str, model: str) -> float | None:
    """$ the five tasks would roughly cost on `model`; None when no price is known for it."""
    price = learn.price_usd(p, agent, model, {"input_tokens": 1_000_000})
    return None if price is None else sum(TASKS.values()) * price / LUNA_INPUT


def unfit(p, cfg: dict, a, r5) -> str | None:
    """Why nothing should start: said before the first run is paid for."""
    for m in (a.model, a.old):
        if not (v := allowlist.verdict(cfg, a.to, m))["allowed"]:
            return f"{a.to}:{m} is not in security.allowed_models: {v['why']}"
    if not importlib.util.find_spec("pytest"):
        return f"the tests that decide need pytest: {sys.executable} -m pip install pytest"
    gone = [n for n in TASKS if subprocess.run(["git", "cat-file", "-e", r5.by_id(n)["commit"] + "^"], cwd=ROOT,
                                               capture_output=True).returncode]
    return f"this clone lacks the commits of {', '.join(gone)}: git fetch --unshallow" if gone else None


def attempt(p, r5, a, model: str, task: dict, repo: Path) -> dict:
    """One model on one task, in a fresh copy of the repository. "ok": the hidden tests' answer; None when the run did
    not end normally on that very model (no quota, network down, ccx took another one, ...), which says nothing
    about it."""
    r5.make_repo(task, repo, repo.parent)
    argv = [sys.executable, str(ROOT / "ccx.py"), "run", "--to", a.to, "--model", model, "--effort", a.effort,
            "--mode", "write", "--new", "--no-ab", "--force", "--review", "off", "--context", "off", "--no-escalate",
            "--no-fallback", "--label", f"eval-try:{model}:{task['id']}", task["brief"]]
    t0 = time.monotonic()
    out = subprocess.run(argv, cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace")
    row = {"tag": "try", "arm": f"{a.to} {model} {a.effort}", "task": task["id"], "model": model, "ok": None,
           "wall_s": round(time.monotonic() - t0, 1)}
    try:
        got = json.loads(out.stdout)
        rec = ledger.load_run(p, got["run_id"]) if got.get("run_id") else {}
    except (ValueError, OSError):
        got, rec = {}, {}
    tries = ledger.attempts_of(rec)
    # `ae_usd`: at list price, which Codex runs have too; None without a known price
    usd = [t["ae_usd"] if t.get("ae_usd") is not None else t.get("cost_usd") for t in tries]
    row.update(run_id=rec.get("run_id"), usd=sum(u for u in usd if u) if any(u is not None for u in usd) else None)
    others = {f"{t['model']} {t['effort']}" for t in tries
              if t["model"] != model or t.get("effort") not in (None, "", "default", a.effort)}
    bad = [t.get("kind") for t in tries[-1:] if t.get("kind") != "ok"]       # ccx itself may have tried once more
    if not tries or others or bad:
        said = got.get("error") or got.get("why") or out.stderr.strip()[-300:] or f"ccx run ended with {out.returncode}"
        return {**row, "why": f"ran on {', '.join(sorted(others))}" if others else bad[0] if bad else said}
    return {**row, "ok": r5.score(repo, task, repo.parent)["ok"]}


def advice(rows: list[dict], a) -> str:
    right = {m: sum(r["ok"] is True for r in rows if r["model"] == m) for m in (a.model, a.old)}
    if sum(r["ok"] is not None for r in rows) < 2 * len(TASKS):
        return "Not every task was done by both, so this says nothing about which is better."
    if not right[a.model]:
        return f"{a.model} got none right: nothing speaks for using it."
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
    p = paths()
    cost = {m: estimate(p, a.to, m) for m in (a.model, a.old)}
    print(f"{2 * len(TASKS)} runs, one after the other: " + ", ".join(TASKS))
    for m, usd in cost.items():
        print(f"  {a.to} {m} {a.effort}: " + (f"roughly ${usd:.2f} at list price" if usd is not None else
                                              "no price known, so its runs do not count towards --budget"))
    print("Scaled from runs of gpt-6-luna low; a higher effort costs more. On a subscription it is quota, not money.")
    if a.budget is None:
        print("Nothing ran. Add --budget USD to run it.")
        return 0
    import r5
    if why := unfit(p, load_config(p), a, r5):
        print(why, file=sys.stderr)
        return 1
    rows, out = [], OUT / f"try-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ccx-try-", ignore_cleanup_errors=True) as tmp:
        # neither one always goes first
        for name, m in [(n, m) for i, n in enumerate(TASKS) for m in ((a.old, a.model) if i % 2 else (a.model, a.old))]:
            spent = sum(r.get("usd") or 0 for r in rows)
            if spent >= a.budget:
                print(f"stopped: ${spent:.4g} spent")
                break
            r = attempt(p, r5, a, m, r5.by_id(name), Path(tmp) / str(len(rows)))
            if not r5.PF.rmtree(Path(tmp) / str(len(rows))):        # the next one must not find this answer
                print("  (its folder could not be deleted: the next run could read this answer)")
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
