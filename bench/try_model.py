#!/usr/bin/env python3
"""Is a new model as good as the one it would replace? Both do the same five small tasks through `ccx run`, one try
each, and each task's own hidden tests decide.

    python bench/try_model.py --to codex --model gpt-7-sol --for gpt-6.1-sol              # what it would do and cost
    python bench/try_model.py --to codex --model gpt-7-sol --for gpt-6.1-sol --budget 4   # do it: SPENDS QUOTA

It uses the ccx of this checkout with your own hub and logins: a model your security.allowed_models lacks is refused.
Its runs carry the label eval-try:..., so a pick by difficulty learns nothing from how they went. Nothing is put in
use: the last line says which command would. The tasks (tasks/) are old commits of this repository, so the clone needs
its full history. Experimental: only run with fake CLIs so far."""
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

# median $ the published rows spent on gpt-6-luna low (bench/results: `direct`, and `ccx_usd` of hc1's ccx2; some of
# them paid for a review too, which these runs do not have, so it is rather too high)
TASKS = {"batch-review-risk": 0.015, "waiting-evals": 0.011, "codex-hook-text": 0.017, "doctor-codex-sandbox": 0.019,
         "undo-not-verdict": 0.020}
LUNA_INPUT = 0.1           # its $ per million input tokens: another model's estimate is scaled by its own price


def cost(p, a, model: str, usage: dict) -> tuple[float | None, str]:
    """($ at list price, which price that is when it is not the one ccx has). A model that is only being tried has none
    in ccx yet: then the one models.dev publishes, or else the old model's, so that --budget counts it too."""
    if (usd := learn.price_usd(p, a.to, model, usage)) is not None:
        return usd, ""
    if pub := getattr(learn.module(p, "routing"), "published_prices", dict)().get(model):
        n = {k: usage.get(f"{k}_tokens") or 0 for k in ("input", "cache_write", "cached_input", "output")}
        return ((n["input"] + 1.25 * n["cache_write"]) * pub["input"] + n["cached_input"] * pub["cached"]
                + n["output"] * pub["output"]) / 1e6, "at the price models.dev publishes"
    return learn.price_usd(p, a.to, a.old, usage), f"no price known: counted at {a.old}'s, it may really cost more"


def estimate(p, a, model: str, tasks=tuple(TASKS)) -> float | None:
    """$ the tasks would roughly cost on `model`; None when neither model has a price."""
    price = cost(p, a, model, {"input_tokens": 1_000_000})[0]
    return None if price is None else sum(TASKS[t] for t in tasks) * price / LUNA_INPUT


def barred(p, cfg: dict, a) -> str | None:
    for m in (a.model, a.old):
        if not (v := allowlist.verdict(cfg, a.to, m))["allowed"]:
            return f"{a.to}:{m} is not in security.allowed_models: {v['why']}"
        if estimate(p, a, m) is None:
            return f"no price is known for {a.to}:{m}, so --budget could not stop it"


def unfit(r5) -> str | None:
    """Why no run should start here: said before the first one is paid for."""
    if not importlib.util.find_spec("pytest"):
        return f"the tests that decide need pytest: {sys.executable} -m pip install pytest"
    gone = [n for n in TASKS if subprocess.run(["git", "cat-file", "-e", r5.by_id(n)["commit"] + "^"], cwd=ROOT,
                                               capture_output=True).returncode]
    return f"this clone lacks the commits of {', '.join(gone)}: git fetch --unshallow" if gone else None


def attempt(p, r5, a, model: str, task: dict, repo: Path, left: float) -> dict:
    """One model on one task, in a fresh copy of the repository. "ok": the hidden tests' answer; None when the run did
    not end normally on that very model (no quota, network down, ccx took another one, ...), which says nothing
    about it."""
    r5.make_repo(task, repo, repo.parent)
    argv = [sys.executable, str(ROOT / "ccx.py"), "run", "--to", a.to, "--model", model, "--effort", a.effort,
            "--mode", "write", "--new", "--no-ab", "--force", "--review", "off", "--context", "off", "--no-escalate",
            "--no-fallback", "--max-usd", repr(left), "--label", f"eval-try:{model}:{task['id']}", task["brief"]]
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
    # `ae_usd`: at list price, which Codex runs have too. Without one: by its tokens, or as estimated if it told none
    usd = [next((u for u in (t.get("ae_usd"), t.get("cost_usd")) if u is not None), None) for t in tries]
    usd = [u if u is not None else cost(p, a, t["model"], t["usage"])[0] if any((t.get("usage") or {}).values())
           else estimate(p, a, model, (task["id"],)) for u, t in zip(usd, tries)]
    row.update(run_id=rec.get("run_id"), usd=sum(u or 0 for u in usd) if usd else None)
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
    if right[a.model] <= len(TASKS) / 2:
        return f"{a.model} got {right[a.model]} of {len(TASKS)} right: nothing speaks for using it."
    if right[a.model] < right[a.old]:
        return (f"{a.model} got fewer right: stay with {a.old}" +
                (", or run this again: one task can be chance." if right[a.model] + 1 == right[a.old] else "."))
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
                    help="really run it, up to about this much (a run ccx cannot price while it works may go over). "
                         "Without it: only the plan")
    a = ap.parse_args(argv)
    if a.budget is not None and not 0 < a.budget < float("inf"):        # nan too
        ap.error("--budget must be a positive amount")
    if a.model == a.old:
        ap.error("--model and --for are the same model")
    p = paths()
    if why := barred(p, load_config(p), a):
        print(why, file=sys.stderr)
        return 1
    print(f"{2 * len(TASKS)} runs, one after the other: " + ", ".join(TASKS))
    basis = {m: cost(p, a, m, {"input_tokens": 1})[1] for m in (a.model, a.old)}
    for m, why in basis.items():
        print(f"  {a.to} {m} {a.effort}: roughly ${estimate(p, a, m):.2f} ({why or 'at list price'})")
    print("Scaled from runs of gpt-6-luna low; a higher effort costs more. On a subscription it is quota, not money.")
    if a.budget is None:
        print("Nothing ran. Add --budget USD to run it.")
        return 0
    import r5
    if why := unfit(r5):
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
            r = attempt(p, r5, a, m, r5.by_id(name), Path(tmp) / str(len(rows)), a.budget - spent)
            if not r5.PF.rmtree(Path(tmp) / str(len(rows))):        # the next one must not find this answer
                print("  (its folder could not be deleted: the next run could read this answer)")
            rows.append(r)
            with open(out, "a", encoding="utf-8", newline="") as fh:
                fh.write(json.dumps(r) + "\n")
            print(f"  {name}, {m}: " + {True: "right", False: "wrong", None: f"not counted ({r.get('why')})"}[r["ok"]],
                  flush=True)
            if r["ok"] is None:             # no quota, no login, a name the tool refuses: the next would end the same
                print("stopped: the run above did not get to show what the model can do; the reason is in its line")
                break
    told = [r for r in rows if r["ok"] is not None]
    print(f"\n{bench.table(told)}\n" + "".join(f"\n{m}: {why}" for m, why in basis.items() if why)
          + f"\nrows: {out}\n{advice(rows, a)}")
    return 0 if len(told) == 2 * len(TASKS) else 1


if __name__ == "__main__":
    sys.exit(main())
